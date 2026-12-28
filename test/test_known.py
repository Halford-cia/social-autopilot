"""A post is known by Blotato's own ID, a comment by its preview's code, an approval by being the newest."""

import json
from datetime import datetime, timedelta

from base import SUNDAY, Mini
from test_safety import CommandLine

from social.planner import CT
from social.workflow import post_body

A2 = "acacia/2026-12-01/facebook"


def at(day, hour, minute=0):
    return datetime(2026, 12, day, hour, minute, tzinfo=CT)


MONDAY = datetime(2026, 11, 30, 7, tzinfo=CT)


class Known(CommandLine):
    def one(self, key):
        """The calendar entry that is really this post, as only the simulated Blotato can tell."""
        return next(i for i, s in self.web.schedules.items() if s["sid"] == self.data["posts"][key]["id"])

    def move(self, i, when):
        self.web.schedules[i]["scheduledAt"] = when

    def drop(self, what, now=None):
        self.comment(f"/approve {self.code()} drop {what}")
        self.mail.clear()
        self.tick(now)
        return self.mail[-1][2] if self.mail else ""

    def text_week(self):
        """No Acacia photo is permitted, so Facebook and Google get text alone."""
        self.web.labels = {}
        self.approved()
        self.assertEqual(len(self.web.schedules), 28)
        self.tick(MONDAY)

    def words(self, i):
        return self.web.schedules[i]["draft"]["content"]["text"]


class MovedText(Known):
    def setUp(self):
        super().setUp()
        self.text_week()

    def test_every_post_gets_its_own_id_when_it_is_made(self):
        for key, row in self.data["posts"].items():
            self.assertEqual(row["schedule"], self.one(key))
        self.assertEqual(self.data["made"]["posts"], {})

    def test_two_posts_that_changed_places_are_not_mixed_up(self):
        tuesday, wednesday = self.one(A2), self.one("acacia/2026-12-02/facebook")
        self.move(tuesday, "2026-12-02T16:00:00Z")
        self.move(wednesday, "2026-12-01T18:15:00Z")
        self.tick(MONDAY + timedelta(hours=1))
        body = self.drop("A2-fb", MONDAY + timedelta(hours=2))
        self.assertNotIn(tuesday, self.web.schedules)
        self.assertIn(wednesday, self.web.schedules)
        self.assertIn("Deleted: 2026-12-01 · Facebook Page", body)
        self.assertIn("moved to Wed Dec 02, 10:00 AM CT", body)

    def test_a_moved_post_is_deleted_and_a_replacement_goes_out_once(self):
        tuesday = self.one(A2)
        words = self.words(tuesday)
        self.move(tuesday, "2026-12-01T22:00:00Z")
        self.assertIn("Deleted: ", self.drop("A2-fb"))
        self.assertEqual(self.cli("new-preview")[0], 0)
        self.tick()
        self.comment("/approve " + self.code(1), issue=2)
        self.tick()
        self.assertEqual([s["draft"]["content"]["text"] for s in self.web.schedules.values()
                          if s["draft"]["accountId"].startswith("acacia-facebook")].count(words), 1)

    def test_a_post_that_is_gone_deletes_nothing_else_and_keeps_its_slot(self):
        """Hank deleted Tuesday's post and put an announcement of his own in its place."""
        gone = self.web.schedules.pop(self.one(A2))
        for text in ("New announcement", gone["draft"]["content"]["text"]):  # even with the very same words
            with self.subTest(text=text):
                mine = json.loads(json.dumps(gone))
                mine["draft"]["content"]["text"] = text
                self.web.schedules["mine"] = dict(mine, sid="mine")
                self.web.status[gone["sid"]] = "in-progress"
                calls = len(self.web.calls)
                self.drop("A2-fb")
                self.assertIn("mine", self.web.schedules)
                self.assertNotIn("DELETE", {c[0] for c in self.web.calls[calls:]})
        self.assertIn("NOT SURE, so nothing was deleted", str(self.data["mailed"]))
        self.assertEqual(self.data["posts"][A2]["status"], "uncertain")
        self.cli("new-preview")
        self.tick()
        self.assertEqual(len(self.repo.titles), 1)  # nothing is offered again
        self.assertIn("UNKNOWN", self.mail[-1][2])

    def test_the_same_news_is_mailed_once(self):
        del self.web.schedules[self.one(A2)]
        self.web.status[self.data["posts"][A2]["id"]] = "in-progress"
        body = self.drop("A2-fb A3-fb")
        self.assertEqual((body.count("NOT SURE"), body.count("Deleted: ")), (1, 1))
        count = len(self.mail)
        for hours in (3, 4, 5):
            self.tick(MONDAY + timedelta(hours=hours))
        self.assertEqual(len(self.mail), count)

    def test_a_post_that_already_went_out_is_named(self):
        self.web.publish(self.one(A2))
        self.assertIn("ALREADY PUBLISHED, remove it on the platform: 2026-12-01 · Facebook Page", self.drop("A2-fb"))
        self.assertEqual(self.data["posts"][A2]["status"], "published")


