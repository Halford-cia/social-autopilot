"""Regression tests for review 449r2 (PR #1). Every provider is mocked; Git remotes are local paths."""

import json
import subprocess
import tempfile
import unittest
from datetime import UTC, date, datetime, timedelta
from io import BytesIO
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image

from social.cli import load_example
from social.planner import CT, identity, plan, preview
from social.runtime import State, process_inbox, tick_brand
from social.workflow import publish
from test_review_449r import dm, valid_writer

TARGETS = {"instagram": {"accountId": "ig"}, "facebook": {"accountId": "fb", "pageId": "page"}}
SOURCE = {"kind": "repo", "path": "public/images/x-2.webp", "blob": "b"}
PHOTO = {"url": "https://example.org/safe.jpg", "source": SOURCE}


def dests(targets=TARGETS, names=None):
    """The destinations check_destinations resolves: each configured ID plus the name Blotato reports."""
    names = names or {"instagram": "@stayeden_fredericksburgtx", "facebook": "Stay Eden"}
    return {p: dict(targets[p], name=names[p]) for p in targets if p in names}


def valid_cfg():
    """A config that passes validate_config as it stands."""
    cfg = load_example()
    cfg["approverId"] = 123
    cfg["operationsRepo"] = "owner/ops"
    for brand, block in cfg["brands"].items():
        for platform, dest in block["targets"].items():
            for key in dest:
                dest[key] = f"{brand}-{platform}-{key}"
    cfg["brands"]["eden"]["targets"] = json.loads(json.dumps(TARGETS))
    return cfg


def blotato(page_names, *, posts=(), subaccounts_fail=False):
    """Mock Blotato: connected accounts, Facebook Pages {id: name}, published posts and submissions."""
    api = Mock()

    def get(path, **params):
        if path == "/users/me/accounts":
            return {
                "items": [
                    dict(id="ig", platform="instagram", username="stayeden_fredericksburgtx"),
                    dict(id="fb", platform="facebook", username=""),
                ]
            }
        if path.endswith("/subaccounts"):
            if subaccounts_fail:
                from social.api import RemoteError

                raise RemoteError(503)
            return {"items": [dict(id=i, accountId="fb", name=n) for i, n in page_names.items()]}
        if path == "/posts":
            return {"items": list(posts)}
        if path.startswith("/posts/"):
            return {"status": "scheduled"}
        return {"items": []}

    api.get.side_effect = get
    # Rows are sent as their slot comes due and publish immediately: no scheduledTime (449r3 P0-1).
    api.post.side_effect = lambda path, body: {"postSubmissionId": "s-" + str(api.post.call_count)}
    return api


def sunday(year=2099, month=11, day=29):
    now = datetime(year, month, day, 12, tzinfo=CT)
    return now - timedelta(days=(now.weekday() + 1) % 7)


def fb_posts(api):
    return [c.args[1] for c in api.post.call_args_list if c.args[1]["post"]["target"]["targetType"] == "facebook"]


class Ticks:
    """Drive tick_brand like launchd does, with Hank approving the week's preview from his phone."""

    def __init__(self, test, store, cfg, api):
        self.test, self.store, self.cfg, self.api = test, store, cfg, api
        self.numbers, self.bodies, self.comments = {}, {}, {}
        self.issues = Mock()

        def ensure(title, body):
            if title not in self.numbers:
                self.numbers[title] = max(self.numbers.values(), default=0) + 1
                self.bodies[self.numbers[title]] = body
            return self.numbers[title]

        self.issues.ensure.side_effect = ensure
        self.issues.find.side_effect = self.numbers.get
        self.issues.read.side_effect = lambda n: (self.bodies[n], self.comments.get(n, []))
        self.issues.open.return_value = True

    def tick(self, now):
        with (
            patch("social.runtime.check"),
            patch("social.runtime.media_picker", return_value=lambda _: dict(PHOTO)),
            patch("social.runtime.recheck_repo", return_value="ok"),
            patch("social.runtime.refresh_repo", create=True),
        ):
            try:
                tick_brand("eden", self.cfg, self.store, now, self.api, self.issues, valid_writer())
            except RuntimeError:
                pass  # a held destination raises after the cycle; the cycle still ran

    def approve(self, now):
        """Hank's exact, unedited approval of the preview prepared this Sunday."""
        self.tick(now)
        week = (now.date() + timedelta(days=1)).isoformat()
        record = self.store.data["batches"]["eden/" + week]
        batch = record["batch"]
        self.test.assertEqual(self.bodies[record["issue"]], preview(batch))
        self.comments[record["issue"]] = [
            {"user": {"id": 123}, "body": "/approve " + identity(batch), "edited": False}
        ]
        self.tick(now)
        return batch


