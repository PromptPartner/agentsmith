"""Checks for a finished workbook (standard library only).

`xlsx` reads an .xlsx package with zipfile and ElementTree. Gating findings fail the check; advisory
findings are printed and do not. Formula results are trusted only after LibreOffice has recalculated
a copy, so a workbook with formulas is "incomplete", never a pass, when LibreOffice is missing.
LibreOffice never opens the original file. It is not cut off from the network, so a workbook that
would read from outside (links to other workbooks, data connections, WEBSERVICE, RTD, DDE) is not
recalculated.

Exit codes: 0 pass, 1 fail, 2 error (unreadable or refused input), 3 incomplete.
"""
from __future__ import annotations

import argparse
import bisect
import io
import itertools
import json
import math
import os
from pathlib import Path
import posixpath
import re
import shutil
import signal
import subprocess
import sys
import tempfile
from typing import Any, Callable
import xml.etree.ElementTree as ET
import zipfile

SCHEMA_VERSION = 1
RESULT_EXIT = {"pass": 0, "fail": 1, "error": 2, "incomplete": 3}
RESULT_RANK = ("pass", "incomplete", "fail", "error")  # several files: the worst wins

# Limits for hostile input. The ratio follows Apache POI's default (100 to 1), after a grace size.
MAX_FILE_BYTES = 100 * 1024 * 1024
MAX_ENTRIES = 10_000
MAX_TOTAL_BYTES = 256 * 1024 * 1024
MAX_PART_BYTES = 64 * 1024 * 1024
MAX_RATIO = 100
RATIO_GRACE_BYTES = 1024 * 1024
MAX_LISTED = 50  # findings listed per code; the rest are counted
MAX_SHOWN_CHARS = 120
DEFAULT_TIMEOUT = 180
CFB_MAGIC = bytes.fromhex("d0cf11e0a1b11ae1")  # password-protected .xlsx and legacy .xls

ERROR_VALUES = frozenset({"#REF!", "#DIV/0!", "#VALUE!", "#NAME?", "#N/A", "#NUM!", "#NULL!", "#SPILL!", "#CALC!"})
ARTICLE = {"xlsx": "an", "docx": "a", "pptx": "a"}
GATING = "gating"
ADVISORY = "advisory"
INSTALL_HINT = ("Install LibreOffice (https://www.libreoffice.org/download/) so that `soffice` is on PATH, "
                "or pass --soffice PATH.")

STRING_LITERAL = re.compile(r'"(?:[^"]|"")*"')
QUOTED_SHEET = re.compile(r"'((?:[^']|'')+)'!")
UNQUOTED_SHEET = re.compile(r"(?<![\w.#'\]!$])(\[[^\[\]]+\])?([^\W\d][\w.]*(?::[^\W\d][\w.]*)?)?!")
PLAIN_SHEET_NAME = re.compile(r"[^\W\d][\w.]*")
VOLATILE = re.compile(r"(?<![\w.])(?:_xlfn\.)?(NOW|TODAY|RAND|RANDBETWEEN|OFFSET|INDIRECT)\s*\(", re.IGNORECASE)
OUTSIDE = re.compile(r"(?<![\w.])(?:_xlfn\.)?(WEBSERVICE|RTD|DDE)\s*\(", re.IGNORECASE)
CELL_REF = re.compile(r"\$?([A-Za-z]{1,3})\$?(\d+)")

# LibreOffice settings for the throwaway profile (names from LibreOffice's registry schema, main.xcd).
PROFILE_SETTINGS = (
    ("/org.openoffice.Office.Calc/Formula/Load", "OOXMLRecalcMode", "0"),  # 0: always recalculate on load
    ("/org.openoffice.Office.Calc/Content/Update", "Link", "1"),  # 1: never update links
    ("/org.openoffice.Office.Common/Security/Scripting", "DisableMacrosExecution", "true"),
    ("/org.openoffice.Office.Common/Security/Scripting", "MacroSecurityLevel", "3"),
)

DESCRIPTION = (
    "Check a spreadsheet (.xlsx) for error values, formulas with no stored result, references to sheets "
    "that do not exist, broken defined names and links to other workbooks. Hidden sheets and volatile "
    "functions are reported as advice. When the workbook has formulas, LibreOffice recalculates a copy "
    "(never the original); without LibreOffice the result is incomplete. Exit codes: 0 pass, 1 fail, "
    "2 error, 3 incomplete."
)


class WorkbookError(Exception):
    """The file (a workbook, document or presentation) cannot be checked: unreadable, damaged, or refused as hostile."""


class _DoctypeRefused(Exception):
    pass


def shown(text: str, limit: int = MAX_SHOWN_CHARS) -> str:
    """Text from the file, safe to print: control and format characters escaped, then shortened."""
    out = []
    for char in text:
        if char.isprintable():
            out.append(char)
        elif ord(char) < 0x100:
            out.append(f"\\x{ord(char):02x}")
        elif ord(char) < 0x10000:
            out.append(f"\\u{ord(char):04x}")
        else:
            out.append(f"\\U{ord(char):08x}")
    escaped = "".join(out)
    return escaped if len(escaped) <= limit else escaped[:limit - 3] + "..."


def local(tag: str) -> str:
    return tag.rpartition("}")[2]


def _attribute(attrib: dict[str, str], name: str) -> str | None:
    """A namespaced attribute such as r:id, in either the transitional or the strict namespace."""
    for key, value in attrib.items():
        if key.startswith("{") and local(key) == name:
            return value
    return None


# --- Package reading ------------------------------------------------------------------------------

class _TreeTarget(ET.TreeBuilder):
    def doctype(self, name: str, pubid: str, system: str) -> None:
        raise _DoctypeRefused()


