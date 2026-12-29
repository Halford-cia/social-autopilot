"""C374: nothing is called confirmed, deleted or empty unless the Mini has just read the calendar and knows every post in it."""

import json
from datetime import datetime, timedelta
from unittest.mock import patch

from base import SUNDAY
from test_known import MONDAY, Known, at

SURE = ("Nothing was waiting", "Confirmed now", "is cancelled")


class Sure(Known):
    def advance(self, now):
        """Blotato publishes what is due, then the Mini runs."""
        for i, s in list(self.web.schedules.items()):
            if datetime.fromisoformat(s["scheduledAt"]) <= now:
                self.web.publish(i)
        return self.tick(now)

    def restored(self):
        """A backup from after the preview and before the approval. All 35 posts wait, and the ledger knows none."""
        self.tick()
        backup = json.dumps(self.data)
        photos = {f: f.read_bytes() for f in (self.root / "photos").glob("*.jpg")}
        self.comment("/approve " + self.code())
        self.tick(SUNDAY + timedelta(hours=2))
        self.assertEqual(len(self.web.schedules), 35)
        (self.root / "state.json").write_text(backup)
        for file, data in photos.items():
            file.write_bytes(data)
        self.mail.clear()

    def hank_deletes(self, *ids):
        for i in ids or list(self.web.schedules):
            self.web.status[self.web.schedules.pop(i)["sid"]] = "in-progress"

    def copy(self, key, when, platform=None):
        item = json.loads(json.dumps(self.web.schedules[self.one(key)]))
        if platform:
            item["draft"].update(accountId="acacia-" + platform, target={"targetType": platform})
        self.web.schedules["copy"] = dict(item, scheduledAt=when, sid="copy")

    def doubts(self):
        return [m for m in self.mail if "posts wait in Blotato that the Mini cannot place" in m[1]]


class Restored(Sure):
    def setUp(self):
        super().setUp()
        self.restored()

    def test_no_command_confirms_a_withdrawal_until_every_post_is_known(self):
        self.now = MONDAY
        self.web.labels["701"] = []
        for command in (("remove", "701"), ("sweep",), ("new-preview",), ("compare",)):
            with self.subTest(command=command):
                code, text = self.cli(*command, answers=("yes",) * (command[0] == "remove"))
                self.assertEqual((code, text.count("NOT CONFIRMED"), text.count("PHOTO UNKNOWN,")), (1, 1, 0))
                self.assertEqual(sum(line.startswith("  Mon Nov 30, 08:15 AM CT · Acacia Roofing · ") and
                                     line.endswith("PHOTO UNKNOWN") for line in text.split("\n")), 3)
                self.assertNotIn("\nCONFIRMED", text)
                self.assertNotIn("Finished: ", text)
        self.assertIn("acacia/2026-11-30", self.data["drafts"])  # new-preview changed nothing
        self.assertEqual(self.data["removed"], ["companycam/101"])  # and the removal is kept
        self.hank_deletes()
        code, text = self.cli("remove", "701")
        self.assertEqual((code, "\nCONFIRMED" in text), (0, True))
        self.tick()
        self.assertEqual(len(self.web.schedules), 32)

    def test_closing_the_week_says_what_is_left_until_it_is_settled(self):
        told = self.close(MONDAY)
        self.assertEqual(list(told), ["Stay Eden", "Acacia Roofing"])
        for body in told.values():
            self.assertEqual((body.count(" CT · "), body.count("NOT CONFIRMED")), (35, 1))
        for words in SURE:
            self.assertNotIn(words, str(self.mail))
        self.assertEqual(len(self.mail), 2)  # and not a third one with the same list
        self.mail.clear()
        self.advance(MONDAY + timedelta(hours=2))
        self.assertEqual(self.mail, [])
        self.advance(at(1, 0, 5))  # once a day while it lasts
        self.advance(at(1, 1))
        self.assertEqual((len(self.mail), len(self.doubts())), (1, 1))
        self.hank_deletes()
        told = self.told(at(1, 2))
        self.assertEqual([body.count("Confirmed now") for body in told.values()], [1, 1])
        self.assertNotIn("NOT CONFIRMED", str(self.mail))
        self.advance(at(2, 2))
        self.assertEqual((len(self.mail), self.web.schedules), (2, {}))

    def test_nothing_is_scheduled_and_every_email_says_so(self):
        self.repo.comments.clear()
        self.advance(MONDAY)
        self.hank_deletes(*list(self.web.schedules)[1:])  # one is left
        self.comment("/approve " + self.code())
        self.comment("/approve " + self.code())  # answered by an email
        self.repo.edited.add(1)
        self.mail.clear()
        self.advance(MONDAY + timedelta(minutes=15))
        self.assertEqual(len(self.web.sent), 35)
        self.assertEqual(len(self.mail), 1)
        self.assertIn("Stay Eden + Acacia Roofing · NOT CONFIRMED: your comment", self.mail[0][1])
        self.assertIn("NOT CONFIRMED", self.mail[0][2])


