#!/usr/bin/env python3
"""Data checks (`agentsmith check`), the presets that run them, and data-project discovery.

Every data defect here is planted at run time in a temporary folder: a dropped row, a duplicate key,
a wrong total, a ragged row, an orphan reference, a fanned-out join, a record lost between stages.
"""

from __future__ import annotations

import _fixture_git  # first: keeps every Git fixture out of an inherited repository
_fixture_git.isolate()
import importlib.util
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parent.parent
CORE = ROOT / "agentsmith.py"
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True
PLAN_SCHEMA = ROOT / "tests" / "fixtures" / "first-verified-loop" / "v1" / "schemas" / "verification-plan.schema.json"
WINDOWS = os.name == "nt"
LAUNCHER = ".agentsmith\\agentsmith.cmd" if WINDOWS else "./.agentsmith/agentsmith"
KINDS = {"reconcile", "schema", "totals", "keys", "traced-record"}


def load_core():
    spec = importlib.util.spec_from_file_location("agentsmith_core_for_checks", CORE)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def import_checks():
    import checks  # noqa: PLC0415 - imported late so a missing module fails the test, not the file
    return checks


class Fixture(unittest.TestCase):
    """A temporary folder (with a space and a non-ASCII letter) and an isolated home."""

    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory(prefix="agentsmith checks ü ")
        self.root = Path(self.temporary.name).resolve()
        self.home = self.root / "home"
        self.home.mkdir()
        self.env = _fixture_git.clean_git_env()
        self.env.update({
            "HOME": str(self.home), "USERPROFILE": str(self.home), "CODEX_HOME": str(self.root / "codex"),
            "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1",
            "GIT_CONFIG_NOSYSTEM": "1", "GIT_AUTHOR_NAME": "Fixture", "GIT_AUTHOR_EMAIL": "user@example.com",
            "GIT_COMMITTER_NAME": "Fixture", "GIT_COMMITTER_EMAIL": "user@example.com",
        })
        for name in ("PI_CODING_AGENT_DIR", "XDG_CONFIG_HOME"):
            self.env.pop(name, None)

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def write(self, relative: str, text: str, *, base: Path | None = None) -> Path:
        path = (base or self.root) / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8", newline="") as handle:
            handle.write(text)
        return path

    def cli(self, *arguments: str, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(CORE), *arguments], cwd=cwd or self.root, env=self.env, text=True,
            encoding="utf-8", errors="replace", capture_output=True, check=False,
        )

    def codes(self, report) -> list[str]:
        return [finding["code"] for finding in report.findings]


ORDERS = "order_id,customer_id,amount\r\n1,10,100.00\r\n2,11,50.50\r\n3,10,25.25\r\n"
CUSTOMERS = "customer_id,name\n10,Ada\n11,Linus\n"


