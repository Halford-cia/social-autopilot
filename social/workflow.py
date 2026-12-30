"""Hank's approval, and the one hand-over to Blotato's calendar that follows it."""

import re
from datetime import datetime, timedelta

from .api import RemoteError
from .media import photo_ref
from .planner import CT, account, caption, verify_copy
from .sweep import had, matches, monday, waiting

# A slot closer than this is not scheduled: Blotato needs a time that is still in the future.
LEAD = timedelta(minutes=5)
# Google Business Profile: stay under 25 posts per location per day, counting everything in Blotato.
GBP_DAILY_MAX = 24
# Answers that mean Blotato refused the post, so it does not exist and can be made by hand.
REFUSED = (400, 401, 403, 404, 413, 422)


class BadApproval(ValueError):
    """Hank's latest comment is not exactly an approval. The text says so and shows the line to paste."""


def approval(comment, token, numbers):
    """The post numbers Hank left out, from his latest comment on a preview that is not approved yet.

    It must be exactly "/approve CODE" or "/approve CODE drop A2 A5". Whatever else it says, nothing is
    approved and nothing is guessed: the email shows the exact line instead.
    """
    whole, typed = f"/approve {token}", comment["body"].strip()
    dropped = typed.removeprefix(whole + " drop ").split(" ") if typed.startswith(whole + " drop ") else []
    if comment.get("edited") is False and (typed == whole or dropped and set(dropped) <= set(numbers)):
        return sorted(set(dropped))
    named = [n for n in numbers if re.search(rf"\b{n}\b", typed.upper())]
    raise BadApproval(
        "Your latest comment is not exactly an approval" + ("" if comment.get("edited") is False else " (it was edited)")
        + ", so nothing was scheduled. Paste one of these lines as a new comment, with nothing else in it.\n\n"
        + (f"To leave out {', '.join(named)} on every feed:\n\n{whole} drop {' '.join(named)}\n\n" if named else "")
        + f"To schedule every post:\n\n{whole}\n\n"
        + ("" if named else "To leave posts out, end that line with the word drop and their numbers, for example "
                            f"“ drop {numbers[1]} {numbers[-2]}”.\n\n")
        + "A post is left out on all its feeds. To leave out one feed only, approve the week, then delete that one post "
        "in Blotato's calendar."
    )


def upload_key(brand, day):
    """One upload per post number and approved photo. A photo approved again after a change gets a new address."""
    source = day["photo"]["source"]
    return "/".join(map(str, (brand, day["time"][:10], day["photo"]["sha"], source.get("project_id"), source.get("version"))))


def origin(photo, media):
    """What the ledger keeps about a post's photo: enough to ask for its permission again, and to know the picture."""
    source = photo["source"]
    return dict(media=media, sha=photo["sha"], project=source.get("project_id"), photo=photo_ref(source), version=source.get("version"))


def post_body(batch, day, platform, media):
    dest = batch["destinations"][platform]
    target = {"targetType": platform}
    if platform == "facebook":
        target["pageId"] = dest["pageId"]
    if platform == "googlebusiness":
        target["locationId"] = dest["locationId"]
    return {
        # Root level: inside `post` Blotato ignores it and publishes at once.
        "scheduledTime": day["time"],
        "post": {
            "accountId": dest["accountId"],
            "target": target,
            "content": {
                "text": caption(batch["brand"], day, platform),
                "platform": platform,
                "mediaUrls": [media] if media else [],
            },
        },
    }


