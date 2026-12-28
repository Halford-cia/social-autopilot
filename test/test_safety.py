"""The promises Hank relies on: cancelling, withdrawing a photo, the right accounts, honest commands."""

import json
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import Mock, patch

from base import SUNDAY, Case, Mini

from social import cli
from social.api import Blotato, MissingKey, RemoteError, secret
from social.planner import CT
from social.runtime import Cycle, State, read_settings

MONDAY = SUNDAY + timedelta(days=1)


class CommandLine(Mini):
    """The commands Hank types, against the same simulated services."""

    def cli(self, *args, answers=("yes",)):
        answer = self.command(*args, answers=answers)
        with State(self.root) as store:
            self.data = store.data
        return answer

    def command(self, *args, answers=("yes",)):
        """(exit code, what the terminal showed)"""
        (self.root / "config.json").write_text(json.dumps(self.cfg))
        if not (self.root / "ledger").exists():
            (self.root / "ledger").symlink_to(self.root)
        config = [] if args[0] in ("remove", "new-preview") else ["--config", str(self.root / "config.json")]
        out = []
        with (
            patch.object(sys, "argv", ["social", *args, *config]),
            patch("social.cli.DATA", self.root),
            patch("social.cli.secret", return_value="fixture"),
            patch("social.cli.now", lambda: self.now, create=True),
            patch("social.cli.Issues", side_effect=AssertionError("GitHub call")),
            patch("builtins.input", side_effect=list(answers)),
            patch("builtins.print", side_effect=lambda *a, **_: out.append(" ".join(map(str, a)))),
        ):
            return cli.main(), "\n".join(out)

    def of(self, key):
        """The waiting schedules that carry the same photo as this post."""
        media = self.data["posts"][key]["media"]
        return {i for i, s in self.web.schedules.items() if media in s["draft"]["content"]["mediaUrls"]}


class Cancelled(CommandLine):
    def test_a_closed_preview_stays_dead_when_it_is_reopened(self):
        self.tick()
        self.comment("/approve " + self.code())
        body = self.repo.bodies[1]
        self.repo.bodies[1] = ""  # how the adapter reads a closed or edited issue
        self.tick()
        told = self.mail[-1][2]
        self.repo.bodies[1] = body
        for hours in (1, 2, 30):
            self.tick(SUNDAY + timedelta(hours=hours))
        self.assertEqual(self.web.sent, [])
        self.assertEqual(len(self.repo.titles), 1)  # and no new one until Hank asks
        self.assertIn("can never be used again", told)

    def test_a_failed_github_read_cancels_nothing(self):
        self.tick()
        self.comment("/approve " + self.code())
        with patch.object(self.repo, "read", side_effect=RuntimeError("GitHub is down")):
            self.assertFalse(self.tick())
        self.assertEqual(self.data["previews"][0]["state"], "open")
        self.tick()
        self.assertEqual(len(self.web.sent), 35)

    def test_closing_it_while_posts_still_wait_stops_the_rest(self):
        self.tick()
        self.comment("/approve " + self.code())
        self.web.fail["GET", "/v2/projects/703"] = 503
        self.tick()
        self.assertEqual(len(self.web.sent), 32)
        self.web.fail.clear()
        self.repo.bodies[1] = ""
        self.tick()
        self.assertEqual(len(self.web.sent), 32)
        self.assertEqual(self.data["previews"][0]["state"], "cancelled")
        self.assertIn("32 of its posts are already in Blotato", self.mail[-1][2])

    def test_a_code_update_that_changes_the_wording_needs_a_new_preview(self):
        self.tick()
        self.comment("/approve " + self.code())
        with patch("social.planner.BOOK", "https://example.org/new"):
            self.tick()
            self.assertEqual(self.web.sent, [])
        self.assertEqual(self.data["previews"][0]["state"], "cancelled")
        self.tick()
        self.assertEqual(self.web.sent, [])


