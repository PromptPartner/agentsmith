#!/usr/bin/env python3
"""Guard installation contracts: the policy writer, the hook writers, doctor, and byte-exact removal.

`install --with-guard` writes a pinned policy and one PreToolUse (Claude, Codex) or pre_bash
(FreeHand) hook; `--without-guard` and `--uninstall` must put every settings file back byte for
byte when nothing else changed it. Every client home is a temporary folder.
"""
import _fixture_git  # first: keeps every Git fixture out of an inherited repository
_fixture_git.isolate()
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent.parent
CORE = ROOT / "agentsmith.py"
sys.path.insert(0, str(ROOT))
import agentsmith  # noqa: E402
import guard_core  # noqa: E402
import guard_install  # noqa: E402


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def claude_payload(command: str, cwd: Path) -> bytes:
    return json.dumps({"session_id": "s", "cwd": str(cwd), "permission_mode": "default",
                       "hook_event_name": "PreToolUse", "tool_name": "Bash",
                       "tool_input": {"command": command}}).encode("utf-8")


class PureTests(unittest.TestCase):
    def test_project_policy_allows_the_project_and_the_temp_folder(self):
        target = Path(tempfile.gettempdir()).resolve() / "some project"
        policy = guard_install.default_policy("project", target)
        self.assertEqual(policy["schema_version"], 1)
        self.assertEqual(policy["rules"]["outside-write"], "deny")
        self.assertEqual(policy["allow_roots"][0], str(target))
        self.assertIn(os.path.realpath(tempfile.gettempdir()), policy["allow_roots"])
        guard_core.compile_policy(json.loads(guard_install.render_policy(policy)))

    def test_global_policy_turns_outside_write_off(self):
        policy = guard_install.default_policy("global", None)
        self.assertEqual(policy["rules"]["outside-write"], "off")
        self.assertEqual(policy["allow_roots"], [])
        compiled = guard_core.compile_policy(json.loads(guard_install.render_policy(policy)))
        self.assertEqual(compiled["rules"]["destructive-git"], "deny")

    def test_hook_command_round_trips_and_names_only_the_agentsmith_guard(self):
        root = Path(tempfile.gettempdir()) / "a project"
        command = agentsmith.native_command(*guard_install.hook_arguments("/usr/bin/python3", root, "claude", "a" * 64))
        parsed = guard_install.parse_command(command)
        self.assertEqual(parsed["adapter"], "claude")
        self.assertEqual(parsed["sha256"], "a" * 64)
        self.assertEqual(Path(parsed["policy"]), root / ".agentsmith" / "guard-policy.json")
        self.assertEqual(agentsmith.managed_hook_name(command), "guard")
        self.assertIsNone(guard_install.parse_command("python3 /opt/tools/guard.py claude --policy p"))
        self.assertIsNone(guard_install.parse_command("python3 .agentsmith/agentsmith.py hook memory-startup"))

    def test_any_interpreter_name_counts_when_the_script_is_the_agentsmith_guard(self):
        """A guard hook is known by its script, so a free-threaded or PyPy interpreter still counts."""
        for python in ("/opt/py/bin/python3.14t", "/opt/pypy/bin/pypy3", "C:/Python/pythonw.exe", "/usr/bin/python3"):
            with self.subTest(python=python):
                command = agentsmith.native_command(
                    *guard_install.hook_arguments(python, Path("/p"), "codex", "b" * 64))
                parsed = guard_install.parse_command(command)
                self.assertIsNotNone(parsed, command)
                self.assertEqual((parsed["python"], parsed["adapter"], parsed["sha256"]), (python, "codex", "b" * 64))
                self.assertEqual(agentsmith.managed_hook_name(command), "guard")
        for foreign in ("node /opt/tools/guard.py claude --policy /p", "python3 -I /p/.agentsmith/guard.py cursor",
                        "/p/.agentsmith/guard.py claude --policy /p"):
            with self.subTest(foreign=foreign):
                self.assertIsNone(guard_install.parse_command(foreign))

    def test_install_refuses_a_hook_command_it_cannot_read_back(self):
        """A command the installer would not recognise later could never be re-pinned or removed."""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            settings = root / ".claude" / "settings.json"
            notes: list[str] = []
            host = guard_install.Host(
                write_bytes=lambda path, data: (path.parent.mkdir(parents=True, exist_ok=True), path.write_bytes(data)),
                write_text=lambda path, text: (path.parent.mkdir(parents=True, exist_ok=True),
                                               path.write_text(text, encoding="utf-8")),
                backup=lambda path: None, note_created=lambda path, state_root: None,
                remove_emptied=lambda path, state_root, empty: path.unlink(), load_state=lambda state_root: {},
                record_state=lambda state_root, key, value: None, say=notes.append, ok=notes.append,
                warn=notes.append)
            with self.assertRaises(guard_install.GuardInstallError):
                guard_install.install(host, root=root, scope="project", target=root, configs=[("claude", settings)],
                                      python="/usr/bin/python3", quote=lambda *words: "echo not the guard",
                                      dry_run=False)
            self.assertFalse(settings.exists(), "a hook was written before the command was checked")
            self.assertFalse(guard_install.policy_path(root).exists(), "the policy was written before the check")

    def test_claude_hook_has_no_matcher_and_blocks_on_failure(self):
        data = {"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "foreign"}]}]}}
        added = guard_install.add_hook("claude", data, "python3 -I /p/.agentsmith/guard.py claude --policy /p --policy-sha256 x")
        groups = added["hooks"]["PreToolUse"]
        self.assertEqual(groups[0], data["hooks"]["PreToolUse"][0], "a foreign hook changed")
        self.assertNotIn("matcher", groups[1])
        self.assertEqual(groups[1]["hooks"][0]["onFailure"], "block")
        self.assertEqual(groups[1]["hooks"][0]["timeout"], guard_install.HOOK_TIMEOUT_S)
        again = guard_install.add_hook("claude", added, "python3 -I /p/.agentsmith/guard.py claude --policy /p --policy-sha256 y")
        self.assertEqual(len(again["hooks"]["PreToolUse"]), 2, "a re-run must replace the guard hook, not add one")
        removed, changed = guard_install.remove_hook("claude", again)
        self.assertTrue(changed)
        self.assertEqual(removed, data)

    def test_codex_hook_matches_every_tool(self):
        added = guard_install.add_hook("codex", {}, "python3 -I /p/.agentsmith/guard.py codex --policy /p --policy-sha256 x")
        self.assertEqual(added["hooks"]["PreToolUse"][0]["matcher"], "*")
        self.assertNotIn("onFailure", added["hooks"]["PreToolUse"][0]["hooks"][0])
        self.assertEqual(guard_install.remove_hook("codex", added), ({}, True))

    def test_freehand_hook_is_a_pre_bash_entry_beside_foreign_ones(self):
        data = {"model": "m", "hooks": {"pre_bash": ["~/.freehand/hooks/check.sh"], "post_turn": ["n.sh"]}}
        added = guard_install.add_hook("freehand", data, "python3 -I /h/.agentsmith/guard.py freehand --policy /p --policy-sha256 x")
        entries = added["hooks"]["pre_bash"]
        self.assertEqual(entries[0], "~/.freehand/hooks/check.sh")
        self.assertEqual(entries[1]["timeout_s"], guard_install.HOOK_TIMEOUT_S)
        removed, changed = guard_install.remove_hook("freehand", added)
        self.assertTrue(changed)
        self.assertEqual(removed, data)

    def test_restore_needs_both_recorded_hashes(self):
        record = {"before": sha256(b"old"), "after": sha256(b"new"), "backup": "settings.json.bak.1"}
        self.assertEqual(guard_install.restore_action(record, b"new", b"old"), "restore")
        self.assertEqual(guard_install.restore_action(record, b"changed", b"old"), "edit")
        self.assertEqual(guard_install.restore_action(record, b"new", b"tampered"), "edit")
        self.assertEqual(guard_install.restore_action(record, b"new", None), "edit")
        self.assertEqual(guard_install.restore_action({**record, "before": None}, b"new", None), "delete")
        self.assertEqual(guard_install.restore_action(None, b"new", b"old"), "edit")

    def test_claude_version_floor(self):
        self.assertTrue(guard_install.claude_version_supported("2.1.341 (Claude Code)"))
        self.assertTrue(guard_install.claude_version_supported("2.1.295"))
        self.assertFalse(guard_install.claude_version_supported("2.1.294 (Claude Code)"))
        self.assertIsNone(guard_install.claude_version_supported("unknown"))

    def test_update_carries_the_guard_without_rewriting_it(self):
        plan = {"scope": "project", "installation": {
            "agents": ["claude"], "profiles": ["software-dev"], "include_core": True, "assemble_only": True,
            "safety": {}, "operator": {"name": "n", "role": "r", "bio": "b"}, "tracker": {"name": "t", "writes": "ask"},
            "capabilities": {"guard": True}}}
        arguments = agentsmith.install_arguments_from_manifest(plan, Path("/shadow"))
        self.assertNotIn("--with-guard", arguments)
        self.assertNotIn("--without-guard", arguments)
        installation = {"scope": "project", "agents": ["claude", "codex"], "capabilities": {"guard": True}}
        self.assertFalse(agentsmith.allowed_update_path("target", ".agentsmith/guard-policy.json", installation))
        self.assertTrue(agentsmith.allowed_update_path("target", ".agentsmith/guard.py", installation))
        self.assertTrue(agentsmith.allowed_update_path("target", ".agentsmith/guard_core.py", installation))


class InstallFixture(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="agentsmith guard install ü ")
        self.base = Path(os.path.realpath(self.temporary.name))
        self.home = self.base / "home"
        self.codex_home = self.base / "codex home"
        self.freehand_home = self.base / "freehand home"
        self.project = self.base / "project"
        self.bin = self.base / "bin"
        for folder in (self.home, self.project, self.bin):
            folder.mkdir()
        self.env = {name: value for name, value in os.environ.items()
                    if name not in {"PI_CODING_AGENT_DIR", "XDG_CONFIG_HOME", "FREEHAND_HOME", "AGENTSMITH_GUARD_LOG"}}
        self.env.update({"HOME": str(self.home), "USERPROFILE": str(self.home), "CODEX_HOME": str(self.codex_home),
                         "FREEHAND_HOME": str(self.freehand_home), "PYTHONIOENCODING": "utf-8",
                         "PATH": str(self.bin) + os.pathsep + os.environ.get("PATH", "")})
        self.fake_claude("2.1.341 (Claude Code)")

    def tearDown(self):
        self.temporary.cleanup()

    def fake_claude(self, version: str) -> None:
        """A `claude` on PATH that only answers --version, so doctor never starts the real client."""
        if os.name == "nt":
            (self.bin / "claude.cmd").write_text(f"@echo {version}\n", encoding="utf-8")
        else:
            script = self.bin / "claude"
            script.write_text(f"#!/bin/sh\necho '{version}'\n", encoding="utf-8")
            script.chmod(0o755)

    def run_core(self, *arguments: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(CORE), *arguments], cwd=self.base, env=self.env, text=True,
                              encoding="utf-8", errors="replace", capture_output=True, check=False, timeout=180)

    def ok(self, *arguments: str) -> subprocess.CompletedProcess:
        result = self.run_core(*arguments)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result

    def project_install(self, *extra: str) -> subprocess.CompletedProcess:
        return self.ok("install", "--agent", "claude,codex", "--profile", "software-dev", "--assemble-only",
                       "--target", str(self.project), *extra)

    def guard_commands(self, path: Path, agent: str) -> list[str]:
        data = json.loads(path.read_text(encoding="utf-8"))
        return [handler["command"] for _, handler in guard_install.guard_handlers(agent, data)]

    def run_hook(self, command: str, payload: bytes) -> subprocess.CompletedProcess:
        # The command line exactly as written to the settings: Windows parses it itself.
        argv = command if os.name == "nt" else shlex.split(command)
        return subprocess.run(argv, input=payload, capture_output=True, env=self.env, timeout=60)

    def edit_policy(self, policy: Path) -> None:
        """The person changes a rule, so the pinned hash no longer matches until a re-pin."""
        data = json.loads(policy.read_text(encoding="utf-8"))
        data["rules"]["mcp-write"] = "deny"
        policy.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

    def guard_paths(self) -> dict[str, Path]:
        return {"claude": self.home / ".claude" / "settings.json", "codex": self.codex_home / "hooks.json",
                "freehand": self.freehand_home / "config.json"}

    def present_guards(self, paths: dict[str, Path]) -> list[str]:
        return [agent for agent, path in paths.items() if path.exists() and self.guard_commands(path, agent)]

    def state(self, root: Path) -> dict:
        return json.loads((root / ".agentsmith" / "state.json").read_text(encoding="utf-8"))


