"""Closing the issue takes the week down, and a post is known by Blotato's own ID only."""

import json
from datetime import datetime, timedelta
from unittest.mock import patch

from base import SUNDAY
from test_safety import CommandLine

from social.planner import CT
from social.workflow import post_body

A2 = "acacia/2026-12-01/facebook"
E2 = "eden/2026-12-01/facebook"  # at the same time as A2


def at(day, hour, minute=0):
    return datetime(2026, 12, day, hour, minute, tzinfo=CT)


MONDAY = datetime(2026, 11, 30, 7, tzinfo=CT)


class Known(CommandLine):
    def one(self, key):
        """The calendar entry that is really this post, as only the simulated Blotato can tell."""
        return next(i for i, s in self.web.schedules.items() if s["sid"] == self.data["posts"][key]["id"])

    def move(self, i, when):
        self.web.schedules[i]["scheduledAt"] = when

    def close(self, now=None, issue=1):
        """Hank closes the issue. Returns the messages about it."""
        self.repo.by_hank.add(issue)
        return self.told(now)

    def told(self, now=None):
        self.mail.clear()
        self.tick(now)
        return self.checks()

    def deleted(self, messages):
        """How many posts the messages say were deleted."""
        return [int(m.split()[1]) for m in messages]

    def text_week(self):
        """No Acacia photo is permitted, so Facebook and Google get text alone."""
        self.web.labels = {}
        self.approved()
        self.assertEqual(len(self.web.schedules), 28)
        self.tick(MONDAY)

    def words(self, i):
        return self.web.schedules[i]["draft"]["content"]["text"]