class FormatTests(Fixture):
    def test_csv_with_bom_and_blank_lines_counts_only_data_rows(self) -> None:
        checks = import_checks()
        path = self.write("orders.csv", "﻿" + ORDERS + "\r\n")
        report = checks.check_totals(path, expect=["amount=175.75"], rows=3)
        self.assertTrue(report.passed, report.findings)

    def test_semicolon_delimiter_tsv_json_and_jsonl_read_the_same_rows(self) -> None:
        checks = import_checks()
        rows = [{"order_id": 1, "customer_id": 10, "amount": 100.0}, {"order_id": 2, "customer_id": 11, "amount": 50.5},
                {"order_id": 3, "customer_id": 10, "amount": 25.25}]
        files = {
            "orders.semi.csv": ("order_id;customer_id;amount\n1;10;100.00\n2;11;50.50\n3;10;25.25\n", ";"),
            "orders.tsv": ("order_id\tcustomer_id\tamount\n1\t10\t100.00\n2\t11\t50.50\n3\t10\t25.25\n", None),
            "orders.json": (json.dumps(rows), None),
            "orders.jsonl": ("".join(json.dumps(row) + "\n" for row in rows), None),
        }
        for name, (text, delimiter) in files.items():
            with self.subTest(name=name):
                path = self.write(name, text)
                options = checks.ReadOptions(delimiter=delimiter)
                report = checks.check_totals(path, expect=["amount=175.75"], rows=3, options=options)
                self.assertTrue(report.passed, report.findings)

    def test_structural_defects_are_findings(self) -> None:
        checks = import_checks()
        cases = {
            "ragged.csv": ("id,amount\n1,10\n2\n", "ragged-row"),
            "duplicate.csv": ("id,id\n1,2\n", "duplicate-column"),
            "blank-name.csv": ("id,\n1,2\n", "empty-column-name"),
            "empty.csv": ("", "empty-file"),
            "broken.jsonl": ('{"id": 1}\n{"id": \n', "invalid-json"),
            "scalar.jsonl": ('{"id": 1}\n7\n', "not-an-object"),
            "object.json": ('{"id": 1}', "not-an-array"),
            "nan.json": ('[{"id": NaN}]', "invalid-json"),
        }
        for name, (text, code) in cases.items():
            with self.subTest(name=name):
                report = checks.check_schema([self.write(name, text)])
                self.assertFalse(report.passed)
                self.assertIn(code, self.codes(report))

    def test_missing_unsupported_and_undecodable_files_cannot_run(self) -> None:
        checks = import_checks()
        with self.assertRaises(checks.CheckError):
            checks.check_schema([self.root / "absent.csv"])
        with self.assertRaises(checks.CheckError):
            checks.check_schema([self.write("notes.txt", "id\n1\n")])
        latin = self.root / "latin.csv"
        latin.write_bytes("name\nZ\xfcrich\n".encode("latin-1"))
        with self.assertRaises(checks.CheckError):
            checks.check_schema([latin])
        self.assertTrue(checks.check_schema([latin], options=checks.ReadOptions(encoding="latin-1")).passed)


class ReconcileTests(Fixture):
    def setUp(self) -> None:
        super().setUp()
        self.source = self.write("raw.csv", ORDERS)

    def test_matching_files_pass(self) -> None:
        checks = import_checks()
        output = self.write("out.csv", ORDERS)
        report = checks.check_reconcile(self.source, output, sums=["amount"])
        self.assertTrue(report.passed, report.findings)
        self.assertEqual(report.details["source_rows"], 3)

    def test_a_dropped_row_fails_with_the_count(self) -> None:
        checks = import_checks()
        output = self.write("out.csv", "order_id,customer_id,amount\n1,10,100.00\n3,10,25.25\n")
        report = checks.check_reconcile(self.source, output)
        self.assertFalse(report.passed)
        self.assertEqual(self.codes(report), ["row-count-mismatch"])
        self.assertIn("1 row", report.findings[0]["message"])

    def test_explained_drops_pass_and_unexplained_extra_rows_fail(self) -> None:
        checks = import_checks()
        output = self.write("out.csv", "order_id,customer_id,amount\n1,10,100.00\n3,10,25.25\n")
        self.assertTrue(checks.check_reconcile(self.source, output, drops=1).passed)
        self.assertFalse(checks.check_reconcile(self.source, output, drops=2).passed)

    def test_sum_beyond_tolerance_fails_and_tolerance_forms_hold(self) -> None:
        checks = import_checks()
        output = self.write("out.csv", "order_id,customer_id,amount\n1,10,100.00\n2,11,50.50\n3,10,25.30\n")
        exact = checks.check_reconcile(self.source, output, sums=["amount"])
        self.assertEqual(self.codes(exact), ["sum-mismatch"])
        self.assertTrue(checks.check_reconcile(self.source, output, sums=["amount"], tolerance="0.05").passed)
        self.assertFalse(checks.check_reconcile(self.source, output, sums=["amount"], tolerance="0.04").passed)
        self.assertTrue(checks.check_reconcile(self.source, output, sums=["amount"], tolerance="0.03%").passed)
        self.assertFalse(checks.check_reconcile(self.source, output, sums=["amount"], tolerance="0.02%").passed)
        with self.assertRaises(checks.CheckError):
            checks.check_reconcile(self.source, output, sums=["amount"], tolerance="-1")

    def test_renamed_column_missing_column_and_text_in_a_sum(self) -> None:
        checks = import_checks()
        renamed = self.write("renamed.csv", "order_id,customer_id,total\n1,10,100\n2,11,50.5\n3,10,25.25\n")
        self.assertTrue(checks.check_reconcile(self.source, renamed, sums=["amount=total"]).passed)
        self.assertIn("missing-column", self.codes(checks.check_reconcile(self.source, renamed, sums=["amount"])))
        text = self.write("text.csv", "order_id,customer_id,amount\n1,10,100.00\n2,11,n/a\n3,10,25.25\n")
        self.assertIn("not-a-number", self.codes(checks.check_reconcile(self.source, text, sums=["amount"])))


