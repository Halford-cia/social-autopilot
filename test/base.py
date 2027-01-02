"""Offline fixtures. The real adapters run against simulated Blotato, CompanyCam, GitHub and Mail.

Every test has a time limit, and a real connection or an unexpected program fails the test.
"""

import json
import os
import signal
import sys
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, unquote, urlsplit

from social import runtime
from social.api import Blotato
from social.planner import CT
from social.runtime import EXAMPLE, Cycle, State

HANK = 123
JPEG = b"\xff\xd8\xff mock screened pixels "
PROGRAMS = {"git", "node", "sw_vers", "uname", "sysctl", "file"}


def offline(event, args):
    if event in ("socket.connect", "socket.getaddrinfo"):
        raise RuntimeError("Network access in an offline test")
    if event == "subprocess.Popen" and os.path.basename(os.fsdecode(args[0])) not in PROGRAMS:
        raise RuntimeError("Unexpected program in an offline test")


sys.addaudithook(offline)


class TooSlow(BaseException):
    """Not an Exception, so the code under test cannot swallow it."""


class Case(unittest.TestCase):
    LIMIT = 240  # seconds per test; most take one or two, but the Mini can be very busy

    def run(self, result=None):
        def late(*_):
            raise TooSlow(f"Test ran over {self.LIMIT} seconds")

        previous = signal.signal(signal.SIGALRM, late)
        signal.alarm(self.LIMIT)
        try:
            with tempfile.TemporaryDirectory() as caches, patch("social.runtime.MARK", Path(caches) / "last-save"):
                return super().run(result)
        finally:
            signal.alarm(0)
            signal.signal(signal.SIGALRM, previous)


def config():
    cfg = json.loads(EXAMPLE.read_text())
    cfg.update(approverId=HANK, operationsRepo="owner/ops", notificationEmail="operator@example.invalid")
    cfg["brands"]["acacia"]["photoPermissionTag"] = "Photo OK"
    for brand, block in cfg["brands"].items():
        for platform, dest in block["targets"].items():
            for field in dest:
                dest[field] = f"{brand} {platform}" if field == "name" else f"{brand}-{platform}-{field}"
    return cfg


class DemoWriter:
    """Simulated Claude output, with the reviewed wording."""

    def generate(self, model, system, prompt, max_tokens):
        brief = json.loads(prompt)
        captions = []
        for i, day in enumerate(brief["days"]):
            terms = day["topics"]
            pattern = brief["patterns"][i % len(brief["patterns"])]
            hook = pattern.format(a=terms[0], b=terms[-1])
            parts = (hook, day["fact"]) if i % 2 == 0 else (day["fact"], hook)
            captions.append(" ".join(parts))
        return json.dumps(captions)


