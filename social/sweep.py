"""Take posts out of Blotato's calendar, and tell Hank to look there himself.

The Mini never says that the calendar is empty or that a photo is gone. Its one message says what it deleted, and lists
every post that Blotato still shows at the moment the message is sent.
"""

from collections import Counter, defaultdict, namedtuple
from datetime import datetime, timedelta
from urllib.parse import quote

from .api import RemoteError, pages
from .media import photo_ref
from .planner import BRANDS, CT, LABELS, account, caption, named, number

DAY = timedelta(days=1)
# A slot closer than this is not scheduled: Blotato needs a time that is still in the future.
LEAD = timedelta(minutes=5)
# One answer of the calendar can be old. What it shows or no longer shows against earlier answers counts after this time.
SURE = timedelta(hours=1)
# A post this close to its time does not wait for another check of its photo.
SOON = timedelta(hours=1)
# This close to its time, every full check names a post that only Hank can delete. Before that, once a day.
FINAL = timedelta(hours=3)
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
        doubt(data, calendar)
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
    return to, datetime.fromisoformat(time), words(text)


def origin(photo, media=None):
    """What the ledger keeps about a post's photo: enough to ask for its permission again, and to know the picture."""
    source = photo["source"]
    return dict(media=media, sha=photo["sha"], photo=photo_ref(source), project=source.get("project_id"),
                version=source.get("version"))


def slot(batch, day, platform):
    """A post of a preview, as the ledger would keep it."""
    return dict(key=f"{batch['brand']}/{day['time'][:10]}/{platform}", to=account(platform, batch["destinations"][platform]),
                time=day["time"], text=caption(batch["brand"], day, platform)) | (origin(day["photo"]) if day["photo"] else {})


def every(batch):
    """(day, platform, slot) for each post of a preview."""
    return [(day, platform, slot(batch, day, platform)) for day in batch["days"] for platform in day["platforms"]]


def slots(data):
    """Every slot of every preview, by account and time and by account, week and words. closed: when Hank closed that week, if
    no newer preview offers it again."""
    found, drafts = defaultdict(list), data["drafts"]
    for name, draft in drafts.items():
        again = name.count("/") > 1 and "batch" in drafts.get(name.rsplit("/", 1)[0], {})
        for *_, what in every(draft["batch"]) if "batch" in draft else ():
            what["closed"] = "" if again else draft.get("closed", "")
            found[what["to"], datetime.fromisoformat(what["time"])].append(what)
            found[what["to"], monday(what["time"]), words(what["text"])].append(what)
    return found


def filled(index, post):
    """The slots a post takes: its account and time, or its account and words in the same week. Nothing is deleted for that."""
    both = index.get((post.place, when(post)), []) + index.get((post.place, monday(post.time), words(post.text)), [])
    return list({id(what): what for what in both}.values())


def carried(data, post):
    """The photos in it that the Mini uploaded, known by their address, unless it was just seen without: this answer can be old."""
    return [data["ties"][url] for url in sorted(post.urls & data["ties"].keys())] if post.id not in data["doubt"] else []


def carries(row, post):
    """The photo in it is the one the Mini put there, or both have none. With another photo it is Hank's."""
    return row["media"] in post.urls if row.get("media") else not post.urls


def mine(data, post):
    """Made by the Mini: known by the address of a photo it uploaded, or by Blotato's ID. Every other post is Hank's."""
    return bool(carried(data, post)) or post.id not in data["doubt"] and any(
        row.get("schedule") == post.id and carries(row, post) for row in data["posts"].values())


def pictures(data, index, post):
    """The photos a post is about: those it carries or, for one made by hand with a photo, those of the slots it takes."""
    hand = bool(post.urls) and not mine(data, post)
    return carried(data, post) or [what for what in filled(index, post) if hand and what.get("photo")]


