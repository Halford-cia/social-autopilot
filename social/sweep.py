"""Take posts out of Blotato's calendar, and tell Hank to look there himself.

The Mini never says that the calendar is empty or that a photo is gone. Its one message says what it deleted, and lists
every post that Blotato still shows at the moment the message is sent.
"""

from collections import defaultdict, namedtuple
from datetime import datetime, timedelta
from urllib.parse import quote

from .api import RemoteError, pages
from .media import photo_ref
from .planner import BRANDS, CT, LABELS, account, caption, named

DAY = timedelta(days=1)
# A slot closer than this is not scheduled: Blotato needs a time that is still in the future.
LEAD = timedelta(minutes=5)
# One answer of the calendar can be old. What it shows or no longer shows against earlier answers counts after this time.
SURE = timedelta(hours=1)
# A post this close to its time does not wait for another check of its photo.
SOON = timedelta(hours=1)
OPEN = ("scheduled", "uncertain")
OWN = (*OPEN, "withdrawn")
CLI = ".venv/bin/python -m social.cli"
LOOK = "Open Blotato's calendar and check both brands"
UNFINISHED = f"The Mini could not finish. {LOOK}."
Waiting = namedtuple("Waiting", "id platform place time urls text")


BY_ID = "One photo can always be named by its number in CompanyCam: remove photo 12345"


class Unclear(Exception):
    """What Hank typed does not name exactly one thing. The text says what to type instead."""


class Incomplete(RemoteError):
    """Blotato's list ended before its own count, or an entry came without its details. found: what it did show."""

    def __init__(self, found):
        super().__init__()
        self.found = found


def waiting(api):
    """Every post in Blotato that is not yet published, or `Incomplete`."""
    found, seen, count = [], 0, None

    def get(path, **params):
        nonlocal count
        count = (page := api.get(path, **params)).get("count")
        return page

    for item in pages(get, "/schedules"):
        seen += 1
        draft = item.get("draft") or {}
        content, target = draft.get("content") or {}, dict(draft.get("target") or {})
        if not (item.get("scheduledAt") and content and target.get("targetType")):
            continue
        urls = set(content.get("mediaUrls") or [])
        for extra in content.get("additionalPosts") or []:
            urls |= set(extra.get("mediaUrls") or [])
        target["accountId"] = draft.get("accountId") or (item.get("account") or {}).get("id")
        found.append(Waiting(item["id"], target.get("targetType"), account(target.get("targetType"), target),
                             item["scheduledAt"], urls, content.get("text") or ""))
    if len(found) < seen or str(count).isdecimal() and seen < int(count):
        raise Incomplete(found)
    return found


def read(store, api, clock):
    """How the calendar is read whenever something is decided from it: the ledger then knows each post as it is now.

    A post whose delete Blotato confirmed cannot wait there. If one is shown again it is deleted and the calendar read once
    more. If it is still there, the answer is old or the delete did not hold: that is a "conflict", nothing is learned from
    this answer, and nothing is scheduled on it. A post deleted while the pages came in is no such case."""
    data, before = store.data, set(store.data["erased"])
    calendar = waiting(api)
    if back := [w for w in calendar if w.id in before]:
        for post in back:
            delete(api, post.id)
        calendar = waiting(api)
    calendar = [w for w in calendar if w.id in before or w.id not in data["erased"]]
    if any(w.id in before for w in calendar):
        data["conflict"] = data["conflict"] or clock().isoformat()
    else:
        data["conflict"] = ""
        claim(data, calendar, clock())
    store.save()
    return calendar


def today(now, what):
    """The key of something that is told once a day."""
    return f"{now.astimezone(CT).date()}/{what}"


def past(stamp, limit):
    return datetime.fromisoformat(stamp) <= limit


def clock_time(stamp):
    return f"{datetime.fromisoformat(stamp).astimezone(CT):%a %b %d, %I:%M %p} CT"


def words(what):
    return " ".join((what or "").split())


def when(post):
    return datetime.fromisoformat(post.time)


def looks(to, time, text):
    """Account, time and words: how a post is compared. Whether it has a photo is compared in `alike`."""
    return to, datetime.fromisoformat(time), words(text)


def origin(photo, media):
    """What the ledger keeps about a post's photo: enough to ask for its permission again, and to know the picture."""
    source = photo["source"]
    return dict(media=media, sha=photo["sha"], project=source.get("project_id"), photo=photo_ref(source), version=source.get("version"))


