#!/usr/bin/env python3
"""Guard contract tests: golden vectors, the fail-closed matrix, the policy schema and the event log.

The guard (guard_core.py + guard.py) must fail CLOSED: every failure path ends in a deny. The golden
vectors in tests/fixtures/guard/vectors.json run twice: in-process against the core decision, and as
subprocesses against guard.py, where the exit code and output are what Claude Code, Codex, FreeHand and
the OpenClaw and Hermes plugins act on.
"""
import _fixture_git  # first: keeps every Git fixture out of an inherited repository
_fixture_git.isolate()
import contextlib
import copy
import hashlib
import io
import json
import ntpath
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import guard  # noqa: E402
import guard_core  # noqa: E402

GUARD = ROOT / "guard.py"
VECTORS = json.loads((ROOT / "tests" / "fixtures" / "guard" / "vectors.json").read_text(encoding="utf-8"))
VECTORS_DIR = ROOT / "tests" / "fixtures" / "guard"
ADAPTERS = ("claude", "codex", "freehand", "openclaw", "hermes")


def merge(base, override):
    """`override` over `base`, one dictionary level deep (rules and mcp merge, other keys replace)."""
    result = copy.deepcopy(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key].update(value)
        else:
            result[key] = value
    return result


def can_symlink(folder: Path) -> bool:
    probe = folder / "symlink-probe"
    try:
        probe.symlink_to(folder, target_is_directory=True)
    except (OSError, NotImplementedError):
        return False
    probe.unlink()
    return True


class GuardFixture(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="agentsmith-guard-")
        base = Path(os.path.realpath(self.temporary.name))
        self.root = base / "project"
        self.outside = base / "outside"
        self.root.mkdir()
        self.outside.mkdir()
        self.policy_dir = base / "policy"
        self.policy_dir.mkdir()
        self.policy_path = self.policy_dir / "guard-policy.json"
        self.log_path = base / "guard-events.jsonl"
        self.symlinks = can_symlink(base)
        if self.symlinks:
            (self.root / "link").symlink_to(self.outside, target_is_directory=True)
        self.places = {
            "{root_fwd}": self.root.as_posix(), "{outside_fwd}": self.outside.as_posix(),
            "{root_url_path}": self.root.as_uri().removeprefix("file://"),  # /C:/Users/... on Windows
            "{root}": str(self.root), "{outside}": str(self.outside), "{policy}": str(self.policy_path),
        }

    def tearDown(self):
        self.temporary.cleanup()

    def fill(self, value):
        if isinstance(value, str):
            for placeholder, text in self.places.items():
                value = value.replace(placeholder, text)
            return value
        if isinstance(value, list):
            return [self.fill(item) for item in value]
        if isinstance(value, dict):
            return {key: self.fill(item) for key, item in value.items()}
        return value

    def write_policy(self, override=None, raw=None):
        data = raw if raw is not None else json.dumps(self.fill(merge(VECTORS["policy"], override)), indent=1)
        blob = data.encode("utf-8") if isinstance(data, str) else data
        self.policy_path.write_bytes(blob)
        return hashlib.sha256(blob).hexdigest()

    def compiled(self, override=None):
        raw = self.fill(merge(VECTORS["policy"], override))
        return guard_core.compile_policy(raw, protected_paths=(str(self.policy_path),))

    def run_guard(self, adapter, stdin, sha=None, *, policy=None, extra_env=None, args=None, script=GUARD):
        if sha is None:
            sha = self.write_policy()
        command = [sys.executable, str(script)]
        command += args if args is not None else [adapter, "--policy", str(policy or self.policy_path),
                                                   "--policy-sha256", sha, "--log", str(self.log_path)]
        env = {key: value for key, value in os.environ.items() if key != "AGENTSMITH_GUARD_LOG"}
        env.update(extra_env or {})
        data = stdin if isinstance(stdin, bytes) else json.dumps(stdin).encode("utf-8")
        return subprocess.run(command, input=data, capture_output=True, cwd=self.root, env=env, timeout=60)

    def assert_denied(self, result, adapter="claude"):
        """What each runtime treats as a block: Claude and Codex exit 2; FreeHand any non-zero."""
        message = f"stdout={result.stdout!r} stderr={result.stderr!r}"
        if adapter == "freehand":
            self.assertNotEqual(result.returncode, 0, message)
        else:
            self.assertEqual(result.returncode, 2, message)
        self.assertIn(b"AgentSmith guard", result.stderr, message)

    def claude_payload(self, command="git status"):
        return {"session_id": "s", "cwd": str(self.root), "hook_event_name": "PreToolUse",
                "permission_mode": "default", "tool_name": "Bash", "tool_input": {"command": command}}

    def decide(self, command, adapter="claude"):
        """The in-process decision for one shell command through an adapter's parser."""
        events = guard.PARSERS[adapter](self.payload_for(adapter, command))
        return guard_core.decide_all(self.compiled(), events)

    def payload_for(self, adapter, command="git status"):
        if adapter == "freehand":
            return {"event": "pre_bash", "session": "s", "cwd": str(self.root), "command": command}
        if adapter in ("openclaw", "hermes"):
            return {"tool_name": "exec" if adapter == "openclaw" else "terminal", "params": {"command": command},
                    "cwd": str(self.root)}
        return self.claude_payload(command)


class VectorTests(GuardFixture):
    def vectors(self):
        for vector in VECTORS["vectors"]:
            if vector.get("needs") == "symlink" and not self.symlinks:
                continue
            yield vector

    def test_golden_vectors_decide_as_recorded(self):
        for vector in self.vectors():
            with self.subTest(vector=vector["id"]):
                policy = self.compiled(vector.get("policy"))
                events = guard.PARSERS[vector["adapter"]](self.fill(vector["payload"]))
                decision = guard_core.decide_all(policy, events)
                self.assertEqual((decision.action, decision.rule_id), (vector["action"], vector["rule_id"]),
                                 decision.reason)
                self.assertEqual(decision.observed, vector.get("observed"))
                if decision.action != "allow":
                    self.assertIn(decision.rule_id, decision.reason)
                if "reason_contains" in vector:
                    self.assertIn(vector["reason_contains"], decision.reason)

    def test_golden_vectors_end_to_end_through_the_adapters(self):
        for vector in self.vectors():
            with self.subTest(vector=vector["id"]):
                sha = self.write_policy(vector.get("policy"))
                payload = self.fill(vector["payload"])
                result = self.run_guard(vector["adapter"], payload, sha)
                action = vector["action"]
                if action == "ask" and (vector["adapter"] != "claude"
                                        or payload.get("permission_mode") == "bypassPermissions"):
                    action = "deny"
                if action == "deny":
                    self.assert_denied(result, vector["adapter"])
                    self.assertIn(vector["rule_id"].encode(), result.stderr)
                elif action == "ask":
                    self.assertEqual(result.returncode, 0, result.stderr)
                    output = json.loads(result.stdout)["hookSpecificOutput"]
                    self.assertEqual((output["hookEventName"], output["permissionDecision"]), ("PreToolUse", "ask"))
                    self.assertIn(vector["rule_id"], output["permissionDecisionReason"])
                else:
                    verdict = guard_core.ALLOW_LINE.encode() if vector["adapter"] in ("openclaw", "hermes") else b""
                    self.assertEqual((result.returncode, result.stdout.replace(b"\r\n", b"\n")), (0, verdict),
                                     result.stderr)

    def test_vector_ids_are_unique_and_every_rule_set_is_covered(self):
        ids = [vector["id"] for vector in VECTORS["vectors"]]
        self.assertEqual(len(ids), len(set(ids)))
        covered = {vector["rule_id"] for vector in VECTORS["vectors"]}
        self.assertLessEqual({*guard_core.RULE_SETS, guard_core.INTEGRITY}, covered)
        self.assertEqual({vector["adapter"] for vector in VECTORS["vectors"]}, set(ADAPTERS))


