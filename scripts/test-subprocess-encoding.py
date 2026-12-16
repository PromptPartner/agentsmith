#!/usr/bin/env python3
"""Child-process output in agentsmith.py is read as UTF-8 on every platform.

Text mode without an encoding decodes with the platform default: cp1252 on most Windows machines.
Git prints paths and branch names as UTF-8, so a folder or branch with a non-ASCII letter came back
garbled there. The behaviour tests below simulate that default on any platform.
"""

from __future__ import annotations

import _fixture_git  # first: keeps every Git fixture out of an inherited repository
_fixture_git.isolate()
import ast
from contextlib import redirect_stdout
import io
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import agentsmith as runtime  # noqa: E402

BRANCH = "feature-" + chr(0xFC)  # feature-ü


def text_mode_calls_without_encoding(source: str) -> list[int]:
    missing = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Call):
            continue
        name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
        keywords = {keyword.arg: keyword.value for keyword in node.keywords}
        text = keywords.get("text", keywords.get("universal_newlines"))
        if (name in {"run", "Popen", "check_output"} and isinstance(text, ast.Constant) and text.value
                and "encoding" not in keywords):
            missing.append(node.lineno)
    return missing


class StaticTests(unittest.TestCase):
    def test_every_text_mode_subprocess_names_its_encoding(self) -> None:
        source = (ROOT / "agentsmith.py").read_text(encoding="utf-8")
        self.assertEqual(text_mode_calls_without_encoding(source), [],
                         "agentsmith.py lines with a text-mode subprocess and no encoding")


class WindowsDefaultDecodingTests(unittest.TestCase):
    """Each test runs git under a simulated cp1252 default and expects the UTF-8 text back."""

    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory(prefix="agentsmith encoding " + chr(0xFC) + " ")
        self.repo = Path(self.temporary.name).resolve() / ("projekt-" + chr(0xFC))
        self.repo.mkdir()
        git = ["-C", str(self.repo)]
        _fixture_git.run_git([*git, "init", "-q", "-b", BRANCH], check=True)
        _fixture_git.run_git([*git, "config", "user.name", "Fixture"], check=True)
        _fixture_git.run_git([*git, "config", "user.email", "fixture@example.invalid"], check=True)
        _fixture_git.run_git([*git, "config", "commit.gpgsign", "false"], check=True)
        (self.repo / "README.md").write_text("fixture\n", encoding="utf-8")
        _fixture_git.run_git([*git, "add", "README.md"], check=True)
        _fixture_git.run_git([*git, "commit", "-q", "-m", "Erster Eintrag " + chr(0xFC)], check=True)
        self.head = _fixture_git.run_git([*git, "rev-parse", "HEAD"], capture_output=True, text=True,
                                         encoding="utf-8", check=True).stdout.strip()
        self.windows_default = mock.patch.object(subprocess, "_text_encoding", return_value="cp1252")

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def test_source_release_identity_reads_a_non_ascii_checkout_path(self) -> None:
        with mock.patch.object(runtime, "ROOT", self.repo), self.windows_default:
            identity = runtime.source_release_identity()
        self.assertEqual(identity["commit"], self.head)

    def test_memory_git_identity_reads_a_non_ascii_branch(self) -> None:
        with self.windows_default:
            branch, commit, timed_out = runtime.memory_git_identity(self.repo)
        if timed_out:
            self.skipTest("git did not answer within the memory read timeout on this host")
        self.assertEqual((branch, commit), (BRANCH, self.head))

    def test_handoff_records_a_non_ascii_branch(self) -> None:
        args = runtime.parser().parse_args(["handoff", "--target", str(self.repo)])
        with self.windows_default, redirect_stdout(io.StringIO()):
            self.assertEqual(runtime.cmd_scaffold("handoff", args), 0)
        notes = list((self.repo / ".harness" / "handoffs").glob("handoff-*.md"))
        self.assertEqual(len(notes), 1)
        self.assertIn(f"**Branch:** {BRANCH}", notes[0].read_text(encoding="utf-8"))


class PythonChildTests(unittest.TestCase):
    def test_startup_hook_child_writes_utf8_whatever_the_parent_environment_says(self) -> None:
        # The recall child prints JSON with ensure_ascii=False. A child that inherits a code page
        # writes a non-ASCII path in it, and the UTF-8 reader then garbles the context.
        calls = []

        def child(*arguments, **options):
            calls.append(options)
            return subprocess.CompletedProcess(arguments[0], 0, '{"output": "", "complete": true}', "")

        payload = '{"hook_event_name": "SessionStart", "source": "startup", "cwd": %s}' % (
            '"' + Path(tempfile.gettempdir()).resolve().as_posix() + '"')
        args = mock.Mock(memory_scope="user")
        with mock.patch.dict("os.environ", {"PYTHONIOENCODING": "cp1252"}), \
                mock.patch.object(runtime.subprocess, "run", side_effect=child), \
                mock.patch.object(sys, "stdin", io.StringIO(payload)), redirect_stdout(io.StringIO()):
            self.assertEqual(runtime.cmd_memory_startup_hook(args), 0)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0].get("encoding"), "utf-8")
        self.assertEqual((calls[0].get("env") or {}).get("PYTHONIOENCODING"), "utf-8")


if __name__ == "__main__":
    unittest.main()
