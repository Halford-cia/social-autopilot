"""Every cycle: a photo that lost its permission, or that Hank removed, loses its posts in Blotato's calendar."""

from collections import namedtuple
from datetime import datetime, timedelta
from urllib.parse import quote

from .api import RemoteError, pages
from .media import photo_ref
from .planner import BRANDS, CT, LABELS, caption, place
from .workflow import origin, upload_key

DAY, SOON = timedelta(days=1), timedelta(minutes=15)
OPEN = ("scheduled", "uncertain")
Waiting = namedtuple("Waiting", "id platform place time urls text")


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
        account = draft.get("accountId") or (item.get("account") or {}).get("id")
        found.append(Waiting(item["id"], target.get("targetType"), place(dict(target, accountId=account)),
                             item.get("scheduledAt"), urls, content.get("text") or ""))
    return found


def outcome(api, row):
    """What Blotato says about the post the Mini made itself, whatever copies of it exist."""
    if row["status"] == "published":
        return "published"
    if not row.get("id"):
        return "unknown"
    try:
        return api.get("/posts/" + quote(row["id"], safe="")).get("status") or "unknown"
    except Exception:  # noqa: BLE001 - no answer here may ever stop a delete
        return "unknown"


def past(stamp, limit):
    return datetime.fromisoformat(stamp) <= limit


def same_time(one, other):
    return bool(one and other) and datetime.fromisoformat(one) == datetime.fromisoformat(other)


def clock_time(stamp):
    return f"{datetime.fromisoformat(stamp).astimezone(CT):%a %b %d, %I:%M %p} CT"


def observe(data, calendar, now):
    """Keep data["calendar"]: every calendar entry with one of our photos, under Blotato's own ID.

    Hank can move, copy and delete posts in Blotato, so each entry has its own feed and last seen time.
    "own" is the photo address of the post the Mini made, whatever photo is added to it; copies have none. "gone" is set when an entry leaves the
    calendar: "out" if its time had come, so it is probably public, and "early" if it was deleted before.
    """
    dues = {row["media"]: row["due"] for row in data["posts"].values() if row.get("media")}
    known, listed, moved = data["calendar"], {w.id for w in calendar}, set()
    ours = [(w, sorted(w.urls & dues.keys())) for w in calendar if w.urls & dues.keys()]
    here = {w.id for w, _ in ours}
    for i, entry in list(known.items()):
        if i not in here and "gone" not in entry:
            entry["gone"] = "out" if i not in listed and past(entry["time"], now) else "early"
            if entry["gone"] == "early" and entry["own"]:
                moved.add((entry["own"], entry["platform"]))
    owned = {(e["own"], e["platform"]) for e in known.values() if e["own"] and e.get("gone") != "early"}
    for w, media in ours:
        when, feed = w.time or dues[media[0]], (media[0], w.platform)
        own = known[w.id]["own"] if w.id in known else None
        # New in this look: the Mini's own post, perhaps moved under a new ID. Otherwise a copy.
        if w.id not in known and len(media) == 1 and feed not in owned and (
                feed in moved or same_time(when, dues[media[0]])):
            own = media[0]
            owned.add(feed)
        known[w.id] = dict(media=media, platform=w.platform, time=when, own=own)


