"""Customer permission at Acacia's preview upload and publish slot. All services are simulated."""

import json
import tempfile
import unittest
from datetime import timedelta
from io import BytesIO
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

from test_review_449r2 import Ticks, dests, sunday, valid_cfg
from test_review_449r3 import blotato, slots
from test_review_449r4 import approve

from social.api import RemoteError
from social.cli import DEMO_DESTINATIONS, DemoWriter
from social.media import media_picker
from social.runtime import State, audit_delivery, source_checker, weekly


class CustomerPermission(unittest.TestCase):
    def setUp(self):
        self.cfg = valid_cfg()
        self.brand = self.cfg["brands"]["acacia"]
        self.brand.pop("photoPermissionTag", None)  # existing Mini config
        self.shown = dests(self.brand["targets"], DEMO_DESTINATIONS["acacia"])
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = self.enterContext(State(root))
        self.api = blotato({})
        self.api.upload.return_value = "https://media.example.invalid/cleared.jpg"
        self.run = Ticks(self, self.store, self.cfg, self.api)
        self.photo = {
            "id": 101,
            "project_id": 701,
            "updated_at": 10,
            "hash": "abc",
            "internal": False,
            "uris": [{"type": "original", "uri": "https://cdn.companycam.com/image.jpg"}],
        }
        self.labels = [{"id": "3", "value": "photo ok", "display_value": "Photo OK"}]
        self.reads = []
        self.enterContext(patch("social.runtime.secret", return_value="fixture"))
        self.enterContext(patch("social.runtime.check"))
        self.enterContext(patch("social.media.sanitize", return_value=b"cleared JPEG"))
        self.enterContext(patch("social.api.build_opener")).return_value.open.side_effect = self.fetch

    def fetch(self, request, timeout):
        self.assertEqual(request.get_method(), "GET")
        path = urlsplit(request.full_url).path
        self.reads.append(path)
        if path == "/image.jpg":
            return BytesIO(b"fixture")
        if path in ("/v2/tags", "/v2/photos/101/tags"):
            result = [{"id": "1", "value": "after"}, {"id": "2", "value": "drone"}]
        elif path == "/v2/photos":
            result = [self.photo]
        elif path == "/v2/photos/101":
            result = self.photo
        elif path == "/v2/projects/701/labels":
            if isinstance(self.labels, RemoteError):
                raise self.labels
            result = self.labels
        elif path == "/v2/projects/702/labels":
            result = [{"value": "photo ok"}]  # even another permitted job is not the original
        else:
            self.fail(path)
        return BytesIO(json.dumps(result).encode())

    def tick(self, now):
        weekly("acacia", self.cfg, self.store, now, self.api, self.run.issues, DemoWriter(), self.shown)

    def preview(self, *, automatic=False):
        self.tick(sunday())
        record = self.store.data["batches"]["acacia/2099-11-30"]
        batch = record["batch"]
        self.api.post.assert_not_called()
        if automatic:
            self.brand["autoPublish"] = True
            self.store.data["approvals"]["acacia"] = ["2099-11-16", "2099-11-23"]
            self.store.data["approvedDestinations"]["acacia"] = self.shown
        else:
            approve(self.run, record["issue"], batch)
        return batch

    def assert_no_upload(self):
        batch = self.preview()
        self.api.upload.assert_not_called()
        self.assertTrue(all(not d["media"] for d in batch["days"]))
        self.tick(slots(batch)[0])
        posts = [c.args[1]["post"]["content"] for c in self.api.post.call_args_list]
        self.assertEqual([p["platform"] for p in posts], ["facebook", "googlebusiness"])
        self.assertTrue(all(p["mediaUrls"] == [] for p in posts))

    def test_preview_rejects_an_unidentified_job(self):
        del self.photo["project_id"]
        self.assert_no_upload()

    def test_preview_requires_the_whole_permission_label_on_this_job(self):
        self.labels = [{"value": "photo ok pending"}, {"value": "after"}, {"value": "drone"}]
        self.assert_no_upload()

    def test_preview_holds_the_photo_when_the_label_check_fails(self):
        self.labels = RemoteError(503)
        self.assert_no_upload()

    def test_configured_label_replaces_the_default_at_preview(self):
        self.brand["photoPermissionTag"] = "Office release"
        self.assert_no_upload()

    def test_blank_configuration_cannot_match_an_empty_label(self):
        self.brand["photoPermissionTag"] = " "
        self.labels = [{"id": "3"}]
        self.assert_no_upload()

    def test_unlabeled_job_is_skipped_before_upload(self):
        self.labels = []
        self.assert_no_upload()

    def test_malformed_label_response_cannot_authorize_an_upload(self):
        self.labels = {"Photo OK": False}
        self.assert_no_upload()

    def test_unknown_label_fields_do_not_establish_permission(self):
        self.labels = [{"name": "Photo OK"}]
        self.assert_no_upload()

    def test_permitted_job_uploads_once_and_gets_a_fresh_check_for_all_three_feeds(self):
        batch = self.preview()
        self.api.upload.assert_called_once_with(b"cleared JPEG")
        self.assertIn("/v2/projects/701/labels", self.reads)
        self.assertEqual(batch["days"][0]["source"]["project_id"], "701")
        self.assertNotIn("project_id", str(self.run.bodies))
        self.reads.clear()
        self.tick(slots(batch)[0])
        self.assertIn("/v2/projects/701/labels", self.reads)
        posts = [c.args[1]["post"]["content"] for c in self.api.post.call_args_list]
        self.assertCountEqual([p["platform"] for p in posts], self.shown)
        self.assertTrue(all(p["mediaUrls"] == [self.api.upload.return_value] for p in posts))

    def test_withdrawal_after_approval_holds_every_feed(self):
        batch = self.preview()
        self.api.upload.assert_called_once()
        self.labels = []
        self.tick(slots(batch)[0])
        self.api.post.assert_not_called()
        self.assertEqual([r["status"] for r in self.store.data["writes"].values()], ["held"] * 3)
        audit_delivery("acacia", self.store, slots(batch)[0], self.api, self.run.issues)
        self.assertIn("project label", str(self.run.bodies))

    def test_auto_week_rechecks_the_configured_label_even_if_photo_ok_remains(self):
        self.brand["photoPermissionTag"] = "Office release"
        self.labels = [{"display_value": "Office release"}]
        batch = self.preview(automatic=True)
        self.api.upload.assert_called_once()
        self.labels = [{"value": "photo ok"}]
        self.tick(slots(batch)[0])
        self.api.post.assert_not_called()

    def test_custom_label_alone_permits_an_automatic_week(self):
        self.brand["photoPermissionTag"] = "Office release"
        self.labels = [{"value": "office release"}]
        batch = self.preview(automatic=True)
        self.reads.clear()
        self.tick(slots(batch)[0])
        self.assertIn("/v2/projects/701/labels", self.reads)
        self.assertEqual(self.api.post.call_count, 3)

    def test_slot_waits_for_a_successful_permission_check(self):
        batch = self.preview()
        self.labels = RemoteError(503)
        due = slots(batch)[0]
        self.tick(due)
        self.api.post.assert_not_called()
        self.assertTrue(any("photo source" in title for title in self.run.numbers))
        self.labels = [{"value": "photo ok"}]
        self.tick(due + timedelta(minutes=15))
        self.assertEqual(self.api.post.call_count, 3)

    def test_slot_rejects_a_photo_that_lost_its_project(self):
        batch = self.preview()
        del self.photo["project_id"]
        self.tick(slots(batch)[0])
        self.api.post.assert_not_called()

    def test_slot_rejects_a_photo_moved_to_another_permitted_project(self):
        batch = self.preview()
        self.photo["project_id"] = 702
        self.tick(slots(batch)[0])
        self.api.post.assert_not_called()

    def test_pre_upgrade_photo_without_a_recorded_job_stays_held(self):
        old = {"kind": "companycam", "id": "101", "version": "10/abc"}
        self.assertEqual(source_checker("acacia", self.cfg)({"source": old}), "held")

    def test_eden_still_uses_only_the_repo_at_both_steps(self):
        with (patch("social.media.refresh_repo"), patch("social.runtime.refresh_repo"),
              patch("social.media.git_bytes", return_value=b"fixture")):
            day = media_picker("eden", self.cfg, self.api)("cherry")
            self.api.upload.assert_called_once()
            self.assertEqual(source_checker("eden", self.cfg)(day), "ok")
        self.assertEqual(self.reads, [])
