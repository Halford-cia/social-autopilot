#!/bin/bash
# Run every test file as its own process, three at a time. Offline. Exit 1 if any file fails.
#   tools/test.sh [python]
cd "$(dirname "$0")/.." || exit 1
python="${1:-.venv/bin/python}"
printf '%s\n' test/test_*.py | xargs -n 1 -P 3 "$python" tools/run_test_file.py
