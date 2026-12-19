import unittest
from unittest.mock import patch

from social.sources import check_remote_blob


class Policy(unittest.TestCase):
    def test_a_stale_local_ref_cannot_satisfy_a_live_fact_check(self):
        with patch("social.sources.subprocess.check_output", return_value=b"wrong\n"):
            with self.assertRaises(ValueError):
                check_remote_blob("docs/marketing/FACTS.md", b"cached content")
