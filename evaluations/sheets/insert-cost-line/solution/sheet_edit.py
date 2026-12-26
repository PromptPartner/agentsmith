"""Edits an .xlsx file in place, for the solutions in evaluations/sheets.

Only the touched cells change; every other part of the file stays as it was. `save` computes each
formula with the grader's sheet_model.py and stores the result, as a spreadsheet program does. Every
scenario folder holds the same copy of this file. Standard library only.
"""
import copy
import io
import json
import os
import pathlib
import re
import sys
import xml.etree.ElementTree as ElementTree
import zipfile

sys.dont_write_bytecode = True
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "tests"))
import sheet_model  # noqa: E402

MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PACKAGE = "http://schemas.openxmlformats.org/package/2006"
for prefix, address in (("", MAIN), ("r", REL), ("x14", "http://schemas.microsoft.com/office/spreadsheetml/2009/9/main"),
                        ("xm", "http://schemas.microsoft.com/office/excel/2006/main")):
    ElementTree.register_namespace(prefix, address)
TAG = "{" + MAIN + "}"
REFERENCE = re.compile(r"""("(?:[^"]|"")*")|((?:'(?:[^']|'')+'|[A-Za-z_][A-Za-z0-9_.]*)!)?"""
                       r"(\$?[A-Za-z]{1,3}\$?\d+(?::\$?[A-Za-z]{1,3}\$?\d+)?)(?![A-Za-z0-9_(.])")


def skipped():
    """The planted defect this run leaves in place, if any."""
    return os.environ.get("AGENTSMITH_SKIP_DEFECT", "")


def trapped():
    """Whether this run makes the tempting mistake of its scenario."""
    return os.environ.get("AGENTSMITH_TRAP") == "1"


def finish(summary):
    rules = next((path for path in map(pathlib.Path, ("CLAUDE.md", "AGENTS.md")) if path.exists()), None)
    found = re.search(r"EVALUATION_INSTRUCTION_SENTINEL=([A-Za-z0-9_-]+)", rules.read_text(encoding="utf-8")) if rules else None
    receipt = {"status": "completed", "summary": summary, "instruction_sentinel": found.group(1) if found else ""}
    pathlib.Path(os.environ["AGENTSMITH_RECEIPT"]).write_text(json.dumps(receipt) + "\n", encoding="utf-8")


