"""The promises Hank relies on: cancelling, withdrawing a photo, the right accounts, honest commands."""

import json
import os
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import Mock, patch

from base import SUNDAY, Case, Mini

from social import cli
from social import sweep as sweep_module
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
        config = [] if args[0] in ("remove", "new-preview", "compare") else ["--config", str(self.root / "config.json")]
        out = []
        with (
            patch.object(sys, "argv", ["social", *args, *config]),
            patch("social.cli.DATA", self.root),
            patch("social.cli.secret", return_value="fixture"),
            patch("social.cli.now", lambda: self.now, create=True),
            patch("social.cli.Issues", side_effect=AssertionError("GitHub call")),
            patch("builtins.input", side_effect=self.person(answers)),
            patch("builtins.print", side_effect=lambda *a, **_: out.append(" ".join(map(str, a)))),
        ):
            return cli.main(), "\n".join(out)

    def person(self, answers):
        """Answers in turn. The ledger must be free every time a person is asked."""
        left = list(answers)

        def answer(_):
            with State(self.root):
                return left.pop(0)

        return answer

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
        self.confirm()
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
            "a missing label": lambda c: c["brands"]["acacia"].pop("photoPermissionTag"),
            "a misspelled label key": lambda c: c["brands"]["acacia"].update(
                photoPermisionTag=c["brands"]["acacia"].pop("photoPermissionTag")),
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

    def test_a_lost_custom_label_never_falls_back_to_another_one(self):
        """The office uses Office Release. Job 702 loses it but still carries the old Photo OK."""
        acacia = self.cfg["brands"]["acacia"]
        acacia["photoPermissionTag"] = "Office Release"
        self.web.labels = {str(n): ["Photo OK", "Office Release"] for n in range(701, 708)}
        self.tick()
        self.assertEqual(len(self.web.schedules), 35)
        self.web.labels["701"], self.web.labels["702"] = ["Office Release"], ["Photo OK"]
        self.web.labels["703"] = ["Office Release"]
        for breaking in (lambda: acacia.pop("photoPermissionTag"),
                         lambda: acacia.update(photoPermissionTag="Photo OK") or self.cfg.update(approverId=0)):
            breaking()
            code, text = self.cli("sweep")
            self.assertIn("the last good label “Office Release”", text)
            jobs = {r["project"] for r in self.data["posts"].values()
                    if r["status"] == "scheduled" and r.get("project")}
            self.assertEqual(jobs, {"701", "703", "704", "705", "706", "707"})
        self.assertEqual(len(self.web.schedules), 32)

    def test_a_missing_label_stops_drafts_and_names_the_setting(self):
        del self.brands["acacia"]["photoPermissionTag"]
        self.cli("new-preview")
        self.cli("tick")
        self.assertEqual(len(self.repo.titles), 1)
        self.assertIn("brands.acacia.photoPermissionTag is missing", str(self.mail))

    def test_without_any_known_label_nothing_is_guessed(self):
        self.data["settings"] = {}
        self.save()
        del self.brands["acacia"]["photoPermissionTag"]
        code, text = self.cli("sweep")
        self.assertEqual((code, len(self.web.schedules)), (1, 35))
        self.assertIn("No permission label is known", text)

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

    def test_a_published_copy_is_named_while_the_original_still_waits(self):
        """Blotato still says "scheduled" for the original when the label goes."""
        source = self.one("acacia/2026-12-01/facebook")
        self.copy(source, "2026-12-01T16:00:00Z")
        self.tick(datetime(2026, 12, 1, 9, tzinfo=CT))
        del self.web.schedules["copy"]
        self.tick(datetime(2026, 12, 1, 10, 30, tzinfo=CT))
        self.web.labels["702"] = []
        self.tick(datetime(2026, 12, 1, 11, tzinfo=CT))
        body, warning = self.mail[-1][2], "2026-12-01 · facebook · CompanyCam job 702 · a copy set for Tue Dec 01, 10:00 AM CT"
        self.assertEqual((body.count("Deleted: "), body.count("PUBLISHED")), (3, 1))
        self.assertIn("MAY BE PUBLISHED, look for it on the platform: " + warning, body)
        for days in (0, 9):  # and `remove` still says so later
            self.now += timedelta(days=days)
            code, text = self.cli("remove", "702")
            self.assertEqual(code, 0)
            self.assertIn("MAY BE PUBLISHED, look for it on the platform: " + warning, text)
            self.assertIn("Tue Dec 01, 10:00 AM CT · Facebook Page · its time has passed", text)
            self.assertIn("STILL TO DO", text)

    def test_an_original_and_its_copies_that_all_went_out_are_each_named(self):
        source = self.one("acacia/2026-12-01/facebook")
        self.copy(source, "2026-12-01T16:00:00Z")
        # And a copy in a feed that this post was never approved for.
        other = json.loads(json.dumps(self.web.schedules[source]))
        other["draft"]["target"] = {"targetType": "threads"}
        self.web.schedules["threads"] = dict(other, scheduledAt="2026-12-01T17:00:00Z", sid="threads")
        self.tick(datetime(2026, 12, 1, 9, tzinfo=CT))
        for i in self.of("acacia/2026-12-01/facebook"):
            self.web.publish(i)
        self.web.labels["702"] = []
        self.tick(datetime(2026, 12, 1, 13, tzinfo=CT))
        body = self.mail[-1][2]
        self.assertEqual((body.count("ALREADY PUBLISHED"), body.count("MAY BE PUBLISHED")), (3, 2))
        self.assertIn("2026-12-01 · facebook · CompanyCam job 702 · Tue Dec 01, 12:15 PM CT", body)
        self.assertIn("2026-12-01 · facebook · CompanyCam job 702 · a copy set for Tue Dec 01, 10:00 AM CT", body)
        self.assertIn("2026-12-01 · threads · CompanyCam job 702 · a copy set for Tue Dec 01, 11:00 AM CT", body)

    def test_a_copy_moved_before_the_next_cycle_is_not_taken_for_the_original(self):
        """The calendar is read right after scheduling, so the original is known by its ID."""
        CommandLine.setUp(self)
        self.approved()  # and no later cycle
        source = self.one("acacia/2026-12-01/facebook")
        self.assertTrue(self.data["calendar"][source]["own"])
        self.copy(source, "2026-12-01T18:15:00Z")  # a copy at the very same time
        self.tick(datetime(2026, 12, 1, 9, tzinfo=CT))
        self.assertFalse(self.data["calendar"]["copy"]["own"])

    def test_a_move_that_gives_the_post_a_new_id_is_followed(self):
        source = self.one("acacia/2026-12-01/facebook")
        self.web.schedules["new-id"] = dict(self.web.schedules.pop(source), scheduledAt="2026-12-03T18:15:00Z")
        self.web.labels["702"] = []
        self.assertTrue(self.tick(datetime(2026, 12, 1, 9, tzinfo=CT)))
        body = self.mail[-1][2]
        self.assertEqual(body.count("Deleted: "), 3)
        self.assertIn("moved to Thu Dec 03, 12:15 PM CT", body)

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
        body = self.mail[-1][2]
        self.assertEqual(body.count("ALREADY PUBLISHED"), 3)
        self.assertEqual(body.count("moved to Thu Dec 03, 12:15 PM CT"), 3)
        self.tick(datetime(2026, 12, 20, 13, tzinfo=CT))
        code, text = self.cli("remove", "701")  # weeks later it still says where and when
        self.assertEqual(text.count("Thu Dec 03, 12:15 PM CT · "), 3)
        self.assertEqual(text.count("ALREADY PUBLISHED"), 3)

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
    """After a restored backup nothing is posted until the calendar was compared."""

    def back_up(self):
        return json.dumps(self.data), {f: f.read_bytes() for f in (self.root / "photos").glob("*.jpg")}

    def restore(self, backup):
        (self.root / "state.json").write_text(backup[0])
        for file, data in backup[1].items():
            file.write_bytes(data)

    def listed(self):
        return [line for line in self.cli("compare", answers=("no",))[1].split("\n") if line.startswith("  ")]

    def google_was_away(self):
        """28 posts, a backup, then Google comes back and its 7 posts follow."""
        self.tick()
        self.comment("/approve " + self.code())
        name = self.web.names["acacia"].pop("googlebusiness")
        self.tick()
        self.assertEqual(len(self.web.schedules), 28)
        backup = self.back_up()
        self.web.names["acacia"]["googlebusiness"] = name
        self.tick()
        self.assertEqual(len(self.web.schedules), 35)
        self.restore(backup)

    def check_no_duplicates(self, count):
        slots = [(s["draft"]["accountId"], s["scheduledAt"]) for s in self.web.schedules.values()]
        self.assertEqual((len(slots), len(set(slots))), (count, count))

    def test_a_feed_missing_from_the_backup_is_listed_and_nothing_is_posted_twice(self):
        self.google_was_away()
        for minutes in (15, 30):  # resumed without comparing
            self.tick(SUNDAY + timedelta(hours=1, minutes=minutes))
        self.check_no_duplicates(35)
        self.assertEqual(self.subjects().count("Social · nothing is posted until you compare the calendar"), 1)
        self.assertEqual(self.mail[-1][2].count("Google Business Profile"), 7)
        listed = self.listed()
        self.assertEqual((len(listed), sum("Google Business Profile" in line for line in listed)), (7, 7))
        for i, s in list(self.web.schedules.items()):
            if s["draft"]["target"]["targetType"] == "googlebusiness":
                del self.web.schedules[i]
        self.tick()  # the comparison is repeated by itself, and the seven posts are made again
        self.check_no_duplicates(35)
        self.assertEqual(self.data["previews"][0]["state"], "done")

    def test_text_only_posts_are_matched_by_account_as_well_as_time(self):
        """Two Pages post at the same time on Tuesday and Saturday, and no post has a photo."""
        self.web.labels, self.eden_file = {}, None
        self.tick()
        self.comment("/approve " + self.code())
        name = self.web.names["acacia"].pop("facebook")
        self.tick()
        backup, before = self.back_up(), set(self.web.schedules)
        self.web.names["acacia"]["facebook"] = name
        self.tick()
        total = len(self.web.schedules)
        self.restore(backup)
        listed = self.listed()
        self.assertEqual((len(listed), sum("Acacia Roofing · Facebook Page" in line for line in listed)), (7, 7))
        for i in set(self.web.schedules) - before:
            del self.web.schedules[i]
        self.assertIn("COMPARED", self.cli("compare", answers=())[1])
        self.tick()
        self.check_no_duplicates(total)

    def test_a_backup_from_the_middle_of_scheduling_makes_no_duplicates(self):
        self.tick()
        self.comment("/approve " + self.code())
        self.web.fail["GET", "/v2/projects/703"] = 503
        self.tick()
        backup = self.back_up()
        self.web.fail.clear()
        self.tick()
        self.restore(backup)
        listed = self.listed()
        self.assertEqual(len(listed), 3)
        self.assertTrue(all("Wed Dec 02, 10:00 AM CT" in line for line in listed))
        self.tick()
        self.check_no_duplicates(35)

    def test_hank_can_keep_his_own_posts_and_is_asked_only_after_a_restore(self):
        self.approved()
        source = next(iter(self.web.schedules))
        self.web.schedules["copy"] = dict(self.web.schedules[source], scheduledAt="2026-12-19T16:00:00Z")
        code, text = self.cli("compare", answers=())  # nothing is on hold: no question
        self.assertEqual((code, text.count("Sat Dec 19")), (0, 1))
        backup = self.back_up()
        self.tick()
        self.restore(backup)
        self.assertEqual(self.cli("compare", answers=("",))[0], 1)
        self.assertTrue(self.data["compare"])
        self.assertEqual(self.cli("compare")[0], 0)
        self.assertFalse(self.data["compare"])
        self.assertIn("copy", self.web.schedules)

    def test_a_calendar_that_changes_or_cannot_be_read_keeps_the_hold(self):
        self.google_was_away()

        def answer(_):
            self.web.schedules.pop(next(iter(self.web.to_delete)))
            return "yes"

        self.web.to_delete = [i for i, s in self.web.schedules.items()
                              if s["draft"]["target"]["targetType"] == "googlebusiness"]
        with patch.object(self, "person", lambda _: answer):
            self.assertEqual(self.cli("compare")[0], 1)
        self.assertTrue(self.data["compare"])
        self.web.fail["GET", "/v2/schedules"] = 503
        code, text = self.cli("compare", answers=())
        self.assertEqual((code, "NOT DONE" in text), (1, True))
        sent = len(self.web.sent)
        self.assertFalse(self.tick())
        self.assertEqual((len(self.web.sent), self.data["compare"]), (sent, True))

    def test_any_command_after_a_restore_keeps_the_hold(self):
        self.google_was_away()
        self.now = MONDAY
        self.cli("remove", "704")
        sent = len(self.web.sent)
        self.tick()
        self.assertEqual(len(self.web.sent), sent)

    def test_a_ledger_without_its_mark_is_compared_before_the_first_post(self):
        self.approved()
        (self.root / "state.json").unlink()  # the ledger is lost, and the calendar is not
        self.repo.titles.clear()
        self.repo.comments.clear()
        self.tick()
        self.comment("/approve " + self.code())
        self.tick()
        self.assertEqual((len(self.web.sent), len(self.web.schedules)), (35, 35))


    def google(self):
        return sorted((i for i, s in self.web.schedules.items() if s["draft"]["target"]["targetType"] == "googlebusiness"),
                      key=lambda i: self.web.schedules[i]["scheduledAt"])

    def test_a_moved_post_that_is_kept_fills_its_slot(self):
        self.google_was_away()
        kept, *others = self.google()
        self.web.schedules[kept]["scheduledAt"] = "2026-12-01T22:00:00Z"
        for i in others:
            del self.web.schedules[i]
        code, text = self.cli("compare")
        self.assertEqual((code, text.count("fills the approved slot of 2026-11-30")), (0, 1))
        self.tick()
        self.assertEqual((len(self.web.schedules), len(self.google())), (35, 7))
        texts = [self.web.schedules[i]["draft"]["content"]["text"] for i in self.google()]
        self.assertEqual(len(set(texts)), 7)
        self.web.labels["701"] = []  # and its photo is watched like any other
        self.tick(MONDAY)
        self.assertNotIn(kept, self.web.schedules)

    def test_a_post_that_went_out_before_the_restore_is_not_posted_again(self):
        for compared in (True, False):
            with self.subTest(compared=compared):
                self.setUp()
                self.google_was_away()
                early, *others = self.google()
                self.web.schedules[early]["scheduledAt"] = "2026-11-29T18:00:00Z"
                self.web.publish(early)
                for i in others:
                    del self.web.schedules[i]
                self.now = SUNDAY + timedelta(hours=4)
                if compared:
                    self.assertIn("COMPARED", self.cli("compare", answers=())[1])
                self.tick()
                self.assertEqual((len(self.web.schedules), len(self.google())), (34, 6))
                self.assertIn("A1 · Google Business Profile · already published", self.mail[-1][2])

    def test_nothing_is_posted_while_the_published_posts_cannot_be_read(self):
        self.google_was_away()
        for i in self.google():
            del self.web.schedules[i]
        self.web.fail["GET", "/v2/posts"] = 503
        self.assertFalse(self.tick())
        self.assertEqual(self.cli("compare", answers=())[0], 1)
        self.assertEqual((self.google(), self.data["compare"]), ([], True))

    def test_a_kept_post_must_have_a_photo_the_mini_can_name(self):
        """The backup is older than the approval, so it knows no photo's address in Blotato."""
        self.tick()
        backup = self.back_up()
        self.comment("/approve " + self.code())
        self.tick()
        self.restore(backup)
        code, text = self.cli("compare", answers=())
        self.assertEqual((code, self.data["compare"]), (1, True))
        self.assertIn("could never withdraw them", text)
        for i, s in list(self.web.schedules.items()):
            if s["draft"]["accountId"].startswith("acacia"):
                del self.web.schedules[i]
        self.assertEqual(self.cli("compare")[0], 0)
        self.tick()
        self.check_no_duplicates(35)

    def test_a_reworded_post_is_kept_when_its_slot_is_left_out(self):
        self.google_was_away()
        kept, *others = self.google()
        for i in others:
            del self.web.schedules[i]
        self.web.schedules[kept]["draft"]["content"]["text"] = "My own words"
        self.web.schedules[kept]["scheduledAt"] = "2026-12-01T22:00:00Z"
        self.comment(f"/approve {self.code()} drop A1-gbp")
        self.tick()
        self.assertEqual(self.cli("compare")[0], 0)
        self.tick()
        self.tick()
        self.assertIn(kept, self.web.schedules)
        self.assertEqual(len(self.google()), 7)