def parse_xml(data: bytes, part: str) -> ET.Element:
    """Parse one small part into a tree. Any DTD is refused, and with it every entity declaration."""
    parser = ET.XMLParser(target=_TreeTarget())
    try:
        parser.feed(data)
        return parser.close()
    except _DoctypeRefused:
        raise WorkbookError(f"refused: {shown(part)} declares a DTD (entity declarations are not allowed)") from None
    except ET.ParseError as exc:
        raise WorkbookError(f"{shown(part)} is not well-formed XML: {exc}") from None


class Package:
    """A ZIP package read under fixed limits. Nothing is extracted to disk."""

    def __init__(self, data: bytes, kind: str = "xlsx") -> None:
        if data[:8] == CFB_MAGIC:
            raise WorkbookError(f"this is a password-protected or legacy .{kind[:3]} file; save it as .{kind} without a password")
        try:
            self.zip = zipfile.ZipFile(io.BytesIO(data))
            infos = self.zip.infolist()
        except (zipfile.BadZipFile, zipfile.LargeZipFile, ValueError, OSError, EOFError):
            raise WorkbookError(f"not {ARTICLE[kind]} .{kind} file (it is not a ZIP archive)") from None
        if len(infos) > MAX_ENTRIES:
            raise WorkbookError(f"refused: {len(infos)} entries, more than {MAX_ENTRIES}")
        self.names: dict[str, zipfile.ZipInfo] = {}
        total = 0
        for info in infos:
            folded = info.filename.casefold()
            if folded in self.names:  # OPC part names compare ignoring case
                raise WorkbookError(f"refused: the entry {shown(info.filename)} appears twice")
            if info.flag_bits & 0x1:
                raise WorkbookError(f"refused: the entry {shown(info.filename)} is encrypted")
            if info.file_size > RATIO_GRACE_BYTES and info.file_size > MAX_RATIO * max(info.compress_size, 1):
                raise WorkbookError(f"refused: {shown(info.filename)} would expand more than {MAX_RATIO} times "
                                    f"its compressed size")
            total += info.file_size
            self.names[folded] = info
        if total > MAX_TOTAL_BYTES:
            raise WorkbookError(f"refused: {total} bytes uncompressed, more than {MAX_TOTAL_BYTES}")

    def has(self, name: str) -> bool:
        return name.casefold() in self.names

    def read(self, name: str) -> bytes:
        info = self.names[name.casefold()]
        if info.file_size > MAX_PART_BYTES:
            raise WorkbookError(f"refused: {shown(name)} is {info.file_size} bytes, more than {MAX_PART_BYTES}")
        chunks, count = [], 0
        try:
            with self.zip.open(info) as stream:
                while chunk := stream.read(65536):
                    count += len(chunk)
                    # Counted while decompressing as well, in case a header lies.
                    if count > MAX_PART_BYTES or (count > RATIO_GRACE_BYTES and count > MAX_RATIO * max(info.compress_size, 1)):
                        raise WorkbookError(f"refused: {shown(name)} expands beyond the limits")
                    chunks.append(chunk)
        except WorkbookError:
            raise
        except (zipfile.BadZipFile, NotImplementedError, RuntimeError, EOFError, OSError, ValueError) as exc:
            raise WorkbookError(f"the entry {shown(name)} is damaged: {shown(str(exc))}") from None
        return b"".join(chunks)

    def xml(self, name: str) -> ET.Element:
        return parse_xml(self.read(name), name)

    def relationships(self, part: str) -> dict[str, tuple[str, str, bool]]:
        """rId -> (type, resolved target, external) for the part's .rels file."""
        folder, base = posixpath.split(part)
        rels_name = posixpath.join(folder, "_rels", base + ".rels")
        if not self.has(rels_name):
            return {}
        found = {}
        for item in self.xml(rels_name):
            if local(item.tag) != "Relationship":
                continue
            target = item.get("Target", "")
            external = item.get("TargetMode", "") == "External"
            if not external:
                joined = target[1:] if target.startswith("/") else posixpath.join(folder, target)
                target = posixpath.normpath(joined)
            found[item.get("Id", "")] = (item.get("Type", ""), target, external)
        return found


# --- Formula analysis ------------------------------------------------------------------------------

def without_strings(formula: str) -> str:
    return STRING_LITERAL.sub('""', formula)


def sheet_references(formula: str) -> list[str]:
    """The sheet parts of references in a formula (string literals skipped), e.g. `Data`, `Q1 Sales`,
    `Jan:Mar`, `[1]Plan`. A part with `[` names another workbook."""
    text = without_strings(formula)
    found = [match.group(1).replace("''", "'") for match in QUOTED_SHEET.finditer(text)]
    for match in UNQUOTED_SHEET.finditer(QUOTED_SHEET.sub(" ", text)):
        if match.group(1) or match.group(2):
            found.append((match.group(1) or "") + (match.group(2) or ""))
    return found


# Functions newer than Excel 2007 are stored as _xlfn.NAME (MS-XLSX, future functions). Google Sheets leaves the
# prefix out, and wraps its own functions in __xludf.DUMMYFUNCTION; LibreOffice computes neither.
UNPREFIXED = re.compile(
    r"(?<![\w.])(__xludf\.DUMMYFUNCTION|IFNA|IFS|SWITCH|MAXIFS|MINIFS|TEXTJOIN|CONCAT|XLOOKUP|XMATCH|FILTER|SORT|SORTBY"
    r"|UNIQUE|SEQUENCE|RANDARRAY|LET|LAMBDA|ISOWEEKNUM|DAYS|NUMBERVALUE|FORMULATEXT|TEXTSPLIT|TEXTBEFORE|TEXTAFTER"
    r"|VSTACK|HSTACK|TOCOL|TOROW|CHOOSECOLS|CHOOSEROWS|TAKE|DROP)\(", re.IGNORECASE)


def is_dde(formula: str) -> bool:
    """Excel's DDE syntax `program|topic!item` starts another program when the workbook updates."""
    return "|" in without_strings(formula)


