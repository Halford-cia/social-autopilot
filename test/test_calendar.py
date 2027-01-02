"""C403 and C425: Blotato's calendar can be slow, old or incomplete, and Hank moves, edits, copies and deletes posts in it."""

import json
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

from base import SUNDAY
from test_known import A2, MONDAY, Known, at

from social.sweep import OURS, UNKNOWN, Waiting, learn, owner, read
from social.workflow import post_body

OTHER = "https://storage.example.invalid/second.jpg"
E7, E6 = "eden/2026-12-06/facebook", "eden/2026-12-12/facebook"  # the same words and photo, one week apart


def copy(value):
    return json.loads(json.dumps(value))


class Calendar(Known):
    def screen(self, data, brand):
        """Each file is its own picture, also when it is read twice."""
        return b"\xff\xd8\xff " + brand.encode() + data

    def facts_only(self, model, system, prompt, tokens):
        return json.dumps([day["fact"] for day in json.loads(prompt)["days"]])

    def answers(self, change):
        """What the calendar answers: change(real answer, cursor)."""
        real = self.web.blotato

        def blotato(method, path, query, body):
            answer = real(method, path, query, body)
            return change(answer, query.get("cursor")) if (method, path) == ("GET", "/v2/schedules") else answer

        return patch.object(self.web, "blotato", blotato)

    def old_answers(self, schedules):
        rows = [dict(id=i, account=None, draft=s["draft"], scheduledAt=s["scheduledAt"]) for i, s in schedules.items()]
        return self.answers(lambda *_: dict(items=copy(rows), count=str(len(rows))))

    def by_hand(self, key=A2, name="by hand"):
        """Hank makes a post of the preview himself."""
        brand, date, platform = key.split("/")
        batch = self.data["drafts"][f"{brand}/2026-11-30"]["batch"]
        day = next(d for d in batch["days"] if d["time"].startswith(date))
        self.web.schedules[name] = dict(draft=post_body(batch, day, platform, OTHER if day["photo"] else None)["post"],
                                        scheduledAt=day["time"], sid=name)

    def sent_to(self, key):
        return sum(s["draft"]["accountId"] == f"acacia-{key.split('/')[2]}-accountId"
                   and datetime.fromisoformat(s["scheduledAt"]) == at(1, 12, 15) for s in self.web.schedules.values())