class Web:
    """Simulated Blotato and CompanyCam, behind the real request code."""

    def __init__(self, test, cfg):
        self.test, self.cfg = test, cfg
        self.calls = []  # (method, host, path)
        self.fail = {}  # (method, path prefix) -> HTTP status, or 0 for no answer
        self.names = {b: {p: f"{b} {p}" for p in cfg["brands"][b]["targets"]} for b in cfg["brands"]}
        self.schedules, self.status, self.sent, self.uploaded = {}, {}, [], []
        self.listed = []  # extra rows for GET /posts
        self.comments, self.messages = [], []
        self.labels, self.photos, self.photo_tags = {}, {}, {}
        for n in reversed(range(101, 108)):
            self.new_photo(n)

    def new_photo(self, n):
        """CompanyCam lists the newest photo first."""
        self.labels[str(n + 600)] = ["Photo OK"]
        self.photo_tags[str(n)] = ["after", "drone"]
        self.photos = {str(n): dict(
            id=n, project_id=n + 600, updated_at=10, hash="abc", internal=False,
            uris=[dict(type="original", uri=f"https://cdn.companycam.com/{n}.jpg")],
        )} | self.photos

    def open(self, request, timeout):
        url = urlsplit(request.full_url)
        method, path = request.get_method(), url.path
        query = {k: v[0] for k, v in parse_qs(url.query).items()}
        self.calls.append((method, url.hostname, path))
        for (verb, prefix), status in self.fail.items():
            if verb == method and path.startswith(prefix):
                if not status:
                    raise TimeoutError
                raise HTTPError(request.full_url, status, "mock", {}, None)
        body = json.loads(request.data) if request.data and url.hostname == "backend.blotato.com" else request.data
        handler = {
            "backend.blotato.com": self.blotato,
            "storage.example.invalid": self.storage,
            "api.companycam.com": self.companycam,
            "cdn.companycam.com": lambda method, path, *_: b"original " + path.encode(),
        }.get(url.hostname)
        if handler is None:
            self.test.fail("Unexpected host " + str(url.hostname))
        answer = handler(method, path, query, body)
        if answer is None:
            raise HTTPError(request.full_url, 404, "mock", {}, None)
        return BytesIO(answer if isinstance(answer, bytes) else json.dumps(answer).encode())

    def storage(self, method, path, query, body):
        self.test.assertEqual(method, "PUT")
        self.uploaded.append(body)
        return b""

    def blotato(self, method, path, query, body):
        path = path.removeprefix("/v2")
        targets = {(b, p): t for b, block in self.cfg["brands"].items() for p, t in block["targets"].items()}
        if (method, path) == ("GET", "/users/me/accounts"):
            return {"items": [
                dict(id=t["accountId"], platform=p, username=self.names[b][p])
                for (b, p), t in targets.items() if p in self.names[b]
            ]}
        if method == "GET" and path.endswith("/subaccounts"):
            return {"items": [
                dict(id=t.get("pageId") or t.get("locationId"), accountId=t["accountId"], name=self.names[b][p])
                for (b, p), t in targets.items()
                if p != "instagram" and p in self.names[b] and path.split("/")[4] == t["accountId"]
            ]}
        if (method, path) == ("POST", "/media/uploads"):
            n = sum(c[2] == "/v2/media/uploads" for c in self.calls)
            address = f"https://storage.example.invalid/{n}.jpg"
            return {"presignedUrl": address + "?sig=x", "publicUrl": address}
        if (method, path) == ("POST", "/posts"):
            self.sent.append(body)
            sid = f"submission-{len(self.sent)}"
            when = datetime.fromisoformat(body["scheduledTime"]).astimezone(UTC).isoformat().replace("+00:00", "Z")
            # A schedule has its own ID, and Blotato does not return it here.
            self.schedules[f"schedule-{len(self.sent)}"] = dict(draft=body["post"], scheduledAt=when, sid=sid)
            self.status[sid] = "scheduled"
            return {"postSubmissionId": sid, "scheduledTime": when}
        if (method, path) == ("GET", "/schedules"):
            rows = [dict(id=i, account=None, draft=s["draft"], scheduledAt=s["scheduledAt"])
                    for i, s in self.schedules.items()]
            start = int(query.get("cursor", 0))
            page = {"items": rows[start:start + 4], "count": str(len(rows))}
            return page | ({"cursor": str(start + 4)} if start + 4 < len(rows) else {})
        if method == "DELETE" and path.startswith("/schedules/"):
            gone = self.schedules.pop(unquote(path.split("/")[2]), None)
            if gone is None:
                return None
            self.status[gone["sid"]] = "in-progress"  # documented answer for an ID it cannot match
            return b""
        if (method, path) == ("GET", "/posts"):
            when = datetime.fromisoformat
            return {"items": [r for r in self.listed if "postTime" not in r
                              or when(query["since"]) <= when(r["postTime"]) <= when(query["until"])]}
        if method == "GET" and path.startswith("/posts/"):
            sid = path.split("/")[2]
            return {"postSubmissionId": sid, "status": self.status.get(sid, "in-progress")}
        if (method, path) in (("GET", "/comments"), ("GET", "/messages")):
            rows = self.comments if path == "/comments" else self.messages
            return {"items": [r for r in rows if all(r[k] == query[k] for k in ("platform", "accountId"))]}
        self.test.fail(f"Unexpected Blotato call {method} {path}")

    def companycam(self, method, path, query, body):
        self.test.assertEqual(method, "GET")
        parts = path.removeprefix("/v2/").split("/")
        if parts == ["tags"]:
            return [{"id": "1", "value": "after"}, {"id": "2", "value": "drone"}]
        if parts == ["photos"]:
            self.test.assertEqual(query["tag_ids"], "2")
            return list(self.photos.values())
        if parts[0] == "photos" and parts[-1] == "tags":
            return [{"value": t} for t in self.photo_tags[parts[1]]]
        if parts[0] == "photos":
            return self.photos.get(parts[1])
        if parts[0] == "projects" and parts[-1] == "photos":
            return [p for p in self.photos.values() if str(p["project_id"]) == parts[1]] if parts[1] in self.labels else None
        if parts[0] == "projects" and parts[-1] == "labels":
            found = self.labels.get(parts[1])
            return [{"value": label} for label in found] if isinstance(found, list) else found
        self.test.fail("Unexpected CompanyCam call " + path)

    def publish(self, schedule_id):
        """The slot arrives in Blotato."""
        gone = self.schedules.pop(schedule_id)
        self.status[gone["sid"]] = "published"
        draft, target = gone["draft"], gone["draft"]["target"]
        place = target.get("pageId") or target.get("locationId")
        self.listed.append(dict(
            id="published-" + schedule_id, postTime=gone["scheduledAt"], platform=target["targetType"],
            text=draft["content"]["text"], mediaUrls=draft["content"]["mediaUrls"], state={"type": "published"},
            account=dict(id=draft["accountId"], name="x", subaccount=place and dict(id=place, name="x")),
        ))

    def to(self, platform, brand=None):
        return [s for s in self.sent if s["post"]["target"]["targetType"] == platform
                and (brand is None or s["post"]["accountId"].startswith(brand))]


