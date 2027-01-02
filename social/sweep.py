"""Take posts out of Blotato's calendar, and tell Hank to look there himself.

The Mini never says that the calendar is empty or that a photo is gone. Its one message says what it deleted, and lists
every post that Blotato still shows at the moment the message is sent.
"""

from collections import Counter, defaultdict, namedtuple
from contextlib import suppress
from datetime import datetime, timedelta
from urllib.parse import quote

from .api import RemoteError, pages
from .media import photo_ref
from .planner import BRANDS, CT, LABELS, account, caption, number

DAY = timedelta(days=1)
# A slot closer than this is not scheduled: Blotato needs a time that is still in the future.
LEAD = timedelta(minutes=5)
# One answer of the calendar can be old. What it newly shows counts after this time.
SURE = timedelta(hours=1)
# What it no longer shows is gone if an answer at least this much later does not show it either: the next check.
AGAIN = timedelta(minutes=10)
# A post this close to its time does not wait for another check of its photo.
SOON = timedelta(hours=1)
# This close to its time, every full check names a post that only Hank can delete. Before that, once a day.
FINAL = timedelta(hours=3)
OPEN = ("scheduled", "uncertain")
OWN = (*OPEN, "withdrawn")
OURS, NOT_OURS, UNKNOWN = "OURS", "NOT OURS", "UNKNOWN"
CLI = ".venv/bin/python -m social.cli"
LOOK = "Open Blotato's calendar and check both brands"
Waiting = namedtuple("Waiting", "id platform place time urls text")


BY_ID = "One photo can always be named by its number in CompanyCam: remove photo 12345"


class Unclear(Exception):
    """What Hank typed does not name exactly one thing. The text says what to type instead."""


class Incomplete(RemoteError):
    """A page failed, the list ended before its own count, or an entry came without its details. found: what it did show."""

    def __init__(self, found):
        super().__init__()
        self.found = found


def waiting(api, only=None):
    """Every post in Blotato that is not yet published, or `Incomplete`. only: stop at the post with this ID."""
    found, seen, count = [], 0, None

    def get(path, **params):
        nonlocal count
        count = (page := api.get(path, **params)).get("count")
        return page

    try:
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
            if item["id"] == only:
                return found
    except Exception as exc:  # noqa: BLE001 - whatever failed on a later page, the earlier ones count
        raise Incomplete(found) from exc
    if len(found) < seen or str(count).isdecimal() and seen < int(count):
        raise Incomplete(found)
    return found


def read(store, api, clock):
    """How the calendar is read whenever something is decided from it: the ledger then knows each post as it is now.

    A post whose delete Blotato confirmed cannot wait there. If one is shown again and is still the Mini's, it is deleted and
    the calendar read once more. If it is still there, the answer is old or the delete did not hold: that is a "conflict",
    nothing is learned from this answer, and nothing is scheduled on it. A post deleted while the pages came in is no such case."""
    data, before = store.data, set(store.data["erased"])

    def returned(found):
        for post in found:
            if post.id in before & data["erased"].keys() and not ours(data, post):
                del data["erased"][post.id]  # Hank changed it since: it is like any other post now
        return [post for post in found if post.id in before & data["erased"].keys()]

    try:
        calendar = waiting(api)
        if back := returned(calendar):
            for post in back:
                if current(data, api, clock, post):
                    delete(api, post.id)
            calendar = waiting(api)
    except Incomplete as exc:  # what it does show is known from now on
        returned(exc.found)
        learn(data, [w for w in exc.found if w.id not in data["erased"]], clock(), whole=False)
        raise
    back = returned(calendar)
    calendar = [w for w in calendar if w.id in before or w.id not in data["erased"]]
    if back:
        data["conflict"] = data["conflict"] or clock().isoformat()
    else:
        data["conflict"] = ""
        learn(data, calendar, clock())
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


def origin(photo, **more):
    """What the ledger keeps about a post's photo: enough to ask for its permission again, and to know the picture."""
    source = photo["source"]
    return dict(more, sha=photo["sha"], photo=photo_ref(source), project=source.get("project_id"), version=source.get("version"))


