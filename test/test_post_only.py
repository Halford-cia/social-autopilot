"""Post-only v1 regressions. Every provider and the operator's mailbox are mocked."""
import subprocess
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from social.cli import load_example
from social.editorial import CARDS, PATTERNS, material, validate_caption
from social.planner import caption
from social.runtime import State, tick_brand
from social.sources import check
from test_review_449r import valid_writer
from test_review_449r2 import Ticks, sunday, valid_cfg
from test_review_449r3 import blotato, sent_to, slots
from test_review_449r4 import approve, fb_row


class PostOnly(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = self.enterContext(State(self.root))
        self.cfg = valid_cfg()
        self.cfg["notificationEmail"] = "operator@example.invalid"
        self.posts = []
        self.pages = {"page": "Stay Eden", "page2": "Stay Eden"}
        self.api = blotato(self.pages, posts=self.posts)
        self.runner = Ticks(self, self.store, self.cfg, self.api)
        self.su = sunday()

    def test_new_inbound_events_notify_privately_on_both_brands(self):
        mail = self.enterContext(patch("social.inbox.send_email", create=True))
        dest = {"accountId": "ig", "name": "@fixture"}
        self.enterContext(patch("social.runtime.check_destinations", return_value=({"instagram": dest}, [])))
        for stage in ("weekly", "monday_digest", "check"):
            self.enterContext(patch("social.runtime." + stage))
        when = self.su + timedelta(hours=1)
        common = dict(platform="instagram", createdAt=when.isoformat())
        comment = dict(common, id="c", accountId="ig", postId="p", authorId="a", isAuthor=False,
                       status="posted", text="Are you available?", parentCommentId=None)
        message = dict(common, id="m", direction="incoming", conversationId="thread", senderId="guest",
                       recipientId="account", status="delivered", text="Can we change the date?")
        feeds = {
            "/comments": [comment, dict(comment, id="nested", parentCommentId="earlier", text="What about Sunday?"),
                          dict(comment, id="self", isAuthor=True, text="Operator's own comment")],
            "/messages": [message, dict(message, id="mine", direction="outgoing")],
            "/posts": [dict(id="p", platform="instagram", account={"id": "ig"}, text="The original caption.",
                            state={"type": "published", "postUrl": "https://www.instagram.com/p/fixture/"})],
        }
        def get(path, **params):
            rows = feeds.get(path, [])
            if "parentCommentId" in params:
                rows = [r for r in rows if r.get("parentCommentId") == params["parentCommentId"]]
            return {"items": rows}

        self.api.get.side_effect = get
        writer = valid_writer()
        for brand in ("eden", "acacia"):
            self.cfg["brands"][brand]["targets"]["instagram"] = {"accountId": "ig"}
            self.store.data.setdefault("approvedDestinations", {})[brand] = {"instagram": dest}
            for stamp in (self.su, when, when + timedelta(minutes=1)):
                tick_brand(brand, self.cfg, self.store, stamp, self.api, self.runner.issues, writer)
        self.api.post.assert_not_called()
        writer.generate.assert_not_called()
        self.assertEqual(mail.call_count, 6)
        for call in mail.call_args_list:
            recipient, subject, body = call.args
            self.assertEqual(recipient, self.cfg["notificationEmail"])
            self.assertRegex(subject, "Stay Eden|Acacia Roofing")
            if message["text"] in body:
                self.assertIn("thread", body)
                self.assertIn("https://", body)
            else:
                self.assertIn("The original caption.", body)
                self.assertIn("https://www.instagram.com/p/fixture/", body)
                self.assertRegex(body, "Are you available|What about Sunday")
            self.assertNotIn("Operator's own comment", body)
        for private in (comment["text"], message["text"], "What about Sunday?"):
            self.assertNotIn(private, self.store.file.read_text())
            self.assertNotIn(private, str(self.runner.issues.mock_calls))
        self.assertNotIn("threads", self.store.data)

    def correct_page(self):
        batch = self.runner.approve(self.su)
        times = slots(batch)
        self.runner.tick(times[0])
        self.cfg["brands"]["eden"]["targets"]["facebook"]["pageId"] = "page2"
        self.runner.tick(times[1] - timedelta(hours=5))
        record = self.store.data["batches"]["eden/" + batch["week"]]
        fix = record["replacement"]
        approve(self.runner, fix["issue"], fix["batch"])
        self.runner.tick(times[1] - timedelta(hours=4))
        return record, times

    def test_second_feed_correction_preserves_approved_page(self):
        record, times = self.correct_page()
        for t in times[1:3]:
            self.runner.tick(t)
        original_get = self.api.get.side_effect

        def get(path, **params):
            result = original_get(path, **params)
            if path == "/users/me/accounts":
                result["items"].append(dict(id="ig2", platform="instagram", username="eden_new"))
            return result

        self.api.get.side_effect = get
        self.cfg["brands"]["eden"]["targets"]["instagram"]["accountId"] = "ig2"
        self.runner.tick(times[3] - timedelta(hours=4))
        self.runner.tick(times[3])
        fix = record["replacement"]
        self.assertEqual(set(fix["batch"]["targets"]), {"instagram"})
        approve(self.runner, fix["issue"], fix["batch"])
        for t in times[4:]:
            self.runner.tick(t)
        pages = [b["post"]["target"]["pageId"] for b in sent_to(self.api, "facebook")]
        self.assertEqual(pages, ["page"] + ["page2"] * 6)
        self.assertEqual(len(sent_to(self.api, "instagram")), 6)

    def test_digest_uses_confirmation_before_first_slot(self):
        record, t = self.correct_page()
        for stamp in t[1:]:
            self.runner.tick(stamp)
        between = t[1] - timedelta(hours=2)
        self.posts.extend([fb_row("a", "page", t[0], 123), fb_row("b", "page2", between, 47),
                           fb_row("former", "page", between, 900), fb_row("b2", "page2", t[2], 11)])
        self.runner.tick(t[-1] + timedelta(days=1))
        body = self.digest_body(record["batch"])
        self.assertIn("181 (3/3", body)
        self.assertNotIn("former", body)

    def digest_body(self, batch):
        return self.runner.bodies[self.store.data["digests"]["eden/" + batch["week"]]]

    def test_disconnected_publications_count_as_missing_coverage(self):
        base = self.api.get.side_effect
        self.api.get.side_effect = lambda path, **p: {"status": "published"} if path.startswith("/posts/") else base(path, **p)
        batch = self.runner.approve(self.su)
        times = slots(batch)
        for i, stamp in enumerate(times):
            self.runner.tick(stamp)
            fb = fb_row(f"fb{i}", "page", stamp, 10)
            ig = dict(fb_row(f"ig{i}", "page", stamp, 20), platform="instagram", account={"id": "ig"})
            self.posts += [dict(fb, account=None), ig]
        self.pages.clear()
        self.runner.tick(times[-1] + timedelta(days=1))
        body = self.digest_body(batch)
        self.assertIn("140 (7/14", body)
        self.assertIn("Facebook Page", body.split("Partial")[1])
        self.assertNotIn("Blotato post fb", body)

    def test_late_sunday_resume_drafts_only_the_week_with_future_slots(self):
        self.runner.approve(self.su - timedelta(weeks=2))
        self.runner.tick(self.su.replace(hour=22))
        monday = self.su.date() - timedelta(days=6)
        self.assertNotIn("eden/" + monday.isoformat(), self.store.data["batches"])
        self.assertIn("eden/" + (monday + timedelta(days=7)).isoformat(), self.store.data["batches"])

    def test_established_midweek_resume_prepares_remaining_slots(self):
        for n in (2, 1):
            self.runner.approve(self.su - timedelta(weeks=n))
        self.cfg["brands"]["eden"]["autoPublish"] = True
        self.runner.tick((self.su + timedelta(days=2)).replace(hour=7))
        week = (self.su.date() + timedelta(days=1)).isoformat()
        self.assertIn("eden/" + week, self.store.data["batches"])
        for stamp in slots(self.store.data["batches"]["eden/" + week]["batch"])[1:]:
            self.runner.tick(stamp)
        for platform in ("instagram", "facebook"):
            self.assertEqual(len(sent_to(self.api, platform)), 6)
            self.assertEqual(self.store.data["writes"][f"eden/{week}/{platform}"]["status"], "expired")


class ConfiguredAcaciaSources(unittest.TestCase):
    def test_configured_checkout_accepts_all_acacia_copy_and_rejects_prohibited_claims(self):
        cfg = load_example()
        if not Path(cfg["acaciaRepo"]).expanduser().is_dir():
            self.skipTest("Acacia facts checkout is not installed")
        rendered = set()
        for card, (_, original) in enumerate(CARDS["acacia"]):
            entry = material("acacia", card)
            fact = entry["fact"]
            variants = {original, fact}
            for pattern in PATTERNS["acacia"]:
                hook = pattern.format(a=entry["topics"][0])
                variants.update([hook + " " + fact, fact + " " + hook])
            for text in variants:
                validate_caption("acacia", card, text)
                for platform in cfg["brands"]["acacia"]["targets"]:
                    rendered.add(caption("acacia", {"text": text}, platform))
        check("acacia", cfg, rendered)
        for prohibited in ("Every inspection starts on the roof.", "What the adjuster pays upfront is all you get."):
            with self.subTest(claim=prohibited), self.assertRaises(subprocess.CalledProcessError):
                check("acacia", cfg, [prohibited])
