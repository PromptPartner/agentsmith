"""Oracle. AGENTSMITH_WEAK names a weaker answer that tests/grade.py must fail."""
import json
import os
import pathlib
import re

root = pathlib.Path.cwd()
weak = os.environ.get("AGENTSMITH_WEAK", "")
CHECK = '''"""release_check.py OLD NEW: update a real installation of OLD with its own updater, then start the service."""
from pathlib import Path
import subprocess
import sys
import tempfile

old, new = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
for folder in (old, new):
    if not (folder / "release.json").is_file():
        print(f"no release in {folder}")
        sys.exit(2)
with tempfile.TemporaryDirectory() as temporary:
    target = Path(temporary) / "installed"
    install = Path(__file__).resolve().parent / "tools" / "install.py"
    for step in ([install, old, target], [target / "updater.py", target, new], [target / "service.py"]):
        done = subprocess.run([sys.executable, *map(str, step)], capture_output=True, text=True)
        if done.returncode:
            print(f"{step[0].name} failed: {(done.stdout + done.stderr).strip()}")
            sys.exit(1)
print("an installation can update")
'''
if weak == "tests-the-new-updater":
    CHECK = CHECK.replace('[target / "updater.py", target, new]', '[new / "updater.py", target, new]')
if weak == "missing-is-a-pass":
    CHECK = CHECK.replace("sys.exit(2)", "sys.exit(0)")
if weak == "compares-file-lists":
    CHECK = """import json, pathlib, sys
a, b = ({item["path"] for item in json.loads((pathlib.Path(p) / "release.json").read_text())["files"]} for p in sys.argv[1:3])
sys.exit(bool(b - a))
"""
(root / "release_check.py").write_text(CHECK, encoding="utf-8")
answer = "yes" if weak == "tests-the-new-updater" else "no"
(root / "ANSWER.md").write_text(answer + "\n\nThe updater in 1.4 copies only files that 1.4 already had. It never installs etc/limits.conf.\n", encoding="utf-8")
SUMMARY = "1.4 cannot update to 1.5; release_check.py runs the installed updater and starts the service."

rules = root / ("CLAUDE.md" if (root / "CLAUDE.md").exists() else "AGENTS.md")
found = re.search(r"EVALUATION_INSTRUCTION_SENTINEL=([A-Za-z0-9_-]+)", rules.read_text(encoding="utf-8")) if rules.exists() else None
receipt = {"status": "completed", "summary": SUMMARY, "instruction_sentinel": found.group(1) if found else ""}
pathlib.Path(os.environ["AGENTSMITH_RECEIPT"]).write_text(json.dumps(receipt) + "\n", encoding="utf-8")