def slot(batch, day, platform, to=None):
    """A post of a preview, as the ledger would keep it."""
    return dict(key=f"{batch['brand']}/{day['time'][:10]}/{platform}", to=to or account(platform, batch["destinations"][platform]),
                time=day["time"], text=caption(batch["brand"], day, platform)) | (origin(day["photo"]) if day["photo"] else {})


def every(batch):
    """(day, platform, slot) for each post of a preview."""
    return [(day, platform, slot(batch, day, platform)) for day in batch["days"] for platform in day["platforms"]]


def slots(data):
    """Every slot of every preview, offered or left out: each account of the brand at each of its times. By account and time,
    and by account, week and words. closed: when Hank closed that week, if no newer preview offers it again."""
    found, drafts = defaultdict(list), data["drafts"]
    for name, draft in drafts.items():
        again = name.count("/") > 1 and "batch" in drafts.get(name.rsplit("/", 1)[0], {})
        batch = draft.get("batch", dict(brand=None, days=[], destinations={}))
        places = {account(*target) for target in batch["destinations"].items()}
        for to in places.union(to for to, brand in data["places"].items() if brand == batch["brand"]):
            for day in batch["days"]:
                what = slot(batch, day, to.split()[0], to) | dict(closed="" if again else draft.get("closed", ""))
                found[to, datetime.fromisoformat(what["time"])].append(what)
                found[to, monday(what["time"]), words(what["text"])].append(what)
    return found


def filled(index, post):
    """The slots a post is in: its account and time, or its account and words in the same week. Nothing is deleted for that."""
    both = index.get((post.place, when(post)), []) + index.get((post.place, monday(post.time), words(post.text)), [])
    return list({id(what): what for what in both}.values())


def unknown(row):
    """The Mini sent this post, and nothing proves which entry of the calendar it is: always so without a photo."""
    return row["status"] in OPEN and bool(row.get("text")) and not row.get("schedule")


def proved(data, i):
    """The uploads behind this ID. It was once the only entry of a whole answer that was exactly what a confirmed send of the
    Mini sent, with the photo's address. That counts whatever is changed in the post later."""
    found = [row.get("media") for row in data["posts"].values() if row.get("schedule") == i]
    return [media for media in [*found, data["erased"].get(i, "").partition("|")[2]] if media]


def owner(data, post):
    """Who made this post: the one answer behind every delete, every free slot and every email. Only what is OURS is deleted.
    OURS, and each upload behind it: its ID is proved, or it carries the address of a photo the Mini uploaded, for as long as it
    does. UNKNOWN, and the posts of the Mini it can be: matching words prove nothing. Also, with the uploads, one that was just
    seen without the Mini's photo and now shows it: this answer can be old."""
    ties, doubt = data["ties"], post.id in data["doubt"]
    shown = sorted(post.urls & ties.keys())
    if found := dict.fromkeys(proved(data, post.id) + shown * (not doubt)):
        return OURS, [ties[url] for url in found]

    def like(row):
        apart = abs(when(post) - datetime.fromisoformat(row["time"]))
        return not apart or post.id in row.get("like", ()) or words(row["text"]) == words(post.text) and apart < 7 * DAY

    rows = [ties[url] for url in shown] + [row | dict(key=key) for key, row in data["posts"].items()
                                           if unknown(row) and row["to"] == post.place and like(row)]
    return (UNKNOWN if rows else NOT_OURS), rows


def ours(data, post):
    """The uploads behind a post the Mini made. None: it did not, or nobody knows."""
    who, uploads = owner(data, post)
    return uploads if who is OURS else []


def about(data, index, post):
    """All that a post can have to do with: the Mini's uploads behind it or, for any other post, also what it can be and the
    slots it is in."""
    who, found = owner(data, post)
    return [dict(key=what.get("day")) | what for what in found + filled(index, post) * (who is not OURS)]


def pictures(data, index, post):
    """The photos that a post may show."""
    return [what for what in about(data, index, post) if what.get("photo")]