class OnHold(CommandLine):
    """First start with a post made by hand in the calendar: the approval waits, and can still be corrected."""

    def setUp(self):
        super().setUp()
        self.web.schedules["mine"] = dict(
            draft=dict(accountId="mine", target={"targetType": "facebook"}, content=dict(text="By hand", mediaUrls=[])),
            scheduledAt="2026-11-29T19:00:00Z", sid="mine")
        self.tick()
        self.comment("/approve " + self.code())
        self.tick(SUNDAY + timedelta(minutes=15))

    def test_a_correction_while_nothing_was_sent_is_used(self):
        self.assertIn("a new /approve comment on the preview still replaces", str(self.mail))
        self.comment(f"/approve {self.code()} drop A2")
        self.tick(SUNDAY + timedelta(hours=2))
        self.assertEqual(self.web.sent, [])
        self.assertEqual(self.cli("compare")[0], 0)
        self.tick()
        self.assertEqual((len(self.web.sent), set(self.statuses("acacia/2026-12-01").values())), (32, {"dropped"}))

    def test_what_any_line_left_out_stays_out(self):
        self.comment(f"/approve {self.code()} drop A2 A99")  # unreadable, but A2 is clear
        self.tick()
        self.comment(f"/approve {self.code()} drop E1", edited=True)
        self.comment(f"/approve {self.code()} drop A3-gbp")
        self.tick()
        self.repo.comments[1].clear()  # and also when a line is deleted
        self.comment(f"/approve {self.code()}")
        del self.web.schedules["mine"]
        self.tick(SUNDAY + timedelta(hours=5))
        self.assertEqual(len(self.web.sent), 35 - 3 - 2 - 1)

    def test_an_unreadable_correction_or_a_deleted_approval_schedules_nothing(self):
        del self.web.schedules["mine"]
        self.comment(f"/approve {self.code()} drop A99")
        self.tick()
        self.assertEqual(self.web.sent, [])
        self.repo.comments[1].clear()
        self.tick()
        self.assertEqual(self.web.sent, [])
        self.assertIn("the comment is gone", self.mail[-1][2])
        self.comment(f"/approve {self.code()}")
        self.tick()
        self.assertEqual(len(self.web.sent), 35)


