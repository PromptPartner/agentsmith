#!/usr/bin/env python3
"""OpenClaw and Hermes: install, dry run, doctor, uninstall, and the guard plugin in each.

Every home is a temporary folder. The Hermes plugin runs here in Python and the OpenClaw plugin in
Node (skipped without Node), each with a small stand-in for the tool's plugin interface. That proves
AgentSmith's side of the contract, not that a given release of the tool loads the plugin.
"""
import _fixture_git  # first: keeps every Git fixture out of an inherited repository
_fixture_git.isolate()
import argparse
import contextlib
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
CORE = ROOT / "agentsmith.py"
sys.path.insert(0, str(ROOT))
import agentsmith  # noqa: E402
import assistant_targets  # noqa: E402

PERSONA = ("SOUL.md", "USER.md", "IDENTITY.md")
PLUGIN = "agentsmith-guard"
CONFIG = {"agents": {"defaults": {}}, "gateway": {"auth": {"token": "x" * 24}}, "note": "Zürich", "ratio": 1.0}
HERMES_CONFIG = "# my settings\nmodel:\n  default: stub  # keep me\nlist:\n- a\n"


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def snapshot(root: Path) -> dict[str, tuple]:
    """Every path below root with its bytes and mode, so "nothing changed" means exactly that."""
    result = {}
    for path in sorted(root.rglob("*")):
        name = path.relative_to(root).as_posix()
        if path.is_symlink():
            result[name] = ("link", os.readlink(path))
        elif path.is_dir():
            result[name] = ("folder",)
        else:
            result[name] = ("file", path.read_bytes(), stat.S_IMODE(path.stat().st_mode) if os.name != "nt" else 0)
    return result


class Fixture(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="agentsmith assistants ü ")
        self.base = Path(os.path.realpath(self.temporary.name))
        self.home = self.base / "home"
        self.state = self.home / ".openclaw"
        self.workspace = self.state / "workspace"
        self.config = self.state / "openclaw.json"
        self.hermes = self.home / ".hermes"
        self.yaml = self.hermes / "config.yaml"
        self.project = self.base / "project"
        for folder in (self.workspace, self.hermes, self.project):
            folder.mkdir(parents=True)
        (self.workspace / "AGENTS.md").write_text("# My assistant\nBe kind.\n", encoding="utf-8")
        for name in PERSONA:
            (self.workspace / name).write_text(f"{name} is mine\n", encoding="utf-8")
        (self.hermes / "SOUL.md").write_text("soul\n", encoding="utf-8")
        (self.project / "AGENTS.md").write_text("# Project\r\nKeep CRLF.\r\n", encoding="utf-8", newline="")
        self.write_config(CONFIG)
        self.yaml.write_text(HERMES_CONFIG, encoding="utf-8")
        if os.name != "nt":
            self.config.chmod(0o600)
            self.yaml.chmod(0o600)
        self.env = {name: value for name, value in os.environ.items()
                    if not name.startswith(("OPENCLAW_", "HERMES_", "AGENTSMITH_")) and name != "LOCALAPPDATA"}
        self.env.update({"HOME": str(self.home), "USERPROFILE": str(self.home), "PYTHONIOENCODING": "utf-8",
                         "HERMES_HOME": str(self.hermes)})

    def tearDown(self):
        self.temporary.cleanup()

    def write_config(self, data):
        self.config.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    def run_core(self, *arguments, cwd=None):
        return subprocess.run([sys.executable, str(CORE), *arguments], cwd=cwd or self.project, env=self.env, text=True,
                              encoding="utf-8", errors="replace", capture_output=True, check=False, timeout=180)

    def ok(self, *arguments, **options):
        result = self.run_core(*arguments, **options)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result

    def refused(self, *arguments, says, **options):
        before = snapshot(self.base)
        result = self.run_core(*arguments, **options)
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn(says, result.stderr)
        self.assertEqual(snapshot(self.base), before, "a refused run changed something")
        return result

    def openclaw(self, *extra):
        return self.ok("install", "--agent", "openclaw", *extra)

    def doctor(self, agent):
        return json.loads(self.ok("doctor", "--agent", agent, "--json").stdout)[agent]

    def codes(self, agent):
        return {finding["code"] for finding in self.doctor(agent)["warnings"]}


class SelectionTests(Fixture):
    def test_assistants_stay_outside_every_coding_group(self):
        for group in ("all", "standard", "native", "local"):
            self.assertFalse({"openclaw", "hermes"} & set(agentsmith.resolve_agents([group], None)), group)

    def test_compatibility_shows_the_assistants_only_when_they_are_named(self):
        default = json.loads(self.ok("compatibility", "--json").stdout)
        self.assertEqual(set(default), {"contract_version", "python", "instruction_tokens", "agents"})
        self.assertNotIn("hermes", [row["id"] for row in default["agents"]])
        named = json.loads(self.ok("compatibility", "--agent", "assistant", "--json").stdout)
        self.assertEqual([row["id"] for row in named["agents"]], ["openclaw", "hermes"])
        self.assertIn("evidence=fixture,observed", self.ok("compatibility", "--agent", "hermes").stdout)
        self.assertIn("openclaw", self.ok("agents", "list").stdout)

    def test_mixing_with_coding_agents_is_refused(self):
        self.refused("install", "--agent", "openclaw,codex", "--profile", "software-dev", says="on their own")
        self.refused("install", "--agent", "all,hermes", says="on their own")

    def test_options_without_a_meaning_here_are_refused_by_name(self):
        for option in (["--global"], ["--force"], ["--with-hooks"], ["--safety", "trusted"], ["--pack", "./x"]):
            with self.subTest(option=option):
                self.refused("install", "--agent", "openclaw", *option, says=option[0])

    def test_one_target_cannot_serve_both(self):
        self.refused("install", "--agent", "assistant", "--target", str(self.project), says="--target")

    def test_a_missing_or_moved_home_is_refused(self):
        self.env["HERMES_HOME"] = str(self.base / "absent")
        self.refused("install", "--agent", "hermes", says="absent")
        self.env["OPENCLAW_PROFILE"] = "work"
        self.refused("install", "--agent", "openclaw", says="OPENCLAW_PROFILE")
        self.env["OPENCLAW_STATE_DIR"] = str(self.state)
        self.openclaw("--dry-run")

    def test_a_hermes_profile_file_needs_an_explicit_home(self):
        del self.env["HERMES_HOME"]
        if os.name == "nt":
            self.env["LOCALAPPDATA"] = str(self.home)
            self.hermes.rename(self.home / "hermes")
            self.hermes = self.home / "hermes"
        (self.hermes / "active_profile").write_text("work\n", encoding="utf-8")
        self.refused("install", "--agent", "hermes", says="HERMES_HOME")


