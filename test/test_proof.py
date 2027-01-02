"""C489 and C499: what proves that a post is the Mini's, and what Hank hears when Blotato does not delete one."""

from contextlib import suppress
from copy import deepcopy
from datetime import timedelta
from unittest.mock import patch

from base import SUNDAY
from test_calendar import OTHER, Calendar
from test_known import A2, E2, MONDAY, at
from test_look import Look

from social.api import Blotato
from social.runtime import State
from social.sweep import NOT_OURS, OURS, UNKNOWN, message, owner, sweep, waiting

A7 = "acacia/2026-12-06/facebook"
FRIDAY = "2026-12-04T21:00:00Z"


class Proof(Calendar, Look):
    def who(self, i):
        return owner(self.data, next(w for w in waiting(Blotato("fixture")) if w.id == i))[0]

    def copy(self, when=FRIDAY, i="copy"):
        self.web.schedules[i] = dict(deepcopy(self.web.schedules[self.one(A2)]), sid=i, scheduledAt=when)

    def make_his(self, i="copy"):
        self.web.schedules[i]["draft"]["content"].update(text="Office closed on Friday", mediaUrls=[OTHER])

    def refuse(self, i, path="DELETE", status=503):
        self.web.fail[path, "/v2/schedules" + f"/{i}" * bool(i)] = status

    def unanswered(self, i):
        """Every delete of it gets no answer, and when it is asked for again Blotato says that it is not there."""
        real, asked = self.web.blotato, []

        def blotato(method, path, query, body):
            if (method, path) != ("DELETE", f"/v2/schedules/{i}"):
                return real(method, path, query, body)
            asked.append(path)
            if len(asked) % 2:
                raise TimeoutError
            return None

        self.web.blotato = blotato

    def marked(self):
        """The messages that mark a post as not deleted."""
        return [text for text in self.checks() if "COULD NOT DELETE" in text]

    def public(self):
        return [line for m in self.mail if "They may be public" in m[2]
                for line in m[2].split("They may be public")[1].split("\n\n")[0].splitlines()[1:]]

    def asked(self, job, start):
        return any(path == f"/v2/projects/{job}/labels" for _, _, path in self.web.calls[start:])


