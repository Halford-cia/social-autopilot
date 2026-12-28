"""The promises Hank relies on: cancelling, withdrawing a photo, the right accounts, honest commands."""

import json
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import Mock, patch

from base import SUNDAY, Case, Mini

from social import cli
from social.api import secret
from social.planner import CT
from social.runtime import State

MONDAY = SUNDAY + timedelta(days=1)


class CommandLine(Mini):
    """The commands Hank types, against the same simulated services."""

    def cli(self, *args, answers=()):
        answer = self.command(*args, answers=answers)
        with State(self.root) as store:
            self.data = store.data
        return answer

    def command(self, *args, answers=()):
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
        code, text = self.cli("remove", "a4")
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
            code, text = self.cli("remove", "A4")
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

    def test_a_number_used_in_two_weeks_asks_which(self):
        self.web.photos = dict(reversed(self.web.photos.items()))  # next week's photos in another order
        self.tick(datetime(2026, 12, 6, 9, tzinfo=CT))
        code, text = self.cli("remove", "A7")
        self.assertEqual(code, 1)
        self.assertIn("--week 2026-11-30", text)
        self.assertEqual(self.cli("remove", "A7", "--week", "2026-11-30")[0], 0)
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


class Accounts(CommandLine):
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
        steps = ["launchctl disable", "delete every", "new-preview", "launchctl enable"]
        self.assertEqual(sorted(steps, key=part.index), steps)

