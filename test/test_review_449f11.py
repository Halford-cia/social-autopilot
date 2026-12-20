"""Round-11 deep dive: approval is tracked per destination across changes, approvals and upgrades.

Every provider is simulated. Earlier releases run from this repository's own history (git show into a
temporary package), so an "upgrade" here is the real old code writing the ledger and issues, then this
version continuing from them. Nothing calls Blotato, Anthropic, CompanyCam or GitHub.
"""

import importlib
import json
import random
import signal
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import Mock, patch

from social.planner import CT, TIMES

REPO = Path(__file__).resolve().parent.parent
APPROVER = 123
FEEDS = {"eden": ("instagram", "facebook"), "acacia": ("instagram", "facebook", "googlebusiness")}
LOGINS = {("eden", "facebook"): "e-fb", ("acacia", "facebook"): "a-fb", ("acacia", "googlebusiness"): "a-g"}
SUNDAY = datetime(2099, 11, 29, 12, tzinfo=CT)
WEEK = "2099-11-30"
PER_TEST_SECONDS = 180

_RELEASES = {}
_HOLD = []


def release(commit=None):
    """The social package as of `commit` (None: this checkout), imported under its own name."""
    if commit is None:
        for part in ("cli", "planner", "runtime"):
            importlib.import_module("social." + part)
        return importlib.import_module("social")
    if commit not in _RELEASES:
        tmp = tempfile.TemporaryDirectory()
        _HOLD.append(tmp)
        name = "social_" + commit
        pkg = Path(tmp.name) / name
        pkg.mkdir()
        files = subprocess.run(["git", "ls-tree", "--name-only", commit, "social/"], cwd=REPO,
                               capture_output=True, text=True, check=True, timeout=30).stdout.split()
        for path in files:
            text = subprocess.run(["git", "show", f"{commit}:{path}"], cwd=REPO, capture_output=True,
                                  text=True, check=True, timeout=30).stdout
            (pkg / Path(path).name).write_text(text)
        example = subprocess.run(["git", "show", f"{commit}:config.example.json"], cwd=REPO,
                                 capture_output=True, text=True, check=True, timeout=30).stdout
        (Path(tmp.name) / "config.example.json").write_text(example)
        sys.path.insert(0, tmp.name)
        for part in ("cli", "planner", "runtime"):
            importlib.import_module(name + "." + part)
        _RELEASES[commit] = importlib.import_module(name)
    return _RELEASES[commit]


class World:
    """Blotato as the Mini sees it: connected accounts, Pages and locations with their names."""

    def __init__(self):
        self.instagram = {"e-ig1": "stayeden_one", "a-ig1": "acaciaroofs_one"}
        self.subs = {"e-fb": {"e-page1": "Stay Eden"}, "a-fb": {"a-page1": "Acacia Roofing"},
                     "a-g": {"accounts/1/locations/1": "Acacia Roofing Austin"}}
        self.down = set()
        self.now = None
        self.sent = []
        self.api = Mock()
        self.api.get.side_effect = self.get
        self.api.post.side_effect = self.post

    def get(self, path, **params):
        if path == "/users/me/accounts":
            items = [dict(id=i, platform="instagram", username=u) for i, u in self.instagram.items() if i not in self.down]
            items += [dict(id="e-fb", platform="facebook"), dict(id="a-fb", platform="facebook"),
                      dict(id="a-g", platform="googlebusiness")]
            return {"items": items}
        if path.startswith("/users/me/accounts/") and path.endswith("/subaccounts"):
            login = path.split("/")[4]
            return {"items": [dict(id=i, accountId=login, name=n) for i, n in self.subs.get(login, {}).items()
                              if i not in self.down]}
        if path.startswith("/posts/"):
            return {"status": "published"}
        return {"items": []}

    def post(self, path, body):
        self.sent.append((self.now, body))
        return {"postSubmissionId": "s-" + str(len(self.sent))}

    def reported(self, brand, platform, target):
        """(IDs, name) Blotato reports now for a configured destination, or None."""
        if platform == "instagram":
            name = self.instagram.get(target["accountId"])
            return None if name is None or target["accountId"] in self.down else "@" + name
        want = target.get("pageId") or target.get("locationId")
        if want in self.down:
            return None
        return self.subs.get(target["accountId"], {}).get(want)


class Issues:
    """The private operations repo: titles, bodies, Hank's comments, closure. Writes can be refused."""

    def __init__(self, clock):
        self.clock = clock
        self.numbers, self.bodies, self.comments, self.created = {}, {}, {}, {}
        self.closed = set()
        self.refuse = False

    def find(self, title):
        return self.numbers.get(title)

    def ensure(self, title, body):
        if title not in self.numbers:
            if self.refuse:
                raise RuntimeError("GitHub operation failed")
            n = len(self.numbers) + 1
            self.numbers[title], self.bodies[n], self.created[n] = n, body, self.clock()
        return self.numbers[title]

    def read(self, n):
        return ("", []) if n in self.closed else (self.bodies[n], list(self.comments.get(n, [])))

    def open(self, n):
        return n not in self.closed

    def closed_at(self, n):
        return self.clock().isoformat()

    def approve(self, n):
        command = self.bodies[n].split("`/approve ")[1].split("`")[0]
        self.comments[n] = [{"user": {"id": APPROVER}, "body": "/approve " + command, "edited": False}]
        return command