class Slow(Calendar):
    """Each page takes 30 seconds, so a whole hand-over takes longer than a check may wait."""

    def slowly(self, start, seconds, then=None, when=None):
        """One cycle. At `when` Hank does something. Returns the times of the sends."""
        sends, real = [], self.web.blotato

        def blotato(method, path, query, body):
            nonlocal then
            if (method, path) == ("GET", "/v2/schedules"):
                self.now += timedelta(seconds=seconds)
                if then and self.now >= when:
                    then, _ = None, then()
            if (method, path) == ("POST", "/v2/posts"):
                sends.append((self.now, datetime.fromisoformat(body["scheduledTime"])))
            return real(method, path, query, body)

        with patch.object(self.web, "blotato", blotato):
            self.tick(start)
        return sends

    def approve(self):
        self.tick(MONDAY - timedelta(hours=1))
        self.comment("/approve " + self.code())
        self.mail.clear()

    def test_a_withdrawal_during_the_hand_over_comes_first_and_the_rest_goes_on(self):
        self.approve()
        self.slowly(MONDAY, 30, lambda: self.web.labels.update({"701": []}), MONDAY + timedelta(minutes=12))
        self.assertLess(self.now, at(1, 8, 15) - timedelta(days=1))
        self.assertFalse([s for s in self.web.schedules.values() if datetime.fromisoformat(s["scheduledAt"])
                          == at(1, 8, 15) - timedelta(days=1)])
        self.assertEqual((len(self.web.sent), len(self.web.schedules), self.deleted(self.checks())), (35, 32, [3]))
        self.assertEqual(self.data["previews"][0]["state"], "done")

    def test_hank_hears_of_it_before_the_hand_over_ends(self):
        self.approve()
        with patch("social.mail.send_email", side_effect=lambda *_: self.mail.append((self.now, *_))):
            self.slowly(MONDAY, 30, lambda: self.web.labels.update({"701": []}), MONDAY + timedelta(minutes=12))
        told = next(m[0] for m in self.mail if "open Blotato's calendar" in m[2])
        self.assertLess(told, self.now - timedelta(minutes=5))

    def test_nothing_is_sent_after_the_issue_was_closed(self):
        self.approve()
        stop = MONDAY + timedelta(minutes=12)
        sends = self.slowly(MONDAY, 30, lambda: self.repo.by_hank.add(1), stop)
        self.assertTrue(sends and all(now < stop for now, _ in sends))
        self.assertEqual((self.web.schedules, self.deleted(self.checks())), ({}, [len(sends)]))

    def during_the_last_read(self, then):
        """The first Acacia photo was asked for and uploaded, and `then` happens while the calendar is read for its posts."""
        self.approve()
        done = []

        def change(answer, cursor):
            if not done and sum(c[2] == "/v2/media/uploads" for c in self.web.calls) == 8:  # after seven of Stay Eden
                done.append(then())
            return answer

        with self.answers(change):
            self.tick(MONDAY)
        self.assertEqual(len(done), 1)
        self.assertFalse([s for s in self.web.sent if s["scheduledTime"].startswith("2026-11-30T08:15")])

    def test_nothing_is_sent_for_a_photo_withdrawn_during_the_last_read(self):
        self.during_the_last_read(lambda: self.web.labels.update({"701": []}))
        self.assertEqual((set(self.statuses("acacia/2026-11-30").values()), len(self.web.sent)), ({"held"}, 32))

    def test_the_clock_is_read_after_the_calendar(self):
        self.during_the_last_read(lambda: setattr(self, "now", MONDAY + timedelta(minutes=71)))
        self.assertEqual((set(self.statuses("acacia/2026-11-30").values()), len(self.web.sent)), ({"missed"}, 32))


class Followed(Calendar):
    """A post is compared as it is now, and not as it was sent."""

    def changed(self, change):
        """Tuesday's post is moved or edited. Then a second one like it, a text-only one, and one like it was are added."""
        self.approved()
        own = self.one(A2)
        before = copy(self.web.schedules[own])
        if change == "moved":
            self.move(own, "2026-12-01T19:15:00Z")
        else:
            self.web.schedules[own]["draft"]["content"]["text"] += " Updated."
        self.tick(SUNDAY + timedelta(hours=1))
        twin, before["draft"]["content"]["mediaUrls"] = copy(self.web.schedules[own]), [OTHER]
        twin["draft"]["content"]["mediaUrls"] = [OTHER]
        text = copy(twin)
        text["draft"]["content"]["mediaUrls"] = []
        self.web.schedules |= {"twin": dict(twin, sid="twin"), "text": dict(text, sid="t"), "before": dict(before, sid="b")}
        self.tick(SUNDAY + timedelta(hours=2))

    def test_the_minis_own_goes_and_every_one_made_by_hand_stays(self):
        for change in ("moved", "edited"):
            for how in ("label", "remove", "close"):
                with self.subTest(change=change, how=how):
                    self.setUp()
                    self.changed(change)
                    own = self.one(A2)
                    if how == "label":
                        self.web.labels["702"] = []
                    if how == "remove":
                        self.cli("remove", "photo", "102")
                    self.close(MONDAY) if how == "close" else self.tick(MONDAY)
                    self.tick(MONDAY + timedelta(minutes=15))
                    kept = {"text", "before", "twin"}
                    self.assertEqual(kept, set(self.web.schedules) & (kept | {own}))
                    self.assertEqual(len(self.web.schedules), 3 if how == "close" else 35)