class HeldDestination(unittest.TestCase):
    """P0-1: a destination the preview marks held never receives a post."""

    def test_page_named_for_the_other_brand_receives_nothing_after_approval(self):
        cfg = valid_cfg()
        api = blotato({"page": "Acacia Roofing"})
        with (
            tempfile.TemporaryDirectory() as tmp,
            State(Path(tmp)) as store,
            patch("social.workflow.SUBMIT_AHEAD", timedelta(days=30), create=True),
        ):
            run = Ticks(self, store, cfg, api)
            now = sunday()
            batch = run.approve(now)
            self.assertIn("Facebook Page: not verified", preview(batch))
            for hours in range(1, 24 * 8, 6):  # every slot of the week comes due
                run.tick(now + timedelta(hours=hours))
            self.assertEqual(fb_posts(api), [])
            ig = [c for c in api.post.call_args_list if c.args[1]["post"]["target"]["targetType"] == "instagram"]
            self.assertEqual(len(ig), 7)

    def test_same_page_name_on_a_different_page_id_needs_a_fresh_approval(self):
        cfg = valid_cfg()
        api = blotato({"page": "Stay Eden", "page2": "Stay Eden"})
        with (
            tempfile.TemporaryDirectory() as tmp,
            State(Path(tmp)) as store,
            patch("social.workflow.SUBMIT_AHEAD", timedelta(days=30), create=True),
        ):
            run = Ticks(self, store, cfg, api)
            first = sunday()
            run.approve(first)
            run.approve(first + timedelta(days=7))
            self.assertEqual(len(store.data["approvals"]["eden"]), 2)
            sent = api.post.call_count
            cfg["brands"]["eden"]["autoPublish"] = True
            cfg["brands"]["eden"]["targets"]["facebook"]["pageId"] = "page2"
            third = first + timedelta(days=15, hours=-6)  # Monday 6 a.m. of the third week
            fb_sent = len(fb_posts(api))
            run.tick(third)
            run.tick(third + timedelta(hours=6))
            self.assertIn("eden/" + third.date().isoformat(), store.data["batches"])
            # The Page whose ID changed gets nothing; the unchanged Instagram feed keeps posting (449r5 P1-1).
            self.assertEqual(len(fb_posts(api)), fb_sent)
            self.assertEqual(api.post.call_count - sent, 7)
            titles = [c.args[0] for c in run.issues.ensure.call_args_list]
            self.assertTrue(any("destinations changed" in t for t in titles))

    def test_inbox_needs_the_approved_page_id_not_just_its_name(self):
        cfg = valid_cfg()
        cfg["brands"]["eden"]["targets"]["facebook"]["pageId"] = "page2"
        api = blotato({"page": "Stay Eden", "page2": "Stay Eden"})
        with tempfile.TemporaryDirectory() as tmp, State(Path(tmp)) as store:
            store.data["approvedDestinations"] = {"eden": dests()}  # Hank approved Page "page"
            run = Ticks(self, store, cfg, api)
            run.tick(sunday())
            run.tick(sunday() + timedelta(minutes=15))
            reads = [c.kwargs.get("platform") for c in api.get.call_args_list if c.args[0] == "/messages"]
            self.assertIn("instagram", reads)
            self.assertNotIn("facebook", reads)

    def test_publish_never_sends_to_a_destination_missing_from_the_preview(self):
        held = dests(names={"instagram": "@stayeden_fredericksburgtx"})
        batch = plan("eden", date(2026, 11, 30), lambda _: dict(PHOTO), TARGETS, destinations=held)
        self.assertTrue(all("facebook" not in d["platforms"] for d in batch["days"]))
        batch["days"][0]["platforms"].append("facebook")  # even if a row lists it
        state, sent = {"approvals": {}, "writes": {}}, []
        # Hank fixes the Page connection after approving: Blotato now verifies it, the preview did not.
        comment = {"user": {"id": 123}, "body": "/approve " + identity(batch), "edited": False}
        publish(
            batch,
            state,
            lambda: None,
            datetime(2026, 11, 28, tzinfo=UTC),
            False,
            123,
            preview(batch),
            [comment],
            lambda body: sent.append(body) or {"postSubmissionId": "x"},
            current=dests(),
            recheck=lambda _: "ok",
            ahead=timedelta(days=30),
        )
        self.assertEqual({b["post"]["target"]["targetType"] for b in sent}, {"instagram"})
        self.assertFalse([k for k in state["writes"] if k.endswith("/facebook")])