def config(social):
    cfg = social.cli.load_example()
    cfg.update(approverId=APPROVER, operationsRepo="owner/ops")
    cfg["brands"]["eden"]["targets"] = {"instagram": {"accountId": "e-ig1"},
                                        "facebook": {"accountId": "e-fb", "pageId": "e-page1"}}
    cfg["brands"]["acacia"]["targets"] = {
        "instagram": {"accountId": "a-ig1"},
        "facebook": {"accountId": "a-fb", "pageId": "a-page1"},
        "googlebusiness": {"accountId": "a-g", "locationId": "accounts/1/locations/1"},
    }
    for block in cfg["brands"].values():
        block["autoPublish"] = False
    return cfg


PHOTO = {
    "eden": {"url": "https://example.org/e.jpg", "source": {"kind": "repo", "path": "public/images/x-2.webp", "blob": "b"}},
    "acacia": {"url": "https://example.org/a.jpg",
               "source": {"kind": "companycam", "photo": "11", "project": "22", "updatedAt": 1, "hash": "h"}},
}


class Mini:
    """Run every brand's 15-minute cycle with one release of the code, as launchd would."""

    def __init__(self, social, root, cfg, world, issues):
        self.social, self.root, self.cfg, self.world, self.issues = social, root, cfg, world, issues
        writer = Mock()
        writer.generate.side_effect = social.cli.DemoWriter().generate
        self.writer = writer

    def tick(self, now):
        name = self.social.__name__ + ".runtime"
        self.world.now = now
        with self.social.runtime.State(self.root) as store, \
                patch(name + ".check"), \
                patch(name + ".media_picker"), \
                patch(name + ".recheck_repo", return_value="ok", create=True), \
                patch(name + ".recheck_company", return_value="ok", create=True), \
                patch(name + ".refresh_repo", create=True), \
                patch(name + ".secret", return_value="k", create=True):
            for brand in ("acacia", "eden"):
                photo = PHOTO[brand]
                self.social.runtime.media_picker.return_value = lambda _source, p=photo: json.loads(json.dumps(p))
                try:
                    self.social.runtime.tick_brand(brand, self.cfg, store, now, self.world.api, self.issues, self.writer)
                except RuntimeError:
                    pass  # a held destination or refused write raises after the cycle; the cycle still ran

    def ledger(self):
        return json.loads((self.root / "state.json").read_text())


def holders(record):
    """Every saved preview of a week, whatever release saved it."""
    out = [record] + list(record.get("recovered", [])) + list(record.get("priorReplacements", []))
    if "replacement" in record:
        out.append(record["replacement"])
    for holder in list(out):
        out += list(holder.get("reapprovals", {}).values())
    return out


def slot_times():
    out = []
    for brand in ("acacia", "eden"):
        for i, (h, m) in enumerate(TIMES[brand]):
            out.append((SUNDAY + timedelta(days=1 + i)).replace(hour=h, minute=m))
    return sorted(set(out))


class Oracle:
    """Approval per destination, from what Hank did and saw.

    A feed is approved for the week by Hank's command on a preview that verified it, provided the
    preview was made after the feed's last change (configured IDs or reported name). A change to that
    feed ends it; a change to any other feed does not. Closing the issue or editing the command ends
    it, with no fallback. An upgrade changes nothing."""

    def __init__(self):
        self.step = 0
        self.changed = {}  # (brand, feed) -> step of its last change
        self.approved = {}  # (brand, feed) -> (issue, destination, platforms by day)
        self.created = {}  # issue -> step

    def tick(self):
        self.step += 1

    def change(self, brand, feed):
        self.step += 1
        self.changed[(brand, feed)] = self.step
        self.approved.pop((brand, feed), None)  # a changed feed needs a new approval, even changed back

    def on_new_issues(self, issues):
        for n in issues.bodies:
            self.created.setdefault(n, self.step)

    def approve(self, ledger, n):
        self.step += 1
        for key, record in ledger["batches"].items():
            if not key.endswith("/" + WEEK) or "batch" not in record:
                continue
            brand = key.split("/")[0]
            for holder in holders(record):
                if holder.get("issue") != n:
                    continue
                batch = holder["batch"]
                scope = holder.get("scope") or list(batch["targets"])
                for feed in scope:
                    shown = (batch.get("destinations") or {}).get(feed)
                    if not isinstance(shown, dict) or not shown.get("name"):
                        continue
                    if self.created[n] <= self.changed.get((brand, feed), -1):
                        continue
                    days = [feed in d["platforms"] for d in batch["days"]]
                    self.approved[(brand, feed)] = (n, shown, days)

    def revoke(self, n):
        for key, (issue, _, _) in list(self.approved.items()):
            if issue == n:
                del self.approved[key]

    def expected(self, cfg, world, now):
        out = set()
        for brand in FEEDS:
            for i, (h, m) in enumerate(TIMES[brand]):
                if (SUNDAY + timedelta(days=1 + i)).replace(hour=h, minute=m) != now:
                    continue
                for feed in FEEDS[brand]:
                    grant = self.approved.get((brand, feed))
                    if grant is None or not grant[2][i]:
                        continue
                    target = cfg["brands"][brand]["targets"][feed]
                    shown = grant[1]
                    if any(shown.get(k) != v for k, v in target.items()):
                        continue
                    if world.reported(brand, feed, target) != shown["name"]:
                        continue
                    out.add((brand, feed, json.dumps(target, sort_keys=True)))
        return out


