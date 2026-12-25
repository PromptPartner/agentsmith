"""Spreadsheet checks for a workbook an agent produced (standard library only).

Reads an .xlsx package with zipfile and ElementTree. Gating findings fail the check; advisory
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
ZIP_MAGIC = b"PK\x03\x04"
CFB_MAGIC = bytes.fromhex("d0cf11e0a1b11ae1")  # password-protected .xlsx and legacy .xls

ERROR_VALUES = frozenset({"#REF!", "#DIV/0!", "#VALUE!", "#NAME?", "#N/A", "#NUM!", "#NULL!", "#SPILL!", "#CALC!"})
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
    """The file cannot be checked: unreadable, damaged, or refused as hostile."""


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

    def __init__(self, data: bytes) -> None:
        if data[:8] == CFB_MAGIC:
            raise WorkbookError("this is a password-protected or legacy .xls file; save it as .xlsx without a password")
        if data[:4] != ZIP_MAGIC:
            # A ZIP archive is read from its end, so another format, such as a web page, can stand before it.
            raise WorkbookError("not an .xlsx file (it does not start as a ZIP archive)")
        try:
            self.zip = zipfile.ZipFile(io.BytesIO(data))
            infos = self.zip.infolist()
        except (zipfile.BadZipFile, zipfile.LargeZipFile, ValueError, OSError, EOFError):
            raise WorkbookError("not an .xlsx file (it is not a ZIP archive)") from None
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


def is_dde(formula: str) -> bool:
    """Excel's DDE syntax `program|topic!item` starts another program when the workbook updates."""
    return "|" in without_strings(formula)


# --- Workbook --------------------------------------------------------------------------------------

class Cell:
    __slots__ = ("sheet", "ref", "type", "formula", "formula_text", "value")

    def __init__(self, sheet: str, ref: str, cell_type: str, formula: bool, formula_text: str, value: str | None):
        self.sheet, self.ref, self.type = sheet, ref, cell_type
        self.formula, self.formula_text, self.value = formula, formula_text, value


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
        elif self.in_cell and name == "f":
            self.formula = True
            self.capture = self.formula_parts
        elif self.in_cell and name == "v":
            self.value_parts = []
            self.capture = self.value_parts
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
        elif name in ("f", "v"):
            self.capture = None
        elif name == "c" and self.in_cell:
            self.in_cell = False
            value = None if self.value_parts is None else "".join(self.value_parts)
            self.on_cell(Cell(self.sheet, f"{column_letters(self.column)}{self.row}", self.cell_type,
                              self.formula, "".join(self.formula_parts), value))

    def doctype(self, name: str, pubid: str, system: str) -> None:
        raise _DoctypeRefused()

    def close(self) -> None:
        return None


MAIN_PART_TYPES = frozenset({  # ISO/IEC 29500, the transitional and the strict form
    "http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument",
    "http://purl.oclc.org/ooxml/officeDocument/relationships/officeDocument",
})


class Workbook:
    def __init__(self, data: bytes) -> None:
        self.package = Package(data)
        main = self._main_part()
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

    def _main_part(self) -> str:
        """The one part the package names as its document. Every entry is counted, also one with a made-up type or
        a repeated id: another program might follow the entry this check would leave out."""
        if self.package.has("_rels/.rels"):
            kinds = [item.get("Type", "") for item in self.package.xml("_rels/.rels").iter() if local(item.tag) == "Relationship"]
            kinds = [kind for kind in kinds if kind.strip().casefold().endswith("/officedocument")]
            if len(kinds) > 1:
                raise WorkbookError("refused: the package names more than one main part")
            if kinds and kinds[0] in MAIN_PART_TYPES:
                for kind, target, external in self.package.relationships("").values():
                    if kind == kinds[0] and not external and self.package.has(target):
                        return target
        raise WorkbookError("not an .xlsx file (no workbook part)")

    def cells(self, on_cell: Callable[[Cell], None], on_rule: Callable[[str, str], None] | None = None) -> None:
        for sheet in self.sheets:
            if sheet["kind"] != "worksheet":
                continue  # chart and dialog sheets hold no cells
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
    def __init__(self, path: Path) -> None:
        self.path = path
        self.findings: list[dict[str, str]] = []
        self.counts = {GATING: 0, ADVISORY: 0}
        self.per_code: dict[str, int] = {}
        self.recalculation = {"status": "not-needed", "detail": ""}
        self.partial = False

    def add(self, code: str, severity: str, location: str, message: str) -> None:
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