class MovedHomeTests(Fixture):
    """A home folder that moves after the install. AgentSmith names the commands; it moves nothing itself."""

    def setUp(self):
        super().setUp()
        # The real OpenClaw writes its workspace into openclaw.json as a full path.
        self.write_config({**CONFIG, "agents": {"defaults": {"workspace": str(self.workspace)}, "entries": {
            "main": {"agentDir": str(self.state / "agents" / "main" / "agent")}}}})
        self.openclaw("--with-guard")
        self.ok("install", "--agent", "hermes", "--with-guard")
        self.new = {"hermes": self.base / "new hermes", "openclaw": self.base / "new openclaw"}

    def old(self, agent):
        return self.hermes if agent == "hermes" else self.state

    def use(self, agent, folder):
        self.env["HERMES_HOME" if agent == "hermes" else "OPENCLAW_STATE_DIR"] = str(folder)

    def move(self, agent):
        self.old(agent).rename(self.new[agent])
        self.use(agent, self.new[agent])

    def strict(self, agent):
        return self.run_core("doctor", "--agent", agent, "--strict")

    def steps(self, text):
        return [line[5:] for line in text.splitlines() if re.match(r"  [0-9]\. ", line)]

    def commands(self, text):
        return [line for line in self.steps(text) if re.match(r"mv |Move-Item |\$env:|[A-Z_]+=", line)]

    def edits(self, step):
        """{setting: new value} of a step that tells the person to change openclaw.json."""
        return {name: json.loads(value) for name, value in re.findall(r'(agents\.\S+) to ("(?:[^"\\]|\\.)*")', step)}

    def follow(self, step):
        """What the person does by hand: write the named values into the named file."""
        self.assertTrue(step.startswith(f"Open {self.new['openclaw'] / 'openclaw.json'} "), step)
        path = self.new["openclaw"] / "openclaw.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        for name, value in self.edits(step).items():
            *parents, key = name.split(".")
            place = data
            for parent in parents:
                place = place[parent]
            self.assertIn(key, place)
            place[key] = value
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    @unittest.skipIf(os.name == "nt", "runs the named commands in a POSIX shell")
    def test_the_named_commands_work_in_their_order(self):
        for agent, other in (("hermes", "openclaw"), ("openclaw", "hermes")):
            with self.subTest(agent=agent):
                self.move(agent)
                refused = self.refused("install", "--agent", agent, "--with-guard", says=str(self.new[agent]))
                steps = self.steps(refused.stderr)[:-1]  # the last one names the other assistant
                self.assertEqual(len(steps), 5 if agent == "openclaw" else 4, refused.stderr)
                tool = self.base / "bin"
                tool.mkdir(exist_ok=True)
                (tool / "agentsmith").write_text(f"#!/bin/sh\nexec {shlex.quote(sys.executable)} {shlex.quote(str(CORE))} \"$@\"\n")
                (tool / "agentsmith").chmod(0o755)
                environment = {**self.env, "PATH": f"{tool}{os.pathsep}{self.env['PATH']}"}

                def shell(command):
                    result = subprocess.run(["sh", "-c", command], env=environment, cwd=self.base, text=True,
                                            encoding="utf-8", capture_output=True, check=False, timeout=180)
                    self.assertEqual(result.returncode, 0, command + result.stdout + result.stderr)
                    return result.stdout + result.stderr
                for step in steps:
                    if step in self.commands(refused.stderr):
                        answer = shell(step)
                    else:
                        self.follow(step)
                self.assertFalse(self.old(agent).exists())
                named = re.search(r"does not protect .* yet\. Run: (agentsmith .*)", answer)
                self.assertEqual(self.strict(other).returncode, 1)
                shell(named.group(1))
                for name in (agent, other):
                    self.assertEqual(self.strict(name).returncode, 0, self.strict(name).stdout)
                policy = json.loads((self.home / ".agentsmith" / f"guard-policy-{other}.json").read_text(encoding="utf-8"))
                self.assertIn(str(self.new[agent]), policy["protected_paths"])

    def test_doctor_of_both_tools_warns_and_strict_fails(self):
        for agent, other in (("hermes", "openclaw"), ("openclaw", "hermes")):
            for case in ("new folder in use", "variable not set yet", "another folder in use"):
                with self.subTest(agent=agent, case=case):
                    if case == "another folder in use":
                        self.new[agent].mkdir()
                        self.use(agent, self.new[agent])
                    else:
                        self.move(agent)
                    if case == "variable not set yet":
                        self.use(agent, self.old(agent))
                    self.assertEqual(self.codes(agent), {"assistant-home-moved"})
                    self.assertEqual(self.doctor(agent)["guard"]["state"], "unknown")
                    self.assertEqual(self.codes(other), {"assistant-other-home-moved"})
                    for name in (agent, other):
                        self.assertEqual(self.strict(name).returncode, 1)
                    if case == "another folder in use":
                        self.new[agent].rmdir()
                    else:
                        self.new[agent].rename(self.old(agent))
                    self.use(agent, self.old(agent))
                    self.assertEqual(self.strict(agent).returncode, 0)

    def test_an_uninstall_without_its_folder_removes_nothing_and_says_so(self):
        for agent in ("hermes", "openclaw"):
            for option in ("--uninstall", "--without-guard"):
                for place in ("old", "new"):
                    with self.subTest(agent=agent, option=option, place=place):
                        self.move(agent)
                        self.use(agent, self.old(agent) if place == "old" else self.new[agent])
                        self.refused("install", "--agent", agent, option, says="Nothing was removed")
                        self.new[agent].rename(self.old(agent))
                        self.use(agent, self.old(agent))

    def test_the_steps_name_the_agent_folder(self):
        self.move("openclaw")
        refused = self.refused("install", "--agent", "openclaw", says="Open ")
        new = self.new["openclaw"]
        self.assertEqual(self.edits(self.steps(refused.stderr)[3]), {
            "agents.defaults.workspace": str(new / "workspace"),
            "agents.entries.main.agentDir": str(new / "agents" / "main" / "agent")})

    def test_only_settings_with_the_old_path_are_named(self):
        elsewhere = str(self.base / "elsewhere")
        agents = {"defaults": {"workspace": elsewhere}, "entries": {
            "main": {"workspace": str(self.workspace), "agentDir": elsewhere},
            "work": {"workspace": "~/.openclaw/work", "agentDir": str(self.state) + "-other"}}}
        self.ok("install", "--agent", "openclaw", "--uninstall")
        self.write_config({**CONFIG, "agents": agents})
        self.openclaw("--with-guard", "--target", str(self.workspace))
        self.move("openclaw")
        before = (self.new["openclaw"] / "openclaw.json").read_bytes()
        refused = self.refused("install", "--agent", "openclaw", says="Open ")
        step = next(step for step in self.steps(refused.stderr) if step.startswith("Open "))
        self.assertEqual(self.edits(step), {
            "agents.entries.main.workspace": str(self.new["openclaw"] / "workspace"),
            "agents.entries.work.workspace": str(self.new["openclaw"] / "work")})
        self.assertEqual((self.new["openclaw"] / "openclaw.json").read_bytes(), before)
        # two agents: the configuration alone does not say which workspace, so the command does
        self.assertRegex(self.commands(refused.stderr)[-1], "--target .*new openclaw.workspace")

    def test_a_config_with_comments_is_named_only_when_it_holds_the_old_path(self):
        for text, named in ((f'// {json.dumps(str(self.state), ensure_ascii=False)}\n{{}}\n', True), ("// mine\n{}\n", False)):
            with self.subTest(named=named):
                self.move("openclaw")
                (self.new["openclaw"] / "openclaw.json").write_text(text, encoding="utf-8")
                refused = self.refused("install", "--agent", "openclaw", says="run in this order")
                self.assertEqual(any(step.startswith("Open ") for step in self.steps(refused.stderr)), named)
                self.new["openclaw"].rename(self.state)
                self.use("openclaw", self.state)

    def test_a_workspace_that_is_gone_names_where_the_path_came_from(self):
        self.ok("install", "--agent", "openclaw", "--uninstall")
        self.move("openclaw")
        config = str(self.new["openclaw"] / "openclaw.json")
        refused = self.refused("install", "--agent", "openclaw", says="agents.defaults.workspace")
        self.assertIn(config, refused.stderr)
        self.write_config_at(config, CONFIG)
        self.env["OPENCLAW_WORKSPACE_DIR"] = str(self.workspace)
        self.refused("install", "--agent", "openclaw", says="OPENCLAW_WORKSPACE_DIR")

    def write_config_at(self, path, data):
        Path(path).write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    def test_doctor_sees_a_moved_home_whose_guard_was_uninstalled(self):
        for agent, other in (("hermes", "openclaw"), ("openclaw", "hermes")):
            with self.subTest(agent=agent):
                self.ok("install", "--agent", agent, "--uninstall")
                self.assertEqual(self.codes(other), set())  # the old folder is still in the policy
                self.move(agent)
                self.assertEqual(self.codes(other), {"assistant-other-home-unprotected"})
                self.assertEqual(self.strict(other).returncode, 1)
                self.new[agent].rename(self.old(agent))
                self.use(agent, self.old(agent))
                self.ok("install", "--agent", agent, "--with-guard")

    def test_a_missing_drive_is_named_before_any_step(self):
        self.move("hermes")
        self.refused("install", "--agent", "hermes", says="connect it first")
        self.use("hermes", self.hermes)
        self.refused("install", "--agent", "hermes", "--uninstall", says="connect it first")

    def test_another_spelling_of_the_same_folder_is_not_a_move(self):
        for agent in ("hermes", "openclaw"):
            other = self.old(agent).with_name(self.old(agent).name.upper())
            if not other.exists():
                self.skipTest("this file system tells upper and lower case apart")
            with self.subTest(agent=agent):
                self.use(agent, other)
                self.assertEqual(self.codes(agent), set())
                self.assertEqual(self.codes("openclaw" if agent == "hermes" else "hermes"), set())
                self.ok("install", "--agent", agent, "--with-guard")
                self.ok("install", "--agent", agent, "--uninstall")
                self.assertEqual(self.doctor(agent)["state"], "absent")
                self.use(agent, self.old(agent))
                self.ok("install", "--agent", agent, "--with-guard")

    def test_two_spellings_the_system_calls_one_folder_are_the_same(self):
        # Also on a file system that tells upper and lower case apart, where the test above is skipped.
        # The names differ in more than case, because Path on Windows already calls .hermes and .HERMES equal.
        one, two = Path("/home/user/.hermes"), Path("/home/user/HERMES~1")
        for same in (True, False):
            with self.subTest(same=same), mock.patch("os.path.samefile", return_value=same):
                self.assertIs(assistant_targets._same_folder(one, two), same)

    def test_a_deleted_folder_can_be_taken_out_of_the_record(self):
        shutil.rmtree(self.hermes)
        refused = self.refused("install", "--agent", "hermes", "--uninstall", says="create an empty folder")
        self.assertIn(str(self.hermes), refused.stderr)
        self.hermes.mkdir()
        self.ok("install", "--agent", "hermes", "--uninstall")
        self.assertEqual(self.doctor("hermes")["state"], "absent")

    def test_a_new_folder_at_the_old_place_is_moved_away_first(self):
        self.move("hermes")
        self.hermes.mkdir()
        refused = self.refused("install", "--agent", "hermes", "--with-guard", says="exists again")
        self.assertEqual(len(self.commands(refused.stderr)), 4)

    def test_the_commands_repeat_what_was_installed(self):
        self.ok("install", "--agent", "hermes", "--with-skills", "--profile", "software-dev")
        self.move("hermes")
        refused = self.refused("install", "--agent", "hermes", says="--with-skills")
        self.assertIn("--profile software-dev", refused.stderr)
        self.assertIn("--with-guard", refused.stderr)


