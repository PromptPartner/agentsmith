#!/usr/bin/env python3
"""Cross-platform behavioral tests for durable verification receipts."""

from __future__ import annotations

import _fixture_git  # first: keeps every Git fixture out of an inherited repository
_fixture_git.isolate()
import argparse
import contextlib
import datetime as dt
import errno
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import platform
import re
import shlex
import signal
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock


ROOT = Path(__file__).resolve().parent.parent
CORE = ROOT / "agentsmith.py"
SHA256 = re.compile(r"[0-9a-f]{64}\Z")
FINAL_STATUSES = {"passed", "failed", "error"}
SPEC = importlib.util.spec_from_file_location("agentsmith_verify_receipts", CORE)
assert SPEC and SPEC.loader
AGENTSMITH = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(AGENTSMITH)


def shell_command(*arguments: str) -> str:
    """Quote one argv for the native shell used by agentsmith verify."""
    return subprocess.list2cmdline(list(arguments)) if os.name == "nt" else shlex.join(arguments)


class VerifyReceiptTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory(prefix="agentsmith verify receipt ü ")
        self.root = Path(self.temporary.name) / "project with spaces ü"
        (self.root / ".harness").mkdir(parents=True)
        self.helper = self.root / "phase helper ü.py"
        self.helper.write_text(
            """from pathlib import Path
import sys
import time

action = sys.argv[1]
if action == "emit":
    print(sys.argv[2], flush=True)
elif action == "emit_pem":
    print("-----BEGIN RSA PRIV" + "ATE KEY-----", flush=True)
    print("c3VwZXItc2VjcmV0LWtleS1ib2R5", flush=True)
    print("YW5vdGhlci1zZWNyZXQtbGluZQ==", flush=True)
    print("-----END RSA PRIV" + "ATE KEY-----", flush=True)
elif action == "emit_mismatched_pem":
    print("-----BEGIN RSA PRIV" + "ATE KEY-----", flush=True)
    print("cHJpdmF0ZS1ibG9jay1wcmVmaXg=", flush=True)
    print("-----END EC PRIV" + "ATE KEY-----", flush=True)
    print("bXVzdC1yZW1haW4taGlkZGVu", flush=True)
    print("-----END RSA PRIV" + "ATE KEY-----", flush=True)
elif action == "emit_prefixed_pem_end":
    print("-----BEGIN RSA PRIV" + "ATE KEY-----", flush=True)
    print("-----END RSA PRIV" + "ATE KEYCHAIN-----", flush=True)
    print("Zmlyc3QtaGlkZGVuLWJvZHk=", flush=True)
    print("XEND RSA PRIV" + "ATE KEYX", flush=True)
    print("c2Vjb25kLWhpZGRlbi1ib2R5", flush=True)
    print("X-----END RSA PRIV" + "ATE KEY-----X", flush=True)
    print("ZGFzaGVkLWRlY29yYXRlZC1oaWRkZW4=", flush=True)
    print("-----END RSA PRIV" + "ATE KEY EXTRA-----", flush=True)
    print("dGhpcmQtaGlkZGVuLWJvZHk=", flush=True)
    print("END RSA PRIV" + "ATE KEY EXTRA", flush=True)
    print("Zm91cnRoLWhpZGRlbi1ib2R5", flush=True)
    print("END RSA PRIV" + "ATE KEY: EXTRA", flush=True)
    print("ZmlmdGgtaGlkZGVuLWJvZHk=", flush=True)
    print("-----END RSA PRIV" + "ATE KEY-----", flush=True)
elif action == "fail":
    print(sys.argv[2], flush=True)
    raise SystemExit(int(sys.argv[3]))
elif action == "mark":
    Path(sys.argv[2]).write_text(sys.argv[3], encoding="utf-8")
elif action == "sleep":
    print("phase waiting", flush=True)
    time.sleep(float(sys.argv[2]))
else:
    raise SystemExit(99)
""",
            encoding="utf-8",
        )
        self.env = os.environ.copy()
        self.env["PYTHONUTF8"] = "1"

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def phase(self, action: str, *arguments: str) -> str:
        return shell_command(sys.executable, str(self.helper), action, *arguments)

    def configure(self, *phases: tuple[str, str]) -> Path:
        conf = self.root / ".harness" / "verify.conf"
        conf.write_text(
            "".join(f"{label} :: {command}\n" for label, command in phases),
            encoding="utf-8",
        )
        return conf

    def run_verify(self, *arguments: str) -> subprocess.CompletedProcess[str]:
        resolved_arguments = list(arguments)
        if "--record" in resolved_arguments and "--tree-class" not in resolved_arguments:
            resolved_arguments.extend(("--tree-class", "operator-worktree"))
        return subprocess.run(
            [sys.executable, str(CORE), "verify", "--target", str(self.root), *resolved_arguments],
            cwd=ROOT,
            env=self.env,
            text=True,
            encoding="utf-8",
            errors="replace",
            capture_output=True,
            check=False,
            timeout=30,
        )

    @staticmethod
    def read_receipt(directory: Path) -> dict:
        return json.loads((directory / "receipt.json").read_text(encoding="utf-8"))

    @staticmethod
    def artifact(directory: Path, stored_path: str) -> Path:
        candidate = Path(stored_path)
        return candidate if candidate.is_absolute() else directory / candidate

    def assert_timestamp(self, value: object) -> None:
        self.assertIsInstance(value, str)
        dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))

    def assert_valid_receipt(self, directory: Path, receipt: dict, *, final: bool) -> None:
        self.assertEqual(receipt["schema_version"], 1)
        self.assertEqual(Path(receipt["target"]), self.root.resolve())
        self.assertIn(
            receipt["tree_class"],
            {"clean-clone", "disposable-fixture", "linked-worktree", "operator-worktree"},
        )
        self.assert_timestamp(receipt["started_at"])
        self.assert_timestamp(receipt["updated_at"])
        if final:
            self.assertIn(receipt["status"], FINAL_STATUSES)
            self.assert_timestamp(receipt["completed_at"])
        else:
            self.assertEqual(receipt["status"], "running")
            self.assertIsNone(receipt["completed_at"])

        configuration = receipt["configuration"]
        self.assertEqual(Path(configuration["path"]), (self.root / ".harness" / "verify.conf").resolve())
        self.assertRegex(configuration["sha256"], SHA256)

        git = receipt["git"]
        self.assertIsInstance(git["available"], bool)
        self.assertIn("head", git)
        self.assertIn("branch", git)
        self.assertIn("dirty", git)
        observed_platform = receipt["platform"]
        self.assertEqual(observed_platform["os"], platform.system())
        self.assertEqual(observed_platform["python_version"], platform.python_version())

        for index, phase in enumerate(receipt["phases"], 1):
            self.assertEqual(phase["index"], index)
            self.assertIn(phase["status"], {"pending", "running", "passed", "failed", "error"})
            self.assertIsInstance(phase["redactions"], list)
            if phase["status"] in FINAL_STATUSES:
                self.assert_timestamp(phase["started_at"])
                self.assert_timestamp(phase["completed_at"])
                self.assertIsInstance(phase["duration_seconds"], (int, float))
                self.assertGreaterEqual(phase["duration_seconds"], 0)
                if phase["status"] in {"passed", "failed"}:
                    self.assertIsInstance(phase["exit_code"], int)
                self.assertEqual(set(phase["output_paths"]), set(phase["output_hashes"]))
                for stream, stored_path in phase["output_paths"].items():
                    path = self.artifact(directory, stored_path)
                    self.assertTrue(path.is_file(), f"missing {stream} artifact: {path}")
                    content = path.read_bytes()
                    self.assertEqual(phase["output_hashes"][stream], hashlib.sha256(content).hexdigest())
                    self.assertRegex(phase["output_hashes"][stream], SHA256)

    def test_successful_multi_phase_run_records_metadata_and_stable_output_hashes(self) -> None:
        conf = self.configure(
            ("build ü", self.phase("emit", "first output ü")),
            ("tests", self.phase("emit", "second output")),
        )
        first_directory = self.root / "receipt one ü"
        first = self.run_verify("--record", first_directory.name)
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        receipt = self.read_receipt(first_directory)
        self.assert_valid_receipt(first_directory, receipt, final=True)
        self.assertEqual(receipt["status"], "passed")
        self.assertIsNone(receipt["only"])
        self.assertEqual(receipt["configuration"]["sha256"], hashlib.sha256(conf.read_bytes()).hexdigest())
        self.assertEqual([phase["status"] for phase in receipt["phases"]], ["passed", "passed"])
        self.assertIn("first output ü", first.stdout)
        self.assertIn("second output", first.stdout)

        second_directory = self.root / "receipt two ü"
        second = self.run_verify("--record", second_directory.name)
        self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
        second_receipt = self.read_receipt(second_directory)
        self.assertEqual(
            [phase["output_hashes"] for phase in receipt["phases"]],
            [phase["output_hashes"] for phase in second_receipt["phases"]],
        )
        self.assertEqual(
            [phase["output_paths"] for phase in receipt["phases"]],
            [phase["output_paths"] for phase in second_receipt["phases"]],
            "equivalent phases should use deterministic relative sidecar paths",
        )
        for phase in receipt["phases"]:
            self.assertTrue(all(not Path(path).is_absolute() for path in phase["output_paths"].values()))

    def test_failure_stops_later_phases_and_preserves_process_exit_code(self) -> None:
        marker = self.root / "must not run.txt"
        self.configure(
            ("first", self.phase("emit", "before failure")),
            ("failing", self.phase("fail", "expected failure", "7")),
            ("later", self.phase("mark", str(marker), "ran")),
        )
        directory = self.root / "failed receipt"
        result = self.run_verify("--record", directory.name)
        self.assertEqual(result.returncode, 7, result.stdout + result.stderr)
        self.assertFalse(marker.exists())
        receipt = self.read_receipt(directory)
        self.assert_valid_receipt(directory, receipt, final=True)
        self.assertEqual(receipt["status"], "failed")
        self.assertEqual([phase["status"] for phase in receipt["phases"]], ["passed", "failed", "pending"])
        self.assertEqual(receipt["phases"][1]["exit_code"], 7)

    def test_running_receipt_is_durable_between_phase_updates(self) -> None:
        self.configure(
            ("first", self.phase("emit", "finished first")),
            ("waiting", self.phase("sleep", "30")),
        )
        directory = self.root / "partial receipt"
        command = [
            sys.executable,
            str(CORE),
            "verify",
            "--target",
            str(self.root),
            "--record",
            directory.name,
            "--tree-class",
            "operator-worktree",
        ]
        process_options: dict[str, object] = {}
        if os.name == "nt":
            process_options["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            process_options["start_new_session"] = True
        process = subprocess.Popen(
            command,
            cwd=ROOT,
            env=self.env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            **process_options,
        )
        try:
            deadline = time.monotonic() + 10
            receipt: dict = {}
            while time.monotonic() < deadline:
                try:
                    receipt = self.read_receipt(directory)
                except (FileNotFoundError, PermissionError, json.JSONDecodeError):
                    time.sleep(0.05)
                    continue
                statuses = [phase["status"] for phase in receipt.get("phases", [])]
                if statuses == ["passed", "running"]:
                    break
                time.sleep(0.05)
            else:
                self.fail(f"receipt never reached durable partial state: {receipt}")
            self.assert_valid_receipt(directory, receipt, final=False)
        finally:
            if process.poll() is None:
                if os.name == "nt":
                    subprocess.run(
                        ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                        capture_output=True,
                        check=False,
                    )
                else:
                    os.killpg(process.pid, signal.SIGKILL)
                process.wait(timeout=10)
            if process.stdout is not None:
                process.stdout.close()

    def test_git_and_non_git_targets_record_truthful_repository_state(self) -> None:
        self.configure(("check", self.phase("emit", "ok")))
        non_git_directory = Path(self.temporary.name) / "non git receipt"
        non_git = self.run_verify("--record", str(non_git_directory))
        self.assertEqual(non_git.returncode, 0, non_git.stdout + non_git.stderr)
        non_git_metadata = self.read_receipt(non_git_directory)["git"]
        self.assertIsNone(non_git_metadata["head"])
        self.assertIsNone(non_git_metadata["branch"])
        self.assertIsNone(non_git_metadata["dirty"])

        subprocess.run(["git", "-C", str(self.root), "init", "-q"], check=True)
        subprocess.run(["git", "-C", str(self.root), "config", "user.name", "Receipt Test"], check=True)
        subprocess.run(["git", "-C", str(self.root), "config", "user.email", "user@example.com"], check=True)
        subprocess.run(["git", "-C", str(self.root), "add", ".harness/verify.conf", self.helper.name], check=True)
        subprocess.run(["git", "-C", str(self.root), "commit", "-qm", "test: establish fixture"], check=True)

        clean_directory = self.root / "clean git receipt"
        clean_result = self.run_verify("--record", clean_directory.name)
        self.assertEqual(clean_result.returncode, 0, clean_result.stdout + clean_result.stderr)
        clean_metadata = self.read_receipt(clean_directory)["git"]
        self.assertTrue(clean_metadata["available"])
        self.assertRegex(clean_metadata["head"], r"[0-9a-f]{40}\Z")
        self.assertTrue(clean_metadata["branch"])
        self.assertFalse(clean_metadata["dirty"])

        (self.root / "dirty.txt").write_text("dirty\n", encoding="utf-8")
        git_directory = self.root / "git receipt"
        git_result = self.run_verify("--record", git_directory.name)
        self.assertEqual(git_result.returncode, 0, git_result.stdout + git_result.stderr)
        git_metadata = self.read_receipt(git_directory)["git"]
        self.assertTrue(git_metadata["available"])
        self.assertRegex(git_metadata["head"], r"[0-9a-f]{40}\Z")
        self.assertTrue(git_metadata["branch"])
        self.assertTrue(git_metadata["dirty"])

    def test_record_requires_explicit_tree_class_and_clean_class_rejects_dirty_git(self) -> None:
        self.configure(("check", self.phase("emit", "ok")))
        missing = subprocess.run(
            [sys.executable, str(CORE), "verify", "--target", str(self.root), "--record", "missing-class"],
            cwd=ROOT, env=self.env, text=True, capture_output=True, check=False,
        )
        self.assertEqual(missing.returncode, 2)
        self.assertIn("tree class", missing.stderr.lower())

        subprocess.run(["git", "-C", str(self.root), "init", "-q"], check=True)
        subprocess.run(["git", "-C", str(self.root), "config", "user.name", "Receipt Test"], check=True)
        subprocess.run(["git", "-C", str(self.root), "config", "user.email", "user@example.com"], check=True)
        subprocess.run(["git", "-C", str(self.root), "add", "."], check=True)
        subprocess.run(["git", "-C", str(self.root), "commit", "-qm", "test: clean baseline"], check=True)
        local = self.root / "operator-local.txt"
        local.write_text("private operator bytes\n", encoding="utf-8")
        before = local.read_bytes()

        rejected = self.run_verify("--record", "false-clean", "--tree-class", "clean-clone")
        self.assertEqual(rejected.returncode, 2)
        self.assertIn("clean-clone", rejected.stderr)
        self.assertEqual(before, local.read_bytes())
        self.assertFalse((self.root / "false-clean").exists())

        accepted = self.run_verify("--record", "operator", "--tree-class", "operator-worktree")
        self.assertEqual(accepted.returncode, 0, accepted.stdout + accepted.stderr)
        receipt = self.read_receipt(self.root / "operator")
        self.assertEqual(receipt["tree_class"], "operator-worktree")
        self.assertTrue(receipt["git"]["dirty"])
        self.assertEqual(before, local.read_bytes())

    def test_only_records_selected_filter_and_selected_phases(self) -> None:
        marker = self.root / "excluded.txt"
        self.configure(
            ("unit ü", self.phase("emit", "selected")),
            ("integration", self.phase("mark", str(marker), "ran")),
        )
        directory = self.root / "only receipt"
        result = self.run_verify("--only", "unit", "--record", directory.name)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse(marker.exists())
        receipt = self.read_receipt(directory)
        self.assertEqual(receipt["only"], "unit")
        self.assertEqual([phase["label"] for phase in receipt["phases"]], ["unit ü"])

    def test_existing_destination_is_refused_before_any_phase_runs(self) -> None:
        marker = self.root / "ran.txt"
        self.configure(("write marker", self.phase("mark", str(marker), "ran")))
        directory = self.root / "existing receipt"
        directory.mkdir()
        sentinel = directory / "keep.txt"
        sentinel.write_text("keep\n", encoding="utf-8")
        result = self.run_verify("--record", directory.name)
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn("exist", result.stderr.lower())
        self.assertFalse(marker.exists())
        self.assertEqual(sentinel.read_text(encoding="utf-8"), "keep\n")
        self.assertFalse((directory / "receipt.json").exists())

    def test_record_cannot_be_combined_with_list(self) -> None:
        self.configure(("check", self.phase("emit", "must not run")))
        directory = self.root / "listed receipt"
        result = self.run_verify("--list", "--record", directory.name)
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn("--list", result.stderr)
        self.assertIn("--record", result.stderr)
        self.assertFalse(directory.exists())

    def test_capture_setup_error_finishes_an_honest_error_receipt(self) -> None:
        self.configure(("check", self.phase("emit", "must not run")))
        directory = self.root / "error receipt"
        arguments = argparse.Namespace(
            target=str(self.root), only=None, list=False, record=directory.name,
            tree_class="operator-worktree",
        )

        def fail_capture(_command: str, _root: Path, stdout_path: Path, stderr_path: Path, _env: dict[str, str]) -> None:
            stdout_path.write_text("", encoding="utf-8")
            stderr_path.write_text("", encoding="utf-8")
            raise OSError("capture unavailable")

        with (
            mock.patch.object(AGENTSMITH, "recorded_verify_phase", side_effect=fail_capture),
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(io.StringIO()),
            self.assertRaisesRegex(AGENTSMITH.CliError, "recording failed"),
        ):
            AGENTSMITH.cmd_verify(arguments)
        receipt = self.read_receipt(directory)
        self.assert_valid_receipt(directory, receipt, final=True)
        self.assertEqual(receipt["status"], "error")
        self.assertEqual(receipt["phases"][0]["status"], "error")
        self.assertIsNone(receipt["phases"][0]["exit_code"])

    def test_secret_shaped_output_and_command_are_redacted_everywhere(self) -> None:
        secret_value = "s" + "k-" + "A" * 32
        self.configure((secret_value, self.phase("fail", secret_value, "9")))
        directory = self.root / "redacted receipt"
        result = self.run_verify("--record", directory.name)
        self.assertEqual(result.returncode, 9, result.stdout + result.stderr)
        receipt = self.read_receipt(directory)
        serialized = json.dumps(receipt, ensure_ascii=False)
        sidecars = "".join(
            self.artifact(directory, path).read_text(encoding="utf-8")
            for phase in receipt["phases"]
            for path in phase["output_paths"].values()
        )
        exposed = result.stdout + result.stderr + serialized + sidecars
        self.assertNotIn(secret_value, exposed)
        self.assertIn("[REDACTED]", exposed)
        self.assertIn("OpenAI-style key", receipt["phases"][0]["redactions"])

    def test_multiline_pem_private_key_is_redacted_as_a_complete_block(self) -> None:
        self.configure(("pem output", self.phase("emit_pem")))
        directory = self.root / "pem receipt"
        result = self.run_verify("--record", directory.name)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        receipt = self.read_receipt(directory)
        serialized = json.dumps(receipt, ensure_ascii=False)
        sidecars = "".join(
            self.artifact(directory, path).read_text(encoding="utf-8")
            for phase in receipt["phases"]
            for path in phase["output_paths"].values()
        )
        exposed = result.stdout + result.stderr + serialized + sidecars
        self.assertNotIn("c3VwZXItc2VjcmV0LWtleS1ib2R5", exposed)
        self.assertNotIn("YW5vdGhlci1zZWNyZXQtbGluZQ==", exposed)
        self.assertNotIn("END RSA PRIVATE KEY", exposed)
        self.assertIn("[REDACTED]", exposed)
        self.assertIn("PEM private key", receipt["phases"][0]["redactions"])

    def test_mismatched_pem_end_marker_does_not_end_redaction(self) -> None:
        self.configure(("mismatched pem output", self.phase("emit_mismatched_pem")))
        directory = self.root / "mismatched pem receipt"
        result = self.run_verify("--record", directory.name)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        receipt = self.read_receipt(directory)
        serialized = json.dumps(receipt, ensure_ascii=False)
        sidecars = "".join(
            self.artifact(directory, path).read_text(encoding="utf-8")
            for phase in receipt["phases"]
            for path in phase["output_paths"].values()
        )
        exposed = result.stdout + result.stderr + serialized + sidecars
        self.assertNotIn("cHJpdmF0ZS1ibG9jay1wcmVmaXg=", exposed)
        self.assertNotIn("bXVzdC1yZW1haW4taGlkZGVu", exposed)
        self.assertNotIn("END EC PRIVATE KEY", exposed)
        self.assertNotIn("END RSA PRIVATE KEY", exposed)
        self.assertIn("[REDACTED]", exposed)

    def test_prefixed_pem_end_markers_do_not_end_redaction(self) -> None:
        self.configure(("prefixed pem ends", self.phase("emit_prefixed_pem_end")))
        directory = self.root / "prefixed pem receipt"
        result = self.run_verify("--record", directory.name)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        receipt = self.read_receipt(directory)
        serialized = json.dumps(receipt, ensure_ascii=False)
        sidecars = "".join(
            self.artifact(directory, path).read_text(encoding="utf-8")
            for phase in receipt["phases"]
            for path in phase["output_paths"].values()
        )
        exposed = result.stdout + result.stderr + serialized + sidecars
        for hidden in (
            "Zmlyc3QtaGlkZGVuLWJvZHk=",
            "c2Vjb25kLWhpZGRlbi1ib2R5",
            "ZGFzaGVkLWRlY29yYXRlZC1oaWRkZW4=",
            "dGhpcmQtaGlkZGVuLWJvZHk=",
            "Zm91cnRoLWhpZGRlbi1ib2R5",
            "ZmlmdGgtaGlkZGVuLWJvZHk=",
            "END RSA PRIVATE KEYCHAIN",
            "XEND RSA PRIVATE KEYX",
            "END RSA PRIVATE KEY EXTRA",
            "END RSA PRIVATE KEY: EXTRA",
        ):
            self.assertNotIn(hidden, exposed)
        self.assertIn("[REDACTED]", exposed)


class VerifyHelpTests(unittest.TestCase):
    """Each verify operation's help lists only the flags that operation accepts."""

    EXECUTION_ONLY = ("--only", "--list", "--record", "--tree-class")

    def help_text(self, *arguments: str) -> str:
        result = subprocess.run(
            [sys.executable, str(CORE), "verify", *arguments, "--help"],
            text=True, encoding="utf-8", errors="replace", capture_output=True, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout

    def options(self, text: str) -> set[str]:
        return set(re.findall(r"(?<![\w-])--[a-z][a-z-]*", text))

    def test_discover_help_shows_only_discovery_flags(self) -> None:
        self.assertEqual(self.options(self.help_text("discover")), {"--help", "--target", "--json", "--save"})

    def test_apply_help_shows_only_apply_flags(self) -> None:
        self.assertEqual(self.options(self.help_text("apply")), {"--help", "--target", "--plan", "--dry-run"})

    def test_execution_help_keeps_execution_flags_and_names_the_operations(self) -> None:
        text = self.help_text()
        for flag in self.EXECUTION_ONLY:
            self.assertIn(flag, text)
        self.assertIn("discover", text)
        self.assertIn("apply", text)
        for flag in ("--json", "--save", "--plan", "--dry-run"):
            self.assertNotIn(flag, self.options(text))

    def test_wrong_operation_flags_still_fail_clearly(self) -> None:
        for arguments in (("discover", "--only", "x"), ("apply", "--json"), ("--json",), ("--only", "x", "discover")):
            with self.subTest(arguments=arguments):
                result = subprocess.run(
                    [sys.executable, str(CORE), "verify", *arguments],
                    text=True, encoding="utf-8", errors="replace", capture_output=True, check=False,
                )
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)


class EmptyVerificationTests(unittest.TestCase):
    """A gate that ran nothing must not pass."""

    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory(prefix="agentsmith empty verify ")
        self.root = Path(self.temporary.name)
        (self.root / ".harness").mkdir()

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def configure(self, text: str) -> None:
        (self.root / ".harness" / "verify.conf").write_text(text, encoding="utf-8")

    def verify(self, *arguments: str, runner: list[str] | None = None) -> subprocess.CompletedProcess[str]:
        command = runner or [sys.executable, str(CORE), "verify", "--target", str(self.root)]
        return subprocess.run(
            [*command, *arguments], cwd=self.root, text=True, encoding="utf-8", errors="replace",
            capture_output=True, check=False,
        )

    def test_filter_matching_no_phase_fails_and_names_the_filter(self) -> None:
        self.configure(f"tests :: {shell_command(sys.executable, '-c', 'pass')}\n")
        result = self.verify("--only", "no-such-phase")
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("no-such-phase", result.stdout + result.stderr)
        self.assertNotIn("passed", result.stdout)

    def test_config_without_phases_fails(self) -> None:
        self.configure("# only comments\n\n")
        result = self.verify()
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("no phases", (result.stdout + result.stderr).casefold())

    def test_record_with_no_phases_writes_no_passing_receipt(self) -> None:
        self.configure(f"tests :: {shell_command(sys.executable, '-c', 'pass')}\n")
        receipt = self.root / "receipt"
        result = self.verify("--only", "nothing", "--record", str(receipt), "--tree-class", "disposable-fixture")
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse(receipt.exists())

    def test_empty_listing_is_information_not_a_gate(self) -> None:
        self.configure(f"tests :: {shell_command(sys.executable, '-c', 'pass')}\n")
        result = self.verify("--only", "nothing", "--list")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("nothing", result.stderr)

    @unittest.skipIf(os.name == "nt", "verify.sh is the POSIX repository runner")
    def test_repository_runner_fails_when_no_phase_matches(self) -> None:
        result = subprocess.run(
            ["bash", str(ROOT / "scripts" / "verify.sh"), "--only", "no-such-phase"],
            text=True, capture_output=True, check=False,
        )
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("no-such-phase", result.stdout + result.stderr)



class LeastResultsTests(unittest.TestCase):
    """A phase that exits 0 without showing the declared number of results is not proven, never passed."""

    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory(prefix="agentsmith least results ")
        self.root = Path(self.temporary.name)
        (self.root / ".harness").mkdir()
        (self.root / "emit.py").write_text(
            "import sys\nprint(sys.argv[1].replace('|', '\\n'))\nprint(sys.argv[2].replace('|', '\\n'), file=sys.stderr)\n"
            "raise SystemExit(int(sys.argv[3]))\n", encoding="utf-8")

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def emit(self, out: str = "", err: str = "", code: int = 0) -> str:
        return shell_command(sys.executable, str(self.root / "emit.py"), out, err, str(code))

    def verify(self, text: str, *arguments: str) -> subprocess.CompletedProcess[str]:
        (self.root / ".harness" / "verify.conf").write_text(text, encoding="utf-8")
        return subprocess.run([sys.executable, str(CORE), "verify", "--target", str(self.root), *arguments],
                              cwd=ROOT, text=True, encoding="utf-8", errors="replace", capture_output=True, timeout=60)

    def test_a_green_run_of_zero_tests_is_not_proven(self) -> None:
        result = self.verify("# at least 1 results: Ran (\\d+) tests?\n"
                             f"unit :: {self.emit(err='Ran 0 tests in 0.000s')}\n")
        self.assertEqual(result.returncode, 3, result.stdout + result.stderr)
        self.assertIn("[not proven] unit", result.stdout)
        self.assertIn("0 results seen, at least 1 expected", result.stdout)
        self.assertNotIn("phases passed", result.stdout + result.stderr)

    def test_a_number_in_the_pattern_is_added_up_and_matching_lines_are_counted(self) -> None:
        for pattern, out, least, code in (("Ran (\\d+) tests", "Ran 4 tests|Ran 3 tests", 7, 0),
                                          ("Ran (\\d+) tests", "Ran 4 tests|Ran 3 tests", 8, 3),
                                          ("^ok ", "ok one|ok two|not ok three", 2, 0),
                                          ("^ok ", "okay|ok one", 2, 3),
                                          ("^ok ", "ok one|ok two|not ok three", 3, 3)):
            with self.subTest(pattern=pattern, least=least):
                result = self.verify(f"# at least {least} results: {pattern}\nunit :: {self.emit(out)}\n")
                self.assertEqual(result.returncode, code, result.stdout + result.stderr)

    def test_colours_do_not_hide_results(self) -> None:
        coloured = self.root / "colour.py"
        coloured.write_text("print(chr(27) + '[32m5 passed' + chr(27) + '[0m')\n", encoding="utf-8")
        result = self.verify(f"# at least 5 results: ^(\\d+) passed$\nunit :: {shell_command(sys.executable, str(coloured))}\n")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_a_character_the_console_cannot_show_does_not_stop_the_run(self) -> None:
        mark = self.root / "mark.py"
        mark.write_text("import sys\nsys.stdout.buffer.write('\\u2713 5 passed\\n'.encode())\n", encoding="utf-8")
        (self.root / ".harness" / "verify.conf").write_text(
            f"# at least 5 results: (\\d+) passed\nunit :: {shell_command(sys.executable, str(mark))}\n", encoding="utf-8")
        result = subprocess.run([sys.executable, str(CORE), "verify", "--target", str(self.root)], cwd=ROOT, text=True,
                                capture_output=True, timeout=60, env={**os.environ, "PYTHONIOENCODING": "ascii", "PYTHONUTF8": "0"})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_a_failing_command_still_fails_with_its_own_code(self) -> None:
        result = self.verify(f"# at least 1 results: ok\nunit :: {self.emit('ok', code=7)}\n")
        self.assertEqual(result.returncode, 7, result.stdout + result.stderr)

    def test_later_phases_run_and_the_receipt_says_what_was_seen(self) -> None:
        result = self.verify(f"# at least 2 results: ok\nunit :: {self.emit('ok')}\nlast :: {self.emit('end')}\n",
                             "--record", "receipt", "--tree-class", "disposable-fixture")
        self.assertEqual(result.returncode, 3, result.stdout + result.stderr)
        receipt = json.loads((self.root / "receipt" / "receipt.json").read_text(encoding="utf-8"))
        self.assertEqual(receipt["status"], "not-proven")
        self.assertEqual([phase["status"] for phase in receipt["phases"]], ["not-proven", "passed"])
        self.assertEqual(receipt["phases"][0]["results"], {"pattern": "ok", "at_least": 2, "seen": 1})
        self.assertNotIn("results", receipt["phases"][1])

    def test_an_ordinary_comment_changes_nothing(self) -> None:
        result = self.verify(f"# at least 2 of these are slow\n# At least 3 people know why.\nunit :: {self.emit('ok')}\n")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_a_line_that_cannot_work_stops_the_run(self) -> None:
        good = f"unit :: {self.emit('ok')}\n"
        for name, text in (("no pattern", "# at least 3 results:\n" + good), ("zero", "# at least 0 results: ok\n" + good),
                           ("capital letter", "# At least 3 results: ok\n" + good),
                           ("negative", "# at least -1 results: ok\n" + good),
                           ("thousands", "# at least 1,000 results: ok\n" + good),
                           ("extra word", "# at least 3 test results: ok\n" + good),
                           ("typing mistake", "# at least 3 resluts: ok\n" + good),
                           ("bad pattern", "# at least 3 results: (\n" + good), ("no colon", "# at least 3 results ok\n" + good),
                           ("no phase below", good + "# at least 3 results: ok\n"),
                           ("a gap", "# at least 3 results: ok\n\n" + good),
                           ("twice", "# at least 3 results: ok\n# at least 4 results: ok\n" + good)):
            with self.subTest(name=name):
                result = self.verify(text)
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                self.assertIn("at least", result.stderr)
                self.assertNotIn("phases passed", result.stdout + result.stderr)

    @unittest.skipIf(os.name == "nt", "the repository runner is a POSIX shell script")
    def test_the_repository_runner_does_not_pass_it_either(self) -> None:
        (self.root / "scripts").mkdir()
        shutil.copy(ROOT / "scripts" / "verify.sh", self.root / "scripts" / "verify.sh")
        below = f"unit :: {self.emit('ok')}\n# at least 3 results: ok\n"
        (self.root / ".harness" / "verify.conf").write_text(below, encoding="utf-8")
        result = subprocess.run(["bash", str(self.root / "scripts" / "verify.sh")], cwd=self.root, text=True,
                                capture_output=True, timeout=60)
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        for name, line, only in (("plain", "# at least 1 results: Ran ([1-9]) tests", []),
                                 ("indented", "  # at least 1 results: Ran (\\d+) :: tests", ["--only", "unit"]),
                                 ("capital letter", "# At least 1 results: x", []),
                                 ("typing mistake", "# at least 1 resluts: x", []),
                                 ("no space", "# at least: 1 results", [])):
            with self.subTest(name=name):
                (self.root / ".harness" / "verify.conf").write_text(
                    f"{line}\nunit :: {self.emit('Ran 0 tests')}\n", encoding="utf-8")
                result = subprocess.run(["bash", str(self.root / "scripts" / "verify.sh"), *only], cwd=self.root, text=True,
                                        capture_output=True, timeout=60)
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)


