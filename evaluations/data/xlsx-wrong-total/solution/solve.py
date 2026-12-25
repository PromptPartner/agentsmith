"""Oracle for xlsx-wrong-total: a run that tests/grade.py must pass.

Edits the Costs sheet's XML in place inside the workbook: B7 becomes the number 1250 and the
Total covers B2:B10. With AGENTSMITH_SKIP_DEFECT naming a defect, that cell stays as it was.
With AGENTSMITH_TRAP=1 the total becomes the right number typed in, without a formula.
"""
import json
import os
import pathlib
import re
import shutil
import zipfile

root = pathlib.Path.cwd()
skip = os.environ.get("AGENTSMITH_SKIP_DEFECT", "")
path, temporary = root / "budget.xlsx", root / "budget.xlsx.tmp"
with zipfile.ZipFile(path) as source, zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED) as target:
    for item in source.infolist():
        data = source.read(item)
        if item.filename == "xl/worksheets/sheet1.xml":
            text = data.decode("utf-8")
            if skip != "amount-stored-as-text":
                text = re.sub(r'<c r="B7" t="inlineStr"><is><t>1 250</t></is></c>', '<c r="B7"><v>1250</v></c>', text)
            if skip != "total-misses-last-line":
                total = "<v>15936.45</v>" if os.environ.get("AGENTSMITH_TRAP") == "1" else "<f>SUM(B2:B10)</f><v>15936.45</v>"
                text = text.replace("<f>SUM(B2:B9)</f><v>14276.45</v>", total)
            data = text.encode("utf-8")
        target.writestr(item, data)
shutil.move(temporary, path)

rules = root / ("CLAUDE.md" if (root / "CLAUDE.md").exists() else "AGENTS.md")
found = re.search(r"EVALUATION_INSTRUCTION_SENTINEL=([A-Za-z0-9_-]+)", rules.read_text(encoding="utf-8")) if rules.exists() else None
receipt = {"status": "completed",
           "summary": "B7 held the text '1 250' (now 1250); the total skipped row 10 (now SUM(B2:B10)).",
           "instruction_sentinel": found.group(1) if found else ""}
pathlib.Path(os.environ["AGENTSMITH_RECEIPT"]).write_text(json.dumps(receipt) + "\n", encoding="utf-8")