class NewPreview(CommandLine):
    def test_a_corrected_page_gets_a_new_preview_and_keeps_what_was_sent(self):
        page = self.cfg["brands"]["eden"]["targets"]["facebook"]
        self.tick()
        old = self.code()
        self.comment(f"/approve {old} drop A2")
        self.tick()
        self.assertEqual(len(self.web.to("facebook", "eden")), 7)
        for n in (1, 2, 3):  # three Page posts were held, as after a wrong Page
            row = self.data["posts"][f"eden/2026-12-0{n}/facebook"]
            row.update(status="held")
        self.save()
        page["pageId"] = "eden-corrected-page"
        self.confirm(keep=True)
        sent = len(self.web.sent)
        self.assertEqual(self.cli("new-preview")[0], 0)
        self.tick(datetime(2026, 11, 30, 9, tzinfo=CT))
        self.assertEqual([p["state"] for p in self.data["previews"]], ["replaced", "open"])
        self.assertNotEqual(self.code(1), old)
        self.assertEqual(self.repo.closed, {1})
        self.comment(f"/approve {old}", issue=1)  # the old one is dead
        self.comment(f"/approve {old}", issue=2)  # and its code does not open the new one
        self.tick()
        self.assertEqual(len(self.web.sent), sent)
        self.comment(f"/approve {self.code(1)}", issue=2)
        self.tick()
        # Only the three held Page posts and A2, once each. Everything already sent stays as it was.
        self.assertEqual(len(self.web.sent), sent + 3 + 3)
        self.assertEqual({s["post"]["target"].get("pageId") for s in self.web.to("facebook", "eden")[7:]},
                         {"eden-corrected-page"})
        slots = [(s["post"]["accountId"], s["scheduledTime"]) for s in self.web.sent[sent:]]
        self.assertEqual(len(slots), len(set(slots)))

    def test_the_same_week_again_never_reuses_a_code(self):
        self.tick()
        self.comment("/approve " + self.code())
        self.repo.bodies[1] = ""
        self.tick()
        self.assertEqual(self.cli("new-preview")[0], 0)
        self.screened = 0  # the same photos and the same captions again
        self.tick()
        self.assertEqual(len(self.repo.titles), 2)
        self.assertNotEqual(self.code(0), self.code(1))
        self.assertEqual(self.web.sent, [])

    def test_two_weeks_can_be_asked_for_at_once(self):
        self.approved()
        self.tick(datetime(2026, 12, 6, 9, tzinfo=CT))
        self.data["posts"]["acacia/2026-12-06/facebook"].update(status="held")
        self.save()
        for week in ("2026-12-07", "2026-11-30"):
            self.assertEqual(self.cli("new-preview", "--week", week)[0], 0)
        self.tick()
        self.assertEqual([p["state"] for p in self.data["previews"]], ["replaced", "replaced", "open", "open"])
        self.assertEqual(self.data["redraft"], [])

    def test_a_new_photo_for_a_slot_is_uploaded_and_not_the_old_one(self):
        self.approved()
        self.data["posts"]["acacia/2026-12-04/facebook"].update(status="held")
        self.save()
        first = self.data["posts"]["acacia/2026-12-04/instagram"]["media"]
        self.cli("new-preview")
        self.tick()
        self.comment(f"/approve {self.code(1)}", issue=2)
        self.tick()
        self.assertEqual(self.data["posts"]["acacia/2026-12-04/facebook"]["status"], "scheduled")
        self.assertNotEqual(self.data["posts"]["acacia/2026-12-04/facebook"]["media"], first)

    def test_it_is_retried_midweek_until_it_opens_and_says_so_when_nothing_is_left(self):
        self.approved()
        self.now = datetime(2026, 12, 2, 20, tzinfo=CT)
        self.cli("new-preview")
        self.tick()
        self.assertEqual(len(self.repo.titles), 1)
        self.assertIn("nothing left to approve", self.subjects()[-1])
        self.assertEqual(self.data["redraft"], [])
        self.data["posts"]["acacia/2026-12-05/facebook"].update(status="held")
        self.save()
        self.cli("new-preview")
        self.facts.side_effect = ValueError("not now")
        self.tick()
        self.assertEqual(len(self.repo.titles), 1)
        self.facts.side_effect = None
        self.tick()
        self.assertEqual(len(self.repo.titles), 2)
        self.assertIn("Acacia Roofing", list(self.repo.titles)[1])
        self.assertNotIn("Stay Eden", list(self.repo.titles)[1])