# Functions that skip text inside a range without saying so. SUBTOTAL counts too, except its COUNT and COUNTA codes.
TOTALS = re.compile(r"(?<![\w.])(SUM|AVERAGE|MIN|MAX|MEDIAN|PRODUCT|SUBTOTAL)\(", re.IGNORECASE)
SUBTOTAL_COUNTS = frozenset({"2", "3", "102", "103"})
RANGE = re.compile(r"(?:(?:'((?:[^']|'')+)'|([^\W\d][\w.]*))!)?\$?([A-Za-z]{1,3})\$?(\d{1,7}):\$?([A-Za-z]{1,3})\$?(\d{1,7})")
WHOLE_COLUMNS = re.compile(r"(?:(?:'((?:[^']|'')+)'|([^\W\d][\w.]*))!)?\$?([A-Za-z]{1,3}):\$?([A-Za-z]{1,3})")
LAST_ROW = 1_048_576
MAX_FORMULA_CHARS = 8192  # Excel's own limit; a longer text is not read for ranges
MAX_FORMULA_TOTALS = 32  # totals read in one formula
MAX_RANGE_COLUMNS = 256
MAX_TOTAL_COLUMNS = 100_000
_AMOUNT = r"(?:\d{1,3}(?:[,.' \u00a0\u202f\u2019]\d{3})+(?:[.,]\d+)?|\d+(?:[.,]\d+)?)"
_CURRENCY = r"(?:[$\u20ac\u00a3\u00a5]|CHF|USD|EUR|GBP)"
NUMBER_TEXT = re.compile(rf"\(?[-+\u2212]?\s*{_CURRENCY}?\s*[-+\u2212]?{_AMOUNT}\s*(?:{_CURRENCY}|%)?\)?")


def totalled_ranges(formula: str) -> list[tuple[str | None, int, int, int, int, str]]:
    """The ranges a formula totals: (sheet or None, first column, first row, last column, last row, text).
    Named ranges, table references, whole rows and other workbooks are not followed."""
    if len(formula) > MAX_FORMULA_CHARS:
        return []
    # Same length as the formula, with the inside of strings and quoted sheet names blanked.
    masked = re.sub(r"\"(?:[^\"]|\"\")*\"|'(?:[^']|'')*'", lambda match: "_" * len(match.group()), formula)
    found = []
    for call in itertools.islice(TOTALS.finditer(masked), MAX_FORMULA_TOTALS):
        arguments, depth, start = [], 1, call.end()
        for index in range(call.end(), len(masked)):
            char = masked[index]
            if char in "({":
                depth += 1
            elif char in ")}":
                depth -= 1
            if depth == 0 or (depth == 1 and char == ","):
                arguments.append(formula[start:index].strip())
                start = index + 1
            if depth == 0:
                break
        if call.group(1).upper() == "SUBTOTAL" and (not arguments or arguments.pop(0) in SUBTOTAL_COUNTS):
            continue
        for argument in arguments:
            cells, columns = RANGE.fullmatch(argument), WHOLE_COLUMNS.fullmatch(argument)
            match = cells or columns
            if not match:
                continue
            sheet = match.group(1).replace("''", "'") if match.group(1) else match.group(2)
            if sheet and "[" in sheet:
                continue
            if cells:
                left, top, right, bottom = match.group(3), int(match.group(4)), match.group(5), int(match.group(6))
            else:
                left, top, right, bottom = match.group(3), 1, match.group(4), LAST_ROW
            first, last = sorted((column_number(left), column_number(right)))
            found.append((sheet, first, min(top, bottom), last, max(top, bottom), argument))
    return found


class Totals:
    """What the workbook's totals cover, column by column, gathered while the formulas are read."""

    def __init__(self) -> None:
        self.columns: dict[tuple[str, int], set[tuple[int, int]]] = {}
        self.below: dict[tuple[str, int, int], list[tuple[str, str]]] = {}  # the cell under a range -> (formula, range)
        self.size = 0

    def add(self, cell: Cell) -> None:
        for sheet, first, top, last, bottom, text in totalled_ranges(cell.formula_text):
            name = (sheet or cell.sheet).casefold()
            if last - first >= MAX_RANGE_COLUMNS or self.size >= MAX_TOTAL_COLUMNS:
                continue
            for column in range(first, last + 1):
                spans = self.columns.setdefault((name, column), set())
                self.size += (top, bottom) not in spans
                spans.add((top, bottom))
            # The other cells of a fill-down group carry no text, so what they cover is not known.
            if first == last and bottom > top and bottom < LAST_ROW and not cell.shared:
                self.below.setdefault((name, first, bottom + 1), []).append((where(cell.sheet, cell.ref), text))

    def merged(self) -> dict[tuple[str, int], tuple[list[int], list[int]]]:
        """Per column, the covered rows as sorted, separate spans: (starts, ends)."""
        result = {}
        for key, spans in self.columns.items():
            starts: list[int] = []
            ends: list[int] = []
            for top, bottom in sorted(spans):
                if starts and top <= ends[-1]:
                    ends[-1] = max(ends[-1], bottom)
                else:
                    starts.append(top)
                    ends.append(bottom)
            result[key] = (starts, ends)
        return result


def check_totals(book: Workbook, totals: Totals, report: Report) -> None:
    """Text that looks like a number inside a totalled range, and a number right below one."""
    covered = totals.merged()

    def on_cell(cell: Cell) -> None:
        match = CELL_REF.fullmatch(cell.ref)
        if not match:
            return
        column, row = column_number(match.group(1)), int(match.group(2))
        starts, ends = covered.get((cell.sheet.casefold(), column), ([], []))
        index = bisect.bisect_right(starts, row) - 1
        inside = index >= 0 and row <= ends[index]
        if inside and cell.type in ("s", "str", "inlineStr"):
            value = cell.inline if cell.type == "inlineStr" else (typed_value(cell.type, cell.value, book.shared_strings) or ("s", ""))[1]
            header = row == 1 and (starts[index], ends[index]) == (1, LAST_ROW)  # SUM(B:B) runs over the header, e.g. 2026
            if not header and len(value) <= 64 and NUMBER_TEXT.fullmatch(value.strip()):
                report.add("text-number", GATING, where(cell.sheet, cell.ref),
                           f'"{shown(value, 40)}" is stored as text inside a range that a formula totals, '
                           "so the total leaves it out; store it as a number")
        elif not inside and cell.type == "n" and not cell.formula and cell.value:
            for location, text in totals.below.get((cell.sheet.casefold(), column, row), []):
                if location != where(cell.sheet, cell.ref):
                    report.add("range-stops-early", ADVISORY, location,
                               f"the range {shown(text)} ends just above {where(cell.sheet, cell.ref)}, which also "
                               "holds a number; check that the total should leave it out")

    book.cells(on_cell)


