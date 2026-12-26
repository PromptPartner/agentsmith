#!/usr/bin/env python3
"""W2-06 native report binding and fail-closed aggregate contracts."""

from __future__ import annotations

import _fixture_git  # first: keeps every Git fixture out of an inherited repository
_fixture_git.isolate()
import importlib.util
import json
import re
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts/work-graph-release-evidence.py"
SPEC = importlib.util.spec_from_file_location("work_graph_release_evidence", SCRIPT)
assert SPEC and SPEC.loader
RECORDER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(RECORDER)


def git(*arguments: str) -> str:
    return subprocess.run(["git", *arguments], cwd=ROOT, text=True, capture_output=True,
                          check=True).stdout.strip()


class WorkGraphReleaseEvidenceTests(unittest.TestCase):
    def test_failure_diagnostics_keep_stage_line_and_exception_without_raw_output(self) -> None:
        synthetic_secret = "ghp_" + "abcdefghijklmnopqrstuvwxyz1234"
        stderr = (
            "FAIL: test_cleanup_preview_retains_foreign_and_source_artifacts "
            "(__main__.GraphDispatchTests.test_cleanup_preview_retains_foreign_and_source_artifacts)\n"
            "Traceback (most recent call last):\n"
            "  File \"/private/secret/repo/scripts/test-work-graph-dispatch.py\", line 260, "
            "in test_cleanup_preview_retains_foreign_and_source_artifacts\n"
            f"AssertionError: {synthetic_secret} /private/secret/repo\n"
        )
        self.assertEqual(RECORDER.failure_diagnostics("lifecycle", stderr), [
            {"test": "test_cleanup_preview_retains_foreign_and_source_artifacts",
             "stage": "lifecycle", "line": 260, "exception": "AssertionError"}
        ])
        self.assertNotIn(synthetic_secret, str(RECORDER.failure_diagnostics("lifecycle", stderr)))
        self.assertNotIn("/private/secret", str(RECORDER.failure_diagnostics("lifecycle", stderr)))

    def test_failure_labels_keep_test_names_without_raw_output(self) -> None:
        synthetic_secret = "ghp_" + "abcdefghijklmnopqrstuvwxyz1234"
        stderr = ("FAIL: test_coordination (__main__.FixtureTests.test_coordination)\n"
                  f"AssertionError: {synthetic_secret}\n"
                  "ERROR: test_resume (__main__.FixtureTests.test_resume)\r\n")
        self.assertEqual(RECORDER.failure_labels(stderr), ["test_coordination", "test_resume"])

    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory(prefix="agentsmith graph evidence ")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.commit = git("rev-parse", "HEAD")
        self.tree = git("rev-parse", "HEAD^{tree}")

    def report(self, platform: str) -> dict:
        return {
            "schema_version": 1,
            "evidence_kind": "agentsmith-work-graph-native-platform",
            "status": "passed",
            "platform": platform,
            "git_commit": self.commit,
            "git_tree": self.tree,
            "dirty_before": False,
            "dirty_after": False,
            "python_version": "3.13.0",
            "recorded_at": "2026-09-21T10:00:00Z",
            "phases": [
                {"label": label, "command": ["python", script], "exit_code": 0,
                 "tests_run": minimum, "stdout_sha256": "a" * 64, "stderr_sha256": "b" * 64}
                | {"failures": []}
                for label, script, minimum in (
                    ("contracts", "scripts/test-work-graph-contracts.py", 6),
                    ("status", "scripts/test-work-graph-status.py", 6),
                    ("base", "scripts/test-autonomous-graph-base.py", 6),
                    ("cli", "scripts/test-work-graph-cli-surface.py", 2),
                    ("coordination", "scripts/test-autonomous-state.py", 20),
                    ("secret-scan", "scripts/test-secret-scan.py", 10),
                    ("lifecycle", "scripts/test-work-graph-dispatch.py", 10),
                )
            ],
            "external_write_used": False,
        }

    def aggregate(self, reports: list[Path], name: str = "aggregate.json") -> subprocess.CompletedProcess[str]:
        args = [sys.executable, str(SCRIPT), "aggregate", "--expected-commit", self.commit,
                "--output-root", str(self.root), "--output", str(self.root / name)]
        for report in reports:
            args.extend(("--report", str(report)))
        return subprocess.run(args, cwd=ROOT, text=True, capture_output=True, check=False)

    def write_reports(self) -> list[Path]:
        paths = []
        for platform in ("linux", "macos", "windows"):
            path = self.root / f"{platform}.json"
            path.write_text(json.dumps(self.report(platform)) + "\n", encoding="utf-8")
            paths.append(path)
        return paths

    def test_aggregate_binds_three_passed_native_lifecycles_to_expected_tree(self) -> None:
        paths = self.write_reports()
        result = self.aggregate(paths)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        aggregate = json.loads((self.root / "aggregate.json").read_text(encoding="utf-8"))
        self.assertEqual(aggregate["git_commit"], self.commit)
        self.assertEqual(aggregate["git_tree"], self.tree)
        self.assertEqual(aggregate["platforms"], ["macos", "linux", "windows"])
        self.assertFalse(aggregate["external_write_used"])

    def test_aggregate_rejects_missing_duplicate_mismatched_and_partial_evidence(self) -> None:
        paths = self.write_reports()
        variants = {
            "missing": paths[:2],
            "duplicate": [paths[0], paths[0], paths[2]],
        }
        altered = self.report("windows")
        altered["git_tree"] = "9" * 40
        (self.root / "wrong-tree.json").write_text(json.dumps(altered), encoding="utf-8")
        variants["wrong-tree"] = [paths[0], paths[1], self.root / "wrong-tree.json"]
        wrong_all = []
        for platform in ("linux", "macos", "windows"):
            altered = self.report(platform)
            altered["git_tree"] = "8" * 40
            path = self.root / f"invented-{platform}.json"
            path.write_text(json.dumps(altered), encoding="utf-8")
            wrong_all.append(path)
        variants["invented-tree"] = wrong_all
        altered = self.report("windows")
        altered["git_commit"] = "7" * 40
        (self.root / "wrong-commit.json").write_text(json.dumps(altered), encoding="utf-8")
        variants["wrong-commit"] = [paths[0], paths[1], self.root / "wrong-commit.json"]
        altered = self.report("windows")
        altered["phases"][-1]["tests_run"] = 0
        (self.root / "skipped.json").write_text(json.dumps(altered), encoding="utf-8")
        variants["skipped"] = [paths[0], paths[1], self.root / "skipped.json"]
        altered = self.report("windows")
        altered["external_write_used"] = True
        (self.root / "external.json").write_text(json.dumps(altered), encoding="utf-8")
        variants["external"] = [paths[0], paths[1], self.root / "external.json"]
        altered = self.report("windows")
        altered["phases"][-1]["command"] = ["python", "unreviewed.py"]
        (self.root / "tampered-command.json").write_text(json.dumps(altered), encoding="utf-8")
        variants["tampered-command"] = [paths[0], paths[1], self.root / "tampered-command.json"]
        altered = self.report("windows")
        altered["phases"][-1]["exit_code"] = False
        (self.root / "boolean-exit.json").write_text(json.dumps(altered), encoding="utf-8")
        variants["boolean-exit"] = [paths[0], paths[1], self.root / "boolean-exit.json"]
        altered = self.report("windows")
        altered["phases"][-1]["failures"] = [
            {"test": "test_failed", "stage": "lifecycle", "line": 1, "exception": "AssertionError"}
        ]
        (self.root / "hidden-failure.json").write_text(json.dumps(altered), encoding="utf-8")
        variants["hidden-failure"] = [paths[0], paths[1], self.root / "hidden-failure.json"]
        for name, selected in variants.items():
            with self.subTest(name=name):
                result = self.aggregate(selected, name + "-aggregate.json")
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse((self.root / (name + "-aggregate.json")).exists())

    def test_aggregate_rejects_symlinked_input_and_output(self) -> None:
        paths = self.write_reports()
        link = self.root / "linked-report.json"
        try:
            link.symlink_to(paths[2])
        except OSError:
            self.skipTest("host cannot create a symlink")
        result = self.aggregate([paths[0], paths[1], link], "linked-input-aggregate.json")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.root / "linked-input-aggregate.json").exists())
        target = self.root / "redirected.json"
        output = self.root / "linked-output.json"
        output.symlink_to(target)
        result = self.aggregate(paths, output.name)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(target.exists())

    def test_windows_work_graph_runs_beside_compatibility_and_still_gates_the_merge(self) -> None:
        # The Windows compatibility job ran 26-41 minutes (p50 35) against its 45-minute cap; the
        # work-graph lifecycle alone took about 14 of them. It runs as its own Windows job in
        # parallel, and the required aggregate job fails, rather than skips, when that job fails.
        workflow = (ROOT / ".github/workflows/verify.yml").read_text(encoding="utf-8")
        body = "\n" + workflow.split("\njobs:\n", 1)[1]
        jobs = {chunk.split(":", 1)[0]: chunk for chunk in re.split(r"\n  (?=[a-z0-9-]+:\n)", body)[1:]}
        compatibility, windows = jobs["compatibility"], jobs["windows-work-graph"]
        self.assertNotIn("Work-graph local lifecycle on native Windows", compatibility)
        self.assertNotIn("native report environment on Windows", compatibility)
        self.assertIn("runs-on: windows-latest", windows)
        self.assertIn("name: Work-graph local lifecycle on native Windows", windows)
        self.assertIn("GraphDispatchTests.test_parallel_roots_and_dependent_checkpoint", windows)
        aggregate = jobs["fvl08-release-evidence"]
        self.assertIn("needs: [compatibility, posix-guardrails, windows-work-graph, windows-long-suites]", aggregate)
        self.assertIn("if: ${{ !cancelled() }}", aggregate)
        self.assertIn("needs.windows-work-graph.result != 'success'", aggregate)
        # A step that can hang fails fast with its own name instead of eating the job's cap.
        for step in ("Work-graph local lifecycle on native Windows", "Work-graph local lifecycle on native macOS",
                     "Record native First Verified Loop evidence", "Stable release updater",
                     "Windows verifier file and network boundary", "Cross-platform autonomous state fixtures"):
            with self.subTest(step=step):
                block = workflow.split(f"- name: {step}\n", 1)[1].split("\n      - ", 1)[0]
                self.assertRegex(block, r"timeout-minutes: \d+")

    def test_the_report_environment_leaves_a_stack_trace_when_python_crashes(self) -> None:
        code = "import faulthandler; print(faulthandler.is_enabled())"
        environment = runpy.run_path(str(ROOT / "scripts/work-graph-release-evidence.py"))["environment"]()
        result = subprocess.run([sys.executable, "-c", code], env=environment, text=True,
                                capture_output=True, check=True, timeout=60)
        self.assertEqual(result.stdout.strip(), "True")

    def test_long_windows_suites_run_beside_the_compatibility_job(self) -> None:
        # In December 2026 the Windows compatibility job took 33-43 minutes against a 45-minute cap, and
        # a slow runner was cancelled at the cap in PR #123. Its longest suites run in their own job.
        workflow = (ROOT / ".github/workflows/verify.yml").read_text(encoding="utf-8")
        body = "\n" + workflow.split("\njobs:\n", 1)[1]
        jobs = {chunk.split(":", 1)[0]: chunk for chunk in re.split(r"\n  (?=[a-z0-9-]+:\n)", body)[1:]}
        self.assertIn("windows-long-suites", jobs)
        compatibility, long_suites = jobs["compatibility"], jobs["windows-long-suites"]
        self.assertIn("runs-on: windows-latest", long_suites)
        # A suite that compatibility skips on Windows must run in the other job, or no job runs it.
        skipped = {re.search(r"run: (.+)", step)[1] for step in compatibility.split("\n      - ")[1:]
                   if "if: runner.os != 'Windows'" in step}
        moved = set(re.findall(r"run: (python scripts/.+)", long_suites))
        self.assertEqual(skipped, moved)
        self.assertEqual(moved, {f"python scripts/test-{name}.py" for name in
                                 ("update", "evaluate", "eval-scenarios", "factory")})
        aggregate = jobs["fvl08-release-evidence"]
        self.assertIn("needs.windows-long-suites.result != 'success'", aggregate)

    def test_macos_compatibility_keeps_a_margin_under_its_cap(self) -> None:
        # In December 2026 the macOS compatibility job took 15-19 minutes against a 20-minute cap,
        # and a slow runner was cancelled at the cap in PR #121. With more suites it took 30 and was
        # cancelled again in PR #131.
        workflow = (ROOT / ".github/workflows/verify.yml").read_text(encoding="utf-8")
        line = next(row for row in workflow.splitlines() if "matrix.os == 'ubuntu-latest' &&" in row)
        caps = [int(number) for number in re.findall(r"\b(\d+)\b", line)]
        self.assertGreaterEqual(caps[-1], 45, line)

    def test_a_pull_request_push_starts_one_verify_run(self) -> None:
        # Each push to a pull request branch started verify twice (push and pull_request), and the
        # duplicate macOS job waited for a scarce runner and blocked PR #117 for days.
        workflow = (ROOT / ".github/workflows/verify.yml").read_text(encoding="utf-8")
        trigger = workflow.split("\non:\n", 1)[1].split("\npermissions:", 1)[0]
        self.assertIn("pull_request:", trigger)
        push = trigger.split("push:", 1)[1].split("pull_request:", 1)[0]
        self.assertIn("branches: [master]", push)
        self.assertNotIn("'**'", push)

    def test_manual_workflow_records_each_native_host_and_aggregates_matching_reports(self) -> None:
        workflow = (ROOT / ".github/workflows/verify.yml").read_text(encoding="utf-8")
        self.assertIn("os: [ubuntu-latest, macos-latest, windows-latest]", workflow)
        self.assertIn("scripts/work-graph-release-evidence.py record", workflow)
        self.assertIn("scripts/work-graph-release-evidence.py aggregate", workflow)
        self.assertIn("needs: [w2-native-evidence, compatibility, posix-guardrails]", workflow)
        self.assertIn("needs.compatibility.result == 'success'", workflow)
        self.assertIn("needs.posix-guardrails.result == 'success'", workflow)
        self.assertIn("kernel.apparmor_restrict_unprivileged_userns", workflow)
        self.assertIn("bwrap --unshare-net --ro-bind / /", workflow)
        self.assertIn("Probe actual Linux verifier policy", workflow)
        guardrails = workflow.split("  posix-guardrails:", 1)[1]
        self.assertIn("Install Linux guardrail sandbox", guardrails)
        self.assertIn("kernel.apparmor_restrict_unprivileged_userns", guardrails)
        self.assertIn("bwrap --unshare-net --ro-bind / /", guardrails)
        for host in ("Linux", "macOS", "Windows"):
            self.assertIn(f"release-evidence/work-graph-{host}.json", workflow)


if __name__ == "__main__":
    unittest.main()