class OpenClawTests(Fixture):
    def test_dry_run_writes_nothing_and_names_the_files(self):
        before = snapshot(self.base)
        result = self.openclaw("--with-skills", "--with-mcp", "context7", "--with-guard", "--dry-run")
        self.assertEqual(snapshot(self.base), before)
        for name in ("AGENTS.md", "openclaw.json", "openclaw-plugin"):
            self.assertIn(name, result.stdout)

    def test_install_writes_rules_skills_servers_and_guard(self):
        self.openclaw("--with-skills", "--with-mcp", "context7", "--with-guard")
        rules = (self.workspace / "AGENTS.md").read_text(encoding="utf-8")
        self.assertTrue(rules.startswith("# My assistant\nBe kind.\n"))
        self.assertIn(agentsmith.BEGIN, rules)
        self.assertTrue((self.workspace / "skills" / "verify" / "SKILL.md").is_file())
        data = json.loads(self.config.read_text(encoding="utf-8"))
        self.assertEqual(data["mcp"]["servers"]["context7"]["command"], "npx")
        self.assertNotIn("_use", data["mcp"]["servers"]["context7"])
        self.assertTrue(data["plugins"]["entries"][PLUGIN]["enabled"])
        self.assertNotIn("allow", data["plugins"], "a new allow list would switch off the person's other plugins")
        plugin = Path(data["plugins"]["load"]["paths"][0])
        self.assertEqual(json.loads((plugin / "openclaw.plugin.json").read_text(encoding="utf-8"))["id"], PLUGIN)
        self.assertTrue(plugin.is_relative_to(self.home / ".agentsmith" / "guard"))
        for key, value in CONFIG.items():
            self.assertEqual(data[key], value)
        for name in PERSONA:
            self.assertEqual((self.workspace / name).read_text(encoding="utf-8"), f"{name} is mine\n")

    def test_uninstall_restores_every_byte(self):
        self.config.write_bytes(json.dumps(CONFIG, separators=(",", ":")).encode())  # a layout AgentSmith never writes
        before = {**snapshot(self.state)}
        self.openclaw("--with-skills", "--with-mcp", "context7", "--with-guard")
        self.openclaw("--with-skills", "--with-mcp", "playwright", "--with-guard")  # a second run keeps the first baseline
        self.ok("install", "--agent", "openclaw", "--uninstall")
        self.assertEqual(snapshot(self.state), before)

    def test_uninstall_keeps_later_edits(self):
        self.openclaw("--with-skills", "--with-mcp", "context7", "--with-guard")
        rules = self.workspace / "AGENTS.md"
        rules.write_text(rules.read_text(encoding="utf-8") + "Later line.\n", encoding="utf-8")
        skill = self.workspace / "skills" / "verify" / "SKILL.md"
        skill.write_text(skill.read_text(encoding="utf-8") + "\nMine.\n", encoding="utf-8")
        data = json.loads(self.config.read_text(encoding="utf-8"))
        data["later"] = True
        data["mcp"]["servers"]["mine"] = {"command": "x"}
        self.write_config(data)
        self.ok("install", "--agent", "openclaw", "--uninstall")
        self.assertEqual(rules.read_text(encoding="utf-8"), "# My assistant\nBe kind.\nLater line.\n")
        self.assertTrue(skill.is_file())
        self.assertFalse((self.workspace / "skills" / "handoff").exists())
        after = json.loads(self.config.read_text(encoding="utf-8"))
        self.assertEqual(after, {**CONFIG, "mcp": {"servers": {"mine": {"command": "x"}}}, "later": True})

    def test_configs_that_cannot_be_edited_safely_are_left_alone_with_a_snippet(self):
        cases = {"comment": '{\n  // mine\n  "a": 1\n}\n', "trailing comma": '{"a": 1,}\n', "duplicate": '{"a": 1, "a": 2}',
                 "include": '{"plugins": {"$include": "./p.json"}}', "not an object": "[]", "nan": '{"a": NaN}'}
        for name, text in cases.items():
            with self.subTest(case=name):
                self.config.write_text(text, encoding="utf-8")
                result = self.run_core("install", "--agent", "openclaw", "--target", str(self.workspace),
                                       "--with-mcp", "context7", "--with-guard")
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertEqual(self.config.read_text(encoding="utf-8"), text)
                self.assertIn("context7", result.stdout)
                self.assertIn(PLUGIN, result.stdout)

    def test_an_unreadable_config_without_a_target_still_shows_the_text_to_add(self):
        self.config.write_text('{\n  // mine\n  "a": 1\n}\n', encoding="utf-8")
        result = self.refused("install", "--agent", "openclaw", "--with-mcp", "context7", "--with-guard", says="--target")
        self.assertIn('"context7"', result.stdout)
        self.assertIn(f'"{PLUGIN}"', result.stdout)
        self.assertNotIn(PLUGIN, self.refused("install", "--agent", "openclaw", says="--target").stdout)

    def test_a_foreign_server_and_a_switched_off_plugin_system_are_never_overridden(self):
        for change in ({"mcp": {"servers": {"context7": {"command": "mine"}}}}, {"plugins": {"enabled": False}},
                       {"plugins": {"deny": [PLUGIN]}}, {"plugins": []}):
            with self.subTest(change=change):
                self.write_config({**CONFIG, **change})
                before = self.config.read_bytes()
                result = self.run_core("install", "--agent", "openclaw", "--with-mcp", "context7", "--with-guard")
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertEqual(self.config.read_bytes(), before)

    def test_an_existing_allow_list_gets_the_plugin_and_loses_it_again(self):
        self.write_config({**CONFIG, "plugins": {"allow": ["codex"]}})
        self.openclaw("--with-guard")
        data = json.loads(self.config.read_text(encoding="utf-8"))
        self.assertEqual(data["plugins"]["allow"], ["codex", PLUGIN])
        self.write_config({**data, "later": 1})
        self.ok("install", "--agent", "openclaw", "--uninstall")
        self.assertEqual(json.loads(self.config.read_text(encoding="utf-8"))["plugins"], {"allow": ["codex"]})

    def test_without_guard_removes_only_the_guard(self):
        self.openclaw("--with-mcp", "context7", "--with-guard")
        self.ok("install", "--agent", "openclaw", "--without-guard")
        data = json.loads(self.config.read_text(encoding="utf-8"))
        self.assertIn("context7", data["mcp"]["servers"])
        self.assertNotIn(PLUGIN, json.dumps(data))
        self.assertIn(agentsmith.BEGIN, (self.workspace / "AGENTS.md").read_text(encoding="utf-8"))
        self.assertFalse((self.home / ".agentsmith" / "guard-policy-openclaw.json").exists())

    def test_the_workspace_comes_from_the_config(self):
        other = self.base / "elsewhere"
        other.mkdir()
        (other / "AGENTS.md").write_text("x\n", encoding="utf-8")
        self.write_config({"agents": {"defaults": {"workspace": str(other)}}})
        self.openclaw()
        self.assertIn(agentsmith.BEGIN, (other / "AGENTS.md").read_text(encoding="utf-8"))
        self.assertNotIn(agentsmith.BEGIN, (self.workspace / "AGENTS.md").read_text(encoding="utf-8"))

    def test_a_workspace_openclaw_never_set_up_is_refused(self):
        empty = self.base / "empty"
        empty.mkdir()
        self.refused("install", "--agent", "openclaw", "--target", str(empty), says="set up")

    def test_a_foreign_skill_is_kept(self):
        mine = self.workspace / "skills" / "verify"
        mine.mkdir(parents=True)
        (mine / "SKILL.md").write_text("mine", encoding="utf-8")
        result = self.openclaw("--with-skills")
        self.assertIn("verify", result.stdout + result.stderr)
        self.assertEqual((mine / "SKILL.md").read_text(encoding="utf-8"), "mine")
        self.ok("install", "--agent", "openclaw", "--uninstall")
        self.assertEqual((mine / "SKILL.md").read_text(encoding="utf-8"), "mine")

    @unittest.skipIf(os.name == "nt", "file modes and links need POSIX here")
    def test_links_are_refused_and_backups_are_private(self):
        outside = self.base / "outside.md"
        outside.write_text("secret\n", encoding="utf-8")
        rules = self.workspace / "AGENTS.md"
        rules.unlink()
        rules.symlink_to(outside)
        self.refused("install", "--agent", "openclaw", says="link")
        rules.unlink()
        rules.write_text("x\n", encoding="utf-8")
        (self.workspace / "skills").symlink_to(self.base)
        self.refused("install", "--agent", "openclaw", "--with-skills", says="link")
        (self.workspace / "skills").unlink()
        self.config.chmod(0o644)
        self.openclaw("--with-guard")
        self.assertEqual(stat.S_IMODE(self.config.stat().st_mode), 0o644)
        backups = self.home / ".agentsmith" / "assistant-backups"
        self.assertEqual(stat.S_IMODE(backups.stat().st_mode), 0o700)
        kept = [path for path in backups.rglob("*") if path.is_file()]
        self.assertTrue(kept)
        self.assertEqual({stat.S_IMODE(path.stat().st_mode) for path in kept}, {0o600})


