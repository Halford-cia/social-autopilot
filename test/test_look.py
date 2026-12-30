"""C377: the Mini says what it deleted and lists what Blotato shows. It never says that a calendar is clear."""

import json
from datetime import datetime, timedelta
from unittest.mock import patch

from base import SUNDAY
from test_known import MONDAY, Known, at

from social import runtime

SHORT = "The Mini could not finish. Open Blotato's calendar and check both brands."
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

    def test_it_ends_once_every_post_that_waited_at_the_withdrawal_is_gone(self):
        self.told(MONDAY)
        self.by_hand("later", "2026-12-20T16:00:00Z", "https://storage.example.invalid/new.jpg")
        self.hank_deletes(*(i for i in list(self.web.schedules) if i not in ("office", "later", "same photo")))
        self.assertIn("By hand: same photo", self.told(at(1, 1))[0])
        self.hank_deletes("same photo")
        for day in (2, 3):
            self.assertEqual(self.told(at(day, 1)), [])
        self.assertEqual(self.data["withdrawn"], {})

    def test_a_photo_removed_while_blotato_was_down_is_reminded_of_too(self):
        self.now = MONDAY
        self.web.fail["GET", "/v2/schedules"] = 503
        self.assertEqual(self.cli("remove", "702"), (1, "CompanyCam photo 102 from job 702\n" + SHORT))
        self.web.fail.clear()
        self.assertEqual(self.deleted(self.told()), [3])
        self.assertIn("By hand: same photo", self.told(at(1, 1))[0])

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
    code_before = "000000000000"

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
        self.hank_deletes()
        self.tick()
        self.assertEqual((self.data["restored"], len(self.data["previews"])), (False, 1))

    def test_start_clean_must_have_shown_every_waiting_post(self):
        """C387: a failed read looked like an empty calendar, and the restart was accepted."""
        self.before_approval()
        self.web.fail["GET", "/v2/schedules"] = 503
        code, text = self.cli("start-clean", answers=())
        self.assertEqual((code, self.data["restored"]), (1, True))
        self.assertIn("NOT DONE: nothing was changed. Blotato did not answer", text)
        self.web.fail.clear()
        code, text = self.cli("start-clean")
        self.assertEqual((code, text.count(" CT · "), "Waiting there now: 35" in text), (0, 35, True))

    def test_a_removed_photo_can_be_taken_out_again_by_its_own_number(self):
        """C387: neither the old code nor the job was known after the restore, and the photo was offered again."""
        self.approved()
        backup = json.dumps(self.data | {"previews": [], "drafts": {}, "posts": {}, "ties": {}, "save": "older"})
        self.restore(backup)
        self.now = MONDAY
        self.assertEqual(self.cli("start-clean")[0], 0)
        for args in ((self.code_before, "A2"), ("702",)):
            code, text = self.cli("remove", *args, answers=())
            self.assertEqual((code, "remove photo 12345" in text), (1, True))
        for wrong in ("999", "x", "a/../b"):
            code, text = self.cli("remove", "photo", wrong, answers=())
            self.assertEqual((code, "was not found" in text), (1, True))
        self.assertEqual(self.cli("remove", "photo", answers=())[0], 1)
        code, text = self.cli("remove", "photo", "102")
        self.assertEqual((code, self.data["removed"]), (0, ["companycam/102"]))
        self.assertIn("CompanyCam photo 102 from job 702", text)
        self.assertEqual(self.cli("remove", "photo", "serenity-2.webp")[0], 0)
        self.hank_deletes()
        self.tick(at(6, 9))
        shown = {p["photo"] for p in self.data["previews"][0]["photos"].values()}
        self.assertEqual(len(shown), 14 - 1)  # one Acacia photo fewer, and another view of the Stay Eden room
        self.assertFalse(shown & {"companycam/102", "repo/public/images/serenity-2.webp"})