class MovedPhoto(Known):
    def test_a_copy_hank_made_is_named_and_not_deleted(self):
        self.approved()
        self.tick(MONDAY)
        own = self.one(A2)
        self.web.schedules["copy"] = dict(self.web.schedules[own], scheduledAt="2026-12-04T18:00:00Z", sid="copy")
        self.move(own, "2026-12-01T22:00:00Z")
        body = self.drop("A2-fb")
        self.assertNotIn(own, self.web.schedules)
        self.assertIn("copy", self.web.schedules)
        self.assertRegex(body, "STILL WAITING, another post with the same photo.*Facebook Page · Fri Dec 04, 12:00 PM CT")
        self.assertEqual(len(self.web.schedules), 35)


class IdNotSeen(Known):
    """Blotato took the posts, and its calendar could not be read right after."""

    def setUp(self):
        super().setUp()
        self.web.labels = {}
        self.tick()
        self.comment("/approve " + self.code())
        real = self.web.blotato

        def blotato(method, path, query, body):
            if self.web.sent and self.blind and path == "/v2/schedules":
                raise TimeoutError
            return real(method, path, query, body)

        self.blind, self.web.blotato = True, blotato
        self.assertFalse(self.tick(SUNDAY + timedelta(minutes=15)))
        self.assertGreater(len(self.web.sent), 0)
        self.assertNotIn('"schedule":', json.dumps(self.data["posts"]))
        self.blind = False

    def test_the_next_cycle_finds_the_ids(self):
        self.tick()
        self.tick()
        self.assertEqual(len(self.web.schedules), 28)
        self.assertEqual({k: r["schedule"] for k, r in self.data["posts"].items()},
                         {k: self.one(k) for k in self.data["posts"]})

    def test_a_post_that_was_copied_or_moved_meanwhile_is_not_guessed(self):
        """Hank moved the post, and a copy may stand at the time the Mini sent. Neither is surely the one."""
        for copied in (True, False):
            with self.subTest(copied=copied):
                if not copied:
                    self.setUp()
                key = next(k for k in self.data["posts"] if k.startswith("eden/") and k.endswith("/facebook"))
                own = self.one(key)
                if copied:  # listed first, as it is the earlier one
                    copy = dict(self.web.schedules[own], sid="copy")
                    self.web.schedules = {"copy": copy} | self.web.schedules
                self.move(own, "2026-12-05T22:00:00Z")
                self.tick()
                number = "E" + str(datetime.fromisoformat(self.data["posts"][key]["due"]).weekday() + 1)
                self.assertIn("NOT SURE, so nothing was deleted", self.drop(number + "-fb"))
                self.assertLessEqual({own, "copy"} if copied else {own}, set(self.web.schedules))


