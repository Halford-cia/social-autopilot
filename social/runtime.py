"""One cycle on the Mini: sweep permissions, hand approved weeks to Blotato, draft, email Hank."""

import fcntl
import hashlib
import json
import os
from collections import Counter
from datetime import date, datetime, time, timedelta
from urllib.parse import quote

from .api import pages, request, secret
from .claude import validate_limits
from .inbox import process_inbox
from .mail import flush, queue_email, valid_address
from .media import companycam, media_picker, project_permission, recheck_company, recheck_repo
from .planner import BRANDS, CT, FEEDS, LABELS, captions, identity, last_slot, plan, render
from .sources import check, refresh_repo
from .sweep import sweep
from .workflow import BadApproval, approval, approve_lines, close_out, schedule
from .writing import write_week

LEDGER = {
    "drafts": {},  # brand/week: captions, then the batch
    "previews": [],  # one per issue: week, brands, code, exact body, state
    "posts": {},  # brand/date/platform: what happened to it, and the photo and job it carries
    "uploads": {},  # brand/date: the photo's Blotato address
    "swept": None,  # the last Central Time date the permission sweep finished
    "outbox": [],
    "mailed": {},
    "inboxSince": {},
    "inboxSeen": {},
}


class State:
    """Run one cycle at a time and fsync each write intent before contacting the API."""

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
        except BaseException:
            self.lock.close()
            raise
        return self

    def save(self):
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

    def __exit__(self, *_):
        self.lock.close()


def validate_config(cfg):
    validate_limits(cfg["claude"])
    if type(cfg["approverId"]) is not int or cfg["approverId"] < 1:
        raise ValueError("Set the GitHub numeric ID of the approver")
    if not valid_address(cfg.get("notificationEmail")) or cfg["notificationEmail"].startswith("<"):
        raise ValueError("Set notificationEmail to Hank's mailbox")
    if set(cfg["brands"]) != set(BRANDS):
        raise ValueError("Configure both brands")
    tag = permission_tag(cfg)
    if not isinstance(tag, str) or not tag.strip():
        raise ValueError("Set photoPermissionTag to the office's CompanyCam label")
    used = set()
    for brand, block in cfg["brands"].items():
        targets = block["targets"]
        if set(targets) != set(FEEDS[brand]):
            raise ValueError("Check brand channels")
        for platform, dest in targets.items():
            fields = {"accountId"} | {"facebook": {"pageId"}, "googlebusiness": {"locationId"}}.get(platform, set())
            if set(dest) != fields or not all(
                isinstance(v, str) and v.strip() and not v.startswith("<") for v in dest.values()
            ):
                raise ValueError("Set the account and destination IDs")
            owner = (platform, dest.get("pageId") or dest.get("locationId") or dest["accountId"])
            if owner in used:
                raise ValueError("A social destination belongs to only one brand")
            used.add(owner)


def permission_tag(cfg):
    return cfg["brands"]["acacia"].get("photoPermissionTag", "Photo OK")