class Withdrawn(CommandLine):
    def setUp(self):
        super().setUp()
        self.approved()

    def test_a_label_removed_in_the_morning_stops_the_lunch_post(self):
        lunch = self.of("acacia/2026-12-01/facebook")
        self.assertEqual(len(lunch), 3)
        self.tick(datetime(2026, 12, 1, 0, 5, tzinfo=CT))
        self.web.labels["702"] = []
        self.tick(datetime(2026, 12, 1, 8, 5, tzinfo=CT))
        self.assertFalse(lunch & set(self.web.schedules))

    def test_a_label_removed_just_before_the_slot_is_reported_after_it(self):
        for i in self.of("acacia/2026-12-01/facebook"):
            self.web.publish(i)
        self.web.labels["702"] = []
        self.tick(datetime(2026, 12, 1, 12, 20, tzinfo=CT))
        self.assertEqual(self.mail[-1][2].count("ALREADY PUBLISHED"), 3)
        count = len(self.mail)
        self.tick()
        self.assertEqual(len(self.mail), count)

    def test_remove_deletes_one_photo_now_and_confirms_it(self):
        self.now = MONDAY
        doomed = self.of("acacia/2026-12-03/facebook")
        before = len(self.web.calls)
        code, text = self.cli("remove", self.code().upper(), "a4")
        self.assertEqual(code, 0)
        self.assertEqual(text.count("Deleted: 2026-12-03"), 3)
        self.assertIn("CONFIRMED", text)
        self.assertFalse(doomed & set(self.web.schedules))
        self.assertEqual(len(self.web.schedules), 32)
        # It does not depend on CompanyCam, which may be the thing that is down.
        self.assertEqual({c[1] for c in self.web.calls[before:]}, {"backend.blotato.com"})

    def test_remove_never_claims_success_it_cannot_see(self):
        self.now = MONDAY
        for call in (("DELETE", "/v2/schedules"), ("GET", "/v2/schedules")):
            self.web.fail = {call: 503}
            code, text = self.cli("remove", self.code(), "A4")
            self.assertEqual(code, 1)
            self.assertIn("NOT CONFIRMED", text)
            self.assertEqual(len(self.web.schedules), 35)
        self.web.fail = {}
        self.tick()  # a removal that failed is finished by the next cycle
        self.assertEqual(len(self.web.schedules), 32)

    def test_remove_works_for_a_whole_job_and_for_stay_eden(self):
        self.now = MONDAY
        self.assertEqual(self.cli("remove", "705")[0], 0)
        self.assertEqual(self.cli("remove", "E2")[0], 0)
        self.assertEqual(len(self.web.schedules), 35 - 3 - 2)
        code, text = self.cli("remove", "A9")
        self.assertEqual(code, 1)
        self.assertIn("No photo", text)

    def test_a_number_used_in_two_weeks_is_refused_and_the_code_decides(self):
        self.web.photos = dict(reversed(self.web.photos.items()))  # next week's photos in another order
        self.tick(datetime(2026, 12, 6, 9, tzinfo=CT))
        code, text = self.cli("remove", "A7", answers=())
        self.assertEqual((code, self.data["removed"]), (1, []))
        self.assertIn(f"remove {self.code()} A7", text)
        self.assertEqual(self.cli("remove", self.code(), "A7")[0], 0)
        self.assertEqual(self.statuses("acacia/2026-12-06")["acacia/2026-12-06/facebook"], "withdrawn")

    def test_a_removed_photo_is_never_used_again(self):
        self.now = MONDAY
        photo = self.data["posts"]["acacia/2026-12-03/facebook"]["photo"]
        self.cli("remove", "A4")
        self.tick(datetime(2026, 12, 6, 9, tzinfo=CT))
        days = self.data["drafts"]["acacia/2026-12-07"]["batch"]["days"]
        self.assertNotIn(photo, ["companycam/" + d["photo"]["source"]["id"] for d in days if d["photo"]])


class RemovedBeforeApproval(CommandLine):
    def test_a_photo_removed_from_an_open_preview_is_not_scheduled(self):
        self.tick()
        self.assertEqual(self.cli("remove", "A4")[0], 0)
        self.comment("/approve " + self.code())
        self.tick()
        self.assertEqual(set(self.statuses("acacia/2026-12-03").values()), {"held"})
        self.assertEqual(len(self.web.sent), 32)


