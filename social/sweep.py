"""Every cycle: a photo that lost its permission, or that Hank removed, loses its posts in Blotato's calendar."""

from datetime import date as day
from datetime import datetime, timedelta
from urllib.parse import quote

from .api import RemoteError, pages
from .media import photo_ref
from .planner import CT, PREFIX

DAY = timedelta(days=1)


class WhichWeek(Exception):
    """A post number that is in two weeks."""


def waiting(api):
    """{media address: {schedule ID: platform}} for everything not yet published."""
    found = {}
    for item in pages(api.get, "/schedules"):
        draft = item.get("draft") or {}
        content = draft.get("content") or {}
        urls = list(content.get("mediaUrls") or [])
        for extra in content.get("additionalPosts") or []:
            urls += extra.get("mediaUrls") or []
        for url in urls:
            found.setdefault(url, {})[item["id"]] = (draft.get("target") or {}).get("targetType")
    return found


def outcome(api, row):
    """What Blotato says about a submission that is not in its calendar."""
    if not row.get("id"):
        return "unknown"
    try:
        return api.get("/posts/" + quote(row["id"], safe=""))["status"]
    except RemoteError:
        return "unknown"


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

    def open_row(row):
        gone = row.get("photo") in removed
        if not row.get("media") or not (gone or row.get("project")):
            return False
        recent = gone or datetime.fromisoformat(row["due"]) > now - DAY
        return row["media"] in calendar or (row["status"] in ("scheduled", "uncertain") and recent)

    rows = {key: row for key, row in store.data["posts"].items() if open_row(row)}
    jobs = sorted({row["project"] for row in rows.values() if row.get("photo") not in removed})
    verdicts = {job: permitted(job) for job in jobs}
    withdrawn = {
        key: row for key, row in rows.items()
        if row.get("photo") in removed or verdicts[row["project"]] == "held"
    }
    finished = "retry" not in verdicts.values()
    media = {row["media"] for row in withdrawn.values()}
    doomed = sorted({i for url in media for i in calendar.get(url, ())})
    for schedule_id in doomed:
        try:
            api.delete("/schedules/" + quote(schedule_id, safe=""))
        except RemoteError:
            pass  # the second look below decides, not this answer
    left = waiting(api) if doomed else {}

    lines = []
    for key, row in sorted(withdrawn.items()):
        brand, date, platform = key.split("/")
        label = f"{date} · {platform} · " + (f"CompanyCam job {row['project']}" if row.get("project") else brand)
        if platform in left.get(row["media"], {}).values():
            finished = False
            lines.append(f"NOT DELETED, delete it in Blotato's calendar now: {label}")
        elif platform in calendar.get(row["media"], {}).values():
            row["status"] = "withdrawn"
            lines.append(f"Deleted: {label}")
        elif row["status"] in ("scheduled", "uncertain"):
            # Hank removed it or changed its photo, or it has gone out.
            answer, due = outcome(api, row), datetime.fromisoformat(row["due"])
            unclear = answer in ("scheduled", "unknown")
            if answer == "published":
                row["status"] = "published"
                lines.append(f"ALREADY PUBLISHED, remove it on the platform: {label}")
            elif answer != "failed" and (due <= now - DAY if unclear else due <= now):
                row["status"] = "withdrawn"
                lines.append(f"MAY BE PUBLISHED, look for it on the platform: {label}")
            elif unclear:
                finished = False
                lines.append(f"NOT FOUND, check Blotato's calendar for this post: {label}")
            else:
                row["status"] = "withdrawn"
                lines.append(f"No longer in Blotato's calendar: {label}")
    if finished and media & left.keys():
        finished = False
        lines.append("NOT DELETED: a copy of a withdrawn photo is still in Blotato's calendar. Delete it there now.")
    return lines, finished


def find_photos(data, what, week, today):
    """The photos Hank means: a post number from a preview (A4, E2), or a CompanyCam job number (all its photos)."""
    known = []  # (week, post number, job, photo)
    for key, row in data["posts"].items():
        if row.get("photo"):
            brand, date, _ = key.split("/")
            date = day.fromisoformat(date)
            monday = (date - timedelta(days=date.weekday())).isoformat()
            known.append((monday, f"{PREFIX[brand]}{date.weekday() + 1}", row.get("project"), row["photo"]))
    for draft in data["drafts"].values():
        for slot in draft.get("batch", {}).get("days", []):
            if slot["photo"]:
                source = slot["photo"]["source"]
                known.append((draft["batch"]["week"], slot["id"], source.get("project_id"), photo_ref(source)))
    if what.isdecimal():
        return {photo for _, _, job, photo in known if job == what}
    hits = [
        (monday, photo) for monday, post, _, photo in known
        if post == what.upper() and (monday == week if week else day.fromisoformat(monday) + 7 * DAY > today)
    ]
    weeks = sorted({monday for monday, _ in hits})
    if len(weeks) > 1:
        raise WhichWeek("That number is in two weeks. Add one of: " + ", ".join(f"--week {w}" for w in weeks))
    return {photo for _, photo in hits}


def remove(store, api, now, what, week=None):
    """Take a photo's posts out of Blotato's calendar now, and never use the photo again.

    Returns (lines, finished), or None when no such photo is known. The decision is saved first, so
    whatever fails here is finished by the next cycle.
    """
    photos = find_photos(store.data, what, week, now.astimezone(CT).date())
    if not photos:
        return None
    store.data["removed"] = sorted(photos | set(store.data["removed"]))
    store.save()
    lines, finished = sweep(store, api, now, lambda _: "ok")
    store.save()
    return lines, finished