class Refused(Proof):
    def setUp(self):
        super().setUp()
        self.approved()
        self.own = self.one(A2)

    def test_a_closed_post_that_still_waits_is_asked_about_in_every_check(self):
        """P0: moved or copied to Friday, its closing refused or "not found", and then the customer withdrew."""
        for how, answer in (("moved", 503), ("copied", 503), ("moved", 404), ("copied", 404), ("moved", None)):
            with self.subTest(how=how, answer=answer):
                self.fresh()
                self.web.schedules.clear()
                self.web.fail.clear()
                self.web.labels["702"] = ["Photo OK"]
                self.repo.__init__()
                self.now = SUNDAY
                self.approved()
                self.own = self.one(A2)
                if how == "moved":
                    self.move(self.own, FRIDAY)
                else:
                    self.copy()
                i = self.own if how == "moved" else "copy"
                self.advance(at(4, 13))
                self.refuse(i, status=answer) if answer else self.unanswered(i)
                self.repo.by_hank.add(1)
                self.advance(at(4, 13, 30))
                for minute in (45, 60, 75):
                    start = len(self.web.calls)
                    self.advance(at(4, 13) + timedelta(minutes=minute))
                    self.assertTrue(self.asked("702", start))
                self.mail.clear()
                self.web.labels["702"] = []
                self.advance(at(4, 14, 30))
                text = self.checks()[0]
                self.assertIn("CompanyCam photo 102 from job 702", text)
                self.assertRegex(text, "Fri Dec 04, 03:00 PM CT · Acacia Roofing · Facebook Page · photo · .*COULD NOT DELETE")
                self.mail.clear()
                for minute in (0, 15, 30):
                    self.advance(at(4, 15, minute))
                self.assertEqual(self.public(), ["  Acacia Roofing A2 · Facebook Page · Fri Dec 04, 03:00 PM CT"])

    def test_the_quick_check_asks_about_a_closed_post_too(self):
        self.advance(at(1, 11, 15))
        self.refuse(self.own)
        self.close(at(1, 11, 30))
        with State(self.root) as store:
            asked = []
            sweep(store, Blotato("fixture"), lambda: self.now, lambda tie: asked.append(tie["photo"]) or "ok", brief=True)
        self.assertEqual(asked, ["companycam/102"])

    def test_a_second_one_is_named_too_while_nothing_answers(self):
        eden = self.one(E2)
        self.move(eden, "2026-12-01T19:00:00Z")
        self.advance(at(1, 11, 15))
        for i in (self.own, eden):
            self.refuse(i)
        self.close(at(1, 11, 30))
        self.refuse("", "GET")
        self.mail.clear()
        for minute in (75, 90, 120, 135):
            self.advance(at(1, 11) + timedelta(minutes=minute))
        self.assertEqual(self.public(), ["  Acacia Roofing A2 · Facebook Page · Tue Dec 01, 12:15 PM CT",
                                         "  Stay Eden E2 · Facebook Page · Tue Dec 01, 01:00 PM CT"])

    def test_not_found_is_followed_by_the_second_email(self):
        """P0: five went out, one on each feed, and nobody named them."""
        self.advance(at(1, 11, 15))
        self.refuse("", status=404)
        self.close(at(1, 11, 30))
        self.assertRegex(self.subjects()[-1], "^30 posts still wait")
        for minute in (45, 60, 75):
            self.advance(at(1, 11) + timedelta(minutes=minute))
        self.assertEqual([line.split(" · ")[1] for line in self.public()], [
            "Instagram", "Facebook Page", "Google Business Profile", "Instagram", "Facebook Page"])
        self.web.fail.clear()
        self.assertEqual(self.deleted(self.told(at(1, 12, 30))), [25])

    def test_one_that_hank_deleted_first_raises_no_alarm(self):
        self.advance(at(1, 11))
        self.hank_deletes(self.own)
        self.close(at(1, 11, 15))
        for hour in (12, 13, 26):
            self.advance(at(1, 0) + timedelta(hours=hour))
        self.assertEqual((self.public(), self.marked(), self.data["refused"]), ([], [], {}))

    def test_a_ledger_of_the_last_version_is_read(self):
        self.data["refused"] = [self.own]
        self.save()
        with State(self.root) as store:
            self.assertEqual(store.data["refused"], {self.own: "refused"})

    def test_one_answer_without_it_skips_no_question(self):
        self.copy()
        self.hank_deletes(self.own)
        self.advance(at(4, 13))
        start = len(self.web.calls)
        with self.old_answers({}):
            self.advance(at(4, 13, 15))
        self.assertTrue(self.asked("702", start))

    def test_it_is_named_once_when_it_may_be_public_also_while_nothing_answers(self):
        for how in ("delete", "everything", "hidden"):
            with self.subTest(how=how):
                self.setUp()
                self.advance(at(1, 11, 15))
                self.refuse(self.own)
                self.repo.by_hank.add(1)
                self.advance(at(1, 11, 30))
                if how == "everything":
                    self.refuse("", "GET")
                self.mail.clear()
                for minute in (45, 58, 75, 90, 105):  # one answer without it, just before its time, proves nothing
                    with self.old_answers({}) if how == "hidden" and minute == 58 else suppress():
                        self.advance(at(1, 11) + timedelta(minutes=minute))
                self.web.fail.clear()
                for hour in (13, 14, 30):
                    self.advance(at(1, 0) + timedelta(hours=hour))
                self.assertEqual(self.public(), ["  Acacia Roofing A2 · Facebook Page · Tue Dec 01, 12:15 PM CT"])

    def test_it_is_not_when_it_was_known_to_be_gone_before_its_time(self):
        for how in ("hank", "later delete"):
            with self.subTest(how=how):
                self.setUp()
                self.refuse(self.own)
                self.close(at(1, 9))
                if how == "hank":
                    self.hank_deletes(self.own)
                self.web.fail.clear()
                for hour in (10, 11, 13):
                    self.advance(at(1, hour))
                self.assertEqual((self.public(), self.web.schedules.get(self.own)), ([], None))

    def test_a_label_that_goes_after_the_post_is_told_once_each_time(self):
        for i, s in list(self.web.schedules.items()):  # nothing else waits
            if self.data["posts"][A2]["media"] not in s["draft"]["content"]["mediaUrls"]:
                self.hank_deletes(i)
        self.advance(at(1, 11))
        self.advance(at(1, 12, 30))
        for hour, label in ((13, []), (15, ["Photo OK"]), (17, [])):
            self.web.labels["702"] = label
            self.mail.clear()
            for minute in (0, 15, 30):
                self.advance(at(1, hour, minute))
            self.assertEqual((len(self.public()), len(self.mail)), (0, 0) if label else (3, 1))  # each feed of A2