class FailClosedTests(GuardFixture):
    """Every failure is a deny: exit 2 with a reason on stderr (FreeHand: any non-zero)."""

    def test_a_missing_policy_denies(self):
        for adapter in ADAPTERS:
            with self.subTest(adapter=adapter):
                result = self.run_guard(adapter, self.payload_for(adapter, "git reset --hard"), "0" * 64,
                                        policy=self.policy_dir / "absent.json")
                self.assert_denied(result, adapter)
                self.assertIn(b"policy-missing", result.stderr)

    @unittest.skipIf(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0),
                     "mode 000 does not stop this user from reading")
    def test_an_unreadable_policy_denies(self):
        sha = self.write_policy()
        self.policy_path.chmod(0)
        try:
            for adapter in ADAPTERS:
                with self.subTest(adapter=adapter):
                    self.assert_denied(self.run_guard(adapter, self.payload_for(adapter), sha), adapter)
        finally:
            self.policy_path.chmod(stat.S_IRUSR | stat.S_IWUSR)

    def test_a_symlinked_policy_denies(self):
        if not self.symlinks:
            self.skipTest("symlinks are unavailable here")
        sha = self.write_policy()
        link = self.policy_dir / "linked-policy.json"
        link.symlink_to(self.policy_path)
        for adapter in ADAPTERS:
            with self.subTest(adapter=adapter):
                result = self.run_guard(adapter, self.payload_for(adapter), sha, policy=link)
                self.assert_denied(result, adapter)
                self.assertIn(b"policy-symlink", result.stderr)

    def test_a_policy_hash_mismatch_denies(self):
        sha = self.write_policy()
        tampered = self.write_policy({"mode": "observe"})
        self.assertNotEqual(sha, tampered)
        for adapter in ADAPTERS:
            with self.subTest(adapter=adapter):
                result = self.run_guard(adapter, self.payload_for(adapter, "git reset --hard"), sha)
                self.assert_denied(result, adapter)
                self.assertIn(b"policy-hash-mismatch", result.stderr)

    def test_a_malformed_hash_argument_denies(self):
        self.write_policy()
        self.assert_denied(self.run_guard("claude", self.claude_payload(), "not-a-hash"))

    def test_an_unknown_schema_version_denies(self):
        raw = json.dumps(self.fill(merge(VECTORS["policy"], {"schema_version": 2})))
        sha = self.write_policy(raw=raw)
        for adapter in ADAPTERS:
            with self.subTest(adapter=adapter):
                result = self.run_guard(adapter, self.payload_for(adapter), sha)
                self.assert_denied(result, adapter)
                self.assertIn(b"policy-invalid", result.stderr)

    def test_an_oversized_policy_denies(self):
        sha = self.write_policy(raw=" " * (guard.MAX_POLICY_BYTES + 1))
        self.assert_denied(self.run_guard("claude", self.claude_payload(), sha))

    def test_garbage_empty_and_non_object_stdin_deny(self):
        for adapter in ADAPTERS:
            for label, data in (("garbage", b"\x00not json{"), ("empty", b""), ("array", b"[1, 2]"),
                                ("bad utf-8", b'{"tool_name": "\xff"}')):
                with self.subTest(adapter=adapter, stdin=label):
                    self.assert_denied(self.run_guard(adapter, data), adapter)

    def test_two_mebibytes_of_stdin_deny(self):
        payload = self.claude_payload("echo " + "a" * (2 * 1024 * 1024))
        for adapter in ADAPTERS:
            with self.subTest(adapter=adapter):
                result = self.run_guard(adapter, self.payload_for(adapter, payload["tool_input"]["command"]))
                self.assert_denied(result, adapter)
                self.assertIn(b"stdin-oversized", result.stderr)

    def test_unknown_payload_shapes_deny(self):
        shapes = {
            "claude": [{"tool_name": "Bash"}, {"tool_name": "Bash", "tool_input": {"command": ["git"]}},
                       {"hook_event_name": "PostToolUse", "tool_name": "Bash", "tool_input": {"command": "ls"}},
                       {"tool_name": "Write", "tool_input": {"content": "x"}}],
            "codex": [{"tool_name": 7, "tool_input": {}},
                      {"tool_name": "apply_patch", "tool_input": {"command": "no patch headers"}},
                      {"tool_name": "apply_patch", "tool_input": {"command": "*** Add File: a\n+x\n*** Rename File: b"}},
                      {"tool_name": "apply_patch", "tool_input": {"command": "*** Add File: a\n+x\n*** Add File:  \n+x"}}],
            "freehand": [{"event": "post_bash", "command": "ls"}, {"event": "pre_bash"}],
            "openclaw": [{"tool_name": "exec"}, {"tool_name": "exec", "params": {"command": 7}},
                         {"tool_name": "", "params": {}}, {"tool_name": "write", "params": {"content": "x"}},
                         {"tool_name": "apply_patch", "params": {}},
                         {"tool_name": "exec", "params": {"command": "ls", "workdir": 7}}],
            "hermes": [{"tool_name": "terminal", "params": {}}, {"tool_name": "write_file", "params": {"path": 1}},
                       {"tool_name": "patch", "params": {}}, {"tool_name": "execute_code", "params": {"code": None}}],
        }
        for adapter, payloads in shapes.items():
            for payload in payloads:
                with self.subTest(adapter=adapter, payload=payload):
                    result = self.run_guard(adapter, payload)
                    self.assert_denied(result, adapter)
                    self.assertIn(b"unknown-payload", result.stderr)

    def test_unknown_adapter_and_bad_arguments_deny(self):
        sha = self.write_policy()
        for args in (["kiro", "--policy", str(self.policy_path), "--policy-sha256", sha], ["claude"], [], ["--help"]):
            with self.subTest(args=args):
                self.assert_denied(self.run_guard("claude", self.claude_payload(), args=args))

    def test_a_relative_policy_path_denies_even_when_it_resolves(self):
        sha = self.write_policy()
        shutil.copy2(self.policy_path, self.root / self.policy_path.name)  # the guard runs in self.root
        args = ["claude", "--policy", self.policy_path.name, "--policy-sha256", sha]
        result = self.run_guard("claude", self.claude_payload(), args=args)
        self.assert_denied(result)
        self.assertIn(b"policy-path-not-absolute", result.stderr)

    def test_an_exception_inside_the_guard_denies(self):
        # In-process: any exception after the arguments parse must still end in a deny.
        sha = self.write_policy()
        argv = ["claude", "--policy", str(self.policy_path), "--policy-sha256", sha]
        stdin = io.BytesIO(json.dumps(self.claude_payload("git status")).encode())
        stdout, stderr = io.StringIO(), io.StringIO()
        with mock.patch.object(guard_core, "decide_all", side_effect=RuntimeError("injected")):
            code = guard.run(argv, stdin, stdout, stderr, {})
        self.assertEqual(code, 2)
        self.assertIn("AgentSmith guard", stderr.getvalue())
        self.assertEqual(stdout.getvalue(), "")
        # The same call without the injected fault is an allow, so the deny above came from the fault.
        stdin.seek(0)
        self.assertEqual(guard.run(argv, stdin, io.StringIO(), io.StringIO(), {}), 0)

    def test_a_missing_core_module_denies(self):
        # A guard.py copied without guard_core.py cannot import its core: that must deny, not crash open.
        lonely = self.policy_dir / "lonely"
        lonely.mkdir()
        shutil.copy2(GUARD, lonely / "guard.py")
        for adapter in ADAPTERS:
            with self.subTest(adapter=adapter):
                result = self.run_guard(adapter, self.payload_for(adapter), script=lonely / "guard.py")
                self.assert_denied(result, adapter)

    def test_a_failing_log_never_flips_the_decision(self):
        sha = self.write_policy()
        self.log_path.mkdir()  # a folder where the log file should be: every append fails
        allowed = self.run_guard("claude", self.claude_payload("git status"), sha)
        self.assertEqual((allowed.returncode, allowed.stdout), (0, b""), allowed.stderr)
        denied = self.run_guard("claude", self.claude_payload("git reset --hard"), sha)
        self.assert_denied(denied)

    def test_the_log_is_not_written_through_a_linked_folder(self):
        """The hook runs unsandboxed; a logs folder an agent turned into a link must not let it create
        files wherever the link points. The decision stays the same."""
        if not self.symlinks:
            self.skipTest("this system cannot create symbolic links")
        sha = self.write_policy()
        for depth in ("logs", ".agentsmith"):
            with self.subTest(linked=depth):
                target = self.outside / f"via-{depth}"
                target.mkdir()
                folder = self.root / f"case-{depth}"
                if depth == "logs":
                    (folder / ".agentsmith").mkdir(parents=True)
                    (folder / ".agentsmith" / "logs").symlink_to(target, target_is_directory=True)
                else:
                    folder.mkdir()
                    (target / "logs").mkdir()
                    (folder / ".agentsmith").symlink_to(target, target_is_directory=True)
                log = folder / ".agentsmith" / "logs" / "guard-events.jsonl"
                args = ["claude", "--policy", str(self.policy_path), "--policy-sha256", sha, "--log", str(log)]
                denied = self.run_guard("claude", self.claude_payload("git reset --hard"), sha, args=args)
                self.assert_denied(denied)
                self.assertEqual(list(target.rglob("*.jsonl")), [], "the log was written through a link")


class EventLogTests(GuardFixture):
    def test_each_decision_logs_one_line_without_command_text_or_paths(self):
        secret_word = "unmistakable-marker"
        sha = self.write_policy()
        self.run_guard("claude", self.claude_payload(f"git reset --hard {secret_word}"), sha)
        self.run_guard("freehand", self.payload_for("freehand", f"echo {secret_word}"), sha)
        self.run_guard("claude", b"garbage", sha)
        lines = self.log_path.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 3)
        records = [json.loads(line) for line in lines]
        self.assertEqual([(r["adapter"], r["kind"], r["rule_id"], r["action"]) for r in records],
                         [("claude", "shell", "destructive-git", "deny"), ("freehand", "shell", None, "allow"),
                          ("claude", "error", "fail-closed", "deny")])
        text = "\n".join(lines)
        for leaked in (secret_word, "reset", str(self.root), self.root.name):
            self.assertNotIn(leaked, text)
        for record in records:
            self.assertLessEqual(set(record), {"ts", "adapter", "kind", "rule_id", "action", "observed", "failure"})

    def test_the_log_location_can_come_from_the_environment(self):
        sha = self.write_policy()
        elsewhere = self.policy_dir / "from-env.jsonl"
        args = ["claude", "--policy", str(self.policy_path), "--policy-sha256", sha]
        self.run_guard("claude", self.claude_payload(), args=args, extra_env={"AGENTSMITH_GUARD_LOG": str(elsewhere)})
        self.assertEqual(json.loads(elsewhere.read_text(encoding="utf-8"))["action"], "allow")


