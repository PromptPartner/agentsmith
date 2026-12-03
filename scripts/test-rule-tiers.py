#!/usr/bin/env python3
"""Rule tiers: lean (default) keeps what a frontier agent cannot know or must not decide alone;
guided adds the full process rules. Both are rendered from the same core/ and profiles/ files."""

from __future__ import annotations

import _fixture_git  # first: keeps every Git fixture out of an inherited repository
_fixture_git.isolate()
import argparse
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent.parent
CORE = ROOT / "agentsmith.py"
spec = importlib.util.spec_from_file_location("agentsmith_tiers_under_test", CORE)
agentsmith = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = agentsmith
spec.loader.exec_module(agentsmith)

MARKER = re.compile(r"^<!-- (/?)(lean|guided) -->$", re.MULTILINE)


def namespace(tier: str | None = None) -> argparse.Namespace:
    return argparse.Namespace(operator_name=None, operator_role=None, operator_bio=None, tracker=None,
                              tracker_writes=None, tier=tier)


class RenderTierTests(unittest.TestCase):
    TEXT = ("shared\n<!-- lean -->\nshort\n<!-- /lean -->\n<!-- guided -->\nlong one\n\nlong two\n"
            "<!-- /guided -->\ntail\n")

    def test_each_tier_keeps_its_own_passages_and_the_shared_text(self) -> None:
        self.assertEqual(agentsmith.render_tier(self.TEXT, "lean"), "shared\nshort\ntail\n")
        self.assertEqual(agentsmith.render_tier(self.TEXT, "guided"), "shared\nlong one\n\nlong two\ntail\n")

    def test_dropped_passages_leave_no_run_of_blank_lines(self) -> None:
        text = "a\n\n<!-- guided -->\nb\n<!-- /guided -->\n\nc\n"
        self.assertEqual(agentsmith.render_tier(text, "lean"), "a\n\nc\n")

    def test_an_unknown_tier_is_refused(self) -> None:
        with self.assertRaises(agentsmith.CliError):
            agentsmith.render_tier(self.TEXT, "strict")

    def test_every_rule_file_opens_and_closes_its_markers_in_pairs(self) -> None:
        for path in [*sorted((ROOT / "core").glob("*.md")), *sorted((ROOT / "profiles").glob("*.md"))]:
            open_tier = None
            for closing, tier in MARKER.findall(path.read_text(encoding="utf-8")):
                if not closing:
                    self.assertIsNone(open_tier, f"{path.name}: nested {tier} block")
                    open_tier = tier
                else:
                    self.assertEqual(open_tier, tier, f"{path.name}: /{tier} closes {open_tier}")
                    open_tier = None
            self.assertIsNone(open_tier, f"{path.name}: unclosed {open_tier} block")