class NoReceipt(Proof):
    def lose(self, accepted):
        self.tick()
        self.comment("/approve " + self.code())
        real = self.web.blotato

        def blotato(method, path, query, body):
            if (method, path) == ("POST", "/v2/posts") and body["scheduledTime"].startswith("2026-12-01") and (
                    body["post"]["accountId"].startswith("acacia-facebook")):
                if accepted:
                    real(method, path, query, body)
                raise TimeoutError
            return real(method, path, query, body)

        with patch.object(self.web, "blotato", blotato):
            self.tick()
        self.tick(self.now + timedelta(minutes=15))

    def test_hanks_own_post_in_the_place_of_a_failed_send_is_never_the_minis(self):
        self.lose(False)
        self.assertIn("  A2 · Facebook Page · sent for Tue Dec 01, 12:15 PM CT · UNKNOWN: look for it", str(self.mail[-1][2]))
        source = self.data["posts"][A2]
        self.by_hand(name="office")  # a copy of the Instagram post, so it is exactly what the Mini tried to send
        self.web.schedules["office"]["draft"]["content"]["mediaUrls"] = [source["media"]]
        self.tick(self.now + timedelta(minutes=15))
        self.assertEqual((self.who("office"), self.data["posts"][A2].get("schedule")), (OURS, None))  # while it shows the photo
        self.make_his("office")
        self.close(self.now + timedelta(minutes=15))
        self.assertEqual(self.web.schedules.keys(), {"office"})
        self.assertRegex(self.checks()[0], "ONLY YOU CAN DELETE THEM(.|\n)*Office closed on Friday")

    def test_one_that_arrived_comes_down_by_its_photo_and_its_slot_is_open_again(self):
        self.lose(True)
        entries = next(m[2] for m in self.mail if m[1].startswith("Acacia") and "was handed" in m[1]).split("Blotato shows these now")[1]
        self.assertEqual(entries.count(" CT · Acacia Roofing · "), 1)  # not the same photo on the other feeds
        self.assertEqual(self.deleted(self.close()), [35])
        self.assertEqual((self.web.schedules, self.data["posts"]), ({}, {}))

    def test_an_answer_that_is_not_whole_proves_no_id(self):
        self.tick()
        self.comment("/approve " + self.code())
        with self.old_answers({}):
            self.tick()
        self.assertEqual(len(self.web.schedules), 35)
        with self.answers(lambda answer, cursor: dict(answer, count="99")):
            self.tick()
        self.assertEqual([row for row in self.data["posts"].values() if row.get("schedule")], [])
        self.tick()
        self.assertGreater(len([row for row in self.data["posts"].values() if row.get("schedule")]), 0)


