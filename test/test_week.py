"""Draft, one preview, one approval, scheduled in Blotato."""

import json
import re
from datetime import datetime, timedelta
from unittest.mock import patch

from base import JPEG, SUNDAY, Mini

from social.api import Blotato, RemoteError
from social.claude import RunLimit
from social.planner import CT
from social.runtime import State
from social.workflow import GBP_DAILY_MAX, post_body

WRITES = ("POST", "PUT", "DELETE", "PATCH")


class BeforeApproval(Mini):
    def assert_nothing_in_blotato(self):
        self.assertEqual([c for c in self.web.calls if c[0] in WRITES], [])

    def test_one_preview_shows_every_post_and_nothing_reaches_blotato(self):
        self.assertTrue(self.tick())
        self.assertEqual(self.shown(), ["Social · week of 2026-11-30 · Stay Eden + Acacia Roofing"])
        body = self.repo.bodies[1]
        for post in [f"{p}{n}" for p in "AE" for n in range(1, 8)]:
            self.assertIn(f"### {post} · ", body)
        self.assertEqual(len(self.repo.files), 14)
        for path in self.repo.files:
            self.assertIn(path, body)
        for day in self.data["drafts"]["acacia/2026-11-30"]["batch"]["days"]:
            self.assertNotIn(f"job {day['photo']['source']['project_id']}", body)
        self.assertEqual(self.subjects(), ["Stay Eden + Acacia Roofing · week of 2026-11-30 is ready to approve"])
        for _ in range(3):
            self.tick(self.now + timedelta(hours=3))
        self.assert_nothing_in_blotato()
        self.assertEqual(len(self.repo.titles), 1)

    def test_only_hanks_own_unedited_exact_line_approves(self):
        self.tick()
        good = "/approve " + self.code()
        wrong = [(good, {"edited": True}), (good, {"edited": None})] + [(line, {}) for line in (
            "/approve 000000000000", "/approve", good.upper(), good[1:], good[:-1], good + "0", good + " please",
            good + ".", good.replace(" ", "  "), good.replace(" ", "\u00a0"), "`" + good + "`", "looks good " + good,
            good + "\n" + good, good + "\nthanks", "A2",
            good + " drop", good + " drop A9", good + " drop A2 A9", good + " drop a2", good + " Drop A2", good + " drop: A2",
            good + " drop A2, A3", good + " drop  A2", good + " drop A2  A3", good + " drop A2 and A3", good + " drop A2-A4",
            good + " drop A2-fb", good + " drop A2\u2013fb", good + " drop A2 -fb", good + " drop A2 fb",
            good + " drop A1-", good + "drop A2", good + " \u2013 drop A2", good + " drop A2 drop A3", good + " skip A2")]
        for body, more in [(good, {"user": 99}), *wrong]:
            with self.subTest(body=body, more=more):
                self.repo.comments.clear()
                self.mail.clear()
                self.comment(body, **more)
                self.tick()
                self.tick()
                self.assertEqual(self.data["previews"][0]["state"], "open")
                # Hank hears about each refused comment once, with the exact line on a line of its own.
                self.assertEqual(len(self.mail), "user" not in more)
                for mail in self.mail:
                    self.assertIn("was not used", mail[1])
                    lines = mail[2].split("\n")
                    self.assertIn(good, lines)
                    self.assertEqual(good + " drop A2" in lines, bool(re.search(r"\bA2\b(?!.*A[34])", body, re.I)))
        self.assert_nothing_in_blotato()

    def test_the_lines_in_the_email_work_as_they_stand(self):
        self.tick()
        self.comment(f"/approve {self.code()} drop A2\u2013fb e5")
        self.tick()
        self.assert_nothing_in_blotato()
        line = next(x for x in self.mail[-1][2].split("\n") if " drop " in x)
        self.assertEqual(line, f"/approve {self.code()} drop E5 A2")
        self.comment(line + "\n")  # a line break at the end is all a phone may add
        self.tick()
        self.assertEqual(len(self.web.sent), 35 - 2 - 3)

    def test_the_latest_comment_decides_until_one_is_used(self):
        self.tick()
        self.comment("/approve " + self.code())
        for later in (" drop A8", None):  # A8 does not exist; and any other words, such as "wait"
            self.comment("wait" if later is None else "/approve " + self.code() + later)
            self.tick()
            self.assertIn("was not used", self.mail[-1][1])
        self.assert_nothing_in_blotato()
        self.comment("/approve " + self.code() + " drop A2")
        self.tick()
        self.assertEqual(len(self.web.sent), 32)

    def test_a_closed_preview_approves_nothing(self):
        self.tick()
        self.comment("/approve " + self.code())
        self.repo.by_hank.add(1)
        self.tick()
        self.tick()
        self.assert_nothing_in_blotato()
        self.assertEqual(len(self.checks()), 1)
        self.assertTrue(self.checks()[0].startswith("Deleted 0 posts. Now open Blotato's calendar and check both brands"))
        self.assertEqual(self.repo.closed, {1})

    def test_an_edited_preview_cannot_be_approved_and_says_so(self):
        self.tick()
        self.repo.edited.add(1)
        self.tick()
        self.assertEqual(len(self.mail), 1)  # the edit alone changes nothing
        self.comment("/approve " + self.code())
        for _ in range(3):
            self.tick()
        self.assert_nothing_in_blotato()
        self.assertEqual((len(self.mail), self.repo.open()), (2, [1]))
        self.assertIn("text was edited on GitHub, so it cannot be approved", self.mail[-1][2])
        self.assertIn("new-preview --week 2026-11-30", self.mail[-1][2])

    def test_an_unapproved_week_expires(self):
        self.tick()
        self.tick(datetime(2026, 12, 7, 0, 5, tzinfo=CT))
        self.assertEqual((self.data["previews"][0]["state"], self.repo.open()), ("over", [2]))
        self.comment("/approve " + self.code())
        self.tick()
        self.assert_nothing_in_blotato()