class Repo:
    """Simulated private approvals repository."""

    def __init__(self):
        self.titles, self.bodies, self.comments, self.files = {}, {}, {}, {}
        self.closed, self.by_hank, self.edited, self.written = set(), set(), set(), 0

    def ensure(self, title, body):
        if title not in self.titles:
            self.titles[title] = len(self.titles) + 1
            self.bodies[self.titles[title]] = body
        return self.titles[title]

    def check(self, approver):
        pass

    def read(self, number):
        if number in self.by_hank:  # for good, also if he opens it again
            return dict(closed=True)
        return dict(closed=False, open=number not in self.closed, comments=self.comments.get(number, []),
                    body=None if number in self.edited else self.bodies[number])

    def close(self, number):
        self.closed.add(number)

    def reopen(self, number):
        self.closed.discard(number)

    def open(self):
        """The issues Hank sees open."""
        return sorted(set(self.titles.values()) - self.closed - self.by_hank)

    def link(self, number):
        return f"https://github.example.invalid/owner/ops/issues/{number}"

    def photo(self, path, data):
        self.files[path] = data
        return "https://github.example.invalid/owner/ops/blob/HEAD/" + path


SUNDAY = datetime(2026, 11, 29, 9, tzinfo=CT)


class Mini(Case):
    """Drives whole cycles the way launchd does."""

    def setUp(self):
        self.cfg = config()
        self.web, self.repo = Web(self, self.cfg), Repo()
        self.now = SUNDAY
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.mail, self.inbox_mail = [], []
        self.eden_file = b"eden file"
        opener = self.enterContext(patch("social.api.build_opener"))
        opener.return_value.open.side_effect = self.web.open
        for name, value in {
            "social.runtime.secret": lambda name: "fixture",
            "social.media.sanitize": self.screen,
            "social.media.git_bytes": lambda repo, path, **__: self.eden_file and self.eden_file + path.encode(),
            "social.media.refresh_repo": lambda _: None,
            "social.runtime.refresh_repo": lambda _: None,
            "social.mail.send_email": lambda *note: self.mail.append(note),
            "social.inbox.send_email": lambda *note: self.inbox_mail.append(note),
        }.items():
            self.enterContext(patch(name, side_effect=value))
        self.facts = self.enterContext(patch("social.runtime.check"))
        self.fresh()

    def save(self):
        (self.root / "state.json").write_text(json.dumps(self.data))

    def fresh(self):
        self.data = {}
        (self.root / "state.json").unlink(missing_ok=True)
        runtime.MARK.unlink(missing_ok=True)

    def confirm(self):
        """Hank writes the names the profiles show now into config.json."""
        for brand, block in self.cfg["brands"].items():
            for platform, target in block["targets"].items():
                target["name"] = self.web.names[brand][platform]

    screened = 0

    def screen(self, data, brand):
        self.screened += 1
        return JPEG + f"{brand} {self.screened}".encode()

    def tick(self, now=None):
        self.now = now or self.now
        with State(self.root) as store:
            ok = Cycle(self.cfg, store, Blotato("fixture"), lambda _: self.repo, DemoWriter(), lambda: self.now).run()
            self.data = store.data
        return ok

    def comment(self, body, *, user=HANK, edited=False, issue=1):
        self.repo.written += 1
        self.repo.comments.setdefault(issue, []).append(
            {"id": f"comment-{self.repo.written}", "user": {"id": user}, "body": body, "createdAt": self.now.isoformat(), "edited": edited}
        )

    def code(self, index=0):
        return self.data["previews"][index]["code"]

    def approved(self, drop=""):
        """Draft on Sunday, then Hank approves by phone."""
        self.tick()
        self.comment("/approve " + self.code() + drop)
        return self.tick(self.now + timedelta(minutes=15))

    def shown(self):
        """The issue titles, without the code each one ends with."""
        return [t.rsplit(" · ", 1)[0] for t in self.repo.titles]

    def subjects(self):
        return [m[1] for m in self.mail]

    def checks(self):
        """The messages after a closing or a withdrawal."""
        return [m[2] for m in self.mail if m[1].endswith("Stay Eden + Acacia Roofing · open Blotato's calendar and check both brands")]

    def statuses(self, prefix=""):
        return {k: r["status"] for k, r in self.data["posts"].items() if k.startswith(prefix)}