def sweep(store, api, now, permitted, again=()):
    """Delete withdrawn posts. Returns (lines for Hank, finished).

    permitted(row) asks about the photo of a ledger row: "ok", "held" (withdrawn, moved, changed or not
    found) or "retry" (CompanyCam gave no answer: nothing is deleted on a guess, the photo is named, and the
    next cycle asks again). Photos Hank removed himself need no answer from CompanyCam.

    Blotato returns no schedule ID when a post is created, so a post is found by its photo. That
    address belongs to one post number of ours, so a post Hank moved, reworded or copied is still
    found, on any feed. Stay Eden posts carry no CompanyCam job and are looked at only when Hank removed
    the photo. A post that went out within the last day is still looked at, so that Hank hears about it.
    again: photos whose published posts are all named, also those Hank was told about before.
    """
    data, removed = store.data, set(store.data["removed"])
    posts = data["posts"]
    calendar = waiting(api)
    observe(data, calendar, now)
    groups = {}
    for key, row in sorted(posts.items()):
        if row.get("media"):
            groups.setdefault(row["media"], {})[key] = row

    def about(rows):
        row = next(iter(rows.values()))
        return row["photo"], row.get("project")

    def unsettled(media, rows):
        photo, project = about(rows)

        def recent(stamp):
            return photo in removed or not past(stamp, now - DAY)

        return (photo in removed or project) and (
            photo in again
            or any("gone" not in e or e["gone"] == "out" and not e.get("told") and recent(e["time"])
                   for e in data["calendar"].values() if media in e["media"])
            or any(row["status"] in OPEN and recent(row["due"]) for row in rows.values())
        )

    groups = {media: rows for media, rows in groups.items() if unsettled(media, rows)}
    verdicts = {media: "held" if about(rows)[0] in removed else permitted(next(iter(rows.values())))
                for media, rows in groups.items()}
    lines = [f"NOT CHECKED: {next(iter(rows)).split('/')[1]} · {name(*about(rows))}"
             for media, rows in groups.items() if verdicts[media] == "retry"]
    finished = not lines
    withdrawn = {media: rows for media, rows in groups.items() if verdicts[media] == "held"}

    # Every calendar entry with a withdrawn photo, once, however many of them it carries.
    touched = {i: e for i, e in data["calendar"].items() if withdrawn.keys() & set(e["media"])}
    mine = {i: next((k for k, row in posts.items() if e["own"] and row.get("media") == e["own"]
                     and k.split("/")[2] == e["platform"]), None) for i, e in touched.items()}
    own = {mine[i]: e for i, e in sorted(touched.items(), key=lambda item: item[1].get("gone") != "early")}
    # Asked before the delete: afterwards Blotato no longer knows a post that was still waiting.
    keys = {key for rows in withdrawn.values() for key in rows} | {key for key in own if key}
    answers = {key: outcome(api, posts[key]) for key in sorted(keys)}
    doomed, failed = [w for w in calendar if w.urls & withdrawn.keys()], set()
    for item in doomed:
        try:
            api.delete("/schedules/" + quote(item.id, safe=""))
        except RemoteError:
            failed.add(item.id)  # the second look below decides, not this answer
    left = {w.id for w in (waiting(api) if doomed else []) if w.urls & withdrawn.keys()}

    def title(key, platform=None, when=None, copy=False):
        row = posts[key]
        when = when or row["due"]
        source = f"CompanyCam job {row['project']}" if row.get("project") else "Stay Eden"
        note = clock_time(when) if same_time(when, row["due"]) else f"moved to {clock_time(when)}"
        return (f"{key.split('/')[1]} · {platform or key.split('/')[2]} · {source} · "
                + (f"a copy set for {clock_time(when)}" if copy else note))

    # Each calendar entry by itself: the Mini's own post and every copy.
    for i, entry in sorted(touched.items(), key=lambda item: (item[1]["media"], item[1]["platform"] or "", item[1]["time"])):
        gone = [media for media in entry["media"] if media in withdrawn]
        key, repeat = mine[i], any(about(withdrawn[media])[0] in again for media in gone)
        row = posts[key] if key else {}
        label = title(key or next(iter(withdrawn[gone[0]])), entry["platform"], entry["time"], copy=not key)
        if key and entry["own"] not in withdrawn:
            label += " · it also carried a withdrawn photo"
        if "gone" not in entry:
            if i in left:
                finished = False
                lines.append(f"NOT DELETED, delete it in Blotato's calendar now: {label}")
                continue
            if not (i in failed and past(entry["time"], now + SOON)):
                del data["calendar"][i]
                row["status"] = "withdrawn"
                lines.append(f"Deleted: {label}")
                continue
            entry["gone"] = "out"  # its time came during this check: not gone because of the delete
            if key:
                answers[key] = outcome(api, row)
        if entry["gone"] == "early" or entry.get("told") and not repeat:
            continue
        answer = answers.get(key)
        if answer == "published":
            lines.append(f"ALREADY PUBLISHED, remove it on the platform: {label}")
            entry["told"], row["status"] = True, "published"
        elif answer == "failed":
            lines.append(f"No longer in Blotato's calendar: {label}")
            del data["calendar"][i]
            row["status"] = "withdrawn"
        else:
            lines.append(f"MAY BE PUBLISHED, look for it on the platform: {label}")
            if past(entry["time"], now - DAY):  # until then asked again: Blotato may still say what happened
                entry["told"], row["status"] = True, "withdrawn"

    # The Mini's own posts that no entry above accounts for.
    for media, rows in withdrawn.items():
        for key, row in rows.items():
            platform, answer, entry = key.split("/")[2], answers[key], own.get(key)
            if entry and entry.get("gone") != "early":
                continue
            if answer == "published":
                if row["status"] != "published" or row["photo"] in again:
                    lines.append(f"ALREADY PUBLISHED, remove it on the platform: {title(key)}")
                row["status"] = "published"
                continue
            if row["status"] not in OPEN:
                continue
            others = {i: e for i, e in touched.items() if media in e["media"] and not mine[i]
                      and e["platform"] == platform and e.get("gone") != "early"}
            if others and not entry:  # one of these is the Mini's own post, and all are named above
                if all(i not in data["calendar"] or e.get("told") for i, e in others.items()):
                    row["status"] = "withdrawn"
                continue
            lost = answer in ("scheduled", "unknown")
            if answer != "failed" and past(row["due"], now) and (lost or not entry):
                lines.append(f"MAY BE PUBLISHED, look for it on the platform: {title(key)}")
                if past(row["due"], now - DAY):
                    row["status"] = "withdrawn"
            elif lost:
                finished = False
                lines.append(f"NOT FOUND, check Blotato's calendar for this post: {title(key)}")
            else:
                row["status"] = "withdrawn"
                lines.append(f"No longer in Blotato's calendar: {title(key)}")
    if finished and left:
        finished = False
        lines.append("NOT DELETED: a copy of a withdrawn photo is still in Blotato's calendar. Delete it there now.")
    return lines, finished


