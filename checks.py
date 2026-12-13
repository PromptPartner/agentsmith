"""Runnable data checks for `agentsmith check` (standard library only).

Five kinds make the data-crunching gates runnable in a verify phase:

- `reconcile`: row counts (source = output + explained drops) and column sums between two files;
- `schema`: structure, column types, required values and unique values;
- `totals`: a column total, and optionally the row count, against a stated control figure;
- `keys`: primary-key uniqueness and foreign-key coverage between files;
- `traced-record`: one record followed through named files, stage by stage.

Files are read by suffix: `.csv`, `.tsv`/`.tab`, `.json` (an array of objects), `.jsonl`/`.ndjson`
(one object per line). Rows are streamed, except `.json`. Exit codes: 0 passed, 1 failed, 2 could not
run (a missing or undecodable file, an unsupported suffix, a bad option).

Each check module registers its kinds with `register(kinds, redact=...)`: one parser per kind, with
`check_handler` set to a function that takes the parsed arguments and returns the exit code.
`agentsmith.py` calls `register` on every module named in its `CHECK_MODULES`.

This module also serves verification discovery (`discover_data`) and the preset launcher rewrite.
"""

from __future__ import annotations

import argparse
import csv
from dataclasses import dataclass, field
import datetime as dt
from decimal import Decimal, InvalidOperation
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
from typing import Any, Callable, Iterable, Iterator
import unicodedata


SCHEMA_VERSION = 1
FORMATS = {".csv": "csv", ".tsv": "tsv", ".tab": "tsv", ".json": "json", ".jsonl": "jsonl", ".ndjson": "jsonl"}
# A folder argument is walked for line-oriented data only: a `.json` file in a folder is too often
# configuration. Name a `.json` data file explicitly.
WALKED_SUFFIXES = {".csv", ".tsv", ".tab", ".jsonl", ".ndjson"}
SKIPPED_FOLDERS = {
    ".git", ".hg", ".svn", ".tox", ".venv", "__pycache__", "coverage", "dist", "node_modules", "target",
    "vendor", "venv", "site-packages", "tests", "test", "fixtures", "testdata",
}
TYPES = ("string", "integer", "number", "boolean", "date", "datetime")
NUMBER = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?")
INTEGER = re.compile(r"[+-]?\d+")
DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
DATETIME = re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?")
MAX_FINDINGS = 20  # per finding code; the rest are counted, not listed
SHOWN_VALUE_CHARS = 80


class CheckError(Exception):
    """The check could not run: a missing or unreadable file, an unsupported suffix, a bad option."""


@dataclass
class ReadOptions:
    encoding: str = "utf-8-sig"
    delimiter: str | None = None  # CSV only; TSV is always a tab


@dataclass
class Report:
    check: str
    files: list[str] = field(default_factory=list)
    findings: list[dict[str, str]] = field(default_factory=list)
    details: dict[str, Any] = field(default_factory=dict)
    complete: bool = True
    _counts: dict[str, int] = field(default_factory=dict, repr=False)

    @property
    def passed(self) -> bool:
        return self.complete and not self.findings

    def add(self, code: str, message: str) -> None:
        seen = self._counts.get(code, 0)
        self._counts[code] = seen + 1
        if seen < MAX_FINDINGS:
            self.findings.append({"code": code, "message": message})

    def close(self) -> "Report":
        for code, count in sorted(self._counts.items()):
            if count > MAX_FINDINGS:
                self.findings.append({"code": code, "message": f"{count - MAX_FINDINGS} more {code} finding(s) not listed"})
        self._counts = {}
        return self

    def as_json(self) -> dict[str, Any]:
        return {
            "schema_version": SCHEMA_VERSION, "check": self.check, "passed": self.passed, "complete": self.complete,
            "files": self.files, "findings": self.findings, "details": self.details,
        }


def no_redaction(text: str) -> str:
    return text


def shown(value: Any, redact: Callable[[str], str] = no_redaction) -> str:
    """A printable, bounded form of a data value: secrets redacted, control and invisible characters escaped."""
    text = value if isinstance(value, str) else text_of(value) or ""
    text = redact(text)
    escaped = []
    for character in text:
        category = unicodedata.category(character)
        if category in {"Cc", "Cf", "Zl", "Zp", "Co", "Cs"}:
            code = ord(character)
            escaped.append(f"\\x{code:02x}" if code < 0x100 else f"\\u{code:04x}" if code < 0x10000 else f"\\U{code:08x}")
        else:
            escaped.append(character)
    result = "".join(escaped)
    return result if len(result) <= SHOWN_VALUE_CHARS else result[:SHOWN_VALUE_CHARS - 3] + "..."


# ── reading ──────────────────────────────────────────────────────────────────────────────────────


def text_of(value: Any) -> str | None:
    """The canonical text of a cell: None when missing or empty, else a stripped string."""
    if value is None:
        return None
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, Decimal)):
        return str(value)
    if isinstance(value, float):
        return repr(value)
    if isinstance(value, (list, dict)):
        return json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)
    text = str(value).strip()
    return text or None