def sent_now(world, now):
    out = set()
    for when, body in world.sent:
        if when != now:
            continue
        post = body["post"]
        feed = post["target"]["targetType"]
        target = {"accountId": post["accountId"]}
        for key in ("pageId", "locationId"):
            if key in post["target"]:
                target[key] = post["target"][key]
        brand = "acacia" if post["accountId"].startswith("a-") else "eden"
        out.add((brand, feed, json.dumps(target, sort_keys=True)))
    return out


class Timed(unittest.TestCase):
    def setUp(self):
        signal.signal(signal.SIGALRM, self._timeout)
        signal.alarm(PER_TEST_SECONDS)
        self.addCleanup(signal.alarm, 0)
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    @staticmethod
    def _timeout(*_):
        raise TimeoutError("test exceeded its time limit")


class Scenario:
    """One week for both brands: Sunday draft, slots Monday to Sunday, Hank's actions in between."""

    def __init__(self, test, rng, *, start=None, legacy_ops=False):
        self.test, self.rng = test, rng
        self.world = World()
        self.clock_now = SUNDAY
        self.issues = Issues(lambda: self.clock_now)
        self.social = release(start)
        self.cfg = config(self.social)
        self.oracle = Oracle()
        self.legacy_ops = legacy_ops
        self.mini = Mini(self.social, test.root, self.cfg, self.world, self.issues)
        self.fresh = 1
        self.used = {(b, f): [json.dumps(self.cfg["brands"][b]["targets"][f], sort_keys=True)]
                     for b in FEEDS for f in FEEDS[b]}
        self.checked = 0
        self.log = []

    def tick(self, now, *, check=None):
        """One cycle. On this version every submission is compared with the oracle (earlier releases
        only build the ledger and issues this version continues from)."""
        if check is None:
            check = self.social.__name__ == "social"
        self.clock_now = now
        self.oracle.tick()
        before = len(self.world.sent)
        expected = self.oracle.expected(self.cfg, self.world, now) if check else None
        self.mini.tick(now)
        self.oracle.on_new_issues(self.issues)
        if check:
            got = sent_now(self.world, now)
            self.test.assertEqual(got, expected, f"at {now:%a %H:%M} after {self.log}")
            self.test.assertEqual(len(self.world.sent) - before, len(got), "duplicate submission")
            self.checked += 1

    def upgrade(self, commit=None):
        self.log.append(("upgrade", commit))
        self.social = release(commit)
        self.mini = Mini(self.social, self.test.root, self.cfg, self.world, self.issues)

    def week_issues(self):
        ledger = self.mini.ledger()
        out = []
        for key, record in ledger["batches"].items():
            if key.endswith("/" + WEEK) and "batch" in record:
                out += [h["issue"] for h in holders(record) if "issue" in h]
        return [n for n in out if n not in self.issues.closed]

    # Hank's actions ------------------------------------------------------------------------------
    def approve(self, n):
        self.log.append(("approve", n))
        self.issues.approve(n)
        self.oracle.approve(self.mini.ledger(), n)

    def close(self, n):
        self.log.append(("close", n))
        self.issues.closed.add(n)
        self.oracle.revoke(n)

    def edit(self, n):
        self.log.append(("edit", n))
        for c in self.issues.comments.get(n, []):
            c["edited"] = True
        self.oracle.revoke(n)

    def set_target(self, brand, feed, value):
        self.cfg["brands"][brand]["targets"][feed] = value
        key = json.dumps(value, sort_keys=True)
        if key not in self.used[(brand, feed)]:
            self.used[(brand, feed)].append(key)
        self.oracle.change(brand, feed)

    def change(self, brand, feed, *, back=False, mistype=False):
        self.log.append(("change", brand, feed, "back" if back else "typo" if mistype else "new"))
        prefix = "e" if brand == "eden" else "a"
        self.fresh += 1
        current = json.dumps(self.cfg["brands"][brand]["targets"][feed], sort_keys=True)
        earlier = [k for k in self.used[(brand, feed)] if k != current]
        if back and earlier:
            return self.set_target(brand, feed, json.loads(self.rng.choice(earlier)))
        if feed == "instagram":
            ident = f"{prefix}-ig{self.fresh}"
            if not mistype:
                self.world.instagram[ident] = f"{'stayeden' if brand == 'eden' else 'acaciaroofs'}_{self.fresh}"
            return self.set_target(brand, feed, {"accountId": ident})
        login = LOGINS[(brand, feed)]
        ident = f"{prefix}-page{self.fresh}" if feed == "facebook" else f"accounts/1/locations/{self.fresh}"
        if not mistype:
            self.world.subs[login][ident] = ("Stay Eden " if brand == "eden" else "Acacia Roofing ") + str(self.fresh)
        key = "pageId" if feed == "facebook" else "locationId"
        self.set_target(brand, feed, {"accountId": login, key: ident})

    def correct_typo(self, brand, feed):
        """Hank fixes a mistyped ID: make the configured ID exist in Blotato. Still a change."""
        target = self.cfg["brands"][brand]["targets"][feed]
        self.log.append(("connect", brand, feed))
        if feed == "instagram":
            self.world.instagram.setdefault(target["accountId"], "connected_" + str(self.fresh))
        else:
            self.world.subs[target["accountId"]].setdefault(target.get("pageId") or target.get("locationId"),
                                                            "Stay Eden" if brand == "eden" else "Acacia Roofing")
        self.world.down.discard(target["accountId"])

    def rename(self, brand, feed):
        self.log.append(("rename", brand, feed))
        target = self.cfg["brands"][brand]["targets"][feed]
        self.fresh += 1
        if feed == "instagram":
            if target["accountId"] in self.world.instagram:
                self.world.instagram[target["accountId"]] += "x"
        else:
            subs = self.world.subs[target["accountId"]]
            ident = target.get("pageId") or target.get("locationId")
            if ident in subs:
                subs[ident] = subs[ident] + " " + str(self.fresh)
        self.oracle.change(brand, feed)

    def toggle(self, brand, feed):
        target = self.cfg["brands"][brand]["targets"][feed]
        ident = target["accountId"] if feed == "instagram" else target.get("pageId") or target.get("locationId")
        self.log.append(("reconnect" if ident in self.world.down else "disconnect", brand, feed))
        self.world.down.symmetric_difference_update({ident})

    def random_action(self):
        rng = self.rng
        brand = rng.choice(("acacia", "eden"))
        feed = rng.choice(FEEDS[brand])
        roll = rng.random()
        open_issues = [n for n in self.week_issues() if not self.issues.comments.get(n)]
        approved = [n for n in self.week_issues() if self.issues.comments.get(n)]
        if roll < 0.40 and open_issues:
            self.approve(rng.choice(open_issues))
        elif roll < 0.62:
            self.change(brand, feed, back=not self.legacy_ops and rng.random() < 0.3,
                        mistype=rng.random() < 0.25)
        elif roll < 0.68:
            self.correct_typo(brand, feed)
        elif self.legacy_ops:
            return
        elif roll < 0.76:
            self.rename(brand, feed)
        elif roll < 0.84:
            self.toggle(brand, feed)
        elif roll < 0.88 and approved:
            self.close(rng.choice(approved))
        elif roll < 0.92 and approved:
            self.edit(rng.choice(approved))
        elif roll < 1.0:
            self.upgrade()

    def run(self, *, upgrade_at=None, upgrade_to=None, actions=(0, 3)):
        """Sunday draft, Hank's random actions between slots, a check at every slot and action."""
        self.tick(SUNDAY, check=False)
        for n in self.week_issues():
            if self.rng.random() < 0.85:
                self.approve(n)
        self.tick(SUNDAY + timedelta(minutes=15), check=self.social.__name__ == "social")
        slots = slot_times()
        for k, slot in enumerate(slots):
            if upgrade_at is not None and slot >= upgrade_at and self.social.__name__ != "social":
                self.upgrade(upgrade_to)
            self.tick(slot, check=self.social.__name__ == "social")
            following = slots[k + 1] if k + 1 < len(slots) else slot + timedelta(hours=3)
            if following - slot < timedelta(minutes=75):
                continue
            moment = slot + timedelta(minutes=35)
            for _ in range(self.rng.randint(*actions)):
                self.random_action()
                moment += timedelta(minutes=1)
                self.tick(moment, check=self.social.__name__ == "social")