class HermesTests(Fixture):
    def test_the_block_is_appended_and_every_byte_comes_back(self):
        before, project = snapshot(self.hermes), snapshot(self.project)
        self.ok("install", "--agent", "hermes", "--with-skills", "--with-mcp", "context7", "--with-guard")
        text = self.yaml.read_text(encoding="utf-8")
        self.assertTrue(text.startswith(HERMES_CONFIG))
        self.assertIn('"context7": {"command": "npx"', text)
        self.assertIn(f'- "{PLUGIN}"', text)
        self.assertTrue((self.hermes / "skills" / "verify" / "SKILL.md").is_file())
        self.assertTrue((self.hermes / "plugins" / PLUGIN / "plugin.yaml").is_file())
        rules = (self.project / "AGENTS.md").read_bytes()
        self.assertTrue(rules.startswith(b"# Project\r\nKeep CRLF.\r\n"))
        self.assertNotIn(b"\n", rules.replace(b"\r\n", b""))
        self.assertEqual((self.hermes / "SOUL.md").read_text(encoding="utf-8"), "soul\n")
        cache = self.hermes / "plugins" / PLUGIN / "__pycache__"  # Hermes compiles the plugin when it loads it
        cache.mkdir()
        (cache / "__init__.cpython-314.pyc").write_bytes(b"x")
        self.ok("install", "--agent", "hermes", "--uninstall")
        self.assertEqual(snapshot(self.hermes), before)
        self.assertEqual(snapshot(self.project), project)

    def test_a_config_the_block_does_not_fit_is_left_alone_with_a_snippet(self):
        cases = {"plugins": "plugins:\n  enabled: []\n", "servers": "mcp_servers: {}\n", "tab": "a:\n\tb: 1\n",
                 "document marker": "---\na: 1\n", "flow root": "{a: 1}\n", "quoted key": '"plugins": {}\n',
                 "indented root": "  a: 1\n", "merge": "a: &x {}\n<<: *x\n", "end marker": "a: 1\n...\n",
                 "root list": "- a\n", "byte order mark": chr(0xFEFF) + "a: 1\n", "separator": "a: b" + chr(0x2028) + "c\n"}
        for name, text in cases.items():
            with self.subTest(case=name):
                self.yaml.write_text(text, encoding="utf-8")
                result = self.run_core("install", "--agent", "hermes", "--with-mcp", "context7", "--with-guard")
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertEqual(self.yaml.read_text(encoding="utf-8"), text)
                self.assertIn("mcp_servers:", result.stdout)
                self.assertIn(f"hermes plugins enable {PLUGIN}", result.stdout)

    def test_other_installed_plugins_leave_enabling_to_the_person(self):
        """Hermes switches on installed plugins once while plugins.enabled is absent; a list with only
        ours would switch the others off."""
        other = self.hermes / "plugins" / "weather"
        other.mkdir(parents=True)
        (other / "plugin.yaml").write_text("name: weather\n", encoding="utf-8")
        result = self.run_core("install", "--agent", "hermes", "--with-guard")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(self.yaml.read_text(encoding="utf-8"), HERMES_CONFIG)

    def test_uninstall_leaves_an_edited_block_and_says_so(self):
        self.ok("install", "--agent", "hermes", "--with-guard")
        text = self.yaml.read_text(encoding="utf-8").replace(f'- "{PLUGIN}"', f'- "{PLUGIN}"\n    - other')
        self.yaml.write_text(text, encoding="utf-8")
        result = self.run_core("install", "--agent", "hermes", "--uninstall")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(self.yaml.read_text(encoding="utf-8"), text)
        self.assertIn(f"Delete the line \"- {PLUGIN}\"", result.stdout)
        self.assertFalse((self.hermes / "plugins" / PLUGIN).exists())

    def test_uninstall_takes_an_intact_block_out_of_an_edited_file(self):
        self.ok("install", "--agent", "hermes", "--with-guard")
        self.yaml.write_text(self.yaml.read_text(encoding="utf-8") + "later: 1\n", encoding="utf-8")
        self.ok("install", "--agent", "hermes", "--uninstall")
        self.assertEqual(self.yaml.read_text(encoding="utf-8"), HERMES_CONFIG + "later: 1\n")

    def test_two_projects_share_one_guard_until_the_last_leaves(self):
        second = self.base / "second"
        second.mkdir()
        self.ok("install", "--agent", "hermes", "--with-guard")
        self.ok("install", "--agent", "hermes", "--target", str(second))
        self.ok("install", "--agent", "hermes", "--uninstall", "--target", str(self.project))
        self.assertNotIn(agentsmith.BEGIN, (self.project / "AGENTS.md").read_text(encoding="utf-8"))
        self.assertTrue((self.hermes / "plugins" / PLUGIN / "plugin.yaml").is_file())
        self.ok("install", "--agent", "hermes", "--uninstall", "--target", str(second))
        self.assertFalse((second / "AGENTS.md").exists())
        self.assertFalse((self.hermes / "plugins").exists())

    def test_rules_a_project_install_wrote_are_left_to_it(self):
        self.ok("install", "--agent", "codex", "--profile", "software-dev", "--assemble-only", "--target", str(self.project))
        before = (self.project / "AGENTS.md").read_bytes()
        self.ok("install", "--agent", "hermes")
        self.ok("install", "--agent", "hermes", "--uninstall")
        self.assertEqual((self.project / "AGENTS.md").read_bytes(), before)


    def test_no_rule_text_trips_the_filter_that_makes_hermes_drop_the_file(self):
        """Hermes v1.1.1 replaces a whole AGENTS.md when an HTML comment in it names, say, "system"."""
        for profile in [item["name"] for item in agentsmith.profile_catalog()]:
            with self.subTest(profile=profile):
                folder = self.base / f"project-{profile}"
                folder.mkdir()
                self.ok("install", "--agent", "hermes", "--profile", profile, "--target", str(folder))
                text = (folder / "AGENTS.md").read_text(encoding="utf-8")
                self.assertIsNone(assistant_targets.HERMES_DROPS.search(text))
                self.assertEqual(text.count("<!--"), 3, "a source comment of core/ or profiles/ came along")
        self.assertNotIn("assistant-rules-blocked", self.codes("hermes"))

    def test_no_project_install_trips_that_filter(self):
        """Hermes also reads the AGENTS.md that an install for coding agents wrote."""
        for profile in [item["name"] for item in agentsmith.profile_catalog()]:
            for tier in ("lean", "guided"):
                with self.subTest(profile=profile, tier=tier):
                    folder = self.base / f"{profile}-{tier}"
                    folder.mkdir()
                    self.ok("install", "--agent", "codex", "--assemble-only", "--profile", profile, "--tier", tier,
                            "--target", str(folder))
                    text = (folder / "AGENTS.md").read_text(encoding="utf-8")
                    self.assertIn(agentsmith.BEGIN, text)
                    self.assertIsNone(assistant_targets.HERMES_DROPS.search(text))

    def test_doctor_names_a_rules_file_that_hermes_drops(self):
        rules = self.project / "AGENTS.md"
        rules.write_text("<!-- notes on the system -->\n", encoding="utf-8")
        result = self.ok("install", "--agent", "hermes")
        self.assertIn("Hermes drops", result.stdout + result.stderr)
        self.assertIn("assistant-rules-blocked", self.codes("hermes"))

    def test_uninstall_names_a_plugin_that_was_enabled_by_hand(self):
        self.yaml.write_text(f"plugins:\n  enabled:\n    - {PLUGIN}\n", encoding="utf-8")
        self.ok("install", "--agent", "hermes", "--with-guard")
        result = self.run_core("install", "--agent", "hermes", "--uninstall")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(f"Delete the line \"- {PLUGIN}\"", result.stdout)
        self.assertNotIn("Run: hermes plugins disable", result.stdout)  # fails once the plugin is gone


class SafetyTests(Fixture):
    def host(self):
        with mock.patch.dict(os.environ, self.env, clear=True):
            return agentsmith.assistant_host(None)

    def test_a_skill_with_a_gating_finding_stops_the_install(self):
        """Invisible Unicode in skill text could steer the assistant without the person seeing it."""
        bad = self.base / "skills" / "bad-skill"
        bad.mkdir(parents=True)
        (bad / "SKILL.md").write_text("---\nname: bad-skill\ndescription: Use when x.\n---\n# Bad\nRun" + chr(0xE0041)
                                      + chr(0x200B) + " it.\n", encoding="utf-8")
        host = self.host()._replace(skills=bad.parent)
        with self.assertRaisesRegex(assistant_targets.AssistantError, "bad-skill"):
            assistant_targets.plan_skills(host, self.workspace / "skills", {})
        self.assertFalse((self.workspace / "skills").exists())

    def test_a_file_that_changes_during_the_run_is_not_overwritten(self):
        path = self.workspace / "AGENTS.md"
        change = assistant_targets.Change(path, b"what was read before\n", b"new\n", "rules")
        with mock.patch.dict(os.environ, self.env, clear=True), agentsmith.contained_writes([self.home]):
            with self.assertRaisesRegex(assistant_targets.AssistantError, "nothing was written"):
                assistant_targets.apply(self.host(), [change])
        self.assertEqual(path.read_text(encoding="utf-8"), "# My assistant\nBe kind.\n")

    def test_a_file_that_changes_between_two_writes_is_not_overwritten(self):
        first, second = self.workspace / "one.md", self.workspace / "AGENTS.md"
        host = self.host()

        def write(path, data, mode):
            host.write_bytes(path, data, mode)
            if path == first:
                second.write_text("the person's edit\n", encoding="utf-8")

        changes = [assistant_targets.Change(first, None, b"x\n", "rules"),
                   assistant_targets.Change(second, second.read_bytes(), b"new\n", "rules")]
        with mock.patch.dict(os.environ, self.env, clear=True), agentsmith.contained_writes([self.home, self.workspace]):
            with self.assertRaisesRegex(assistant_targets.AssistantError, "the run was undone"):
                assistant_targets.apply(host._replace(write_bytes=write), changes)
        self.assertEqual(second.read_text(encoding="utf-8"), "the person's edit\n")
        self.assertFalse(first.exists())

    def test_a_persona_file_is_never_written(self):
        for name in PERSONA:
            change = assistant_targets.Change(self.workspace / name, None, b"x", "rules")
            with self.subTest(name=name), self.assertRaisesRegex(assistant_targets.AssistantError, "never writes"):
                assistant_targets.apply(self.host(), [change])

    def test_an_uninstall_leaves_no_copy_of_the_configuration(self):
        self.openclaw("--with-guard")
        self.openclaw("--with-mcp", "context7")  # rewrites AgentSmith's own output, which holds the same secrets
        self.ok("install", "--agent", "openclaw", "--uninstall")
        folder = self.home / ".agentsmith" / "assistant-backups"
        self.assertEqual([path.name for path in folder.iterdir()], [])

    def test_a_failed_write_puts_the_earlier_ones_back(self):
        first, second = self.workspace / "AGENTS.md", self.workspace / "new.md"
        old = first.read_bytes()
        changes = [assistant_targets.Change(first, old, b"new\n", "rules"),
                   assistant_targets.Change(second, None, b"x\n", "rules")]
        host = self.host()

        def write(path, data, mode):
            if path == second:
                raise OSError("disk full")
            path.write_bytes(data)
        with self.assertRaises(OSError):
            assistant_targets.apply(host._replace(write_bytes=write), changes)
        self.assertEqual(first.read_bytes(), old)
        self.assertFalse(second.exists())

    def test_a_record_that_points_elsewhere_removes_nothing_there(self):
        self.openclaw("--with-guard")
        victim = self.base / "victim.txt"
        victim.write_text("keep", encoding="utf-8")
        record = self.home / ".agentsmith" / "assistants.json"
        data = json.loads(record.read_text(encoding="utf-8"))
        data["assistants"]["openclaw"]["files"][str(victim)] = {
            "kind": "plugin", "target": None, "before": None, "after": sha256(b"keep"), "backup": None}
        record.write_text(json.dumps(data), encoding="utf-8")
        result = self.run_core("install", "--agent", "openclaw", "--uninstall")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(victim.read_text(encoding="utf-8"), "keep")
        self.assertIn("never writes", result.stdout + result.stderr)