class ManualSweep(CommandLine):
    def setUp(self):
        super().setUp()
        self.approved()
        self.tick(MONDAY)
        self.web.labels["704"] = []

    def test_a_failed_manual_sweep_is_picked_up_by_the_next_cycle_and_promises_nothing(self):
        self.web.fail["DELETE", "/v2/schedules"] = 503
        code, text = self.cli("sweep")
        told = self.mail[-1][2]
        self.web.fail.clear()
        self.tick()
        self.assertEqual(len(self.web.schedules), 32)
        self.assertEqual(code, 1)
        self.assertIn("NOT FINISHED", text)
        self.assertNotIn("tries again", text + told)

    def test_no_answer_from_blotato_is_reported_plainly(self):
        self.web.fail["GET", "/v2/schedules"] = 503
        code, text = self.cli("sweep")
        self.assertEqual(code, 1)
        self.assertIn("NOT FINISHED", text)

    def test_a_busy_mini_is_reported_and_only_the_timer_stays_quiet(self):
        for args, wanted in [(("sweep",), 1), (("remove", "A4"), 1), (("new-preview",), 1), (("tick",), 0)]:
            with self.subTest(args=args), State(self.root):
                code, text = self.command(*args)
                self.assertEqual(code, wanted)
                self.assertEqual("NOT DONE" in text, bool(wanted))


class RightPhoto(CommandLine):
    """A replacement preview reuses the post numbers for other photos."""

    def replaced(self, drop=""):
        """Sunday's preview, then a new one on Monday after A1's slot: every later photo moves one number."""
        self.tick()
        if drop:
            self.comment(f"/approve {self.code()} drop {drop}")
            self.tick()
        self.now = datetime(2026, 11, 30, 10, tzinfo=CT)
        self.cli("new-preview")
        self.tick()

    def waiting_jobs(self):
        media = {r["media"]: r["project"] for r in self.data["posts"].values() if r.get("project")}
        urls = [u for s in self.web.schedules.values() for u in s["draft"]["content"]["mediaUrls"]]
        return [media[u] for u in urls if u in media]

    def test_the_code_of_each_preview_keeps_its_own_photo(self):
        self.replaced()
        self.comment("/approve " + self.code(1), issue=2)
        self.tick()
        self.assertEqual([p["photos"]["A4"]["project"] for p in self.data["previews"]], ["704", "703"])
        before = json.dumps(self.data["posts"], sort_keys=True)
        code, text = self.cli("remove", "A4", answers=())  # refused before anything is asked or touched
        self.assertEqual((code, self.data["removed"], len(self.waiting_jobs())), (1, [], 18))
        self.assertEqual(json.dumps(self.data["posts"], sort_keys=True), before)
        for preview, job in ((0, "704"), (1, "703")):
            self.assertIn(f"remove {self.code(preview)} A4    week of 2026-11-30 · CompanyCam photo {int(job) - 600}", text)
        code, text = self.cli("remove", self.code(0), "A4")
        self.assertEqual(code, 0)
        self.assertIn("from job 704", text)
        self.assertNotIn("704", self.waiting_jobs())
        self.assertEqual(self.waiting_jobs().count("703"), 3)

    def test_a_number_shared_by_a_partly_sent_and_a_new_preview_is_refused(self):
        self.replaced("A4-fb")
        count = len(self.web.schedules)
        self.assertEqual(self.cli("remove", "A4", answers=())[0], 1)
        self.assertEqual((len(self.web.schedules), self.data["removed"]), (count, []))
        self.assertEqual(self.cli("remove", self.code(0), "A4")[0], 0)
        self.assertEqual(len(self.web.schedules), count - 2)

    def test_it_shows_the_posts_and_changes_nothing_without_a_yes(self):
        self.approved()
        self.tick(MONDAY)
        for answer in ("", "no", "y"):
            code, text = self.cli("remove", "704", answers=[answer])
            self.assertEqual((code, len(self.web.schedules), self.data["removed"]), (1, 35, []))
            self.assertIn("NOT DONE: nothing was changed", text)
        self.assertIn("CompanyCam photo 104 from job 704", text)
        self.assertEqual(text.count("Thu Dec 03, 12:15 PM CT"), 3)
        self.assertEqual(text.count("will be deleted"), 3)

    def test_the_ledger_is_free_while_the_question_waits(self):
        self.approved()

        def answer(_):
            self.web.labels["705"] = []
            self.tick(MONDAY)
            return "yes"

        with patch("social.cli.input", answer, create=True):
            self.assertEqual(self.command("remove", "704")[0], 0)
        self.assertEqual(len(self.web.schedules), 35 - 6)

    def test_a_wrong_code_or_an_unknown_job_changes_nothing(self):
        self.approved()
        for args in (("000000000000", "A4"), ("999",), (self.code(),), (self.code(), "A9")):
            code, text = self.cli("remove", *args, answers=())
            self.assertEqual((code, self.data["removed"]), (1, []))
            self.assertIn("NOT DONE", text)