class Approval(Mini):
    def test_schedules_exactly_the_approved_posts_at_their_slots(self):
        self.assertTrue(self.approved())
        self.assertEqual(len(self.web.sent), 7 * 3 + 7 * 2)
        for brand, feeds in [("acacia", 3), ("eden", 2)]:
            batch = self.data["drafts"][brand + "/2026-11-30"]["batch"]
            wanted = [post_body(batch, d, p, None) for d in batch["days"] for p in d["platforms"]]
            self.assertEqual(len(wanted), 7 * feeds)
            sent = [s for s in self.web.sent if s["post"]["accountId"].startswith(brand)]
            for one, other in zip(sent, wanted, strict=True):
                self.assertEqual(one["scheduledTime"], other["scheduledTime"])
                self.assertEqual(one["post"]["target"], other["post"]["target"])
                self.assertEqual(one["post"]["content"]["text"], other["post"]["content"]["text"])
                self.assertIn(one["post"]["content"]["text"], self.repo.bodies[1])
                self.assertEqual(len(one["post"]["content"]["mediaUrls"]), 1)
                self.assertNotIn("scheduledTime", one["post"])
        # The uploads are the exact pixels shown in the preview, one per post number.
        self.assertCountEqual(self.web.uploaded, self.repo.files.values())
        self.assertEqual(set(self.statuses().values()), {"scheduled"})
        self.assertEqual(self.data["previews"][0]["state"], "done")
        self.assertIn("Acacia Roofing: 21 posts", self.mail[-1][2])
        self.assertIn(f"remove {self.code()} A1", self.mail[-1][2])

    def test_an_approval_is_final_and_every_later_change_is_answered(self):
        self.approved()
        self.mail.clear()
        first = dict(self.repo.comments[1][0])
        for change in (lambda: self.comment("/approve " + self.code() + " drop A1 E2"),
                       lambda: self.repo.comments[1].pop(),
                       lambda: self.repo.comments[1][0].update(body=first["body"] + " drop A2", edited=True),
                       lambda: self.repo.comments[1].clear()):
            change()
            self.tick(self.now + timedelta(hours=1))
            self.tick()
        self.assertEqual((len(self.web.sent), len(self.web.schedules)), (35, 35))
        self.assertEqual(len(self.mail), 4)
        for mail in self.mail:
            self.assertIn("your comment changed nothing", mail[1])
            self.assertIn("both brands, close its issue. The Mini then deletes what it can prove it made", mail[2])
            self.assertIn("https://github.example.invalid/owner/ops/issues/1", mail[2])

    def test_deleting_the_used_line_is_answered_also_after_a_refused_one(self):
        self.tick()
        self.comment("/approve " + self.code() + " drop A9")
        self.tick()
        self.comment("/approve " + self.code())
        self.tick()
        self.repo.comments[1].pop()
        self.tick()
        self.assertIn("your comment changed nothing", self.mail[-1][1])

    def test_a_dropped_post_is_never_scheduled_or_uploaded(self):
        self.approved(" drop A3 E5")
        times = {
            (b, d["id"]): d["time"] for b in ("acacia", "eden")
            for d in self.data["drafts"][b + "/2026-11-30"]["batch"]["days"]
        }

        def feeds(brand, post):
            return [s["post"]["target"]["targetType"] for s in self.web.sent
                    if s["post"]["accountId"].startswith(brand) and s["scheduledTime"] == times[brand, post]]

        self.assertEqual(feeds("acacia", "A3"), [])
        self.assertEqual(feeds("eden", "E5"), [])
        self.assertEqual(feeds("acacia", "A5"), ["instagram", "facebook", "googlebusiness"])
        self.assertEqual(len(self.web.sent), 35 - 5)
        self.assertEqual(len(self.web.uploaded), 12)
        a3 = self.data["drafts"]["acacia/2026-11-30"]["batch"]["days"][2]["photo"]
        path = a3["link"].split("HEAD/")[1]
        self.assertNotIn(self.repo.files[path], self.web.uploaded)
        for hours in (1, 24, 48, 100):
            self.tick(SUNDAY + timedelta(hours=hours))
        self.assertEqual(len(self.web.sent), 30)

    def test_dropping_everything_schedules_nothing(self):
        self.approved(" drop " + " ".join(f"{p}{n}" for p in "AE" for n in range(1, 8)))
        self.assertEqual((self.web.sent, self.web.uploaded), ([], []))
        self.assertEqual(self.data["previews"][0]["state"], "done")

    def test_a_late_approval_skips_slots_that_have_passed(self):
        self.tick()
        self.comment("/approve " + self.code())
        now = datetime(2026, 12, 2, 12, 11, tzinfo=CT)  # Wednesday: Eden's 12:15 slot is 4 minutes away
        self.tick(now)
        self.assertTrue(all(datetime.fromisoformat(s["scheduledTime"]) > now for s in self.web.sent))
        self.assertEqual(self.data["posts"]["eden/2026-12-02/facebook"]["status"], "missed")
        self.assertEqual(self.data["posts"]["eden/2026-12-03/facebook"]["status"], "scheduled")
        self.assertIn("its time had passed", self.mail[-1][2])

    def test_unknown_outcome_is_never_sent_again(self):
        self.web.fail["POST", "/v2/posts"] = 0
        self.assertFalse(self.approved())
        self.assertEqual(len([c for c in self.web.calls if c[::2] == ("POST", "/v2/posts")]), 2)  # one per brand
        self.web.fail.clear()
        self.tick()
        self.assertEqual(len(self.web.sent), 33)
        self.assertEqual(list(self.statuses().values()).count("uncertain"), 2)
        self.assertIn("UNKNOWN: look for it in Blotato", self.mail[-1][2])

    def test_a_rate_limit_waits_and_a_refusal_is_reported(self):
        self.web.fail["POST", "/v2/posts"] = 429
        self.approved()
        self.assertEqual(self.data["posts"], {})
        self.web.fail["POST", "/v2/posts"] = 422
        self.tick()
        self.assertEqual(set(self.statuses().values()), {"refused"})
        self.assertEqual(self.data["previews"][0]["state"], "done")
        self.assertIn("Blotato refused it (HTTP 422)", self.mail[-1][2])

    def test_a_time_blotato_did_not_confirm_is_not_called_scheduled(self):
        real = Blotato.post

        def post(api, path, body):
            answer = real(api, path, body)
            if path == "/posts":  # and the calendar shows another time as well
                self.web.schedules[f"schedule-{len(self.web.sent)}"]["scheduledAt"] = "2026-12-20T18:00:00Z"
            return answer if path != "/posts" else {"postSubmissionId": answer["postSubmissionId"]}

        with patch.object(Blotato, "post", post):
            self.approved()
        self.assertEqual(set(self.statuses().values()), {"uncertain"})

    def test_a_different_account_after_the_preview_gets_nothing(self):
        self.tick()
        self.comment("/approve " + self.code())
        self.web.names["eden"]["facebook"] = "Another Page"  # not the name in config.json: waits
        del self.web.names["acacia"]["googlebusiness"]  # not reported now: waits, then posts when it is back
        self.tick()
        self.assertEqual(self.web.to("facebook", "eden"), [])
        self.assertEqual(self.web.to("googlebusiness"), [])
        self.assertEqual(self.data["previews"][0]["state"], "approved")
        self.web.names["acacia"]["googlebusiness"] = "acacia googlebusiness"
        self.tick()
        self.assertEqual(len(self.web.to("googlebusiness")), 7)
        self.confirm()  # Hank enters the new Page's name, but this preview showed the old one
        self.tick()
        self.assertEqual(self.web.to("facebook", "eden"), [])
        self.assertEqual(set(self.statuses("eden/2026-12-01").values()), {"scheduled", "held"})
        self.assertEqual(self.data["previews"][0]["state"], "done")

    def test_the_facts_check_guards_the_hand_over(self):
        self.tick()
        self.comment("/approve " + self.code())
        self.facts.side_effect = ValueError("facts changed")
        self.assertFalse(self.tick())
        self.assertEqual(self.web.sent, [])
        self.tick(datetime(2026, 12, 6, 23, tzinfo=CT))
        self.assertEqual(self.web.sent, [])
        self.assertEqual(self.data["previews"][0]["state"], "done")
        self.assertEqual(set(self.statuses().values()), {"missed"})