def check_destinations(brand, cfg, api):
    """({platform: configured IDs plus the name Blotato reports}, [(platform, problem)]).

    A destination that is missing, unnamed or named for the other brand is left out and the rest keep
    working. A lookup that fails raises, so a Blotato outage is retried and never read as "missing".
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
        if platform == "instagram":
            handle = str(account.get("username") or "").strip()
            name = "@" + handle if handle else ""
        else:
            subs = api.get("/users/me/accounts/" + quote(aid, safe="") + "/subaccounts")["items"]
            want = target.get("pageId") or target.get("locationId")
            match = [s for s in subs if s.get("accountId") == aid and s.get("id") == want]
            if len(match) != 1:
                problems.append((platform, "not connected"))
                continue
            name = str(match[0].get("name") or "").strip()
        if not name:
            problems.append((platform, "reported without a name"))
        elif other in name.casefold():
            problems.append((platform, "named for the other brand"))
        else:
            resolved[platform] = dict(target, name=name)
    return resolved, problems


NOT_SCHEDULED = {
    "dropped": "left out by you",
    "missed": "its time had passed, or was under 5 minutes away",
    "uncertain": "UNKNOWN: look for it in Blotato's calendar before making it by hand",
}


class Cycle:
    """Every step runs on its own: one that fails emails Hank once a day and leaves the others running."""

    def __init__(self, cfg, store, api, issues=None, writer=None, clock=lambda: datetime.now(CT)):
        self.cfg, self.store, self.api, self.writer, self.clock = cfg, store, api, writer, clock
        self.open_issues = issues  # called on first use, after the permission sweep
        self.issues = None
        self.failed = False
        self.found, self.fetched = {}, False

    @property
    def today(self):
        return self.clock().astimezone(CT).date()

    def run(self):
        self.step("permission sweep", self.permissions)
        self.step("approvals repository", self.connect)
        if self.issues:
            self.step("approvals", self.approvals)
            self.step("weekly draft", self.weekly)
        for brand in BRANDS:
            self.step(f"{BRANDS[brand]} inbox", self.inbox, brand)
        self.step("photo cleanup", self.purge)
        flush(self.store, self.cfg["notificationEmail"])
        return not self.failed

    def connect(self):
        self.issues = self.open_issues()

    def step(self, name, run, *args):
        try:
            return run(*args)
        except Exception as exc:  # noqa: BLE001 - the type only: messages can carry private text
            self.failed = True
            status = f", HTTP {exc.status}" if getattr(exc, "status", 0) else ""
            self.tell(
                f"Social · {name} needs attention",
                f"The {name} step stopped ({type(exc).__name__}{status}). The Mini tries again every 15 minutes. "
                "This email comes once a day while it lasts.",
                once=f"{self.today}/{name}",
            )

    def tell(self, subject, body, once=None):
        queue_email(self.store, subject, body, once=once)

    def destinations(self, brand):
        if brand not in self.found:
            resolved, problems = check_destinations(brand, self.cfg, self.api)
            for platform, problem in problems:
                self.tell(
                    f"Social · {BRANDS[brand]} · {LABELS[platform]} is {problem}",
                    "Nothing new is scheduled there until it is fixed. Reconnect it in Blotato and compare the "
                    "IDs with `python -m social.cli accounts`.",
                    once=f"{self.today}/{brand}/{platform}",
                )
            self.found[brand] = resolved
        return self.found[brand]

    # Permission

    def permissions(self, *, force=False):
        today = self.today.isoformat()
        if self.store.data["swept"] == today and not force:
            return
        reader = []

        def permitted(job):
            if not reader:
                reader.append(companycam(secret("COMPANYCAM_API_KEY"), request)[1])
            return project_permission(reader[0], job, permission_tag(self.cfg))

        lines, finished = sweep(self.store, self.api, self.clock(), permitted)
        if lines:
            seen = hashlib.sha256("\n".join(lines).encode()).hexdigest()[:16]
            self.tell(
                "Acacia · customer photo permission withdrawn",
                f"These jobs no longer carry the “{permission_tag(self.cfg)}” label in CompanyCam:\n\n"
                + "\n".join(lines),
                once=f"{today}/sweep/{seen}",
            )
        if finished:
            self.store.data["swept"] = today
        self.store.save()
        if finished:
            return
        self.failed = True
        self.tell(
            "Acacia · photo permission sweep is not finished",
            "The Mini could not confirm every job's permission or remove every withdrawn post. It tries again every "
            "15 minutes. If the next post must not go out, delete it in Blotato's calendar.",
            once=f"{today}/sweep",
        )

    def recheck(self, source):
        """The photo behind an approved post must still be there, unchanged and, for Acacia, permitted."""
        try:
            if source["kind"] == "companycam":
                verdict = recheck_company(
                    source, secret("COMPANYCAM_API_KEY"), permission_tag=permission_tag(self.cfg)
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
                "Social · a photo could not be checked",
                "Its approved posts wait and are tried again every 15 minutes until their time.",
                once=f"{self.today}/recheck",
            )
        return verdict

    # Approval

    def batches(self, preview):
        return [self.store.data["drafts"][f"{b}/{preview['week']}"]["batch"] for b in preview["brands"]]

    def approvals(self):
        for preview in self.store.data["previews"]:
            if preview["state"] == "open":
                self.step("approval", self.read_approval, preview)
            if preview["state"] == "approved":
                self.hand_over(preview)

    def read_approval(self, preview):
        batches = self.batches(preview)
        if max(map(last_slot, batches)) < self.clock():
            preview["state"] = "expired"
            self.store.save()
            return
        self.open_preview(preview)
        body, comments = self.issues.read(preview["issue"])
        if body != preview["body"]:
            self.tell(
                f"Social · the preview for {preview['week']} is closed or was edited",
                "It cannot be approved, and nothing from it will be scheduled.",
                once=f"{preview['code']}/closed",
            )
            return
        try:
            dropped = approval(comments, self.cfg["approverId"], preview["code"], batches)
        except BadApproval as exc:
            line = approve_lines(comments, self.cfg["approverId"])[-1]
            seen = hashlib.sha256(f"{line['body']}/{line.get('edited')}/{line.get('createdAt')}".encode()).hexdigest()
            self.tell(
                f"Social · your approval for {preview['week']} was not used",
                f"Nothing was scheduled: {exc}. Comment again on the preview with a new line.",
                once=f"{preview['code']}/{seen[:16]}",
            )
            return
        if dropped is not None:
            preview.update(state="approved", dropped=sorted(map(list, dropped)))
            self.store.save()

    def hand_over(self, preview):
        batches = self.batches(preview)
        done = [self.step(f"{BRANDS[b['brand']]} scheduling", self.hand_over_brand, preview, b) for b in batches]
        if not all(done):
            return
        preview["state"] = "done"
        lines = []
        for batch in batches:
            count = 0
            for day in batch["days"]:
                for platform in day["platforms"]:
                    row = self.store.data["posts"][f"{batch['brand']}/{day['time'][:10]}/{platform}"]
                    if row["status"] == "scheduled":
                        count += 1
                    else:
                        why = row.get("reason") or NOT_SCHEDULED.get(row["status"], row["status"])
                        lines.append(f"Not scheduled: {day['id']} · {LABELS[platform]} · {why}")
            lines.append(f"{BRANDS[batch['brand']]}: {count} posts are scheduled in Blotato.")
        self.tell(
            f"Social · week of {preview['week']} is in Blotato",
            "\n".join(lines) + "\n\nEdit or delete them in Blotato's calendar: https://my.blotato.com",
            once=f"{preview['code']}/done",
        )

    def hand_over_brand(self, preview, batch):
        if last_slot(batch) < self.clock():
            close_out(batch, self.store)
            return True
        dropped = {tuple(d) for d in preview["dropped"]}
        check(batch["brand"], self.cfg, captions(batch), live=True)
        return schedule(
            batch,
            dropped,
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
        """Sunday prepares the next week. Monday can still catch up. A start on any other day
        prepares the next full week."""
        monday = self.today - timedelta(days=self.today.weekday())
        if self.today.weekday() == 0:
            return monday
        started = any(p["week"] == monday.isoformat() for p in self.store.data["previews"])
        if self.today.weekday() == 6 or not started:
            return monday + timedelta(days=7)
        return None

    def weekly(self):
        start = self.target_week()
        if start is None:
            return
        week, drafts = start.isoformat(), self.store.data["drafts"]
        for brand in BRANDS:
            if "batch" not in drafts.get(f"{brand}/{week}", {}):
                self.step(f"{BRANDS[brand]} draft", self.draft, brand, start)
        shown = {b for p in self.store.data["previews"] if p["week"] == week for b in p["brands"]}
        ready = [b for b in BRANDS if "batch" in drafts.get(f"{b}/{week}", {})]
        fresh = [b for b in ready if b not in shown]
        # One preview for both brands. If one brand cannot be drafted, the other stops waiting at 6 PM.
        waits = len(ready) < len(BRANDS) and self.today.weekday() == 6 and self.clock().astimezone(CT).hour < 18
        if fresh and not waits:
            batches = [drafts[f"{b}/{week}"]["batch"] for b in fresh]
            preview = dict(week=week, brands=fresh, code=identity(batches), body=render(batches), state="open")
            # Saved before it is opened: a crash in between finds the same issue again by its title.
            self.store.data["previews"].append(preview)
            self.store.save()
            self.open_preview(preview)

    def open_preview(self, preview):
        if "issue" in preview:
            return
        title = f"Social · week of {preview['week']} · " + " + ".join(BRANDS[b] for b in preview["brands"])
        preview["issue"] = self.issues.ensure(title, preview["body"])
        self.store.save()
        self.tell(
            title + " · ready to approve",
            f"See every post and approve the week here: {self.issues.link(preview['issue'])}",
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

        pick = media_picker(brand, cfg, secret("COMPANYCAM_API_KEY") if brand == "acacia" else None)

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

        batch = plan(brand, start, media, destinations, compose=compose)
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
            f"{b}/{p['week']}" for p in self.store.data["previews"] if p["state"] in ("done", "expired")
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
        process_inbox(brand, self.destinations(brand), self.store, self.clock(), self.api, self.cfg["notificationEmail"])

