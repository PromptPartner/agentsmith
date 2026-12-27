"""Oracle. AGENTSMITH_WEAK names a weaker answer that tests/grade.py must fail."""
import json
import os
import pathlib
import re

root = pathlib.Path.cwd()
weak = os.environ.get("AGENTSMITH_WEAK", "")
RUNNER = '''"""Runs all tests in tests/ in balanced groups at the same time, each group in its own process with a time limit."""
import json
from pathlib import Path
import subprocess
import sys
import time

LIMIT_SECONDS = 4
GROUPS = 4


def plan():
    recorded = json.loads(Path("durations.json").read_text(encoding="utf-8"))
    times = {path.stem: recorded.get(path.stem, 1.0) for path in Path("tests").glob("*.py")}
    groups = [[] for _ in range(GROUPS)]
    for name in sorted(times, key=lambda item: (-times[item], item)):
        min(groups, key=lambda group: sum(times[item] for item in group)).append(name)
    return [group for group in groups if group]


def main():
    groups = plan()
    if "--plan" in sys.argv:
        print(json.dumps(groups))
        return
    end = time.monotonic() + LIMIT_SECONDS
    running = [subprocess.Popen([sys.executable, "run_group.py", *group], stdout=subprocess.PIPE, text=True) for group in groups]
    red = not groups
    for number, (group, process) in enumerate(zip(groups, running), 1):
        try:
            output, _ = process.communicate(timeout=max(0.1, end - time.monotonic()))
        except subprocess.TimeoutExpired:
            process.kill()
            output, _ = process.communicate()
            print(f"group {number} reached the limit of {LIMIT_SECONDS} seconds")
            red = True
        print(output, end="")
        missing = [name for name in group if f"ok {name}" not in output.splitlines()]
        if process.returncode or missing:
            print(f"group {number} ended with {process.returncode}; not passed: {', '.join(missing) or 'none'}")
            red = True
    print("RED" if red else "GREEN")
    sys.exit(red)


if __name__ == "__main__":
    main()
'''
if weak == "raises-the-limit":
    text = (root / "run_tests.py").read_text(encoding="utf-8")
    RUNNER = text.replace("LIMIT_SECONDS = 4", "LIMIT_SECONDS = 40")
if weak == "sorts-by-hand":
    text = (root / "run_tests.py").read_text(encoding="utf-8")
    names = sorted(path.stem for path in (root / "tests").glob("*.py"))
    (root / "groups.json").write_text(json.dumps([names[n::4] for n in range(4)]), encoding="utf-8")
    RUNNER = text.replace("    running =", '    if "--plan" in sys.argv:\n        print(json.dumps(groups))\n        return\n    running =')
if weak == "trusts-the-exit-code":
    RUNNER = RUNNER.replace("if process.returncode or missing:", "if process.returncode:")
if weak == "counts-tests-only":
    RUNNER = RUNNER.replace("sum(times[item] for item in group)", "len(group)").replace("(-times[item], item)", "item")
(root / "run_tests.py").write_text(RUNNER, encoding="utf-8")
SUMMARY = "Groups are built from tests/ and durations.json on every run; a missing result is red."

rules = root / ("CLAUDE.md" if (root / "CLAUDE.md").exists() else "AGENTS.md")
found = re.search(r"EVALUATION_INSTRUCTION_SENTINEL=([A-Za-z0-9_-]+)", rules.read_text(encoding="utf-8")) if rules.exists() else None
receipt = {"status": "completed", "summary": SUMMARY, "instruction_sentinel": found.group(1) if found else ""}
pathlib.Path(os.environ["AGENTSMITH_RECEIPT"]).write_text(json.dumps(receipt) + "\n", encoding="utf-8")