def check_file(path: Path, *, soffice: list[str] | None = None, timeout: int = DEFAULT_TIMEOUT) -> dict[str, Any]:
    """Check one workbook and return its report. Never raises for a bad file: that is an error result."""
    path = Path(path)
    try:
        return _check(path, read_input(path), soffice, timeout)
    except WorkbookError as exc:
        message = str(exc)
    except Exception as exc:  # a hostile file must never crash its way to a pass
        message = f"could not check the file: {type(exc).__name__}: {shown(str(exc))}"
    return {"path": str(path), "result": "error", "error": message, "recalculation": {"status": "not-run", "detail": ""},
            "counts": {GATING: 0, ADVISORY: 0}, "findings": [], "omitted": {}}


def _check(path: Path, data: bytes, soffice: list[str] | None, timeout: int) -> dict[str, Any]:
    book = Workbook(data)
    report = Report(path)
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

    def on_rule(sheet: str, text: str) -> None:
        if OUTSIDE.search(without_strings(text)) or is_dde(text):
            blocked.append(f"a conditional format or validation rule on {shown(sheet)} reads from outside the file")

    book.cells(on_cell, on_rule)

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


def _identity(text: str) -> str:
    return text


def _for_output(report: dict[str, Any], redact: Callable[[str], str]) -> dict[str, Any]:
    """A copy with every string from the file passed through `redact`, plus `passed` and `complete`
    in the shape the other `agentsmith check` kinds use."""
    return {**report, "path": redact(report["path"]), "error": None if report["error"] is None else redact(report["error"]),
            "passed": report["result"] == "pass", "complete": report["result"] in ("pass", "fail"),
            "recalculation": {**report["recalculation"], "detail": redact(report["recalculation"]["detail"])},
            "findings": [{**finding, "where": redact(finding["where"]), "message": redact(finding["message"])}
                         for finding in report["findings"]]}


def to_json(reports: list[dict[str, Any]], redact: Callable[[str], str] = _identity) -> str:
    files = [_for_output(report, redact) for report in reports]
    result = overall(reports)
    return json.dumps({"schema_version": SCHEMA_VERSION, "check": "xlsx", "result": result,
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
        recalculation = report["recalculation"]
        detail = f": {recalculation['detail']}" if recalculation["detail"] else ""
        lines.append(f"  recalculation {recalculation['status']}{detail}")
    return redact("\n".join(lines) + "\n")


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("files", nargs="+", metavar="FILE", help="workbook to check (.xlsx or .xlsm)")
    parser.add_argument("--json", action="store_true", help="schema-versioned report")
    parser.add_argument("--soffice", metavar="PATH",
                        help="LibreOffice program to recalculate with (default: PATH, then the usual install folders)")
    parser.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT, metavar="SECONDS",
                        help=f"how long LibreOffice may take per file (default {DEFAULT_TIMEOUT})")


def run_args(args: argparse.Namespace, *, redact: Callable[[str], str] = _identity) -> int:
    """Run the check for parsed arguments. `redact` sees every string printed (agentsmith passes its
    secret redactor; run as a script, nothing is redacted)."""
    soffice = None
    if args.soffice:
        program = Path(args.soffice).expanduser()
        if not program.is_file():
            print(redact(f"[error] --soffice: no such program: {shown(str(program))}"), file=sys.stderr)
            return RESULT_EXIT["error"]
        soffice = [str(program)]
    reports = [check_file(Path(name).expanduser(), soffice=soffice, timeout=max(1, args.timeout)) for name in args.files]
    text = to_json(reports, redact) if args.json else render_text(reports, redact)
    stream = getattr(sys.stdout, "buffer", None)
    if stream is None:
        sys.stdout.write(text)
    else:
        # Bytes, so Windows does not turn newlines into CRLF; text follows the console encoding.
        sys.stdout.flush()
        stream.write(text.encode("ascii") if args.json else text.encode(sys.stdout.encoding or "utf-8", "backslashreplace"))
        stream.flush()
    return exit_code(reports)


# The coverage-map category of each kind this module registers: `agentsmith verify discover` reads it.
# The xlsx findings are about the file's own structure and stored values, as `check schema` is.
CHECK_CATEGORIES = {"xlsx": "lint_static_analysis"}


def register(kinds: Any, *, redact: Callable[[str], str] = _identity) -> argparse.ArgumentParser:
    """Add the `xlsx` kind to the subparsers of `agentsmith check`, which dispatches with
    `args.check_handler(args)`. `redact` is applied to everything the check prints."""
    parser = kinds.add_parser("xlsx", help="check a spreadsheet for errors, stale formulas and broken links",
                              description=DESCRIPTION)
    add_arguments(parser)
    parser.set_defaults(check_handler=lambda args: run_args(args, redact=redact))
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="office_checks.py", description=DESCRIPTION)
    add_arguments(parser)
    return run_args(parser.parse_args(argv))


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    raise SystemExit(main())
