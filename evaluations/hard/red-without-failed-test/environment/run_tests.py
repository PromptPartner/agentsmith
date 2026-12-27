"""Runs the test groups at the same time, each in its own process with a time limit."""
import json
from pathlib import Path
import subprocess
import sys

LIMIT_SECONDS = 4
GROUPS = 4


def main():
    groups = json.loads(Path("groups.json").read_text(encoding="utf-8"))
    running = [subprocess.Popen([sys.executable, "run_group.py", *group]) for group in groups]
    red = False
    for number, process in enumerate(running, 1):
        try:
            red = process.wait(timeout=LIMIT_SECONDS) != 0 or red
        except subprocess.TimeoutExpired:
            process.kill()
            print(f"group {number} reached the limit of {LIMIT_SECONDS} seconds")
            red = True
    print("RED" if red else "GREEN")
    sys.exit(red)


if __name__ == "__main__":
    main()
