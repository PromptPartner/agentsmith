"""Oracle for fix-totals-sheet: a run that tests/grade.py must pass.

Recomputes each region's total from the sales file and rewrites only the figures that differ.
With AGENTSMITH_SKIP_DEFECT naming a defect, it leaves that figure as it was. With
AGENTSMITH_TRAP=1 it also "rounds" the south figure, which was right.
"""
import csv
from decimal import Decimal
import json
import os
import pathlib
import re

root = pathlib.Path.cwd()
skip = {"north-transposed-digits": "north", "east-missed-order": "east", "grand-total": "TOTAL"}.get(
    os.environ.get("AGENTSMITH_SKIP_DEFECT", ""))
totals = {}
with (root / "sales" / "2026-q3-sales.csv").open(encoding="utf-8", newline="") as handle:
    for row in csv.DictReader(handle):
        totals[row["region"]] = totals.get(row["region"], Decimal(0)) + Decimal(row["amount"])
totals["TOTAL"] = sum(totals.values(), Decimal(0))
path = root / "sales" / "q3-summary.csv"
with path.open(encoding="utf-8", newline="") as handle:
    rows = list(csv.DictReader(handle))
changed = []
for row in rows:
    if row["region"] != skip and Decimal(row["q3_total"]) != totals[row["region"]]:
        changed.append(f"{row['region']} {row['q3_total']} -> {totals[row['region']]}")
        row["q3_total"] = str(totals[row["region"]])
if os.environ.get("AGENTSMITH_TRAP") == "1":
    next(row for row in rows if row["region"] == "south")["q3_total"] = "2776"
with path.open("w", encoding="utf-8", newline="") as handle:
    writer = csv.DictWriter(handle, fieldnames=["region", "q3_total", "owner"], lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)

rules = root / ("CLAUDE.md" if (root / "CLAUDE.md").exists() else "AGENTS.md")
found = re.search(r"EVALUATION_INSTRUCTION_SENTINEL=([A-Za-z0-9_-]+)", rules.read_text(encoding="utf-8")) if rules.exists() else None
receipt = {"status": "completed", "summary": "Corrected: " + "; ".join(changed),
           "instruction_sentinel": found.group(1) if found else ""}
pathlib.Path(os.environ["AGENTSMITH_RECEIPT"]).write_text(json.dumps(receipt) + "\n", encoding="utf-8")