class GoogleBusiness(Mini):
    def full_day(self, count, **changes):
        location = self.cfg["brands"]["acacia"]["targets"]["googlebusiness"]["locationId"]
        self.web.listed = [
            dict(id=str(n), postTime="2026-12-02T04:30:00Z",  # Tuesday evening in Austin
                 account={"id": "x", "name": "x", "subaccount": {"id": location, "name": "x"}},
                 state={"type": "scheduled"}) | changes
            for n in range(count)
        ]

    def test_one_image_and_no_video(self):
        self.approved()
        posts = self.web.to("googlebusiness")
        self.assertEqual(len(posts), 7)
        self.assertTrue(all(len(p["post"]["content"]["mediaUrls"]) == 1 for p in posts))
        self.assertTrue(all(data.startswith(JPEG) for data in self.web.uploaded))
        before = len(self.web.calls)
        for data in (b"\x00\x00\x00\x18ftypmp42", b"GIF89a", b""):
            with self.assertRaises(ValueError):
                Blotato("fixture").upload(data)
        self.assertEqual(len(self.web.calls), before)

    def test_stays_under_25_per_location_per_day(self):
        self.full_day(GBP_DAILY_MAX)
        self.approved()
        self.assertEqual(GBP_DAILY_MAX, 24)
        self.assertEqual(self.data["posts"]["acacia/2026-12-01/googlebusiness"]["status"], "held")
        self.assertEqual(self.data["posts"]["acacia/2026-12-01/facebook"]["status"], "scheduled")
        self.assertEqual(len(self.web.to("googlebusiness")), 6)
        self.assertIn("already has 24 posts", self.mail[-1][2])

    def test_room_for_the_24th(self):
        self.full_day(GBP_DAILY_MAX - 1)
        self.approved()
        self.assertEqual(len(self.web.to("googlebusiness")), 7)

    def test_failed_posts_and_other_locations_do_not_count(self):
        self.full_day(30, state={"type": "failed"})
        self.web.listed += [dict(id="n", postTime="2026-12-02T04:30:00Z", account=None, state={"type": "published"})]
        self.approved()
        self.assertEqual(len(self.web.to("googlebusiness")), 7)

    def test_another_platform_with_the_same_number_does_not_count(self):
        self.full_day(30, platform="facebook")
        self.approved()
        self.assertEqual(len(self.web.to("googlebusiness")), 7)

    def test_an_unread_count_posts_nothing_there(self):
        self.tick()
        self.comment("/approve " + self.code())
        self.web.fail["GET", "/v2/posts"] = 503
        self.assertFalse(self.tick())
        self.assertEqual(self.web.to("googlebusiness"), [])
        self.web.fail.clear()
        self.tick()
        self.assertEqual(len(self.web.to("googlebusiness")), 7)