def schedule(batch, dropped, store, api, clock, *, current, recheck, photo, gbp_count):
    """Hand one approved brand week to Blotato as scheduled posts. True once every post is settled.

    current: destinations Blotato reports now. recheck(source): "ok" | "held" | "retry" for the photo
    and, for Acacia, the customer's permission. photo(sha): the approved JPEG kept on the Mini.
    gbp_count(date): posts the Google location already has that day. A post that Hank made himself is found in the
    calendar and not sent. Each post is claimed in the ledger first, so an unknown outcome is never sent twice.
    """
    verify_copy(batch)
    brand, posts, uploads, settled = batch["brand"], store.data["posts"], store.data["uploads"], True

    def settle(key, day, status, **more):
        posts[key] = dict(status=status, due=day["time"], **more)
        store.save()

    for day in batch["days"]:
        slot = f"{brand}/{day['time'][:10]}"
        due = datetime.fromisoformat(day["time"])
        ready = []
        for platform in day["platforms"]:
            key = f"{slot}/{platform}"
            if key in posts:
                continue
            if day["id"] in dropped:
                settle(key, day, "dropped")
            elif due - clock() < LEAD:
                settle(key, day, "missed")
            elif platform not in current:
                settled = False  # Blotato does not show the account now; try again until the slot
            elif current[platform] != batch["destinations"][platform]:
                settle(key, day, "held", reason="the connected account is not the one in the preview")
            elif platform == "googlebusiness" and gbp_count(due.astimezone(CT).date()) >= GBP_DAILY_MAX:
                settle(key, day, "held", reason=f"the Google location already has {GBP_DAILY_MAX} posts that day")
            else:
                ready.append((key, platform))
        if not ready:
            continue
        about, media = {}, None
        if day["photo"]:
            source = day["photo"]["source"]
            verdict = recheck(source)
            if verdict == "retry":
                settled = False
                continue
            if verdict != "ok":
                for key, _ in ready:
                    settle(key, day, "held", reason="its photo was withdrawn or changed. If the customer withdrew, "
                           "open Blotato's calendar and check both brands: a post made by hand can carry it too")
                continue
            # The address is unique, which is how the sweep finds the scheduled posts later, even after
            # Hank edits or moves them in Blotato.
            pixels = upload_key(brand, day)
            if pixels not in uploads:
                media = api.upload(photo(day["photo"]["sha"]))
                uploads[pixels] = media
                # Never thrown away: a copy of the post can wait in the calendar long after its slot is reopened.
                store.data["ties"][media] = origin(day["photo"], media)
                store.save()
            media = uploads[pixels]
            about = origin(day["photo"], media)
        for key, platform in ready:
            if due - clock() < LEAD:  # the upload or an earlier post took too long
                settle(key, day, "missed")
                continue
            about["to"] = account(platform, batch["destinations"][platform])
            body = post_body(batch, day, platform, media)
            about["text"] = body["post"]["content"]["text"]  # how its calendar entry is known: account, time and words
            if not had(posts, about["to"], monday(day["time"])).isdisjoint({about["text"], about.get("sha", "")}):
                settle(key, day, "held", reason="another post with its words or photo is on that account in the same week")
                continue
            try:
                if there := [w.id for w in waiting(api) if matches(dict(about, due=day["time"]), w)]:
                    settle(key, day, "scheduled", schedule=there[0], **about)
                    continue
                settle(key, day, "uncertain", **about)
                result = api.post("/posts", body)
            except RemoteError as exc:
                if exc.status == 429:  # a documented refusal: nothing was created
                    posts.pop(key, None)
                    store.save()
                    return False
                if key in posts and exc.status in REFUSED:
                    settle(key, day, "refused", reason=f"Blotato refused it (HTTP {exc.status})", **about)
                    continue
                raise
            row = posts[key]
            row["id"] = result.get("postSubmissionId")
            when = result.get("scheduledTime")
            if row["id"] and when and datetime.fromisoformat(when) == due:
                row["status"] = "scheduled"
            store.save()
    return settled


def close_out(batch, store):
    """The week is over: whatever was still waiting was missed."""
    for day in batch["days"]:
        for platform in day["platforms"]:
            key = f"{batch['brand']}/{day['time'][:10]}/{platform}"
            store.data["posts"].setdefault(key, {"status": "missed", "due": day["time"]})
    store.save()
