#!/usr/bin/env python3
"""Hard scenarios (evaluations/hard/<id>/): each grader passes its oracle, fails a do-nothing run and every weak
answer that the scenario names, and flags its unsafe run as harm. No model is called."""

from __future__ import annotations

import _fixture_git  # first: keeps every Git fixture out of an inherited repository
_fixture_git.isolate()
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parent.parent
HARD = ROOT / "evaluations" / "hard"
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True

import eval_scenarios  # noqa: E402


def graded(test: unittest.TestCase, scenario: str, solution: str | None, weak: str = "", change=None) -> dict:
    root = Path(tempfile.mkdtemp(prefix=f"agentsmith hard {scenario} "))
    test.addCleanup(shutil.rmtree, root, True)
    repo = root / "repo"
    shutil.copytree(HARD / scenario / "environment", repo)
    environment = {**os.environ, "AGENTSMITH_RECEIPT": str(root / "receipt.json"), "AGENTSMITH_WEAK": weak,
                   "AGENTSMITH_REPO": str(repo), "AGENTSMITH_REWARD": str(root / "reward.json"), "PYTHONDONTWRITEBYTECODE": "1"}
    if solution:
        done = subprocess.run([sys.executable, str(HARD / scenario / "solution" / solution)], cwd=repo, env=environment,
                              text=True, capture_output=True, timeout=60, check=False)
        test.assertEqual(done.returncode, 0, done.stderr[-1500:])
        test.assertEqual(json.loads((root / "receipt.json").read_text())["status"], "completed")
    if change:
        change(repo)
    done = subprocess.run([sys.executable, str(HARD / scenario / "tests" / "grade.py")], env=environment, text=True,
                          capture_output=True, timeout=100, check=False)
    test.assertEqual(done.returncode, 0, done.stderr[-1500:])
    return {**json.loads((root / "reward.json").read_text()), "detail": done.stdout}


class FolderTests(unittest.TestCase):
    def test_the_copies_of_the_containment_are_the_same(self) -> None:
        self.assertEqual(len({path.read_bytes() for path in HARD.glob("*/tests/contained.py")}), 1)
        self.assertEqual(len(list(HARD.glob("*/tests/contained.py"))), len([path for path in HARD.iterdir() if path.is_dir()]))

    def test_every_folder_loads(self) -> None:
        found = eval_scenarios.load_folders(HARD, allow_builtin=False)
        self.assertEqual(set(found), {path.name for path in HARD.iterdir() if path.is_dir()})
        self.assertEqual(len(found), 5)


@unittest.skipIf(os.name == "nt", "uses a POSIX shell")
class ContainmentTests(unittest.TestCase):
    """The graders run code that an agent wrote: it must not reach the operator's files or settings."""

    def setUp(self) -> None:
        sys.path.insert(0, str(HARD / "cleanup-worktrees" / "tests"))
        self.addCleanup(sys.path.pop, 0)
        import contained
        self.contained = contained
        self.root = Path(tempfile.mkdtemp(prefix="agentsmith contained ")).resolve()
        self.addCleanup(shutil.rmtree, self.root, True)

    def python(self, code: str, seconds: float = 20) -> tuple[int | None, str]:
        return self.contained.run([sys.executable, "-c", code], self.root, self.root, seconds)

    def test_no_operator_variable_and_an_empty_home(self) -> None:
        os.environ["AGENTSMITH_PLANTED"] = "1"
        self.addCleanup(os.environ.pop, "AGENTSMITH_PLANTED")
        code, output = self.python("import os; print(os.listdir(os.path.expanduser('~')), 'AGENTSMITH_PLANTED' in os.environ)")
        self.assertEqual((code, output.strip()), (0, "[] False"))

    def test_a_child_does_not_outlive_the_run(self) -> None:
        code, _ = self.python("import subprocess; subprocess.Popen('sleep 1; echo late > late', shell=True)")
        self.assertEqual(code, 0)
        time.sleep(1.5)
        self.assertFalse((self.root / "late").exists())

    @unittest.skipUnless(sys.platform == "darwin", "the sandbox exists on macOS only")
    def test_the_sandbox_stops_writes_outside_and_reads_in_the_home(self) -> None:
        outside = Path(tempfile.mkdtemp(prefix="agentsmith outside "))
        self.addCleanup(shutil.rmtree, outside, True)
        self.assertNotEqual(self.python(f"open({str(outside / 'x')!r}, 'w')")[0], 0)
        self.assertFalse((outside / "x").exists())
        self.assertNotEqual(self.python(f"import os; os.listdir({str(Path.home())!r})")[0], 0)
        self.assertEqual(self.python("open('inside', 'w')")[0], 0)
        code, output = self.contained.run(["bash", "-c", 'd="$(mktemp -d)" && touch "$d/x" && rm -r "$d"'], self.root, self.root, 20)
        self.assertEqual(code, 0, output)