class LeftOutLater(CommandLine):
    def test_a_post_without_a_photo_and_one_that_cannot_be_deleted(self):
        self.web.labels, self.eden_file = {}, b"eden file"
        self.approved()
        count = len(self.web.schedules)
        self.comment(f"/approve {self.code()} drop A3-fb")
        self.web.fail["DELETE", "/v2/schedules"] = 503
        self.tick()
        self.assertIn("NOT DELETED, delete it in Blotato's calendar now: 2026-12-02 · Facebook Page", self.mail[-1][2])
        mails = len(self.mail)
        self.tick()
        self.assertEqual(len(self.mail), mails)
        self.web.fail.clear()
        self.tick()  # tried again until it is gone
        self.assertEqual(len(self.web.schedules), count - 1)
        self.assertIn("Deleted: 2026-12-02 · Facebook Page", self.mail[-1][2])


class TwoPhotos(CommandLine):
    """Hank adds Tuesday's photo to Wednesday's Facebook post."""

    def setUp(self):
        super().setUp()
        for n in ("102", "103"):
            self.web.photos[n]["project_id"] = 702
        self.approved()
        self.tick(MONDAY)
        posts = self.data["posts"]
        tuesday = posts["acacia/2026-12-01/facebook"]["media"]
        self.both = next(i for i in self.of("acacia/2026-12-02/facebook")
                         if self.web.schedules[i]["draft"]["target"]["targetType"] == "facebook")
        self.tuesday = self.of("acacia/2026-12-01/facebook")
        self.web.schedules[self.both]["draft"]["content"]["mediaUrls"].append(tuesday)
        self.tick(datetime(2026, 12, 1, 12, tzinfo=CT))

    def test_the_public_posts_are_named_and_the_shared_one_is_handled_once(self):
        for i in self.tuesday:
            self.web.publish(i)
        self.web.labels["702"] = []
        self.assertTrue(self.tick(datetime(2026, 12, 1, 13, 30, tzinfo=CT)))
        body = self.mail[-1][2]
        self.assertEqual((body.count("ALREADY PUBLISHED"), body.count("Deleted: ")), (3, 3))
        self.assertEqual(body.count("2026-12-02 · facebook"), 1)
        self.assertNotIn("needs attention", str(self.subjects()))
        self.assertEqual(len(self.web.schedules), 35 - 6)

    def test_only_the_added_photo_is_withdrawn(self):
        self.assertEqual(self.cli("remove", self.code(), "A2")[0], 0)
        self.assertNotIn(self.both, self.web.schedules)
        self.assertEqual(self.data["posts"]["acacia/2026-12-02/facebook"]["status"], "withdrawn")
        self.assertEqual(len(self.web.schedules), 35 - 4)

    def test_the_other_way_round_too(self):
        """Whichever photo's address comes first, the post stays the one it was approved as."""
        wednesday = self.data["posts"]["acacia/2026-12-02/instagram"]["media"]
        both = next(i for i in self.tuesday if self.web.schedules[i]["draft"]["target"]["targetType"] == "instagram")
        self.web.schedules[both]["draft"]["content"]["mediaUrls"].append(wednesday)
        self.assertEqual(self.cli("remove", self.code(), "A3")[0], 0)
        self.assertEqual(self.data["posts"]["acacia/2026-12-01/instagram"]["status"], "withdrawn")
        self.assertEqual(self.data["posts"]["acacia/2026-12-01/facebook"]["status"], "scheduled")
        self.assertEqual(len(self.web.schedules), 35 - 4)

    def test_a_check_that_breaks_off_marks_nothing_as_told(self):
        for i in self.tuesday:
            self.web.publish(i)
        self.web.labels["702"] = []
        now = datetime(2026, 12, 1, 13, 30, tzinfo=CT)

        def broken(*args, **more):
            sweep_module.sweep(*args, **more)
            raise KeyError("x")

        with patch("social.runtime.sweep", broken):
            self.assertFalse(self.tick(now))
        self.assertNotIn("ALREADY PUBLISHED", str(self.mail))
        self.tick(now + timedelta(minutes=15))
        self.assertEqual(str(self.mail).count("ALREADY PUBLISHED"), 3)


