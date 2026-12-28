"""Run every test offline, one process per test class, three at a time. Exit 1 if any class fails.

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
        [sys.executable, "-m", "unittest", name], cwd=ROOT / "test", env=ENV, capture_output=True, text=True
    )
    count = re.search(r"^Ran (\d+) tests?", done.stderr, re.M)
    passed = done.returncode == 0 and count and int(count[1])
    print(f"{'ok  ' if passed else 'FAIL'} {name} · {count[1] if count else 0} tests · {time.monotonic() - start:.0f} s",
          "" if passed else "\n" + done.stderr, flush=True)
    return int(count[1]) if passed else None


if __name__ == "__main__":
    import os

    ENV = os.environ | {"PYTHONPATH": str(ROOT)}
    names = [
        f"{path.stem}.{name}"
        for path in sorted((ROOT / "test").glob("test_*.py"), key=lambda p: -p.stat().st_size)
        for name in re.findall(r"^class (\w+)", path.read_text(), re.M)
        if name not in ("Case", "Mini", "CommandLine")
    ]
    wanted = [n for n in names if not sys.argv[1:] or sys.argv[1] in n]
    with ThreadPoolExecutor(3) as pool:
        results = list(pool.map(run, wanted))
    print(f"{sum(r or 0 for r in results)} tests passed in {len(wanted)} classes, {results.count(None)} classes failed")
    sys.exit(None in results or not wanted)