# --- Workbook --------------------------------------------------------------------------------------

class Cell:
    __slots__ = ("sheet", "ref", "type", "formula", "formula_text", "value", "shared", "inline")

    def __init__(self, sheet: str, ref: str, cell_type: str, formula: bool, formula_text: str, value: str | None,
                 shared: bool = False, inline: str = ""):
        self.sheet, self.ref, self.type = sheet, ref, cell_type
        self.formula, self.formula_text, self.value = formula, formula_text, value
        self.shared, self.inline = shared, inline  # a fill-down group; the text of an inlineStr cell


def column_number(letters: str) -> int:
    number = 0
    for char in letters.upper():
        number = number * 26 + ord(char) - 64
    return number


def column_letters(number: int) -> str:
    letters = ""
    while number:
        number, rest = divmod(number - 1, 26)
        letters = chr(65 + rest) + letters
    return letters


class _SheetTarget:
    """Streams one worksheet and hands each cell on; no tree is built. Any DTD is refused."""

    def __init__(self, sheet: str, on_cell: Callable[[Cell], None]) -> None:
        self.sheet, self.on_cell = sheet, on_cell
        self.row, self.column = 0, 0
        self.in_cell = False
        self.capture: list[str] | None = None

    def start(self, tag: str, attrib: dict[str, str]) -> None:
        name = local(tag)
        if name == "row":
            self.row = int(attrib["r"]) if attrib.get("r", "").isdigit() else self.row + 1
            self.column = 0
        elif name == "c":
            match = CELL_REF.fullmatch(attrib.get("r", ""))
            if match:
                self.column, self.row = column_number(match.group(1)), int(match.group(2))
            else:
                self.column += 1
            self.in_cell = True
            self.cell_type = attrib.get("t", "n")
            self.formula, self.formula_parts, self.value_parts = False, [], None
            self.shared, self.inline_parts, self.phonetic = False, [], False
        elif self.in_cell and name == "f":
            self.formula = True
            self.shared = attrib.get("t") == "shared"
            self.capture = self.formula_parts
        elif self.in_cell and name == "v":
            self.value_parts = []
            self.capture = self.value_parts
        elif self.in_cell and name == "rPh":
            self.phonetic = True
        elif self.in_cell and name == "t" and not self.phonetic:
            self.capture = self.inline_parts

    def data(self, text: str) -> None:
        if self.capture is not None:
            self.capture.append(text)

    def end(self, tag: str) -> None:
        name = local(tag)
        if name in ("f", "v", "t"):
            self.capture = None
        elif name == "rPh":
            self.phonetic = False
        elif name == "c" and self.in_cell:
            self.in_cell = False
            value = None if self.value_parts is None else "".join(self.value_parts)
            self.on_cell(Cell(self.sheet, f"{column_letters(self.column)}{self.row}", self.cell_type,
                              self.formula, "".join(self.formula_parts), value, self.shared, "".join(self.inline_parts)))

    def doctype(self, name: str, pubid: str, system: str) -> None:
        raise _DoctypeRefused()

    def close(self) -> None:
        return None


class Workbook:
    def __init__(self, data: bytes) -> None:
        self.package = Package(data)
        root_rels = self.package.relationships("")
        main = next((target for kind, target, external in root_rels.values()
                     if kind.endswith("/officeDocument") and not external), None)
        if not main or not self.package.has(main):
            raise WorkbookError("not an .xlsx file (no workbook part)")
        self.main = main
        self.rels = self.package.relationships(main)
        tree = self.package.xml(main)
        if local(tree.tag) != "workbook":
            raise WorkbookError("not an .xlsx file (the main part is not a workbook)")
        self.sheets: list[dict[str, Any]] = []
        self.names: list[dict[str, Any]] = []
        self.external_ids: list[str] = []
        for element in tree.iter():
            name = local(element.tag)
            if name == "sheet":
                rel = self.rels.get(_attribute(element.attrib, "id") or "")
                self.sheets.append({"name": element.get("name", ""), "state": element.get("state", "visible"),
                                    "part": rel[1] if rel and not rel[2] else None,
                                    "kind": rel[0].rpartition("/")[2] if rel else ""})
            elif name == "definedName":
                self.names.append({"name": element.get("name", ""), "local": element.get("localSheetId"),
                                   "text": "".join(element.itertext())})
            elif name == "externalReference":
                self.external_ids.append(_attribute(element.attrib, "id") or "")
        self.sheet_names = {sheet["name"].casefold() for sheet in self.sheets}
        self._shared: list[str] | None = None

    def cells(self, on_cell: Callable[[Cell], None]) -> None:
        for sheet in self.sheets:
            if sheet["kind"] != "worksheet":
                continue  # chart and dialog sheets hold no cells
            if not sheet["part"] or not self.package.has(sheet["part"]):
                raise WorkbookError(f"the sheet {shown(sheet['name'])} has no part in the package")
            parser = ET.XMLParser(target=_SheetTarget(sheet["name"], on_cell))
            try:
                parser.feed(self.package.read(sheet["part"]))
                parser.close()
            except _DoctypeRefused:
                raise WorkbookError(f"refused: {shown(sheet['part'])} declares a DTD (entity declarations are not allowed)") from None
            except ET.ParseError as exc:
                raise WorkbookError(f"{shown(sheet['part'])} is not well-formed XML: {exc}") from None

    def shared_strings(self) -> list[str]:
        if self._shared is None:
            self._shared = []
            part = next((target for kind, target, external in self.rels.values()
                         if kind.endswith("/sharedStrings") and not external), None)
            if part and self.package.has(part):
                for item in self.package.xml(part):
                    if local(item.tag) == "si":
                        self._shared.append("".join(t.text or "" for t in item.iter()
                                                    if local(t.tag) == "t" and not _in_phonetic(item, t)))
        return self._shared

    def external_parts(self) -> list[tuple[str, str]]:
        """(part, target) for every link to another workbook, referenced or not."""
        parts = []
        for rid in self.external_ids:
            rel = self.rels.get(rid)
            if rel and not rel[2]:
                parts.append(rel[1])
        for info in self.package.names.values():
            name = info.filename
            if re.fullmatch(r"xl/externalLinks/[^/]+\.xml", name, re.IGNORECASE) and name not in parts:
                parts.append(name)
        found = []
        for part in parts:
            targets = [target for kind, target, external in self.package.relationships(part).values() if external]
            found.append((part, targets[0] if targets else "(target not recorded)"))
        return found