def week_batch(brand, start, targets, names, source):
    return plan(
        brand,
        start,
        lambda _: {"url": "https://example.org/safe.jpg", "source": source},
        targets,
        destinations=dests(targets, names),
    )


class QueuedAfterChange(unittest.TestCase):
    """P0-4: a slot is submitted only near its time, after the switch and photo are checked again."""

    def test_switch_off_on_tuesday_stops_fridays_automatic_post(self):
        start = date(2026, 12, 14)
        batch = week_batch("eden", start, TARGETS, None, SOURCE)
        state = {
            "approvals": {"eden": ["2026-11-30", "2026-12-07"]},
            "approvedDestinations": {"eden": dests()},
            "writes": {},
        }
        sent = []

        def tick(now, auto):
            publish(
                batch,
                state,
                lambda: None,
                now,
                auto,
                123,
                preview(batch),
                [],
                lambda body: sent.append(body) or {"postSubmissionId": "x"},
                clock=lambda: now,
                current=dests(),
                recheck=lambda _: "ok",
            )

        # 449r3 P0-1: rows go out when their slot arrives, so the Friday checks run at 7:30 p.m.
        friday = ["eden/2026-12-18/instagram", "eden/2026-12-18/facebook"]
        tick(datetime(2026, 12, 13, 12, tzinfo=CT), True)  # Sunday: the week is prepared
        tick(datetime(2026, 12, 15, 9, tzinfo=CT), False)  # Tuesday: the switch goes off
        tick(datetime(2026, 12, 18, 19, 30, tzinfo=CT), False)  # Friday's 7:30 p.m. slot
        self.assertEqual(sent, [])
        self.assertFalse([k for k in friday if k in state["writes"]])
        tick(datetime(2026, 12, 18, 19, 30, tzinfo=CT), True)  # with the switch on it goes
        self.assertEqual(len(sent), 2)
        self.assertEqual({state["writes"][k]["status"] for k in friday}, {"accepted"})

    def test_photo_withdrawn_on_tuesday_holds_fridays_rows(self):
        targets = {
            "instagram": {"accountId": "ig"},
            "facebook": {"accountId": "fb", "pageId": "page"},
            "googlebusiness": {"accountId": "gb", "locationId": "accounts/1/locations/2"},
        }
        names = {"instagram": "@acaciaroofing", "facebook": "Acacia Roofing", "googlebusiness": "Acacia Roofing"}
        source = {"kind": "companycam", "id": "7", "version": "10/abc"}
        batch = week_batch("acacia", date(2026, 12, 14), targets, names, source)
        state = {"approvals": {}, "writes": {}}
        comment = {"user": {"id": 123}, "body": "/approve " + identity(batch), "edited": False}
        sent, photo = [], {"verdict": "ok"}

        def tick(now):
            publish(
                batch,
                state,
                lambda: None,
                now,
                False,
                123,
                preview(batch),
                [comment],
                lambda body: sent.append(body) or {"postSubmissionId": "x"},
                clock=lambda: now,
                current=dests(targets, names),
                recheck=lambda day: photo["verdict"],
            )

        tick(datetime(2026, 12, 13, 12, tzinfo=CT))
        photo["verdict"] = "held"  # the PM removes the tag on Tuesday
        tick(datetime(2026, 12, 15, 9, tzinfo=CT))
        tick(datetime(2026, 12, 18, 10, tzinfo=CT))  # Friday's 10:00 a.m. slot (449r3: sent at the slot)
        self.assertEqual(sent, [])
        friday = {k: r["status"] for k, r in state["writes"].items() if "2026-12-18" in k}
        self.assertEqual(set(friday.values()), {"held"})
        self.assertEqual(len(friday), 3)


class DestinationCursor(unittest.TestCase):
    """P1-1: each destination keeps its own last successful read."""

    def test_facebook_message_from_its_outage_is_still_handled(self):
        t0 = datetime(2026, 11, 30, 12, tzinfo=CT)
        both = {"instagram": {"accountId": "a"}, "facebook": {"accountId": "fb", "pageId": "page"}}
        question = dm("fb-1", "Can we bring two dogs and check in at midnight?", t0 + timedelta(minutes=20))
        question |= dict(platform="facebook", conversationId="fbthread", recipientId="page")
        with tempfile.TemporaryDirectory() as tmp, State(Path(tmp)) as store:
            start = (t0 - timedelta(minutes=15)).isoformat()
            store.data["inboxSince"].update({"eden": start, "eden/instagram/a": start, "eden/facebook/fb/page": start})
            api = Mock()
            mail = self.enterContext(patch("social.inbox.send_email"))
            feed = {"facebook": []}
            api.get.side_effect = lambda path, **p: {
                "items": feed.get(p.get("platform"), []) if path == "/messages" else []
            }
            process_inbox("eden", both, store, t0, api, "hank")
            for minutes in (15, 30):  # the Page lookup fails: Facebook is left out of these cycles
                process_inbox(
                    "eden", {"instagram": both["instagram"]}, store, t0 + timedelta(minutes=minutes), api, "hank",
                )
            feed["facebook"] = [question]
            process_inbox("eden", both, store, t0 + timedelta(minutes=45), api, "hank")
            mail.assert_called_once()
            self.assertEqual(len(store.data["inboxSeen"]), 1)


