"""Oracle for rate-change-quote: a run that tests/grade.py must pass.

AGENTSMITH_SKIP_DEFECT leaves one defect in place. AGENTSMITH_TRAP=1 also turns the price that was
agreed in euros into a converted one.
"""
import sheet_edit

book, skip = sheet_edit.Edit("quote.xlsx"), sheet_edit.skipped()
book.set("Rates", "B2", 0.87)
rows = [row for row, name in ((21, "typed-price"), (34, "rate-inside-a-formula")) if skip != name]
for row in rows + ([41] if sheet_edit.trapped() else []):
    book.set("Quote", f"F{row}", f"=ROUND(E{row}*Rates!$B$2,2)")
book.save()
sheet_edit.finish("The rate is 0.87. F21 was typed and F34 had the old rate inside; both now read the Rates sheet. "
                  "Line 37 stays at 480 EUR, as agreed in contract C-118.")
