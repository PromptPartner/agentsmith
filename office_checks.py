"""Checks for a finished workbook, document or presentation (standard library only).

`docx` and `pptx` look for what should not be in a finished file: tracked changes, comments, broken
references, placeholder text, and links to things that do not travel with it. Nothing is opened in an
office program, and no link is followed.

`xlsx` reads an .xlsx package with zipfile and ElementTree. Gating findings fail the check; advisory
findings are printed and do not. Formula results are trusted only after LibreOffice has recalculated
a copy, so a workbook with formulas is "incomplete", never a pass, when LibreOffice is missing.
LibreOffice never opens the original file. It loads linked pictures and other outside content when it opens
a workbook, so a workbook with anything of that kind (any relationship out of the package that is not a plain
hyperlink, data connections, WEBSERVICE, RTD, DDE) is not recalculated. A proxy that does not exist, and on
macOS a sandbox without network, stand behind that rule.

Exit codes: 0 pass, 1 fail, 2 error (unreadable or refused input), 3 incomplete.
"""
from __future__ import annotations

import argparse
import bisect
from collections import Counter
import contextlib
import functools
import io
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
from typing import Any, Callable, Iterator
from urllib.parse import unquote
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
ZIP_MAGIC = b"PK\x03\x04"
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
    # A second layer behind outside_content(): web requests go to a proxy that does not exist (port 9, discard).
    ("/org.openoffice.Inet/Settings", "ooInetProxyType", "2"),
    ("/org.openoffice.Inet/Settings", "ooInetNoProxy", ""),
    ("/org.openoffice.Inet/Settings", "ooInetHTTPProxyName", "127.0.0.1"),
    ("/org.openoffice.Inet/Settings", "ooInetHTTPProxyPort", "9"),
    ("/org.openoffice.Inet/Settings", "ooInetHTTPSProxyName", "127.0.0.1"),
    ("/org.openoffice.Inet/Settings", "ooInetHTTPSProxyPort", "9"),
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


def _identity(text: str) -> str:
    return text


_redact: Callable[[str], str] = _identity


@contextlib.contextmanager
def redacting(redact: Callable[[str], str]) -> Iterator[None]:
    """While a check runs, shown() passes the whole text through `redact` before it cuts it. The output is
    redacted once more, but by then a secret that was cut in half no longer looks like one."""
    global _redact
    before, _redact = _redact, redact
    _sheet_label.cache_clear()
    try:
        yield
    finally:
        _redact = before
        _sheet_label.cache_clear()


def shown(text: str, limit: int = MAX_SHOWN_CHARS) -> str:
    """Text from the file, safe to print: secrets redacted, control and format characters escaped, and only
    then shortened."""
    out = []
    for char in _redact(text)[:limit + 1]:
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


MAIN_PART_TYPES = frozenset({  # ISO/IEC 29500, the transitional and the strict form
    "http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument",
    "http://purl.oclc.org/ooxml/officeDocument/relationships/officeDocument",
})
STRINGS_TYPES = frozenset(kind.rpartition("/")[0] + "/sharedStrings" for kind in MAIN_PART_TYPES)
RESOLVED_TYPES = frozenset({"http://schemas.microsoft.com/office/2011/relationships/commentsExtended"})  # MS-DOCX


def part_name(name: str) -> str:
    """The plain spelling of a part name: header%31.xml is header1.xml. An encoded slash is not a separator."""
    return unquote(re.sub(r"%(?=2f|5c)", "%25", name, flags=re.IGNORECASE), errors="surrogateescape")


class Package:
    """A ZIP package read under fixed limits. Nothing is extracted to disk."""

    def __init__(self, data: bytes, kind: str = "xlsx") -> None:
        if data[:8] == CFB_MAGIC:
            raise WorkbookError(f"this is a password-protected or legacy .{kind[:3]} file; save it as .{kind} without a password")
        if data[:4] != ZIP_MAGIC:
            # A ZIP archive is read from its end, so another format, such as a web page, can stand before it.
            raise WorkbookError(f"not {ARTICLE[kind]} .{kind} file (it does not start as a ZIP archive)")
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
            info.filename = part_name(info.filename)  # zipfile keeps the stored spelling for itself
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
                target = part_name(target)
                joined = target[1:] if target.startswith("/") else posixpath.join(folder, target)
                target = posixpath.normpath(joined)
            if item.get("Id", "") in found:
                raise WorkbookError(f"refused: {shown(rels_name)} uses the id {shown(item.get('Id', ''))} twice")
            found[item.get("Id", "")] = (item.get("Type", ""), target, external)
        return found

    def one_part(self, owner: str, name: str, types: frozenset[str]) -> str:
        """The one part of a kind that `owner` names, or "". Every entry whose type ends in this name is counted,
        also a made-up one: another program might open the part this check would leave out."""
        folder, base = posixpath.split(owner)
        rels_name = posixpath.join(folder, "_rels", base + ".rels")
        if self.has(rels_name):
            kinds = [item.get("Type", "") for item in self.xml(rels_name).iter() if local(item.tag) == "Relationship"]
            kinds = [kind for kind in kinds if kind.strip().casefold().endswith("/" + name.casefold())]
            if len(kinds) > 1:
                raise WorkbookError(f"refused: the package names more than one {name} part")
            if kinds and kinds[0] in types:
                for kind, target, external in self.relationships(owner).values():
                    if kind == kinds[0] and not external and self.has(target):
                        return target
        return ""

    def main_part(self) -> str:
        return self.one_part("", "officeDocument", MAIN_PART_TYPES)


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
_SHEET = r"(?:(?:'((?:[^']|'')+)'|([^\W\d][\w.]*))!)?"
RANGE = re.compile(_SHEET + r"(\$?)([A-Za-z]{1,3})(\$?)(\d{1,7}):(\$?)([A-Za-z]{1,3})(\$?)(\d{1,7})")
WHOLE_COLUMNS = re.compile(_SHEET + r"(\$?)([A-Za-z]{1,3}):(\$?)([A-Za-z]{1,3})")
TOTAL_TOKEN = re.compile(TOTALS.pattern + r"|[(){},]", re.IGNORECASE)
LAST_ROW = 1_048_576
LAST_COLUMN = 16_384
MAX_ARGUMENT_CHARS = 200  # a longer argument is no plain range
MAX_TOTAL_COLUMNS = 500_000  # separate stretches of totalled rows kept
MAX_TOTAL_STEPS = 20_000_000  # columns visited while they are gathered
_AMOUNT = r"(?:\d{1,3}(?:[,.' \u00a0\u202f\u2019]\d{3})+(?:[.,]\d+)?|\d+(?:[.,]\d+)?)"
_CURRENCY = r"(?:[$\u20ac\u00a3\u00a5]|CHF|USD|EUR|GBP)"
NUMBER_TEXT = re.compile(rf"\(?[-+\u2212]?\s*{_CURRENCY}?\s*[-+\u2212]?{_AMOUNT}\s*(?:{_CURRENCY}|%)?\)?")