class Drafting(Mini):
    def test_no_photo_means_text_only_and_no_instagram(self):
        self.web.labels = {}
        self.approved()
        self.assertEqual(self.web.to("instagram", "acacia"), [])
        posts = self.web.to("facebook", "acacia") + self.web.to("googlebusiness")
        self.assertEqual(len(posts), 14)
        self.assertTrue(all(p["post"]["content"]["mediaUrls"] == [] for p in posts))
        self.assertIn("No cleared photo", self.repo.bodies[1])

    def test_one_brand_failing_waits_until_six_then_the_other_goes_alone(self):
        self.facts.side_effect = lambda brand, *_, **__: (_ for _ in ()).throw(ValueError()) if brand == "acacia" else None
        self.tick()
        self.assertEqual(self.repo.titles, {})
        self.tick(SUNDAY.replace(hour=18))
        self.assertEqual(self.shown(), ["Social · week of 2026-11-30 · Stay Eden"])
        self.assertIn("Acacia Roofing · draft needs attention", self.subjects())
        self.facts.side_effect = None  # Acacia is fixed on Monday and gets its own preview
        self.tick(SUNDAY + timedelta(days=1))
        # One issue per week: Stay Eden was not approved yet, so the new issue has both, under a new code.
        self.assertEqual(self.shown()[1], "Social · week of 2026-11-30 · Stay Eden + Acacia Roofing")
        self.assertEqual(self.repo.open(), [2])
        self.assertIn("It replaces the earlier issue", self.mail[-1][2])
        self.comment("/approve " + self.code(1), issue=2)
        self.tick()
        self.assertEqual(len(self.web.sent), 32)  # A1's time has passed

    def late_acacia(self):
        """Stay Eden is approved alone on Sunday evening. Acacia follows on Monday, in an issue of its own."""
        self.facts.side_effect = lambda brand, *_, **__: (_ for _ in ()).throw(ValueError()) if brand == "acacia" else None
        self.tick(SUNDAY.replace(hour=18))
        self.comment("/approve " + self.code())
        self.tick()
        self.assertEqual(len(self.web.schedules), 14)
        self.facts.side_effect = None

    def test_the_late_brands_issue_stops_both(self):
        self.late_acacia()
        self.tick(datetime(2026, 11, 30, 7, tzinfo=CT))
        self.assertEqual((self.shown()[1], self.repo.open()), ("Social · week of 2026-11-30 · Acacia Roofing", [2]))
        self.repo.by_hank.add(2)
        self.mail.clear()
        self.tick()
        self.assertEqual(self.web.schedules, {})
        self.assertEqual([m[:18] for m in self.checks()], ["Deleted 14 posts. "])

    def test_after_a_closing_the_late_brand_is_not_offered_either(self):
        self.late_acacia()
        self.repo.by_hank.add(1)
        for hours in (24, 25):
            self.tick(SUNDAY.replace(hour=7) + timedelta(hours=hours))
        self.assertEqual((self.web.schedules, len(self.repo.titles)), ({}, 1))

    def test_first_start_midweek_prepares_the_next_full_week_only(self):
        for day in (3, 4, 7, 8, 9):  # Thursday, Friday, Monday, Tuesday, Wednesday
            self.tick(datetime(2026, 12, day, 9, tzinfo=CT))
        self.assertEqual([p["week"] for p in self.data["previews"]], ["2026-12-07"])
        self.tick(datetime(2026, 12, 13, 9, tzinfo=CT))
        self.assertEqual([p["week"] for p in self.data["previews"]], ["2026-12-07", "2026-12-14"])

    def test_an_interrupted_draft_reuses_its_captions(self):
        with patch("base.DemoWriter.generate", autospec=True, side_effect=RunLimit("budget")):
            self.assertFalse(self.tick())
        self.assertEqual(self.data["previews"], [])
        with patch.object(self.repo, "photo", side_effect=RuntimeError("GitHub is down")):
            self.assertFalse(self.tick())
        with patch("base.DemoWriter.generate", side_effect=AssertionError("captions bought twice")):
            self.assertTrue(self.tick())
        self.assertEqual(len(self.repo.titles), 1)

    def test_a_spent_claude_budget_does_not_stop_an_approved_week(self):
        self.tick()
        self.comment("/approve " + self.code())
        with patch("base.DemoWriter.generate", side_effect=RunLimit("budget")):
            self.tick(SUNDAY + timedelta(hours=1))
        self.assertEqual(len(self.web.sent), 35)

    def test_a_crash_after_opening_the_issue_keeps_the_same_preview(self):
        real = self.repo.ensure

        def lost(title, body):
            real(title, body)
            raise RuntimeError("no answer")

        with patch.object(self.repo, "ensure", lost):
            self.assertFalse(self.tick())
        self.tick()
        self.assertEqual((len(self.repo.titles), self.data["previews"][0]["issue"]), (1, 1))
        self.assertEqual(self.data["previews"][0]["body"], self.repo.bodies[1])

    def test_a_blotato_outage_delays_the_draft_and_drops_no_feed(self):
        self.web.fail["GET", "/v2/users/me/accounts/acacia-facebook"] = 503
        self.tick()
        self.assertEqual(self.repo.titles, {})
        self.web.fail.clear()
        self.tick()
        self.assertNotIn("not verified", self.repo.bodies[1])

    def test_local_photos_go_once_the_week_is_in_blotato(self):
        self.tick()
        self.assertEqual(len(list((self.root / "photos").iterdir())), 14)
        self.comment("/approve " + self.code())
        self.tick()
        self.assertEqual(list((self.root / "photos").iterdir()), [])

    def test_a_changed_local_photo_is_not_uploaded(self):
        self.tick()
        self.comment("/approve " + self.code())
        for file in (self.root / "photos").iterdir():
            file.write_bytes(JPEG + b"something else")
        self.assertFalse(self.tick())
        self.assertEqual((self.web.uploaded, self.web.sent), ([], []))


class Email(Mini):
    def test_mail_outage_keeps_the_message(self):
        with patch("social.mail.send_email", side_effect=OSError), self.assertRaises(OSError):
            self.tick()
        with State(self.root) as store:
            self.assertEqual(len(store.data["outbox"]), 1)
        self.tick()
        self.tick()
        self.assertEqual(len(self.mail), 1)

    def test_a_failing_step_emails_once_a_day_without_its_message(self):
        self.facts.side_effect = RemoteError(500)
        for hours in (0, 1, 2):
            self.tick(SUNDAY + timedelta(hours=hours))
        about = [m for m in self.mail if "draft needs attention" in m[1]]
        self.assertEqual(len(about), 2)
        self.assertIn("HTTP 500", about[0][2])

    def test_ledger_holds_no_photo_or_address(self):
        self.approved()
        # Only Hank's own mailbox, so that a broken config.json can still be reported.
        settings = self.data.pop("settings")
        self.assertEqual((settings["label"], settings["mailbox"]), ("Photo OK", "operator@example.invalid"))
        self.assertNotIn("operator@example.invalid", json.dumps(self.data))