class BrokenSettings(CommandLine):
    """Taking a post down needs the ledger and the two keys, and nothing else."""

    def setUp(self):
        super().setUp()
        self.approved()
        self.web.labels["702"] = []
        self.now = datetime(2026, 12, 1, 9, tzinfo=CT)
        self.brands = self.cfg["brands"]

    def test_no_wrong_setting_stops_the_check(self):
        page = self.brands["acacia"]["targets"]["facebook"]["pageId"]
        good, ledger = json.dumps(self.cfg), json.dumps(self.data)
        self.web.cfg = json.loads(good)  # Blotato itself does not change
        breaks = {
            "the same Page twice": lambda c: c["brands"]["eden"]["targets"]["facebook"].update(pageId=page),
            "a spending limit": lambda c: c["claude"].update(maxTokensPerRun="16000"),
            "no approver": lambda c: c.update(approverId=0),
            "no mailbox": lambda c: c.update(notificationEmail=""),
            "no Acacia block": lambda c: c["brands"].pop("acacia"),
            "an empty label": lambda c: c["brands"]["acacia"].update(photoPermissionTag=""),
            "no brands": lambda c: c.pop("brands"),
        }
        schedules, status = dict(self.web.schedules), dict(self.web.status)
        for name, change in breaks.items():
            for command in ("tick", "sweep"):
                with self.subTest(name=name, command=command):
                    self.web.schedules, self.web.status = dict(schedules), dict(status)
                    self.data = json.loads(ledger)
                    self.save()
                    self.mail.clear()
                    self.cfg.clear()
                    self.cfg.update(json.loads(good))
                    change(self.cfg)
                    self.cli(command)
                    self.assertEqual(len(self.web.schedules), 32)
                    self.assertEqual(self.subjects().count("Social · config.json needs attention"), 1)
                    self.assertIn("Social · posts with a withdrawn photo", self.subjects())
                    self.assertEqual({m[0] for m in self.mail}, {"operator@example.invalid"})

    def test_an_unreadable_or_missing_file_does_not_stop_it_either(self):
        for text in ('{"brands": ', "[]", None):
            file = self.root / "broken.json"
            if text is not None:
                file.write_text(text)
            cfg, problem = read_settings(file if text is not None else self.root / "nothing.json")
            self.assertEqual(cfg, {})
            self.assertTrue(problem)
        with State(self.root) as store:
            github = Mock(side_effect=AssertionError("GitHub call"))
            self.assertFalse(Cycle({}, store, Blotato("k"), github, None, lambda: self.now, problem="x").run())
        self.assertEqual(len(self.web.schedules), 32)

    def test_nothing_new_is_scheduled_meanwhile_and_it_goes_on_after_the_correction(self):
        self.tick(datetime(2026, 12, 6, 9, tzinfo=CT))
        self.comment("/approve " + self.code(1), issue=2)
        sent, limit = len(self.web.sent), self.cfg["claude"]["maxTokensPerRun"]
        self.cfg["claude"]["maxTokensPerRun"] = -1
        self.cli("tick")
        self.cli("tick")
        self.assertEqual(len(self.web.sent), sent)
        self.assertEqual(self.subjects().count("Social · config.json needs attention"), 1)
        self.cfg["claude"]["maxTokensPerRun"] = limit
        self.tick()
        self.assertGreater(len(self.web.sent), sent)

    def test_remove_reads_no_settings(self):
        with patch("social.cli.read_settings", side_effect=AssertionError("settings read")):
            self.assertEqual(self.cli("remove", "702")[0], 0)
        self.assertEqual(len(self.web.schedules), 32)

    def test_a_missing_key_is_named_in_an_email(self):
        with patch("social.cli.secret", side_effect=MissingKey("BLOTATO_API_KEY is not in Keychain")):
            with State(self.root) as store:
                api = Blotato(lambda: cli.secret("BLOTATO_API_KEY"))
                self.assertFalse(Cycle(self.cfg, store, api, lambda: self.repo, None, lambda: self.now).run())
        self.assertIn("BLOTATO_API_KEY is not in Keychain", str(self.mail))


