#!/usr/bin/env python3
"""`agentsmith export plugin`: a pack folder becomes an Agent Plugins 1.0.0 folder.

Every pack and output is a temporary folder built at run time. A refused export must write nothing,
and what a plugin cannot carry must be named in the output.
"""
from __future__ import annotations

import _fixture_git  # first: keeps every Git fixture out of an inherited repository
_fixture_git.isolate()
import contextlib
import json
import os
import shutil
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
CORE = ROOT / "agentsmith.py"
sys.path.insert(0, str(ROOT))
import artifact_audit  # noqa: E402
import packs  # noqa: E402
import plugin_export  # noqa: E402

HEAD = """\
schema_version = 0

[pack]
name = "data-checks"
version = "0.1.0"
description = "Checks for spreadsheet work, caf\u00e9 style."
license = "MIT"
"""
STDIO = """
[connectors.ledger]
command = "npx"
args = ["-y", "ledger-mcp@1.2.3"]
env = { LEDGER_TOKEN = "${LEDGER_TOKEN}" }
"""
REMOTE = """
[connectors.reports]
url = "https://reports.example.com/mcp"
headers = { Authorization = "Bearer ${REPORTS_TOKEN}" }
"""
SKILL = """\
---
name: reconcile
description: Reconcile two tables before a report ships. Use when totals must match a source.
---

# Reconcile

1. Load both tables.
2. Compare the totals and name each difference.
"""


def tree(root: Path) -> dict[str, bytes]:
    return {path.relative_to(root).as_posix(): path.read_bytes() for path in root.rglob("*") if path.is_file()}


class ExportTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory(prefix="agentsmith export ")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.home = self.root / "home"
        self.home.mkdir()
        self.pack = self.root / "pack-src"
        self.output = self.root / "plugin-out"
        self.env = {**os.environ, "HOME": str(self.home), "USERPROFILE": str(self.home),
                    "CODEX_HOME": str(self.home / ".codex")}

    def write(self, manifest: str = HEAD, files: dict[str, bytes] | None = None, *, skill: str | None = SKILL) -> None:
        contents = {"agentsmith-pack.toml": manifest.encode("utf-8"), **(files or {})}
        if skill is not None:
            contents["skills/reconcile/SKILL.md"] = skill.encode("utf-8")
        for relative, data in contents.items():
            path = self.pack.joinpath(*relative.split("/"))
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)

    def run_export(self, output: Path | None = None, core: Path = CORE) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(core), "export", "plugin", str(self.pack), "--output", str(output or self.output)],
            text=True, encoding="utf-8", errors="replace", capture_output=True, check=False, env=self.env, cwd=self.root)

    def exported(self) -> str:
        result = self.run_export()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout + result.stderr

    def refused(self, *expected: str, output: Path | None = None) -> str:
        before = tree(self.root)
        result = self.run_export(output)
        text = result.stdout + result.stderr
        self.assertEqual(result.returncode, 2, text)
        self.assertNotIn("Traceback", text)
        for part in expected:
            self.assertIn(part, text)
        self.assertEqual(tree(self.root), before, "a refused export must write nothing")
        self.assertFalse(self.output.exists() and output is None and "already exists" not in text)
        return text


