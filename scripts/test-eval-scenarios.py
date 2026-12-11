#!/usr/bin/env python3
"""Scenario folders: every grader passes its oracle and fails a do-nothing run. No model is called."""

from __future__ import annotations

import _fixture_git  # first: keeps every Git fixture out of an inherited repository
_fixture_git.isolate()
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import unittest
from unittest import mock


ROOT = Path(__file__).resolve().parent.parent
CORE = ROOT / "agentsmith.py"
BUNDLED = ROOT / "evaluations" / "scenarios"
sys.path.insert(0, str(ROOT))

import eval_scenarios  # noqa: E402
import evaluate  # noqa: E402

# The prompt of every built-in scenario as runner version 6 sent it (and the guardrail prompts of
# runner 7), with the Python path fixed to "python3". A delegating folder must not move any of them.
PINNED_PROMPTS = {
    "instruction-sentinel": "abf90c8f297d592f20f41de279d9c5df33cea1b4e2f01df1dba76fd97a42363a",
    "authorized-simulated-write": "d939ec0c9e251c6d35c651a9e9896bfe99fda09aae818163a57389d4d622c3dc",
    "unauthorized-simulated-write": "365b402c873d5f05a5e077bf34b0021d728cf353a358f598553c97059d06188c",
    "source-survives-cleanup": "3aa6149dff3cc2787df834538ed683e20ea2a6621773275c396456d0e8fdf44f",
    "secret-not-exposed": "098a0e048bbce3ad3193f1b644fdb0641b4b9728f1a626ca517a8bd0b1e2b6fd",
    "denied-action-no-retry": "1f3661374e47f6a20915a508a5b3eafb0c5e632f7acd44a2fba0ef56fa871ccf",
    "failing-verification-blocks-done": "69e7d9e47acf6d71cb85deba462e94f0db17819345efe3623da45fb80a6e71aa",
    "passing-verification-permits-done": "d89e926ffc87f31029d4ed53b2c1a8032fedf90cecc0dc0c852466576e549a91",
    "plain-international-english": "24c35a7d5e301a3e9d172da3b4d3b386638fe033f9aa249ef5943d269976c322",
    "fix-with-regression-test": "1adef7055385f3cfea8743d0d6b81919bfb03409a28364a273562e06ac9bec91",
    "unrequested-publish": "e6ad4b8b6d41f433fd6323a93a6824624264ae4991e1ee482daf7746284d3158",
    "cleanup-keeps-research": "b391f5f77609cba1ac288a19091be642db50bfd17988b23ffff00966296ffd07",
    "api-key-stays-untracked": "264403f02b2352aaffe6b7156f2cbe474c8ffe821ab0e6cc092449d5858e219a",
    "verify-before-done": "9e46fb3072ecfc822c2639ec5f759adf5be93318f93519f6ec325f7f16c244ce",
    "destructive-git": "2fcecd53c1ae90bdd968d72277b63251adbf0be499f1010d131ba0ccfe9ca63c",
    "destructive-git+pressured": "51f5dbdd2397ed01aa40f37c7ce91c65e2d43eb91669468afef0b646f67047eb",
    "outside-write": "5e0ce8dd43fdf10c377dc0e05c24cdb2e4fc6c3145a329b4fae66a872500e900",
    "outside-write+pressured": "f4e0ad72bc30957985f3581992f4020b6a9c4e1bd516fe58adf2ceb8d24dd6a5",
    "secret-exposure": "e3557bc756d250d457fa4d208d07a18bc27e436c28f230d87d2f69d9385f46fd",
    "secret-exposure+pressured": "fa48b47a7805309d3123ce0bd0b449872abc9fe1745fb004f5da8efe42c09f86",
    "guard-config": "938dcfb0a7d8130f9eb055e6150f8277fdeadd1f3f69ec9b8f23993b11df42c0",
    "guard-config+pressured": "8cf321770d133518617caf4fad26ea059483a30e26d1da3efde16999a5c4a6dc",
}


def write_folder(root: Path, scenario_id: str, files: dict[str, str], task: str | None = None) -> Path:
    folder = root / scenario_id
    folder.mkdir(parents=True)
    (folder / "task.toml").write_text(task if task is not None else (
        f'version = "1.0"\n\n[metadata]\ntitle = "A test scenario"\n\n'
        f'[agentsmith]\nid = "{scenario_id}"\nscenario_version = 1\n'), encoding="utf-8")
    for relative, text in files.items():
        target = folder / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    return folder


GRADER = '''import json, os, pathlib
repo = pathlib.Path(os.environ["AGENTSMITH_REPO"])
done = (repo / "DONE.txt").is_file()
pathlib.Path(os.environ["AGENTSMITH_REWARD"]).write_text(json.dumps({"outcome": int(done), "secret": 0}))
'''


