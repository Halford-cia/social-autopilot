"""Transport, approvals repository, ledger, config, captions and the command line."""

import base64
import json
import subprocess
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import Mock, patch

from base import JPEG, Case, config

from social import cli
from social.api import Blotato, pages
from social.claude import SONNET
from social.editorial import CARDS, PATTERNS, material, validate_caption
from social.issues import Issues
from social.mail import send_email
from social.planner import caption, identity, plan, render, verify_copy, week_cards
from social.runtime import EXAMPLE, State, check_destinations, validate_config
from social.sources import blob_sha, check, validate_sources
from social.writing import write_week

WEEK = date(2026, 11, 30)
PHOTO = {"sha": "0" * 64, "link": "https://example.invalid/a.jpg", "source": {}}


def names(brand):
    return {p: dict(t, name=p) for p, t in config()["brands"][brand]["targets"].items()}


def week(brand, photo=PHOTO, start=WEEK, **options):
    return plan(brand, start, lambda *_: photo, names(brand), **options)


class Transport(Case):
    def test_upload_sends_clean_bytes_and_no_key_to_storage(self):
        ticket = {"presignedUrl": "https://storage.example/u?sig=x", "publicUrl": "https://storage.example/a.jpg"}
        send = Mock(side_effect=[ticket, b""])
        self.assertEqual(Blotato("fixture", send).upload(JPEG), "https://storage.example/a.jpg")
        one, two = send.call_args_list
        self.assertEqual(one.args[0:2], ("POST", "https://backend.blotato.com/v2/media/uploads"))
        self.assertEqual(json.loads(one.args[3]), {"filename": "photo.jpg"})
        self.assertNotIn("blotato-api-key", two.args[2])
        self.assertEqual(two.args[3], JPEG)

    def test_only_posts_uploads_and_schedule_deletes_can_be_written(self):
        send = Mock()
        client = Blotato("fixture", send)
        for path in ("/comments", "/messages", "/reviews", "/comments/c/reply"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                client.post(path, {})
        for path in ("/schedules", "/schedules/", "/schedules/a/b", "/posts/a", "/users/me/accounts/a"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                client.delete(path)
        send.assert_not_called()
        client.delete("/schedules/a")
        self.assertEqual(send.call_args.args[:2], ("DELETE", "https://backend.blotato.com/v2/schedules/a"))

    def test_cursor_repetition_fails(self):
        with self.assertRaises(ValueError):
            list(pages(Mock(return_value={"items": [1], "cursor": "same"}), "/schedules"))

    def test_mail_text_and_recipient_travel_only_on_stdin(self):
        text = 'Olá! "Question"\nWhat about Friday?'
        with patch("social.mail.subprocess.run") as run:
            send_email("operator@example.invalid", "Subject", text)
            for bad in (None, "nobody", "a@b, c@d"):
                with self.assertRaises(ValueError):
                    send_email(bad, "Subject", text)
        run.assert_called_once()
        self.assertNotIn("operator@", str(run.call_args.args))
        self.assertNotIn("Friday", str(run.call_args.args))
        self.assertEqual(json.loads(run.call_args.kwargs["input"])["body"], text)
        self.assertEqual(run.call_args.kwargs["stderr"], subprocess.DEVNULL)


class Repository(Case):
    def issues(self):
        issues = Issues.__new__(Issues)
        issues.base, issues.web, issues.actor = "repos/owner/ops", "https://github.com/owner/ops", 9
        return issues

    def read(self, comments=(), **edit):
        issue = {"body": "preview", "state": "OPEN", "author": {"databaseId": 9},
                 "comments": {"pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": list(comments)}} | edit
        with patch.object(Issues, "api", return_value={"data": {"repository": {"issue": issue}}}):
            return self.issues().read(5)

    CLEAN = dict(lastEditedAt=None, editor=None, includesCreatedEdit=False, timelineItems={"nodes": []})

    def closed_by(self, *actors, **more):
        return self.CLEAN | {"timelineItems": {"nodes": [{"actor": a and {"databaseId": a}} for a in actors]}} | more

    def test_an_edit_is_not_a_closing(self):
        """C369: a note added to the open issue deleted an approved week."""
        seen = self.read(**self.CLEAN)
        self.assertEqual((seen["closed"], seen["open"], seen["body"]), (False, True, "preview"))
        for change in [dict(lastEditedAt="2099-12-01T10:00:00Z"), dict(editor={"login": "x"}), dict(includesCreatedEdit=True)]:
            seen = self.read(**self.CLEAN | change)
            self.assertEqual((seen["closed"], seen["open"], seen["body"]), (False, True, None))
            self.assertTrue(self.read(**self.closed_by(123, state="CLOSED") | change)["closed"])

    def test_a_closing_counts_for_good_and_the_minis_own_never(self):
        for actors, state, closed in [((123,), "CLOSED", True), ((123,), "OPEN", True), ((9, 123), "CLOSED", True),
                                      ((None,), "CLOSED", True), ((9,), "CLOSED", False), ((9, 9), "OPEN", False)]:
            with self.subTest(actors=actors, state=state):
                seen = self.read(**self.closed_by(*actors, state=state))
                self.assertEqual(seen["closed"], closed)
                self.assertEqual(seen.get("open"), None if closed else state == "OPEN")

    def test_an_unclear_answer_is_an_error_and_never_reads_as_closed(self):
        """Closing takes posts down, so another login or a missing event must not look like it."""
        for change in [dict(author={"databaseId": 8}), dict(author=None), dict(timelineItems=None), dict(state="CLOSED")]:
            with self.subTest(change=change), self.assertRaises(Exception):
                self.read(**self.CLEAN | change)

    def test_comment_edits_are_marked(self):
        def edited(**edit):
            node = dict(id="IC_1", body="/approve x", createdAt="2026-11-28T12:00:00Z", author={"databaseId": 123}, **edit)
            return self.read([node], **self.CLEAN)["comments"][0]["edited"]

        self.assertIs(edited(**self.CLEAN), False)
        self.assertTrue(edited(**self.CLEAN | {"editor": {"login": "moderator"}}))
        self.assertTrue(edited())

    def test_a_dead_preview_is_closed(self):
        with patch("social.issues.subprocess.run", return_value=Mock(returncode=0, stdout="{}")) as run:
            self.issues().close(5)
        self.assertEqual(run.call_args.args[0], ["gh", "api", "repos/owner/ops/issues/5", "--method", "PATCH", "--input", "-"])
        self.assertEqual(json.loads(run.call_args.kwargs["input"]), {"state": "closed"})

    def test_a_public_repository_is_refused(self):
        """And Hank's own login. Neither may write or approve a preview, and both can still see a closing."""
        for private, approver in ((False, 123), (True, 9)):
            with patch.object(Issues, "api", return_value={"private": private, "id": 9}):
                issues = Issues("owner/ops")
                with self.assertRaises(ValueError):
                    issues.check(approver)
        with patch.object(Issues, "api", return_value={"private": True, "id": 9}):
            Issues("owner/ops").check(123)

    def test_photo_is_stored_once_and_a_different_file_is_refused(self):
        path = "photos/2026-11-30/a.jpg"
        with patch("social.issues.subprocess.run") as run:
            run.return_value = Mock(returncode=0, stdout="{}")
            link = self.issues().photo(path, JPEG)
            self.assertEqual(link, "https://github.com/owner/ops/blob/HEAD/" + path)
            self.assertIn("PUT", run.call_args.args[0])
            self.assertEqual(base64.b64decode(json.loads(run.call_args.kwargs["input"])["content"]), JPEG)
            for sha, fails in [(blob_sha(JPEG), False), ("other", True)]:
                run.side_effect = [Mock(returncode=1), Mock(returncode=0, stdout=json.dumps({"sha": sha}))]
                if fails:
                    with self.assertRaises(RuntimeError):
                        self.issues().photo(path, JPEG)
                else:
                    self.assertEqual(self.issues().photo(path, JPEG), link)


class Setup(Case):
    def test_lock_restart_and_later_ledger_fields(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        with State(root) as store:
            store.data["posts"]["row"] = {"status": "uncertain"}
            store.save()
            with self.assertRaises(BlockingIOError), State(root):
                pass
        saved = json.loads((root / "state.json").read_text())
        del saved["outbox"]
        (root / "state.json").write_text(json.dumps(saved))
        with State(root) as store:
            self.assertEqual((store.data["posts"]["row"]["status"], store.data["outbox"]), ("uncertain", []))

    def test_config(self):
        validate_config(config())
        for change in [
            lambda c: c.update(approverId=0),
            lambda c: c.update(notificationEmail="<Hank's private email>"),
            lambda c: c["brands"]["acacia"].update(photoPermissionTag=" "),
            lambda c: c["brands"]["eden"]["targets"].update(instagram=c["brands"]["acacia"]["targets"]["instagram"]),
            lambda c: c["brands"]["acacia"]["targets"].pop("googlebusiness"),
            lambda c: c["brands"]["eden"]["targets"]["facebook"].update(pageId="<eden-page>"),
        ]:
            cfg = config()
            change(cfg)
            with self.assertRaises(ValueError):
                validate_config(cfg)
        for change, told in [
            (lambda c: c["brands"]["acacia"].pop("photoPermissionTag"), "brands.acacia.photoPermissionTag is missing"),
            (lambda c: c["brands"]["acacia"].update(photoPermissionTag=""), "brands.acacia.photoPermissionTag is blank"),
            (lambda c: c["brands"]["acacia"].update(photoPermisionTag=c["brands"]["acacia"].pop("photoPermissionTag")),
             "brands.acacia.photoPermisionTag is not a setting; check its spelling; "
             "brands.acacia.photoPermissionTag is missing"),
            (lambda c: c["brands"]["eden"]["targets"]["facebook"].pop("name"), "brands.eden.targets.facebook.name is missing"),
            (lambda c: c.update(brands=[]), "brands is not a group of settings"),
            (lambda c: c["claude"].update(maxTokensPerRun="16000"), "claude.maxTokensPerRun must be a whole number"),
            (lambda c: c.update(brief="<path>"), "brief is not filled in"),
        ]:
            cfg = config()
            change(cfg)
            with self.assertRaises(ValueError) as caught:
                validate_config(cfg)
            self.assertEqual(str(caught.exception), told)
        with self.assertRaises(ValueError):
            validate_config(json.loads(EXAMPLE.read_text()))  # placeholders are not a config

    def test_a_destination_named_for_the_other_brand_is_left_out(self):
        cfg = config()
        api = Mock()
        targets = cfg["brands"]["eden"]["targets"]
        targets["facebook"]["name"] = "Stay Eden"
        accounts = [dict(id=targets["instagram"]["accountId"], platform="instagram", username="acacia_roofing"),
                    dict(id=targets["facebook"]["accountId"], platform="facebook")]
        page = dict(id=targets["facebook"]["pageId"], accountId=targets["facebook"]["accountId"], name="Stay Eden")
        api.get.side_effect = lambda path: {"items": [page] if path.endswith("subaccounts") else accounts}
        resolved, problems = check_destinations("eden", cfg, api)
        self.assertEqual(resolved, {"facebook": dict(targets["facebook"], name="Stay Eden")})
        self.assertEqual(problems, [("instagram", "named for the other brand")])

    def test_sweep_command_needs_no_repository_or_claude(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (root / "config.json").write_text(json.dumps(config()))
        with (
            patch.object(sys, "argv", ["social", "sweep", "--config", str(root / "config.json")]),
            patch("social.cli.DATA", root),
            patch("social.cli.secret", return_value="k"),
            patch("social.cli.Issues", side_effect=AssertionError("GitHub call")),
            patch("social.cli.Blotato") as api,
            patch("builtins.print"),
        ):
            api.return_value.get.return_value = {"items": []}
            self.assertEqual(cli.main(), 0)
        self.assertEqual({c.args for c in api.return_value.get.call_args_list}, {("/schedules",)})


class Captions(Case):
    def test_plan_and_preview(self):
        for brand, feeds in [("eden", 2), ("acacia", 3)]:
            batch = week(brand)
            self.assertEqual(len({d["text"] for d in batch["days"]}), 7)
            self.assertTrue(all(len(d["platforms"]) == feeds for d in batch["days"]))
            self.assertIn("/approve " + identity([batch]), render([batch]))
            verify_copy(batch)
            batch["days"][1]["text"] += " Our guest said this is the best!"
            with self.assertRaises(ValueError):
                verify_copy(batch)
        with self.assertRaises(ValueError):
            week("eden", start=date(2026, 12, 1))

    def test_no_week_says_anything_twice(self):
        for brand, cards in CARDS.items():
            changed = 0
            for n in range(len(cards)):
                chosen = week_cards(brand, WEEK + timedelta(days=7 * n))
                self.assertEqual(len({material(brand, card)["fact"] for card in chosen}), 7)
                changed += chosen != [(7 * n + day) % len(cards) for day in range(7)]
            self.assertEqual(changed, 4 if brand == "eden" else 0)

    def test_a_day_with_no_card_left_stays_empty_and_the_preview_says_so(self):
        few = [card for card in CARDS["eden"] if card[0] in ("serenity", "tavern", "walnut")]
        with patch.dict(CARDS, eden=few):
            batch = week("eden")
            self.assertEqual([len(d["platforms"]) for d in batch["days"]], [2, 2, 2, 0, 0, 0, 0])
            text = render([batch, week("acacia")])
        self.assertEqual(text.count("No post: every card would repeat words or a photo of this week."), 4)

    def test_no_photo_no_instagram_and_daylight_saving(self):
        batch = week("acacia", None, date(2027, 3, 8))
        self.assertEqual((batch["days"][0]["time"][-6:], batch["days"][-1]["time"][-6:]), ("-06:00", "-05:00"))
        self.assertEqual(batch["days"][0]["platforms"], ["facebook", "googlebusiness"])

    def test_code_covers_text_photo_time_account_and_ending(self):
        code = identity([week("eden")])
        self.assertEqual(code, identity([week("eden")]))
        self.assertNotEqual(code, identity([week("eden", PHOTO | {"sha": "1" * 64})]))
        for change in (lambda b: b["days"][0].update(time="x"), lambda b: b["destinations"]["facebook"].update(pageId="x")):
            batch = week("eden")
            change(batch)
            self.assertNotEqual(code, identity([batch]))
        with patch("social.planner.BOOK", "https://example.org/new"):
            self.assertNotEqual(code, identity([week("eden")]))

    def test_claude_captions_must_stay_on_the_reviewed_facts(self):
        good = [d["text"] for d in week("eden")["days"]]
        good[0] = (
            "Which would you pick first, a long soak or a suspended king bed? Treehouse Serenity Dome has room for two."
        )
        writer = Mock()
        writer.generate.return_value = json.dumps(good)
        self.assertEqual(write_week("eden", WEEK, list(range(7)), writer), good)
        self.assertEqual(writer.generate.call_args.args[0], SONNET)
        for brand in ("eden", "acacia"):
            texts = [d["text"] for d in week(brand)["days"]]
            for bad in [texts[:-1], texts[::-1], [texts[0] + " Only $75!"] + texts[1:]]:
                writer.generate.return_value = json.dumps(bad)
                with self.assertRaises(ValueError):
                    write_week(brand, WEEK, list(range(7)), writer)

    def test_source_drift_blocks(self):
        with self.assertRaises(ValueError):
            validate_sources("eden", b"updated brief")


class Facts(Case):
    LIMIT = 400  # starts Node three times

    def test_acacia_marketing_facts_accept_every_caption_and_reject_banned_claims(self):
        cfg = json.loads(EXAMPLE.read_text())
        if not Path(cfg["acaciaRepo"]).expanduser().is_dir():
            self.skipTest("Acacia facts checkout is not installed")
        rendered = set()
        for card, (_, original) in enumerate(CARDS["acacia"]):
            entry = material("acacia", card)
            variants = {original, entry["fact"]}
            for pattern in PATTERNS["acacia"]:
                hook = pattern.format(a=entry["topics"][0])
                variants.update([hook + " " + entry["fact"], entry["fact"] + " " + hook])
            for text in variants:
                validate_caption("acacia", card, text)
                rendered.add(caption("acacia", {"text": text}, "facebook"))
        check("acacia", cfg, rendered)
        for banned in ("Every inspection starts on the roof.", "What the adjuster pays upfront is all you get."):
            with self.subTest(claim=banned), self.assertRaises(subprocess.CalledProcessError):
                check("acacia", cfg, [banned])


class Runbook(Case):
    def test_pause_survives_a_login_and_warns_about_the_sweep(self):
        text = (Path(__file__).parents[1] / "README.md").read_text()
        pause, resume = text.split("To pause the Mini", 1)[1].split("To resume", 1)
        self.assertLess(pause.index("launchctl disable"), pause.index("launchctl bootout"))
        self.assertIn("permission sweep", pause)
        resume = resume.split("```", 2)[1]
        self.assertLess(resume.index("launchctl enable"), resume.index("launchctl bootstrap"))
