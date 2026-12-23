"""Daily: a job that lost its permission label loses its posts still waiting in Blotato's calendar."""

from datetime import datetime
from urllib.parse import quote

from .api import RemoteError, pages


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
    """Delete withdrawn posts. Returns (email lines, finished).

    permitted(project) is "ok", "held" (the label is gone, or the job is) or "retry" (CompanyCam gave
    no answer: nothing is deleted on a guess, and the sweep runs again next cycle).

    Blotato returns no schedule ID when a post is created, so a post is found by its photo. That
    address belongs to one post number of ours, so a post Hank moved, reworded or copied is still
    found. Stay Eden posts carry no CompanyCam job and are never looked at. The caller saves the new
    statuses together with the email that reports them.
    """
    calendar = waiting(api)
    rows = {
        key: row for key, row in store.data["posts"].items()
        if row.get("project") and row.get("media") and (
            row["media"] in calendar
            or (row["status"] in ("scheduled", "uncertain") and datetime.fromisoformat(row["due"]) > now)
        )
    }
    verdicts = {job: permitted(job) for job in sorted({row["project"] for row in rows.values()})}
    withdrawn = {key: row for key, row in rows.items() if verdicts[row["project"]] == "held"}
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
        _, date, platform = key.split("/")
        label = f"{date} · {platform} · CompanyCam job {row['project']}"
        if platform in left.get(row["media"], {}).values():
            finished = False
            lines.append(f"NOT DELETED, delete it in Blotato's calendar now: {label}")
        elif platform in calendar.get(row["media"], {}).values():
            row["status"] = "withdrawn"
            lines.append(f"Deleted: {label}")
        elif row["status"] in ("scheduled", "uncertain"):
            # Hank removed it or changed its photo, or it has gone out.
            answer = outcome(api, row)
            if answer == "published":
                row["status"] = "published"
                lines.append(f"ALREADY PUBLISHED, remove it on the platform: {label}")
            elif answer in ("scheduled", "unknown"):
                finished = False
                lines.append(f"NOT FOUND, check Blotato's calendar for this post: {label}")
            else:
                row["status"] = "withdrawn"
                lines.append(f"No longer in Blotato's calendar: {label}")
    if finished and media & left.keys():
        finished = False
        lines.append("NOT DELETED: a copy of a withdrawn photo is still in Blotato's calendar. Delete it there now.")
    return lines, finished
