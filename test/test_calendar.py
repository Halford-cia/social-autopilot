"""C403: Blotato's calendar can be slow, old or incomplete, and Hank moves, edits, copies and deletes posts in it."""

import json
from datetime import datetime, timedelta
from unittest.mock import patch

from base import SUNDAY
from test_known import A2, MONDAY, Known, at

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

    def test_the_second_one_goes_and_the_others_stay(self):
        for change in ("moved", "edited"):
            for how in ("label", "remove", "close"):
                with self.subTest(change=change, how=how):
                    self.setUp()
                    self.changed(change)
                    self.web.fail["DELETE", "/v2/schedules/twin"] = 503
                    if how == "label":
                        self.web.labels["702"] = []
                    if how == "remove":
                        self.cli("remove", "photo", "102")
                    self.close(MONDAY) if how == "close" else self.tick(MONDAY)
                    self.assertIn("twin", self.web.schedules)  # the original is gone, and this one is still known
                    self.web.fail.clear()
                    self.tick(MONDAY + timedelta(minutes=15))
                    kept = {"text", "before"}
                    self.assertEqual(kept, set(self.web.schedules) & (kept | {"twin"}))
                    self.assertEqual(len(self.web.schedules), 2 if how == "close" else 34)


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
        self.assertEqual((len(self.web.sent), self.sent_to(A2), self.data["posts"][A2]["schedule"]), (27, 1, "by hand"))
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
        self.assertEqual(self.statuses(A2), {A2: "uncertain"})
        del self.web.schedules["by hand"]
        for minute in (0, 15):
            self.tick(at(1, 12, minute))
        self.assertIn("Not scheduled: A2 · Facebook Page · a post with its account, time and words was in", str(self.mail))

    def test_one_he_deletes_after_the_hand_over_stays_deleted(self):
        self.approved()
        del self.web.schedules[self.one(A2)]
        for hour in (1, 3, 9):
            self.tick(SUNDAY + timedelta(hours=hour))
        self.assertEqual((len(self.web.sent), self.sent_to(A2)), (35, 0))

    def test_closing_takes_it_down_at_once(self):
        self.filled()
        self.tick(SUNDAY + timedelta(hours=1))
        self.assertEqual(self.statuses(A2), {A2: "uncertain"})  # not sure yet
        self.assertEqual((self.deleted(self.close()), self.web.schedules), ([28], {}))

    def test_one_without_the_photo_is_neither_sent_again_nor_deleted(self):
        self.tick()
        self.by_hand()
        self.web.schedules["by hand"]["draft"]["content"]["mediaUrls"] = []
        self.comment("/approve " + self.code())
        self.tick(SUNDAY + timedelta(minutes=15))
        self.assertEqual(len(self.web.sent), 34)
        self.assertIn("Not scheduled: A2 · Facebook Page · a post with its words waits there then", str(self.mail))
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
                self.assertEqual(len(self.web.schedules), 0 if how == "close" else 33)

    def of_photo(self, job):
        media = {row["media"] for row in self.data["posts"].values() if row["project"] == job}
        return {i for i, s in self.web.schedules.items() if media & set(s["draft"]["content"]["mediaUrls"])}
