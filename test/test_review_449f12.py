"""Round-12 fixes: an edited issue never moves an approval to another Page, a withdrawn latest approval
never revives an earlier one, and a Page held only by an outage keeps its approval after an upgrade.

The reproductions run the real round-six code (`c479bc6`) from this repository's history, then this
version, for both brands. The property tests add Blotato outages, closures, edited commands, edited
issue text and same-name Pages to the random weeks, including weeks that start on the earlier releases.
Every provider is simulated: nothing calls Blotato, Anthropic, CompanyCam or GitHub.
"""

import random
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from social.planner import TIMES
from test_review_449f11 import FEEDS, LOGINS, SUNDAY, WEEK, Scenario, Timed, slot_times


class FullScenario(Scenario):
    """Scenario whose random actions include every ordinary thing Hank or Blotato can do, on the old
    release as well: outages, closures, edited commands, edited issue text and same-name Pages."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # The production reader returns no text for an issue GitHub reports as edited. Half of the
        # random text edits carry that report; the other half model a reader that sees only the text.
        self.flagged, self.originals = set(), {}
        unflagged = self.issues.read
        self.issues.read = lambda n: ("", []) if n in self.flagged else unflagged(n)

    def old(self):
        return self.social.__name__ != "social"

    def twin(self, brand):
        """Facebook moves to another connected Page with the same display name as the current one."""
        target = self.cfg["brands"][brand]["targets"]["facebook"]
        login = LOGINS[(brand, "facebook")]
        name = self.world.subs[login].get(target["pageId"]) or ("Stay Eden" if brand == "eden" else "Acacia Roofing")
        self.fresh += 1
        page = f"{brand[0]}-page{self.fresh}"
        self.world.subs[login][page] = name
        self.log.append(("twin", brand, page))
        self.set_target(brand, "facebook", {"accountId": login, "pageId": page})

    def edit_body(self, n):
        """Someone with write access edits the issue text: a Page ID swapped for another connected Page
        with the same name when there is one, otherwise a wording change."""
        body = self.issues.bodies[n]
        original = self.originals.setdefault(n, body)
        self.log.append(("edit-body", n))
        self.oracle.revoke(n)
        if self.rng.random() < 0.5:
            self.flagged.add(n)
        for pages in self.world.subs.values():
            for page, name in pages.items():
                twins = [p for p, other in pages.items() if p != page and other == name]
                if f"`{page}`" in body and twins:
                    edited = body.replace(f"`{page}`", f"`{self.rng.choice(twins)}`")
                    if edited != original:  # text-only edits never restore the bot's exact text
                        self.issues.bodies[n] = edited
                        return
        self.issues.bodies[n] = body.replace("Central Time", "Central time", 1)

    def random_action(self):
        rng = self.rng
        brand = rng.choice(("acacia", "eden"))
        feed = rng.choice(FEEDS[brand])
        roll = rng.random()
        open_issues = [n for n in self.week_issues() if not self.issues.comments.get(n)]
        approved = [n for n in self.week_issues() if self.issues.comments.get(n)]
        if roll < 0.36 and open_issues:
            self.approve(rng.choice(open_issues))
        elif roll < 0.52:
            # Round six posted a feed changed back under Sunday's approval (kept after an upgrade).
            self.change(brand, feed, back=not self.old() and rng.random() < 0.3, mistype=rng.random() < 0.25)
        elif roll < 0.58:
            self.twin(brand)
        elif roll < 0.63:
            self.correct_typo(brand, feed)
        elif roll < 0.68:
            self.rename(brand, feed)
        elif roll < 0.78:
            self.toggle(brand, feed)
        elif roll < 0.84 and approved:
            self.close(rng.choice(approved))
        elif roll < 0.88 and approved:
            self.edit(rng.choice(approved))
        elif roll < 0.94 and approved:
            self.edit_body(rng.choice(approved))
        elif not self.old():
            self.upgrade()  # a restart on this version


class FullProperty(Timed):
    """Random weeks with every ordinary action, on this version and across an upgrade, both brands."""

    def test_random_weeks_with_outages_closures_and_edits(self):
        for seed in range(12):
            with self.subTest(seed=seed):
                self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
                week = FullScenario(self, random.Random(5000 + seed))
                week.run(actions=(1, 3))
                self.assertGreater(week.checked, 20)

    def run_from(self, commit, seeds):
        for seed in seeds:
            with self.subTest(commit=commit, seed=seed):
                self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
                rng = random.Random(seed)
                week = FullScenario(self, rng, start=commit)
                cut = slot_times()[rng.randint(3, 9)]
                week.run(upgrade_at=cut, actions=(1, 4))
                self.assertGreater(week.checked, 3)

    def test_round_six_weeks_with_outages_closures_and_edits_then_this_version(self):
        self.run_from("c479bc6", range(7000, 7016))

    def test_post_only_weeks_with_outages_closures_and_edits_then_this_version(self):
        self.run_from("547d94f", range(8000, 8008))

    def test_reproduction_shapes_with_random_timing_order_and_noise(self):
        """Each round-12 reproduction as a random week: brand, slots, withdrawal kind, whether the
        upgrade comes before or after it, and unrelated actions on the other brand all vary. Every
        submission after the upgrade is compared with the model."""
        kinds = ("edited-to-twin", "withdrawn-latest", "outage-approved")
        for seed in range(24):
            kind = kinds[seed % 3]
            with self.subTest(seed=seed, kind=kind):
                self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
                rng = random.Random(9000 + seed)
                week = FullScenario(self, rng, start="c479bc6")
                brand = rng.choice(("eden", "acacia"))
                other = "acacia" if brand == "eden" else "eden"
                steps = self.shape(week, kind, brand, rng)
                week.tick(SUNDAY, check=False)
                for n in week.week_issues():
                    week.approve(n)
                slots = slot_times()
                start = rng.randint(0, 3)
                for k, slot in enumerate(slots):
                    week.tick(slot)
                    following = slots[k + 1] if k + 1 < len(slots) else slot + timedelta(hours=3)
                    if k < start or following - slot < timedelta(minutes=75):
                        continue
                    moment = slot + timedelta(minutes=35)
                    for _ in range(rng.randint(1, 2) if steps else 0):
                        if steps:
                            steps.pop(0)()
                            week.tick(moment)
                            moment += timedelta(minutes=2)
                    if rng.random() < 0.3:  # unrelated activity on the other brand
                        feed = rng.choice(FEEDS[other])
                        rng.choice((lambda: week.change(other, feed), lambda: week.toggle(other, feed),
                                    lambda: week.rename(other, feed)))()
                        week.tick(moment)
                self.assertFalse(steps, "the week ended before the shape completed")
                self.assertFalse(week.old(), "never upgraded")

    @staticmethod
    def shape(week, kind, brand, rng):
        """The scripted actions of one reproduction; each runs between two slots."""
        def latest():
            return week.mini.ledger()["batches"][f"{brand}/{WEEK}"]["replacement"]["issue"]

        def approve_latest():
            marks.append(latest())
            week.approve(marks[-1])

        marks = []
        withdraw = rng.choice(("close", "edit", "edit_body"))
        if kind == "edited-to-twin":
            steps = [lambda: week.change(brand, "facebook")]
            if rng.random() < 0.5:
                steps.append(lambda: week.change(brand, "instagram", mistype=True))
            steps += [approve_latest, lambda: week.twin(brand)]
            if rng.random() < 0.75:
                steps.append(lambda: week.edit_body(marks[0]))
            steps.append(week.upgrade)
        elif kind == "withdrawn-latest":
            steps = [lambda: week.change(brand, "facebook"), approve_latest,
                     lambda: week.change(brand, "instagram"), approve_latest,
                     lambda: week.change(brand, "instagram")]
            ending = [lambda: getattr(week, withdraw)(marks[-1]), week.upgrade]
            steps += ending if rng.random() < 0.6 else ending[::-1]
        else:
            steps = [lambda: week.change(brand, "facebook")]
            if rng.random() < 0.5:
                steps.append(lambda: week.change(brand, "instagram"))
            steps += [approve_latest, lambda: week.toggle(brand, "facebook"),
                      lambda: week.change(brand, "instagram"), approve_latest,
                      lambda: week.toggle(brand, "facebook"), week.upgrade]
        return steps


class Round12(Timed):
    """The three round-12 reproductions, each on both brands, starting on the real round-six code."""

    def week(self):
        week = FullScenario(self, random.Random(0), start="c479bc6")
        week.tick(SUNDAY, check=False)
        for n in week.week_issues():
            week.approve(n)
        return week

    @staticmethod
    def slots(brand):
        return [(SUNDAY + timedelta(days=1 + i)).replace(hour=h, minute=m) for i, (h, m) in enumerate(TIMES[brand])]

    @staticmethod
    def correction(week, brand):
        return week.mini.ledger()["batches"][f"{brand}/{WEEK}"]["replacement"]["issue"]

    @staticmethod
    def posts(week, brand, feed, since):
        return [b["post"] for when, b in week.world.sent if when >= since and b["post"]["target"]["targetType"] == feed
                and b["post"]["accountId"].startswith(brand[0] + "-")]

    def pages(self, week, brand, since):
        return [post["target"]["pageId"] for post in self.posts(week, brand, "facebook", since)]

    def accounts(self, week, brand, since):
        return [post["accountId"] for post in self.posts(week, brand, "instagram", since)]

    def page_b_approved(self, brand, *, held_instagram):
        """Round six: Monday posts, Facebook moves to Page B (with a mistyped, held Instagram ID if
        asked) and Hank approves that correction; B posts Tuesday."""
        week = self.week()
        t = self.slots(brand)
        week.tick(t[0])
        week.change(brand, "facebook")
        if held_instagram:
            week.change(brand, "instagram", mistype=True)
        week.tick(t[0] + timedelta(hours=2))
        approved = self.correction(week, brand)
        if held_instagram:
            self.assertIn("Instagram: not verified, held", week.issues.bodies[approved])
        week.approve(approved)
        week.tick(t[1] - timedelta(hours=1))
        week.tick(t[1])
        page_b = week.cfg["brands"][brand]["targets"]["facebook"]["pageId"]
        self.assertEqual(self.pages(week, brand, t[1]), [page_b])
        return week, t, page_b, approved

    # P0: an edited issue can transfer Page B's approval to Page C -------------------------------------
    def test_editing_page_b_issue_to_page_c_never_posts_to_page_c(self):
        for held in (False, True):
            for brand in ("eden", "acacia"):
                for edited in (True, False):
                    with self.subTest(brand=brand, held_instagram=held, edited=edited):
                        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
                        week, t, page_b, approved = self.page_b_approved(brand, held_instagram=held)
                        week.twin(brand)  # Page C: same display name, nobody approved it
                        page_c = week.cfg["brands"][brand]["targets"]["facebook"]["pageId"]
                        week.tick(t[1] + timedelta(hours=2))  # round six overwrites B's correction
                        self.assertNotEqual(self.correction(week, brand), approved)
                        if edited:
                            body = week.issues.bodies[approved]
                            self.assertIn(f"`{page_b}`", body)
                            week.issues.bodies[approved] = body.replace(f"`{page_b}`", f"`{page_c}`")
                            week.oracle.revoke(approved)
                        week.upgrade()
                        for slot in t[2:]:
                            week.tick(slot - timedelta(hours=1))
                            week.tick(slot)  # each tick also compares every submission with the model
                        self.assertEqual(self.pages(week, brand, t[2]), [])

    def test_edit_to_page_c_after_the_held_id_was_lost_never_posts_to_page_c(self):
        # The mistyped Instagram ID survives in no saved preview (Instagram was corrected again before
        # Page C), so the token cannot be rebuilt from the ledger and the edited issue text is all that
        # is left. Page C was never approved: the text fallback refuses it.
        for brand in ("eden", "acacia"):
            for flagged in (False, True):
                with self.subTest(brand=brand, github_reports_the_edit=flagged):
                    self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
                    week, t, page_b, approved = self.page_b_approved(brand, held_instagram=True)
                    week.change(brand, "instagram")  # corrected; nobody approves this correction
                    week.tick(t[1] + timedelta(hours=1))
                    week.twin(brand)
                    page_c = week.cfg["brands"][brand]["targets"]["facebook"]["pageId"]
                    week.tick(t[1] + timedelta(hours=2))
                    week.issues.bodies[approved] = week.issues.bodies[approved].replace(f"`{page_b}`", f"`{page_c}`")
                    week.oracle.revoke(approved)
                    if flagged:
                        week.flagged.add(approved)
                    week.upgrade()
                    self.rest_of_week(week, t[2:])
                    self.assertEqual(self.pages(week, brand, t[2]), [])
                    recovered = week.mini.ledger()["batches"][f"{brand}/{WEEK}"]["recovered"]
                    self.assertEqual([(r["issue"], r.get("withdrawn")) for r in recovered], [(approved, True)])

    # P0: closing the latest approval before recovery revives an earlier approval ----------------------
    def withdrawn_joint(self, brand, withdraw, *, mistyped=False):
        """Round six: Hank approves Page B, then a joint correction repeating B with a new Instagram
        (mistyped and held if asked: corrected later, the ID then survives nowhere), then Instagram
        changes again (pending). The joint approval is withdrawn before or after the first run of this
        version."""
        week, t, page_b, first = self.page_b_approved(brand, held_instagram=False)
        week.change(brand, "instagram", mistype=mistyped)
        week.tick(t[1] + timedelta(hours=2))
        joint = self.correction(week, brand)
        self.assertNotEqual(joint, first)
        self.assertIn(f"`{page_b}`", week.issues.bodies[joint])
        week.approve(joint)
        week.tick(t[2] - timedelta(hours=1))
        week.tick(t[2])
        self.assertEqual(self.pages(week, brand, t[2]), [page_b])
        week.change(brand, "instagram")
        week.tick(t[2] + timedelta(hours=2))
        self.assertNotEqual(self.correction(week, brand), joint)  # round six overwrote the joint one
        if withdraw == "close-before":
            week.close(joint)
        elif withdraw == "edit-body-before":
            week.issues.bodies[joint] = week.issues.bodies[joint].replace("Central Time", "Central time", 1)
            week.oracle.revoke(joint)
        elif withdraw == "edit-command-before":
            week.edit(joint)
        week.upgrade()
        week.tick(t[2] + timedelta(hours=3))  # the first run of this version recovers what it can
        if withdraw == "close-after":
            week.close(joint)
        elif withdraw == "edit-body-after":
            week.issues.bodies[joint] = week.issues.bodies[joint].replace("Central Time", "Central time", 1)
            week.oracle.revoke(joint)
        return week, t, page_b

    @staticmethod
    def rest_of_week(week, slots):
        for slot in slots:
            week.tick(slot - timedelta(hours=1))
            week.tick(slot)  # each tick also compares every submission with the model

    def test_withdrawn_latest_approval_never_revives_the_earlier_one(self):
        for withdraw in ("close-before", "edit-body-before", "edit-command-before", "close-after",
                         "edit-body-after"):
            for brand in ("eden", "acacia"):
                with self.subTest(brand=brand, withdraw=withdraw):
                    self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
                    week, t, page_b = self.withdrawn_joint(brand, withdraw)
                    self.rest_of_week(week, t[3:])
                    self.assertEqual(self.pages(week, brand, t[3]), [])

    def test_withdrawn_approval_that_cannot_be_rebuilt_still_holds_its_feeds(self):
        # The withdrawn joint approval held a mistyped Instagram ID that no saved preview keeps, so
        # neither the ledger nor (closed or edited) its text can rebuild it. It keeps its place anyway.
        for withdraw in ("close-before", "edit-body-before"):
            for brand in ("eden", "acacia"):
                with self.subTest(brand=brand, withdraw=withdraw):
                    self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
                    week, t, page_b = self.withdrawn_joint(brand, withdraw, mistyped=True)
                    self.rest_of_week(week, t[3:])
                    self.assertEqual(self.pages(week, brand, t[3]), [])
                    recovered = week.mini.ledger()["batches"][f"{brand}/{WEEK}"]["recovered"]
                    self.assertTrue(recovered[-1].get("withdrawn"))

    def test_joint_approval_left_open_keeps_page_b(self):
        for mistyped in (False, True):
            for brand in ("eden", "acacia"):
                with self.subTest(brand=brand, mistyped_instagram=mistyped):
                    self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
                    week, t, page_b = self.withdrawn_joint(brand, "none", mistyped=mistyped)
                    self.rest_of_week(week, t[3:])
                    self.assertEqual(self.pages(week, brand, t[3]), [page_b] * 4)

    def test_a_fresh_approval_after_the_withdrawal_resumes_page_b(self):
        for brand in ("eden", "acacia"):
            with self.subTest(brand=brand):
                self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
                week, t, page_b = self.withdrawn_joint(brand, "close-before")
                self.rest_of_week(week, t[3:5])
                self.assertEqual(self.pages(week, brand, t[3]), [])
                week.approve(self.correction(week, brand))  # the pending preview naming Page B
                self.rest_of_week(week, t[5:])
                self.assertEqual(self.pages(week, brand, t[3]), [page_b] * 2)

    # P1: approving Instagram during a Page outage cost Facebook the rest of the week ------------------
    def test_instagram_approved_while_page_b_was_unreadable_keeps_page_b(self):
        for brand in ("eden", "acacia"):
            with self.subTest(brand=brand):
                self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
                week, t, page_b, first = self.page_b_approved(brand, held_instagram=False)
                week.toggle(brand, "facebook")  # Blotato cannot read Page B
                week.change(brand, "instagram")
                week.tick(t[1] + timedelta(hours=2))
                middle = self.correction(week, brand)
                self.assertIn("Facebook Page: not verified, held", week.issues.bodies[middle])
                self.assertNotIn("Instagram: not verified", week.issues.bodies[middle])
                week.approve(middle)
                week.tick(t[1] + timedelta(hours=2, minutes=15))
                week.toggle(brand, "facebook")  # same login, Page ID and name
                week.tick(t[1] + timedelta(hours=3))
                pending = self.correction(week, brand)
                self.assertNotEqual(pending, middle)  # round six opened a new combined preview
                week.upgrade()
                for slot in t[2:]:
                    week.tick(slot - timedelta(hours=1))
                    week.tick(slot)
                self.assertEqual(self.pages(week, brand, t[2]), [page_b] * 5)
                new_ig = week.cfg["brands"][brand]["targets"]["instagram"]["accountId"]
                photos = sum(1 for d in week.mini.ledger()["batches"][f"{brand}/{WEEK}"]["batch"]["days"][2:]
                             if d["media"])
                self.assertEqual(self.accounts(week, brand, t[2]), [new_ig] * photos)

    def test_held_page_with_ids_no_saved_preview_reproduces_stays_a_change(self):
        # The held Page's IDs cannot be rebuilt from any saved preview: the token cannot confirm them,
        # so the held mention still counts as a possible change and Page B waits.
        from social import runtime

        for brand in ("eden", "acacia"):
            with self.subTest(brand=brand):
                self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
                week, t, page_b, first = self.page_b_approved(brand, held_instagram=False)
                week.toggle(brand, "facebook")
                week.change(brand, "instagram")
                week.tick(t[1] + timedelta(hours=2))
                middle = self.correction(week, brand)
                week.approve(middle)
                week.tick(t[1] + timedelta(hours=2, minutes=15))
                week.toggle(brand, "facebook")
                week.tick(t[1] + timedelta(hours=3))
                week.upgrade()
                with patch.object(runtime, "target_options", return_value={}):
                    week.oracle.revoke(first)  # the model: B's approval can no longer be established
                    for slot in t[2:4]:
                        week.tick(slot)
                self.assertEqual(self.pages(week, brand, t[2]), [])


class TextFallback(unittest.TestCase):
    """The issue-text fallback never stands in for the token when every target is known."""

    def test_a_single_rendering_match_with_another_token_is_refused_without_a_held_feed(self):
        from datetime import date

        from social.planner import identity, plan, preview, replacement
        from social.runtime import rebuild

        targets = {"instagram": {"accountId": "ig"}, "facebook": {"accountId": "fb", "pageId": "p"}}
        original = plan("eden", date(2099, 11, 30), lambda _: "https://example.org/x.jpg", targets,
                        destinations={p: dict(t, name="Stay Eden" if p == "facebook" else "@stayeden_one")
                                      for p, t in targets.items()})
        page_b = {"accountId": "fb", "pageId": "b", "name": "Stay Eden"}
        page_c = {"accountId": "fb", "pageId": "c", "name": "Stay Eden"}
        approved = replacement(original, {"facebook": {"accountId": "fb", "pageId": "b"}}, {"facebook": page_b},
                               legacy=True)
        token = identity(approved)
        edited = preview(approved).replace("`b`", "`c`")
        options = {"facebook": [page_b, page_c]}
        self.assertIsNone(rebuild(original, edited, token, options, options))
        self.assertIsNone(rebuild(original, preview(approved), token, options, options))


class IssueBodyEdits(unittest.TestCase):
    """The GitHub reader reports an edited issue text as no preview at all (the bot never edits one)."""

    def read(self, **edit):
        from social.issues import Issues

        issues = Issues.__new__(Issues)
        issues.base, issues.actor = "repos/owner/ops", 9
        issue = {"body": "preview", "state": "OPEN", "author": {"databaseId": 9},
                 "comments": {"pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": []}}
        issue.update(edit)
        with patch.object(Issues, "api", return_value={"data": {"repository": {"issue": issue}}}) as api:
            body, _ = issues.read(5)
        self.assertIn("lastEditedAt", api.call_args.args[1]["query"].split("comments")[0])
        return body

    def test_unedited_body_is_returned(self):
        self.assertEqual(self.read(lastEditedAt=None, editor=None, includesCreatedEdit=False), "preview")

    def test_any_edit_metadata_or_unknown_state_hides_the_body(self):
        for edit in (dict(lastEditedAt="2099-12-01T10:00:00Z", editor={"login": "someone"}, includesCreatedEdit=False),
                     dict(lastEditedAt=None, editor={"login": "someone"}, includesCreatedEdit=False),
                     dict(lastEditedAt=None, editor=None, includesCreatedEdit=True),
                     dict()):
            with self.subTest(edit=edit):
                self.assertEqual(self.read(**edit), "")


if __name__ == "__main__":
    unittest.main()