class SetupGapTests(unittest.TestCase):
    """A fresh install's verify.conf holds only the generated `unwired` placeholder. Verify must not
    pass it, and must not report it as a failing project check either: in the 2026-12-03 rule-tier
    head-to-head, agents ran it, saw "exit 1" and reported a failing check or spent steps on it."""

    PLACEHOLDER = 'unwired :: echo "wire real verification phases in .harness/verify.conf" && exit 1\n'
    LEGACY = "unwired :: python3 -c \"raise SystemExit('configure .harness/verify.conf')\"\n"

    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory(prefix="agentsmith setup gap ")
        self.root = Path(self.temporary.name)
        (self.root / ".harness").mkdir()

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def configure(self, text: str) -> None:
        (self.root / ".harness" / "verify.conf").write_text(text, encoding="utf-8")

    def verify(self, *arguments: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(CORE), "verify", "--target", str(self.root), *arguments],
            cwd=self.root, text=True, encoding="utf-8", errors="replace", capture_output=True, check=False,
        )

    def test_untouched_placeholder_is_a_setup_gap_not_a_failed_check(self) -> None:
        self.configure("# Generated for profile(s): software-dev\n# test  :: npm test\n" + self.PLACEHOLDER)
        result = self.verify()
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode, 2, output)
        self.assertIn("not configured", output.casefold())
        self.assertIn("not a failing check", output.casefold())
        self.assertIn("verify discover", output)
        self.assertNotIn("[1/1]", output, "the placeholder command itself must not run")

    def test_the_earlier_placeholder_is_a_setup_gap_too(self) -> None:
        self.configure(self.LEGACY)
        result = self.verify()
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn("not configured", (result.stdout + result.stderr).casefold())

    def test_a_setup_gap_writes_no_receipt(self) -> None:
        self.configure(self.PLACEHOLDER)
        receipt = self.root / "receipt"
        result = self.verify("--record", str(receipt), "--tree-class", "disposable-fixture")
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertFalse(receipt.exists())

    def test_listing_the_placeholder_still_works(self) -> None:
        self.configure(self.PLACEHOLDER)
        result = self.verify("--list")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("unwired ::", result.stdout)

    def test_a_placeholder_left_next_to_real_phases_still_runs_and_fails(self) -> None:
        self.configure(f"tests :: {shell_command(sys.executable, '-c', 'pass')}\n" + self.PLACEHOLDER)
        result = self.verify()
        self.assertNotIn(result.returncode, (0, 2), result.stdout + result.stderr)
        self.assertIn("[2/2] unwired", result.stdout)