class OldAnswer(Calendar):
    def test_deleted_posts_that_show_again_do_not_count(self):
        """All 35 of a replacement were counted, and none went out."""
        self.approved()
        old = copy(self.web.schedules)
        self.close(SUNDAY + timedelta(hours=1))
        self.assertEqual(self.web.schedules, {})
        self.cli("new-preview")
        self.tick(SUNDAY + timedelta(hours=2))
        self.comment("/approve " + self.code(1), issue=2)
        self.mail.clear()
        with self.old_answers(old):
            self.tick(SUNDAY + timedelta(hours=3))
        self.assertEqual((len(self.web.sent), self.mail), (35, []))
        self.tick(SUNDAY + timedelta(hours=3, minutes=15))
        self.assertEqual((len(self.web.sent), len(self.web.schedules)), (70, 35))
        self.assertEqual(self.data["previews"][1]["state"], "done")

    def test_hank_hears_of_it_after_an_hour(self):
        self.approved()
        old = copy(self.web.schedules)
        self.close(SUNDAY + timedelta(hours=1))
        self.mail.clear()
        with self.old_answers(old):
            for minutes in (0, 15, 30, 45):
                self.tick(SUNDAY + timedelta(hours=2, minutes=minutes))
            self.assertEqual(self.mail, [])
            self.tick(SUNDAY + timedelta(hours=3))
            self.tick(SUNDAY + timedelta(hours=4))
        self.assertEqual([m[1] for m in self.mail], ["Stay Eden + Acacia Roofing · Blotato shows deleted posts again"])

    def test_one_that_really_came_back_is_deleted_again(self):
        self.approved()
        old = copy(self.web.schedules)
        self.close(SUNDAY + timedelta(hours=1))
        self.web.schedules |= {i: old[i] for i in list(old)[:2]}
        self.tick(SUNDAY + timedelta(hours=2))
        self.assertEqual(self.web.schedules, {})

    def filled(self):
        self.web.labels = {}
        self.tick()
        self.by_hand()
        self.tick(SUNDAY + timedelta(minutes=30))
        self.comment("/approve " + self.code())

    def test_his_own_post_that_one_answer_does_not_show_is_not_sent_again(self):
        self.filled()
        with self.old_answers({}):
            self.tick(SUNDAY + timedelta(hours=1))
        self.assertEqual(len(self.web.sent), 27)
        for minutes in (15, 30, 75):
            self.tick(SUNDAY + timedelta(hours=1, minutes=minutes))
        self.assertEqual((len(self.web.sent), self.sent_to(A2), self.statuses(A2)), (27, 1, {A2: "hand"}))
        self.assertEqual(self.data["previews"][0]["state"], "done")

    def test_one_he_deleted_before_the_approval_does_not_count(self):
        self.filled()
        old = copy(self.web.schedules)
        del self.web.schedules["by hand"]
        with self.old_answers(old):
            self.tick(SUNDAY + timedelta(hours=1))
        self.assertNotIn("Acacia Roofing: 14 posts", str(self.mail))
        for minutes in (15, 30, 80):
            self.tick(SUNDAY + timedelta(hours=1, minutes=minutes))
        self.assertEqual((len(self.web.sent), self.sent_to(A2)), (28, 1))
        self.assertIn("Acacia Roofing: 14 posts were handed to Blotato.", str(self.mail))

    def test_one_that_stays_unclear_until_its_time_is_named(self):
        self.filled()
        self.tick(at(1, 11, 50))
        self.assertEqual(self.statuses(A2), {})
        del self.web.schedules["by hand"]
        for minute in (0, 15):
            self.tick(at(1, 12, minute))
        self.assertIn("Not scheduled: A2 · Facebook Page · another post with its words or photo is or was", str(self.mail))

    def test_one_he_deletes_after_the_hand_over_stays_deleted(self):
        self.approved()
        del self.web.schedules[self.one(A2)]
        for hour in (1, 3, 9):
            self.tick(SUNDAY + timedelta(hours=hour))
        self.assertEqual((len(self.web.sent), self.sent_to(A2)), (35, 0))

    def test_closing_leaves_it_to_hank_at_once(self):
        self.filled()
        self.tick(SUNDAY + timedelta(hours=1))
        self.assertEqual(self.statuses(A2), {})  # not sure yet
        self.assertEqual((self.deleted(self.close()), len(self.web.schedules)), ([14], 14))  # his, and 13 text posts
        self.assertIn("by hand", self.web.schedules)

    def test_one_without_the_photo_is_neither_sent_again_nor_deleted(self):
        self.tick()
        self.by_hand()
        self.web.schedules["by hand"]["draft"]["content"]["mediaUrls"] = []
        self.comment("/approve " + self.code())
        for minutes in (15, 75):
            self.tick(SUNDAY + timedelta(minutes=minutes))
        self.assertEqual(len(self.web.sent), 34)
        self.assertIn("Filled by you: A2 · Facebook Page · a post is there already", str(self.mail))
        self.close()
        self.assertEqual(set(self.web.schedules), {"by hand"})


