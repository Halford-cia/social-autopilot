"""Photo screening, and the CompanyCam and repository sources behind it."""

import hashlib
import subprocess
import sys
import tempfile
from io import BytesIO
from pathlib import Path
from unittest.mock import Mock, patch

from base import Case
from PIL import Image

from social import media
from social.api import RemoteError
from social.media import FLAGS, candidate_url, company_photos, media_picker, recheck_company, recheck_repo, sanitize
from social.sources import blob_sha, refresh_repo

CLEAR = dict.fromkeys(FLAGS, False)


def picture(form="JPEG", size=(800, 600), **options):
    out = BytesIO()
    Image.new("RGB", size).save(out, form, **options)
    return out.getvalue()


def screen(data, brand="acacia", answer=CLEAR, faces=lambda _: True):
    return sanitize(data, brand, lambda *_: answer, faces=faces)


class Privacy(Case):
    def test_requires_both_tags_and_safe_metadata(self):
        photo = dict(
            tags=[{"label": "After"}, " drone "],
            uris=[{"type": "original", "uri": "https://cdn.companycam.com/photo.jpg"}],
        )
        self.assertTrue(candidate_url(photo))
        for bad in [
            dict(tags=["after"]),
            dict(tags=["after", "drone", "face"]),
            dict(description="Street sign in frame"),
            dict(description="House 62"),
            dict(coordinates={"lat": 1}),
            dict(internal=True),
            dict(metadata={"street_sign": True}),
            dict(house_number="fixture"),
        ]:
            self.assertIsNone(candidate_url(photo | bad))

    def test_explicit_all_clear_only(self):
        for answer in [None, {}, CLEAR | {"face": True}, CLEAR | {"uncertain": True}, CLEAR | {"street_sign": "false"}]:
            self.assertIsNone(screen(picture(), answer=answer))
        with Image.open(BytesIO(screen(picture()))) as output:
            self.assertEqual(output.format, "JPEG")
            self.assertFalse(output.getexif())
        self.assertIsNotNone(screen(picture("WEBP", (640, 480)), "eden"))

    def test_embedded_metadata_overrides_visual_clear(self):
        exif = Image.Exif()
        exif[270] = "House number visible"
        self.assertIsNone(screen(picture(exif=exif)))

    def test_final_exported_bytes_go_through_the_face_check(self):
        seen = []
        out = screen(picture(), faces=lambda data: seen.append(data) or True)
        self.assertEqual(seen, [out])
        self.assertIsNone(screen(picture(), faces=lambda _: False))

    def test_face_check_fails_closed_without_the_detector(self):
        with patch.dict(sys.modules, {"Vision": None}):
            self.assertFalse(media.face_free(picture()))


class CompanyCam(Case):
    SOURCE = {"kind": "companycam", "id": "7", "project_id": "701", "version": "10/abc"}
    BOTH = [{"value": "after"}, {"value": "drone"}]

    def photo(self, **changes):
        return dict(
            id="7", project_id="701", status="active", processing_status="processed", internal=False, hash="abc",
            updated_at=10, uris=[dict(type="original", uri="https://static.companycam.com/7.jpg")],
        ) | changes

    def fetcher(self, photo, tags, labels=({"value": "photo ok"},)):
        def fetch(method, url, headers):
            if "/v2/tags?" in url:
                return [{"value": "after", "id": "1"}, {"value": "drone", "id": "2"}]
            if "/projects/701/labels" in url:
                return list(labels)
            if "/photos/7/tags" in url:
                return tags
            return [photo] if "/photos?" in url else photo

        return fetch

    def test_only_exact_tags_on_a_permitted_job_are_offered(self):
        def offered(*args):
            return [source["id"] for _, source in company_photos("k", self.fetcher(*args), permission_tag="Photo OK")]

        self.assertEqual(offered(self.photo(), self.BOTH), ["7"])
        self.assertEqual(offered(self.photo(), self.BOTH[:1]), [])
        self.assertEqual(offered(self.photo(), self.BOTH, [{"name": "Photo OK"}, {"id": "3"}]), [])
        self.assertEqual(offered(self.photo(project_id=None), self.BOTH), [])

    def test_a_blank_label_setting_permits_nothing(self):
        self.assertEqual(list(company_photos("k", self.fetcher(self.photo(), self.BOTH, [{}]), permission_tag=" ")), [])

    def test_recheck_holds_untagged_internal_or_changed_photos(self):
        def recheck(fetch):
            return recheck_company(self.SOURCE, "k", fetch, permission_tag="Photo OK")

        self.assertEqual(recheck(self.fetcher(self.photo(), self.BOTH)), "ok")
        for photo, tags, labels in [
            (self.photo(), self.BOTH[:1], [{"value": "photo ok"}]),
            (self.photo(internal=True), self.BOTH, [{"value": "photo ok"}]),
            (self.photo(hash="new"), self.BOTH, [{"value": "photo ok"}]),
            (self.photo(), self.BOTH, []),
        ]:
            self.assertEqual(recheck(self.fetcher(photo, tags, labels)), "held")
        for status, verdict in [(404, "held"), (503, "retry"), (0, "retry")]:
            self.assertEqual(recheck(Mock(side_effect=RemoteError(status))), verdict)


class EdenRepository(Case):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.webp = picture("WEBP", (640, 480))
        self.upstream, self.clone = self.tmp / "upstream", self.tmp / "mini"
        (self.upstream / "public/images").mkdir(parents=True)
        (self.upstream / "public/images/cherry-3.webp").write_bytes(self.webp)
        self.git("init", "-q", "-b", "main")
        self.git("add", ".")
        self.git("commit", "-qm", "photos")
        subprocess.run(["git", "clone", "-q", str(self.upstream), str(self.clone)], check=True, capture_output=True)

    def git(self, *args, repo=None):
        subprocess.run(
            ["git", "-C", str(repo or self.upstream), "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
            check=True, capture_output=True,
        )

    def test_missing_candidates_are_skipped_and_nothing_is_uploaded(self):
        with patch("social.media.sanitize", return_value=b"clean"):
            pick = media_picker("eden", {"edenRepo": str(self.clone)})
            self.assertEqual(pick("cherry"), {
                "jpeg": b"clean",
                "sha": hashlib.sha256(b"clean").hexdigest(),
                "source": {"kind": "repo", "path": "public/images/cherry-3.webp", "blob": blob_sha(self.webp)},
            })
            self.assertIsNone(pick("oak"))

    def test_a_broken_repository_raises(self):
        with self.assertRaises(subprocess.SubprocessError):
            media_picker("eden", {"edenRepo": str(self.tmp)})

    def test_a_photo_removed_upstream_is_held(self):
        source = {"kind": "repo", "path": "public/images/cherry-3.webp", "blob": blob_sha(self.webp)}
        self.assertEqual(recheck_repo(source, self.clone), "ok")
        self.git("rm", "-q", "public/images/cherry-3.webp")
        self.git("commit", "-qm", "removed")
        refresh_repo(self.clone)
        self.assertEqual(recheck_repo(source, self.clone), "held")
        self.git("remote", "set-url", "origin", str(self.tmp / "gone"), repo=self.clone)
        with self.assertRaises(subprocess.SubprocessError):
            refresh_repo(self.clone)
