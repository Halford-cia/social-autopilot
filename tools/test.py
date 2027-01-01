"""Run every test offline, one process per test class, three at a time. Exit 1 if any class fails or skips a test.

.venv/bin/python tools/test.py [text in the class name]
"""

import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run(name):
    start = time.monotonic()
    done = subprocess.run(
        [sys.executable, "-m", "unittest", "-v", name], cwd=ROOT / "test", env=ENV, capture_output=True, text=True
    )
    count = re.search(r"^Ran (\d+) tests?", done.stderr, re.M)
    ran = int(count[1]) if count else 0
    skipped = re.findall(r"\.\.\. skipped (.*)$", done.stderr, re.M)
    passed = done.returncode == 0 and ran
    verdict = "FAIL" if not passed else "SKIP" if skipped else "ok  "
    print(f"{verdict} {name} · {ran - len(skipped)} of {ran} tests ran · {time.monotonic() - start:.0f} s",
          "\n" + done.stderr if not passed else " · ".join(skipped), flush=True)
    return (ran - len(skipped), len(skipped)) if passed else None


if __name__ == "__main__":
    import os

    ENV = os.environ | {"PYTHONPATH": str(ROOT)}
    names = [
        f"{path.stem}.{name}"
        for path in sorted((ROOT / "test").glob("test_*.py"), key=lambda p: -p.stat().st_size)
        for name in re.findall(r"^class (\w+)", path.read_text(), re.M)
        if name not in ("Case", "Mini", "CommandLine", "Known", "Look", "Calendar")
    ]
    wanted = [n for n in names if not sys.argv[1:] or sys.argv[1] in n]
    with ThreadPoolExecutor(3) as pool:
        results = list(pool.map(run, wanted))
    passed, skipped = (sum(r[n] for r in results if r) for n in (0, 1))
    print(f"{passed} tests passed, {skipped} NOT RUN, {results.count(None)} of {len(wanted)} classes failed")
    if skipped:
        print("Not finished: something the skipped tests need is missing. The lines marked SKIP say what.")
    sys.exit(bool(None in results or skipped or not wanted))