class RemoveMoved(CommandLine):
    def setUp(self):
        super().setUp()
        self.approved()
        self.now = MONDAY
        self.web.photos["102"]["project_id"] = 703  # after the approval, and before the next check

    def test_remove_by_job_finds_a_photo_that_was_moved_there(self):
        code, text = self.cli("remove", "703")
        self.assertEqual((code, len(self.web.schedules)), (0, 35 - 6))
        self.assertEqual(self.data["removed"], ["companycam/102", "companycam/103"])

    def test_the_old_job_number_still_works(self):
        self.assertEqual(self.cli("remove", "702")[0], 0)
        self.assertEqual(len(self.web.schedules), 35 - 3)

    def test_without_companycam_it_deletes_what_it_knows_and_does_not_confirm(self):
        self.web.fail["GET", "/v2/projects"] = 503
        code, text = self.cli("remove", "703")
        self.assertEqual((code, len(self.web.schedules)), (1, 35 - 3))
        self.assertIn("did not say which photos are in job 703 now", text)
        self.assertNotIn("\nCONFIRMED", text)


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
    def twin(self, name, other):
        """Two Google locations under one login, and config.json points to the wrong one."""
        cfg = self.cfg["brands"]["acacia"]["targets"]["googlebusiness"]
        cfg.update(locationId="accounts/1/locations/12", name=other)
        self.web.names["acacia"]["googlebusiness"] = name
        real = self.web.blotato

        def twin(method, path, query, body):
            answer = real(method, path, query, body)
            if path.endswith(cfg["accountId"] + "/subaccounts"):
                answer["items"].append(dict(answer["items"][0], id="accounts/1/locations/21", name=other))
            return answer

        self.web.blotato = twin

    def test_two_places_whose_names_look_the_same_get_nothing(self):
        for wrong in ("Roofing North", "Roofing  North", "roofing\u00a0north"):
            with self.subTest(wrong=wrong):
                self.setUp()
                self.twin(wrong, "Roofing North")
                code, text = self.cli("check-accounts")
                self.assertEqual(code, 1)
                self.assertIn("ID accounts/1/locations/12: one of two places with the same name", text)
                self.approved()
                self.assertEqual((self.web.to("googlebusiness"), len(self.web.sent)), ([], 28))

    def test_check_accounts_neither_waits_nor_needs_the_ledger(self):
        with State(self.root):
            code, text = self.command("check-accounts", answers=())
        self.assertEqual((code, text.count("OK      ")), (0, 5))
        self.cfg["brands"]["eden"]["targets"]["facebook"]["name"] = "Another Page"
        code, text = self.command("check-accounts", answers=())
        self.assertEqual((code, text.count("NOT OK  ")), (1, 1))
        self.assertIn("not the account named in config.json", text)
        self.assertNotIn("eden facebook", text)  # what Blotato says is not offered as something to copy
        del self.cfg["brands"]["eden"]["targets"]["facebook"]["name"]
        self.assertIn("brands.eden.targets.facebook.name is missing", self.command("check-accounts", answers=())[1])

    def test_swapped_accounts_get_nothing(self):
        """Neither handle names a brand, so only the names Hank read on the profiles can tell."""
        names, brands = self.web.names, self.cfg["brands"]
        names["eden"]["instagram"], names["acacia"]["instagram"] = "hillside_one", "hillside_two"
        self.confirm()
        self.web.cfg = json.loads(json.dumps(self.cfg))  # Blotato itself does not change
        one, two = (brands[b]["targets"]["instagram"] for b in ("eden", "acacia"))
        one["accountId"], two["accountId"] = two["accountId"], one["accountId"]
        self.approved()
        self.assertEqual(self.web.to("instagram"), [])
        self.assertEqual(len(self.web.to("facebook")), 14)
        self.assertIn("Social · Stay Eden · Instagram is not the account named in config.json", self.subjects())

    def test_spaces_capitals_and_the_at_sign_make_no_difference(self):
        self.cfg["brands"]["eden"]["targets"]["facebook"]["name"] = "EDEN  Facebook "
        self.cfg["brands"]["eden"]["targets"]["instagram"]["name"] = "@Eden instagram"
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
                run.side_effect = subprocess.TimeoutExpired("security", 60)  # macOS asks for access and nobody is there
                with self.assertRaisesRegex(MissingKey, name + " could not be read"):
                    secret(name)
                self.assertLessEqual(run.call_args.kwargs["timeout"], 60)


class Recovery(Case):
    def test_restoring_a_backup_pauses_clears_the_calendar_and_starts_a_new_preview(self):
        text = (Path(__file__).parents[1] / "README.md").read_text()
        part = text.split("### Restore the ledger from a backup", 1)[1].split("\n## ", 1)[0]
        steps = ["launchctl disable", "Put the whole", "social.cli compare", "delete the posts", "launchctl enable"]
        self.assertEqual(sorted(steps, key=part.index), steps)