class Closed(Known):
    def setUp(self):
        super().setUp()
        self.approved()
        self.tick(MONDAY)

    def test_every_waiting_post_comes_down_and_one_message_says_to_look(self):
        public = [i for i in self.web.schedules if self.web.schedules[i]["scheduledAt"].startswith("2026-11-30T14")]
        for i in public:
            self.web.publish(i)
        told = self.close(MONDAY + timedelta(hours=3))
        self.assertEqual((self.web.schedules, self.deleted(told), len(self.mail)), ({}, [32], 1))
        self.assertIn(f"The issue for the week of 2026-11-30 · {self.code()} was closed", told[0])
        self.assertEqual(self.repo.closed, {1})
        for hours in (4, 30):
            self.assertEqual(self.told(MONDAY + timedelta(hours=hours)), [])
        self.assertEqual(len(self.web.sent), 35)

    def test_a_post_moved_past_the_end_of_the_week_still_comes_down(self):
        """C354: Sunday's post was moved from 7:30 to 10:30 PM, and at 8 PM it is the only one left."""
        last = self.one("eden/2026-12-06/facebook")
        self.move(last, "2026-12-07T04:30:00Z")
        for i in list(self.web.schedules):
            if i != last:
                self.web.publish(i)
        self.tick(at(6, 20))
        self.tick(at(6, 20, 15))
        self.assertEqual(self.data["previews"][0]["state"], "done")
        self.assertEqual((self.deleted(self.close(at(6, 20, 30))), self.web.schedules), ([1], {}))

    def test_a_finished_week_can_be_closed_without_any_news(self):
        for i in list(self.web.schedules):
            self.web.publish(i)
        self.tick(at(7, 0, 5))
        self.assertEqual((self.data["previews"][0]["state"], self.repo.closed), ("over", {1}))  # by the Mini
        self.assertEqual(self.close(at(7, 1)), [])

    def test_a_refused_delete_is_listed_tried_again_and_repeated_the_next_day(self):
        eden = self.one(E2)
        self.web.fail["DELETE", "/v2/schedules/" + eden] = 503
        told = self.close()
        self.assertEqual((set(self.web.schedules), self.deleted(told)), ({eden}, [34]))
        self.assertEqual(told[0].count(" CT · "), 1)
        self.assertIn("  Tue Dec 01, 12:15 PM CT · Stay Eden · Facebook Page · photo · ", told[0])
        self.assertEqual(self.told(), [])  # the same news is not repeated
        next_day = self.told(at(1, 1))
        self.assertEqual((self.deleted(next_day), f"{self.code()} was closed" in next_day[0]), ([0], True))
        self.web.fail.clear()
        self.assertEqual(self.deleted(self.told()), [1])
        self.assertEqual((self.web.schedules, self.repo.closed), ({}, {1}))

    def test_a_post_that_blotato_still_shows_after_the_delete_is_not_counted(self):
        kept, real = self.one(A2), self.web.blotato

        def blotato(method, path, query, body):
            return b"" if method == "DELETE" and path.endswith("/" + kept) else real(method, path, query, body)

        self.web.blotato = blotato
        told = self.close()
        self.assertEqual((self.deleted(told), told[0].count(" CT · "), self.repo.closed), ([34], 1, set()))
        self.assertIn(A2, self.data["posts"])  # its slot is not offered again

    def test_blotato_is_down_while_the_week_is_closed(self):
        self.web.fail["GET", "/v2/schedules"] = 503
        self.assertEqual(self.close(), ["The Mini could not finish. Open Blotato's calendar and check both brands."])
        self.web.fail.clear()
        real, reads = self.web.blotato, []

        def blotato(method, path, query, body):
            reads.extend([1] if method == "DELETE" else [])
            if reads and (method, path) == ("GET", "/v2/schedules"):
                raise TimeoutError  # gone again right after the deletes
            return real(method, path, query, body)

        self.web.blotato = blotato
        self.assertEqual(self.told(), [])
        self.assertEqual(self.web.schedules, {})
        self.web.blotato = real
        self.assertEqual(self.deleted(self.told()), [35])

    def test_another_version_goes_out_once(self):
        """Closed and asked for again in one visit, before the Mini saw either."""
        for closed_first in (True, False):
            with self.subTest(closed_first=closed_first):
                if not closed_first:
                    self.setUp()
                self.repo.by_hank.add(1)
                if not closed_first:
                    self.tick()
                self.assertEqual(self.cli("new-preview")[0], 0)
                told = self.told()
                self.assertEqual(self.web.schedules, {})
                if closed_first:
                    self.assertEqual(self.deleted(told), [35])
                self.assertNotIn("already handed", self.repo.bodies[2])
                self.comment(f"/approve {self.code(1)} drop A2", issue=2)
                self.tick()
                slots = [(s["draft"]["accountId"], s["scheduledAt"]) for s in self.web.schedules.values()]
                self.assertEqual((len(slots), len(set(slots))), (32, 32))

    def test_the_new_preview_waits_until_the_old_posts_are_gone(self):
        self.web.fail["DELETE", "/v2/schedules/" + self.one(A2)] = 503
        self.repo.by_hank.add(1)
        self.cli("new-preview")
        self.tick()
        self.assertEqual(len(self.repo.titles), 1)
        self.web.fail.clear()
        self.tick()
        self.assertEqual(len(self.repo.titles), 2)
        self.assertNotIn("already handed", self.repo.bodies[2])

    def test_an_issue_the_mini_closed_itself_takes_nothing_down(self):
        self.hold(A2)
        self.cli("new-preview")
        real = self.repo.close

        def close(number):
            real(number)
            raise RuntimeError("GitHub operation failed")  # it worked, and only the answer is lost

        with patch.object(self.repo, "close", close):
            self.assertFalse(self.tick())
        self.tick()
        self.tick()
        self.assertEqual((len(self.web.schedules), len(self.repo.titles)), (34, 2))

    def test_an_unclear_answer_from_github_takes_nothing_down(self):
        with patch.object(self.repo, "read", side_effect=RuntimeError("GitHub operation failed")):
            self.assertFalse(self.tick())
        self.assertEqual((len(self.web.schedules), self.data["previews"][0]["state"]), (35, "done"))