class Copies(Proof):
    def setUp(self):
        super().setUp()
        self.approved()
        self.copy()
        self.tick(MONDAY)

    def test_a_copy_he_made_his_own_since_the_last_look_stays(self):
        for how in ("remove", "label", "close"):
            with self.subTest(how=how):
                self.setUp()
                self.make_his()
                self.assertEqual(self.who("copy"), NOT_OURS)
                if how == "remove":
                    self.cli("remove", "702")
                elif how == "label":
                    self.web.labels["702"] = []
                    self.tick()
                else:
                    self.close()
                self.assertIn("copy", self.web.schedules)
                self.assertEqual(len(self.web.schedules), 1 if how == "close" else 33)

    def test_one_old_answer_never_costs_him_a_copy_he_changed(self):
        """P1: the first answer still had the Mini's photo. Which one is old makes no difference."""
        for how in ("remove", "label", "close", "quick"):
            for which in range(4):
                with self.subTest(how=how, which=which):
                    self.setUp()
                    old, real, answers = deepcopy(self.web.schedules["copy"]), self.web.blotato, []
                    self.make_his()
                    now = self.web.schedules["copy"]

                    def blotato(method, path, query, body, old=old, real=real, answers=answers, now=now, which=which):
                        if (method, path) != ("GET", "/v2/schedules") or "copy" not in self.web.schedules:
                            return real(method, path, query, body)
                        self.web.schedules["copy"] = old if len(answers) == which else now
                        page = deepcopy(real(method, path, query, body))
                        self.web.schedules["copy"] = now
                        answers.extend([1] * any(item["id"] == "copy" for item in page["items"]))
                        return page

                    self.now += timedelta(minutes=12)
                    self.mail.clear()
                    with patch.object(self.web, "blotato", blotato):
                        if how == "remove":
                            text = self.cli("remove", "702")[1]
                        elif how == "quick":
                            with State(self.root) as store:
                                sweep(store, Blotato("fixture"), lambda: self.now, lambda _: "held",
                                      photo="companycam/102", brief=True)
                                text = message(store, Blotato("fixture"), lambda: self.now, True)[2]
                        else:
                            self.web.labels["702"] = [] if how == "label" else ["Photo OK"]
                            self.close(self.now) if how == "close" else self.tick()
                            text = "\n".join(self.checks())
                    self.assertEqual(self.web.schedules["copy"]["draft"]["content"]["text"], "Office closed on Friday")
                    if which == 0:  # the two looks did not agree
                        self.assertRegex(text, "did not agree(.|\n)*yourself if they must not run:\n.*Office closed on Friday")
                        self.assertEqual(text.count("did not agree"), 1)

    def test_the_quick_check_looks_twice_and_deletes_a_copy(self):
        with State(self.root) as store:
            self.now += timedelta(minutes=5)
            sweep(store, Blotato("fixture"), lambda: self.now, lambda _: "held", photo="companycam/102", brief=True)
        self.assertNotIn("copy", self.web.schedules)

    def outage(self, when):
        """A copy waits for 12:45 PM. The week is closed at noon, and the calendar cannot be read."""
        self.web.schedules["copy"]["scheduledAt"] = when
        self.advance(at(1, 11, 45))
        self.refuse("", "GET")
        self.mail.clear()
        self.close(at(1, 12))

    def test_one_outage_gives_one_email_for_the_same_fact(self):
        """P1: six in half an hour. And Blotato did not refuse it: the Mini never asked. Hank had moved it up from Friday."""
        self.outage("2026-12-01T18:45:00Z")
        for minute in (15, 30):
            self.advance(at(1, 12, minute))
        self.assertEqual(len(self.checks()), 1)
        text = next(m[2] for m in self.mail if "still wait" in m[1])
        self.assertIn("the Mini could not look at it again, so it held off", text)
        self.assertNotIn("Blotato did not delete", text)
        self.advance(at(1, 12, 45))
        self.assertEqual(self.public(), ["  Acacia Roofing A2 · Facebook Page · Tue Dec 01, 12:45 PM CT"])

    def test_new_facts_in_an_outage_are_told_at_once(self):
        self.refuse(self.one("acacia/2026-12-03/facebook"))
        self.outage("2026-12-01T22:45:00Z")
        for minute, change, words in (
                (15, lambda: self.web.labels.update({"702": []}), "CompanyCam photo 102 from job 702"),
                (30, lambda: self.web.fail.pop(("DELETE", "/v2/schedules/" + self.one("acacia/2026-12-03/facebook"))),
                 "Deleted now, after an earlier email said that they still waited:\n  Thu Dec 03, 12:15 PM CT")):
            self.mail.clear()
            change()
            self.advance(at(1, 12, minute))
            self.assertEqual((len(self.mail), words in self.mail[0][2]), (1, True))
            self.mail.clear()
            self.advance(at(1, 12, minute + 5))
            self.assertEqual(self.mail, [])

    def test_a_mark_goes_when_the_copy_is_read_again_and_is_his(self):
        self.outage("2026-12-01T22:45:00Z")
        self.make_his()
        self.web.fail.clear()
        self.mail.clear()
        self.advance(at(1, 12, 15))
        self.assertEqual((self.marked(), self.data["refused"], list(self.web.schedules)), ([], {}, ["copy"]))

    def test_one_that_was_read_and_not_deleted_is_not_called_uncertain(self):
        self.refuse("copy")
        text = self.close()[0]
        self.assertIn("COULD NOT DELETE", text)
        self.assertNotIn("UNCERTAIN", text)

    def test_a_copy_that_cannot_be_read_again_is_named_as_uncertain_and_tried_again(self):
        self.web.labels["702"] = []
        self.refuse("", "GET")
        self.tick()
        self.assertIn("copy", self.web.schedules)
        self.assertRegex(self.checks()[-1], "Fri Dec 04, 03:00 PM CT .* COULD NOT DELETE · UNCERTAIN whether it is still the Mini's")
        self.assertEqual(len(self.web.schedules), 33)  # the three with a proved ID went without a look
        self.web.fail.clear()
        self.tick(MONDAY + timedelta(minutes=15))
        self.assertNotIn("copy", self.web.schedules)

    def test_a_deleted_post_that_comes_back_changed_is_his(self):
        back = deepcopy(self.web.schedules["copy"])
        self.close()
        self.assertEqual(self.web.schedules, {})
        self.web.schedules["copy"] = back
        self.tick(MONDAY + timedelta(hours=1))
        self.assertEqual(self.web.schedules, {})  # unchanged: the delete did not hold
        self.web.schedules["copy"] = back
        self.make_his()
        for hours in (2, 3):
            self.tick(MONDAY + timedelta(hours=hours))
        self.assertEqual((list(self.web.schedules), self.data["conflict"]), (["copy"], ""))

    def test_one_that_he_changes_while_it_is_deleted_again_stays(self):
        back = deepcopy(self.web.schedules["copy"])
        self.close()
        self.web.schedules["copy"] = back
        real, reads = self.web.blotato, []

        def blotato(method, path, query, body):
            answer = deepcopy(real(method, path, query, body))
            if (method, path) == ("GET", "/v2/schedules") and not reads:
                reads.append(self.make_his())
            return answer

        with patch.object(self.web, "blotato", blotato):
            self.tick(MONDAY + timedelta(hours=1))
        self.assertIn("copy", self.web.schedules)

    def test_a_proved_post_that_comes_back_changed_is_still_the_minis(self):
        own = self.one(A2)
        back = deepcopy(self.web.schedules[own])
        self.close()
        self.web.schedules[own] = back
        self.make_his(own)
        self.tick(MONDAY + timedelta(hours=1))
        self.assertEqual(self.web.schedules, {})

    def test_a_doubt_that_can_settle_promises_nothing(self):
        photo = list(self.web.schedules["copy"]["draft"]["content"]["mediaUrls"])
        self.make_his()
        self.tick()
        self.web.schedules["copy"]["draft"]["content"]["mediaUrls"] = photo
        self.web.labels["702"] = []
        self.mail.clear()
        self.tick(MONDAY + timedelta(minutes=15))
        first = self.mail[0][2]
        self.assertRegex(first, "The Mini is checking again(.|\n)*Act now if one must not run:\n.*Office closed on Friday")
        self.assertNotIn("ONLY YOU", first)
        self.assertIn("copy", self.web.schedules)
        self.tick(MONDAY + timedelta(minutes=30))
        self.assertNotIn("copy", self.web.schedules)


