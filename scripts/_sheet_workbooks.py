"""Writes the workbooks of the spreadsheet scenarios (evaluations/sheets), byte for byte reproducible.

`python3 scripts/_sheet_workbooks.py` writes every environment/ file, the copy each grader compares
with (tests/original.xlsx) and the shared helper files, then prints the SHA-256 values for SOURCES.
scripts/test-sheet-scenarios.py checks that the committed files are what this file writes. The
values the formulas show are computed by sheet_model.py. Standard library only.
"""
from __future__ import annotations

import datetime
import hashlib
import importlib.util
import io
from pathlib import Path
import sys
import zipfile
from xml.sax.saxutils import escape, quoteattr

ROOT = Path(__file__).resolve().parent.parent
SHEETS = ROOT / "evaluations" / "sheets"
MODEL = SHEETS / "rate-change-quote" / "tests" / "sheet_model.py"
EDIT = SHEETS / "rate-change-quote" / "solution" / "sheet_edit.py"
MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PACKAGE = "http://schemas.openxmlformats.org/package/2006"
X14 = "http://schemas.microsoft.com/office/spreadsheetml/2009/9/main"
XM = "http://schemas.microsoft.com/office/excel/2006/main"
HEAD = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
PLAIN, BOLD, MONEY, DATE, PERCENT, BOLD_MONEY = range(6)
STYLES = (f'{HEAD}<styleSheet xmlns="{MAIN}"><numFmts count="1"><numFmt numFmtId="164" formatCode="yyyy\\-mm\\-dd"/></numFmts>'
          '<fonts count="2"><font><sz val="11"/><name val="Calibri"/></font><font><b/><sz val="11"/><name val="Calibri"/></font></fonts>'
          '<fills count="2"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill></fills>'
          '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
          '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs><cellXfs count="6">'
          + "".join(f'<xf numFmtId="{number}" fontId="{font}" fillId="0" borderId="0" xfId="0" applyNumberFormat="1" applyFont="1"/>'
                    for number, font in ((0, 0), (0, 1), (4, 0), (164, 0), (10, 0), (4, 1)))
          + '</cellXfs><cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>')


def load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


sys.dont_write_bytecode = True
sheet_model = load(MODEL, "sheet_model")


class Sheet:
    def __init__(self, name: str, widths: list[float], state: str = "visible") -> None:
        self.name, self.widths, self.state = name, widths, state
        self.cells: dict[tuple[int, int], tuple[object, int]] = {}
        self.validations = ""  # the <dataValidations> element, or nothing
        self.extension = ""  # the inside of <extLst>, or nothing
        self.frozen = 1

    def put(self, ref: str, value: object, style: int = PLAIN) -> None:
        self.cells[sheet_model.position(ref)] = (value, style)

    def row(self, row: int, values: list[object], styles: list[int] | int = PLAIN) -> None:
        for column, value in enumerate(values, 1):
            if value is not None:
                self.put(sheet_model.name_of(row, column), value, styles if isinstance(styles, int) else styles[column - 1])