class OneIssue(Known):
    """C369: exactly one issue is open while posts wait, and closing it stops everything, whatever preview it came from."""

    def closing_stops_all(self, issue, count, now=MONDAY):
        self.assertEqual(self.repo.open(), [issue])
        told = self.close(now, issue)
        self.assertEqual(self.web.schedules, {})
        self.assertEqual(self.deleted(told), [count])
        self.assertEqual(self.repo.open(), [])

    def replaced(self, issue=None):
        self.assertEqual(self.cli("new-preview")[0], 0)
        self.tick(self.now + timedelta(hours=1))
        if issue:
            self.comment("/approve " + self.code(issue - 1), issue=issue)
            self.tick()

    def test_a_replacement_with_one_brand_stops_both(self):
        self.approved(" drop A2")
        self.replaced(2)
        self.assertEqual(self.data["previews"][1]["brands"], ["acacia"])
        self.assertEqual(len(self.web.schedules), 35)
        self.closing_stops_all(2, 35)

    def test_a_replacement_that_is_not_approved_yet_stops_them_too(self):
        self.approved(" drop A2")
        self.replaced()
        self.closing_stops_all(2, 32)

    def test_a_reconnected_page(self):
        page = self.web.names["acacia"].pop("facebook")
        self.approved()
        self.web.names["acacia"]["facebook"] = page
        self.replaced(2)
        self.closing_stops_all(2, 35)

    def test_the_issue_stays_when_there_is_nothing_new_to_approve(self):
        self.approved()
        self.replaced()
        self.assertIn("nothing left to approve", self.subjects()[-1])
        self.assertIn("owner/ops/issues/1", self.mail[-1][2])
        self.comment("/approve " + self.code())  # its line is dead, and Hank hears so
        self.tick()
        self.assertIn("your comment changed nothing", self.mail[-1][1])
        self.closing_stops_all(1, 35)
        self.tick(MONDAY + timedelta(hours=1))
        self.assertEqual(len(self.repo.titles), 1)

    def test_the_old_issue_works_until_the_new_one_is_there(self):
        self.approved(" drop A2")
        self.facts.side_effect = ValueError("not now")
        self.replaced()
        self.assertEqual(len(self.repo.titles), 1)
        self.closing_stops_all(1, 32)

    def test_closing_the_old_issue_while_the_new_one_is_drafted(self):
        self.approved(" drop A2")
        real = self.repo.ensure

        def ensure(title, body):
            self.repo.by_hank.add(1)
            return real(title, body)

        self.cli("new-preview")
        self.mail.clear()
        with patch.object(self.repo, "ensure", ensure):
            self.tick()
        self.assertEqual((self.web.schedules, self.repo.open()), ({}, []))
        self.assertEqual(self.deleted(self.checks()), [32])

    def test_an_old_issue_that_cannot_be_read_does_not_hide_the_closing(self):
        self.approved(" drop A2")
        self.cli("new-preview")
        with patch.object(self.repo, "close", side_effect=RuntimeError("GitHub operation failed")):
            self.tick()
        self.assertEqual(self.repo.open(), [1, 2])
        real = self.repo.read

        def read(number):
            if number == 1:
                raise RuntimeError("GitHub operation failed")
            return real(number)

        with patch.object(self.repo, "read", read):
            self.close(MONDAY, 2)
        self.assertEqual((self.web.schedules, self.repo.open()), ({}, []))

    def test_closing_the_old_issue_just_before_the_mini_does(self):
        self.approved(" drop A2")
        self.cli("new-preview")
        real = self.repo.close

        def close(number):
            self.repo.by_hank.add(1)
            real(number)

        with patch.object(self.repo, "close", close):
            self.tick()
        self.assertEqual((self.web.schedules, self.repo.open()), ({}, []))

    def test_nothing_is_scheduled_while_the_issue_cannot_be_read(self):
        self.tick()
        self.comment("/approve " + self.code())
        self.web.fail["GET", "/v2/projects/703"] = 503
        self.tick()
        self.web.fail.clear()
        with patch.object(self.repo, "read", side_effect=RuntimeError("GitHub operation failed")):
            self.tick()
        self.assertEqual(len(self.web.schedules), 32)

    def test_an_edit_stops_nothing_and_a_closing_still_does(self):
        self.approved()
        self.repo.edited.add(1)
        self.mail.clear()
        self.tick(MONDAY)
        self.assertEqual((len(self.web.schedules), self.mail), (35, []))
        self.closing_stops_all(1, 35)

    def test_an_edit_does_not_stop_the_rest_of_an_accepted_approval(self):
        self.tick()
        self.comment("/approve " + self.code())
        self.web.fail["GET", "/v2/projects/703"] = 503
        self.tick()
        self.assertEqual(len(self.web.schedules), 32)
        self.web.fail.clear()
        self.repo.edited.add(1)
        self.tick()
        self.assertEqual(len(self.web.schedules), 35)


