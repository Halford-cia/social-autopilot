"""Round-eight and nine recovery tests. All providers and the private issues repo are simulated."""
import json
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from test_review_449r2 import Ticks, dests, sunday, valid_cfg
from test_review_449r3 import blotato, sent_to, slots
from test_review_449r4 import approve, fb_row

from social.digest import bounds
from social.planner import CT, identity, replacement
from social.runtime import State, check_destinations, delivered, monday_digest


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

    def joint_correction(self, *, held_instagram=False):
        # Use the same Sunday batch and replacement tokens as the c479bc6 upgrade replay.
        fixture = json.loads((Path(__file__).parent / "fixtures/c479bc6-pending-correction.json").read_text())
        key = "eden/2099-11-30"
        original = fixture["ledger"]["batches"][key]["batch"]
        times = slots(original)
        targets = self.cfg["brands"]["eden"]["targets"]
        with State(self.root) as store:
            run = Ticks(self, store, self.cfg, self.api)
            record = store.data["batches"][key] = {"batch": original}
            run.approve(sunday())
            run.tick(times[0])

            def correct(instagram, when):
                # Round six overwrote the sole correction with every feed changed since Sunday.
                targets["instagram"]["accountId"] = instagram
                shown, problems = check_destinations("eden", self.cfg, self.api)
                self.assertEqual([p for p, _ in problems], [] if self.connected else ["instagram"])
                joint = replacement(original, targets, shown, legacy=True)
                record["replacement"] = {"batch": joint}
                run.tick(when)
                return record["replacement"]

            targets["facebook"]["pageId"] = "page-b"
            if held_instagram:
                self.connected = ()
            earlier = correct("ig-two", times[1] - timedelta(hours=5))
            if held_instagram:
                self.assertIn("Instagram: not verified, held", run.bodies[earlier["issue"]])
                self.assertEqual(identity(earlier["batch"]), "9f8c0466a57750b31f3d31c4")
            else:
                self.assertEqual(identity(earlier["batch"]), "53efad0b5323907c82c6f34f")
            approve(run, earlier["issue"], earlier["batch"])
            run.tick(times[1] - timedelta(hours=4))
            run.tick(times[1])
            run.tick(times[2])
            self.connected = ("two", "three")
            pending = correct("ig-two" if held_instagram else "ig-three", times[3] - timedelta(hours=6))
            expected = "53efad0b5323907c82c6f34f" if held_instagram else "6c802147763192389a863b03"
            self.assertEqual(identity(pending["batch"]), expected)
            self.assertNotIn("priorReplacements", record)
        self.api.post.reset_mock()
        run.issues.read.reset_mock()
        return run, times, earlier["issue"], pending

    def test_upgrade_recovers_page_b_when_the_approved_correction_held_instagram(self):
        run, times, earlier, pending = self.joint_correction(held_instagram=True)
        with State(self.root) as store:
            run.store = store
            for t in times[3:]:
                run.tick(t)
            self.assertEqual([p["post"]["target"]["pageId"] for p in sent_to(self.api, "facebook")], ["page-b"] * 4)
            self.assertEqual(sent_to(self.api, "instagram"), [])
            self.assertEqual(sum(c.args == (earlier,) for c in run.issues.read.call_args_list), 4)
            self.assertNotIn(identity(pending["batch"]), store.data["appliedApprovals"]["eden"])
            sent, unclear = delivered("eden", store, pending["batch"]["week"])
            self.assertFalse(unclear)
            self.assertEqual([d["pageId"] for _, d in sent["facebook"]], ["page"] + ["page-b"] * 6)

    def test_editing_the_original_approval_stops_recovered_page_b(self):
        run, times, earlier, _ = self.joint_correction(held_instagram=True)
        with State(self.root) as store:
            run.store = store
            run.tick(times[3])
            self.assertEqual(len(sent_to(self.api, "facebook")), 1)
            run.comments[earlier][0]["edited"] = True
            run.tick(times[4])
            self.assertEqual([p["post"]["target"]["pageId"] for p in sent_to(self.api, "facebook")], ["page-b"])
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