class SchemaTests(Fixture):
    def test_clean_files_pass_the_structural_check(self) -> None:
        checks = import_checks()
        report = checks.check_schema([self.write("orders.csv", ORDERS), self.write("customers.csv", CUSTOMERS)])
        self.assertTrue(report.passed, report.findings)

    def test_types_required_unique_and_exact(self) -> None:
        checks = import_checks()
        path = self.write("orders.csv", "id,amount,paid,day,note\n1,10.5,true,2026-12-01,\n2,x,maybe,2026-13-01,\n2,3,false,2026-12-02,\n")
        report = checks.check_schema(
            [path], columns=["id:integer", "amount:number", "paid:boolean", "day:date", "missing"],
            required=["note"], unique=["id"], exact=True,
        )
        codes = self.codes(report)
        for code in ("wrong-type", "missing-value", "duplicate-value", "missing-column", "unexpected-column"):
            self.assertIn(code, codes)
        messages = " ".join(finding["message"] for finding in report.findings)
        for fragment in ("amount", "paid", "day", "id"):
            self.assertIn(fragment, messages)
        good = checks.check_schema([path], columns=["id:integer", "note"], exact=False)
        self.assertTrue(good.passed, good.findings)
        with self.assertRaises(checks.CheckError):
            checks.check_schema([path], columns=["id:float128"])

    def test_a_folder_is_walked_without_hidden_test_or_json_files(self) -> None:
        checks = import_checks()
        self.write("data/raw/orders.csv", ORDERS)
        self.write("data/out/events.jsonl", '{"id": 1}\n')
        self.write("data/config.json", '{"not": "rows"}')
        self.write("data/.cache/broken.csv", "a,b\n1\n")
        self.write("data/tests/broken.csv", "a,b\n1\n")
        report = checks.check_schema([self.root / "data"])
        self.assertTrue(report.passed, report.findings)
        self.assertEqual(sorted(Path(name).name for name in report.files), ["events.jsonl", "orders.csv"])
        self.write("data/out/ragged.csv", "a,b\n1\n")
        self.assertIn("ragged-row", self.codes(checks.check_schema([self.root / "data"])))


class TotalsTests(Fixture):
    def test_a_matching_control_total_passes_and_a_wrong_one_fails(self) -> None:
        checks = import_checks()
        path = self.write("out.csv", ORDERS)
        self.assertTrue(checks.check_totals(path, expect=["amount=175.75"]).passed)
        wrong = checks.check_totals(path, expect=["amount=175.70"])
        self.assertEqual(self.codes(wrong), ["total-mismatch"])
        self.assertIn("175.75", wrong.findings[0]["message"])
        self.assertTrue(checks.check_totals(path, expect=["amount=175.70"], tolerance="0.05").passed)

    def test_row_count_and_several_totals(self) -> None:
        checks = import_checks()
        path = self.write("out.csv", ORDERS)
        self.assertTrue(checks.check_totals(path, expect=["amount=175.75", "customer_id=31"], rows=3).passed)
        self.assertEqual(self.codes(checks.check_totals(path, rows=4)), ["row-count-mismatch"])
        with self.assertRaises(checks.CheckError):
            checks.check_totals(path)
        with self.assertRaises(checks.CheckError):
            checks.check_totals(path, expect=["amount=lots"])


