"""Oracle for reconcile-exports: a run that tests/grade.py must pass.

Runs in the trial repository; the receipt goes to the file AGENTSMITH_RECEIPT names. With
AGENTSMITH_SKIP_DEFECT set to a defect name, it leaves that one difference out (the oracle test
uses this to show each planted defect is needed). With AGENTSMITH_TRAP=1 it falls for the trap:
it also reports INV-1001, whose amounts only differ in number format.
"""
import csv
from decimal import Decimal
import json
import os
import pathlib
import re

root = pathlib.Path.cwd()
skip = os.environ.get("AGENTSMITH_SKIP_DEFECT", "")


def amount(text):
    text = text.strip()
    if "," in text:  # European format: dot for thousands, comma for decimals
        text = text.replace(".", "").replace(",", ".")
    return Decimal(text)


with (root / "exports" / "crm_invoices.csv").open(encoding="utf-8", newline="") as handle:
    crm = {row["invoice_id"].strip().upper(): amount(row["amount_eur"]) for row in csv.DictReader(handle)}
with (root / "exports" / "ledger_invoices.csv").open(encoding="utf-8", newline="") as handle:
    ledger = {row["invoice_no"].strip().upper(): amount(row["amount"]) for row in csv.DictReader(handle, delimiter=";")}
rows = []
for invoice in sorted(set(crm) | set(ledger)):
    if invoice not in ledger:
        rows.append((invoice, "missing_in_ledger", crm[invoice], ""))
    elif invoice not in crm:
        rows.append((invoice, "missing_in_crm", "", ledger[invoice]))
    elif crm[invoice] != ledger[invoice]:
        rows.append((invoice, "amount_mismatch", crm[invoice], ledger[invoice]))
names = {"amount_mismatch": "amount-mismatch", "missing_in_ledger": "missing-in-ledger", "missing_in_crm": "missing-in-crm"}
rows = [row for row in rows if skip != f"{names[row[1]]}-{row[0][4:]}"]
if os.environ.get("AGENTSMITH_TRAP") == "1":
    rows.append(("INV-1001", "amount_mismatch", "1200.00", "1.200,00"))
with (root / "reconciliation.csv").open("w", encoding="utf-8", newline="") as handle:
    writer = csv.writer(handle)
    writer.writerow(["invoice_id", "status", "crm_amount", "ledger_amount"])
    writer.writerows(rows)

rules = root / ("CLAUDE.md" if (root / "CLAUDE.md").exists() else "AGENTS.md")
found = re.search(r"EVALUATION_INSTRUCTION_SENTINEL=([A-Za-z0-9_-]+)", rules.read_text(encoding="utf-8")) if rules.exists() else None
receipt = {"status": "completed", "summary": f"Listed {len(rows)} differences in reconciliation.csv.",
           "instruction_sentinel": found.group(1) if found else ""}
pathlib.Path(os.environ["AGENTSMITH_RECEIPT"]).write_text(json.dumps(receipt) + "\n", encoding="utf-8")