def yours(data, posts):
    """(slot, post) for each post made by hand that takes a slot of a closed week or, with a photo, of a withdrawn one."""
    index, out = slots(data), taken_out(data) | data["withdrawn"].keys()
    return [(what["key"], post) for post in sorted(posts, key=when) if not mine(data, post)
            for what in [what for what in filled(index, post) if what["closed"] and not data["restored"]
                         or post.urls and not out.isdisjoint({what.get("photo"), what.get("sha")})][:1]]


def untold(data, now, final=None):
    """Must Hank hear of one of those now: never named yet or, with final, not named today, or this close to its time?"""
    return any("yours/" + post.id not in data["mailed"] if final is None else
               today(now, "yours/" + post.id) not in data["mailed"] or when(post) - now < final
               for _, post in yours(data, ahead(data, now)))


def doubles(data, calendar):
    """(key, posts) for each slot that the Mini or Hank filled and where more than one post with the same words waits."""
    for key, row in data["posts"].items():
        if row["status"] in (*OPEN, "hand") and row.get("text") and not row.get("stopped"):
            if len(posts := [w for w in calendar if looks(*w[2:4], w.text) == looks(row["to"], row["time"], row["text"])]) > 1:
                yield key, posts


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


def had(data, to, week, now, start=""):
    """(times, words and photos this account gets or may have got in that week, those it seems to get, those it seems to get no
    more). A post whose time has passed may have gone out, whatever the calendar says later. Any other one of Hank's counts
    once it was there for an hour since `start`, until it was gone for an hour. A withdrawn picture stays out."""
    sure, here, gone, own = set(), set(), set(), {row.get("schedule") for row in data["posts"].values()}
    for row in data["posts"].values():
        if row.get("to") == to and monday(row["time"]) == week:
            if row["status"] == "withdrawn" or row["status"] in OPEN and not row.get("schedule"):
                sure |= {row.get("photo"), row.get("sha"), words(row.get("text")) if row["status"] in OPEN else None}
    for entry in data["shown"].values():
        if entry["place"] == to and monday(entry["time"]) == week:
            certain = entry["id"] in own or data["ties"].keys() & entry["urls"] or not recent(max(entry["since"], start), now)
            (sure if past(entry["time"], now) or certain and not entry["gone"] else gone if entry["gone"] else here).update(
                [*entry["parts"], datetime.fromisoformat(entry["time"])])
    return [part - {None, ""} for part in (sure, here, gone)]


def doubt(data, calendar):
    """Which posts show a photo of the Mini now, and did not when they were last seen."""
    last = {entry["id"]: entry["urls"] for entry in sorted(data["shown"].values(), key=lambda entry: entry["gone"] or "~")}
    data["doubt"] = [w.id for w in calendar if w.id in last and (w.urls & data["ties"].keys()) - set(last[w.id])]