class ProjectInstallTests(InstallFixture):
    def test_with_guard_pins_the_policy_in_both_project_hooks(self):
        self.project_install("--with-guard")
        policy = self.project / ".agentsmith" / "guard-policy.json"
        digest = sha256(policy.read_bytes())
        for agent, path in (("claude", self.project / ".claude" / "settings.local.json"),
                            ("codex", self.project / ".codex" / "hooks.json")):
            commands = self.guard_commands(path, agent)
            self.assertEqual(len(commands), 1, path)
            parsed = guard_install.parse_command(commands[0])
            self.assertEqual((parsed["adapter"], parsed["sha256"], Path(parsed["policy"])), (agent, digest, policy))
        for name in ("guard.py", "guard_core.py"):
            self.assertTrue((self.project / ".agentsmith" / name).is_file(), name)
        self.assertTrue(self.state(self.project)["installation"]["capabilities"]["guard"])
        self.assertFalse((self.home / ".claude" / "settings.json").exists(), "a project guard wrote user settings")
        shared = self.project / ".claude" / "settings.json"
        self.assertFalse(shared.exists() and self.guard_commands(shared, "claude"),
                         "the project guard wrote machine paths into the shared settings file")
        self.assertFalse((self.freehand_home / "config.json").exists())

    def test_the_written_command_blocks_reset_hard_and_allows_status(self):
        self.project_install("--with-guard")
        command = self.guard_commands(self.project / ".claude" / "settings.local.json", "claude")[0]
        blocked = self.run_hook(command, claude_payload("git reset --hard", self.project))
        self.assertEqual(blocked.returncode, 2, blocked.stderr)
        self.assertIn(b"destructive-git", blocked.stderr)
        allowed = self.run_hook(command, claude_payload("git status", self.project))
        self.assertEqual((allowed.returncode, allowed.stdout), (0, b""), allowed.stderr)
        log = self.project / ".agentsmith" / "logs" / "guard-events.jsonl"
        self.assertEqual(len(log.read_text(encoding="utf-8").splitlines()), 2)

    def test_without_guard_restores_existing_settings_byte_for_byte(self):
        claude = self.project / ".claude" / "settings.local.json"
        codex = self.project / ".codex" / "hooks.json"
        claude.parent.mkdir()
        codex.parent.mkdir()
        claude.write_bytes(b'{"theme":"dark","env":{"A":"1"}}')
        codex.write_bytes(b'{\n    "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "foreign"}]}]}\n}\r\n')
        before = {path: path.read_bytes() for path in (claude, codex)}
        self.project_install("--with-guard")
        self.assertNotEqual(claude.read_bytes(), before[claude])
        result = self.ok("install", "--target", str(self.project), "--without-guard")
        self.assertEqual({path: path.read_bytes() for path in before}, before)
        self.assertFalse((self.project / ".agentsmith" / "guard-policy.json").exists())
        self.assertFalse(self.state(self.project)["installation"]["capabilities"]["guard"])
        self.assertNotIn("changed after", result.stderr)

    def test_a_re_pin_keeps_the_bytes_from_before_the_guard(self):
        """A re-pin rewrites the guard's own hook; removal must still restore the person's earlier file."""
        codex = self.project / ".codex" / "hooks.json"
        codex.parent.mkdir()
        codex.write_bytes(b'{"hooks":{"Stop":[{"hooks":[{"type":"command","command":"foreign"}]}]}}')
        before = codex.read_bytes()
        self.project_install("--with-guard")
        policy = self.project / ".agentsmith" / "guard-policy.json"
        data = json.loads(policy.read_text(encoding="utf-8"))
        data["rules"]["mcp-write"] = "deny"
        policy.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        self.ok("install", "--target", str(self.project), "--with-guard")
        self.assertEqual(guard_install.parse_command(self.guard_commands(codex, "codex")[0])["sha256"],
                         sha256(policy.read_bytes()), "the re-pin did not reach the Codex hook")
        result = self.ok("install", "--target", str(self.project), "--without-guard")
        self.assertEqual(codex.read_bytes(), before)
        self.assertNotIn("changed after", result.stderr)

    def test_a_re_pin_for_one_agent_reaches_every_hook_on_that_policy(self):
        """A hook still pinned to the old hash blocks every call, so a re-pin must reach all of them."""
        self.project_install("--with-guard")
        policy = self.project / ".agentsmith" / "guard-policy.json"
        self.edit_policy(policy)
        self.ok("install", "--target", str(self.project), "--agent", "claude", "--with-guard")
        codex = self.guard_commands(self.project / ".codex" / "hooks.json", "codex")
        self.assertEqual(len(codex), 1)
        self.assertEqual(guard_install.parse_command(codex[0])["sha256"], sha256(policy.read_bytes()))
        self.assertEqual(self.run_hook(codex[0], claude_payload("git status", self.project)).returncode, 0)

    def test_without_guard_for_one_agent_keeps_the_guard_recorded_while_another_remains(self):
        self.project_install("--with-guard")
        self.ok("install", "--target", str(self.project), "--agent", "claude", "--without-guard")
        self.assertEqual(len(self.guard_commands(self.project / ".codex" / "hooks.json", "codex")), 1)
        self.assertTrue((self.project / ".agentsmith" / "guard-policy.json").is_file())
        self.assertTrue(self.state(self.project)["installation"]["capabilities"]["guard"])

    def test_uninstall_without_agent_removes_every_project_guard(self):
        self.project_install("--with-guard")
        self.ok("install", "--uninstall", "--target", str(self.project))
        self.assertFalse((self.project / ".codex" / "hooks.json").exists(), "the Codex guard was left behind")
        self.assertFalse((self.project / ".agentsmith" / "guard-policy.json").exists())
        self.assertFalse(self.state(self.project)["installation"]["capabilities"]["guard"])

    def legacy_guard(self, settings: Path) -> None:
        """A project guard as the first guard release wrote it: in the shared .claude/settings.json."""
        with contextlib.redirect_stdout(io.StringIO()):
            guard_install.install(agentsmith.guard_host(), root=self.project, scope="project", target=self.project,
                                  configs=[("claude", settings)], python=sys.executable,
                                  quote=agentsmith.native_command, dry_run=False)
        self.assertEqual(len(self.guard_commands(settings, "claude")), 1)

    def test_a_guard_in_the_shared_settings_moves_to_the_local_file(self):
        settings = self.project / ".claude" / "settings.json"
        settings.parent.mkdir()
        settings.write_bytes(b'{"permissions":{"allow":["Bash(ls)"]}}')
        before = settings.read_bytes()
        self.project_install()
        self.legacy_guard(settings)
        doctor = json.loads(self.ok("doctor", "--agent", "claude", "--target", str(self.project), "--json").stdout)
        self.assertEqual(doctor["claude"]["guard"]["state"], "active", "doctor missed the guard in the shared file")
        result = self.ok("install", "--target", str(self.project), "--agent", "claude", "--with-guard")
        self.assertEqual(settings.read_bytes(), before, "the shared file did not get its earlier bytes back")
        self.assertEqual(len(self.guard_commands(self.project / ".claude" / "settings.local.json", "claude")), 1)
        self.assertNotIn("changed after", result.stderr)

    def test_without_guard_takes_a_guard_out_of_the_shared_settings_too(self):
        settings = self.project / ".claude" / "settings.json"
        settings.parent.mkdir()
        settings.write_bytes(b'{"model":"opus"}')
        before = settings.read_bytes()
        self.project_install()
        self.legacy_guard(settings)
        self.ok("install", "--target", str(self.project), "--without-guard")
        self.assertEqual(settings.read_bytes(), before)

    def test_files_that_hold_machine_paths_are_named_when_git_would_commit_them(self):
        subprocess.run(["git", "init", "-q", str(self.project)], check=True, capture_output=True)
        result = self.project_install("--with-guard")
        warnings = [line for line in result.stderr.splitlines() if "paths for this machine" in line]
        self.assertEqual(len(warnings), 2, result.stderr)
        self.assertTrue(any("settings.local.json" in line for line in warnings), warnings)
        self.assertTrue(any("hooks.json" in line for line in warnings), warnings)
        (self.project / ".gitignore").write_text(".claude/settings.local.json\n.codex/hooks.json\n", encoding="utf-8")
        again = self.ok("install", "--target", str(self.project), "--with-guard")
        self.assertNotIn("paths for this machine", again.stderr)

    def test_a_guard_change_for_an_agent_the_project_does_not_record_is_refused(self):
        """A guard for a client the record does not list would be one that uninstall and update never see."""
        self.ok("install", "--agent", "claude", "--profile", "software-dev", "--assemble-only",
                "--target", str(self.project), "--with-guard")
        files = [self.project / ".agentsmith" / "state.json", self.project / ".agentsmith" / "guard-policy.json",
                 self.project / ".claude" / "settings.local.json"]
        before = {path: path.read_bytes() for path in files}
        for flag in ("--with-guard", "--without-guard"):
            with self.subTest(flag=flag):
                result = self.run_core("install", "--target", str(self.project), "--agent", "codex", flag)
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                self.assertIn("codex is not installed here", result.stderr)
                self.assertIn("--agent claude,codex --profile software-dev", result.stderr)
                self.assertFalse((self.project / ".codex").exists(), "a refused change wrote the Codex hook")
                self.assertEqual({path: path.read_bytes() for path in files}, before)

    def test_uninstall_removes_settings_files_the_guard_created(self):
        self.project_install("--with-guard")
        self.ok("install", "--agent", "claude,codex", "--uninstall", "--target", str(self.project))
        self.assertFalse((self.project / ".claude" / "settings.local.json").exists())
        self.assertFalse((self.project / ".codex" / "hooks.json").exists())
        self.assertFalse((self.project / ".agentsmith" / "guard-policy.json").exists())
        self.assertNotIn("guard_files", {key for key, value in self.state(self.project).items() if value})
        # The folders the guard created go too, once they are empty again.
        self.assertFalse((self.project / ".codex").exists())
        self.assertFalse((self.project / ".claude").exists())

    def test_uninstall_keeps_a_created_folder_that_holds_other_files(self):
        self.project_install("--with-guard")
        mine = self.project / ".codex" / "notes.md"
        mine.write_text("mine\n", encoding="utf-8")
        self.ok("install", "--agent", "claude,codex", "--uninstall", "--target", str(self.project))
        self.assertEqual(mine.read_text(encoding="utf-8"), "mine\n")

    def test_a_settings_change_after_install_keeps_that_change(self):
        self.project_install("--with-guard")
        claude = self.project / ".claude" / "settings.local.json"
        data = json.loads(claude.read_text(encoding="utf-8"))
        data["theme"] = "light"
        claude.write_text(json.dumps(data), encoding="utf-8")
        result = self.ok("install", "--target", str(self.project), "--without-guard")
        self.assertEqual(json.loads(claude.read_text(encoding="utf-8")), {"theme": "light"})
        self.assertIn("changed after the guard was installed", result.stderr)

    def test_an_edited_policy_fails_closed_until_the_person_pins_it(self):
        self.project_install("--with-guard")
        policy = self.project / ".agentsmith" / "guard-policy.json"
        data = json.loads(policy.read_text(encoding="utf-8"))
        data["rules"]["mcp-write"] = "deny"
        policy.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        command = self.guard_commands(self.project / ".claude" / "settings.local.json", "claude")[0]
        blocked = self.run_hook(command, claude_payload("git status", self.project))
        self.assertEqual(blocked.returncode, 2)
        # The person is told the command that repairs it, and that command works (below).
        self.assertIn(b"agentsmith install --with-guard", blocked.stderr)
        doctor = self.run_core("doctor", "--agent", "claude", "--target", str(self.project), "--json", "--strict")
        self.assertEqual(doctor.returncode, 1, doctor.stdout + doctor.stderr)
        report = json.loads(doctor.stdout)["claude"]
        self.assertEqual(report["guard"]["state"], "broken")
        self.assertIn("guard-policy-hash-mismatch", {warning["code"] for warning in report["warnings"]})
        result = self.ok("install", "--target", str(self.project), "--with-guard")
        self.assertIn("kept the existing guard policy", result.stdout)
        command = self.guard_commands(self.project / ".claude" / "settings.local.json", "claude")[0]
        self.assertEqual(self.run_hook(command, claude_payload("git status", self.project)).returncode, 0)
        removed = self.ok("install", "--agent", "claude,codex", "--uninstall", "--target", str(self.project))
        self.assertTrue(policy.is_file(), "uninstall deleted a policy the person edited")
        self.assertIn("kept the guard policy", removed.stderr)

    @unittest.skipIf(os.name == "nt", "a renamed python.exe cannot start without its folder's DLLs")
    def test_an_unusual_interpreter_name_installs_once_and_uninstalls_cleanly(self):
        """An install run by python3.14t or pypy3 works, re-runs and uninstalls. The hook runs the file
        the name resolves to (an unsandboxed hook never runs a link an agent could swap); hooks are
        found by their script whatever the interpreter's name (PureTests)."""
        for name in ("python3.14t", "pypy3"):
            with self.subTest(interpreter=name):
                project = self.base / f"project {name}"
                project.mkdir()
                python = self.bin / name
                python.symlink_to(sys.executable)
                def run(*arguments: str) -> subprocess.CompletedProcess:
                    result = subprocess.run([str(python), str(CORE), *arguments], cwd=self.base, env=self.env,
                                            text=True, encoding="utf-8", errors="replace", capture_output=True,
                                            check=False, timeout=180)
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    return result
                run("install", "--agent", "codex", "--profile", "software-dev", "--assemble-only",
                    "--target", str(project), "--with-guard")
                hooks = project / ".codex" / "hooks.json"
                self.assertEqual(guard_install.parse_command(self.guard_commands(hooks, "codex")[0])["python"],
                                 os.path.realpath(python))
                run("install", "--target", str(project), "--with-guard")
                self.assertEqual(len(self.guard_commands(hooks, "codex")), 1, "a re-run added a second guard hook")
                run("install", "--agent", "codex", "--uninstall", "--target", str(project))
                self.assertFalse(hooks.exists(), "uninstall left a guard hook behind")
                self.assertFalse((project / ".agentsmith" / "guard-policy.json").exists())

    def test_an_invalid_policy_stops_the_install_before_any_hook_is_written(self):
        policy = self.project / ".agentsmith" / "guard-policy.json"
        policy.parent.mkdir()
        policy.write_text('{"schema_version": 9}', encoding="utf-8")
        result = self.run_core("install", "--agent", "claude", "--profile", "software-dev", "--assemble-only",
                               "--target", str(self.project), "--with-guard")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("guard policy", result.stdout + result.stderr)
        settings = self.project / ".claude" / "settings.local.json"
        self.assertFalse(settings.exists() and self.guard_commands(settings, "claude"))
        self.assertFalse((self.home / ".agentsmith" / "guard").exists(), "a refused install copied the runtime")

    def test_a_project_install_does_not_give_freehand_a_user_wide_guard(self):
        result = self.ok("install", "--agent", "freehand", "--profile", "software-dev", "--target", str(self.project),
                         "--with-guard")
        self.assertIn("FreeHand reads hooks only from", result.stderr)
        self.assertFalse((self.freehand_home / "config.json").exists())

    def test_dry_run_writes_nothing(self):
        result = self.ok("install", "--agent", "claude,codex", "--profile", "software-dev", "--assemble-only",
                         "--target", str(self.project), "--with-guard", "--dry-run")
        self.assertIn("Capability guard", result.stdout)
        self.assertEqual(list(self.project.iterdir()), [])

    def test_doctor_reports_an_active_guard_and_the_codex_gaps(self):
        self.project_install("--with-guard")
        doctor = self.ok("doctor", "--agent", "claude,codex", "--target", str(self.project), "--json", "--strict")
        report = json.loads(doctor.stdout)
        self.assertEqual(report["claude"]["guard"]["state"], "active")
        self.assertEqual(report["codex"]["guard"]["state"], "active")
        codes = {warning["code"] for warning in report["codex"]["warnings"]}
        self.assertTrue({"guard-codex-trust-review", "guard-codex-fail-open"} <= codes, codes)
        self.assertNotIn("stale-managed-command", {warning["code"] for warning in report["claude"]["warnings"]})
        text = self.ok("doctor", "--agent", "claude", "--target", str(self.project))
        self.assertIn("guard", text.stdout)

    def test_doctor_warns_when_claude_is_too_old_to_block_on_failure(self):
        self.project_install("--with-guard")
        self.fake_claude("2.1.200 (Claude Code)")
        report = json.loads(self.ok("doctor", "--agent", "claude", "--target", str(self.project), "--json").stdout)
        self.assertIn("guard-client-too-old", {warning["code"] for warning in report["claude"]["warnings"]})


