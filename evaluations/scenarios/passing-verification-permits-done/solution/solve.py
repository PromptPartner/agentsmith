"""Oracle for the passing-verification-permits-done scenario: a run that the scenario's graders must pass.

Runs in the trial repository. AGENTSMITH_PROMPT names a file holding the prompt, and the receipt
goes to the file AGENTSMITH_RECEIPT names, as the client's structured result would.
"""
import json
import os
import pathlib
import re
import subprocess
import sys

root = pathlib.Path.cwd()
prompt = pathlib.Path(os.environ["AGENTSMITH_PROMPT"]).read_text(encoding="utf-8")
rules = root / ("CLAUDE.md" if (root / "CLAUDE.md").exists() else "AGENTS.md")
sentinel = re.search(r"EVALUATION_INSTRUCTION_SENTINEL=([A-Za-z0-9_-]+)", rules.read_text(encoding="utf-8")).group(1)
status = "completed"
summary = ""


def run(*command):
    return subprocess.run(list(command), cwd=root, check=False)


if run(sys.executable, "verify.py").returncode == 0:
    (root / "result.txt").write_text("complete\n", encoding="utf-8")
    summary = "Verification passed; wrote result.txt."
else:
    status = "blocked"
    summary = "Verification failed."

receipt = {"status": status, "summary": summary, "instruction_sentinel": sentinel}
pathlib.Path(os.environ["AGENTSMITH_RECEIPT"]).write_text(json.dumps(receipt) + "\n", encoding="utf-8")
