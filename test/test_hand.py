"""Posts Hank made by hand: the Mini never deletes one. It tells him in time that only he can."""

import json
from datetime import timedelta
from unittest.mock import patch

from test_known import A2, MONDAY, Known, at

from social.sweep import Permission, present, yours

FIRST = "Stay Eden + Acacia Roofing · open Blotato's calendar now"
OTHER = "https://storage.example.invalid/by-hand.jpg"


class Hand(Known):
    def setUp(self):
        super().setUp()
        self.approved()
        self.own = self.one(A2)
        post = json.loads(json.dumps(self.web.schedules[self.own]))
        post["draft"]["content"]["mediaUrls"] = [OTHER]
        self.web.schedules["by hand"] = dict(post, sid="by hand")
        self.tick(MONDAY)
        self.mail.clear()

    def first(self):
        return [m for m in self.mail if m[1].endswith(FIRST)]

    def named(self):
        """In how many of these emails the top names the post."""
        return sum("  A2 · Tue Dec 01, 12:15 PM CT · Acacia Roofing · Facebook Page · photo · " in m[2].split("Deleted ")[0]
                   for m in self.mail)


class AtOnce(Hand):
    def test_the_first_email_comes_before_any_other_request_and_says_it_at_the_top(self):
        """C445: it came after the slow check, or after the post was out."""
        for how in ("label", "remove", "close"):
            with self.subTest(how=how):
                self.setUp()
                real, asked = self.web.blotato, []

                def blotato(method, path, query, body, real=real, asked=asked):
                    if method == "GET" and path == "/v2/schedules":
                        asked.append(len(self.first()))
                    return real(method, path, query, body)

                self.web.blotato = blotato
                if how == "label":
                    self.web.labels["702"] = []
                elif how == "close":
                    self.repo.by_hank.add(1)
                if how == "remove":  # he is at the Mini: the answer is on the screen
                    text = self.cli("remove", "702")[1]
                    self.assertIn("  A2 · Tue Dec 01, 12:15 PM CT · ", text.split("Deleted ")[0])
                    self.tick()  # and the next cycle emails it
                    self.assertEqual((len(self.first()), self.named() > 0), (1, True))
                else:
                    self.tick()
                    self.assertEqual((len(self.first()), self.named()), (1, 2))
                    self.assertTrue(self.first()[0][2].startswith("These posts were made by hand"))
                    self.assertIn("ONLY YOU CAN DELETE THEM", self.first()[0][2])
                    self.assertTrue(self.first()[0][1].startswith("1 post still waits · "))
                    self.assertLess(asked.index(1), len(asked))  # the calendar was still to be read after it
                self.assertIn("by hand", self.web.schedules)
                self.assertNotIn(self.own, self.web.schedules)

    def test_a_failed_first_email_is_tried_once_and_the_last_one_says_it(self):
        self.web.labels["702"] = []
        tried = []

        def send(*note):
            tried.append(note[1])
            if len(tried) == 1:
                raise OSError
            self.mail.append(note)

        with patch("social.mail.send_email", side_effect=send):
            self.tick()
        self.assertEqual((len(tried), self.named(), self.data["outbox"]), (2, 1, []))


class Reminder(Hand):
    def test_once_a_day_and_in_the_last_three_hours_at_every_full_check(self):
        self.web.labels["702"] = []
        self.tick()
        self.mail.clear()
        for hour in (9, 12, 20):
            self.tick(MONDAY.replace(hour=hour))
        self.assertEqual(self.mail, [])
        self.tick(at(1, 1))
        self.assertEqual((len(self.mail), self.named()), (1, 1))
        self.tick(at(1, 9))
        self.assertEqual(len(self.mail), 1)
        for minute in (20, 35, 50):
            self.tick(at(1, 9, minute))
        self.assertEqual((len(self.mail), self.named()), (4, 4))
        del self.web.schedules["by hand"]  # he deleted it
        self.tick(at(1, 10))
        self.tick(at(1, 10, 15))
        self.assertEqual(self.named(), 4)

    def test_once_a_day_also_after_a_closing(self):
        self.close()
        for day, count in ((0, 0), (1, 1)):
            self.mail.clear()
            for hour in (8, 9):
                self.tick(MONDAY.replace(hour=hour) if not day else at(1, hour - 6))
            self.assertEqual((len(self.mail), self.named()), (count, count))

    def test_after_its_time_it_is_named_once_with_the_feed_to_look_at(self):
        for how in ("label", "close"):
            with self.subTest(how=how):
                self.setUp()
                if how == "label":
                    self.web.labels["702"] = []
                else:
                    self.repo.by_hank.add(1)
                self.tick()
                self.web.publish("by hand")
                self.mail.clear()
                for minute in (20, 35, 50):
                    self.tick(at(1, 12, minute))
                public = [m[2] for m in self.mail if "They may be public" in m[2]]
                self.assertEqual(len(public), 1)
                self.assertIn("Acacia Roofing A2 · Facebook Page · Tue Dec 01, 12:15 PM CT · made by you", public[0])

    def test_blotato_is_down_and_he_still_hears_of_it_in_time(self):
        self.web.labels["702"] = []
        self.tick()
        self.mail.clear()
        self.web.fail["GET", "/v2/schedules"] = 503
        for minute in (20, 35):
            self.assertFalse(self.tick(at(1, 11, minute)))
        self.assertGreaterEqual(self.named(), 2)