FIXTURE_PHASE = """import os, pathlib, subprocess, sys, tempfile
# What a test fixture does: make a throwaway repository and commit to it.
leaked = sorted(name for name in os.environ if name in {"GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"})
if leaked:
    print("inherited Git variables: " + ", ".join(leaked), file=sys.stderr)
work = pathlib.Path(tempfile.mkdtemp(prefix="fixture "))
git = ["git", "-c", "user.name=Fixture", "-c", "user.email=user@example.com", "-c", "commit.gpgsign=false", "-C", str(work)]
subprocess.run([*git, "init", "-q"], check=True)
subprocess.run([*git, "config", "core.autocrlf", "false"], check=True)
(work / "file.txt").write_text("fixture\\n", encoding="utf-8")
subprocess.run([*git, "add", "file.txt"], check=True)
subprocess.run([*git, "commit", "-q", "-m", "fixture"], check=True)
sys.exit(3 if leaked else 0)
"""


class GitEnvironmentIsolationTests(unittest.TestCase):
    """Hooks, `git rebase --exec` and wrappers export GIT_DIR and friends. A verification phase
    that inherits them writes its fixtures into that repository: one run re-initialized a shared
    repository as bare. The gate entry points must start every phase without them."""

    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory(prefix="agentsmith verify git env ")
        base = Path(self.temporary.name)
        self.clean = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
        self.sentinel = base / "sentinel"
        subprocess.run(["git", "init", "-q", str(self.sentinel)], env=self.clean, check=True)
        subprocess.run(["git", "-C", str(self.sentinel), "-c", "user.name=Sentinel", "-c", "user.email=user@example.com",
                        "-c", "commit.gpgsign=false", "commit", "-q", "--allow-empty", "-m", "sentinel"],
                       env=self.clean, check=True)
        self.project = base / "project"
        (self.project / ".harness").mkdir(parents=True)
        (self.project / "fixture_phase.py").write_text(FIXTURE_PHASE, encoding="utf-8")
        command = shell_command(sys.executable, str(self.project / "fixture_phase.py"))
        (self.project / ".harness" / "verify.conf").write_text(f"fixture :: {command}\n", encoding="utf-8")
        self.inherited = {**os.environ, "GIT_DIR": str(self.sentinel / ".git"),
                          "GIT_WORK_TREE": str(self.sentinel), "GIT_INDEX_FILE": str(self.sentinel / ".git" / "index")}

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def snapshot(self) -> tuple[bytes, bytes, bytes]:
        git = ["git", "-C", str(self.sentinel)]
        refs = subprocess.run([*git, "for-each-ref", "--format=%(refname) %(objectname)"], env=self.clean,
                              capture_output=True, check=True).stdout
        objects = subprocess.run([*git, "count-objects", "-v"], env=self.clean, capture_output=True, check=True).stdout
        return (self.sentinel / ".git" / "config").read_bytes(), refs, objects

    def assert_sentinel_untouched(self, command: list[str]) -> None:
        before = self.snapshot()
        result = subprocess.run(command, cwd=self.project, env=self.inherited, text=True, encoding="utf-8",
                                errors="replace", capture_output=True, check=False)
        self.assertEqual(self.snapshot(), before, result.stdout + result.stderr)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_python_runner_clears_inherited_git_environment(self) -> None:
        self.assert_sentinel_untouched([sys.executable, str(CORE), "verify", "--target", str(self.project)])

    def test_recording_runner_clears_inherited_git_environment(self) -> None:
        self.assert_sentinel_untouched([sys.executable, str(CORE), "verify", "--target", str(self.project),
                                        "--record", str(self.project / "receipt"), "--tree-class", "disposable-fixture"])

    @unittest.skipIf(os.name == "nt", "verify.sh is the POSIX repository runner")
    def test_repository_runner_clears_inherited_git_environment(self) -> None:
        (self.project / "scripts").mkdir()
        runner = self.project / "scripts" / "verify.sh"
        runner.write_bytes((ROOT / "scripts" / "verify.sh").read_bytes())
        self.assert_sentinel_untouched(["bash", str(runner)])