class NeverTwice(Look):
    """C387: a week approved early was offered again after a restore, and all 35 posts went out twice."""

    def paused_then_restored(self):
        """Paused over Sunday and Monday, so on Tuesday the Mini offers the week after. Then Saturday's backup is back."""
        self.approved()
        self.advance(at(5, 9))
        backup = json.dumps(self.data)
        self.advance(at(8, 8))
        self.assertEqual(self.data["previews"][-1]["week"], "2026-12-14")
        self.comment("/approve " + self.code(1), issue=2)
        self.advance(at(8, 9))
        self.assertEqual(len(self.web.schedules), 35)
        (self.root / "state.json").write_text(backup)
        self.now = at(10, 9)
        self.assertEqual(self.cli("start-clean")[0], 0)
        self.mail.clear()

    def test_a_week_with_unknown_posts_at_its_times_is_not_offered(self):
        self.paused_then_restored()
        for hour in (8, 9, 19):
            self.assertTrue(self.advance(at(13, hour)))
        self.assertEqual((len(self.repo.titles), len(self.web.schedules)), (2, 35))
        told = [m[2] for m in self.mail if m[1].endswith(" · the week of 2026-12-14 is not offered")]
        self.assertEqual((len(told), len(self.mail)), (2, 2))  # one per brand, once a day
        self.advance(at(20, 23))
        self.assertEqual(len(self.web.listed), 70)
        self.assertEqual(len({(p["account"]["id"], p["postTime"]) for p in self.web.listed}), 70)

    def test_one_post_is_enough_and_without_it_the_week_is_offered(self):
        self.paused_then_restored()
        keep = next(i for i, s in self.web.schedules.items() if s["draft"]["accountId"].startswith("acacia-google"))
        self.hank_deletes(*(i for i in list(self.web.schedules) if i != keep))
        self.advance(at(13, 9))
        self.assertEqual(len(self.repo.titles), 2)
        self.advance(at(13, 18))  # Stay Eden has none there, so it does not wait for ever
        self.assertEqual(self.data["previews"][-1]["brands"], ["eden"])
        self.hank_deletes(keep)
        self.advance(at(13, 19))
        self.assertEqual(self.data["previews"][-1]["brands"], ["eden", "acacia"])

    def test_a_post_at_another_time_or_on_another_account_does_not_matter(self):
        self.by_hand("own", "2026-12-02T18:00:00Z")
        self.web.schedules["elsewhere"] = json.loads(json.dumps(self.web.schedules["own"]))
        self.web.schedules["elsewhere"].update(scheduledAt="2026-12-01T18:15:00Z")
        self.web.schedules["elsewhere"]["draft"]["target"]["pageId"] = "another page"
        self.approved()
        self.assertEqual(len(self.web.sent), 35)


class AtOnce(Look):
    """C387: a second closing on one day failed for hours, and Hank heard nothing."""

    def second_closing(self, *fail):
        self.tick()
        self.assertEqual(self.deleted(self.close(SUNDAY + timedelta(hours=1))), [0])
        self.assertEqual(self.cli("new-preview")[0], 0)
        self.tick(SUNDAY + timedelta(hours=2))
        self.comment("/approve " + self.code(1), issue=2)
        self.tick(SUNDAY + timedelta(hours=3))
        self.web.fail[fail] = 503
        return self.close(SUNDAY + timedelta(hours=4), 2)

    def test_a_second_closing_whose_deletes_are_refused(self):
        told = self.second_closing("DELETE", "/v2/schedules/")
        self.assertEqual((self.deleted(told), told[0].count("COULD NOT DELETE")), ([0], 35))
        self.assertIn("Blotato did not delete 35, marked below", told[0])
        self.assertIn(f"{self.code(1)} was closed", told[0])
        self.assertNotIn(self.code(0), told[0])
        self.assertEqual(self.told(SUNDAY + timedelta(hours=5)), [])
        self.web.fail.clear()
        self.assertEqual(self.deleted(self.told()), [35])

    def test_a_second_closing_while_the_calendar_cannot_be_read(self):
        self.assertEqual(self.second_closing("GET", "/v2/schedules"), [SHORT])
        self.web.fail.clear()
        self.assertEqual(self.deleted(self.told()), [35])

    def test_two_closings_on_one_day_both_while_the_calendar_cannot_be_read(self):
        self.tick()
        for hours, issue in ((1, 1), (5, 2)):
            self.web.fail["GET", "/v2/schedules"] = 503
            self.assertEqual(self.close(SUNDAY + timedelta(hours=hours), issue), [SHORT])
            self.assertEqual(self.told(), [])
            self.web.fail.clear()
            self.assertEqual(len(self.told()), 1)
            if issue == 1:
                self.cli("new-preview")
                self.tick()

    def test_the_same_photo_withdrawn_twice_on_one_day(self):
        self.approved()
        copy = json.loads(json.dumps(self.web.schedules[self.one("acacia/2026-12-03/facebook")]))
        self.web.labels["704"] = []
        self.assertEqual(self.deleted(self.told(MONDAY)), [3])
        self.web.labels["704"] = ["Photo OK"]
        self.web.schedules["copy"] = dict(copy, sid="copy")
        self.assertEqual(self.told(MONDAY + timedelta(hours=1)), [])
        self.web.labels["704"] = []
        self.web.fail["DELETE", "/v2/schedules/copy"] = 503
        told = self.told(MONDAY + timedelta(hours=2))
        self.assertEqual((len(told), told[0].count("COULD NOT DELETE")), (1, 1))
        self.assertIn("CompanyCam photo 104 from job 704", told[0])

    def test_a_second_withdrawal_and_a_second_outage_on_one_day(self):
        self.approved()
        self.tick(MONDAY)
        for hours, job in ((1, "704"), (3, "705")):
            self.web.labels[job] = []
            self.web.fail["DELETE", "/v2/schedules/"] = 503
            told = self.told(MONDAY + timedelta(hours=hours))
            self.assertEqual((self.deleted(told), told[0].count("COULD NOT DELETE")), ([0], 3))
            self.web.fail.clear()
            self.assertEqual(self.deleted(self.told()), [3])
        for hours in (5, 7):
            self.web.fail["GET", "/v2/schedules"] = 503
            self.told(MONDAY + timedelta(hours=hours))
            self.assertIn("permission sweep needs attention", str(self.subjects()))
            self.web.fail.clear()
            self.assertTrue(self.tick())