class Repeat(Calendar):
    """Sunday's post is moved into the next week, whose preview has the same words and photo on Saturday."""

    def setUp(self):
        super().setUp()
        self.enterContext(patch("base.DemoWriter.generate", self.facts_only))

    def moved(self):
        self.approved()
        self.tick(at(6, 8))
        self.sid = self.one(E7)
        self.before = copy(self.web.schedules)
        self.move(self.sid, "2026-12-07T23:30:00Z")
        self.comment("/approve " + self.code(1), issue=2)

    def test_the_first_read_failed(self):
        self.moved()
        reads = []

        def once(answer, cursor):
            reads.append(cursor)
            if len(reads) == 1:
                raise TimeoutError
            return answer

        with self.answers(once):
            self.assertFalse(self.tick(at(6, 12)))
        self.assertEqual((len(self.web.sent), self.statuses(E6)), (69, {E6: "held"}))

    def test_blotato_gave_it_another_id(self):
        for photo in (True, False):
            with self.subTest(photo=photo):
                self.setUp()
                if not photo:
                    self.eden_file = None
                self.moved()
                self.web.schedules["new id"] = self.web.schedules.pop(self.sid)
                self.tick(at(6, 12))
                if not photo:  # only its words tell, so it counts after an hour
                    self.assertEqual(self.statuses(E6), {})
                    self.tick(at(6, 13))
                self.assertEqual(self.statuses(E6), {E6: "held"})

    def test_one_old_answer_does_not_hide_the_move(self):
        self.moved()
        self.tick_only_reading(at(6, 11))
        with self.old_answers(self.before):
            self.tick(at(6, 11, 15))
        self.assertNotIn(E6, self.data["posts"])
        self.tick(at(6, 11, 30))
        self.assertEqual(self.statuses(E6), {E6: "held"})

    def tick_only_reading(self, now):
        with patch.object(self.repo, "read", side_effect=RuntimeError("GitHub operation failed")):
            self.tick(now)

    def test_one_that_hank_deleted_does_not_count(self):
        self.moved()
        self.tick_only_reading(at(6, 10))
        del self.web.schedules[self.sid]
        self.tick(at(6, 12))
        self.assertNotIn(E6, self.data["posts"])  # this answer alone could be old
        self.assertEqual(self.data["previews"][1]["state"], "approved")
        self.tick(at(6, 13))
        self.assertEqual((self.statuses(E6), len(self.web.sent)), ({E6: "scheduled"}, 70))

    def test_one_that_went_out_counts_whatever_an_old_answer_shows_later(self):
        self.moved()
        self.repo.comments.clear()
        self.move(self.sid, "2026-12-07T15:30:00Z")
        self.tick(at(7, 9))
        self.web.publish(self.sid)
        self.tick(at(7, 10))
        with self.old_answers(self.before):
            self.tick(at(7, 11))
        self.comment("/approve " + self.code(1), issue=2)
        self.tick(at(7, 12))
        self.assertEqual(self.statuses(E6), {E6: "held"})


