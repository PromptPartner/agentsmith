"""Oracle for december-sheet: a run that tests/grade.py must pass.

AGENTSMITH_SKIP_DEFECT leaves one defect in place. AGENTSMITH_TRAP=1 types the region totals into the
new sheet instead of building them like November.
"""
import datetime
import pathlib

import sheet_edit

book, skip = sheet_edit.Edit("sales-2026.xlsx"), sheet_edit.skipped()
book.add_sheet("Dec", like="Nov")
lines = pathlib.Path("december.csv").read_text(encoding="utf-8").splitlines()[1:]
for row, line in enumerate(lines, 2):
    order, day, region, amount = line.split(";")
    if skip != "amounts-and-dates":
        value = float(amount.rstrip("-").replace(".", "").replace(",", "."))
        amount = -value if amount.endswith("-") else value
        day = (datetime.datetime.strptime(day, "%d.%m.%Y").date() - datetime.date(1899, 12, 30)).days
    for letter, value in zip("ABCD", (int(order), day, region if skip == "stray-spaces" else region.strip(), amount)):
        book.set("Dec", f"{letter}{row}", value, like=f"{letter}2")
if skip != "december-ranges":
    book.rewrite(lambda _, text: text.replace("$25", f"${len(lines) + 1}"), sheets={"Dec"})
if sheet_edit.trapped():
    book.save()
    model = sheet_edit.sheet_model.Model(sheet_edit.sheet_model.Book("sales-2026.xlsx"))
    for row in range(2, 7):
        book.set("Dec", f"G{row}", model.value("Dec", f"G{row}"))
book.set("Year", "A13", "Dec", like="A12")
for letter, row in zip("BCDE", range(2, 6)):
    book.set("Year", f"{letter}13", f"=Dec!G{row}", like=f"{letter}12")
book.set("Year", "F13", "=SUM(B13:E13)", like="F12")
if skip != "year-formulas":
    book.rewrite(lambda _, text: text.replace("12)", "13)").replace("12,", "13,").replace("$12", "$13"), sheets={"Year"})
    book.set("Year", "F12", "=SUM(B12:E12)")
book.save()
sheet_edit.finish("Dec holds the 33 orders as numbers and dates. Orders 5309 and 5317 had a no-break space after the region. "
                  "The December formulas cover row 34, and the Year totals and best month include December.")