class ExportTests(ExportTestCase):
    def test_the_plugin_has_exactly_these_bytes_on_every_system(self) -> None:
        self.write(HEAD + STDIO + REMOTE, {"LICENSE": b"MIT text\n", "skills/reconcile/scripts/a.txt": b"one\r\ntwo\n"})
        self.exported()
        manifest = (
            '{\n  "$schema": "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json",\n'
            '  "name": "data-checks",\n  "version": "0.1.0",\n'
            '  "description": "Checks for spreadsheet work, caf\u00e9 style.",\n  "license": "MIT"\n}\n')
        mcp = (
            '{\n  "$schema": "https://agent-plugins.org/schemas/1.0.0/mcp.schema.json",\n  "mcpServers": {\n'
            '    "ledger": {\n      "type": "stdio",\n      "command": "npx",\n      "args": [\n        "-y",\n'
            '        "ledger-mcp@1.2.3"\n      ],\n      "env": {\n        "LEDGER_TOKEN": "${LEDGER_TOKEN}"\n      }\n    },\n'
            '    "reports": {\n      "type": "streamable-http",\n      "url": "https://reports.example.com/mcp",\n'
            '      "headers": {\n        "Authorization": "Bearer ${REPORTS_TOKEN}"\n      }\n    }\n  }\n}\n')
        self.assertEqual(tree(self.output), {
            "plugin.json": manifest.encode("utf-8"), "mcp.json": mcp.encode("utf-8"), "LICENSE": b"MIT text\n",
            "skills/reconcile/SKILL.md": SKILL.encode("utf-8"), "skills/reconcile/scripts/a.txt": b"one\r\ntwo\n"})
        self.assertEqual(artifact_audit.audit("plugin", self.output)["verdict"], "pass")

    def test_what_a_plugin_cannot_carry_is_named(self) -> None:
        self.write(
            HEAD + 'profile = "profile.md"\n' + STDIO
            + '\n[connectors.local]\ncommand = "node"\nargs = [".agentsmith/packs/data-checks/server.js"]\n'
            + '\n[[verify]]\nlabel = "totals"\ncommand = "python3 checks/totals.py"\n'
            + '\n[requires]\ncommands = ["git"]\n',
            {"profile.md": b"## Data work\n", "checks/totals.py": b"print('ok')\n", "server.js": b"// server\n"},
            skill=SKILL + "3. Copy `.agentsmith/packs/data-checks/checks/totals.py`.\n")
        text = self.exported()
        for part in ("profile overlay (profile.md)", "verify phase totals", "[requires]", "connector local",
                     "pack file checks/totals.py", "pack file server.js", "skills/reconcile/SKILL.md:10",
                     "${LEDGER_TOKEN}", "Claude Code", "own description"):
            self.assertIn(part, text)
        self.assertEqual(set(tree(self.output)), {"plugin.json", "mcp.json", "skills/reconcile/SKILL.md"})
        self.assertEqual(list(json.loads((self.output / "mcp.json").read_bytes())["mcpServers"]), ["ledger"])

    def test_a_connector_that_names_an_uncarried_file_is_left_out(self) -> None:
        cases = (("node", "server/index.js"), ("node", "server.js"), ("node", "${PLUGIN_ROOT}/server/index.js"), ("node", ".."),
                 ("node", "--import=./a.js?x=1"), ("node", "-r./hook.js"), ("node", "${PWD}/a.js"), ("node", ".agentsmith"),
                 ("node", "."), ("node", "server/../server/index.js"), ("server/run", "x"))
        for index, (command, argument) in enumerate(cases):
            with self.subTest(command=command, argument=argument):
                self.write(HEAD + f'\n[connectors.local]\ncommand = "{command}"\nargs = ["{argument}"]\n',
                           {"server/index.js": b"//\n", "server/run": b"x\n", "server.js": b"//\n"})
                self.output = self.root / f"out-{index}"
                self.assertIn("Not carried: connector local", self.exported())
                self.assertFalse((self.output / "mcp.json").exists())

    def test_a_connector_that_names_a_carried_file_stays(self) -> None:
        for index, argument in enumerate(("${PLUGIN_ROOT}/skills/reconcile/serve.py", "./skills/reconcile/serve.py",
                                          "skills/reconcile/serve.py", "${PLUGIN_DATA}/cache", "checks", "--toolsets=checks",
                                          "${PLUGIN_ROOT}", "${PLUGIN_ROOT}/")):
            with self.subTest(argument):
                self.write(HEAD + f'\n[connectors.local]\ncommand = "python3"\nargs = ["{argument}"]\n',
                           {"skills/reconcile/serve.py": b"print('ok')\n", "checks/a.py": b"print('ok')\n"})
                self.output = self.root / f"out-{index}"
                self.exported()
                self.assertTrue((self.output / "mcp.json").exists())

    def test_the_output_asks_for_a_review_of_arguments_and_urls(self) -> None:
        self.write(HEAD + STDIO + REMOTE)
        text = self.exported()
        self.assertIn("read the arguments and URLs of ledger, reports", text)

    def test_a_console_that_cannot_print_the_path_still_gets_the_whole_report(self) -> None:
        self.write(HEAD + 'profile = "profile.md"\n', {"profile.md": b"## Data work\n"})
        for encoding in ("cp1252", "ascii"):
            with self.subTest(encoding):
                self.env["PYTHONIOENCODING"] = encoding
                result = self.run_export(self.root / f"{encoding}-\u6f22")
                self.assertEqual(result.returncode, 0, result.stderr[-400:])
                self.assertIn("Not carried: profile overlay", result.stdout)

    def test_without_connectors_there_is_no_mcp_json(self) -> None:
        self.write()
        self.assertNotIn("Not carried", self.exported())
        self.assertEqual(set(tree(self.output)), {"plugin.json", "skills/reconcile/SKILL.md"})

    @unittest.skipIf(os.name == "nt", "Windows has no executable bit")
    def test_an_executable_script_stays_executable(self) -> None:
        self.write(files={"skills/reconcile/run.py": b"print('ok')\n"})
        (self.pack / "skills/reconcile/run.py").chmod(0o755)
        self.exported()
        self.assertEqual((self.output / "skills/reconcile/run.py").stat().st_mode & 0o777, 0o755)
        self.assertEqual((self.output / "plugin.json").stat().st_mode & 0o777, 0o644)

    def test_the_copy_installed_in_a_project_exports_too(self) -> None:
        # That copy holds the bundled skills and the MCP list too, so it refuses their names as well.
        project = self.root / "project"
        project.mkdir()
        installed = subprocess.run(
            [sys.executable, str(CORE), "install", "--agent", "claude", "--profile", "software-dev", "--target", str(project)],
            text=True, encoding="utf-8", errors="replace", capture_output=True, check=False, env=self.env, cwd=self.root)
        self.assertEqual(installed.returncode, 0, installed.stdout + installed.stderr)
        self.write()
        result = self.run_export(core=project / ".agentsmith" / "agentsmith.py")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(set(tree(self.output)), {"plugin.json", "skills/reconcile/SKILL.md"})
        shutil.rmtree(self.output)
        self.write(files={"skills/verify/SKILL.md": SKILL.replace("name: reconcile", "name: verify").encode("utf-8")})
        result = self.run_export(core=project / ".agentsmith" / "agentsmith.py")
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn("the name of a skill AgentSmith ships", result.stderr)

    def test_a_skill_name_agentsmith_ships_is_refused_as_in_an_install(self) -> None:
        self.write(skill=None, files={"skills/verify/SKILL.md": SKILL.replace("name: reconcile", "name: verify").encode("utf-8")})
        self.refused("the name of a skill AgentSmith ships")

    def test_the_command_stays_out_of_the_root_help(self) -> None:
        result = subprocess.run([sys.executable, str(CORE), "--help"], text=True, capture_output=True,
                                encoding="utf-8", check=False, env=self.env)
        self.assertEqual(result.returncode, 0)
        self.assertNotIn("export", result.stdout)


