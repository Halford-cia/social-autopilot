"""Every cycle: a photo that lost its permission, or that Hank removed, loses its posts in Blotato's calendar."""

from collections import namedtuple
from datetime import datetime, timedelta
from urllib.parse import quote

from .api import RemoteError, pages
from .media import photo_ref
from .planner import CT, LABELS

DAY, SOON = timedelta(days=1), timedelta(minutes=15)
OPEN = ("scheduled", "uncertain")
Waiting = namedtuple("Waiting", "id platform time urls text")


class Unclear(Exception):
    """What Hank typed does not name exactly one thing. The text says what to type instead."""


def waiting(api):
    """Every post in Blotato that is not yet published."""
    found = []
    for item in pages(api.get, "/schedules"):
        draft = item.get("draft") or {}
        content = draft.get("content") or {}
        urls = set(content.get("mediaUrls") or [])
        for extra in content.get("additionalPosts") or []:
            urls |= set(extra.get("mediaUrls") or [])
        platform = (draft.get("target") or {}).get("targetType")
        found.append(Waiting(item["id"], platform, item.get("scheduledAt"), urls, content.get("text") or ""))
    return found


def outcome(api, row):
    """What Blotato says about the post the Mini made itself, whatever copies of it exist."""
    if not row.get("id"):
        return "unknown"
    try:
        return api.get("/posts/" + quote(row["id"], safe="")).get("status") or "unknown"
    except Exception:  # noqa: BLE001 - no answer here may ever stop a delete
        return "unknown"


def past(stamp, limit):
    return datetime.fromisoformat(stamp) <= limit


def observe(row, here, now):
    """Remember when each post with this photo was last due: Hank can move or copy them in Blotato.

    row["seen"] is {schedule ID: time}, and starts as the approved slot under no ID. An entry that is
    no longer in the calendar stays only if its time has come: it probably went out. One that left
    the calendar before its time was deleted or moved.
    """
    seen = row.get("seen", {"": row["due"]})
    row["seen"] = {i: t for i, t in seen.items() if i not in here and past(t, now)} | here


def sweep(store, api, now, permitted):
    """Delete withdrawn posts. Returns (lines for Hank, finished).

    permitted(project) is "ok", "held" (the label is gone, or the job is) or "retry" (CompanyCam gave
    no answer: nothing is deleted on a guess, and the next cycle asks again). Photos Hank removed
    himself need no answer from CompanyCam.

    Blotato returns no schedule ID when a post is created, so a post is found by its photo. That
    address belongs to one post number of ours, so a post Hank moved, reworded or copied is still
    found. Stay Eden posts carry no CompanyCam job and are looked at only when Hank removed the photo.
    A post that went out within the last day is still looked at, so that Hank hears about it.
    """
    calendar, removed = waiting(api), set(store.data["removed"])

    def here(items, key, row):
        return {w.id: w.time or row["due"] for w in items if row["media"] in w.urls and w.platform == key.split("/")[2]}

    rows = {}
    for key, row in store.data["posts"].items():
        if not row.get("media"):
            continue
        listed = here(calendar, key, row)
        observe(row, listed, now)
        gone = row["photo"] in removed
        recent = gone or not all(past(t, now - DAY) for t in [row["due"], *row["seen"].values()])
        unsettled = row["status"] in OPEN or row["seen"].keys() - listed.keys()
        if (gone or row.get("project")) and (any(row["media"] in w.urls for w in calendar) or (unsettled and recent)):
            rows[key] = row
    verdicts = {job: permitted(job) for job in sorted({r["project"] for r in rows.values() if r["photo"] not in removed})}
    withdrawn = {k: r for k, r in sorted(rows.items()) if r["photo"] in removed or verdicts[r["project"]] == "held"}
    finished = "retry" not in verdicts.values()

    media = {row["media"] for row in withdrawn.values()}
    doomed = [w for w in calendar if w.urls & media]
    # Asked before the delete: afterwards Blotato no longer knows a post that was still waiting.
    answers = {key: outcome(api, row) for key, row in withdrawn.items()}
    failed = set()
    for item in doomed:
        try:
            api.delete("/schedules/" + quote(item.id, safe=""))
        except RemoteError:
            failed.add(item.id)  # the second look below decides, not this answer
    left = waiting(api) if doomed else []

    lines = []
    for key, row in withdrawn.items():
        day, platform = key.split("/")[1:]
        label = f"{day} · {platform} · " + (f"CompanyCam job {row['project']}" if row.get("project") else "Stay Eden")
        listed, kept, answer = here(calendar, key, row), here(left, key, row), answers[key]
        # Its time came during this check: it left the calendar, but not because of the delete.
        slipped = {i for i in listed.keys() & failed - kept.keys() if past(listed[i], now + SOON)}
        if slipped:
            answer = outcome(api, row)
        went = slipped | (row["seen"].keys() - listed.keys())
        if answer == "scheduled" and listed.keys() - slipped:
            went = slipped  # the Mini's own post was moved, and is one of those just deleted
        if kept:
            finished = False
            lines.append(f"NOT DELETED, delete it in Blotato's calendar now: {label}")
        elif listed.keys() - slipped:
            lines.append(f"Deleted: {label}")

        if not went and row["status"] not in OPEN:
            continue
        lost = answer in ("scheduled", "unknown")
        if answer == "published":
            lines.append(f"ALREADY PUBLISHED, remove it on the platform: {label}")
            row["status"] = "published"
        elif answer != "failed" and (went or (lost and not listed and past(row["due"], now))):
            lines.append(f"MAY BE PUBLISHED, look for it on the platform: {label}")
            if not all(past(t, now - DAY) for t in [row["due"], *row["seen"].values()]):
                continue  # asked again in every cycle for a day: Blotato may still say what happened
            row["status"] = "withdrawn"
        elif listed:
            if kept:
                continue
            row["status"] = "withdrawn"
        elif lost:
            finished = False
            lines.append(f"NOT FOUND, check Blotato's calendar for this post: {label}")
            continue
        else:
            row["status"] = "withdrawn"
            lines.append(f"No longer in Blotato's calendar: {label}")
        row["seen"] = kept  # settled: nothing that went out is reported twice
    if finished and any(w.urls & media for w in left):
        finished = False
        lines.append("NOT DELETED: a copy of a withdrawn photo is still in Blotato's calendar. Delete it there now.")
    return lines, finished