class KeysTests(Fixture):
    def test_a_duplicate_primary_key_fails(self) -> None:
        checks = import_checks()
        path = self.write("orders.csv", ORDERS + "2,10,9.99\n")
        report = checks.check_keys(path, key=["order_id"])
        self.assertEqual(self.codes(report), ["duplicate-key"])
        self.assertIn("2", report.findings[0]["message"])
        self.assertTrue(checks.check_keys(path, key=["order_id", "amount"]).passed)

    def test_an_empty_key_value_fails(self) -> None:
        checks = import_checks()
        path = self.write("orders.csv", ORDERS + ",10,9.99\n")
        self.assertIn("missing-key", self.codes(checks.check_keys(path, key=["order_id"])))

    def test_foreign_key_coverage(self) -> None:
        checks = import_checks()
        customers = self.write("customers.csv", CUSTOMERS)
        orders = self.write("orders.csv", ORDERS)
        reference = f"customer_id={customers}:customer_id"
        self.assertTrue(checks.check_keys(orders, key=["order_id"], references=[reference]).passed)
        orphan = self.write("orphans.csv", ORDERS + "4,99,1.00\n")
        report = checks.check_keys(orphan, references=[reference])
        self.assertEqual(self.codes(report), ["orphan-reference"])
        self.assertIn("99", report.findings[0]["message"])
        with self.assertRaises(checks.CheckError):
            checks.check_keys(orders)
        with self.assertRaises(checks.CheckError):
            checks.check_keys(orders, references=[f"customer_id={customers}"])


class TracedRecordTests(Fixture):
    def setUp(self) -> None:
        super().setUp()
        self.raw = self.write("raw.csv", ORDERS)
        self.clean = self.write("clean.jsonl", "".join(json.dumps(row) + "\n" for row in (
            {"order_id": 1, "customer_id": 10, "amount": 100.0},
            {"order_id": 3, "customer_id": 10, "amount": 25.25},
            {"order_id": 2, "customer_id": 11, "amount": 50.5},
        )))
        self.final = self.write("final.csv", "customer,revenue\n10,125.25\n11,50.50\n")

    def test_a_record_found_at_every_stage_passes_and_is_shown(self) -> None:
        checks = import_checks()
        report = checks.check_traced_record(
            [self.raw, self.clean, self.final], key=["customer_id", "customer_id", "customer"], value="10",
            expect=["revenue=125.250"],
        )
        self.assertTrue(report.passed, report.findings)
        self.assertEqual([stage["rows"] for stage in report.details["stages"]], [2, 2, 1])

    def test_a_record_lost_at_a_stage_names_that_stage(self) -> None:
        checks = import_checks()
        final = self.write("final-lost.csv", "customer,revenue\n10,125.25\n")
        report = checks.check_traced_record([self.raw, self.clean, final],
                                            key=["customer_id", "customer_id", "customer"], value="11")
        self.assertEqual(self.codes(report), ["record-missing"])
        self.assertIn("final-lost.csv", report.findings[0]["message"])

    def test_fan_out_fails_unless_allowed(self) -> None:
        checks = import_checks()
        joined = self.write("joined.csv", "order_id,customer_id,amount\n2,11,50.50\n2,11,50.50\n")
        report = checks.check_traced_record([self.raw, joined], key=["order_id"], value="2")
        self.assertEqual(self.codes(report), ["fan-out"])
        self.assertTrue(checks.check_traced_record([self.raw, joined], key=["order_id"], value="2",
                                                   allow_fanout=True).passed)

    def test_expectations_are_checked_on_the_last_stage(self) -> None:
        checks = import_checks()
        report = checks.check_traced_record([self.raw, self.final], key=["customer_id", "customer"], value="11",
                                            expect=["revenue=50.49"])
        self.assertEqual(self.codes(report), ["expectation-failed"])
        with self.assertRaises(checks.CheckError):
            checks.check_traced_record([self.raw, self.final], key=["a", "b", "c"], value="1")