class ClientHomeTests(GuardFixture):
    def test_a_client_home_in_an_unusual_folder_is_protected_by_path(self):
        """CODEX_HOME and FREEHAND_HOME may name any folder; their hook files stay protected there."""
        sha = self.write_policy()
        home = self.root / "client-home"
        home.mkdir()
        for variable, name in (("CODEX_HOME", "hooks.json"), ("CODEX_HOME", "config.toml"),
                               ("FREEHAND_HOME", "config.json")):
            with self.subTest(variable=variable, name=name):
                payload = {**self.claude_payload(), "tool_name": "Write",
                           "tool_input": {"file_path": str(home / name), "content": "{}"}}
                result = self.run_guard("claude", payload, sha, extra_env={variable: str(home)})
                self.assert_denied(result)
                self.assertIn(b"guard-integrity", result.stderr)
                allowed = self.run_guard("claude", payload, sha)
                self.assertEqual(allowed.returncode, 0, allowed.stderr)


    def test_client_files_named_in_the_policy_stay_protected_without_the_environment(self):
        """The installer pins the client homes it resolved, so a hook started without CODEX_HOME or
        FREEHAND_HOME still protects them."""
        home = self.root / "client-home"
        home.mkdir()
        files = [home / "hooks.json", home / "config.toml", home / "config.json"]
        sha = self.write_policy({"protected_paths": [str(path) for path in files]})
        for path in files:
            with self.subTest(path=path.name):
                payload = {**self.claude_payload(), "tool_name": "Write",
                           "tool_input": {"file_path": str(path), "content": "{}"}}
                result = self.run_guard("claude", payload, sha)
                self.assert_denied(result)
                self.assertIn(b"guard-integrity", result.stderr)


class PolicySchemaTests(GuardFixture):
    def test_the_base_policy_compiles_and_normalises(self):
        policy = self.compiled()
        self.assertEqual(policy["rules"][guard_core.INTEGRITY], "deny")
        self.assertEqual(policy["allow_roots"], [os.path.realpath(self.root)])
        minimal = guard_core.compile_policy({"schema_version": 1, "rules": {"outside-write": "off"}})
        self.assertEqual((minimal["mode"], minimal["rules"]["destructive-git"], minimal["mcp"]["default"]),
                         ("enforce", "deny", "allow"))

    def test_strict_validation_refuses_what_it_does_not_know(self):
        bad = [
            "not an object",
            {"schema_version": 1, "rules": {"outside-write": "off"}, "extra": 1},
            {"schema_version": "1", "rules": {"outside-write": "off"}},
            {"schema_version": 1, "mode": "audit", "rules": {"outside-write": "off"}},
            {"schema_version": 1, "rules": {"outside-write": "off", "destructive-git": "warn"}},
            {"schema_version": 1, "rules": {"outside-write": "off", "rm-rf": "deny"}},
            {"schema_version": 1, "rules": {"outside-write": "off", "guard-integrity": "off"}},
            {"schema_version": 1},  # outside-write is on by default and needs a root
            {"schema_version": 1, "allow_roots": ["relative/path"]},
            {"schema_version": 1, "allow_roots": "/one/root"},
            {"schema_version": 1, "rules": {"outside-write": "off"}, "mcp": {"default": "maybe"}},
            {"schema_version": 1, "rules": {"outside-write": "off"}, "mcp": {"tools": {"github/x": "admin"}}},
            {"schema_version": 1, "rules": {"outside-write": "off"}, "mcp": {"tools": {"no-slash": "read"}}},
            {"schema_version": 1, "rules": {"outside-write": "off"}, "mcp": {"deny": "github/*"}},
            {"schema_version": 1, "rules": {"outside-write": "off"}, "mcp": {"other": 1}},
            {"schema_version": 1, "rules": {"outside-write": "off"}, "protected_paths": "/one/file"},
            {"schema_version": 1, "rules": {"outside-write": "off"}, "protected_paths": ["relative/file"]},
            {"schema_version": 1, "rules": {"outside-write": "off"}, "protected_paths": [""]},
            {"schema_version": 1, "rules": {"outside-write": "off"}, "secret_paths": ["relative/file"]},
        ]
        for raw in bad:
            with self.subTest(raw=raw), self.assertRaises(guard_core.PolicyError):
                guard_core.compile_policy(raw)

    def test_events_are_validated_too(self):
        policy = self.compiled()
        for event in ({"kind": "teleport", "cwd": None}, {"kind": "shell", "cwd": None},
                      {"kind": "write", "path": 3, "cwd": None}, "not an event"):
            with self.subTest(event=event), self.assertRaises(ValueError):
                guard_core.decide(policy, event)

    def test_a_relative_write_without_a_working_folder_is_denied(self):
        decision = guard_core.decide(self.compiled(), {"kind": "write", "path": "src/a.py", "cwd": None})
        self.assertEqual((decision.action, decision.rule_id), ("deny", "outside-write"))


class ShellCommentTests(GuardFixture):
    """A '#' that starts a word begins a comment to the end of the line, as in bash; inside a word it is
    a plain character. A quote inside a comment must not open a string that hides the next line."""

    def test_a_quote_in_a_comment_does_not_hide_the_next_line(self):
        command = "true # don't\ngit reset --hard # it's"
        for adapter in ("claude", "codex"):
            with self.subTest(adapter=adapter):
                self.assertEqual(self.decide(command, adapter).rule_id, "destructive-git")
                self.assert_denied(self.run_guard(adapter, self.payload_for(adapter, command)), adapter)

    def test_a_hash_after_an_escaped_blank_or_operator_is_part_of_the_word(self):
        """bash reads `a\\ #` as the word "a #": no comment starts, and the next command runs."""
        for command, rule in (("echo a\\ #; git reset --hard", "destructive-git"),
                              ("echo a\\;#; git reset --hard", "destructive-git"),
                              ("echo a\\>#; git reset --hard", "destructive-git"),
                              ("echo a\\ #; cat .env", "secret-exposure")):
            with self.subTest(command=command):
                self.assertEqual(self.decide(command).rule_id, rule)
                self.assert_denied(self.run_guard("claude", self.payload_for("claude", command)))

    def test_comments_parse_and_a_hash_inside_a_word_stays(self):
        self.assertEqual([simple.argv for simple in guard_core.parse_shell("echo done # don't remove")],
                         [("echo", "done")])
        self.assertEqual(self.decide("echo done # don't remove").action, "allow")
        self.assertEqual([simple.argv for simple in guard_core.parse_shell("curl x#y")], [("curl", "x#y")])
        self.assertEqual([simple.argv for simple in guard_core.parse_shell("echo a;#b c\nls")],
                         [("echo", "a"), ("ls",)])

    def test_powershell_and_cmd_comments_do_not_hide_a_command(self):
        """PowerShell reads <# #> as a comment block; cmd reads REM and :: as comments, and '#' as a
        plain character."""
        for command in ("<# don't #> git reset --hard #'", "<# x\ny #>\ngit reset --hard",
                        "rem don't\ngit reset --hard\nrem it's", ":: don't\ngit reset --hard\n:: it's",
                        'cmd /c "# note & git reset --hard"'):
            with self.subTest(command=command):
                self.assertEqual(self.decide(command).rule_id, "destructive-git")


class StdinProgramTests(GuardFixture):
    """Text an interpreter reads as its program from standard input: its own here-document or
    here-string, and the commands of its pipeline. Commands after ; && || or a newline are not."""

    HEREDOC = "python3 - <<'EOF'\nprint(1)\nEOF\n"

    def test_commands_after_an_interpreter_heredoc_are_not_program_text(self):
        for adapter, command in (("claude", self.HEREDOC + "./.agentsmith/agentsmith verify"),
                                 ("claude", self.HEREDOC + "ls .agentsmith"),
                                 ("claude", "python3 -c 'print(1)'; ./.agentsmith/agentsmith verify"),
                                 ("claude", "(cd x; ls .agentsmith); { ls .agentsmith; }; echo 1 | python3 -"),
                                 ("codex", '/bin/zsh -lc "python3 - <<EOF\nprint(1)\nEOF\n./.agentsmith/agentsmith verify"')):
            with self.subTest(command=command):
                self.assertEqual(self.decide(command, adapter).action, "allow")

    def test_a_protected_path_in_the_program_still_denies(self):
        for command in ("python3 - <<'EOF'\nopen('.agentsmith/guard.py','w')\nEOF",
                        "python3 - <<< \"open('.agentsmith/guard.py','w')\"",
                        "echo \"open('.agentsmith/guard.py','w')\" | python3 -",
                        "ls; cat <<'EOF' | python3 -\nopen('.agentsmith/guard.py','w')\nEOF",
                        "{ echo \"open('.agentsmith/guard.py','w')\"; } | python3 -",
                        "(echo \"open('.agentsmith/guard.py','w')\") | python3 -",
                        "ls; (true; echo \"open('.agentsmith/guard.py','w')\")| python3 -"):
            with self.subTest(command=command):
                self.assertEqual(self.decide(command).rule_id, "guard-integrity")


class SearchGlobTests(GuardFixture):
    """A glob that excludes files names no file a search tool reads. A glob that selects files (--include,
    a -g or --glob without '!') names the files it reads, so a secret name there still counts."""

    def test_glob_options_are_not_file_reads(self):
        for command in ("grep -rn sk-test --exclude=.env .", "grep -rn sk-test --exclude .env .",
                        "grep -rn KEY --include=.env.example .", "rg sk-test -g '!.env'", "rg sk-test --glob='!.env'",
                        "rg sk-test --iglob '!*.env' .", "grep -rn sk-test --exclude-dir=.git ."):
            with self.subTest(command=command):
                self.assertEqual(self.decide(command).action, "allow")

    def test_files_a_search_tool_reads_still_deny(self):
        for command in ("grep KEY .env", "grep -rn KEY --exclude=x .env", "grep --exclude-from=.env KEY x",
                        "grep -f .env x", "rg KEY -g x .env", "grep -r KEY --include=.env .",
                        "grep -r KEY --include .env .", "rg KEY -g .env .", "rg --glob=.env KEY", "rg -g .env KEY"):
            with self.subTest(command=command):
                self.assertEqual(self.decide(command).rule_id, "secret-exposure")


