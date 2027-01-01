"""C466: one list of what waits, worked out from the newest answer, for every warning, free slot and delete."""

from datetime import timedelta
from unittest.mock import patch

from base import SUNDAY
from test_calendar import E7, OTHER, Calendar
from test_known import A2, MONDAY, at

from social.runtime import Cycle

SLOT = at(1, 12, 15).isoformat()
LINE = "  A2 · Tue Dec 01, 12:15 PM CT · Acacia Roofing · Facebook Page · "
HANDED = "Acacia Roofing · week of 2026-11-30 was handed to Blotato"


class OneList(Calendar):
    def put(self, name="by hand", when=SLOT, text="New office hours.", url=OTHER):
        """Hank makes a post on Acacia's Page."""
        page = self.cfg["brands"]["acacia"]["targets"]["facebook"]
        self.web.schedules[name] = dict(sid=name, scheduledAt=when, draft=dict(
            accountId=page["accountId"], target=dict(targetType="facebook", pageId=page["pageId"]),
            content=dict(text=text, platform="facebook", mediaUrls=[url] if url else [])))

    def go(self, *minutes, start=SUNDAY):
        for minute in minutes:
            self.tick(start + timedelta(minutes=minute))

    def approve(self):
        self.comment("/approve " + self.code())

    def tops(self):
        """The subject and the first lines of each email that names the post there."""
        return [(m[1], m[2].split("Deleted ")[0]) for m in self.mail if LINE in m[2].split("Deleted ")[0]]


class LeftOut(OneList):
    """The post was there before the week was drafted, so the preview left its slot out."""

    def test_it_is_named_whatever_happens_to_the_photo_or_the_week(self):
        for how in ("label", "remove", "close"):
            for approved in (True, False):
                for url in (OTHER, None):
                    with self.subTest(how=how, approved=approved, url=url):
                        self.setUp()
                        self.put(url=url)
                        self.tick()
                        self.assertNotIn("facebook", self.data["drafts"]["acacia/2026-11-30"]["batch"]["days"][1]["platforms"])
                        if approved:
                            self.approve()
                        self.go(15, 90)
                        self.mail.clear()
                        self.now = MONDAY
                        if how == "label":
                            self.web.labels["702"] = []
                        elif how == "close":
                            self.repo.by_hank.add(1)
                        else:
                            self.assertIn(LINE, self.cli("remove", self.code(), "A2")[1].split("Deleted ")[0])
                        self.tick()
                        self.assertTrue(self.tops()[0][0].startswith("1 post still waits · "))
                        self.assertIn("by hand", self.web.schedules)
                        self.mail.clear()
                        for minute in (30, 45):  # and again in the last three hours
                            self.tick(at(1, 11, minute))
                        self.assertEqual(len(self.tops()), 2)
                        self.web.publish("by hand")
                        self.mail.clear()
                        for minute in (30, 45):
                            self.tick(at(1, 12, minute))
                        self.assertEqual(str(self.mail).count("Acacia Roofing A2 · Facebook Page · Tue Dec 01, 12:15 PM CT · made "
                                                              "by you"), 1)

    def test_an_account_that_blotato_did_not_show_while_the_week_was_drafted_counts_too(self):
        self.approved()
        name = self.web.names["acacia"].pop("facebook")
        self.tick(at(6, 8))
        self.web.names["acacia"]["facebook"] = name
        self.assertNotIn("facebook", self.data["drafts"]["acacia/2026-12-07"]["batch"]["destinations"])
        self.put(when=at(8, 12, 15).isoformat())
        self.tick(at(6, 9))
        self.mail.clear()
        self.repo.by_hank.add(2)
        self.tick(at(6, 11))
        self.assertTrue(self.mail[0][1].startswith("1 post still waits · "))
        self.assertIn("  A2 · Tue Dec 08, 12:15 PM CT · Acacia Roofing · Facebook Page · photo · New office hours.", self.mail[0][2])

    def test_every_job_is_asked_about_also_without_a_post_and_told_once(self):
        self.tick()
        self.web.calls.clear()
        self.web.labels["702"] = []
        self.mail.clear()
        for minute in (15, 30, 45):
            self.go(minute)
        self.assertEqual(sum(path.endswith("/702/labels") for _, _, path in self.web.calls), 3)
        self.assertEqual(len(self.mail), 1)
        self.assertIn("CompanyCam photo 102 from job 702", self.mail[0][2])
        self.tick(MONDAY)
        self.assertEqual(len(self.mail), 1)  # nothing waits, so there is no daily reminder