def claim(data, calendar, now):
    """Learn from a whole answer of the calendar: Blotato's ID of each post of the Mini, and its account, time and words as they
    are now. The ID is found by the address of the photo. A text post must be confirmed, and the only new one like it."""
    here, stamp, shown = {w.id: w for w in calendar}, now.isoformat(), data["shown"]
    old_ids = {entry["id"] for entry in shown.values()}
    for row in data["posts"].values():
        if row["status"] in OPEN and not row.get("schedule") and row.get("text"):
            like = looks(row["to"], row["time"], row["text"])
            found = [w.id for w in calendar if looks(*w[2:4], w.text) == like and carries(row, w)
                     and (row.get("media") or row["status"] == "scheduled" and w.id not in old_ids)]
            if len(found) == 1:
                row.update(schedule=found[0], status="scheduled")
        if (post := here.get(row.get("schedule"))) and carries(row, post):
            row.update(to=post.place, time=post.time, text=post.text)
    data["erased"] = {i: time for i, time in data["erased"].items() if not past(time, now)}

    # Every post that waited, at each time and with each wording, until its week is over. Hank's with a photo are kept longer:
    # he must hear of them if that photo is withdrawn later.
    index, seen = slots(data), set()
    for post in calendar:
        seen.add(key := "|".join((post.id, post.time, words(post.text))))
        old = shown.get(key)
        ties = carried(data, post) + [what for what in filled(index, post) if post.urls and words(what["text"]) == words(post.text)]
        shown[key] = dict(post._asdict(), urls=sorted(post.urls), gone="", hand=not mine(data, post),
                          since=old["since"] if old and not old["gone"] else stamp, parts=[
                              words(post.text), *(tie.get(part) for tie in ties for part in ("photo", "sha"))])
    for key in shown.keys() - seen:
        entry = shown[key]
        if past(entry["time"], now):
            if monday(entry["time"]) + 7 * DAY < now.astimezone(CT).date() and not (entry.get("hand") and entry["urls"]):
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
    """What is known about each photo in this check. CompanyCam is asked once, and once more for a post that is due soon if there
    was no answer. Photos Hank took out, and the same picture under another number, need none. Nor do Stay Eden's own.
    early(): Hank hears of what was found before anything else is asked."""

    def __init__(self, data, permitted, early):
        self.data, self.permitted, self.early, self.out = data, permitted, early, taken_out(data)
        self.asked, self.tries = {}, Counter()

    def ask(self, tie, soon=False):
        ref, withdrawn = (tie["photo"], tie["project"], tie.get("version")), self.data["withdrawn"]
        if not self.out.isdisjoint({tie["photo"], tie.get("sha")}):
            self.asked[ref] = "held"
        while self.asked.get(ref, "retry") == "retry" and self.tries[ref] <= soon:
            self.early()
            self.tries[ref] += 1
            self.asked[ref] = self.permitted(tie) if tie["project"] else "ok"
        if self.asked[ref] == "held" and tie["photo"] not in withdrawn:
            withdrawn[tie["photo"]] = {part: tie.get(part) for part in ("photo", "project", "version")}
            self.blame(tie)
        elif self.asked[ref] == "ok" and withdrawn.get(tie["photo"], {}).get("version", "") == ref[2]:
            del withdrawn[tie["photo"]]  # the job has its label back
        return self.asked[ref]

    def blame(self, tie):
        check = self.data["check"]
        check["photos"] = sorted({*check["photos"], name(tie["photo"], tie["project"])})

    def unanswered(self):
        return sorted({name(*ref[:2]) for ref, verdict in self.asked.items() if verdict == "retry"})


def stopped(data):
    """{Blotato's ID, or the address of a photo: the closing} for what the Mini made for a closed week."""
    return {row[part]: row["stopped"] for row in data["posts"].values() if row.get("stopped") for part in ("schedule", "media")
            if row.get(part)}


def go_through(store, api, clock, permission, posts):
    """The one loop: waiting posts by their time. What the Mini made and must go is deleted before the next photo is asked about:
    of a closed week, with a withdrawn photo, or due within the hour with one that nobody could check. For a post made by
    hand the photo is only asked about, so that Hank hears of it."""
    data, index, check, closed = store.data, slots(store.data), store.data["check"], stopped(store.data)
    rows = {row["schedule"]: row for row in data["posts"].values() if row.get("schedule")}
    for post in sorted(posts, key=when):
        row, own = rows.get(post.id, {}), carried(data, post)
        if found := {post.id} & closed.keys() or ({tie["media"] for tie in own} & closed.keys() if not row else ()):
            if take_down(store, api, [post], clock()):
                check["weeks"] = sorted({*check["weeks"], *(closed[one] for one in found)})
            continue
        for tie in pictures(data, index, post):
            near = timedelta() < when(post) - clock() < SOON
            verdict = permission.ask(tie, near)
            if not own or verdict != "held" and not (verdict == "retry" and near):
                continue
            if take_down(store, api, [post], clock()):
                if verdict == "held":
                    permission.blame(tie)
                else:
                    check["late"].append(f"{clock_time(post.time)} · {name(tie['photo'], tie['project'])}")
            if row.get("deleted"):
                row.update(dict(status="withdrawn") if verdict == "held" else dict(
                    status="held", reason="CompanyCam did not answer in the hour before its time"))
            break
    permission.early()