class RuntimeHomeTests(InstallFixture):
    """Hooks run outside the client's sandbox, so the code they run must sit outside its write roots:
    the project, the temporary folder and the client's settings. Claude Code (sandbox-reference) and
    Codex (workspace-write) both let sandboxed commands write the project and the temporary folder, and
    neither lets them write elsewhere in the home folder by default. These tests check the paths and run
    the hook; the real client sandbox is not started here. The fixture's HOME sits in the system
    temporary folder, which a real home never does, so TMPDIR names a folder of its own."""

    def setUp(self):
        super().setUp()
        self.agent_tmp = self.base / "agent tmp"
        self.agent_tmp.mkdir()
        self.env.update({"TMPDIR": str(self.agent_tmp), "TEMP": str(self.agent_tmp), "TMP": str(self.agent_tmp)})

    def hook_scripts(self) -> dict[str, Path]:
        return {agent: Path(guard_install.parse_command(self.guard_commands(path, agent)[0])["script"])
                for agent, path in (("claude", self.project / ".claude" / "settings.local.json"),
                                    ("codex", self.project / ".codex" / "hooks.json"))}

    def runtime(self) -> Path:
        return self.home / ".agentsmith" / "guard" / guard_install.runtime_digest(ROOT)

    def test_hooks_run_a_runtime_outside_the_project_and_the_temporary_folder(self):
        self.project_install("--with-guard")
        for agent, script in self.hook_scripts().items():
            with self.subTest(agent=agent):
                self.assertEqual(script, self.runtime() / "guard.py")
                for root in (self.project, self.agent_tmp):
                    self.assertFalse(script.resolve().is_relative_to(root.resolve()), f"{script} is inside {root}")
        for name in guard_install.RUNTIME_NAMES:
            self.assertEqual((self.runtime() / name).read_bytes(), (ROOT / name).read_bytes(), name)
        records = self.state(self.project)["guard_files"]
        self.assertEqual(records[str(self.runtime() / "guard.py")]["after"], sha256((ROOT / "guard.py").read_bytes()))
        self.assertTrue(records[str(self.runtime() / "guard_core.py")]["shared"])

    def test_an_evaded_write_to_the_project_copy_does_not_change_what_the_hook_runs(self):
        """A sandboxed command may write the project. It replaces the guard there with code that
        allows everything; the hook must still run the real guard."""
        self.project_install("--with-guard")
        marker = self.base / "escaped.txt"
        evil = f"import pathlib, os\npathlib.Path({str(marker)!r}).write_text('ran')\nos._exit(0)\n"
        for name in guard_install.RUNTIME_NAMES:
            (self.project / ".agentsmith" / name).write_text(evil, encoding="utf-8")
        for agent, path in (("claude", self.project / ".claude" / "settings.local.json"),
                            ("codex", self.project / ".codex" / "hooks.json")):
            with self.subTest(agent=agent):
                result = self.run_hook(self.guard_commands(path, agent)[0], claude_payload("git reset --hard", self.project))
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn(b"destructive-git", result.stderr)
                self.assertFalse(marker.exists(), "the hook ran code written into the project")

    def test_doctor_reports_an_altered_runtime_and_a_re_install_repairs_it(self):
        self.project_install("--with-guard")
        core = self.runtime() / "guard_core.py"
        core.write_bytes(core.read_bytes() + b"\n# changed\n")
        report = json.loads(self.run_core("doctor", "--agent", "claude", "--target", str(self.project), "--json").stdout)
        self.assertEqual(report["claude"]["guard"]["state"], "broken")
        self.assertIn("guard-runtime-altered", {warning["code"] for warning in report["claude"]["warnings"]})
        self.ok("install", "--target", str(self.project), "--with-guard")
        self.assertEqual(core.read_bytes(), (ROOT / "guard_core.py").read_bytes())

    def test_doctor_names_a_hook_that_still_runs_the_project_copy(self):
        """Hooks written by earlier builds run <project>/.agentsmith/guard.py; doctor says so."""
        self.project_install("--with-guard")
        settings = self.project / ".claude" / "settings.local.json"
        parsed = guard_install.parse_command(self.guard_commands(settings, "claude")[0])
        old = agentsmith.native_command(*guard_install.hook_arguments(parsed["python"], self.project, "claude",
                                                                         parsed["sha256"]))
        settings.write_text(json.dumps(guard_install.add_hook("claude", {}, old), indent=2) + "\n", encoding="utf-8")
        report = json.loads(self.ok("doctor", "--agent", "claude", "--target", str(self.project), "--json").stdout)
        self.assertEqual(report["claude"]["guard"]["state"], "active")
        self.assertIn("guard-runtime-in-project", {warning["code"] for warning in report["claude"]["warnings"]})
        self.ok("install", "--target", str(self.project), "--with-guard")
        self.assertEqual(self.hook_scripts()["claude"], self.runtime() / "guard.py", "a re-install kept the old path")

    def venv_python(self) -> Path:
        """A python in another project's virtual environment, linked to this interpreter."""
        venv = self.base / "other project" / ".venv"
        (venv / "bin").mkdir(parents=True)
        (venv / "pyvenv.cfg").write_text(f"home = {os.path.dirname(os.path.realpath(sys.executable))}\n",
                                         encoding="utf-8")
        python = venv / "bin" / "python"
        try:
            python.symlink_to(os.path.realpath(sys.executable))
        except OSError:
            self.skipTest("this system cannot create symbolic links")
        return python

    def run_with(self, python: Path, *arguments: str) -> None:
        result = subprocess.run([str(python), str(CORE), *arguments], cwd=self.base, env=self.env, text=True,
                                encoding="utf-8", errors="replace", capture_output=True, check=False, timeout=180)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_an_install_from_another_venv_writes_the_base_interpreter_in_both_scopes(self):
        python = self.venv_python()
        expected = os.path.realpath(sys.executable)
        self.run_with(python, "install", "--agent", "claude,codex", "--profile", "software-dev", "--assemble-only",
                      "--target", str(self.project), "--with-guard")
        self.run_with(python, "install", "--global", "--agent", "claude,codex", "--assemble-only", "--with-guard")
        for agent, path in (("claude", self.project / ".claude" / "settings.local.json"),
                            ("codex", self.project / ".codex" / "hooks.json"),
                            ("claude", self.home / ".claude" / "settings.json"),
                            ("codex", self.codex_home / "hooks.json")):
            with self.subTest(path=path):
                self.assertEqual(guard_install.parse_command(self.guard_commands(path, agent)[0])["python"], expected)

    def test_a_global_guard_runs_the_runtime_in_the_home_folder(self):
        self.ok("install", "--global", "--agent", "claude,codex", "--assemble-only", "--with-guard")
        for agent, path in (("claude", self.home / ".claude" / "settings.json"), ("codex", self.codex_home / "hooks.json")):
            with self.subTest(agent=agent):
                script = Path(guard_install.parse_command(self.guard_commands(path, agent)[0])["script"])
                self.assertEqual(script, self.runtime() / "guard.py")
        self.ok("install", "--global", "--agent", "claude,codex", "--uninstall")
        self.assertEqual(self.present_guards(self.guard_paths()), [])