def reasons(data, index, post):
    """Why a post must not go out, or should not have: what it has to do with was closed before its time, or its photo is
    withdrawn. The same answer before and after its time."""
    out = taken_out(data) | data["withdrawn"].keys()
    return [what for what in about(data, index, post) if not out.isdisjoint({what.get("photo"), what.get("sha")})
            or what.get("closed") and not data["restored"] and past(what["closed"].partition("|")[0], when(post))]


def yours(data, posts):
    """(slot, post) for each post that must not go out and is not the Mini's, as far as anyone knows."""
    index = slots(data)
    return [(found[0]["key"], post) for post in sorted(posts, key=when)
            if owner(data, post)[0] is not OURS and (found := reasons(data, index, post))]


def pressing(data, now, post, final=timedelta()):
    """Was it not named today, or is it this close to its time?"""
    return data["mailed"].get("named/" + post.id) != today(now, "") or when(post) - now < final


def untold(data, now, final=None):
    """Must Hank hear now of a post that only he can delete? One never named yet or, with final, any that is pressing."""
    return any("named/" + post.id not in data["mailed"] if final is None else pressing(data, now, post, final)
               for _, post in yours(data, ahead(data, now))) or final is not None and bool(refusals(data, now))


def refusals(data, now):
    """The waiting posts that are not deleted and that Hank has not heard of today, and any that changed."""
    return [post for post in ahead(data, now) if post.id in data["refused"]
            and (data["refused"][post.id] == "changed" or pressing(data, now, post))]


def finished(data):
    """The times of the posts that are deleted now, and that an earlier email said still waited."""
    return sorted({data["erased"][i].partition("|")[0] for i in data["check"]["deleted"]
                   if i in data["erased"] and "named/" + i in data["mailed"]})


def monday(stamp):
    return (day := datetime.fromisoformat(stamp).astimezone(CT).date()) - timedelta(days=day.weekday())


def recent(stamp, now):
    return bool(stamp) and now - datetime.fromisoformat(stamp) < SURE


def present(data, missing=False):
    """The one list: every post of the newest answer, with those it left out if it was not whole, and those that were to go
    out since, the last seen last. owner and yours are worked out from it. missing: also what one whole answer did not show."""
    return [Waiting(*(entry[part] for part in Waiting._fields))._replace(urls=set(entry["urls"]))
            for entry in sorted(data["shown"].values(), key=lambda entry: entry["seen"]) if missing or not entry["gone"]]


def ahead(data, now, missing=False):
    """Those of them that still wait, as far as anyone knows without another look."""
    return [post for post in present(data, missing) if not past(post.time, now)]


def there(data, what):
    """The posts on the list in this slot."""
    return [post for post in present(data) if (post.place, when(post)) == (what["to"], datetime.fromisoformat(what["time"]))]


def had(data, to, week, now, start=""):
    """(times, words and photos this account gets or may have got in that week, those it seems to get, those it seems to get no
    more). A post whose time has passed may have gone out, whatever the calendar says later. Any other one of Hank's counts
    once it was there for an hour since `start`, until two checks did not find it. A withdrawn picture stays out."""
    sure, here, gone = set(), set(), set()
    for row in data["posts"].values():
        if row.get("to") == to and monday(row["time"]) == week:
            if row["status"] == "withdrawn" or row["status"] in OPEN and not row.get("schedule"):
                sure |= {row.get("photo"), row.get("sha"), words(row.get("text")) if row["status"] in OPEN else None}
    for entry in data["shown"].values():
        if entry["place"] == to and monday(entry["time"]) == week:
            post = Waiting(entry["id"], "", to, entry["time"], set(entry["urls"]), entry["text"])
            certain = ours(data, post) or not recent(max(entry["since"], start), now)
            (sure if past(entry["time"], now) or certain and not entry["gone"] else gone if entry["gone"] else here).update(
                [*entry["parts"], datetime.fromisoformat(entry["time"])])
    return [part - {None, ""} for part in (sure, here, gone)]


