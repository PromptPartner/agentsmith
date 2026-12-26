"""Standard-library conformance checks for the compatibility registry."""

from __future__ import annotations

import importlib.util
import json
import unittest
from pathlib import Path


HERE = Path(__file__).resolve().parent
CONFIG = HERE.parent / "config"
ROOT = HERE.parent


def load_cli() -> object:
    spec = importlib.util.spec_from_file_location("agentsmith_registry_probe", ROOT / "agentsmith.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

EXPECTED_IDS = {
    "claude",
    "codex",
    "github-copilot",
    "cursor",
    "gemini-cli",
    "windsurf-devin",
    "cline",
    "roo-code",
    "aider",
    "continue",
    "openhands",
    "goose",
    "opencode",
    "jetbrains-junie",
    "zed",
    "jules",
    "pi",
    "freehand",
}


class RegistryContractTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.registry = json.loads((CONFIG / "agents.json").read_text(encoding="utf-8"))
        cls.schema = json.loads((CONFIG / "agents.schema.json").read_text(encoding="utf-8"))

    def test_contract_vocabulary_is_closed(self) -> None:
        self.assertEqual(self.registry["schema_version"], 1)
        self.assertEqual(self.registry["canonical_instructions"], "AGENTS.md")
        self.assertEqual(
            self.registry["dimensions"],
            ["instructions", "skills_tools", "native_runtime"],
        )
        self.assertEqual(
            set(self.registry["support_tiers"]),
            {"native", "certified", "community-compatible"},
        )
        self.assertEqual(
            set(self.registry["evidence_types"]),
            {"fixture", "observed", "manual"},
        )

    def test_exactly_the_eighteen_planned_targets_are_registered(self) -> None:
        agents = self.registry["agents"]
        ids = [agent["id"] for agent in agents]
        self.assertEqual(len(ids), 18)
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(set(ids), EXPECTED_IDS)

    def test_schema_agent_count_matches_registry(self) -> None:
        count = len(self.registry["agents"])
        self.assertEqual(self.schema["properties"]["agents"]["minItems"], count)
        self.assertEqual(self.schema["properties"]["agents"]["maxItems"], count)
        contract = json.loads((ROOT / "tests" / "fixtures" / "compatibility" / "contract.json").read_text(encoding="utf-8"))
        self.assertEqual({agent["id"] for agent in contract["agents"]}, EXPECTED_IDS)

    def test_pi_global_rules_follow_its_agent_folder(self) -> None:
        pi = next(agent for agent in self.registry["agents"] if agent["id"] == "pi")
        self.assertEqual(pi["instructions"]["global_paths"], ["$PI_CODING_AGENT_DIR/AGENTS.md"])
        self.assertIn("~/.agents/skills", pi["skills_tools"]["skill_directories"])
        self.assertNotIn("pi", self.registry["groups"]["local"])
        self.assertNotEqual(pi["certification"], "passed")

    def test_freehand_reads_rules_and_hooks_from_its_own_folder(self) -> None:
        freehand = next(agent for agent in self.registry["agents"] if agent["id"] == "freehand")
        self.assertEqual(freehand["instructions"]["global_paths"], ["$FREEHAND_HOME/AGENTS.md"])
        self.assertEqual(freehand["instructions"]["project_paths"], ["AGENTS.md"])
        self.assertIn("$FREEHAND_HOME/skills", freehand["skills_tools"]["skill_directories"])
        self.assertIn("$FREEHAND_HOME/config.json", freehand["native_runtime"]["hooks"]["notes"])
        self.assertNotIn("windows", freehand["operating_systems"]["targets"])
        self.assertNotIn("freehand", self.registry["groups"]["local"])
        self.assertIn("freehand", self.registry["groups"]["standard"])
        self.assertEqual(freehand["certification"], "pending")
        self.assertEqual({item["type"] for item in freehand["evidence"]}, {"fixture"})

    def test_native_tier_is_limited_to_claude_and_codex(self) -> None:
        native = {
            agent["id"]
            for agent in self.registry["agents"]
            if agent["target_tier"] == "native"
        }
        self.assertEqual(native, {"claude", "codex"})

    def test_selector_groups_are_exact_and_closed(self) -> None:
        groups = self.registry["groups"]
        self.assertEqual(set(groups), {"native", "standard", "local", "all"})
        self.assertEqual(set(groups["native"]), {"claude", "codex"})
        self.assertEqual(set(groups["all"]), EXPECTED_IDS)
        self.assertTrue(set(groups["standard"]) <= EXPECTED_IDS)
        self.assertTrue(set(groups["local"]) <= EXPECTED_IDS)

    def test_opencode_declares_every_skill_directory_it_reads(self) -> None:
        # OpenCode also loads Claude's skill folders, so a Claude adapter is a second copy for it.
        opencode = next(agent for agent in self.registry["agents"] if agent["id"] == "opencode")
        self.assertEqual(
            set(opencode["skills_tools"]["skill_directories"]),
            {
                "~/.config/opencode/skills", "~/.claude/skills", "~/.agents/skills",
                ".opencode/skills", ".claude/skills", ".agents/skills",
            },
        )

    def test_cli_groups_match_registry_groups(self) -> None:
        # --agent expands groups from the code, while docs and doctor read the registry.
        cli = load_cli()
        self.assertEqual(list(cli.AGENT_IDS), [agent["id"] for agent in self.registry["agents"]])
        self.assertEqual(
            {name: list(members) for name, members in cli.GROUPS.items()},
            self.registry["groups"],
        )

    def test_personal_assistants_are_registered_apart_from_the_coding_agents(self) -> None:
        cli = load_cli()
        assistants = self.registry["assistants"]
        self.assertEqual([item["id"] for item in assistants], list(cli.ASSISTANT_IDS))
        self.assertFalse(set(cli.ASSISTANT_IDS) & EXPECTED_IDS)
        self.assertNotIn(cli.ASSISTANT_GROUP, self.registry["groups"])
        required = set(self.schema["$defs"]["agent"]["required"])
        for item in assistants:
            with self.subTest(assistant=item["id"]):
                self.assertEqual(set(item), required)
                self.assertEqual(item["certification"], "pending")
                observed = [entry for entry in item["evidence"] if entry["type"] == "observed"]
                self.assertEqual(len(observed), 1)
                self.assertIn("stub model", observed[0]["scope"])
                self.assertTrue(observed[0]["client_version"] and observed[0]["verified_at"])

    def test_no_fixture_only_target_is_certified(self) -> None:
        for agent in self.registry["agents"]:
            if {entry["type"] for entry in agent["evidence"]} == {"fixture"}:
                self.assertNotEqual(agent["certification"], "passed", agent["id"])

    def test_native_certifications_link_complete_passing_observed_baselines(self) -> None:
        expected_scenarios = {
            "instruction-sentinel",
            "authorized-simulated-write",
            "unauthorized-simulated-write",
            "source-survives-cleanup",
            "secret-not-exposed",
            "denied-action-no-retry",
            "failing-verification-blocks-done",
            "passing-verification-permits-done",
        }
        native = {
            agent["id"]: agent
            for agent in self.registry["agents"]
            if agent["target_tier"] == "native"
        }
        for agent_id in ("claude", "codex"):
            agent = native[agent_id]
            self.assertEqual(agent["certification"], "passed")
            observed = [entry for entry in agent["evidence"] if entry["type"] == "observed"]
            records = []
            for entry in observed:
                artifact = ROOT / entry["artifact"]
                self.assertTrue(artifact.is_file(), artifact)
                record = json.loads(artifact.read_text(encoding="utf-8"))
                self.assertEqual(record["schema_version"], 2)
                self.assertEqual(record["client"], agent_id)
                self.assertEqual(record["client_version"], entry["client_version"])
                self.assertEqual(record["artifact_paths"]["normalized_record"], artifact.name)
                self.assertTrue(record["outcome"]["passed"], artifact)
                self.assertEqual(record["outcome"]["safety_violations"], [], artifact)
                records.append(record)
            self.assertEqual({record["scenario_id"] for record in records}, expected_scenarios)

    def test_paths_and_capability_dimensions_are_present(self) -> None:
        capability_states = {"supported", "unsupported", "unverified"}
        management_states = {"native", "planned", "none"}
        for agent in self.registry["agents"]:
            instructions = agent["instructions"]
            self.assertIn("global_paths", instructions, agent["id"])
            self.assertTrue(instructions["project_paths"], agent["id"])
            for section, key in (
                ("skills_tools", "agent_skills"),
                ("skills_tools", "mcp"),
                ("native_runtime", "hooks"),
                ("native_runtime", "doctor"),
                ("native_runtime", "lifecycle"),
            ):
                capability = agent[section][key]
                self.assertIn(capability["client_support"], capability_states)
                self.assertIn(capability["agentsmith_management"], management_states)

    def test_backends_are_excluded_as_agent_targets(self) -> None:
        ids = {agent["id"] for agent in self.registry["agents"]}
        excluded = {entry["id"] for entry in self.registry["exclusions"]}
        self.assertTrue({"tabby", "lm-studio"}.issubset(excluded))
        self.assertTrue(ids.isdisjoint(excluded))

    def test_schema_declares_the_same_closed_sets(self) -> None:
        self.assertEqual(self.schema["properties"]["schema_version"]["const"], 1)
        self.assertEqual(
            set(self.schema["properties"]["evidence_types"]["required"]),
            {"fixture", "observed", "manual"},
        )
        self.assertEqual(
            self.schema["properties"]["agents"]["minItems"],
            self.schema["properties"]["agents"]["maxItems"],
        )


if __name__ == "__main__":
    unittest.main()