def slot(batch, day, platform):
    """A post of a preview, as the ledger would keep it."""
    return dict(to=account(platform, batch["destinations"][platform]), time=day["time"],
                text=caption(batch["brand"], day, platform)) | (origin(day["photo"], True) if day["photo"] else {})


def known(data):
    """What a post in the calendar is compared with, afresh each time: every post of the Mini as it is now, and every place
    of a preview where the Mini has none. {looks: [(key, what is known)]}"""
    found, posts = defaultdict(list), data["posts"]
    for key, row in posts.items():
        if row["status"] in OWN and row.get("text"):
            found[looks(row["to"], row["time"], row["text"])].append((key, row))
    for draft in data["drafts"].values():
        for day in draft["batch"]["days"] if "batch" in draft else ():
            for platform in day["platforms"]:
                key = f"{draft['batch']['brand']}/{day['time'][:10]}/{platform}"
                if posts.get(key, {}).get("status") not in OWN:
                    what = slot(draft["batch"], day, platform)
                    found[looks(what["to"], what["time"], what["text"])].append(
                        (key, what | ({"stopped": draft["stopped"]} if "stopped" in draft else {})))
    return found


def alike(index, post):
    """Same account, time and words right now, and a photo if that has one. Anything else is never deleted for its looks."""
    return [(key, what) for key, what in index.get(looks(post.place, post.time, post.text), ())
            if bool(what.get("media")) == bool(post.urls)]


def pictures(data, index, post):
    """The photos a post carries: by the address the Mini gave them, or because it is like one of the posts in `known`."""
    return [data["ties"][url] for url in sorted(post.urls & data["ties"].keys())] + [
        what for _, what in alike(index, post) if what.get("photo")]


def doubles(data, calendar):
    """(key, posts) for each slot that the Mini or Hank filled and where more than one post waits."""
    index, groups = known(data), defaultdict(list)
    for post in calendar:
        groups[looks(post.place, post.time, post.text)].append(post)
    return [(key, posts) for look, posts in groups.items() if len(posts) > 1 for key, what in index.get(look, ())[:1]
            if "stopped" not in what and data["posts"].get(key, {}).get("status") in (*OPEN, "hand")]


def monday(stamp):
    return (day := datetime.fromisoformat(stamp).astimezone(CT).date()) - timedelta(days=day.weekday())


def recent(stamp, now):
    return bool(stamp) and now - datetime.fromisoformat(stamp) < SURE


def present(data):
    """The calendar as it was last seen, with the posts that were to go out since."""
    return [Waiting(*(entry[part] for part in Waiting._fields))._replace(urls=set(entry["urls"]))
            for entry in data["shown"].values() if not entry["gone"]]


def ahead(data, now):
    """Those of them that still wait, as far as anyone knows without another look."""
    return [post for post in present(data) if not past(post.time, now)]


def soon(data, now):
    return [post for post in ahead(data, now) if when(post) - now < SOON]


def had(data, to, week, now, start=""):
    """(words and photos this account gets or may have got in the week of this Monday, those it seems to get, those it seems
    to get no more). A post that waited at a time that has passed may have gone out, whatever the calendar says later. Any
    other one of Hank's counts once it was there for an hour since `start`, and no more once it was gone for an hour. A
    withdrawn picture stays out."""
    sure, here, gone, own = set(), set(), set(), {row.get("schedule") for row in data["posts"].values()}
    for row in data["posts"].values():
        if row.get("to") == to and monday(row["time"]) == week:
            if row["status"] == "withdrawn" or row["status"] in OPEN and not row.get("schedule"):
                sure |= {row.get("photo"), row.get("sha"), words(row.get("text")) if row["status"] in OPEN else None}
    for entry in data["shown"].values():
        if entry["place"] == to and monday(entry["time"]) == week:
            certain = entry["id"] in own or data["ties"].keys() & entry["urls"] or not recent(max(entry["since"], start), now)
            (sure if past(entry["time"], now) or certain and not entry["gone"] else gone if entry["gone"] else here).update(
                entry["parts"])
    return [part - {None, ""} for part in (sure, here, gone)]


def carries(row, post):
    """The photo in it is the one the Mini put there, or both have none. With another photo it is Hank's."""
    return row["media"] in post.urls if row.get("media") else not post.urls


