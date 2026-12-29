"""One cycle on the Mini: sweep permissions, hand approved weeks to Blotato, draft, email Hank."""

import fcntl
import hashlib
import json
import os
import secrets
import unicodedata
from collections import Counter
from datetime import date, datetime, time, timedelta
from pathlib import Path
from urllib.parse import quote

from .api import MissingKey, pages, secret
from .claude import validate_limits
from .inbox import process_inbox
from .mail import flush, queue_email, valid_address
from .media import media_picker, photo_ref, recheck_company, recheck_repo
from .planner import BRANDS, CT, FEEDS, LABELS, PREFIX, captions, has_posts, identity, last_slot, place, plan, render
from .sources import check, refresh_repo
from .sweep import CLI, OPEN, doubt, listed, look, owners, strangers, sweep, take_back, waiting
from .workflow import LEAD, BadApproval, approval, close_out, schedule
from .writing import write_week

LEDGER = {
    "drafts": {},  # brand/week: captions, then the batch
    "previews": [],  # one per issue: week, brands, code, exact body, state, its repository, the comments already
    # answered, the photo under each post number. "shut": its week is over or was stopped, and it is read no more.
    # "retired": the Mini closed it for a newer one
    "posts": {},  # brand/date/platform: what happened to it, and the photo and job it carries
    "uploads": {},  # brand/date/approved photo: its Blotato address
    "ties": {},  # Blotato address: the photo and job behind it, and its slot. Nothing ever removes one
    "made": {"before": [], "posts": {}},  # just sent, calendar ID not known yet: the IDs before, and the words sent
    "calendar": {},  # Blotato's schedule ID: feed and last seen time of every post with one of our photos
    "compare": False,  # the ledger may be a restored backup: not trusted until it can place every waiting post
    "kept": [],  # calendar IDs of posts Hank made, copied or moved himself, and told the Mini to leave alone
    "removed": [],  # photos Hank took out for good
    "settings": {},  # the last good label and mailbox: a broken config.json never stops a withdrawal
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
# ledger does not match it. If macOS clears it, the calendar is compared once more and nothing else happens.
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
            self.data = json.loads(json.dumps(LEDGER)) | saved
            for key, row in self.data["posts"].items():  # an earlier version kept these only in the row
                if row.get("media") and row["media"] not in self.data["ties"]:
                    self.data["ties"][row["media"]] = dict({k: row[k] for k in ("media", "project", "photo", "version")},
                                                           slot=key.rsplit("/", 1)[0], due=row["due"])
            if not MARK.exists() or MARK.read_text() != self.data.get("save"):
                self.data["compare"] = True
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
    """(label, mailbox): all that taking a post down needs.

    While anything is wrong with config.json, the label is the last one that came from a good file, and
    never a default: another label would keep the wrong posts. None means that no label was ever known.
    """
    label = saved.get("label") if problem else cfg["brands"]["acacia"]["photoPermissionTag"]
    mailbox = cfg.get("notificationEmail")
    return label, mailbox if valid_address(mailbox) else saved.get("mailbox")


def plain(name):
    """How two names are compared, everywhere: spaces, capitals and a leading @ make no difference."""
    return " ".join(unicodedata.normalize("NFKC", name).split()).removeprefix("@").casefold()


def check_destinations(brand, cfg, api):
    """({platform: configured IDs plus the name Blotato reports}, [(platform, problem)]).

    config.json holds each ID and the name Hank read on the profile itself. Blotato must report that name
    for that ID, and for no other place under the same login. A destination that fails is left out and the
    rest keep working. A lookup that fails raises, so a Blotato outage is retried and never read as "missing".
    """
    accounts = {item["id"]: item for item in api.get("/users/me/accounts")["items"]}
    other = next(b for b in BRANDS if b != brand)
    resolved, problems = {}, []
    for platform, target in cfg["brands"][brand]["targets"].items():
        aid = target["accountId"]
        account = accounts.get(aid) or {}
        if account.get("platform") != platform:
            problems.append((platform, "not connected"))
            continue
        names = []
        if platform == "instagram":
            handle = str(account.get("username") or "").strip()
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
    """Retire a week's previews and drafts, so the next cycle drafts it again under a new code.

    Returns the week, or None when there is nothing to replace. Whatever reached Blotato, or may have,
    stays claimed and is not offered again. Posts that were never created there are open again.
    """
    data = store.data
    known = {p["week"] for p in data["previews"]} | {key.split("/")[1] for key in data["drafts"]}
    current = [w for w in known if date.fromisoformat(w) + timedelta(days=7) > today and week in (None, w)]
    if not current:
        return None
    week = max(current)
    for preview in data["previews"]:
        if preview["week"] == week:
            preview["state"] = "replaced"
    for key, row in list(data["posts"].items()):
        if in_week(key, week) and row["status"] in ("held", "refused", "dropped", "missed"):
            del data["posts"][key]
    for brand in BRANDS:
        data["drafts"].pop(f"{brand}/{week}", None)
    data["redraft"] = sorted({week, *data["redraft"]})
    store.save()
    return week


NOT_SCHEDULED = {
    "dropped": "left out by you",
    "published": "already published",
    "missed": "its time had passed, or was under 5 minutes away",
    "uncertain": "UNKNOWN: look for it in Blotato's calendar before making it by hand",
    "withdrawn": "its photo was withdrawn",
}
EARLIER = {
    "uncertain": NOT_SCHEDULED["uncertain"],
    "scheduled": "already scheduled in Blotato",
    "published": "already published",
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
        self.calendar = None  # what waits in Blotato, read after the Mini's last change there. None: not known
        self.found, self.fetched = {}, False
        self.problem = problem  # what is wrong with config.json: then only withdrawals run
        self.label, self.mailbox = withdrawal_settings(cfg, store.data["settings"], problem)
        if not problem:
            store.data["settings"] = dict(label=self.label, mailbox=self.mailbox)

    @property
    def today(self):
        return self.clock().astimezone(CT).date()

    def run(self):
        self.step("permission sweep", self.permissions)
        if not self.problem:
            self.step("approvals repository", self.connect)
        for week in sorted({p["week"] for p in self.store.data["previews"]}):
            self.look_for_closing(week)
        if self.problem:
            self.broken_settings()
        else:
            self.everything_else()
        if any(f"{self.today}/unknown/{w.id}" not in self.store.data["mailed"] for w in self.unknown or []):
            self.tell(BRANDS, "posts wait in Blotato that the Mini cannot place", "")
        flush(self.store, self.mailbox)
        return not self.failed

    def broken_settings(self):
        self.failed = True
        self.tell(
            BRANDS,
            "config.json needs attention",
            f"The Mini cannot use its settings: {self.problem}.\n\nNothing is drafted, approved or scheduled until "
            f"config.json is corrected. {self.check_goes_on()}. Closing a week's issue still stops the week, and "
            "`remove` still works.",
            once=f"{self.today}/settings/{self.problem}",
        )

    def check_goes_on(self):
        return (f"Photo permission is still checked, with the last good label “{self.label}”" if self.label
                else "No permission label is known yet, so only photos you removed are taken down")

    def everything_else(self):
        if self.issues:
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

    @property
    def unknown(self):
        """The waiting posts the Mini cannot place. Only [] means sure; None is a calendar that was not read."""
        return None if self.calendar is None else strangers(self.store.data, self.calendar)

    def doubt(self):
        return doubt(self.store.data, self.calendar, self.clock())

    def look(self):
        """After every change in Blotato, and before anything is said about it."""
        self.calendar = None
        self.calendar = look(self.store, self.api, self.clock())

    def step(self, name, run, *args, brands=BRANDS, alarm=None):
        once = "/".join([str(self.today), *brands, name])
        try:
            result = run(*args)
            if alarm and self.store.data["mailed"].pop(once, None):  # it works again: the next failure is news
                self.store.save()
            return result
        except Exception as exc:  # noqa: BLE001 - the type only: messages can carry private text
            self.failed = True
            status = f", HTTP {exc.status}" if getattr(exc, "status", 0) else ""
            status += f": {exc}" if isinstance(exc, MissingKey) else ""
            self.tell(
                brands,
                alarm or f"{name} needs attention",
                f"The {name} step stopped ({type(exc).__name__}{status}). The Mini tries again every 15 minutes. "
                "This email comes once a day while it lasts. "
                + ("Until it works again, closing the issue stops nothing. " if alarm else "")
                + "If a post must not go out meanwhile, delete it in Blotato's calendar: https://my.blotato.com",
                once=once,
            )

    def tell(self, brands, subject, body, once=None):
        """The subject starts with the brand. Only what both brands share, such as the approval, names both.

        While the Mini cannot place every waiting post, each email says so and lists those posts."""
        mailed = self.store.data["mailed"]
        if once in mailed:
            return
        if self.unknown:
            mailed.update({f"{self.today}/unknown/{w.id}": True for w in self.unknown})
            subject = subject if "NOT CONFIRMED" in subject else "NOT CONFIRMED: " + subject
        queue_email(self.store, " + ".join(BRANDS[b] for b in brands) + " · " + subject,
                    "\n\n".join(filter(None, [body, self.doubt()])), once=once)

    def destinations(self, brand):
        if brand not in self.found:
            resolved, problems = check_destinations(brand, self.cfg, self.api)
            for platform, problem in problems:
                self.tell(
                    [brand],
                    f"{LABELS[platform]} is {problem}",
                    "Nothing new is scheduled there until it is fixed. Check the connection in Blotato, and the ID and "
                    f"name in config.json. `{CLI} check-accounts` shows both.",
                    once=f"{self.today}/{brand}/{platform}",
                )
            self.found[brand] = resolved
        return self.found[brand]

    # Permission

    def permissions(self, *, manual=False):
        """Every cycle, for every photo still in the calendar. Returns (lines, finished)."""
        data, today, keys = self.store.data, self.today.isoformat(), []

        def permitted(tie):
            if not self.label:
                return "retry"
            if not keys:
                keys.append(secret("COMPANYCAM_API_KEY"))
            source = dict(kind="companycam", id=tie["photo"].split("/")[1], project_id=tie["project"],
                          version=tie["version"])
            try:
                return recheck_company(source, keys[0], permission_tag=self.label)
            except Exception:  # noqa: BLE001 - one unusable answer never stops the check of the other photos
                return "retry"

        before = json.dumps([data["posts"], data["calendar"], data["made"]])
        try:
            lines, finished = sweep(self.store, self.api, self.clock(), permitted)
        except BaseException:
            # Nothing may count as told while the email that tells it does not exist.
            data["posts"], data["calendar"], data["made"] = json.loads(before)
            raise
        self.step("calendar comparison", self.look)
        mailed = data["mailed"]
        for brand in BRANDS:
            about = [line for line in lines if f": {BRANDS[brand]} " in line]
            unchecked = [line for line in about if line.startswith("NOT CHECKED")]
            news = [line for line in about if line not in unchecked]
            if any(f"{today}/{line}" not in mailed for line in news):
                mailed.update({f"{today}/{line}": True for line in news})
                self.tell(
                    [brand],
                    "posts with a withdrawn photo",
                    (f"The CompanyCam job no longer carries the “{self.label}” label, or the photo was moved to another "
                     "job, changed or deleted in CompanyCam after you approved it, or you removed it"
                     if brand == "acacia" else "You removed these photos") + ":\n\n" + "\n".join(news),
                )
            if not manual and any(line.startswith("NOT ") for line in about):  # a manual check reports in the terminal
                self.tell(
                    [brand],
                    "photo permission sweep is not finished",
                    "The Mini could not confirm every photo's permission or remove every withdrawn post. It tries again every "
                    "15 minutes. If the next post must not go out, delete it in Blotato's calendar."
                    + ("\n\nCheck these photos in CompanyCam yourself:\n\n" + "\n".join(unchecked) if unchecked else ""),
                    once="/".join([today, brand, "sweep", *unchecked]),
                )
        self.store.save()
        self.failed = self.failed or not (finished or manual)
        return lines, finished

    def recheck(self, source):
        """The photo behind an approved post must still be there, unchanged and, for Acacia, permitted."""
        if photo_ref(source) in self.store.data["removed"]:
            return "held"
        try:
            if source["kind"] == "companycam":
                verdict = recheck_company(
                    source, secret("COMPANYCAM_API_KEY"), permission_tag=self.label
                )
            else:
                if not self.fetched:
                    refresh_repo(self.cfg["edenRepo"])
                    self.fetched = True
                verdict = recheck_repo(source, self.cfg["edenRepo"])
        except Exception:  # noqa: BLE001 - an unanswered check never clears a photo
            verdict = "retry"
        if verdict == "retry":
            self.failed = True
            self.tell(
                [brand := "acacia" if source["kind"] == "companycam" else "eden"],
                "a photo could not be checked",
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
        """The week's posts that went to Blotato, or may have: both brands, whatever preview they came from."""
        return {key: row for key, row in self.store.data["posts"].items() if row["status"] in OPEN and in_week(key, week)}

    def look_for_closing(self, week):
        self.step(f"issue check for {week}", self.watch, week,
                  alarm=f"closing the issue for {week} will not work now, delete the posts in Blotato")

    def watch(self, week):
        """Did Hank close an issue of this week? Asked in every cycle, also while the settings are wrong.

        Any closing stops the whole week, also of an issue that a newer one replaced and that he opened again.
        Otherwise his comments are answered, and a replaced issue is closed. It is read once more after that,
        because Hank may have closed it just before.
        """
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
            if self.issues and not seen["closed"] and seen["open"] == old:
                (github.close if old else github.reopen)(number)  # reopen: only after a restored backup
                seen = github.read(number)
            if seen["closed"]:
                self.stop(week)
                return
            if self.issues:
                self.step(f"approval of {week}", self.answer, preview, seen, brands=preview["brands"])
                if old:
                    preview["retired"] = True
                    self.store.save()
        self.clear.add(week)

    def stop(self, week):
        """Nothing more of this week is scheduled from any preview there is, and what waits in Blotato comes down by
        its saved ID. The closed issue is read again in every cycle, so this repeats until nothing is left and every
        post that still waits is known."""
        previews, redraft = self.previews(week), self.store.data["redraft"]
        if week in redraft and any(p["state"] != "replaced" for p in previews):
            redraft.remove(week)  # asked for before the issue that Hank closed now
        if week not in redraft:
            for preview in previews:
                preview["state"] = "cancelled"
        self.store.save()
        rows = self.rows(week)
        found = take_back(self.store, self.api, rows) if rows else []
        self.step("calendar comparison", self.look)
        for brand in BRANDS:
            self.tell_stop(week, brand, previews[-1]["code"], [f for f in found if f[0].startswith(brand + "/")])
        self.store.save()
        if any(outcome == "NOT DELETED" for _, outcome, _ in found):
            self.failed = True
            return
        if self.unknown != []:
            return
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

    def tell_stop(self, week, brand, code, found):
        """One email per brand, and another only if a post has news or the doubt is over."""
        data, mailed = self.store.data, self.store.data["mailed"]
        sure = self.unknown == [] and not any(outcome == "NOT DELETED" for _, outcome, _ in found)
        news = {f"{code}/{key}/{outcome}": line for key, outcome, line in found}
        news = {mark: line for mark, line in news.items() if mark not in mailed}
        done, unsure = f"{code}/{brand}/cancelled", f"{code}/{brand}/unsure"
        if not news and (done in mailed or not sure and unsure in mailed):
            return
        places = owners(data)
        kept = [w for w in self.calendar or [] if w.id in data["kept"] and places.get(w.place, brand) == brand]
        text = ["Its GitHub issue was closed. Nothing more of this week is scheduled, even if the issue is reopened.",
                "\n".join(news.values()) or (
                    "The Mini found no post of this week that it could delete." if not sure else
                    "Confirmed now: no post of this week waits in Blotato any more." if unsure in mailed else
                    f"Nothing {'else ' if kept else ''}was waiting in Blotato.")]
        mailed.update({mark: True for mark in [*news, done if sure else unsure]})  # saved together with the email
        if kept:
            text.append("You kept these posts yourself, so they were not deleted and still go out. Delete them in Blotato's "
                        "calendar if you do not want them:\n\n" + "\n".join(listed(data, kept, self.clock())))
        if public := sum(row["status"] == "published" for key, row in data["posts"].items()
                         if in_week(key, week) and key.startswith(brand + "/")):
            text.append(f"{public} of the week's posts are already public and stay. Take them down on the platform if you must.")
        text.append("The new preview you asked for comes by email." if week in data["redraft"] else
                    f"For a new preview of that week, run this on the Mini:\n{CLI} new-preview --week {week}")
        self.tell([brand], f"the week of {week} is " + ("cancelled" if sure else "closed, but NOT CONFIRMED"), "\n\n".join(text))

    def stop_line(self, week):
        """How to stop what waits, with the link to the one issue that is open."""
        last = [p for p in self.previews(week) if "issue" in p][-1]
        return ("To stop the whole week for both brands, close its issue. The posts still waiting are then deleted: "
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
                preview["brands"],
                f"the week of {week}: your comment changed nothing",
                "An approval is final, and a preview that was replaced or is out of date approves nothing. What you wrote, "
                "edited or deleted there has no effect: posts that already wait in Blotato still go out.\n\n"
                f"{self.stop_line(week)}\n\nFor another version, run this on the Mini after that:\n"
                f"{CLI} new-preview --week {week}\n\n"
                "To change or delete one post, use Blotato's calendar: https://my.blotato.com",
            )
        elif mine:
            try:
                if seen["body"] != preview["body"]:
                    raise BadApproval("The preview's text was edited on GitHub, so it cannot be approved any more and "
                                      "nothing was scheduled. For a fresh one, run this on the Mini:\n"
                                      f"{CLI} new-preview --week {week}")
                numbers = [day["id"] for batch in self.batches(preview) for day in batch["days"]]
                preview.update(approval=dict(drop=approval(mine[-1], preview["code"], numbers)), state="approved")
            except BadApproval as exc:
                self.tell(preview["brands"], f"your comment on the week of {week} was not used",
                          f"{exc}\n\nThe preview: {self.github(preview).link(preview['issue'])}")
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
                preview["brands"],
                f"the preview for the week of {week} is out of date",
                "The tool was updated and its wording is no longer what the preview shows. Nothing more from this preview "
                f"is scheduled. {len(self.rows(week))} of the week's posts are already in Blotato, or may be, and still go "
                f"out. {self.stop_line(week)}\n\nFor a new preview, run this on the Mini:\n{CLI} new-preview --week {week}",
            )
        elif preview["state"] == "approved":
            self.hand_over(preview)

    def ended(self, week):
        return self.today >= date.fromisoformat(week) + timedelta(days=7)

    def finish(self):
        """Close the issue of a past week once none of its posts can still wait. Until then closing it stops them."""
        here = {w.id for w in self.calendar or []}
        for week in sorted({p["week"] for p in self.store.data["previews"]}):
            previews = self.watched(week)
            if (not previews or not self.ended(week) or any(p["state"] == "approved" for p in self.previews(week))
                    or self.unknown != []
                    or any(here & {row.get("schedule"), row.get("kept")} for row in self.rows(week).values())):
                continue
            for preview in previews:
                preview["state"] = "over"
            self.store.save()
            for preview in previews:
                self.shut(preview)

    def earlier(self, week, brands=BRANDS, own=()):
        """What earlier previews of this week already did, unknown outcomes first."""
        groups = {}
        for key, row in self.store.data["posts"].items():
            brand, day, platform = key.split("/")
            if brand in brands and in_week(key, week) and key not in own and row["status"] in EARLIER:
                post = (list(EARLIER).index(row["status"]), brand, day)
                groups.setdefault(post, (row, set()))[1].add(platform)
        lines = []
        for (_, brand, day), (row, feeds) in sorted(groups.items(), key=lambda item: item[0]):
            when = datetime.fromisoformat(row["due"])
            number = f"{PREFIX[brand]}{date.fromisoformat(day).weekday() + 1}"
            names = ", ".join(LABELS[p] for p in FEEDS[brand] if p in feeds)
            lines.append(f"{number} · {when:%a %b %d, %I:%M %p} CT · {names} · {EARLIER[row['status']]}")
        return lines

    def hand_over(self, preview):
        done = {}
        for batch in self.batches(preview):
            brand = batch["brand"]
            done[brand] = self.step("scheduling", self.hand_over_brand, preview, batch, brands=[brand])
        self.step("calendar", self.look, brands=preview["brands"])
        for batch in self.batches(preview):
            if done[batch["brand"]]:
                self.report(preview, batch)
        if all(done.values()):
            preview["state"] = "done"
            self.store.save()

    def report(self, preview, batch):
        brand, lines, own, count = batch["brand"], [], set(), 0
        for day in batch["days"]:
            for platform in day["platforms"]:
                key = f"{brand}/{day['time'][:10]}/{platform}"
                own.add(key)
                row = self.store.data["posts"][key]
                if row["status"] == "scheduled":
                    count += 1
                else:
                    why = row.get("reason") or NOT_SCHEDULED.get(row["status"], row["status"])
                    lines.append(f"Not scheduled: {day['id']} · {LABELS[platform]} · {why}")
        lines.append(f"{BRANDS[brand]}: {count} posts are scheduled in Blotato.")
        if earlier := self.earlier(preview["week"], [brand], own):
            lines += ["", "From an earlier preview of this week, and not counted above:", *earlier]
        lines += ["", "Edit or delete them in Blotato's calendar: https://my.blotato.com", self.stop_line(preview["week"])]
        if numbers := [n for n in sorted(preview["photos"]) if n.startswith(PREFIX[brand])]:
            lines.append(f"To take out a photo, for example {numbers[0]}, run this on the Mini: "
                         f"{CLI} remove {preview['code']} {numbers[0]}")
        self.tell(
            [brand],
            f"week of {preview['week']} is in Blotato",
            "\n".join(lines),
            once=f"{preview['code']}/{brand}/done",
        )

    def hand_over_brand(self, preview, batch):
        if last_slot(batch) < self.clock():
            close_out(batch, self.store)
            return True
        if self.unknown != []:
            return False
        check(batch["brand"], self.cfg, captions(batch), live=True)
        made = self.store.data["made"]
        if not made["posts"]:  # what is in the calendar now cannot be a post that is made next
            made["before"] = sorted(w.id for w in waiting(self.api))
        return schedule(
            batch,
            preview["approval"]["drop"],
            self.store,
            self.api,
            self.clock,
            current=self.destinations(batch["brand"]),
            recheck=self.recheck,
            photo=self.photo,
            gbp_count=self.gbp_counter(batch),
        )

    def gbp_counter(self, batch):
        """Posts Blotato already has for the location on a day: scheduled, published or made by hand."""
        counts = []

        def count(day):
            if not counts:
                start = datetime.combine(date.fromisoformat(batch["week"]), time(), CT)
                location = batch["destinations"]["googlebusiness"]["locationId"]
                found = Counter()
                for post in pages(self.api.get, "/posts", source="all", limit=250, since=start.isoformat(),
                                  until=(start + timedelta(days=7)).isoformat()):
                    owner = ((post.get("account") or {}).get("subaccount") or {}).get("id")
                    if owner == location and post["state"].get("type") != "failed":
                        found[datetime.fromisoformat(post["postTime"]).astimezone(CT).date()] += 1
                counts.append(found)
            return counts[0][day]

        return count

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
                continue  # its issue could not be read, or posts of a closed one still have to come down
            if self.ended(week.isoformat()) or self.prepare(week):
                self.store.data["redraft"].remove(week.isoformat())
                self.store.save()
        # After a closing only Hank asks for another preview, also of a brand that was not in the closed one.
        if start and start not in asked and not any(p["state"] == "cancelled" for p in self.previews(start.isoformat())):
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
                BRANDS,
                f"nothing left to approve for the week of {week}",
                "Every post of that week was already handled, or its time has passed.\n\n"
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
                day["id"]: dict(photo=photo_ref(source), project=source.get("project_id"))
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

        company_key = secret("COMPANYCAM_API_KEY") if brand == "acacia" else None
        pick = media_picker(brand, cfg, company_key, removed=self.store.data["removed"])

        def taken(when, platform):
            row = f"{brand}/{when.date().isoformat()}/{platform}"
            return row in self.store.data["posts"] or when - self.clock() < LEAD

        def media(source):
            picked = pick(source)
            if picked is None:
                return None
            sha = hashlib.sha256(picked["jpeg"]).hexdigest()
            folder = self.store.root / "photos"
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
        closed = {
            f"{b}/{p['week']}" for p in self.store.data["previews"] if p["state"] in ("done", "over", "cancelled")
            for b in p["brands"]
        }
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