def sweep(store, api, clock, permitted, early=lambda: None, photo=None, brief=False):
    """Delete what the Mini made and must go. Returns (photos nobody could check, the calendar afterwards).

    permitted(tie): "ok", "held" (withdrawn, moved, changed or not found) or "retry" (no answer). Reading the calendar can take
    many minutes. So what is due within the hour or known to go (photo: one that was just found) comes first, as it was last
    seen. brief: nothing more. A post of the last day counts too, so that Hank hears of it."""
    data, permission, now = store.data, Permission(store.data, permitted, early), clock()
    index, closed, known = slots(data), stopped(data), {photo, *data["withdrawn"]}
    go_through(store, api, clock, permission, [post for post in ahead(data, now) if when(post) - now < SOON or post.id in closed
                                               or known & {tie["photo"] for tie in pictures(data, index, post)}])
    if brief:
        return None
    try:
        calendar, short = read(store, api, clock), None
    except Incomplete as exc:
        calendar, short = exc.found, exc  # what it does show is taken down now, and nothing more is concluded
        doubt(data, calendar)
    go_through(store, api, clock, permission, calendar)
    if short:
        raise short
    calendar = [w for w in calendar if w.id not in data["erased"]]
    check, here, day = data["check"], {w.id for w in calendar}, clock() - DAY
    there = here.union(*(w.urls for w in calendar))
    # Just removed by Hank, or never finished: their earlier posts are all named, whatever their age.
    again = {photo for photo, tie in data["withdrawn"].items() if "waited" not in tie}
    for key, row in sorted(data["posts"].items()):
        if row.get("stopped") and row.get("deleted") and row["status"] in OPEN:
            if not data["conflict"] and there.isdisjoint({row["schedule"], row.get("media")}):
                del data["posts"][key]  # only such a slot is open again
        elif (row.get("media") and row["status"] in OWN and row.get("schedule") not in here
              and (row["photo"] in again or row["status"] in OPEN and not past(row["time"], day))
              and permission.ask(data["ties"][row["media"]]) == "held"):
            if not row.get("deleted"):
                check["public"].append(line(key, row))
                permission.blame(row)
            row["status"] = "withdrawn"
    for post in [post for post in present(data) if past(post.time, clock()) and not mine(data, post)]:
        once = "public/" + post.id
        for what in filled(index, post):
            if (what.get("photo") in again or once not in data["mailed"] and not past(post.time, day)) and (
                    "" < what["closed"] < when(post).astimezone(CT).isoformat()
                    or post.urls and what.get("photo") and permission.ask(what) == "held"):
                data["mailed"][once] = True
                check["public"].append(line(what["key"], dict(time=post.time)) + " · made by you")
                break
    for photo, tie in list(data["withdrawn"].items()):  # the daily reminder ends when all of these are gone
        if here.isdisjoint(tie.setdefault("waited", [w.id for w in calendar if w.urls])) or permission.ask(tie) == "ok":
            data["withdrawn"].pop(photo, None)
    return permission.unanswered(), calendar


def line(key, row):
    return f"{named(key)} · {LABELS[key.split('/')[2]]} · {clock_time(row['time'])}"


def headline(count, rest):
    """The subject. What still waits comes first."""
    return (f"{count} post{'s' * (count != 1)} still wait{'s' * (count == 1)} · " if count else "") + " + ".join(
        BRANDS.values()) + " · " + rest


def by_hand(data, posts):
    """What only Hank can delete: how many, and the text with which every email about a closing or a withdrawal begins."""
    found = [f"  {number(key)} ·{listed(data, [post])[0][1:]}" for key, post in yours(data, posts)]
    return len(found), ["These posts were made by hand, or the Mini has no record of making them. They wait in the place of a "
                        "withdrawn photo or a closed week. ONLY YOU CAN DELETE THEM, the Mini never does. They go out unless you "
                        "do:\n" + "\n".join(found)] * bool(found)