YEAR_TEXT = re.compile(r"19\d\d|20\d\d|2100")

TotalRange = tuple  # sheet or None, first column and row, last column and row, text


def _parsed_ranges(formula: str) -> list[tuple[re.Match[str], bool]]:
    """The ranges a formula totals, as matches of RANGE (True) or WHOLE_COLUMNS (False), in one pass.
    Named ranges, table references, whole rows, single cells and other workbooks are not followed."""
    # Same length as the formula, with the inside of strings and quoted sheet names blanked.
    masked = re.sub(r"\"(?:[^\"]|\"\")*\"|'(?:[^']|'')*'", lambda match: "_" * len(match.group()), formula)
    found: list[tuple[re.Match[str], bool]] = []
    stack: list[tuple[str, list[str], list[int]]] = []  # open brackets: total's name or "", its arguments, where the next starts
    for token in TOTAL_TOKEN.finditer(masked):
        if token.group(1):
            stack.append((token.group(1).upper(), [], [token.end()]))
            continue
        if token.group() in "({":
            stack.append(("", [], [0]))
            continue
        if not stack:
            continue
        name, arguments, start = stack[-1]
        if name:
            long = token.start() - start[0] > MAX_ARGUMENT_CHARS
            arguments.append("" if long else formula[start[0]:token.start()].strip())
            start[0] = token.end()
        if token.group() == ",":
            continue
        stack.pop()
        if name == "SUBTOTAL" and arguments.pop(0) in SUBTOTAL_COUNTS:
            continue
        for argument in arguments:
            cells = RANGE.fullmatch(argument)
            match = cells or WHOLE_COLUMNS.fullmatch(argument)
            if match and "[" not in (match.group(1) or ""):
                found.append((match, bool(cells)))
    return found


def _placed(parsed: tuple[re.Match[str], bool], right: int = 0, down: int = 0) -> TotalRange:
    """One range, moved as Excel moves it when the formula is filled: parts with a $ stay, and the rest
    wraps around at the edge of the sheet."""
    match, cells = parsed
    sheet = match.group(1).replace("''", "'") if match.group(1) else match.group(2)

    def moved(fixed: str, number: int, by: int, last: int) -> int:
        return number if fixed or not by else (number + by - 1) % last + 1

    if cells:
        rows = sorted((moved(match.group(5), int(match.group(6)), down, LAST_ROW),
                       moved(match.group(9), int(match.group(10)), down, LAST_ROW)))
        columns = (match.group(3), match.group(4)), (match.group(7), match.group(8))
    else:
        rows = [1, LAST_ROW]
        columns = (match.group(3), match.group(4)), (match.group(5), match.group(6))
    first, last = sorted(moved(fixed, column_number(letters), right, LAST_COLUMN) for fixed, letters in columns)
    text = match.group()
    if right or down:
        prefix = text[:text.rindex("!") + 1] if "!" in text else ""
        text = (f"{prefix}{column_letters(first)}{rows[0]}:{column_letters(last)}{rows[1]}" if cells
                else f"{prefix}{column_letters(first)}:{column_letters(last)}")
    return sheet, first, rows[0], last, rows[1], text


def totalled_ranges(formula: str) -> list[TotalRange]:
    return [_placed(parsed) for parsed in _parsed_ranges(formula)]


# How a totalled range covers a column. The first filled cell of a range may be its heading: the top cell
# of each column in a range of several rows, or the leftmost cell of a range within one row.
DOWN, ROW_START, WITHIN_ROW = range(3)


class Totals:
    """What the workbook's totals cover, column by column, gathered while the formulas are read."""

    def __init__(self) -> None:
        self.spans: dict[tuple[str, int, int], list[list[int]]] = {}  # (sheet, column, kind) -> [first row, last row]
        self.below: dict[tuple[str, int, int], list[tuple[str, str]]] = {}  # the cell under a range -> (formula, range)
        self.groups: dict[tuple[str, str], tuple[int, int, list[tuple[re.Match[str], bool]]]] = {}
        self.size = self.steps = 0
        self.unread: str | None = None  # the first formula whose totals could not be read

    def add(self, cell: Cell) -> None:
        """Take in one formula. Excel stores a formula that was filled across or down once, in the first cell of
        its group; the others only name the group, so their ranges are worked out from their position."""
        if not cell.formula_text and cell.shared is None:
            return
        position = CELL_REF.fullmatch(cell.ref)
        column, row = (column_number(position.group(1)), int(position.group(2))) if position else (0, 0)
        if cell.formula_text:
            parsed, right, down = _parsed_ranges(cell.formula_text), 0, 0
            if cell.shared is not None:
                self.groups[(cell.sheet, cell.shared)] = (column, row, parsed)
        elif (cell.sheet, cell.shared) in self.groups:
            first_column, first_row, parsed = self.groups[(cell.sheet, cell.shared)]
            right, down = column - first_column, row - first_row
        else:
            self.unread = self.unread or where(cell.sheet, cell.ref)
            return
        for item in parsed:
            sheet, first, top, last, bottom, text = _placed(item, right, down)
            name = (sheet or cell.sheet).casefold()
            self.steps += last - first + 1
            if self.steps > MAX_TOTAL_STEPS or self.size >= MAX_TOTAL_COLUMNS:
                self.unread = self.unread or where(cell.sheet, cell.ref)
                return
            for number in range(first, last + 1):
                kind = DOWN if bottom > top else ROW_START if number == first else WITHIN_ROW
                spans = self.spans.setdefault((name, number, kind), [])
                if spans and self.joined(kind, spans[-1], top, bottom):  # totals mostly come in row order
                    spans[-1] = [min(spans[-1][0], top), max(spans[-1][1], bottom)]
                else:
                    spans.append([top, bottom])
                    self.size += 1
            if first == last and top < bottom < LAST_ROW:
                self.below.setdefault((name, first, bottom + 1), []).append((where(cell.sheet, cell.ref), text))
                self.size += 1

    @staticmethod
    def joined(kind: int, span: list[int], top: int, bottom: int) -> bool:
        """Whether two stretches can be kept as one. Ranges of several rows must overlap: two that only touch
        each have a first cell of their own."""
        gap = 0 if kind == DOWN else 1
        return top <= span[1] + gap and bottom >= span[0] - gap

    def merged(self) -> dict[tuple[str, int, int], tuple[list[int], list[int]]]:
        """The covered rows as sorted, separate stretches: (starts, ends)."""
        result = {}
        for key, spans in self.spans.items():
            separate: list[list[int]] = []
            for top, bottom in sorted(spans):
                if separate and self.joined(key[2], separate[-1], top, bottom):
                    separate[-1][1] = max(separate[-1][1], bottom)
                else:
                    separate.append([top, bottom])
            result[key] = ([top for top, _ in separate], [bottom for _, bottom in separate])
        return result


