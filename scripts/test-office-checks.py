#!/usr/bin/env python3
"""Spreadsheet checks: error values, stale formulas, missing sheets, broken names and external links
fail the check; hidden sheets and volatile functions are advisory; hostile archives are refused; and a
workbook with formulas is "incomplete", never a pass, until LibreOffice has recalculated a copy.

Every workbook is built here at run time with zipfile. LibreOffice is faked by a small Python script
that records how it was called; one test uses the real LibreOffice when it is installed."""

from __future__ import annotations

import _fixture_git  # first: keeps every Git fixture out of an inherited repository
_fixture_git.isolate()
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import warnings
import zipfile

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True
import office_checks  # noqa: E402

MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
WORKSHEET = REL_NS + "/worksheet"
EXTERNAL = REL_NS + "/externalLink"
A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
OUTSIDE = ' TargetMode="External"'
CONTENT_TYPES = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    '<Default Extension="xml" ContentType="application/xml"/>'
    '<Override PartName="/xl/workbook.xml" '
    'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/></Types>')
PACKAGE_RELS = (
    f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<Relationships xmlns="{PKG_REL_NS}">'
    f'<Relationship Id="rId1" Type="{REL_NS}/officeDocument" Target="xl/workbook.xml"/></Relationships>')


def rels(entries: list[tuple[str, str, str, str]]) -> str:
    body = "".join(f'<Relationship Id="{rid}" Type="{kind}" Target="{target}"{mode}/>'
                   for rid, kind, target, mode in entries)
    return f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<Relationships xmlns="{PKG_REL_NS}">{body}</Relationships>'


def sheet_xml(cells: str) -> str:
    rows = cells if cells.lstrip().startswith("<row") else f'<row r="1">{cells}</row>'
    return (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
            f'<worksheet xmlns="{MAIN_NS}"><sheetData>{rows}</sheetData></worksheet>')


def build(path: Path, sheets: list[tuple[str, str] | tuple[str, str, str]], *, names: str = "",
          external_targets: tuple[str, ...] = (), extra: dict[str, bytes | str] | None = None,
          workbook_xml: str | None = None) -> Path:
    """A minimal workbook: one part per sheet, optional defined names and external links."""
    workbook_rels = []
    sheet_entries = []
    parts: dict[str, bytes | str] = {"[Content_Types].xml": CONTENT_TYPES, "_rels/.rels": PACKAGE_RELS}
    for index, sheet in enumerate(sheets, start=1):
        name, cells = sheet[0], sheet[1]
        state = f' state="{sheet[2]}"' if len(sheet) > 2 else ""
        sheet_entries.append(f'<sheet name="{name}" sheetId="{index}"{state} r:id="rId{index}"/>')
        workbook_rels.append((f"rId{index}", WORKSHEET, f"worksheets/sheet{index}.xml", ""))
        parts[f"xl/worksheets/sheet{index}.xml"] = sheet_xml(cells)
    references = []
    for number, target in enumerate(external_targets, start=1):
        rid = f"rIdX{number}"
        references.append(f'<externalReference r:id="{rid}"/>')
        workbook_rels.append((rid, EXTERNAL, f"externalLinks/externalLink{number}.xml", ""))
        parts[f"xl/externalLinks/externalLink{number}.xml"] = (
            f'<externalLink xmlns="{MAIN_NS}" xmlns:r="{REL_NS}"><externalBook r:id="rId1"/></externalLink>')
        parts[f"xl/externalLinks/_rels/externalLink{number}.xml.rels"] = rels(
            [("rId1", REL_NS + "/externalLinkPath", target, ' TargetMode="External"')])
    external = f"<externalReferences>{''.join(references)}</externalReferences>" if references else ""
    defined = f"<definedNames>{names}</definedNames>" if names else ""
    parts["xl/workbook.xml"] = workbook_xml or (
        f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        f'<workbook xmlns="{MAIN_NS}" xmlns:r="{REL_NS}"><sheets>{"".join(sheet_entries)}</sheets>'
        f'{external}{defined}</workbook>')
    parts["xl/_rels/workbook.xml.rels"] = rels(workbook_rels)
    parts.update(extra or {})
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in parts.items():
            archive.writestr(name, data)
    return path


FAKE_SOFFICE = r'''
import hashlib, json, shutil, sys
from pathlib import Path
from urllib.parse import unquote, urlparse
from urllib.request import url2pathname
here = Path(__file__).resolve().parent
config = json.loads((here / "config.json").read_text(encoding="utf-8"))
args = sys.argv[1:]
outdir = Path(args[args.index("--outdir") + 1])
source = Path(args[-1])
uri = next(arg for arg in args if arg.startswith("-env:UserInstallation=")).split("=", 1)[1]
profile = Path(url2pathname(unquote(urlparse(uri).path)))
settings = profile / "user" / "registrymodifications.xcu"
calls = here / "calls.json"
recorded = json.loads(calls.read_text(encoding="utf-8")) if calls.exists() else []
recorded.append({"args": args, "source": str(source), "outdir": str(outdir),
                 "source_sha": hashlib.sha256(source.read_bytes()).hexdigest(),
                 "settings": settings.read_text(encoding="utf-8") if settings.exists() else None})
calls.write_text(json.dumps(recorded), encoding="utf-8")
if config.get("exit"):
    print("fake LibreOffice failed", file=sys.stderr)
    raise SystemExit(config["exit"])
if config.get("output"):
    shutil.copyfile(config["output"], outdir / (source.stem + ".xlsx"))
elif config.get("identity"):
    shutil.copyfile(source, outdir / (source.stem + ".xlsx"))
'''