class Refused(OneList):
    def setUp(self):
        super().setUp()
        self.approved()
        self.put(text=self.words(self.one(A2)))
        self.tick(at(1, 11))
        self.mail.clear()

    def test_it_is_counted_and_marked_in_every_email_until_it_is_gone(self):
        self.web.labels["702"] = []
        self.web.fail["DELETE", "/v2/schedules"] = 503
        for minute in (20, 35, 50):
            self.mail.clear()
            self.tick(at(1, 11, minute))
            self.assertTrue(self.mail)
            for note in self.mail:
                self.assertRegex(note[1], "^4 posts still wait · ")
                self.assertEqual(note[2].count("COULD NOT DELETE"), 3)
        self.web.fail["GET", "/v2/schedules"] = 503  # the calendar fails as well: they are still counted
        self.mail.clear()
        self.tick(at(1, 11, 55))
        note = next(m for m in self.mail if "calendar and check" in m[1])
        self.assertRegex(note[1], "^4 posts still wait · ")
        self.assertEqual(note[2].count("COULD NOT DELETE"), 3)
        self.web.fail.clear()
        self.mail.clear()
        self.tick(at(1, 12, 5))
        self.assertEqual((self.data["refused"], "COULD NOT DELETE" in str(self.mail)), ([], False))
        self.assertRegex(self.mail[-1][1], "^1 post still waits · ")

    def test_with_the_label_back_it_may_stay(self):
        self.web.labels["702"] = []
        self.web.fail["DELETE", "/v2/schedules"] = 503
        self.tick(at(1, 11, 20))
        self.assertEqual(len(self.data["refused"]), 3)
        self.web.labels["702"] = ["Photo OK"]
        self.tick(at(1, 11, 35))
        self.assertEqual(self.data["refused"], [])

    def test_only_a_confirmed_deletion_is_to_be_made_again(self):
        self.web.fail = {("GET", "/v2/projects/702"): 503, ("DELETE", "/v2/schedules"): 503}
        self.tick(at(1, 11, 20))
        self.assertIn("COULD NOT DELETE", str(self.mail))
        self.assertNotIn("make them by hand", str(self.mail))
        del self.web.fail["DELETE", "/v2/schedules"]
        self.tick(at(1, 11, 35))
        self.assertIn("make them by hand", str(self.mail))


class Two(OneList):
    def doubles(self):
        return [m for m in self.mail if "has more than one post" in m[1]]

    def test_two_at_one_time_are_told_once_whatever_they_say(self):
        self.approved()
        self.put()
        self.put("third", at(2, 15).isoformat())  # no slot of the Mini
        self.put("fourth", at(2, 15).isoformat(), "Other words.")
        for hours in (1, 2, 30):
            self.tick(SUNDAY + timedelta(hours=hours))
        self.assertEqual([m[1] for m in self.doubles()], [
            "Acacia Roofing · A2 · Facebook Page has more than one post",
            "Acacia Roofing · Wed Dec 02, 03:00 PM CT · Facebook Page has more than one post"])
        self.assertEqual(self.doubles()[0][2].count("Tue Dec 01, 12:15 PM CT"), 2)

    def test_also_when_another_entry_came_without_its_details(self):
        self.approved()
        self.put()
        with self.answers(lambda answer, _: answer | dict(items=[
                row | (dict(draft=None) if row["id"] == self.one(E7) else {}) for row in answer["items"]])):
            self.assertFalse(self.tick(SUNDAY + timedelta(hours=1)))
        self.assertEqual(len(self.doubles()), 1)


class NotWhole(OneList):
    def test_a_post_read_in_full_is_named_although_another_entry_was_not(self):
        self.approved()
        self.tick(at(1, 10, 30))
        self.put()
        del self.web.schedules[self.one(A2)]
        broken = self.one(E7)
        with self.answers(lambda answer, _: answer | dict(items=[
                row | (dict(draft=None) if row["id"] == broken else {}) for row in answer["items"]])):
            self.tick(at(1, 10, 45))
            self.web.labels["702"] = []
            self.mail.clear()
            self.tick(at(1, 11, 20))
        self.assertEqual({len(self.tops()), *(s.split(" · ")[0] for s, _ in self.tops())}, {2, "1 post still waits"})
        self.assertIn("More may wait there than is named here.", self.mail[-1][2])
        self.assertIn("last seen Tue Dec 01, 10:45 AM CT", self.tops()[0][1])  # the first email came before the answer
        self.assertNotIn("last seen", self.tops()[1][1])


    def test_a_post_that_this_answer_lacks_is_still_named_with_the_time_it_was_seen(self):
        self.approved()
        self.put()
        self.tick(at(1, 9))
        with self.answers(lambda answer, _: answer | dict(items=[
                row | (dict(draft=None) if row["id"] == self.one(E7) else {}) for row in answer["items"] if row["id"] != "by hand"])):
            self.web.labels["702"] = []
            self.tick(at(1, 9, 30))
            self.mail.clear()
            self.tick(at(1, 11))
        self.assertTrue(self.tops())
        for subject, top in self.tops():
            self.assertTrue(subject.startswith("1 post still waits · "))
            self.assertIn("last seen Tue Dec 01, 09:00 AM CT", top)


