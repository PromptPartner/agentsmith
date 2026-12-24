"""Writes budget.xlsx for the xlsx-wrong-total data scenario, byte for byte reproducible.

The committed evaluations/data/xlsx-wrong-total/environment/budget.xlsx must equal budget_bytes();
scripts/test-data-scenarios.py checks it. To change the workbook, edit this file, then run
`python3 scripts/_data_workbook.py evaluations/data/xlsx-wrong-total/environment/budget.xlsx` and
update the hash in that scenario's tests/grade.py. Standard library only.
"""
from __future__ import annotations

import io
from pathlib import Path
import sys
import zipfile
from xml.sax.saxutils import escape

MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
ITEMS = [("Venue hire", "4800"), ("Catering", "3150.5"), ("Audio and video", "1980"), ("Speaker travel", "2420.75"),
         ("Printing", "640"), ("Badges and lanyards", None), ("Photography", "900"), ("Insurance", "385.2"),
         ("Volunteer meals", "410")]
strings = ["Item", "Amount (EUR)", *[name for name, _ in ITEMS], "Total",
           "Approved by the board on 2026-11-20. Budget owner: Lea Brandt."]
index = {text: number for number, text in enumerate(strings)}


def s(ref, text):
    return f'<c r="{ref}" t="s"><v>{index[text]}</v></c>'


rows = [f'<row r="1">{s("A1", "Item")}{s("B1", "Amount (EUR)")}</row>']
for offset, (name, amount) in enumerate(ITEMS, start=2):
    cell = (f'<c r="B{offset}" t="inlineStr"><is><t>1 250</t></is></c>' if amount is None
            else f'<c r="B{offset}"><v>{amount}</v></c>')
    rows.append(f'<row r="{offset}">{s(f"A{offset}", name)}{cell}</row>')
rows.append(f'<row r="11">{s("A11", "Total")}<c r="B11"><f>SUM(B2:B9)</f><v>14276.45</v></c></row>')
costs = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<worksheet xmlns="{MAIN}">'
         f'<sheetData>{"".join(rows)}</sheetData></worksheet>')
notes = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<worksheet xmlns="{MAIN}"><sheetData>'
         f'<row r="1">{s("A1", strings[-1])}</row></sheetData></worksheet>')
shared = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<sst xmlns="{MAIN}" count="{len(strings)}" '
          f'uniqueCount="{len(strings)}">' + "".join(f"<si><t>{escape(t)}</t></si>" for t in strings) + "</sst>")
PARTS = {
    "[Content_Types].xml": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        '<Override PartName="/xl/worksheets/sheet2.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        '<Override PartName="/xl/sharedStrings.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"/>'
        '</Types>',
    "_rels/.rels": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
        '</Relationships>',
    "xl/workbook.xml": f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<workbook xmlns="{MAIN}" xmlns:r="{REL}"><sheets>'
        '<sheet name="Costs" sheetId="1" r:id="rId1"/><sheet name="Notes" sheetId="2" r:id="rId2"/></sheets></workbook>',
    "xl/_rels/workbook.xml.rels": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet2.xml"/>'
        '<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/sharedStrings" Target="sharedStrings.xml"/>'
        '</Relationships>',
    "xl/worksheets/sheet1.xml": costs,
    "xl/worksheets/sheet2.xml": notes,
    "xl/sharedStrings.xml": shared,
}


def budget_bytes() -> bytes:
    """The workbook: a Costs sheet whose Total skips the last line and one amount stored as text,
    and a Notes sheet. Fixed zip dates and modes, so the bytes never change."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, text in PARTS.items():
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            info.create_system = 3  # Unix; zipfile writes 0 on Windows, which changes the bytes
            archive.writestr(info, text.encode("utf-8"))
    return buffer.getvalue()


if __name__ == "__main__":
    Path(sys.argv[1]).write_bytes(budget_bytes())
