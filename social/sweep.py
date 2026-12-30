"""Take posts out of Blotato's calendar, and tell Hank to look there himself.

The Mini never says that the calendar is empty or that a photo is gone. Its one message says what it deleted, and lists
every post that Blotato still shows at the moment the message is sent.
"""

from collections import namedtuple
from datetime import datetime, timedelta
from urllib.parse import quote

from .api import RemoteError, pages
from .planner import BRANDS, CT, LABELS, account, named

DAY = timedelta(days=1)
OPEN = ("scheduled", "uncertain")
CLI = ".venv/bin/python -m social.cli"
LOOK = "Open Blotato's calendar and check both brands"
UNFINISHED = f"The Mini could not finish. {LOOK}."
Waiting = namedtuple("Waiting", "id platform place time urls text")


BY_ID = "One photo can always be named by its number in CompanyCam: remove photo 12345"


class Unclear(Exception):
    """What Hank typed does not name exactly one thing. The text says what to type instead."""


def waiting(api):
    """Every post in Blotato that is not yet published."""
    found = []
    for item in pages(api.get, "/schedules"):
        draft = item.get("draft") or {}
        content, target = draft.get("content") or {}, draft.get("target") or {}
        urls = set(content.get("mediaUrls") or [])
        for extra in content.get("additionalPosts") or []:
            urls |= set(extra.get("mediaUrls") or [])
        target["accountId"] = draft.get("accountId") or (item.get("account") or {}).get("id")
        found.append(Waiting(item["id"], target.get("targetType"), account(target.get("targetType"), target),
                             item.get("scheduledAt"), urls, content.get("text") or ""))
    return found


def today(now, what):
    """The key of something that is told once a day."""
    return f"{now.astimezone(CT).date()}/{what}"


def past(stamp, limit):
    return datetime.fromisoformat(stamp) <= limit


def same_time(one, other):
    return bool(one and other) and datetime.fromisoformat(one) == datetime.fromisoformat(other)


def clock_time(stamp):
    return f"{datetime.fromisoformat(stamp).astimezone(CT):%a %b %d, %I:%M %p} CT"


def matches(row, post):
    """Same account, time and words as a post the Mini made: then it is the Mini's own, also a second one."""
    return bool(row.get("text")) and post.place == row["to"] and same_time(post.time, row["due"]) and (
        post.text.split() == row["text"].split())


def monday(stamp):
    return (day := datetime.fromisoformat(stamp).astimezone(CT).date()) - timedelta(days=day.weekday())


def had(posts, to, week):
    """The words and photos an account gets in the week of this Monday. A post counts where it is now, also if Hank moved it."""
    return {row.get(part) for row in posts.values() if row.get("to") == to
            and monday(row.get("time") or row["due"]) == week for part in ("text", "photo", "sha")}


def claim(data, calendar):
    """Save Blotato's own ID of each post the Mini made, which only the calendar shows, and its time: Hank can move it. A
    post that is found there arrived, also if the reply was lost."""
    times = {w.id: w.time for w in calendar}
    for row in data["posts"].values():
        found = [w.id for w in calendar if matches(row, w)]
        if found and row["status"] in OPEN and row.get("schedule") not in times:
            row.update(schedule=found[0], status="scheduled")
        row["time"] = times.get(row.get("schedule")) or row.get("time") or row["due"]


def take_down(store, api, calendar, doomed, now):
    """Delete these waiting posts. Returns the calendar as it is afterwards. A refused delete is tried in every cycle. Hank
    hears of it at once, and then once a day for each post, whatever was closed or withdrawn before."""
    if not doomed:
        return calendar
    check, mailed = store.data["check"], store.data["mailed"]
    rows = {row.get("schedule"): row for row in store.data["posts"].values()}
    for post in doomed:
        try:
            api.delete("/schedules/" + quote(post.id, safe=""))
        except RemoteError:
            continue
        check["deleted"].append(post.id)
        if post.id in rows:
            rows[post.id]["deleted"] = True
    store.save()  # before the second look, which can fail
    calendar = waiting(api)
    for i in sorted({post.id for post in doomed} & {w.id for w in calendar}):
        if (once := today(now, "refused/" + i)) not in mailed:
            mailed[once] = True
            check["refused"].append(i)
    return calendar


