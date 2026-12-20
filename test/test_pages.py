import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import Mock, patch

from social.runtime import State, process_inbox

class FacebookPages(unittest.TestCase):
    def test_unassigned_dm_emails_hank_without_guessing_its_brand(self):
        now = datetime(2026, 11, 30, 19, tzinfo=UTC)
        item = dict(
            platform="facebook",
            direction="incoming",
            status="delivered",
            recipientId=None,
            id="fixture",
            text="How do I book?",
            senderId="private-sender",
            createdAt=now.isoformat(),
        )
        with tempfile.TemporaryDirectory() as tmp, State(Path(tmp)) as store:
            store.data["inboxSince"]["eden/facebook/parent/page"] = (now - timedelta(hours=1)).isoformat()
            api = Mock()
            mail = self.enterContext(patch("social.inbox.send_email"))
            api.get.side_effect = lambda path, **params: {"items": [item] if path == "/messages" else []}
            process_inbox(
                "eden", {"facebook": {"accountId": "parent", "pageId": "page"}}, store, now, api, "hank"
            )
            mail.assert_called_once()
            self.assertIn("Unassigned Page", mail.call_args.args[1])
            self.assertIn(item["text"], mail.call_args.args[2])
            api.post.assert_not_called()
            self.assertNotIn("private-sender", str(mail.call_args))

    def test_shared_login_cannot_send_an_eden_reply_to_acacia_comment(self):
        now = datetime(2026, 11, 30, 19, tzinfo=UTC)
        comment = dict(
            id="comment",
            accountId="parent",
            authorId="fixture-guest",  # Blotato reports the commenter; an unidentified one goes to the host
            isAuthor=False,
            platform="facebook",
            postId="post",
            status="posted",
            text="How do I book?",
            createdAt=now.isoformat(),
            parentCommentId=None,
        )
        def run(page):
            with tempfile.TemporaryDirectory() as tmp, State(Path(tmp)) as store:
                store.data["inboxSince"]["eden/facebook/parent/eden-page"] = (now - timedelta(minutes=30)).isoformat()
                api = Mock()
                mail = self.enterContext(patch("social.inbox.send_email"))

                def get(path, **params):
                    if path == "/comments":
                        return {"items": [comment]}
                    if path == "/posts":
                        return {"items": [{"id": "post", "account": {"id": "parent", "subaccount": {"id": page}}}]}
                    return {"items": []}

                api.get.side_effect = get
                target = {"facebook": {"accountId": "parent", "pageId": "eden-page"}}
                process_inbox("eden", target, store, now, api, "hank")
                api.post.assert_not_called()
                return mail

        run("eden-page").assert_called_once()
        run("acacia-page").assert_not_called()