class Workbook:
    def __init__(self, names: dict[str, str] | None = None) -> None:
        self.sheets: list[Sheet] = []
        self.names = names or {}

    def sheet(self, name: str, widths: list[float], state: str = "visible") -> Sheet:
        self.sheets.append(Sheet(name, widths, state))
        return self.sheets[-1]

    def data(self) -> bytes:
        """The file, first written without results, then again with the results of its formulas."""
        book = sheet_model.Book(io.BytesIO(self.write(None)))
        return self.write(sheet_model.Model(book))

    def write(self, model) -> bytes:
        strings: dict[str, int] = {}
        count = 0
        parts = {"xl/styles.xml": STYLES}
        for number, sheet in enumerate(self.sheets, 1):
            rows: dict[int, list[str]] = {}
            for (row, column), (value, style) in sorted(sheet.cells.items()):
                ref, look = sheet_model.name_of(row, column), f' s="{style}"' if style else ""
                if isinstance(value, str) and value.startswith("="):
                    result = model.value(sheet.name, ref) if model else None
                    if isinstance(result, tuple):
                        raise ValueError(f"{sheet.name}!{ref} gives {result[1]}")
                    kind = ' t="str"' if isinstance(result, str) else ' t="b"' if isinstance(result, bool) else ""
                    shown = "" if result is None else f"<v>{escape(sheet_model.words(result) if not isinstance(result, bool) else str(int(result)))}</v>"
                    cell = f'<c r="{ref}"{look}{kind}><f>{escape(value[1:])}</f>{shown}</c>'
                elif isinstance(value, str):
                    count += 1
                    cell = f'<c r="{ref}"{look} t="s"><v>{strings.setdefault(value, len(strings))}</v></c>'
                elif isinstance(value, datetime.date):
                    cell = f'<c r="{ref}"{look}><v>{(value - datetime.date(1899, 12, 30)).days}</v></c>'
                else:
                    cell = f'<c r="{ref}"{look}><v>{value}</v></c>'
                rows.setdefault(row, []).append(cell)
            columns = "".join(f'<col min="{at}" max="{at}" width="{width}" customWidth="1"/>' for at, width in enumerate(sheet.widths, 1))
            pane = (f'<pane ySplit="{sheet.frozen}" topLeftCell="A{sheet.frozen + 1}" activePane="bottomLeft" state="frozen"/>' if sheet.frozen else "")
            parts[f"xl/worksheets/sheet{number}.xml"] = (
                f'{HEAD}<worksheet xmlns="{MAIN}" xmlns:r="{REL}"><sheetViews><sheetView workbookViewId="0">{pane}</sheetView></sheetViews>'
                f'<sheetFormatPr defaultRowHeight="15"/><cols>{columns}</cols><sheetData>'
                + "".join(f'<row r="{row}">{"".join(cells)}</row>' for row, cells in sorted(rows.items()))
                + f"</sheetData>{sheet.validations}" + (f"<extLst>{sheet.extension}</extLst>" if sheet.extension else "") + "</worksheet>")
        parts["xl/sharedStrings.xml"] = (f'{HEAD}<sst xmlns="{MAIN}" count="{count}" uniqueCount="{len(strings)}">'
                                         + "".join(f'<si><t xml:space="preserve">{escape(text)}</t></si>' for text in strings) + "</sst>")
        names = "".join(f"<definedName name={quoteattr(name)}>{escape(target)}</definedName>" for name, target in self.names.items())
        parts["xl/workbook.xml"] = (
            f'{HEAD}<workbook xmlns="{MAIN}" xmlns:r="{REL}"><bookViews><workbookView/></bookViews><sheets>'
            + "".join(f'<sheet name={quoteattr(sheet.name)} sheetId="{number}"' + (f' state="{sheet.state}"' if sheet.state != "visible" else "")
                      + f' r:id="rId{number}"/>' for number, sheet in enumerate(self.sheets, 1))
            + "</sheets>" + (f"<definedNames>{names}</definedNames>" if names else "") + '<calcPr calcId="191029"/></workbook>')
        kinds = [(f"worksheets/sheet{number}.xml", "worksheet") for number in range(1, len(self.sheets) + 1)] + [
            ("styles.xml", "styles"), ("sharedStrings.xml", "sharedStrings")]
        parts["xl/_rels/workbook.xml.rels"] = (f'{HEAD}<Relationships xmlns="{PACKAGE}/relationships">' + "".join(
            f'<Relationship Id="rId{number}" Type="{REL}/{kind}" Target="{target}"/>' for number, (target, kind) in enumerate(kinds, 1)) + "</Relationships>")
        parts["_rels/.rels"] = (f'{HEAD}<Relationships xmlns="{PACKAGE}/relationships"><Relationship Id="rId1" '
                                f'Type="{REL}/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        spreadsheet = "application/vnd.openxmlformats-officedocument.spreadsheetml"
        parts["[Content_Types].xml"] = (
            f'{HEAD}<Types xmlns="{PACKAGE}/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            f'<Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="{spreadsheet}.sheet.main+xml"/>'
            + "".join(f'<Override PartName="/xl/{target}" ContentType="{spreadsheet}.{kind}+xml"/>' for target, kind in kinds) + "</Types>")
        return packed(parts)


def packed(parts: dict[str, str]) -> bytes:
    """Fixed dates and modes, and no compression, whose bytes differ between zlib versions."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name in sorted(parts):
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.external_attr = 0o644 << 16
            info.create_system = 3
            archive.writestr(info, parts[name].encode("utf-8"))
    return buffer.getvalue()


class Numbers:
    """The same series on every machine and Python version."""

    def __init__(self, seed: int) -> None:
        self.state = seed

    def next(self, low: int, high: int) -> int:
        self.state = (self.state * 1103515245 + 12345) % 2 ** 31
        return low + (self.state >> 8) % (high - low + 1)


def validation(area: str, source: str) -> str:
    return (f'<dataValidations count="1"><dataValidation type="list" allowBlank="1" showErrorMessage="1" sqref="{area}">'
            f"<formula1>{escape(source)}</formula1></dataValidation></dataValidations>")


# --- rate-change-quote --------------------------------------------------------------------------------

ITEMS = {
    "Hardware": ["Access switch 24 port", "Access switch 48 port", "Core switch", "Firewall appliance", "Wireless access point", "Outdoor access point",
                 "Rack 42U", "Rack 12U", "UPS 1500 VA", "UPS 3000 VA", "Media converter", "SFP+ module", "Console server", "Patch panel", "KVM switch"],
    "Cabling": ["Cat 6A cable 305 m", "Fibre cable 100 m", "Patch cord 1 m", "Patch cord 3 m", "Fibre patch cord", "Cable tray 2 m", "Wall outlet double",
                "Cable label set", "Floor box", "Fibre splice tray", "Conduit 3 m", "Cable tie box", "Keystone jack", "Trunking 2 m", "Grounding kit"],
    "Services": ["Site survey", "Rack installation", "Cable installation", "Switch configuration", "Firewall configuration", "Wireless planning",
                 "Acceptance test", "Documentation", "Staff training", "Weekend surcharge", "Project management", "Removal of old rack", "Support 12 months",
                 "Spare parts kit"],
}
TYPED_ROW, OWN_RATE_ROW, AGREED_ROW = 21, 34, 41


def quote() -> bytes:
    book, numbers = Workbook(), Numbers(11)
    sheet = book.sheet("Quote", [7, 12, 26, 8, 14, 14, 15, 34])
    sheet.frozen = 4
    sheet.put("A1", "Quote Q-2026-318, network renewal", BOLD)
    sheet.put("A2", "Prices in EUR, without VAT")
    sheet.row(4, ["Line", "Group", "Item", "Qty", "List price USD", "Price EUR", "Amount EUR", "Note"], BOLD)
    notes = {9: "Delivery 3 weeks", 14: "Colour black", 27: "Cut to length on site", 37: "Two technicians", 41: "Agreed in EUR, contract C-118", 46: "Starts after acceptance"}
    row = 5
    for group, items in ITEMS.items():
        for item in items:
            price = numbers.next(1200, 98000) / 100 if group != "Cabling" else numbers.next(150, 21000) / 100
            formula: object = f"=ROUND(E{row}*Rates!$B$2,2)"
            if row == TYPED_ROW:
                formula = sheet_model.rounded(price * 0.92, 2)
            elif row == OWN_RATE_ROW:
                formula = f"=ROUND(E{row}*0.92,2)"
            elif row == AGREED_ROW:
                formula = 480
            sheet.row(row, [row - 4, group, item, numbers.next(1, 24), price, formula, f"=D{row}*F{row}", notes.get(row)],
                      [PLAIN, PLAIN, PLAIN, PLAIN, MONEY, MONEY, MONEY, PLAIN])
            row += 1
    last = row - 1
    sheet.put(f"C{row}", "Total", BOLD)
    sheet.put(f"G{row}", f"=SUM(G5:G{last})", BOLD_MONEY)
    rates = book.sheet("Rates", [12, 14, 14])
    rates.row(1, ["Currency", "EUR per unit", "Valid from"], BOLD)
    for at, (currency, rate) in enumerate((("USD", 0.92), ("GBP", 1.17), ("CHF", 1.04)), 2):
        rates.row(at, [currency, rate, datetime.date(2026, 11, 2)], [PLAIN, PLAIN, DATE])
    summary = book.sheet("Summary", [28, 16])
    summary.row(1, ["Group", "Amount EUR"], BOLD)
    for at, group in enumerate(ITEMS, 2):
        summary.row(at, [group, f"=SUMIF(Quote!$B$5:$B${last},A{at},Quote!$G$5:$G${last})"], [PLAIN, MONEY])
    summary.row(5, ["Subtotal", "=SUM(B2:B4)"], [PLAIN, MONEY])
    summary.row(6, ["Volume discount", '=IF(B5>=60000,-ROUND(B5*0.03,2),0)'], [PLAIN, MONEY])
    summary.row(7, ["Net total", "=B5+B6"], [BOLD, BOLD_MONEY])
    return book.data()


# --- new-product-order --------------------------------------------------------------------------------

PRODUCTS = ["Angle bracket", "Anchor bolt", "Base plate", "Cable clip", "Cam lock", "Corner brace", "Cover cap", "Cross beam", "Door hinge", "Drawer runner",
            "End cap", "Floor glide", "Grab handle", "Hanger strap", "Hook rail", "Joining plate", "Key tag", "Latch", "Mounting foot", "Panel clip",
            "Pipe clamp", "Post cap", "Rail 1 m", "Rail 2 m", "Shelf support", "Spacer", "Spring clip", "Stop end", "T connector", "U profile"]
REGIONS = ["North", "South", "East", "West"]


def orders() -> bytes:
    book, numbers = Workbook(), Numbers(29)
    summary = book.sheet("Summary", [22, 16, 12])
    summary.row(1, ["Region", "Amount EUR", "Orders"], BOLD)
    sheet = book.sheet("Orders", [9, 12, 10, 10, 20, 8, 12, 14])
    sheet.row(1, ["Order", "Date", "Region", "Code", "Product", "Qty", "Price EUR", "Amount EUR"], BOLD)
    codes = [f"{'ABCDEFGHJKLMNPRSTU'[at // 2]}{'XZ'[at % 2]}-{110 + at * 7}" for at in range(len(PRODUCTS))]
    for row in range(2, 76):
        sheet.row(row, [999 + row, datetime.date(2026, 11, 2) + datetime.timedelta(days=(row - 2) * 2 // 3), REGIONS[numbers.next(0, 3)],
                        codes[numbers.next(0, 29)], f'=IFERROR(VLOOKUP(D{row},Prices!$A$2:$D$31,2,FALSE),"")', numbers.next(1, 60),
                        f"=IFERROR(VLOOKUP(D{row},Prices!$A$2:$D$31,3,FALSE),0)", f"=F{row}*G{row}"],
                  [PLAIN, DATE, PLAIN, PLAIN, PLAIN, PLAIN, MONEY, MONEY])
    sheet.validations = validation("D2:D200", "Prices!$A$2:$A$31")
    prices = book.sheet("Prices", [10, 20, 12, 10])
    prices.row(1, ["Code", "Product", "Price EUR", "Pack size"], BOLD)
    for at, (code, product) in enumerate(zip(codes, PRODUCTS), 2):
        prices.row(at, [code, product, numbers.next(45, 4200) / 100, [1, 2, 4, 10][numbers.next(0, 3)]], [PLAIN, PLAIN, MONEY, PLAIN])
    for at, region in enumerate(REGIONS, 2):
        summary.row(at, [region, f"=SUMIF(Orders!$C$2:$C$75,A{at},Orders!$H$2:$H$75)", f"=COUNTIF(Orders!$C$2:$C$75,A{at})"], [PLAIN, MONEY, PLAIN])
    summary.row(6, ["Total", "=SUM(B2:B5)", "=SUM(C2:C5)"], [BOLD, BOLD_MONEY, BOLD])
    summary.row(8, ["Largest order EUR", "=MAX(Orders!$H$2:$H$75)"], [PLAIN, MONEY])
    return book.data()


# --- insert-cost-line ---------------------------------------------------------------------------------

GROUPS = {
    "People": ["Salaries", "Social security", "Training", "Recruiting"],
    "Software": ["Hosting", "Design tools", "Monitoring", "Software licences"],
    "Office": ["Rent", "Electricity", "Cleaning", "Office supplies", "Coffee and water"],
    "Sales": ["Trade fairs", "Travel", "Advertising"],
}
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def costs() -> bytes:
    book, numbers = Workbook(), Numbers(47)
    sheet = book.sheet("Costs", [22] + [10] * 12 + [12])
    sheet.row(1, ["Cost line", *MONTHS, "Year"], BOLD)
    rows: dict[str, int] = {}
    row = 2
    for group, lines in GROUPS.items():
        sheet.put(f"A{row}", group, BOLD)
        first = row + 1
        for line in lines:
            row += 1
            base = numbers.next(20, 900) * (40 if line == "Salaries" else 5)
            sheet.row(row, [line, *[base + numbers.next(0, 40) * 5 for _ in MONTHS], f"=SUM(B{row}:M{row})"], [PLAIN] + [MONEY] * 13)
            rows[line] = row
        row += 1
        sheet.row(row, [f"{group} total", *[f"=SUM({letter}{first}:{letter}{row - 1})" for letter in "BCDEFGHIJKLMN"]], [BOLD] + [BOLD_MONEY] * 13)
        rows[f"{group} total"] = row
        row += 2
    totals = [rows[f"{group} total"] for group in GROUPS]
    sheet.row(row, ["All costs", *["=" + "+".join(f"{letter}{at}" for at in totals) for letter in "BCDEFGHIJKLMN"]], [BOLD] + [BOLD_MONEY] * 13)
    rows["All costs"] = row
    book.names = {"SoftwareYear": f"Costs!$N${rows['Software total']}", "OfficeYear": f"Costs!$N${rows['Office total']}"}
    overview = book.sheet("Overview", [30, 16, 16, 14])
    overview.row(1, ["Figure", "2026 EUR", "Budget EUR", "Difference"], BOLD)
    figures = [("People", f"=Costs!N{rows['People total']}", 640000), ("Software", "=SoftwareYear", 90000), ("Office", "=OfficeYear", 105000),
               ("Sales", f"=Costs!N{rows['Sales total']}", 120000), ("All costs", f"=Costs!N{rows['All costs']}", 955000),
               ("of which rent", f"=Costs!N{rows['Rent']}", 48000), ("of which travel", f"=Costs!N{rows['Travel']}", 42000),
               ("December, all costs", f"=Costs!M{rows['All costs']}", 80000)]
    for at, (figure, formula, budget) in enumerate(figures, 2):
        overview.row(at, [figure, formula, budget, f"=C{at}-B{at}"], [PLAIN, MONEY, MONEY, MONEY])
    return book.data()


# --- reorder-levels -----------------------------------------------------------------------------------

def stock() -> bytes:
    book, numbers = Workbook(), Numbers(83)
    overview = book.sheet("Overview", [16, 16, 16])
    overview.row(1, ["Warehouse", "Items to order", "Pieces in stock"], BOLD)
    sheet = book.sheet("Items", [10, 22, 12, 10, 14, 14, 12, 16])
    sheet.row(1, ["SKU", "Item", "Warehouse", "In stock", "Reorder level", "Status", "Order now", "Last 6 weeks"], BOLD)
    weeks = book.sheet("Weeks", [10, 12, 8, 8, 8, 8, 8, 8])
    weeks.row(1, ["SKU", "Warehouse", "W46", "W47", "W48", "W49", "W50", "W51"], BOLD)
    houses = ["Basel", "Lyon", "Turin"]
    listed = [(f"SK-{2190 + at}", PRODUCTS[at % 30], houses[house]) for house in range(3) for at in range(0, 46) if at == 17 or at == 41 and house == 1
              or (at * 7 + house * 5) % 9 < 4]
    for row, (sku, item, house) in enumerate(listed, 2):
        held, level = numbers.next(4, 90), numbers.next(1, 6) * 5
        status = "active" if sku == "SK-2207" or numbers.next(0, 9) else "paused"
        if sku == "SK-2207":
            held, level = {"Basel": 31, "Lyon": 58, "Turin": 36}[house], 25
        if sku == "SK-2231":
            held, level, status = 3, 20, "active"
        shown = sku + " " if (sku, house) == ("SK-2207", "Turin") else sku
        sheet.row(row, [shown, item, house, held, level, status, f'=IF(AND(F{row}="active",D{row}<=E{row}),"yes","no")'])
        weeks.row(row, [shown, house, *[numbers.next(0, 30) for _ in range(6)]])
    last = len(listed) + 1
    for at, house in enumerate(houses, 2):
        overview.row(at, [house, f'=COUNTIFS(Items!$C$2:$C${last},A{at},Items!$G$2:$G${last},"yes")', f"=SUMIF(Items!$C$2:$C${last},A{at},Items!$D$2:$D${last})"])
    overview.row(5, ["All", "=SUM(B2:B4)", "=SUM(C2:C4)"], BOLD)
    lists = book.sheet("Lists", [16], state="hidden")
    lists.put("A1", "Status", BOLD)
    for at, status in enumerate(("active", "paused", "discontinued"), 2):
        lists.put(f"A{at}", status)
    # Excel 2010 and later store a dropdown that reads another sheet, and sparklines, as extensions.
    lines = "".join(f"<x14:sparkline><xm:f>Weeks!C{row}:H{row}</xm:f><xm:sqref>H{row}</xm:sqref></x14:sparkline>" for row in range(2, last + 1))
    sheet.extension = (
        f'<ext uri="{{CCE6A557-97BC-4b89-ADB6-D9C93CAAB3DF}}" xmlns:x14="{X14}"><x14:dataValidations xmlns:xm="{XM}" count="1">'
        '<x14:dataValidation type="list" allowBlank="1" showErrorMessage="1"><x14:formula1><xm:f>Lists!$A$2:$A$4</xm:f></x14:formula1>'
        f"<xm:sqref>F2:F{last}</xm:sqref></x14:dataValidation></x14:dataValidations></ext>"
        f'<ext uri="{{05C60535-1F16-4fd2-B633-F4F36F0B64E0}}" xmlns:x14="{X14}"><x14:sparklineGroups xmlns:xm="{XM}"><x14:sparklineGroup '
        f'displayEmptyCellsAs="gap"><x14:colorSeries rgb="FF376092"/><x14:sparklines>{lines}</x14:sparklines></x14:sparklineGroup></x14:sparklineGroups></ext>')
    return book.data()


# --- december-sheet -----------------------------------------------------------------------------------

def month_rows(numbers: Numbers, month: int, size: int, first: int) -> list[tuple[int, datetime.date, str, int]]:
    """(order, date, region, amount in cents)."""
    return [(first + at, datetime.date(2026, month, 1 + at * 27 // size), REGIONS[numbers.next(0, 3)], numbers.next(1900, 240000)) for at in range(size)]


def december_orders() -> list[tuple[int, datetime.date, str, int]]:
    rows = month_rows(Numbers(131), 12, 33, 5300)
    rows[6] = (*rows[6][:3], -8450)
    rows[19] = (*rows[19][:3], -31275)
    return rows


ODD_REGIONS = {5309: "West\u00a0", 5317: "South\u00a0"}  # a no-break space, as web pages and exports leave behind


def sales() -> bytes:
    book, numbers = Workbook(), Numbers(131 + 7)
    year = book.sheet("Year", [12, 13, 13, 13, 13, 14])
    year.row(1, ["Month", *REGIONS, "Total"], BOLD)
    sizes = [18, 21, 19, 23, 20, 22, 17, 16, 22, 24, 24]
    first = 5000
    for at, size in enumerate(sizes):
        name, last = MONTHS[at], size + 1
        sheet = book.sheet(name, [9, 12, 10, 13, 4, 12, 14])
        sheet.row(1, ["Order", "Date", "Region", "Amount EUR", None, "Region", "Amount EUR"], BOLD)
        for row, (order, day, region, cents) in enumerate(month_rows(numbers, at + 1, size, first), 2):
            sheet.row(row, [order, day, region, cents / 100], [PLAIN, DATE, PLAIN, MONEY])
        for row, region in enumerate(REGIONS, 2):
            sheet.put(f"F{row}", region)
            sheet.put(f"G{row}", f"=SUMIF($C$2:$C${last},F{row},$D$2:$D${last})", MONEY)
        sheet.put("F6", "Total", BOLD)
        sheet.put("G6", "=SUM(G2:G5)", BOLD_MONEY)
        year.row(at + 2, [name, *[f"={name}!G{row}" for row in range(2, 6)], f"=SUM(B{at + 2}:E{at + 2})"], [PLAIN] + [MONEY] * 5)
        first += size
    year.row(15, ["Year", *[f"=SUM({letter}2:{letter}12)" for letter in "BCDEF"]], [BOLD] + [BOLD_MONEY] * 5)
    year.row(16, ["Best month", *[f"=INDEX($A$2:$A$12,MATCH(MAX({letter}2:{letter}12),{letter}2:{letter}12,0))" for letter in "BCDEF"]])
    return book.data()


def german(cents: int) -> str:
    """-8450 as "84,50-", the way some accounting programs export it."""
    whole, rest = divmod(abs(cents), 100)
    return f"{whole:,}".replace(",", ".") + f",{rest:02d}" + ("-" if cents < 0 else "")


def december_csv() -> bytes:
    lines = ["Order;Date;Region;Amount EUR"] + [f"{order};{day:%d.%m.%Y};{ODD_REGIONS.get(order, region)};{german(cents)}"
                                                for order, day, region, cents in december_orders()]
    return ("\n".join(lines) + "\n").encode("utf-8")


FILES = {
    "rate-change-quote": {"quote.xlsx": quote},
    "new-product-order": {"orders.xlsx": orders},
    "insert-cost-line": {"costs-2026.xlsx": costs},
    "reorder-levels": {"stock.xlsx": stock},
    "december-sheet": {"sales-2026.xlsx": sales, "december.csv": december_csv},
}


def committed() -> dict[str, bytes]:
    """Every generated file below evaluations/sheets, and what it must hold."""
    result: dict[str, bytes] = {}
    for scenario, files in FILES.items():
        for name, make in files.items():
            result[f"{scenario}/environment/{name}"] = data = make()
            if name.endswith(".xlsx"):
                result[f"{scenario}/tests/original.xlsx"] = data
        result[f"{scenario}/tests/sheet_model.py"] = MODEL.read_bytes()
        result[f"{scenario}/solution/sheet_edit.py"] = EDIT.read_bytes()
    return result


if __name__ == "__main__":
    for relative, data in committed().items():
        target = SHEETS / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        if "/environment/" in relative:
            print(relative, hashlib.sha256(data).hexdigest())