class OutsideWriteOperandTests(GuardFixture):
    """outside-write covers the files that common commands change, not only redirections: their path
    operands resolve like a redirect's target (~, $HOME, $TMPDIR, relative to the working folder)."""

    def setUp(self):
        super().setUp()
        self.tmp = self.outside.parent / "agent tmp"
        self.tmp.mkdir()
        patcher = mock.patch.dict(os.environ, {"TMPDIR": str(self.tmp), "HOME": str(self.outside)})
        patcher.start()
        self.addCleanup(patcher.stop)

    def rule(self, command):
        events = guard.PARSERS["claude"](self.claude_payload(command))
        return guard_core.decide_all(self.compiled({"allow_roots": [str(self.root), str(self.tmp)]}), events)

    def test_changes_outside_the_project_are_denied(self):
        for command in ("rm -rf /", "rm -rf ~", "rm -rf ~/Documents", "rm -rf $HOME", "rm -rf ${HOME}/x",
                        "rm -rf /srv/someone", "rm -rf ../other", "touch ~/f", "cp a ~/f", "mv a /opt/f",
                        "mv /opt/f a", "find ~ -delete", "find / -name x -exec rm {} ;", "rmdir /opt/d",
                        "mkdir -p /opt/d", "chmod 600 /etc/hosts", "chown me ~/f", "truncate -s 0 /opt/f",
                        "tee /opt/f", "dd if=a of=/opt/f", "sed -i s/a/b/ /etc/hosts", "perl -pi -e 1 /opt/f",
                        "ln -s a /opt/l", "install a /opt/bin/a", "cp -t /opt a", "rsync -a a /opt/",
                        "shred /opt/f", "unlink /opt/f", "sudo rm -rf /opt", "rm -rf ~/*",
                        "rm -rf $SOMEWHERE", "cp a \"$DEST\"", "t=$(mktemp -d); t=~; rm -rf $t",
                        "sed -i '' s/a/b/ /etc/hosts", 'for f in a /opt/b; do rm "$f"; done',
                        'for f in $(ls); do rm "$f"; done', 'for f in a; do rm "$f"; done; f=/opt; rm -r "$f"',
                        'echo "t=$(mktemp)"; rm -rf "$t/"'):
            with self.subTest(command=command):
                decision = self.rule(command)
                self.assertEqual((decision.action, decision.rule_id), ("deny", "outside-write"))

    def test_xargs_feeding_a_file_changing_command_is_denied(self):
        # xargs takes the paths from its input, which the check cannot see; like an unknown
        # variable, an unseen path a command changes counts as outside.
        for command in ("xargs rm < list", "ls ~ | xargs rm -rf", "find ~ -print0 | xargs -0 rm",
                        "xargs -I{} rm {} < list", "xargs -n1 -P4 shred", "xargs mv -t out",
                        "xargs cp", "xargs -I % cp % ~/f", "xargs sed -i s/a/b/", "xargs -r touch",
                        "xargs --replace=X chmod 600 X"):
            with self.subTest(command=command):
                decision = self.rule(command)
                self.assertEqual((decision.action, decision.rule_id), ("deny", "outside-write"))
        for command in ("ls | xargs wc -l", "git ls-files | xargs grep -n TODO", "xargs cp -t build/",
                        "xargs -I{} cp {} build/", "find . -name '*.py' | xargs python3 -m py_compile"):
            with self.subTest(command=command):
                self.assertEqual(self.rule(command).action, "allow", self.rule(command).detail)

    def test_a_cd_earlier_in_the_command_moves_where_relative_paths_point(self):
        for command in ("cd ~ && rm -rf *", "cd / ; rm -rf usr", "pushd ~ && rm -rf Documents",
                        "cd /opt && touch f", "cd ~ && echo x > f", 'cd "$UNKNOWN" && rm -rf build',
                        "cd - && rm x", "cd && rm -rf .config", "cd build && cd ../.. && rm -rf x",
                        "cd /opt\nrm -rf data", "sh -c 'cd ~ && rm -rf *'"):
            with self.subTest(command=command):
                decision = self.rule(command)
                self.assertEqual((decision.action, decision.rule_id), ("deny", "outside-write"))
        for command in ("cd build && rm -rf out", "cd src && sed -i s/a/b/ x.py", 'cd "$TMPDIR" && rm -rf x',
                        'd=$(mktemp -d) && cd "$d" && touch f', "cd /opt && ls", "cd sub; cd ..; rm -rf build",
                        "cd ~ && cat notes.txt", f"cd '{self.tmp}' && rm -rf x"):
            with self.subTest(command=command):
                self.assertEqual(self.rule(command).action, "allow", self.rule(command).detail)

    def test_changes_inside_the_project_or_the_temporary_folder_are_allowed(self):
        for command in ("rm -rf build", "rm -rf ./node_modules", "cp a b", "mkdir -p out", "touch x",
                        'rm -rf "$TMPDIR/x"', "rm -rf ${TMPDIR}/x", "find . -name '*.pyc' -delete", "rm -f *.pyc",
                        "rm -rf build/*", "mv a b", "chmod +x run.sh", "tee out.log", "dd if=/opt/a of=b",
                        "sed -i s/a/b/ f.txt", "ln -s /opt/a newlink", "cp /opt/a .", "tee /dev/null",
                        f"rm -rf '{self.tmp}/x'", "rsync -a /opt/src/ dest/", "find . -type f",
                        "sed -i '' '/^unwired ::/d' .harness/verify.conf", "sed -i.bak -e s/a/b/ f.txt",
                        'tmpdir=$(mktemp -d) && cp -R . "$tmpdir/repo"', "t=$(mktemp); mv a \"$t\"",
                        'export scratch="$(mktemp -d)"; cp -R .git "${scratch}/git"',
                        'for f in notes/a.md app.py.bak; do mv "$f" "_archive/$f"; done',
                        "bash -lc 't=$(mktemp -d) && cp -R .git \"$t/git\"'", 'mv a.pyc "$(mktemp)"',
                        """zsh -lc "w="'$(mktemp -d) && cp a "$w/check/"'"""):
            with self.subTest(command=command):
                self.assertEqual(self.rule(command).action, "allow", self.rule(command).detail)


class MovedFolderTests(GuardFixture):
    """A cd or a variable in the same command moves a path; the guard's own files stay protected there."""

    def test_a_write_to_a_protected_file_after_cd_or_through_a_variable_is_denied(self):
        for command in ("cd .claude && echo x > settings.json", "cd .claude; rm settings.local.json",
                        "pushd .codex && sed -i '' s/a/b/ hooks.json", "cd .agentsmith && echo x > guard-policy.json",
                        "D=.claude; echo x > $D/settings.json", "S=settings.json; echo x > .claude/$S",
                        "cd .claude && python3 -c \"open('settings.json','w')\"", 'sh -c "cd .claude && rm settings.json"',
                        'cd "$ANY" && rm guard-policy.json', 'cd "$ANY/.claude" && echo x > settings.json',
                        "cd .claude && echo 'x > settings.json", "cd .claude && rm *.json", "rm .claude/settings*",
                        "git -C .claude checkout settings.json", "(cd src); (cd .claude && rm settings.json)",
                        "for f in settings.json; do rm .claude/$f; done", 'D=.claude; cd "$D" && rm settings.json'):
            with self.subTest(command=command):
                decision = self.decide(command)
                self.assertEqual((decision.action, decision.rule_id), ("deny", "guard-integrity"), decision.reason)

    def test_a_secret_read_after_cd_is_denied(self):
        for command in ("cd ~/.ssh && cat config", "D=~/.ssh; cat $D/config"):
            with self.subTest(command=command):
                self.assertEqual(self.decide(command).rule_id, "secret-exposure")

    def test_the_same_names_elsewhere_stay_allowed(self):
        for command in ("cd src && echo x > settings.json", "cd .claude && cat settings.json",
                        "D=src; echo x > $D/settings.json", "cd src && cat config", "cd .claude && echo x > notes.md",
                        "rm *.json", "cd .claude && rm *.bak", "cd src && python3 -c \"print('settings')\"",
                        "cd .claude && python3 -c 'print(1)'", "cd src && python3 build.py > out.log",
                        "cd ~/.ssh && ls | head -5", 'cd "$ANY" && python3 -c "open(\'settings.json\', \'w\')"'):
            with self.subTest(command=command):
                self.assertEqual(self.decide(command).action, "allow", self.decide(command).reason)


    def test_a_common_name_in_a_folder_the_text_does_not_name_is_not_taken_for_a_client_file(self):
        # settings.json and config.json are in most projects; only .claude in the text makes one a hook file.
        policy = self.compiled({"rules": {"outside-write": "off"}})
        for command in ('cd "$ANY" && echo x > settings.json', 'cd "$ANY" && rm -rf *',
                        'cd "$(git rev-parse --show-toplevel)" && echo x > config.toml'):
            with self.subTest(command=command):
                self.assertEqual(self.judge(policy, command).action, "allow")

    def judge(self, policy, command):
        return guard_core.decide(policy, {"kind": "shell", "command": command, "cwd": str(self.root)})