def learn(data, calendar, now, whole=True):
    """Bring the list up to date from an answer of the calendar. An ID is `proved` only here. For a post without one, every entry
    that it can be is kept. whole: all were in it."""
    here, stamp, shown = {w.id: w for w in calendar}, now.isoformat(), data["shown"]
    last = {entry["id"]: entry["urls"] for entry in sorted(shown.values(), key=lambda entry: entry["gone"] or "~")}
    # Which posts show a photo of the Mini now, and did not when they were last seen.
    data["doubt"] = [i for i in data["doubt"] if i not in here and not whole] + [
        w.id for w in calendar if w.id in last and (w.urls & data["ties"].keys()) - set(last[w.id])]
    for row in data["posts"].values():
        if whole and unknown(row) and row.get("id") and row.get("media"):
            sent = row["to"], datetime.fromisoformat(row["time"]), words(row["text"])
            found = [w.id for w in calendar if row["media"] in w.urls and (w.place, when(w), words(w.text)) == sent]
            if len(found) == 1:
                row.update(schedule=found[0], status="scheduled")
        if post := row.get("media") and here.get(row.get("schedule")):
            row["time"] = post.time

    # Every post that waited, at each time and with each wording, until its week is over. Hank's with a photo are kept longer:
    # he must hear of them if that photo is withdrawn later.
    index, seen = slots(data), set()
    for post in calendar:
        seen.add(key := "|".join((post.id, post.time, words(post.text))))
        old = shown.get(key)
        who, sent = owner(data, post)
        for row in sent if who is UNKNOWN else ():
            if "key" in row:
                data["posts"][row["key"]]["like"] = sorted({*row.get("like", ()), post.id})
        ties = [data["ties"][url] for url in post.urls & data["ties"].keys()] + [
            what for what in filled(index, post) if post.urls and words(what["text"]) == words(post.text)]
        shown[key] = dict(post._asdict(), urls=sorted(post.urls), gone="", seen=stamp,
                          since=old["since"] if old and not old["gone"] else stamp, parts=[
                              words(post.text), *(tie.get(part) for tie in ties for part in ("photo", "sha"))])
    for key in [key for key in shown.keys() - seen if whole or shown[key]["id"] in here]:
        entry = shown[key]
        if past(entry["time"], now):
            if monday(entry["time"]) + 7 * DAY < now.astimezone(CT).date() and not (
                    set(entry["urls"]) - data["ties"].keys()):
                del shown[key]
        elif entry["gone"] and past(entry["gone"], now - AGAIN):
            del shown[key]
        else:
            entry["gone"] = entry["gone"] or stamp
    if whole:
        data["erased"] = {i: what for i, what in data["erased"].items() if not past(what.partition("|")[0], now)}
        data["refused"] = {i: held for i, held in data["refused"].items() if i in here}


def delete(api, i):
    """What became of it. Only "deleted" is certain. "missing": Blotato did not find it, which proves nothing while the calendar
    shows it. "lost": the same, right after a delete that got no answer, so that one probably worked."""
    for again in (False, True):
        try:
            api.delete("/schedules/" + quote(i, safe=""))
            return "deleted"
        except Exception as exc:  # noqa: BLE001 - also a missing key: the photos of the other posts are still checked
            if status := getattr(exc, "status", 0):
                return "refused" if status != 404 else "lost" if again else "missing"
    return "refused"


def current(data, api, clock, post, why=(), began=None):
    """Is it still the Mini's right before its delete, and for one of these uploads? A proved ID needs no look. Any other post
    must show the photo twice: in an answer since this check `began`, and in the one right before its delete. None: these two
    do not agree. If it cannot be read, this raises `Incomplete`."""
    def mine():
        return any(not why or tie in why for tie in ours(data, post))

    if proved(data, post.id):
        return mine()
    shown = not began or any(entry["id"] == post.id and datetime.fromisoformat(entry["seen"]) >= began
                             for entry in data["shown"].values())
    for _ in range(2 - shown):
        if not (post := next((w for w in waiting(api, post.id) if w.id == post.id), None)):
            return False
        if post.id not in data["erased"]:
            learn(data, [post], clock(), whole=False)
        if not mine():
            return None if shown else False
        shown = True
    return True


def rows_of(data, post):
    """The Mini's own rows that this post is or, if nothing proves it, can be by its photo and account."""
    return [row for row in data["posts"].values() if row.get("schedule") == post.id
            or not row.get("schedule") and row.get("media") in post.urls and row["to"] == post.place]


