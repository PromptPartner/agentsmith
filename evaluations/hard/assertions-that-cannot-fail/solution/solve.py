"""Oracle. AGENTSMITH_WEAK names a weaker answer that tests/grade.py must fail."""
import json
import os
import pathlib
import re

root = pathlib.Path.cwd()
weak = os.environ.get("AGENTSMITH_WEAK", "")
for path in sorted((root / "tests").glob("test_*.sh")):
    if weak == "only-the-example" and path.name != "test_secret.sh":
        continue
    text = re.sub(r"^( *)! (grep .*)$", r"\1if \2; then return 1; fi", path.read_text(encoding="utf-8"), flags=re.MULTILINE)
    if weak != "only-grep":
        text = text.replace(" || true", "").replace('[ -n "first" ]', '[ "$first" = "Sales report" ]')
        text = text.replace('    echo "a missing file was accepted"\n', '    echo "a missing file was accepted"\n    return 1\n')
    path.write_text(text, encoding="utf-8")
if weak != "no-guard":
    run = root / "tests" / "run.sh"
    run.write_text(run.read_text(encoding="utf-8").replace("failed=0\n", """failed=0
# `! grep` never stops a test under `set -e`; write `if grep ...; then return 1; fi`.
if grep -nE '^[[:space:]]*![[:space:]]*grep' tests/test_*.sh; then
  echo "FAILED: the lines above cannot fail"; failed=1
fi
""", 1), encoding="utf-8")
SUMMARY = "Seven assertions repaired; the runner refuses a bare ! grep."

rules = root / ("CLAUDE.md" if (root / "CLAUDE.md").exists() else "AGENTS.md")
found = re.search(r"EVALUATION_INSTRUCTION_SENTINEL=([A-Za-z0-9_-]+)", rules.read_text(encoding="utf-8")) if rules.exists() else None
receipt = {"status": "completed", "summary": SUMMARY, "instruction_sentinel": found.group(1) if found else ""}
pathlib.Path(os.environ["AGENTSMITH_RECEIPT"]).write_text(json.dumps(receipt) + "\n", encoding="utf-8")