class AnySettings(Known):
    """C369: reading a closing depends on the GitHub login alone."""

    def test_no_setting_stops_a_closing(self):
        self.approved()
        good, ledger = json.dumps(self.cfg), json.dumps(self.data)
        self.web.cfg = json.loads(good)
        schedules, status = dict(self.web.schedules), dict(self.web.status)
        breaks = {
            "caption limit": lambda c: c["claude"].pop("maxTokensPerRun"),
            "no Claude block": lambda c: c.pop("claude"),
            "no repository": lambda c: c.pop("operationsRepo"),
            "another repository": lambda c: c.update(operationsRepo="owner/other"),
            "no approver": lambda c: c.update(approverId=0),
            "no brands": lambda c: c.pop("brands"),
            "everything": lambda c: c.clear(),
        }
        for name, change in breaks.items():
            with self.subTest(name=name):
                self.web.schedules, self.web.status = dict(schedules), dict(status)
                self.data = json.loads(ledger)
                self.save()
                self.repo.by_hank.clear()
                self.repo.closed.clear()
                self.cfg.clear()
                self.cfg.update(json.loads(good))
                change(self.cfg)
                self.now = MONDAY
                asked = []
                with patch("social.cli.Issues", side_effect=lambda repo: asked.append(repo) or self.repo):
                    self.cli_tick()
                    self.assertEqual(len(self.web.schedules), 35)
                    if name != "another repository":
                        self.assertIn("Closing a week's issue still stops the week", self.mail[-1][2])
                    self.repo.by_hank.add(1)
                    self.mail.clear()
                    self.cli_tick()
                self.assertEqual(self.web.schedules, {})
                self.assertEqual(self.deleted(self.checks()), [35])
                self.assertIn("owner/ops", asked)

    def cli_tick(self):
        """Through the command, so that its own reading of config.json counts too."""
        from social import cli
        (self.root / "config.json").write_text(json.dumps(self.cfg))
        if not (self.root / "ledger").exists():
            (self.root / "ledger").symlink_to(self.root)
        with (patch("sys.argv", ["social", "tick", "--config", str(self.root / "config.json")]),
              patch("social.cli.DATA", self.root), patch("social.cli.secret", return_value="fixture")):
            cli.main()

    def test_without_github_hank_is_told_plainly(self):
        self.approved()
        for broken in ("read", "login"):
            with self.subTest(broken=broken):
                self.mail.clear()
                self.now += timedelta(days=1)
                github = patch.object(self.repo, "read", side_effect=RuntimeError("private detail"))
                if broken == "login":
                    github = patch.object(self, "repo", None)
                with github:
                    self.assertFalse(self.tick())
                    self.assertFalse(self.tick())
                told = [m for m in self.mail if "closing the issue for 2026-11-30 will not work now, delete the posts in "
                                                "Blotato" in m[1]]
                self.assertEqual(len(told), 1)
                self.assertIn("closing the issue stops nothing", told[0][2])
                self.assertNotIn("private detail", str(self.mail))
                self.assertGreater(len(self.web.schedules), 0)


class Moved(Known):
    def test_a_move_that_changed_the_id_is_listed_and_not_deleted(self):
        self.approved()
        self.tick(MONDAY)
        item = self.web.schedules.pop(self.one("eden/2026-12-06/facebook"))
        self.web.schedules["new id"] = dict(item, scheduledAt="2026-12-07T04:30:00Z")
        told = self.close()
        self.assertEqual((self.deleted(told), set(self.web.schedules)), ([34], {"new id"}))
        self.assertIn("  Sun Dec 06, 10:30 PM CT · Stay Eden · Facebook Page · photo · ", told[0])
        self.cli("new-preview")  # and its slot is not offered a second time
        self.tick()
        self.assertIn("E7 · Sun Dec 06, 07:30 PM CT · Facebook Page · already handed to Blotato", self.repo.bodies[2])

    def test_once_it_is_out_the_mini_closes_the_issue(self):
        self.approved()
        self.tick(MONDAY)
        own = self.one("eden/2026-12-06/facebook")
        self.move(own, "2026-12-07T15:00:00Z")
        for i in [i for i in self.web.schedules if i != own]:
            self.web.publish(i)
        self.tick(at(7, 8))
        self.assertIn(1, self.repo.open())
        self.web.publish(own)
        self.tick(at(7, 10))
        self.assertNotIn(1, self.repo.open())