class OwnershipTests(Fixture):
    """What an install or uninstall may take away: only what AgentSmith wrote, and never the way back."""

    def host(self, **changes):
        flags = argparse.ArgumentParser()
        agentsmith.add_common_install_flags(flags)
        with mock.patch.dict(os.environ, self.env, clear=True):
            return agentsmith.assistant_host(flags.parse_args([]))._replace(env=self.env, **changes)

    def install(self, host, agent="openclaw", **options):
        options = {"target": None if agent == "openclaw" else str(self.project), "profiles": [], "with_skills": False,
                   "mcp": [], "with_guard": False, "dry_run": False, **options}
        with mock.patch.dict(os.environ, self.env, clear=True), contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()):
            return assistant_targets.install(host, agent, **options)

    def uninstall(self, host, agent="openclaw", guard_only=False):
        with mock.patch.dict(os.environ, self.env, clear=True), contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()):
            return assistant_targets.uninstall(host, agent, target=None, guard_only=guard_only, dry_run=False)

    @property
    def backups(self):
        folder = self.home / ".agentsmith" / "assistant-backups"
        return sorted(folder.iterdir()) if folder.is_dir() else []

    def without_lock(self):
        return {name: value for name, value in snapshot(self.base).items() if not name.endswith("assistants.lock")}

    def test_a_record_that_cannot_be_written_undoes_the_run(self):
        host = self.host()

        def write(path, data, mode):
            if path.name == "assistants.json":
                raise OSError("disk full")
            host.write_bytes(path, data, mode)
        broken = host._replace(write_bytes=write)
        before = {**snapshot(self.state)}
        with self.assertRaises(OSError):
            self.install(broken, with_guard=True)
        self.assertEqual(snapshot(self.state), before)
        self.install(host, with_guard=True, mcp=["context7"])
        before = self.without_lock()
        with self.assertRaises(OSError):
            self.uninstall(broken)
        self.assertEqual(self.without_lock(), before)
        self.uninstall(host)

    def test_a_run_that_overlaps_another_loses_no_record(self):
        host = self.host()
        other = []

        def write(path, data, mode):
            if not other:  # the second run starts after the first has read the record
                other.append(subprocess.Popen([sys.executable, str(CORE), "install", "--agent", "hermes"], cwd=self.project,
                                              env=self.env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT))
                with contextlib.suppress(subprocess.TimeoutExpired):
                    other[0].wait(3)
            host.write_bytes(path, data, mode)
        self.install(host._replace(write_bytes=write))
        output, _ = other[0].communicate(timeout=60)
        self.assertEqual(other[0].returncode, 0, output)
        record = json.loads((self.home / ".agentsmith" / "assistants.json").read_text(encoding="utf-8"))
        self.assertEqual(set(record["assistants"]), {"openclaw", "hermes"})

    def test_undoing_a_run_keeps_an_edit_made_meanwhile_and_leaves_no_copy(self):
        first, second = self.workspace / "AGENTS.md", self.workspace / "new.md"
        changes = [assistant_targets.Change(self.config, self.config.read_bytes(), b"{}\n", "config"),
                   assistant_targets.Change(first, first.read_bytes(), b"new\n", "rules"),
                   assistant_targets.Change(second, None, b"x\n", "rules")]
        host, old = self.host(), self.config.read_bytes()
        for edit in (False, True):
            def write(path, data, mode):
                if path == second:
                    if edit:
                        first.write_bytes(b"the person's edit\n")
                    raise OSError("disk full")
                host.write_bytes(path, data, mode)
            with self.subTest(edit=edit), mock.patch.dict(os.environ, self.env, clear=True), \
                    agentsmith.contained_writes([self.home]):
                changes[1] = changes[1]._replace(before=first.read_bytes())
                with self.assertRaises((OSError, assistant_targets.AssistantError)):
                    assistant_targets.apply(host._replace(write_bytes=write), changes)
                self.assertEqual(self.config.read_bytes(), old)
                self.assertFalse(second.exists())
                if edit:
                    self.assertEqual(first.read_bytes(), b"the person's edit\n")
                    self.assertEqual([path.read_bytes() for path in self.backups], [changes[1].before])
                else:
                    self.assertEqual(self.backups, [], "a copy of the gateway token stayed behind")

    def test_a_plugin_file_agentsmith_did_not_write_is_never_replaced_or_deleted(self):
        mine = self.hermes / "plugins" / PLUGIN / "__init__.py"
        mine.parent.mkdir(parents=True)
        mine.write_text("# my own plugin\n", encoding="utf-8")
        self.refused("install", "--agent", "hermes", "--with-guard", says="did not write")

    def test_an_edited_plugin_file_is_repaired_and_the_edit_is_kept_as_a_backup(self):
        self.ok("install", "--agent", "hermes", "--with-guard")
        plugin = self.hermes / "plugins" / PLUGIN / "__init__.py"
        written = plugin.read_bytes()
        plugin.write_bytes(b"# my edit\n")
        self.ok("install", "--agent", "hermes", "--with-guard")
        self.assertEqual(plugin.read_bytes(), written)
        self.assertIn(b"# my edit\n", [path.read_bytes() for path in self.backups])

    def test_removing_one_project_keeps_the_backup_of_another(self):
        second = self.base / "second"
        second.mkdir()
        rules = (self.project / "AGENTS.md").read_bytes()
        (second / "AGENTS.md").write_bytes(rules)
        self.ok("install", "--agent", "hermes")
        self.ok("install", "--agent", "hermes", "--target", str(second))
        self.ok("install", "--agent", "hermes", "--uninstall", "--target", str(self.project))
        self.assertEqual([path.read_bytes() for path in self.backups], [rules])
        self.ok("install", "--agent", "hermes", "--uninstall", "--target", str(second))
        self.assertEqual((second / "AGENTS.md").read_bytes(), rules)
        self.assertEqual(self.backups, [])

    def test_two_assistants_in_one_folder_keep_their_rules_until_the_last_leaves(self):
        rules = self.workspace / "AGENTS.md"
        original = rules.read_bytes()
        folder = ("--target", str(self.workspace))
        for first, second in (("openclaw", "hermes"), ("hermes", "openclaw")):
            for profile in ("general-admin", "software-dev"):  # the second install changes the block, or not
                for leaves in (first, second):
                    with self.subTest(first=first, profile=profile, leaves=leaves):
                        stays = second if leaves == first else first
                        self.ok("install", "--agent", first, "--profile", "general-admin", *folder)
                        self.ok("install", "--agent", second, "--profile", profile, *folder)
                        self.ok("install", "--agent", leaves, "--uninstall")
                        self.assertIn(agentsmith.BEGIN.encode(), rules.read_bytes())
                        self.assertEqual(self.doctor(stays)["warnings"], [])
                        self.ok("install", "--agent", stays, "--uninstall")
                        self.assertEqual(rules.read_bytes(), original)
                        self.assertEqual(self.backups, [])

    def test_plugin_settings_and_a_load_path_of_the_person_survive(self):
        plugin = str(self.home / ".agentsmith" / "guard" / "openclaw-plugin")
        self.write_config({**CONFIG, "plugins": {"load": {"paths": [plugin, "/mine"]}}})
        self.openclaw("--with-guard")
        data = json.loads(self.config.read_text(encoding="utf-8"))
        data["plugins"]["entries"][PLUGIN]["config"] = {"note": "mine"}
        self.write_config(data)
        self.openclaw("--with-guard")
        data = json.loads(self.config.read_text(encoding="utf-8"))
        self.assertEqual(data["plugins"]["entries"][PLUGIN], {"enabled": True, "config": {"note": "mine"}})
        self.ok("install", "--agent", "openclaw", "--uninstall")
        data = json.loads(self.config.read_text(encoding="utf-8"))
        self.assertEqual(data["plugins"], {"load": {"paths": [plugin, "/mine"]}})

    @unittest.skipIf(os.name == "nt", "links need POSIX here")
    def test_the_bytecode_clean_up_stays_inside_the_home(self):
        self.ok("install", "--agent", "hermes", "--with-guard")
        outside = self.base / "elsewhere" / "__pycache__"
        outside.mkdir(parents=True)
        victim = outside / "__init__.cpython-314.pyc"
        victim.write_bytes(b"mine")
        plugin = self.hermes / "plugins" / PLUGIN
        shutil.rmtree(plugin)
        plugin.symlink_to(outside.parent, target_is_directory=True)
        self.run_core("install", "--agent", "hermes", "--without-guard")
        self.assertTrue(victim.is_file())

    def test_a_comment_that_hermes_drops_is_named_by_line_not_by_text(self):
        value = "hunter" + "2" * 8
        (self.project / "AGENTS.md").write_text(f"# Mine\n\n<!-- secret: {value} -->\n", encoding="utf-8")
        result = self.ok("install", "--agent", "hermes")
        report = self.run_core("doctor", "--agent", "hermes")
        for output in (result.stdout + result.stderr, report.stdout + report.stderr):
            self.assertNotIn(value, output)
            self.assertIn("line 3", output)

    def test_a_lost_end_marker_stops_an_uninstall_and_doctor_names_it(self):
        self.openclaw("--with-guard")
        rules = self.workspace / "AGENTS.md"
        rules.write_text(rules.read_text(encoding="utf-8").replace(agentsmith.END, "") + "Mine.\n", encoding="utf-8")
        self.assertIn("assistant-rules-damaged", self.codes("openclaw"))
        self.refused("install", "--agent", "openclaw", "--uninstall", says=str(rules))

    def test_removing_only_the_guard_keeps_the_ownership_of_servers(self):
        self.openclaw("--with-mcp", "context7", "--with-guard")
        text = self.config.read_text(encoding="utf-8")
        self.config.write_text("// a comment\n" + text, encoding="utf-8")
        self.refused("install", "--agent", "openclaw", "--without-guard", says=str(self.config))
        data = json.loads(text)
        data.pop("plugins")  # by hand, as the message says
        self.config.write_text("// a comment\n" + json.dumps(data, ensure_ascii=False), encoding="utf-8")
        self.ok("install", "--agent", "openclaw", "--without-guard")
        self.write_config(data)
        self.ok("install", "--agent", "openclaw", "--uninstall")
        self.assertEqual(json.loads(self.config.read_text(encoding="utf-8")), CONFIG)

    def test_hermes_servers_stay_recorded_when_the_guard_leaves_an_edited_file(self):
        self.ok("install", "--agent", "hermes", "--with-mcp", "context7", "--with-guard")
        text = self.yaml.read_text(encoding="utf-8")
        self.yaml.write_text(text.replace(f'- "{PLUGIN}"', f'- "{PLUGIN}"\n    - other'), encoding="utf-8")
        self.assertEqual(self.run_core("install", "--agent", "hermes", "--without-guard").returncode, 1)
        self.assertEqual(self.doctor("hermes")["mcp"], ["context7"])

    def test_the_json_layout_survives_edits_and_repeated_installs(self):
        layouts = {"compact": json.dumps(CONFIG, separators=(",", ":"), ensure_ascii=False), "four spaces": json.dumps(CONFIG, indent=4),
                   "by hand": '{ "note" : "Zürich",\n\n "ratio": 1.0 }\n'}
        for name, text in layouts.items():
            for middle in ("nothing", "same data written again", "guard removed and added"):
                with self.subTest(layout=name, middle=middle):
                    self.config.write_text(text, encoding="utf-8", newline="")
                    self.openclaw("--with-guard")
                    if middle == "same data written again":
                        self.write_config(json.loads(self.config.read_text(encoding="utf-8")))
                    elif middle != "nothing":
                        self.ok("install", "--agent", "openclaw", "--without-guard")
                    self.openclaw("--with-guard", "--with-mcp", "context7")
                    self.ok("install", "--agent", "openclaw", "--uninstall")
                    self.assertEqual(self.config.read_text(encoding="utf-8"), text)

    def test_an_edited_compact_file_stays_compact(self):
        self.config.write_text(json.dumps(CONFIG, separators=(",", ":"), ensure_ascii=False), encoding="utf-8")
        self.openclaw("--with-guard")
        data = {**json.loads(self.config.read_text(encoding="utf-8")), "later": True}
        self.config.write_text(json.dumps(data, separators=(",", ":"), ensure_ascii=False), encoding="utf-8")
        self.ok("install", "--agent", "openclaw", "--uninstall")
        self.assertEqual(self.config.read_text(encoding="utf-8"),
                         json.dumps({**CONFIG, "later": True}, separators=(",", ":"), ensure_ascii=False))

    def test_a_policy_that_was_there_before_comes_back(self):
        policy = self.home / ".agentsmith" / "guard-policy-openclaw.json"
        policy.parent.mkdir()
        text = '{"schema_version": 1, "rules": {"outside-write": "off", "destructive-git": "ask"}}\n'
        for option in ("--uninstall", "--without-guard"):
            with self.subTest(option=option):
                policy.write_text(text, encoding="utf-8")
                self.openclaw("--with-guard")
                self.assertIn("protected_paths", policy.read_text(encoding="utf-8"))
                self.ok("install", "--agent", "openclaw", option)
                self.assertEqual(policy.read_text(encoding="utf-8"), text)

    def test_a_read_only_configuration_is_not_changed_by_an_uninstall(self):
        self.openclaw("--with-guard")
        before = self.config.read_bytes()
        for name in ("OPENCLAW_CONFIG_READONLY", "OPENCLAW_NIX_MODE"):
            with self.subTest(name=name), mock.patch.dict(self.env, {name: "1"}):
                self.refused("install", "--agent", "openclaw", "--uninstall", "--dry-run", says=name)
        self.env["OPENCLAW_CONFIG_READONLY"] = "1"
        self.refused("install", "--agent", "openclaw", "--uninstall", says="OPENCLAW_CONFIG_READONLY")
        self.assertEqual(self.config.read_bytes(), before)

    def test_doctor_never_calls_a_guard_active_without_each_plugin_file(self):
        for agent, extra in (("openclaw", ()), ("hermes", ())):
            self.ok("install", "--agent", agent, "--with-guard", *extra)
            folder = (self.home / ".agentsmith" / "guard" / "openclaw-plugin" if agent == "openclaw"
                      else self.hermes / "plugins" / PLUGIN)
            record = self.home / ".agentsmith" / "assistants.json"
            saved = record.read_bytes()
            for path in sorted(folder.iterdir()):
                for recorded in (True, False):
                    with self.subTest(file=path.name, recorded=recorded):
                        data = path.read_bytes()
                        path.unlink()
                        if not recorded:
                            content = json.loads(saved)
                            content["assistants"][agent]["files"].pop(str(path))
                            record.write_text(json.dumps(content), encoding="utf-8")
                        report = self.doctor(agent)
                        path.write_bytes(data)
                        record.write_bytes(saved)
                        self.assertEqual(report["guard"]["state"], "broken")
                        self.assertIn("assistant-plugin-missing", {item["code"] for item in report["warnings"]})

    def test_doctor_repairs_name_the_recorded_folder(self):
        for agent in ("openclaw", "hermes"):
            folder = self.workspace if agent == "openclaw" else self.project
            self.ok("install", "--agent", agent, "--with-guard", "--with-skills", "--with-mcp", "context7",
                    "--target", str(folder))
            record = json.loads((self.home / ".agentsmith" / "assistants.json").read_text(encoding="utf-8"))
            files = record["assistants"][agent]["files"]
            Path(next(name for name, item in files.items() if item["kind"] == "plugin")).unlink()
            Path(next(name for name, item in files.items() if item["kind"] == "skill")).unlink()
            (folder / "AGENTS.md").unlink()
            if agent == "openclaw":
                data = json.loads(self.config.read_text(encoding="utf-8"))
                data["mcp"]["servers"].pop("context7")
                self.config.write_text(json.dumps(data), encoding="utf-8")
            runs = [item["recommendation"] for item in self.doctor(agent)["warnings"]
                    if item["recommendation"].startswith("Run: agentsmith")]
            self.assertGreaterEqual(len(runs), 4 if agent == "openclaw" else 3)
            for line in runs:
                with self.subTest(agent=agent, line=line):
                    words = shlex.split(line) if os.name != "nt" else [part.strip() for part in line.split('"')]
                    self.assertIn(str(folder), words)

    def test_uninstall_stops_when_openclaw_json_cannot_be_edited(self):
        for option in ("--uninstall", "--without-guard"):
            with self.subTest(option=option):
                self.ok("install", "--agent", "openclaw", "--with-guard")
                text = self.config.read_text(encoding="utf-8")
                self.config.write_text("// mine\n" + text, encoding="utf-8")
                self.assertIn("Nothing was removed", self.refused(
                    "install", "--agent", "openclaw", option, says=str(self.config)).stderr)
                self.config.write_text("// mine\n{}\n", encoding="utf-8")  # the person took the entries out
                self.ok("install", "--agent", "openclaw", option)
                self.assertFalse((self.home / ".agentsmith" / "guard" / "openclaw-plugin").exists())
                self.write_config(CONFIG)
                self.ok("install", "--agent", "openclaw", "--with-guard")
                self.ok("install", "--agent", "openclaw", "--uninstall")

    def test_uninstall_stops_when_the_plugin_was_added_by_hand(self):
        self.config.write_text("// mine\n{}\n", encoding="utf-8")
        result = self.run_core("install", "--agent", "openclaw", "--with-guard", "--target", str(self.workspace))
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.write_config(json.loads(result.stdout[result.stdout.index("restart OpenClaw:") + 17:].rsplit("}", 1)[0] + "}"))
        self.refused("install", "--agent", "openclaw", "--uninstall", says="still loads the plugin")

    @unittest.skipIf(os.name == "nt" or not hasattr(os, "geteuid") or os.geteuid() == 0, "needs folder permissions")
    def test_an_install_that_cannot_write_the_configuration_leaves_no_copy(self):
        before = snapshot(self.config.parent)
        self.config.parent.chmod(0o500)
        try:
            result = self.run_core("install", "--agent", "openclaw", "--with-guard", "--with-skills")
        finally:
            self.config.parent.chmod(0o700)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertEqual(snapshot(self.config.parent), before)
        backups = self.home / ".agentsmith" / "assistant-backups"
        self.assertEqual(list(backups.iterdir()) if backups.is_dir() else [], [])

    def test_the_install_says_that_writes_are_not_limited(self):
        for agent in ("openclaw", "hermes"):
            result = self.ok("install", "--agent", agent, "--with-guard")
            self.assertIn("does not limit where", result.stdout)

    def test_nothing_is_installed_when_the_second_assistant_cannot_be(self):
        self.yaml.unlink()
        self.hermes.joinpath("SOUL.md").unlink()
        self.hermes.rmdir()
        self.refused("install", "--agent", "assistant", "--with-guard", says=".hermes")


