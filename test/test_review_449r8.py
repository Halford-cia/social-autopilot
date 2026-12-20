"""Round-eight through ten recovery tests. All providers and the private issues repo are simulated."""
import json
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from test_review_449r2 import Ticks, dests, sunday, valid_cfg
from test_review_449r3 import blotato, sent_to, slots
from test_review_449r4 import approve, fb_row

from social.digest import bounds
from social.planner import CT, identity, preview, replacement
from social.runtime import (
    State,
    check_destinations,
    corrected_title,
    delivered,
    monday_digest,
)


class Recovery(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.cfg = valid_cfg()
        self.api = blotato({"page": "Stay Eden", "page-b": "Stay Eden Cabins"})
        self.connected = ("two", "three")
        self.posts = []
        self.windows = []
        base = self.api.get.side_effect

        def get(path, **params):
            if path.startswith("/posts/"):
                return {"status": "published"}
            if path == "/posts" and "platform" not in params:
                lo, hi = (datetime.fromisoformat(params[k]) for k in ("since", "until"))
                self.windows.append((lo, hi))
                return {"items": [r for r in self.posts if lo <= datetime.fromisoformat(r["postTime"]) <= hi]}
            result = base(path, **params)
            if path == "/users/me/accounts":
                result["items"].extend(
                    {"id": "ig-" + n, "platform": "instagram", "username": "eden_" + n} for n in self.connected
                )
            return result

        self.api.get.side_effect = get

    def joint_correction(self, *, held_id=None, saved_before=False):
        # Use the same Sunday batch and replacement tokens as the c479bc6 upgrade replay.
        fixture = json.loads((Path(__file__).parent / "fixtures/c479bc6-pending-correction.json").read_text())
        key = "eden/2099-11-30"
        original = fixture["ledger"]["batches"][key]["batch"]
        times = slots(original)
        targets = self.cfg["brands"]["eden"]["targets"]
        with State(self.root) as store:
            run = Ticks(self, store, self.cfg, self.api)
            if saved_before:
                targets["instagram"]["accountId"] = held_id
                run.tick(sunday() - timedelta(weeks=1))
                targets["instagram"]["accountId"] = "ig"
            # c479bc6 opened the weekly issue in its own (older) wording when it saved the draft.
            number = run.issues.ensure("Social · Stay Eden · approve " + original["week"], preview(original))
            record = store.data["batches"][key] = {"batch": original, "issue": number}
            run.approve(sunday())
            run.tick(times[0])

            def correct(instagram):
                # Round six overwrote the sole correction with every feed changed since Sunday.
                targets["instagram"]["accountId"] = instagram
                shown, problems = check_destinations("eden", self.cfg, self.api)
                self.assertEqual([p for p, _ in problems], [] if self.connected else ["instagram"])
                joint = replacement(original, targets, shown, legacy=True)
                number = run.issues.ensure("Social · " + corrected_title(joint), preview(joint))
                record["replacement"] = {"batch": joint, "issue": number, "render": "current"}
                store.save()
                return record["replacement"]

            targets["facebook"]["pageId"] = "page-b"
            if held_id:
                self.connected = ()
            earlier = correct(held_id or "ig-two")
            if held_id:
                self.assertIn("Instagram: not verified, held", run.bodies[earlier["issue"]])
                token = "1588b5d55dbee131a7fad834" if held_id == "ig-tow" else "9f8c0466a57750b31f3d31c4"
                self.assertEqual(identity(earlier["batch"]), token)
            else:
                self.assertEqual(identity(earlier["batch"]), "53efad0b5323907c82c6f34f")
            approve(run, earlier["issue"], earlier["batch"])
            run.tick(times[1] - timedelta(hours=4))
            run.tick(times[1])
            run.tick(times[2])
            self.connected = ("two", "three")
            pending = correct("ig-two" if held_id else "ig-three")
            expected = "53efad0b5323907c82c6f34f" if held_id else "6c802147763192389a863b03"
            self.assertEqual(identity(pending["batch"]), expected)
            self.assertNotIn("priorReplacements", record)
        self.api.post.reset_mock()
        run.issues.read.reset_mock()
        return run, times, earlier["issue"], pending

    def test_upgrade_recovers_page_b_when_the_approved_correction_held_instagram(self):
        run, times, earlier, pending = self.joint_correction(held_id="ig-two")
        with State(self.root) as store:
            run.store = store
            for t in times[3:]:
                run.tick(t)
            self.assertEqual([p["post"]["target"]["pageId"] for p in sent_to(self.api, "facebook")], ["page-b"] * 4)
            self.assertEqual(sent_to(self.api, "instagram"), [])
            # Round 12: the ledger rebuilds the overwritten correction exactly (its token proves the held
            # Instagram ID, which the pending preview still carries), so the issue is read once per slot.
            self.assertEqual(sum(c.args == (earlier,) for c in run.issues.read.call_args_list), 4)
            self.assertNotIn(identity(pending["batch"]), store.data["appliedApprovals"]["eden"])
            sent, unclear = delivered("eden", store, pending["batch"]["week"])
            self.assertFalse(unclear)
            self.assertEqual([d["pageId"] for _, d in sent["facebook"]], ["page"] + ["page-b"] * 6)

    def test_editing_the_original_approval_stops_recovered_page_b(self):
        run, times, earlier, _ = self.joint_correction(held_id="ig-two")
        with State(self.root) as store:
            run.store = store
            run.tick(times[3])
            self.assertEqual(len(sent_to(self.api, "facebook")), 1)
            run.comments[earlier][0]["edited"] = True
            run.tick(times[4])
            self.assertEqual([p["post"]["target"]["pageId"] for p in sent_to(self.api, "facebook")], ["page-b"])
            self.assertEqual(sent_to(self.api, "instagram"), [])

    def changed_id_upgrade(self):
        run, times, earlier, pending = self.joint_correction(held_id="ig-tow")
        with State(self.root) as store:
            run.store = store
            # Round six overwrote the only copy of the held ID; the approved issue never showed it.
            self.assertNotIn("ig-tow", store.file.read_text() + json.dumps(run.bodies))
            for slot in times[1:3]:
                receipt = store.data["writes"][f"eden/{slot.date()}/facebook"]
                self.assertEqual("/approve " + receipt["batch"], run.comments[earlier][0]["body"])
            run.tick(times[3] - timedelta(hours=3))
            # Round 11 deep dive: no reapproval. Page B stays on the approval Hank already gave.
            self.assertFalse(any("needs reapproval" in title for title in run.numbers))
            self.api.post.assert_not_called()
        return run, times, earlier, pending

    def test_changed_held_id_keeps_page_b_on_its_original_approval(self):
        run, times, earlier, pending = self.changed_id_upgrade()
        run.issues.read.reset_mock()
        for slot in times[3:]:
            with State(self.root) as store:
                run.store = store
                run.tick(slot)
                run.tick(slot + timedelta(minutes=15))
        self.assertEqual([p["post"]["target"]["pageId"] for p in sent_to(self.api, "facebook")], ["page-b"] * 4)
        self.assertEqual(sent_to(self.api, "instagram"), [])
        self.assertEqual(store.data["approvedDestinations"]["eden"]["instagram"]["accountId"], "ig")
        self.assertNotIn(identity(pending["batch"]), store.data["appliedApprovals"]["eden"])
        self.assertGreaterEqual(sum(c.args == (earlier,) for c in run.issues.read.call_args_list), 4)
        self.assertFalse(any("needs reapproval" in title for title in run.numbers))
        sent, unclear = delivered("eden", store, pending["batch"]["week"])
        self.assertFalse(unclear)
        self.assertEqual([d["pageId"] for _, d in sent["facebook"]], ["page"] + ["page-b"] * 6)

    def test_changed_held_id_rechecks_the_original_command_until_joint_approval(self):
        run, times, earlier, pending = self.changed_id_upgrade()
        with State(self.root) as store:
            run.store = store
            self.cfg["brands"]["eden"]["autoPublish"] = True
            store.data["approvals"]["eden"].extend(["2099-11-16", "2099-11-23"])
            run.tick(times[3])
            self.assertEqual([p["post"]["target"]["pageId"] for p in sent_to(self.api, "facebook")], ["page-b"])
            run.comments[earlier][0]["edited"] = True  # Hank withdraws Page B's approval
            run.tick(times[4])
            self.assertEqual(len(sent_to(self.api, "facebook")), 1)
            self.assertEqual(sent_to(self.api, "instagram"), [])
            approve(run, pending["issue"], pending["batch"])
            run.tick(times[5])
            run.tick(times[6])
            self.assertEqual([p["post"]["target"]["pageId"] for p in sent_to(self.api, "facebook")], ["page-b"] * 3)
            self.assertEqual([p["post"]["accountId"] for p in sent_to(self.api, "instagram")], ["ig-two"] * 2)
            self.assertEqual(store.data["writes"][f"eden/{times[4].date()}/facebook"]["status"], "expired")

    def test_changed_held_id_receipts_need_dated_evidence_for_attribution(self):
        _, _, _, pending = self.joint_correction(held_id="ig-tow")
        with State(self.root) as store:
            sent, unclear = delivered("eden", store, pending["batch"]["week"])
            self.assertFalse(unclear)
            self.assertEqual([d["pageId"] for _, d in sent["facebook"]], ["page", "page-b", "page-b"])
            store.data.pop("destinationHistory")
            _, unclear = delivered("eden", store, pending["batch"]["week"])
            self.assertEqual(unclear, {"facebook"})
            self.api.post.assert_not_called()

    def test_changed_held_id_receipts_are_attributed_once_the_correction_is_rebuilt(self):
        run, times, _, pending = self.changed_id_upgrade()
        with State(self.root) as store:
            store.data.pop("destinationHistory")
            sent, unclear = delivered("eden", store, pending["batch"]["week"])
            self.assertFalse(unclear)
            self.assertEqual([d["pageId"] for _, d in sent["facebook"]], ["page", "page-b", "page-b"])

    def test_changed_held_id_saved_in_another_week_recovers_the_exact_approval(self):
        # The earlier draft could resolve that ID, but was never approved.
        self.connected = ("tow",)
        run, times, earlier, _ = self.joint_correction(held_id="ig-tow", saved_before=True)
        with State(self.root) as store:
            run.store = store
            run.tick(times[3])
            self.assertEqual([p["post"]["target"]["pageId"] for p in sent_to(self.api, "facebook")], ["page-b"])
            run.comments[earlier][0]["edited"] = True
            run.tick(times[4])
            self.assertEqual(len(sent_to(self.api, "facebook")), 1)
            self.assertEqual(sent_to(self.api, "instagram"), [])
            self.assertFalse(any("needs reapproval" in title for title in run.numbers))

    def test_closing_the_original_issue_stops_page_b_even_when_a_later_draft_has_the_old_id(self):
        run, times, earlier, _ = self.changed_id_upgrade()
        with State(self.root) as store:
            run.store = store
            run.tick(times[3])
            self.assertEqual(len(sent_to(self.api, "facebook")), 1)
            run.bodies[earlier] = ""  # Issues.read returns an empty body on closure.
            self.cfg["brands"]["eden"]["targets"]["instagram"]["accountId"] = "ig-tow"
            run.tick(times[6] - timedelta(hours=5))  # next week's draft has the old ID
            run.tick(times[6])
            self.assertEqual(len(sent_to(self.api, "facebook")), 1)
            self.assertEqual(sent_to(self.api, "instagram"), [])

    def test_upgrade_keeps_only_the_matching_feed_from_a_joint_approval(self):
        run, times, earlier, _ = self.joint_correction()
        with State(self.root) as store:
            run.store = store
            for t in times[3:]:
                run.tick(t)
            pages = [p["post"]["target"]["pageId"] for p in sent_to(self.api, "facebook")]
            self.assertEqual(pages, ["page-b"] * 4)
            self.assertEqual(sent_to(self.api, "instagram"), [])
            self.assertEqual(store.data["approvedDestinations"]["eden"]["instagram"]["accountId"], "ig-two")
            self.assertEqual(sum(c.args == (earlier,) for c in run.issues.read.call_args_list), 4)

    def test_joint_approval_before_dated_history_uses_the_saved_confirmation(self):
        run, times, _, _ = self.joint_correction()
        with State(self.root) as store:
            run.store = store
            # 9e2ace7 saved the same tokens and confirmed IDs without a change timeline.
            store.data.pop("destinationHistory")
            run.tick(times[3])
            self.assertEqual([p["post"]["target"]["pageId"] for p in sent_to(self.api, "facebook")], ["page-b"])
            self.assertEqual(sent_to(self.api, "instagram"), [])

    def test_joint_issue_is_rechecked_and_its_receipts_survive_the_next_approval(self):
        run, times, earlier, pending = self.joint_correction()
        with State(self.root) as store:
            run.store = store
            run.tick(times[3])
            run.comments[earlier][0]["edited"] = True
            run.tick(times[4])
            self.assertEqual(len(sent_to(self.api, "facebook")), 1)
            self.assertEqual(sent_to(self.api, "instagram"), [])
            approve(run, pending["issue"], pending["batch"])
            for t in times[5:]:
                run.tick(t)
            self.assertEqual(len(sent_to(self.api, "facebook")), 3)
            self.assertEqual([p["post"]["accountId"] for p in sent_to(self.api, "instagram")], ["ig-three"] * 2)
            sent, unclear = delivered("eden", store, pending["batch"]["week"])
            self.assertFalse(unclear)
            self.assertEqual([d["accountId"] for _, d in sent["instagram"]],
                             ["ig", "ig-two", "ig-two", "ig-three", "ig-three"])

    def test_pause_before_drafting_recovers_a_manual_post_once_in_its_own_week(self):
        with State(self.root) as store:
            run = Ticks(self, store, self.cfg, self.api)
            times = slots(run.approve(sunday()))
            for t in times[:6]:
                run.tick(t)
            saturday = times[5]
        wednesday = times[2] + timedelta(weeks=1)
        week = (times[0].date() + timedelta(weeks=1)).isoformat()
        key = "eden/" + week
        self.posts.extend([fb_row("manual-wednesday", "page", wednesday, 64),
                           fb_row("other-page", "page-b", wednesday, 500),
                           fb_row("next-week", "page", wednesday + timedelta(weeks=1), 99)])
        for days in (16, 17, 23):
            with State(self.root) as store:
                run.store = store
                run.tick(saturday + timedelta(days=days))
                self.assertNotIn(key, store.data["batches"])
                self.assertIn(key, store.data["digests"])
                body = run.bodies[store.data["digests"][key]]
                self.assertIn("64 (1/1 IG/FB posts measured)", body)
                self.assertIn("manual-wednesday", body)
                self.assertNotIn("next-week", body)
        lo, hi = bounds(week)
        self.assertEqual(self.windows.count((lo, hi - timedelta(milliseconds=1))), 1)
        title = "Social · Stay Eden · digest " + week
        self.assertEqual(sum(c.args[0] == title for c in run.issues.ensure.call_args_list), 1)

    def test_upgrade_fills_a_gap_between_digests_in_the_brands_own_calendar(self):
        # An older run already reported the following week. The missing week spans spring DST.
        with State(self.root) as store:
            run = Ticks(self, store, self.cfg, self.api)
            store.data["digests"].update({"acacia/2026-02-09": 1, "eden/2026-02-23": 2, "eden/2026-03-09": 3})
            store.data["approvedDestinations"] = {"eden": dests()}
            self.posts.append(fb_row("late-sunday", "page", datetime(2026, 3, 8, 23, 45, tzinfo=CT), 32))
            monday_digest("eden", store, datetime(2026, 3, 16, 9, tzinfo=CT), self.api, run.issues)
            self.assertEqual([(lo.isoformat(), hi.isoformat()) for lo, hi in self.windows],
                             [("2026-03-02T00:00:00-06:00", "2026-03-08T23:59:59.999000-05:00")])
            self.assertIn("32 (1/1", run.bodies[store.data["digests"]["eden/2026-03-02"]])