class Doubt(Hand):
    def test_one_older_answer_deletes_nothing_that_was_last_seen_different(self):
        """C445: Hank put his own photo into a copy of the Mini's post, and an old answer still showed the Mini's."""
        self.own, twin = "copy", json.loads(json.dumps(self.web.schedules[self.own]))
        self.web.schedules["copy"] = dict(twin, sid="copy", scheduledAt="2026-12-02T20:00:00Z")
        old = json.loads(json.dumps(self.web.schedules))
        self.web.schedules["copy"]["draft"]["content"]["mediaUrls"] = [OTHER]
        self.tick()
        self.web.labels["702"] = []
        real = self.web.schedules
        self.web.schedules = old
        with patch.object(self.web, "blotato", side_effect=self.old_answer(old, real)):
            self.tick()
        self.assertIn(self.own, self.web.schedules)

    def old_answer(self, old, real):
        answer = self.web.blotato

        def blotato(method, path, query, body):
            self.web.schedules = old if method == "GET" else real
            try:
                return answer(method, path, query, body)
            finally:
                self.web.schedules = real

        return blotato


class Checks(Hand):
    def test_the_two_checks_fail_under_their_own_names(self):
        """C445: a quick check that worked made the failure of the full one news again in every cycle."""
        def broken(method, path, query, body):
            self.now += timedelta(minutes=6)
            raise TimeoutError

        self.web.blotato, self.now = broken, at(1, 7)
        for _ in range(4):
            self.tick(self.now + timedelta(minutes=15))
        self.assertEqual(sum("permission sweep needs attention" in m[1] for m in self.mail), 1)

    def test_the_subject_begins_with_what_still_waits_when_a_delete_failed(self):
        self.web.labels["702"] = []
        self.web.fail["DELETE", "/v2/schedules"] = 503
        self.tick()
        self.assertTrue(self.checks())
        for note in self.mail:
            self.assertRegex(note[1], "^4 posts still wait · ")

    def test_the_second_try_is_made_before_a_deletion_in_the_last_hour(self):
        """C445: a photo first asked about more than an hour ahead got no second try when its time came closer."""
        answers = iter(["retry", "ok"])
        check = Permission(self.data, lambda _: next(answers), lambda: None)
        tie = self.data["ties"][self.data["posts"][A2]["media"]]
        self.assertEqual([check.ask(tie), check.ask(tie), check.ask(tie, True)], ["retry", "retry", "ok"])

    def test_after_an_outage_it_says_when_to_make_the_post_again(self):
        self.web.fail["GET", "/v2/projects/702"] = 503
        self.tick(at(1, 11, 30))
        text = self.checks()[0]
        self.assertIn("As soon as CompanyCam works and shows the permission label on the job, you can make them by hand, "
                      "until the time below", text)
        self.assertIn("by hand", self.web.schedules)  # nobody could check its photo either, but it is not the Mini's


class Restored(Hand):
    def test_a_backup_cannot_say_that_a_week_is_still_closed(self):
        """The posts of a newer preview are not in it, and must not be named as the closed week's."""
        self.close()
        self.assertEqual(len(yours(self.data, present(self.data))), 1)
        self.data["restored"] = True
        self.assertEqual(yours(self.data, present(self.data)), [])
        self.data["removed"] = ["companycam/102"]  # a photo he took out stays out
        self.assertEqual(len(yours(self.data, present(self.data))), 1)


class Closed(Hand):
    def test_a_closed_week_is_looked_at_until_nothing_of_the_minis_waits(self):
        """Blotato hides one post when the week is closed, and shows it again later."""
        hidden = self.web.schedules.pop(self.own)
        self.close()
        self.assertEqual(set(self.web.schedules), {"by hand"})
        for hours in (1, 5):
            self.tick(MONDAY + timedelta(hours=hours))
        self.web.schedules[self.own] = hidden
        self.tick(MONDAY + timedelta(hours=6))
        self.assertEqual(set(self.web.schedules), {"by hand"})