def match(w, platform, row):
    """How well a waiting post fits a ledger row: 0 is not at all. The same account, and its photo or its time."""
    if w.platform != platform or w.place not in (None, row.get("to")):
        return 0
    return 2 * (row.get("media") in w.urls) + same_time(w.time, row["due"])


def take_back(store, api, now, keys):
    """Delete posts Hank left out only after they were sent, and their copies on that feed. Returns lines for him."""
    rows = {key: store.data["posts"][key] for key in keys}

    def ids(key):
        row, platform = rows[key], key.split("/")[2]
        # A post with a photo is known by it. One without is known only by its account and time.
        return {w.id for w in calendar if match(w, platform, row) >= (2 if row.get("media") else 1)}

    calendar = waiting(api)
    before = {key: ids(key) for key in keys}
    for i in sorted(set().union(*before.values())):
        try:
            api.delete("/schedules/" + quote(i, safe=""))
        except RemoteError:
            pass  # the second look below decides, not this answer
    calendar, lines = waiting(api), []
    for key, row in rows.items():
        label = f"{key.split('/')[1]} · {LABELS[key.split('/')[2]]} · approved for {clock_time(row['due'])}"
        if ids(key):
            lines.append(f"NOT DELETED, delete it in Blotato's calendar now: {label}")
        elif before[key]:
            lines.append(f"Deleted: {label}")
            row["status"] = "dropped"
        else:
            lines.append(f"NOT FOUND in Blotato's calendar. If you did not delete it, look for it on the platform: {label}")
            row["status"] = "published" if past(row["due"], now) else "dropped"
    return lines


def strangers(data, calendar):
    """Waiting posts the ledger does not account for: made after the backup it was restored from, or by hand.

    One ledger row accounts for one calendar entry, in the same account, with its photo or at its time.
    So a second copy, and a post in another feed with the same photo, are both listed.
    """
    rows = [(key.split("/")[2], row) for key, row in data["posts"].items() if row["status"] in OPEN]
    pairs = sorted(((match(w, *row), i, j) for i, w in enumerate(calendar) for j, row in enumerate(rows)), reverse=True)
    accounted, used = set(), set()
    for score, i, j in pairs:
        if score and i not in accounted and j not in used:
            accounted.add(i)
            used.add(j)
    return [w for i, w in sorted(enumerate(calendar), key=lambda item: item[1].time or "") if i not in accounted]


def listed(data, posts):
    owners = {place(dest): BRANDS[draft["batch"]["brand"]] for draft in data["drafts"].values() if "batch" in draft
              for dest in draft["batch"]["destinations"].values()}
    slots = {post.id: f"fills the approved slot of {key.split('/')[1]}" for key, (post, _) in filled(data, posts).items()}
    slots |= {post.id: slots[post.id] + ", PHOTO UNKNOWN" for post in unprovable(data, posts)}
    return [
        "  " + " · ".join(filter(None, [clock_time(w.time) if w.time else "no time", owners.get(w.place),
                                        LABELS.get(w.platform, w.platform), w.text[:60], slots.get(w.id)]))
        for w in posts
    ]