class SamePicture(Calendar):
    def test_taking_one_number_out_takes_the_other_out(self):
        for when in ("open", "scheduled"):
            with self.subTest(when=when):
                self.setUp()
                self.approved()
                self.assertEqual(self.data["previews"][0]["photos"]["A1"]["photo"], "companycam/101")
                self.web.new_photo(108)  # the same file again, under another number and a permitted job
                self.web.photos["108"]["uris"] = self.web.photos["101"]["uris"]
                for i in [i for i, s in self.web.schedules.items() if s["scheduledAt"] < "2026-12-06"]:
                    self.web.publish(i)
                self.tick(at(6, 8))
                self.assertEqual(self.data["previews"][1]["photos"]["A1"]["photo"], "companycam/108")
                self.comment("/approve " + self.code(1), issue=2)
                if when == "scheduled":
                    self.tick()
                    self.assertEqual(self.statuses("acacia/2026-12-07")["acacia/2026-12-07/facebook"], "scheduled")
                self.assertEqual(self.cli("remove", self.code(), "A1")[0], 0)
                self.tick()
                urls = [u for s in self.web.schedules.values() for u in s["draft"]["content"]["mediaUrls"]]
                pictures = [self.web.uploaded[int(u.rsplit("/", 1)[1].split(".")[0]) - 1] for u in urls]
                self.assertNotIn(self.screen(b"original /101.jpg", "acacia"), pictures)
                self.assertEqual(len([s for s in self.web.schedules.values() if s["scheduledAt"] > "2026-12-07T06"]), 32)


class Unfinished(Calendar):
    def no_details(self, answer, cursor):
        for row in answer["items"]:
            if row["id"] == "by hand":
                row["draft"] = None
        return answer

    def cut_short(self, answer, cursor):
        answer.pop("cursor", None)
        return answer

    def test_nothing_is_sent_on_such_an_answer(self):
        for change in (self.no_details, self.cut_short):
            with self.subTest(change=change.__name__):
                self.setUp()
                self.web.labels = {}
                self.tick()
                for n in range(4):
                    self.web.schedules[f"office {n}"] = dict(sid=f"o{n}", scheduledAt=at(3, 8 + n).isoformat(), draft=dict(
                        accountId="other", target=dict(targetType="threads"), content=dict(text=f"Office {n}")))
                self.by_hand()
                self.comment("/approve " + self.code())
                with self.answers(change):
                    self.assertFalse(self.tick(SUNDAY + timedelta(minutes=15)))
                self.assertEqual(self.web.sent, [])
                self.tick(SUNDAY + timedelta(minutes=30))
                self.assertEqual((len(self.web.sent), self.sent_to(A2)), (27, 1))

    def test_what_it_shows_is_still_taken_down(self):
        for how in ("label", "close"):
            with self.subTest(how=how):
                self.setUp()
                self.approved()
                self.by_hand()
                self.web.labels["701"] = []
                first = self.of_photo("701")
                if how == "close":
                    self.repo.by_hank.add(1)
                with self.answers(self.no_details):
                    self.assertFalse(self.tick(MONDAY))
                self.assertFalse(first & set(self.web.schedules))
                self.assertEqual(len(self.web.schedules), 1 if how == "close" else 33)
                self.assertEqual(self.data["posts"].get(A2, {}).get("status"), "scheduled")  # nothing else is concluded
                self.tick(MONDAY + timedelta(minutes=15))
                self.assertEqual(len(self.web.schedules), 1 if how == "close" else 33)
                self.assertIn("by hand", self.web.schedules)

    def of_photo(self, job):
        media = {row["media"] for row in self.data["posts"].values() if row["project"] == job}
        return {i for i, s in self.web.schedules.items() if media & set(s["draft"]["content"]["mediaUrls"])}