class LostReply(Known):
    def test_it_is_known_if_it_arrived_and_not_if_hank_made_it_by_hand(self):
        self.web.labels = {}
        self.tick()
        self.comment("/approve " + self.code())
        real, lost = self.web.blotato, []

        def blotato(method, path, query, body):
            if (method, path) == ("POST", "/v2/posts") and len(lost) < 2:
                lost.append(path)
                if len(lost) == 2:  # Stay Eden's first post arrives, and only the answer is lost
                    real(method, path, query, body)
                raise TimeoutError
            return real(method, path, query, body)

        self.web.blotato = blotato
        self.tick()
        self.tick()
        unknown = {k: r for k, r in self.data["posts"].items() if r["status"] == "uncertain"}
        self.assertEqual(len(unknown), 2)
        self.assertEqual(sorted("schedule" in r for r in unknown.values()), [False, True])
        key = next(k for k, r in unknown.items() if "schedule" not in r)
        brand, _, platform = key.split("/")
        day = next(d for d in self.data["drafts"][f"{brand}/2026-11-30"]["batch"]["days"] if d["time"] == unknown[key]["due"])
        body = post_body(self.data["drafts"][f"{brand}/2026-11-30"]["batch"], day, platform,
                         unknown[key].get("media"))["post"]
        self.web.schedules["by hand"] = dict(draft=body, scheduledAt=day["time"], sid="by hand")
        self.tick()
        self.assertIn("NOT SURE", self.drop(day["id"]))
        self.assertIn("by hand", self.web.schedules)


class SameByHand(Known):
    def test_a_post_that_waited_before_the_mini_sent_is_never_taken_for_its_own(self):
        self.web.labels = {}
        self.tick()
        batch = self.data["drafts"]["acacia/2026-11-30"]["batch"]
        day = batch["days"][0]
        self.web.schedules["by hand"] = dict(draft=post_body(batch, day, day["platforms"][0], None)["post"],
                                             scheduledAt=day["time"], sid="by hand")
        self.comment("/approve " + self.code())
        real, lost = self.web.blotato, []

        def blotato(method, path, query, body):
            if (method, path) == ("POST", "/v2/posts") and not lost and body["post"]["accountId"].startswith("acacia"):
                lost.append(path)
                raise TimeoutError
            return real(method, path, query, body)

        self.web.blotato = blotato
        self.tick()
        self.tick()
        self.assertIn("NOT SURE", self.drop("A1"))
        self.assertIn("by hand", self.web.schedules)


class WrongWeek(Known):
    def setUp(self):
        super().setUp()
        self.approved()
        self.tick(at(6, 8))  # Sunday: this week's last posts still wait, and the next preview is open
        self.assertEqual(len(self.repo.titles), 2)
        self.mail.clear()

    def test_the_other_weeks_line_does_nothing_and_is_answered(self):
        before = set(self.web.schedules)
        for here, other in ((1, 1), (2, 0)):  # next week's line on this week's preview, and the other way round
            with self.subTest(issue=here):
                self.mail.clear()
                self.comment(f"/approve {self.code(other)} drop A7 E7", issue=here)
                for _ in range(3):
                    self.tick()
                self.assertEqual(set(self.web.schedules), before)
                self.assertEqual(self.data["previews"][1]["state"], "open")
                self.assertEqual([p["dropped"] for p in self.data["previews"]], [[], []])
                self.assertEqual(len(self.mail), 1)
                self.assertIn("did nothing", self.mail[0][1])
                self.assertIn(f"/issues/{other + 1}", self.mail[0][2])

    def test_it_does_not_undo_the_right_approval(self):
        self.comment("/approve " + self.code(1), issue=2)
        self.comment("/approve " + self.code(0) + " drop A1", issue=2)
        sent = len(self.web.sent)
        self.tick()
        self.assertEqual(len(self.web.sent), sent + 35)

    def test_a_mistyped_code_drops_nothing_and_sends_nothing(self):
        before = set(self.web.schedules)
        self.comment("/approve 000000000000 drop A7")
        self.comment("/approve drop A7")
        self.tick()
        self.assertEqual(set(self.web.schedules), before)
        self.assertIn("was not used", self.mail[-1][1])
        self.comment("/approve " + self.code(1), issue=2)
        self.comment("/approve 000000000000 drop A1", issue=2)  # a correction the Mini cannot place: it waits
        self.tick()
        self.assertEqual(set(self.web.schedules), before)