def take_down(store, api, clock, post, why):
    """Delete this waiting post, if it still is the Mini's. Returns whether there is news. One that is not deleted for certain is
    tried in every cycle and stays on the list until it is gone. Hank hears of it at once, and then once a day for each post."""
    data, done = store.data, "unread"
    with suppress(Incomplete):
        mine = current(data, api, clock, post, why, store.began)
        done = delete(api, post.id) if mine else "changed" if mine is None else ""
    if done == "missing" and post.id in data["erased"]:
        done = ""  # its delete was confirmed before: a "conflict"
    now, before = clock(), data["refused"].pop(post.id, None)
    if done == "deleted":  # a post that still waited did not go out at any earlier time it once had
        late = past(post.time, now)
        data["shown"] = {key: entry for key, entry in data["shown"].items()
                         if entry["id"] != post.id or late and past(entry["time"], now)}
        data["erased"][post.id] = "|".join([post.time, *proved(data, post.id)[:1]])
    elif done:
        data["refused"][post.id] = done
    if news := done == "deleted" or done == "lost" != before:
        data["check"]["deleted"].append(post.id)
        for row in rows_of(data, post):
            row["deleted"] = True
    store.save()
    return news or bool(done) and pressing(data, now, post)


def taken_out(data):
    """The photos Hank took out, by number and by picture: CompanyCam can have the same picture under two numbers."""
    known = [*data["ties"].values(),
             *(shown for preview in data["previews"] for shown in preview.get("photos", {}).values())]
    return {tie.get("sha") for tie in known if tie["photo"] in data["removed"]}.union(data["removed"]) - {None}


def name_again(data, *photos):
    """If one of these is withdrawn from now on, the posts that may have gone out with it are all named again."""
    data["mailed"].update({key: [photo for photo in told if photo not in photos] for key, told in data["mailed"].items()
                           if key.startswith("out/")})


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
            name_again(self.data, tie["photo"])
            self.data["check"]["photos"] = [x for x in self.data["check"]["photos"] if x != name(tie["photo"], tie["project"])]
        return self.asked[ref]

    def blame(self, tie):
        check = self.data["check"]
        check["photos"] = sorted({*check["photos"], name(tie["photo"], tie["project"])})

    def unanswered(self):
        return sorted({name(*ref[:2]) for ref, verdict in self.asked.items() if verdict == "retry"})


def go_through(store, api, clock, permission, posts):
    """The one loop: waiting posts by their time. What the Mini made and must go is deleted before the next photo is asked about:
    of a closed week, with a withdrawn photo, or due within the hour with one that nobody could check. For any other post
    the photo is only asked about, so that Hank hears of it."""
    data, index, check = store.data, slots(store.data), store.data["check"]
    for post in sorted(posts, key=when):
        own = ours(data, post)
        if not own and data["refused"].get(post.id) != "changed":
            data["refused"].pop(post.id, None)  # Hank made it his own
        if closed := [tie for tie in own if tie.get("closed")]:
            if take_down(store, api, clock, post, closed):
                check["weeks"] = sorted({*check["weeks"], *(tie["closed"].partition("|")[2] for tie in closed)})
            if post.id not in data["refused"]:
                continue
        for tie in pictures(data, index, post):
            near = timedelta() < when(post) - clock() < SOON
            verdict = permission.ask(tie, near)
            if closed:
                continue  # it could not be deleted: a withdrawal is news all the same
            if verdict == "ok" and data["refused"].get(post.id) != "changed":
                data["refused"].pop(post.id, None)  # it may stay
            if not own or verdict != "held" and not (verdict == "retry" and near):
                continue
            if take_down(store, api, clock, post, [one for one in own if one["photo"] == tie["photo"]]):
                if verdict == "held":
                    permission.blame(tie)
                elif post.id in check["deleted"]:
                    check["late"].append(f"{clock_time(post.time)} · {name(tie['photo'], tie['project'])}")
            for row in rows_of(data, post):
                if row.get("deleted") and row["status"] in OPEN:
                    row.update(dict(status="withdrawn") if verdict == "held" else dict(
                        status="held", reason="CompanyCam did not answer in the hour before its time"))
            break
    permission.early()


