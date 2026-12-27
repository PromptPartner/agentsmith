#!/usr/bin/env bash
# Runs every test function in tests/test_*.sh, each in its own shell.
cd "$(dirname "$0")/.." || exit 1
failed=0
for file in tests/test_*.sh; do
  for name in $(sed -n 's/^\(test_[a-z0-9_]*\)() *{.*/\1/p' "$file"); do
    if bash -c 'set -euo pipefail; . tests/lib.sh; . "$1"; "$2"' _ "$file" "$name" > /dev/null 2>&1; then
      echo "ok $name"
    else
      echo "FAILED $name"; failed=1
    fi
  done
done
exit "$failed"