def number_of(value: Any) -> Decimal | None:
    """A cell as an exact decimal, or None when it is not a finite plain number."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, Decimal)):
        number = Decimal(value)
        return number if number.is_finite() else None
    text = text_of(value)
    if text is None or not NUMBER.fullmatch(text):
        return None
    try:
        return Decimal(text)
    except InvalidOperation:
        return None


def data_format(path: Path) -> str:
    kind = FORMATS.get(path.suffix.lower())
    if kind is None:
        supported = ", ".join(sorted(FORMATS))
        raise CheckError(f"{path}: unsupported file type {path.suffix or '(none)'}; supported: {supported}")
    return kind


class Table:
    """One data file: its columns and a single pass over its rows. Structural defects become findings."""

    def __init__(self, path: Path, options: ReadOptions, report: Report) -> None:
        self.path = path
        self.name = str(path)
        self.options = options
        self.report = report
        self.format = data_format(path)
        if not path.is_file():
            raise CheckError(f"{path}: no such file")
        self.columns: list[str] = []
        self.rows = 0
        self._json_rows: list[Any] | None = None
        if self.format in {"csv", "tsv"}:
            self._open_csv_header()
        elif self.format == "json":
            self._load_json()

    # CSV and TSV
    def _open_csv_header(self) -> None:
        delimiter = "\t" if self.format == "tsv" else (self.options.delimiter or ",")
        try:
            self._handle = self.path.open("r", encoding=self.options.encoding, newline="")
            self._reader = csv.reader(self._handle, delimiter=delimiter)
            header = next((row for row in self._reader if row), None)
        except (UnicodeDecodeError, LookupError) as exc:
            self._close()
            raise CheckError(f"{self.path}: cannot decode as {self.options.encoding}: {exc}") from exc
        except csv.Error as exc:
            self.report.add("csv-error", f"{self.name}: {exc}")
            header = None
        except OSError as exc:
            raise CheckError(f"{self.path}: cannot read: {exc}") from exc
        if header is None:
            self.report.add("empty-file", f"{self.name}: no header row")
            self._close()
            return
        self.columns = [name.strip() for name in header]
        self._check_header()

    def _check_header(self) -> None:
        seen: set[str] = set()
        for index, name in enumerate(self.columns, 1):
            if not name:
                self.report.add("empty-column-name", f"{self.name}: column {index} has no name")
            elif name in seen:
                self.report.add("duplicate-column", f"{self.name}: column {shown(name)} appears more than once")
            seen.add(name)

    def _close(self) -> None:
        handle = getattr(self, "_handle", None)
        if handle is not None:
            handle.close()
            self._handle = None

    def _csv_rows(self) -> Iterator[tuple[int, dict[str, Any]]]:
        if getattr(self, "_handle", None) is None:
            return
        width = len(self.columns)
        number = 0
        try:
            for row in self._reader:
                if not row:
                    continue  # a blank line is not a row
                number += 1
                if len(row) != width:
                    self.report.add("ragged-row", f"{self.name}: row {number} has {len(row)} field(s), the header has {width}")
                yield number, dict(zip(self.columns, row))
        except UnicodeDecodeError as exc:
            raise CheckError(f"{self.path}: cannot decode as {self.options.encoding}: {exc}") from exc
        except csv.Error as exc:
            self.report.add("csv-error", f"{self.name}: row {number + 1}: {exc}")
        finally:
            self.rows = number
            self._close()

    # JSON and JSON Lines
    def _decode(self, text: str) -> Any:
        def refuse(constant: str) -> Any:
            raise ValueError(f"non-finite number {constant}")
        return json.loads(text, parse_float=Decimal, parse_constant=refuse)

    def _load_json(self) -> None:
        try:
            text = self.path.read_text(encoding=self.options.encoding)
        except (UnicodeDecodeError, LookupError) as exc:
            raise CheckError(f"{self.path}: cannot decode as {self.options.encoding}: {exc}") from exc
        except OSError as exc:
            raise CheckError(f"{self.path}: cannot read: {exc}") from exc
        if not text.strip():
            self.report.add("empty-file", f"{self.name}: empty file")
            self._json_rows = []
            return
        try:
            data = self._decode(text)
        except ValueError as exc:
            self.report.add("invalid-json", f"{self.name}: {exc}")
            self._json_rows = []
            return
        if not isinstance(data, list):
            self.report.add("not-an-array", f"{self.name}: the top level is not an array of objects")
            self._json_rows = []
            return
        self._json_rows = data
        self.columns = self._union_columns(item for item in data if isinstance(item, dict))

    @staticmethod
    def _union_columns(objects: Iterable[dict[str, Any]]) -> list[str]:
        columns: dict[str, None] = {}
        for item in objects:
            for key in item:
                columns.setdefault(str(key), None)
        return list(columns)

    def _json_array_rows(self) -> Iterator[tuple[int, dict[str, Any]]]:
        number = 0
        for item in self._json_rows or []:
            number += 1
            if not isinstance(item, dict):
                self.report.add("not-an-object", f"{self.name}: row {number} is not an object")
                continue
            yield number, item
        self.rows = number

    def _jsonl_rows(self) -> Iterator[tuple[int, dict[str, Any]]]:
        number = 0
        try:
            with self.path.open("r", encoding=self.options.encoding) as handle:
                for line_number, line in enumerate(handle, 1):
                    if not line.strip():
                        continue
                    number += 1
                    try:
                        item = self._decode(line)
                    except ValueError as exc:
                        self.report.add("invalid-json", f"{self.name}: line {line_number}: {exc}")
                        continue
                    if not isinstance(item, dict):
                        self.report.add("not-an-object", f"{self.name}: line {line_number} is not an object")
                        continue
                    for key in item:
                        if key not in self._seen_columns:
                            self._seen_columns[key] = None
                    yield number, item
        except (UnicodeDecodeError, LookupError) as exc:
            raise CheckError(f"{self.path}: cannot decode as {self.options.encoding}: {exc}") from exc
        except OSError as exc:
            raise CheckError(f"{self.path}: cannot read: {exc}") from exc
        if number == 0:
            self.report.add("empty-file", f"{self.name}: no rows")
        self.rows = number
        self.columns = list(self._seen_columns)

    def iter_rows(self) -> Iterator[tuple[int, dict[str, Any]]]:
        """One pass over the data rows as (row number, {column: value})."""
        if self.format in {"csv", "tsv"}:
            return self._csv_rows()
        if self.format == "json":
            return self._json_array_rows()
        self._seen_columns: dict[str, None] = {}
        return self._jsonl_rows()

    def known_columns(self) -> list[str]:
        """Columns known before reading rows (CSV header); JSON Lines learn theirs while reading."""
        return self.columns

    def require_columns(self, names: Iterable[str]) -> list[str]:
        """Names missing from a CSV header or a JSON array; JSON Lines are checked after the pass."""
        return [name for name in names if name not in self.columns]


def open_table(path: Path | str, options: ReadOptions, report: Report) -> Table:
    table = Table(Path(path), options, report)
    report.files.append(table.name)
    return table


def read_all(table: Table) -> list[tuple[int, dict[str, Any]]]:
    return list(table.iter_rows())


def missing_columns(table: Table, names: Iterable[str], report: Report) -> list[str]:
    missing = [name for name in names if name not in table.columns]
    for name in missing:
        report.add("missing-column", f"{table.name}: no column {shown(name)}")
    return missing


# ── option parsing ───────────────────────────────────────────────────────────────────────────────


def parse_tolerance(value: str | None) -> tuple[Decimal, bool]:
    """Return (amount, relative). `0.01` is absolute; `0.5%` is relative to the expected figure."""
    text = (value or "0").strip()
    relative = text.endswith("%")
    number = number_of(text[:-1] if relative else text)
    if number is None or number < 0:
        raise CheckError(f"tolerance must be a non-negative number or percentage, got {value!r}")
    return number, relative


def within(actual: Decimal, expected: Decimal, tolerance: tuple[Decimal, bool]) -> bool:
    amount, relative = tolerance
    allowed = abs(expected) * amount / 100 if relative else amount
    return abs(actual - expected) <= allowed


def describe_tolerance(tolerance: tuple[Decimal, bool]) -> str:
    amount, relative = tolerance
    return f"{amount}%" if relative else str(amount)


def split_assignment(value: str, flag: str) -> tuple[str, str]:
    name, separator, rest = value.partition("=")
    if not separator or not name.strip() or not rest.strip():
        raise CheckError(f"{flag} expects NAME=VALUE, got {value!r}")
    return name.strip(), rest.strip()


def column_sum(rows: Iterable[tuple[int, dict[str, Any]]], column: str, table: Table,
               report: Report) -> tuple[Decimal, int]:
    """Sum one column exactly. Empty cells are skipped and counted; text in a number column is a finding."""
    total = Decimal(0)
    empty = 0
    for number, row in rows:
        value = row.get(column)
        if text_of(value) is None:
            empty += 1
            continue
        amount = number_of(value)
        if amount is None:
            report.add("not-a-number", f"{table.name}: row {number}: {shown(column)} is '{shown(value)}', not a number")
            continue
        total += amount
    return total, empty


# ── the five kinds ───────────────────────────────────────────────────────────────────────────────


def check_reconcile(source: Path | str, output: Path | str, *, drops: int = 0, sums: Iterable[str] = (),
                    tolerance: str | None = None, options: ReadOptions | None = None) -> Report:
    options = options or ReadOptions()
    report = Report("reconcile")
    if drops < 0:
        raise CheckError("--drops must not be negative")
    limit = parse_tolerance(tolerance)
    pairs = []
    for item in sums:
        source_column, _, output_column = item.partition("=")
        pairs.append((source_column.strip(), (output_column or source_column).strip()))
    source_table = open_table(source, options, report)
    output_table = open_table(output, options, report)
    source_rows = read_all(source_table)
    output_rows = read_all(output_table)
    source_count, output_count = len(source_rows), len(output_rows)
    report.details.update({"source_rows": source_count, "output_rows": output_count, "drops": drops, "sums": []})
    if source_count != output_count + drops:
        gap = source_count - output_count - drops
        noun = "row" if abs(gap) == 1 else "rows"
        what = f"{gap} {noun} unaccounted for" if gap > 0 else f"{-gap} {noun} more than expected"
        report.add("row-count-mismatch",
                   f"source has {source_count} rows, output {output_count} plus {drops} explained drop(s): {what}")
    for source_column, output_column in pairs:
        if missing_columns(source_table, [source_column], report) or missing_columns(output_table, [output_column], report):
            continue
        source_total, source_empty = column_sum(source_rows, source_column, source_table, report)
        output_total, output_empty = column_sum(output_rows, output_column, output_table, report)
        report.details["sums"].append({
            "source_column": source_column, "output_column": output_column, "source": str(source_total),
            "output": str(output_total), "source_empty": source_empty, "output_empty": output_empty,
        })
        if not within(output_total, source_total, limit):
            report.add("sum-mismatch",
                       f"sum of {shown(source_column)}: source {source_total}, output {output_total} "
                       f"({shown(output_column)}), difference {output_total - source_total}, "
                       f"tolerance {describe_tolerance(limit)}")
    return report.close()


def parse_column_spec(value: str) -> tuple[str, str | None]:
    name, separator, kind = value.rpartition(":")
    if separator and kind in TYPES and name:
        return name, kind
    if separator and name and re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", kind):
        raise CheckError(f"--column {value!r}: unknown type {kind!r}; types: {', '.join(TYPES)}")
    return value, None


def matches_type(value: Any, kind: str) -> bool:
    if kind == "string":
        return True
    if kind == "boolean":
        return isinstance(value, bool) or (isinstance(value, str) and value.strip().lower() in {"true", "false"})
    if isinstance(value, bool):
        return False
    if kind == "integer":
        return isinstance(value, int) or (isinstance(value, str) and INTEGER.fullmatch(value.strip()) is not None)
    if kind == "number":
        return number_of(value) is not None
    text = text_of(value) or ""
    try:
        if kind == "date":
            return DATE.fullmatch(text) is not None and dt.date.fromisoformat(text) is not None
        if kind == "datetime":
            return DATETIME.fullmatch(text) is not None and dt.datetime.fromisoformat(text.replace("Z", "+00:00")) is not None
    except ValueError:
        return False
    return False


def walk_data_files(folder: Path) -> list[Path]:
    """Line-oriented data files under a folder; hidden, tool and test folders are skipped; no links."""
    found: list[Path] = []
    for directory, names, files in os.walk(folder, followlinks=False):
        current = Path(directory)
        names[:] = sorted(name for name in names
                          if not name.startswith(".") and name.lower() not in SKIPPED_FOLDERS
                          and not (current / name).is_symlink())
        for name in sorted(files):
            path = current / name
            if name.startswith(".") or path.is_symlink() or path.suffix.lower() not in WALKED_SUFFIXES:
                continue
            found.append(path)
    return found


def check_schema(paths: Iterable[Path | str], *, columns: Iterable[str] = (), required: Iterable[str] = (),
                 unique: Iterable[str] = (), exact: bool = False, options: ReadOptions | None = None) -> Report:
    options = options or ReadOptions()
    report = Report("schema")
    specs = [parse_column_spec(item) for item in columns]
    required, unique = list(required), list(unique)
    declared = [name for name, _ in specs]
    files: list[Path] = []
    for item in paths:
        path = Path(item)
        if path.is_dir():
            files.extend(walk_data_files(path))
        else:
            files.append(path)
    if not files:
        raise CheckError("no data file to check (a folder is searched for .csv, .tsv, .tab, .jsonl and .ndjson)")
    tables = [open_table(path, options, report) for path in files]  # every path is validated before any row is read
    for table in tables:
        expected = list(dict.fromkeys([*declared, *required, *unique]))
        streamed = table.format == "jsonl"
        if not streamed:
            missing_columns(table, expected, report)
        seen_values: dict[str, dict[str, int]] = {name: {} for name in unique}
        empty: dict[str, int] = {name: 0 for name in required}
        for number, row in table.iter_rows():
            for name, kind in specs:
                value = row.get(name)
                if kind and text_of(value) is not None and not matches_type(value, kind):
                    report.add("wrong-type", f"{table.name}: row {number}: {shown(name)} is '{shown(value)}', not {kind}")
            for name in required:
                if text_of(row.get(name)) is None:
                    empty[name] += 1
                    report.add("missing-value", f"{table.name}: row {number}: {shown(name)} is empty")
            for name in unique:
                text = text_of(row.get(name))
                if text is None:
                    continue
                first = seen_values[name].get(text)
                if first is not None:
                    report.add("duplicate-value",
                               f"{table.name}: row {number}: {shown(name)} '{shown(text)}' already in row {first}")
                else:
                    seen_values[name][text] = number
        if streamed:
            missing_columns(table, expected, report)
        if exact:
            for name in table.columns:
                if name not in declared:
                    report.add("unexpected-column", f"{table.name}: column {shown(name)} is not declared")
        report.details.setdefault("rows", {})[table.name] = table.rows
    return report.close()


def check_totals(path: Path | str, *, expect: Iterable[str] = (), rows: int | None = None,
                 tolerance: str | None = None, options: ReadOptions | None = None) -> Report:
    options = options or ReadOptions()
    report = Report("totals")
    targets = []
    for item in expect:
        column, figure = split_assignment(item, "--expect")
        number = number_of(figure)
        if number is None:
            raise CheckError(f"--expect {item!r}: {figure!r} is not a number")
        targets.append((column, number))
    if not targets and rows is None:
        raise CheckError("totals needs at least one --expect COLUMN=FIGURE or --rows N")
    limit = parse_tolerance(tolerance)
    table = open_table(path, options, report)
    data = read_all(table)
    report.details.update({"rows": len(data), "totals": []})
    if rows is not None and len(data) != rows:
        report.add("row-count-mismatch", f"{table.name}: {len(data)} rows, expected {rows}")
    for column, figure in targets:
        if missing_columns(table, [column], report):
            continue
        total, empty = column_sum(data, column, table, report)
        report.details["totals"].append({"column": column, "total": str(total), "expected": str(figure), "empty": empty})
        if not within(total, figure, limit):
            report.add("total-mismatch",
                       f"{table.name}: total of {shown(column)} is {total}, expected {figure} "
                       f"(difference {total - figure}, tolerance {describe_tolerance(limit)})")
    return report.close()


def parse_reference(value: str) -> tuple[str, Path, str]:
    column, target = split_assignment(value, "--references")
    file_part, separator, other_column = target.rpartition(":")
    if not separator or not file_part or not other_column or other_column.startswith(("\\", "/")):
        raise CheckError(f"--references expects COLUMN=FILE:COLUMN, got {value!r}")
    return column, Path(file_part), other_column


def check_keys(path: Path | str, *, key: Iterable[str] = (), references: Iterable[str] = (),
               options: ReadOptions | None = None) -> Report:
    options = options or ReadOptions()
    report = Report("keys")
    key_columns = list(key)
    links = [parse_reference(item) for item in references]
    if not key_columns and not links:
        raise CheckError("keys needs --key COLUMN (repeat for a composite key) or --references COLUMN=FILE:COLUMN")
    table = open_table(path, options, report)
    others = [(column, open_table(file, options, report), other) for column, file, other in links]
    data = read_all(table)
    if key_columns and not missing_columns(table, key_columns, report):
        seen: dict[tuple[str, ...], int] = {}
        duplicates = 0
        for number, row in data:
            parts = tuple(text_of(row.get(name)) for name in key_columns)
            if any(part is None for part in parts):
                report.add("missing-key", f"{table.name}: row {number}: key {', '.join(map(shown, key_columns))} is empty")
                continue
            first = seen.get(parts)  # type: ignore[arg-type]
            if first is not None:
                duplicates += 1
                report.add("duplicate-key", f"{table.name}: row {number}: key {', '.join(shown(part) for part in parts)} "
                                            f"already in row {first}")
            else:
                seen[parts] = number  # type: ignore[index]
        report.details["unique_keys"] = len(seen)
        report.details["duplicate_rows"] = duplicates
    for column, other, other_column in others:
        other_rows = read_all(other)  # JSON Lines learn their columns while reading
        if missing_columns(table, [column], report) or missing_columns(other, [other_column], report):
            continue
        known = {text_of(row.get(other_column)) for _, row in other_rows}
        known.discard(None)
        orphans = 0
        for number, row in data:
            value = text_of(row.get(column))
            if value is not None and value not in known:
                orphans += 1
                report.add("orphan-reference", f"{table.name}: row {number}: {shown(column)} '{shown(value)}' "
                                               f"is not in {other.name} {shown(other_column)}")
        report.details.setdefault("references", []).append(
            {"column": column, "file": other.name, "other_column": other_column, "orphans": orphans})
    return report.close()


def values_equal(actual: Any, expected: str) -> bool:
    left, right = number_of(actual), number_of(expected)
    if left is not None and right is not None:
        return left == right
    return text_of(actual) == expected.strip()


def check_traced_record(paths: Iterable[Path | str], *, key: Iterable[str], value: str,
                        expect: Iterable[str] = (), allow_fanout: bool = False, options: ReadOptions | None = None,
                        redact: Callable[[str], str] = no_redaction) -> Report:
    options = options or ReadOptions()
    report = Report("traced-record")
    files = [Path(item) for item in paths]
    keys = list(key)
    if not files:
        raise CheckError("traced-record needs at least one file")
    if len(keys) not in {1, len(files)}:
        raise CheckError(f"give one --key for every file or one for all: {len(keys)} key(s) for {len(files)} file(s)")
    keys = keys * len(files) if len(keys) == 1 else keys
    wanted = value.strip()
    expectations = [split_assignment(item, "--expect") for item in expect]
    tables = [open_table(path, options, report) for path in files]
    stages: list[dict[str, Any]] = []
    previous = None
    last_rows: list[dict[str, Any]] = []
    for table, column in zip(tables, keys):
        matched = [(number, row) for number, row in table.iter_rows() if text_of(row.get(column)) == wanted]
        if column not in table.columns:
            report.add("missing-column", f"{table.name}: no column {shown(column, redact)}")
        stages.append({
            "file": table.name, "key": column, "rows": len(matched),
            "row_numbers": [number for number, _ in matched][:MAX_FINDINGS],
            "first": {str(name): shown(cell, redact) for name, cell in matched[0][1].items()} if matched else None,
        })
        if not matched:
            report.add("record-missing", f"{table.name}: no row with {shown(column, redact)} = '{shown(wanted, redact)}'"
                                         f"{'' if previous is None else f' (it was in {previous[0]})'}")
        elif previous is not None and len(matched) > previous[1] and not allow_fanout:
            report.add("fan-out", f"{table.name}: {len(matched)} rows with {shown(column, redact)} = "
                                  f"'{shown(wanted, redact)}', up from {previous[1]} in {previous[0]}; "
                                  "a join may have multiplied it (pass --allow-fanout if this is intended)")
        if matched:
            previous = (table.name, len(matched))
        last_rows = [row for _, row in matched]
    report.details.update({"value": shown(wanted, redact), "stages": stages})
    if expectations and last_rows:
        final = tables[-1]
        for column, expected in expectations:
            if column not in final.columns:
                report.add("missing-column", f"{final.name}: no column {shown(column, redact)}")
                continue
            for row in last_rows:
                actual = row.get(column)
                if not values_equal(actual, expected):
                    report.add("expectation-failed",
                               f"{final.name}: {shown(column, redact)} is '{shown(actual, redact)}', "
                               f"expected '{shown(expected, redact)}'")
    return report.close()


# ── command line ─────────────────────────────────────────────────────────────────────────────────


def add_common_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--json", action="store_true", help="print a schema-versioned JSON report")
    parser.add_argument("--encoding", default="utf-8-sig", help="text encoding of every file (default: UTF-8, BOM allowed)")
    parser.add_argument("--delimiter", help="field delimiter for .csv files (default: comma; .tsv is always a tab)")


def read_options(args: argparse.Namespace) -> ReadOptions:
    delimiter = getattr(args, "delimiter", None)
    if delimiter is not None and len(delimiter) != 1:
        raise CheckError("--delimiter must be one character")
    return ReadOptions(encoding=args.encoding, delimiter=delimiter)


def render_text(report: Report, redact: Callable[[str], str]) -> str:
    state = "passed" if report.passed else ("could not run" if not report.complete else "FAILED")
    lines = [f"check {report.check}: {state}"]
    for name in report.files:
        lines.append(f"  file: {shown(name, redact)}")
    for finding in report.findings:
        lines.append(f"  - [{finding['code']}] {redact(finding['message'])}")
    if report.check == "traced-record":
        for stage in report.details.get("stages", []):
            lines.append(f"  stage {shown(stage['file'], redact)}: {stage['rows']} row(s)")
            if stage.get("first"):
                cells = ", ".join(f"{name}={cell}" for name, cell in stage["first"].items())
                lines.append(f"    first: {cells}")
    return "\n".join(lines) + "\n"


def redact_report(report: Report, redact: Callable[[str], str]) -> Report:
    report.findings = [{"code": item["code"], "message": redact(item["message"])} for item in report.findings]
    report.files = [redact(name) for name in report.files]
    return report


def emit(report: Report, args: argparse.Namespace, redact: Callable[[str], str] = no_redaction) -> int:
    """Print the report (text, or JSON with --json) and return the exit code: 0, 1, or 2."""
    report = redact_report(report, redact)
    text = (json.dumps(report.as_json(), indent=2, ensure_ascii=True) + "\n") if args.json else render_text(report, no_redaction)
    stream = getattr(sys.stdout, "buffer", None)
    if stream is None:
        sys.stdout.write(text)
    else:
        sys.stdout.flush()
        stream.write(text.encode(sys.stdout.encoding or "utf-8", "backslashreplace") if not args.json else text.encode("ascii"))
        stream.flush()
    if not report.complete:
        return 2
    return 0 if report.passed else 1


def handler(kind: str, run: Callable[[argparse.Namespace, ReadOptions, Callable[[str], str]], Report],
            redact: Callable[[str], str]) -> Callable[[argparse.Namespace], int]:
    def handle(args: argparse.Namespace) -> int:
        try:
            report = run(args, read_options(args), redact)
        except CheckError as exc:
            report = Report(kind, complete=False)
            report.findings.append({"code": "could-not-run", "message": str(exc)})
        return emit(report, args, redact)
    return handle


def register(kinds: Any, *, redact: Callable[[str], str] = no_redaction) -> None:
    """Add the five data-check kinds to `agentsmith check`."""
    reconcile = kinds.add_parser(
        "reconcile", help="row counts and column sums between a source and an output",
        description="Pass when the source has as many rows as the output plus the explained drops, and each "
                    "--sum column totals the same in both files within the tolerance.")
    reconcile.add_argument("source", help="the input file")
    reconcile.add_argument("output", help="the output file")
    reconcile.add_argument("--drops", type=int, default=0, help="rows the step is expected to drop (default 0)")
    reconcile.add_argument("--sum", action="append", default=[], metavar="COLUMN[=OUTPUT_COLUMN]",
                           help="a column whose total must match; repeatable")
    reconcile.add_argument("--tolerance", help="allowed difference: absolute (0.01) or relative (0.5%%); default 0")
    reconcile.set_defaults(check_handler=handler("reconcile", lambda args, options, _: check_reconcile(
        args.source, args.output, drops=args.drops, sums=args.sum, tolerance=args.tolerance, options=options), redact))

    schema = kinds.add_parser(
        "schema", help="structure, column types, required and unique values",
        description="Always checks structure: the file parses, column names are unique and not empty, every "
                    "CSV row has the header's width, every JSON row is an object. A folder is searched for "
                    ".csv, .tsv, .tab, .jsonl and .ndjson files, skipping hidden, test and tool folders. "
                    f"Types: {', '.join(TYPES)}.")
    schema.add_argument("paths", nargs="+", metavar="FILE_OR_FOLDER")
    schema.add_argument("--column", action="append", default=[], metavar="NAME[:TYPE]",
                        help="a column that must exist, optionally with a type; repeatable")
    schema.add_argument("--required", action="append", default=[], metavar="NAME", help="no empty value; repeatable")
    schema.add_argument("--unique", action="append", default=[], metavar="NAME", help="no repeated value; repeatable")
    schema.add_argument("--exact", action="store_true", help="fail on any column not named by --column")
    schema.set_defaults(check_handler=handler("schema", lambda args, options, _: check_schema(
        args.paths, columns=args.column, required=args.required, unique=args.unique, exact=args.exact,
        options=options), redact))

    totals = kinds.add_parser(
        "totals", help="a column total against a stated control figure",
        description="Pass when each --expect column totals the stated figure within the tolerance, and the "
                    "file has --rows rows when given. Empty cells are skipped and counted; text is a finding.")
    totals.add_argument("file")
    totals.add_argument("--expect", action="append", default=[], metavar="COLUMN=FIGURE", help="repeatable")
    totals.add_argument("--rows", type=int, help="the expected number of data rows")
    totals.add_argument("--tolerance", help="allowed difference: absolute (0.01) or relative (0.5%%); default 0")
    totals.set_defaults(check_handler=handler("totals", lambda args, options, _: check_totals(
        args.file, expect=args.expect, rows=args.rows, tolerance=args.tolerance, options=options), redact))

    keys = kinds.add_parser(
        "keys", help="primary-key uniqueness and foreign-key coverage",
        description="--key columns together must be filled and unique in every row (repeat --key for a "
                    "composite key). Each --references COLUMN=FILE:COLUMN requires every filled value to "
                    "exist in the other file's column.")
    keys.add_argument("file")
    keys.add_argument("--key", action="append", default=[], metavar="COLUMN")
    keys.add_argument("--references", action="append", default=[], metavar="COLUMN=FILE:COLUMN")
    keys.set_defaults(check_handler=handler("keys", lambda args, options, _: check_keys(
        args.file, key=args.key, references=args.references, options=options), redact))

    traced = kinds.add_parser(
        "traced-record", help="follow one record through named files, stage by stage",
        description="Find the record whose --key equals --value in each file, in order. Fail when it is "
                    "missing at a stage, when it has more rows than at the previous stage (a fan-out) unless "
                    "--allow-fanout, or when an --expect does not hold in the last file. Give one --key for "
                    "all files or one per file, in order.")
    traced.add_argument("paths", nargs="+", metavar="FILE")
    traced.add_argument("--key", action="append", required=True, metavar="COLUMN")
    traced.add_argument("--value", required=True, help="the key value of the record to follow")
    traced.add_argument("--expect", action="append", default=[], metavar="COLUMN=VALUE",
                        help="a value the record must have in the last file; numbers compare as numbers")
    traced.add_argument("--allow-fanout", action="store_true")
    traced.set_defaults(check_handler=handler("traced-record", lambda args, options, redaction: check_traced_record(
        args.paths, key=args.key, value=args.value, expect=args.expect, allow_fanout=args.allow_fanout,
        options=options, redact=redaction), redact))
    for parser in (reconcile, schema, totals, keys, traced):
        add_common_options(parser)


# ── the project's launcher (presets and proposals) ───────────────────────────────────────────────

POSIX_LAUNCHER = "./.agentsmith/agentsmith"
WINDOWS_LAUNCHER = ".agentsmith\\agentsmith.cmd"


def project_launcher(target: Path, *, windows: bool | None = None) -> str:
    """The command that runs this project's AgentSmith from its root: the installed launcher, else the CLI on PATH."""
    windows = os.name == "nt" if windows is None else windows
    if windows and (target / ".agentsmith" / "agentsmith.cmd").is_file():
        return WINDOWS_LAUNCHER
    if not windows and (target / ".agentsmith" / "agentsmith").is_file():
        return POSIX_LAUNCHER
    return "agentsmith"