class RefusalTests(ExportTestCase):
    def test_an_existing_output_is_never_written_to(self) -> None:
        self.write()
        self.output.mkdir()
        self.refused("already exists")
        (self.output / "plugin.json").write_bytes(b"mine")
        self.refused("already exists")
        self.assertEqual(tree(self.output), {"plugin.json": b"mine"})

    def test_an_output_inside_the_pack_or_a_missing_folder_is_refused(self) -> None:
        self.write()
        self.refused("inside the pack", output=self.pack / "out")
        self.refused("does not exist", output=self.root / "missing" / "out")

    def test_a_pack_with_a_real_env_file_is_not_exported(self) -> None:
        self.write(files={"skills/reconcile/.env": b"NOTE=plain words\n"})
        self.assertNotIn("plain words", self.refused("env-file skills/reconcile/.env"))

    def test_letter_case_does_not_hide_that_the_output_is_inside_the_pack(self) -> None:
        self.write()
        other = self.root / "PACK-SRC"
        if not other.exists():
            self.skipTest("this file system tells upper and lower case apart")
        self.refused("inside the pack", output=other / "out")

    def test_only_environment_references_reach_env_and_headers(self) -> None:
        # Built here so no secret-shaped text is committed; the second value looks harmless on purpose.
        values = ("s3cr3t" + "-value-" + "0123456789", "info", "prefix-${LEDGER_TOKEN}", "${LEDGER_TOKEN:-fallback}",
                  "correcthorse ${LEDGER_TOKEN}")
        for table, base in (("env", '\n[connectors.ledger]\ncommand = "npx"\nargs = ["-y", "ledger-mcp@1.2.3"]\n'),
                            ("headers", '\n[connectors.ledger]\nurl = "https://ledger.example.com/mcp"\n')):
            for value in values:
                with self.subTest(table=table, value=value):
                    self.write(HEAD + base + f'{table} = {{ SETTING = "{value}" }}\n')
                    text = self.refused("connector ledger", "SETTING")
                    self.assertNotIn(value, text)

    def test_a_credential_in_args_is_refused(self) -> None:
        self.write(HEAD + '\n[connectors.ledger]\ncommand = "npx"\n'
                   'args = ["-y", "ledger-mcp@1.2.3", "--api-key", "' + "abc123" * 3 + '"]\n')
        self.refused("mcp-credential")

    def test_a_command_the_plugin_format_refuses_is_refused(self) -> None:
        for command in ("npx -y ledger-mcp@1.2.3", "/usr/local/bin/ledger"):
            with self.subTest(command=command):
                self.write(HEAD + f'\n[connectors.ledger]\ncommand = "{command}"\n')
                self.refused("mcp-config")

    def test_skill_names_and_descriptions_must_meet_the_agent_skills_rules(self) -> None:
        for label, old, new, check in (
                ("other name", "name: reconcile", "name: other-name", "skill-name"),
                ("reserved word", "name: reconcile", "name: claude-reconcile", "skill-name"),
                ("no description", "description: Reconcile", "summary: Reconcile", "skill-description"),
                ("too long", "description: Reconcile", "description: " + "x" * 1025, "skill-description"),
                ("XML tag", "description: Reconcile", "description: <tool> Reconcile", "skill-description")):
            with self.subTest(label):
                self.write(skill=SKILL.replace(old, new))
                self.refused(check, "SKILL.md")

    def test_a_finding_that_stops_an_install_stops_the_export(self) -> None:
        self.write(skill=SKILL + "\nHidden" + chr(0x200B) + "text\n")
        self.refused("invisible-unicode")

    def test_a_pack_with_nothing_to_carry_is_refused(self) -> None:
        self.write(HEAD + 'profile = "profile.md"\n', {"profile.md": b"## Data work\n"}, skill=None)
        self.refused("no skill and no connector")

    def test_a_link_in_the_pack_is_refused(self) -> None:
        self.write()
        try:
            (self.pack / "skills/reconcile/linked.md").symlink_to(self.pack / "agentsmith-pack.toml")
        except OSError as exc:
            self.skipTest(f"this account cannot create links: {exc}")
        self.refused("symbolic link")


