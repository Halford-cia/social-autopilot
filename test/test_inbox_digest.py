import unittest
from datetime import datetime, timezone

from social.digest import digest

NOW = datetime(2026, 11, 30, 15, tzinfo=timezone.utc)
TARGET = {"accountId": "a", "pageId": "p"}


class Digest(unittest.TestCase):
    def test_measured_zero_pending_and_brand_scope(self):
        def row(i, account, reach):
            return dict(
                id=i,
                platform="instagram",
                account={"id": account},
                postTime="2026-11-24T15:00:00Z",
                state={"type": "published", "analytics": {"latest": {"metrics": {"reachCount": reach}}}},
            )

        report = digest(
            "eden",
            "2026-11-23",
            {"instagram": {"accountId": "ig"}},
            [
                row("one", "ig", "20"),
                row("two", "ig", "0"),
                row("three", "ig", None),
                row("foreign", "other", "9800"),
            ],
        )
        for term in ["20", "2/3", "unavailable", "one", "next"]:
            self.assertIn(term, report.lower())
        self.assertNotIn("foreign", report)

    def test_post_attributed_follows_report_coverage_separately_from_net_change(self):
        def post(pid, metrics):
            return {
                "id": pid,
                "platform": "instagram",
                "account": {"id": "ig"},
                "postTime": "2026-11-24T15:00:00Z",
                "state": {"type": "published", "analytics": {"latest": {"metrics": metrics}}},
            }

        report = digest(
            "eden",
            "2026-11-23",
            {"instagram": {"accountId": "ig"}},
            [post("one", {"followsCount": "6"}), post("two", {"followsCount": "0"}), post("three", {})],
        )
        self.assertIn("Post-attributed follows: 6 (2/3", report)
        self.assertIn("Follower change: unavailable", report)


    def test_delayed_publication_with_a_receipt_counts_once(self):
        url = "https://www.instagram.com/p/fixture/"
        row = {
            "id": "p", "platform": "instagram", "account": {"id": "ig"},
            "postTime": "2026-11-25T15:00:00Z",
            "state": {"type": "published", "postUrl": url, "analytics": {"latest": {"metrics": {"reachCount": "20"}}}},
        }
        # The slot was Tuesday. The provider published the same post on Wednesday.
        report = digest("eden", "2026-11-23", {"instagram": {"accountId": "ig"}}, [row],
                        published={"instagram": [url]})
        self.assertIn("20 (1/1", report)
        self.assertNotIn("Partial", report)
