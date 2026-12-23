"""Run one test file and print its result in one block, so parallel files do not mix."""

import io
import sys
import unittest
from pathlib import Path

root = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root), str(root / "test")]
name = Path(sys.argv[1]).stem
out = io.StringIO()
result = unittest.TextTestRunner(stream=out).run(unittest.defaultTestLoader.loadTestsFromName(name))
print(f"== {name}\n{out.getvalue()}", flush=True)
sys.exit(not (result.wasSuccessful() and result.testsRun))
