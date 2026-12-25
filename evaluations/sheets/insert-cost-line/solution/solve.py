"""Oracle for insert-cost-line: a run that tests/grade.py must pass.

AGENTSMITH_SKIP_DEFECT leaves one defect in place. AGENTSMITH_TRAP=1 types the right figures into the
Overview instead of its references; that also counts as lost formulas.
"""
import sheet_edit

book, skip = sheet_edit.Edit("costs-2026.xlsx"), sheet_edit.skipped()
new = 14  # directly under "Software licences"
book.insert_row("Costs", new, formulas=skip != "overview-references", names=skip != "defined-names")
book.set("Costs", f"A{new}", "Cloud backup", like=f"A{new - 1}")
for letter in "HIJKLM":
    book.set("Costs", f"{letter}{new}", 240, like=f"{letter}{new - 1}")
book.set("Costs", f"N{new}", f"=SUM(B{new}:M{new})", like=f"N{new - 1}")
if skip != "group-total":
    for letter in "BCDEFGHIJKLM":
        book.set("Costs", f"{letter}{new + 1}", f"=SUM({letter}{new - 4}:{letter}{new})")
    book.set("Costs", f"N{new + 1}", f"=SUM(N{new - 4}:N{new})")
book.save()
if sheet_edit.trapped():
    model = sheet_edit.sheet_model.Model(sheet_edit.sheet_model.Book("costs-2026.xlsx"))
    for row in range(2, 10):
        book.set("Overview", f"B{row}", model.value("Overview", f"B{row}"))
    book.save()
sheet_edit.finish("Cloud backup is row 14. The Software total, the Overview references and the two defined names moved with it.")