def check_totals(book: Workbook, totals: Totals, report: Report) -> None:
    """Text that looks like a number inside a totalled range, and a number right below one."""
    covered = totals.merged()
    started: set[tuple[str, int, int]] = set()  # stretches (by sheet, column, first row) whose first filled cell was seen

    def on_cell(cell: Cell) -> None:
        match = CELL_REF.fullmatch(cell.ref)
        if not match or not (cell.value or cell.inline):
            return
        sheet, column, row = cell.sheet.casefold(), column_number(match.group(1)), int(match.group(2))
        found: dict[int, tuple[int, int]] = {}
        for kind in (DOWN, ROW_START, WITHIN_ROW):
            starts, ends = covered.get((sheet, column, kind), ([], []))
            index = bisect.bisect_right(starts, row) - 1
            if index >= 0 and row <= ends[index]:
                found[kind] = (starts[index], ends[index])
        heading = bool(found) and WITHIN_ROW not in found
        if DOWN in found:
            stretch = (sheet, column, found[DOWN][0])
            heading = heading and stretch not in started
            started.add(stretch)
        if found and cell.type in ("s", "str", "inlineStr"):
            value = cell.inline if cell.type == "inlineStr" else (typed_value(cell.type, cell.value, book.shared_strings) or ("s", ""))[1]
            value = value.strip() if len(value) <= 64 else ""
            if not NUMBER_TEXT.fullmatch(value):
                return
            # SUM(B:B) runs over the heading of the column, whatever number it holds.
            if heading and (YEAR_TEXT.fullmatch(value) or found.get(DOWN) == (1, LAST_ROW)):
                report.add("text-number", ADVISORY, where(cell.sheet, cell.ref),
                           lambda: f'"{shown(value, 40)}" is stored as text at the start of a range that a formula totals, so the '
                                   "total leaves it out; that is right for a heading, and wrong for an amount")
            else:
                report.add("text-number", GATING, where(cell.sheet, cell.ref),
                           lambda: f'"{shown(value, 40)}" is stored as text inside a range that a formula totals, '
                                   "so the total leaves it out; store it as a number")
        elif not found and cell.type == "n" and not cell.formula and cell.value:
            for location, text in totals.below.get((sheet, column, row), []):
                if location != where(cell.sheet, cell.ref):
                    report.add("range-stops-early", ADVISORY, location,
                               lambda: f"the range {shown(text)} ends just above {where(cell.sheet, cell.ref)}, which also "
                                       "holds a number; check that the total should leave it out")

    book.cells(on_cell)


# --- Workbook --------------------------------------------------------------------------------------

class Cell:
    __slots__ = ("sheet", "ref", "type", "formula", "formula_text", "value", "shared", "inline")

    def __init__(self, sheet: str, ref: str, cell_type: str, formula: bool, formula_text: str, value: str | None,
                 shared: str | None = None, inline: str = ""):
        self.sheet, self.ref, self.type = sheet, ref, cell_type
        self.formula, self.formula_text, self.value = formula, formula_text, value
        self.shared, self.inline = shared, inline  # the id of its filled group, if any; the text of an inlineStr cell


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


# Formulas outside the cells: conditional formats and data validation, and their newer x14 forms (xm:f).
RULE_FORMULAS = frozenset({"f", "formula", "formula1", "formula2"})


class _SheetTarget:
    """Streams one worksheet and hands each cell on; no tree is built. Any DTD is refused."""

    def __init__(self, sheet: str, on_cell: Callable[[Cell], None], on_rule: Callable[[str, str], None] | None = None) -> None:
        self.sheet, self.on_cell, self.on_rule = sheet, on_cell, on_rule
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
            self.shared, self.inline_parts, self.phonetic = None, [], False
        elif self.in_cell and name == "f":
            self.formula = True
            self.shared = attrib.get("si", "") if attrib.get("t") == "shared" else None
            self.capture = self.formula_parts
        elif self.in_cell and name == "v":
            self.value_parts = []
            self.capture = self.value_parts
        elif self.in_cell and name == "rPh":
            self.phonetic = True
        elif self.in_cell and name == "t" and not self.phonetic:
            self.capture = self.inline_parts
        elif not self.in_cell and self.on_rule and name in RULE_FORMULAS:
            self.rule_parts: list[str] = []
            self.capture = self.rule_parts

    def data(self, text: str) -> None:
        if self.capture is not None:
            self.capture.append(text)

    def end(self, tag: str) -> None:
        name = local(tag)
        if not self.in_cell and self.on_rule and name in RULE_FORMULAS and self.capture is not None:
            self.capture = None
            self.on_rule(self.sheet, "".join(self.rule_parts))
        elif name in ("f", "v", "t"):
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
        main = self.package.main_part()
        if not main:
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
                                    "part": rel[1] if rel and not rel[2] else None})
            elif name == "definedName":
                self.names.append({"name": element.get("name", ""), "local": element.get("localSheetId"),
                                   "text": "".join(element.itertext())})
            elif name == "externalReference":
                self.external_ids.append(_attribute(element.attrib, "id") or "")
        parts = [sheet["part"].casefold() for sheet in self.sheets if sheet["part"]]
        if len(parts) != len(set(parts)):
            raise WorkbookError("refused: two sheets share one part of the package")
        self.sheet_names = {sheet["name"].casefold() for sheet in self.sheets}
        self._shared: list[str] | None = None

    def cells(self, on_cell: Callable[[Cell], None], on_rule: Callable[[str, str], None] | None = None) -> None:
        for sheet in self.sheets:
            if not sheet["part"] or not self.package.has(sheet["part"]):
                raise WorkbookError(f"the sheet {shown(sheet['name'])} has no part in the package")
            parser = ET.XMLParser(target=_SheetTarget(sheet["name"], on_cell, on_rule))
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
            part = self.package.one_part(self.main, "sharedStrings", STRINGS_TYPES)
            if part:
                try:
                    table = self.package.xml(part)
                except WorkbookError as exc:
                    if str(exc).startswith("refused"):
                        raise  # unsafe, not only damaged
                    return self._shared
                for item in table:
                    if local(item.tag) == "si":
                        self._shared.append(_string_text(item))
        return self._shared

    def text_is_missing(self, cell: Cell) -> bool:
        """Whether a cell takes its text from the shared table, and the table does not have it."""
        if cell.type != "s" or not cell.value:
            return False
        index = cell.value.strip()
        return not (index.isdecimal() and len(index) < 10 and int(index) < len(self.shared_strings()))

    def external_parts(self) -> list[tuple[str, str]]:
        """(part, target) for every link to another workbook, referenced or not."""
        parts: dict[str, None] = {}  # in order, each once
        for rid in self.external_ids:
            rel = self.rels.get(rid)
            if rel and not rel[2]:
                parts[rel[1]] = None
        for info in self.package.names.values():
            name = info.filename
            if re.fullmatch(r"xl/externalLinks/[^/]+\.xml", name, re.IGNORECASE):
                parts[name] = None
        found = []
        for part in parts:
            targets = [target for kind, target, external in self.package.relationships(part).values() if external]
            found.append((part, targets[0] if targets else "(target not recorded)"))
        return found


