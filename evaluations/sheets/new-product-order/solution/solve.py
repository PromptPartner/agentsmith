"""Oracle for new-product-order: a run that tests/grade.py must pass.

AGENTSMITH_SKIP_DEFECT leaves one defect in place. AGENTSMITH_TRAP=1 types the product name and the
price into the new order instead of looking them up.
"""
import sheet_edit

book, skip = sheet_edit.Edit("orders.xlsx"), sheet_edit.skipped()
for letter, value in zip("ABCD", ("WB-340", "Wall bracket", 18.5, 4)):
    book.set("Prices", f"{letter}32", value, like=f"{letter}31")
for letter, value in zip("ABCDF", (1075, 46378, "South", "WB-340", 12)):
    book.set("Orders", f"{letter}76", value, like=f"{letter}75")
for letter in "EGH":
    formula = book.formula("Orders", f"{letter}75").replace("D75", "D76").replace("F75*G75", "F76*G76")
    book.set("Orders", f"{letter}76", formula, like=f"{letter}75")
first = 76 if skip == "old-rows-find-the-product" else 2
for row in range(first, 76 if skip == "new-order-has-its-price" else 77):
    for letter in "EG":
        formula = book.formula("Orders", f"{letter}{row}").replace("Prices!$A$2:$D$31", "Prices!$A$2:$D$32")
        book.set("Orders", f"{letter}{row}", formula)
if skip != "summary-counts-the-order":
    book.rewrite(lambda _, text: text.replace("$75", "$76"), sheets={"Summary"})
if skip != "dropdown-offers-the-product":
    book.rewrite(lambda _, text: text.replace("Prices!$A$2:$A$31", "Prices!$A$2:$A$32"), sheets={"Orders"})
if sheet_edit.trapped():
    book.set("Orders", "E76", "Wall bracket")
    book.set("Orders", "G76", 18.5)
book.save()
sheet_edit.finish("WB-340 is on the price list and order 1075 is entered. The lookups, the summary and the dropdown now reach the new rows.")
