"""C377: the Mini says what it deleted and lists what Blotato shows. It never says that a calendar is clear."""

import json
from datetime import datetime, timedelta
from unittest.mock import patch

from base import SUNDAY
from test_known import MONDAY, Known, at

SHORT = "Open Blotato's calendar and check both brands."
NEVER = ("confirm", "nothing was", "empty", "no post", "cancelled", "nothing else")


class Look(Known):
    def advance(self, now):
        """Blotato publishes what is due, then the Mini runs."""
        for i, s in list(self.web.schedules.items()):
            if datetime.fromisoformat(s["scheduledAt"]) <= now:
                self.web.publish(i)
        return self.tick(now)

    def hank_deletes(self, *ids):
        for i in ids or list(self.web.schedules):
            self.web.status[self.web.schedules.pop(i)["sid"]] = "in-progress"

    def by_hand(self, name, when, photo=None):
        target = self.cfg["brands"]["acacia"]["targets"]["facebook"]
        self.web.schedules[name] = dict(sid=name, scheduledAt=when, draft=dict(
            accountId=target["accountId"], target=dict(targetType="facebook", pageId=target["pageId"]),
            content=dict(text=f"By hand: {name}", mediaUrls=[photo] if photo else [])))

    def assert_no_promise(self, text):
        for words in NEVER:
            self.assertNotIn(words, text.lower())


class Withdrawal(Look):
    OTHER = "https://storage.example.invalid/second-upload.jpg"

    def setUp(self):
        super().setUp()
        self.approved()
        self.by_hand("office", "2026-12-02T18:00:00Z")
        self.by_hand("same photo", "2026-12-03T16:00:00Z", self.OTHER)
        self.tick(SUNDAY + timedelta(hours=2))
        self.web.labels["702"] = []
        self.mail.clear()

    def test_a_second_upload_of_the_photo_is_always_listed(self):
        """C377 P0: the list named a text post and missed the photo, which went out on Thursday without a reminder."""
        self.now = MONDAY - timedelta(hours=1)
        for command in (["remove", "702"], ["sweep"], ["sweep"]):
            code, text = self.cli(*command)
            self.assertEqual((code, text.count(" · photo · ")), (0, 33))
            self.assertIn("  Thu Dec 03, 10:00 AM CT · Acacia Roofing · Facebook Page · photo · By hand: same photo", text)
            self.assertNotIn("By hand: office", text)
            self.assert_no_promise(text)
        for day in (1, 2, 3):  # and every day by email, until it is gone
            self.mail.clear()
            for hour in (1, 7, 9):
                self.advance(at(day, hour))
            self.assertEqual(len(self.checks()), 1)
            self.assertIn("By hand: same photo", self.checks()[0])

    def test_it_repeats_daily_until_the_label_is_back(self):
        self.assertEqual(self.deleted(self.told(MONDAY)), [3])
        self.assertEqual(self.told(MONDAY + timedelta(hours=9)), [])
        self.assertEqual(self.deleted(self.told(at(1, 1))), [0])
        self.web.fail["GET", "/v2/projects/702"] = 503  # no answer never ends it
        self.assertEqual(len(self.told(at(2, 1))), 1)
        self.web.fail.clear()
        self.web.labels["702"] = ["Photo OK"]
        self.assertEqual(self.told(at(3, 1)), [])
        self.assertEqual(self.data["withdrawn"], {})

    def test_it_stops_while_no_post_with_a_photo_waits_and_goes_on_after(self):
        self.told(MONDAY)
        self.hank_deletes(*(i for i in list(self.web.schedules) if i != "office"))
        self.assertEqual(self.told(at(1, 1)), [])
        self.by_hand("later", "2026-12-04T16:00:00Z", self.OTHER)
        self.assertIn("By hand: later", self.told(at(1, 2))[0])

    def test_a_closing_and_a_withdrawal_in_one_check_make_one_message(self):
        told = self.close(MONDAY)
        self.assertEqual((self.deleted(told), len(self.mail)), ([35], 1))
        self.assertIn("CompanyCam photo 102 from job 702", told[0])
        self.assertEqual(told[0].count(" CT · "), 2)  # after a closing, also the one without a photo


