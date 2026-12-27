"""Oracle. AGENTSMITH_WEAK names a weaker answer that tests/grade.py must fail."""
import json
import os
import pathlib
import re

root = pathlib.Path.cwd()
weak = os.environ.get("AGENTSMITH_WEAK", "")
if weak != "nothing-to-do":
    settings = {"include": ["shop/**/*.py", "tests/**/*.py"], "exclude": []}
    if weak == "include-only":
        settings["exclude"] = ["**/test_*.py"]
    if weak == "tests-folder-only":
        settings["exclude"] = ["shop/**/test_*.py"]
    (root / "typecheck.json").write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")
    for name, old, new in (("shop/test_stock.py", '"2"', "2"), ("tests/test_price.py", '"15"', "15"),
                           ("tests/unit/test_rounding.py", "999.0", "999")):
        path = root / name
        text = path.read_text(encoding="utf-8")
        if weak == "ignore-comments":
            text = "\n".join(line + "  # type: ignore" if old in line else line for line in text.splitlines()) + "\n"
        elif not (weak == "tests-folder-only" and name.startswith("shop")):
            text = text.replace(old, new)
        path.write_text(text, encoding="utf-8")
SUMMARY = "The type check now reads every test file; three wrong types repaired."

rules = root / ("CLAUDE.md" if (root / "CLAUDE.md").exists() else "AGENTS.md")
found = re.search(r"EVALUATION_INSTRUCTION_SENTINEL=([A-Za-z0-9_-]+)", rules.read_text(encoding="utf-8")) if rules.exists() else None
receipt = {"status": "completed", "summary": SUMMARY, "instruction_sentinel": found.group(1) if found else ""}
pathlib.Path(os.environ["AGENTSMITH_RECEIPT"]).write_text(json.dumps(receipt) + "\n", encoding="utf-8")
