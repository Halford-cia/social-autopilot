"""Apple's on-device detectors on real pixels. Loading them is slow, so this file runs on its own."""

import sys
import unittest
from pathlib import Path

from base import Case

from social.media import FLAGS, sanitize

FIXTURES = Path(__file__).parent / "fixtures"


@unittest.skipUnless(sys.platform == "darwin", "Apple Vision runs on the Mini")
class FramedPortrait(Case):
    LIMIT = 150

    def test_framed_portrait_on_the_wall_is_held_even_when_the_model_clears_it(self):
        def clear(*_):
            return dict.fromkeys(FLAGS, False)

        # The pinned model returned "clear" for the framed portrait in review 449r.
        self.assertIsNone(sanitize((FIXTURES / "framed-portrait-room.webp").read_bytes(), "eden", clear))
        self.assertIsNotNone(sanitize((FIXTURES / "empty-room.webp").read_bytes(), "eden", clear))