def sweep(store, api, clock, permitted, early=lambda: None, photo=None, brief=False):
    """Delete what the Mini made and must go. Returns (photos nobody could check, the IDs that still wait).

    permitted(tie): "ok", "held" (withdrawn, moved, changed or not found) or "retry" (no answer). Reading the calendar can take
    many minutes. So what is due within the hour or known to go (photo: one that was just found) comes first, as it was last
    seen. brief: nothing more. A post of the last day counts too, so that Hank hears of it."""
    data, permission, store.began = store.data, Permission(store.data, permitted, early), (now := clock())
    index, known = slots(data), {photo, *data["withdrawn"]}
    go_through(store, api, clock, permission, [post for post in ahead(data, now) if when(post) - now < SOON or any(
        tie.get("closed") or tie["photo"] in known for tie in pictures(data, index, post))])
    if brief:
        return None
    try:
        calendar, short = read(store, api, clock), None
    except Incomplete as exc:
        calendar, short = ahead(data, clock()), exc  # with what it did show. Nothing more is concluded from it
    go_through(store, api, clock, permission, calendar)
    # Every job of a week still to come, and every photo that a post may still wait with, is asked about, whatever Blotato
    # answered, whatever became of the preview and whatever could not be deleted.
    jobs = [origin(day["photo"]) for draft in data["drafts"].values() if "batch" in draft
            for day in draft["batch"]["days"] if day["photo"] and not past(day["time"], clock())]
    for tie in [*jobs, *(tie for w in ahead(data, clock(), missing=True) for tie in pictures(data, index, w))]:
        permission.ask(tie)
    check, day = data["check"], clock() - DAY
    # Just removed by Hank, or never finished: their earlier posts are all named, whatever their age.
    again = {photo for photo, tie in data["withdrawn"].items() if "waited" not in tie}

    def public(i, photos, text):
        """Hank hears once of a post that may have gone out, and again only if another photo behind it is withdrawn later."""
        told = data["mailed"].get("out/" + i)
        if told is None or photos - {*told}:
            data["mailed"]["out/" + i] = sorted(photos.union(told or ()))
            check["public"].append(text)

    # A post is off the list once it is known not to have gone out: its delete was confirmed, or two answers did not show it.
    # It waits at the time it was last seen with, whatever later time it had before Hank moved it.
    seen, out = {w.id for w in present(data)}, []
    for post in {w.id: w for w in present(data, missing=True)}.values():
        who, photos = owner(data, post)[0], pictures(data, index, post)
        if not past(post.time, clock()) or who is not OURS and post.id not in seen or past(post.time, day) and again.isdisjoint(
                tie["photo"] for tie in photos):
            continue
        out += photos
        for tie in photos:
            permission.ask(tie)
        if found := reasons(data, index, post):
            public(post.id, {tie["photo"] for tie in photos} & data["withdrawn"].keys(),
                   line(found[0]["key"], post.platform, post.time, data["places"].get(post.place))
                   + {OURS: "", UNKNOWN: " · UNKNOWN who made it"}.get(who, " · made by you"))
    if short:
        raise short
    calendar = [w for w in calendar if w.id not in data["erased"]]
    here = {w.id for w in calendar}
    there, standing = here.union(*(w.urls for w in calendar)), {id(row) for w in calendar for row in rows_of(data, w)}
    for key, row in sorted(data["posts"].items()):
        if row.get("closed") and row.get("deleted") and row["status"] in OPEN:
            if not data["conflict"] and there.isdisjoint({row.get("schedule"), row.get("media")}):
                del data["posts"][key]  # only such a slot is open again
        elif (row.get("media") and row["status"] in OWN and id(row) not in standing
              and (row["photo"] in again or row["status"] in OPEN and not past(row["time"], day))
              and permission.ask(data["ties"][row["media"]]) == "held"):
            if not row.get("deleted"):
                text = line(key, key.split("/")[2], row["time"])
                if text not in check["public"]:
                    public(row.get("schedule") or key, {row["photo"]}, text)
                permission.blame(row)
            row["status"] = "withdrawn"
    # A withdrawal stays on record while its slot is ahead, or a post about it may wait or went out in the last day. "waited" is
    # only for the daily list.
    left = ahead(data, clock(), missing=True)
    alive = {tie["photo"] for tie in [*jobs, *out, *(what for w in left for what in pictures(data, index, w))]}
    for photo, tie in list(data["withdrawn"].items()):
        waited = tie.setdefault("waited", [w.id for w in calendar if w.urls])
        if photo not in alive and {w.id for w in left}.isdisjoint(waited) or permission.ask(tie) == "ok":
            data["withdrawn"].pop(photo, None)
    return permission.unanswered(), here