class Base(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory(prefix="agentsmith office ")
        self.addCleanup(temporary.cleanup)
        self.tmp = Path(temporary.name)
        self.fake_dir = self.tmp / "fake"
        self.fake_dir.mkdir()
        (self.fake_dir / "soffice_fake.py").write_text(FAKE_SOFFICE, encoding="utf-8")
        self.fake(identity=True)

    def fake(self, **config: object) -> list[str]:
        (self.fake_dir / "config.json").write_text(json.dumps(config), encoding="utf-8")
        return [sys.executable, str(self.fake_dir / "soffice_fake.py")]

    def calls(self) -> list[dict]:
        path = self.fake_dir / "calls.json"
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else []

    def check(self, path: Path, *, libreoffice: str = "fake") -> dict:
        """Check with the fake LibreOffice, or with none ("missing")."""
        found = None if libreoffice == "missing" else [sys.executable, str(self.fake_dir / "soffice_fake.py")]
        with mock.patch.object(office_checks, "find_libreoffice", return_value=found):
            return office_checks.check_file(path)

    def codes(self, report: dict, severity: str | None = None) -> list[str]:
        return [f["code"] for f in report["findings"] if severity is None or f["severity"] == severity]

    def where(self, report: dict, code: str) -> list[str]:
        return [f["where"] for f in report["findings"] if f["code"] == code]


class CachedValueTests(Base):
    def test_clean_workbook_without_formulas_passes_without_libreoffice(self) -> None:
        book = build(self.tmp / "clean.xlsx", [("Data", '<c r="A1"><v>2</v></c><c r="B1" t="s"><v>0</v></c>')])
        report = self.check(book, libreoffice="missing")
        self.assertEqual(report["result"], "pass", report)
        self.assertEqual(report["recalculation"]["status"], "not-needed")
        self.assertEqual(report["findings"], [])

    def test_clean_workbook_with_formulas_passes_after_recalculation(self) -> None:
        book = build(self.tmp / "clean.xlsx", [("Data", '<c r="A1"><v>2</v></c><c r="B1"><f>A1*3</f><v>6</v></c>'
                                                         '<c r="C1" t="str"><f>""</f><v></v></c>')])
        report = self.check(book)
        self.assertEqual(report["result"], "pass", report)
        self.assertEqual(report["recalculation"]["status"], "done")

    def test_planted_ref_error_fails(self) -> None:
        book = build(self.tmp / "ref.xlsx", [("Data", '<c r="A1"><v>2</v></c>'
                                                       '<c r="B1" t="e"><f>Data!#REF!</f><v>#REF!</v></c>'
                                                       '<c r="C1" t="e"><v>#N/A</v></c>'
                                                       '<c r="D1"><f>A1/0</f><v>#DIV/0!</v></c>')])
        report = self.check(book)
        self.assertEqual(report["result"], "fail")
        self.assertEqual(self.where(report, "error-value"), ["Data!B1", "Data!C1", "Data!D1"])
        self.assertIn("#REF!", next(f["message"] for f in report["findings"] if f["where"] == "Data!B1"))

    def test_formula_without_cached_value_fails(self) -> None:
        # No <v> at all, and openpyxl's empty <v/>. An empty string result (t="str") is a value.
        book = build(self.tmp / "stale.xlsx", [("Data", '<c r="A1"><v>2</v></c><c r="B1"><f>A1*3</f></c>'
                                                         '<c r="C1"><f>A1+1</f><v/></c>'
                                                         '<c r="D1" t="str"><f>""</f><v></v></c>'
                                                         '<c r="E1"><f t="shared" ref="E1:E2" si="0">A1</f><v>2</v></c>')])
        report = self.check(book)
        self.assertEqual(report["result"], "fail")
        self.assertEqual(self.where(report, "no-cached-value"), ["Data!B1", "Data!C1"])

    def test_cells_without_a_reference_get_their_position_from_order(self) -> None:
        book = build(self.tmp / "order.xlsx", [("Data", '<row r="3"><c><v>1</v></c><c><f>A3</f></c></row>'
                                                         '<row><c r="C4"><f>A3</f></c></row>')])
        self.assertEqual(self.where(self.check(book), "no-cached-value"), ["Data!B3", "Data!C4"])


class ReferenceTests(Base):
    def test_reference_to_missing_sheet_fails(self) -> None:
        cells = ('<c r="A1"><f>Summary!B2</f><v>1</v></c>'
                 '<c r="A2"><f>\'Q1 Sales\'!B2+\'It\'\'s\'!A1</f><v>1</v></c>'
                 '<c r="A3"><f>SUM(Data:Archive!A1)</f><v>1</v></c>'
                 '<c r="A4"><f>"Missing!A1"&amp;data!A1&amp;\'q1 SALES\'!A1</f><v>1</v></c>')
        book = build(self.tmp / "sheets.xlsx", [("Data", cells), ("Q1 Sales", ""), ("It's", "")])
        report = self.check(book)
        self.assertEqual(report["result"], "fail")
        messages = [f["message"] for f in report["findings"] if f["code"] == "missing-sheet"]
        self.assertEqual(self.where(report, "missing-sheet"), ["Data!A1", "Data!A3"])
        self.assertIn("Summary", messages[0])
        self.assertIn("Archive", messages[1])

    def test_ref_error_in_formula_text_fails(self) -> None:
        book = build(self.tmp / "broken.xlsx", [("Data", '<c r="A1"><f>SUM(#REF!A1:A3)</f><v>3</v></c>'
                                                          '<c r="A2"><f>"#REF!"</f><v>x</v></c>')])
        report = self.check(book)
        self.assertEqual(report["result"], "fail")
        self.assertEqual(self.where(report, "broken-reference"), ["Data!A1"])

    def test_broken_defined_names_fail(self) -> None:
        names = ('<definedName name="Total">Data!$A$1</definedName>'
                 '<definedName name="Gone">#REF!$A$1</definedName>'
                 '<definedName name="Elsewhere">Budget!$A$1:$A$9</definedName>'
                 '<definedName name="Local" localSheetId="4">Data!$A$1</definedName>'
                 '<definedName name="Blank"> </definedName>'
                 '<definedName name="_xlfn.SINGLE" hidden="1">#NAME?</definedName>')
        book = build(self.tmp / "names.xlsx", [("Data", '<c r="A1"><v>1</v></c>')], names=names)
        report = self.check(book)
        self.assertEqual(report["result"], "fail")
        self.assertEqual(self.where(report, "broken-name"), ["Gone", "Elsewhere", "Local", "Blank"])

    def test_external_links_fail_and_show_the_target(self) -> None:
        cells = ('<c r="A1"><f>[1]Sheet1!A1</f><v>1</v></c>'
                 '<c r="A2"><f>\'C:\\Reports\\[Budget.xlsx]Plan\'!B2</f><v>2</v></c>'
                 '<c r="A3"><f>cmd|\'/C calc\'!A0</f><v>0</v></c>')
        book = build(self.tmp / "external.xlsx", [("Data", cells)],
                     external_targets=("file:///D:/Shared/Budget.xlsx",),
                     names='<definedName name="Rate">[1]Sheet1!$B$1</definedName>')
        report = self.check(book)
        self.assertEqual(report["result"], "fail")
        self.assertEqual(self.where(report, "external-link"),
                         ["xl/externalLinks/externalLink1.xml", "Rate", "Data!A1", "Data!A2", "Data!A3"])
        self.assertIn("file:///D:/Shared/Budget.xlsx", report["findings"][0]["message"])
        self.assertNotIn("missing-sheet", self.codes(report))
        self.assertEqual(report["recalculation"]["status"], "skipped")
        self.assertEqual(self.calls(), [])


class AdvisoryTests(Base):
    def test_hidden_sheets_and_volatile_functions_are_advisory(self) -> None:
        cells = ('<c r="A1"><f>NOW()</f><v>46000.5</v></c><c r="A2"><f>_xlfn.RANDBETWEEN(1,6)</f><v>3</v></c>'
                 '<c r="A3"><f>SUM(OFFSET(A1,0,0,2,1))+MYRAND(1)</f><v>3</v></c><c r="A4"><f>"TODAY()"</f><v>x</v></c>')
        book = build(self.tmp / "advisory.xlsx", [("Data", cells), ("Lookup", "", "hidden"), ("Keys", "", "veryHidden")])
        report = self.check(book)
        self.assertEqual(report["result"], "pass", report)
        self.assertEqual(self.codes(report, "gating"), [])
        self.assertEqual(self.where(report, "hidden-sheet"), ["Lookup", "Keys"])
        self.assertEqual(self.where(report, "volatile-function"), ["Data!A1", "Data!A2", "Data!A3"])


def central_flag(data: bytes, value: int) -> bytes:
    """Set the general-purpose flag of every central directory record (bit 0 = encrypted)."""
    out = bytearray(data)
    start = 0
    while (start := out.find(b"PK\x01\x02", start)) != -1:
        out[start + 8] |= value
        start += 4
    return bytes(out)


class HostileArchiveTests(Base):
    def assertRefused(self, path: Path, fragment: str) -> None:
        report = self.check(path)
        self.assertEqual(report["result"], "error", report)
        self.assertIn(fragment, report["error"])
        self.assertEqual(self.calls(), [])

    def test_dtd_and_entities_are_refused(self) -> None:
        bomb = ('<?xml version="1.0"?><!DOCTYPE lolz [<!ENTITY lol "lol"><!ENTITY lol2 "&lol;&lol;&lol;">]>'
                f'<workbook xmlns="{MAIN_NS}"><sheets/></workbook>')
        self.assertRefused(build(self.tmp / "bomb.xlsx", [("Data", "")], workbook_xml=bomb), "DTD")
        sheet = ('<?xml version="1.0"?><!DOCTYPE worksheet SYSTEM "http://example.invalid/x.dtd">'
                 f'<worksheet xmlns="{MAIN_NS}"><sheetData/></worksheet>')
        self.assertRefused(build(self.tmp / "ext.xlsx", [("Data", "")], extra={"xl/worksheets/sheet1.xml": sheet}), "DTD")
        utf16 = ('<?xml version="1.0" encoding="UTF-16"?><!DOCTYPE w [<!ENTITY a "b">]>'
                 f'<worksheet xmlns="{MAIN_NS}"><sheetData/></worksheet>').encode("utf-16")
        self.assertRefused(build(self.tmp / "u16.xlsx", [("Data", "")], extra={"xl/worksheets/sheet1.xml": utf16}), "DTD")

    def test_compression_ratio_bomb_is_refused(self) -> None:
        book = build(self.tmp / "zipbomb.xlsx", [("Data", "")],
                     extra={"xl/media/padding.bin": b"\0" * (3 * 1024 * 1024)})
        self.assertRefused(book, "compress")

    def test_entry_count_and_declared_size_caps(self) -> None:
        many = build(self.tmp / "many.xlsx", [("Data", "")], extra={f"xl/n{i}.xml": "<a/>" for i in range(30)})
        with mock.patch.object(office_checks, "MAX_ENTRIES", 20):
            self.assertRefused(many, "entries")
        big = build(self.tmp / "big.xlsx", [("Data", "")], extra={"xl/media/a.bin": os.urandom(4096)})
        with mock.patch.object(office_checks, "MAX_TOTAL_BYTES", 2048):
            self.assertRefused(big, "uncompressed")
        with mock.patch.object(office_checks, "MAX_FILE_BYTES", 512):
            self.assertRefused(big, "larger than")

    def test_part_size_cap_refuses_a_large_part(self) -> None:
        rows = "".join(f'<row r="{n}"><c r="A{n}"><v>{n}</v></c></row>' for n in range(1, 400))
        book = build(self.tmp / "part.xlsx", [("Data", rows)])
        with mock.patch.object(office_checks, "MAX_PART_BYTES", 4096):
            self.assertRefused(book, "xl/worksheets/sheet1.xml")

    def test_duplicate_encrypted_cfb_and_non_zip_are_refused(self) -> None:
        duplicate = build(self.tmp / "dup.xlsx", [("Data", "")])
        with warnings.catch_warnings(), zipfile.ZipFile(duplicate, "a") as archive:
            warnings.simplefilter("ignore")
            archive.writestr("xl/workbook.xml", "<workbook/>")
        self.assertRefused(duplicate, "twice")
        folded = build(self.tmp / "case.xlsx", [("Data", "")], extra={"XL/Workbook.xml": "<workbook/>"})
        self.assertRefused(folded, "twice")
        encrypted = self.tmp / "enc.xlsx"
        encrypted.write_bytes(central_flag(build(self.tmp / "plain.xlsx", [("Data", "")]).read_bytes(), 0x1))
        self.assertRefused(encrypted, "encrypted")
        cfb = self.tmp / "legacy.xlsx"
        cfb.write_bytes(bytes.fromhex("d0cf11e0a1b11ae1") + b"\0" * 504)
        self.assertRefused(cfb, "password")
        text = self.tmp / "notes.xlsx"
        text.write_text("hello", encoding="utf-8")
        self.assertRefused(text, "not an .xlsx")
        self.assertRefused(self.tmp / "absent.xlsx", "cannot read")

    def test_output_escapes_control_characters(self) -> None:
        # C1 controls and bidi overrides are legal XML, and a terminal may act on them.
        name = "Evil" + chr(0x9B) + "31m" + chr(0x202E)
        book = build(self.tmp / "escape.xlsx", [("Data", f'<c r="A1"><f>\'{name}\'!A1</f><v>1</v></c>')])
        report = self.check(book)
        self.assertEqual(self.where(report, "missing-sheet"), ["Data!A1"])
        text = office_checks.render_text([report])
        self.assertNotIn(chr(0x9B), text)
        self.assertNotIn(chr(0x202E), text)
        self.assertIn("\\x9b31m\\u202e", text)


class RecalculationTests(Base):
    FORMULAS = '<c r="A1"><v>2</v></c><c r="B1"><v>3</v></c><c r="C1"><f>A1*B1</f><v>6</v></c>'

    def recalculated(self, cells: str) -> Path:
        return build(self.tmp / "recalculated.xlsx", [("Data", cells)])

    def test_libreoffice_missing_makes_a_formula_workbook_incomplete_never_pass(self) -> None:
        book = build(self.tmp / "formulas.xlsx", [("Data", self.FORMULAS)])
        report = self.check(book, libreoffice="missing")
        self.assertEqual(report["result"], "incomplete")
        self.assertEqual(report["recalculation"]["status"], "missing")
        self.assertIn("Install LibreOffice", report["recalculation"]["detail"])
        self.assertEqual(office_checks.exit_code([report]), 3)

    def test_fail_beats_incomplete(self) -> None:
        book = build(self.tmp / "both.xlsx", [("Data", self.FORMULAS + '<c r="D1" t="e"><v>#NUM!</v></c>')])
        report = self.check(book, libreoffice="missing")
        self.assertEqual(report["result"], "fail")
        self.assertEqual(office_checks.exit_code([report]), 1)

    def test_recalculation_runs_on_a_copy_with_a_locked_down_profile(self) -> None:
        book = build(self.tmp / "formulas.xlsx", [("Data", self.FORMULAS)])
        before = (hashlib.sha256(book.read_bytes()).hexdigest(), book.stat().st_mtime_ns)
        report = self.check(book)
        self.assertEqual(report["result"], "pass", report)
        self.assertEqual((hashlib.sha256(book.read_bytes()).hexdigest(), book.stat().st_mtime_ns), before)
        [call] = self.calls()
        self.assertNotEqual(Path(call["source"]).resolve(), book.resolve())
        self.assertNotEqual(Path(call["source"]).resolve().parent, book.resolve().parent)
        self.assertEqual(call["source_sha"], before[0])
        self.assertIn("--headless", call["args"])
        self.assertIn("--infilter=Calc MS Excel 2007 XML", call["args"][:call["args"].index("--convert-to")])
        self.assertEqual(call["args"][call["args"].index("--convert-to") + 1], "xlsx")
        settings = call["settings"]
        for path, name, value in (("/org.openoffice.Office.Calc/Formula/Load", "OOXMLRecalcMode", "0"),
                                  ("/org.openoffice.Office.Calc/Content/Update", "Link", "1"),
                                  ("/org.openoffice.Office.Common/Security/Scripting", "DisableMacrosExecution", "true"),
                                  ("/org.openoffice.Inet/Settings", "ooInetProxyType", "2"),
                                  ("/org.openoffice.Inet/Settings", "ooInetNoProxy", "")):
            self.assertIn(f'<item oor:path="{path}"><prop oor:name="{name}" oor:op="fuse"><value>{value}</value>',
                          settings)
        self.assertFalse(Path(call["outdir"]).exists(), "the temporary folder is removed")

    def test_stale_cached_value_found_by_recalculation(self) -> None:
        book = build(self.tmp / "stale.xlsx", [("Data", '<c r="A1"><v>2</v></c><c r="B1"><f>A1+3</f><v>99</v></c>')])
        self.fake(output=str(self.recalculated('<c r="A1"><v>2</v></c><c r="B1"><f>A1+3</f><v>5</v></c>')))
        report = self.check(book)
        self.assertEqual(report["result"], "fail")
        self.assertEqual(self.where(report, "stale-value"), ["Data!B1"])
        message = next(f["message"] for f in report["findings"] if f["code"] == "stale-value")
        self.assertIn("99", message)
        self.assertIn("5", message)

    def test_error_after_recalculation_fails(self) -> None:
        book = build(self.tmp / "later.xlsx", [("Data", '<c r="A1"><v>0</v></c><c r="B1"><f>1/A1</f><v>1</v></c>'
                                                         '<c r="C1"><f>B1*2</f></c>')])
        self.fake(output=str(self.recalculated('<c r="A1"><v>0</v></c><c r="B1" t="e"><f>1/A1</f><v>#DIV/0!</v></c>'
                                               '<c r="C1" t="e"><f>B1*2</f><v>#DIV/0!</v></c>')))
        report = self.check(book)
        self.assertEqual(report["result"], "fail")
        self.assertEqual(self.where(report, "error-after-recalc"), ["Data!B1", "Data!C1"])

    def test_volatile_workbook_reports_mismatch_as_advisory(self) -> None:
        book = build(self.tmp / "volatile.xlsx", [("Data", '<c r="A1"><f>TODAY()</f><v>46000</v></c>'
                                                            '<c r="B1"><f>A1+1</f><v>46001</v></c>')])
        self.fake(output=str(self.recalculated('<c r="A1"><f>TODAY()</f><v>46367</v></c>'
                                               '<c r="B1"><f>A1+1</f><v>46368</v></c>')))
        report = self.check(book)
        self.assertEqual(report["result"], "pass", report)
        self.assertEqual(self.where(report, "stale-value"), ["Data!B1"])
        self.assertEqual(self.codes(report, "gating"), [])

    def test_cell_missing_from_libreoffice_output_is_incomplete(self) -> None:
        book = build(self.tmp / "partial.xlsx", [("Data", self.FORMULAS)])
        self.fake(output=str(self.recalculated('<c r="A1"><v>2</v></c>')))
        report = self.check(book)
        self.assertEqual(report["result"], "incomplete")
        self.assertEqual(self.where(report, "not-recalculated"), ["Data!C1"])

    def test_failed_recalculation_is_incomplete(self) -> None:
        book = build(self.tmp / "formulas.xlsx", [("Data", self.FORMULAS)])
        self.fake(exit=5)
        report = self.check(book)
        self.assertEqual(report["result"], "incomplete")
        self.assertEqual(report["recalculation"]["status"], "failed")
        self.assertIn("fake LibreOffice failed", report["recalculation"]["detail"])
        self.fake()  # exits 0 and writes nothing
        self.assertEqual(self.check(book)["recalculation"]["status"], "failed")

    def test_outside_fetching_workbooks_are_not_recalculated(self) -> None:
        book = build(self.tmp / "web.xlsx", [("Data", '<c r="A1"><f>_xlfn.WEBSERVICE("https://example.invalid/")</f>'
                                                       '<v>x</v></c>')])
        report = self.check(book)
        self.assertEqual(report["result"], "incomplete")
        self.assertEqual(report["recalculation"]["status"], "skipped")
        self.assertIn("WEBSERVICE", report["recalculation"]["detail"])
        connections = build(self.tmp / "conn.xlsx", [("Data", self.FORMULAS)], extra={"xl/connections.xml": "<connections/>"})
        self.assertEqual(self.check(connections)["recalculation"]["status"], "skipped")
        self.assertEqual(self.calls(), [])

    def linked_picture(self, address: str, *, kind: str = "image", relationships: str | None = None) -> Path:
        """One formula, and a picture that LibreOffice loads from `address` when it opens the workbook."""
        drawing = "http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing"
        corner = "<xdr:col>{0}</xdr:col><xdr:colOff>0</xdr:colOff><xdr:row>{0}</xdr:row><xdr:rowOff>0</xdr:rowOff>"
        sheet = (f'<worksheet xmlns="{MAIN_NS}" xmlns:r="{REL_NS}"><sheetData><row r="1">{self.FORMULAS}</row></sheetData>'
                 '<drawing r:id="d"/></worksheet>')
        picture = (f'<xdr:wsDr xmlns:xdr="{drawing}" xmlns:a="{A_NS}" xmlns:r="{REL_NS}"><xdr:twoCellAnchor>'
                   f'<xdr:from>{corner.format(2)}</xdr:from><xdr:to>{corner.format(6)}</xdr:to>'
                   '<xdr:pic><xdr:nvPicPr><xdr:cNvPr id="2" name="p"/><xdr:cNvPicPr/></xdr:nvPicPr>'
                   '<xdr:blipFill><a:blip r:link="x"/><a:stretch><a:fillRect/></a:stretch></xdr:blipFill>'
                   '<xdr:spPr><a:prstGeom prst="rect"/></xdr:spPr></xdr:pic><xdr:clientData/></xdr:twoCellAnchor></xdr:wsDr>')
        return build(self.tmp / "linked.xlsx", [("Data", "")], extra={
            "xl/worksheets/sheet1.xml": sheet, "xl/drawings/drawing1.xml": picture,
            "xl/worksheets/_rels/sheet1.xml.rels": rels([("d", REL_NS + "/drawing", "../drawings/drawing1.xml", "")]),
            "xl/drawings/_rels/drawing1.xml.rels": relationships or rels([("x", f"{REL_NS}/{kind}", address, OUTSIDE)])})

    def test_a_workbook_with_outside_content_is_never_opened(self) -> None:
        address = "http://192.0.2.1/p.png"
        picture = REL_NS + "/image"
        twice = rels([("x", picture, address, OUTSIDE), ("x", picture, "../media/a.png", "")])
        cases = {"linked picture": {}, "typed as a hyperlink": {"kind": "hyperlink"}, "id used twice": {"relationships": twice},
                 "odd target mode": {"relationships": rels([("x", picture, address, ' TargetMode="external"')])},
                 "no target mode": {"relationships": rels([("x", picture, address, "")])},
                 "share": {"relationships": rels([("x", picture, "\\\\server\\p.png", OUTSIDE)])}}
        for name, options in cases.items():
            with self.subTest(case=name):
                report = self.check(self.linked_picture(address, **options))
                self.assertEqual((report["result"], report["recalculation"]["status"]), ("incomplete", "skipped"), report)
                self.assertIn("xl/drawings/drawing1.xml", report["recalculation"]["detail"])
        self.assertEqual(self.calls(), [])

    def test_plain_hyperlinks_do_not_stop_the_recalculation(self) -> None:
        sheet = (f'<worksheet xmlns="{MAIN_NS}" xmlns:r="{REL_NS}"><sheetData><row r="1">{self.FORMULAS}</row></sheetData>'
                 '<hyperlinks><hyperlink ref="A1" r:id="h"/></hyperlinks></worksheet>')
        book = build(self.tmp / "hyperlink.xlsx", [("Data", "")], extra={
            "xl/worksheets/sheet1.xml": sheet,
            "xl/worksheets/_rels/sheet1.xml.rels": rels([("h", REL_NS + "/hyperlink", "https://example.com/", OUTSIDE)])})
        report = self.check(book)
        self.assertEqual((report["result"], report["recalculation"]["status"]), ("pass", "done"), report)

    def test_outside_functions_anywhere_stop_the_recalculation(self) -> None:
        call = '_xlfn.WEBSERVICE("http://192.0.2.1/")'
        rule = (f'<worksheet xmlns="{MAIN_NS}"><sheetData><row r="1">{self.FORMULAS}</row></sheetData><conditionalFormatting sqref="A1">'
                f'<cfRule type="expression" priority="1"><formula>{call}="1"</formula></cfRule></conditionalFormatting></worksheet>')
        moved = {"xl/data.xml": "<connections/>", "xl/_rels/workbook.xml.rels": rels(
            [("rId1", WORKSHEET, "worksheets/sheet1.xml", ""), ("c", REL_NS + "/connections", "data.xml", "")])}
        books = {"name": build(self.tmp / "name.xlsx", [("Data", self.FORMULAS)], names=f'<definedName name="Rate">{call}</definedName>'),
                 "rule": build(self.tmp / "rule.xlsx", [("Data", "")], extra={"xl/worksheets/sheet1.xml": rule}),
                 "connections under another name": build(self.tmp / "moved.xlsx", [("Data", self.FORMULAS)], extra=moved)}
        for name, book in books.items():
            with self.subTest(case=name):
                self.assertEqual(self.check(book)["recalculation"]["status"], "skipped")
        self.assertEqual(self.calls(), [])

    def test_real_libreoffice_reaches_no_server(self) -> None:
        # The check refuses the workbook; then what stands around LibreOffice holds without that refusal.
        soffice, address, seen = self.listener()
        book = self.linked_picture(f"{address}/p.png")
        self.assertEqual(office_checks.check_file(book, soffice=soffice)["result"], "incomplete")
        self.assertEqual(seen, [], "the check opened a workbook with outside content")
        status, _, detail = office_checks.recalculate(book.read_bytes(), soffice, 120)
        self.assertEqual((status, seen), ("done", []), detail)

    def listener(self) -> tuple[list[str], str, list[str]]:
        """The real LibreOffice, the address of a listener on this machine, and the requests it gets."""
        import http.server
        import threading
        soffice = office_checks.find_libreoffice()
        if soffice is None:
            self.skipTest("LibreOffice is not installed here; the network test was not run")
        seen: list[str] = []

        class Listener(http.server.BaseHTTPRequestHandler):
            def answer(self) -> None:
                seen.append(self.command)
                self.send_response(404)
                self.end_headers()
            do_GET = do_HEAD = do_OPTIONS = do_PROPFIND = answer

            def log_message(self, *args: object) -> None:
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Listener)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return soffice, f"http://127.0.0.1:{server.server_port}", seen

    def page_before_workbook(self, address: str) -> Path:
        """A web page with a picture, and a valid workbook behind it: a ZIP archive is read from its end."""
        path = self.tmp / "page.xlsx"
        path.write_text(f'<html><body><p>z</p><img src="{address}"></body></html><!--', encoding="utf-8")
        with zipfile.ZipFile(build(self.tmp / "plain.xlsx", [("Data", self.FORMULAS)])) as plain, zipfile.ZipFile(path, "a") as both:
            for name in plain.namelist():
                both.writestr(name, plain.read(name))
        return path

    def two_main_parts(self, kind: str, page: str) -> Path:
        """A package whose first main part is the workbook, and whose second is a Word document that loads a page."""
        word = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
        types = CONTENT_TYPES.replace("</Types>", (
            '<Default Extension="html" ContentType="text/html"/><Override PartName="/word/document.xml" ContentType='
            '"application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>'))
        return build(self.tmp / "two.xlsx", [("Data", self.FORMULAS)], extra={
            "[Content_Types].xml": types,
            "_rels/.rels": rels([("r1", kind, "xl/workbook.xml", ""), ("r2", REL_NS + "/officeDocument", "word/document.xml", "")]),
            "word/document.xml": f'<w:document xmlns:w="{word}" xmlns:r="{REL_NS}"><w:body><w:altChunk r:id="h"/><w:p/></w:body></w:document>',
            "word/_rels/document.xml.rels": rels([("h", REL_NS + "/aFChunk", "page.html", "")]), "word/page.html": page})

    def test_a_file_that_is_also_another_format_is_refused(self) -> None:
        books = {"page before the workbook": lambda: self.page_before_workbook("http://192.0.2.1/p.png"),
                 "only a made-up main type": lambda: build(self.tmp / "made-up.xlsx", [("Data", self.FORMULAS)], extra={
                     "_rels/.rels": rels([("r1", "urn:x/officeDocument", "xl/workbook.xml", "")])}),
                 "made-up main type": lambda: self.two_main_parts("urn:x/officeDocument", "x"),
                 "two main parts": lambda: self.two_main_parts(REL_NS + "/officeDocument", "x")}
        for name, make in books.items():
            with self.subTest(case=name):
                self.assertEqual(self.check(make())["result"], "error")
        self.assertEqual(self.calls(), [])

    def test_libreoffice_reads_the_copy_as_a_workbook_only(self) -> None:
        # Left to choose, LibreOffice opens these as a web page or a Word document and loads the picture. The
        # proxy and the sandbox are off, so the import filter alone has to hold.
        soffice, address, seen = self.listener()
        settings = tuple(item for item in office_checks.PROFILE_SETTINGS if "Inet" not in item[0])
        picture = self.tmp / "local.png"
        picture.write_bytes(b"x" * 64)

        def was_read() -> bool:
            return picture.stat().st_atime != 1e9

        os.utime(picture, (1e9, 1.7e9))
        picture.read_bytes()
        can_tell = was_read()  # some file systems do not record reads
        books = {"page, web picture": lambda: self.page_before_workbook(address + "/p.png"),
                 "page, local picture": lambda: self.page_before_workbook(picture.as_uri()),
                 "Word part": lambda: self.two_main_parts("urn:x/officeDocument", f'<html><body><img src="{address}/w.png"></body></html>')}
        with mock.patch.object(office_checks, "PROFILE_SETTINGS", settings), mock.patch.object(office_checks, "SANDBOX", "/no-such-program"):
            for name, make in books.items():
                with self.subTest(case=name):
                    seen.clear()
                    data = make().read_bytes()
                    os.utime(picture, (1e9, 1.7e9))
                    office_checks.recalculate(data, soffice, 120)
                    self.assertEqual(seen, [])
                    self.assertFalse(can_tell and was_read(), "LibreOffice read a local file named in the workbook")

    def test_macro_workbooks_and_templates_are_still_recalculated(self) -> None:
        soffice = office_checks.find_libreoffice()
        if soffice is None:
            self.skipTest("LibreOffice is not installed here; the formats were not recalculated")
        normal = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"
        for suffix, kind in (("xlsm", "application/vnd.ms-excel.sheet.macroEnabled.main+xml"),
                             ("xltx", "application/vnd.openxmlformats-officedocument.spreadsheetml.template.main+xml")):
            with self.subTest(suffix=suffix):
                book = build(self.tmp / f"book.{suffix}", [("Data", '<c r="A1"><v>2</v></c><c r="B1"><f>A1*3</f><v>7</v></c>')],
                             extra={"[Content_Types].xml": CONTENT_TYPES.replace(normal, kind)})
                report = office_checks.check_file(book, soffice=soffice)
                self.assertEqual((report["recalculation"]["status"], self.codes(report)), ("done", ["stale-value"]), report)

    def test_find_libreoffice_searches_path_then_install_folders(self) -> None:
        bin_dir = self.tmp / "bin"
        bin_dir.mkdir()
        program = bin_dir / ("soffice.exe" if os.name == "nt" else "soffice")
        program.write_text("", encoding="utf-8")
        program.chmod(0o755)
        with mock.patch.dict(os.environ, {"PATH": str(bin_dir), "PATHEXT": ".EXE"}), \
                mock.patch.object(office_checks, "install_candidates", return_value=[]):
            [found] = office_checks.find_libreoffice()
            self.assertEqual(os.path.normcase(found), os.path.normcase(str(program)))
        empty = self.tmp / "empty"
        empty.mkdir()
        with mock.patch.dict(os.environ, {"PATH": str(empty)}):
            with mock.patch.object(office_checks, "install_candidates", return_value=[]):
                self.assertIsNone(office_checks.find_libreoffice())
            with mock.patch.object(office_checks, "install_candidates", return_value=[self.tmp / "none", program]):
                self.assertEqual(office_checks.find_libreoffice(), [str(program)])

    def test_real_libreoffice_recalculation(self) -> None:
        soffice = office_checks.find_libreoffice()
        if soffice is None:
            self.skipTest("LibreOffice is not installed here; the real recalculation was not run")
        book = build(self.tmp / "real.xlsx", [("Data", '<c r="A1"><v>2</v></c><c r="B1"><v>3</v></c>'
                                                        '<c r="C1"><f>A1*B1</f></c><c r="D1"><f>A1+B1</f><v>99</v></c>'
                                                        '<c r="E1"><f>A1/(B1-3)</f><v>1</v></c>')])
        before = book.read_bytes()
        report = office_checks.check_file(book, soffice=soffice)
        self.assertEqual(report["recalculation"]["status"], "done", report)
        self.assertEqual(self.where(report, "no-cached-value"), ["Data!C1"])
        self.assertEqual(self.where(report, "stale-value"), ["Data!D1"])
        self.assertEqual(self.where(report, "error-after-recalc"), ["Data!E1"])
        self.assertEqual(book.read_bytes(), before)