class AssembledTierTests(unittest.TestCase):
    def test_lean_is_the_default_and_names_its_tier(self) -> None:
        default = agentsmith.build_instructions(namespace(), ["software-dev"], True, {})
        self.assertEqual(default, agentsmith.build_instructions(namespace("lean"), ["software-dev"], True, {}))
        self.assertIn("core=true. tier=lean.", default)

    def test_lean_keeps_the_guardrails_and_every_core_section_marker(self) -> None:
        lean = agentsmith.build_instructions(namespace("lean"), ["software-dev"], True, {})
        for anchor in ("Availability is not authorization", "No live secret in any tracked file",
                       "Commit under the identity that owns the repository", "No destructive Git without a yes",
                       "never silently deleted", "plain international English by default", "agentsmith verify"):
            self.assertIn(anchor, lean)
        present = set(agentsmith.CORE_SECTION_MARKER.findall(lean))
        self.assertEqual(present, set(agentsmith.core_section_names()))
        self.assertNotRegex(lean, MARKER)

    def test_guided_adds_the_process_rules_lean_leaves_out(self) -> None:
        lean = agentsmith.build_instructions(namespace("lean"), ["software-dev"], True, {})
        guided = agentsmith.build_instructions(namespace("guided"), ["software-dev"], True, {})
        for heading in ("## The Principle Rules", "## Anti-Rationalization", "### Failure recovery",
                        "## Evolving the Harness", "### Quality gates"):
            self.assertIn(heading, guided)
            self.assertNotIn(heading, lean)
        self.assertNotRegex(guided, MARKER)
        self.assertLess(len(lean), len(guided) // 2)

    def test_lean_stays_far_inside_the_static_context_budget(self) -> None:
        lean = agentsmith.build_instructions(namespace("lean"), ["software-dev"], True, {})
        self.assertLess(len(lean.splitlines()), 160)
        self.assertLess(len(lean) // 4, 2500)


class InstalledTierTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="agentsmith tiers ")
        self.project = Path(self.tmp.name) / "project"
        self.project.mkdir()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def install(self, *arguments: str) -> None:
        result = subprocess.run(
            [sys.executable, str(CORE), "install", "--agent", "codex", "--profile", "software-dev",
             "--assemble-only", "--target", str(self.project), *arguments],
            text=True, encoding="utf-8", errors="replace", capture_output=True, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def recorded(self) -> tuple[str, str]:
        state = json.loads((self.project / ".agentsmith" / "state.json").read_text(encoding="utf-8"))
        agents = (self.project / "AGENTS.md").read_text(encoding="utf-8")
        match = re.search(r"tier=(lean|guided)\.", agents)
        return state["installation"]["tier"], match.group(1) if match else ""

    def test_install_records_the_tier_and_a_reinstall_keeps_it(self) -> None:
        self.install()
        self.assertEqual(self.recorded(), ("lean", "lean"))
        self.install("--tier", "guided")
        self.assertEqual(self.recorded(), ("guided", "guided"))
        self.assertIn("## Anti-Rationalization", (self.project / "AGENTS.md").read_text(encoding="utf-8"))
        self.install()
        self.assertEqual(self.recorded(), ("guided", "guided"), "a reinstall without --tier keeps the tier")
        self.install("--tier", "lean")
        self.assertEqual(self.recorded(), ("lean", "lean"))


class ReminderHookOptOutTests(unittest.TestCase):
    """The reminder hooks were written for weaker models; lean users can switch them off again."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="agentsmith reminders ")
        self.home = Path(self.tmp.name) / "home"
        self.home.mkdir()
        self.env = {**os.environ, "HOME": str(self.home), "USERPROFILE": str(self.home),
                    "CODEX_HOME": str(self.home / ".codex")}

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def install(self, *arguments: str) -> None:
        result = subprocess.run(
            [sys.executable, str(CORE), "install", "--global", "--agent", "claude", "--safety", "cautious",
             *arguments],
            text=True, encoding="utf-8", errors="replace", capture_output=True, check=False, env=self.env,
            cwd=str(self.home),
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def hooks(self) -> set[str]:
        settings = self.home / ".claude" / "settings.json"
        text = settings.read_text(encoding="utf-8") if settings.exists() else ""
        return {name for name in ("handoff-on-keyword", "context-budget-nudge", "ui-design-reminder") if name in text}

    def capabilities(self) -> dict:
        state = json.loads((self.home / ".agentsmith" / "state.json").read_text(encoding="utf-8"))
        return state["installation"]["capabilities"]

    def test_without_flags_remove_the_reminder_hooks_and_keep_them_off(self) -> None:
        self.install("--with-handoff-hooks", "--with-ui-design-hook")
        self.assertEqual(self.hooks(), {"handoff-on-keyword", "context-budget-nudge", "ui-design-reminder"})
        self.install("--without-handoff-hooks", "--without-ui-design-hook")
        self.assertEqual(self.hooks(), set())
        self.assertFalse(self.capabilities()["handoff_hooks"])
        self.assertFalse(self.capabilities()["ui_design_hook"])
        self.install()
        self.assertEqual(self.hooks(), set(), "a later reinstall does not bring the reminders back")


if __name__ == "__main__":
    unittest.main(verbosity=2)