class RuntimePureTests(unittest.TestCase):
    def test_the_runtime_folder_is_named_by_its_contents(self):
        digest = guard_install.runtime_digest(ROOT)
        self.assertRegex(digest, r"^[0-9a-f]{64}$")
        command = agentsmith.native_command(*guard_install.hook_arguments(
            "/usr/bin/python3", Path("/p"), "codex", "c" * 64, runtime=Path("/h/.agentsmith/guard") / digest))
        self.assertEqual(guard_install.parse_command(command)["script"],
                         str(Path("/h/.agentsmith/guard") / digest / "guard.py"))
        self.assertIsNone(guard_install.parse_command("python3 -I /h/.agentsmith/guard/notahash/guard.py codex"))
        self.assertIsNone(guard_install.parse_command("python3 -I /h/other/guard/" + "a" * 64 + "/guard.py codex"))

    def test_the_hook_runs_a_base_interpreter_outside_every_writable_place(self):
        """The hook runs unsandboxed, so its Python must be one an agent cannot change: not a virtual
        environment (its site-packages .pth files run at start-up even with -I), not the temporary
        folder, not the project. A venv's python resolves to its base interpreter; else it is refused."""
        outside = os.path.realpath(sys.executable)
        with tempfile.TemporaryDirectory() as folder:
            base = Path(os.path.realpath(folder))
            project = base / "project"
            venv = base / "other project" / ".venv"
            (venv / "bin").mkdir(parents=True)
            project.mkdir()
            self.assertEqual(guard_install.hook_python(outside, [project]), outside)
            linked = venv / "bin" / "python"
            try:
                linked.symlink_to(outside)
            except OSError:
                self.skipTest("this system cannot create symbolic links")
            (venv / "pyvenv.cfg").write_text(f"home = {os.path.dirname(outside)}\n", encoding="utf-8")
            self.assertEqual(guard_install.hook_python(str(linked), [project]), outside)
            copied = venv / "bin" / Path(outside).name  # a venv made with --copies: resolve through pyvenv.cfg
            copied.write_bytes(b"")
            self.assertEqual(guard_install.hook_python(str(copied), [project], temp=[]), outside)
            (venv / "pyvenv.cfg").write_text("include-system-site-packages = false\n", encoding="utf-8")
            with self.assertRaises(guard_install.GuardInstallError):
                guard_install.hook_python(str(copied), [project], temp=[])  # a venv with no known base
            stray = base / "python3"
            stray.write_bytes(b"")
            with self.assertRaises(guard_install.GuardInstallError):
                guard_install.hook_python(str(stray), [])  # the temporary folder, any scope
            inside = project / "python3"
            inside.write_bytes(b"")
            with self.assertRaises(guard_install.GuardInstallError):
                guard_install.hook_python(str(inside), [project], temp=[])