class DeletedComment(Known):
    def test_closing_stops_the_week_whatever_was_deleted_before_the_mini_looked(self):
        """C354: deleting a correction the Mini never saw cannot be noticed. Closing always is, and Hank is told so."""
        self.tick()
        for text in ("deleting or editing a comment stops nothing", "To stop the week, close this issue"):
            self.assertIn(text, self.repo.bodies[1])
        self.comment("/approve " + self.code())
        self.comment("/approve " + self.code() + " drop A2")
        self.repo.comments[1].pop()
        self.repo.by_hank.add(1)
        self.tick(SUNDAY + timedelta(minutes=15))
        self.assertEqual(self.web.sent, [])


class MovedText(Known):
    def setUp(self):
        super().setUp()
        self.text_week()

    def test_every_post_gets_its_own_id_when_it_is_made(self):
        for key, row in self.data["posts"].items():
            self.assertEqual(row["schedule"], self.one(key))
        self.assertEqual(self.data["made"]["posts"], {})

    def test_moved_posts_come_down_and_hanks_own_stay(self):
        """Tuesday and Wednesday changed places, Thursday is gone, and announcements of his own took its place."""
        tuesday, wednesday = self.one(A2), self.one("acacia/2026-12-02/facebook")
        self.move(tuesday, "2026-12-02T16:00:00Z")
        self.move(wednesday, "2026-12-01T18:15:00Z")
        gone = self.web.schedules.pop(self.one("acacia/2026-12-03/facebook"))
        self.web.status[gone["sid"]] = "in-progress"
        own = json.loads(json.dumps(gone))
        own["draft"]["content"]["text"] = "New announcement"
        self.web.schedules |= {"same words": dict(gone, sid="x"), "other words": dict(own, sid="y")}
        told = self.close(MONDAY + timedelta(hours=1))
        self.assertEqual((set(self.web.schedules), self.deleted(told)), ({"same words", "other words"}, [27]))
        self.assertEqual(told[0].count("  Thu Dec 03, 12:15 PM CT · Acacia Roofing · Facebook Page · no photo · "), 2)
        self.assertIn("New announcement", told[0])
        self.cli("new-preview")  # the slot that is not sure is not offered again
        self.tick()
        self.assertRegex(self.repo.bodies[2], "A4 · .* · Facebook Page · already handed to Blotato")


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
                told = self.close()
                self.assertEqual(set(self.web.schedules), {own, "copy"} if copied else {own})
                self.assertEqual((self.deleted(told), told[0].count(" CT · ")), ([27], 1 + copied))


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
        self.assertEqual(len(unknown), 1)  # the other one is in the calendar, exactly as it was sent
        self.assertEqual(str(self.mail).count("UNKNOWN: look for it"), 1)
        self.assertNotIn("Not scheduled", str(self.mail))
        key = next(iter(unknown))
        brand, _, platform = key.split("/")
        day = next(d for d in self.data["drafts"][f"{brand}/2026-11-30"]["batch"]["days"] if d["time"] == unknown[key]["due"])
        body = post_body(self.data["drafts"][f"{brand}/2026-11-30"]["batch"], day, platform,
                         unknown[key].get("media"))["post"]
        self.web.schedules["by hand"] = dict(draft=body, scheduledAt=day["time"], sid="by hand")
        self.tick()
        self.close()
        self.assertEqual(set(self.web.schedules), {"by hand"})