def _in_phonetic(item: ET.Element, text: ET.Element) -> bool:
    for run in item:
        if local(run.tag) == "rPh" and any(node is text for node in run.iter()):
            return True
    return False


def typed_value(cell_type: str, value: str | None, shared: Callable[[], list[str]]) -> tuple[str, Any] | None:
    if value is None:
        return None
    if cell_type == "e":
        return ("e", value)
    if cell_type == "b":
        return ("b", value.strip() in ("1", "true"))
    if cell_type == "s":
        strings = shared()
        index = int(value) if value.strip().isdigit() else -1
        return ("s", strings[index] if 0 <= index < len(strings) else value)
    if cell_type in ("str", "inlineStr"):
        return ("s", value)
    try:
        return ("n", float(value))
    except ValueError:
        return ("s", value)


def same_value(first: tuple[str, Any], second: tuple[str, Any]) -> bool:
    kinds = {first[0], second[0]}
    if kinds == {"b", "n"}:  # LibreOffice returns some logical results as 1 and 0
        return float(first[1]) == float(second[1])
    if kinds == {"s", "n"} and {first[1], second[1]} == {"", 0.0}:
        return True  # a reference to an empty cell: Google Sheets stores "", Excel and LibreOffice 0
    if first[0] != second[0]:
        return False
    if first[0] == "n":
        return math.isclose(first[1], second[1], rel_tol=1e-9, abs_tol=1e-12)
    return first[1] == second[1]


def describe(value: tuple[str, Any] | None) -> str:
    if value is None:
        return "nothing"
    kind, data = value
    if kind == "n":
        return repr(data) if not float(data).is_integer() else str(int(data))
    if kind == "b":
        return "TRUE" if data else "FALSE"
    return shown(str(data), 40) if kind == "e" else '"' + shown(str(data), 40) + '"'


def where(sheet: str, ref: str) -> str:
    quoted = sheet if PLAIN_SHEET_NAME.fullmatch(sheet) else "'" + sheet.replace("'", "''") + "'"
    return f"{shown(quoted)}!{ref}"


# --- The check -------------------------------------------------------------------------------------

class Report:
    def __init__(self, path: Path, allow: frozenset[str] = frozenset()) -> None:
        self.path = path
        self.allow = allow
        self.findings: list[dict[str, str]] = []
        self.counts = {GATING: 0, ADVISORY: 0}
        self.per_code: dict[str, int] = {}
        self.recalculation = {"status": "not-needed", "detail": ""}
        self.partial = False

    def add(self, code: str, severity: str, location: str, message: str) -> None:
        if severity == GATING and code in self.allow:  # still listed, so a reader sees what was accepted
            severity, message = ADVISORY, message + " (allowed)"
        self.counts[severity] += 1
        self.per_code[code] = self.per_code.get(code, 0) + 1
        if self.per_code[code] <= MAX_LISTED:
            self.findings.append({"code": code, "severity": severity, "where": location, "message": message})

    def finish(self, formulas: int) -> dict[str, Any]:
        if self.counts[GATING]:
            result = "fail"
        elif formulas and self.recalculation["status"] != "done":
            result = "incomplete"
        elif self.partial:
            result = "incomplete"
        else:
            result = "pass"
        return {"path": str(self.path), "result": result, "error": None, "recalculation": self.recalculation,
                "counts": dict(self.counts), "findings": self.findings,
                "omitted": {code: count - MAX_LISTED for code, count in self.per_code.items() if count > MAX_LISTED}}


def read_input(path: Path) -> bytes:
    try:
        with open(path, "rb") as handle:
            data = handle.read(MAX_FILE_BYTES + 1)
    except OSError as exc:
        raise WorkbookError(f"cannot read the file: {shown(exc.strerror or str(exc))}") from None
    if len(data) > MAX_FILE_BYTES:
        raise WorkbookError(f"refused: the file is larger than {MAX_FILE_BYTES} bytes")
    return data


def check_file(path: Path, *, soffice: list[str] | None = None, timeout: int = DEFAULT_TIMEOUT,
               allow: frozenset[str] = frozenset()) -> dict[str, Any]:
    """Check one workbook and return its report. Never raises for a bad file: that is an error result."""
    return _guarded(path, lambda path, data: _check(path, data, soffice, timeout, allow),
                    {"recalculation": {"status": "not-run", "detail": ""}})


def _guarded(path: Path, run: Callable[[Path, bytes], dict[str, Any]], extra: dict[str, Any]) -> dict[str, Any]:
    path = Path(path)
    try:
        return run(path, read_input(path))
    except WorkbookError as exc:
        message = str(exc)
    except Exception as exc:  # a hostile file must never crash its way to a pass
        message = f"could not check the file: {type(exc).__name__}: {shown(str(exc))}"
    return {"path": str(path), "result": "error", "error": message, **extra,
            "counts": {GATING: 0, ADVISORY: 0}, "findings": [], "omitted": {}}