def sweep(store, api, now, permitted):
    """Delete every waiting post with a withdrawn photo. Returns (photos nobody could check, the calendar afterwards).

    permitted(tie) asks about the photo behind an address: "ok", "held" (withdrawn, moved, changed or not
    found) or "retry" (CompanyCam gave no answer: nothing is deleted on a guess, and the next cycle asks again).
    Photos Hank removed himself need no answer from CompanyCam. Stay Eden's own photos are only looked at then.

    A post is found by its photo's address, which belongs to one post number of ours, so one that Hank moved, reworded or
    copied is found too, on any feed, or as `matches` knows it. One of the last day counts too, so that Hank hears of it.
    A withdrawn post is open work again whenever one that matches it waits: the first delete can have been refused.
    """
    data, removed = store.data, store.data["removed"]
    posts, ties, check, withdrawn = data["posts"], data["ties"], data["check"], data["withdrawn"]
    calendar = waiting(api)
    claim(data, calendar)
    # Just removed by Hank, or never finished: their earlier posts are all named, whatever their age.
    again = {photo for photo, tie in withdrawn.items() if "waited" not in tie}
    asked = {url for w in calendar for url in w.urls} | {
        row["media"] for row in posts.values() if row.get("media")
        and (row["photo"] in again or row["status"] in OPEN and not past(row["time"], now - DAY)
                                    or row["status"] == "withdrawn" and any(matches(row, w) for w in calendar))}
    verdicts = {media: "held" if tie["photo"] in removed else permitted(tie) for media, tie in ties.items()
                if media in asked and (tie["photo"] in removed or tie["project"])}
    held = {media: ties[media] for media, verdict in verdicts.items() if verdict == "held"}
    names = {name(tie["photo"], tie["project"]) for tie in held.values()}
    if fresh := {tie["photo"]: dict(tie) for tie in held.values() if tie["photo"] not in withdrawn}:
        check["photos"] = sorted(names.union(check["photos"]))
        withdrawn.update(fresh)

    sent = [row for row in posts.values() if row.get("media") in held and row["status"] in (*OPEN, "withdrawn")]
    doomed = [w for w in calendar if w.urls & held.keys() or any(matches(row, w) for row in sent)]
    calendar = take_down(store, api, calendar, doomed, now)
    here = {w.id for w in calendar}
    for key, row in sorted(posts.items()):
        if row.get("media") not in held and row.get("schedule") not in {w.id for w in doomed}:
            continue
        if row.get("schedule") in here or row["status"] not in (*OPEN, "withdrawn"):
            continue  # still waiting, so tried again and listed; or it never reached Blotato
        if not row.get("deleted") and (row["status"] in OPEN or row["photo"] in again):
            check["public"].append(f"{named(key)} · {LABELS[key.split('/')[2]]} · {clock_time(row['time'])}")
        row["status"] = "withdrawn"
    if check["deleted"] or check["refused"] or check["public"]:
        check["photos"] = sorted(names.union(check["photos"]))
    for tie in withdrawn.values():  # the daily reminder ends when all of these are gone
        tie.setdefault("waited", [w.id for w in calendar if w.urls])
    return sorted({name(ties[m]["photo"], ties[m]["project"]) for m, v in verdicts.items() if v == "retry"}), calendar


def message(store, api):
    """The one message after a closing or a withdrawal, from the calendar as it is now, sent or printed at once. None: it
    could not be read. Nothing about the calendar is saved for later: only what was deleted, and why."""
    data = store.data
    try:
        calendar = waiting(api)
    except Exception:  # noqa: BLE001 - whatever failed, only the calendar itself can answer
        return None
    check, here = data["check"], {w.id for w in calendar}
    count, stuck = len(set(check["deleted"]) - here), here.intersection(check["refused"])
    text = [f"Deleted {count} post{'s' * (count != 1)}. " + f"Now o{LOOK[1:]}: https://my.blotato.com"]
    if stuck:
        text.append(f"Blotato did not delete {len(stuck)}, marked below. The Mini tries again every 15 minutes: do not wait for it.")
    if check["unsent"]:
        text.append("The Mini was updated. These older emails were not sent, because they may be out of date:\n"
                    + "\n".join("  " + subject for subject in check["unsent"]))
    for issue in check["weeks"]:
        text.append(f"The issue for the week of {issue} was closed. Its approval schedules nothing more, even if the issue "
                    "is reopened. For another preview, if you have not asked for one yet, run this on the Mini:\n"
                    f"{CLI} new-preview --week {issue.split(' · ')[0]}")
    if check["photos"]:
        text.append("Withdrawn, or changed in CompanyCam after you approved it:\n"
                    + "\n".join("  " + photo for photo in few(check["photos"])))
    if check["public"]:
        text.append("The Mini cannot tell what became of these posts with it. They may be public. Look on the platform, and "
                    "take down there what you find:\n" + "\n".join("  " + line for line in check["public"]))
    everything = check["weeks"] or check["unsent"]
    if posts := [w for w in calendar if w.urls or everything]:
        text.append(("Blotato still shows these posts" if everything else
                     "Blotato still shows these posts with a photo, and any of them may carry the withdrawn one")
                    + ". They go out unless you delete them:\n" + "\n".join(listed(data, posts, stuck)))
    text.append("The Mini can miss a post or a copy. Go by the calendar and the public profiles, not by this message."
                + (" The Mini emails it once a day until every photo post that waited at the withdrawal is gone."
                   if check["photos"] else ""))
    return "\n\n".join(text)