def strangers(store, api):
    """Waiting posts the ledger does not know: made by hand, or after the backup it was restored from."""
    rows = store.data["posts"].items()
    media = {row.get("media") for _, row in rows}
    texts = {(key.split("/")[2], datetime.fromisoformat(row["due"])) for key, row in rows
             if row["status"] in OPEN and not row.get("media")}
    lines = []
    for w in waiting(api):
        when = datetime.fromisoformat(w.time).astimezone(CT) if w.time else None
        if not (w.urls & media if w.urls else (w.platform, when) in texts):
            stamp = f"{when:%a %b %d, %I:%M %p} CT" if when else "no time"
            lines.append(f"  {stamp} · {LABELS.get(w.platform, w.platform)} · {w.text[:60]}")
    return lines


def find_photos(data, what, post=None):
    """The photos Hank means: a CompanyCam job number (all its photos), or a preview's code and a post number.

    Every preview keeps the photo it showed under each number, so a code and a number never change
    meaning. A number alone is accepted only while it has meant one photo in every preview there is.
    """
    previews = data["previews"]
    if post is None and what.isdecimal():
        known = [(p["photo"], p["project"]) for preview in previews for p in preview.get("photos", {}).values()]
        known += [(row["photo"], row["project"]) for row in data["posts"].values() if row.get("photo")]
        for draft in data["drafts"].values():
            sources = [d["photo"]["source"] for d in draft.get("batch", {}).get("days", []) if d["photo"]]
            known += [(photo_ref(s), s.get("project_id")) for s in sources]
        if photos := {photo for photo, job in known if job == what}:
            return photos
        raise Unclear(f"No photo is known from CompanyCam job {what}.")
    code, number = (what.lower(), post.upper()) if post else (None, what.upper())
    hits = [(preview, preview["photos"][number]) for preview in previews if number in preview.get("photos", {})]
    photos = {shown["photo"] for preview, shown in hits if code in (None, preview["code"])}
    if len(photos) == 1:
        return photos
    if not hits:
        raise Unclear(f"No photo is known for “{number}”. Use a CompanyCam job number, or a preview's code and a post number.")
    raise Unclear("\n".join(
        [f"{number} is a different photo in each preview. Use one of these:" if code is None
         else f"The preview {code} has no photo at {number}. These previews do:"]
        + [f"  remove {preview['code']} {number}    week of {preview['week']} · {name(shown['photo'], shown['project'])}"
           for preview, shown in hits[-8:]]
    ))


def name(photo, job):
    origin, ref = photo.split("/", 1)
    if origin != "companycam":
        return "Stay Eden photo " + ref.split("/")[-1]
    return f"CompanyCam photo {ref}" + (f" from job {job}" if job else "")


def describe(data, photos, now):
    """What `remove` is about to do, from the ledger: it needs no answer from anyone."""
    lines = []
    shown = [p for preview in data["previews"] for p in preview.get("photos", {}).values()] + list(data["posts"].values())
    for photo in sorted(photos):
        job = next((p["project"] for p in shown if p.get("photo") == photo), None)
        lines.append(f"Photo: {name(photo, job)}")
        times = sorted(
            (datetime.fromisoformat(t).astimezone(CT), key.split("/")[2]) for key, row in data["posts"].items()
            if row.get("photo") == photo and row["status"] in OPEN for t in row.get("seen", {"": row["due"]}).values()
        )
        for when, platform in times:
            does = "will be deleted" if when > now else "its time has passed: remove it on the platform yourself"
            lines.append(f"  {when:%a %b %d, %I:%M %p} CT · {LABELS[platform]} · {does}")
        if not times:
            lines.append("  no post with it is known to be in Blotato")
    return lines


def remove(store, api, now, photos):
    """Take these photos' posts out of Blotato's calendar now, and never use the photos again.

    The decision is saved first, so whatever fails here is finished by the next cycle.
    """
    store.data["removed"] = sorted(photos | set(store.data["removed"]))
    store.save()
    lines, finished = sweep(store, api, now, lambda _: "ok")
    store.save()
    return lines, finished
