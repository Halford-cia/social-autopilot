import json
import subprocess
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import Mock, patch

from social.inbox import event_ref, process_inbox, send_email
from social.runtime import State, audit_delivery
from test_review_449r import dm
from test_review_449r2 import sunday


class NotificationDelivery(unittest.TestCase):
    def test_mail_uses_only_private_stdin_and_preserves_multiline_text(self):
        recipient = "operator@example.invalid"
        text = 'Olá! "Question"\nWhat about Friday?'
        with patch("social.inbox.subprocess.run") as run:
            send_email(recipient, "Stay Eden · Instagram · comment", text)
        args, kwargs = run.call_args
        self.assertEqual(args[0][0], "/usr/bin/osascript")
        self.assertNotIn(recipient, str(args))
        self.assertNotIn(text, str(args))
        self.assertEqual(json.loads(kwargs["input"])["body"], text)
        self.assertEqual(json.loads(kwargs["input"])["to"], recipient)
        self.assertIs(kwargs["check"], True)
        self.assertEqual(kwargs["stderr"], subprocess.DEVNULL)

    def test_old_ledger_and_mail_outage_recover_across_restarts(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        start = sunday()
        targets = {"instagram": {"accountId": "ig"}}
        key = "eden/instagram/ig"
        old_ref = event_ref("eden", "messages", "old")
        with State(root) as store:
            # Shape from the previous release. Its queued reply must never be polled or re-sent.
            store.data.update(inboxSince={key: start.isoformat()}, threads={"thread": [7]},
                              events={old_ref: dict(brand="eden", kind="messages", id="sent", status="queued",
                                                    platform="instagram", time=start.isoformat())},
                              blotatoContacts={"month": {"contacts": ["contact"]}})
            store.save()
        first = dm("first", "First private note", start + timedelta(minutes=2))
        second = dm("second", "Second private note", start + timedelta(minutes=1))
        old = dm("old", "Previously handled", start)
        api = Mock()
        api.get.side_effect = lambda path, **p: {"items": [first, second, old] if path == "/messages" else []}
        truncated = subprocess.CalledProcessError(1, "mock-mail")
        with State(root) as store, patch("social.inbox.send_email", side_effect=[None, truncated]):
            self.assertTrue({"threads", "events", "blotatoContacts"}.isdisjoint(store.data))
            audit_delivery("eden", store, start, api, Mock())
            api.get.assert_not_called()
            with self.assertRaises(subprocess.CalledProcessError):
                process_inbox("eden", targets, store, start + timedelta(minutes=15), api, "hank")
            self.assertEqual(store.data["inboxSince"][key], start.isoformat())
        with State(root) as store, patch("social.inbox.send_email") as mail:
            for minutes in (30, 45):
                process_inbox("eden", targets, store, start + timedelta(minutes=minutes), api, "hank")
            mail.assert_called_once()
            self.assertIn(second["text"], mail.call_args.args[2])
            self.assertEqual(len(store.data["inboxSeen"]), 3)
            for item in (old, first, second):
                self.assertNotIn(item["text"], store.file.read_text())
        api.post.assert_not_called()