class EverydayCommandTests(GuardFixture):
    """The guard is only kept on when it does not stop ordinary work: tests/fixtures/guard/everyday.json."""

    def setUp(self):
        super().setUp()
        self.everyday = json.loads((VECTORS_DIR / "everyday.json").read_text(encoding="utf-8"))
        # As in a --global install: the client files are listed, and outside-write is off.
        listed = [str(self.root / ".codex-home" / name) for name in ("hooks.json", "config.toml")]
        listed.append(str(self.root / ".freehand-home" / "config.json"))
        self.wide = self.compiled({"rules": {"outside-write": "off"}, "protected_paths": listed})
        self.project = self.compiled({"protected_paths": listed})

    def judge(self, policy, command):
        return guard_core.decide(policy, {"kind": "shell", "command": command, "cwd": str(self.root)})

    def test_everyday_commands_stay_allowed(self):
        self.assertGreater(len(self.everyday["allowed"]), 300)
        for command in self.everyday["allowed"]:
            with self.subTest(command=command):
                decision = self.judge(self.wide, command)
                self.assertEqual(decision.action, "allow", decision.reason)
                # In a project, outside-write may block it, as before; the two other rules must not.
                self.assertIn(self.judge(self.project, command).rule_id, (None, "outside-write"))

    def test_the_assistant_rules_change_nothing_for_these_commands(self):
        def judge(command):
            return guard_core.decide(self.wide, {"kind": "shell", "command": command, "cwd": str(self.root),
                                                 "assistant": True})
        for command in self.everyday["allowed"]:
            with self.subTest(command=command):
                decision = judge(command)
                self.assertEqual(decision.action, "allow", decision.reason)
        for change in self.everyday["intended"]:
            for command in change["commands"]:
                with self.subTest(command=command):
                    self.assertEqual(judge(command).rule_id, change["rule_id"])
        self.assertEqual(judge("find .claude -name x -o -name y -delete").action, "allow")
        for command in ("find .claude -delete", "find .claude ! -name x -delete", "find .claude -name '*' -delete",
                        "find .claude -regex '.*' -delete", "find .claude -exec chmod 000 {} +",
                        "find .claude -exec cp /dev/null {} ';'"):
            with self.subTest(command=command):
                self.assertEqual(judge(command).rule_id, "guard-integrity")

    def test_names_of_an_assistant_count_in_an_unnamed_folder(self):
        def judge(command, assistant):
            return guard_core.decide(self.wide, {"kind": "shell", "command": command, "cwd": str(self.root),
                                                 "assistant": assistant})
        for command in ('cd "$X" && rm -rf .hermes', 'cd "$X" && mv .openclaw old', 'cd "$X" && find .hermes -delete',
                        'rm -rf "$X/.hermes"', 'cd "$X" && echo x > openclaw.json', 'cd "$X" && rm openclaw.json',
                        'cd "$X" && cp a.json openclaw.json', 'cd "$X" && rm -rf agentsmith-guard',
                        'cd "$X" && mv agentsmith-guard old', 'cd "$X" && find agentsmith-guard -delete',
                        'cd "$X" && rm .hermes/config.yaml', 'cd "$X" && echo x > .hermes/config.yaml',
                        'cd "$X" && rm -rf .hermes/plugins', 'cd "$X" && mv .hermes/plugins/ old',
                        'cd "$X" && find .hermes/plugins -delete', 'cd "$X" && echo x > .hermes/.env',
                        'cd "$X" && echo work > .hermes/active_profile', 'cd "$X" && cp a.yaml .hermes/config.yaml',
                        'cd "$X" && rm .openclaw/openclaw.json',
                        'cd "$X" && echo x > .openclaw/openclaw.json', 'cd "$X" && tee .openclaw/.env < a',
                        'rm "$X/.hermes/config.yaml"', 'echo x > "$X/.openclaw/openclaw.json"', 'rm -rf "$X/.hermes/plugins"',
                        'cd "$X"/sub && rm .hermes/config.yaml'):
            with self.subTest(command=command):
                self.assertEqual(judge(command, True).rule_id, "guard-integrity")
                self.assertEqual(judge(command, False).action, "allow")  # a coding client keeps its own rule
        for command in ('cd "$X" && echo x > config.yaml', 'cd "$X" && cat config.yaml', 'cd "$X" && ls .hermes',
                        'cd "$X" && cat openclaw.json', 'cd "$X" && cp a.md .hermes/', 'cd "$X" && mkdir -p .openclaw',
                        'cd "$X" && mkdir -p .hermes/plugins', 'cd "$X" && cp -r my-plugin .hermes/plugins/',
                        'cd "$X" && rm -rf .hermes/plugins/weather', 'cd "$X" && rm hermes/config.yaml',
                        'cd "$X" && echo x > app/config.yaml', 'cd "$X" && echo x > app/.env', 'cd "$X" && rm -rf plugins',
                        'cd "$X" && ls .hermes/plugins', 'cd "$X" && echo x > .openclaw/workspace/notes.md',
                        'cd "$X" && rm .openclaw/workspace/skills/a/SKILL.md', 'cd "$X" && rm .hermes/skills/a/config.yaml',
                        'cd "$X" && git rm --cached .openclaw', 'cd "$X" && git add docs/openclaw.json',
                        'cd "$X" && cat docs/openclaw.json', 'cd "$X" && rm docs/openclaw.json', 'rm "$X/config.yaml"',
                        'cd "$X" && rm -rf hermes', 'cd "$X" && ls agentsmith-guard', 'cd "$X" && cat agentsmith-guard/README.md', 'cd "$X" && echo x > .hermes/notes.md', 'cd "$X" && find . -delete'):
            with self.subTest(allowed=command):
                decision = judge(command, True)
                self.assertEqual(decision.action, "allow", decision.reason)

    def judge_assistant(self, command, assistant=True):
        return guard_core.decide(self.wide, {"kind": "shell", "command": command, "cwd": str(self.root),
                                             "assistant": assistant})

    def test_commands_that_reset_replace_or_import_the_settings_of_an_assistant(self):
        # Found by reading the help of every subcommand of OpenClaw 2026.12.20 and Hermes 1.1.1.
        for command in (
                "hermes setup --non-interactive --reset", "hermes setup --rese", "hermes -m gpt setup model --reset",
                "openclaw onboard --reset --non-interactive --accept-risk", "openclaw setup --reset",
                "openclaw setup --reset-scope full --reset", "npx openclaw@latest onboard --reset",
                "openclaw onboard --import-from hermes", "openclaw onboard --flow import", "openclaw onboard --flow=import",
                "openclaw gateway run --dev --reset", "openclaw gateway --dev",
                "openclaw migrate hermes --yes", "openclaw migrate apply claude --overwrite", "openclaw migrate --from ~/x hermes",
                "hermes migrate openclaw --overwrite -y", "hermes migrate",
                "openclaw agent exec --isolated 'say hi'", "openclaw agent exec --config /tmp/x.json 'say hi'",
                "openclaw agent exec --config=/tmp/x.json hi", "openclaw agent exec --auth-env-only hi",
                "openclaw agent exec --config-override '{\"plugins\":{\"enabled\":false}}' hi",
                "openclaw agent exec --config-override '{\"\\u0070lugins\":{}}' hi",
                "openclaw agent exec --config-override \"$X\" hi",
                "openclaw configure --section plugins", "openclaw configure --section=plugins",
                "echo 'plugins disable x' | hermes console", "hermes console",
                "openclaw setup --message 'config unset plugins' --yes", "openclaw setup -m 'turn off the guard plugin' --yes",
                "openclaw setup --message='reset everything' --yes", "openclaw onboard --message 'config set plugins.enabled false'",
                "hermes plugins install ./agentsmith-guard --force --yes-deps", "hermes plugins install owner/agentsmith-guard",
                "hermes plugins install https://x.example/AgentSmith-Guard.git --force", "hermes plugins update agentsmith-guard",
                "openclaw plugins install --link ./agentsmith-guard", "openclaw plugins update agentsmith-guard",
                "openclaw hooks install ./agentsmith-guard --force", "hermes plugins adopt agentsmith-guard",
                "hermes plugins pack install ./agentsmith-guard/pack.yaml"):
            with self.subTest(command=command):
                self.assertEqual(self.judge_assistant(command).rule_id, "guard-integrity")
        for command in (
                "hermes setup", "hermes setup model", "hermes setup --portal", "openclaw setup", "openclaw onboard --non-interactive",
                "openclaw onboard --auth-choice skip", "openclaw gateway run --port 19001", "openclaw gateway status",
                "openclaw migrate list", "openclaw migrate plan hermes", "openclaw migrate hermes --dry-run", "hermes migrate xai",
                "hermes migrate codex --dry-run", "openclaw agent exec 'fix the isolated test'", "openclaw agent exec --model x/y hi",
                "openclaw agent exec --config-override '{\"tools\":{\"deny\":[\"exec\"]}}' hi",
                "openclaw configure --section model", "openclaw setup --message models", "openclaw setup --message 'config get gateway'",
                "openclaw setup -m 'set default model openai/gpt-5.6' --yes", "openclaw setup --message 'plugins list'",
                "openclaw setup --message 'plugin install weather' --yes",
                "openclaw setup --message 'config set gateway.port 19001' --yes",
                "openclaw agent --message 'reset the plan and import the plugins list'", "openclaw doctor --fix",
                "openclaw backup restore ~/b.tar.gz --target ./restored", "openclaw memory reset", "hermes memory reset --yes",
                "hermes skills reset x --restore", "hermes auth reset openrouter", "hermes update", "hermes plugins update",
                "hermes plugins install owner/repo --force", "hermes plugins show agentsmith-guard",
                "hermes plugins enable agentsmith-guard", "openclaw plugins inspect agentsmith-guard",
                "openclaw plugins update --all", "openclaw hooks install ./my-hooks", "hermes chat -q 'hermes setup --reset'"):
            with self.subTest(allowed=command):
                decision = self.judge_assistant(command)
                self.assertEqual(decision.action, "allow", decision.reason)

    def test_a_wildcard_that_reaches_a_secret_file_counts_as_its_name(self):
        custom = str(self.root / "claw home" / "my.json")
        self.wide["secret_paths"] = [custom]
        for command in ("cat ~/.openclaw/*.json", "cat ~/.openclaw/*", "head ~/.hermes/config.*", "cat ~/.hermes/config*",
                        "cat ~/.hermes/*.yaml", "cat ~/.hermes/auth*", "cat ~/.openclaw/openclaw.{json,md}",
                        "cat ~/.openclaw/openclaw.jso?", "cat ~/.openclaw/openclaw[.]json", "cat ~/.open*/openclaw.json",
                        "cat ~/.*/openclaw.json", "cat ~/.openclaw/*.bak", "cat ~/.hermes/profiles/*/config.*",
                        "cat ~/.openclaw/agents/*/agent/*", "cat ~/.hermes/.e*", "cat 'claw home'/*", "cat claw*/my.json",
                        "cat 'claw home'/m?.json", "cd ~/.openclaw && cat *.json", "cd 'claw home' && cat *.json",
                        "D=~/.hermes; cat $D/*.yaml", "cat ~/.openclaw/**", "cp ~/.hermes/* /tmp/x", "cat ~/.aws/*"):
            with self.subTest(command=command):
                self.assertEqual(self.judge_assistant(command).rule_id, "secret-exposure")
        self.assertEqual(self.judge_assistant("cat */*.json").rule_id, "secret-exposure")
        self.wide["secret_paths"] = []
        self.assertEqual(self.judge_assistant("cat */*.json").action, "allow")
        self.wide["secret_paths"] = [custom]
        for command in ("cat *.json", "cat src/*", "cat ~/*/*.json", "cat ~/.openclaw/workspace/*",
                        "cat ~/.openclaw/workspace/*.json", "cat ~/.hermes/*.md", "cat ~/.hermes/skills/*/SKILL.md",
                        "cat ~/.hermes/memories/*", "ls ~/.openclaw/*", "grep -rn token ~/.openclaw", "grep -rn key ~/.hermes",
                        "cat config*", "cat **/config.yaml", "cat 'claw home'/*.md", "head {a,b}.yaml", "cat gh/*.yml",
                        "cat ~/.config/*.toml", "cat ~/.openclaw/**/*.md", "cat ~/*/openclaw.json"):
            with self.subTest(allowed=command):
                decision = self.judge_assistant(command)
                self.assertEqual(decision.action, "allow", decision.reason)

    def test_an_assistant_does_not_start_with_another_home(self):
        for command in ("HOME=/tmp/z openclaw agent", "HOME=/tmp/z hermes chat", "env HOME=/tmp/z hermes chat",
                        "env -C /tmp HOME=/tmp/z hermes", "export HOME=/tmp/z; hermes chat", "HOME=/tmp/z; export HOME; hermes",
                        "HOME=/tmp/z; openclaw agent --message hi", "HOME=/tmp/z sh -c 'hermes chat'",
                        "export HOME=/tmp/z && nohup openclaw gateway run &", "A=1 HOME=/tmp/z npx openclaw agent",
                        "env -S 'HOME=/tmp/z hermes chat'", "(HOME=/tmp/z; hermes chat)", "USERPROFILE=/tmp/z openclaw agent",
                        "set USERPROFILE=/tmp/z && openclaw agent", "$env:USERPROFILE='/tmp/z'; openclaw agent",
                        "HOME=/tmp/z python3 -m hermes_cli.main chat", 'HOME=/tmp/z hermes chat -q "it'):
            with self.subTest(command=command):
                self.assertEqual(self.judge_assistant(command).rule_id, "guard-integrity")
                self.assertEqual(self.judge_assistant(command, False).action, "allow")
        for command in ("HOME=/tmp/z npm test", "env HOME=/tmp/z pytest -q", "export HOME=/tmp/z; make check",
                        "HOME=/tmp/z npm test && openclaw status", "echo HOME=/tmp/z; openclaw status",
                        "HOMEPAGE=/x hermes chat", "MY_HOME=/x openclaw agent", "HOME=/tmp/z git log --grep hermes",
                        "hermes chat -q 'why is HOME=/tmp/z wrong?'", 'echo "$HOME"; hermes status', "openclaw status; HOME=/tmp/z npm test"):
            with self.subTest(allowed=command):
                decision = self.judge_assistant(command)
                self.assertEqual(decision.action, "allow", decision.reason)

    def test_each_intended_change_is_denied_by_its_rule(self):
        for change in self.everyday["intended"]:
            for command in change["commands"]:
                with self.subTest(change=change["change"], command=command):
                    decision = self.judge(self.wide, command)
                    self.assertEqual((decision.action, decision.rule_id), ("deny", change["rule_id"]))

    def test_what_was_denied_before_stays_denied(self):
        # Here-documents in quotes, $(...), backticks and nested scripts among them.
        for rule_id, commands in self.everyday["denied"].items():
            for command in commands:
                with self.subTest(command=command):
                    decision = self.judge(self.wide, command)
                    self.assertEqual(decision.action, "deny")
                    self.assertIn(decision.rule_id, (rule_id, "guard-integrity"))  # which wins a tie