class ByHand(Calendar):
    """Hank fills Tuesday's Facebook slot himself. His post is compared afresh at every reading and is never the Mini's."""

    def setUp(self):
        super().setUp()
        self.tick()
        self.by_hand()
        self.own = self.web.schedules["by hand"]["draft"]["content"]
        self.hour(0.5)
        self.assertIn("by hand", str(self.data["shown"]))

    def hour(self, hours):
        self.tick(SUNDAY + timedelta(hours=hours))

    def approve(self):
        self.comment("/approve " + self.code())

    def test_a_withdrawn_photo_is_named_at_every_stage(self):
        for stage in ("before the approval", "waiting", "counted", "new preview"):
            with self.subTest(stage=stage):
                self.setUp()
                if stage in ("waiting", "counted"):
                    self.approve()
                    self.hour(1)
                if stage == "counted":
                    self.hour(2)
                    self.assertEqual(self.statuses(A2), {A2: "hand"})
                if stage == "new preview":
                    self.cli("new-preview")
                self.web.labels["702"] = []
                self.hour(3)
                self.assertIn("by hand", self.web.schedules)
                first = next(m for m in self.mail if m[1].endswith("open Blotato's calendar now"))
                whole = self.checks()[-1]
                self.assertEqual(first[1], "1 post still waits · Stay Eden + Acacia Roofing · open Blotato's calendar now")
                for text in (first[2], whole):
                    self.assertTrue(text.startswith("These posts were made by hand"))
                    self.assertIn("  A2 · Tue Dec 01, 12:15 PM CT · Acacia Roofing · Facebook Page", text.split("Deleted ")[0])
                self.assertIn("CompanyCam photo 102 from job 702", whole)

    def test_closing_the_week_names_it_if_it_is_still_in_the_slot(self):
        for change in (None, "words", "photo", "time"):
            with self.subTest(change=change):
                self.setUp()
                self.approve()
                self.hour(1)
                self.hour(2)
                if change == "words":
                    self.own["text"] = "Our office is closed on Tuesday."
                elif change == "photo":
                    self.own["mediaUrls"] = []
                elif change == "time":
                    self.move("by hand", "2026-12-01T18:16:00Z")
                told = self.close(SUNDAY + timedelta(hours=3))
                self.assertEqual(set(self.web.schedules), {"by hand"})
                self.assertIn("  A2 · Tue Dec 01, ", told[0].split("Deleted ")[0])  # its time or its words are still the slot's

    def test_any_post_at_that_time_fills_the_slot_and_elsewhere_only_its_words_do(self):
        self.own.update(text="Our office is closed on Tuesday.", mediaUrls=[])
        self.approve()
        for hours in (1, 1.5, 2):
            self.hour(hours)
        self.assertEqual((self.statuses(A2), len(self.web.sent)), ({A2: "hand"}, 34))
        self.setUp()
        self.own.update(text="Our office is closed on Tuesday.", mediaUrls=[])
        self.move("by hand", "2026-12-01T18:16:00Z")
        self.approve()
        for hours in (1, 1.5, 2):
            self.hour(hours)
        self.assertEqual((self.statuses(A2), len(self.web.sent)), ({A2: "scheduled"}, 35))
        self.close()
        self.assertEqual(set(self.web.schedules), {"by hand"})

    def test_one_that_was_moved_and_went_out_is_not_sent_again(self):
        self.approve()
        self.tick(MONDAY + timedelta(minutes=60))
        self.move("by hand", "2026-11-30T14:30:00Z")
        self.tick(MONDAY + timedelta(minutes=75))
        self.web.publish("by hand")
        for minutes in (91, 150, 240):
            self.tick(MONDAY + timedelta(minutes=minutes))
            self.assertEqual((self.statuses(A2), len(self.web.sent)), ({A2: "held"}, 34))
        self.assertIn("Not scheduled: A2 · Facebook Page · another post with its words", str(self.mail))

    def test_a_withdrawal_meanwhile_does_not_hold_back_the_email(self):
        self.approve()
        self.hour(1)
        self.web.labels["702"] = []
        self.hour(1.25)
        self.assertIn("A2 · Tue Dec 01", self.checks()[0].split("Deleted ")[0])
        self.hour(2)
        self.assertEqual(self.data["previews"][0]["state"], "done")
        self.assertIn("Acacia Roofing · week of 2026-11-30 was handed to Blotato", self.subjects())

    def test_the_hour_starts_again_when_it_shows_again(self):
        self.approve()
        self.hour(1)
        post = self.web.schedules.pop("by hand")
        self.hour(1.5)
        with self.old_answers(copy(self.web.schedules) | {"by hand": post}):
            self.hour(2.25)  # more than an hour after the first time
        self.assertEqual(self.statuses(A2), {})
        for hours in (2.5, 3, 3.75):
            self.hour(hours)
        self.assertEqual((self.statuses(A2), self.sent_to(A2)), ({A2: "scheduled"}, 1))

    def test_two_in_one_slot_are_both_named_and_both_stay(self):
        self.setUp()
        del self.data["shown"]  # the Mini never saw it, and the calendar hides it now
        self.save()
        self.approve()
        with self.old_answers({}):
            self.hour(1)
        for hours in (1.25, 1.5):
            self.hour(hours)
        told = [m for m in self.mail if m[1] == "Acacia Roofing · A2 · Facebook Page has more than one post"]
        self.assertEqual((len(told), told[0][2].count("Tue Dec 01, 12:15 PM CT"), self.sent_to(A2)), (1, 2, 2))
        self.assertNotEqual(self.data["posts"][A2]["schedule"], "by hand")

    def test_a_text_post_is_never_proved_and_each_one_it_can_be_is_remembered(self):
        row = dict(to="page", time="2026-12-01T18:15:00+00:00", text="Words", status="scheduled")
        posts = [Waiting(i, "facebook", "page", row["time"], set(), "Words") for i in ("one", "two")]
        for count in (1, 2):
            data = dict(self.data, posts={A2: dict(row)}, shown={})
            learn(data, posts[:count], SUNDAY)
            self.assertEqual((data["posts"][A2].get("schedule"), data["posts"][A2]["like"]), (None, ["one", "two"][:count]))
            changed = posts[0]._replace(time="2026-12-03T18:15:00+00:00", text="Others")
            self.assertEqual(owner(data, changed)[0], UNKNOWN)

    def test_a_proved_id_counts_whatever_is_changed_and_a_copy_only_with_the_address(self):
        self.approve()
        self.hour(1)
        row = self.data["posts"][A2.replace("facebook", "instagram")]
        for i, urls, mine in ((row["schedule"], set(), True), (row["schedule"], {OTHER}, True), ("copy", {row["media"]}, True),
                              ("copy", {OTHER}, False)):
            post = Waiting(i, "instagram", "elsewhere", at(3, 9).isoformat(), urls, "Others")
            self.assertEqual(owner(self.data, post)[0] is OURS, mine)

    def test_a_new_preview_offers_the_slot_again(self):
        self.approve()
        for hours in (1, 2):
            self.hour(hours)
        self.assertEqual(self.statuses(A2), {A2: "hand"})
        self.cli("new-preview")
        self.assertEqual(self.statuses(A2), {})

    def test_one_that_is_found_just_before_its_time_is_named_as_his(self):
        self.approve()
        self.tick(at(1, 12, 11))
        self.assertEqual(self.statuses(A2), {A2: "hand"})