class Newest(Mini):
    """Google is not connected, so its seven posts wait after the approval."""

    def setUp(self):
        super().setUp()
        self.tick()
        self.name = self.web.names["acacia"].pop("googlebusiness")
        self.comment("/approve " + self.code())
        self.tick(SUNDAY + timedelta(hours=1))
        self.assertEqual(len(self.web.sent), 28)

    def back(self):
        self.web.names["acacia"]["googlebusiness"] = self.name
        self.tick()
        return len(self.web.to("googlebusiness"))

    def test_an_older_approval_never_comes_back(self):
        self.comment("/approve " + self.code() + " drop A2-gbp")
        self.tick()
        self.repo.comments[1].pop()
        self.mail.clear()
        self.tick()
        self.assertIn("the comment is gone, and an older one does not take its place", self.mail[-1][2])
        self.assertEqual(self.back(), 0)
        self.assertEqual(len([m for m in self.mail if "was not used" in m[1]]), 1)
        self.comment("/approve " + self.code())
        self.tick()
        self.assertEqual(len(self.web.to("googlebusiness")), 6)  # and A2 stays out

    def test_an_unreadable_correction_that_is_deleted_does_not_bring_it_back_either(self):
        self.comment("/approve " + self.code() + " drop A99")
        self.tick()
        self.repo.comments[1].pop()
        self.assertEqual(self.back(), 0)

    def test_an_approval_edited_into_something_else_is_gone(self):
        self.comment("/approve " + self.code() + " drop A2-gbp")
        self.tick()
        self.repo.comments[1][-1].update(body="never mind", edited=True)
        self.assertEqual(self.back(), 0)

    def test_a_deleted_older_line_changes_nothing(self):
        self.comment("/approve " + self.code() + " drop A2-gbp")
        self.tick()
        self.repo.comments[1].pop(0)
        self.assertEqual(self.back(), 6)

    def test_a_new_line_in_place_of_the_deleted_one_counts_at_once(self):
        self.repo.comments[1].clear()
        self.comment("/approve " + self.code() + " drop A3-gbp")
        self.assertEqual(self.back(), 6)


class PhotoTie(Known):
    def test_a_copy_is_still_withdrawn_after_the_slot_was_reopened(self):
        for command in (None, "remove"):
            with self.subTest(command=command):
                if command:
                    self.setUp()
                self.approved()
                self.tick(MONDAY)
                copy = json.loads(json.dumps(self.web.schedules[self.one(A2)]))
                copy["draft"]["target"] = {"targetType": "threads"}
                self.web.schedules["copy"] = dict(copy, scheduledAt="2026-12-03T17:00:00Z", sid="copy")
                self.tick(MONDAY + timedelta(hours=1))
                self.drop("A2")
                self.assertIn("copy", self.web.schedules)
                self.assertEqual(self.cli("new-preview")[0], 0)
                self.assertNotIn(A2, self.data["posts"])
                self.tick()
                if command:
                    code, text = self.cli("remove", "702")
                    self.assertEqual(code, 0)
                    self.assertIn("Thu Dec 03, 11:00 AM CT · threads · will be deleted", text)
                    self.assertIn("Deleted: 2026-12-01 · threads · CompanyCam job 702", text)
                else:
                    self.web.labels["702"] = []
                    self.tick()
                    self.assertIn("Deleted: 2026-12-01 · threads · CompanyCam job 702", str(self.mail))
                self.assertNotIn("copy", self.web.schedules)