def told(store, now):
    """The message went out."""
    data = store.data
    if data["check"]["photos"]:
        data["mailed"][today(now, "photos")] = True
    data["mailed"].pop(today(now, "look"), None)  # the next time Blotato does not answer is news
    data["check"] = {part: [] for part in data["check"]}
    store.save()


def listed(data, posts, stuck=()):
    """One line for each post: time, account, feed, whether it has a photo, first words. The account is the ID in
    Blotato's own entry. It is shown as a brand only if Blotato itself reported that ID under the brand's name."""
    return [
        "  " + " · ".join([
            clock_time(w.time) if w.time else "no time", BRANDS.get(data["places"].get(w.place)) or f"account {w.place.split()[-1]}",
            LABELS.get(w.platform, str(w.platform)), "photo" if w.urls else "no photo",
            " ".join(w.text.split())[:60] or "no words"]) + " · COULD NOT DELETE" * (w.id in stuck)
        for w in sorted(posts, key=lambda w: w.time or "")
    ]


def find_photos(data, what, post=None, filed=()):
    """{photo: job} of the photos Hank means: a CompanyCam job number (every photo, known here or not), or a preview's code
    and a number.

    Every preview keeps the photo it showed under each number, so a code and a number never change
    meaning. A number alone is accepted only while it has meant one photo in every preview there is.
    filed: every photo CompanyCam has under that job now. One can be missing here, or moved there after its approval.
    "photo" and its number or file name needs no ledger: filed is then the photo itself, as it was found.
    """
    previews = data["previews"]
    if what == "photo":
        if filed:
            return filed
        raise Unclear(f"Photo “{post}” was not found, or CompanyCam did not answer. Use the number at the end of the "
                      "photo's address in CompanyCam.")
    if post is None and what.isdecimal():
        known = [(p["photo"], p["project"]) for preview in previews for p in preview.get("photos", {}).values()]
        known += [(row["photo"], row["project"]) for row in data["posts"].values() if row.get("photo")]
        if photos := dict.fromkeys(filed, what) | {photo: job for photo, job in known if job == what or photo in filed}:
            return photos
        raise Unclear(f"No photo is known from CompanyCam job {what}. {BY_ID}")
    code, number = (what.lower(), post.upper()) if post else (None, what.upper())
    hits = [(preview, preview["photos"][number]) for preview in previews if number in preview.get("photos", {})]
    photos = {shown["photo"]: shown["project"] for preview, shown in hits if code in (None, preview["code"])}
    if len(photos) == 1:
        return photos
    if not hits:
        raise Unclear(f"No photo is known for “{number}”. Use a CompanyCam job number, or a preview's code and a post "
                      f"number. {BY_ID}")
    raise Unclear("\n".join(
        [f"{number} is a different photo in each preview. Use one of these:" if code is None
         else f"The preview {code} has no photo at {number}. These previews do:"]
        + [f"  remove {preview['code']} {number}    week of {preview['week']} · {name(shown['photo'], shown['project'])}"
           for preview, shown in hits[-8:]] + [BY_ID]
    ))


def few(photos):
    """A whole job can have hundreds."""
    return photos[:20] + [f"and {len(photos) - 20} more"] * (len(photos) > 20)


def name(photo, job):
    origin, ref = photo.split("/", 1)
    if origin != "companycam":
        return "Stay Eden photo " + ref.split("/")[-1]
    return f"CompanyCam photo {ref}" + (f" from job {job}" if job else "")


def remove(store, api, now, photos):
    """Take these photos' posts out of Blotato's calendar now, and never use the photos again.

    The decision is saved first, so whatever fails here is finished by the next cycle.
    """
    data = store.data
    data["removed"] = sorted(photos.keys() | set(data["removed"]))
    data["withdrawn"].update({photo: dict(photo=photo, project=job) for photo, job in photos.items()})
    data["check"]["photos"] = sorted({*data["check"]["photos"], *(name(*photo) for photo in photos.items())})
    store.save()
    sweep(store, api, now, lambda _: "ok")
    store.save()
