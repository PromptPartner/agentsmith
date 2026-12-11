#!/usr/bin/env python3
"""End-to-end local graph dispatch with fake native clients and real Git worktrees."""

from __future__ import annotations

import _fixture_git  # first: keeps every Git fixture out of an inherited repository
_fixture_git.isolate()
import builtins
import faulthandler
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import textwrap
import time
from typing import Any
import unittest


ROOT = Path(__file__).resolve().parent.parent
_SPEC = importlib.util.spec_from_file_location("agentsmith_dispatch_controller", ROOT / "scripts" / "autonomous-run.py")
assert _SPEC and _SPEC.loader
CONTROLLER = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(CONTROLLER)  # for process_is_live, which also works on Windows
CHILD_EXIT = re.compile(
    r"\Achild process exit=(-?[0-9]{1,5}) in (prepared|making|checking|retrying|resuming|accepted|escalated|interrupted|unknown); "
    r"exception=([A-Za-z_][A-Za-z0-9_.]{0,63}); location=(autonomous-run\.py:[1-9][0-9]{0,5}|unknown)\Z"
)
GRAPH_CALL_TIMEOUT = 180
# A graph call has stalled past its timeout on Windows CI (KNOWN-ISSUES.md, 2026-11-25). Well
# before the timeout kills the graph, this process and each fixture process under it dump the
# stack of every thread, so the next stall shows where each one waits.
HANG_DUMP_SECONDS = 150
# Prepended to each fixture launcher. The dump goes to hang-<launcher>-<pid>.txt beside it, not to
# stderr: a child that stalls on a full stderr pipe would block on its own dump too.
HANG_DUMP_PREAMBLE = textwrap.dedent('''\
    import faulthandler as _faulthandler, os as _os, time as _time
    if __name__ == "__main__" and _os.environ.get("AGENTSMITH_HANG_DUMP_AT"):
        _left = float(_os.environ["AGENTSMITH_HANG_DUMP_AT"]) - _time.time()
        if _left > 0:
            _name = "hang-%s-%d.txt" % (_os.path.basename(__file__)[:-3], _os.getpid())
            _hang_file = open(_os.path.join(_os.path.dirname(_os.path.abspath(__file__)), _name),
                              "w", encoding="utf-8")
            _faulthandler.dump_traceback_later(_left, exit=False, file=_hang_file)
    ''')


def hang_dumps(folder: Path) -> str:
    """The stacks that fixture processes dumped before a call's timeout, one block per process."""
    blocks = []
    for path in sorted(folder.glob("hang-*.txt")):
        try:
            text = path.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            continue
        if text:
            blocks.append(f"{path.stem}:\n{text[-6000:]}")
    return "\n".join(blocks)


def failed_node_diagnostics(events_path: Path, child_root: Path) -> str:
    """Bound fixture failure details to event names and controller exit signatures."""
    details: list[str] = []
    if events_path.is_file():
        for raw in events_path.read_text(encoding="utf-8").splitlines()[-12:]:
            try:
                event = json.loads(raw)
            except json.JSONDecodeError:
                continue
            kind, run_id = event.get("event"), event.get("run_id")
            if kind not in {"run_dispatched", "run_completed", "run_failed"} or run_id not in {"a", "b", "c"}:
                continue
            details.append(f"{kind}:{run_id}")
            signature = CHILD_EXIT.fullmatch(str(event.get("reason", ""))) if kind == "run_failed" else None
            if signature:
                exception_type = getattr(builtins, signature[3], None)
                exception_name = (signature[3] if isinstance(exception_type, type)
                                  and issubclass(exception_type, BaseException) else "unknown")
                details.append(f"exit={signature[1]} stage={signature[2]} "
                               f"exception={exception_name} location={signature[4]}")
    for run_id in ("a", "b", "c"):
        path = child_root / run_id / "state.json"
        if path.is_file():
            try:
                status = json.loads(path.read_text(encoding="utf-8")).get("status")
            except (json.JSONDecodeError, OSError):
                continue
            if status in {"prepared", "making", "checking", "retrying", "resuming", "accepted", "escalated", "interrupted"}:
                details.append(f"child:{run_id}:{status}")
    return " ".join(details)[:999]


def git(repo: Path, *arguments: str) -> str:
    result = subprocess.run(["git", *arguments], cwd=repo, text=True, capture_output=True, check=True)
    return result.stdout.strip()