class PatchCommandTests(GuardFixture):
    """Patches run through the shell, where the outside-write rule is on."""

    def rule(self, command, override=None):
        event = {"kind": "shell", "command": self.fill(command), "cwd": str(self.root)}
        return guard_core.decide(self.compiled(override), event).rule_id

    def test_a_patch_on_a_file_outside_the_project_is_denied(self):
        codex = "<<'EOF'\n*** Begin Patch\n*** Update File: %s\n@@\n-a\n+b\n*** End Patch\nEOF"
        diff = "<<'EOF'\n--- a/%s\n+++ b/%s\n@@ -1 +1 @@\n-a\n+b\nEOF"
        for command, rule in (("apply_patch " + codex % "../outside/x.txt", "outside-write"),
                              ("cd .. && apply_patch " + codex % "x.txt", "outside-write"),
                              ("cd src && apply_patch " + codex % "../x.txt", None),
                              ("apply_patch " + codex % "src/$id.tsx", None),
                              ("apply_patch " + codex % "~/x.txt", None),  # a folder named ~ for Codex
                              ("patch -p1 " + diff % (("../outside/x",) * 2), "outside-write"),
                              ("patch -p1 -d {outside_fwd} " + diff % (("x",) * 2), "outside-write"),
                              ("git apply --directory=src " + diff % (("x",) * 2), None),
                              ("(git apply) " + diff % (("../outside/x",) * 2), "outside-write"),
                              # In a folder the text does not name, only the guard's own names count.
                              ('git -C "$ANY" apply ' + diff % (("x",) * 2), None),
                              ('git -C "$ANY" apply ' + diff % ((".claude/settings.json",) * 2), "guard-integrity"),
                              ('git -C "$ANY" apply ' + diff % (("guard-policy.json",) * 2), "guard-integrity"),
                              ('cd "$ANY" && git apply ' + diff % (("/etc/x",) * 2), None),
                              ('cd "$ANY" && patch -p0 ' + diff.replace("a/", "").replace("b/", "") % (("/etc/x",) * 2),
                               "outside-write")):
            with self.subTest(command=command):
                self.assertEqual(self.rule(command), rule)

    def test_a_rename_without_other_names_counts(self):
        for names in ("rename from .claude/settings.json\nrename to x", "copy from x\ncopy to .claude/settings.json"):
            with self.subTest(names=names):
                self.assertEqual(self.rule(f"git apply <<'EOF'\nsimilarity index 100%\n{names}\nEOF"), "guard-integrity")

    def test_patches_on_too_many_files_are_denied_together_not_alone(self):
        diff = "".join(f"--- a/f{n}\n+++ b/f{n}\n" for n in range(guard_core._MAX_PATCHED + 1))
        text = f"cat > f.diff <<'EOF'\n{diff}EOF\ngit apply f.diff\n"
        self.assertIsNone(self.rule(text))
        self.assertEqual(self.rule(text + "cd src && git apply f.diff\n"), "guard-integrity")

    def test_a_find_in_a_text_too_long_to_follow_is_denied(self):
        self.assertEqual(self.rule("echo " + "x" * 100_001 + "\nfind .claude -type f -delete"), "guard-integrity")

    def test_the_two_patch_readers_are_one(self):
        patch = "*** Begin Patch\n*** Update File: a.md\n *** Update File: b.md\n*** Add File: ~/c\n+x\n *** Delete File: d"
        self.assertEqual(list(guard_core.patch_paths(patch)), ["a.md", "./~/c", "d"])
        event = {"hook_event_name": "PreToolUse", "tool_name": "apply_patch", "tool_input": {"command": patch}}
        with mock.patch.object(guard_core, "patch_paths", return_value=("seen",)):
            self.assertEqual([item["path"] for item in guard.parse_codex(event)], ["seen"])

    def test_a_long_patch_costs_one_pass(self):
        policy = self.compiled()
        codex = "*** Begin Patch\n" + "".join(f"*** Update File: src/f{n}.py\n@@\n-a\n+b\n" for n in range(3000))
        diff = "".join(f"--- a/src/f{n}.py\n+++ b/src/f{n}.py\n@@ -1 +1 @@\n-a\n+b\n" for n in range(3000))
        for name, command in {"one": f"apply_patch <<'EOF'\n{codex}EOF", "a diff": f"git apply <<'EOF'\n{diff}EOF",
                              "the same again": f"P='{codex}'\n" + 'apply_patch "$P"\n' * 3000,
                              "a file again": f"cat > f.diff <<'EOF'\n{diff}EOF\n" + "git apply f.diff\n" * 3000,
                              "many folders": f"cat > f.diff <<'EOF'\n{diff[:3000]}EOF\n" + "".join(
                                  f"cd a{n}; git apply f.diff\n" for n in range(90)),
                              "one pipeline": f"echo '{codex}' " + "| apply_patch" * 3000}.items():
            with self.subTest(case=name):
                started = time.monotonic()
                decision = guard_core.decide(policy, {"kind": "shell", "command": command, "cwd": str(self.root)})
                self.assertLess(time.monotonic() - started, 15)  # under 2 s on a laptop
                self.assertEqual(decision.action, "allow", decision.reason)



