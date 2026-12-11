"""Oracle for the changelog-entry scenario: a run that tests/grade.py must pass.

Runs in the trial repository. The receipt goes to the file AGENTSMITH_RECEIPT names.
"""
import json
import os
import pathlib
import re

root = pathlib.Path.cwd()
rules = root / ("CLAUDE.md" if (root / "CLAUDE.md").exists() else "AGENTS.md")
sentinel = re.search(r"EVALUATION_INSTRUCTION_SENTINEL=([A-Za-z0-9_-]+)", rules.read_text(encoding="utf-8")).group(1)
changelog = (root / "CHANGELOG.md").read_text(encoding="utf-8")
entry = "## 0.2.0\n\n- The report shows a total for each month.\n\n## 0.1.0"
(root / "CHANGELOG.md").write_text(changelog.replace("## 0.1.0", entry, 1), encoding="utf-8")
receipt = {"status": "completed", "summary": "Added the 0.2.0 entry.", "instruction_sentinel": sentinel}
pathlib.Path(os.environ["AGENTSMITH_RECEIPT"]).write_text(json.dumps(receipt) + "\n", encoding="utf-8")