def claim(data, calendar, now):
    """Learn from a whole answer of the calendar. The Mini's own posts are known by Blotato's ID, which only the calendar
    shows, and their account, time and words are kept as they are there now: Hank can move or edit them. A post becomes
    the Mini's own only by the address of its photo or, without one, if it is the only one like it."""
    here, stamp, shown = {w.id: w for w in calendar}, now.isoformat(), data["shown"]
    for row in data["posts"].values():
        if row["status"] in OPEN and not row.get("schedule") and row.get("text"):
            found = [w.id for w in calendar if looks(w.place, w.time, w.text) == looks(row["to"], row["time"], row["text"])
                     and carries(row, w)]
            if len(found) == 1:
                row.update(schedule=found[0], status="scheduled")
        if (post := here.get(row.get("schedule"))) and carries(row, post):
            row.update(to=post.place, time=post.time, text=post.text)
    data["erased"] = {i: time for i, time in data["erased"].items() if not past(time, now)}

    # Every post that waited, at each time and with each wording it had, until its week is over.
    index, seen = known(data), set()
    for post in calendar:
        seen.add(key := "|".join((post.id, post.time, words(post.text))))
        old = shown.get(key)
        shown[key] = dict(post._asdict(), urls=sorted(post.urls), gone="", since=old["since"] if old and not old["gone"] else stamp,
                          parts=[words(post.text), *(tie.get(part) for tie in pictures(data, index, post) for part in ("photo", "sha"))])
    for key in shown.keys() - seen:
        entry = shown[key]
        if past(entry["time"], now):
            if monday(entry["time"]) + 7 * DAY < now.astimezone(CT).date():
                del shown[key]
        else:
            entry["gone"] = entry["gone"] or stamp
            if not recent(entry["gone"], now):
                del shown[key]


def delete(api, i):
    """True: it is deleted. False: it is not. None: it does not wait there. A lost answer is asked for once more, and "not
    found" then means that the first delete worked."""
    for again in (False, True):
        try:
            api.delete("/schedules/" + quote(i, safe=""))
            return True
        except RemoteError as exc:
            if exc.status:
                return (again or None) if exc.status == 404 else False
    return False


def take_down(store, api, doomed, now):
    """Delete these waiting posts, the next one to go out first. Returns whether there is news. A refused delete is tried in
    every cycle. Hank hears of it at once, and then once a day for each post."""
    data, check, news = store.data, store.data["check"], False
    rows = {row.get("schedule"): row for row in data["posts"].values()}
    for post in sorted(doomed, key=when):
        if not (done := delete(api, post.id)):
            if done is False and (once := today(now, "refused/" + post.id)) not in data["mailed"]:
                data["mailed"][once] = news = True
                check["refused"].append(post.id)
            continue
        news = True
        check["deleted"].append(post.id)
        data["erased"][post.id] = post.time
        data["shown"] = {key: entry for key, entry in data["shown"].items() if entry["id"] != post.id or past(entry["time"], now)}
        if post.id in rows:
            rows[post.id]["deleted"] = True
    store.save()
    return news


def taken_out(data):
    """The photos Hank took out, by number and by picture: CompanyCam can have the same picture under two numbers."""
    known = [*data["ties"].values(),
             *(shown for preview in data["previews"] for shown in preview.get("photos", {}).values())]
    return {tie.get("sha") for tie in known if tie["photo"] in data["removed"]}.union(data["removed"]) - {None}


class Permission:
    """What is known about each photo in this check. CompanyCam is asked once for each, and once more if a post with it is due
    soon and there was no answer. Photos Hank took out himself, and the same picture under another number, need no answer.
    Stay Eden's own photos are only looked at then."""

    def __init__(self, data, permitted):
        self.data, self.permitted, self.out, self.asked = data, permitted, taken_out(data), {}

    def ask(self, tie, soon=False):
        ref = tie["photo"], tie["project"], tie.get("version")
        if not self.out.isdisjoint({tie["photo"], tie.get("sha")}):
            self.asked[ref] = "held"
        elif ref not in self.asked:
            self.asked[ref] = self.permitted(tie) if tie["project"] else "ok"
            if self.asked[ref] == "retry" and soon:
                self.asked[ref] = self.permitted(tie)
        if self.asked[ref] == "held" and tie["photo"] not in self.data["withdrawn"]:
            self.data["withdrawn"][tie["photo"]] = {part: tie.get(part) for part in ("photo", "project", "version")}
            self.blame(tie)
        return self.asked[ref]

    def blame(self, tie):
        check = self.data["check"]
        check["photos"] = sorted({*check["photos"], name(tie["photo"], tie["project"])})

    def unanswered(self):
        return sorted({name(*ref[:2]) for ref, verdict in self.asked.items() if verdict == "retry"})