def _check(path: Path, data: bytes, soffice: list[str] | None, timeout: int, allow: frozenset[str]) -> dict[str, Any]:
    book = Workbook(data)
    report = Report(path, allow)
    blocked: list[str] = []  # why LibreOffice must not open this workbook

    for sheet in book.sheets:
        if sheet["state"] in ("hidden", "veryHidden"):
            report.add("hidden-sheet", ADVISORY, shown(sheet["name"]),
                       f"the sheet is {'very hidden' if sheet['state'] == 'veryHidden' else 'hidden'}; "
                       "a reader may not see what it holds")
    for part, target in book.external_parts():
        report.add("external-link", GATING, shown(part), f"the workbook links to another workbook: {shown(target)}")
        blocked.append("it links to another workbook")
    if book.package.has("xl/connections.xml"):
        blocked.append("it has data connections (xl/connections.xml)")

    for name in book.names:
        label = shown(name["name"])
        text = name["text"].strip()
        problems = []
        if not text:
            problems.append("it is empty")
        if name["local"] is not None and not (name["local"].isdigit() and int(name["local"]) < len(book.sheets)):
            problems.append(f"it belongs to sheet number {shown(name['local'])}, which does not exist")
        if "#REF!" in without_strings(text).upper():
            problems.append("it refers to #REF!")
        for reference in sheet_references(text):
            if "[" in reference:
                report.add("external-link", GATING, label, f"the name refers to another workbook: {shown(reference)}")
                blocked.append("a defined name refers to another workbook")
                continue
            missing = [part for part in reference.split(":") if part.casefold() not in book.sheet_names]
            if missing:
                problems.append(f"it refers to the sheet {shown(missing[0])}, which does not exist")
        if problems:
            report.add("broken-name", GATING, label, "the defined name is broken: " + "; ".join(problems))

    formulas: dict[tuple[str, str], Cell] = {}
    volatile_cells: set[tuple[str, str]] = set()
    totals = Totals()
    broken_cells: set[tuple[str, str]] = set()  # an error after recalculation is explained by these

    def on_cell(cell: Cell) -> None:
        location = where(cell.sheet, cell.ref)
        if cell.type == "e" or (cell.type != "str" and cell.value in ERROR_VALUES):
            report.add("error-value", GATING, location, f"the stored result is {shown(cell.value or 'an error')}")
        if not cell.formula:
            return
        formulas[(cell.sheet, cell.ref)] = cell
        if cell.value is None or (cell.value == "" and cell.type != "str"):
            report.add("no-cached-value", GATING, location,
                       "the formula has no stored result, so readers that do not recalculate see nothing; "
                       "recalculate and save the workbook (for example with LibreOffice)")
        text = cell.formula_text
        if not text:
            return  # a shared-formula follower: its text lives in the first cell of the group
        totals.add(cell)
        if is_dde(text):
            report.add("external-link", GATING, location, f"the formula is a DDE link to another program: {shown(text)}")
            blocked.append(f"{location} is a DDE link")
            return
        if "#REF!" in without_strings(text).upper():
            report.add("broken-reference", GATING, location, f"the formula refers to #REF!: {shown(text)}")
            broken_cells.add((cell.sheet, cell.ref))
        for reference in sheet_references(text):
            if "[" in reference:
                report.add("external-link", GATING, location, f"the formula refers to another workbook: {shown(reference)}")
                blocked.append(f"{location} refers to another workbook")
                continue
            for part in reference.split(":"):
                if part.casefold() not in book.sheet_names:
                    report.add("missing-sheet", GATING, location,
                               f"the formula refers to the sheet {shown(part)}, which does not exist: {shown(text)}")
                    broken_cells.add((cell.sheet, cell.ref))
                    break
        bare = without_strings(text)
        volatile = VOLATILE.search(bare)
        if volatile:
            volatile_cells.add((cell.sheet, cell.ref))
            report.add("volatile-function", ADVISORY, location,
                       f"{volatile.group(1).upper()}() gives a new result on every recalculation")
        outside = OUTSIDE.search(bare)
        if outside:
            blocked.append(f"{location} calls {outside.group(1).upper()}(), which reads from outside the file")

    book.cells(on_cell)
    if totals.columns:
        check_totals(book, totals, report)

    if formulas:
        if blocked:
            report.recalculation = {"status": "skipped",
                                    "detail": f"not recalculated because {blocked[0]}; formula results are not verified"}
        else:
            command = soffice if soffice is not None else find_libreoffice()
            if command is None:
                report.recalculation = {"status": "missing", "detail": "LibreOffice was not found, so formula results "
                                                                       "are not verified. " + INSTALL_HINT}
            else:
                status, output, detail = recalculate(data, command, timeout)
                report.recalculation = {"status": status, "detail": detail}
                if output is not None:
                    try:
                        recalculated = Workbook(output)
                        compare(book, formulas, recalculated, report, volatile_cells=volatile_cells,
                                broken_cells=broken_cells)
                    except WorkbookError as exc:
                        report.recalculation = {"status": "failed",
                                                "detail": f"LibreOffice's result could not be read: {exc}"}
    return report.finish(len(formulas))