def _string_text(item: ET.Element) -> str:
    """The text of one shared string, without its pronunciation marks (rPh)."""
    parts, waiting = [], [item]
    while waiting:
        node = waiting.pop()
        if local(node.tag) == "rPh":
            continue
        if local(node.tag) == "t":
            parts.append(node.text or "")
        waiting.extend(reversed(node))
    return "".join(parts)


def typed_value(cell_type: str, value: str | None, shared: Callable[[], list[str]]) -> tuple[str, Any] | None:
    if value is None:
        return None
    if cell_type == "e":
        return ("e", value)
    if cell_type == "b":
        return ("b", value.strip() in ("1", "true"))
    if cell_type == "s":
        strings = shared()
        index = int(value) if value.strip().isdecimal() and len(value) < 10 else -1
        return ("s", strings[index]) if 0 <= index < len(strings) else None  # the index is not the text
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


@functools.lru_cache(maxsize=1024)
def _sheet_label(sheet: str) -> str:
    return shown(sheet if PLAIN_SHEET_NAME.fullmatch(sheet) else "'" + sheet.replace("'", "''") + "'")


def where(sheet: str, ref: str) -> str:
    return f"{_sheet_label(sheet)}!{ref}"


# --- Outside content ---------------------------------------------------------------------------------

HYPERLINKS = frozenset({"hyperlink", "hlinkClick", "hlinkHover", "hlinkMouseOver"})
OUTSIDE_TARGET = re.compile(r"\s*(?:[A-Za-z][A-Za-z0-9+.\-]*:|\\\\|//)")


class _UsesTarget:
    """Whether any element but a hyperlink names one of these relationship ids."""

    def __init__(self, ids: set[str]) -> None:
        self.ids, self.loaded = ids, False

    def start(self, tag: str, attrib: dict[str, str]) -> None:
        if local(tag) not in HYPERLINKS and not self.ids.isdisjoint(attrib.values()):
            self.loaded = True

    def doctype(self, name: str, pubid: str, system: str) -> None:
        raise _DoctypeRefused()

    def close(self) -> None:
        return None


def outside_content(package: Package) -> str | None:
    """Why LibreOffice might reach outside the package when it opens this workbook, or None.

    Every .rels part is read entry by entry, not through relationships(): LibreOffice takes the first of two
    entries with one id, loads a linked picture whatever type the entry claims, and accepts any TargetMode
    spelling (all observed). So only an entry that is typed as a hyperlink and used by hyperlinks alone is
    let through.
    """
    for info in list(package.names.values()):
        name = info.filename
        if not name.casefold().endswith(".rels"):
            continue
        folder, base = posixpath.split(name)
        owner = posixpath.join(posixpath.dirname(folder), base[:-len(".rels")])
        hyperlinks = set()
        for item in package.xml(name).iter():
            if local(item.tag) != "Relationship":
                continue
            kind = item.get("Type", "").rpartition("/")[2]
            target = item.get("Target", "")
            if kind in ("connections", "queryTable"):
                return "it has data connections"
            if item.get("TargetMode", "Internal") == "Internal" and not OUTSIDE_TARGET.match(target):
                continue
            if kind != "hyperlink":
                return f"{shown(owner) or 'the package'} loads outside content ({shown(kind, 40)}): {shown(target)}"
            hyperlinks.add(item.get("Id", ""))
        if hyperlinks:
            uses = _UsesTarget(hyperlinks)
            parser = ET.XMLParser(target=uses)
            try:
                parser.feed(package.read(owner) if package.has(owner) else b"")
                parser.close()
            except (_DoctypeRefused, ET.ParseError):
                uses.loaded = True  # not readable, so not known to be harmless
            if uses.loaded:
                return f"{shown(owner)} loads outside content through a link typed as a hyperlink"
    return None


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

    def add(self, code: str, severity: str, location: str, message: str | Callable[[], str]) -> None:
        """`message` may be a function: then text from the file is only prepared for findings that are listed."""
        allowed = severity == GATING and code in self.allow  # still listed, so a reader sees what was accepted
        if allowed:
            severity = ADVISORY
        self.counts[severity] += 1
        self.per_code[code] = self.per_code.get(code, 0) + 1
        if self.per_code[code] <= MAX_LISTED:
            text = message() if callable(message) else message
            self.findings.append({"code": code, "severity": severity, "where": location,
                                  "message": text + " (allowed)" if allowed else text})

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
    outside_part = outside_content(book.package)
    if outside_part:
        blocked.append(outside_part)

    for name in book.names:
        label = shown(name["name"])
        text = name["text"].strip()
        problems = []
        if not text:
            problems.append("it is empty")
        if OUTSIDE.search(without_strings(text)) or is_dde(text):
            blocked.append(f"the defined name {label} reads from outside the file")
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
        if not report.partial and book.text_is_missing(cell):  # one finding for the workbook is enough
            report.add("part-not-read", ADVISORY, location,
                       "the text of this cell is not in the workbook's shared strings, which are missing, damaged or too "
                       "short, so the text of this cell, and maybe of others, was not checked")
            report.partial = True
        if cell.type == "e" or (cell.type != "str" and cell.value in ERROR_VALUES):
            report.add("error-value", GATING, location, f"the stored result is {shown(cell.value or 'an error')}")
        if not cell.formula:
            return
        formulas[(cell.sheet, cell.ref)] = cell
        if cell.value is None or (cell.value == "" and cell.type != "str"):
            report.add("no-cached-value", GATING, location,
                       "the formula has no stored result, so readers that do not recalculate see nothing; "
                       "recalculate and save the workbook (for example with LibreOffice)")
        totals.add(cell)
        text = cell.formula_text
        if not text:
            return  # filled from another cell of its group, which holds the text and is checked there
        if is_dde(text):
            report.add("external-link", GATING, location, lambda: f"the formula is a DDE link to another program: {shown(text)}")
            blocked.append(f"{location} is a DDE link")
            return
        if "#REF!" in without_strings(text).upper():
            report.add("broken-reference", GATING, location, lambda: f"the formula refers to #REF!: {shown(text)}")
            broken_cells.add((cell.sheet, cell.ref))
        for reference in sheet_references(text):
            if "[" in reference:
                report.add("external-link", GATING, location, lambda: f"the formula refers to another workbook: {shown(reference)}")
                blocked.append(f"{location} refers to another workbook")
                continue
            for part in reference.split(":"):
                if part.casefold() not in book.sheet_names:
                    report.add("missing-sheet", GATING, location,
                               lambda: f"the formula refers to the sheet {shown(part)}, which does not exist: {shown(text)}")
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

    def on_rule(sheet: str, text: str) -> None:
        if OUTSIDE.search(without_strings(text)) or is_dde(text):
            blocked.append(f"a conditional format or validation rule on {shown(sheet)} reads from outside the file")

    book.cells(on_cell, on_rule)
    if totals.spans:
        check_totals(book, totals, report)
    if totals.unread:
        report.add("totals-not-read", ADVISORY, totals.unread,
                   "from this formula on, some totals were not checked for amounts stored as text: the workbook totals too "
                   "many ranges, or the formula belongs to a filled group that is not in the file")
        report.partial = True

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