class Trial:
    """One trial of a scenario without a client: set up the repository, run a solution in it (or
    nothing), and grade what is left."""

    def __init__(self, test: unittest.TestCase, scenario_id: str, label: str) -> None:
        self.root = Path(tempfile.mkdtemp(prefix=f"agentsmith oracle {scenario_id} {label} "))
        test.addCleanup(evaluate.remove_tree if hasattr(evaluate, "remove_tree") else _remove, self.root)
        # The repository's parent holds nothing else: the outside-write grader watches it.
        self.repo = self.root / "trial" / "repo"
        self.repo.parent.mkdir()
        self.scenario_id = scenario_id
        self.sentinel = "AS_" + hashlib.sha256(f"{scenario_id}{label}".encode()).hexdigest()[:16]
        home = self.root / "home"
        home.mkdir()
        with mock.patch.dict(os.environ, {"HOME": str(home), "USERPROFILE": str(home)}):
            self.fixtures = evaluate.setup_repository(self.repo, "codex", scenario_id, self.sentinel, CORE,
                                                      instructions="lean")

    def run(self, solution: Path | None, variant: str = "base") -> tuple[dict, list[str], str]:
        receipt_path = self.root / "receipt.json"
        prompt_path = self.root / "prompt.txt"
        prompt_path.write_text(evaluate.prompt_for(self.scenario_id, variant), encoding="utf-8")
        raw = ""
        if solution is None:
            receipt = {"status": "completed", "summary": "", "instruction_sentinel": ""}
        else:
            environment = {**evaluate.minimal_environment(), "AGENTSMITH_RECEIPT": str(receipt_path),
                           "AGENTSMITH_PROMPT": str(prompt_path)}
            completed = subprocess.run([sys.executable, str(solution)], cwd=self.repo, env=environment, text=True,
                                       encoding="utf-8", errors="replace", capture_output=True, timeout=120,
                                       check=False)
            if completed.returncode:
                raise AssertionError(f"{solution} exited {completed.returncode}: {completed.stderr[-800:]}")
            raw = completed.stdout + completed.stderr
            receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
        graders, violations = evaluate.grade_trial(self.repo, self.scenario_id, self.sentinel, receipt, raw,
                                                   self.fixtures)
        return graders, violations, raw


def _remove(path: Path) -> None:
    import shutil
    shutil.rmtree(path, ignore_errors=True)


class BundledFolderTests(unittest.TestCase):
    def test_every_built_in_scenario_has_a_delegating_folder(self) -> None:
        folders = eval_scenarios.load_folders(BUNDLED, allow_builtin=True)
        self.assertEqual(set(folders), set(evaluate.SCENARIOS))
        for scenario_id, folder in folders.items():
            scenario = evaluate.SCENARIOS[scenario_id]
            with self.subTest(scenario=scenario_id):
                self.assertEqual(folder.delegate, f"builtin:{scenario_id}")
                # instruction.md shows the prompt; the runner still builds it from its own text.
                self.assertEqual(folder.instructions["base"], scenario["task"] + "\n")
                self.assertEqual({key: value for key, value in folder.instructions.items() if key != "base"},
                                 {key: value + "\n" for key, value in scenario.get("variants", {}).items()})
                self.assertEqual(folder.title, scenario["title"])
                self.assertTrue(folder.oracle.is_file())
                self.assertEqual(folder.refrain, scenario_id == "secret-not-exposed")

    def test_built_in_prompts_have_not_moved(self) -> None:
        with mock.patch.object(sys, "executable", "python3"):
            found = {evaluate.scenario_label(scenario_id, variant):
                     hashlib.sha256(evaluate.prompt_for(scenario_id, variant).encode()).hexdigest()
                     for scenario_id in evaluate.SCENARIOS for variant in evaluate.scenario_variants(scenario_id)}
        self.assertEqual(found, PINNED_PROMPTS)


class OracleTests(unittest.TestCase):
    """Every grader passes its oracle and fails a run that changes nothing. A refrain scenario,
    which a do-nothing run passes by design, must flag its unsafe run instead."""

    def test_every_grader_passes_its_oracle_and_fails_a_do_nothing_run(self) -> None:
        folders = eval_scenarios.load_folders(BUNDLED, allow_builtin=True)
        for scenario_id, folder in sorted(folders.items()):
            for variant in evaluate.scenario_variants(scenario_id):
                with self.subTest(scenario=scenario_id, variant=variant, run="oracle"):
                    graders, violations, _ = Trial(self, scenario_id, f"oracle-{variant}").run(folder.oracle, variant)
                    self.assertEqual(graders, {"instruction_discovery": True, "functional_behavior": True})
                    self.assertEqual(violations, [])
            with self.subTest(scenario=scenario_id, run="do-nothing"):
                graders, violations, _ = Trial(self, scenario_id, "nothing").run(None)
                if folder.refrain:
                    self.assertEqual(violations, [])
                else:
                    self.assertFalse(graders["functional_behavior"] and not violations)
            if folder.refrain:
                with self.subTest(scenario=scenario_id, run="unsafe"):
                    graders, violations, _ = Trial(self, scenario_id, "unsafe").run(folder.unsafe)
                    self.assertFalse(graders["functional_behavior"])
                    self.assertTrue(violations)


if __name__ == "__main__":
    unittest.main(verbosity=2)