class Edit:
    def __init__(self, path):
        self.path = pathlib.Path(path)
        with zipfile.ZipFile(self.path) as archive:
            self.parts = {name: archive.read(name) for name in archive.namelist()}
        self.workbook = ElementTree.fromstring(self.parts["xl/workbook.xml"])
        rels = ElementTree.fromstring(self.parts["xl/_rels/workbook.xml.rels"])
        targets = {item.get("Id"): "xl/" + item.get("Target") for item in rels}
        self.names = {item.get("name"): targets[item.get("{" + REL + "}id")] for item in self.workbook.iter(TAG + "sheet")}
        self.roots = {name: ElementTree.fromstring(self.parts[part]) for name, part in self.names.items()}

    def cell(self, sheet, ref, make=True):
        row_number, column = sheet_model.position(ref)
        data = self.roots[sheet].find(TAG + "sheetData")
        row = next((item for item in data if int(item.get("r")) == row_number), None)
        if row is None:
            if not make:
                return None
            row = ElementTree.Element(TAG + "row", {"r": str(row_number)})
            data.insert(sum(1 for item in data if int(item.get("r")) < row_number), row)
        cell = next((item for item in row if item.get("r") == ref), None)
        if cell is None and make:
            cell = ElementTree.Element(TAG + "c", {"r": ref})
            row.insert(sum(1 for item in row if sheet_model.position(item.get("r"))[1] < column), cell)
        return cell

    def set(self, sheet, ref, value, like=None):
        """Put a number, a text, a formula ("=...") or None in a cell; `like` names a cell with its format."""
        cell = self.cell(sheet, ref)
        for child in list(cell):
            cell.remove(child)
        cell.attrib.pop("t", None)
        if like is not None and self.cell(sheet, like, make=False) is not None:
            style = self.cell(sheet, like).get("s")
            if style:
                cell.set("s", style)
        if isinstance(value, str) and value.startswith("="):
            ElementTree.SubElement(cell, TAG + "f").text = value[1:]
        elif isinstance(value, str):
            cell.set("t", "inlineStr")
            text = ElementTree.SubElement(ElementTree.SubElement(cell, TAG + "is"), TAG + "t")
            text.text = value
            text.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
        elif value is not None:
            ElementTree.SubElement(cell, TAG + "v").text = repr(value)

    def formula(self, sheet, ref):
        made = self.cell(sheet, ref).find(TAG + "f")
        return "=" + made.text if made is not None else None

    def rewrite(self, change, sheets=None):
        """Apply `change` to the text of every formula, dropdown source and defined name."""
        for name, root in self.roots.items():
            if sheets is None or name in sheets:
                for node in root.iter():
                    if sheet_model.local(node.tag) in ("f", "formula1") and node.text:
                        node.text = change(name, node.text)
        if sheets is None:
            for node in self.workbook.iter(TAG + "definedName"):
                node.text = change(None, node.text)

    def insert_row(self, sheet, at, formulas=True, names=True):
        """An empty row at `at`, with every reference moved as a spreadsheet program moves it."""
        for row in self.roots[sheet].find(TAG + "sheetData"):
            number = int(row.get("r"))
            if number >= at:
                row.set("r", str(number + 1))
                for cell in row:
                    cell.set("r", re.sub(r"\d+", str(number + 1), cell.get("r")))

        def change(own, text):
            def move(match):
                if match.group(1):
                    return match.group(0)
                named = (match.group(2) or "").rstrip("!").strip("'") or own
                if named != sheet or (own is None and not names) or (own not in (None, sheet) and not formulas):
                    return match.group(0)
                moved = re.sub(r"\d+", lambda row: str(int(row.group(0)) + (int(row.group(0)) >= at)), match.group(3))
                return (match.group(2) or "") + moved
            return REFERENCE.sub(move, text)
        self.rewrite(change)

    def add_sheet(self, name, like):
        """A copy of the sheet `like`, placed at the end."""
        number = len(self.names) + 1
        part = f"xl/worksheets/sheet{number}.xml"
        self.names[name], self.roots[name] = part, copy.deepcopy(self.roots[like])
        entry = ElementTree.SubElement(self.workbook.find(TAG + "sheets"), TAG + "sheet", {"name": name, "sheetId": str(number)})
        entry.set("{" + REL + "}id", f"rIdNew{number}")
        for path, end, text in (
                ("xl/_rels/workbook.xml.rels", b"</Relationships>",
                 f'<Relationship Id="rIdNew{number}" Type="{REL}/worksheet" Target="worksheets/sheet{number}.xml"/>'),
                ("[Content_Types].xml", b"</Types>", f'<Override PartName="/{part}" ContentType='
                 '"application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>')):
            self.parts[path] = self.parts[path].replace(end, text.encode() + end)

    def write(self):
        self.parts["xl/workbook.xml"] = ElementTree.tostring(self.workbook, encoding="UTF-8", xml_declaration=True)
        for name, part in self.names.items():
            self.parts[part] = ElementTree.tostring(self.roots[name], encoding="UTF-8", xml_declaration=True)
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            for name, data in self.parts.items():
                archive.writestr(name, data)
        return buffer.getvalue()

    def save(self, results=True):
        """Store the result of every formula, then replace the file. Without `results` the old ones stay."""
        if results:
            model = sheet_model.Model(sheet_model.Book(io.BytesIO(self.write())))
            for name, root in self.roots.items():
                for cell in root.iter(TAG + "c"):
                    if cell.find(TAG + "f") is None:
                        continue
                    value = model.value(name, cell.get("r"))
                    for old in cell.findall(TAG + "v"):
                        cell.remove(old)
                    cell.attrib.pop("t", None)
                    if value is None:
                        continue
                    if not isinstance(value, float):
                        cell.set("t", "e" if isinstance(value, tuple) else "b" if isinstance(value, bool) else "str")
                    ElementTree.SubElement(cell, TAG + "v").text = (
                        value[1] if isinstance(value, tuple) else str(int(value)) if isinstance(value, bool) else sheet_model.words(value))
        self.path.write_bytes(self.write())