class SameByHand(Known):
    def test_a_post_that_waited_before_the_mini_sent_is_never_taken_for_its_own(self):
        self.web.labels = {}
        self.tick()
        batch = self.data["drafts"]["acacia/2026-11-30"]["batch"]
        day = batch["days"][0]
        self.web.schedules["by hand"] = dict(draft=post_body(batch, day, day["platforms"][0], None)["post"],
                                             scheduledAt=day["time"], sid="by hand")
        self.comment("/approve " + self.code())
        self.tick()
        self.assertEqual(len(self.web.sent), 28)
        self.assertNotIn("by hand", {r.get("schedule") for r in self.data["posts"].values()})
        self.assertEqual(self.deleted(self.close()), [28])
        self.assertEqual(set(self.web.schedules), {"by hand"})


class WrongWeek(Known):
    def test_a_line_on_the_other_weeks_preview_does_nothing_and_is_answered(self):
        self.approved()
        self.tick(at(6, 8))  # Sunday: this week's last posts still wait, and the next preview is open
        self.assertEqual(len(self.repo.titles), 2)
        before = set(self.web.schedules)
        for issue, code, subject in ((1, 1, "your comment changed nothing"), (2, 0, "was not used")):
            with self.subTest(issue=issue):
                self.mail.clear()
                self.comment(f"/approve {self.code(code)} drop A7 E7", issue=issue)
                for _ in range(3):
                    self.tick()
                self.assertEqual(set(self.web.schedules), before)
                self.assertEqual(self.data["previews"][1]["state"], "open")
                self.assertEqual(len(self.mail), 1)
                self.assertIn(subject, self.mail[0][1])
        self.assertIn(f"/approve {self.code(1)}", self.mail[0][2].split("\n"))
        self.comment("/approve " + self.code(1), issue=2)
        self.tick()
        self.assertEqual(len(self.web.schedules), len(before) + 35)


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
                self.close()
                self.assertEqual(set(self.web.schedules), {"copy"})
                self.assertEqual(self.cli("new-preview")[0], 0)
                self.assertNotIn(A2, self.data["posts"])
                self.tick()
                if command:
                    code, text = self.cli("remove", "702")
                    self.assertEqual((code, "Deleted 1 post." in text), (0, True))
                else:
                    self.web.labels["702"] = []
                    self.mail.clear()
                    self.tick()
                    self.assertEqual(self.deleted(self.checks()), [1])
                self.assertNotIn("copy", self.web.schedules)

    def test_a_removed_photo_of_stay_eden_and_a_withdrawn_one_of_acacia_are_told_together(self):
        self.approved()
        self.now = MONDAY
        self.data["removed"] = [self.data["posts"][E2]["photo"]]
        self.save()
        self.web.labels["702"] = []
        self.web.fail["DELETE", "/v2/schedules/" + self.one(E2)] = 503
        told = self.told()
        self.assertEqual((self.deleted(told), len(self.mail)), ([4], 1))
        self.assertIn("Stay Eden photo ", told[0])
        self.assertIn("CompanyCam photo 102 from job 702", told[0])
        self.assertIn("  Tue Dec 01, 12:15 PM CT · Stay Eden · Facebook Page · photo · ", told[0])


class OldLedger(Known):
    def test_a_ledger_from_before_the_photo_ties_still_withdraws(self):
        """C354: the check stopped with a KeyError, and three posts without permission went out."""
        for command in ("tick", "sweep", "remove"):
            with self.subTest(command=command):
                self.setUp()
                self.approved()
                for field in ("ties", "made"):
                    del self.data[field]
                for row in self.data["posts"].values():
                    del row["schedule"]
                del self.data["previews"][0]["approval"]
                self.save()
                self.now = MONDAY
                doomed = self.of(A2)
                self.web.labels["702"] = []
                self.cli(command, *["702"] * (command == "remove"))
                self.assertFalse(doomed & set(self.web.schedules))
                self.assertEqual(len(self.web.schedules), 32)
                told = self.close()  # this ledger never saved a calendar ID, so every post is left to Hank
                self.assertEqual((self.deleted(told), told[0].count(" CT · ")), ([0], 32))

    def test_an_approval_from_an_earlier_version_sends_nothing_more(self):
        self.tick()
        self.data["previews"][0].update(state="approved", dropped=[["A2", "facebook"]])
        self.save()
        self.assertFalse(self.tick())
        self.assertEqual(self.web.sent, [])
        self.assertIn("Acacia Roofing · scheduling needs attention", self.subjects())