def compare(original: Workbook, formulas: dict[tuple[str, str], Cell], recalculated: Workbook, report: Report, *,
            volatile_cells: set[tuple[str, str]], broken_cells: set[tuple[str, str]]) -> None:
    """Hold each formula's stored result against LibreOffice's result for the same cell."""
    volatile = bool(volatile_cells)
    unknown = next((match.group(1) for cell in formulas.values()
                    if (match := UNPREFIXED.search(without_strings(cell.formula_text)))), None)
    results: dict[tuple[str, str], Cell] = {}
    recalculated.cells(lambda cell: results.__setitem__((cell.sheet, cell.ref), cell))
    for key, cell in formulas.items():
        location = where(*key)
        fresh = results.get(key)
        if fresh is None:
            report.add("not-recalculated", ADVISORY, location, "LibreOffice did not return this cell; it is not verified")
            report.partial = True
            continue
        new = typed_value(fresh.type, fresh.value, recalculated.shared_strings)
        old = typed_value(cell.type, cell.value, original.shared_strings)
        if old is not None and cell.value == "" and cell.type != "str":
            old = None
        if new is None:
            continue
        if unknown and old is not None and old[0] != "e" and key not in broken_cells and not same_value(old, new):
            # The difference may come from that function, here or in a cell this one reads. Not verified, so no pass.
            report.add("not-recalculated", ADVISORY, location,
                       f"not verified: the stored result is {describe(old)} and LibreOffice gives {describe(new)}, but the "
                       f"workbook stores {shown(unknown.upper())} in a form LibreOffice cannot compute; open and save it in Excel")
            report.partial = True
            continue
        if new[0] == "e":
            if old is None or not same_value(old, new):
                if key in broken_cells:
                    hint = "; see the broken reference reported for this cell"
                elif new[1] == "#NAME?":
                    hint = "; if the function is one LibreOffice does not have, confirm the result in Excel"
                else:
                    hint = ""
                report.add("error-after-recalc", GATING, location,
                           f"recalculated, the formula gives {describe(new)} (stored: {describe(old)}){hint}")
            continue
        if old is None or key in volatile_cells or same_value(old, new):
            continue
        severity = ADVISORY if volatile else GATING
        note = "; the workbook has volatile functions, so this may be expected" if volatile else ""
        report.add("stale-value", severity, location,
                   f"the stored result is {describe(old)}, but recalculated it is {describe(new)}{note}")


# --- LibreOffice ------------------------------------------------------------------------------------

def install_candidates() -> list[Path]:
    """Where LibreOffice is usually installed, when it is not on PATH."""
    paths = [Path("/Applications/LibreOffice.app/Contents/MacOS/soffice"),
             Path.home() / "Applications" / "LibreOffice.app" / "Contents" / "MacOS" / "soffice"]
    for variable in ("ProgramFiles", "ProgramW6432", "ProgramFiles(x86)"):
        base = os.environ.get(variable)
        if base:
            paths.append(Path(base) / "LibreOffice" / "program" / "soffice.exe")
    paths += [Path("/usr/lib/libreoffice/program/soffice"), Path("/usr/lib64/libreoffice/program/soffice"),
              Path("/snap/bin/libreoffice")]
    try:
        paths += sorted(Path("/opt").glob("libreoffice*/program/soffice"))
    except OSError:
        pass
    return paths


def find_libreoffice() -> list[str] | None:
    for name in ("soffice", "libreoffice"):
        found = shutil.which(name)
        if found:
            return [found]
    for candidate in install_candidates():
        try:
            if candidate.is_file() and os.access(candidate, os.X_OK):
                return [str(candidate)]
        except OSError:
            continue
    return None


def profile_settings() -> str:
    items = "".join(f'<item oor:path="{path}"><prop oor:name="{name}" oor:op="fuse"><value>{value}</value></prop></item>\n'
                    for path, name, value in PROFILE_SETTINGS)
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            '<oor:items xmlns:oor="http://openoffice.org/2001/registry" xmlns:xs="http://www.w3.org/2001/XMLSchema" '
            'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">\n' + items + "</oor:items>\n")


def _run(command: list[str], timeout: int, cwd: Path) -> tuple[int | None, str]:
    """Run LibreOffice in its own process group, so a timeout ends every process it started."""
    options: dict[str, Any] = {}
    if os.name == "nt":
        options["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        options["start_new_session"] = True
    process = subprocess.Popen(command, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, **options)
    try:
        output, _ = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)], capture_output=True, check=False)
        else:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except OSError:
                pass
        process.kill()
        try:
            process.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            pass
        return None, ""
    return process.returncode, output.decode("utf-8", "replace")


def recalculate(data: bytes, soffice: list[str], timeout: int) -> tuple[str, bytes | None, str]:
    """Recalculate a copy of the workbook in a temporary folder with a throwaway LibreOffice profile.
    Returns (status, recalculated bytes or None, detail)."""
    with tempfile.TemporaryDirectory(prefix="agentsmith-xlsx-", ignore_cleanup_errors=True) as temporary:
        root = Path(temporary)
        source = root / "in" / "workbook.xlsx"
        source.parent.mkdir()
        source.write_bytes(data)
        out = root / "out"
        out.mkdir()
        profile = root / "profile"
        (profile / "user").mkdir(parents=True)
        (profile / "user" / "registrymodifications.xcu").write_text(profile_settings(), encoding="utf-8")
        command = [*soffice, "--headless", "--norestore", "--nolockcheck", "--nodefault", "--nologo",
                   f"-env:UserInstallation={profile.as_uri()}", "--convert-to", "xlsx", "--outdir", str(out), str(source)]
        try:
            code, output = _run(command, timeout, root)
        except OSError as exc:
            return "failed", None, f"LibreOffice could not start: {shown(str(exc))}. {INSTALL_HINT}"
        result = out / "workbook.xlsx"
        if code is None:
            return "failed", None, f"LibreOffice did not finish within {timeout} seconds"
        tail = shown(" ".join(output.split())[-300:], 300)
        if code != 0 or not result.is_file():
            return "failed", None, f"LibreOffice ended with exit {code} and wrote no workbook: {tail}"
        try:
            recalculated = read_input(result)
        except WorkbookError as exc:
            return "failed", None, f"LibreOffice's result could not be read: {exc}"
        return "done", recalculated, f"recalculated a copy with {shown(soffice[-1])}"


# --- Output and command line ---------------------------------------------------------------------------

def overall(reports: list[dict[str, Any]]) -> str:
    return max((report["result"] for report in reports), key=RESULT_RANK.index, default="pass")