class GraphDispatchTests(unittest.TestCase):
    def test_failed_node_diagnostics_exclude_paths_and_raw_output(self) -> None:
        with tempfile.TemporaryDirectory(prefix="agentsmith graph diagnostics ") as temporary:
            root = Path(temporary)
            (root / "events.jsonl").write_text(json.dumps({
                "event": "run_failed", "run_id": "b",
                "reason": "child process exit=1 in making; exception=PermissionError; "
                          "location=autonomous-run.py:315",
            }) + "\n" + json.dumps({
                "event": "run_completed", "run_id": "a", "reason": "/private/secret raw output",
            }) + "\n" + json.dumps({
                "event": "run_failed", "run_id": "c",
                "reason": "child process exit=1 in making; exception=ghp_secret; location=unknown",
            }) + "\n", encoding="utf-8")
            child = root / "b" / "state.json"
            child.parent.mkdir()
            child.write_text(json.dumps({"status": "making", "reason": "ghp_secret /private/secret"}),
                             encoding="utf-8")
            details = failed_node_diagnostics(root / "events.jsonl", root)
            self.assertIn("exit=1", details)
            self.assertIn("PermissionError", details)
            self.assertIn("autonomous-run.py:315", details)
            self.assertIn("run_failed:b", details)
            self.assertIn("child:b:making", details)
            self.assertNotIn("ghp_secret", details)
            self.assertNotIn("/private/secret", details)
            self.assertLess(len(details), 1000)

    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory(prefix="agentsmith graph dispatch ")
        self.addCleanup(self.temporary.cleanup)
        self.repo = Path(self.temporary.name).resolve() / "repo"
        self.repo.mkdir()
        git(self.repo, "init", "-q")
        git(self.repo, "config", "user.name", "Harness Test")
        git(self.repo, "config", "user.email", "user@example.com")
        # A passed calibration of the fixture checker, so its acceptances gate instead of waiting for a human.
        CONTROLLER.write_json(
            CONTROLLER.calibration_path(self.repo, "claude", "fixture-model", "high"),
            CONTROLLER.calibration_record(
                {"runtime": "claude", "model": "fixture-model", "effort": "high"},
                [{"label": "clean", "expected": "accepted", "verdict": "accepted", "correct": True},
                 {"label": "defect", "expected": "rejected", "verdict": "rejected", "correct": True}],
                client_version="fixture", usage={"claude_cost_usd": 0.0, "codex_tokens_used": 0}))
        spec = self.repo / "docs/specs/accepted.md"
        spec.parent.mkdir(parents=True)
        spec.write_text(
            "---\nstatus: accepted\ndecision_ticket: DEC-1\naccepted_by: Test Operator\n"
            "accepted_at: 2026-09-21\n---\n# Fixture\n", encoding="utf-8",
        )
        fake = Path(self.temporary.name) / "fake"
        fake.mkdir()
        (fake / "codex-home").mkdir()
        (fake / "codex-home" / "auth.json").write_text('{"auth_mode":"chatgpt"}', encoding="utf-8")
        # Test-only launchers keep fake-client lifecycle coverage independent of
        # native role support. Real Git and the platform verifier still execute.
        self.controller_cli = fake / "controller.py"
        self.controller_cli.write_text(HANG_DUMP_PREAMBLE + textwrap.dedent(f'''\
            import importlib.util
            from pathlib import Path
            import sys
            from unittest import mock
            sys.path.insert(0, {str(ROOT)!r})
            def load_controller():
                spec = importlib.util.spec_from_file_location("fixture_controller", {str(ROOT / "scripts/autonomous-run.py")!r})
                controller = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(controller)
                original_guard = controller.require_native_role_sandbox
                if "--probe-native-policy" in sys.argv:
                    with mock.patch.object(controller.sys, "platform", "win32"):
                        original_guard()
                    raise AssertionError("production guard accepted unsupported host")
                controller.require_native_role_sandbox = lambda: None
                real_verify = controller.sandboxed_verify
                def timed_verify(command, cwd, timeout, env, **kwargs):
                    # Log every host verifier probe; optionally make it slow and machine-wide
                    # serialised, as the Windows AppContainer verifier is.
                    if Path(cwd).name != "probe":
                        return real_verify(command, cwd, timeout, env, **kwargs)
                    import os, time
                    here = Path(__file__).parent
                    slow = (here / "slow-verifier-probe").is_file()
                    delay = float((here / "slow-verifier-probe").read_text(encoding="utf-8") or 5) if slow else 0
                    began = time.monotonic()
                    while slow:
                        try:
                            os.close(os.open(here / "probe.lock", os.O_CREAT | os.O_EXCL))
                            break
                        except FileExistsError:
                            time.sleep(0.05)
                    try:
                        if slow:
                            time.sleep(delay)
                        result = real_verify(command, cwd, timeout, env, **kwargs)
                        if (here / "slow-host").is_file():  # a loaded host: the real work is slow too
                            time.sleep(float((here / "slow-host").read_text(encoding="utf-8")))
                        return result
                    finally:
                        if slow:
                            (here / "probe.lock").unlink()
                        with (here / "preflight.log").open("a", encoding="utf-8") as log:
                            log.write(f"pid={{os.getpid()}} start={{began}} end={{time.monotonic()}}\\n")
                controller.sandboxed_verify = timed_verify
                real_preflight = controller.preflight_sandboxes
                def slow_preflight(*args, **kwargs):
                    # On a loaded host a child's start (process, Git phases, worktree) is slow as well.
                    slow_host = Path(__file__).parent / "slow-host"
                    if slow_host.is_file():
                        import time
                        time.sleep(3 * float(slow_host.read_text(encoding="utf-8")))
                    return real_preflight(*args, **kwargs)
                controller.preflight_sandboxes = slow_preflight
                return controller
            if __name__ == "__main__":
                early_exit = Path(__file__).parent / "early-exit-a"
                if (early_exit.is_file() and len(sys.argv) > 2
                        and sys.argv[1] == "start" and Path(sys.argv[2]).stem == "a"):
                    import time
                    starts = Path(__file__).parent / "starts.log"
                    deadline = time.monotonic() + 10
                    while time.monotonic() < deadline:
                        if starts.is_file() and any(line.startswith("b ") for line in starts.read_text().splitlines()):
                            print("RunError: configured early child exit", file=sys.stderr)
                            raise SystemExit(2)
                        time.sleep(0.02)
                    raise SystemExit("independent peer never entered maker fixture")
                controller = load_controller()
                raise SystemExit(controller.main())
            '''), encoding="utf-8")
        self.graph_cli = fake / "graph.py"
        self.graph_cli.write_text(HANG_DUMP_PREAMBLE + textwrap.dedent(f'''\
            import sys
            from pathlib import Path
            sys.path.insert(0, {str(ROOT)!r})
            import agentsmith
            import work_graph
            import controller
            work_graph._controller_source = lambda: Path({str(self.controller_cli)!r})
            work_graph._controller = controller.load_controller
            try:
                raise SystemExit(agentsmith.run())
            except agentsmith.CliError as exc:
                print(f"[error] {{exc}}", file=sys.stderr)
                raise SystemExit(2)
            '''), encoding="utf-8")
        self.fake_client = fake / "agent.py"
        self.fake_client.write_text(textwrap.dedent('''\
            import json
            from pathlib import Path
            import re
            import subprocess
            import sys
            import time

            argv = sys.argv[1:]
            prompt = argv[-1]
            match = re.search(r"Run ([A-Za-z0-9_-]+) for implementation ticket", prompt)
            if match is None:
                raise SystemExit("missing run identity")
            run_id = match.group(1)
            checker = "You are the independent checker" in prompt
            receipt_path = Path(argv[argv.index("-o") + 1]) if "-o" in argv else None
            changed = "src/shared.txt" if (Path(__file__).parent / "shared-mode").is_file() else f"src/{run_id}/change.txt"
            if (Path(__file__).parent / "migration-mode").is_file():
                # A migration takes the number the controller reserved for this run, as a maker should.
                reserved = re.search(r"the next free number in db/migrations/ is ([0-9]+)", prompt)
                if reserved is None:
                    raise SystemExit("no migration number reserved")
                changed = f"db/migrations/{reserved.group(1)}_{run_id}.sql"
            if not checker:
                infra_run = Path(__file__).parent / "infra-run.txt"
                if infra_run.is_file() and infra_run.read_text(encoding="utf-8").strip() == run_id:
                    # A client network failure before any receipt, every time: the breaker trips.
                    print(json.dumps({"type": "error", "message": "stream disconnected before completion"}))
                    raise SystemExit(1)
                failed_run = Path(__file__).parent / "fail-run.txt"
                if failed_run.is_file() and failed_run.read_text(encoding="utf-8").strip() == run_id:
                    raise SystemExit("configured fake maker failure")
                if run_id == "c" and not (Path("src/a/change.txt").is_file() and Path("src/b/change.txt").is_file()):
                    raise SystemExit("dependent node did not inherit predecessors")
                (Path(__file__).parent / "starts.log").open("a", encoding="utf-8").write(f"{run_id} {time.monotonic()}\\n")
                delay = Path(__file__).parent / "sleep-seconds.txt"
                time.sleep(float(delay.read_text(encoding="utf-8")) if delay.is_file() else 1.0)
                (Path(__file__).parent / "finishes.log").open("a", encoding="utf-8").write(f"{run_id} {time.monotonic()}\\n")
                path = Path(changed)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(run_id + "\\n", encoding="utf-8")
                subprocess.run(["git", "add", changed], check=True)
                committed = subprocess.run(["git", "commit", "-qm", "test: fake maker"],
                                           capture_output=True, text=True)
                if committed.returncode:
                    raise SystemExit("fake maker commit failed: " + (committed.stderr + committed.stdout).strip())
            commit = subprocess.run(["git", "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
            status = "accepted" if checker else "completed"
            receipt = {"status": status, "summary": ("VERDICT: " + status.upper() + "\\n## Summary\\n- fake role change\\n- ran the verifier\\n- nothing else"
                          + ("" if checker else "\\n## Assumptions without authority\\n- none")), "commit": commit,
                       "changed_paths": [changed],
                       "evidence": ["fake test evidence"] if not checker else [
                           "verification passed :: " + re.search(r"attempt-[0-9]+-verify[.]txt", prompt).group(0)
                           + " :: fixture verification passed"],
                       "unresolved": [], "next_state": status}
            if receipt_path is not None:
                receipt_path.write_text(json.dumps(receipt), encoding="utf-8")
                print(json.dumps({"type": "turn.completed", "usage": {"input_tokens": 3, "output_tokens": 2}}))
            else:
                print(json.dumps({"type": "result", "total_cost_usd": 0.01, "structured_output": receipt}))
            '''), encoding="utf-8")
        self.environment = {
            **os.environ,
            "AGENTSMITH_CODEX_BIN": str(self.fake_client),
            "AGENTSMITH_CLAUDE_BIN": str(self.fake_client),
            "CODEX_HOME": str(fake / "codex-home"),
        }
        nodes = []
        for run_id, dependencies in (("a", []), ("b", []), ("c", ["a", "b"])):
            manifest = json.loads((ROOT / "templates/autonomous-run.json").read_text(encoding="utf-8"))
            for role in manifest["roles"].values():
                role["model"] = "fixture-model"
            manifest.update(run_id=run_id, spec_path="docs/specs/accepted.md", implementation_ticket=f"IMP-{run_id}")
            manifest["scope"]["allowed_paths"] = [f"src/{run_id}/**"]
            manifest["verify"]["command"] = (
                f'"{sys.executable}" -c "from pathlib import Path; assert Path(\'src/{run_id}/change.txt\').is_file(); '
                f'print(\'fixture verification passed\')"'
            )
            manifest["limits"].update(wall_minutes=2, codex_goal_tokens=1000, claude_max_usd=1)
            path = self.repo / ".harness/runs" / f"{run_id}.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            payload = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode()
            path.write_bytes(payload)
            nodes.append({"run_id": run_id, "manifest_path": path.relative_to(self.repo).as_posix(),
                          "manifest_sha256": hashlib.sha256(payload).hexdigest(), "depends_on": dependencies})
        graph = {"schema_version": 1, "graph_id": "dispatch-fixture", "max_parallel": 2,
                 "integration_order": ["a", "b", "c"], "nodes": nodes}
        self.graph_path = ".harness/work-graph.json"
        (self.repo / self.graph_path).write_bytes((json.dumps(graph, indent=2) + "\n").encode("utf-8"))
        (self.repo / ".harness/verify.conf").write_text(
            f"combined :: \"{sys.executable}\" -c \"from pathlib import Path; assert all(Path('src/' + node + '/change.txt').is_file() for node in ('a', 'b', 'c'))\"\n",
            encoding="utf-8",
        )
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-qm", "test: accepted graph")
        committed_graph = subprocess.run(["git", "show", f"HEAD:{self.graph_path}"],
                                         cwd=self.repo, capture_output=True, check=True).stdout
        self.assertEqual((self.repo / self.graph_path).read_bytes(), committed_graph,
                         "fixture graph must match its committed contract bytes")
        self.addCleanup(self._remove_worktrees)
        # AGENTSMITH_TEST_SLOW_PROBE=<seconds> makes every graph's verifier probe that slow and
        # machine-wide serialised, as on Windows, to prove no start window depends on its speed.
        if os.environ.get("AGENTSMITH_TEST_SLOW_PROBE"):
            (fake / "slow-verifier-probe").write_text(os.environ["AGENTSMITH_TEST_SLOW_PROBE"],
                                                      encoding="utf-8")

    def _remove_worktrees(self) -> None:
        for path in (self.repo.parent / "repo-a", self.repo.parent / "repo-b", self.repo.parent / "repo-c",
                     self.repo.parent / "repo-dispatch-fixture-checkpoint-c",
                     self.repo.parent / "repo-dispatch-fixture-candidate-001"):
            if path.exists():
                subprocess.run(["git", "worktree", "remove", "--force", str(path)], cwd=self.repo,
                               capture_output=True, check=False)

    def start_graph_in_background(self) -> subprocess.Popen[str]:
        running = subprocess.Popen(
            [sys.executable, str(self.graph_cli), "graph", "start", "--graph", self.graph_path,
             "--target", str(self.repo), "--json"],
            cwd=self.repo, env=self.environment, text=True,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )

        self.addCleanup(self.reap_graph, running)
        return running

    def reap_graph(self, running: subprocess.Popen[str]) -> None:
        if running.poll() is None:
            # Stop the children first: a killed graph leaves child controllers holding the
            # repository open, and Windows then cannot remove the fixture folder.
            self.invoke("stop", diagnose_unexpected=False)
            running.kill()
        running.communicate()
        self.wait_for_child_processes()

    def child_pids(self) -> set[int]:
        """Controller and role processes the graph's children recorded."""
        pids: set[int] = set()
        for run_dir in (self.repo / ".git/agentsmith-runs").glob("*"):
            for name, key in (("controller.lock", "pid"), ("state.json", "active_pid"), ("state.json", "controller_pid")):
                try:
                    value = json.loads((run_dir / name).read_text(encoding="utf-8")).get(key)
                except (OSError, ValueError, AttributeError):
                    continue
                if isinstance(value, int) and value > 0:
                    pids.add(value)
        return pids

    def wait_for_child_processes(self, timeout: float = 60) -> None:
        """Windows keeps a folder in use while any process still has a file or its working
        directory there (WinError 32), and `stop` waits only 5 s for a controller. Wait until
        every recorded child process has exited before the fixture folder is removed."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline and any(CONTROLLER.process_is_live(pid) for pid in self.child_pids()):
            time.sleep(0.1)

    def probe_timing(self) -> str:
        log = self.fake_client.parent / "preflight.log"
        return log.read_text(encoding="utf-8").strip() if log.is_file() else "none"

    def host_slowness(self) -> float:
        """Seconds the graph's verifier probe took beyond any planted delay: how slow this host is
        right now. About 0.1 s on an idle macOS or Linux runner; 8.8 s on the Windows runner of
        run 42258417688."""
        log = self.fake_client.parent / "preflight.log"
        planted_file = self.fake_client.parent / "slow-verifier-probe"
        planted = float(planted_file.read_text(encoding="utf-8") or 5) if planted_file.is_file() else 0.0
        try:
            last = log.read_text(encoding="utf-8").strip().splitlines()[-1]
            fields = dict(item.split("=", 1) for item in last.split())
            return max(0.0, float(fields["end"]) - float(fields["start"]) - planted)
        except (OSError, IndexError, KeyError, ValueError):
            return 0.0

    def timeline(self) -> str:
        """Graph events, child states and events, and maker starts, for a failure message."""
        lines = [f"probes: {self.probe_timing()}", f"host slowness: {self.host_slowness():.1f} s"]
        events = self.repo / ".git/agentsmith-graphs/dispatch-fixture/events.jsonl"
        if events.is_file():
            lines += ["graph events:", *events.read_text(encoding="utf-8").splitlines()]
        for state_path in sorted((self.repo / ".git/agentsmith-runs").glob("*/state.json")):
            try:
                state = json.loads(state_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            lines.append(f"{state_path.parent.name}: {state.get('status')} {state.get('stage')} "
                         f"updated {state.get('updated_at')}: {state.get('reason')}")
            child_events = state_path.parent / "events.jsonl"
            if child_events.is_file():
                lines += [f"  {line}" for line in child_events.read_text(encoding="utf-8").splitlines()[-12:]]
        starts = self.fake_client.parent / "starts.log"
        lines.append("maker starts: " + (starts.read_text(encoding="utf-8").strip() if starts.is_file() else "none"))
        return "\n".join(lines)

    def wait_after_graph_probe(self, running: subprocess.Popen[str], done: Any, window: float,
                               failure: str) -> None:
        """A window measured from `graph start` begins after the graph's one verifier probe,
        which can take longer than dispatch itself on Windows. It also grows with how slow the
        host is right now: from the probe to a maker start, a child runs about four steps of the
        probe's own kind (its controller process, Git phases, the worktree, the maker process), so
        the window adds four times the probe's unplanted time."""
        preflight = self.fake_client.parent / "preflight.log"
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline and not preflight.is_file() and running.poll() is None:
            time.sleep(0.05)
        window += 4 * self.host_slowness()
        deadline = time.monotonic() + window
        while time.monotonic() < deadline and not done():
            time.sleep(0.05)
        self.assertTrue(done(), f"{failure} within {window:.1f} s of the graph's verifier probe\n"
                                f"{self.timeline()}")

    def timeout_report(self, action: str, stalled: subprocess.TimeoutExpired) -> str:
        """A stalled call's partial output, timeline and the stacks its processes dumped."""
        partial = stalled.stderr or b""
        partial = partial.decode("utf-8", errors="replace") if isinstance(partial, bytes) else partial
        return (f"graph {action} did not finish within {stalled.timeout:g} s\n"
                f"graph stderr so far:\n{partial[-4000:]}\n{self.timeline()}\n"
                f"stack dumps:\n{hang_dumps(self.fake_client.parent) or 'none'}")

    def invoke(self, action: str, *, diagnose_unexpected: bool = True) -> subprocess.CompletedProcess[str]:
        faulthandler.dump_traceback_later(HANG_DUMP_SECONDS, exit=False)
        environment = {**self.environment, "AGENTSMITH_HANG_DUMP_AT": f"{time.time() + HANG_DUMP_SECONDS:.3f}"}
        try:
            result = subprocess.run(
                [sys.executable, str(self.graph_cli), "graph", action, "--graph", self.graph_path,
                 "--target", str(self.repo), "--json"], cwd=self.repo, env=environment,
                text=True, capture_output=True, check=False, timeout=GRAPH_CALL_TIMEOUT,
            )
        except subprocess.TimeoutExpired as stalled:
            raise AssertionError(self.timeout_report(action, stalled)) from stalled
        finally:
            faulthandler.cancel_dump_traceback_later()
        if diagnose_unexpected and action in {"start", "resume"} and result.returncode:
            events = self.repo / ".git/agentsmith-graphs/dispatch-fixture/events.jsonl"
            if events.is_file():
                result.stderr += "\nGraph events:\n" + events.read_text(encoding="utf-8")
            child_root = self.repo / ".git/agentsmith-runs"
            for state_path in sorted(child_root.glob("*/state.json")):
                state = json.loads(state_path.read_text(encoding="utf-8"))
                result.stderr += f"\n{state_path.parent.name}: {state.get('status')}: {state.get('reason')}\n"
                for verify_path in sorted(state_path.parent.glob("attempt-*-verify.txt")):
                    result.stderr += f"{verify_path.name}: {verify_path.read_text(encoding='utf-8')[:1000]}\n"
            base = subprocess.run(["git", "status", "--porcelain=v1", "--untracked-files=all"],
                                  cwd=self.repo, env=self.environment, text=True,
                                  capture_output=True, check=False)
            result.stderr += f"repository Git status: {base.stdout[:1000]}{base.stderr[:300]}\n"
            for run_id in ("a", "b", "c"):
                worktree = self.repo.parent / f"repo-{run_id}"
                if worktree.is_dir():
                    dirty = subprocess.run(["git", "status", "--porcelain=v1", "--untracked-files=all"],
                                           cwd=worktree, env=self.environment, text=True,
                                           capture_output=True, check=False)
                    result.stderr += f"{run_id} Git status: {dirty.stdout[:1000]}{dirty.stderr[:300]}\n"
        return result

    def test_fixture_wrapper_preserves_production_unsupported_host_refusal(self) -> None:
        probe = subprocess.run(
            [sys.executable, str(self.controller_cli), "--probe-native-policy"],
            cwd=self.repo, env=self.environment, text=True, capture_output=True,
            check=False, timeout=10,
        )
        self.assertNotEqual(probe.returncode, 0)
        self.assertIn("no supported fail-closed trusted-state sandbox", probe.stderr)
        self.assertFalse((self.repo / ".git/agentsmith-runs").exists())
        self.assertFalse((self.fake_client.parent / "starts.log").exists())

    def test_fixture_process_dumps_its_stack_before_the_call_times_out(self) -> None:
        folder = self.fake_client.parent
        for launcher in (self.controller_cli, self.graph_cli):
            self.assertTrue(launcher.read_text(encoding="utf-8").startswith(HANG_DUMP_PREAMBLE), launcher.name)
        waiter = folder / "waiter.py"
        waiter.write_text(HANG_DUMP_PREAMBLE + textwrap.dedent('''\
            import time
            def wait_in_the_stalled_step():
                time.sleep(3)
            if __name__ == "__main__":
                wait_in_the_stalled_step()
            '''), encoding="utf-8")
        subprocess.run([sys.executable, str(waiter)], env=self.environment, check=True, timeout=30)
        self.assertEqual(list(folder.glob("hang-*.txt")), [], "no dump is armed without the variable")
        armed = {**self.environment, "AGENTSMITH_HANG_DUMP_AT": f"{time.time() + 0.5:.3f}"}
        subprocess.run([sys.executable, str(waiter)], env=armed, check=True, timeout=30)
        dumps = hang_dumps(folder)
        self.assertIn("hang-waiter-", dumps)
        self.assertIn("wait_in_the_stalled_step", dumps)

    def test_timeout_report_carries_partial_output_and_stack_dumps(self) -> None:
        (self.fake_client.parent / "hang-graph-4242.txt").write_text(
            'Thread 0x1 (most recent call first):\n  File "graph.py", line 9 in stalled_step\n',
            encoding="utf-8")
        (self.fake_client.parent / "hang-controller-4343.txt").write_text("", encoding="utf-8")
        stalled = subprocess.TimeoutExpired(["graph", "start"], GRAPH_CALL_TIMEOUT, stderr=b"partial graph output")
        report = self.timeout_report("start", stalled)
        self.assertIn(f"graph start did not finish within {GRAPH_CALL_TIMEOUT} s", report)
        self.assertIn("partial graph output", report)
        self.assertIn("hang-graph-4242:", report)
        self.assertIn("stalled_step", report)
        self.assertNotIn("hang-controller-4343", report, "an unfired dump file adds nothing")
        self.assertIn("maker starts: none", report)

    def test_autonomy_pause_refuses_graph_start_before_any_state(self) -> None:
        (self.repo / ".harness/AUTONOMY_PAUSED").write_text("paused for review\n", encoding="utf-8")
        started = self.invoke("start", diagnose_unexpected=False)
        self.assertNotEqual(started.returncode, 0)
        self.assertIn("autonomy is paused", started.stdout + started.stderr)
        self.assertFalse((self.repo / ".git/agentsmith-graphs/dispatch-fixture").exists())
        self.assertFalse((self.fake_client.parent / "starts.log").exists())

    def test_any_case_of_the_pause_marker_pauses_start_and_keeps_status_readable(self) -> None:
        (self.repo / ".harness/autonomy_paused").write_text("paused\n", encoding="utf-8")
        status = self.invoke("status", diagnose_unexpected=False)
        self.assertEqual(status.returncode, 0, status.stdout + status.stderr)
        started = self.invoke("start", diagnose_unexpected=False)
        self.assertNotEqual(started.returncode, 0)
        self.assertIn("autonomy is paused", started.stdout + started.stderr)
        self.assertFalse((self.fake_client.parent / "starts.log").exists())

    def test_parallel_roots_and_dependent_checkpoint(self) -> None:
        # Overlap is only observable while a maker still runs when its sibling starts. The 1 s default
        # was shorter than the dispatch gap on a loaded Windows runner, so give each maker 4 s.
        (self.fake_client.parent / "sleep-seconds.txt").write_text("4", encoding="utf-8")
        # The host verifier probe is slow and serialised on Windows; roots must still overlap.
        (self.fake_client.parent / "slow-verifier-probe").touch()
        started = self.invoke("start")
        self.assertEqual(started.returncode, 0, started.stdout + started.stderr)
        status = self.invoke("status")
        self.assertEqual(status.returncode, 0, status.stderr)
        report = json.loads(status.stdout)
        self.assertEqual(report["status"], "completed", started.stdout + started.stderr + json.dumps(report))
        self.assertEqual({node["run_id"]: node["status"] for node in report["nodes"]},
                         {"a": "completed", "b": "completed", "c": "completed"})
        # The fixture commits no risk policy, so every accepted child records the tier human.
        self.assertEqual({node["run_id"]: node.get("risk_tier") for node in report["nodes"]},
                         {"a": "human", "b": "human", "c": "human"})
        child = self.repo.parent / "repo-c"
        self.assertEqual((child / "src/a/change.txt").read_text(encoding="utf-8"), "a\n")
        self.assertEqual((child / "src/b/change.txt").read_text(encoding="utf-8"), "b\n")
        starts = {
            name: float(value) for name, value in (
                line.split() for line in (self.fake_client.parent / "starts.log").read_text().splitlines()
            )
        }
        finishes = {
            name: float(value) for name, value in (
                line.split() for line in (self.fake_client.parent / "finishes.log").read_text().splitlines()
            )
        }
        preflight = self.fake_client.parent / "preflight.log"
        timeline = f"maker starts {starts}; maker finishes {finishes}; verifier probes: {self.probe_timing()}"
        self.assertLess(max(starts["a"], starts["b"]), min(finishes["a"], finishes["b"]), timeline)
        self.assertGreater(starts["c"], max(finishes["a"], finishes["b"]), timeline)
        probes = preflight.read_text(encoding="utf-8").splitlines() if preflight.is_file() else []
        self.assertEqual(len(probes), 1, "the graph probes the host verifier once: " + timeline)
        self.assertEqual(git(self.repo, "status", "--porcelain"), "")

    def test_early_child_exit_retains_live_independent_peer_acceptance(self) -> None:
        (self.fake_client.parent / "early-exit-a").touch()
        (self.fake_client.parent / "sleep-seconds.txt").write_text("4", encoding="utf-8")
        started = self.invoke("start")
        self.assertEqual(started.returncode, 2, started.stdout + started.stderr)
        report = json.loads(self.invoke("status").stdout)
        self.assertEqual({node["run_id"]: node["status"] for node in report["nodes"]},
                         {"a": "failed", "b": "completed", "c": "blocked"},
                         started.stdout + started.stderr)
        self.assertFalse((self.repo / ".git/agentsmith-runs/a/state.json").exists())
        peer = json.loads((self.repo / ".git/agentsmith-runs/b/state.json").read_text())
        self.assertEqual(peer["status"], "accepted")
        graph = json.loads((self.repo / ".git/agentsmith-graphs/dispatch-fixture/state.json").read_text())
        failed = [item for item in graph["dispatches"] if item.get("launch_failed")]
        self.assertEqual([item["run_id"] for item in failed], ["a"])
        self.assertFalse((self.repo.parent / "repo-c").exists())

    def test_failed_node_blocks_descendant_but_not_independent_peer(self) -> None:
        (self.fake_client.parent / "fail-run.txt").write_text("b", encoding="utf-8")
        started = self.invoke("start", diagnose_unexpected=False)
        details = failed_node_diagnostics(
            self.repo / ".git/agentsmith-graphs/dispatch-fixture/events.jsonl",
            self.repo / ".git/agentsmith-runs",
        )
        self.assertEqual(started.returncode, 2, details)
        report = json.loads(self.invoke("status").stdout)
        self.assertEqual({node["run_id"]: node["status"] for node in report["nodes"]},
                         {"a": "completed", "b": "failed", "c": "blocked"}, details)
        self.assertFalse((self.repo.parent / "repo-c").exists())

    def test_repeated_infrastructure_failure_stops_new_child_launches(self) -> None:
        # Three independent nodes, one at a time: once a child stops on its circuit breaker the
        # host is suspect, so the graph must not start the next child on it.
        graph_file = self.repo / self.graph_path
        graph = json.loads(graph_file.read_text(encoding="utf-8"))
        graph["max_parallel"] = 1
        for node in graph["nodes"]:
            node["depends_on"] = []
        graph_file.write_bytes((json.dumps(graph, indent=2) + "\n").encode("utf-8"))
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-qm", "test: independent nodes, one at a time")
        (self.fake_client.parent / "infra-run.txt").write_text("a", encoding="utf-8")
        started = self.invoke("start", diagnose_unexpected=False)
        self.assertNotEqual(started.returncode, 0, started.stdout + started.stderr)
        child = json.loads((self.repo / ".git/agentsmith-runs/a/state.json").read_text(encoding="utf-8"))
        self.assertEqual((child["status"], child.get("infrastructure_stop")), ("escalated", "network"))
        for run_id in ("b", "c"):
            self.assertFalse((self.repo / ".git/agentsmith-runs" / run_id / "state.json").exists(),
                             f"{run_id} started after the breaker stopped a child")
        directory = self.repo / ".git/agentsmith-graphs/dispatch-fixture"
        graph_state = json.loads((directory / "state.json").read_text(encoding="utf-8"))
        self.assertEqual(graph_state["status"], "blocked")
        events = [json.loads(line) for line in (directory / "events.jsonl").read_text(encoding="utf-8").splitlines()]
        halted = [event for event in events if event["event"] == "graph_halted"]
        self.assertEqual(len(halted), 1, events)
        self.assertIn("infrastructure failure (network)", halted[0]["reason"])

    def test_stop_then_resume_preserves_partial_work_and_limits(self) -> None:
        (self.fake_client.parent / "sleep-seconds.txt").write_text("20", encoding="utf-8")
        running = self.start_graph_in_background()
        common = Path(git(self.repo, "rev-parse", "--git-common-dir"))
        if not common.is_absolute():
            common = self.repo / common
        state_path = common / "agentsmith-graphs" / "dispatch-fixture" / "state.json"
        self.wait_after_graph_probe(running, (self.fake_client.parent / "starts.log").is_file, 15,
                                    "child maker did not start")
        duplicate = self.invoke("start")
        self.assertEqual(duplicate.returncode, 2, duplicate.stdout + duplicate.stderr)
        self.assertIn("already has local state", duplicate.stderr)
        stopped = self.invoke("stop")
        graph_output = running.communicate(timeout=1) if running.poll() is not None else ("", "")
        child_details = []
        for run_id in ("a", "b"):
            child_path = common / "agentsmith-runs" / run_id / "state.json"
            if child_path.is_file():
                child_details.append(child_path.read_text(encoding="utf-8"))
        self.assertEqual(stopped.returncode, 0,
                         stopped.stdout + stopped.stderr +
                         f" graph_process={running.poll()} graph_output={graph_output} child={child_details} graph_state={state_path.read_text(encoding='utf-8')}")
        running.communicate(timeout=15)
        self.assertTrue(state_path.is_file())
        saved = json.loads(state_path.read_text(encoding="utf-8"))
        self.assertTrue(saved["stop_requested"])
        self.assertEqual(saved["status"], "stopped")
        dirty = self.repo.parent / "repo-a" / "research-notes.md"
        dirty.write_text("retain me\n", encoding="utf-8")
        refused = self.invoke("resume")
        self.assertEqual(refused.returncode, 2, refused.stdout + refused.stderr)
        self.assertEqual(json.loads(state_path.read_text(encoding="utf-8"))["status"], "stopped")
        self.assertEqual(dirty.read_text(encoding="utf-8"), "retain me\n")
        dirty.unlink()
        (self.fake_client.parent / "sleep-seconds.txt").unlink()
        # The controller checks this owner with OpenProcess on Windows. os.kill
        # sends a signal there, so the fixture uses an out-of-range test PID.
        stale_pid = 99_999_999
        (state_path.parent / "LOCK").write_text(
            json.dumps({"graph_id": "dispatch-fixture", "pid": stale_pid,
                        "token": "0" * 32}), encoding="utf-8",
        )
        resumed = self.invoke("resume")
        self.assertEqual(resumed.returncode, 0, resumed.stdout + resumed.stderr)
        self.assertFalse((state_path.parent / "LOCK").exists())
        report = json.loads(self.invoke("status").stdout)
        self.assertEqual(report["status"], "completed")
        self.assertEqual(len(json.loads(state_path.read_text(encoding="utf-8"))["dispatches"]), 3)

    def test_cleanup_preview_retains_foreign_and_source_artifacts(self) -> None:
        started = self.invoke("start")
        self.assertEqual(started.returncode, 0, started.stdout + started.stderr)
        foreign = self.repo.parent / "repo-user-research"
        foreign.mkdir()
        (foreign / "notes.md").write_text("retain me\n", encoding="utf-8")
        preview = subprocess.run(
            [sys.executable, str(self.graph_cli), "graph", "cleanup", "--preview",
             "--graph", self.graph_path, "--target", str(self.repo), "--json"],
            cwd=self.repo, env=self.environment, text=True, capture_output=True, check=False,
        )
        self.assertEqual(preview.returncode, 0, preview.stdout + preview.stderr)
        self.assertTrue(foreign.is_dir())
        self.assertEqual((foreign / "notes.md").read_text(encoding="utf-8"), "retain me\n")
        self.assertIn("repo-a", preview.stdout)
        self.assertNotIn("repo-user-research", preview.stdout)

    def test_reaping_a_running_graph_waits_for_its_child_processes(self) -> None:
        running = self.start_graph_in_background()
        self.wait_after_graph_probe(running, (self.fake_client.parent / "starts.log").is_file, 15,
                                    "no maker started")
        self.assertTrue(self.child_pids())
        self.reap_graph(running)
        self.assertEqual([pid for pid in self.child_pids() if CONTROLLER.process_is_live(pid)], [])

    def test_start_window_grows_with_a_slow_host(self) -> None:
        # Windows run 42258417688: the graph's verifier probe took 8.8 s beyond its planted 16 s, and
        # no maker started within a fixed 15 s after it. On a slow host every step from the probe to
        # a maker start is slow too; the fixture makes the probe and each child's start slow alike.
        (self.fake_client.parent / "slow-host").write_text("5", encoding="utf-8")
        running = self.start_graph_in_background()
        self.wait_after_graph_probe(running, (self.fake_client.parent / "starts.log").is_file, 15,
                                    "no maker started")

    def test_changed_graph_contract_cannot_resume_stopped_run(self) -> None:
        (self.fake_client.parent / "sleep-seconds.txt").write_text("4", encoding="utf-8")
        # The graph's one host verifier probe can take long on Windows before any dispatch.
        (self.fake_client.parent / "slow-verifier-probe").write_text("16", encoding="utf-8")
        running = self.start_graph_in_background()
        self.wait_after_graph_probe(running, (self.fake_client.parent / "starts.log").is_file, 15,
                                    "no maker started")
        stopped = self.invoke("stop")
        self.assertEqual(stopped.returncode, 0, stopped.stdout + stopped.stderr)
        running.communicate(timeout=15)
        graph_path = self.repo / self.graph_path
        graph = json.loads(graph_path.read_text(encoding="utf-8"))
        graph["max_parallel"] = 1
        graph_path.write_bytes((json.dumps(graph, indent=2) + "\n").encode("utf-8"))
        git(self.repo, "add", self.graph_path)
        git(self.repo, "commit", "-qm", "test: changed graph contract")
        refused = self.invoke("resume")
        self.assertEqual(refused.returncode, 2, refused.stdout + refused.stderr)
        self.assertIn("contract", refused.stderr)
        started_ids = {line.split()[0] for line in
                       (self.fake_client.parent / "starts.log").read_text(encoding="utf-8").splitlines()
                       if line.strip()}
        self.assertTrue(started_ids, "the stop fixture must observe a started maker")
        for run_id in started_ids:
            self.assertTrue((self.repo.parent / f"repo-{run_id}").is_dir(),
                            f"started maker {run_id} lost its source worktree")

    def test_explicit_cleanup_removes_only_clean_graph_worktree(self) -> None:
        started = self.invoke("start")
        self.assertEqual(started.returncode, 0, started.stdout + started.stderr)
        checkpoint = self.repo.parent / "repo-dispatch-fixture-checkpoint-c"
        self.assertTrue(checkpoint.is_dir())
        dirty = checkpoint / "research-notes.md"
        dirty.write_text("retain source material\n", encoding="utf-8")
        command = [sys.executable, str(self.graph_cli), "graph", "cleanup", "--apply",
                   "--graph", self.graph_path, "--target", str(self.repo), "--json"]
        refused = subprocess.run(command, cwd=self.repo, env=self.environment, text=True,
                                 capture_output=True, check=False)
        self.assertEqual(refused.returncode, 2, refused.stdout + refused.stderr)
        self.assertTrue(dirty.is_file())
        dirty.unlink()
        applied = subprocess.run(command, cwd=self.repo, env=self.environment, text=True,
                                 capture_output=True, check=False)
        self.assertEqual(applied.returncode, 0, applied.stdout + applied.stderr)
        self.assertFalse(checkpoint.exists())
        self.assertTrue((self.repo.parent / "repo-a").is_dir())
        self.assertTrue((self.repo.parent / "repo-b").is_dir())
        self.assertTrue((self.repo.parent / "repo-c").is_dir())
        self.assertTrue(git(self.repo, "show-ref", "--verify", "refs/heads/agentsmith-graph/dispatch-fixture/checkpoint/c"))
        self.assertEqual(json.loads(self.invoke("status").stdout)["status"], "completed")

    def test_integration_creates_verified_local_candidate_without_delivery(self) -> None:
        started = self.invoke("start")
        self.assertEqual(started.returncode, 0, started.stdout + started.stderr)
        integrated = self.invoke("integrate")
        self.assertEqual(integrated.returncode, 0, integrated.stdout + integrated.stderr)
        candidate = json.loads(integrated.stdout)
        self.assertEqual(candidate["schema_version"], 1)
        self.assertEqual(candidate["verification"]["exit_code"], 0)
        self.assertFalse(candidate["external_write_used"])
        self.assertTrue(candidate["human_approval_required"])
        self.assertEqual([item["run_id"] for item in candidate["sources"]], ["a", "b", "c"])
        self.assertEqual(git(self.repo, "remote"), "")
        self.assertEqual(git(self.repo, "rev-parse", f"refs/heads/{candidate['candidate_branch']}"),
                         candidate["candidate_commit"])
        state_path = self.repo / ".git/agentsmith-graphs/dispatch-fixture"
        receipt = state_path / "integration-candidate.json"
        self.assertEqual(json.loads(receipt.read_text(encoding="utf-8")), candidate)
        self.assertEqual(json.loads(self.invoke("status").stdout)["next_action"]["command"], "status")
        self.assertEqual(git(self.repo, "status", "--porcelain"), "")

    def test_integration_refuses_dirty_source_without_creating_candidate(self) -> None:
        started = self.invoke("start")
        self.assertEqual(started.returncode, 0, started.stdout + started.stderr)
        source = self.repo.parent / "repo-a"
        (source / "research-notes.md").write_text("retain me\n", encoding="utf-8")
        integrated = self.invoke("integrate")
        self.assertEqual(integrated.returncode, 2, integrated.stdout + integrated.stderr)
        self.assertIn("dirty", integrated.stderr)
        self.assertFalse((self.repo.parent / "repo-dispatch-fixture-candidate-001").exists())
        self.assertEqual((source / "research-notes.md").read_text(encoding="utf-8"), "retain me\n")

    def test_integration_conflict_retains_both_accepted_sources(self) -> None:
        (self.fake_client.parent / "shared-mode").write_text("enabled\n", encoding="utf-8")
        graph_path = self.repo / self.graph_path
        graph = json.loads(graph_path.read_text(encoding="utf-8"))
        graph["nodes"] = graph["nodes"][:2]
        graph["integration_order"] = ["a", "b"]
        for node in graph["nodes"]:
            manifest_path = self.repo / node["manifest_path"]
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["scope"]["allowed_paths"] = ["src/shared.txt"]
            manifest["verify"]["command"] = (f'"{sys.executable}" -c "from pathlib import Path; '
                                             f'assert Path(\'src/shared.txt\').is_file(); print(\'fixture verification passed\')"')
            payload = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode()
            manifest_path.write_bytes(payload)
            node["manifest_sha256"] = hashlib.sha256(payload).hexdigest()
        graph_path.write_bytes((json.dumps(graph, indent=2) + "\n").encode("utf-8"))
        (self.repo / ".harness/verify.conf").write_text(
            f'combined :: "{sys.executable}" -c "from pathlib import Path; assert Path(\'src/shared.txt\').is_file()"\n',
            encoding="utf-8",
        )
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-qm", "test: conflicting accepted scopes")
        started = self.invoke("start")
        self.assertEqual(started.returncode, 0, started.stdout + started.stderr)
        accepted = {run_id: git(self.repo, "rev-parse", f"refs/heads/agentsmith/{run_id}") for run_id in ("a", "b")}
        integrated = self.invoke("integrate")
        self.assertEqual(integrated.returncode, 2, integrated.stdout + integrated.stderr)
        self.assertIn("conflict", integrated.stderr.lower())
        self.assertEqual({run_id: git(self.repo, "rev-parse", f"refs/heads/agentsmith/{run_id}")
                          for run_id in ("a", "b")}, accepted)
        self.assertTrue((self.repo.parent / "repo-dispatch-fixture-candidate-001").is_dir())
        self.assertEqual(git(self.repo, "status", "--porcelain"), "")

    def test_two_migration_runs_are_serialised_with_distinct_numbers(self) -> None:
        (self.fake_client.parent / "migration-mode").write_text("enabled\n", encoding="utf-8")
        (self.repo / "db/migrations").mkdir(parents=True)
        (self.repo / "db/migrations/0001_init.sql").write_text("-- base\n", encoding="utf-8")
        graph_path = self.repo / self.graph_path
        graph = json.loads(graph_path.read_text(encoding="utf-8"))
        graph["nodes"] = graph["nodes"][:2]
        graph["integration_order"] = ["a", "b"]
        for node in graph["nodes"]:
            manifest_path = self.repo / node["manifest_path"]
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            run_id = manifest["run_id"]
            manifest["scope"]["allowed_paths"] = ["db/migrations/*"]
            manifest["scope"]["denied_paths"] = [".git/**", ".env*"]
            manifest["verify"]["command"] = (f'"{sys.executable}" -c "from pathlib import Path; '
                                             f'assert list(Path(\'db/migrations\').glob(\'*_{run_id}.sql\')); '
                                             f'print(\'fixture verification passed\')"')
            payload = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode()
            manifest_path.write_bytes(payload)
            node["manifest_sha256"] = hashlib.sha256(payload).hexdigest()
        graph_path.write_bytes((json.dumps(graph, indent=2) + "\n").encode("utf-8"))
        (self.repo / ".harness/verify.conf").write_text(
            f'combined :: "{sys.executable}" -c "from pathlib import Path; names = sorted(p.name for p in '
            f'Path(\'db/migrations\').iterdir()); assert names == [\'0001_init.sql\', \'0002_a.sql\', '
            f'\'0003_b.sql\'], names"\n', encoding="utf-8")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-qm", "test: two migration-adding runs")
        started = self.invoke("start")
        self.assertEqual(started.returncode, 0, started.stdout + started.stderr)
        added = {run_id: git(self.repo, "ls-tree", "--name-only", f"agentsmith/{run_id}", "--", "db/migrations/")
                 .splitlines() for run_id in ("a", "b")}
        self.assertIn("db/migrations/0002_a.sql", added["a"])
        self.assertIn("db/migrations/0003_b.sql", added["b"], "the second run takes the next free number")
        self.assertEqual([self.state_of(run_id)["sequence_numbers"] for run_id in ("a", "b")],
                         [[{"directory": "db/migrations", "number": "0002"}],
                          [{"directory": "db/migrations", "number": "0003"}]])
        starts = dict(line.split() for line in (self.fake_client.parent / "starts.log").read_text().splitlines())
        finishes = dict(line.split() for line in (self.fake_client.parent / "finishes.log").read_text().splitlines())
        self.assertGreater(float(starts["b"]), float(finishes["a"]), "the two runs never overlapped")
        integrated = self.invoke("integrate")
        self.assertEqual(integrated.returncode, 0, integrated.stdout + integrated.stderr)

    def state_of(self, run_id: str) -> dict[str, Any]:
        return json.loads((self.repo / ".git/agentsmith-runs" / run_id / "state.json").read_text(encoding="utf-8"))

    def test_integration_retains_failed_full_verification_proof(self) -> None:
        (self.repo / ".harness/verify.conf").write_text("combined :: exit 1\n", encoding="utf-8")
        git(self.repo, "add", ".harness/verify.conf")
        git(self.repo, "commit", "-qm", "test: make combined verification fail")
        started = self.invoke("start")
        self.assertEqual(started.returncode, 0, started.stdout + started.stderr)
        integrated = self.invoke("integrate")
        self.assertEqual(integrated.returncode, 2, integrated.stdout + integrated.stderr)
        self.assertIn("failed full verification", integrated.stderr)
        proof = self.repo / ".git/agentsmith-graphs/dispatch-fixture/verification-001/receipt.json"
        self.assertEqual(json.loads(proof.read_text(encoding="utf-8"))["status"], "failed")
        self.assertTrue((self.repo.parent / "repo-dispatch-fixture-candidate-001").is_dir())


if __name__ == "__main__":
    unittest.main()