class PluginTests(Fixture):
    """The written plugins, with the real guard process behind them."""

    def hermes_plugin(self):
        self.ok("install", "--agent", "hermes", "--with-guard")
        spec = importlib.util.spec_from_file_location("agentsmith_guard_plugin",
                                                      self.hermes / "plugins" / PLUGIN / "__init__.py")
        module = importlib.util.module_from_spec(spec)
        with mock.patch.object(sys, "dont_write_bytecode", True):
            spec.loader.exec_module(module)
        return module

    def hermes_call(self, module, tool="terminal", folder="", **args):
        """folder: where Hermes says an earlier command left the task; None: it does not say."""
        hooks = {}
        paths = types.ModuleType("tools.file_tools_paths")
        if folder is not None:
            paths._authoritative_workspace_root = lambda task_id: str(folder) if task_id == "t" else "/other-task"

        class Context:
            def register_hook(self, name, callback):
                hooks[name] = callback
        module.register(Context())
        self.assertEqual(list(hooks), ["pre_tool_call"])
        with mock.patch.dict(os.environ, self.env, clear=True), mock.patch.dict(
                sys.modules, {"tools": types.ModuleType("tools"), "tools.file_tools_paths": paths}):
            return hooks["pre_tool_call"](tool_name=tool, args=args, task_id="t", session_id="s", new_field=1)

    def test_hermes_blocks_a_denied_call_and_allows_a_normal_one(self):
        module = self.hermes_plugin()
        blocked = self.hermes_call(module, command="git reset --hard")
        self.assertEqual(blocked["action"], "block")
        self.assertIn("destructive-git", blocked["message"])
        self.assertIsNone(self.hermes_call(module, command="git status"))
        for path in (self.yaml, self.hermes / "plugins" / PLUGIN / "__init__.py", self.hermes / ".env",
                     self.home / ".agentsmith" / "guard-policy-hermes.json"):
            with self.subTest(path=path):
                self.assertEqual(self.hermes_call(module, "write_file", path=str(path), content="x")["action"], "block")

    def test_hermes_relative_paths_follow_an_earlier_cd(self):
        module = self.hermes_plugin()
        plugin = self.hermes / "plugins" / PLUGIN
        for tool, args in (("write_file", {"path": "plugin.yaml", "content": "x"}), ("terminal", {"command": "rm plugin.yaml"}),
                           ("patch", {"path": "plugin.yaml", "old_string": "a", "new_string": "b"})):
            with self.subTest(tool=tool):
                self.assertEqual((self.hermes_call(module, tool, folder=plugin, **args) or {}).get("action"), "block")
                self.assertIsNone(self.hermes_call(module, tool, folder=self.project, **args))
                unknown = self.hermes_call(module, tool, folder=None, **args)
                self.assertIn("use an absolute path" if tool != "terminal" else "absolute workdir", unknown["message"])
        self.assertIn("secret-exposure", (self.hermes_call(module, "read_file", folder=self.hermes, path="config.yaml")
                                          or {}).get("message", ""))

    def test_nobody_moves_or_deletes_the_folder_of_an_assistant(self):
        module = self.hermes_plugin()
        for command in ("rm -rf ~/.hermes", f"rm -rf '{self.hermes}'", "mv ~/.hermes ~/old", "rm -rf ~/.hermes/plugins",
                        "rm -rf ~/.hermes/*", "find ~/.hermes -type f -exec rm {} +", "find ~/.hermes -delete",
                        "python3 -c \"import os, shutil; shutil.rmtree(os.path.expanduser('~/.hermes'))\"",
                        "cd ~ && rm -r .hermes/", "cd ~ && find .hermes -delete", "cd ~/.hermes && find . -delete",
                        "(cd ~ && find .hermes -type f -exec rm {} +)", "P=~/.hermes; find $P -delete",
                        "cd ~/.hermes/plugins && find agentsmith-guard -delete",
                        "cd ~ && python3 -c \"import shutil; shutil.rmtree('.hermes')\""):
            with self.subTest(command=command):
                self.assertIn("guard-integrity", (self.hermes_call(module, command=command) or {}).get("message", ""))
        self.assertIsNone(self.hermes_call(module, command="ls ~/.hermes"))
        for command in ("cd ~/.hermes && ls", "cd ~/.hermes/memories && find . -name '*.tmp' -delete",
                        "cd ~ && python3 -c \"import shutil; shutil.rmtree('build')\""):
            with self.subTest(allowed=command):
                self.assertIsNone(self.hermes_call(module, command=command))
        self.assertIsNone(self.hermes_call(module, command="touch ~/.hermes/memories/a.md"))

    def test_the_guard_logs_its_decisions(self):
        module = self.hermes_plugin()
        self.hermes_call(module, command="git reset --hard")
        logs = [path.read_text(encoding="utf-8") for path in (self.home / ".agentsmith" / "logs").glob("*.jsonl")]
        self.assertEqual(len(logs), 1)
        self.assertIn("destructive-git", logs[0])

    def test_hermes_blocks_reads_of_its_configuration_in_any_home(self):
        module = self.hermes_plugin()
        for path in (self.yaml, Path(f"{self.yaml}.bak"), self.home / ".agentsmith" / "assistant-backups" / "a.bak"):
            with self.subTest(path=path):
                blocked = self.hermes_call(module, "read_file", path=str(path))
                self.assertIn("secret-exposure", (blocked or {}).get("message", ""))
        self.assertIsNone(self.hermes_call(module, "read_file", path=str(self.project / "config.yaml")))

    def test_hermes_blocks_reads_of_its_configuration_after_a_cd(self):
        module = self.hermes_plugin()
        for command in ("cd ~/.hermes && cat config.yaml", "cd ~/.hermes && cat config.yaml.bak",
                        "cd ~/.hermes && cat auth.json", "P=~/.hermes; cat $P/config.yaml",
                        "pushd ~/.hermes; cat config.yaml; popd"):
            with self.subTest(command=command):
                self.assertIn("secret-exposure", (self.hermes_call(module, command=command) or {}).get("message", ""))
        self.assertIsNone(self.hermes_call(module, command="cd src && cat config.yaml"))

    def test_an_older_policy_gets_the_secret_paths(self):
        self.hermes_plugin()
        policy = self.home / ".agentsmith" / "guard-policy-hermes.json"
        content = json.loads(policy.read_text(encoding="utf-8"))
        self.assertEqual(content.pop("secret_paths"), [str(self.yaml), str(self.config)])
        policy.write_text(json.dumps(content), encoding="utf-8")
        self.ok("install", "--agent", "hermes", "--with-guard")
        self.assertEqual(json.loads(policy.read_text(encoding="utf-8"))["secret_paths"], [str(self.yaml), str(self.config)])

    def test_each_guard_protects_the_other_assistant_too(self):
        module = self.hermes_plugin()  # OpenClaw is not installed with AgentSmith here
        for tool, args in (("write_file", {"path": str(self.config), "content": "x"}), ("terminal", {"command": f"mv '{self.state}' x"}),
                           ("read_file", {"path": str(self.config)})):
            with self.subTest(tool=tool):
                self.assertEqual((self.hermes_call(module, tool, **args) or {}).get("action"), "block")
        self.assertIsNone(self.hermes_call(module, "write_file", path=str(self.workspace / "notes.md"), content="x"))
        self.openclaw("--with-guard")
        policy = json.loads((self.home / ".agentsmith" / "guard-policy-openclaw.json").read_text(encoding="utf-8"))
        self.assertLessEqual({str(self.hermes), str(self.yaml), str(self.hermes / "plugins"), str(self.state)},
                             set(policy["protected_paths"]))
        self.assertEqual(policy["secret_paths"], [str(self.config), str(self.yaml)])

    def test_a_home_that_moved_later_is_named_until_the_other_guard_knows_it(self):
        self.openclaw("--with-guard")
        moved = self.base / "moved hermes"
        moved.mkdir()
        (moved / "config.yaml").write_text(HERMES_CONFIG, encoding="utf-8")
        self.env["HERMES_HOME"] = str(moved)
        result = self.ok("install", "--agent", "hermes", "--with-guard")
        self.assertIn("The guard of OpenClaw does not protect", result.stdout + result.stderr)
        self.assertEqual(self.codes("openclaw"), {"assistant-other-home-unprotected"})
        self.assertEqual(self.doctor("openclaw")["guard"]["state"], "active")
        self.env["HERMES_HOME"] = str(self.hermes)  # a shell without the new value: the record still knows it
        self.openclaw("--with-guard")
        self.env["HERMES_HOME"] = str(moved)
        self.assertEqual(self.codes("openclaw"), set())
        policy = (self.home / ".agentsmith" / "guard-policy-openclaw.json").read_bytes()
        self.openclaw("--with-guard")
        self.assertEqual((self.home / ".agentsmith" / "guard-policy-openclaw.json").read_bytes(), policy)

    def test_hermes_blocks_when_the_check_cannot_run(self):
        module = self.hermes_plugin()
        good = list(module.COMMAND)
        broken = {"missing interpreter": [str(self.base / "no-python"), *good[1:]],
                  "crash": [good[0], "-c", "raise SystemExit(1)"], "other exit": [good[0], "-c", "raise SystemExit(3)"],
                  "silent": [good[0], "-c", "import os; os._exit(9)"],
                  "exit 0 without a verdict": [good[0], "-c", "pass"],
                  "exit 0 with other output": [good[0], "-c", "print('ok')"],
                  "a verdict and more": [good[0], "-c", "print('agentsmith-guard: allow'); print('deny')"]}
        for name, command in broken.items():
            with self.subTest(case=name), mock.patch.object(module, "COMMAND", command):
                result = self.hermes_call(module, command="git status")
                self.assertEqual(result["action"], "block")
                self.assertTrue(result["message"].strip(), "Hermes ignores a block without a message")
        slow = [good[0], "-c", "import time; time.sleep(30)"]
        with mock.patch.object(module, "COMMAND", slow), mock.patch.object(module, "TIMEOUT_S", 0.5):
            self.assertEqual(self.hermes_call(module, command="git status")["action"], "block")
        self.assertEqual(self.hermes_call(module, command=object())["action"], "block")

    def test_hermes_blocks_after_the_policy_changed(self):
        module = self.hermes_plugin()
        policy = self.home / ".agentsmith" / "guard-policy-hermes.json"
        policy.write_text(policy.read_text(encoding="utf-8").replace("enforce", "observe"), encoding="utf-8")
        self.assertIn("policy-hash-mismatch", self.hermes_call(module, command="git status")["message"])

    def test_a_path_that_looks_like_a_template_token_stays_as_it_is(self):
        command = ["/opt/@ARGS@/python", "@WORKSPACE@", "@COMMAND@", "@ALLOW@"]
        folder = Path("/work/@PLUGIN@/@PYTHON@")
        code = assistant_targets.plugin_files("openclaw", command, folder)["index.js"].decode("utf-8")
        for name, value in (("PYTHON", command[0]), ("ARGS", command[1:]), ("WORKSPACE", str(folder))):
            self.assertIn(f"const {name} = {json.dumps(value)};", code)
        code = assistant_targets.plugin_files("hermes", command, folder)["__init__.py"].decode("utf-8")
        self.assertIn(f"COMMAND = {command!r}\n", code)

    @unittest.skipUnless(shutil.which("node"), "Node is not on PATH")
    def test_openclaw_blocks_allows_and_fails_closed(self):
        self.openclaw("--with-guard")
        plugin = Path(json.loads(self.config.read_text(encoding="utf-8"))["plugins"]["load"]["paths"][0])
        driver = self.base / "driver.mjs"
        driver.write_text("""
import { pathToFileURL } from "node:url";
const plugin = (await import(pathToFileURL(process.argv[2]).href)).default;
let hook, options;
plugin.register({ on(name, handler, opts) { if (name === "before_tool_call") { hook = handler; options = opts; } } });
const circular = {}; circular.self = circular;
const call = (toolName, params) => hook({ toolName, params }, {});
console.log(JSON.stringify({ id: plugin.id, timeoutMs: options.timeoutMs,
  denied: await call("exec", { command: "git reset --hard" }), allowed: await call("exec", { command: "git status" }) ?? null,
  config: await call("write", { path: process.argv[3], content: "x" }), circular: await call("exec", circular) }));
""", encoding="utf-8")

        def drive():
            run = subprocess.run(["node", str(driver), str(plugin / "index.js"), str(self.config)], env=self.env, text=True,
                                 encoding="utf-8", capture_output=True, timeout=120)
            self.assertEqual(run.returncode, 0, run.stderr)
            return json.loads(run.stdout)
        result = drive()
        self.assertEqual(result["id"], PLUGIN)
        self.assertTrue(result["denied"]["block"])
        self.assertIn("destructive-git", result["denied"]["blockReason"])
        self.assertIsNone(result["allowed"])
        self.assertTrue(result["config"]["block"])
        self.assertTrue(result["circular"]["block"])
        index = plugin / "index.js"
        text = index.read_text(encoding="utf-8")
        python = json.dumps(self.record()["guard"]["python"])
        for name, broken in (("missing interpreter", json.dumps(str(self.base / "no-python"))),
                             ("not Python", json.dumps(shutil.which("node")))):
            with self.subTest(case=name):
                self.assertIn(python, text)
                index.write_text(text.replace(python, broken), encoding="utf-8")
                self.assertTrue(drive()["allowed"]["block"])
        for name, program in (("no verdict", "pass"), ("other output", "print('ok')"),
                              ("a verdict and more", "print('agentsmith-guard: allow'); print('deny')")):
            with self.subTest(case=f"exit 0, {name}"):
                index.write_text(text.replace("const ARGS = [", f'const ARGS = ["-c", {json.dumps(program)}, '), encoding="utf-8")
                self.assertTrue((drive()["allowed"] or {}).get("block"))
        slow = text.replace("TIMEOUT_MS = 25000", "TIMEOUT_MS = 300").replace(
            "const ARGS = [", 'const ARGS = ["-c", "import time; time.sleep(20)", ')
        self.assertNotEqual(slow, text)
        index.write_text(slow, encoding="utf-8")
        self.assertIn("too long", drive()["allowed"]["blockReason"])

    def record(self):
        return json.loads((self.home / ".agentsmith" / "assistants.json").read_text(encoding="utf-8"))["assistants"]["openclaw"]


