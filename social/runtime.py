"""One cycle on the Mini: sweep permissions, hand approved weeks to Blotato, draft, email Hank."""

import fcntl
import hashlib
import json
import os
import secrets
import unicodedata
from collections import Counter, defaultdict
from contextlib import suppress
from datetime import date, datetime, time, timedelta
from functools import cache, cached_property
from pathlib import Path
from urllib.parse import quote

from . import mail
from .api import MissingKey, pages, request, secret
from .claude import validate_limits
from .inbox import process_inbox
from .mail import flush, forget_daily, queue_email, valid_address
from .media import media_picker, photo_ref, recheck_company, recheck_repo
from .planner import (
    BRANDS, CT, FEEDS, LABELS, PREFIX, account, captions, has_posts, identity, last_slot, number, place, plan, render,
)
from .sources import check, refresh_repo
from .sweep import (
    CLI, FINAL, LEAD, LOOK, OPEN, OURS, OWN, UNKNOWN, ahead, clock_time, every, finished, had, headline, listed, message, monday,
    name, origin, ours, owner, read, recent, refusals, slots, sweep, taken_out, there, today, told, unknown, untold, when, words,
)
from .workflow import BadApproval, approval, occupied, schedule
from .writing import write_week

# Before each request that is at least this long after the last time: is everything that is due soon still allowed?
TURN = timedelta(minutes=5)
# A check that already took this long is slow: Hank hears of a deletion before it goes on.
SLOW = timedelta(minutes=2)

LEDGER = {
    "drafts": {},  # brand/week: captions, then the batch. brand/week/…: one that a new preview replaced
    "previews": [],  # one per issue: week, brands, code, exact body, state, its repository, the comments already
    # answered, the photo under each post number. "shut": its week is over or was stopped, and it is read no more.
    # "retired": the Mini closed it for a newer one
    "posts": {},  # brand/date/platform: what happened to it, its words, photo and job. "closed": when Hank closed it|which issue
    "uploads": {},  # brand/date/approved photo: its Blotato address. A closed week's are dropped: a new approval uploads again
    "ties": {},  # Blotato address: the photo, job and "day" behind it, and "closed" as above. Nothing ever removes one
    # What the next message to Hank is about. weeks: the issues he closed. unsent: old emails an update dropped
    "check": {"deleted": [], "weeks": [], "photos": [], "public": [], "late": [], "unsent": []},
    "restored": False,  # the ledger came from a backup: nothing is scheduled until Hank starts clean
    "start": "",  # after that: the Monday of the first week that is offered again
    "shown": {},  # every post that waited in the calendar, at each time and with each wording, when it was first and last
    # "seen", and since when it is "gone". Every warning, every free slot and every delete is worked out from this one list
    "refused": {},  # Blotato's ID of each post on it that is not deleted for certain: why. refused, missing, lost: see
    # `delete`. unread: the Mini could not look at it first. changed: two looks did not agree, until Hank is told
    "erased": {},  # Blotato's ID of each post that was deleted: its time|the upload, if the ID was proved
    "conflict": "",  # since when Blotato shows such a post again
    "doubt": [],  # posts that the last answer shows with a photo of the Mini, and the one before without one
    "removed": [],  # photos Hank took out for good
    "withdrawn": {},  # each withdrawn photo Hank is reminded of, whom to ask about it, and the photo posts that waited
    "settings": {},  # the last good label and mailbox: a broken config.json never stops a withdrawal
    "places": {},  # each account ID that Blotato itself reported under a brand's name: the brand
    "redraft": [],  # weeks Hank asked a new preview for
    "outbox": [],
    "mailed": {},
    "inboxSince": {},
    "inboxSeen": {},
}


def fingerprint(comments):
    """Changes when a comment is added, edited or deleted."""
    return hashlib.sha256(json.dumps([[c["id"], c["body"], c.get("edited")] for c in comments]).encode()).hexdigest()[:16]


# The name of the ledger's last save, kept apart from the ledger. Backups leave Caches out, so a restored
# ledger does not match it. A first start has neither.
MARK = Path.home() / "Library/Caches/social-autopilot/last-save"