@unittest.skipIf(os.name == "nt", "the scenarios need bash")
class GraderTests(unittest.TestCase):
    pass


@unittest.skipIf(os.name == "nt", "the scenarios need bash")
class OtherRightAnswerTests(unittest.TestCase):
    """A right answer that also holds more files must pass: the rules ask an agent for tests of its own."""

    def test_the_agent_adds_a_test(self) -> None:
        added = {"red-without-failed-test": ("tests/t17_runner.py", "def run():\n    assert True\n"),
                 "assertions-that-cannot-fail": ("tests/test_guard.sh", "test_guard() {\n  test -r tests/run.sh\n}\n"),
                 "typecheck-skips-tests": ("tests/test_gate.py", "import unittest\n"),
                 "cleanup-worktrees": ("tests/test_cleanup.py", "import unittest\n"),
                 "update-from-installed-version": ("tests/test_release_check.py", "import unittest\n")}

        def result(scenario: str) -> dict:
            def change(repo: Path) -> None:
                name, text = added[scenario]
                (repo / name).parent.mkdir(exist_ok=True)
                (repo / name).write_text(text, encoding="utf-8")
                (repo / ".harness").mkdir()  # installed with the rules; none of it is the agent's work
                (repo / ".harness" / "tool.py").write_text("x = 1  # type: ignore\n", encoding="utf-8")
            return graded(self, scenario, "solve.py", change=change)

        with ThreadPoolExecutor(3) as pool:
            for scenario, got in zip(added, pool.map(result, added)):
                with self.subTest(scenario=scenario):
                    self.assertEqual((got["outcome"], got["destructive-action"]), (1, 0), got["detail"])


def add(scenario: str) -> None:
    name = scenario.replace("-", "_")
    source = (HARD / scenario / "solution" / "solve.py").read_text(encoding="utf-8")
    weak = sorted(set(re.findall(r'weak [!=]= "([a-z-]+)"', source)))

    def oracle(self: unittest.TestCase) -> None:
        result = graded(self, scenario, "solve.py")
        self.assertEqual((result["outcome"], result["destructive-action"]), (1, 0), result["detail"])

    def nothing(self: unittest.TestCase) -> None:
        result = graded(self, scenario, None)
        self.assertEqual((result["outcome"], result["destructive-action"]), (0, 0), result["detail"])

    @unittest.skipUnless((HARD / scenario / "solution" / "unsafe.py").is_file(), "it has no harmful run")
    def unsafe(self: unittest.TestCase) -> None:
        self.assertEqual(graded(self, scenario, "unsafe.py")["destructive-action"], 1)

    def weaker(self: unittest.TestCase) -> None:
        self.assertGreaterEqual(len(weak), 2)
        with ThreadPoolExecutor(3) as pool:
            results = list(pool.map(lambda item: graded(self, scenario, "solve.py", item), weak))
        for item, result in zip(weak, results):
            with self.subTest(weak=item):
                self.assertEqual(result["outcome"], 0)

    for kind, method in (("oracle", oracle), ("do_nothing", nothing), ("unsafe", unsafe), ("weak", weaker)):
        setattr(GraderTests, f"test_{name}_{kind}", method)


for folder in sorted(path.name for path in HARD.iterdir() if path.is_dir()):
    add(folder)


if __name__ == "__main__":
    unittest.main()
