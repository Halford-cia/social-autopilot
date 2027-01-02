"""Acacia customer permission: before the preview, before the upload, and every cycle after."""

import json
from datetime import datetime, timedelta

from base import SUNDAY, Mini

from social.api import Blotato
from social.planner import CT
from social.runtime import Cycle, State
from social.workflow import upload_key


class BeforeUpload(Mini):
    def acacia_media(self):
        return [s["post"]["content"]["mediaUrls"] for s in self.web.sent if s["post"]["accountId"].startswith("acacia")]

    def test_an_unlabeled_job_never_reaches_the_preview(self):
        for labels in (["photo ok pending"], ["after", "drone"], [], {"Photo OK": True}):
            with self.subTest(labels=labels):
                self.web.labels["701"] = labels
                self.tick()
                self.assertNotIn("/101.jpg", str(self.web.calls))
                sources = [d["photo"] and d["photo"]["source"]["project_id"]
                           for d in self.data["drafts"]["acacia/2026-11-30"]["batch"]["days"]]
                self.assertNotIn("701", sources)
                self.fresh()

    def test_label_removed_after_the_preview_is_never_uploaded(self):
        self.tick()
        self.comment("/approve " + self.code())
        self.web.labels["702"] = ["Something else"]
        self.tick()
        self.assertEqual(set(self.statuses("acacia/2026-12-01").values()), {"held"})
        self.assertEqual(len(self.acacia_media()), 18)
        day = self.data["drafts"]["acacia/2026-11-30"]["batch"]["days"][1]
        self.assertEqual(day["photo"]["source"]["project_id"], "702")
        pixels = self.repo.files[day["photo"]["link"].split("HEAD/")[1]]
        self.assertNotIn(pixels, self.web.uploaded)
        self.assertIn("withdrawn or changed. If the customer withdrew, open Blotato's calendar", self.mail[-1][2])
        self.web.labels["702"] = ["Photo OK"]  # relabeling later does not revive a held post
        self.tick()
        self.assertEqual(len(self.acacia_media()), 18)

    def test_a_photo_that_changed_is_never_uploaded(self):
        changes = {
            "101": lambda: self.web.photos["101"].update(hash="new"),
            "102": lambda: self.web.photos["102"].update(internal=True),
            "103": lambda: self.web.photos["103"].update(project_id=707),  # another permitted job
            "104": lambda: self.web.photos.pop("104"),
            "105": lambda: self.web.photo_tags.update({"105": ["after", "drone", "face"]}),
        }
        self.tick()
        self.comment("/approve " + self.code())
        for change in changes.values():
            change()
        self.tick()
        self.assertEqual(len(self.acacia_media()), 2 * 3)

    def test_no_answer_from_companycam_waits(self):
        self.tick()
        self.comment("/approve " + self.code())
        self.web.fail["GET", "/v2/projects/703"] = 503
        self.assertFalse(self.tick())
        self.assertEqual(self.statuses("acacia/2026-12-02"), {})
        self.assertEqual(len(self.acacia_media()), 18)
        self.web.fail.clear()
        self.tick()
        self.assertEqual(len(self.acacia_media()), 21)

    def test_the_office_can_use_another_label(self):
        self.cfg["brands"]["acacia"]["photoPermissionTag"] = " Office Release "
        self.web.labels = {"701": ["photo ok"], "702": ["office release"]}
        self.approved()
        self.assertEqual(len(self.web.to("instagram", "acacia")), 1)