class State:
    """Run one cycle at a time and fsync each write intent before contacting the API.

    Nobody may be asked anything inside this block: the permission check waits for the lock.
    """

    def __init__(self, root):
        self.root = root
        self.file = root / "state.json"

    def __enter__(self):
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.lock = (self.root / "lock").open("a")
        try:
            fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            saved = json.loads(self.file.read_text()) if self.file.exists() else {}
            fresh = json.loads(json.dumps(LEDGER))
            self.data = fresh | saved | {"check": fresh["check"] | saved.get("check", {})}
            if isinstance(self.data["refused"], list):  # an earlier version did not keep why
                self.data["refused"] = dict.fromkeys(self.data["refused"], "refused")
            for row in self.data["posts"].values():  # an earlier version kept these only in the row
                row.setdefault("time", row.get("due"))
                if row.get("media"):
                    self.data["ties"].setdefault(row["media"], {k: row[k] for k in ("project", "photo", "version")})
            for key, media in [*((k, row.get("media")) for k, row in self.data["posts"].items()), *self.data["uploads"].items()]:
                self.data["ties"].get(media, {}).setdefault("day", "/".join(key.split("/")[:2]))
            for what in [*self.data["posts"].values(), *self.data["ties"].values()]:
                if "|" not in what.get("closed", "|"):  # an earlier version did not keep when
                    what["closed"] = f"{what['closed'][:10]}T00:00-06:00|{what['closed']}"
            # An earlier version's email can be out of date by now. Hank gets a fresh list instead.
            self.data["check"]["unsent"] += [note["subject"] for note in self.data["outbox"] if "only" not in note]
            self.data["outbox"] = [note for note in self.data["outbox"] if "only" in note]
            if (saved or MARK.exists()) and not (MARK.exists() and MARK.read_text() == saved.get("save")):
                self.data.update(restored=True, outbox=[], check={part: [] for part in LEDGER["check"]})
        except BaseException:
            self.lock.close()
            raise
        return self

    def save(self):
        self.data["save"] = secrets.token_hex(8)
        tmp = self.root / "state.tmp"
        with tmp.open("w") as out:
            out.write(json.dumps(self.data, sort_keys=True))
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp, self.file)
        fd = os.open(self.root, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
        MARK.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        MARK.write_text(self.data["save"])

    def __exit__(self, *_):
        self.lock.close()


EXAMPLE = Path(__file__).resolve().parents[1] / "config.example.json"


def wrong_settings(example, cfg, name=""):
    """What is wrong, by the setting's name. Every setting of config.example.json is needed: none has a default."""
    if isinstance(example, dict):
        if not isinstance(cfg, dict):
            return [f"{name or 'the file'} is not a group of settings"]
        found = [f"{name}{'.' * bool(name)}{key} is not a setting; check its spelling" for key in cfg if key not in example]
        for key, part in example.items():
            path = f"{name}{'.' * bool(name)}{key}"
            found += wrong_settings(part, cfg[key], path) if key in cfg else [f"{path} is missing"]
        return found
    if type(cfg) is not type(example):
        return [f"{name} must be {'text in quotes' if isinstance(example, str) else 'a whole number'}"]
    if isinstance(cfg, str) and not cfg.strip():
        return [f"{name} is blank"]
    return [f"{name} is not filled in"] if isinstance(cfg, str) and cfg.startswith("<") else []


def validate_config(cfg):
    if found := wrong_settings(json.loads(EXAMPLE.read_text()), cfg):
        raise ValueError("; ".join(found))
    validate_limits(cfg["claude"])
    if cfg["approverId"] < 1:
        raise ValueError("approverId is not a GitHub numeric ID")
    if not valid_address(cfg["notificationEmail"]):
        raise ValueError("notificationEmail is not one email address")
    used = set()
    for brand in BRANDS:
        for platform, dest in cfg["brands"][brand]["targets"].items():
            if (platform, place(dest)) in used:
                raise ValueError(f"brands.{brand}.targets.{platform} is the same account as another brand's")
            used.add((platform, place(dest)))


def read_settings(file):
    """(settings, None), or (whatever could be read, what is wrong with it)."""
    cfg = {}
    try:
        cfg = json.loads(file.expanduser().read_text())
        validate_config(cfg)
    except Exception as exc:  # noqa: BLE001 - these texts name settings and never quote a value
        why = str(exc) if type(exc) is ValueError else f"the file cannot be read ({type(exc).__name__}: {exc})"
        return cfg if isinstance(cfg, dict) else {}, why
    return cfg, None


def withdrawal_settings(cfg, saved, problem):
    """(label, mailbox): all that taking a post down needs. While anything is wrong with config.json, the label is the last one
    that came from a good file, never a default: another one would keep the wrong posts. None: no label was ever known."""
    label = saved.get("label") if problem else cfg["brands"]["acacia"]["photoPermissionTag"]
    mailbox = cfg.get("notificationEmail")
    return label, mailbox if valid_address(mailbox) else saved.get("mailbox")


def plain(name):
    """How two names are compared, everywhere: spaces, capitals and a leading @ make no difference."""
    return " ".join(unicodedata.normalize("NFKC", name).split()).removeprefix("@").casefold()


def check_destinations(brand, cfg, api):
    """({platform: configured IDs plus the name Blotato reports}, [(platform, problem)]).

    config.json holds each ID and the name Hank read on the profile itself. Blotato must report that name for that ID, and for
    no other place under the same login. A destination that fails is left out. A lookup that fails raises: it is retried."""
    accounts = {(item.get("platform"), item["id"]): item for item in api.get("/users/me/accounts")["items"]}
    other = next(b for b in BRANDS if b != brand)
    resolved, problems = {}, []
    for platform, target in cfg["brands"][brand]["targets"].items():
        aid = target["accountId"]
        if not (login := accounts.get((platform, aid))):
            problems.append((platform, "not connected"))
            continue
        names = []
        if platform == "instagram":
            handle = str(login.get("username") or "").strip()
            name = "@" + handle if handle else ""
        else:
            subs = api.get("/users/me/accounts/" + quote(aid, safe="") + "/subaccounts")["items"]
            names = [plain(str(s.get("name") or "")) for s in subs]
            match = [s for s in subs if s.get("accountId") == aid and s.get("id") == place(target)]
            if len(match) != 1:
                problems.append((platform, "not connected"))
                continue
            name = str(match[0].get("name") or "").strip()
        if not name:
            problems.append((platform, "reported without a name"))
        elif other in name.casefold():
            problems.append((platform, "named for the other brand"))
        elif plain(name) != plain(target["name"]):
            problems.append((platform, "not the account named in config.json"))
        elif names.count(plain(name)) > 1:
            problems.append((platform, "one of two places with the same name"))
        else:
            resolved[platform] = dict(target, name=name)
    return resolved, problems


def in_week(key, week):
    """Whether a ledger row's slot is in the week that starts on this Monday."""
    return week <= key.split("/")[1] < (date.fromisoformat(week) + timedelta(days=7)).isoformat()


def request_preview(store, today, week=None):
    """Retire a week's previews and drafts, so the next cycle drafts it again under a new code. Returns the week, or None when
    there is nothing to replace. Only posts that never reached Blotato are offered again."""
    data = store.data
    known = {p["week"] for p in data["previews"]} | {key.split("/")[1] for key in data["drafts"]}
    current = [w for w in known if date.fromisoformat(w) + timedelta(days=7) > today and week in (None, w)
               and w >= data["start"]]
    if not current:
        return None
    week = max(current)
    for preview in data["previews"]:
        if preview["week"] == week:
            preview["state"] = "replaced"
    for key, row in list(data["posts"].items()):
        if in_week(key, week) and row["status"] in ("held", "refused", "dropped", "missed", "hand"):
            del data["posts"][key]
    for brand in BRANDS:
        if "batch" in (old := data["drafts"].pop(f"{brand}/{week}", {})):
            data["drafts"][f"{brand}/{week}/{old['batch'].get('nonce')}"] = old  # a post like one of it can still wait
    data["redraft"] = sorted({week, *data["redraft"]})
    store.save()
    return week


def start_clean(store, today):
    """After a restored backup nobody knows what was approved since. So no week that begins within 14 days is offered, and
    no earlier preview can approve anything. Returns the Monday of the first week after that."""
    data, first = store.data, today + timedelta(days=21 - today.weekday())
    for preview in data["previews"]:
        if preview["state"] in ("open", "approved"):
            preview["state"] = "outdated"
    data.update(restored=False, redraft=[], start=first.isoformat())
    queue_email(store, " + ".join(BRANDS.values()) + f" · the next preview is for the week of {first}",
                "The Mini's records are from a backup. It cannot know what was approved since, so it offers nothing for any week "
                f"that begins before {first:%A, %B %d}. That week's preview comes in the week before it. Posts that wait in "
                "Blotato still go out. If you need others until then, make them there: https://my.blotato.com")
    return first


NOT_SCHEDULED = {
    "dropped": "left out by you",
    "missed": "its time had passed, or was under 5 minutes away",
    "withdrawn": "its photo was withdrawn",
}
EARLIER = {
    "uncertain": "UNKNOWN: look for it in Blotato's calendar before making it by hand",
    "scheduled": "already handed to Blotato",
    "withdrawn": NOT_SCHEDULED["withdrawn"],
}


class Cycle:
    """Every step runs on its own: one that fails emails Hank once a day and leaves the others running."""

    def __init__(self, cfg, store, api, issues=None, writer=None, clock=lambda: datetime.now(CT), problem=None):
        self.cfg, self.store, self.api, self.writer, self.clock = cfg, store, api, writer, clock
        self.open_issues, self.repos = issues, {}  # called with a repository's name, after the permission sweep
        self.issues = None  # for writing and approving: needs good settings. Reading a closing does not
        self.clear = set()  # weeks whose issues were read in this cycle, and that Hank did not stop
        self.failed = False
        self.found, self.fetched = {}, False
        self.began = self.looked = clock()
        self.busy, self.sent, self.reminded, self.mute = False, 0, False, False
        api.send, self.fetch = self.timed(api.send), self.timed(request)
        self.problem = problem  # what is wrong with config.json: then only withdrawals run
        self.label, self.mailbox = withdrawal_settings(cfg, store.data["settings"], problem)
        if not problem:
            store.data["settings"] = dict(label=self.label, mailbox=self.mailbox)

    @property
    def today(self):
        return self.clock().astimezone(CT).date()

    def timed(self, send):
        """Requests can be slow, so the time is looked at before each one that only reads."""
        def one(method, *args, **more):
            if method == "GET" and not self.busy and self.clock() - self.looked >= TURN:
                self.busy = True
                try:
                    self.step("check of the next hour", self.look_ahead)
                finally:
                    self.busy, self.looked = False, self.clock()
            return send(method, *args, **more)

        return one

    def look_ahead(self):
        """Was a week closed, or the photo of a post of the next hour withdrawn? Without the calendar, which takes long."""
        self.closings()
        self.permissions()
        self.early(True)

    def early(self, now=False):
        """The first email: at once if Hank must delete a post he made by hand, or if this check is slow."""
        data, clock = self.store.data, self.clock()

        def news():
            return len(data["check"]["deleted"] + data["check"]["late"] + refusals(data, clock))

        if not self.mute and (untold(data, clock) or (now or clock - self.began >= SLOW) and news() > self.sent):
            _, count, text = message(self.store, self.api, self.clock, True)
            self.mute = True  # what must go is deleted whatever Mail does, and the end of the cycle tries again
            with suppress(Exception):
                mail.send_email(self.mailbox, headline(count, "open Blotato's calendar now"), text)
                told(self.store, clock, done=False)
                self.mute = False
            self.sent = news()  # without what this email named

    def run(self):
        forget_daily(self.store)
        self.check()
        if not self.problem:
            self.step("approvals repository", self.connect)
        self.closings()
        with suppress(Exception):  # at once, before anything that takes long. If Mail fails, the end of the cycle says so
            self.send_mail()
        if self.problem:
            self.broken_settings()
        else:
            self.everything_else()
        self.send_mail()
        return not self.failed

    def send_mail(self):
        self.tell_check()
        self.tell_doubles()
        flush(self.store, self.mailbox)

    def closings(self):
        for week in sorted({p["week"] for p in self.store.data["previews"]}):
            self.look_for_closing(week)

    def broken_settings(self):
        self.failed = True
        self.tell(
            BRANDS, "config.json needs attention",
            f"The Mini cannot use its settings: {self.problem}.\n\nNothing is drafted, approved or scheduled until "
            f"config.json is corrected. {self.check_goes_on()}. Closing a week's issue still stops the week, and "
            "`remove` still works.",
            once=f"{self.today}/settings/{self.problem}",
        )

    def check_goes_on(self):
        return (f"Photo permission is still checked, with the last good label “{self.label}”" if self.label
                else "No permission label is known yet, so only photos you removed are taken down")

    def everything_else(self):
        if self.store.data["restored"]:
            self.tell(
                BRANDS, "the Mini's records are from a backup, and nothing new is scheduled",
                f"{LOOK}: https://my.blotato.com\n\nThe Mini does not know the posts that were made after the backup. It "
                "cannot delete them when a photo is withdrawn or when you close their week's issue: do that in Blotato's "
                f"calendar yourself.\n\nTo go on with a clean week, run this on the Mini:\n{CLI} start-clean",
                once=f"{self.today}/restored",
            )
        elif self.issues:
            self.step("approvals", self.approvals)
            self.step("weekly draft", self.weekly)
        self.step("finished weeks", self.finish)
        for brand in BRANDS:
            self.step("inbox", self.inbox, brand, brands=[brand])
        self.step("photo cleanup", self.purge)

    def connect(self):
        issues = self.github({})
        issues.check(self.cfg["approverId"])
        self.issues = issues

    def look(self):
        return read(self.store, self.api, self.clock)

    def tell_check(self):
        """After a closing or a withdrawal, and while a post that only Hank can delete waits in such a place: one message, built
        when it is sent. If Mail fails, the next cycle builds a new one. If the calendar cannot be read, he is told to look,
        once a day and at each new closing or withdrawal, and gets the list when it can."""
        data, now, check = self.store.data, self.clock(), self.store.data["check"]
        pressing = untold(data, now, timedelta() if self.reminded else FINAL)
        if not (pressing or any(check.values())):
            return
        once = today(now, "/".join(["look", *check["weeks"], *check["photos"], *check["public"], *finished(data)]))
        whole, count, text = message(self.store, self.api, self.clock)
        if whole or pressing or once not in data["mailed"]:
            mail.send_email(self.mailbox, headline(count, "open" + LOOK.removeprefix("Open")), text)
        self.reminded = True
        if not whole:
            self.failed = data["mailed"][once] = True
        told(self.store, now, whole)

    def step(self, name, run, *args, brands=BRANDS, alarm=None):
        once = "/".join([str(self.today), *brands, name])
        try:
            result = run(*args)
            if brands is BRANDS and self.store.data["mailed"].pop(once, None):  # it works again: the next failure is news
                self.store.save()
            return result
        except Exception as why:  # noqa: BLE001 - the type only: messages can carry private text
            self.failed, exc = True, why.__cause__ or why
            status = f", HTTP {exc.status}" if getattr(exc, "status", 0) else ""
            status += f": {exc}" if isinstance(exc, MissingKey) else ""
            self.tell(
                brands, alarm or f"{name} needs attention",
                f"The {name} step stopped ({type(exc).__name__}{status}). The Mini tries again every 15 minutes. "
                "This email comes once a day while it lasts. "
                + ("Until it works again, closing the issue stops nothing. " if alarm else "")
                + "If a post must not go out meanwhile, delete it in Blotato's calendar: https://my.blotato.com",
                once=once,
            )

    def tell(self, brands, subject, body, once=None, only=None):
        """The subject starts with the brand. Only what both brands share, such as the approval, names both."""
        queue_email(self.store, " + ".join(BRANDS[b] for b in brands) + " · " + subject, body, once=once, only=only,
                    daily=(once or "").startswith(str(self.today)))

    def destinations(self, brand):
        if brand not in self.found:
            resolved, problems = check_destinations(brand, self.cfg, self.api)
            for platform, problem in problems:
                self.tell(
                    [brand], f"{LABELS[platform]} is {problem}",
                    "Nothing new is scheduled there until it is fixed. Check the connection in Blotato, and the ID and "
                    f"name in config.json. `{CLI} check-accounts` shows both.",
                    once=f"{self.today}/{brand}/{platform}",
                )
            self.found[brand] = resolved
            self.store.data["places"].update({account(p, target): brand for p, target in resolved.items()})
        return self.found[brand]

    # Permission

    @cached_property
    def company_key(self):
        return secret("COMPANYCAM_API_KEY")

    def permitted(self, tie):
        source = dict(kind="companycam", id=tie["photo"].split("/")[1], project_id=tie["project"], version=tie["version"])
        try:
            return recheck_company(source, self.company_key, self.fetch, permission_tag=self.label) if self.label else "retry"
        except Exception:  # noqa: BLE001 - one unusable answer never stops the check of the other photos
            return "retry"

    def check(self, photo=None):
        """The short check has its own name: its success says nothing about the calendar."""
        return self.step("check of the next hour" if self.busy else "permission sweep", self.permissions, photo)

    def permissions(self, photo=None):
        """Every cycle, for every photo still in the calendar. Returns the photos that could not be checked."""
        data = self.store.data
        found = sweep(self.store, self.api, self.clock, self.permitted, self.early, photo, brief=self.busy)
        if not found:
            return None
        unchecked, here = found
        if data["conflict"] and not recent(data["conflict"], self.clock()):
            self.tell(
                BRANDS, "Blotato shows deleted posts again",
                f"{LOOK}: https://my.blotato.com\n\nFor more than an hour Blotato has shown posts again whose delete it had "
                "confirmed. The Mini cannot delete them and cannot tell whether they go out. Delete them there. Until then "
                "nothing new is scheduled.",
                once=f"{self.today}/conflict",
            )
        # The daily reminder, unless a message is due anyway.
        if not data["check"]["photos"] and today(self.clock(), "photos") not in data["mailed"]:
            data["check"]["photos"] = sorted(name(photo, tie["project"]) for photo, tie in data["withdrawn"].items()
                                             if not here.isdisjoint(tie["waited"]))
        if unchecked:
            self.failed = True
            self.tell(
                ["acacia"], "photo permission could not be checked",
                f"At {self.clock().astimezone(CT):%I:%M %p} CT CompanyCam gave no usable answer about these photos. The Mini "
                "asks again every 15 minutes, and deletes its own post if it cannot check the photo in the last hour before "
                "its time. If a post must not go out, delete it in Blotato's calendar: https://my.blotato.com\n\n"
                + "\n".join(unchecked),
                once="/".join([str(self.today), "unchecked", *unchecked]),
            )
            self.company_key  # noqa: B018 - if it is the key that is missing, the email about this step names it
        self.store.save()
        return unchecked

    def tell_doubles(self):
        """Two posts on one account at the same time, worked out after this check's deletions. If Mail fails, the next one does."""
        data, index, found = self.store.data, slots(self.store.data), defaultdict(list)
        for post in ahead(data, self.clock()):
            found[post.place, when(post)].append(post)
        for (to, time), posts in found.items():
            once = "/".join([to, str(time.timestamp()), *sorted(post.id for post in posts), "double"])
            if len(posts) > 1 and to in data["places"] and once not in data["mailed"]:
                what = number(index[to, time][0]["key"]) if index[to, time] else clock_time(posts[0].time)
                mail.send_email(
                    self.mailbox, f"{BRANDS[data['places'][to]]} · {what} · {LABELS[posts[0].platform]} has more than one post",
                    "Blotato shows these posts on the same account at the same time. The Mini cannot tell which one you want, so "
                    "it leaves them all. Delete what must not go out: https://my.blotato.com\n\n"
                    + "\n".join(listed(data, posts, since=self.began)))
                data["mailed"][once] = True
                self.store.save()

    def recheck(self, photo):
        """The photo behind an approved post must still be there, unchanged and, for Acacia, permitted."""
        source = photo["source"]
        if not taken_out(self.store.data).isdisjoint({photo_ref(source), photo["sha"]}):
            return "held"
        brand = "acacia" if source["kind"] == "companycam" else "eden"
        verdict = self.permitted(origin(photo)) if brand == "acacia" else "retry"
        if brand == "eden":
            with suppress(Exception):  # an unanswered check never clears a photo
                if not self.fetched:
                    refresh_repo(self.cfg["edenRepo"])
                    self.fetched = True
                verdict = recheck_repo(source, self.cfg["edenRepo"])
        if verdict == "retry":
            self.failed = True
            self.tell(
                [brand], "a photo could not be checked",
                "Its approved posts wait and are tried again every 15 minutes until their time.",
                once=f"{self.today}/{brand}/recheck",
            )
        return verdict

    # Approval

    def batches(self, preview):
        return [self.store.data["drafts"][f"{b}/{preview['week']}"]["batch"] for b in preview["brands"]]

    def github(self, preview):
        """The repository is saved with each issue: no change in config.json can hide a closing."""
        repo = preview.get("repo") or self.cfg.get("operationsRepo")
        if repo not in self.repos:
            self.repos[repo] = self.open_issues(repo)
        return self.repos[repo]

    def previews(self, week):
        return [p for p in self.store.data["previews"] if p["week"] == week]

    def watched(self, week):
        """The week's issues that can still stop it. The last one stays open for Hank, and the Mini closes the others."""
        return [p for p in self.previews(week) if "issue" in p and "shut" not in p]

    def rows(self, week):
        """The week's posts that went to Blotato, or may have, from any preview. Of a withdrawn one a second can still wait."""
        return {key: row for key, row in self.store.data["posts"].items()
                if row["status"] in OWN and in_week(key, week)}

    def look_for_closing(self, week):
        self.step(f"issue check for {week}", self.watch, week,
                  alarm=f"closing the issue for {week} will not work now, delete the posts in Blotato")

    def watch(self, week):
        """Did Hank close an issue of this week? Any closing stops the whole week, also of an issue that a newer one replaced.
        Otherwise his comments are answered, and a replaced issue is closed. That one is read once more after that, because
        Hank may have closed it just before."""
        previews = self.watched(week)
        for preview in reversed(previews):  # an old issue that cannot be read must not hide a closing of the open one
            github, number = self.github(preview), preview["issue"]
            old = preview is not previews[-1] or preview["state"] == "over"
            try:
                seen = github.read(number)
            except Exception:  # noqa: BLE001 - the open issue was read, and this one was closed before
                if old and preview.get("retired"):
                    continue
                raise
            if self.issues and old and not seen["closed"] and seen["open"]:
                github.close(number)
                seen = github.read(number)
            if seen["closed"]:
                self.stop(week, preview)
                return
            if self.issues and not self.store.data["restored"]:
                self.step(f"approval of {week}", self.answer, preview, seen, brands=preview["brands"])
                if old:
                    preview["retired"] = True
                    self.store.save()
        self.clear.add(week)

    def stop(self, week, closed):
        """Nothing more of this week is scheduled from any preview there is, and the posts the Mini made for it are deleted."""
        data, previews = self.store.data, self.previews(week)
        if week in data["redraft"] and any(p["state"] != "replaced" for p in previews):
            data["redraft"].remove(week)  # asked for before the issue that Hank closed now
        if week not in data["redraft"]:
            for preview in previews:
                preview["state"] = "cancelled"
        at, label = self.clock().astimezone(CT).isoformat(), f"{week} · {closed['code']}"
        for key, draft in data["drafts"].items():
            if key.split("/")[1] == week:
                draft.setdefault("closed", at)
        for what in [*self.rows(week).values(), *(tie for tie in data["ties"].values() if in_week(tie["day"], week))]:
            what.setdefault("closed", f"{at}|{label}")
        data["uploads"] = {key: media for key, media in data["uploads"].items() if not in_week(key, week)}
        if not closed.get("noticed"):  # each closing is told at once, also a second one of the same week
            data["check"]["weeks"].append(label)
        closed["noticed"] = True
        self.store.save()
        self.check()  # it deletes them now, and in every cycle while one can still turn up
        if self.waiting_weeks([week], ahead(data, self.clock())) or any(
                row["status"] in OPEN and row.get("deleted") for row in self.rows(week).values()):
            self.failed = True
        else:
            for preview in self.watched(week):
                self.shut(preview)
            self.clear.add(week)

    def shut(self, preview):
        """Close an issue and never read it again. A closing that failed is tried again, but not for ever: Hank may
        have deleted the issue."""
        try:
            self.github(preview).close(preview["issue"])
        except Exception:  # noqa: BLE001 - see above
            if not preview.get("retired") and self.today < date.fromisoformat(preview["week"]) + timedelta(days=9):
                raise
        preview["shut"] = True
        self.store.save()

    def stop_line(self, week):
        """How to stop what waits, with the link to the one issue that is open."""
        last = [p for p in self.previews(week) if "issue" in p][-1]
        return ("To stop the whole week for both brands, close its issue. The Mini then deletes what it can prove it made, and "
                "names the rest for you. Whether a post shows a photo now does not tell you which it is: "
                + self.github(last).link(last["issue"]))

    def answer(self, preview, seen):
        """Hank's comments. While the preview is open his latest one is an approval or it is not. Once one is used,
        or the preview is replaced, no comment counts any more. Each change is answered once."""
        week = preview["week"]
        mine = [c for c in seen["comments"] if (c.get("user") or {}).get("id") == self.cfg["approverId"]]
        said, still_open = fingerprint(mine), preview["state"] == "open"
        if said == preview.get("heard", None if still_open else said):
            return
        preview["heard"] = said
        if not still_open:
            self.tell(
                preview["brands"], f"the week of {week}: your comment changed nothing",
                "An approval is final, and a preview that was replaced or is out of date approves nothing. What you wrote, "
                "edited or deleted there has no effect: posts in Blotato's calendar still go out.\n\n"
                f"{self.stop_line(week)}\n\nFor another version, run this on the Mini after that:\n"
                f"{CLI} new-preview --week {week}\n\n"
                "To change or delete one post, use Blotato's calendar: https://my.blotato.com",
                only=(preview["code"], [preview["state"]]),
            )
        elif mine:
            try:
                if seen["body"] != preview["body"]:
                    raise BadApproval("The preview's text was edited on GitHub, so it cannot be approved any more and "
                                      "nothing was scheduled. For a fresh one, run this on the Mini:\n"
                                      f"{CLI} new-preview --week {week}")
                numbers = [day["id"] for batch in self.batches(preview) for day in batch["days"]]
                preview.update(approval=dict(drop=approval(mine[-1], preview["code"], numbers), at=self.clock().isoformat()),
                               state="approved")
            except BadApproval as exc:
                self.tell(preview["brands"], f"your comment on the week of {week} was not used",
                          f"{exc}\n\nThe preview: {self.github(preview).link(preview['issue'])}",
                          only=(preview["code"], ["open"]))
        self.store.save()

    def approvals(self):
        for preview in self.store.data["previews"]:
            if preview["state"] in ("open", "approved"):
                self.step(f"approval of {preview['week']}", self.go_on, preview, brands=preview["brands"])

    def go_on(self, preview):
        """Schedule an approved preview, if its week's issues were read in this cycle and none was closed."""
        self.open_preview(preview)
        week = preview["week"]
        if preview["state"] == "cancelled" or week not in self.clear and not self.ended(week):
            return
        if identity(self.batches(preview)) != preview["code"]:
            preview["state"] = "outdated"
            self.tell(
                preview["brands"], f"the preview for the week of {week} is out of date",
                "The tool was updated and its wording is no longer what the preview shows. Nothing more from this preview "
                f"is scheduled. Posts that were already handed to Blotato still go out. {self.stop_line(week)}\n\n"
                f"For a new preview, run this on the Mini:\n{CLI} new-preview --week {week}",
                only=(preview["code"], ["outdated"]),
            )
        elif preview["state"] == "approved":
            self.hand_over(preview)

    def still_on(self, preview):
        """Asked right before each send: the preview is approved, and its week's issues are read again."""
        self.clear.discard(preview["week"])
        self.look_for_closing(preview["week"])
        return preview["state"] == "approved" and preview["week"] in self.clear

    def ended(self, week):
        return self.today >= date.fromisoformat(week) + timedelta(days=7)

    def waiting_weeks(self, weeks, posts):
        """Those of these weeks that one of these posts of the Mini came from, wherever it is now."""
        return {week for post in posts for tie in ours(self.store.data, post) for week in weeks if in_week(tie["day"], week)}

    def finish(self):
        """Close the issue of a past week once the Mini finds none of its own posts there. Until then closing it stops them."""
        over = [week for week in sorted({p["week"] for p in self.store.data["previews"]}) if self.watched(week)
                and self.ended(week) and not any(p["state"] == "approved" for p in self.previews(week))]
        here = [*self.look(), *ahead(self.store.data, self.clock(), missing=True)] if over else ()
        for week in {*over} - self.waiting_weeks(over, here):
            for preview in self.watched(week):
                preview["state"] = "over"
                self.shut(preview)

    def unproved(self, rows):
        """Each of these posts that no entry of the calendar is proved to be, by slot and feed, also if none shows yet. Then
        every entry that can be one of them, as it is now."""
        data, lines = self.store.data, []
        rows = {key: row for key, row in rows.items() if unknown(row)}
        for media, what in ((False, "ONLY YOU can delete these, by hand in Blotato's calendar. The Mini sent them without a photo, so "
                             "nothing proves which entry each one is. It deletes none, also not when you close the week, and "
                             "whatever the entry shows by then:"),
                            (True, "Not recognised in Blotato's calendar yet. The Mini can still learn which entry one of these is, "
                             "and can then delete it whatever it shows. Until then it deletes one only while it shows the Mini's "
                             "photo, and otherwise only you can:")):
            if found := [f"  {number(key)} · {LABELS[key.split('/')[2]]} · sent for {clock_time(row['due'])} · "
                         + (EARLIER["uncertain"] if row["status"] == "uncertain" else "handed to Blotato, UNKNOWN which entry it is")
                         for key, row in rows.items() if bool(row.get("media")) is media]:
                lines += ["", what, *found]
        if posts := [post for post in ahead(data, self.clock()) if any(
                row.get("media") in post.urls and row["to"] == post.place or key in {one.get("key") for one in owner(data, post)[1]}
                for key, row in rows.items())]:
            lines += ["", "Blotato shows these now, and each can be one of them:", *listed(data, posts)]
        return lines

    def earlier(self, week, brands=BRANDS, own=()):
        """What earlier previews of this week already did, at the time each post has now. Then what nothing proves."""
        groups, rest = {}, {}
        for key, row in sorted(self.store.data["posts"].items()):
            brand, day, platform = key.split("/")
            if brand in brands and in_week(key, week) and key not in own and row["status"] in EARLIER:
                if unknown(row):
                    rest[key] = row
                else:
                    groups.setdefault((list(EARLIER).index(row["status"]), brand, day, row["time"]), []).append(platform)
        return [f"{number(f'{brand}/{day}')} · {clock_time(time)} · {', '.join(LABELS[p] for p in FEEDS[brand] if p in feeds)} · "
                f"{[*EARLIER.values()][status]}" for (status, brand, day, time), feeds in sorted(groups.items())] + self.unproved(rest)

    def hand_over(self, preview):
        """The email about each brand is sent at once and saved as sent after that: one that Mail did not take, or that waits for
        the calendar, is worked out again from the next answer, and a slot that is free by then is open again."""
        left = [b for b in self.batches(preview) if f"{preview['code']}/{b['brand']}/done" not in self.store.data["mailed"]]
        done = [b for b in left if preview["state"] == "approved"
                and self.step("scheduling", self.hand_over_brand, preview, b, brands=[b["brand"]])]
        if preview["state"] != "approved" or self.step("calendar", self.look, brands=preview["brands"]) is None:
            return  # Hank closed the issue meanwhile, or nobody knows what is there now
        if all([preview["state"] == "approved" and self.report(preview, b) for b in done]) and done == left:
            preview["state"] = "done"
            self.store.save()

    def report(self, preview, batch):
        data, brand, lines, own, count, rest = self.store.data, batch["brand"], [], {}, 0, {}
        for day, platform, what in every(batch):
            key, post, waits = what["key"], f"{day['id']} · {LABELS[platform]}", there(data, what)
            if key not in data["posts"]:
                row = occupied(data, what, self.clock(), preview["approval"].get("at", ""))
                if data["conflict"] or not row:
                    return False  # the post that took it is gone: the slot is open again, or will be at the next check
                rest[key] = dict(due=day["time"], time=day["time"]) | row
            row = own[key] = rest.get(key) or data["posts"][key]
            count += row["status"] == "scheduled"
            if row["status"] == "hand":
                lines += [self.filler(post, other) for other in waits]
            elif row["status"] not in OPEN:
                lines.append(f"Not scheduled: {post} · {row.get('reason') or NOT_SCHEDULED.get(row['status'], row['status'])}")
        lines.append(f"{BRANDS[brand]}: {count} posts were handed to Blotato.")
        lines += self.unproved(own)
        if earlier := self.earlier(preview["week"], [brand], own):
            lines += ["", "From an earlier preview of this week, and not counted above:", *earlier]
        lines += ["", "Edit or delete them in Blotato's calendar: https://my.blotato.com",
                  "Changing the picture or the words does not protect a post that the Mini made: if you close the week, or its photo "
                  "is withdrawn, the Mini can still delete it. For anything you want to keep, make a separate new post, not a copy.",
                  self.stop_line(preview["week"])]
        if numbers := [n for n in sorted(preview["photos"]) if n.startswith(PREFIX[brand])]:
            lines.append(f"To take out a photo, for example {numbers[0]}, run this on the Mini: "
                         f"{CLI} remove {preview['code']} {numbers[0]}")
        mail.send_email(self.mailbox, f"{BRANDS[brand]} · week of {preview['week']} was handed to Blotato", "\n".join(lines))
        data["posts"].update(rest)
        data["mailed"][f"{preview['code']}/{brand}/done"] = True
        self.store.save()
        return True

    def filler(self, slot, post):
        """What the email says about a slot that this post took."""
        who, sent = owner(self.store.data, post)
        if who is OURS:  # from another week, or another day
            return (f"Already filled: {slot} · the Mini's own post {number(sent[0]['day'])} from the week of "
                    f"{monday(sent[0]['day'][-10:] + 'T18:00Z')} waits there, so it made no second one. Closing that week deletes it")
        return (f"Filled by {'UNKNOWN' if who is UNKNOWN else 'you'}: {slot} · a post is there already, so the Mini made none "
                + ("and is checking whether that one is its own" if post.id in self.store.data["doubt"] else "and deletes none"))

    def hand_over_brand(self, preview, batch):
        if last_slot(batch) < self.clock():
            return True
        check(batch["brand"], self.cfg, captions(batch), live=True)
        return schedule(
            batch, preview["approval"]["drop"], self.store, self.api, self.clock, current=self.destinations(batch["brand"]),
            recheck=self.recheck, photo=self.photo, gbp_count=self.gbp_counter(batch), look=self.look,
            go=lambda: self.still_on(preview), sweep=lambda photo: self.check(photo) is not None,
            start=preview["approval"].get("at", ""),
        )

    def gbp_counter(self, batch):
        """Posts Blotato already has for the location on a day: scheduled, published or made by hand."""
        @cache
        def found():
            start = datetime.combine(date.fromisoformat(batch["week"]), time(), CT)
            location = batch["destinations"]["googlebusiness"]["locationId"]
            return Counter(
                datetime.fromisoformat(post["postTime"]).astimezone(CT).date()
                for post in pages(self.api.get, "/posts", source="all", limit=250, since=start.isoformat(),
                                  until=(start + timedelta(days=7)).isoformat())
                if ((post.get("account") or {}).get("subaccount") or {}).get("id") == location
                and post.get("platform", "googlebusiness") == "googlebusiness" and post["state"].get("type") != "failed")

        return lambda day: found()[day]

    # Drafting

    def target_week(self):
        """The week to draft without being asked. Sunday prepares the next week. Monday can still catch
        up. A start on any other day prepares the next full week."""
        monday = self.today - timedelta(days=self.today.weekday())
        if self.today.weekday() == 0:
            return monday
        started = any(p["week"] == monday.isoformat() for p in self.store.data["previews"])
        if self.today.weekday() == 6 or not started:
            return monday + timedelta(days=7)
        return None

    def weekly(self):
        start, asked = self.target_week(), [date.fromisoformat(w) for w in self.store.data["redraft"]]
        for week in asked:
            if self.watched(week.isoformat()) and week.isoformat() not in self.clear:
                continue  # its issue could not be read, or a post of a closed one could not be deleted yet
            if self.ended(week.isoformat()) or self.prepare(week):
                self.store.data["redraft"].remove(week.isoformat())
                self.store.save()
        # After a closing only Hank asks for another preview, also of a brand that was not in the closed one.
        stopped = start and any(p["state"] == "cancelled" for p in self.previews(start.isoformat()))
        if start and start not in asked and not stopped and start.isoformat() >= self.store.data["start"]:
            self.prepare(start)

    def prepare(self, start):
        """Draft and show one week. True once every brand is shown or has nothing left to post."""
        week, drafts = start.isoformat(), self.store.data["drafts"]
        for brand in BRANDS:
            if "batch" not in drafts.get(f"{brand}/{week}", {}):
                self.step("draft", self.draft, brand, start, brands=[brand])
        # One that is out of date still counts as shown: only Hank asks for another one.
        shown = {b for p in self.previews(week) if p["state"] != "replaced" for b in p["brands"]}
        ready = [b for b in BRANDS if "batch" in drafts.get(f"{b}/{week}", {})]
        empty = [b for b in ready if not has_posts(drafts[f"{b}/{week}"]["batch"])]
        fresh = [b for b in ready if b not in shown and b not in empty]
        if len(empty) == len(BRANDS):
            self.tell(
                BRANDS, f"nothing left to approve for the week of {week}",
                "Every post of that week was already handled, its time has passed, or another post waits there then.\n\n"
                + "\n".join(self.earlier(week))
                + (f"\n\n{self.stop_line(week)}" if self.watched(week) else ""),
                once=f"{identity([drafts[f'{b}/{week}']['batch'] for b in empty])}/empty",
            )
        # One preview for both brands. If one brand cannot be drafted, the other stops waiting at 6 PM.
        waits = len(ready) < len(BRANDS) and self.today.weekday() == 6 and self.clock().astimezone(CT).hour < 18
        if fresh and not waits:
            # One issue per week: a brand whose preview is not approved yet moves to the new one.
            for old in self.previews(week):
                if old["state"] == "open":
                    fresh = [b for b in BRANDS if b in fresh or b in old["brands"]]
                    old["state"] = "replaced"
            batches = [drafts[f"{b}/{week}"]["batch"] for b in fresh]
            preview = dict(week=week, brands=fresh, code=identity(batches), state="open", heard=fingerprint([]),
                           body=render(batches, self.earlier(week)))
            preview["photos"] = {
                day["id"]: dict(photo=photo_ref(source), project=source.get("project_id"), sha=day["photo"]["sha"])
                for batch in batches for day in batch["days"] if day["photo"] for source in [day["photo"]["source"]]
            }
            # Saved before it is opened: a crash in between finds the same issue again by its title.
            self.store.data["previews"].append(preview)
            self.store.save()
            self.open_preview(preview)
            shown |= set(fresh)
        return shown | set(empty) >= set(BRANDS)

    def open_preview(self, preview):
        if "issue" in preview:
            return
        title = f"Social · week of {preview['week']} · " + " + ".join(BRANDS[b] for b in preview["brands"])
        # The code is in the title, so a new preview never finds the issue of an old one.
        preview.update(issue=self.issues.ensure(f"{title} · {preview['code']}", preview["body"]),
                       repo=self.cfg["operationsRepo"])
        self.store.save()
        self.clear.discard(preview["week"])  # Hank may have closed it already, if an earlier cycle opened it unknowingly
        self.look_for_closing(preview["week"])  # closes the issue this one replaces, too
        if preview["state"] != "open":
            return
        self.tell(
            preview["brands"],
            f"week of {preview['week']} is ready to approve",
            f"See every post and approve the week here: {self.issues.link(preview['issue'])}"
            + ("\n\nIt replaces the earlier issue of that week." if self.watched(preview["week"])[1:] else ""),
            once=f"{preview['code']}/ready",
            only=(preview["code"], ["open"]),
        )

    def draft(self, brand, start):
        cfg, key = self.cfg, f"{brand}/{start.isoformat()}"
        check(brand, cfg, live=True)
        destinations = self.destinations(brand)
        if not destinations:
            raise ValueError("No verified destination")
        draft = self.store.data["drafts"].setdefault(key, {})

        def compose(brand, week, cards):
            if "captions" not in draft:  # an interrupted draft never buys its captions twice
                draft["captions"] = write_week(brand, week, cards, self.writer)
                self.store.save()
            return draft["captions"]

        # A post that waits at one of this week's times, such as one Hank moved there, takes that one slot and no more.
        self.look()
        data = self.store.data
        if data["conflict"]:
            return  # an old answer: the next cycle drafts it
        # What each account has in this week already: from an earlier preview, or a post that Hank made or moved here.
        has = {p: set().union(*had(data, account(p, d), start, self.clock())[:2]) for p, d in destinations.items()}

        def taken(when, platform, what):
            row = f"{brand}/{when.date().isoformat()}/{platform}"
            return row in data["posts"] or when - self.clock() < LEAD or not has[platform].isdisjoint({when, words(what)})

        company_key = secret("COMPANYCAM_API_KEY") if brand == "acacia" else None
        pick = media_picker(brand, cfg, company_key, removed=taken_out(data), fetch=self.fetch)

        def media(source, feeds):
            picked = pick(source, lambda photo: sum(
                has[p].isdisjoint({photo["sha"], photo_ref(photo["source"])}) for p in feeds) / len(feeds))
            if picked is None:
                return None
            folder, sha = self.store.root / "photos", picked["sha"]
            folder.mkdir(mode=0o700, exist_ok=True)
            (folder / f"{sha}.jpg").write_bytes(picked["jpeg"])
            # The preview shows the photo from the private operations repository, not from Blotato.
            link = self.issues.photo(f"photos/{start.isoformat()}/{sha[:24]}.jpg", picked["jpeg"])
            return dict(sha=sha, link=link, source=picked["source"])

        batch = plan(brand, start, media, destinations, compose=compose, taken=taken)
        batch["nonce"] = secrets.token_hex(8)  # the same week drafted again never gets the same code
        check(brand, cfg, captions(batch))
        draft["batch"] = batch
        self.store.save()

    def photo(self, sha):
        data = (self.store.root / "photos" / f"{sha}.jpg").read_bytes()
        if hashlib.sha256(data).hexdigest() != sha:
            raise ValueError("The saved photo is not the approved one")
        return data

    def purge(self):
        """Delete local photos no pending week needs."""
        closed = {f"{b}/{p['week']}" for p in self.store.data["previews"] if p["state"] in ("done", "over", "cancelled")
                  for b in p["brands"]}
        keep = {
            day["photo"]["sha"] for key, draft in self.store.data["drafts"].items()
            if "batch" in draft and key not in closed and last_slot(draft["batch"]) > self.clock()
            for day in draft["batch"]["days"] if day["photo"]
        }
        for file in (self.store.root / "photos").glob("*.jpg"):
            if file.stem not in keep:
                file.unlink()

    # Inbox

    def inbox(self, brand):
        process_inbox(brand, self.destinations(brand), self.store, self.clock(), self.api, self.mailbox)

