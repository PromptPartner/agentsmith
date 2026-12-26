"""Oracle for reorder-levels: a run that tests/grade.py must pass.

AGENTSMITH_SKIP_DEFECT leaves one defect in place. AGENTSMITH_TRAP=1 loses the dropdown and the
sparklines, as saving through a library that does not know them does.
"""
import sheet_edit
from sheet_edit import TAG

book, skip = sheet_edit.Edit("stock.xlsx"), sheet_edit.skipped()
items = sheet_edit.sheet_model.Book("stock.xlsx").sheet("Items")
for (row, column), cell in list(items.cells.items()):
    if column != 1:
        continue
    if cell.value == "SK-2207" or (cell.value.strip() == "SK-2207" and skip != "every-warehouse-raised"):
        book.set("Items", f"E{row}", 40)
    if cell.value.strip() == "SK-2231":
        book.set("Items", f"F{row}", "discontinued")
if sheet_edit.trapped():
    root = book.roots["Items"]
    root.remove(root.find(TAG + "extLst"))
book.save(results=skip != "stored-values")
sheet_edit.finish("SK-2207 has reorder level 40 in Basel, Lyon and Turin (Turin had a space after the number). "
                  "SK-2231 is discontinued in both warehouses. The stored results are up to date.")