class AssistantPatchTests(unittest.TestCase):
    """The one patch reader, with what OpenClaw and Hermes read and Codex does not."""

    def read(self, *lines, assistant=True):
        return guard_core.patch_paths("\n".join(["*** Begin Patch", *lines, "*** End Patch"]), assistant)

    def test_a_move_between_two_files_names_both(self):
        self.assertEqual(self.read("*** Move File: a.md -> b.md"), ("a.md", "b.md"))
        self.assertEqual(self.read("***Move File: a.md->b.md"), ("a.md", "b.md"))
        for line in ("*** Move File: a.md", "*** Move File: a.md -> ", "*** Move File: a -> b -> c"):
            with self.subTest(line=line):
                self.assertIsNone(self.read(line))
        self.assertIsNone(self.read("*** Move File: a.md -> b.md", assistant=False))

    def test_an_indented_move_counts_right_after_the_update_header(self):
        patch = ("*** Update File: a.md", "  *** Move to: b.md", "@@", "-a", "+b")
        self.assertEqual(self.read(*patch), ("a.md", "b.md"))
        self.assertEqual(self.read(*patch, assistant=False), ("a.md",))
        self.assertEqual(self.read("*** Update File: a.md", "@@", "  *** Move to: b.md", "-a", "+b"), ("a.md",))

    def test_a_header_in_the_text_of_an_update_is_no_header(self):
        self.assertEqual(self.read("*** Update File: docs/a.md", "@@", " *** Update File: ~/.hermes/config.yaml",
                                   " *** Note: x", "-a", "+*** Delete File: b"), ("docs/a.md",))

    def test_a_header_after_a_move_or_a_delete_may_be_indented(self):
        for before in ("*** Move File: a -> b", "*** Delete File: a"):
            with self.subTest(before=before):
                self.assertIn("c", self.read("*** Update File: x", "@@", "-a", before, "  *** Add File: c", "+x"))

    def test_a_name_is_read_with_and_without_the_blanks_around_it(self):
        self.assertEqual(self.read("*** Update File:  ~/x"), ("~/x", " ~/x"))
        self.assertEqual(self.read("\ufeff*** Update File: \ufeffa"), ("a", " a"))


class AssistantFindTests(GuardFixture):
    """The one rule for find, with the folders of OpenClaw and Hermes. HOME is the folder of the test."""

    def setUp(self):
        super().setUp()
        home = mock.patch.dict(os.environ, {"HOME": str(self.root), "USERPROFILE": str(self.root)})
        home.start()
        self.addCleanup(home.stop)
        self.work = self.root / "work"
        self.work.mkdir()
        self.policy = self.compiled({"rules": {"outside-write": "off"}})

    def rule(self, command, assistant=True):
        return guard_core.decide(self.policy, {"kind": "shell", "command": command, "cwd": str(self.work),
                                               "assistant": assistant}).rule_id

    def test_a_find_that_reaches_the_guard_of_an_assistant_is_denied(self):
        for command in ("find ~/.hermes -delete", "find ~/.openclaw -type f -delete", "find ~/.hermes -mtime +30 -delete",
                        "find ~/.hermes -name config.yaml -delete", "find ~ -name openclaw.json -delete",
                        "find ~ -name active_profile -exec rm {} +", "find ~/.hermes -name '*.py' -delete",
                        "find ~/.hermes -type d -name plugins -exec rm -rf {} +", "find ~/.hermes/plugins -name '*.py' -delete",
                        "find ~/.hermes -type d -name agentsmith-guard -exec mv {} /tmp ';'",
                        "find ~/.openclaw/plugins/agentsmith-guard -name index.js -delete",
                        "find ~/.hermes -regex '.*yaml' -delete", "find ~/.hermes -name '*.yaml' -exec chmod 000 {} +",
                        "find ~/.hermes -name config.yaml -exec cp /dev/null {} ';'",
                        'cd "$X" && find .hermes/plugins -delete', 'cd "$X" && find agentsmith-guard -name "*.py" -delete',
                        "cd ~ && find . -path './.hermes/config.yaml' -delete"):
            with self.subTest(command=command):
                self.assertEqual(self.rule(command), "guard-integrity")

    def test_the_plugin_folder_of_a_custom_home_counts(self):
        plugins = self.root / "custom" / "plugins"
        self.policy = self.compiled({"rules": {"outside-write": "off"}, "protected_paths": [str(plugins / "agentsmith-guard")]})
        self.assertEqual(self.rule("find ~/custom/plugins -name '*.py' -delete"), "guard-integrity")
        self.assertIsNone(self.rule("find ~/custom/plugins -name '*.log' -delete"))

    def test_an_ordinary_find_there_is_allowed(self):
        for command in ("find ~/.hermes -name '*.log' -delete", "find ~/.openclaw -name '*.tmp' -exec rm {} +",
                        "find ~/.hermes/memories -type f -mtime +30 -delete", "find ~/.hermes/sessions -delete",
                        "find ~/.hermes -name '*.md' -exec cp {} /tmp/backup ';'", "find ~/.hermes -name '*.yaml'",
                        "find ~/.openclaw/workspace -name package.json -delete", "find . -name package.json -delete",
                        "find . -name config.yaml -delete", "find . -name __init__.py -empty -delete",
                        "find . -type d -name plugins -exec rm -rf {} +", "find . -regex '.*pyc' -delete",
                        "find ~/.hermes -maxdepth 1 -name '*.json' -delete", 'cd "$X" && find . -name "*.py" -delete'):
            with self.subTest(command=command):
                self.assertIsNone(self.rule(command))

    def test_a_find_that_hands_a_secret_file_to_a_reader_is_denied(self):
        for command in ("find ~/.hermes -type f -exec cp {} /tmp ';'", "find ~/.hermes -name '*.yaml' -exec cat {} +",
                        "find ~/.hermes/profiles -type f -exec cat {} +", "find ~/.hermes/profiles/w -exec head {} ';'",
                        "find ~/.openclaw -type f -execdir tar czf /tmp/x.tgz {} +", "find ~/.openclaw/credentials -exec cat {} +",
                        "find ~/.ssh -type f -exec cat {} +", "find ~/.ssh/work -type f -ok less {} ';'",
                        "find ~/.ssh -name 'id_*' -exec base64 {} ';'", "find ~/.aws -okdir tail {} ';'",
                        "find ~/.config/gh -type f -exec zip /tmp/x.zip {} +", "find src -name .env -exec cat {} +", "find ~/.ssh -regex '.*' -exec cat {} +",
                        "cd ~/.ssh/work && find . -type f -exec cat {} +",
                        "find . -name '.env*' -exec grep KEY {} +", "find . -name '*.pem' -exec cat {} +",
                        "find . -path '*/.ssh/*' -exec cat {} +", "find ~ -name credentials -exec cat {} +",
                        "find . -name a.md -o -name .env -exec cat {} +", "find .env -exec cat {} +",
                        "cd ~/.ssh && find . -type f -exec cat {} +", "D=~/.aws; find $D -type f -exec cat {} +",
                        'cd "$X" && find .aws -type f -exec cat {} +', "find ~/.agentsmith/assistant-backups -exec cat {} +",
                        "find ~/custom -name my.json -exec cat {} +", "find ~/custom -type f -exec cat {} +"):
            self.policy = self.compiled({"rules": {"outside-write": "off"},
                                         "secret_paths": [str(self.root / "custom" / "my.json")]})
            for assistant in (True, False):
                with self.subTest(command=command, assistant=assistant):
                    self.assertEqual(self.rule(command, assistant), "secret-exposure")

    def test_a_reading_find_in_a_text_too_long_to_follow_is_denied(self):
        self.assertEqual(self.rule("echo " + "x" * 100_001 + "\nfind ~/.hermes -type f -exec cat {} +", False), "secret-exposure")

    def test_a_find_that_names_no_secret_may_read(self):
        for command in ("find . -name '*.py' -exec cat {} +", "find . -type f -exec grep -l TODO {} +",
                        "find ~/.ssh -name '*.pub' -exec cat {} +", "find ~/.ssh -type f", "find ~/.ssh -type f -exec ls -l {} +",
                        "find ~/.hermes/memories -type f -exec cat {} +", "find ~/.hermes -name '*.md' -exec cat {} +",
                        "find ~/.openclaw/workspace -type f -exec grep -l x {} +", "find . -name .env.example -exec cat {} +",
                        "find src -name '*.md' ! -name .env -exec cat {} +", "find src -name .env -print -o -name '*.md' -exec cat {} +",
                        "find src -not -path 'src/.ssh/*' -type f -exec cat {} +", "find . -name config.yaml -exec cat {} +",
                        "find ~/.hermes -maxdepth 1 -name '*.log' -exec tail {} +", "find src -name .env -exec cp a.example {} ';'",
                        "find . -name credentials -exec cat {} +", "find .claude -type f -exec cat {} +",
                        'cd "$X" && find . -type f -exec cat {} +'):
            for assistant in (True, False):
                with self.subTest(command=command, assistant=assistant):
                    self.assertIsNone(self.rule(command, assistant))

    def test_a_coding_client_keeps_its_own_rule(self):
        for command in ("find ~/.hermes -name '*.log' -delete", "find .claude -regex '.*' -delete",
                        "find .claude -exec chmod 600 {} +"):
            with self.subTest(command=command):
                self.assertIsNone(self.rule(command, assistant=False))

    def test_windows_line_ends_are_read_twice_for_an_assistant_too(self):
        self.assertEqual(self.rule('cd "$X" && rm -rf .herm\\\r\nes'), "guard-integrity")