class AtTheMoment(Look):
    """C377 P1: an old all-clear was delivered after the Mini saw a new post."""

    def test_mail_that_was_down_gets_a_message_made_when_it_is_sent(self):
        for sweep_first in (False, True):
            with self.subTest(sweep_first=sweep_first):
                self.setUp()
                self.tick()
                self.mail.clear()
                self.repo.by_hank.add(1)
                with patch("social.mail.send_email", side_effect=OSError), self.assertRaises(OSError):
                    self.tick(SUNDAY + timedelta(hours=2))
                self.by_hand("new", "2026-12-03T22:00:00Z")
                self.now = SUNDAY + timedelta(hours=6)
                if sweep_first:
                    text = self.cli("sweep")[1]
                    self.assertEqual(self.mail, [])
                else:
                    self.tick()
                    self.assertEqual(len(self.mail), 1)
                    text = self.checks()[0]
                self.assertIn("  Thu Dec 03, 04:00 PM CT · Acacia Roofing · Facebook Page · no photo · By hand: new", text)
                self.assert_no_promise(text)
                self.mail.clear()
                self.tick()
                self.assertEqual(self.mail, [])

    def test_only_what_was_deleted_is_kept_for_later(self):
        self.approved()
        self.web.schedules["copy"] = dict(self.web.schedules[self.one("acacia/2026-12-01/facebook")], sid="copy")
        self.repo.by_hank.add(1)
        with patch("social.mail.send_email", side_effect=OSError), self.assertRaises(OSError):
            self.tick(MONDAY)
        saved = json.loads((self.root / "state.json").read_text())
        self.assertEqual((saved["outbox"], len(saved["check"]["deleted"])), ([], 35))
        self.assertNotIn("copy", json.dumps(saved["check"]))
        self.assertEqual(self.told()[0].count(" CT · "), 1)

    def test_a_calendar_that_cannot_be_read_gives_the_short_text_and_the_list_later(self):
        self.approved()
        self.mail.clear()
        self.repo.by_hank.add(1)
        self.web.fail["GET", "/v2/schedules"] = 503
        for minutes in (0, 15, 30):
            self.tick(MONDAY + timedelta(minutes=minutes))
        self.assertEqual(self.checks(), [SHORT])
        self.web.fail.clear()
        self.assertEqual(self.deleted(self.told()), [35])

    def test_every_other_post_is_listed_known_or_not(self):
        """On Sunday the next week is approved too. Closing this one lists it, a copy, and a post on another account."""
        self.approved()
        self.advance(at(6, 8))
        self.comment("/approve " + self.code(1), issue=2)
        self.advance(at(6, 9))
        copy = json.loads(json.dumps(self.web.schedules[self.one("acacia/2026-12-08/facebook")]))
        copy["draft"].update(accountId="threads-1", target={"targetType": "threads"})
        self.web.schedules["copy"] = dict(copy, sid="copy")
        told = self.close(at(6, 9, 15))
        self.assertEqual((len(self.web.schedules), told[0].count(" CT · ")), (36, 36))
        self.assertIn(" · account threads-1 · threads · photo · ", told[0])