class PerDestinationProperty(Timed):
    """Random weeks of approvals, ID changes, renames, outages, closures and restarts, both brands."""

    def test_random_weeks_match_per_destination_approval(self):
        for seed in range(16):
            with self.subTest(seed=seed):
                self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
                week = Scenario(self, random.Random(seed))
                week.run()
                self.assertGreater(week.checked, 20)

    def test_a_change_to_one_feed_never_stops_another_approved_feed(self):
        for seed in range(8):
            with self.subTest(seed=seed):
                self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
                rng = random.Random(1000 + seed)
                week = Scenario(self, rng)
                week.tick(SUNDAY, check=False)
                for n in week.week_issues():
                    week.approve(n)
                # Pick one feed per brand to keep; change, rename, mistype or restart only the others.
                kept = {b: rng.choice(FEEDS[b]) for b in FEEDS}
                slots = slot_times()
                for k, slot in enumerate(slots):
                    week.tick(slot)
                    if k + 1 < len(slots) and slots[k + 1] - slot >= timedelta(minutes=75):
                        brand = rng.choice(("acacia", "eden"))
                        feed = rng.choice([f for f in FEEDS[brand] if f != kept[brand]])
                        action = rng.choice(("new", "back", "typo", "rename", "upgrade"))
                        if action == "rename":
                            week.rename(brand, feed)
                        elif action == "upgrade":
                            week.upgrade()
                        else:
                            week.change(brand, feed, back=action == "back", mistype=action == "typo")
                        week.tick(slot + timedelta(minutes=35))
                        pending = [n for n in week.week_issues() if not week.issues.comments.get(n)]
                        if pending and rng.random() < 0.5:
                            week.approve(rng.choice(pending))
                            week.tick(slot + timedelta(minutes=36))
                for brand, feed in kept.items():
                    count = sum(1 for _, b in week.world.sent if b["post"]["target"]["targetType"] == feed
                                and b["post"]["accountId"].startswith(brand[0] + "-"))
                    self.assertEqual(count, 7, (brand, feed, week.log))