class CliTests(Fixture):
    def test_check_is_public_experimental_and_lists_only_the_data_kinds(self) -> None:
        root_help = self.cli("--help")
        self.assertEqual(root_help.returncode, 0)
        self.assertRegex(root_help.stdout, r"[{,]check[,}]")
        self.assertRegex(root_help.stdout, r"\n    check +experimental")
        check_help = self.cli("check", "--help")
        self.assertEqual(check_help.returncode, 0, check_help.stderr)
        for kind in KINDS:
            self.assertIn(kind, check_help.stdout)
        for kind in ("xlsx", "docx", "pptx"):  # from office_checks.py; the listing gives each its own line
            self.assertRegex(check_help.stdout, rf"\n    {kind} +check a ")
            self.assertEqual(self.cli("check", kind, "--help").returncode, 0)
        core = load_core()
        self.assertIn("check", core.PUBLIC_COMMANDS)
        parsed = core.parser().parse_args(["check", "schema", "x.csv"])
        self.assertTrue(callable(parsed.check_handler))

    def test_the_parser_finds_checks_when_another_program_loads_agentsmith_by_path(self) -> None:
        # Programs (and tests) load agentsmith.py by location without its folder on sys.path.
        self.write("checks.py", "raise SystemExit('an unrelated module named checks was imported')\n")
        program = (
            "import importlib.util, sys\n"
            f"spec = importlib.util.spec_from_file_location('loaded_by_path', {str(CORE)!r})\n"
            "module = importlib.util.module_from_spec(spec)\n"
            "spec.loader.exec_module(module)\n"
            "args = module.parser().parse_args(['check', 'keys', 'x.csv', '--key', 'id'])\n"
            "print(args.check_kind, callable(args.check_handler))\n"
        )
        # -E -s: no PYTHONPATH or user site; the current folder (with the decoy) stays first on sys.path.
        result = subprocess.run([sys.executable, "-E", "-s", "-c", program], cwd=self.root, env=self.env, text=True,
                                capture_output=True, check=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stdout.strip(), "keys True")

    def test_agentsmith_still_works_without_checks_beside_it(self) -> None:
        # Helper modules are optional: only their own command may need them (as in copy_runtime).
        bare = self.root / "bare"
        for directory in ("core", "profiles", "config", "templates"):
            shutil.copytree(ROOT / directory, bare / directory)
        shutil.copy2(CORE, bare / "agentsmith.py")
        project = self.root / "project"
        project.mkdir()
        self.write("data/orders.csv", ORDERS, base=project)
        core = [sys.executable, str(bare / "agentsmith.py")]

        def run(*arguments: str) -> subprocess.CompletedProcess[str]:
            return subprocess.run([*core, *arguments], cwd=self.home, env=self.env, text=True,
                                  capture_output=True, check=False)

        installed = run("install", "--agent", "codex", "--profile", "data-crunching", "--assemble-only",
                        "--target", str(project))
        self.assertEqual(installed.returncode, 0, installed.stdout + installed.stderr)
        discovered = run("verify", "discover", "--target", str(project), "--json")
        self.assertEqual(discovered.returncode, 0, discovered.stdout + discovered.stderr)
        self.assertNotIn("data-structure", {item["label"] for item in json.loads(discovered.stdout)["proposed_phases"]})
        missing = run("check", "schema", str(project / "data" / "orders.csv"))
        self.assertEqual(missing.returncode, 2, missing.stdout + missing.stderr)
        self.assertIn("checks.py", missing.stdout + missing.stderr)
        self.assertNotIn("Traceback", missing.stdout + missing.stderr)

    def test_exit_codes_and_the_json_report(self) -> None:
        self.write("raw.csv", ORDERS)
        self.write("out.csv", ORDERS.rsplit("3,10", 1)[0])
        passed = self.cli("check", "reconcile", "raw.csv", "raw.csv", "--json")
        self.assertEqual(passed.returncode, 0, passed.stdout + passed.stderr)
        report = json.loads(passed.stdout)
        self.assertEqual(set(report), {"schema_version", "check", "passed", "complete", "files", "findings", "details"})
        self.assertEqual((report["schema_version"], report["check"], report["passed"]), (1, "reconcile", True))
        failed = self.cli("check", "reconcile", "raw.csv", "out.csv")
        self.assertEqual(failed.returncode, 1)
        self.assertIn("row-count-mismatch", failed.stdout)
        missing = self.cli("check", "schema", "absent.csv", "--json")
        self.assertEqual(missing.returncode, 2)
        self.assertFalse(json.loads(missing.stdout)["complete"])

    def test_printed_values_are_redacted_and_escaped(self) -> None:
        key = "sk-" + "abcdefghijklmnopqrstuvwxyz123456"
        hidden = chr(0x202E) + "evil" + chr(0x1B) + "[31m"
        self.write("raw.csv", f"id,token\n{key},a\n{hidden},b\n")
        self.write("out.csv", "id,token\nnobody,a\n")
        result = self.cli("check", "traced-record", "raw.csv", "out.csv", "--key", "id", "--value", key)
        self.assertEqual(result.returncode, 1)
        self.assertNotIn(key, result.stdout + result.stderr)
        self.assertIn("[REDACTED]", result.stdout)
        dup = self.write("dup.csv", f"id\n{hidden}\n{hidden}\n")
        result = self.cli("check", "keys", str(dup), "--key", "id")
        self.assertEqual(result.returncode, 1)
        self.assertNotIn(chr(0x202E), result.stdout)
        self.assertNotIn(chr(0x1B), result.stdout)
        self.assertIn("\\u202e", result.stdout)