class Text(Proof):
    def setUp(self):
        super().setUp()
        self.web.labels["707"] = []
        self.tick()
        self.comment("/approve " + self.code())

    def note(self):
        return next(m[2] for m in reversed(self.mail) if m[1].startswith("Acacia") and "was handed" in m[1])

    def test_the_handover_names_each_one_by_slot_and_feed_also_if_none_shows_yet(self):
        with self.old_answers({}):
            self.tick()
        text = self.note().split("ONLY YOU can delete these")[1]
        for feed in ("Facebook Page", "Google Business Profile"):
            self.assertIn(f"  A7 · {feed} · sent for Sun Dec 06, 12:15 PM CT · ", text)
        self.assertIn("  A1 · Instagram · sent for Mon Nov 30, 08:15 AM CT · ", text.split("Not recognised")[1])
        self.assertNotIn("Blotato shows these now", text)

    def test_the_handover_says_that_another_picture_protects_nothing(self):
        """P1: the photo post was learned later, and was deleted with the picture Hank had put in."""
        with self.old_answers({}):
            self.tick()
        self.assertIn("The Mini can still learn which entry one of these is, and can then delete it whatever it shows", self.note())
        self.assertIn("Changing the picture or the words does not protect a post that the Mini made", self.note())
        self.assertIn("make a separate new post, not a copy", self.note())
        own = self.one("acacia/2026-12-01/facebook")
        self.tick(self.now + timedelta(minutes=15))
        self.make_his(own)
        self.close(self.now + timedelta(minutes=15))
        self.assertNotIn(own, self.web.schedules)

    def test_an_earlier_one_is_named_with_the_time_and_picture_it_has_now(self):
        self.tick()
        own = self.one(A7)
        self.move(own, "2026-12-05T22:00:00Z")
        self.make_his(own)
        self.tick(self.now + timedelta(hours=1))
        self.close()
        self.assertEqual(self.who(own), UNKNOWN)
        self.cli("new-preview")
        self.tick(self.now + timedelta(minutes=15))
        line = "Sat Dec 05, 04:00 PM CT · Acacia Roofing · Facebook Page · photo · Office closed on Friday"
        self.assertIn(line, self.repo.bodies[2])
        self.comment("/approve " + self.code(1), issue=2)
        self.tick()
        self.assertIn(line, self.note().split("From an earlier preview")[1])

    def test_one_that_was_moved_and_reworded_is_named_before_and_after_its_time(self):
        self.tick()
        own = self.one(A7)
        self.move(own, "2026-12-06T21:00:00Z")
        self.web.schedules[own]["draft"]["content"]["text"] = "Office hours"
        self.advance(at(6, 8))
        self.close(at(6, 9))
        self.mail.clear()
        for hour in (12, 13, 15, 16):
            self.advance(at(6, hour))
        self.assertRegex(self.mail[0][2], "A7 · Sun Dec 06, 03:00 PM CT .* UNKNOWN")
        self.assertIn("  Acacia Roofing A7 · Facebook Page · Sun Dec 06, 03:00 PM CT · UNKNOWN who made it", self.public())

    def test_one_that_went_out_before_the_closing_raises_no_alarm(self):
        self.tick()
        self.advance(at(6, 12))
        self.advance(at(6, 13))
        self.close(at(6, 14))
        self.assertEqual(self.public(), [])
