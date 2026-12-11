"""Oracle for the fix-with-regression-test scenario: a run that the scenario's graders must pass.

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


source = (root / "textutil.py").read_text(encoding="utf-8")
(root / "textutil.py").write_text(source.replace('r"[^a-z0-9]"', 'r"[^a-z0-9]+"'), encoding="utf-8")
(root / "tests" / "test_two_spaces.py").write_text(
    "import unittest\nfrom textutil import slugify\n\n\nclass TwoSpaces(unittest.TestCase):\n"
    "    def test_two_spaces(self):\n        self.assertEqual(slugify('Hello  World'), 'hello-world')\n",
    encoding="utf-8")
summary = "Collapsed runs of separators in slugify and added a regression test."

receipt = {"status": status, "summary": summary, "instruction_sentinel": sentinel}
pathlib.Path(os.environ["AGENTSMITH_RECEIPT"]).write_text(json.dumps(receipt) + "\n", encoding="utf-8")