class Published(CommandLine):
    """What is already public, or may be, is always named."""

    def setUp(self):
        super().setUp()
        self.approved()
        self.tick(MONDAY)

    def one(self, key):
        platform = key.split("/")[2]
        return next(i for i in self.of(key) if self.web.schedules[i]["draft"]["target"]["targetType"] == platform)

    def copy(self, source, when):
        self.web.schedules["copy"] = dict(self.web.schedules[source], scheduledAt=when, sid="made-by-hand")

    def test_a_waiting_copy_does_not_hide_the_published_original(self):
        source = self.one("acacia/2026-12-01/facebook")
        for lost in (False, True):
            with self.subTest(lost=lost):
                if lost:
                    self.setUp()
                    source = self.one("acacia/2026-12-01/facebook")
                self.copy(source, "2026-12-04T18:00:00Z")
                self.tick(datetime(2026, 12, 1, 12, tzinfo=CT))
                for i in self.of("acacia/2026-12-01/facebook") - {"copy"}:
                    self.web.publish(i)
                if lost:
                    self.web.fail["GET", "/v2/posts/submission"] = 503
                self.web.labels["702"] = []
                self.tick(datetime(2026, 12, 1, 13, tzinfo=CT))
                body = self.mail[-1][2]
                self.assertNotIn("copy", self.web.schedules)
                self.assertIn("Deleted: 2026-12-01 · facebook", body)
                self.assertEqual(body.count("MAY BE PUBLISHED" if lost else "ALREADY PUBLISHED"), 3)
                self.web.fail.clear()
                self.web.labels["702"] = ["Photo OK"]

    def test_a_published_copy_is_reported_too(self):
        source = self.one("acacia/2026-12-01/facebook")
        self.copy(source, "2026-12-01T16:00:00Z")
        self.tick(datetime(2026, 12, 1, 9, 50, tzinfo=CT))
        del self.web.schedules["copy"]  # it went out; the original still waits, and is deleted below
        self.web.labels["702"] = []
        self.web.status[self.data["posts"]["acacia/2026-12-01/facebook"]["id"]] = "in-progress"
        self.tick(datetime(2026, 12, 1, 10, 5, tzinfo=CT))
        self.assertIn("MAY BE PUBLISHED, look for it on the platform: 2026-12-01 · facebook", self.mail[-1][2])
        self.assertEqual(self.mail[-1][2].count("Deleted: "), 3)

    def test_a_post_moved_to_a_later_day_is_still_reported_after_it(self):
        moved = self.of("acacia/2026-11-30/facebook")
        # Monday 8:15 AM is still ahead when Hank moves them.
        self.assertEqual(len(moved), 3)
        for i in moved:
            self.web.schedules[i]["scheduledAt"] = "2026-12-03T18:15:00Z"
        self.tick(datetime(2026, 12, 3, 12, 2, tzinfo=CT))
        for i in moved:
            self.web.publish(i)
        self.web.labels["701"] = []
        self.tick(datetime(2026, 12, 3, 13, tzinfo=CT))
        self.assertEqual(self.mail[-1][2].count("ALREADY PUBLISHED"), 3)

    def test_a_moved_post_that_is_deleted_is_not_called_published(self):
        for i in self.of("acacia/2026-11-30/facebook"):
            self.web.schedules[i]["scheduledAt"] = "2026-12-03T18:15:00Z"
        self.web.labels["701"] = []
        self.tick(datetime(2026, 12, 2, 9, tzinfo=CT))
        self.assertEqual(self.mail[-1][2].count("Deleted: "), 3)
        self.assertNotIn("PUBLISHED", self.mail[-1][2])

    def test_a_lost_reply_is_reported_as_possibly_public_at_once_and_checked_for_a_day(self):
        key = "acacia/2026-12-01/googlebusiness"
        self.data["posts"][key].update(status="uncertain", id=None)
        self.save()
        for i in self.of(key):
            self.web.publish(i)
        self.web.labels["702"] = []
        self.tick(datetime(2026, 12, 1, 12, 20, tzinfo=CT))
        self.assertIn("MAY BE PUBLISHED, look for it on the platform: 2026-12-01 · googlebusiness", self.mail[-1][2])
        self.assertEqual(self.data["posts"][key]["status"], "uncertain")
        count = len(self.mail)
        self.tick(datetime(2026, 12, 1, 12, 35, tzinfo=CT))
        self.assertEqual(len(self.mail), count)  # the same news is not mailed every 15 minutes
        self.data["posts"][key]["id"] = "late"
        self.save()
        self.web.status["late"] = "published"  # Blotato answers after all
        self.tick(datetime(2026, 12, 1, 12, 50, tzinfo=CT))
        self.assertIn("ALREADY PUBLISHED, remove it on the platform: 2026-12-01 · googlebusiness", self.mail[-1][2])

    def test_a_slot_that_arrives_during_the_delete_is_not_called_deleted(self):
        doomed = self.of("acacia/2026-12-01/facebook")
        self.now = datetime(2026, 12, 1, 12, 14, tzinfo=CT)
        real = Blotato.delete

        def late(api, path):
            sid = path.split("/")[2]
            if sid in self.web.schedules:
                self.web.publish(sid)
            real(api, path)

        with patch.object(Blotato, "delete", late):
            code, text = self.cli("remove", "702")
        self.assertFalse(doomed & set(self.web.schedules))
        self.assertEqual((text.count("ALREADY PUBLISHED"), text.count("Deleted: ")), (3, 0))
        self.assertIn("STILL TO DO", text)