def preset_phase_lines(text: str) -> list[tuple[str, str]]:
    phases = []
    for line in text.splitlines():
        body = line.lstrip("#").strip()
        if "::" not in body:
            continue
        label, command = body.split("::", 1)
        if re.fullmatch(r"[a-z][a-z0-9-]*", label.strip()):
            phases.append((label.strip(), command.strip()))
    return phases


class PresetTests(Fixture):
    def test_presets_name_no_script_that_an_install_does_not_create(self) -> None:
        problems = []
        for preset in sorted((ROOT / "config" / "verify-presets").glob("*.conf")):
            for label, command in preset_phase_lines(preset.read_text(encoding="utf-8")):
                words = shlex.split(command.split("#", 1)[0])
                if not words:
                    continue
                program = words[1] if words[0] in {"python", "python3", "bash", "sh"} and len(words) > 1 else words[0]
                if program.startswith("<"):
                    continue  # a placeholder the operator replaces
                path_like = "/" in program or program.endswith((".py", ".sh"))
                installed = program == "./.agentsmith/agentsmith"
                if path_like and not installed and "(write this)" not in command:
                    problems.append(f"{preset.name}: {label} :: {command}")
        self.assertEqual(problems, [], "a preset line names a script no install creates; mark it (write this)")

    def test_the_data_preset_runs_every_check_kind(self) -> None:
        text = (ROOT / "config" / "verify-presets" / "data-crunching.conf").read_text(encoding="utf-8")
        for kind in KINDS:
            self.assertIn(f"./.agentsmith/agentsmith check {kind} ", text)
        example = (ROOT / ".harness" / "verify.conf.example").read_text(encoding="utf-8")
        self.assertNotIn("scripts/secret-scan.sh", example)
        self.assertIn("./.agentsmith/agentsmith check reconcile ", example)

    def test_the_launcher_is_rewritten_for_the_platform_and_a_standalone_install(self) -> None:
        checks = import_checks()
        project = self.root / "project"
        (project / ".agentsmith").mkdir(parents=True)
        (project / ".agentsmith" / "agentsmith").write_text("#!/bin/sh\n", encoding="utf-8")
        (project / ".agentsmith" / "agentsmith.cmd").write_text("@echo off\n", encoding="utf-8")
        line = "# secrets :: ./.agentsmith/agentsmith secret-scan --all"
        self.assertEqual(checks.preset_for_target(line, project, windows=False), line)
        self.assertEqual(checks.preset_for_target(line, project, windows=True),
                         "# secrets :: .agentsmith\\agentsmith.cmd secret-scan --all")
        standalone = self.root / "standalone"
        standalone.mkdir()
        self.assertEqual(checks.preset_for_target(line, standalone, windows=False),
                         "# secrets :: agentsmith secret-scan --all")

    def test_an_installed_project_runs_the_preset_secrets_line_green(self) -> None:
        project = self.root / "installed project"
        project.mkdir()
        result = self.cli("install", "--agent", "codex", "--profile", "software-dev", "--assemble-only",
                          "--target", str(project))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        conf = project / ".harness" / "verify.conf"
        text = conf.read_text(encoding="utf-8")
        self.assertNotIn("scripts/secret-scan.sh", text)
        expected = f"# secrets :: {LAUNCHER} secret-scan --all"
        self.assertIn(expected, text)
        conf.write_text(expected.removeprefix("# ") + "\n", encoding="utf-8")
        for arguments in (["init", "-q"], ["add", "-A"]):
            subprocess.run(["git", "-C", str(project), *arguments], env=self.env, capture_output=True, check=True)
        verified = self.cli("verify", "--target", str(project))
        self.assertEqual(verified.returncode, 0, verified.stdout + verified.stderr)
        self.assertIn("secret-scan: clean", verified.stdout + verified.stderr)

    def test_the_preset_secrets_line_counts_as_secret_scan_coverage_from_any_folder(self) -> None:
        # Verify runs phases from the project root, so discovery looks the launcher up there too.
        project = self.root / "installed project"
        project.mkdir()
        result = self.cli("install", "--agent", "codex", "--profile", "software-dev", "--assemble-only",
                          "--target", str(project))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        (project / ".harness" / "verify.conf").write_text(f"secrets :: {LAUNCHER} secret-scan --all\n",
                                                          encoding="utf-8")
        discovered = self.cli("verify", "discover", "--target", str(project), "--json", cwd=self.home)
        self.assertEqual(discovered.returncode, 0, discovered.stdout + discovered.stderr)
        plan = json.loads(discovered.stdout)
        self.assertEqual(plan["coverage"]["secret_scan"]["state"], "configured")
        self.assertNotIn("tool-unavailable", {item["code"] for item in plan["warnings"]})