class StillTrue(Look):
    """C387: emails that waited for Mail said things that were no longer so."""

    def unsent(self, now=None):
        with patch("social.mail.send_email", side_effect=OSError), self.assertRaises(OSError):
            self.tick(now)
        with runtime.State(self.root) as store:
            self.data = store.data

    def test_a_closed_preview_is_not_called_ready(self):
        self.unsent()
        self.close()
        self.assertEqual(len(self.mail), 1)

    def test_a_refused_comment_is_not_reported_after_the_approval(self):
        self.tick()
        self.comment("/approve " + self.code() + " drop A3 E5-fb")
        self.unsent()
        self.mail.clear()
        self.comment("/approve " + self.code())
        self.tick()
        self.assertEqual([s.split(" · ")[1] for s in self.subjects()], ["week of 2026-11-30 was handed to Blotato"] * 2)

    def test_the_restore_notice_ends_with_start_clean(self):
        self.approved()
        runtime.MARK.unlink()
        self.unsent()
        self.assertEqual(self.cli("start-clean")[0], 0)
        self.mail.clear()
        self.tick()
        self.assertEqual(self.mail, [])

    def test_a_problem_that_lasts_is_still_told_after_a_mail_outage(self):
        self.approved()
        runtime.MARK.unlink()
        self.unsent()
        self.mail.clear()
        self.tick()
        self.tick()
        self.assertEqual(["backup" in s for s in self.subjects()], [True])

    def test_an_unchecked_photo_that_is_answered_later(self):
        self.approved()
        self.now = MONDAY
        self.web.fail["GET", "/v2/projects/702"] = 503
        self.assertEqual(self.cli("sweep")[0], 1)
        self.web.fail.clear()
        self.web.labels["702"] = []
        self.assertEqual(self.deleted(self.told()), [3])
        self.assertEqual(len(self.mail), 1)

    def test_a_late_message_names_the_issue_and_promises_nothing_about_the_week(self):
        self.tick()
        self.repo.by_hank.add(1)
        self.unsent()
        self.cli("new-preview")
        self.unsent()
        self.comment("/approve " + self.code(1), issue=2)
        told = self.told(SUNDAY + timedelta(hours=5))
        self.assertEqual(told[0].count(" CT · "), 35)
        self.assertIn(f"{self.code(0)} was closed. Its approval schedules nothing more", told[0])
        self.assertNotIn("Nothing more of that week", told[0])

    def test_emails_of_an_older_version_are_dropped_and_a_fresh_list_comes(self):
        self.approved()
        self.data["outbox"] = [dict(subject="old", body="Nothing was waiting in Blotato.")]
        del self.data["check"]["unsent"], self.data["check"]["refused"]
        self.save()
        told = self.told(MONDAY)
        self.assertEqual((len(self.mail), told[0].count(" CT · ")), (1, 35))
        self.assertIn("not sent, because they may be out of date:\n  old", told[0])
        self.assertNotIn("Nothing was waiting", str(self.mail))
        self.assertEqual(self.told(), [])


class RealAccount(Look):
    def test_the_list_never_takes_a_brand_from_the_settings(self):
        """C387: with the two Page IDs swapped, Acacia's waiting photo was listed under Stay Eden."""
        self.approved()
        self.by_hand("second upload", "2026-12-03T16:00:00Z", "https://storage.example.invalid/second.jpg")
        eden, acacia = (self.cfg["brands"][b]["targets"]["facebook"] for b in ("eden", "acacia"))
        self.web.cfg = json.loads(json.dumps(self.cfg))
        eden["pageId"], acacia["pageId"] = acacia["pageId"], eden["pageId"]
        self.web.labels["702"] = []
        line = "Acacia Roofing · Facebook Page · photo · By hand: second upload"
        self.assertIn(line, self.told(MONDAY)[0])
        self.assertIn(line, self.cli("remove", "702")[1])
        self.data["places"] = {}
        self.save()
        self.assertIn("account acacia-facebook-pageId · Facebook Page · photo · By hand: second upload", self.cli("sweep")[1])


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