def launcher_command(target: Path, *arguments: str, windows: bool | None = None) -> str:
    windows = os.name == "nt" if windows is None else windows
    parts = [project_launcher(target, windows=windows), *arguments]
    return subprocess.list2cmdline(parts) if windows else shlex.join(parts)


def preset_for_target(text: str, target: Path, *, windows: bool | None = None) -> str:
    """Presets name the POSIX Python-install launcher; write the one this target and platform can run."""
    launcher = project_launcher(target, windows=windows)
    return text if launcher == POSIX_LAUNCHER else text.replace(POSIX_LAUNCHER + " ", launcher + " ")


# ── verification discovery ───────────────────────────────────────────────────────────────────────

CHECK_CATEGORIES = {
    "schema": "lint_static_analysis",
    "reconcile": "unit_integration_tests",
    "totals": "unit_integration_tests",
    "keys": "unit_integration_tests",
    "traced-record": "real_path_exercise",
}
HAND_WRITTEN_KINDS = {"reconcile", "totals", "keys", "traced-record"}
DATA_FOLDER_NAMES = {"data", "datasets", "dataset", "raw", "processed", "staging", "output", "outputs",
                     "exports", "export", "input", "inputs", "warehouse"}
BINARY_SUFFIXES = {".parquet": "Parquet", ".feather": "Feather", ".arrow": "Arrow", ".avro": "Avro", ".orc": "ORC"}
DATA_EVIDENCE_LIMIT = 50
PROPOSAL_ROOT_LIMIT = 10