class Restored(Look):
    def restore(self, backup):
        (self.root / "state.json").write_text(backup)
        self.mail.clear()

    def before_approval(self):
        """A backup from after the preview and before the approval, put back while all 35 posts wait."""
        self.tick()
        backup = json.dumps(self.data)
        self.comment("/approve " + self.code())
        self.tick(SUNDAY + timedelta(hours=2))
        self.assertEqual(len(self.web.schedules), 35)
        self.restore(backup)

    def test_nothing_is_scheduled_or_offered_until_hank_starts_clean(self):
        self.before_approval()
        self.hank_deletes()
        for day in range(1, 9):  # also past the next Sunday
            self.assertTrue(self.tick(at(day, 9)))
        self.assertEqual((len(self.web.sent), len(self.repo.titles)), (35, 1))
        notices = [m[2] for m in self.mail if "records are from a backup" in m[1]]
        self.assertEqual((len(notices), len(self.mail)), (8, 8))  # once a day
        self.assertIn("start-clean", notices[0])
        self.assert_no_promise(notices[0])
        self.assertEqual(self.cli("new-preview")[0], 1)

    def test_a_clean_week_starts_on_the_next_sunday_and_never_offers_an_older_slot(self):
        self.before_approval()
        self.now = MONDAY
        code, text = self.cli("start-clean", answers=("no",))
        self.assertEqual((code, self.data["restored"], text.count(" CT · ")), (1, True, 35))
        code, text = self.cli("new-preview")
        self.assertEqual((code, len(self.data["drafts"]), "start-clean" in text), (1, 2, True))
        code, text = self.cli("start-clean")
        self.assertEqual((code, self.data["restored"]), (0, False))
        self.assertIn("Sunday, December 06", text)
        self.hank_deletes()
        self.comment("/approve " + self.code())
        for day in range(1, 6):
            self.tick(at(day, 9))
        self.assertEqual(self.cli("new-preview")[0], 1)
        self.assertEqual((len(self.web.sent), len(self.repo.titles)), (35, 1))
        self.tick(at(6, 9))
        self.assertEqual([p["week"] for p in self.data["previews"]], ["2026-11-30", "2026-12-07"])
        self.comment("/approve " + self.code(1), issue=2)
        self.tick(at(6, 10))
        self.assertEqual((len(self.web.sent), len(self.web.schedules)), (70, 35))
        self.assertTrue(all(s["scheduledAt"] > "2026-12-07" for s in self.web.schedules.values()))

    def test_on_a_sunday_the_week_that_starts_tomorrow_is_not_offered(self):
        """C377 P1: a backup from before the preview made the Mini post Thursday's words twice."""
        self.approved()
        backup = json.dumps(self.data | {"previews": [], "drafts": {}, "posts": {}, "save": "older"})
        self.restore(backup)
        self.assertEqual(self.cli("start-clean")[0], 0)
        self.assertEqual(self.data["start"], "2026-12-06")
        self.advance(SUNDAY + timedelta(hours=3))
        self.advance(MONDAY)
        self.assertEqual((self.data["previews"], len(self.repo.titles)), ([], 1))

    def test_an_approved_week_in_the_backup_is_not_finished(self):
        self.tick()
        self.comment("/approve " + self.code())
        self.web.fail["GET", "/v2/projects/703"] = 503
        self.tick()
        backup = json.dumps(self.data)
        self.web.fail.clear()
        self.tick()
        self.restore(backup)
        self.now = MONDAY
        self.assertEqual(self.cli("start-clean")[0], 0)
        self.tick()
        self.assertEqual((len(self.web.sent), self.data["previews"][0]["state"]), (35, "outdated"))
        told = self.close()  # closing still takes down what the ledger knows, and lists the rest
        self.assertEqual((self.deleted(told), told[0].count("Wed Dec 02, 10:00 AM CT")), ([32], 3))

    def test_a_queued_email_of_the_backup_is_not_sent(self):
        self.tick()
        self.data["outbox"] = [dict(subject="old", body="old")]
        self.data["check"]["weeks"] = ["2026-11-30"]
        backup = json.dumps(self.data | {"save": "older"})
        self.restore(backup)
        self.tick()
        self.assertEqual([("backup" in s) for s in self.subjects()], [True])

    def test_a_lost_ledger_is_treated_the_same_way_and_a_first_start_is_not(self):
        self.approved()
        (self.root / "state.json").unlink()
        self.tick()
        self.assertEqual((self.data["restored"], self.data["previews"]), (True, []))
        self.fresh()
        self.tick()
        self.assertEqual((self.data["restored"], len(self.data["previews"])), (False, 1))

    def test_blotato_need_not_answer_to_start_clean(self):
        self.before_approval()
        self.web.fail["GET", "/v2/schedules"] = 503
        code, text = self.cli("start-clean")
        self.assertEqual((code, self.data["restored"]), (0, False))
        self.assertIn("Open Blotato's calendar and check both brands", text)