class PublishedBefore(Sure):
    def test_a_post_that_went_out_is_not_offered_again_after_a_closing(self):
        """Thursday's Google post is moved to Monday and goes out. The week is closed, then the backup comes back."""
        for photos, stranger in ((True, False), (False, False), (True, True)):
            with self.subTest(photos=photos, stranger=stranger):
                self.setUp()
                if not photos:
                    self.web.labels = {}
                self.tick()
                backup = json.dumps(self.data)
                self.comment("/approve " + self.code())
                self.tick(SUNDAY + timedelta(hours=2))
                self.move(self.one("acacia/2026-12-03/googlebusiness"), "2026-11-30T20:00:00Z")
                self.advance(MONDAY.replace(hour=15))
                self.repo.by_hank.add(1)
                self.advance(MONDAY.replace(hour=16))
                self.assertEqual(self.web.schedules, {})
                (self.root / "state.json").write_text(backup)
                if stranger:  # the week is stopped before the calendar is settled
                    self.web.schedules["mine"] = dict(
                        draft=dict(accountId="mine", target={"targetType": "facebook"}, content=dict(text="By hand")),
                        scheduledAt="2026-12-19T16:00:00Z", sid="mine")
                    self.advance(MONDAY.replace(hour=16, minute=30))
                    self.assertEqual((self.data["previews"][0]["state"], self.data["compare"]), ("cancelled", True))
                    self.hank_deletes()
                self.advance(MONDAY.replace(hour=17))
                self.assertEqual(self.data["posts"]["acacia/2026-12-03/googlebusiness"]["status"], "published")
                self.cli("new-preview")
                self.tick()
                self.comment("/approve " + self.code(1), issue=2)
                self.tick()
                google = [s["draft"]["content"]["text"] for s in self.web.schedules.values()
                          if s["draft"]["target"]["targetType"] == "googlebusiness"]
                self.assertEqual(len(google), 5)
                self.assertFalse({p["text"] for p in self.web.listed if p["platform"] == "googlebusiness"} & set(google))


class Copies(Sure):
    def test_every_copy_is_named_in_both_emails(self):
        cases = {"same feed": (None, True), "another feed": ("threads", True), "text only": (None, False)}
        for name, (platform, photo) in cases.items():
            with self.subTest(name=name):
                self.setUp()
                if not photo:
                    self.web.labels = {}
                self.approved()
                self.copy("acacia/2026-12-01/facebook", "2026-12-03T22:00:00Z", platform)
                told = self.close(MONDAY)
                self.assertEqual(set(self.web.schedules), {"copy"})
                self.assertEqual(sum(b.count("Deleted: ") for b in told.values()), 35 if photo else 28)
                for body in told.values():
                    account = "account acacia-threads · threads" if platform else "Acacia Roofing · Facebook Page"
                    self.assertEqual(body.count(f"  Thu Dec 03, 04:00 PM CT · {account} · "), 1)
                    self.assertIn("NOT CONFIRMED", body)
                self.assertNotIn("is cancelled", str(self.mail))

    def test_a_copy_hank_keeps_is_named_as_his_and_the_rest_is_confirmed(self):
        self.approved()
        self.copy("acacia/2026-12-01/facebook", "2026-12-03T22:00:00Z")
        self.assertEqual(self.cli("compare")[0], 0)
        told = self.close(MONDAY)
        self.assertIn("You kept these posts yourself", told["Acacia Roofing"])
        self.assertIn("Thu Dec 03, 04:00 PM CT · Acacia Roofing · Facebook Page", told["Acacia Roofing"])
        self.assertNotIn("kept", told["Stay Eden"])
        self.assertNotIn("NOT CONFIRMED", str(self.mail))
        self.assertEqual(self.subjects().count("Stay Eden · the week of 2026-11-30 is cancelled"), 1)

    def test_remove_does_not_vouch_for_a_kept_post_with_an_unknown_photo(self):
        self.approved()
        self.copy("acacia/2026-12-01/facebook", "2026-12-03T22:00:00Z")
        self.web.schedules["copy"]["draft"]["content"]["mediaUrls"] = ["https://storage.example.invalid/his.jpg"]
        self.assertEqual(self.cli("compare")[0], 0)
        code, text = self.cli("remove", "702")
        self.assertEqual((code, text.count("Deleted: ")), (1, 3))
        self.assertIn("NOT CONFIRMED: you kept these posts yourself", text)
        self.assertIn("Thu Dec 03, 04:00 PM CT", text)

    def test_a_new_stranger_is_told_the_same_day_and_a_known_one_once_a_day(self):
        self.approved()
        self.copy("acacia/2026-12-01/facebook", "2026-12-03T22:00:00Z")
        self.mail.clear()
        for minutes in (0, 15):
            self.tick(MONDAY + timedelta(minutes=minutes))
        self.assertEqual(len(self.doubts()), 1)
        self.web.schedules["second"] = dict(self.web.schedules["copy"], sid="second")
        for minutes in (30, 45):
            self.tick(MONDAY + timedelta(minutes=minutes))
        self.assertEqual((len(self.doubts()), self.doubts()[1][2].count(" CT · ")), (2, 2))
        self.hank_deletes("second")
        self.tick(MONDAY + timedelta(hours=1))
        self.assertEqual(len(self.mail), 2)


class CalendarLost(Sure):
    def test_deleted_posts_are_named_and_not_confirmed_when_the_last_look_fails(self):
        self.approved()
        real, reads = self.web.blotato, []

        def blotato(method, path, query, body):
            if reads and method == "GET" and path == "/v2/schedules" and not query.get("cursor"):
                reads.append(1)
                if len(reads) > 2:  # the look right after the deletes works, and the next one does not
                    raise TimeoutError
            if method == "DELETE" and not reads:
                reads.append(1)
            return real(method, path, query, body)

        self.web.blotato = blotato
        told = self.close(MONDAY)
        self.assertEqual([b.count("Deleted: ") for b in told.values()], [14, 21])
        self.assertIn("could not be read completely", told["Stay Eden"])
        self.assertNotIn("is cancelled", str(self.mail))
        self.web.blotato = real
        self.assertEqual([b.count("Confirmed now") for b in self.told().values()], [1, 1])
        self.assertEqual(self.told(), {})


class RightIssue(Sure):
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
        self.assertEqual([b.count("Deleted: ") for b in self.close(MONDAY, 1).values()], [14, 18])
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
