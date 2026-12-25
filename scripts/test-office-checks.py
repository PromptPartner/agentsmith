#!/usr/bin/env python3
"""Office file checks. Spreadsheets: error values, stale formulas, missing sheets, broken names and external links
fail the check; hidden sheets and volatile functions are advisory; hostile archives are refused; and a
workbook with formulas is "incomplete", never a pass, until LibreOffice has recalculated a copy.

Documents and presentations: tracked changes, comments, broken references, placeholders, markers and
links that do not travel fail the check, in every text part, and each can be allowed.

Every file is built here at run time with zipfile. LibreOffice is faked by a small Python script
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
import time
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
    def strings(self, cells: str, tables: list[tuple[str, str]]) -> dict:
        """The report on a workbook with these shared strings tables: (relationship type, text of the first entry)."""
        extra = {f"xl/table{n}.xml": f'<sst xmlns="{MAIN_NS}"><si><t>{text}</t></si></sst>' for n, (_, text) in enumerate(tables)}
        extra["xl/_rels/workbook.xml.rels"] = rels([("rId1", WORKSHEET, "worksheets/sheet1.xml", "")] + [
            (f"s{n}", kind, f"table{n}.xml", "") for n, (kind, _) in enumerate(tables)])
        return self.check(build(self.tmp / "tables.xlsx", [("Data", cells)], extra=extra))

    def test_a_missing_text_is_not_read_as_an_amount(self) -> None:
        rows = '<row r="1"><c r="A1" t="s"><v>0</v></c></row><row r="2"><c r="A2" t="s"><v>1</v></c></row>{}'
        total = '<row r="4"><c r="B4"><f>SUM(A1:A3)</f><v>0</v></c></row>'
        standard = [(REL_NS + "/sharedStrings", "Name")]
        report = self.strings(rows.format(total), standard)
        self.assertEqual((report["result"], self.codes(report)), ("incomplete", ["part-not-read"]))
        amount = '<row r="3"><c r="A3" t="inlineStr"><is><t>500</t></is></c></row>'
        report = self.strings(rows.format(amount + total), standard)
        self.assertEqual((report["result"], self.codes(report)), ("fail", ["part-not-read", "text-number"]))

    def test_a_decoy_table_of_texts_is_not_read(self) -> None:
        cell = '<c r="A1" t="s"><v>0</v></c>'
        standard, strict = REL_NS + "/sharedStrings", "http://purl.oclc.org/ooxml/officeDocument/relationships/sharedStrings"
        for name, tables, result in (("made-up type first", [("urn:x/sharedStrings", "ok"), (standard, "500")], "error"),
                                     ("two tables", [(standard, "ok"), (strict, "500")], "error"),
                                     ("only a made-up type", [("urn:x/sharedStrings", "ok")], "incomplete"),
                                     ("transitional", [(standard, "ok")], "pass"), ("strict", [(strict, "ok")], "pass")):
            with self.subTest(case=name):
                self.assertEqual(self.strings(cell, tables)["result"], result)

    def test_a_sheet_with_a_made_up_type_is_read(self) -> None:
        for kind in ("urn:x/other", REL_NS + "/chartsheet"):
            with self.subTest(kind=kind):
                report = self.check(build(self.tmp / "kind.xlsx", [("Data", '<c r="A1" t="e"><v>#REF!</v></c>')], extra={
                    "xl/_rels/workbook.xml.rels": rels([("rId1", kind, "worksheets/sheet1.xml", "")])}))
                self.assertEqual(self.codes(report), ["error-value"])

    def test_a_sheet_without_a_part_is_an_error(self) -> None:
        for name, entries in (("no relationship", []), ("missing part", [("rId1", WORKSHEET, "worksheets/gone.xml", "")])):
            with self.subTest(case=name):
                book = build(self.tmp / "gone.xlsx", [("Data", "")], extra={"xl/_rels/workbook.xml.rels": rels(entries)})
                self.assertEqual(self.check(book)["result"], "error")

    def test_text_cells_that_cannot_be_read_are_not_a_pass(self) -> None:
        table = f'<sst xmlns="{MAIN_NS}"><si><t>500</t></si></sst>'
        named = {"xl/_rels/workbook.xml.rels": rels([("rId1", WORKSHEET, "worksheets/sheet1.xml", ""),
                                                      ("s", REL_NS + "/sharedStrings", "sharedStrings.xml", "")])}
        text, number = '<c r="A1" t="s"><v>{}</v></c>', '<c r="A1"><v>2</v></c>'
        cases = {"no table": (text.format(0), {}), "missing part": (text.format(0), named),
                 "damaged part": (text.format(0), {**named, "xl/sharedStrings.xml": "<sst><si>"}),
                 "index past the end": (text.format(1), {**named, "xl/sharedStrings.xml": table}),
                 "index is no number": (text.format("x"), {**named, "xl/sharedStrings.xml": table})}
        for name, (cells, extra) in cases.items():
            with self.subTest(case=name):
                report = self.check(build(self.tmp / "strings.xlsx", [("Data", cells)], extra=extra))
                self.assertEqual((report["result"], self.codes(report)), ("incomplete", ["part-not-read"]), report)
        for name, cells, extra in (("read", text.format(0), {**named, "xl/sharedStrings.xml": table}), ("not used", number, {}),
                                   ("empty cell", '<c r="A1" t="s"/>', {})):
            with self.subTest(case=name):
                self.assertEqual(self.check(build(self.tmp / "strings.xlsx", [("Data", cells)], extra=extra))["result"], "pass")

    def test_clean_workbook_without_formulas_passes_without_libreoffice(self) -> None:
        book = build(self.tmp / "clean.xlsx", [("Data", '<c r="A1"><v>2</v></c><c r="B1" t="s"><v>0</v></c>')], extra={
            "xl/sharedStrings.xml": f'<sst xmlns="{MAIN_NS}"><si><t>Name</t></si></sst>',
            "xl/_rels/workbook.xml.rels": rels([("rId1", WORKSHEET, "worksheets/sheet1.xml", ""),
                                                ("s", REL_NS + "/sharedStrings", "sharedStrings.xml", "")])})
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

    def test_every_field_is_redacted_again_on_the_way_out(self) -> None:
        # For a caller that ran the check without redacting(): nothing leaves unredacted.
        report = {"path": "Summary", "result": "fail", "error": None, "counts": {"gating": 1, "advisory": 0}, "omitted": {},
                  "recalculation": {"status": "skipped", "detail": "Summary"},
                  "findings": [{"code": "c", "severity": "gating", "where": "Summary", "message": "Summary"}]}
        redact = lambda text: text.replace("Summary", "[REDACTED]")  # noqa: E731
        for output in (office_checks.to_json([report, {**report, "error": "Summary"}], redact), office_checks.render_text([report], redact)):
            self.assertNotIn("Summary", output)
            self.assertIn("[REDACTED]", output)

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
        self.assertEqual(core.verification_phase_categories("deck", "agentsmith check pptx out/deck.pptx"), ["lint_static_analysis"])

class TotalsTests(Base):
    """Text amounts and missed rows: a total that is stored, fresh and still wrong."""

    def test_text_amounts_inside_a_total_fail(self) -> None:
        rows = ('<row r="1"><c r="B1" t="inlineStr"><is><t>2026</t></is></c></row>'
                '<row r="2"><c r="B2"><v>10</v></c></row>'
                '<row r="3"><c r="B3" t="inlineStr"><is><t>1,200.50</t></is></c></row>'
                '<row r="4"><c r="B4" t="inlineStr"><is><t>n/a</t></is></c></row>'
                '<row r="5"><c r="B5" t="s"><v>0</v></c></row>'
                '<row r="7"><c r="B7"><f>SUM(B2:B5)</f><v>10</v></c><c r="C7"><f>SUM(Data!B:B)</f><v>10</v></c></row>')
        strings = f'<sst xmlns="{MAIN_NS}"><si><t>CHF 30</t></si></sst>'
        book = build(self.tmp / "text.xlsx", [("Data", rows)], extra={
            "xl/sharedStrings.xml": strings,
            "xl/_rels/workbook.xml.rels": rels([("rId1", WORKSHEET, "worksheets/sheet1.xml", ""),
                                                ("rId2", REL_NS + "/sharedStrings", "sharedStrings.xml", "")])})
        report = self.check(book)
        self.assertEqual(report["result"], "fail")
        self.assertEqual([(f["where"], f["severity"]) for f in report["findings"]],
                         [("Data!B1", "advisory"), ("Data!B3", "gating"), ("Data!B5", "gating")])  # B1 is the heading of B:B

    def test_text_numbers_outside_a_total_are_not_reported(self) -> None:
        rows = ('<row r="1"><c r="A1" t="inlineStr"><is><t>1001</t></is></c><c r="B1"><v>1</v></c>'
                '<c r="C1"><f>SUM(B1:B2)</f><v>1</v></c><c r="D1"><f>COUNTA(A1:A2)+SUBTOTAL(103,A1:A2)</f><v>2</v></c></row>'
                '<row r="2"><c r="A2" t="inlineStr"><is><t>1002</t></is></c></row>')
        report = self.check(build(self.tmp / "ids.xlsx", [("Data", rows)]))
        self.assertEqual((report["result"], report["findings"]), ("pass", []))

    def test_a_total_that_misses_the_last_row_is_advice(self) -> None:
        column = "".join(f'<row r="{n}"><c r="A{n}"><v>{n}</v></c><c r="B{n}"><v>{n}</v></c></row>' for n in range(1, 6))
        rows = column + ('<row r="6"><c r="A6"><f>SUM(A1:A4)</f><v>10</v></c><c r="B6"><f>SUM(B1:B5)</f><v>15</v></c></row>')
        report = self.check(build(self.tmp / "missed.xlsx", [("Data", rows)]))
        self.assertEqual(report["result"], "pass", report)
        self.assertEqual(self.where(report, "range-stops-early"), ["Data!A6"])
        self.assertIn("Data!A5", report["findings"][0]["message"])

    def test_split_and_running_totals_are_not_reported(self) -> None:
        rows = "".join(f'<row r="{n}"><c r="A{n}"><v>{n}</v></c></row>' for n in range(1, 5))
        rows = rows.replace("</row>", '<c r="C1"><f>SUM(A1:A2)</f><v>3</v></c><c r="D1"><f>SUM(A3:A4)</f><v>7</v></c></row>', 1)
        report = self.check(build(self.tmp / "split.xlsx", [("Data", rows)]))
        self.assertEqual(report["findings"], [])
        shared = rows.replace("<f>SUM(A1:A2)</f>", '<f t="shared" ref="C1:C3" si="0">SUM(A$1:A2)</f>').replace("<f>SUM(A3:A4)</f>", "<f>1+6</f>")
        for n in (2, 3):
            shared = shared.replace(f'<c r="A{n}"><v>{n}</v></c>', f'<c r="A{n}"><v>{n}</v></c><c r="C{n}"><f t="shared" si="0"/><v>0</v></c>')
        self.assertEqual(self.check(build(self.tmp / "running.xlsx", [("Data", shared)]))["findings"], [])

    @staticmethod
    def text_cell(ref: str, text: str) -> str:
        return f'<c r="{ref}" t="inlineStr"><is><t>{text}</t></is></c>'

    def test_text_amounts_under_a_filled_formula_fail(self) -> None:
        # Excel stores a formula filled across or down once; the other cells only name its group.
        rows = ('<row r="2"><c r="B2"><v>1</v></c><c r="C2"><v>1</v></c><c r="D2"><v>1</v></c>'
                '<c r="E2"><f t="shared" ref="E2:E3" si="1">SUM($B2:D2)</f><v>3</v></c></row>'
                f'<row r="3"><c r="B3"><v>1</v></c>{self.text_cell("C3", "1,200")}<c r="D3"><v>1</v></c>'
                '<c r="E3"><f t="shared" si="1"/><v>2</v></c></row>'
                f'<row r="4"><c r="B4"><v>1</v></c><c r="C4"><v>1</v></c>{self.text_cell("D4", "30")}</row>'
                '<row r="5"><c r="B5"><f t="shared" ref="B5:D5" si="0">SUM(B2:B4)</f><v>3</v></c>'
                '<c r="C5"><f t="shared" si="0"/><v>2</v></c><c r="D5"><f t="shared" si="0"/><v>2</v></c></row>')
        report = self.check(build(self.tmp / "filled.xlsx", [("Data", rows)]))
        self.assertEqual((report["result"], self.where(report, "text-number")), ("fail", ["Data!C3", "Data!D4"]))
        only_down = rows.replace("SUM(B2:B4)", "1+2")
        report = self.check(build(self.tmp / "down.xlsx", [("Data", only_down)]))
        self.assertEqual(self.where(report, "text-number"), ["Data!C3"])

    def test_totals_that_were_not_read_are_never_a_silent_pass(self) -> None:
        orphan = '<c r="A1"><v>1</v></c><c r="B1"><f t="shared" si="7"/><v>1</v></c>'
        report = self.check(build(self.tmp / "orphan.xlsx", [("Data", orphan)]))
        self.assertEqual((report["result"], self.codes(report)), ("incomplete", ["totals-not-read"]))
        plain = '<c r="A1"><v>1</v></c><c r="B1"><f>SUM(A1:A9)</f><v>1</v></c><c r="C1"><f>SUM(D2:D3)</f><v>0</v></c>'
        path = build(self.tmp / "many.xlsx", [("Data", plain)])
        self.assertEqual(self.check(path)["result"], "pass")
        with mock.patch.object(office_checks, "MAX_TOTAL_COLUMNS", 1):
            report = self.check(path)
        self.assertEqual((report["result"], self.codes(report)), ("incomplete", ["totals-not-read"]))

    def test_a_large_sheet_of_row_totals_is_read_to_the_end(self) -> None:
        rows = "".join(f'<row r="{n}"><c r="A{n}"><v>1</v></c><c r="AO{n}"><f>SUM(A{n}:AN{n})</f><v>1</v></c></row>' for n in range(1, 3001))
        last = f'<row r="3001">{self.text_cell("B3001", "1,200")}<c r="AO3001"><f>SUM(A3001:AN3001)</f><v>0</v></c></row>'
        report = self.check(build(self.tmp / "large.xlsx", [("Data", rows + last)]))
        self.assertEqual((report["result"], self.where(report, "text-number")), ("fail", ["Data!B3001"]))

    def test_a_year_above_the_amounts_is_advice(self) -> None:
        def book(top: str, middle: str, total: str) -> dict:
            rows = (f'<row r="1">{self.text_cell("B1", top)}</row><row r="2"><c r="B2"><v>5</v></c></row>'
                    f'<row r="3">{middle}</row><row r="9"><c r="F9"><f>{total}</f><v>5</v></c></row>')
            return self.check(build(self.tmp / "year.xlsx", [("Data", rows)]))
        for total in ("SUM(B1:B3)", "SUM(A1:C3)", "SUM(B:B)", "SUM(B1:B3)+SUM(B1:B2)"):
            with self.subTest(total=total):
                report = book("2026", "", total)
                self.assertEqual((report["result"], self.codes(report)), ("pass", ["text-number"]), report)
        self.assertEqual(book("1200", "", "SUM(B1:B3)")["result"], "fail")  # not a year
        self.assertEqual(book("Year", self.text_cell("B3", "2026"), "SUM(B1:B3)")["result"], "fail")  # not the first cell
        self.assertEqual(book("2026", "", "SUM(A1:C1)")["result"], "fail")  # an amount within a row
        self.assertEqual(book("2026", "", "SUM(B1:C1)")["result"], "pass")  # the label of a row

    def test_ranges_are_read_past_quotes_and_nesting(self) -> None:
        found = office_checks.totalled_ranges("SUM('a),(b'!A1:A3,IF(B1,C1:C2,0),$D$4:$E$9)&\"SUM(Z1:Z9)\"")
        self.assertEqual([item[:5] for item in found], [("a),(b", 1, 1, 1, 3), (None, 4, 4, 5, 9)])

    def test_allow_lists_the_finding_without_failing(self) -> None:
        book = build(self.tmp / "err.xlsx", [("Data", '<c r="A1" t="e"><v>#N/A</v></c>')])
        report = office_checks.check_file(book, allow=frozenset({"error-value"}))
        self.assertEqual(report["result"], "pass")
        self.assertEqual(self.codes(report, "advisory"), ["error-value"])
        self.assertIn("(allowed)", report["findings"][0]["message"])


class OtherProgramsTests(Base):
    """Differences between programs that are not mistakes in the workbook (all seen in real files)."""

    def compare(self, before: str, after: str) -> dict:
        book = build(self.tmp / "before.xlsx", [("Data", before)])
        self.fake(output=str(build(self.tmp / "after.xlsx", [("Data", after)])))
        return self.check(book)

    def test_booleans_and_blank_references_compare_equal(self) -> None:
        report = self.compare('<c r="A1" t="b"><f>AND(1,1)</f><v>1</v></c><c r="B1" t="str"><f>Z9</f><v></v></c>',
                              '<c r="A1"><f>AND(1,1)</f><v>1</v></c><c r="B1"><f>Z9</f><v>0</v></c>')
        self.assertEqual((report["result"], report["findings"]), ("pass", []))

    def test_a_changed_boolean_is_still_stale(self) -> None:
        report = self.compare('<c r="A1" t="b"><f>AND(1,0)</f><v>1</v></c>', '<c r="A1"><f>AND(1,0)</f><v>0</v></c>')
        self.assertEqual(self.where(report, "stale-value"), ["Data!A1"])

    def test_a_function_without_its_prefix_is_incomplete_not_failed(self) -> None:
        report = self.compare('<c r="A1"><f>ISOWEEKNUM(46000)</f><v>50</v></c><c r="B1"><f>A1+1</f><v>51</v></c>',
                              '<c r="A1" t="e"><f>isoweeknum(46000)</f><v>#NAME?</v></c><c r="B1" t="e"><f>A1+1</f><v>#NAME?</v></c>')
        self.assertEqual(report["result"], "incomplete", report)
        self.assertEqual(self.where(report, "not-recalculated"), ["Data!A1", "Data!B1"])
        self.assertIn("ISOWEEKNUM", report["findings"][0]["message"])

    def test_an_unknown_function_still_fails(self) -> None:
        report = self.compare('<c r="A1"><f>SUMM(1,2)</f><v>3</v></c>', '<c r="A1" t="e"><f>summ(1,2)</f><v>#NAME?</v></c>')
        self.assertEqual(self.where(report, "error-after-recalc"), ["Data!A1"])


W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
P_NS = "http://schemas.openxmlformats.org/presentationml/2006/main"
W14_NS = "http://schemas.microsoft.com/office/word/2010/wordml"
W15_NS = "http://schemas.microsoft.com/office/word/2012/wordml"
MC_NS = "http://schemas.openxmlformats.org/markup-compatibility/2006"


def package(path: Path, parts: dict[str, str]) -> Path:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in parts.items():
            archive.writestr(name, data)
    return path


def word(root: str, body: str) -> str:
    return (f'<w:{root} xmlns:w="{W_NS}" xmlns:r="{REL_NS}" xmlns:a="{A_NS}" xmlns:mc="{MC_NS}" xmlns:w14="{W14_NS}">'
            f'{body}</w:{root}>')


def para(text: str) -> str:
    return f"<w:p><w:r><w:t>{text}</w:t></w:r></w:p>"


def docx(path: Path, body: str, *, stories: dict[str, str] | None = None,
         links: tuple[tuple[str, str, str, str], ...] = (), extra: dict[str, str] | None = None) -> Path:
    """A minimal document. `stories` maps a relationship kind (header, footnotes...) to its content."""
    relations = list(links)
    parts = {"[Content_Types].xml": CONTENT_TYPES,
             "_rels/.rels": rels([("rId1", REL_NS + "/officeDocument", "word/document.xml", "")]),
             "word/document.xml": word("document", f"<w:body>{body}</w:body>")}
    for kind, content in (stories or {}).items():
        relations.append((f"story-{kind}", f"{REL_NS}/{kind}", f"{kind}.xml", ""))
        parts[f"word/{kind}.xml"] = word({"header": "hdr", "footer": "ftr"}.get(kind, kind), content)
    parts["word/_rels/document.xml.rels"] = rels(relations)
    return package(path, {**parts, **(extra or {})})


class DocumentBase(Base):
    kind = "docx"

    def report(self, path: Path, *allow: str) -> dict:
        return office_checks.check_document(path, self.kind, allow=frozenset(allow))


class DocxTests(DocumentBase):
    def test_clean_document_passes(self) -> None:
        body = (para("Quarterly report") + '<w:bookmarkStart w:id="1" w:name="_Ref1"/>'
                '<w:p><w:fldSimple w:instr=" REF _ref1 \\h "><w:r><w:t>Figure 1</w:t></w:r></w:fldSimple>'
                '<w:hyperlink r:id="web"><w:r><w:t>Site</w:t></w:r></w:hyperlink></w:p>'
                # Files exported from Google Docs carry this in their tables; it is no one's edit.
                '<w:tbl><w:tblGrid><w:gridCol w:w="9"/><w:tblGridChange w:id="0"><w:tblGrid/></w:tblGridChange></w:tblGrid></w:tbl>')
        report = self.report(docx(self.tmp / "clean.docx", body, stories={"header": para("Acme"), "comments": ""},
                                  links=(("web", REL_NS + "/hyperlink", "https://example.com/a", OUTSIDE),)))
        self.assertEqual((report["result"], report["findings"]), ("pass", []), report)

    def test_tracked_changes_fail_in_every_text_part(self) -> None:
        body = ('<w:p><w:ins w:id="1" w:author="A"><w:r><w:t>new</w:t></w:r></w:ins>'
                '<w:del w:id="2" w:author="A"><w:r><w:delText>old</w:delText></w:r></w:del></w:p>'
                '<w:p><w:pPr><w:pPrChange w:id="3" w:author="A"/></w:pPr></w:p>'
                '<w:p><w:moveTo w:id="4" w:author="A"><w:r><w:t>moved</w:t></w:r></w:moveTo></w:p>')
        one = '<w:p><w:ins w:id="9" w:author="A"><w:r><w:t>x</w:t></w:r></w:ins></w:p>'
        report = self.report(docx(self.tmp / "changes.docx", body,
                                  stories={kind: one for kind in ("header", "footer", "footnotes", "endnotes")}))
        self.assertEqual(report["result"], "fail")
        self.assertEqual(self.where(report, "tracked-change"),
                         [f"word/document.xml paragraph {n}" for n in (1, 2, 3)]
                         + [f"word/{kind}.xml paragraph 1" for kind in ("header", "footer", "footnotes", "endnotes")])
        self.assertIn("1 insertion, 1 deletion", report["findings"][0]["message"])

    def test_open_comments_fail_and_resolved_ones_are_advice(self) -> None:
        comments = "".join(f'<w:comment w:id="{n}"><w:p w14:paraId="0000000{n}"><w:r><w:t>note {n}</w:t></w:r></w:p></w:comment>'
                           for n in (1, 2, 3))
        extended = (f'<w15:commentsEx xmlns:w15="{W15_NS}"><w15:commentEx w15:paraId="00000001" w15:done="0"/>'
                    '<w15:commentEx w15:paraId="00000002" w15:done="1"/>'
                    '<w15:commentEx w15:paraId="00000003" w15:paraIdParent="00000002" w15:done="0"/></w15:commentsEx>')
        link = ("ex", "http://schemas.microsoft.com/office/2011/relationships/commentsExtended", "commentsExtended.xml", "")
        path = docx(self.tmp / "comments.docx", para("x"), stories={"comments": comments}, links=(link,),
                    extra={"word/commentsExtended.xml": extended})
        report = self.report(path)
        self.assertEqual((report["result"], self.codes(report)), ("fail", ["comment", "resolved-comment", "resolved-comment"]))
        self.assertIn("note 1", report["findings"][0]["message"])
        allowed = self.report(path, "comment")
        self.assertEqual((allowed["result"], allowed["counts"]["advisory"]), ("pass", 3))

    def test_broken_references_fail(self) -> None:
        def field(instruction: str) -> str:
            half = len(instruction) // 2  # Word splits an instruction over several runs
            return ('<w:p><w:r><w:fldChar w:fldCharType="begin"/></w:r>'
                    f"<w:r><w:instrText>{instruction[:half]}</w:instrText></w:r><w:r><w:instrText>{instruction[half:]}</w:instrText></w:r>"
                    '<w:r><w:fldChar w:fldCharType="separate"/></w:r><w:r><w:t>Table 2</w:t></w:r><w:r><w:fldChar w:fldCharType="end"/></w:r></w:p>')
        body = ("<w:p><w:r><w:t>See Error! Reference </w:t></w:r><w:r><w:t>source not found.</w:t></w:r></w:p>"
                + para("No table of authorities entries found.") + field(" REF _RefGone \\h ") + field(" PAGE ")
                + field(" PAGEREF Kept \\h ") + para("Error! Try again."))
        report = self.report(docx(self.tmp / "refs.docx", body,
                                  stories={"footnotes": '<w:p><w:bookmarkStart w:id="4" w:name="Kept"/></w:p>'}))
        self.assertEqual(report["result"], "fail")
        self.assertEqual(self.where(report, "broken-reference"), [f"word/document.xml paragraph {n}" for n in (1, 2, 3)])
        self.assertIn("_RefGone", report["findings"][2]["message"])

    def test_placeholder_text_and_markers_fail(self) -> None:
        def control(flag: str) -> str:
            return f"<w:sdt><w:sdtPr>{flag}</w:sdtPr><w:sdtContent>{para('Enter the client name')}</w:sdtContent></w:sdt>"
        body = (control("<w:showingPlcHdr/>") + control('<w:showingPlcHdr w:val="0"/>') + control("")
                + para("Lorem ipsum dolor sit amet") + para("Launch date: TBD") + para("TODO LO QUE NECESITAS")
                + para("see src/TODO.md and MY_TODO") + para("Click to tap the card")
                + para("Click to add a user to the group.") + para("Click here to edit your billing address."))
        report = self.report(docx(self.tmp / "placeholders.docx", body, stories={"footer": para("TODO: add the address")}))
        self.assertEqual(report["result"], "fail")
        self.assertEqual(self.where(report, "placeholder-text"), ["word/document.xml paragraph 1", "word/document.xml paragraph 4"])
        self.assertEqual(self.where(report, "todo-marker"), ["word/document.xml paragraph 5", "word/footer.xml paragraph 1"])

    def test_text_in_a_fallback_is_counted_once(self) -> None:
        box = f"<w:txbxContent>{para('TBD')}</w:txbxContent>"
        body = f"<w:p><w:r><mc:AlternateContent><mc:Choice>{box}</mc:Choice><mc:Fallback>{box}</mc:Fallback></mc:AlternateContent></w:r></w:p>"
        self.assertEqual(self.codes(self.report(docx(self.tmp / "box.docx", body))), ["todo-marker"])

    def test_links_that_do_not_travel_fail(self) -> None:
        targets = {"abs": "file:///C:/Work/Budget.xlsx", "rel": "Budget.xlsx", "share": "\\\\server\\x.docx",
                   "host": "http://localhost:3000/", "bare": "www.example.com", "web": "https://example.com", "mail": "mailto:a@example.com",
                   "unused": "file:///gone.docx"}
        links = [(rid, REL_NS + "/hyperlink", target, OUTSIDE) for rid, target in targets.items()]
        links += [("stored", REL_NS + "/image", "media/two.png", ""), ("pic", REL_NS + "/image", "file:///tmp/logo.png", OUTSIDE), ("both", REL_NS + "/image", "file:///tmp/two.png", OUTSIDE),
                  ("ole", REL_NS + "/oleObject", "https://share.example.com/book.xlsx", OUTSIDE)]
        body = ("".join(f'<w:p><w:hyperlink r:id="{rid}"/></w:p>' for rid in targets if rid != "unused")
                + '<a:blip r:link="pic"/><a:blip r:embed="stored" r:link="both"/><w:object r:id="ole"/>'
                + '<w:p><w:fldSimple w:instr="INCLUDETEXT &quot;other.docx&quot;"/><w:fldSimple w:instr="DDEAUTO cmd x"/></w:p>')
        report = self.report(docx(self.tmp / "links.docx", body, links=tuple(links)))
        self.assertEqual(self.codes(report, "gating"), ["linked-content"] + ["local-link"] * 5 + ["linked-media", "linked-content"])
        self.assertEqual(self.codes(report, "advisory"), ["linked-field", "linked-media"])
        self.assertNotIn("gone.docx", json.dumps(report))
        self.assertIn("no https://", next(f["message"] for f in report["findings"] if "www.example" in f["message"]))

    def test_a_linked_picture_with_a_stored_copy_is_advice(self) -> None:
        def picture(stored: str) -> dict:
            body = f'<w:p><w:pict><v:imagedata xmlns:v="urn:schemas-microsoft-com:vml" r:id="{stored}" r:href="web"/></w:pict></w:p>'
            return self.report(docx(self.tmp / "vml.docx", body, links=(
                ("web", REL_NS + "/image", "https://example.com/a.png", OUTSIDE), ("own", REL_NS + "/image", "media/a.png", ""))))
        report = picture("own")
        self.assertEqual((report["result"], self.codes(report)), ("pass", ["linked-media"]))
        self.assertEqual(picture("web")["result"], "fail")  # both names lead outside, so nothing is stored

    def test_a_percent_encoded_part_name_is_read(self) -> None:
        # %31 is 1: the package rules treat both spellings as one name, in the target and in the archive.
        for target, stored in (("header%31.xml", "header1.xml"), ("header1.xml", "header%31.xml"), ("/word/header%31.xml", "header1.xml")):
            with self.subTest(target=target, stored=stored):
                path = docx(self.tmp / "encoded.docx", para("Done"), links=(("h", REL_NS + "/header", target, ""),),
                            extra={f"word/{stored}": word("hdr", para("TODO"))})
                self.assertEqual(self.codes(self.report(path)), ["todo-marker"])

    def test_two_spellings_of_one_part_name_are_refused(self) -> None:
        path = docx(self.tmp / "twice.docx", para("Done"), links=(("h", REL_NS + "/header", "header1.xml", ""),),
                    extra={"word/header1.xml": word("hdr", para("Done")), "word/header%31.xml": word("hdr", para("TODO"))})
        self.assertEqual(self.report(path)["result"], "error")

    def test_a_decoy_part_cannot_mark_a_comment_as_resolved(self) -> None:
        comments = word("comments", '<w:comment w:id="0"><w:p w14:paraId="0A"><w:r><w:t>Check this</w:t></w:r></w:p></w:comment>')
        done = '<x:commentsEx xmlns:x="http://schemas.microsoft.com/office/word/2012/wordml"><x:commentEx x:paraId="0A" x:done="{}"/></x:commentsEx>'
        kind = "http://schemas.microsoft.com/office/2011/relationships/commentsExtended"
        comment = ("c", REL_NS + "/comments", "comments.xml", "")
        parts = {"word/comments.xml": comments, "word/real.xml": done.format(0), "word/decoy.xml": done.format(1)}
        made_up = docx(self.tmp / "decoy.docx", para("Done"), extra=parts, links=(comment, ("d", "urn:x/commentsExtended", "decoy.xml", "")))
        self.assertEqual(self.codes(self.report(made_up)), ["comment"])
        two = docx(self.tmp / "two.docx", para("Done"), extra=parts, links=(comment, ("r", kind, "real.xml", ""), ("d", kind, "decoy.xml", "")))
        self.assertEqual(self.report(two)["result"], "error")

    def test_a_linked_picture_typed_as_a_link_is_still_a_picture(self) -> None:
        path = docx(self.tmp / "typed.docx", '<w:p><w:r><a:blip r:link="x"/></w:r></w:p>',
                    links=(("x", REL_NS + "/hyperlink", "https://example.com/a.png", OUTSIDE),))
        self.assertEqual(self.codes(self.report(path)), ["linked-media"])

    def test_an_id_used_twice_is_refused(self) -> None:
        # Only one of the two parts would be read, and the other one could hold anything.
        path = docx(self.tmp / "id.docx", para("Done"), extra={"word/header1.xml": word("hdr", para("TODO")), "word/header2.xml": word("hdr", para("Done"))},
                    links=(("h", REL_NS + "/header", "header1.xml", ""), ("h", REL_NS + "/header", "header2.xml", "")))
        self.assertEqual(self.report(path)["result"], "error")

    def test_a_named_part_that_is_missing_is_not_a_pass(self) -> None:
        for kind in ("header", "footer", "footnotes", "endnotes", "comments", "diagramData"):
            with self.subTest(kind=kind):
                report = self.report(docx(self.tmp / "gone.docx", para("Done"), links=(("x", f"{REL_NS}/{kind}", "gone.xml", ""),)))
                self.assertEqual((report["result"], self.codes(report)), ("incomplete", ["part-not-read"]))

    def test_a_decoy_main_part_is_refused(self) -> None:
        # A clean part under a made-up type must not be checked in place of the document that Word opens.
        for kind in ("urn:x/officeDocument", REL_NS + "/officeDocument"):
            with self.subTest(kind=kind):
                path = docx(self.tmp / "decoy.docx", para("TODO"), extra={
                    "_rels/.rels": rels([("r1", kind, "word/clean.xml", ""), ("r2", REL_NS + "/officeDocument", "word/document.xml", "")]),
                    "word/clean.xml": word("document", f"<w:body>{para('Done')}</w:body>")})
                self.assertEqual(self.report(path)["result"], "error")

    def test_word_field_errors_in_five_languages(self) -> None:
        # The texts Word itself stores (taken from its language files, Word for Mac).
        for text in ("Error! Not a valid bookmark self-reference.", "Fehler! Verweisquelle konnte nicht gefunden werden.",
                     "Fehler! Kein Text mit angegebener Formatvorlage im Dokument.", "Erreur ! Signet non d\u00e9fini.",
                     "\u00a1Error! Referencia de hiperv\u00ednculo no v\u00e1lida.", "Errore. Il segnalibro non \u00e8 definito."):
            with self.subTest(text=text):
                self.assertEqual(self.codes(self.report(docx(self.tmp / "field.docx", para(text)))), ["broken-reference"])

    def test_a_template_on_another_machine_fails(self) -> None:
        for target, severity in (("file:///C:\\Templates\\Normal.dotm", "advisory"), ("https://example.com/t.dotm", "gating"),
                                 ("file:///\\\\server\\t.dotm", "gating")):
            with self.subTest(target=target):
                report = self.report(docx(self.tmp / "template.docx", para("x"), stories={"settings": '<w:attachedTemplate r:id="t"/>'},
                                          extra={"word/_rels/settings.xml.rels": rels([("t", REL_NS + "/attachedTemplate", target, OUTSIDE)])}))
                self.assertEqual(self.codes(report, severity), ["attached-template"], report)

    def test_the_strict_form_is_read_too(self) -> None:
        path = docx(self.tmp / "strict.docx", '<w:p><w:ins w:id="1"/></w:p>')
        with zipfile.ZipFile(path) as archive:
            parts = {name: archive.read(name).decode("utf-8") for name in archive.namelist()}
        parts["word/document.xml"] = parts["word/document.xml"].replace(W_NS, "http://purl.oclc.org/ooxml/wordprocessingml/main")
        self.assertEqual(self.codes(self.report(package(path, parts))), ["tracked-change"])

    def test_wrong_and_hostile_files_are_errors(self) -> None:
        workbook = build(self.tmp / "book.docx", [("Data", "")])
        self.assertIn("not a .docx", self.report(workbook)["error"])
        text = self.tmp / "text.docx"
        text.write_text("hello", encoding="utf-8")
        self.assertIn("not a .docx", self.report(text)["error"])
        entity = '<!DOCTYPE x [<!ENTITY a "b">]>' + word("document", "<w:body/>")
        bomb = docx(self.tmp / "dtd.docx", "", extra={"word/document.xml": entity})
        self.assertIn("DTD", self.report(bomb)["error"])
        self.assertEqual(self.report(bomb)["result"], "error")
        header = docx(self.tmp / "dtd2.docx", "", stories={"header": ""}, extra={"word/header.xml": entity})
        self.assertIn("DTD", self.report(header)["error"])


def shape(kind: str | None, text: str = "", fill: str = "") -> str:
    placeholder = "" if kind is None else f"<p:ph {kind}/>"
    return (f"<p:sp><p:nvSpPr><p:nvPr>{placeholder}</p:nvPr></p:nvSpPr><p:spPr>{fill}</p:spPr>"
            f"<p:txBody><a:p><a:r><a:t>{text}</a:t></a:r></a:p></p:txBody></p:sp>")


def pptx(path: Path, slides: list[str], *, attributes: str = "", notes: str = "", comments: tuple[str, str] | None = None,
         links: tuple[tuple[str, str, str, str], ...] = ()) -> Path:
    """A minimal presentation; notes, comments and links belong to the first slide."""
    def drawn(root: str, body: str, more: str = "") -> str:
        return f'<p:{root} xmlns:p="{P_NS}" xmlns:a="{A_NS}" xmlns:r="{REL_NS}"{more}>{body}</p:{root}>'
    ids = "".join(f'<p:sldId id="{255 + n}" r:id="s{n}"/>' for n in range(1, len(slides) + 1))
    parts = {"[Content_Types].xml": CONTENT_TYPES,
             "_rels/.rels": rels([("rId1", REL_NS + "/officeDocument", "ppt/presentation.xml", "")]),
             "ppt/presentation.xml": drawn("presentation", f"<p:sldIdLst>{ids}</p:sldIdLst>"),
             # The first slide is stored last, so numbers must come from the slide list.
             "ppt/_rels/presentation.xml.rels": rels([(f"s{n}", REL_NS + "/slide", f"slides/slide{len(slides) + 1 - n}.xml", "")
                                                      for n in range(1, len(slides) + 1)])}
    for n, body in enumerate(slides, start=1):
        parts[f"ppt/slides/slide{len(slides) + 1 - n}.xml"] = drawn("sld", f"<p:cSld><p:spTree>{body}</p:spTree></p:cSld>", attributes if n == 1 else "")
    relations = list(links)
    if notes:
        relations.append(("n", REL_NS + "/notesSlide", "../notesSlides/notesSlide1.xml", ""))
        parts["ppt/notesSlides/notesSlide1.xml"] = drawn("notes", notes)
    if comments:
        relations.append(("c", comments[0], "../comments/comment1.xml", ""))
        parts["ppt/comments/comment1.xml"] = comments[1]
    parts[f"ppt/slides/_rels/slide{len(slides)}.xml.rels"] = rels(relations)
    return package(path, parts)


class PptxTests(DocumentBase):
    kind = "pptx"

    def test_a_named_part_that_is_missing_is_not_a_pass(self) -> None:
        for kind in ("notesSlide", "comments", "diagramData"):
            with self.subTest(kind=kind):
                report = self.report(pptx(self.tmp / "gone.pptx", [""], links=(("x", f"{REL_NS}/{kind}", "../gone.xml", ""),)))
                self.assertEqual((report["result"], self.codes(report)), ("incomplete", ["part-not-read"]))

    def test_clean_presentation_passes(self) -> None:
        body = (shape('type="title"', "Results") + shape('type="sldNum" idx="12"') + shape('type="ftr"') + shape(None)
                + shape('type="pic"', fill='<a:blipFill><a:blip r:embed="x"/></a:blipFill>'))
        report = self.report(pptx(self.tmp / "clean.pptx", [body], notes=shape('type="body"')))
        self.assertEqual((report["result"], report["findings"]), ("pass", []), report)

    def test_empty_layout_placeholders_are_advice(self) -> None:
        slides = [shape('type="title"', "Fine"), shape('type="title"', " ") + shape('idx="1"') + shape('type="pic" idx="2"')]
        path = pptx(self.tmp / "empty.pptx", slides)
        report = self.report(path)
        self.assertEqual((report["result"], self.where(report, "empty-placeholder")), ("pass", ["slide 2"] * 3))
        self.assertEqual(self.codes(report, "gating"), [])

    def test_placeholder_text_on_slides_and_in_notes_fails(self) -> None:
        split = "<p:sp><p:txBody><a:p><a:r><a:t>Price: T</a:t></a:r><a:r><a:t>BD</a:t></a:r></a:p></p:txBody></p:sp>"
        for prompt in ("Click to edit Master title style", "Click icon to add picture", "Tap to add text", "Click or tap here to enter text."):
            report = self.report(pptx(self.tmp / "prompt.pptx", [shape(None, prompt)]))
            self.assertEqual(self.codes(report), ["placeholder-text"], prompt)
        body = shape('type="title"', "Click to add title") + shape(None, "Lorem ipsum dolor") + split
        report = self.report(pptx(self.tmp / "text.pptx", [body], notes=shape('type="body"', "TODO: check the figure")))
        self.assertEqual(self.where(report, "placeholder-text"), ["slide 1", "slide 1"])
        self.assertEqual(self.where(report, "todo-marker"), ["slide 1", "slide 1 notes"])

    def test_both_kinds_of_comment(self) -> None:
        old = f'<p:cmLst xmlns:p="{P_NS}"><p:cm authorId="0" idx="1"><p:text>old style</p:text></p:cm></p:cmLst>'
        modern_ns = "http://schemas.microsoft.com/office/powerpoint/2018/8/main"
        def thread(status: str, text: str) -> str:
            return f'<x:cm id="1"{status}><x:txBody><a:p><a:r><a:t>{text}</a:t></a:r></a:p></x:txBody></x:cm>'
        modern = (f'<x:cmLst xmlns:x="{modern_ns}" xmlns:a="{A_NS}">' + thread("", "open one")
                  + thread(' status="resolved"', "settled") + "</x:cmLst>")
        report = self.report(pptx(self.tmp / "old.pptx", [""], comments=(REL_NS + "/comments", old)))
        self.assertEqual((report["result"], self.codes(report)), ("fail", ["comment"]))
        self.assertIn("old style", report["findings"][0]["message"])
        report = self.report(pptx(self.tmp / "new.pptx", [""], comments=(
            "http://schemas.microsoft.com/office/2018/10/relationships/comments", modern)))
        self.assertEqual(self.codes(report), ["comment", "resolved-comment"])

    def test_linked_media_and_hidden_slides(self) -> None:
        body = '<p:pic><a:videoFile r:link="v"/></p:pic><p:pic><a:videoFile r:link="web"/></p:pic><a:hlinkClick r:id="h"/>'
        report = self.report(pptx(self.tmp / "media.pptx", [body], attributes=' show="0"', links=(
            ("v", REL_NS + "/video", "file:///D:/demo.mp4", OUTSIDE), ("web", REL_NS + "/video", "https://video.example.com/1", OUTSIDE),
            ("h", REL_NS + "/hyperlink", "notes.docx", OUTSIDE))))
        self.assertEqual(self.codes(report, "gating"), ["linked-media", "local-link"])
        self.assertEqual(self.codes(report, "advisory"), ["hidden-slide", "linked-media"])
        self.assertEqual({f["where"] for f in report["findings"]}, {"slide 1"})

    def test_a_part_named_many_times_is_read_once(self) -> None:
        comments = f'<p:cmLst xmlns:p="{P_NS}"><p:cm authorId="0" idx="1"><p:text>note</p:text></p:cm></p:cmLst>'
        again = tuple((f"c{n}", REL_NS + "/comments", "../comments/comment1.xml", "") for n in range(50))
        path = pptx(self.tmp / "again.pptx", [shape(None, "TODO")], comments=(REL_NS + "/comments", comments), links=again)
        with zipfile.ZipFile(path) as archive:
            parts = {name: archive.read(name).decode("utf-8") for name in archive.namelist()}
        main = parts["ppt/presentation.xml"]
        slide = main[main.index("<p:sldId "):main.index("</p:sldIdLst>")]
        parts["ppt/presentation.xml"] = main.replace(slide, slide * 50)
        with mock.patch.object(office_checks, "parse_xml", side_effect=office_checks.parse_xml) as parse:
            report = self.report(package(path, parts))
        self.assertEqual(self.codes(report), ["todo-marker", "comment"])
        self.assertLess(parse.call_count, 20)

    def test_a_missing_slide_part_is_an_error(self) -> None:
        path = pptx(self.tmp / "gone.pptx", [""])
        with zipfile.ZipFile(path) as archive:
            parts = {name: archive.read(name).decode("utf-8") for name in archive.namelist() if name != "ppt/slides/slide1.xml"}
        self.assertEqual(self.report(package(path, parts))["result"], "error")


class CostTests(DocumentBase):
    """Small files built to keep the check busy for a long time."""

    def within(self, path: Path, run) -> dict:
        start = time.monotonic()
        report = run(path)
        self.assertLess(time.monotonic() - start, 8, path.name)
        return report

    def test_pronunciation_marks_and_nested_formulas(self) -> None:
        marks = f'<sst xmlns="{MAIN_NS}"><si>{"<rPh><t>x</t></rPh>" * 20000}<t>CHF 30</t></si></sst>'
        rows = '<row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1"><f>SUM(A1:A2)</f><v>0</v></c></row>'
        path = build(self.tmp / "marks.xlsx", [("Data", rows)], extra={
            "xl/sharedStrings.xml": marks,
            "xl/_rels/workbook.xml.rels": rels([("rId1", WORKSHEET, "worksheets/sheet1.xml", ""),
                                                ("rId2", REL_NS + "/sharedStrings", "sharedStrings.xml", "")])})
        self.assertEqual(self.where(self.within(path, self.check), "text-number"), ["Data!A1"])
        deep = "".join(f'<row r="{n}"><c r="B{n}"><f>{"SUM(" * 1600}1{")" * 1600}</f><v>1</v></c></row>' for n in range(1, 90))
        report = self.within(build(self.tmp / "deep.xlsx", [(f"S{n}", deep) for n in range(12)]), self.check)
        self.assertEqual(report["result"], "pass", report["error"])

    def test_two_sheets_on_one_part_are_refused(self) -> None:
        sheets = "".join(f'<sheet name="S{n}" sheetId="{n}" r:id="rId1"/>' for n in range(1, 3))
        path = build(self.tmp / "twice.xlsx", [("Data", '<c r="A1"><v>1</v></c>')], workbook_xml=(
            f'<workbook xmlns="{MAIN_NS}" xmlns:r="{REL_NS}"><sheets>{sheets}</sheets></workbook>'))
        self.assertEqual(self.check(path)["result"], "error")


class DocumentCliTests(DocumentBase):
    def agentsmith(self, *argv: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(ROOT / "agentsmith.py"), "check", *argv],
                              capture_output=True, text=True, timeout=120, check=False)

    def test_exit_codes_json_and_allow_through_agentsmith(self) -> None:
        clean = docx(self.tmp / "clean.docx", para("Done"))
        draft = docx(self.tmp / "draft.docx", para("Launch: TBD"))
        deck = pptx(self.tmp / "deck.pptx", [shape('type="title"', "Click to add title")])
        self.assertEqual(self.agentsmith("docx", str(clean)).returncode, 0)
        self.assertEqual(self.agentsmith("pptx", str(deck)).returncode, 1)
        self.assertEqual(self.agentsmith("pptx", str(clean)).returncode, 2)
        self.assertEqual(self.agentsmith("docx", str(draft), "--allow", "no-such-code").returncode, 2)
        allowed = self.agentsmith("docx", str(draft), "--allow", "todo-marker")
        self.assertEqual(allowed.returncode, 0, allowed.stdout + allowed.stderr)
        self.assertIn("(allowed)", allowed.stdout)
        result = self.agentsmith("docx", str(clean), str(draft), "--json")
        self.assertEqual(result.returncode, 1, result.stderr)
        data = json.loads(result.stdout)
        self.assertEqual((data["schema_version"], data["check"], data["result"], data["passed"], data["complete"]),
                         (1, "docx", "fail", False, True))
        self.assertEqual([sorted(item) for item in data["files"]],
                         [["complete", "counts", "error", "findings", "omitted", "passed", "path", "result"]] * 2)

    def test_what_a_document_says_is_redacted_and_escaped(self) -> None:
        token = "gh" + "p_" + "a1B2" * 9
        draft = docx(self.tmp / "secret.docx", para(f"TODO {chr(0x202E)} rotate {token}"))
        for extra in ([], ["--json"]):
            result = self.agentsmith("docx", str(draft), *extra)
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertNotIn(token, result.stdout)
            self.assertNotIn(chr(0x202E), result.stdout)

    def test_a_secret_is_redacted_before_the_text_is_shortened(self) -> None:
        # Cut first, half a secret no longer looks like one. Every place that shortens text is aimed at its limit.
        token = "gh" + "p_" + "a1B2" * 9
        seen = token[:10]
        def runs(text: str) -> str:  # Word splits a word over several runs
            return "".join(f"<w:r><w:t>{text[n:n + 7]}</w:t></w:r>" for n in range(0, len(text), 7))
        comment = '<w:comment w:id="1"><w:p>' + runs("x" * 9 + " " + token) + "</w:p></w:comment>"
        body = (para("y" * 50 + " " + token + " lorem ipsum") + para(token + " z TODO " + "w" * 9 + " " + token)
                + para("TODO " + "v" * 20 + " " + token)
                + f'<w:p><w:fldSimple w:instr="LINK {"u" * 55} {token}"/><w:hyperlink r:id="h"/></w:p>')
        document = docx(self.tmp / "secret.docx", body, stories={"comments": comment},
                        links=(("h", REL_NS + "/hyperlink", "file:///" + "t" * 90 + "/" + token, OUTSIDE),))
        formula = f'<c r="A1"><f>Missing!A1&amp;"{"s" * 80} {token}"</f><v>1</v></c><c r="B1" t="e"><v>{"r" * 95} {token}</v></c>'
        workbook = build(self.tmp / "secret.xlsx", [("Data", formula)], names=(
            f'<definedName name="{"q" * 95}.{token}">#REF!</definedName>'))
        for kind, path, count in (("docx", document, 6), ("xlsx", workbook, 3)):
            for extra in ([], ["--json"]):
                with self.subTest(kind=kind, extra=extra):
                    result = self.agentsmith(kind, str(path), *extra)
                    self.assertEqual(result.returncode, 1, result.stderr)
                    self.assertGreaterEqual(result.stdout.count("[RED"), count, result.stdout)  # the tag may be cut
                    self.assertNotIn(seen, result.stdout)
        long = {"path": "/" + "p" * 180 + "/" + token, "result": "error", "error": "e"}
        self.assertNotIn(seen, office_checks.render_text([long], lambda text: text.replace(token, "[REDACTED]")))

    def test_every_gating_code_can_be_allowed(self) -> None:
        source = (ROOT / "office_checks.py").read_text(encoding="utf-8")
        import re
        used = set(re.findall(r'"([a-z]+(?:-[a-z]+)+|comment)", GATING', source))
        listed = {code for codes in office_checks.GATING_CODES.values() for code in codes}
        self.assertEqual((used - listed, listed - used), (set(), {"stale-value"}))  # stale-value picks its severity


if __name__ == "__main__":
    unittest.main()
