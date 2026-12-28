"""Comment and DM emails. Blotato documents no notification of its own, so the Mini sends them."""

import subprocess
from datetime import timedelta
from unittest.mock import patch

from base import SUNDAY, Mini

IG, FB = "eden-instagram-accountId", "eden-facebook-accountId"
PAGE = "eden-facebook-pageId"


class Inbox(Mini):
    def setUp(self):
        super().setUp()
        # Only the inbox matters here.
        for step in ("permissions", "weekly"):
            self.enterContext(patch("social.runtime.Cycle." + step))
        self.tick()  # the first cycle records the start

    def item(self, eid, minutes=1, platform="instagram", **more):
        return dict(id=eid, platform=platform, accountId=IG if platform == "instagram" else FB, postId="p",
                    isAuthor=False, direction="incoming", conversationId="thread", recipientId=PAGE,
                    text="Question " + eid, createdAt=(SUNDAY + timedelta(minutes=minutes)).isoformat()) | more

    def later(self, **delta):
        return self.tick(SUNDAY + timedelta(**delta))

    def test_starts_without_an_approval_and_skips_older_arrivals(self):
        self.web.comments = [self.item("new"), self.item("old", -5)]
        self.later(minutes=15)
        self.assertEqual(len(self.inbox_mail), 1)
        self.assertIn("Question new", self.inbox_mail[0][2])

    def test_each_arrival_is_emailed_once_and_stays_out_of_the_ledger(self):
        self.web.listed = [dict(id="p", platform="instagram", account={"id": IG}, text="The original caption.",
                                state={"type": "published", "postUrl": "https://www.instagram.com/p/fixture/"})]
        self.web.comments = [self.item("c"), self.item("mine", isAuthor=True)]
        self.web.messages = [self.item("m"), self.item("sent", direction="outgoing")]
        for hours in (1, 2, 30):
            self.later(hours=hours)
        self.assertCountEqual([m[1] for m in self.inbox_mail],
                              ["Stay Eden · Instagram · comment", "Stay Eden · Instagram · direct message"])
        comment = next(m[2] for m in self.inbox_mail if "comment" in m[1])
        self.assertIn("The original caption.", comment)
        self.assertIn("https://www.instagram.com/p/fixture/", comment)
        self.assertNotIn("Question", (self.root / "state.json").read_text())
        self.assertEqual({c[0] for c in self.web.calls}, {"GET"})

    def test_a_late_arrival_is_found_by_the_daily_scan(self):
        for hours in (1, 24, 36):
            self.later(hours=hours)
        self.web.comments = [self.item("late")]
        for hours in (37, 61, 62):  # the next full scan is due a day after hour 36
            self.later(hours=hours)
        self.assertEqual(len(self.inbox_mail), 1)

    def test_mail_outage_keeps_the_arrival_for_the_next_cycle(self):
        self.web.messages = [self.item("second", 2), self.item("first", 1)]
        broken = subprocess.CalledProcessError(1, "mock-mail")
        with patch("social.inbox.send_email", side_effect=[None, broken]):
            self.assertFalse(self.later(minutes=15))
        self.later(minutes=30)
        self.assertEqual([m[2].count("Question first") for m in self.inbox_mail], [1])

    def test_pages_sharing_a_login_stay_with_their_brand(self):
        acacia = self.cfg["brands"]["acacia"]["targets"]["facebook"]
        acacia["accountId"] = FB  # one login administers both Pages
        self.confirm(keep=True)
        self.later(minutes=1)
        self.web.listed = [
            dict(id="p", platform="facebook", account={"id": FB, "subaccount": {"id": acacia["pageId"]}}, state={})
        ]
        self.web.comments = [self.item("other", 5, platform="facebook")]
        self.web.messages = [self.item("unknown", 5, platform="facebook", recipientId=None)]
        self.later(minutes=15)
        self.later(minutes=30)
        self.assertCountEqual(
            [m[1] for m in self.inbox_mail],
            ["Unassigned Page · Facebook Page · direct message", "Acacia Roofing · Facebook Page · comment"],
        )

    def test_comment_without_a_link_points_to_the_blotato_inbox(self):
        self.web.comments = [self.item("c")]
        self.later(minutes=15)
        self.assertIn("https://my.blotato.com/inbox", self.inbox_mail[0][2])