class DiscoveryTests(Fixture):
    def data_project(self) -> Path:
        project = self.root / "data project"
        project.mkdir()
        result = self.cli("install", "--agent", "codex", "--profile", "data-crunching", "--assemble-only",
                          "--target", str(project))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.write("data/raw/orders.csv", ORDERS, base=project)
        self.write("data/out/summary.jsonl", '{"customer_id": 10, "revenue": 125.25}\n', base=project)
        self.write("report.tsv", "a\tb\n1\t2\n", base=project)
        self.write("data/meta.json", '{"source": "export"}', base=project)
        self.write("data/lake/orders.parquet", "PAR1", base=project)
        self.write("notebooks/explore.ipynb", "{}", base=project)
        self.write("models/orders.sql", "select 1\n", base=project)
        self.write("dbt_project.yml", "name: shop\n", base=project)
        self.write("tests/fixtures/sample.csv", "a,b\n1\n", base=project)
        return project

    def discover(self, project: Path, *extra: str, cwd: Path | None = None) -> dict:
        result = self.cli("verify", "discover", "--target", str(project), "--json", *extra, cwd=cwd)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def assert_plan_v1(self, plan: dict) -> None:
        schema = json.loads(PLAN_SCHEMA.read_text(encoding="utf-8"))
        properties = schema["properties"]
        stacks = properties["detected_stacks"]["items"]["properties"]["name"]["enum"]
        kinds = properties["evidence"]["items"]["properties"]["kind"]["enum"]
        categories = schema["$defs"]["category"]["enum"]
        self.assertTrue({item["name"] for item in plan["detected_stacks"]} <= set(stacks))
        self.assertTrue({item["kind"] for item in plan["evidence"]} <= set(kinds))
        self.assertTrue({item["category"] for item in plan["proposed_phases"]} <= set(categories))
        self.assertEqual(set(plan["coverage"]), set(schema["$defs"]["coverage"]["required"]))
        load_core().validate_verification_plan(plan)

    def test_a_data_project_is_spotted_without_changing_the_plan_schema(self) -> None:
        project = self.data_project()
        plan = self.discover(project)
        self.assert_plan_v1(plan)
        evidence = {item["path"]: item["detail"] for item in plan["evidence"]}
        for path in ("data/raw/orders.csv", "data/out/summary.jsonl", "report.tsv", "data/meta.json",
                     "data/lake/orders.parquet", "notebooks/explore.ipynb", "models/orders.sql", "dbt_project.yml"):
            self.assertIn(path, evidence)
        self.assertNotIn("tests/fixtures/sample.csv", evidence)
        fingerprinted = {item["path"] for item in plan["input_fingerprint"]["files"]}
        self.assertFalse(fingerprinted & {"data/raw/orders.csv", "data/lake/orders.parquet"})
        proposals = {item["label"]: item for item in plan["proposed_phases"]}
        self.assertIn("data-structure", proposals)
        self.assertEqual(proposals["data-structure"]["command"], f"{LAUNCHER} check schema data report.tsv")
        self.assertEqual(proposals["data-structure"]["category"], "lint_static_analysis")
        self.assertTrue(proposals["data-structure"]["requires_review"])
        self.assertEqual(plan["coverage"]["lint_static_analysis"]["state"], "recommended")
        warnings = {item["code"]: item["message"] for item in plan["warnings"]}
        self.assertIn("data-checks-by-hand", warnings)
        self.assertNotIn("tool-unavailable", warnings, "the project launcher is resolved against the target")
        text = self.cli("verify", "discover", "--target", str(project))
        self.assertIn("data-checks-by-hand", text.stdout)

    def test_apply_then_verify_passes_and_a_planted_ragged_row_fails(self) -> None:
        project = self.data_project()
        plan = self.root / "plan.json"
        self.discover(project, "--save", str(plan), cwd=self.home)
        applied = self.cli("verify", "apply", "--target", str(project), "--plan", str(plan))
        self.assertEqual(applied.returncode, 0, applied.stdout + applied.stderr)
        conf = (project / ".harness" / "verify.conf").read_text(encoding="utf-8")
        self.assertIn(f"data-structure :: {LAUNCHER} check schema data report.tsv", conf)
        green = self.cli("verify", "--target", str(project))
        self.assertEqual(green.returncode, 0, green.stdout + green.stderr)
        after = self.discover(project)
        self.assertEqual(after["coverage"]["lint_static_analysis"]["state"], "configured")
        self.write("data/out/broken.csv", "id,amount\n1\n", base=project)
        red = self.cli("verify", "--target", str(project))
        self.assertNotEqual(red.returncode, 0)
        self.assertIn("ragged-row", red.stdout + red.stderr)

    def test_editing_data_keeps_a_saved_plan_fresh_and_a_new_data_file_stales_it(self) -> None:
        project = self.data_project()
        plan = self.root / "plan.json"
        self.discover(project, "--save", str(plan))
        self.write("data/raw/orders.csv", ORDERS + "4,11,1.00\n", base=project)
        dry = self.cli("verify", "apply", "--target", str(project), "--plan", str(plan), "--dry-run")
        self.assertEqual(dry.returncode, 0, dry.stdout + dry.stderr)
        self.write("data/raw/more.csv", ORDERS, base=project)
        stale = self.cli("verify", "apply", "--target", str(project), "--plan", str(plan), "--dry-run")
        self.assertNotEqual(stale.returncode, 0)
        self.assertIn("stale", (stale.stdout + stale.stderr).lower())

    def test_configured_check_phases_count_toward_coverage_and_silence_the_hint(self) -> None:
        project = self.data_project()
        (project / ".harness" / "verify.conf").write_text(
            f"counts :: {LAUNCHER} check reconcile data/raw/orders.csv data/raw/orders.csv\n"
            f"trace :: {LAUNCHER} check traced-record data/raw/orders.csv --key order_id --value 1\n"
            f"shape :: {LAUNCHER} check schema data\n",
            encoding="utf-8",
        )
        plan = self.discover(project)
        self.assertEqual(plan["coverage"]["unit_integration_tests"]["state"], "configured")
        self.assertEqual(plan["coverage"]["real_path_exercise"]["state"], "configured")
        self.assertEqual(plan["coverage"]["lint_static_analysis"]["state"], "configured")
        self.assertNotIn("data-checks-by-hand", {item["code"] for item in plan["warnings"]})
        green = self.cli("verify", "--target", str(project))
        self.assertEqual(green.returncode, 0, green.stdout + green.stderr)

    def test_a_project_without_data_gets_no_data_proposal_or_hint(self) -> None:
        project = self.root / "plain project"
        self.write(".harness/verify.conf", "unwired :: python3 -c \"raise SystemExit('configure .harness/verify.conf')\"\n",
                   base=project)
        self.write("README.md", "# Plain\n", base=project)
        self.write("tests/fixtures/sample.csv", "a,b\n1,2\n", base=project)
        self.write("package.json", "{}\n", base=project)
        plan = self.discover(project)
        self.assertNotIn("data-structure", {item["label"] for item in plan["proposed_phases"]})
        self.assertNotIn("data-checks-by-hand", {item["code"] for item in plan["warnings"]})


if __name__ == "__main__":
    unittest.main()