def exit_code(reports: list[dict[str, Any]]) -> int:
    return RESULT_EXIT[overall(reports)]


def _identity(text: str) -> str:
    return text


def _for_output(report: dict[str, Any], redact: Callable[[str], str]) -> dict[str, Any]:
    """A copy with every string from the file passed through `redact`, plus `passed` and `complete`
    in the shape the other `agentsmith check` kinds use."""
    output = {**report, "path": redact(report["path"]), "error": None if report["error"] is None else redact(report["error"]),
            "passed": report["result"] == "pass", "complete": report["result"] in ("pass", "fail"),
            "findings": [{**finding, "where": redact(finding["where"]), "message": redact(finding["message"])}
                         for finding in report["findings"]]}
    if "recalculation" in report:
        output["recalculation"] = {**report["recalculation"], "detail": redact(report["recalculation"]["detail"])}
    return output


def to_json(reports: list[dict[str, Any]], redact: Callable[[str], str] = _identity, check: str = "xlsx") -> str:
    files = [_for_output(report, redact) for report in reports]
    result = overall(reports)
    return json.dumps({"schema_version": SCHEMA_VERSION, "check": check, "result": result,
                       "passed": result == "pass", "complete": all(item["complete"] for item in files),
                       "files": files}, indent=2, ensure_ascii=True) + "\n"


def render_text(reports: list[dict[str, Any]], redact: Callable[[str], str] = _identity) -> str:
    lines = []
    for report in reports:
        name = shown(report["path"], 200)
        if report["result"] == "error":
            lines.append(f"ERROR  {name}: {report['error']}")
            continue
        counts = report["counts"]
        lines.append(f"{report['result'].upper()}  {name}  ({counts[GATING]} gating, {counts[ADVISORY]} advisory)")
        for finding in report["findings"]:
            lines.append(f"  [{finding['severity']}] {finding['code']} {finding['where']}: {finding['message']}")
        for code, count in report["omitted"].items():
            lines.append(f"  ... and {count} more {code} findings")
        recalculation = report.get("recalculation")
        if recalculation is None:
            continue
        detail = f": {recalculation['detail']}" if recalculation["detail"] else ""
        lines.append(f"  recalculation {recalculation['status']}{detail}")
    return redact("\n".join(lines) + "\n")


def add_arguments(parser: argparse.ArgumentParser, kind: str = "xlsx") -> None:
    label = {"xlsx": "workbook to check (.xlsx or .xlsm)", "docx": "document to check (.docx or .docm)",
             "pptx": "presentation to check (.pptx or .pptm)"}[kind]
    parser.add_argument("files", nargs="+", metavar="FILE", help=label)
    parser.add_argument("--json", action="store_true", help="schema-versioned report")
    parser.add_argument("--allow", action="append", default=[], metavar="CODE", choices=GATING_CODES[kind],
                        help="accept this kind of finding: it is still listed, but does not fail the check "
                             "(repeat for more; codes: " + ", ".join(GATING_CODES[kind]) + ")")
    if kind != "xlsx":
        return
    parser.add_argument("--soffice", metavar="PATH",
                        help="LibreOffice program to recalculate with (default: PATH, then the usual install folders)")
    parser.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT, metavar="SECONDS",
                        help=f"how long LibreOffice may take per file (default {DEFAULT_TIMEOUT})")


def run_args(args: argparse.Namespace, *, redact: Callable[[str], str] = _identity, kind: str = "xlsx") -> int:
    """Run the check for parsed arguments. `redact` sees every string printed (agentsmith passes its
    secret redactor; run as a script, nothing is redacted)."""
    allow = frozenset(args.allow)
    paths = [Path(name).expanduser() for name in args.files]
    if kind == "xlsx":
        soffice = None
        if args.soffice:
            program = Path(args.soffice).expanduser()
            if not program.is_file():
                print(redact(f"[error] --soffice: no such program: {shown(str(program))}"), file=sys.stderr)
                return RESULT_EXIT["error"]
            soffice = [str(program)]
        reports = [check_file(path, soffice=soffice, timeout=max(1, args.timeout), allow=allow) for path in paths]
    text = to_json(reports, redact, kind) if args.json else render_text(reports, redact)
    stream = getattr(sys.stdout, "buffer", None)
    if stream is None:
        sys.stdout.write(text)
    else:
        # Bytes, so Windows does not turn newlines into CRLF; text follows the console encoding.
        sys.stdout.flush()
        stream.write(text.encode("ascii") if args.json else text.encode(sys.stdout.encoding or "utf-8", "backslashreplace"))
        stream.flush()
    return exit_code(reports)


# The codes that can fail a file, and so the values of --allow. The advisory-only codes are not here.
GATING_CODES = {
    "xlsx": ("error-value", "no-cached-value", "missing-sheet", "broken-reference", "broken-name", "external-link",
             "text-number", "error-after-recalc", "stale-value"),
}

# The coverage-map category of each kind this module registers: `agentsmith verify discover` reads it.
# The findings are about the file's own structure and stored content, as those of `check schema` are.
CHECK_CATEGORIES = {"xlsx": "lint_static_analysis"}
KIND_HELP = {
    "xlsx": ("check a spreadsheet for errors, stale formulas and broken links", DESCRIPTION),
}


def register(kinds: Any, *, redact: Callable[[str], str] = _identity) -> None:
    """Add the `xlsx` kind to the subparsers of `agentsmith check`, which dispatches
    with `args.check_handler(args)`. `redact` is applied to everything a check prints."""
    for kind, (summary, description) in KIND_HELP.items():
        parser = kinds.add_parser(kind, help=summary, description=description)
        add_arguments(parser, kind)
        parser.set_defaults(check_handler=lambda args, kind=kind: run_args(args, redact=redact, kind=kind))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="office_checks.py", description=DESCRIPTION)
    add_arguments(parser)
    return run_args(parser.parse_args(argv))


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    raise SystemExit(main())