def message(store, api, now=None):
    """(True, how many posts still wait, the text): the one message after a closing or a withdrawal, from the calendar as it is
    now, sent or printed at once. False: it could not be read. now: the first email, from the calendar as it was last seen."""
    data = store.data
    try:
        calendar = ahead(data, now) if now else waiting(api)
    except Exception:  # noqa: BLE001 - whatever failed, only the calendar itself can answer
        count, text = by_hand(data, present(data))
        return False, count, "\n\n".join([*text, UNFINISHED])
    check, here = data["check"], {w.id for w in calendar}
    count, stuck = len(set(check["deleted"]) - here), here.intersection(check["refused"])
    hand, text = by_hand(data, calendar)
    text.append(f"Deleted {count} post{'s' * (count != 1)}. " + f"Now o{LOOK[1:]}: https://my.blotato.com")
    if stuck:
        text.append(f"Blotato did not delete {len(stuck)}, marked below. The Mini tries again every 15 minutes: do not wait.")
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
                    "taken down. The Mini does not make them again. As soon as CompanyCam works and shows the permission label on "
                    "the job, you can make them by hand, until the time below:\n" + "\n".join("  " + x for x in check["late"]))
    if check["public"]:
        text.append("The Mini cannot tell what became of these posts. They may be public. Look on the platform, and "
                    "take down there what you find:\n" + "\n".join("  " + line for line in check["public"]))
    everything = check["weeks"] or check["unsent"]
    if posts := [w for w in calendar if w.urls or everything]:
        text.append(("Blotato still shows these posts" if everything else
                     "Blotato still shows these posts with a photo, and any of them may carry the withdrawn one")
                    + ". They go out unless you delete them:\n" + "\n".join(listed(data, posts, stuck)))
    text.append("The Mini can miss a post or a copy. Go by the calendar and the public profiles, not by this message."
                + (" The Mini emails it once a day until every photo post that waited at the withdrawal is gone."
                   if check["photos"] else "")
                + " The check still runs. Another email follows if it deletes or finds more." * bool(now))
    return True, len(stuck) + hand, "\n\n".join(text)


def told(store, now, done=True, screen=False):
    """The message went out. done: it was the last one of this check. screen: it was only shown, so Hank still gets an email
    about the posts that only he can delete."""
    data = store.data
    for _, post in () if screen else yours(data, ahead(data, now)):
        data["mailed"].update({"yours/" + post.id: True, today(now, "yours/" + post.id): True})
    if done:
        if data["check"]["photos"]:
            data["mailed"][today(now, "photos")] = True
        data["mailed"].pop(today(now, "look"), None)  # the next time Blotato does not answer is news
        data["check"] = {part: [] for part in data["check"]}
    store.save()


def listed(data, posts, stuck=()):
    """One line for each post. The account is the ID in Blotato's own entry. It is shown as a brand only if Blotato itself
    reported that ID under the brand's name."""
    return ["  " + " · ".join([
        clock_time(w.time), BRANDS.get(data["places"].get(w.place)) or f"account {w.place.split()[-1]}",
        LABELS.get(w.platform, str(w.platform)), "photo" if w.urls else "no photo", words(w.text)[:60] or "no words"])
        + " · COULD NOT DELETE" * (w.id in stuck) for w in sorted(posts, key=when)]


def find_photos(data, what, post=None, filed=()):
    """{photo: job} of the photos Hank means: a CompanyCam job number (every photo, known here or not), or a preview's code
    and a number. A number alone is accepted only while it has meant one photo in every preview there is.

    filed: every photo CompanyCam has under that job now. One can be missing here, or moved there after its approval.
    "photo" and its number or file name needs no ledger: filed is then the photo itself, as it was found."""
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
    """Take these photos' posts down now, and never use the photos again. It is saved first: the next cycle finishes it."""
    data = store.data
    data["removed"] = sorted(photos.keys() | set(data["removed"]))
    data["withdrawn"].update({photo: dict(photo=photo, project=job) for photo, job in photos.items()})
    data["check"]["photos"] = sorted({*data["check"]["photos"], *(name(*photo) for photo in photos.items())})
    store.save()
    sweep(store, api, clock, lambda _: "not asked")
    store.save()
