"""Hank's approval, and the one hand-over to Blotato's calendar that follows it."""

import re
from datetime import datetime, timedelta

from .api import RemoteError
from .media import photo_ref
from .planner import CT, caption, verify_copy
from .sweep import LEAD, had, matches, monday, same_slot, slot, words

# How long posts are handed over before withdrawals and closings are looked at again.
TURN = timedelta(minutes=5)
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


def schedule(batch, dropped, store, api, clock, *, current, recheck, photo, gbp_count, look, go):
    """Hand one approved brand week to Blotato as scheduled posts. True once every post is settled, False if the rest waits
    for the next cycle, None if this turn is over: withdrawals and closings come first, and then it goes on.

    current: destinations Blotato reports now. recheck(photo): "ok" | "held" | "retry" for the photo
    and, for Acacia, the customer's permission. photo(sha): the approved JPEG kept on the Mini.
    gbp_count(date): posts the Google location already has that day. look(): the calendar as it is now, read for each post
    number. It can take minutes, so go() (is the week's issue still open?), the photo and the clock are asked after it, before
    each send. A post that Hank made himself is found there and not sent. Each post is claimed in the ledger first, so an
    unknown outcome is never sent twice.
    """
    verify_copy(batch)
    brand, data, posts, uploads, settled = batch["brand"], store.data, store.data["posts"], store.data["uploads"], True
    end, worked = clock() + TURN, False

    def settle(key, day, status, **more):
        posts[key] = dict(dict(status=status, due=day["time"], time=day["time"]), **more)
        store.save()

    def withdrawn(ready, day):
        for key, _ in ready:
            if key not in posts:
                settle(key, day, "held", reason="its photo was withdrawn or changed. If the customer withdrew, "
                       "open Blotato's calendar and check both brands: a post made by hand can carry it too")

    for day in batch["days"]:
        due = datetime.fromisoformat(day["time"])
        ready = []
        for platform in day["platforms"]:
            key = f"{brand}/{day['time'][:10]}/{platform}"
            if key in posts:
                settled &= "found" not in posts[key]  # not sure yet
            elif day["id"] in dropped:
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
        if worked and clock() >= end:
            return None
        worked, origins, media = True, {}, None
        if day["photo"]:
            verdict = recheck(day["photo"])
            if verdict == "retry":
                settled = False
                continue
            if verdict != "ok":
                withdrawn(ready, day)
                return None  # its other posts come down before anything else is sent
            # The address is unique, which is how the sweep finds the scheduled posts later, even after
            # Hank edits or moves them in Blotato.
            pixels = upload_key(brand, day)
            if pixels not in uploads:
                media = api.upload(photo(day["photo"]["sha"]))
                uploads[pixels] = media
                # Never thrown away: a copy of the post can wait in the calendar long after its slot is reopened.
                data["ties"][media] = origin(day["photo"], media)
                store.save()
            media = uploads[pixels]
            origins = origin(day["photo"], media)
        calendar = look()
        if data["conflict"]:
            return False
        for key, platform in ready:
            post = slot(batch, day, platform) | dict(media=media)
            about = origins | dict(to=post["to"], text=post["text"])
            there = [w.id for w in calendar if matches(post, w)]
            if there or key in data["seen"]:  # also if only this answer does not show it: `claim` finds out
                sight = data["seen"].setdefault(key, dict(gone=""))
                sight["id"] = there[0] if there else sight["id"]
                settle(key, day, "uncertain", schedule=sight["id"], found=clock().isoformat(), **about)
                settled = False
                continue
            if any(same_slot(post, w) for w in calendar):
                settle(key, day, "held",
                       reason="a post with its words waits there then, and only one of the two has a photo")
                continue
            sure, maybe = had(data, calendar, post["to"], monday(day["time"]), clock())
            mine = {words(post["text"]), about.get("sha")}
            if mine & sure:
                settle(key, day, "held",
                       reason="another post with its words or photo is on that account in the same week")
                continue
            if mine & maybe:
                settled = False
                continue
            if day["photo"] and (verdict := recheck(day["photo"])) != "ok":
                if verdict == "retry":
                    settled = False
                    break
                withdrawn(ready, day)
                return None
            if not go():
                return False
            if due - clock() < LEAD:  # the upload, the calendar or an earlier post took too long
                settle(key, day, "missed")
                continue
            try:
                settle(key, day, "uncertain", **about)
                result = api.post("/posts", post_body(batch, day, platform, media))
            except RemoteError as exc:
                if exc.status == 429:  # a documented refusal: nothing was created
                    posts.pop(key, None)
                    store.save()
                    return False
                if exc.status in REFUSED:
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
            store.data["posts"].setdefault(key, dict(status="missed", due=day["time"], time=day["time"]))
    store.save()