class UpgradeProperty(Timed):
    """The same random weeks started on an earlier release and finished on this one."""

    def run_from(self, commit, seeds):
        for seed in seeds:
            with self.subTest(commit=commit, seed=seed):
                self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
                rng = random.Random(seed)
                week = Scenario(self, rng, start=commit, legacy_ops=True)
                cut = slot_times()[rng.randint(2, 9)]
                week.run(upgrade_at=cut, actions=(1, 3))
                self.assertGreater(week.checked, 3)

    def test_round_six_release_then_this_version(self):
        self.run_from("c479bc6", range(10))

    def test_post_only_release_then_this_version(self):
        self.run_from("547d94f", range(100, 108))


class ReviewReproductions(Timed):
    """Each reproduction from reviews 449r8, 449r10 and 449r11, on the real earlier releases."""

    def week(self, commit):
        week = Scenario(self, random.Random(0), start=commit)
        week.tick(SUNDAY, check=False)
        for n in week.week_issues():
            week.approve(n)
        week.oracle_sunday = dict(week.oracle.approved)
        return week

    def slots(self, brand="eden"):
        return [(SUNDAY + timedelta(days=1 + i)).replace(hour=h, minute=m) for i, (h, m) in enumerate(TIMES[brand])]

    def facebook(self, week, brand="eden"):
        return [(when, b["post"]["target"]["pageId"]) for when, b in week.world.sent
                if b["post"]["target"]["targetType"] == "facebook" and b["post"]["accountId"].startswith(brand[0] + "-")]

    def instagram(self, week, brand="eden"):
        return [(when, b["post"]["accountId"]) for when, b in week.world.sent
                if b["post"]["target"]["targetType"] == "instagram" and b["post"]["accountId"].startswith(brand[0] + "-")]

    def correction_issue(self, week, brand="eden"):
        record = week.mini.ledger()["batches"][f"{brand}/{WEEK}"]
        return record["replacement"]["issue"]

    def joint_then_instagram(self, brand, *, held, same_id=False):
        """Old release: Tuesday both feeds change (Instagram held if `held`); Hank approves the joint
        preview; Page B posts Tuesday and Wednesday; Thursday only Instagram changes; upgrade."""
        week, t, page_b, joint = self.old_joint(brand, held=held)
        if same_id:
            week.correct_typo(brand, "instagram")  # reconnect the same account: not a config change
        else:
            week.change(brand, "instagram")  # corrected Instagram ID
        week.tick(t[2] + timedelta(hours=2))  # the old release makes its combined preview
        pending = self.correction_issue(week, brand)
        self.assertNotEqual(pending, joint)
        week.upgrade()
        return week, t, page_b, pending

    def old_joint(self, brand, *, held):
        """Round six through Wednesday: both feeds changed Tuesday, joint preview approved, Page B live."""
        week = self.week("c479bc6")
        t = self.slots(brand)
        week.tick(t[0])
        moment = t[0] + timedelta(hours=2)
        week.change(brand, "facebook")
        week.change(brand, "instagram", mistype=held)
        week.tick(moment)
        joint = self.correction_issue(week, brand)
        if held:
            self.assertIn("Instagram: not verified, held", week.issues.bodies[joint])
        week.approve(joint)
        for slot in t[1:3]:
            week.tick(slot - timedelta(hours=1))
            week.tick(slot)
        page_b = week.cfg["brands"][brand]["targets"]["facebook"]["pageId"]
        self.assertEqual([p for _, p in self.facebook(week, brand)][-2:], [page_b] * 2)
        return week, t, page_b, joint

    def test_joint_correction_made_during_a_page_outage_keeps_page_b(self):
        # Round six made its combined preview while Blotato could not read Page B, so that preview
        # holds the Page with the same IDs. That is no change to Page B: its approval stands.
        for brand in ("eden", "acacia"):
            with self.subTest(brand=brand):
                self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
                week, t, page_b, joint = self.old_joint(brand, held=False)
                week.toggle(brand, "facebook")  # Page B unreadable
                week.change(brand, "instagram")
                week.tick(t[2] + timedelta(hours=2))
                pending = self.correction_issue(week, brand)
                self.assertIn("Facebook Page: not verified, held", week.issues.bodies[pending])
                week.upgrade()
                week.tick(t[3] - timedelta(hours=2))
                week.toggle(brand, "facebook")  # back
                for slot in t[3:]:
                    week.tick(slot - timedelta(hours=1))
                    week.tick(slot)
                self.assertEqual([p for when, p in self.facebook(week, brand) if when >= t[3]], [page_b] * 4)
                titles = [title for title in week.issues.numbers if "corrected destinations" in title]
                self.assertEqual(len(titles), 2)  # no new Facebook correction

    def test_page_changed_back_under_round_six_keeps_posting_after_upgrade(self):
        # Round six returned a feed changed back to Sunday's destination to the weekly preview, and kept
        # posting it under Sunday's approval. The upgrade keeps doing exactly that.
        for brand in ("eden", "acacia"):
            with self.subTest(brand=brand):
                self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
                week, t, page_b, joint = self.old_joint(brand, held=False)
                sunday_page = {"accountId": LOGINS[(brand, "facebook")], "pageId": brand[0] + "-page1"}
                week.log.append(("back", brand, "facebook"))
                week.set_target(brand, "facebook", sunday_page)
                week.oracle.approved[(brand, "facebook")] = week.oracle_sunday[(brand, "facebook")]
                week.tick(t[2] + timedelta(hours=2))
                self.assertNotIn("facebook", week.mini.ledger()["batches"][f"{brand}/{WEEK}"]["replacement"]["batch"]["targets"])
                week.tick(t[3])
                old = [p for when, p in self.facebook(week, brand) if when >= t[3]]
                week.upgrade()
                for slot in t[4:]:
                    week.tick(slot)
                self.assertEqual(old + [p for when, p in self.facebook(week, brand) if when > t[3]],
                                 [brand[0] + "-page1"] * 4)

    def test_approving_a_pending_preview_that_repeats_page_b_moves_its_approval(self):
        # Round six: Instagram corrected back to Sunday's account, so its newest preview names Page B
        # alone. Hank approves it, then closes the original joint issue: Page B keeps posting.
        week, t, page_b, joint = self.old_joint("eden", held=True)
        week.log.append(("back", "eden", "instagram"))
        week.set_target("eden", "instagram", {"accountId": "e-ig1"})
        week.oracle.approved[("eden", "instagram")] = week.oracle_sunday[("eden", "instagram")]
        week.tick(t[2] + timedelta(hours=2))
        pending = self.correction_issue(week, "eden")
        self.assertEqual(list(week.mini.ledger()["batches"][f"eden/{WEEK}"]["replacement"]["batch"]["targets"]),
                         ["facebook"])
        week.upgrade()
        week.tick(t[3])
        week.approve(pending)
        week.tick(t[3] + timedelta(hours=1))
        week.close(joint)
        for slot in t[4:]:
            week.tick(slot)
        self.assertEqual([p for when, p in self.facebook(week) if when >= t[3]], [page_b] * 4)

    def test_r8_joint_approval_survives_an_instagram_only_change_and_upgrade(self):
        for brand in ("eden", "acacia"):
            with self.subTest(brand=brand):
                self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
                week, t, page_b, pending = self.joint_then_instagram(brand, held=False)
                before = len(self.instagram(week, brand))
                for slot in t[3:]:
                    week.tick(slot)
                self.assertEqual([p for when, p in self.facebook(week, brand) if when >= t[3]], [page_b] * 4)
                self.assertEqual(len(self.instagram(week, brand)), before)

    def test_r8_approving_the_pending_preview_after_thursday_keeps_page_b_whole(self):
        for brand in ("eden", "acacia"):
            with self.subTest(brand=brand):
                self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
                week, t, page_b, pending = self.joint_then_instagram(brand, held=False)
                week.tick(t[3])
                week.approve(pending)
                for slot in t[4:]:
                    week.tick(slot)
                self.assertEqual([p for when, p in self.facebook(week, brand) if when >= t[3]], [page_b] * 4)
                new_ig = week.cfg["brands"][brand]["targets"]["instagram"]["accountId"]
                self.assertEqual([a for when, a in self.instagram(week, brand) if when >= t[3]], [new_ig] * 3)

    def test_r10_corrected_held_instagram_id_keeps_page_b(self):
        for brand in ("eden", "acacia"):
            with self.subTest(brand=brand):
                self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
                week, t, page_b, pending = self.joint_then_instagram(brand, held=True)
                ledger = week.mini.ledger()
                self.assertNotIn("recovered", ledger["batches"][f"{brand}/{WEEK}"])
                for slot in t[3:]:
                    week.tick(slot - timedelta(hours=3))
                    week.tick(slot)
                    week.tick(slot + timedelta(minutes=15))
                self.assertEqual([p for when, p in self.facebook(week, brand) if when >= t[3]], [page_b] * 4)
                self.assertEqual([a for when, a in self.instagram(week, brand) if when >= t[3]], [])
                self.assertFalse(any("needs reapproval" in title for title in week.issues.numbers))
                self.assertEqual(len(week.mini.ledger()["batches"][f"{brand}/{WEEK}"]["recovered"]), 1)

    def test_r10_same_id_reconnected_keeps_page_b(self):
        week, t, page_b, _ = self.joint_then_instagram("eden", held=True, same_id=True)
        for slot in t[3:]:
            week.tick(slot)
        self.assertEqual([p for when, p in self.facebook(week) if when >= t[3]], [page_b] * 4)

    def test_r10_approving_the_combined_preview_after_thursday(self):
        for brand in ("eden", "acacia"):
            with self.subTest(brand=brand):
                self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
                week, t, page_b, pending = self.joint_then_instagram(brand, held=True)
                week.tick(t[3])
                week.approve(pending)
                for slot in t[4:]:
                    week.tick(slot)
                self.assertEqual([p for when, p in self.facebook(week, brand) if when >= t[3]], [page_b] * 4)
                new_ig = week.cfg["brands"][brand]["targets"]["instagram"]["accountId"]
                self.assertEqual([a for when, a in self.instagram(week, brand) if when >= t[3]], [new_ig] * 3)

    @staticmethod
    def joint_issue(week, pending):
        """The overwritten joint correction Hank approved on the old release."""
        titles = {n: title for title, n in week.issues.numbers.items()}
        return next(n for n, cs in week.issues.comments.items()
                    if cs and n != pending and "corrected destinations" in titles[n])

    def test_r10_withdrawing_the_original_approval_still_stops_page_b(self):
        for withdraw in ("edit", "close"):
            with self.subTest(withdraw=withdraw):
                self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
                week, t, page_b, pending = self.joint_then_instagram("eden", held=True)
                week.tick(t[3])
                getattr(week, withdraw)(self.joint_issue(week, pending))
                for slot in t[4:]:
                    week.tick(slot)
                self.assertEqual([p for when, p in self.facebook(week) if when >= t[3]], [page_b])
                self.assertEqual(self.instagram(week)[-1][0] < t[3], True)

    def test_r10_edited_original_body_holds_page_b(self):
        week, t, page_b, pending = self.joint_then_instagram("eden", held=True)
        joint = self.joint_issue(week, pending)
        week.issues.bodies[joint] = week.issues.bodies[joint].replace("Stay Eden", "Stay  Eden", 1)
        week.oracle.revoke(joint)
        for slot in t[3:]:
            week.tick(slot)
        self.assertEqual([p for when, p in self.facebook(week) if when >= t[3]], [])
        # Round 12: the edited approval keeps its place (rebuilt from the ledger), and approves nothing.
        recovered = week.mini.ledger()["batches"][f"eden/{WEEK}"].get("recovered", [])
        self.assertIn(joint, [r["issue"] for r in recovered])

    def test_r11_unissued_old_draft_opens_in_current_wording(self):
        week = Scenario(self, random.Random(0), start="547d94f")
        week.issues.refuse = True
        wednesday = SUNDAY + timedelta(days=3)
        for hours in (0, 2, 5):
            week.tick(wednesday + timedelta(hours=hours), check=False)
        self.assertEqual(week.issues.numbers, {})
        self.assertIn(f"eden/{SUNDAY.date() + timedelta(days=8)}", week.mini.ledger()["batches"])
        week.issues.refuse = False
        week.upgrade()
        week.tick(wednesday + timedelta(days=1), check=False)
        eden = [n for title, n in week.issues.numbers.items() if title.startswith("Social · Stay Eden · approve")]
        self.assertEqual(len(eden), 1)
        body = week.issues.bodies[eden[0]]
        self.assertNotIn("automatic replies", body)
        self.assertIn("Hank handles all replies", body)
        command = week.issues.approve(eden[0])
        record = week.mini.ledger()["batches"][f"eden/{SUNDAY.date() + timedelta(days=8)}"]
        self.assertEqual(record["batch"]["previewVersion"], 2)
        self.assertEqual(command, release().planner.identity(record["batch"]))

    def test_r11_issue_created_but_reply_lost_keeps_its_exact_wording(self):
        week = Scenario(self, random.Random(0), start="547d94f")
        original = week.issues.ensure

        def lost(title, body):
            number = original(title, body)
            raise RuntimeError("GitHub operation failed")  # created, reply lost

        week.issues.ensure = lost
        wednesday = SUNDAY + timedelta(days=3)
        week.tick(wednesday, check=False)
        week.issues.ensure = original
        made = dict(week.issues.numbers)
        self.assertTrue(made)
        week.upgrade()
        week.tick(wednesday + timedelta(days=1), check=False)
        key = f"eden/{SUNDAY.date() + timedelta(days=8)}"
        record = week.mini.ledger()["batches"][key]
        title = "Social · Stay Eden · approve " + key.split("/")[1]
        self.assertEqual(record["issue"], made[title])
        self.assertEqual([t for t in week.issues.numbers if t.startswith("Social · Stay Eden · approve")],
                         [t for t in made if t.startswith("Social · Stay Eden · approve")])  # no second issue
        self.assertNotIn("previewVersion", record["batch"])
        command = week.issues.approve(record["issue"])
        week.tick(wednesday + timedelta(days=1, minutes=15), check=False)
        self.assertIn(command, week.mini.ledger()["appliedApprovals"]["eden"])