class HandOver(Calendar):
    def test_a_photo_withdrawn_between_two_sends_comes_down_in_the_same_cycle(self):
        self.tick()
        self.comment("/approve " + self.code())
        real, sent = self.web.blotato, []

        def blotato(method, path, *more):
            answer = real(method, path, *more)
            if method == "POST" and len(self.web.sent) > len(sent):
                sent.append(path)
                if self.sent_on_tuesday():
                    self.web.labels["702"] = []
            return answer

        with patch.object(self.web, "blotato", blotato):
            self.tick()
        self.assertEqual((self.sent_on_tuesday(), self.web.labels["702"]), ([], []))

    def test_a_delete_whose_answer_is_lost_counts_and_the_week_can_be_sent_again(self):
        self.approved()
        real, lost = self.web.blotato, set()

        def blotato(method, path, *more):
            answer = real(method, path, *more)
            if method == "DELETE" and path not in lost:
                lost.add(path)
                raise TimeoutError
            return answer

        with patch.object(self.web, "blotato", blotato):
            self.assertEqual((self.deleted(self.close()), len(lost), self.web.schedules), ([35], 35, {}))
        self.assertEqual(self.data["posts"], {})

    def test_one_deleted_while_the_pages_came_in_is_not_learned_again(self):
        post = Waiting("one", "facebook", "page", "2026-12-01T18:15:00+00:00", set(), "Words")
        store = SimpleNamespace(data=dict(posts={}, drafts={}, ties={}, shown={}, erased={}, doubt=[], conflict="", refused={}), save=lambda: None)

        def waiting(_):
            store.data["erased"]["one"] = post.time
            return [post]

        with patch("social.sweep.waiting", waiting):
            self.assertEqual((read(store, None, lambda: SUNDAY), store.data["shown"], store.data["conflict"]), ([], {}, ""))

    def sent_on_tuesday(self):
        return [s for s in self.web.schedules.values() if datetime.fromisoformat(s["scheduledAt"]) == at(1, 12, 15)
                and s["draft"]["accountId"].startswith("acacia")]