def check_kind(arguments: list[str]) -> str | None:
    """The kind when a command runs `agentsmith check <kind>` through any AgentSmith launcher."""
    if len(arguments) < 3:
        return None
    program = arguments[0].strip('"').replace("\\", "/").rsplit("/", 1)[-1].lower()
    if program not in {"agentsmith", "agentsmith.cmd", "agentsmith.exe"} or arguments[1].lower() != "check":
        return None
    kind = arguments[2].lower()
    return kind if kind in CHECK_CATEGORIES else None


def command_check_kind(command: str, *, posix: bool | None = None) -> str | None:
    posix = os.name != "nt" if posix is None else posix
    try:
        arguments = [item.strip('"') for item in shlex.split(command, posix=posix)]
    except ValueError:
        return None
    return check_kind(arguments)


def data_signal(relative: Path) -> str | None:
    """Describe a file that marks data work, or None. Discovery reads no bytes of these files."""
    name = relative.name.lower()
    suffix = relative.suffix.lower()
    if name == "dbt_project.yml":
        return "dbt project file (not run by discovery)"
    if suffix in {".csv", ".tsv", ".tab"}:
        return "delimited data file (rows not read by discovery)"
    if suffix in {".jsonl", ".ndjson"}:
        return "JSON Lines data file (rows not read by discovery)"
    if suffix == ".json" and any(part.lower() in DATA_FOLDER_NAMES for part in relative.parts[:-1]):
        return "JSON file in a data folder (check it by name: check schema FILE)"
    if suffix in BINARY_SUFFIXES:
        return f"{BINARY_SUFFIXES[suffix]} data file (not inspected: no standard-library reader)"
    if suffix == ".ipynb":
        return "notebook (not run by discovery)"
    if suffix == ".sql":
        return "SQL source (not run by discovery)"
    return None


def discover_data(target: Path) -> dict[str, Any]:
    """Data signals under the target, the tabular files among them, and the roots a structure check covers."""
    signals: list[tuple[str, str]] = []
    tabular: list[str] = []
    for directory, names, files in os.walk(target, followlinks=False):
        current = Path(directory)
        names[:] = sorted(name for name in names
                          if not name.startswith(".") and name.lower() not in SKIPPED_FOLDERS
                          and not (current / name).is_symlink())
        for name in sorted(files):
            path = current / name
            if name.startswith(".") or path.is_symlink() or not path.is_file():
                continue
            relative = path.relative_to(target)
            detail = data_signal(relative)
            if detail is None:
                continue
            signals.append((relative.as_posix(), detail))
            if relative.suffix.lower() in WALKED_SUFFIXES:
                tabular.append(relative.as_posix())
    signals.sort()
    tabular.sort()
    roots = sorted({path.split("/", 1)[0] for path in tabular})
    if len(roots) > PROPOSAL_ROOT_LIMIT:
        roots = ["."]
    return {
        "signals": signals[:DATA_EVIDENCE_LIMIT],
        "total": len(signals),
        "tabular": tabular,
        "roots": roots,
    }