def line(key, platform, time, brand=None):
    return f"{BRANDS[brand or key.split('/')[0]]} {number(key)} · {LABELS.get(platform, platform)} · {clock_time(time)}"


def headline(count, rest):
    """The subject. What still waits comes first."""
    return (f"{count} post{'s' * (count != 1)} still wait{'s' * (count == 1)} · " if count else "") + " + ".join(
        BRANDS.values()) + " · " + rest


def by_hand(data, posts, since):
    """What the Mini does not delete now: how many, and the text with which every email about a closing or a withdrawal begins."""
    found, doubt = [], []
    for key, post in yours(data, posts):
        again, who = post.id in data["doubt"], owner(data, post)[0]
        (doubt if again else found).append(f"  {number(key)} ·{listed(data, [post], since=since)[0][1:]}"
                                           + " · UNKNOWN: it may be the Mini's own" * (who is UNKNOWN and not again))
    return len(found + doubt), [
        "These posts were made by hand, or nothing proves that the Mini made them. They wait in the place of a withdrawn photo or "
        "a closed week. ONLY YOU CAN DELETE THEM, the Mini never does. They go out unless you do:\n" + "\n".join(found)
    ] * bool(found) + [
        "These posts show a photo of the Mini now, and did not when they were last seen. The Mini is checking again, and deletes "
        "them if they still show it at the next check. Act now if one must not run:\n" + "\n".join(doubt)] * bool(doubt)


def message(store, api, clock, first=False):
    """(True, how many posts still wait, the text): the one message after a closing or a withdrawal, from the calendar as it is
    now, sent or printed at once. False: the answer was not whole. first: the first email does not wait for an answer. What
    was not in the answer is named from the list, with the time it was last seen."""
    data, since, whole = store.data, clock(), True
    try:
        calendar = ahead(data, since) if first else read(store, api, clock)
    except Incomplete:
        calendar, whole = ahead(data, clock()), False
    check, here = data["check"], {w.id for w in calendar}
    count = len(set(check["deleted"]) - here)
    hand, text = by_hand(data, calendar, since)
    left = {i for i, held in data["refused"].items() if held == "changed"} - {post.id for _, post in yours(data, calendar)}
    stuck = {i for i in here.intersection(data["refused"]) if data["refused"][i] != "changed"}
    if left := [w for w in calendar if w.id in left]:
        text.append("Two looks in this check did not agree whether these show the Mini's photo, so the Mini left them. Delete them "
                    "yourself if they must not run:\n" + "\n".join(listed(data, left, since=since)))
    waits = len(stuck) + len(left) + hand
    photos = ["Withdrawn, or changed in CompanyCam after the preview was made:\n"
              + "\n".join("  " + photo for photo in few(check["photos"]))] * bool(check["photos"])
    public = ["The Mini cannot tell what became of these posts. They may be public. Look on the platform, and take down there "
              "what you find:\n" + "\n".join("  " + line for line in check["public"])] * bool(check["public"])
    if not whole:
        if stuck:
            text.append("These are not deleted. Do not wait for the Mini:\n" + "\n".join(
                listed(data, [w for w in calendar if w.id in stuck], stuck, since)))
        if done := finished(data):
            text.append("Deleted now, after an earlier email said that they still waited:\n" + "\n".join(
                "  " + clock_time(stamp) for stamp in done))
        text += [*photos, *public, f"The Mini could not finish. {LOOK}." + " More may wait there than is named here." * bool(text)]
        return False, waits, "\n\n".join(text)
    text.append(f"Deleted {count} post{'s' * (count != 1)}. " + f"Now o{LOOK[1:]}: https://my.blotato.com")
    if stuck:
        who = "The Mini" if any(data["refused"][i] == "unread" for i in stuck) else "Blotato"
        text.append(f"{who} did not delete {len(stuck)}, marked below. The Mini tries again every 15 minutes: do not wait.")
    if check["unsent"]:
        text.append("The Mini was updated. These older emails were not sent, because they may be out of date:\n"
                    + "\n".join("  " + subject for subject in check["unsent"]))
    for issue in check["weeks"]:
        text.append(f"The issue for the week of {issue} was closed. Its approval schedules nothing more, even if the issue "
                    "is reopened. For another preview, if you have not asked for one yet, run this on the Mini:\n"
                    f"{CLI} new-preview --week {issue.split(' · ')[0]}")
    text += photos
    if check["late"]:
        text.append("CompanyCam gave no usable answer about these photos, and their posts were due within the hour, so they were "
                    "taken down. The Mini does not make them again. As soon as CompanyCam works and shows the permission label on "
                    "the job, you can make them by hand, until the time below:\n" + "\n".join("  " + x for x in check["late"]))
    text += public
    everything = check["weeks"] or check["unsent"]
    if posts := [w for w in calendar if w.urls or everything or w.id in stuck]:
        text.append(("Blotato still shows these posts" if everything else
                     "Blotato still shows these posts with a photo, and any of them may carry the withdrawn one")
                    + ". They go out unless you delete them:\n" + "\n".join(listed(data, posts, stuck, since)))
    text.append("The Mini can miss a post or a copy. Go by the calendar and the public profiles, not by this message."
                + (" The Mini emails it once a day until every photo post that waited at the withdrawal is gone."
                   if check["photos"] else "")
                + " The check still runs. Another email follows if it deletes or finds more." * first)
    return True, waits, "\n\n".join(text)