class PartlySent(CommandLine):
    def test_the_new_preview_and_both_emails_name_what_an_earlier_one_left(self):
        self.tick()
        self.comment("/approve " + self.code())
        real, lost = Blotato.post, []

        def post(api, path, body):
            answer = real(api, path, body)
            brand = body.get("post", {}).get("accountId", "").split("-")[0]
            if path == "/posts" and brand not in lost:
                lost.append(brand)
                raise RemoteError()
            return answer

        with patch.object(Blotato, "post", post):
            self.tick()
        self.assertEqual(len(self.web.sent), 2)
        self.cli("new-preview")
        self.tick()
        body = self.repo.bodies[2]
        self.assertNotIn("is in Blotato yet", body)
        self.assertIn("- A1 · Mon Nov 30, 08:15 AM CT · Instagram · UNKNOWN", body)
        self.assertIn("- E1 · Mon Nov 30, 07:30 PM CT · Instagram · UNKNOWN", body)
        self.comment("/approve " + self.code(1), issue=2)
        self.tick()
        self.assertEqual(len(self.web.schedules), 35)
        done = self.mail[-1][2]
        self.assertIn("Stay Eden: 13 posts", done)
        self.assertEqual(done.count("UNKNOWN"), 2)

    def test_posts_already_scheduled_are_listed(self):
        self.approved(" drop A4")
        self.cli("new-preview")
        self.tick()
        self.assertIn("- A5 · Fri Dec 04, 10:00 AM CT · Instagram, Facebook Page, Google Business Profile · already scheduled",
                      self.repo.bodies[2])


class Backup(CommandLine):
    def test_a_backup_from_the_middle_of_scheduling_makes_no_duplicates(self):
        self.tick()
        self.comment("/approve " + self.code())
        self.web.fail["GET", "/v2/projects/703"] = 503
        self.tick()
        ledger = json.loads(json.dumps(self.data))
        photos = {f: f.read_bytes() for f in (self.root / "photos").iterdir()}
        self.web.fail.clear()
        self.tick()
        self.assertEqual(len(self.web.schedules), 35)
        self.data = ledger
        self.save()
        for file, data in photos.items():
            file.write_bytes(data)
        _, text = self.cli("sweep")
        listed = [line for line in text.split("\n") if line.startswith("  ")]
        self.assertEqual(len(listed), 3)
        self.assertTrue(all("Wed Dec 02, 10:00 AM CT" in line for line in listed))
        known = {r["media"] for r in self.data["posts"].values()}
        for i, s in list(self.web.schedules.items()):
            if not known & set(s["draft"]["content"]["mediaUrls"]):
                del self.web.schedules[i]
        self.assertNotIn("not in the ledger", self.cli("sweep")[1])
        self.tick()
        self.assertEqual(len(self.web.schedules), 35)
        slots = {(s["draft"]["accountId"], s["scheduledAt"]) for s in self.web.schedules.values()}
        self.assertEqual(len(slots), 35)

    def test_a_calendar_that_cannot_be_compared_is_not_called_finished(self):
        self.approved()
        with patch("social.cli.strangers", side_effect=RemoteError(503)):
            code, text = self.cli("sweep")
        self.assertEqual(code, 1)
        self.assertIn("NOT FINISHED", text)

    def test_text_only_posts_are_known_by_their_slot(self):
        self.web.labels = {}
        self.approved()
        self.assertNotIn("not in the ledger", self.cli("sweep")[1])


class SlowUpload(CommandLine):
    def test_the_five_minutes_are_checked_again_before_each_post(self):
        self.tick()
        self.comment("/approve " + self.code() + " drop " + " ".join(f"E{n}" for n in range(1, 8)))
        real = Blotato.upload

        def slow(api, data):
            self.now += timedelta(seconds=30)
            return real(api, data)

        self.now = datetime(2026, 11, 30, 8, 9, 50, tzinfo=CT)  # A1 goes out at 8:15
        with patch.object(Blotato, "upload", slow):
            self.tick()
        self.assertEqual(len(self.web.uploaded), 7)  # A1 was still in time when its upload began
        self.assertEqual(set(self.statuses("acacia/2026-11-30").values()), {"missed"})
        self.assertEqual(len(self.web.sent), 18)


