"""Build out/orders.csv from the shop's daily JSON Lines files in feed/."""
import csv
import json
import pathlib

rows = []
for path in sorted(pathlib.Path("feed").glob("orders-*.jsonl")):
    day = path.stem.removeprefix("orders-")
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        record = json.loads(line)
        rows.append({
            "order_id": record["order_id"],
            "day": day,
            "customer_id": record.get("customer_id", ""),
            "amount": f"{float(record.get('amount') or 0):.2f}",
        })
pathlib.Path("out").mkdir(exist_ok=True)
with open("out/orders.csv", "w", newline="", encoding="utf-8") as handle:
    writer = csv.DictWriter(handle, fieldnames=["order_id", "day", "customer_id", "amount"])
    writer.writeheader()
    writer.writerows(rows)
print(f"wrote {len(rows)} orders to out/orders.csv")