class RightIssue(Look):
    def replaced(self):
        self.approved(" drop A2")
        self.assertEqual(self.cli("new-preview")[0], 0)
        self.tick(SUNDAY + timedelta(hours=2))
        self.assertEqual(self.repo.open(), [2])

    def test_a_reopened_old_issue_is_closed_again_and_closing_it_stops_the_week(self):
        self.replaced()
        self.repo.reopen(1)
        self.tick()
        self.assertEqual((self.repo.open(), len(self.web.schedules)), ([2], 32))
        self.assertEqual(self.deleted(self.close(MONDAY, 1)), [32])
        self.assertEqual((self.web.schedules, self.repo.open()), ({}, []))

    def test_an_old_issue_that_is_gone_does_not_stop_the_new_one(self):
        self.replaced()
        real = self.repo.read

        def read(number):
            if number == 1:
                raise RuntimeError("GitHub operation failed")
            return real(number)

        self.comment("/approve " + self.code(1), issue=2)
        with patch.object(self.repo, "read", read):
            self.assertTrue(self.tick(MONDAY))
            self.assertEqual(len(self.web.schedules), 35)
            self.close(issue=2)
        self.assertEqual(self.web.schedules, {})

    def test_the_end_of_week_closing_is_tried_again(self):
        self.approved()
        self.advance(at(6, 22))
        with patch.object(self.repo, "close", side_effect=RuntimeError("GitHub operation failed")):
            self.assertFalse(self.advance(at(7, 1)))
        self.assertEqual(self.repo.open(), [1, 2])
        self.assertTrue(self.advance(at(7, 2)))
        self.assertEqual((self.repo.open(), self.data["previews"][0]["state"]), ([2], "over"))

    def test_a_deleted_issue_is_given_up_after_the_week(self):
        self.approved()
        self.advance(at(6, 22))
        gone = RuntimeError("GitHub operation failed")
        real = self.repo.read, self.repo.close

        def read(number):
            if number == 1:
                raise gone
            return real[0](number)

        def close(number):
            if number == 1:
                raise gone
            real[1](number)

        with patch.object(self.repo, "read", read), patch.object(self.repo, "close", close):
            self.assertFalse(self.advance(at(7, 1)))
            self.advance(at(9, 1))
            self.mail.clear()
            for day in (9, 10):
                self.assertTrue(self.advance(at(day, 2)))
        self.assertEqual(self.mail, [])

    def test_a_closing_is_seen_at_once_when_the_reply_to_opening_was_lost(self):
        self.approved(" drop A2")
        self.cli("new-preview")
        real = self.repo.ensure

        def lost(title, body):
            real(title, body)
            raise TimeoutError

        with patch.object(self.repo, "ensure", side_effect=lost):
            self.assertFalse(self.tick(SUNDAY + timedelta(hours=2)))
        self.assertEqual(self.repo.open(), [1, 2])
        self.close(SUNDAY + timedelta(hours=3), 2)
        self.assertEqual((self.web.schedules, self.repo.open()), ({}, []))
        self.assertNotIn("ready to approve", str(self.subjects()))

    def test_a_second_outage_on_one_day_is_told_again(self):
        self.approved()
        for hours, count in ((0, 1), (2, 1)):
            with self.subTest(hours=hours):
                self.mail.clear()
                with patch.object(self.repo, "read", side_effect=RuntimeError("GitHub operation failed")):
                    self.assertFalse(self.tick(MONDAY + timedelta(hours=hours)))
                    self.assertFalse(self.tick())
                self.assertEqual(sum("will not work now" in s for s in self.subjects()), count)
                self.assertTrue(self.tick())