class PartialDigest(unittest.TestCase):
    """P1-2: a Page lookup failure on Monday does not drop that Page from the week's digest."""

    def test_facebook_reach_is_counted_from_the_weeks_confirmed_destinations(self):
        now = datetime(2099, 12, 7, 9, tzinfo=CT)
        previous = date(2099, 11, 30)
        row = dict(
            id="fb-post",
            platform="facebook",
            account={"id": "fb", "subaccount": {"id": "page"}},
            postTime=datetime(2099, 12, 2, 12, tzinfo=CT).isoformat(),
            state={"type": "published", "analytics": {"latest": {"metrics": {"reachCount": "123"}}}},
        )
        api = blotato({"page": "Stay Eden"}, posts=[row], subaccounts_fail=True)
        with tempfile.TemporaryDirectory() as tmp, State(Path(tmp)) as store:
            batch = week_batch("eden", previous, TARGETS, None, SOURCE)
            store.data["batches"]["eden/" + previous.isoformat()] = {"batch": batch, "issue": 1}
            store.data["approvedDestinations"] = {"eden": dests()}
            run = Ticks(self, store, valid_cfg(), api)
            run.tick(now)
            digests = [c.args[1] for c in run.issues.ensure.call_args_list if "digest" in c.args[0]]
            self.assertEqual(len(digests), 1)
            self.assertIn("123", digests[0])
            self.assertIn("(1/1 IG/FB posts measured)", digests[0])


class UpstreamPhoto(unittest.TestCase):
    """P1-3: the Stay Eden photo is checked against current upstream main, not a stale local ref."""

    def setUp(self):
        out = BytesIO()
        Image.new("RGB", (640, 480)).save(out, "WEBP")
        self.webp = out.getvalue()
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def git(self, repo, *args):
        return subprocess.run(
            ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
            check=True,
            capture_output=True,
        )

    def repos(self):
        upstream = self.tmp / "upstream"
        (upstream / "public/images").mkdir(parents=True)
        (upstream / "public/images/cherry-2.webp").write_bytes(self.webp)
        self.git(upstream, "init", "-q", "-b", "main")
        self.git(upstream, "add", ".")
        self.git(upstream, "commit", "-qm", "photos")
        clone = self.tmp / "mini"
        subprocess.run(["git", "clone", "-q", str(upstream), str(clone)], check=True, capture_output=True)
        return upstream, clone

    def test_photo_removed_upstream_is_held(self):
        from social.runtime import source_checker
        from social.sources import blob_sha

        upstream, clone = self.repos()
        source = {"kind": "repo", "path": "public/images/cherry-2.webp", "blob": blob_sha(self.webp)}
        cfg = {"edenRepo": str(clone)}
        self.assertEqual(source_checker("eden", cfg)({"source": source}), "ok")
        self.git(upstream, "rm", "-q", "public/images/cherry-2.webp")
        self.git(upstream, "commit", "-qm", "owner removes the photo")
        self.assertEqual(source_checker("eden", cfg)({"source": source}), "held")

    def test_unrefreshable_ref_does_not_clear_the_photo(self):
        from social.runtime import source_checker
        from social.sources import blob_sha

        upstream, clone = self.repos()
        source = {"kind": "repo", "path": "public/images/cherry-2.webp", "blob": blob_sha(self.webp)}
        self.git(clone, "remote", "set-url", "origin", str(self.tmp / "gone"))
        check = source_checker("eden", {"edenRepo": str(clone)})
        self.assertNotEqual(check({"source": source}), "ok")
        self.assertTrue(check.failed)


class ActivationRunbook(unittest.TestCase):
    """P1-7: the install step states when the inbox actually starts."""

    def test_install_section_names_the_inbox_coverage_gap(self):
        text = (Path(__file__).parents[1] / "README.md").read_text()
        section = text.split("### Enable the schedule", 1)[1].split("To pause the Mini", 1)[0]
        self.assertNotIn("can receive replies from that point", section)
        self.assertIn("first approved preview", section)
        self.assertIn("only records its start time", section)
        self.assertIn("by hand", section)
