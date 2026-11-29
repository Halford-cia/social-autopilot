"""Round-seven regressions. The upgrade fixture was produced by c479bc6 with mocked services."""
import json
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import Mock, patch

from social.cli import demo
from social.inbox import notification, process_inbox
from social.runtime import State
from test_review_449r2 import TARGETS, Ticks, sunday, valid_cfg
from test_review_449r3 import blotato, sent_to, slots
from test_review_449r4 import approve, fb_row


class Inbox(unittest.TestCase):
    def test_late_comments_and_messages_reconcile_once_after_restart(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        start = sunday()
        arrived = start + timedelta(minutes=3)
        api = Mock()
        mail = self.enterContext(patch("social.inbox.send_email"))

        def get(path, platform, **params):
            if path == "/posts":
                account = {"id": TARGETS[platform]["accountId"], "subaccount": {"id": "page"}}
                return {"items": [dict(id="post", account=account)]}
            common = dict(platform=platform, accountId=TARGETS[platform]["accountId"], recipientId="page",
                          direction="incoming", isAuthor=False, postId="post")
            items = []
            since = datetime.fromisoformat(params["since"]) if "since" in params else None
            for label, stamp in (("delayed", arrived), ("old", start - timedelta(minutes=1))):
                if now >= start + timedelta(hours=37) and (since is None or stamp >= since):
                    items.append(dict(common, createdAt=stamp.isoformat(), id=platform + label, text=label))
            return {"items": items}

        api.get.side_effect = get
        # Other polls keep succeeding while neither endpoint exposes the arrival.
        for hours in (0, 1, 24, 36, 37, 48, 49, 73):
            now = start + timedelta(hours=hours)
            with State(root) as store:
                process_inbox("eden", TARGETS, store, now, api, "operator@example.invalid")
        self.assertCountEqual([c.args[1] for c in mail.call_args_list],
                              [f"Stay Eden · {p} · {k}" for p in ("Instagram", "Facebook Page")
                               for k in ("comment", "direct message")])
        for call in mail.call_args_list:
            self.assertIn("delayed", call.args[2])
        api.post.assert_not_called()

    def test_instagram_comment_without_permalink_opens_blotato_posts(self):
        item = dict(id="c", postId="p", createdAt=sunday().isoformat(), text="A guest question")
        post = dict(text="Original caption", state={"postUrl": None})
        _, body = notification("eden", "instagram", TARGETS["instagram"], "comments", item, post)
        self.assertIn("Original caption", body)
        self.assertIn("https://my.blotato.com/inbox", body)
        self.assertIn("Posts", body)
        post["state"]["postUrl"] = "https://www.instagram.com/p/fixture/"
        _, linked = notification("eden", "instagram", TARGETS["instagram"], "comments", item, post)
        self.assertIn(post["state"]["postUrl"], linked)


class Posting(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.cfg = valid_cfg()
        self.pages = {"page": "Stay Eden", "new-page": "Stay Eden"}
        self.posts = []
        self.api = blotato(self.pages, posts=self.posts)
        self.start = sunday()

    def test_upgrade_preserves_page_b_and_rechecks_its_original_issue(self):
        fixture = json.loads((Path(__file__).parent / "fixtures/c479bc6-pending-correction.json").read_text())
        (self.root / "state.json").write_text(json.dumps(fixture["ledger"]))
        targets = self.cfg["brands"]["eden"]["targets"]
        targets["facebook"]["pageId"] = "new-page"
        targets["instagram"]["accountId"] = "new-ig"
        base = self.api.get.side_effect

        def get(path, **params):
            result = base(path, **params)
            if path == "/users/me/accounts":
                result["items"].append(dict(id="new-ig", platform="instagram", username="eden_new"))
            return result

        self.api.get.side_effect = get
        with State(self.root) as store:
            run = Ticks(self, store, self.cfg, self.api)
            for issue in fixture["issues"]:
                n = issue["number"]
                run.numbers[issue["title"]] = n
                run.bodies[n], run.comments[n] = issue["body"], issue["comments"]
            record = store.data["batches"]["eden/2099-11-30"]
            times = slots(record["batch"])
            run.tick(times[3] - timedelta(hours=3))
            run.tick(times[3])
            self.assertEqual([b["post"]["target"]["pageId"] for b in sent_to(self.api, "facebook")], ["new-page"])
            self.assertEqual(sent_to(self.api, "instagram"), [])
            old_number = next(i["number"] for i in fixture["issues"] if "corrected" in i["title"] and i["comments"])
            old_body = run.bodies[old_number]
            old_note = next(line for line in old_body.splitlines() if "automatic replies included" in line)
            new_note = next(line for line in demo(times[0].date()).splitlines() if "comments and DMs" in line)
            run.bodies[old_number] = old_body.replace(old_note, new_note)
            run.tick(times[4])
            self.assertEqual(len(sent_to(self.api, "facebook")), 1)
            broad = record["replacement"]
            approve(run, broad["issue"], broad["batch"])
            for t in times[5:]:
                run.tick(t)
            self.assertEqual(len(sent_to(self.api, "facebook")), 3)
            self.assertEqual(len(sent_to(self.api, "instagram")), 2)

    def test_verified_page_rename_offers_a_feed_only_approval(self):
        with State(self.root) as store:
            run = Ticks(self, store, self.cfg, self.api)
            batch = run.approve(self.start)
            times = slots(batch)
            run.tick(times[0])
            self.pages["page"] = "Stay Eden Cabins"
            run.tick(times[1] - timedelta(hours=5))
            record = store.data["batches"]["eden/" + batch["week"]]
            self.assertIn("replacement", record)
            fix = record["replacement"]
            self.assertEqual(list(fix["batch"]["targets"]), ["facebook"])
            self.assertIn("“Stay Eden Cabins” (Page ID `page`)", run.bodies[fix["issue"]])
            run.tick(times[1])  # pending: only Instagram goes out
            self.assertEqual(len(sent_to(self.api, "facebook")), 1)
            approve(run, fix["issue"], fix["batch"])
            for t in times[2:]:
                run.tick(t)
            self.assertEqual(len(sent_to(self.api, "facebook")), 6)
            self.assertEqual(len(sent_to(self.api, "instagram")), 7)
            self.assertEqual(store.data["approvedDestinations"]["eden"]["facebook"]["name"], "Stay Eden Cabins")

    def test_phone_issue_and_demo_explain_who_replies(self):
        with State(self.root) as store:
            run = Ticks(self, store, self.cfg, self.api)
            batch = run.approve(self.start)
            record = store.data["batches"]["eden/" + batch["week"]]
            for body in (run.bodies[record["issue"]], demo(self.start.date() + timedelta(days=1))):
                self.assertNotIn("automatic replies", body)
                self.assertRegex(body, r"(?i)email[^.]*Hank|Hank[^.]*email")
                self.assertIn("comments and DMs", body)
                self.assertRegex(body, r"Hank [^.]*repl")

    def test_eight_day_pause_recovers_completed_digest_in_its_own_window_once(self):
        base = self.api.get.side_effect

        def get(path, **params):
            if path.startswith("/posts/"):
                return {"status": "published"}
            if path == "/posts" and "platform" not in params:
                since, until = (datetime.fromisoformat(params[k]) for k in ("since", "until"))
                return {"items": [row for row in self.posts
                                  if since <= datetime.fromisoformat(row["postTime"]) <= until]}
            return base(path, **params)

        self.api.get.side_effect = get
        with State(self.root) as store:
            run = Ticks(self, store, self.cfg, self.api)
            batch = run.approve(self.start)
            times = slots(batch)
            for t in times:
                run.tick(t)
            self.posts.extend([fb_row("completed", "page", times[1], 47),
                               fb_row("intervening", "page", times[1] + timedelta(weeks=1), 91)])
            for days in (8, 9, 15):
                run.tick(times[-1] + timedelta(days=days))
            key = "eden/" + batch["week"]
            self.assertIn(key, store.data["digests"])
            body = run.bodies[store.data["digests"][key]]
            self.assertIn("47 (1/14", body)
            self.assertNotIn("intervening", body)
            title = "Social · Stay Eden · digest " + batch["week"]
            self.assertEqual(sum(c.args[0] == title for c in run.issues.ensure.call_args_list), 1)