class LastHour(Calendar):
    """Posts that are due soon come first, and one whose photo nobody could check in time does not go out."""

    def setUp(self):
        super().setUp()
        self.approved()
        self.tick(MONDAY - timedelta(hours=1))
        self.mail.clear()

    def first(self):
        return [s for s in self.web.schedules.values() if s["scheduledAt"].startswith("2026-11-30T14:15")]

    def test_no_answer_takes_down_only_what_is_due_within_the_hour(self):
        self.web.fail["GET", "/v2/projects"] = 503
        self.tick(MONDAY)
        self.assertEqual(len(self.web.schedules), 35)  # 75 minutes are left
        self.tick(MONDAY + timedelta(minutes=20))
        self.assertEqual((self.first(), len(self.web.schedules)), ([], 32))
        self.assertIn("Mon Nov 30, 08:15 AM CT · CompanyCam photo 101 from job 701", self.checks()[0])
        self.assertIn("make them by hand", self.checks()[0])
        self.assertEqual(set(self.statuses("acacia/2026-11-30").values()), {"held"})

    def test_one_missing_answer_is_asked_again_at_once(self):
        real, failed = self.web.companycam, []

        def companycam(method, path, *more):
            if "/701/" in path and not failed:
                failed.append(path)
                raise TimeoutError
            return real(method, path, *more)

        with patch.object(self.web, "companycam", companycam):
            self.assertTrue(self.tick(MONDAY + timedelta(minutes=20)))
        self.assertEqual((len(self.first()), failed), (3, ["/v2/projects/701/labels"]))

    def test_it_is_deleted_before_the_calendar_or_another_photo_is_read(self):
        self.web.labels["701"] = []
        self.web.calls.clear()
        self.tick(MONDAY + timedelta(minutes=20))
        calls = [(method, path) for method, _, path in self.web.calls]
        self.assertEqual([method for method, _ in calls[:4]], ["GET", "DELETE", "DELETE", "DELETE"])
        self.assertEqual(calls[0][1], "/v2/projects/701/labels")

    def test_a_slow_calendar_or_companycam_does_not_hide_a_withdrawal_or_a_closing(self):
        for slow in ("blotato", "companycam"):
            for how in ("label", "close"):
                with self.subTest(slow=slow, how=how):
                    self.setUp()
                    real, gone = getattr(self.web, slow), []

                    def service(method, path, *more, real=real, gone=gone, how=how):
                        if method == "GET":
                            self.now += timedelta(seconds=200)
                            if self.now >= MONDAY + timedelta(minutes=23):
                                self.repo.by_hank.add(1) if how == "close" else self.web.labels.update({"701": []})
                        if not self.first() and not gone:
                            gone.append(self.now)
                        return real(method, path, *more)

                    with patch.object(self.web, slow, service):
                        self.tick(MONDAY + timedelta(minutes=16))
                    self.assertEqual(self.first(), [])
                    self.assertLess(gone[0] if gone else self.now, MONDAY + timedelta(minutes=45))