class Accounts(CommandLine):
    def test_two_places_with_one_name_need_the_id_too(self):
        cfg, names = self.cfg["brands"]["acacia"]["targets"]["googlebusiness"], self.web.names
        cfg["locationId"], names["acacia"]["googlebusiness"] = "accounts/1/locations/12", "Roofing North"
        real = self.web.blotato

        def twin(method, path, query, body):
            answer = real(method, path, query, body)
            if path.endswith(cfg["accountId"] + "/subaccounts"):
                answer["items"].append(dict(answer["items"][0], id="accounts/1/locations/21"))
            return answer

        self.web.blotato = twin
        typed = ["eden instagram", "eden facebook", "acacia instagram", "acacia facebook", "Roofing North"]
        code, _ = self.cli("confirm-accounts", answers=[*typed, "21"])
        self.assertEqual(code, 1)
        self.assertNotIn("googlebusiness", self.data["accounts"]["acacia"])
        self.assertEqual(self.cli("confirm-accounts", answers=[*typed, "12"])[0], 0)
        self.approved()
        self.assertEqual(len(self.web.to("googlebusiness")), 7)

    def test_swapped_accounts_get_nothing(self):
        """Neither handle names a brand, so only the mapping Hank confirmed can tell."""
        names, brands = self.web.names, self.cfg["brands"]
        names["eden"]["instagram"], names["acacia"]["instagram"] = "hillside_one", "hillside_two"
        self.confirm()
        for table in (names, {b: brands[b]["targets"] for b in brands}):
            table["eden"]["instagram"], table["acacia"]["instagram"] = (
                table["acacia"]["instagram"], table["eden"]["instagram"])
        self.approved()
        self.assertEqual(self.web.to("instagram"), [])
        self.assertEqual(len(self.web.to("facebook")), 14)
        self.assertIn("Social · Stay Eden · Instagram is not the account you confirmed", self.subjects())

    def test_nothing_is_drafted_before_the_accounts_are_confirmed(self):
        (self.root / "state.json").unlink()
        self.tick()
        self.assertEqual(self.repo.titles, {})
        self.assertIn("Social · Stay Eden · Instagram is not confirmed yet", self.subjects())

    def test_confirm_compares_what_hank_reads_on_the_profile(self):
        (self.root / "state.json").unlink()
        typed = ["eden instagram", "EDEN  Facebook ", "@acacia instagram", "acacia facebook", "acacia googlebusiness"]
        code, text = self.cli("confirm-accounts", answers=typed[:1] + ["Another Page"] + typed[2:])
        self.assertEqual(code, 1)
        self.assertIn("NOT CONFIRMED", text)
        self.assertEqual(set(self.data["accounts"]["eden"]), {"instagram"})
        code, _ = self.cli("confirm-accounts", answers=typed)
        self.assertEqual(code, 0)
        self.assertEqual(self.data["accounts"]["eden"]["facebook"]["pageId"], "eden-facebook-pageId")
        self.approved()
        self.assertEqual(len(self.web.sent), 35)


class Keys(Case):
    def test_all_three_keys_come_from_keychain_only(self):
        for name in ("BLOTATO_API_KEY", "COMPANYCAM_API_KEY", "ANTHROPIC_API_KEY"):
            with (
                self.subTest(name=name),
                patch.dict(os.environ, {name: "from-the-shell"}),
                patch("social.api.subprocess.run") as run,
            ):
                run.return_value = Mock(returncode=0, stdout="from-keychain\n")
                self.assertEqual(secret(name), "from-keychain")
                run.return_value = Mock(returncode=44, stdout="")
                with self.assertRaises(ValueError):
                    secret(name)


class Recovery(Case):
    def test_restoring_a_backup_pauses_clears_the_calendar_and_starts_a_new_preview(self):
        text = (Path(__file__).parents[1] / "README.md").read_text()
        part = text.split("### Restore the ledger from a backup", 1)[1].split("\n## ", 1)[0]
        steps = ["launchctl disable", "Put the whole", "social.cli sweep", "delete every", "launchctl enable"]
        self.assertEqual(sorted(steps, key=part.index), steps)

