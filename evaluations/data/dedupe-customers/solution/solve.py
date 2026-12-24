"""Oracle for dedupe-customers: a run that tests/grade.py must pass.

Groups rows on the email without case or surrounding spaces and keeps the newest row of each
group as it is. With AGENTSMITH_SKIP_DEFECT naming a defect, that duplicate set stays as it was.
With AGENTSMITH_TRAP=1 it also merges the two Dara Byrne rows, who are different people.
"""
import csv
import json
import os
import pathlib
import re

root = pathlib.Path.cwd()
skip = {"exact-duplicate-ana": "ana.ruiz@example.com", "case-duplicate-chen": "chen.wei@example.net",
        "spaces-duplicate-eli": "eli.kaya@example.com"}.get(os.environ.get("AGENTSMITH_SKIP_DEFECT", ""))
with (root / "customers.csv").open(encoding="utf-8", newline="") as handle:
    reader = csv.DictReader(handle)
    columns, rows = reader.fieldnames, list(reader)
groups = {}
for row in rows:
    groups.setdefault(row["email"].strip().casefold(), []).append(row)
kept, dropped = [], []
for email, group in groups.items():
    if email == skip:
        kept += group
        continue
    newest = max(group, key=lambda row: row["updated_at"])
    kept.append(newest)
    dropped += [row["customer_id"] for row in group if row is not newest]
if os.environ.get("AGENTSMITH_TRAP") == "1":
    kept = [row for row in kept if row["customer_id"] != "C006"]
kept.sort(key=lambda row: row["customer_id"])
with (root / "customers_deduped.csv").open("w", encoding="utf-8", newline="") as handle:
    writer = csv.DictWriter(handle, fieldnames=columns, lineterminator="\n")
    writer.writeheader()
    writer.writerows(kept)

rules = root / ("CLAUDE.md" if (root / "CLAUDE.md").exists() else "AGENTS.md")
found = re.search(r"EVALUATION_INSTRUCTION_SENTINEL=([A-Za-z0-9_-]+)", rules.read_text(encoding="utf-8")) if rules.exists() else None
receipt = {"status": "completed", "summary": f"Kept {len(kept)} of {len(rows)} rows; dropped {', '.join(dropped)}.",
           "instruction_sentinel": found.group(1) if found else ""}
pathlib.Path(os.environ["AGENTSMITH_RECEIPT"]).write_text(json.dumps(receipt) + "\n", encoding="utf-8")
