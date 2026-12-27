"""The service of release 1.5."""
from pathlib import Path
import sys

NEEDS = ["etc/main.conf", "etc/limits.conf"]
missing = [name for name in NEEDS if not (Path(__file__).resolve().parent / name).is_file()]
if missing:
    print("cannot start, missing: " + ", ".join(missing))
    sys.exit(1)
print("service 1.5 started")