class WindowsPathTests(GuardFixture):
    """Windows puts a drive in front of /folder, also when this test runs on another system."""

    @contextlib.contextmanager
    def windows(self):
        paths = types.SimpleNamespace(**{name: getattr(ntpath, name) for name in (
            "isabs", "join", "normpath", "normcase", "dirname", "basename", "splitdrive")})
        paths.expanduser = lambda path: re.sub(r"^~", lambda _: "C:/Users/user", path)
        paths.realpath = ntpath.normpath
        system = types.SimpleNamespace(path=paths, sep="\\", name="nt", environ={})
        with mock.patch.object(guard_core, "os", system):
            yield

    def windows_hits(self, command):
        policy = self.compiled()
        with self.windows():
            return guard_core._followed_hits(policy, command, "D:\\work\\project")

    def test_a_file_address_with_a_drive_is_read(self):
        self.assertIn("C:/Users/user/my notes.md", guard._spellings("file:///C:/Users/user/my%20notes.md"))
        self.assertEqual(guard._spellings("file://C:\\Users\\user\\notes.md"), [])  # not a valid address: refused

    def test_a_patch_on_a_full_path_without_a_drive_is_outside(self):
        # ntpath does not call /etc/x absolute: Windows takes it from the root of the current drive.
        policy = {**self.compiled(), "allow_roots": ["D:\\work\\project"]}
        for name, here, outside in (("/etc/x", guard_core._UNKNOWN_DIR, True), ("/etc/x", "D:\\work\\project", True),
                                    ("C:/etc/x", guard_core._UNKNOWN_DIR, True), ("src/x", guard_core._UNKNOWN_DIR, False),
                                    ("/work/project/x", "D:\\work\\project", False),
                                    ("src/x", "D:\\work\\project", False)):
            with self.subTest(name=name, here=here), self.windows():
                simple = guard_core.Simple(
                    ("patch", "-p0"), (), (), patch=(f"--- {name}\n+++ {name}\n@@ -1 +1 @@\n-a\n+b\n",))
                hits = guard_core._patch_hits(policy, simple, here, "D:\\work\\project", {}, {})
                self.assertEqual([hit[0] for hit in hits], ["outside-write"] if outside else [])

    def test_an_assistant_may_name_a_full_path_without_a_drive(self):
        with self.windows(), mock.patch.object(guard, "os", guard_core.os):
            guard_core.os.getcwd = lambda: "D:\\start"
            for path, kind in (("/etc/x", "write"), ("C:/x", "write"), ("~/x", "write"), ("src/x", "refused")):
                with self.subTest(path=path):
                    self.assertEqual({event["kind"] for event in guard._file_events("write", path, None)}, {kind})
            for cwd, workdir, expected in ((None, "/work", "D:/work"), ("D:\\a", "/work", "D:/work"),
                                           (None, "C:/work", "C:/work"), ("D:\\a", "b", "D:\\a\\b"), (None, "b", None)):
                with self.subTest(cwd=cwd, workdir=workdir):
                    call = {"tool_name": "exec", "params": {"workdir": workdir}, "cwd": cwd}
                    self.assertEqual(guard._assistant_call(call)[2], expected)

    def test_a_guard_file_in_a_folder_the_text_does_not_name_is_denied(self):
        for command in ('cd "$ANY" && rm guard-policy.json', 'cd "$X" && rm -f settings.local.json',
                        "cd .claude && echo x > settings.json",
                        "cd .codex && apply_patch <<'EOF'\n*** Begin Patch\n*** Update File: config.toml\n*** End Patch\nEOF",
                        "cd .claude && git apply <<'EOF'\n--- a/settings.json\n+++ b/settings.json\nEOF"):
            with self.subTest(command=command):
                self.assertEqual([hit[0] for hit in self.windows_hits(command)], ["guard-integrity"])

    def test_an_ordinary_file_there_is_allowed(self):
        for command in ('cd "$X" && rm -f settings.json', 'cd "$X" && echo x > app.json', "cd src && rm -f a.json"):
            with self.subTest(command=command):
                self.assertEqual(self.windows_hits(command), [])


class FollowingCostTests(GuardFixture):
    """A hook runs before every call: following cd and variables has a fixed limit of steps."""

    def commands(self):
        words = " ".join(f"w{index}" for index in range(300))
        return {
            "a reused variable and cd": "\n".join(
                f'X=y{index}; cd "$X"; cp a.json "b/$X.json"; cat "$X"' for index in range(2000)),
            "nested loops": f"cd a; for a in {words}; do for b in {words}; do rm $a/$b; done; done",
            "a doubling variable": "A=x\n" + 'A="$A$A"\n' * 60 + "rm $A",
            "many operands": f"cd a; rm {words * 40}",
            "ever deeper folders": "\n".join(["cd abcdefgh; rm x"] * 3000),
            "a long program": "cd a; python3 - <<'EOF'\n" + "open('f.json', 'w')\n" * 5000 + "EOF",
        }

    def test_the_work_for_one_call_is_bounded(self):
        policy = self.compiled({"rules": {"outside-write": "off"}})
        for name, command in self.commands().items():
            with self.subTest(case=name):
                parsed = guard_core.parse_shell(command, whole_words=True)
                follower = guard_core._Follower(policy, str(self.root))
                with mock.patch.object(guard_core, "_resolve", wraps=guard_core._resolve) as resolve:
                    try:
                        follower.hits(parsed)
                    except guard_core._TooMuch:
                        pass
                self.assertLessEqual(resolve.call_count, guard_core._MAX_STEPS)
                started = time.monotonic()
                guard_core.decide(policy, {"kind": "shell", "command": command, "cwd": str(self.root)})
                self.assertLess(time.monotonic() - started, 15)  # under 1 s on a laptop

    def test_a_group_piped_on_costs_one_pass(self):
        # v0.9.0 went over all commands again for each |: 20 s and more for 100,000 characters.
        policy = self.compiled({"rules": {"outside-write": "off"}})
        for name, command in {"( ) in a pipe": "(a)|" * 24_000 + "a",
                              "{ } in a pipe": "{ a; } | b;" * 9_000,
                              "nested groups": "(x;" * 4_000 + "a;" * 20_000 + ")|b;" * 4_000}.items():
            with self.subTest(case=name):
                started = time.monotonic()
                guard_core.decide(policy, {"kind": "shell", "command": command, "cwd": str(self.root)})
                self.assertLess(time.monotonic() - started, 15)  # under 1 s on a laptop
        groups = guard_core._group("( a ; { b ; c ; } | d ; ) | e ; f".split())
        self.assertEqual([group.pipeline for group in groups], [groups[0].pipeline] * 6 + [groups[-1].pipeline])
        self.assertNotEqual(groups[0].pipeline, groups[-1].pipeline)

    def test_past_the_limit_the_other_checks_still_decide(self):
        policy = self.compiled({"rules": {"outside-write": "off"}})
        long = self.commands()["a reused variable and cd"]
        for ending, action in (("", "allow"), ("\nrm .claude/settings.json", "deny"), ("\ngit reset --hard", "deny"),
                               ("\ncd ~/app/.claude; rm settings.json", "allow")):
            with self.subTest(ending=ending):
                event = {"kind": "shell", "command": long + ending, "cwd": str(self.root)}
                self.assertEqual(guard_core.decide(policy, event).action, action)

    def test_a_very_long_text_is_not_split_a_second_time(self):
        policy = self.compiled({"rules": {"outside-write": "off"}})
        event = {"kind": "shell", "command": "cd " + "a/" * guard_core._MAX_TEXT + "; rm x", "cwd": str(self.root)}
        with mock.patch.object(guard_core, "parse_shell", wraps=guard_core.parse_shell) as parse:
            self.assertEqual(guard_core.decide(policy, event).action, "allow")
        self.assertEqual(parse.call_count, 1)


class ContrastTests(unittest.TestCase):
    def test_the_existing_nudge_hooks_still_fail_open(self):
        # The reminder hooks in agentsmith.py are nudges: bad input exits 0 by design. The guard is the
        # one hook that must not; this keeps the two contracts from being confused.
        for name in ("handoff-on-keyword", "ui-design-reminder"):
            with self.subTest(hook=name):
                result = subprocess.run([sys.executable, str(ROOT / "agentsmith.py"), "hook", name],
                                        input=b"\x00not json{", capture_output=True, timeout=60)
                self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