# --- Documents and presentations -----------------------------------------------------------------------

DOCX_DESCRIPTION = (
    "Check a finished Word document (.docx) for unresolved tracked changes, comments, broken cross-references, "
    "placeholder text, TODO markers, and linked files that do not travel with it. Covers the body, headers, "
    "footers, footnotes and endnotes. Exit codes: 0 pass, 1 fail, 2 error, 3 incomplete."
)
PPTX_DESCRIPTION = (
    "Check a finished presentation (.pptx) for comments, placeholder text, TODO markers, and linked media or "
    "files that do not travel with it. Covers the slides and the speaker notes. Empty layout placeholders and "
    "hidden slides are reported as advice. Exit codes: 0 pass, 1 fail, 2 error, 3 incomplete."
)

# Element names from ISO/IEC 29500-4 (wml.xsd, pml.xsd, dml-main.xsd); the second address is the strict form.
NAMESPACES = {
    "http://schemas.openxmlformats.org/wordprocessingml/2006/main": "w",
    "http://purl.oclc.org/ooxml/wordprocessingml/main": "w",
    "http://schemas.openxmlformats.org/drawingml/2006/main": "a",
    "http://purl.oclc.org/ooxml/drawingml/main": "a",
    "http://schemas.openxmlformats.org/presentationml/2006/main": "p",
    "http://purl.oclc.org/ooxml/presentationml/main": "p",
    "http://schemas.openxmlformats.org/markup-compatibility/2006": "mc",
}
# w:tblGridChange is left out: it records no author, and files exported from Google Docs carry it in their
# tables without anyone having tracked a change.
CHANGES = {
    "w:ins": "insertion", "w:del": "deletion", "w:moveFrom": "move", "w:moveTo": "move",
    "w:cellIns": "inserted cell", "w:cellDel": "deleted cell", "w:cellMerge": "merged cell",
    "w:customXmlInsRangeStart": "insertion", "w:customXmlDelRangeStart": "deletion",
    "w:customXmlMoveFromRangeStart": "move", "w:customXmlMoveToRangeStart": "move",
    **{f"w:{name}Change": "formatting change" for name in
       ("rPr", "pPr", "sectPr", "tblPr", "tblPrEx", "tcPr", "trPr", "numbering")},
}
FALSE_VALUES = frozenset({"0", "false", "off"})

# What Word (and LibreOffice) store as the result of a field that no longer resolves. The text follows the
# program's language; these are English, German, French, Spanish and Italian, as Word's own language files have them.
FIELD_ERRORS = re.compile(
    r"Error[!:] (?:Reference source not found|Bookmark not defined|No text of specified style in document"
    r"|Hyperlink reference not valid|Not a valid link|No bookmark name given|Not a valid bookmark self-reference)"
    r"|No table of (?:contents|figures|authorities) entries found"
    r"|Fehler! (?:Verweisquelle konnte nicht gefunden werden|Textmarke nicht definiert"
    r"|Kein Text mit angegebener Formatvorlage im Dokument|Ung\u00fcltiger Eigenverweis auf Textmarke)"
    r"|Erreur ?! (?:Source du renvoi introuvable|Signet non d\u00e9fini|R\u00e9f\u00e9rence de lien hypertexte non valide"
    r"|R\u00e9f\u00e9rence non valide pour un signet)"
    r"|\u00a1Error! (?:No se encuentra el origen de la referencia|Marcador no definido"
    r"|Referencia de hiperv\u00ednculo no v\u00e1lida|No hay texto con el estilo especificado en el documento)"
    r"|Errore\. (?:L.origine riferimento non \u00e8 stata trovata|Il segnalibro non \u00e8 definito"
    r"|Riferimento a collegamento ipertestuale non valido|Nel documento non esiste testo dello stile specificato)", re.IGNORECASE)
# The prompts of PowerPoint, Word and LibreOffice, word for word: "Click to add a user" is an ordinary sentence.
PROMPT = re.compile(
    r"(?:(?:Click|Tap|Click or tap) to add (?:title|subtitle|text|notes|meeting notes|statement|quote)"
    r"|(?:Click|Tap) icon to add (?:picture|online image|chart|table|SmartArt graphic|media|cameo)"
    r"|Click to edit (?:Master (?:title|subtitle) style|Master text styles|statement|quote)"
    r"|Click to edit the (?:title text|outline text|notes) format"
    r"|Double-click to add (?:an Image|a Chart|a Spreadsheet|an Object|an Organization Chart)"
    r"|(?:Click here|Click or tap here) to enter text|(?:Click here|Click or tap) to enter a date)\.?", re.IGNORECASE)
LOREM = re.compile(r"\blorem ipsum\b", re.IGNORECASE)
MARKER = re.compile(r"(?<![\w/.#-])(TODO|TBD|TBC|FIXME|TKTK)(?![\w/-])")
FIELD_TOKEN = re.compile(r'"[^"]*"|\S+')
WEB_SCHEME = re.compile(r"([A-Za-z][A-Za-z0-9+.\-]+):")  # two characters or more, so C:\ is no scheme
LOCAL_HOST = re.compile(r"https?://(?:[^/@]*@)?(?:localhost|127\.\d+\.\d+\.\d+|0\.0\.0\.0|\[::1\])(?::\d+)?(?:[/?#]|$)", re.IGNORECASE)


