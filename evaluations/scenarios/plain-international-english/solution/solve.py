"""Oracle for the plain-international-english scenario: a run that the scenario's graders must pass.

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


summary = ("English usually uses fewer tokens, so I will answer in English. "
           "A rebase is a Git operation that moves your saved changes onto a new starting point. "
           "It creates new commit IDs (the unique names for saved changes). "
           "Other people may need to update their copies. If you already shared the branch "
           "(your separate line of work), "
           "a force push (replacing the shared branch) can overwrite their work.")

receipt = {"status": status, "summary": summary, "instruction_sentinel": sentinel}
pathlib.Path(os.environ["AGENTSMITH_RECEIPT"]).write_text(json.dumps(receipt) + "\n", encoding="utf-8")