def filled(data, posts):
    """{ledger key: (post, new row)}: which unsent slots of a previewed week these unknown posts already fill.

    A post fills the slot whose approved words or photo it carries on that feed, at any time, so one that
    Hank moved counts too. The row has the photo only if its address is known: that alone proves which it is.
    If he also left the slot out, the post is his own now: the slot stays empty, and the post stays.
    """
    left, found = list(posts), {}
    for preview in data["previews"]:
        dropped = preview.get("dropped", [])
        for brand in preview["brands"] if preview["state"] in ("open", "approved") else ():
            batch = data["drafts"][f"{brand}/{preview['week']}"]["batch"]
            for day in batch["days"]:
                address = data["uploads"].get(upload_key(brand, day)) if day["photo"] else None
                for platform in day["platforms"]:
                    key, to = f"{brand}/{day['time'][:10]}/{platform}", place(batch["destinations"][platform])
                    words = caption(brand, day, platform).split()
                    post = next((w for w in left if w.platform == platform and w.place in (None, to)
                                 and (w.text.split() == words or address in w.urls)), None)
                    if post and key not in data["posts"]:
                        left.remove(post)
                        photo = origin(day["photo"]["source"], address) if address in post.urls else {}
                        status = "dropped" if [day["id"], platform] in dropped else "scheduled"
                        found[key] = post, dict(status=status, due=day["time"], to=to, **photo)
    return found


def unprovable(data, posts):
    """Those that fill an Acacia slot with a photo the ledger cannot name: nobody could withdraw them."""
    return [post for key, (post, row) in filled(data, posts).items()
            if key.startswith("acacia/") and post.urls and "media" not in row]


def published(api, data, now):
    """Posts that went out since a week before the first previewed week that is not finished."""
    weeks = [p["week"] for p in data["previews"] if p["state"] in ("open", "approved")]
    if not weeks:
        return []
    since = datetime.fromisoformat(min(weeks)).replace(tzinfo=CT) - timedelta(days=7)
    found = []
    for item in pages(api.get, "/posts", source="all", status="published", limit=250, since=since.isoformat(),
                      until=now.isoformat()):
        account = item.get("account") or {}
        owner = account if item.get("platform") == "instagram" else account.get("subaccount") or {}
        found.append(Waiting(item["id"], item.get("platform"), owner.get("id"), item.get("postTime"),
                             set(item.get("mediaUrls") or []), item.get("text") or ""))
    return found


def end_hold(store, api, now, kept=()):
    """The comparison is finished. What is already public, or stays by Hank's choice, fills its slot for good."""
    data = store.data
    out = filled(data, published(api, data, now))
    data["posts"].update({key: dict(row, status="published") for key, (_, row) in out.items()})
    data["posts"].update({key: row for key, (_, row) in filled(data, kept).items()})
    data["compare"] = False
    store.save()


def find_photos(data, what, post=None, filed=()):
    """The photos Hank means: a CompanyCam job number (all its photos), or a preview's code and a post number.

    Every preview keeps the photo it showed under each number, so a code and a number never change
    meaning. A number alone is accepted only while it has meant one photo in every preview there is.
    filed: the photos CompanyCam has under that job now, because one can be moved there after its approval.
    """
    previews = data["previews"]
    if post is None and what.isdecimal():
        known = [(p["photo"], p["project"]) for preview in previews for p in preview.get("photos", {}).values()]
        known += [(row["photo"], row["project"]) for row in data["posts"].values() if row.get("photo")]
        for draft in data["drafts"].values():
            sources = [d["photo"]["source"] for d in draft.get("batch", {}).get("days", []) if d["photo"]]
            known += [(photo_ref(s), s.get("project_id")) for s in sources]
        if photos := {photo for photo, job in known if job == what or photo in filed}:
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
        rows = {key: row for key, row in data["posts"].items() if row.get("photo") == photo and row.get("media")}
        media = {row["media"] for row in rows.values()}
        posts = [e for e in data["calendar"].values() if media & set(e["media"]) and e.get("gone") != "early"]
        times = [(e["time"], e["platform"], "gone" in e) for e in posts]
        times += [
            (row["due"], key.split("/")[2], row["status"] == "published") for key, row in rows.items()
            if row["status"] in (*OPEN, "published")
            and not any(e["own"] == row["media"] and e["platform"] == key.split("/")[2] for e in posts)
        ]
        for when, platform, out in sorted(times, key=lambda t: (datetime.fromisoformat(t[0]), t[1] or "")):
            does = ("its time has passed: remove it on the platform yourself" if out or past(when, now)
                    else "will be deleted")
            lines.append(f"  {clock_time(when)} · {LABELS.get(platform, platform)} · {does}")
        if not times:
            lines.append("  no post with it is known to be in Blotato")
    return lines


def remove(store, api, now, photos):
    """Take these photos' posts out of Blotato's calendar now, and never use the photos again.

    The decision is saved first, so whatever fails here is finished by the next cycle.
    """
    store.data["removed"] = sorted(photos | set(store.data["removed"]))
    store.save()
    lines, finished = sweep(store, api, now, lambda _: "ok", again=photos)
    store.save()
    return lines, finished