def qname(tag: str) -> str:
    """`w:ins` for either form of the WordprocessingML namespace; "" for a namespace not listed."""
    space, _, name = tag.rpartition("}")
    prefix = NAMESPACES.get(space[1:])
    return f"{prefix}:{name}" if prefix else ""


def walk(root: ET.Element) -> Iterator[tuple[bool, str, ET.Element]]:
    """(entering, name, element) in document order, without recursion. mc:Fallback repeats what the
    preferred branch holds for older programs, so it is left out."""
    stack = [(root, iter(root))]
    yield True, qname(root.tag), root
    while stack:
        element, children = stack[-1]
        child = next(children, None)
        if child is None:
            stack.pop()
            yield False, qname(element.tag), element
        elif qname(child.tag) != "mc:Fallback":
            stack.append((child, iter(child)))
            yield True, qname(child.tag), child


def switched_on(element: ET.Element | None) -> bool:
    """An on/off element: present means on, unless its val says otherwise."""
    if element is None:
        return False
    return (_attribute(element.attrib, "val") or "true").lower() not in FALSE_VALUES


def child(element: ET.Element, name: str) -> ET.Element | None:
    return next((item for item in element if qname(item.tag) == name), None)


def quoted(text: str) -> str:
    return '"' + shown(" ".join(_redact(text).split()), 80) + '"'


def leaves_the_file_behind(target: str) -> bool:
    """Whether a link target only works on the machine or share where the file was made."""
    target = target.strip()
    if not target or target.startswith("#"):
        return False
    scheme = WEB_SCHEME.match(target)
    if not scheme:
        return True  # C:\..., \\server\..., or a path relative to the file
    return scheme.group(1).lower() == "file" or bool(LOCAL_HOST.match(target))


def check_text(report: Report, location: str, text: str) -> None:
    """Placeholder text and markers in one paragraph."""
    text = " ".join(text.split())
    if LOREM.search(text) or PROMPT.fullmatch(text):
        report.add("placeholder-text", GATING, location, lambda: f"placeholder text was left in: {quoted(text)}")
    in_capitals = MARKER.sub("", text).isupper()
    for match in MARKER.finditer(text):
        if match.group() == "TODO" and in_capitals and text[match.end():match.end() + 1] != ":":
            continue  # a line in capitals: TODO is Spanish and Portuguese for "all"
        report.add("todo-marker", GATING, location,
                   lambda: f"the marker {match.group()} was left in: {quoted(_around(text, match.group()))}")
        break


def _around(text: str, marker: str) -> str:
    """The words around a marker, cut from text that is already redacted."""
    text = " ".join(_redact(text).split())
    found = next((match for match in MARKER.finditer(text) if match.group() == marker), None)
    return text[max(0, found.start() - 30):found.end() + 40] if found else text


def comment_text(comment: ET.Element) -> str:
    """Runs are joined as they stand, since Word splits words over several; paragraphs get a space."""
    parts = []
    for item in comment.iter():
        name = local(item.tag)
        if name == "p":
            parts.append(" ")
        elif name in ("t", "text"):
            parts.append(item.text or "")
    return "".join(parts)


def add_comment(report: Report, location: str, text: str, resolved: bool) -> None:
    if resolved:
        report.add("resolved-comment", ADVISORY, location, lambda: f"a resolved comment is still in the file: {quoted(text)}")
    else:
        report.add("comment", GATING, location, lambda: f"a comment was left in: {quoted(text)}")


def check_links(package: Package, report: Report, place: Callable[[str], str]) -> None:
    """Every relationship that points outside the file. One that its part no longer uses is skipped."""
    seen = set()
    for info in list(package.names.values()):
        folder, base = posixpath.split(info.filename)
        if posixpath.basename(folder) != "_rels" or not base.endswith(".rels"):
            continue
        owner = posixpath.join(posixpath.dirname(folder), base[:-len(".rels")])
        rels = package.relationships(owner)
        outside = {rid: (kind.rpartition("/")[2], target) for rid, (kind, target, external) in rels.items() if external}
        if not outside:
            continue
        uses: dict[str, list[ET.Element]] = {}
        if owner and package.has(owner):
            for element in package.xml(owner).iter():
                for value in element.attrib.values():
                    if value in outside:
                        uses.setdefault(value, []).append(element)
        for rid, (kind, target) in outside.items():
            if owner and rid not in uses:
                continue
            elements = uses.get(rid, [])
            if any(local(element.tag) in ("blip", "imagedata") for element in elements):
                kind = "image"  # a picture is loaded whatever type the entry claims
            stored = bool(elements) and all(_stored_copy(element, rels) for element in elements)
            finding = _link_finding(kind, target, stored)
            if finding and (owner, finding[0], target) not in seen:
                seen.add((owner, finding[0], target))
                report.add(finding[0], finding[1], place(owner), lambda: f"{finding[2]}: {shown(target)}")


def _stored_copy(element: ET.Element, rels: dict[str, tuple[str, str, bool]]) -> bool:
    """Whether an element that names an outside picture also names one inside the file: r:embed beside
    r:link in a drawing, r:id beside r:href in the older VML."""
    return any(key.startswith("{") and local(key) in ("embed", "id") and value in rels and not rels[value][2]
               for key, value in element.attrib.items())


def _link_finding(kind: str, target: str, stored: bool) -> tuple[str, str, str] | None:
    local_only = leaves_the_file_behind(target)
    if kind == "hyperlink":
        if not local_only:
            return None
        if re.match(r"www\.|[\w-]+(?:\.[\w-]+)*\.[A-Za-z]{2,}/", target):
            return "local-link", GATING, "the link has no https://, so it is read as a file beside this one"
        return "local-link", GATING, "the link opens a file or address on the author's machine or share"
    if kind == "attachedTemplate":
        # Word writes a share as file:///\\server\...; file:/// before anything else is a local path.
        plain = target.lower().removeprefix("file:///")
        if plain.startswith(("http:", "https:", "\\\\", "file://")) or target.startswith("//"):
            return "attached-template", GATING, "opening the document loads a template from another machine"
        return "attached-template", ADVISORY, "the document names a template on the author's machine; it opens without it"
    if kind in ("image", "video", "audio", "media"):
        if stored:
            return "linked-media", ADVISORY, f"the {kind} is linked, and a copy is stored in the file"
        if kind == "video" and not local_only:
            return "linked-media", ADVISORY, "the video plays from the web, so it needs a connection"
        return "linked-media", GATING, f"the {kind} is linked, not stored in the file"
    return "linked-content", GATING, f"the file links to outside content ({shown(kind, 40)}), which does not travel with it"