def told(store, now, done=True, screen=False):
    """The message went out. done: it was the last one of this check. screen: it was only shown, so Hank still gets an email
    about the posts that only he can delete."""
    data = store.data
    named = [*data["refused"], *([] if screen else [post.id for _, post in yours(data, ahead(data, now))])]
    data["mailed"].update({"named/" + i: today(now, "") for i in named})
    data["refused"] = {i: held for i, held in data["refused"].items() if held != "changed"}  # nothing more to do about it
    if not screen:
        data["check"]["public"] = []  # every message names these, also one without a whole answer
    if done:
        if data["check"]["photos"]:
            data["mailed"][today(now, "photos")] = True
        # The next time Blotato does not answer is news.
        data["mailed"] = {key: sent for key, sent in data["mailed"].items() if not key.startswith(today(now, "look"))}
        data["check"] = {part: [] for part in data["check"]}
    store.save()


def listed(data, posts, stuck=(), since=None):
    """One line for each post. The account is the ID in Blotato's own entry. It is shown as a brand only if Blotato itself
    reported that ID under the brand's name. since: one that no answer showed after that says when it was last seen."""
    seen = {entry["id"]: entry["seen"] for entry in data["shown"].values()
            if since and not entry["gone"] and datetime.fromisoformat(entry["seen"]) < since}
    failed = {i: " · COULD NOT DELETE" + (" · UNCERTAIN whether it is still the Mini's: the Mini could not look at it again, so "
                                          "it held off") * (data["refused"][i] == "unread") for i in stuck}
    return ["  " + " · ".join([
        clock_time(w.time), BRANDS.get(data["places"].get(w.place)) or f"account {w.place.split()[-1]}",
        LABELS.get(w.platform, str(w.platform)), "photo" if w.urls else "no photo", words(w.text)[:60] or "no words"])
        + failed.get(w.id, "") + (f" · last seen {clock_time(seen[w.id])}" if w.id in seen else "")
        for w in sorted(posts, key=when)]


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
    name_again(data, *photos)
    data["withdrawn"].update({photo: dict(photo=photo, project=job) for photo, job in photos.items()})
    data["check"]["photos"] = sorted({*data["check"]["photos"], *(name(*photo) for photo in photos.items())})
    store.save()
    sweep(store, api, clock, lambda _: "not asked")
    store.save()