class RebuildFromIssue(Timed):
    """A correction round six overwrote is rebuilt only from what its issue showed Hank."""

    def setUp(self):
        super().setUp()
        from datetime import date

        from social.planner import identity, plan, preview, replacement

        self.identity, self.preview, self.replacement = identity, preview, replacement
        targets = {"instagram": {"accountId": "ig"}, "facebook": {"accountId": "fb", "pageId": "p"}}
        self.ig = {"accountId": "ig2", "name": "@stayeden_two"}
        self.fb = {"accountId": "fb", "pageId": "p2", "name": "Stay Eden Cabins"}
        self.original = plan("eden", date(2099, 11, 30), lambda _: "https://example.org/x.jpg", targets,
                             destinations={p: dict(t, name="Stay Eden" if p == "facebook" else "@stayeden_one")
                                           for p, t in targets.items()})

    def approved(self, shown, held):
        targets = {p: {k: v for k, v in d.items() if k != "name"} for p, d in shown.items()}
        targets.update(held)
        batch = self.replacement(self.original, targets, shown, legacy=True)
        return batch, self.identity(batch)

    def test_held_feed_rebuilds_from_the_body_alone(self):
        from social.runtime import rebuild

        batch, token = self.approved({"facebook": self.fb}, {"instagram": {"accountId": "typo"}})
        options = {"facebook": [self.fb], "instagram": [self.ig]}
        found = rebuild(self.original, self.preview(batch), token, options, {"facebook": [self.fb]})
        self.assertEqual(found["destinations"], {"facebook": self.fb})
        self.assertEqual(self.preview(found, token), self.preview(batch))
        # Round 12: the verified Page must be one Hank's approvals confirmed.
        self.assertIsNone(rebuild(self.original, self.preview(batch), token, options, {}))

    def test_same_line_for_two_saved_destinations_is_refused_when_a_feed_was_held(self):
        from social.runtime import rebuild

        batch, token = self.approved({"facebook": self.fb}, {"instagram": {"accountId": "typo"}})
        twin = dict(self.fb, accountId="other-login")  # same Page and name through another login
        self.assertIsNone(rebuild(self.original, self.preview(batch), token,
                                  {"facebook": [self.fb, twin], "instagram": [self.ig]},
                                  {"facebook": [self.fb, twin]}))

    def test_no_held_feed_needs_the_exact_token(self):
        from social.runtime import approved_batch, rebuild

        batch, token = self.approved({"facebook": self.fb, "instagram": self.ig}, {})
        twin = dict(self.ig, accountId="ig-other")  # same handle, other account ID
        options = {"facebook": [self.fb], "instagram": [twin, self.ig]}
        found = approved_batch(self.original, token, options, {})
        self.assertEqual(self.identity(found), token)
        self.assertEqual(found["destinations"]["instagram"]["accountId"], "ig2")
        # Round 12: with every target known, a rendering match alone never stands in for the token.
        self.assertIsNone(rebuild(self.original, self.preview(batch), token, options, options))
        self.assertIsNone(approved_batch(self.original, token, {"facebook": [self.fb], "instagram": [twin]}, {}))


if __name__ == "__main__":
    unittest.main()