class ModuleTests(ExportTestCase):
    def setUp(self) -> None:
        super().setUp()
        # A shell starts a background command with SIGINT ignored, and the export keeps an ignored signal ignored.
        before = signal.signal(signal.SIGINT, signal.default_int_handler)
        self.addCleanup(signal.signal, signal.SIGINT, before)

    def build(self) -> "plugin_export.Plugin":
        return plugin_export.build(packs.load(self.pack, origin="path", audit_module=artifact_audit), artifact_audit)

    def test_a_folder_that_appears_during_the_write_is_kept(self) -> None:
        self.write()
        plugin = self.build()
        real = plugin_export.write_files
        for content in ({}, {"theirs.txt": b"someone else"}):
            with self.subTest(content=content):
                def interfere(files: dict, root: Path) -> None:
                    real(files, root)
                    self.output.mkdir(exist_ok=True)
                    for name, data in content.items():
                        (self.output / name).write_bytes(data)
                with mock.patch.object(plugin_export, "write_files", interfere):
                    with self.assertRaisesRegex(packs.PackError, "already exists"):
                        plugin_export.write(plugin, self.output)
                self.assertEqual(tree(self.output), content)
                self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["home", "pack-src", "plugin-out"])

    @unittest.skipIf(os.name == "nt", "Windows claims no name before the rename")
    def test_an_interruption_at_the_rename_leaves_no_empty_folder(self) -> None:
        self.write()
        plugin = self.build()
        with mock.patch.object(plugin_export.os, "rename", side_effect=SystemExit(143)):
            with self.assertRaises(SystemExit):
                plugin_export.write(plugin, self.output)
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["home", "pack-src"])

    def interrupted_export(self, *replaced: tuple) -> None:
        """Run export with these (object, name, function) replaced; an outer handler turns an unhandled signal into a failure."""
        numbers = [getattr(signal, n) for n in ("SIGTERM", "SIGHUP") if hasattr(signal, n)]
        before = {number: signal.getsignal(number) for number in numbers}
        def unhandled(*_: object) -> None:
            raise AssertionError("the signal was not handled")
        plugin = self.build()
        for number in numbers:
            signal.signal(number, unhandled)
        try:
            with contextlib.ExitStack() as patches:
                for target, name, function in ((plugin_export, "build", lambda *_: plugin), *replaced):
                    patches.enter_context(mock.patch.object(target, name, function))
                plugin_export.export(self.pack, self.output, audit_module=artifact_audit)
            self.assertEqual({number: signal.getsignal(number) for number in numbers}, dict.fromkeys(numbers, unhandled))
        finally:
            for number, handler in before.items():
                signal.signal(number, handler)

    @unittest.skipIf(os.name == "nt", "Windows ends a process without a signal it could handle")
    def test_a_termination_signal_leaves_nothing_behind(self) -> None:
        self.write()
        for number in (signal.SIGTERM, signal.SIGHUP):
            with self.subTest(number):
                def stop(files: dict, root: Path) -> None:
                    (root / "partial.txt").write_bytes(b"x")
                    os.kill(os.getpid(), number)
                    threading.Event().wait(5)
                with self.assertRaises(SystemExit) as raised:
                    self.interrupted_export((plugin_export, "write_files", stop))
                self.assertEqual(raised.exception.code, 128 + number)
                self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["home", "pack-src"])

    @unittest.skipIf(os.name == "nt", "Windows ends a process without a signal it could handle")
    def test_a_second_signal_does_not_stop_the_cleanup(self) -> None:
        self.write()
        real = plugin_export.shutil.rmtree
        for first in (signal.SIGTERM, signal.SIGINT):
            with self.subTest(first):
                def stop(files: dict, root: Path) -> None:
                    os.kill(os.getpid(), first)
                    threading.Event().wait(5)
                def again(path: object, **options: object) -> None:
                    if ".agentsmith-export-" in str(path):
                        cleanups.append(path)
                        for number in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
                            os.kill(os.getpid(), number)
                    real(path, **options)
                cleanups: list[object] = []
                with self.assertRaises((SystemExit, KeyboardInterrupt)):
                    self.interrupted_export((plugin_export, "write_files", stop), (plugin_export.shutil, "rmtree", again))
                self.assertEqual(len(cleanups), 1)
                self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["home", "pack-src"])

    @unittest.skipIf(os.name == "nt", "Windows ends a process without a signal it could handle")
    def test_a_signal_right_after_the_rename_still_removes_the_temporary_folder(self) -> None:
        self.write()
        real = os.rename
        def renamed(source: object, target: object) -> None:
            real(source, target)
            os.kill(os.getpid(), signal.SIGTERM)
        self.interrupted_export((plugin_export.os, "rename", renamed))
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["home", "pack-src", "plugin-out"])
        self.assertTrue((self.output / "plugin.json").is_file())

    @unittest.skipIf(not hasattr(signal, "SIGHUP"), "Windows has no SIGHUP")
    def test_a_signal_the_caller_ignores_stays_ignored(self) -> None:
        self.write()
        before = signal.signal(signal.SIGHUP, signal.SIG_IGN)  # what nohup does
        try:
            with plugin_export.termination_unwinds():
                self.assertEqual(signal.getsignal(signal.SIGHUP), signal.SIG_IGN)
        finally:
            signal.signal(signal.SIGHUP, before)

    def test_a_failed_write_removes_only_the_new_folder(self) -> None:
        self.write()
        plugin = self.build()
        before = tree(self.root)
        with mock.patch.object(plugin_export, "write_files", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                plugin_export.write(plugin, self.output)
        self.assertFalse(self.output.exists())
        self.assertEqual(tree(self.root), before)

    def test_a_folder_made_by_someone_else_is_never_written_to(self) -> None:
        # Past the first check: another process may make the folder while the pack is audited.
        self.write()
        plugin = self.build()
        self.output.mkdir()
        with self.assertRaisesRegex(packs.PackError, "already exists"):
            plugin_export.write(plugin, self.output)
        self.assertEqual(tree(self.output), {})
        self.assertTrue(self.output.is_dir())

    def test_the_built_plugin_is_audited_before_it_is_written(self) -> None:
        self.write()
        failing = mock.Mock(wraps=artifact_audit)
        failing.ENV_REFERENCE = artifact_audit.ENV_REFERENCE
        failing.audit.side_effect = lambda kind, path: {
            "verdict": "fail", "unreadable": [],
            "findings": [{"gating": True, "check": "sentinel", "path": "plugin.json", "line": None, "message": "no"}]}
        pack = packs.load(self.pack, origin="path", audit_module=artifact_audit)
        with self.assertRaisesRegex(packs.PackError, "sentinel"):
            plugin_export.build(pack, failing)


if __name__ == "__main__":
    unittest.main()