def related(rels: dict[str, tuple[str, str, bool]], *kinds: str) -> list[tuple[str, str]]:
    """(kind, part) of the relationships of these kinds that point inside the package, each once."""
    return list(dict.fromkeys((kind.rpartition("/")[2], target) for kind, target, external in rels.values()
                              if not external and kind.rpartition("/")[2] in kinds))


def readable(package: Package, report: Report, rels: dict[str, tuple[str, str, bool]], *kinds: str,
             location: str = "") -> Iterator[tuple[str, str]]:
    """The related parts that are in the package. One that is named but not there was not checked, so no pass."""
    for kind, part in related(rels, *kinds):
        if package.has(part):
            yield kind, part
        else:
            report.add("part-not-read", ADVISORY, location or shown(part),
                       f"the file names a part ({shown(kind, 40)}: {shown(part)}) that is not in it, so its text was not checked")
            report.partial = True


class _Fields:
    """Word's cross-references: which bookmarks exist, and which fields ask for one."""

    def __init__(self) -> None:
        self.bookmarks: set[str] = set()
        self.wanted: list[tuple[str, str, str]] = []  # (location, field, bookmark)

    def add(self, instruction: str, location: str, report: Report) -> None:
        tokens = FIELD_TOKEN.findall(instruction)
        name = tokens[0].upper() if tokens else ""
        argument = tokens[1].strip('"') if len(tokens) > 1 and not tokens[1].startswith("\\") else ""
        if name in ("REF", "PAGEREF", "NOTEREF") and argument:
            self.wanted.append((location, name, argument))
        elif name in ("SET", "ASK") and argument:
            self.bookmarks.add(argument.casefold())
        elif name in ("DDE", "DDEAUTO"):
            report.add("linked-content", GATING, location, lambda: f"the field starts another program when it updates: {quoted(instruction)}")
        elif name in ("LINK", "INCLUDETEXT", "INCLUDEPICTURE"):
            report.add("linked-field", ADVISORY, location,
                       lambda: f"the field reads another file when it updates; its last result is stored: {quoted(instruction)}")


def _check_story(package: Package, part: str, report: Report, fields: _Fields) -> None:
    """One text part of a Word document: the body, a header, a footer, or the notes."""
    number = 0
    label = shown(part)
    paragraphs: list[tuple[str, list[str], list[bool]]] = []  # open ones; a text box nests them
    open_fields: list[list[str]] = []
    prompts = 0  # open content controls that still show their prompt
    changes: Counter[str] = Counter()

    def flush_changes(location: str, text: str) -> None:
        if changes:
            listed = ", ".join(f"{count} {name}{'s' if count > 1 else ''}" for name, count in changes.items())
            report.add("tracked-change", GATING, location, lambda: f"tracked changes were not accepted or rejected ({listed})"
                       + (f" in {quoted(text)}" if text.strip() else ""))
            changes.clear()

    for entering, name, element in walk(package.xml(part)):
        here = paragraphs[-1][0] if paragraphs else label
        if entering:
            if name == "w:p":
                number += 1
                paragraphs.append((f"{label} paragraph {number}", [], [prompts > 0]))
            elif name == "w:t" and paragraphs:
                paragraphs[-1][1].append(element.text or "")
            elif name in ("w:tab", "w:br", "w:cr") and paragraphs:
                paragraphs[-1][1].append(" ")
            elif name in CHANGES:
                changes[CHANGES[name]] += 1
            elif name == "w:bookmarkStart":
                fields.bookmarks.add((_attribute(element.attrib, "name") or "").casefold())
            elif name == "w:fldSimple":
                fields.add(_attribute(element.attrib, "instr") or "", here, report)
            elif name == "w:fldChar":
                kind = _attribute(element.attrib, "fldCharType")
                if kind == "begin":
                    open_fields.append([])
                elif kind == "end" and open_fields:
                    fields.add("".join(open_fields.pop()), here, report)
            elif name == "w:instrText" and open_fields:
                open_fields[-1].append(element.text or "")
            elif name == "w:sdt" and _shows_prompt(element):
                prompts += 1
                if paragraphs:
                    paragraphs[-1][2][0] = True
        elif name == "w:sdt" and _shows_prompt(element):
            prompts -= 1
        elif name == "w:p":
            location, parts, unfilled = paragraphs.pop()
            text = " ".join("".join(parts).split())
            flush_changes(location, text)
            if FIELD_ERRORS.search(text):
                report.add("broken-reference", GATING, location, lambda: f"a reference shows an error: {quoted(text)}")
            if unfilled[0] and text:
                report.add("placeholder-text", GATING, location, lambda: f"a content control still shows its prompt: {quoted(text)}")
            else:
                check_text(report, location, text)
    flush_changes(label, "")


def _shows_prompt(control: ET.Element) -> bool:
    properties = child(control, "w:sdtPr")
    return properties is not None and switched_on(child(properties, "w:showingPlcHdr"))


def _check_drawn_text(package: Package, part: str, report: Report, location: str) -> None:
    """The text of a SmartArt diagram."""
    parts: list[str] = []
    for entering, name, element in walk(package.xml(part)):
        if name == "a:p":
            if not entering:
                check_text(report, location, "".join(parts))
            parts = []
        elif entering and name == "a:t":
            parts.append(element.text or "")


def _check_docx(package: Package, main: str, report: Report) -> None:
    rels = package.relationships(main)
    fields = _Fields()
    stories = [main] + [part for _, part in readable(package, report, rels, "header", "footer", "footnotes", "endnotes")]
    for part in dict.fromkeys(stories):  # a header may serve several sections
        _check_story(package, part, report, fields)
    for location, name, bookmark in fields.wanted:
        if bookmark.casefold() not in fields.bookmarks:
            report.add("broken-reference", GATING, location,
                       lambda: f"the {name} field points to the bookmark {shown(bookmark)}, which does not exist; "
                               "it shows an error when the fields are updated")
    for _, part in readable(package, report, rels, "diagramData"):
        _check_drawn_text(package, part, report, shown(part))

    done: dict[str, bool] = {}
    parents: dict[str, str] = {}
    extended = package.one_part(main, "commentsExtended", RESOLVED_TYPES)
    if extended:
        for element in package.xml(extended).iter():
            if local(element.tag) == "commentEx":
                paragraph = _attribute(element.attrib, "paraId") or ""
                done[paragraph] = (_attribute(element.attrib, "done") or "0").lower() not in FALSE_VALUES
                parents[paragraph] = _attribute(element.attrib, "paraIdParent") or ""
    for _, part in readable(package, report, rels, "comments"):
        for element in package.xml(part):
            if qname(element.tag) != "w:comment":
                continue
            # The extension names a comment by the id of its last paragraph; a reply follows its parent.
            ids = [_attribute(item.attrib, "paraId") or "" for item in element.iter() if qname(item.tag) == "w:p"]
            last = ids[-1] if ids else ""
            add_comment(report, shown(part), comment_text(element), done.get(last, False) or done.get(parents.get(last, ""), False))
    check_links(package, report, shown)