class HandedOver(OneList):
    """What the email says about a slot is worked out from the newest answer, right before it goes out."""

    def setUp(self):
        super().setUp()
        self.tick()
        self.put()
        self.put("later", at(2, 10).isoformat())
        self.approve()
        self.go(15, 30)
        self.web.schedules["later"]["draft"]["content"]["text"] = "Changed."  # so its hour begins again
        self.go(60, 75)
        self.assertEqual(self.statuses(A2), {})

    def handed(self):
        return [m[2] for m in self.mail if m[1] == HANDED]

    def test_a_post_that_is_gone_by_then_leaves_its_slot_open(self):
        del self.web.schedules["by hand"]
        self.go(120)
        self.assertEqual((self.handed(), self.sent_to(A2)), ([], 0))  # one answer can be old
        self.assertNotIn("needs attention", str(self.mail))
        self.go(135)
        self.assertEqual(self.sent_to(A2), 1)
        self.assertEqual(len(self.handed()), 1)
        self.assertNotIn("A2", self.handed()[0].split("posts were handed")[0])
        self.assertIn("Filled by you: A3 · Facebook Page", self.handed()[0])

    def test_one_that_goes_right_before_the_email_is_not_in_it(self):
        real = Cycle.look

        def look(cycle):
            self.web.schedules.pop("by hand", None)
            return real(cycle)

        with patch.object(Cycle, "look", look):
            self.go(135)
        self.assertEqual(self.handed(), [])
        self.assertNotIn("needs attention", str(self.mail))
        self.go(150)
        self.assertEqual((len(self.handed()), self.sent_to(A2)), (1, 1))
        self.assertNotIn("Filled by you: A2", self.handed()[0])

    def test_one_answer_without_it_gives_nothing_away(self):
        with self.old_answers({i: s for i, s in self.web.schedules.items() if i != "by hand"}):
            self.go(120)
        self.go(135, 150, 200, 215)
        self.assertEqual((self.sent_to(A2), list(self.web.schedules).count("by hand")), (1, 1))
        self.assertIn("Filled by you: A2 · Facebook Page", self.handed()[0])

    def test_an_email_that_mail_did_not_take_is_written_again(self):
        with patch("social.mail.send_email", side_effect=OSError), self.assertRaises(OSError):
            self.go(135)
        del self.web.schedules["by hand"]
        self.go(150, 165)
        self.assertEqual((len(self.handed()), self.sent_to(A2)), (1, 1))
        self.assertNotIn("Filled by you: A2", str(self.mail))

    def test_after_it_was_told_a_deletion_by_hank_stands(self):
        self.go(135)
        self.assertEqual((len(self.handed()), self.statuses(A2)), (1, {A2: "hand"}))
        del self.web.schedules["by hand"]
        self.go(150, 165, 300)
        self.assertEqual((len(self.handed()), self.sent_to(A2)), (1, 0))

    def test_nothing_is_said_without_an_answer(self):
        real = self.web.blotato

        def blotato(method, path, query, body):
            if path == "/v2/schedules" and self.now >= SUNDAY + timedelta(minutes=135):
                raise TimeoutError
            return real(method, path, query, body)

        with patch.object(self.web, "blotato", blotato):
            self.go(135)
        self.assertEqual(self.handed(), [])
        self.go(150)
        self.assertEqual(len(self.handed()), 1)


class OwnPost(OneList):
    def test_a_slot_that_the_minis_own_post_took_is_not_called_hanks(self):
        """It was moved there from the week before, and closing that week deletes it."""
        self.approved()
        self.tick(at(6, 8))
        own = self.one(E7)
        self.move(own, at(7, 19, 30).isoformat())
        self.comment("/approve " + self.code(1), issue=2)
        self.mail.clear()
        self.tick(at(6, 10))
        told = next(m[2] for m in self.mail if m[1].startswith("Stay Eden · week of 2026-12-07 was handed"))
        self.assertIn("Already filled: E1 · Facebook Page · the Mini's own post E7 from the week of 2026-11-30 waits there", told)
        self.assertIn("Closing that week deletes it", told)
        self.assertNotIn("Filled by you", told)
        before = len(self.web.schedules)
        self.close(at(6, 11))
        self.assertNotIn(own, self.web.schedules)
        self.assertLess(len(self.web.schedules), before)


class OldAnswerText(OneList):
    def test_a_text_post_is_known_from_the_first_answers_after_it_was_sent(self):
        """One that does not show it yet loses nothing. A missing one does: test_known.IdNotSeen."""
        self.web.labels = {}
        self.tick()
        self.approve()
        hidden, real = [], self.web.blotato

        def blotato(method, path, query, body):
            answer = real(method, path, query, body)
            if (method, path) == ("GET", "/v2/schedules") and len(self.web.sent) == 2 and not hidden:
                hidden.append(path)
                return dict(items=[], count="0")
            return answer

        with patch.object(self.web, "blotato", blotato):
            self.go(15)
        self.assertEqual(len(hidden), 1)
        self.assertEqual({k: r["schedule"] for k, r in self.data["posts"].items()}, {k: self.one(k) for k in self.data["posts"]})