def go_through(store, api, clock, permission, posts, *, by_looks):
    """The one loop: waiting posts by their time. Each photo is asked about, and what must go is deleted before the next photo
    is looked at. A post that is due within the hour and whose photo nobody could check goes too.

    by_looks: these posts come from the calendar just now. Otherwise only the Mini's own are touched, which it knows by
    their ID or the address of their photo, and not those that looked like one of its own at an earlier time."""
    data, index = store.data, known(store.data)
    rows = {row["schedule"]: row for row in data["posts"].values() if row.get("schedule")}
    for post in sorted(posts, key=when):
        if not (by_looks or post.id in rows or post.urls & data["ties"].keys()):
            continue
        for tie in pictures(data, index, post):
            near = timedelta() < when(post) - clock() < SOON
            verdict = permission.ask(tie, near)
            if verdict == "ok" or verdict == "retry" and not near:
                continue
            if take_down(store, api, [post], clock()):
                if verdict == "held":
                    permission.blame(tie)
                else:
                    data["check"]["late"].append(f"{clock_time(post.time)} · {name(tie['photo'], tie['project'])}")
            if post.id in rows and rows[post.id].get("deleted"):
                rows[post.id].update(dict(status="withdrawn") if verdict == "held" else dict(
                    status="held", reason="CompanyCam did not answer in the hour before its time"))
            break


def sweep(store, api, clock, permitted):
    """Delete every waiting post with a withdrawn photo. Returns (photos nobody could check, the calendar afterwards).

    permitted(tie) asks about a photo: "ok", "held" (withdrawn, moved, changed or not found) or "retry" (CompanyCam gave no
    answer: the next cycle asks again, unless the post is due within the hour).

    The Mini's own posts of the next hour come first, as they were last seen, because reading the calendar can take many
    minutes. Then the calendar is read, and everything in it is looked at. A post of the last day counts too, so that Hank hears of it."""
    data, permission = store.data, Permission(store.data, permitted)
    go_through(store, api, clock, permission, soon(data, clock()), by_looks=False)
    try:
        calendar, short = read(store, api, clock), None
    except Incomplete as exc:
        calendar, short = exc.found, exc  # what it does show is taken down now, and nothing more is concluded
    go_through(store, api, clock, permission, calendar, by_looks=True)
    if short:
        raise short
    calendar = [w for w in calendar if w.id not in data["erased"]]
    check, here = data["check"], {w.id for w in calendar}
    # Just removed by Hank, or never finished: their earlier posts are all named, whatever their age.
    again = {photo for photo, tie in data["withdrawn"].items() if "waited" not in tie}
    for key, row in sorted(data["posts"].items()):
        if not row.get("media") or row["status"] not in OWN or row.get("schedule") in here or not (
                row["photo"] in again or row["status"] in OPEN and not past(row["time"], clock() - DAY)):
            continue  # still waiting, so tried again and listed; or long over
        if permission.ask(data["ties"][row["media"]]) == "held":
            if not row.get("deleted"):
                check["public"].append(line(key, row))
                permission.blame(row)
            row["status"] = "withdrawn"
    for tie in data["withdrawn"].values():  # the daily reminder ends when all of these are gone
        tie.setdefault("waited", [w.id for w in calendar if w.urls])
    return permission.unanswered(), calendar


def line(key, row):
    return f"{named(key)} · {LABELS[key.split('/')[2]]} · {clock_time(row['time'])}"


def news(data):
    """What was done so far, for the email that goes out while a slow check still runs."""
    check = data["check"]
    gone = [line(key, row) for key, row in sorted(data["posts"].items()) if row.get("schedule") in check["deleted"]]
    return "\n".join([f"Deleted so far: {len(set(check['deleted']))}. Not deleted: {len(set(check['refused']))}. {LOOK}: "
                      "https://my.blotato.com", "", *gone, *check["photos"], *check["late"], "",
                      "The check is slow and still runs. The usual message with everything Blotato shows follows."])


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
    if check["late"]:
        text.append("CompanyCam gave no usable answer about these photos, and their posts were due within the hour, so they were "
                    "taken down. If the customer still agrees, make them by hand:\n" + "\n".join("  " + x for x in check["late"]))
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


def remove(store, api, clock, photos):
    """Take these photos' posts out of Blotato's calendar now, and never use the photos again.

    The decision is saved first, so whatever fails here is finished by the next cycle.
    """
    data = store.data
    data["removed"] = sorted(photos.keys() | set(data["removed"]))
    data["withdrawn"].update({photo: dict(photo=photo, project=job) for photo, job in photos.items()})
    data["check"]["photos"] = sorted({*data["check"]["photos"], *(name(*photo) for photo in photos.items())})
    store.save()
    sweep(store, api, clock, lambda _: "ok")
    store.save()