class CliTests(Base):
    def run_main(self, *argv: str, libreoffice: str = "fake") -> tuple[int, str]:
        found = None if libreoffice == "missing" else [sys.executable, str(self.fake_dir / "soffice_fake.py")]
        stdout = io.StringIO()
        with mock.patch.object(office_checks, "find_libreoffice", return_value=found), \
                contextlib.redirect_stdout(stdout):
            code = office_checks.main(list(argv))
        return code, stdout.getvalue()

    def test_main_exit_codes_and_json(self) -> None:
        clean = build(self.tmp / "clean.xlsx", [("Data", '<c r="A1"><v>1</v></c>')])
        broken = build(self.tmp / "broken.xlsx", [("Data", '<c r="A1" t="e"><v>#REF!</v></c>')])
        formulas = build(self.tmp / "formulas.xlsx", [("Data", '<c r="A1"><f>1+1</f><v>2</v></c>')])
        bad = self.tmp / "bad.xlsx"
        bad.write_text("not a workbook", encoding="utf-8")
        self.assertEqual(self.run_main(str(clean))[0], 0)
        self.assertEqual(self.run_main(str(broken))[0], 1)
        self.assertEqual(self.run_main(str(bad))[0], 2)
        self.assertEqual(self.run_main(str(formulas), libreoffice="missing")[0], 3)
        code, output = self.run_main(str(clean), str(broken), str(formulas), "--json", libreoffice="missing")
        self.assertEqual(code, 1)
        data = json.loads(output)
        self.assertEqual((data["schema_version"], data["check"], data["result"]), (1, "xlsx", "fail"))
        self.assertEqual((data["passed"], data["complete"]), (False, False))
        self.assertEqual([(item["passed"], item["complete"]) for item in data["files"]],
                         [(True, True), (False, True), (False, False)])
        self.assertEqual([item["result"] for item in data["files"]], ["pass", "fail", "incomplete"])
        self.assertEqual(self.run_main(str(broken), str(bad))[0], 2)

    def test_listing_is_capped_per_code(self) -> None:
        cells = "".join(f'<c r="A{n}"><f>1+1</f></c>' for n in range(1, 81))
        book = build(self.tmp / "many.xlsx", [("Data", f'<row r="1">{cells}</row>')])
        report = self.check(book)
        self.assertEqual(len(self.where(report, "no-cached-value")), office_checks.MAX_LISTED)
        self.assertEqual(report["omitted"], {"no-cached-value": 80 - office_checks.MAX_LISTED})
        self.assertEqual(report["counts"]["gating"], 80)
        self.assertIn("30 more", office_checks.render_text([report]))

    def test_script_runs_as_a_file_with_soffice_option(self) -> None:
        if os.name == "nt":
            launcher = self.fake_dir / "soffice.cmd"
            launcher.write_text(f'@"{sys.executable}" "{self.fake_dir / "soffice_fake.py"}" %*\r\n', encoding="utf-8")
        else:
            launcher = self.fake_dir / "soffice"
            launcher.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{self.fake_dir / "soffice_fake.py"}" "$@"\n',
                                encoding="utf-8")
            launcher.chmod(0o755)
        book = build(self.tmp / "formulas.xlsx", [("Data", '<c r="A1"><f>1+1</f><v>2</v></c>')])
        result = subprocess.run([sys.executable, str(ROOT / "office_checks.py"), str(book), "--soffice", str(launcher)],
                                capture_output=True, text=True, timeout=120, check=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("PASS", result.stdout)
        self.assertEqual(len(self.calls()), 1)
        missing = subprocess.run([sys.executable, str(ROOT / "office_checks.py"), str(book),
                                  "--soffice", str(self.tmp / "no-such-soffice")],
                                 capture_output=True, text=True, timeout=120, check=False)
        self.assertEqual(missing.returncode, 2, missing.stdout + missing.stderr)

    def test_register_adds_xlsx_kind_and_redacts_what_it_prints(self) -> None:
        # The `agentsmith check` contract: register(kinds, redact=...) and args.check_handler(args).
        import argparse
        parent = argparse.ArgumentParser(prog="agentsmith check")
        kinds = parent.add_subparsers(dest="check_kind", required=True)
        office_checks.register(kinds, redact=lambda text: text.replace("Summary", "[REDACTED]"))
        clean = build(self.tmp / "clean.xlsx", [("Data", '<c r="A1"><v>1</v></c>')])
        args = parent.parse_args(["xlsx", str(clean), "--json"])
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            self.assertEqual(args.check_handler(args), 0)
        self.assertEqual(json.loads(stdout.getvalue())["result"], "pass")
        broken = build(self.tmp / "Summary report.xlsx", [("Data", '<c r="A1"><f>Summary!B2</f><v>1</v></c>')])
        for extra in ([], ["--json"]):
            args = parent.parse_args(["xlsx", str(broken), *extra])
            stdout = io.StringIO()
            with mock.patch.object(office_checks, "find_libreoffice", return_value=None), \
                    contextlib.redirect_stdout(stdout):
                self.assertEqual(args.check_handler(args), 1)
            self.assertNotIn("Summary", stdout.getvalue())
            self.assertIn("[REDACTED]", stdout.getvalue())

    def test_agentsmith_check_runs_the_xlsx_kind(self) -> None:
        # The real command line, not register() alone: agentsmith.py must list office_checks in CHECK_MODULES.
        clean = build(self.tmp / "clean.xlsx", [("Data", '<c r="A1"><v>1</v></c>')])
        broken = build(self.tmp / "broken.xlsx", [("Data", '<c r="A1" t="e"><v>#REF!</v></c>')])
        for book, expected in ((clean, 0), (broken, 1)):
            result = subprocess.run([sys.executable, str(ROOT / "agentsmith.py"), "check", "xlsx", str(book)],
                                    capture_output=True, text=True, timeout=120, check=False)
            self.assertEqual(result.returncode, expected, result.stdout + result.stderr)

    def test_a_check_xlsx_phase_counts_in_the_coverage_map(self) -> None:
        import importlib.util
        spec = importlib.util.spec_from_file_location("agentsmith_core_for_office_checks", ROOT / "agentsmith.py")
        core = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(core)
        for command in ("agentsmith check xlsx out/report.xlsx", ".agentsmith/agentsmith check xlsx out/report.xlsx"):
            self.assertEqual(core.verification_phase_categories("spreadsheet", command), ["lint_static_analysis"])


if __name__ == "__main__":
    unittest.main()