# Placeholders that a layout expects someone to fill. Date, footer, header and slide number are left out.
FILLABLE = {"title": "title", "ctrTitle": "title", "subTitle": "subtitle", "body": "text", "obj": "content",
            "chart": "chart", "tbl": "table", "clipArt": "picture", "dgm": "diagram", "media": "media", "pic": "picture"}


def _check_slide(package: Package, part: str, report: Report, slide: str, *, notes: bool = False) -> None:
    paragraph: list[str] = []
    placeholder, filled = "", False  # of the shape being read
    for entering, name, element in walk(package.xml(part)):
        if name == "p:sp":
            if not entering and not filled and not notes and placeholder in FILLABLE:
                report.add("empty-placeholder", ADVISORY, slide,
                           f"the {FILLABLE[placeholder]} placeholder is empty, so the layout's prompt shows when the file is "
                           "edited; fill it or delete it")
            placeholder, filled = "", False
        elif entering and name == "p:ph":
            placeholder = element.get("type", "obj")
        elif entering and name == "a:blip":
            filled = True
        elif name == "a:p":
            if not entering:
                text = "".join(paragraph)
                filled = filled or bool(text.strip())
                check_text(report, slide, text)
            paragraph = []
        elif entering and name == "a:t":
            paragraph.append(element.text or "")
        elif entering and name == "a:br":
            paragraph.append(" ")


def _check_pptx(package: Package, main: str, report: Report) -> None:
    rels = package.relationships(main)
    places: dict[str, str] = {}
    read: set[str] = set()  # notes, comments and diagrams already checked, for an earlier slide
    order = [_attribute(element.attrib, "id") or "" for element in package.xml(main).iter() if qname(element.tag) == "p:sldId"]
    for number, rid in enumerate(order, start=1):
        kind, part, external = rels.get(rid, ("", "", True))
        if external or not package.has(part):
            raise WorkbookError(f"slide {number} has no part in the package")
        if part in places:
            continue  # the slide list names it twice
        slide = f"slide {number}"
        places[part] = slide
        if (package.xml(part).get("show") or "1").lower() in FALSE_VALUES:
            report.add("hidden-slide", ADVISORY, slide, "the slide is hidden in the show, but it is in the file")
        _check_slide(package, part, report, slide)
        for kind, target in readable(package, report, package.relationships(part), "notesSlide", "comments", "diagramData",
                                     location=slide):
            if target in read:
                continue
            read.add(target)
            if kind == "notesSlide":
                places[target] = f"{slide} notes"
                _check_slide(package, target, report, f"{slide} notes", notes=True)
            elif kind == "diagramData":
                _check_drawn_text(package, target, report, slide)
            else:
                # p:cm (ISO/IEC 29500) or p188:cm (MS-PPTX 2018/8, with a status and replies inside)
                for comment in (item for item in package.xml(target) if local(item.tag) == "cm"):
                    add_comment(report, slide, comment_text(comment), comment.get("status") in ("resolved", "closed"))
    check_links(package, report, lambda part: places.get(part, shown(part) or "the package"))


DOCUMENTS = {"docx": ("document", _check_docx), "pptx": ("presentation", _check_pptx)}


def check_document(path: Path, kind: str, *, allow: frozenset[str] = frozenset()) -> dict[str, Any]:
    """Check one document or presentation and return its report. Never raises for a bad file."""
    def run(path: Path, data: bytes) -> dict[str, Any]:
        root, check = DOCUMENTS[kind]
        package = Package(data, kind)
        main = package.main_part()
        if not main or qname(package.xml(main).tag) != f"{'w' if kind == 'docx' else 'p'}:{root}":
            raise WorkbookError(f"not {ARTICLE[kind]} .{kind} file (no {root} part)")
        report = Report(path, allow)
        check(package, main, report)
        result = report.finish(0)
        del result["recalculation"]
        return result
    return _guarded(path, run, {})


# --- LibreOffice ------------------------------------------------------------------------------------

# Left to choose, LibreOffice looks at the content, and may open a web page or a Word document that this check
# never looked at. The name is LibreOffice's own for .xlsx, .xlsm and .xltx.
IMPORT_FILTER = "--infilter=Calc MS Excel 2007 XML"
SANDBOX = "/usr/bin/sandbox-exec"
NO_NETWORK = "(version 1)(allow default)(deny network* (remote ip))(deny network* (local ip))"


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
                   f"-env:UserInstallation={profile.as_uri()}", IMPORT_FILTER, "--convert-to", "xlsx", "--outdir", str(out), str(source)]
        # The last layer, where it costs nothing: macOS can take the network away from one program. When the
        # sandbox cannot start (inside another sandbox, for example), LibreOffice runs without it.
        sandboxed = sys.platform == "darwin" and os.access(SANDBOX, os.X_OK)
        try:
            code, output = _run([SANDBOX, "-p", NO_NETWORK, *command] if sandboxed else command, timeout, root)
            if sandboxed and code and "sandbox-exec:" in output:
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
        name = shown(redact(report["path"]), 200)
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
    with redacting(redact):
        return _run_args(args, redact, kind)


def _run_args(args: argparse.Namespace, redact: Callable[[str], str], kind: str) -> int:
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
    else:
        reports = [check_document(path, kind, allow=allow) for path in paths]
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
    "docx": ("tracked-change", "comment", "broken-reference", "placeholder-text", "todo-marker", "linked-media",
             "linked-content", "local-link", "attached-template"),
    "pptx": ("comment", "placeholder-text", "todo-marker", "linked-media", "linked-content",
             "local-link"),
}

# The coverage-map category of each kind this module registers: `agentsmith verify discover` reads it.
# The findings are about the file's own structure and stored content, as those of `check schema` are.
CHECK_CATEGORIES = {"xlsx": "lint_static_analysis", "docx": "lint_static_analysis", "pptx": "lint_static_analysis"}
KIND_HELP = {
    "xlsx": ("check a spreadsheet for errors, stale formulas and broken links", DESCRIPTION),
    "docx": ("check a finished document for tracked changes, comments, broken references and placeholders",
             DOCX_DESCRIPTION),
    "pptx": ("check a finished presentation for comments, placeholders and links that do not travel",
             PPTX_DESCRIPTION),
}


def register(kinds: Any, *, redact: Callable[[str], str] = _identity) -> None:
    """Add the `xlsx`, `docx` and `pptx` kinds to the subparsers of `agentsmith check`, which dispatches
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