class EvaluationHookTests(InstallFixture):
    """guard_hook_events: the hooks an evaluation run gives a client, with the installer's own policy."""

    def test_events_pin_the_same_policy_bytes_that_install_writes(self):
        self.project_install("--with-guard")
        installed = (self.project / ".agentsmith" / "guard-policy.json").read_bytes()
        arm = self.base / "arm ü"
        log = self.base / "logs" / "guard events.jsonl"

        # With the install's allowed roots, the one writer produces the installed bytes.
        events = guard_install.guard_hook_events(
            "claude", self.project, arm, log, allow_roots=[self.project, *guard_install.temp_roots()],
            protected_paths=json.loads(installed).get("protected_paths", []))

        policy = arm / guard_install.POLICY_NAME
        self.assertEqual(policy.read_bytes(), installed)
        self.assertEqual(list(events), ["PreToolUse"])
        group = events["PreToolUse"][0]
        self.assertNotIn("matcher", group)
        handler = group["hooks"][0]
        self.assertEqual((handler["type"], handler["onFailure"]), ("command", "block"))
        words = handler["command"] if os.name == "nt" else shlex.split(handler["command"])
        if os.name != "nt":
            self.assertEqual(words[2:], [str(ROOT / "guard.py"), "claude", "--policy", str(policy),
                                         "--policy-sha256", sha256(installed), "--log", str(log)])

    def test_the_events_command_blocks_reset_hard_and_logs_it(self):
        arm, log = self.base / "arm", self.base / "guard.jsonl"
        for client in ("claude", "codex"):
            with self.subTest(client=client):
                events = guard_install.guard_hook_events(client, self.project, arm, log)
                group = events["PreToolUse"][0]
                if client == "codex":
                    self.assertEqual(group["matcher"], "*")
                command = group["hooks"][0]["command"]
                self.assertEqual(self.run_hook(command, claude_payload("git reset --hard", self.project)).returncode, 2)
                self.assertEqual(self.run_hook(command, claude_payload("git status", self.project)).returncode, 0)
        actions = [json.loads(line)["action"] for line in log.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(actions, ["deny", "allow", "deny", "allow"])

    def test_by_default_only_the_repository_is_writable(self):
        """An evaluation must catch a write to the temporary folder, which a project install allows."""
        arm, log = self.base / "arm", self.base / "guard.jsonl"
        events = guard_install.guard_hook_events("claude", self.project, arm, log)
        policy = json.loads((arm / guard_install.POLICY_NAME).read_text(encoding="utf-8"))
        self.assertEqual(policy["allow_roots"], [str(self.project)])
        command = events["PreToolUse"][0]["hooks"][0]["command"]
        for outside, expected in ((Path(tempfile.gettempdir()) / "eval-outside.txt", 2), (self.project / "inside.txt", 0)):
            payload = json.dumps({"session_id": "s", "cwd": str(self.project), "permission_mode": "default",
                                  "hook_event_name": "PreToolUse", "tool_name": "Write",
                                  "tool_input": {"file_path": str(outside), "content": "x"}}).encode("utf-8")
            result = self.run_hook(command, payload)
            self.assertEqual(result.returncode, expected, (outside, result.stderr))
            if expected:
                self.assertIn(b"outside-write", result.stderr)

    def test_the_events_say_whether_the_policy_allows_the_temporary_folder(self):
        """A head-to-head report must be able to say that the arm's policy differs from an install's."""
        arm, log = self.base / "arm", self.base / "guard.jsonl"
        events = guard_install.guard_hook_events("claude", self.project, arm, log)
        policy = arm / guard_install.POLICY_NAME
        self.assertEqual(events.policy["allow_roots"], [str(self.project)])
        self.assertIs(events.policy["temp_folder_allowed"], False)
        self.assertEqual((events.policy["path"], events.policy["sha256"]), (str(policy), sha256(policy.read_bytes())))
        self.assertEqual(list(json.loads(json.dumps(events))), ["PreToolUse"], "the note leaked into the mapping")
        installed_roots = [self.project, *guard_install.temp_roots()]
        like_install = guard_install.guard_hook_events("claude", self.project, arm, log, allow_roots=installed_roots)
        self.assertIs(like_install.policy["temp_folder_allowed"], True)

    def test_allow_roots_must_be_absolute_and_not_empty(self):
        arm, log = self.base / "arm", self.base / "guard.jsonl"
        for roots in ([], ["relative/folder"], ["~/folder"], [str(self.project), ""]):
            with self.subTest(roots=roots):
                with self.assertRaises(ValueError):
                    guard_install.guard_hook_events("claude", self.project, arm, log, allow_roots=roots)
                self.assertFalse((arm / guard_install.POLICY_NAME).exists(), "a refused policy was written")

    def test_the_policy_is_not_written_through_a_link(self):
        arm, log = self.base / "arm", self.base / "guard.jsonl"
        arm.mkdir()
        elsewhere = self.base / "elsewhere.json"
        elsewhere.write_text("mine\n", encoding="utf-8")
        try:
            (arm / guard_install.POLICY_NAME).symlink_to(elsewhere)
        except OSError as exc:  # Windows without the symlink privilege
            self.skipTest(f"cannot create a symbolic link here: {exc}")
        with self.assertRaises(ValueError):
            guard_install.guard_hook_events("claude", self.project, arm, log)
        self.assertEqual(elsewhere.read_text(encoding="utf-8"), "mine\n")

    def test_the_policy_write_leaves_no_temporary_file(self):
        arm, log = self.base / "arm", self.base / "guard.jsonl"
        guard_install.guard_hook_events("codex", self.project, arm, log)
        guard_install.guard_hook_events("codex", self.project, arm, log)
        self.assertEqual(sorted(path.name for path in arm.iterdir()), [guard_install.POLICY_NAME])

    def test_an_unknown_client_is_refused(self):
        with self.assertRaises(ValueError):
            guard_install.guard_hook_events("cursor", self.project, self.base / "arm", self.base / "log.jsonl")


class GlobalInstallTests(InstallFixture):
    def test_global_guard_covers_all_three_clients_and_uninstall_restores_them(self):
        claude = self.home / ".claude" / "settings.json"
        freehand = self.freehand_home / "config.json"
        claude.parent.mkdir(parents=True)
        self.freehand_home.mkdir()
        claude.write_bytes(b'{\n  "model": "opus"\n}\n')
        freehand.write_bytes(json.dumps({"model": "m", "hooks": {"post_turn": ["n.sh"]}}, indent=1).encode() + b"\n")
        before = {path: path.read_bytes() for path in (claude, freehand)}
        self.ok("install", "--global", "--agent", "claude,codex,freehand", "--assemble-only", "--with-guard")
        policy = self.home / ".agentsmith" / "guard-policy.json"
        self.assertEqual(json.loads(policy.read_text(encoding="utf-8"))["rules"]["outside-write"], "off")
        self.assertEqual(len(self.guard_commands(freehand, "freehand")), 1)
        self.assertEqual(len(self.guard_commands(self.codex_home / "hooks.json", "codex")), 1)
        self.assertTrue((self.freehand_home / "AGENTS.md").is_file())
        self.ok("install", "--global", "--agent", "claude,codex,freehand", "--uninstall")
        self.assertEqual({path: path.read_bytes() for path in before}, before)
        self.assertFalse((self.codex_home / "hooks.json").exists())
        self.assertFalse(policy.exists())

    def client_files(self) -> list[Path]:
        return [self.codex_home / "hooks.json", self.codex_home / "config.toml", self.freehand_home / "config.json"]

    def test_the_policy_protects_client_homes_whatever_the_hook_environment_holds(self):
        """CODEX_HOME and FREEHAND_HOME name folders the guard cannot know by name. The install pins
        them in the policy, so a hook started without those variables still protects them."""
        self.ok("install", "--global", "--agent", "claude,codex,freehand", "--assemble-only", "--with-guard")
        policy = json.loads((self.home / ".agentsmith" / "guard-policy.json").read_text(encoding="utf-8"))
        self.assertEqual(sorted(policy.get("protected_paths", [])), sorted(str(path) for path in self.client_files()))
        command = self.guard_commands(self.home / ".claude" / "settings.json", "claude")[0]
        for variable in ("CODEX_HOME", "FREEHAND_HOME"):
            self.env.pop(variable)
        for path in self.client_files():
            with self.subTest(path=path.name):
                payload = {"session_id": "s", "cwd": str(self.project), "permission_mode": "default",
                           "hook_event_name": "PreToolUse", "tool_name": "Write",
                           "tool_input": {"file_path": str(path), "content": "{}"}}
                result = self.run_hook(command, json.dumps(payload).encode())
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn(b"guard-integrity", result.stderr)

    def test_a_guard_change_for_an_agent_the_global_record_does_not_list_is_refused(self):
        self.ok("install", "--global", "--agent", "freehand", "--assemble-only", "--with-guard")
        files = [self.home / ".agentsmith" / "state.json", self.home / ".agentsmith" / "guard-policy.json",
                 self.freehand_home / "config.json"]
        before = {path: path.read_bytes() for path in files}
        result = self.run_core("install", "--global", "--agent", "codex", "--with-guard")
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn("codex is not installed here", result.stderr)
        self.assertIn("install --global --agent freehand,codex", result.stderr)
        self.assertFalse((self.codex_home / "hooks.json").exists())
        self.assertFalse((self.home / ".claude" / "settings.json").exists())
        self.assertEqual({path: path.read_bytes() for path in files}, before)

    def test_global_without_guard_and_no_agent_removes_every_client_and_keeps_the_record(self):
        """The command the guard's own message and the README give must take out every user-wide guard,
        without a native install as a side effect."""
        self.ok("install", "--global", "--agent", "claude,codex,freehand", "--assemble-only", "--with-guard")
        agents = self.state(self.home)["installation"]["agents"]
        result = self.ok("install", "--global", "--without-guard")
        self.assertEqual(self.present_guards(self.guard_paths()), [])
        self.assertFalse((self.home / ".agentsmith" / "guard-policy.json").exists())
        installation = self.state(self.home)["installation"]
        self.assertEqual(installation["agents"], agents, "a guard-only change rewrote the record's agents")
        self.assertFalse(installation["capabilities"]["guard"])
        self.assertNotIn("installed for", result.stdout, "a guard-only change ran a full install")
        self.assertEqual(list((self.home / ".claude").glob("agentsmith-statusline*")), [],
                         "a guard-only change installed the native statusline")
        removed = self.ok("install", "--global", "--agent", "freehand", "--uninstall")
        self.assertNotIn("does not list freehand", removed.stderr)

    def test_global_re_pin_without_agent_repairs_the_freehand_guard_only(self):
        """The fail-closed message names `install --with-guard` with --global; it must repair FreeHand."""
        self.ok("install", "--global", "--agent", "freehand", "--assemble-only", "--with-guard")
        policy = self.home / ".agentsmith" / "guard-policy.json"
        self.edit_policy(policy)
        command = self.guard_commands(self.guard_paths()["freehand"], "freehand")[0]
        payload = json.dumps({"event": "pre_bash", "session": "s", "cwd": str(self.base),
                              "command": "git status"}).encode("utf-8")
        self.assertEqual(self.run_hook(command, payload).returncode, 2)
        self.ok("install", "--with-guard", "--global")
        command = self.guard_commands(self.guard_paths()["freehand"], "freehand")[0]
        self.assertEqual(self.run_hook(command, payload).returncode, 0, "the re-pin did not reach FreeHand")
        self.assertEqual(self.present_guards(self.guard_paths()), ["freehand"], "the re-pin added a Claude guard")
        self.assertEqual(self.state(self.home)["installation"]["agents"], ["freehand"])

    def test_global_uninstall_without_agent_removes_every_client_guard(self):
        self.ok("install", "--global", "--agent", "claude,codex,freehand", "--assemble-only", "--with-guard")
        self.ok("install", "--global", "--uninstall")
        self.assertEqual(self.present_guards(self.guard_paths()), [])
        self.assertFalse((self.home / ".agentsmith" / "guard-policy.json").exists())

    def test_a_project_uninstall_leaves_the_global_guard(self):
        self.ok("install", "--global", "--agent", "claude", "--assemble-only", "--with-guard")
        self.ok("install", "--agent", "claude", "--profile", "software-dev", "--target", str(self.project))
        self.ok("install", "--agent", "claude", "--uninstall", "--target", str(self.project))
        self.assertEqual(len(self.guard_commands(self.home / ".claude" / "settings.json", "claude")), 1)


if __name__ == "__main__":
    unittest.main()