class Sweep(Mini):
    def setUp(self):
        super().setUp()
        self.approved()
        self.eden = {i for i, s in self.web.schedules.items() if s["draft"]["accountId"].startswith("eden")}
        self.mail.clear()

    def of_job(self, job):
        media = {r["media"] for r in self.data["posts"].values() if r.get("project") == job}
        return {i for i, s in self.web.schedules.items() if media & set(s["draft"]["content"]["mediaUrls"])}

    def deletes(self):
        return [c for c in self.web.calls if c[0] == "DELETE"]

    def test_nothing_is_deleted_while_every_job_is_permitted(self):
        self.tick(SUNDAY + timedelta(days=1))
        self.assertEqual((self.deletes(), len(self.web.schedules), self.mail), ([], 35, []))

    def test_a_job_that_lost_its_label_loses_every_waiting_post(self):
        doomed = self.of_job("704")
        self.assertEqual(len(doomed), 3)
        self.web.labels["704"] = []
        self.tick(SUNDAY + timedelta(days=1))
        self.assertEqual({c[2].split("/")[-1] for c in self.deletes()}, doomed)
        self.assertEqual(len(self.web.schedules), 32)
        self.assertLessEqual(self.eden, set(self.web.schedules))
        self.assertEqual(set(self.statuses("acacia/2026-12-03").values()), {"withdrawn"})
        self.assertEqual(len(self.mail), 1)
        body = self.checks()[0]
        self.assertTrue(body.startswith("Deleted 3 posts. Now open"))
        self.assertIn("CompanyCam photo 104 from job 704", body)
        self.assertEqual(body.count(" · photo · "), 32)  # every post with a photo that is left, of both brands
        self.tick()
        self.assertEqual((len(self.deletes()), len(self.mail)), (3, 1))

    def test_every_cycle_asks_again_for_every_photo_still_on_the_calendar(self):
        for minutes in (0, 15, 30):
            before = len(self.web.calls)
            self.tick(SUNDAY + timedelta(days=1, minutes=minutes))
            asked = [c[2] for c in self.web.calls[before:] if c[1] == "api.companycam.com"]
            self.assertCountEqual(asked, [f"/v2/{path}" for n in range(101, 108)
                                     for path in (f"projects/{n + 600}/labels", f"photos/{n}", f"photos/{n}/tags")])

    def test_posts_hank_moved_edited_or_copied_in_blotato_are_still_found(self):
        moved, edited, copied = sorted(self.of_job("701"))
        for i in (moved, edited, copied):
            self.web.schedules[i]["scheduledAt"] = "2026-12-20T18:00:00Z"
        self.web.schedules[edited]["draft"]["content"]["text"] = "New words"
        self.web.schedules["copy"] = dict(self.web.schedules[copied])
        self.web.labels["701"] = []
        self.tick(datetime(2026, 12, 10, 6, tzinfo=CT))  # well after the original slot
        self.assertEqual({c[2].split("/")[-1] for c in self.deletes()}, {moved, edited, copied, "copy"})
        self.assertNotIn("copy", self.web.schedules)

    def test_published_posts_are_left_and_named(self):
        for i in self.of_job("701"):
            self.web.publish(i)
        # Hank moved one of Tuesday's three posts forward and it went out; its two siblings wait.
        early = next(i for i in self.of_job("702")
                     if self.web.schedules[i]["draft"]["target"]["targetType"] == "facebook")
        self.web.publish(early)
        self.web.labels.update({"701": [], "702": []})
        self.assertTrue(self.tick(datetime(2026, 12, 1, 0, 5, tzinfo=CT)))
        self.assertEqual(len(self.deletes()), 2)
        body = self.checks()[0]
        self.assertTrue(body.startswith("Deleted 2 posts."))
        public = body.split("They may be public")[1].split("Blotato still shows")[0]
        self.assertEqual((public.count("Acacia Roofing A1 · "), public.count("Acacia Roofing A2 · ")), (3, 1))
        self.assertIn("Acacia Roofing A2 · Facebook Page · Tue Dec 01, 12:15 PM CT", public)

    def test_posts_hank_already_deleted_may_be_public_for_all_the_mini_knows(self):
        for i in self.of_job("704"):
            self.web.status[self.web.schedules.pop(i)["sid"]] = "in-progress"
        self.web.labels["704"] = []
        self.assertTrue(self.tick(SUNDAY + timedelta(days=1)))
        self.assertEqual(self.deletes(), [])
        self.assertEqual(self.checks()[0].split("They may be public")[1].count("Acacia Roofing A4 · "), 3)

    def test_a_post_whose_photo_was_swapped_is_still_the_minis_and_a_copy_like_that_is_on_the_list(self):
        gone = next(iter(self.of_job("704")))
        self.web.schedules[gone]["draft"]["content"].update(mediaUrls=["https://storage.example.invalid/other.jpg"], text="Swapped")
        self.web.schedules["copy"] = dict(self.web.schedules[gone], sid="copy")
        self.web.labels["704"] = []
        self.assertTrue(self.tick(SUNDAY + timedelta(days=1)))
        self.assertEqual({gone, "copy"} & set(self.web.schedules), {"copy"})
        self.assertIn(" · photo · Swapped", self.checks()[0])

    def test_a_copy_that_cannot_be_deleted_is_on_the_list_and_is_tried_again(self):
        source = next(iter(self.of_job("704")))
        copy = json.loads(json.dumps(self.web.schedules[source]))
        copy["draft"]["target"]["targetType"] = "threads"
        self.web.schedules["copy"] = copy
        self.web.fail["DELETE", "/v2/schedules/copy"] = 500
        self.web.labels["704"] = []
        self.tick(SUNDAY + timedelta(days=1))
        self.assertTrue(self.checks()[0].startswith("Deleted 3 posts."))
        self.assertRegex(self.checks()[0], "Thu Dec 03, .* · threads · photo · ")
        self.tick()
        self.assertEqual(len(self.mail), 1)
        self.web.fail.clear()
        self.tick()
        self.assertTrue(self.checks()[1].startswith("Deleted 1 post. Now"))

    def test_no_answer_from_companycam_deletes_nothing_and_tries_again(self):
        self.web.fail["GET", "/v2/projects/704"] = 503
        self.web.labels["704"] = []
        self.web.labels["705"] = []
        self.assertFalse(self.tick(SUNDAY + timedelta(days=1)))
        self.assertEqual(len(self.deletes()), 3)  # job 705 only
        self.web.fail.clear()
        self.assertTrue(self.tick())
        self.assertEqual(len(self.deletes()), 6)

    def test_a_delete_that_fails_tells_hank_and_is_repeated(self):
        self.web.labels["704"] = []
        self.web.fail["DELETE", "/v2/schedules"] = 500
        self.tick(SUNDAY + timedelta(days=1))
        self.assertTrue(self.checks()[0].startswith("Deleted 0 posts."))
        self.assertEqual(self.checks()[0].count("Thu Dec 03, 12:15 PM CT · Acacia Roofing · "), 3)
        self.assertNotIn("They may be public", self.checks()[0])
        self.assertEqual(set(self.statuses("acacia/2026-12-03").values()), {"scheduled"})
        self.tick()
        self.assertEqual(len(self.mail), 1)
        self.web.fail.clear()
        self.assertTrue(self.tick())
        self.assertEqual(len(self.web.schedules), 32)
        self.assertTrue(self.checks()[1].startswith("Deleted 3 posts."))

    def test_a_deleted_job_counts_as_withdrawn(self):
        del self.web.labels["706"]
        self.tick(SUNDAY + timedelta(days=1))
        self.assertEqual(len(self.deletes()), 3)

    def test_an_unknown_submission_that_did_arrive_is_swept(self):
        for row in self.data["posts"].values():
            if row.get("project") == "704":
                row.update(status="uncertain", id=None)
        self.write_ledger()
        self.web.labels["704"] = []
        self.tick(SUNDAY + timedelta(days=1))
        self.assertEqual(len(self.deletes()), 3)

    def write_ledger(self):
        (self.root / "state.json").write_text(json.dumps(self.data))

    def test_the_sweep_runs_before_and_without_github_or_claude(self):
        self.web.labels["704"] = []

        def down(*_):
            raise RuntimeError("GitHub operation failed")

        self.now = SUNDAY + timedelta(days=1)
        with State(self.root) as store:
            self.assertFalse(Cycle(self.cfg, store, Blotato("k"), down, None, lambda: self.now).run())
        self.assertEqual(len(self.deletes()), 3)

    def test_stay_eden_is_never_looked_up_or_touched(self):
        self.web.labels = {}
        before = len(self.web.calls)
        self.tick(SUNDAY + timedelta(days=1))
        self.assertEqual(set(self.web.schedules), self.eden)
        self.assertEqual(set(self.statuses("eden").values()), {"scheduled"})
        looked = [c[2] for c in self.web.calls[before:] if c[1] == "api.companycam.com"]
        self.assertCountEqual(looked, [f"/v2/projects/{n}/labels" for n in range(701, 708)])
        self.assertTrue(self.checks()[0].startswith("Deleted 21 posts."))


    # Permission is asked for the photo, wherever it is filed now, and not for the job it was approved under.

    def test_a_photo_moved_to_another_job_comes_down_with_or_without_a_label_there(self):
        ledger, schedules, status = json.dumps(self.data), dict(self.web.schedules), dict(self.web.status)
        for labels in ([], ["Photo OK"]):
            with self.subTest(labels=labels):
                self.data = json.loads(ledger)
                self.write_ledger()
                self.web.schedules, self.web.status = dict(schedules), dict(status)
                self.mail.clear()
                doomed = self.of_job("702")
                self.web.photos["102"]["project_id"] = 703
                self.web.labels["703"] = labels
                self.assertTrue(self.tick(SUNDAY + timedelta(days=1)))
                self.assertFalse(doomed & set(self.web.schedules))
                self.assertEqual(len(self.web.schedules), 32 if labels else 29)
                self.assertIn("CompanyCam photo 102 from job 702", self.checks()[0])

    def test_a_photo_changed_or_not_found_since_the_approval_comes_down(self):
        self.web.photos["101"].update(hash="new")
        del self.web.photos["102"]
        self.web.photo_tags["103"] = ["after", "drone", "face"]
        self.web.photos["104"].update(status="deleted")
        self.assertTrue(self.tick(SUNDAY + timedelta(hours=20)))
        self.assertEqual(len(self.web.schedules), 35 - 12)
        self.assertLessEqual(self.eden, set(self.web.schedules))

    def test_a_photo_that_cannot_be_read_is_named_and_a_lost_label_still_counts(self):
        self.web.fail["GET", "/v2/photos/10"] = 503
        self.web.labels["704"] = []
        self.assertFalse(self.tick(SUNDAY + timedelta(days=1)))
        self.assertEqual(len(self.web.schedules), 32)  # job 704 only
        body = next(m[2] for m in self.mail if "could not be checked" in m[1])
        self.assertIn("CompanyCam photo 103 from job 703", body)
        self.assertNotIn("photo 104", body)
        count = len(self.mail)
        self.tick()
        self.assertEqual(len(self.mail), count)

    def test_a_moved_photo_approved_again_is_not_judged_by_its_old_job(self):
        """Same slot, same pixels: the new approval must not share an address with the old one."""
        fb = next(i for i in self.of_job("705") if self.web.schedules[i]["draft"]["target"]["targetType"] == "facebook")
        self.assertIn(fb, self.web.schedules)
        old = self.data["posts"]["acacia/2026-12-04/facebook"]["media"]
        self.web.photos["105"].update(project_id=706, updated_at=11)
        self.tick(SUNDAY + timedelta(hours=1))
        day = self.data["drafts"]["acacia/2026-11-30"]["batch"]["days"][4]
        again = json.loads(json.dumps(day))
        again["photo"]["source"].update(project_id="706", version="11/abc")
        self.assertNotEqual(upload_key("acacia", day), upload_key("acacia", again))
        self.assertEqual(self.data["uploads"][upload_key("acacia", day)], old)


class EdenPhotos(Mini):
    def test_needs_no_companycam_at_any_step(self):
        self.web.fail["GET", "/v2/tags"] = 500  # CompanyCam is down: Acacia cannot be drafted
        self.tick(SUNDAY.replace(hour=18))
        self.comment("/approve " + self.code())
        self.tick()
        self.assertEqual(len(self.web.sent), 14)
        self.tick(self.now + timedelta(days=1))
        self.assertEqual(len(self.web.schedules), 14)

    def test_a_file_changed_in_the_repository_is_not_uploaded(self):
        self.tick()
        self.comment("/approve " + self.code())
        self.eden_file = None
        self.tick()
        self.assertEqual(self.web.to("facebook", "eden"), [])
        self.assertEqual(len(self.web.to("facebook", "acacia")), 7)