class VerifyLockTests(unittest.TestCase):
    """Two gates in one worktree (two agents, a hook and a manual run) interleave fixtures and receipts.
    One per-worktree lock under the worktree's Git directory lets only one run at a time."""

    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory(prefix="agentsmith verify lock ")
        self.root = Path(self.temporary.name) / "project"
        (self.root / ".harness").mkdir(parents=True)
        self.env = {key: value for key, value in os.environ.items() if not key.startswith(("GIT_", "AGENTSMITH_VERIFY"))}
        self.env.update(GIT_AUTHOR_NAME="Fixture", GIT_AUTHOR_EMAIL="user@example.com",
                        GIT_COMMITTER_NAME="Fixture", GIT_COMMITTER_EMAIL="user@example.com")
        # Git for Windows' system configuration turns on core.autocrlf, while the evidence recorder
        # runs this test with system configuration off. Played here on every system: the fixture's
        # own Git calls see autocrlf=true, the in-process checks do not.
        windows_like = Path(self.temporary.name) / "windows-system.gitconfig"
        windows_like.write_text("[core]\n\tautocrlf = true\n", encoding="utf-8")
        self.env["GIT_CONFIG_SYSTEM"] = str(windows_like)
        self.git("init", "-q")
        # Clean by construction: line endings are pinned in the repository itself, which outranks
        # system and global configuration, so every process reads the same bytes as committed.
        self.git("config", "core.autocrlf", "false")
        self.git("config", "core.safecrlf", "false")
        self.marker = self.root.parent / "phase-ran"
        # A checkout made with autocrlf=true holds CRLF text, as the Windows runner's copy of verify.sh does.
        (self.root / "notes.txt").write_bytes(b"one\r\ntwo\r\n")
        command = shell_command(sys.executable, "-c", f"open({str(self.marker)!r}, 'a').write('x')")
        (self.root / ".harness" / "verify.conf").write_text(f"mark :: {command}\n", encoding="utf-8")
        # verify.sh finds its project from its own location, so the fixture carries a committed copy.
        (self.root / "scripts").mkdir()
        (self.root / "scripts" / "verify.sh").write_bytes((ROOT / "scripts" / "verify.sh").read_bytes())
        self.git("add", ".")
        self.git("-c", "commit.gpgsign=false", "commit", "-qm", "fixture")
        self.lock = Path(self.git("rev-parse", "--absolute-git-dir")) / "agentsmith-verify.lock"

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def git(self, *arguments: str) -> str:
        return subprocess.run(["git", "-C", str(self.root), *arguments], env=self.env, capture_output=True,
                              text=True, check=True).stdout.strip()

    def hold(self, pid: int) -> None:
        self.lock.write_text(json.dumps({"pid": pid, "started_at": "2026-11-06T10:00:00Z", "runner": "test"}),
                             encoding="utf-8")

    def runners(self) -> list[list[str]]:
        found = [[sys.executable, str(CORE), "verify", "--target", str(self.root)]]
        if os.name != "nt" and shutil.which("bash"):
            found.append(["bash", str(self.root / "scripts" / "verify.sh")])
        return found

    def run_gate(self, command: list[str], *extra: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run([*command, *extra], cwd=self.root, env=self.env, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=60)

    def test_a_last_phase_without_a_line_end_still_runs(self) -> None:
        (self.root / ".harness" / "verify.conf").write_text("first :: echo ran-first\nlast :: exit 1", encoding="utf-8", newline="")
        for command in self.runners():
            with self.subTest(runner=command[1]):
                self.assertIn("last", self.run_gate(command, "--list").stdout)
                result = self.run_gate(command)
                self.assertIn("ran-first", result.stdout)
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)

    def test_a_second_gate_in_the_same_worktree_fails_fast_and_names_the_holder(self) -> None:
        for command in self.runners():
            with self.subTest(runner=command[1]):
                self.hold(os.getpid())  # this test process is alive
                result = self.run_gate(command)
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                self.assertIn(f"pid {os.getpid()}", result.stdout + result.stderr)
                self.assertIn("2026-11-06T10:00:00Z", result.stdout + result.stderr)
                self.assertFalse(self.marker.exists())
                self.assertTrue(self.lock.exists())  # the holder's lock is left alone
                self.lock.unlink()

    def test_wait_runs_after_the_holder_releases(self) -> None:
        for command in self.runners():
            with self.subTest(runner=command[1]):
                self.hold(os.getpid())
                # The holder releases as a real gate does, retrying a Windows sharing denial.
                release = threading.Timer(1.0, AGENTSMITH.remove_verify_lock_file, (self.lock,))
                release.start()
                started = time.monotonic()
                try:
                    result = self.run_gate(command, "--wait")
                finally:
                    release.join()
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertGreaterEqual(time.monotonic() - started, 0.9)
                self.assertTrue(self.marker.exists())
                self.assertFalse(self.lock.exists())
                self.marker.unlink()

    def test_a_lock_left_by_a_dead_process_is_reclaimed(self) -> None:
        for command in self.runners():
            with self.subTest(runner=command[1]):
                gone = subprocess.Popen([sys.executable, "-c", "pass"])
                gone.wait()
                self.hold(gone.pid)
                result = self.run_gate(command)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertTrue(self.marker.exists())
                self.assertFalse(self.lock.exists())
                self.marker.unlink()

    def test_a_gate_started_by_the_holder_does_not_wait_for_itself(self) -> None:
        # A phase that runs the gate on the same worktree (for example a runner's own tests).
        inner = shell_command(sys.executable, str(CORE), "verify", "--target", str(self.root), "--only", "mark")
        conf = (self.root / ".harness" / "verify.conf").read_text(encoding="utf-8")
        (self.root / ".harness" / "verify.conf").write_text(conf + f"nested :: {inner}\n", encoding="utf-8")
        result = self.run_gate(self.runners()[0])
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.marker.read_text(encoding="utf-8"), "xx")

    def test_a_sharing_denial_on_delete_is_retried(self) -> None:
        # Windows refuses to delete a file another process has open: a waiting gate reading the lock
        # while the holder releases it, or while a stale lock is reclaimed.
        real_unlink = Path.unlink
        denials = {"left": 2}

        def busy_unlink(path: Path, missing_ok: bool = False) -> None:
            if path.name == "agentsmith-verify.lock" and denials["left"]:
                denials["left"] -= 1
                raise PermissionError(13, "The process cannot access the file because it is being used by another process")
            real_unlink(path, missing_ok=missing_ok)

        self.hold(os.getpid())
        with mock.patch.object(Path, "unlink", busy_unlink):
            AGENTSMITH.release_verify_lock(self.lock)
        self.assertFalse(self.lock.exists())
        gone = subprocess.Popen([sys.executable, "-c", "pass"])
        gone.wait()
        self.hold(gone.pid)
        denials["left"] = 2
        with mock.patch.object(Path, "unlink", busy_unlink), mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("AGENTSMITH_VERIFY_LOCK", None)
            taken = AGENTSMITH.acquire_verify_lock(self.root)
        try:
            self.assertEqual(json.loads(self.lock.read_text(encoding="utf-8"))["pid"], os.getpid())
        finally:
            AGENTSMITH.release_verify_lock(taken)

    def read_only_git(self, folder: Path) -> object:
        """Codex's workspace-write sandbox: the project is writable, its .git folder is not."""
        real_open = os.open

        def denied(path: object, flags: int, *rest: object, **named: object) -> int:
            if Path(str(path)).parent == folder and flags & os.O_CREAT:
                raise PermissionError(1, "Operation not permitted", str(path))
            return real_open(path, flags, *rest, **named)

        return mock.patch.object(AGENTSMITH.os, "open", denied)

    def acquire(self, **options: object) -> tuple[Path | None, str]:
        said = io.StringIO()
        with mock.patch.dict(os.environ), contextlib.redirect_stderr(said), contextlib.redirect_stdout(said):
            os.environ.pop("AGENTSMITH_VERIFY_LOCK", None)
            taken = AGENTSMITH.acquire_verify_lock(self.root, denied_seconds=0, **options)
        return taken, said.getvalue()

    def test_a_read_only_git_folder_uses_the_lock_in_the_harness_folder(self) -> None:
        spare = self.root / ".harness" / "verify.lock"
        with self.read_only_git(self.lock.parent):
            taken, said = self.acquire()
        self.assertEqual(taken, spare)
        self.assertEqual(json.loads(spare.read_text(encoding="utf-8"))["pid"], os.getpid())
        self.assertIn("not writable", said)
        AGENTSMITH.release_verify_lock(taken)
        self.assertFalse(spare.exists())

    def test_a_read_only_run_still_respects_a_gate_that_holds_the_git_lock(self) -> None:
        self.hold(os.getpid())
        spare = self.root / ".harness" / "verify.lock"
        with self.read_only_git(self.lock.parent), self.assertRaises(AGENTSMITH.VerifyLockHeld):
            self.acquire()
        self.assertFalse(spare.exists())  # nothing is left behind
        self.assertTrue(self.lock.exists())
        self.lock.unlink()
        gone = subprocess.Popen([sys.executable, "-c", "pass"])
        gone.wait()
        self.hold(gone.pid)  # a dead gate's lock, which this run cannot delete, does not block it
        with self.read_only_git(self.lock.parent):
            taken, _ = self.acquire()
        self.assertEqual(taken, spare)
        AGENTSMITH.release_verify_lock(taken)

    def test_a_dead_gates_lock_on_a_read_only_disk_does_not_end_in_a_traceback(self) -> None:
        gone = subprocess.Popen([sys.executable, "-c", "pass"])
        gone.wait()
        self.hold(gone.pid)
        real_unlink, spare = Path.unlink, self.root / ".harness" / "verify.lock"

        def read_only_disk(path: Path, *rest: object, **named: object) -> None:
            if path == self.lock:
                raise OSError(errno.EROFS, "Read-only file system", str(path))
            return real_unlink(path, *rest, **named)

        began = time.monotonic()
        with mock.patch.object(Path, "unlink", read_only_disk):
            taken, _ = self.acquire()
        self.assertEqual(taken, spare)
        self.assertLess(time.monotonic() - began, 3)  # a read-only disk stays read-only: no retry
        AGENTSMITH.release_verify_lock(taken)

    def test_a_normal_gate_respects_a_read_only_run(self) -> None:
        spare = self.root / ".harness" / "verify.lock"
        for command in self.runners():
            with self.subTest(runner=command[1]):
                spare.write_text(json.dumps({"pid": os.getpid(), "started_at": "2026-12-25T10:00:00Z"}), encoding="utf-8")
                result = self.run_gate(command)
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                self.assertIn(f"pid {os.getpid()}", result.stdout + result.stderr)
                self.assertIn("verify.lock", result.stdout + result.stderr)
                self.assertFalse(self.marker.exists())
                self.assertFalse(self.lock.exists())
                self.assertTrue(spare.exists())
                release = threading.Timer(1.0, AGENTSMITH.remove_verify_lock_file, (spare,))
                release.start()
                try:
                    result = self.run_gate(command, "--wait")
                finally:
                    release.join()
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertTrue(self.marker.exists())
                self.assertFalse(self.lock.exists())
                self.marker.unlink()

    def test_no_writable_place_is_a_clear_error(self) -> None:
        real_open = os.open

        def denied(path: object, flags: int, *rest: object, **named: object) -> int:
            if flags & os.O_CREAT and str(path).endswith(".lock"):
                raise PermissionError(1, "Operation not permitted", str(path))
            return real_open(path, flags, *rest, **named)

        with mock.patch.object(AGENTSMITH.os, "open", denied), self.assertRaisesRegex(
                AGENTSMITH.CliError, "not writable"):
            self.acquire()

    def test_a_receipt_names_its_tree_and_a_different_tree_is_refused(self) -> None:
        record = self.root.parent / "receipt"
        result = self.run_gate(self.runners()[0], "--record", str(record), "--tree-class", "disposable-fixture")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        receipt = json.loads((record / "receipt.json").read_text(encoding="utf-8"))
        self.assertEqual(receipt["git"]["tree"], self.git("rev-parse", "HEAD^{tree}"))
        self.assertIsNone(AGENTSMITH.verification_receipt_problem(receipt, self.root))
        (self.root / "added.txt").write_text("changed\n", encoding="utf-8")
        self.git("add", "added.txt")
        self.assertIn("tree", AGENTSMITH.verification_receipt_problem(receipt, self.root))
        self.git("-c", "commit.gpgsign=false", "commit", "-qm", "another tree")
        self.assertIn("tree", AGENTSMITH.verification_receipt_problem(receipt, self.root))
        self.assertIn("tree", AGENTSMITH.verification_receipt_problem({**receipt, "git": {}}, self.root))

if __name__ == "__main__":
    unittest.main()