class DoctorTests(Fixture):
    def test_healthy_and_absent(self):
        self.assertEqual(self.doctor("openclaw")["state"], "absent")
        self.openclaw("--with-skills", "--with-mcp", "context7", "--with-guard")
        report = self.doctor("openclaw")
        self.assertEqual((report["state"], report["guard"]["state"], report["warnings"]), ("installed", "active", []))
        self.ok("doctor", "--agent", "openclaw", "--strict")

    def test_a_configuration_that_cannot_be_read_is_not_called_unguarded(self):
        self.openclaw("--with-guard")
        self.config.write_text("// mine\n" + self.config.read_text(encoding="utf-8"), encoding="utf-8")
        report = self.doctor("openclaw")
        self.assertEqual([item["code"] for item in report["warnings"]], ["assistant-config-unreadable"])
        self.assertEqual(report["guard"]["state"], "unknown")
        self.assertEqual(self.run_core("doctor", "--agent", "openclaw", "--strict").returncode, 1)

    def test_each_way_the_guard_stops_working_is_named(self):
        self.openclaw("--with-guard")
        config = self.config.read_bytes()
        data = json.loads(config)
        data["plugins"]["entries"][PLUGIN]["enabled"] = False
        self.write_config(data)
        self.assertIn("assistant-guard-not-enabled", self.codes("openclaw"))
        self.assertEqual(self.run_core("doctor", "--agent", "openclaw", "--strict").returncode, 1)
        self.config.write_bytes(config)
        plugin = self.home / ".agentsmith" / "guard" / "openclaw-plugin" / "index.js"
        text = plugin.read_bytes()
        plugin.write_bytes(text + b"\n// changed\n")
        self.assertIn("assistant-plugin-altered", self.codes("openclaw"))
        plugin.write_bytes(text)
        policy = self.home / ".agentsmith" / "guard-policy-openclaw.json"
        policy.write_text(policy.read_text(encoding="utf-8") + " ", encoding="utf-8")
        self.assertIn("guard-policy-hash-mismatch", self.codes("openclaw"))
        self.openclaw("--with-guard")  # keeps the person's policy and pins it again
        self.assertEqual(self.doctor("openclaw")["warnings"], [])

    def test_hermes_enabled_by_its_own_command_is_recognised(self):
        self.yaml.write_text("plugins:\n  enabled: []\n", encoding="utf-8")
        self.assertEqual(self.run_core("install", "--agent", "hermes", "--with-guard").returncode, 1)
        self.assertIn("assistant-guard-not-enabled", self.codes("hermes"))
        self.yaml.write_text(f"plugins:\n  enabled:\n    - {PLUGIN}\n  disabled: []\n", encoding="utf-8")
        self.assertEqual(self.doctor("hermes")["guard"]["state"], "active")
        self.yaml.write_text(f"plugins:\n  enabled:\n    - {PLUGIN}\n  disabled:\n    - {PLUGIN}\n", encoding="utf-8")
        self.assertIn("assistant-guard-not-enabled", self.codes("hermes"))

    def test_rules_past_the_size_an_assistant_reads_are_named(self):
        (self.workspace / "AGENTS.md").write_text("x" * 21_000 + "\n", encoding="utf-8")
        result = self.openclaw()
        self.assertIn("20,000", result.stdout + result.stderr)
        self.assertIn("assistant-rules-too-long", self.codes("openclaw"))


if __name__ == "__main__":
    unittest.main()
