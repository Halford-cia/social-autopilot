"""Hank's approval, and the one hand-over to Blotato's calendar that follows it."""

import re
from datetime import datetime, timedelta

from .api import RemoteError
from .media import photo_ref
from .planner import CODES, CT, caption, place, verify_copy

# A slot closer than this is not scheduled: Blotato needs a time that is still in the future.
LEAD = timedelta(minutes=5)
# Google Business Profile: stay under 25 posts per location per day, counting everything in Blotato.
GBP_DAILY_MAX = 24
# Answers that mean Blotato refused the post, so it does not exist and can be made by hand.
REFUSED = (400, 401, 403, 404, 413, 422)


class BadApproval(ValueError):
    """Hank commented /approve, but not in a form that is safe to act on."""


def approve_lines(comments, owner):
    return [
        c for c in comments
        if (c.get("user") or {}).get("id") == owner and str(c.get("body", "")).strip().lower().startswith("/approve")
    ]


def named_code(line):
    """The preview code an /approve line carries, or None. It is looked at before anything else in the line."""
    found = re.match(r"/approve\s+([0-9a-f]+)\b", line["body"].strip(), re.I)
    return found and found[1].lower()


def approval(comments, owner, token, batches):
    """The (post id, platform) pairs Hank left out, or None without an approval.

    Only Hank's own comments count, and only the latest /approve line. It must never have been edited,
    carry this preview's code and name only posts that exist: a drop list that cannot be read
    approves nothing, so a post meant to be left out is never scheduled.
    """
    mine = approve_lines(comments, owner)
    if not mine:
        return None
    if named_code(mine[-1]) != token:
        raise BadApproval("its code is not the one of this preview, so nothing in it was used")
    if mine[-1].get("edited") is not False:
        raise BadApproval("the comment was edited; post a new one instead")
    match = re.fullmatch(r"/approve\s+([0-9a-f]+)(?:\s+drop\b(.*))?", mine[-1]["body"].strip(), re.I | re.S)
    if not match:
        raise BadApproval("the line does not match the one in the preview")
    if match[2] is None:
        return set()
    posts = {day["id"]: day["platforms"] for batch in batches for day in batch["days"]}
    items = re.findall(r"[^\s,]+", match[2])
    if not items:
        raise BadApproval("no post is named after “drop”")
    dropped = set()
    for item in items:
        post, dash, code = item.upper().partition("-")
        feed = CODES.get(code.lower())
        if post not in posts or (dash and feed not in posts[post]):
            raise BadApproval(f"“{item[:20]}” is not a post in the preview")
        dropped.update((post, p) for p in ([feed] if dash else posts[post]))
    return dropped


def left_out(comments, owner, token, batches):
    """Every post Hank named after "drop" in any /approve line with this preview's code: older, edited and
    unreadable lines count too. A line with another code, or without one, never counts."""
    posts, found = {day["id"]: day["platforms"] for batch in batches for day in batch["days"]}, set()
    for line in approve_lines(comments, owner):
        if named_code(line) != token:
            continue
        _, _, named = line["body"].lower().partition("drop")
        for post, dash, code in re.findall(r"\b([ae]\d+)\b(-?)(\w*)", named):
            feeds = posts.get(post.upper(), [])
            found.update((post.upper(), p) for p in feeds if not dash or p == CODES.get(code))
    return found


def upload_key(brand, day):
    """One upload per post number and approved photo. A photo approved again after a change gets a new address."""
    source = day["photo"]["source"]
    return "/".join(map(str, (brand, day["time"][:10], day["photo"]["sha"], source.get("project_id"), source.get("version"))))


def origin(source, media):
    """What the ledger keeps about a post's photo: enough to ask for its permission again."""
    return dict(media=media, project=source.get("project_id"), photo=photo_ref(source), version=source.get("version"))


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
    gbp_count(date): posts the Google location already has that day. Each post is claimed in the
    ledger before it is sent, so an unknown outcome is never sent twice.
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
            if (day["id"], platform) in dropped:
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
                    settle(key, day, "held", reason="the photo or its permission was withdrawn or changed")
                continue
            # The address is unique, which is how the sweep finds the scheduled posts later, even after
            # Hank edits or moves them in Blotato.
            pixels = upload_key(brand, day)
            if pixels not in uploads:
                media = api.upload(photo(day["photo"]["sha"]))
                uploads[pixels] = media
                # Never thrown away: a copy of the post can wait in the calendar long after its slot is reopened.
                store.data["ties"][media] = dict(origin(source, media), slot=slot, due=day["time"])
                store.save()
            media = uploads[pixels]
            about = origin(source, media)
        for key, platform in ready:
            if due - clock() < LEAD:  # the upload or an earlier post took too long
                settle(key, day, "missed")
                continue
            about["to"] = place(batch["destinations"][platform])
            body = post_body(batch, day, platform, media)
            store.data["made"]["posts"][key] = body["post"]["content"]["text"]  # its calendar ID is looked up next
            settle(key, day, "uncertain", **about)
            try:
                result = api.post("/posts", body)
            except RemoteError as exc:
                if exc.status == 429:  # a documented refusal: nothing was created
                    del posts[key]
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
            store.data["posts"].setdefault(key, {"status": "missed", "due": day["time"]})
    store.save()
