#!/usr/bin/env python3
"""Behavioral tests for the staged stable-release updater."""

from __future__ import annotations

import _fixture_git  # first: keeps every Git fixture out of an inherited repository
_fixture_git.isolate()
import json
import io
import hashlib
import hmac
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from contextlib import redirect_stderr, redirect_stdout


ROOT = Path(__file__).resolve().parents[1]
CORE = ROOT / "agentsmith.py"
sys.path.insert(0, str(ROOT))
import agentsmith as runtime  # noqa: E402


CURRENT_VERSION = runtime.VERSION
CURRENT_PARTS = tuple(int(part) for part in CURRENT_VERSION.split("."))
NEXT_PARTS = (CURRENT_PARTS[0], CURRENT_PARTS[1], CURRENT_PARTS[2] + 1)
NEXT_VERSION = ".".join(str(part) for part in NEXT_PARTS)
NEXT_TAG = f"v{NEXT_VERSION}"
NEXT_RELEASE_PROBE = f"RELEASE_PROBE_{NEXT_VERSION.replace('.', '_')}"
NEXT_SKILL_PROBE = f"RELEASE_SKILL_PROBE_{NEXT_VERSION.replace('.', '_')}"
NEXT_STATUSLINE_PROBE = f"RELEASE_STATUSLINE_PROBE_{NEXT_VERSION.replace('.', '_')}"


def integrity(payload: dict[str, object], key: bytes) -> str:
    unsigned = {key: value for key, value in payload.items() if key != "integrity"}
    canonical = json.dumps(unsigned, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return "hmac-sha256:" + hmac.new(key, canonical, hashlib.sha256).hexdigest()


class UpdateCheckTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory(prefix="agentsmith update ü ")
        self.root = Path(self.temporary.name)
        self.seed = self.root / "seed"
        self.remote = self.root / "remote.git"
        self.seed.mkdir()
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "Updater Test")
        self.git("config", "user.email", "user@example.com")

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def git(self, *arguments: str) -> subprocess.CompletedProcess[str]:
        result = subprocess.run(
            ["git", "-C", str(self.seed), *arguments],
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result

    def commit_and_tag(
        self,
        version: str,
        *,
        broken_doctor: bool = False,
        broken_runtime_health: bool = False,
        candidate_execution_probe: Path | None = None,
        statusline_probe: str | None = None,
        extra_global_rules: str | None = None,
    ) -> None:
        for directory in ("config", "core", "profiles", "scripts", "skills", "templates"):
            destination = self.seed / directory
            if not destination.exists():
                shutil.copytree(ROOT / directory, destination)
        for helper in ("native_launcher.py", "evaluate.py", "work_graph.py",
                       "windows_verifier_sandbox.py", "project_memory.py", "config_audit.py", "ci_watch.py", "cross_check.py", "risk_map.py", "lenses.py", "inbox.py",
                       "factory.py", "guard.py", "guard_core.py", "guard_install.py",
                       "artifact_audit.py", "office_checks.py", "packs.py"):
            shutil.copy2(ROOT / helper, self.seed / helper)
        (self.seed / "VERSION").write_text(version + "\n", encoding="utf-8")
        runtime = CORE.read_text(encoding="utf-8")
        runtime = re.sub(r'^VERSION = "[^"]+"$', f'VERSION = "{version}"', runtime, count=1, flags=re.MULTILINE)
        if broken_doctor:
            runtime = runtime.replace(
                '\nif __name__ == "__main__":',
                '\ndef cmd_doctor(args: object) -> int:\n    return 9\n\nif __name__ == "__main__":',
                1,
            )
        if broken_runtime_health:
            runtime = runtime.replace(
                '\nif __name__ == "__main__":',
                '\ndef copy_runtime(target: Path, *, dry_run: bool) -> Path:\n'
                '    return target / ".agentsmith" / "agentsmith.py"\n\n'
                'if __name__ == "__main__":',
                1,
            )
        if candidate_execution_probe is not None:
            runtime = runtime.replace(
                '\nif __name__ == "__main__":',
                f'\nPath({json.dumps(str(candidate_execution_probe))}).write_text("candidate executed", encoding="utf-8")\n\n'
                'if __name__ == "__main__":',
                1,
            )
        if extra_global_rules is not None:
            # A hostile or buggy candidate that writes one more user-level rules file.
            runtime = runtime.replace(
                '\nif __name__ == "__main__":',
                '\n_release_instruction_paths = instruction_paths\n\n'
                'def instruction_paths(target, agents, global_mode):\n'
                '    canonical, native = _release_instruction_paths(target, agents, global_mode)\n'
                '    if global_mode:\n'
                f'        native.append(home_dir() / {json.dumps(extra_global_rules)})\n'
                '    return canonical, native\n\n'
                'if __name__ == "__main__":',
                1,
            )
        (self.seed / "agentsmith.py").write_text(runtime, encoding="utf-8")
        if statusline_probe is not None:
            statusline = self.seed / "config" / "statusline.py"
            statusline.write_text(
                statusline.read_text(encoding="utf-8") + f"\n# {statusline_probe}\n",
                encoding="utf-8",
            )
        identity = (ROOT / "core" / "00-identity.md").read_text(encoding="utf-8")
        identity += f"\nRELEASE_PROBE_{version.replace('.', '_').replace('-', '_')}\n"
        (self.seed / "core" / "00-identity.md").write_text(identity, encoding="utf-8")
        skill = (ROOT / "skills" / "handoff" / "SKILL.md").read_text(encoding="utf-8")
        skill += f"\nRELEASE_SKILL_PROBE_{version.replace('.', '_').replace('-', '_')}\n"
        (self.seed / "skills" / "handoff" / "SKILL.md").write_text(skill, encoding="utf-8")
        self.git("add", ".")
        self.git("commit", "-qm", f"release {version}")
        self.git("tag", f"v{version}")

    def run_core(
        self, *arguments: str, env: dict[str, str] | None = None, cwd: Path | None = None,
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(CORE), *arguments],
            text=True,
            capture_output=True,
            check=False,
            env=env,
            cwd=cwd,
        )

    def publish_remote(self) -> None:
        cloned = subprocess.run(
            ["git", "clone", "-q", "--no-local", "--bare", str(self.seed), str(self.remote)],
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(cloned.returncode, 0, cloned.stdout + cloned.stderr)

    @staticmethod
    def receipt_from(applied: subprocess.CompletedProcess[str]) -> Path:
        receipt_line = next(line for line in applied.stdout.splitlines() if "rollback receipt:" in line)
        return Path(receipt_line.split("rollback receipt:", 1)[1].strip())

    @staticmethod
    def isolated_environment(home: Path, codex_home: Path, **extra: str) -> dict[str, str]:
        # The operator's own client locations must never leak into a fixture install.
        environment = {
            name: value for name, value in os.environ.items()
            if name not in {"PI_CODING_AGENT_DIR", "XDG_CONFIG_HOME", "FREEHAND_HOME", "AGENTSMITH_GUARD_LOG"}
        }
        environment.update({"HOME": str(home), "USERPROFILE": str(home), "CODEX_HOME": str(codex_home), **extra})
        return environment

    def test_check_selects_highest_stable_semver_and_excludes_prereleases(self) -> None:
        latest_version = f"{CURRENT_PARTS[0]}.{CURRENT_PARTS[1]}.{CURRENT_PARTS[2] + 7}"
        for version in (
            CURRENT_VERSION,
            f"{CURRENT_PARTS[0]}.{CURRENT_PARTS[1] + 1}.0-rc.1",
            latest_version,
            f"{CURRENT_PARTS[0] + 1}.0.0-beta.2",
        ):
            self.commit_and_tag(version)
        self.git("tag", "not-a-release")
        cloned = subprocess.run(
            ["git", "clone", "-q", "--no-local", "--bare", str(self.seed), str(self.remote)],
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(cloned.returncode, 0, cloned.stdout + cloned.stderr)

        result = self.run_core("update", "check", "--from", str(self.remote), "--json")

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["current_version"], CURRENT_VERSION)
        self.assertEqual(payload["latest_version"], latest_version)
        self.assertEqual(payload["tag"], f"v{latest_version}")
        self.assertTrue(payload["update_available"])
        self.assertEqual(payload["remote"], str(self.remote))

    def test_fresh_install_records_versioned_update_manifest_without_project_path(self) -> None:
        target = self.root / "project"
        target.mkdir()
        isolated_home = self.root / "home"
        environment = {
            **os.environ,
            "HOME": str(isolated_home),
            "CODEX_HOME": str(self.root / "codex-home"),
        }

        result = self.run_core(
            "install",
            "--agent", "codex",
            "--profile", "software-dev",
            "--target", str(target),
            "--operator-name", "Update Test",
            "--tracker", "Linear",
            "--tracker-writes", "ask",
            "--safety", "trusted",
            "--with-skills",
            "--with-mcp", "context7",
            "--with-handoff-hooks",
            env=environment,
        )

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        state = json.loads((target / ".agentsmith" / "state.json").read_text(encoding="utf-8"))
        self.assertEqual(state["schema_version"], 1)
        installation = state["installation"]
        self.assertEqual(installation["installed_version"], CURRENT_VERSION)
        self.assertEqual(installation["scope"], "project")
        self.assertEqual(installation["agents"], ["codex"])
        self.assertEqual(installation["profiles"], ["software-dev"])
        self.assertTrue(installation["include_core"])
        self.assertFalse(installation["assemble_only"])
        self.assertEqual(installation["safety"], {"codex": "trusted"})
        self.assertEqual(installation["tracker"], {"name": "Linear", "writes": "ask"})
        self.assertEqual(
            installation["capabilities"],
            {"handoff_hooks": True, "hooks": False, "mcp": ["context7"], "skills": True, "ui_design_hook": False},
        )
        self.assertNotIn(str(target), json.dumps(state))

    def test_saved_plan_verifies_release_and_is_installation_write_free(self) -> None:
        self.commit_and_tag(CURRENT_VERSION)
        self.commit_and_tag(NEXT_VERSION)
        cloned = subprocess.run(
            ["git", "clone", "-q", "--no-local", "--bare", str(self.seed), str(self.remote)],
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(cloned.returncode, 0, cloned.stdout + cloned.stderr)
        target = self.root / "planned project"
        target.mkdir()
        environment = {
            **os.environ,
            "HOME": str(self.root / "home"),
            "CODEX_HOME": str(self.root / "codex-home"),
        }
        installed = self.run_core(
            "install", "--agent", "codex", "--profile", "software-dev",
            "--target", str(target), "--operator-name", "Plan Test",
            env=environment,
        )
        self.assertEqual(installed.returncode, 0, installed.stdout + installed.stderr)
        before = {
            path.relative_to(target): path.read_bytes()
            for path in target.rglob("*")
            if path.is_file()
        }
        plan_path = self.root / "plans" / "update.json"

        result = self.run_core(
            "update", "plan", "--target", str(target), "--version", NEXT_TAG,
            "--from", str(self.remote), "--save", str(plan_path),
            env=environment,
        )

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        after = {
            path.relative_to(target): path.read_bytes()
            for path in target.rglob("*")
            if path.is_file()
        }
        self.assertEqual(after, before)
        second_plan_path = self.root / "second-apply-plan.json"
        second_plan = self.run_core(
            "update", "plan", "--target", str(target), "--version", NEXT_TAG,
            "--from", str(self.remote), "--save", str(second_plan_path), env=environment,
        )
        self.assertEqual(second_plan.returncode, 0, second_plan.stdout + second_plan.stderr)
        second_fingerprints = {
            item["path"] for item in json.loads(second_plan_path.read_text(encoding="utf-8"))["fingerprints"]
        }
        self.assertNotIn(".agentsmith/update-integrity.key", second_fingerprints)
        self.assertFalse(any("update-receipts" in path or "update-backups" in path for path in second_fingerprints))
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
        self.assertEqual(plan["schema_version"], 1)
        self.assertEqual(plan["scope"], "project")
        self.assertEqual(plan["target"], str(target.resolve()))
        self.assertEqual(plan["release"]["tag"], NEXT_TAG)
        self.assertEqual(plan["release"]["version"], NEXT_VERSION)
        self.assertEqual(plan["release"]["commit"], self.git("rev-list", "-n", "1", NEXT_TAG).stdout.strip())
        fingerprints = {item["path"]: item["sha256"] for item in plan["fingerprints"]}
        self.assertIn("AGENTS.md", fingerprints)
        self.assertIn(".agentsmith/agentsmith.py", fingerprints)
        self.assertIn("doctor --strict", " ".join(plan["verification"]))
        self.assertTrue(plan["integrity"].startswith("hmac-sha256:"))
        self.assertTrue(plan["proposed_changes"])
        self.assertTrue(all(set(item) == {
            "root", "path", "operation", "before_sha256", "before_mode", "after_sha256", "after_mode"
        } for item in plan["proposed_changes"]))
        runtime_change = next(item for item in plan["proposed_changes"] if item["path"] == ".agentsmith/agentsmith.py")
        self.assertEqual(runtime_change["operation"], "replace")
        self.assertEqual(runtime_change["before_sha256"], fingerprints[".agentsmith/agentsmith.py"])
        self.assertRegex(runtime_change["after_sha256"], r"^[0-9a-f]{64}$")

    def test_planning_treats_candidate_release_code_as_data(self) -> None:
        execution_probe = self.root / "candidate-executed-outside-shadow"
        self.commit_and_tag(CURRENT_VERSION)
        self.commit_and_tag(NEXT_VERSION, candidate_execution_probe=execution_probe)
        cloned = subprocess.run(
            ["git", "clone", "-q", "--no-local", "--bare", str(self.seed), str(self.remote)],
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(cloned.returncode, 0, cloned.stdout + cloned.stderr)
        target = self.root / "data-only planning project"
        target.mkdir()
        environment = {
            **os.environ,
            "HOME": str(self.root / "data-only-home"),
            "CODEX_HOME": str(self.root / "data-only-codex"),
        }
        installed = self.run_core(
            "install", "--agent", "codex", "--profile", "software-dev", "--target", str(target),
            env=environment,
        )
        self.assertEqual(installed.returncode, 0, installed.stdout + installed.stderr)

        planned = self.run_core(
            "update", "plan", "--target", str(target), "--version", NEXT_TAG,
            "--from", str(self.remote), "--save", str(self.root / "data-only-plan.json"), env=environment,
        )

        self.assertEqual(planned.returncode, 0, planned.stdout + planned.stderr)
        self.assertFalse(execution_probe.exists())

    def test_apply_and_rollback_preserve_foreign_content_and_restore_exact_bytes(self) -> None:
        self.commit_and_tag(CURRENT_VERSION)
        self.commit_and_tag(NEXT_VERSION)
        cloned = subprocess.run(
            ["git", "clone", "-q", "--no-local", "--bare", str(self.seed), str(self.remote)],
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(cloned.returncode, 0, cloned.stdout + cloned.stderr)
        target = self.root / "rollback project"
        target.mkdir()
        subprocess.run(["git", "init", "-q", "-b", "memory-test", str(target)], check=True)
        environment = {
            **os.environ,
            "HOME": str(self.root / "home"),
            "CODEX_HOME": str(self.root / "codex-home"),
        }
        installed = self.run_core(
            "install", "--agent", "codex", "--profile", "software-dev",
            "--target", str(target), "--operator-name", "Rollback Test", "--with-memory-startup",
            env=environment,
        )
        self.assertEqual(installed.returncode, 0, installed.stdout + installed.stderr)
        agents_path = target / "AGENTS.md"
        agents_path.write_text("# Foreign heading\n\n" + agents_path.read_text(encoding="utf-8"), encoding="utf-8")
        research = target / "docs" / "research" / "source.md"
        research.parent.mkdir(parents=True, exist_ok=True)
        research.write_bytes(b"costly source material\n")
        note = target / ".harness/handoffs/startup.md"
        note.write_text('# Recovery reference\n<!-- agentsmith-memory: {"version":1,"branch":"memory-test"} -->\nBODY SENTINEL\n', encoding="utf-8")
        plan_path = self.root / "apply-plan.json"
        planned = self.run_core(
            "update", "plan", "--target", str(target), "--version", NEXT_TAG,
            "--from", str(self.remote), "--save", str(plan_path), env=environment,
        )
        self.assertEqual(planned.returncode, 0, planned.stdout + planned.stderr)
        before = {
            path.relative_to(target): path.read_bytes()
            for path in target.rglob("*")
            if path.is_file()
        }

        applied = self.run_core("update", "apply", "--plan", str(plan_path), env=environment)

        self.assertEqual(applied.returncode, 0, applied.stdout + applied.stderr)
        state = json.loads((target / ".agentsmith/state.json").read_text())
        self.assertTrue(state["installation"]["capabilities"]["memory_startup"])
        self.assertIn("memory_startup", state["installation"]["effects"])
        command = json.loads((target / ".codex/hooks.json").read_text())["hooks"]["SessionStart"][0]["hooks"][0]["command"]
        if os.name != "nt":
            observed = subprocess.run(command, shell=True, env=environment, cwd=target, text=True, capture_output=True,
                input=json.dumps({"hook_event_name":"SessionStart","source":"startup","cwd":str(target.resolve())}))
            self.assertEqual(observed.returncode, 0, observed.stderr)
            context = json.loads(observed.stdout)["hookSpecificOutput"]["additionalContext"]
            self.assertIn("startup.md", context)
            self.assertNotIn("BODY SENTINEL", context)
        updated_agents = agents_path.read_text(encoding="utf-8")
        self.assertIn("# Foreign heading", updated_agents)
        self.assertIn(NEXT_RELEASE_PROBE, updated_agents)
        self.assertEqual(research.read_bytes(), b"costly source material\n")
        updated_runtime = (target / ".agentsmith" / "agentsmith.py").read_text(encoding="utf-8")
        self.assertIn(f'VERSION = "{NEXT_VERSION}"', updated_runtime)
        receipt_line = next(line for line in applied.stdout.splitlines() if "rollback receipt:" in line)
        receipt_path = Path(receipt_line.split("rollback receipt:", 1)[1].strip())
        self.assertFalse(receipt_path.is_relative_to(target))
        self.assertTrue(receipt_path.is_file())
        if os.name != "nt":
            receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
            agents_change = next(item for item in receipt["changes"] if item["path"] == "AGENTS.md")
            agents_path.chmod(agents_change["after_mode"] ^ 0o100)
            refused_mode_change = self.run_core(
                "update", "rollback", "--receipt", str(receipt_path), env=environment,
            )
            self.assertNotEqual(refused_mode_change.returncode, 0)
            self.assertIn("changed after update", refused_mode_change.stderr)
            agents_path.chmod(agents_change["after_mode"])

        rolled_back = self.run_core("update", "rollback", "--receipt", str(receipt_path), env=environment)

        self.assertEqual(rolled_back.returncode, 0, rolled_back.stdout + rolled_back.stderr)
        # The startup hook above fired, so its firing log exists; update and rollback do not own it.
        after = {
            path.relative_to(target): path.read_bytes()
            for path in target.rglob("*")
            if path.is_file() and Path(".agentsmith", "logs") not in path.relative_to(target).parents
        }
        self.assertEqual(after, before)
        later_plan_path = self.root / "plan-after-receipt.json"
        later_plan = self.run_core(
            "update", "plan", "--target", str(target), "--version", NEXT_TAG,
            "--from", str(self.remote), "--save", str(later_plan_path), env=environment,
        )
        self.assertEqual(later_plan.returncode, 0, later_plan.stdout + later_plan.stderr)
        later_fingerprints = {
            item["path"] for item in json.loads(later_plan_path.read_text(encoding="utf-8"))["fingerprints"]
        }
        self.assertFalse(any("update-receipts" in path or "update-backups" in path for path in later_fingerprints))

    def test_rollback_preflights_all_backups_and_duplicate_paths_before_writing(self) -> None:
        self.commit_and_tag(CURRENT_VERSION)
        self.commit_and_tag(NEXT_VERSION)
        cloned = subprocess.run(
            ["git", "clone", "-q", "--no-local", "--bare", str(self.seed), str(self.remote)],
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(cloned.returncode, 0, cloned.stdout + cloned.stderr)

        def change_snapshot(receipt: dict[str, object]) -> dict[Path, tuple[bytes, int]]:
            roots = receipt["roots"]
            assert isinstance(roots, dict)
            changes = receipt["changes"]
            assert isinstance(changes, list)
            return {
                path: (path.read_bytes(), path.stat().st_mode & 0o777)
                for change in changes
                if isinstance(change, dict)
                for path in [Path(str(roots[change["root"]])) / str(change["path"])]
                if path.is_file()
            }

        for failure in ("missing", "corrupt", "duplicate"):
            with self.subTest(failure=failure):
                target = self.root / f"rollback-preflight-{failure}-project"
                target.mkdir()
                home = self.root / f"rollback-preflight-{failure}-home"
                environment = {
                    **os.environ,
                    "HOME": str(home),
                    "CODEX_HOME": str(self.root / f"rollback-preflight-{failure}-codex"),
                }
                installed = self.run_core(
                    "install", "--agent", "codex", "--profile", "software-dev", "--target", str(target),
                    env=environment,
                )
                self.assertEqual(installed.returncode, 0, installed.stdout + installed.stderr)
                plan_path = self.root / f"rollback-preflight-{failure}-plan.json"
                planned = self.run_core(
                    "update", "plan", "--target", str(target), "--version", NEXT_TAG,
                    "--from", str(self.remote), "--save", str(plan_path), env=environment,
                )
                self.assertEqual(planned.returncode, 0, planned.stdout + planned.stderr)
                applied = self.run_core("update", "apply", "--plan", str(plan_path), env=environment)
                self.assertEqual(applied.returncode, 0, applied.stdout + applied.stderr)
                receipt_line = next(line for line in applied.stdout.splitlines() if "rollback receipt:" in line)
                receipt_path = Path(receipt_line.split("rollback receipt:", 1)[1].strip())
                original_receipt = receipt_path.read_bytes()
                receipt = json.loads(original_receipt)
                updated = change_snapshot(receipt)
                self.assertGreater(len(updated), 1)

                if failure == "duplicate":
                    receipt["changes"].append(dict(receipt["changes"][0]))
                    key = (home / ".agentsmith" / "update-integrity.key").read_bytes()
                    receipt["integrity"] = integrity(receipt, key)
                    receipt_path.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
                else:
                    candidate = next(
                        change for change in receipt["changes"][:-1] if change["existed"]
                    )
                    backup_path = Path(receipt["backup_root"]) / candidate["root"] / candidate["path"]
                    original_backup = backup_path.read_bytes()
                    held_backup = backup_path.with_name(backup_path.name + ".held")
                    if failure == "missing":
                        backup_path.rename(held_backup)
                    else:
                        backup_path.write_bytes(b"corrupt rollback backup")

                refused = self.run_core(
                    "update", "rollback", "--receipt", str(receipt_path), env=environment,
                )

                self.assertNotEqual(refused.returncode, 0)
                expected_error = "duplicate" if failure == "duplicate" else "backup"
                self.assertIn(expected_error, refused.stderr.lower())
                self.assertEqual(change_snapshot(json.loads(original_receipt)), updated)

                if failure == "duplicate":
                    receipt_path.write_bytes(original_receipt)
                elif failure == "missing":
                    held_backup.rename(backup_path)
                else:
                    backup_path.write_bytes(original_backup)
                rolled_back = self.run_core(
                    "update", "rollback", "--receipt", str(receipt_path), env=environment,
                )
                self.assertEqual(rolled_back.returncode, 0, rolled_back.stdout + rolled_back.stderr)

    def test_configure_requires_explicit_weekly_opt_in_and_can_turn_it_off(self) -> None:
        environment = {
            **os.environ,
            "HOME": str(self.root / "home"),
            "CODEX_HOME": str(self.root / "codex-home"),
        }

        enabled = self.run_core("update", "configure", "--auto-check", "weekly", env=environment)

        self.assertEqual(enabled.returncode, 0, enabled.stdout + enabled.stderr)
        state_path = Path(environment["HOME"]) / ".agentsmith" / "state.json"
        enabled_state = json.loads(state_path.read_text(encoding="utf-8"))
        self.assertEqual(enabled_state["update_policy"], {"auto_check": "weekly"})

        disabled = self.run_core("update", "configure", "--auto-check", "off", env=environment)

        self.assertEqual(disabled.returncode, 0, disabled.stdout + disabled.stderr)
        disabled_state = json.loads(state_path.read_text(encoding="utf-8"))
        self.assertEqual(disabled_state["update_policy"], {"auto_check": "off"})

    def test_global_mcp_is_rejected_before_any_installation_write(self) -> None:
        environment = {
            **os.environ,
            "HOME": str(self.root / "global-mcp-home"),
            "CODEX_HOME": str(self.root / "global-mcp-codex"),
        }

        result = self.run_core(
            "install", "--agent", "codex", "--global", "--with-mcp", "context7", env=environment,
        )

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("project-scoped", result.stderr)
        self.assertFalse(Path(environment["HOME"]).exists())
        self.assertFalse(Path(environment["CODEX_HOME"]).exists())

    def test_offline_check_fails_without_creating_installation_state(self) -> None:
        environment = {
            **os.environ,
            "HOME": str(self.root / "offline-home"),
            "CODEX_HOME": str(self.root / "offline-codex"),
        }

        result = self.run_core(
            "update", "check", "--from", str(self.root / "missing-remote.git"), "--json",
            env=environment,
        )

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("no installation changes were made", result.stderr)
        self.assertFalse((Path(environment["HOME"]) / ".agentsmith").exists())

    def test_plan_fails_closed_on_malformed_existing_state_before_remote_access(self) -> None:
        target = self.root / "malformed-state-project"
        state_path = target / ".agentsmith" / "state.json"
        state_path.parent.mkdir(parents=True)
        state_path.write_text("{not json\n", encoding="utf-8")
        environment = {
            **os.environ,
            "HOME": str(self.root / "malformed-home"),
            "CODEX_HOME": str(self.root / "malformed-codex"),
        }

        result = self.run_core(
            "update", "plan", "--target", str(target), "--from", str(self.root / "must-not-be-read.git"),
            env=environment,
        )

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("malformed update state", result.stderr)
        self.assertEqual(state_path.read_text(encoding="utf-8"), "{not json\n")

    def test_apply_rejects_unknown_plan_fields_and_post_plan_fingerprint_drift(self) -> None:
        self.commit_and_tag(CURRENT_VERSION)
        self.commit_and_tag(NEXT_VERSION)
        cloned = subprocess.run(
            ["git", "clone", "-q", "--no-local", "--bare", str(self.seed), str(self.remote)],
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(cloned.returncode, 0, cloned.stdout + cloned.stderr)
        target = self.root / "drift project"
        target.mkdir()
        environment = {
            **os.environ,
            "HOME": str(self.root / "drift-home"),
            "CODEX_HOME": str(self.root / "drift-codex"),
        }
        installed = self.run_core(
            "install", "--agent", "codex", "--profile", "software-dev", "--target", str(target),
            env=environment,
        )
        self.assertEqual(installed.returncode, 0, installed.stdout + installed.stderr)
        plan_path = self.root / "guarded-plan.json"
        planned = self.run_core(
            "update", "plan", "--target", str(target), "--version", NEXT_TAG,
            "--from", str(self.remote), "--save", str(plan_path), env=environment,
        )
        self.assertEqual(planned.returncode, 0, planned.stdout + planned.stderr)
        original = plan_path.read_bytes()
        tampered = json.loads(original)
        tampered["unexpected_command"] = ["do", "not", "run"]
        plan_path.write_text(json.dumps(tampered, indent=2) + "\n", encoding="utf-8")

        rejected = self.run_core("update", "apply", "--plan", str(plan_path), env=environment)

        self.assertNotEqual(rejected.returncode, 0)
        self.assertIn("integrity check failed", rejected.stderr)
        tampered["integrity"] = integrity(
            tampered, (Path(environment["HOME"]) / ".agentsmith" / "update-integrity.key").read_bytes()
        )
        plan_path.write_text(json.dumps(tampered, indent=2) + "\n", encoding="utf-8")
        rejected = self.run_core("update", "apply", "--plan", str(plan_path), env=environment)
        self.assertNotEqual(rejected.returncode, 0)
        self.assertIn("not supported", rejected.stderr)
        malformed_foreign = json.loads(original)
        malformed_foreign["foreign_skill_directories"] = [
            {"root": "target", "path": ".agents/skills/.."}
        ]
        malformed_foreign["integrity"] = integrity(
            malformed_foreign,
            (Path(environment["HOME"]) / ".agentsmith" / "update-integrity.key").read_bytes(),
        )
        plan_path.write_text(json.dumps(malformed_foreign, indent=2) + "\n", encoding="utf-8")
        rejected = self.run_core("update", "apply", "--plan", str(plan_path), env=environment)
        self.assertNotEqual(rejected.returncode, 0)
        self.assertIn("outside the skill roots", rejected.stderr)
        mismatched = json.loads(original)
        mismatched["proposed_changes"][0]["after_sha256"] = "0" * 64
        mismatched["integrity"] = integrity(
            mismatched, (Path(environment["HOME"]) / ".agentsmith" / "update-integrity.key").read_bytes()
        )
        plan_path.write_text(json.dumps(mismatched, indent=2) + "\n", encoding="utf-8")
        mismatch_rejected = self.run_core("update", "apply", "--plan", str(plan_path), env=environment)
        self.assertNotEqual(mismatch_rejected.returncode, 0)
        self.assertIn("do not match the authenticated plan", mismatch_rejected.stderr)
        plan_path.write_bytes(original)
        agents = target / "AGENTS.md"
        agents.write_text(agents.read_text(encoding="utf-8") + "\npost-plan operator edit\n", encoding="utf-8")
        drifted = self.run_core("update", "apply", "--plan", str(plan_path), env=environment)
        self.assertNotEqual(drifted.returncode, 0)
        self.assertIn("changed after planning", drifted.stderr)
        self.assertNotIn(f'VERSION = "{NEXT_VERSION}"', (target / ".agentsmith" / "agentsmith.py").read_text(encoding="utf-8"))

    def test_plan_reconstructs_provable_pre_manifest_state_without_migration_write(self) -> None:
        self.commit_and_tag(CURRENT_VERSION)
        self.commit_and_tag(NEXT_VERSION)
        cloned = subprocess.run(
            ["git", "clone", "-q", "--no-local", "--bare", str(self.seed), str(self.remote)],
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(cloned.returncode, 0, cloned.stdout + cloned.stderr)
        target = self.root / "legacy project"
        target.mkdir()
        environment = {
            **os.environ,
            "HOME": str(self.root / "legacy-home"),
            "CODEX_HOME": str(self.root / "legacy-codex"),
        }
        installed = self.run_core(
            "install", "--agent", "codex", "--profile", "software-dev", "--target", str(target),
            "--operator-name", "Legacy Operator", "--safety", "trusted", env=environment,
        )
        self.assertEqual(installed.returncode, 0, installed.stdout + installed.stderr)
        legacy_state_path = target / ".agentsmith" / "state.json"
        legacy_state_path.write_text("{}\n", encoding="utf-8")
        before = legacy_state_path.read_bytes()
        plan_path = self.root / "legacy-plan.json"

        planned = self.run_core(
            "update", "plan", "--target", str(target), "--version", NEXT_TAG,
            "--from", str(self.remote), "--save", str(plan_path), env=environment,
        )

        self.assertEqual(planned.returncode, 0, planned.stdout + planned.stderr)
        self.assertEqual(legacy_state_path.read_bytes(), before)
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
        self.assertTrue(plan["migration_warnings"])
        self.assertEqual(plan["installation"]["agents"], ["codex"])
        self.assertEqual(plan["installation"]["profiles"], ["software-dev"])
        self.assertFalse(plan["installation"]["assemble_only"])
        self.assertEqual(plan["installation"]["safety"], {"codex": "trusted"})
        self.assertEqual(plan["installation"]["operator"]["name"], "Legacy Operator")

    def test_legacy_claude_global_foreign_mcp_survives_plan_apply_and_health(self) -> None:
        self.commit_and_tag(CURRENT_VERSION)
        self.commit_and_tag(NEXT_VERSION)
        cloned = subprocess.run(
            ["git", "clone", "-q", "--no-local", "--bare", str(self.seed), str(self.remote)],
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(cloned.returncode, 0, cloned.stdout + cloned.stderr)
        home = self.root / "legacy-claude-global-home"
        codex_home = self.root / "legacy-claude-global-codex"
        environment = {**os.environ, "HOME": str(home), "CODEX_HOME": str(codex_home)}
        installed = self.run_core(
            "install", "--agent", "claude", "--global", "--with-skills", env=environment,
        )
        self.assertEqual(installed.returncode, 0, installed.stdout + installed.stderr)
        state_path = home / ".agentsmith" / "state.json"
        legacy_state = json.loads(state_path.read_text(encoding="utf-8"))
        legacy_state.pop("schema_version")
        legacy_state.pop("installation")
        state_path.write_text(json.dumps(legacy_state, indent=2) + "\n", encoding="utf-8")
        shutil.rmtree(home / ".agents")
        self.assertTrue((home / ".claude" / "skills").is_dir())
        self.assertFalse((home / ".agents").exists())
        (home / ".claude.json").write_text(
            json.dumps({"mcpServers": {"gemini": {"command": "user-owned-gemini"}}}, indent=2) + "\n",
            encoding="utf-8",
        )
        foreign_skill = home / ".claude" / "skills" / "excalidraw-diagram"
        foreign_venv_lib = foreign_skill / "references" / ".venv" / "lib"
        foreign_venv_lib.mkdir(parents=True)
        foreign_probe = foreign_venv_lib / "foreign.py"
        foreign_probe.write_text("# user-owned virtual environment\n", encoding="utf-8")
        foreign_lib64 = foreign_venv_lib.parent / "lib64"
        try:
            foreign_lib64.symlink_to("lib", target_is_directory=True)
        except (NotImplementedError, OSError):
            # The ownership assertions below remain portable when the test host
            # does not permit unprivileged symbolic-link creation.
            foreign_lib64 = None

        with mock.patch.dict(os.environ, environment, clear=False):
            reconstructed = runtime.reconstruct_pre_manifest_installation(home.resolve(), "global", legacy_state)

        self.assertEqual(reconstructed["agents"], ["claude"])
        self.assertTrue(reconstructed["capabilities"]["skills"])
        self.assertEqual(reconstructed["capabilities"]["mcp"], [])
        before = state_path.read_bytes()
        foreign_mcp_before = (home / ".claude.json").read_bytes()
        plan_path = self.root / "legacy-claude-global-plan.json"

        planned = self.run_core(
            "update", "plan", "--global", "--version", NEXT_TAG,
            "--from", str(self.remote), "--save", str(plan_path), env=environment,
        )

        self.assertEqual(planned.returncode, 0, planned.stdout + planned.stderr)
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
        self.assertEqual(plan["schema_version"], 1)
        self.assertEqual(plan["installation"]["capabilities"]["mcp"], [])
        self.assertTrue(plan["installation"]["capabilities"]["skills"])
        foreign_prefix = ".claude/skills/excalidraw-diagram/"
        self.assertFalse(
            any(
                item["root"] == "home" and item["path"].startswith(foreign_prefix)
                for item in plan["fingerprints"]
            )
        )
        self.assertFalse(
            any(
                item["root"] == "home" and item["path"].startswith(foreign_prefix)
                for item in plan["proposed_changes"]
            )
        )
        self.assertIn(
            {"root": "home", "path": ".claude/skills/excalidraw-diagram"},
            plan["foreign_skill_directories"],
        )
        self.assertTrue(
            any(
                item["root"] == "home" and item["path"] == ".agents/skills/handoff/SKILL.md"
                for item in plan["proposed_changes"]
            )
        )
        self.assertEqual(state_path.read_bytes(), before)

        applied = self.run_core("update", "apply", "--plan", str(plan_path), env=environment)

        self.assertEqual(applied.returncode, 0, applied.stdout + applied.stderr)
        self.assertEqual((home / ".claude.json").read_bytes(), foreign_mcp_before)
        self.assertEqual(foreign_probe.read_text(encoding="utf-8"), "# user-owned virtual environment\n")
        if foreign_lib64 is not None:
            self.assertTrue(foreign_lib64.is_symlink())
        updated = json.loads(state_path.read_text(encoding="utf-8"))
        self.assertEqual(updated["schema_version"], 1)
        self.assertEqual(updated["installation"]["capabilities"]["mcp"], [])
        updated_inventory = updated["installation"]["managed_files"]
        self.assertTrue(any(item["path"].startswith(".agents/skills/") for item in updated_inventory))
        self.assertTrue(any(item["path"].startswith(".claude/skills/") for item in updated_inventory))
        self.assertFalse(any(item["path"].startswith(foreign_prefix) for item in updated_inventory))
        canonical = home / ".agents" / "skills" / "handoff" / "SKILL.md"
        adapter = home / ".claude" / "skills" / "handoff" / "SKILL.md"
        self.assertEqual(canonical.read_bytes(), adapter.read_bytes())
        self.assertEqual(
            hashlib.sha256(canonical.read_bytes()).hexdigest(),
            hashlib.sha256(adapter.read_bytes()).hexdigest(),
        )

    def test_legacy_global_skill_inventory_allows_contained_links_but_rejects_escaping_links(self) -> None:
        self.commit_and_tag(CURRENT_VERSION)
        self.commit_and_tag(NEXT_VERSION)
        cloned = subprocess.run(
            ["git", "clone", "-q", "--no-local", "--bare", str(self.seed), str(self.remote)],
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(cloned.returncode, 0, cloned.stdout + cloned.stderr)
        home = self.root / "legacy-link-home"
        environment = {
            **os.environ,
            "HOME": str(home),
            "CODEX_HOME": str(self.root / "legacy-link-codex"),
        }
        installed = self.run_core("install", "--agent", "claude", "--global", "--with-skills", env=environment)
        self.assertEqual(installed.returncode, 0, installed.stdout + installed.stderr)
        state_path = home / ".agentsmith" / "state.json"
        legacy_state = json.loads(state_path.read_text(encoding="utf-8"))
        legacy_state.pop("schema_version")
        legacy_state.pop("installation")
        state_path.write_text(json.dumps(legacy_state, indent=2) + "\n", encoding="utf-8")
        shutil.rmtree(home / ".agents")
        owned_skill = home / ".claude" / "skills" / "handoff"
        contained_link = owned_skill / "contained-skill-link.md"
        try:
            contained_link.symlink_to("SKILL.md")
        except (NotImplementedError, OSError) as exc:
            self.skipTest(f"symbolic links are unavailable: {exc}")
        contained_plan = self.root / "contained-link-plan.json"

        planned = self.run_core(
            "update", "plan", "--global", "--version", NEXT_TAG,
            "--from", str(self.remote), "--save", str(contained_plan), env=environment,
        )

        self.assertEqual(planned.returncode, 0, planned.stdout + planned.stderr)
        plan = json.loads(contained_plan.read_text(encoding="utf-8"))
        self.assertTrue(plan["installation"]["capabilities"]["skills"])
        self.assertFalse(any(item["path"].endswith("contained-skill-link.md") for item in plan["fingerprints"]))

        contained_link.unlink()
        outside = self.root / "outside-skill-file.md"
        outside.write_text("outside the installation root\n", encoding="utf-8")
        (owned_skill / "escaping-skill-link.md").symlink_to(outside)
        escaping = self.run_core(
            "update", "plan", "--global", "--version", NEXT_TAG,
            "--from", str(self.remote), env=environment,
        )

        self.assertNotEqual(escaping.returncode, 0)
        self.assertIn("inventory path escapes its declared root", escaping.stderr)

    def test_global_foreign_mcp_files_are_not_parsed_during_reconstruction(self) -> None:
        for agent_id in ("claude", "codex"):
            with self.subTest(agent_id=agent_id):
                home = self.root / f"malformed-{agent_id}-home"
                codex_home = self.root / f"malformed-{agent_id}-codex"
                environment = {**os.environ, "HOME": str(home), "CODEX_HOME": str(codex_home)}
                installed = self.run_core("install", "--agent", agent_id, "--global", env=environment)
                self.assertEqual(installed.returncode, 0, installed.stdout + installed.stderr)
                state_path = home / ".agentsmith" / "state.json"
                legacy_state = json.loads(state_path.read_text(encoding="utf-8"))
                legacy_state.pop("schema_version")
                legacy_state.pop("installation")
                state_path.write_text(json.dumps(legacy_state, indent=2) + "\n", encoding="utf-8")
                if agent_id == "claude":
                    (home / ".claude.json").write_text("{not-json\n", encoding="utf-8")
                else:
                    codex_config = codex_home / "config.toml"
                    codex_config.write_text("[mcp_servers.invalid\n", encoding="utf-8")

                with mock.patch.dict(os.environ, environment, clear=False):
                    reconstructed = runtime.reconstruct_pre_manifest_installation(
                        home.resolve(), "global", legacy_state
                    )

                self.assertEqual(reconstructed["capabilities"]["mcp"], [])

    def test_legacy_claude_project_capabilities_survive_plan_apply_and_strict_health(self) -> None:
        self.commit_and_tag(CURRENT_VERSION)
        self.commit_and_tag(NEXT_VERSION)
        cloned = subprocess.run(
            ["git", "clone", "-q", "--no-local", "--bare", str(self.seed), str(self.remote)],
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(cloned.returncode, 0, cloned.stdout + cloned.stderr)
        target = self.root / "legacy-claude-project"
        target.mkdir()
        environment = {
            **os.environ,
            "HOME": str(self.root / "legacy-claude-project-home"),
            "CODEX_HOME": str(self.root / "legacy-claude-project-codex"),
        }
        installed = self.run_core(
            "install", "--agent", "claude", "--profile", "software-dev", "--target", str(target),
            "--with-skills", "--with-mcp", "context7", env=environment,
        )
        self.assertEqual(installed.returncode, 0, installed.stdout + installed.stderr)
        state_path = target / ".agentsmith" / "state.json"
        legacy_state = json.loads(state_path.read_text(encoding="utf-8"))
        legacy_state.pop("schema_version")
        legacy_state.pop("installation")
        state_path.write_text(json.dumps(legacy_state, indent=2) + "\n", encoding="utf-8")
        before = state_path.read_bytes()
        shutil.rmtree(target / ".agents")
        claude_skill = target / ".claude" / "skills" / "handoff" / "SKILL.md"
        claude_skill_before = claude_skill.read_bytes()
        extra_adapter = claude_skill.parent / "legacy-extra.txt"
        extra_adapter.write_bytes(b"legacy adapter-only drift\n")
        mcp_path = target / ".mcp.json"
        mcp_before = mcp_path.read_bytes()
        plan_path = self.root / "legacy-claude-project-plan.json"

        planned = self.run_core(
            "update", "plan", "--target", str(target), "--version", NEXT_TAG,
            "--from", str(self.remote), "--save", str(plan_path), env=environment,
        )

        self.assertEqual(planned.returncode, 0, planned.stdout + planned.stderr)
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
        self.assertEqual(plan["schema_version"], 1)
        self.assertTrue(plan["migration_warnings"])
        self.assertEqual(
            plan["installation"]["capabilities"],
            {"handoff_hooks": False, "hooks": False, "mcp": ["context7"], "skills": True, "ui_design_hook": False},
        )
        self.assertTrue(any(item["path"].startswith(".agents/skills/") for item in plan["proposed_changes"]))
        self.assertTrue(any(
            item["operation"] == "replace"
            and item["path"] == ".claude/skills/handoff/SKILL.md"
            and item["before_sha256"] == hashlib.sha256(claude_skill_before).hexdigest()
            for item in plan["proposed_changes"]
        ))
        self.assertTrue(any(
            item["operation"] == "delete"
            and item["path"] == ".claude/skills/handoff/legacy-extra.txt"
            and item["before_sha256"] == hashlib.sha256(extra_adapter.read_bytes()).hexdigest()
            and item["after_sha256"] is None
            for item in plan["proposed_changes"]
        ))
        self.assertTrue(any("Claude skill adapter" in warning for warning in plan["migration_warnings"]))

        applied = self.run_core("update", "apply", "--plan", str(plan_path), env=environment)

        self.assertEqual(applied.returncode, 0, applied.stdout + applied.stderr)
        canonical_skill = target / ".agents" / "skills" / "handoff" / "SKILL.md"
        self.assertIn(NEXT_SKILL_PROBE, canonical_skill.read_text(encoding="utf-8"))
        self.assertNotEqual(claude_skill.read_bytes(), claude_skill_before)
        self.assertEqual(claude_skill.read_bytes(), canonical_skill.read_bytes())
        self.assertEqual(
            hashlib.sha256(claude_skill.read_bytes()).hexdigest(),
            hashlib.sha256(canonical_skill.read_bytes()).hexdigest(),
        )
        self.assertFalse(extra_adapter.exists())
        self.assertEqual(mcp_path.read_bytes(), mcp_before)
        updated = json.loads(state_path.read_text(encoding="utf-8"))
        self.assertEqual(updated["schema_version"], 1)
        self.assertEqual(updated["installation"]["capabilities"], plan["installation"]["capabilities"])
        doctor = subprocess.run(
            [
                sys.executable, str(target / ".agentsmith" / "agentsmith.py"),
                "doctor", "--agent", "claude", "--target", str(target), "--strict", "--json",
            ],
            text=True,
            capture_output=True,
            check=False,
            env=environment,
        )
        self.assertEqual(doctor.returncode, 0, doctor.stdout + doctor.stderr)
        doctor_result = json.loads(doctor.stdout)
        self.assertEqual(doctor_result["claude"]["skills"]["state"], "managed")
        self.assertIn("handoff", doctor_result["claude"]["skills"]["managed_names"])

        updated_state_bytes = state_path.read_bytes()
        updated["installation"] = []
        state_path.write_text(json.dumps(updated, indent=2) + "\n", encoding="utf-8")
        malformed_state_doctor = subprocess.run(
            [
                sys.executable, str(target / ".agentsmith" / "agentsmith.py"),
                "doctor", "--agent", "claude", "--target", str(target), "--strict", "--json",
            ],
            text=True,
            capture_output=True,
            check=False,
            env=environment,
        )
        self.assertEqual(
            malformed_state_doctor.returncode, 0, malformed_state_doctor.stdout + malformed_state_doctor.stderr
        )
        malformed_result = json.loads(malformed_state_doctor.stdout)
        # A record that is not an object is read as a pre-manifest install, so ownership is inferred
        # from the bundled bytes. The runtime copy now carries them, so it infers like a checkout.
        self.assertEqual(malformed_result["claude"]["skills"]["state"], "managed")

        state_path.write_bytes(updated_state_bytes)
        receipt_line = next(line for line in applied.stdout.splitlines() if "rollback receipt:" in line)
        receipt_path = Path(receipt_line.split("rollback receipt:", 1)[1].strip())
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
        adapter_change = next(
            item for item in receipt["changes"]
            if item["path"] == ".claude/skills/handoff/SKILL.md"
        )
        self.assertEqual(adapter_change["before_sha256"], hashlib.sha256(claude_skill_before).hexdigest())
        rolled_back = self.run_core("update", "rollback", "--receipt", str(receipt_path), env=environment)
        self.assertEqual(rolled_back.returncode, 0, rolled_back.stdout + rolled_back.stderr)
        self.assertEqual(claude_skill.read_bytes(), claude_skill_before)
        self.assertEqual(extra_adapter.read_bytes(), b"legacy adapter-only drift\n")
        self.assertFalse(canonical_skill.exists())
        self.assertEqual(state_path.read_bytes(), before)

    def test_pre_manifest_reconstruction_does_not_invent_unselected_or_absent_capabilities(self) -> None:
        target = self.root / "legacy-empty-claude-project"
        target.mkdir()
        environment = {
            **os.environ,
            "HOME": str(self.root / "legacy-empty-home"),
            "CODEX_HOME": str(self.root / "legacy-empty-codex"),
        }
        installed = self.run_core(
            "install", "--agent", "claude", "--profile", "software-dev", "--target", str(target),
            env=environment,
        )
        self.assertEqual(installed.returncode, 0, installed.stdout + installed.stderr)
        state_path = target / ".agentsmith" / "state.json"
        legacy_state = json.loads(state_path.read_text(encoding="utf-8"))
        legacy_state.pop("schema_version")
        legacy_state.pop("installation")
        state_path.write_text(json.dumps(legacy_state, indent=2) + "\n", encoding="utf-8")
        codex_config = Path(environment["CODEX_HOME"]) / "config.toml"
        codex_config.parent.mkdir(parents=True)
        codex_config.write_text('[mcp_servers.context7]\ncommand = "unselected"\n', encoding="utf-8")

        with mock.patch.dict(os.environ, environment, clear=False):
            reconstructed = runtime.reconstruct_pre_manifest_installation(target.resolve(), "project", legacy_state)

        self.assertEqual(reconstructed["agents"], ["claude"])
        self.assertFalse(reconstructed["capabilities"]["skills"])
        self.assertEqual(reconstructed["capabilities"]["mcp"], [])

    def test_post_update_health_rejects_false_skills_but_ignores_global_foreign_mcp(self) -> None:
        home = self.root / "false-reconstruction-home"
        codex_home = self.root / "false-reconstruction-codex"
        environment = {**os.environ, "HOME": str(home), "CODEX_HOME": str(codex_home)}
        installed = self.run_core(
            "install", "--agent", "claude", "--global", "--with-skills", env=environment,
        )
        self.assertEqual(installed.returncode, 0, installed.stdout + installed.stderr)
        (home / ".claude.json").write_text("{not-json\n", encoding="utf-8")
        state_path = home / ".agentsmith" / "state.json"
        state = json.loads(state_path.read_text(encoding="utf-8"))
        installation = state["installation"]
        installation["source"] = {"release": f"v{CURRENT_VERSION}", "commit": "a" * 40}
        installation["capabilities"]["skills"] = False
        state_path.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
        plan = {
            "scope": "global",
            "target": str(home.resolve()),
            "roots": {
                "target": str(home.resolve()),
                "home": str(home.resolve()),
                "codex_home": str(codex_home.resolve()),
            },
            "release": {
                "tag": f"v{CURRENT_VERSION}",
                "version": CURRENT_VERSION,
                "commit": "a" * 40,
            },
            "installation": installation,
            "proposed_changes": [],
            "migration_warnings": [
                "Pre-manifest installation choices were reconstructed from managed markers and ownership state; "
                "apply will persist schema version 1."
            ],
        }

        with mock.patch.dict(os.environ, environment, clear=False), self.assertRaisesRegex(
            runtime.CliError, "skill evidence was omitted"
        ):
            runtime.validate_post_update_health(plan)

        installation["capabilities"]["skills"] = True
        state_path.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
        with mock.patch.dict(os.environ, environment, clear=False):
            runtime.validate_post_update_health(plan)

        auxiliary = home / ".agents" / "skills" / "writing-rules" / "HARNESS-SURFACES.md"
        auxiliary.unlink()
        with mock.patch.dict(os.environ, environment, clear=False), self.assertRaisesRegex(
            runtime.CliError, "managed skill inventory is missing a file"
        ):
            runtime.validate_post_update_health(plan)

    def test_assemble_only_is_preserved_for_project_and_global_updates(self) -> None:
        self.commit_and_tag(CURRENT_VERSION)
        self.commit_and_tag(NEXT_VERSION)
        cloned = subprocess.run(
            ["git", "clone", "-q", "--no-local", "--bare", str(self.seed), str(self.remote)],
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(cloned.returncode, 0, cloned.stdout + cloned.stderr)
        for scope in ("project", "global"):
            with self.subTest(scope=scope):
                target = self.root / f"assemble-only-{scope}-project"
                target.mkdir()
                home = self.root / f"assemble-only-{scope}-home"
                codex_home = self.root / f"assemble-only-{scope}-codex"
                environment = {**os.environ, "HOME": str(home), "CODEX_HOME": str(codex_home)}
                scope_arguments = ["--global"] if scope == "global" else ["--target", str(target)]
                installed = self.run_core(
                    "install", "--agent", "claude,codex", "--profile", "software-dev",
                    "--assemble-only", *scope_arguments, env=environment,
                )
                self.assertEqual(installed.returncode, 0, installed.stdout + installed.stderr)
                state_root = home if scope == "global" else target
                state_path = state_root / ".agentsmith" / "state.json"
                state = json.loads(state_path.read_text(encoding="utf-8"))
                self.assertTrue(state["installation"]["assemble_only"])
                self.assertEqual(state["installation"]["safety"], {})
                home_state_path = home / ".agentsmith" / "state.json"
                home_state = json.loads(home_state_path.read_text(encoding="utf-8")) if home_state_path.exists() else {}
                self.assertNotIn("native_safety", home_state)
                native_paths = [
                    home / ".claude" / "settings.json",
                    home / ".claude" / "agentsmith-statusline.py",
                    codex_home / "config.toml",
                ]
                self.assertTrue(all(not path.exists() for path in native_paths))
                plan_path = self.root / f"assemble-only-{scope}-plan.json"

                planned = self.run_core(
                    "update", "plan", *scope_arguments, "--version", NEXT_TAG,
                    "--from", str(self.remote), "--save", str(plan_path), env=environment,
                )

                self.assertEqual(planned.returncode, 0, planned.stdout + planned.stderr)
                plan = json.loads(plan_path.read_text(encoding="utf-8"))
                self.assertTrue(plan["installation"]["assemble_only"])
                self.assertFalse(any(
                    item["path"] in {".claude/settings.json", ".claude/agentsmith-statusline.py", "config.toml"}
                    for item in plan["proposed_changes"]
                ))
                applied = self.run_core("update", "apply", "--plan", str(plan_path), env=environment)
                self.assertEqual(applied.returncode, 0, applied.stdout + applied.stderr)
                self.assertTrue(all(not path.exists() for path in native_paths))
                updated = json.loads(state_path.read_text(encoding="utf-8"))["installation"]
                self.assertTrue(updated["assemble_only"])
                self.assertEqual(updated["safety"], {})

    def test_container_safety_survives_update_health(self) -> None:
        # Claude reports acceptEdits for container too; the health check must not call that cautious.
        self.commit_and_tag(NEXT_VERSION)
        cloned = subprocess.run(
            ["git", "clone", "-q", "--no-local", "--bare", str(self.seed), str(self.remote)],
            text=True, capture_output=True, check=False,
        )
        self.assertEqual(cloned.returncode, 0, cloned.stdout + cloned.stderr)
        target = self.root / "container-project"
        target.mkdir()
        home = self.root / "container-home"
        environment = {**os.environ, "HOME": str(home), "USERPROFILE": str(home),
                       "CODEX_HOME": str(self.root / "container-codex")}
        installed = self.run_core(
            "install", "--agent", "claude,codex", "--profile", "software-dev", "--safety", "container",
            "--target", str(target), env=environment,
        )
        self.assertEqual(installed.returncode, 0, installed.stdout + installed.stderr)
        plan_path = self.root / "container-plan.json"
        planned = self.run_core(
            "update", "plan", "--target", str(target), "--version", NEXT_TAG,
            "--from", str(self.remote), "--save", str(plan_path), env=environment,
        )
        self.assertEqual(planned.returncode, 0, planned.stdout + planned.stderr)
        applied = self.run_core("update", "apply", "--plan", str(plan_path), env=environment)
        self.assertEqual(applied.returncode, 0, applied.stdout + applied.stderr)
        state = json.loads((target / ".agentsmith" / "state.json").read_text(encoding="utf-8"))
        self.assertEqual(state["installation"]["safety"], {"claude": "container", "codex": "container"})
        # A project install keeps Claude's mode in the project, before and after the update.
        project_settings = json.loads((target / ".claude" / "settings.json").read_text(encoding="utf-8"))
        self.assertEqual(project_settings["permissions"]["defaultMode"], "acceptEdits")
        home_settings = json.loads((home / ".claude" / "settings.json").read_text(encoding="utf-8"))
        self.assertNotIn("permissions", home_settings)

    def test_project_profile_is_authenticated_by_the_update_plan(self) -> None:
        self.commit_and_tag(NEXT_VERSION)
        self.publish_remote()
        target = self.root / "project-profile"
        profile = target / ".agentsmith" / "profiles" / "house.md"
        profile.parent.mkdir(parents=True)
        reviewed = "# House rules\n\nHOUSE_PROFILE_REVIEWED\n"
        profile.write_text(reviewed, encoding="utf-8")
        environment = self.isolated_environment(self.root / "profile-home", self.root / "profile-codex")
        installed = self.run_core(
            "install", "--agent", "codex", "--profile", "software-dev,project:house", "--assemble-only",
            "--target", str(target), env=environment,
        )
        self.assertEqual(installed.returncode, 0, installed.stdout + installed.stderr)
        plan_path = self.root / "profile-plan.json"
        planned = self.run_core(
            "update", "plan", "--target", str(target), "--version", NEXT_TAG,
            "--from", str(self.remote), "--save", str(plan_path), env=environment,
        )
        self.assertEqual(planned.returncode, 0, planned.stdout + planned.stderr)
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
        self.assertIn(
            ("target", ".agentsmith/profiles/house.md"),
            {(item["root"], item["path"]) for item in plan["fingerprints"]},
        )
        self.assertNotIn(".agentsmith/profiles/house.md", [item["path"] for item in plan["proposed_changes"]])

        profile.write_text("# House rules\n\nTAMPERED_AFTER_REVIEW\n", encoding="utf-8")
        tampered = self.run_core("update", "apply", "--plan", str(plan_path), env=environment)
        self.assertNotEqual(tampered.returncode, 0, tampered.stdout + tampered.stderr)
        self.assertIn("changed after planning", tampered.stderr)
        self.assertNotIn("TAMPERED_AFTER_REVIEW", (target / "AGENTS.md").read_text(encoding="utf-8"))

        profile.write_text(reviewed, encoding="utf-8")
        applied = self.run_core("update", "apply", "--plan", str(plan_path), env=environment)
        self.assertEqual(applied.returncode, 0, applied.stdout + applied.stderr)
        agents = (target / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("HOUSE_PROFILE_REVIEWED", agents)
        self.assertIn("Profiles: software-dev,project:house.", agents)
        self.assertEqual(profile.read_text(encoding="utf-8"), reviewed)

    def test_update_keeps_pack_files_owned_and_byte_identical(self) -> None:
        """An update rebuilds pack skills from the pack copy: nothing of the pack changes or is dropped."""
        self.check_pack_update(customize=False)

    def test_update_keeps_a_customized_pack_skill_and_its_baseline(self) -> None:
        self.check_pack_update(customize=True)

    def check_pack_update(self, *, customize: bool) -> None:
        self.commit_and_tag(NEXT_VERSION)
        self.publish_remote()
        target = self.root / "pack project"
        target.mkdir()
        source = self.root / "pack source"
        (source / "skills" / "reconcile").mkdir(parents=True)
        (source / "agentsmith-pack.toml").write_text(
            'schema_version = 0\n\n[pack]\nname = "data-checks"\nversion = "0.1.0"\n'
            'description = "Checks for spreadsheet work."\nprofile = "profile.md"\n\n'
            '[connectors.ledger]\ncommand = "npx"\nargs = ["-y", "ledger-mcp@1.2.3"]\n\n'
            '[[verify]]\nlabel = "reconcile"\ncommand = "python3 .agentsmith/packs/data-checks/checks/reconcile.py"\n',
            encoding="utf-8",
        )
        (source / "skills" / "reconcile" / "SKILL.md").write_text(
            "---\nname: reconcile\ndescription: Reconcile two tables. Use when totals must match a source.\n---\n\n"
            "# Reconcile\n\n1. Compare the totals.\n", encoding="utf-8")
        (source / "profile.md").write_text("## Data work\n\nPACK_PROFILE_PROBE\n", encoding="utf-8")
        environment = self.isolated_environment(self.root / "pack-home", self.root / "pack-codex")
        installed = self.run_core(
            "install", "--agent", "claude,codex", "--profile", "software-dev,pack:data-checks",
            "--target", str(target), "--pack", str(source), env=environment,
        )
        self.assertEqual(installed.returncode, 0, installed.stdout + installed.stderr)
        pack_paths = (".agentsmith/packs/", ".agents/skills/reconcile/", ".claude/skills/reconcile/",
                      ".mcp.json", ".codex/config.toml")
        def pack_files() -> dict[str, bytes]:
            return {path.relative_to(target).as_posix(): path.read_bytes() for path in target.rglob("*")
                    if path.is_file() and path.relative_to(target).as_posix().startswith(pack_paths)
                    and ".bak." not in path.name}
        if customize:
            edited = target / ".agents/skills/reconcile/SKILL.md"
            edited.write_text(edited.read_text(encoding="utf-8") + "\nMY_OWN_STEP\n", encoding="utf-8")
        before = pack_files()
        self.assertIn(".claude/skills/reconcile/SKILL.md", before)
        state_before = json.loads((target / ".agentsmith/state.json").read_text(encoding="utf-8"))
        plan_path = self.root / "pack-plan.json"
        planned = self.run_core(
            "update", "plan", "--target", str(target), "--version", NEXT_TAG,
            "--from", str(self.remote), "--save", str(plan_path), env=environment,
        )
        self.assertEqual(planned.returncode, 0, planned.stdout + planned.stderr)
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
        fingerprinted = {item["path"] for item in plan["fingerprints"]}
        self.assertIn(".agentsmith/packs/data-checks/agentsmith-pack.toml", fingerprinted)
        self.assertIn(".agents/skills/reconcile/SKILL.md", fingerprinted)
        proposed = [item["path"] for item in plan["proposed_changes"] if item["path"].startswith(pack_paths)]
        # A customized canonical skill stays as it is; the derived Claude adapter follows it, as for
        # bundled skills. Nothing else of the pack changes.
        expected = {**before, ".claude/skills/reconcile/SKILL.md": before[".agents/skills/reconcile/SKILL.md"]}
        self.assertEqual(proposed, [".claude/skills/reconcile/SKILL.md"] if customize else [], plan["proposed_changes"])

        applied = self.run_core("update", "apply", "--plan", str(plan_path), env=environment)

        self.assertEqual(applied.returncode, 0, applied.stdout + applied.stderr)
        self.assertEqual(pack_files(), expected)
        state = json.loads((target / ".agentsmith/state.json").read_text(encoding="utf-8"))
        self.assertEqual(state["installation"]["packs"], state_before["installation"]["packs"])
        owned = {item["path"] for item in state["installation"]["managed_files"]}
        self.assertTrue({".agents/skills/reconcile/SKILL.md", ".claude/skills/reconcile/SKILL.md"} <= owned)
        recorded = {item["path"]: item["sha256"] for item in state["installation"]["managed_files"]}
        canonical_hash = hashlib.sha256(before[".agents/skills/reconcile/SKILL.md"]).hexdigest()
        # Still recorded with the pack's bytes, so the edit keeps counting as the person's own.
        self.assertEqual(recorded[".agents/skills/reconcile/SKILL.md"] != canonical_hash, customize)
        agents = (target / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn(NEXT_RELEASE_PROBE, agents)
        self.assertIn("PACK_PROFILE_PROBE", agents)
        removed = self.run_core("install", "--uninstall", "--agent", "claude,codex", "--target", str(target),
                                env=environment)
        self.assertEqual(removed.returncode, 0, removed.stdout + removed.stderr)
        self.assertEqual((target / ".agents/skills/reconcile").exists(), customize)
        self.assertFalse((target / ".mcp.json").exists())

    def test_assemble_only_migration_requires_unambiguous_native_ownership(self) -> None:
        self.commit_and_tag(NEXT_VERSION)
        cloned = subprocess.run(
            ["git", "clone", "-q", "--no-local", "--bare", str(self.seed), str(self.remote)],
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(cloned.returncode, 0, cloned.stdout + cloned.stderr)
        project = self.root / "legacy-assemble-only-project"
        project.mkdir()
        project_home = self.root / "legacy-assemble-only-home"
        project_environment = {
            **os.environ,
            "HOME": str(project_home),
            "CODEX_HOME": str(self.root / "legacy-assemble-only-codex"),
        }
        installed = self.run_core(
            "install", "--agent", "claude", "--profile", "software-dev", "--assemble-only",
            "--target", str(project), env=project_environment,
        )
        self.assertEqual(installed.returncode, 0, installed.stdout + installed.stderr)
        (project / ".agentsmith" / "state.json").write_text("{}\n", encoding="utf-8")
        plan_path = self.root / "legacy-assemble-only-plan.json"

        planned = self.run_core(
            "update", "plan", "--target", str(project), "--version", NEXT_TAG,
            "--from", str(self.remote), "--save", str(plan_path), env=project_environment,
        )

        self.assertEqual(planned.returncode, 0, planned.stdout + planned.stderr)
        self.assertTrue(json.loads(plan_path.read_text(encoding="utf-8"))["installation"]["assemble_only"])

        global_home = self.root / "legacy-mixed-home"
        global_codex = self.root / "legacy-mixed-codex"
        global_environment = {**os.environ, "HOME": str(global_home), "CODEX_HOME": str(global_codex)}
        global_installed = self.run_core(
            "install", "--agent", "claude,codex", "--global", "--profile", "software-dev",
            env=global_environment,
        )
        self.assertEqual(global_installed.returncode, 0, global_installed.stdout + global_installed.stderr)
        global_state_path = global_home / ".agentsmith" / "state.json"
        global_state = json.loads(global_state_path.read_text(encoding="utf-8"))
        global_state.pop("installation")
        global_state.pop("schema_version")
        global_state["native_safety"].pop("codex")
        global_state_path.write_text(json.dumps(global_state) + "\n", encoding="utf-8")

        mixed = self.run_core(
            "update", "plan", "--global", "--version", NEXT_TAG, "--from", str(self.remote),
            env=global_environment,
        )

        self.assertNotEqual(mixed.returncode, 0)
        self.assertIn("assemble-only", mixed.stderr)

        global_state["native_safety"] = {"claude": None, "codex": None}
        global_state_path.write_text(json.dumps(global_state) + "\n", encoding="utf-8")
        invalid = self.run_core(
            "update", "plan", "--global", "--version", NEXT_TAG, "--from", str(self.remote),
            env=global_environment,
        )
        self.assertNotEqual(invalid.returncode, 0)
        self.assertIn("assemble-only", invalid.stderr)

    def test_schema_one_manifest_without_assemble_only_requires_reinstall(self) -> None:
        target = self.root / "old-schema-one"
        target.mkdir()
        environment = {
            **os.environ,
            "HOME": str(self.root / "old-schema-home"),
            "CODEX_HOME": str(self.root / "old-schema-codex"),
        }
        installed = self.run_core(
            "install", "--agent", "codex", "--profile", "software-dev", "--target", str(target),
            env=environment,
        )
        self.assertEqual(installed.returncode, 0, installed.stdout + installed.stderr)
        state_path = target / ".agentsmith" / "state.json"
        state = json.loads(state_path.read_text(encoding="utf-8"))
        state["installation"].pop("assemble_only", None)
        state_path.write_text(json.dumps(state) + "\n", encoding="utf-8")

        planned = self.run_core(
            "update", "plan", "--target", str(target), "--from", str(self.root / "unused.git"),
            env=environment,
        )

        self.assertNotEqual(planned.returncode, 0)
        self.assertIn("--assemble-only", planned.stderr)
        self.assertIn("rerun install", planned.stderr)

        state["installation"]["assemble_only"] = "false"
        state_path.write_text(json.dumps(state) + "\n", encoding="utf-8")
        malformed = self.run_core(
            "update", "plan", "--target", str(target), "--from", str(self.root / "unused.git"),
            env=environment,
        )
        self.assertNotEqual(malformed.returncode, 0)
        self.assertIn("must be true or false", malformed.stderr)

    def test_plan_rejects_future_state_schema_instead_of_reconstructing_it(self) -> None:
        target = self.root / "future-schema-project"
        target.mkdir()
        environment = {
            **os.environ,
            "HOME": str(self.root / "future-schema-home"),
            "CODEX_HOME": str(self.root / "future-schema-codex"),
        }
        installed = self.run_core(
            "install", "--agent", "codex", "--profile", "software-dev", "--target", str(target),
            env=environment,
        )
        self.assertEqual(installed.returncode, 0, installed.stdout + installed.stderr)
        state_path = target / ".agentsmith" / "state.json"
        state = json.loads(state_path.read_text(encoding="utf-8"))
        state["schema_version"] = 2
        state_path.write_text(json.dumps(state) + "\n", encoding="utf-8")

        planned = self.run_core(
            "update", "plan", "--target", str(target), "--from", str(self.root / "must-not-be-read.git"),
            env=environment,
        )

        self.assertNotEqual(planned.returncode, 0)
        self.assertIn("unsupported schema", planned.stderr)
        self.assertNotIn("Update check failed", planned.stderr)
        self.assertEqual(json.loads(state_path.read_text(encoding="utf-8"))["schema_version"], 2)

    def test_global_update_is_scoped_and_rolls_back_managed_home_files(self) -> None:
        self.commit_and_tag(CURRENT_VERSION)
        self.commit_and_tag(NEXT_VERSION)
        cloned = subprocess.run(
            ["git", "clone", "-q", "--no-local", "--bare", str(self.seed), str(self.remote)],
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(cloned.returncode, 0, cloned.stdout + cloned.stderr)
        home = self.root / "global-home"
        codex_home = self.root / "global-codex"
        environment = {**os.environ, "HOME": str(home), "CODEX_HOME": str(codex_home)}
        installed = self.run_core(
            "install", "--agent", "codex", "--global", "--profile", "software-dev",
            "--operator-name", "Global Operator", "--with-handoff-hooks", env=environment,
        )
        self.assertEqual(installed.returncode, 0, installed.stdout + installed.stderr)
        managed_paths = [
            home / ".agentsmith" / "state.json",
            home / ".agentsmith" / "agentsmith.py",
            codex_home / "AGENTS.md",
            codex_home / "config.toml",
            codex_home / "hooks.json",
        ]
        before = {path: path.read_bytes() for path in managed_paths}
        plan_path = self.root / "global-plan.json"
        planned = self.run_core(
            "update", "plan", "--global", "--version", NEXT_TAG, "--from", str(self.remote),
            "--save", str(plan_path), env=environment,
        )
        self.assertEqual(planned.returncode, 0, planned.stdout + planned.stderr)

        applied = self.run_core("update", "apply", "--plan", str(plan_path), env=environment)

        self.assertEqual(applied.returncode, 0, applied.stdout + applied.stderr)
        self.assertIn(NEXT_RELEASE_PROBE, (codex_home / "AGENTS.md").read_text(encoding="utf-8"))
        hooks = json.loads((codex_home / "hooks.json").read_text(encoding="utf-8"))
        commands = [
            hook["command"]
            for entry in hooks["hooks"]["UserPromptSubmit"]
            for hook in entry["hooks"]
        ]
        self.assertTrue(any(str(home.resolve() / ".agentsmith" / "agentsmith.py") in command for command in commands))
        self.assertFalse(any("agentsmith-apply-" in command for command in commands))
        receipt_line = next(line for line in applied.stdout.splitlines() if "rollback receipt:" in line)
        receipt_path = Path(receipt_line.split("rollback receipt:", 1)[1].strip())
        rolled_back = self.run_core("update", "rollback", "--receipt", str(receipt_path), env=environment)
        self.assertEqual(rolled_back.returncode, 0, rolled_back.stdout + rolled_back.stderr)
        self.assertEqual({path: path.read_bytes() for path in managed_paths}, before)

    def test_update_refreshes_owned_skills_but_preserves_customized_skill(self) -> None:
        self.commit_and_tag(CURRENT_VERSION)
        self.commit_and_tag(NEXT_VERSION)
        cloned = subprocess.run(
            ["git", "clone", "-q", "--no-local", "--bare", str(self.seed), str(self.remote)],
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(cloned.returncode, 0, cloned.stdout + cloned.stderr)
        target = self.root / "skills project"
        target.mkdir()
        environment = {
            **os.environ,
            "HOME": str(self.root / "skills-home"),
            "CODEX_HOME": str(self.root / "skills-codex"),
        }
        installed = self.run_core(
            "install", "--agent", "codex", "--profile", "software-dev", "--target", str(target),
            "--with-skills", env=environment,
        )
        self.assertEqual(installed.returncode, 0, installed.stdout + installed.stderr)
        customized = target / ".agents" / "skills" / "example-skill" / "SKILL.md"
        state_path = target / ".agentsmith" / "state.json"
        original_inventory = json.loads(state_path.read_text(encoding="utf-8"))["installation"]["managed_files"]
        original_baseline = next(
            item["sha256"] for item in original_inventory
            if item["path"] == ".agents/skills/example-skill/SKILL.md"
        )
        customized.write_text(customized.read_text(encoding="utf-8") + "\nLOCAL CUSTOMIZATION\n", encoding="utf-8")
        rerun = self.run_core(
            "install", "--agent", "codex", "--profile", "software-dev", "--target", str(target),
            env=environment,
        )
        self.assertEqual(rerun.returncode, 0, rerun.stdout + rerun.stderr)
        rerun_inventory = json.loads(state_path.read_text(encoding="utf-8"))["installation"]["managed_files"]
        rerun_baseline = next(
            item["sha256"] for item in rerun_inventory
            if item["path"] == ".agents/skills/example-skill/SKILL.md"
        )
        self.assertEqual(rerun_baseline, original_baseline)
        self.assertNotEqual(rerun_baseline, hashlib.sha256(customized.read_bytes()).hexdigest())
        plan_path = self.root / "skills-plan.json"
        planned = self.run_core(
            "update", "plan", "--target", str(target), "--version", NEXT_TAG,
            "--from", str(self.remote), "--save", str(plan_path), env=environment,
        )
        self.assertEqual(planned.returncode, 0, planned.stdout + planned.stderr)

        applied = self.run_core("update", "apply", "--plan", str(plan_path), env=environment)

        self.assertEqual(applied.returncode, 0, applied.stdout + applied.stderr)
        handoff = target / ".agents" / "skills" / "handoff" / "SKILL.md"
        self.assertIn(NEXT_SKILL_PROBE, handoff.read_text(encoding="utf-8"))
        self.assertIn("LOCAL CUSTOMIZATION", customized.read_text(encoding="utf-8"))

    def test_colliding_skills_remain_foreign_until_force_replaces_them(self) -> None:
        self.commit_and_tag(CURRENT_VERSION)
        self.commit_and_tag(NEXT_VERSION)
        cloned = subprocess.run(
            ["git", "clone", "-q", "--no-local", "--bare", str(self.seed), str(self.remote)],
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(cloned.returncode, 0, cloned.stdout + cloned.stderr)
        target = self.root / "colliding-skills-project"
        target.mkdir()
        environment = {
            **os.environ,
            "HOME": str(self.root / "colliding-skills-home"),
            "CODEX_HOME": str(self.root / "colliding-skills-codex"),
        }
        collisions = [
            target / ".agents" / "skills" / "handoff" / "SKILL.md",
            target / ".claude" / "skills" / "handoff" / "SKILL.md",
        ]
        for index, path in enumerate(collisions):
            path.parent.mkdir(parents=True)
            if index == 0:
                path.write_bytes((ROOT / "skills" / "handoff" / "SKILL.md").read_bytes())
            else:
                path.write_text(f"FOREIGN COLLISION {index}\n", encoding="utf-8")
        before = {path: path.read_bytes() for path in collisions}

        installed = self.run_core(
            "install", "--agent", "claude", "--profile", "software-dev", "--target", str(target),
            "--with-skills", env=environment,
        )

        self.assertEqual(installed.returncode, 0, installed.stdout + installed.stderr)
        self.assertEqual({path: path.read_bytes() for path in collisions}, before)
        state_path = target / ".agentsmith" / "state.json"
        inventory_paths = {
            item["path"]
            for item in json.loads(state_path.read_text(encoding="utf-8"))["installation"]["managed_files"]
        }
        # The runtime keeps its own copy in .agentsmith/bundled/; only the skill folders are in question.
        self.assertFalse(any(path.endswith("/handoff/SKILL.md") and not path.startswith(".agentsmith/")
                             for path in inventory_paths))
        plan_path = self.root / "colliding-skills-plan.json"
        planned = self.run_core(
            "update", "plan", "--target", str(target), "--version", NEXT_TAG,
            "--from", str(self.remote), "--save", str(plan_path), env=environment,
        )
        self.assertEqual(planned.returncode, 0, planned.stdout + planned.stderr)
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
        self.assertFalse(any("/handoff/" in f"/{item['path']}/" and not item["path"].startswith(".agentsmith/")
                             for item in plan["proposed_changes"]))

        applied = self.run_core("update", "apply", "--plan", str(plan_path), env=environment)

        self.assertEqual(applied.returncode, 0, applied.stdout + applied.stderr)
        self.assertEqual({path: path.read_bytes() for path in collisions}, before)
        updated_inventory = {
            item["path"]
            for item in json.loads(state_path.read_text(encoding="utf-8"))["installation"]["managed_files"]
        }
        # The runtime keeps its own copy in .agentsmith/bundled/; only the skill folders are in question.
        self.assertFalse(any(path.endswith("/handoff/SKILL.md") and not path.startswith(".agentsmith/")
                             for path in updated_inventory))
        uninstalled = self.run_core(
            "install", "--agent", "claude", "--target", str(target), "--uninstall", env=environment,
        )
        self.assertEqual(uninstalled.returncode, 0, uninstalled.stdout + uninstalled.stderr)
        self.assertTrue(all(path.is_file() for path in collisions))
        self.assertEqual({path: path.read_bytes() for path in collisions}, before)

        force_target = self.root / "forced-colliding-skills-project"
        force_target.mkdir()
        forced_collisions = [
            force_target / ".agents" / "skills" / "handoff" / "SKILL.md",
            force_target / ".claude" / "skills" / "handoff" / "SKILL.md",
        ]
        for path in forced_collisions:
            path.parent.mkdir(parents=True)
            path.write_text("FOREIGN BEFORE FORCE\n", encoding="utf-8")
        forced = self.run_core(
            "install", "--agent", "claude", "--profile", "software-dev", "--target", str(force_target),
            "--with-skills", "--force", env=environment,
        )
        self.assertEqual(forced.returncode, 0, forced.stdout + forced.stderr)
        self.assertTrue(all(b"FOREIGN BEFORE FORCE" not in path.read_bytes() for path in forced_collisions))
        forced_inventory = {
            item["path"]
            for item in json.loads(
                (force_target / ".agentsmith" / "state.json").read_text(encoding="utf-8")
            )["installation"]["managed_files"]
        }
        self.assertTrue(all(
            path.relative_to(force_target).as_posix() in forced_inventory for path in forced_collisions
        ))

    def test_update_preserves_a_foreign_name_that_a_future_release_bundles(self) -> None:
        self.commit_and_tag(CURRENT_VERSION)
        future_source = self.seed / "skills" / "future-collision" / "SKILL.md"
        future_source.parent.mkdir(parents=True)
        future_source.write_text("# Candidate-owned version\n", encoding="utf-8")
        self.commit_and_tag(NEXT_VERSION)
        cloned = subprocess.run(
            ["git", "clone", "-q", "--no-local", "--bare", str(self.seed), str(self.remote)],
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(cloned.returncode, 0, cloned.stdout + cloned.stderr)
        target = self.root / "future-collision-project"
        target.mkdir()
        environment = {
            **os.environ,
            "HOME": str(self.root / "future-collision-home"),
            "CODEX_HOME": str(self.root / "future-collision-codex"),
        }
        foreign = target / ".agents" / "skills" / "future-collision" / "SKILL.md"
        foreign.parent.mkdir(parents=True)
        foreign.write_text("# User-owned version\n", encoding="utf-8")
        installed = self.run_core(
            "install", "--agent", "codex", "--profile", "software-dev", "--target", str(target),
            "--with-skills", env=environment,
        )
        self.assertEqual(installed.returncode, 0, installed.stdout + installed.stderr)
        before = foreign.read_bytes()
        plan_path = self.root / "future-collision-plan.json"

        planned = self.run_core(
            "update", "plan", "--target", str(target), "--version", NEXT_TAG,
            "--from", str(self.remote), "--save", str(plan_path), env=environment,
        )

        self.assertEqual(planned.returncode, 0, planned.stdout + planned.stderr)
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
        foreign_path = ".agents/skills/future-collision"
        self.assertIn({"root": "target", "path": foreign_path}, plan["foreign_skill_directories"])
        self.assertFalse(any(item["path"].startswith(foreign_path + "/") for item in plan["fingerprints"]))
        self.assertFalse(any(item["path"].startswith(foreign_path + "/") for item in plan["proposed_changes"]))

        applied = self.run_core("update", "apply", "--plan", str(plan_path), env=environment)

        self.assertEqual(applied.returncode, 0, applied.stdout + applied.stderr)
        self.assertEqual(foreign.read_bytes(), before)
        inventory = json.loads(
            (target / ".agentsmith" / "state.json").read_text(encoding="utf-8")
        )["installation"]["managed_files"]
        self.assertFalse(any(item["path"].startswith(foreign_path + "/") for item in inventory))

        second_plan_path = self.root / "future-collision-second-plan.json"
        second_planned = subprocess.run(
            [
                sys.executable, str(self.seed / "agentsmith.py"),
                "update", "plan", "--target", str(target), "--version", NEXT_TAG,
                "--from", str(self.remote), "--save", str(second_plan_path),
            ],
            text=True,
            capture_output=True,
            check=False,
            env=environment,
        )
        self.assertEqual(second_planned.returncode, 0, second_planned.stdout + second_planned.stderr)
        second_plan = json.loads(second_plan_path.read_text(encoding="utf-8"))
        self.assertIn({"root": "target", "path": foreign_path}, second_plan["foreign_skill_directories"])
        self.assertFalse(
            any(item["path"].startswith(foreign_path + "/") for item in second_plan["fingerprints"])
        )
        self.assertFalse(
            any(item["path"].startswith(foreign_path + "/") for item in second_plan["proposed_changes"])
        )

    def test_project_mcp_is_authenticated_updated_and_rolled_back_with_foreign_servers(self) -> None:
        self.commit_and_tag(CURRENT_VERSION)
        self.commit_and_tag(NEXT_VERSION)
        cloned = subprocess.run(
            ["git", "clone", "-q", "--no-local", "--bare", str(self.seed), str(self.remote)],
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(cloned.returncode, 0, cloned.stdout + cloned.stderr)
        for agent_id in ("claude", "codex"):
            with self.subTest(agent=agent_id):
                target = self.root / f"{agent_id}-mcp-project"
                target.mkdir()
                environment = {
                    **os.environ,
                    "HOME": str(self.root / f"{agent_id}-mcp-home"),
                    "CODEX_HOME": str(self.root / f"{agent_id}-mcp-codex-home"),
                }
                installed = self.run_core(
                    "install", "--agent", agent_id, "--profile", "software-dev", "--target", str(target),
                    "--with-mcp", "context7", env=environment,
                )
                self.assertEqual(installed.returncode, 0, installed.stdout + installed.stderr)
                if agent_id == "claude":
                    mcp_path = target / ".mcp.json"
                    foreign = {
                        "mcpServers": {"foreign": {"command": "foreign", "args": ["--keep"]}},
                        "foreignTopLevel": {"keep": True},
                    }
                    mcp_path.write_text(json.dumps(foreign, indent=2) + "\n", encoding="utf-8")
                else:
                    mcp_path = target / ".codex" / "config.toml"
                    mcp_path.write_text(
                        'foreign_setting = "keep"\n\n[mcp_servers.foreign]\n'
                        'command = "foreign"\nargs = ["--keep"]\n',
                        encoding="utf-8",
                    )
                before = mcp_path.read_bytes()
                plan_path = self.root / f"{agent_id}-mcp-plan.json"

                planned = self.run_core(
                    "update", "plan", "--target", str(target), "--version", NEXT_TAG,
                    "--from", str(self.remote), "--save", str(plan_path), env=environment,
                )

                self.assertEqual(planned.returncode, 0, planned.stdout + planned.stderr)
                plan = json.loads(plan_path.read_text(encoding="utf-8"))
                relative = ".mcp.json" if agent_id == "claude" else ".codex/config.toml"
                fingerprint = next(
                    item for item in plan["fingerprints"]
                    if item["root"] == "target" and item["path"] == relative
                )
                self.assertEqual(fingerprint["sha256"], hashlib.sha256(before).hexdigest())
                self.assertTrue(any(
                    item["root"] == "target" and item["path"] == relative
                    for item in plan["proposed_changes"]
                ))

                applied = self.run_core("update", "apply", "--plan", str(plan_path), env=environment)

                self.assertEqual(applied.returncode, 0, applied.stdout + applied.stderr)
                inspected = runtime.inspect_mcp(
                    agent_id,
                    {"skills_tools": {"mcp": {"client_support": "native"}}},
                    target,
                )
                self.assertEqual(inspected["managed_names"], ["context7"])
                self.assertEqual(inspected["foreign_names"], ["foreign"])
                if agent_id == "claude":
                    updated = json.loads(mcp_path.read_text(encoding="utf-8"))
                    self.assertEqual(updated["foreignTopLevel"], {"keep": True})
                    self.assertEqual(
                        updated["mcpServers"]["foreign"],
                        {"command": "foreign", "args": ["--keep"]},
                    )
                else:
                    import tomllib
                    updated = tomllib.loads(mcp_path.read_text(encoding="utf-8"))
                    self.assertEqual(updated["foreign_setting"], "keep")
                    self.assertEqual(
                        updated["mcp_servers"]["foreign"],
                        {"command": "foreign", "args": ["--keep"]},
                    )
                receipt_line = next(line for line in applied.stdout.splitlines() if "rollback receipt:" in line)
                receipt_path = Path(receipt_line.split("rollback receipt:", 1)[1].strip())
                receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
                self.assertTrue(any(item["root"] == "target" and item["path"] == relative for item in receipt["changes"]))

                rolled_back = self.run_core(
                    "update", "rollback", "--receipt", str(receipt_path), env=environment,
                )

                self.assertEqual(rolled_back.returncode, 0, rolled_back.stdout + rolled_back.stderr)
                self.assertEqual(mcp_path.read_bytes(), before)

    def test_weekly_check_reports_only_and_offline_failure_does_not_block_command(self) -> None:
        home = self.root / "weekly-home"
        codex_home = self.root / "weekly-codex"
        environment = {"HOME": str(home), "CODEX_HOME": str(codex_home)}
        state_path = home / ".agentsmith" / "state.json"
        state_path.parent.mkdir(parents=True)
        state_path.write_text(json.dumps({"update_policy": {"auto_check": "weekly"}}) + "\n", encoding="utf-8")
        output = io.StringIO()
        errors = io.StringIO()
        with mock.patch.dict(os.environ, environment, clear=False), mock.patch.object(
            runtime, "stable_release_tags", return_value=[(NEXT_PARTS, NEXT_TAG)]
        ) as checked, redirect_stdout(output), redirect_stderr(errors):
            result = runtime.run(["agents", "list"])
        self.assertEqual(result, 0)
        checked.assert_called_once_with(runtime.OFFICIAL_REMOTE, timeout_seconds=3)
        self.assertIn(f"update available: {NEXT_TAG}", output.getvalue())
        self.assertIn("claude", output.getvalue())

        state = json.loads(state_path.read_text(encoding="utf-8"))
        state["update_policy"]["last_attempt_at"] = "2000-01-01T00:00:00+00:00"
        state_path.write_text(json.dumps(state) + "\n", encoding="utf-8")
        with mock.patch.dict(os.environ, environment, clear=False), mock.patch.object(
            runtime, "stable_release_tags", side_effect=runtime.CliError("offline")
        ), redirect_stdout(io.StringIO()), redirect_stderr(errors):
            offline_result = runtime.run(["agents", "list"])
        self.assertEqual(offline_result, 0)
        self.assertIn("weekly update check skipped", errors.getvalue())

        state["update_policy"]["last_attempt_at"] = "2000-01-01T00:00:00+00:00"
        state_path.write_text(json.dumps(state) + "\n", encoding="utf-8")
        write_errors = io.StringIO()
        with mock.patch.dict(os.environ, environment, clear=False), mock.patch.object(
            runtime, "record_state", side_effect=PermissionError("read-only home")
        ), redirect_stdout(io.StringIO()), redirect_stderr(write_errors):
            write_failure_result = runtime.run(["agents", "list"])
        self.assertEqual(write_failure_result, 0)
        self.assertIn("weekly update check skipped", write_errors.getvalue())

    def test_failed_post_apply_health_check_restores_pre_update_bytes_automatically(self) -> None:
        self.commit_and_tag(CURRENT_VERSION)
        self.commit_and_tag(NEXT_VERSION, broken_doctor=True)
        cloned = subprocess.run(
            ["git", "clone", "-q", "--no-local", "--bare", str(self.seed), str(self.remote)],
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(cloned.returncode, 0, cloned.stdout + cloned.stderr)
        target = self.root / "failed apply project"
        target.mkdir()
        environment = {
            **os.environ,
            "HOME": str(self.root / "failed-home"),
            "CODEX_HOME": str(self.root / "failed-codex"),
        }
        installed = self.run_core(
            "install", "--agent", "codex", "--profile", "software-dev", "--target", str(target),
            env=environment,
        )
        self.assertEqual(installed.returncode, 0, installed.stdout + installed.stderr)
        plan_path = self.root / "failed-plan.json"
        planned = self.run_core(
            "update", "plan", "--target", str(target), "--version", NEXT_TAG,
            "--from", str(self.remote), "--save", str(plan_path), env=environment,
        )
        self.assertEqual(planned.returncode, 0, planned.stdout + planned.stderr)
        before = {path.relative_to(target): path.read_bytes() for path in target.rglob("*") if path.is_file()}

        applied = self.run_core("update", "apply", "--plan", str(plan_path), env=environment)

        self.assertNotEqual(applied.returncode, 0)
        self.assertIn("Post-update doctor failed", applied.stderr)
        after = {path.relative_to(target): path.read_bytes() for path in target.rglob("*") if path.is_file()}
        self.assertEqual(after, before)
        receipt_root = Path(environment["HOME"]) / ".agentsmith" / "update-receipts"
        self.assertFalse(receipt_root.exists())

    def test_apply_rejects_changed_candidate_installer_semantics_for_project_scope(self) -> None:
        self.commit_and_tag(CURRENT_VERSION)
        self.commit_and_tag(NEXT_VERSION, broken_runtime_health=True)
        cloned = subprocess.run(
            ["git", "clone", "-q", "--no-local", "--bare", str(self.seed), str(self.remote)],
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(cloned.returncode, 0, cloned.stdout + cloned.stderr)
        target = self.root / "stale runtime project"
        target.mkdir()
        environment = {
            **os.environ,
            "HOME": str(self.root / "stale-project-home"),
            "CODEX_HOME": str(self.root / "stale-project-codex"),
        }
        installed = self.run_core(
            "install", "--agent", "codex", "--profile", "software-dev", "--target", str(target),
            env=environment,
        )
        self.assertEqual(installed.returncode, 0, installed.stdout + installed.stderr)
        before = {path.relative_to(target): path.read_bytes() for path in target.rglob("*") if path.is_file()}
        plan_path = self.root / "stale-project-plan.json"
        planned = self.run_core(
            "update", "plan", "--target", str(target), "--version", NEXT_TAG,
            "--from", str(self.remote), "--save", str(plan_path), env=environment,
        )
        self.assertEqual(planned.returncode, 0, planned.stdout + planned.stderr)

        applied = self.run_core("update", "apply", "--plan", str(plan_path), env=environment)

        self.assertNotEqual(applied.returncode, 0)
        self.assertIn("staged managed changes do not match the authenticated plan", applied.stderr)
        after = {path.relative_to(target): path.read_bytes() for path in target.rglob("*") if path.is_file()}
        self.assertEqual(after, before)

    def test_apply_rejects_changed_candidate_installer_semantics_for_global_scope(self) -> None:
        self.commit_and_tag(CURRENT_VERSION)
        self.commit_and_tag(NEXT_VERSION, broken_runtime_health=True)
        cloned = subprocess.run(
            ["git", "clone", "-q", "--no-local", "--bare", str(self.seed), str(self.remote)],
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(cloned.returncode, 0, cloned.stdout + cloned.stderr)
        home = self.root / "stale-global-home"
        codex_home = self.root / "stale-global-codex"
        environment = {**os.environ, "HOME": str(home), "CODEX_HOME": str(codex_home)}
        installed = self.run_core(
            "install", "--agent", "codex", "--global", "--with-handoff-hooks", env=environment,
        )
        self.assertEqual(installed.returncode, 0, installed.stdout + installed.stderr)
        observed = [
            home / ".agentsmith" / "state.json",
            home / ".agentsmith" / "agentsmith.py",
            codex_home / "AGENTS.md",
            codex_home / "config.toml",
            codex_home / "hooks.json",
        ]
        before = {path: path.read_bytes() for path in observed}
        plan_path = self.root / "stale-global-plan.json"
        planned = self.run_core(
            "update", "plan", "--global", "--version", NEXT_TAG,
            "--from", str(self.remote), "--save", str(plan_path), env=environment,
        )
        self.assertEqual(planned.returncode, 0, planned.stdout + planned.stderr)

        applied = self.run_core("update", "apply", "--plan", str(plan_path), env=environment)

        self.assertNotEqual(applied.returncode, 0)
        self.assertIn("staged managed changes do not match the authenticated plan", applied.stderr)
        self.assertEqual({path: path.read_bytes() for path in observed}, before)

    def test_atomic_replace_retries_transient_sharing_denial_with_a_fixed_cap(self) -> None:
        source = Path("temporary-update-file")
        destination = Path("managed-destination")
        with mock.patch.object(
            Path, "replace", side_effect=[PermissionError("sharing violation"), PermissionError("sharing violation"), None]
        ) as replaced, mock.patch.object(runtime.time, "sleep") as slept:
            runtime.replace_with_retry(source, destination)
        self.assertEqual(replaced.call_count, 3)
        self.assertEqual([call.args[0] for call in slept.call_args_list], [0.05, 0.1])

    def test_shadow_path_translation_rewrites_canonical_aliases(self) -> None:
        shadow = self.root / "alias" / ".." / "shadow"
        canonical_shadow = shadow.resolve()
        actual = self.root / "actual"
        content = str(canonical_shadow / ".agentsmith" / "agentsmith.py").encode("utf-8")

        translated = runtime.translate_root_paths(
            content,
            {"target": shadow},
            {"target": str(actual)},
        ).decode("utf-8")

        self.assertEqual(translated, str(actual / ".agentsmith" / "agentsmith.py"))

    def test_proposal_mismatch_summary_names_paths_and_fields_without_contents(self) -> None:
        expected = [{
            "root": "home",
            "path": ".agentsmith/state.json",
            "operation": "replace",
            "before_sha256": "a" * 64,
            "before_mode": 0o600,
            "after_sha256": "b" * 64,
            "after_mode": 0o600,
        }]
        actual = [{**expected[0], "after_sha256": "c" * 64, "after_mode": 0o666}, {
            "root": "home",
            "path": ".claude/settings.json",
            "operation": "create",
            "before_sha256": None,
            "before_mode": None,
            "after_sha256": "d" * 64,
            "after_mode": 0o600,
        }]

        summary = runtime.proposal_mismatch_summary(expected, actual)

        self.assertEqual(
            summary,
            "changed home:.agentsmith/state.json (after_mode, after_sha256); "
            "unexpected home:.claude/settings.json",
        )
        self.assertNotIn("b" * 64, summary)
        self.assertNotIn("c" * 64, summary)

    def test_translated_statusline_hash_tracks_the_translated_wrapper_bytes(self) -> None:
        home = self.root / "translated-home"
        wrapper_path = home / ".claude" / "agentsmith-statusline.ps1"
        before = b"shadow-specific wrapper\n"
        after = b"live-path wrapper\n"
        state = {
            "native_statuslines": {
                "claude": {
                    "files": {str(wrapper_path): hashlib.sha256(before).hexdigest()},
                },
            },
        }
        translated = {
            "home": {
                ".agentsmith/state.json": (
                    (json.dumps(state, indent=2, ensure_ascii=False) + "\n").encode("utf-8"),
                    0o600,
                ),
                ".claude/agentsmith-statusline.ps1": (after, 0o600),
            },
        }

        runtime.refresh_translated_statusline_hashes(
            {"roots": {"home": str(home)}}, translated
        )

        rendered = json.loads(translated["home"][".agentsmith/state.json"][0])
        recorded = rendered["native_statuslines"]["claude"]["files"][str(wrapper_path)]
        self.assertEqual(recorded, hashlib.sha256(after).hexdigest())

    def test_doctor_tilde_paths_use_the_runtime_home_override(self) -> None:
        isolated_home = self.root / "doctor-runtime-home"

        with mock.patch.object(runtime, "home_dir", return_value=isolated_home):
            resolved = runtime.resolve_doctor_path("~/.claude/CLAUDE.md")

        self.assertEqual(resolved, (isolated_home / ".claude" / "CLAUDE.md").resolve())

    def test_statusline_update_is_staged_without_touching_live_installation(self) -> None:
        self.commit_and_tag(CURRENT_VERSION)
        self.commit_and_tag(NEXT_VERSION, statusline_probe=NEXT_STATUSLINE_PROBE)
        cloned = subprocess.run(
            ["git", "clone", "-q", "--no-local", "--bare", str(self.seed), str(self.remote)],
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(cloned.returncode, 0, cloned.stdout + cloned.stderr)
        target = self.root / "statusline project"
        target.mkdir()
        home = self.root / "statusline-home"
        environment = {
            **os.environ,
            "HOME": str(home),
            "CODEX_HOME": str(self.root / "statusline-codex"),
        }
        installed = self.run_core(
            "install", "--agent", "claude", "--profile", "software-dev", "--target", str(target),
            env=environment,
        )
        self.assertEqual(installed.returncode, 0, installed.stdout + installed.stderr)
        helper = home / ".claude" / "agentsmith-statusline.py"
        self.assertNotIn(NEXT_STATUSLINE_PROBE, helper.read_text(encoding="utf-8"))
        watched_roots = (target, home, Path(environment["CODEX_HOME"]))
        before = {
            path: (path.read_bytes(), path.stat().st_mode & 0o777)
            for root in watched_roots
            if root.exists()
            for path in root.rglob("*")
            if path.is_file()
        }
        before_backups = {
            path
            for root in watched_roots if root.exists()
            for path in root.rglob("*.bak.*")
        }
        plan_path = self.root / "statusline-plan.json"

        planned = self.run_core(
            "update", "plan", "--target", str(target), "--version", NEXT_TAG,
            "--from", str(self.remote), "--save", str(plan_path), env=environment,
        )

        self.assertEqual(planned.returncode, 0, planned.stdout + planned.stderr)
        after = {
            path: (path.read_bytes(), path.stat().st_mode & 0o777)
            for root in watched_roots
            if root.exists()
            for path in root.rglob("*")
            if path.is_file() and path.name != "update-integrity.key"
        }
        self.assertEqual(after, before)
        self.assertEqual({
            path
            for root in watched_roots if root.exists()
            for path in root.rglob("*.bak.*")
        }, before_backups)
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
        helper_change = next(
            item for item in plan["proposed_changes"]
            if item["root"] == "home" and item["path"] == ".claude/agentsmith-statusline.py"
        )
        self.assertEqual(helper_change["operation"], "replace")
        self.assertNotIn(NEXT_STATUSLINE_PROBE, helper.read_text(encoding="utf-8"))

        applied = self.run_core("update", "apply", "--plan", str(plan_path), env=environment)

        self.assertEqual(applied.returncode, 0, applied.stdout + applied.stderr)
        self.assertIn(NEXT_STATUSLINE_PROBE, helper.read_text(encoding="utf-8"))

    def test_native_hook_update_points_to_real_runtime_not_discarded_shadow(self) -> None:
        self.commit_and_tag(CURRENT_VERSION)
        self.commit_and_tag(NEXT_VERSION)
        cloned = subprocess.run(
            ["git", "clone", "-q", "--no-local", "--bare", str(self.seed), str(self.remote)],
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(cloned.returncode, 0, cloned.stdout + cloned.stderr)
        target = self.root / "hook project"
        target.mkdir()
        environment = {
            **os.environ,
            "HOME": str(self.root / "hook-home"),
            "CODEX_HOME": str(self.root / "hook-codex"),
        }
        installed = self.run_core(
            "install", "--agent", "codex", "--profile", "software-dev", "--target", str(target),
            "--with-handoff-hooks", env=environment,
        )
        self.assertEqual(installed.returncode, 0, installed.stdout + installed.stderr)
        plan_path = self.root / "hook-plan.json"
        planned = self.run_core(
            "update", "plan", "--target", str(target), "--version", NEXT_TAG,
            "--from", str(self.remote), "--save", str(plan_path), env=environment,
        )
        self.assertEqual(planned.returncode, 0, planned.stdout + planned.stderr)

        applied = self.run_core("update", "apply", "--plan", str(plan_path), env=environment)

        self.assertEqual(applied.returncode, 0, applied.stdout + applied.stderr)
        hooks = json.loads((Path(environment["CODEX_HOME"]) / "hooks.json").read_text(encoding="utf-8"))
        commands = [
            hook["command"]
            for entry in hooks["hooks"]["UserPromptSubmit"]
            for hook in entry["hooks"]
        ]
        self.assertTrue(any(str(target.resolve() / ".agentsmith" / "agentsmith.py") in command for command in commands))
        self.assertFalse(any("agentsmith-apply-" in command for command in commands))

    def test_plain_installer_rerun_does_not_forget_still_managed_capabilities(self) -> None:
        target = self.root / "capability rerun"
        target.mkdir()
        environment = {
            **os.environ,
            "HOME": str(self.root / "capability-home"),
            "CODEX_HOME": str(self.root / "capability-codex"),
        }
        first = self.run_core(
            "install", "--agent", "codex", "--profile", "software-dev", "--target", str(target),
            "--with-skills", "--with-mcp", "context7", "--with-handoff-hooks", env=environment,
        )
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)

        second = self.run_core(
            "install", "--agent", "codex", "--profile", "software-dev", "--target", str(target),
            env=environment,
        )

        self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
        state = json.loads((target / ".agentsmith" / "state.json").read_text(encoding="utf-8"))
        self.assertEqual(
            state["installation"]["capabilities"],
            {"handoff_hooks": True, "hooks": False, "mcp": ["context7"], "skills": True, "ui_design_hook": False},
        )

    def test_global_opencode_update_applies_and_rolls_back(self) -> None:
        self.commit_and_tag(CURRENT_VERSION)
        self.commit_and_tag(NEXT_VERSION)
        self.publish_remote()
        home = self.root / "opencode-home"
        environment = self.isolated_environment(home, self.root / "opencode-codex")
        installed = self.run_core(
            "install", "--agent", "opencode", "--global", "--profile", "software-dev", env=environment,
        )
        self.assertEqual(installed.returncode, 0, installed.stdout + installed.stderr)
        rules = home / ".config" / "opencode" / "AGENTS.md"
        managed_paths = [home / ".agentsmith" / "state.json", rules]
        before = {path: path.read_bytes() for path in managed_paths}
        plan_path = self.root / "opencode-plan.json"
        planned = self.run_core(
            "update", "plan", "--global", "--version", NEXT_TAG, "--from", str(self.remote),
            "--save", str(plan_path), env=environment,
        )
        self.assertEqual(planned.returncode, 0, planned.stdout + planned.stderr)
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
        self.assertIn(
            {"root": "home", "path": ".config/opencode/AGENTS.md"},
            [{"root": item["root"], "path": item["path"]} for item in plan["proposed_changes"]],
        )

        applied = self.run_core("update", "apply", "--plan", str(plan_path), env=environment)

        self.assertEqual(applied.returncode, 0, applied.stdout + applied.stderr)
        self.assertIn(NEXT_RELEASE_PROBE, rules.read_text(encoding="utf-8"))
        rolled_back = self.run_core("update", "rollback", "--receipt", str(self.receipt_from(applied)), env=environment)
        self.assertEqual(rolled_back.returncode, 0, rolled_back.stdout + rolled_back.stderr)
        self.assertEqual({path: path.read_bytes() for path in managed_paths}, before)

    def test_update_plan_rejects_symlinked_opencode_config(self) -> None:
        self.commit_and_tag(CURRENT_VERSION)
        self.commit_and_tag(NEXT_VERSION)
        self.publish_remote()
        home = self.root / "linked-config-home"
        environment = self.isolated_environment(home, self.root / "linked-config-codex")
        installed = self.run_core("install", "--agent", "opencode", "--global", env=environment)
        self.assertEqual(installed.returncode, 0, installed.stdout + installed.stderr)
        moved_config = self.root / "dotfiles config"
        shutil.move(str(home / ".config"), moved_config)
        try:
            (home / ".config").symlink_to(moved_config, target_is_directory=True)
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"symbolic links are unavailable: {exc}")
        rules_before = (moved_config / "opencode" / "AGENTS.md").read_bytes()

        planned = self.run_core(
            "update", "plan", "--global", "--version", NEXT_TAG, "--from", str(self.remote), env=environment,
        )

        self.assertNotEqual(planned.returncode, 0, planned.stdout + planned.stderr)
        self.assertIn("symbolic link", planned.stderr)
        self.assertEqual((moved_config / "opencode" / "AGENTS.md").read_bytes(), rules_before)

    def test_candidate_cannot_write_opencode_rules_for_unselected_agent(self) -> None:
        self.commit_and_tag(CURRENT_VERSION)
        self.commit_and_tag(NEXT_VERSION, extra_global_rules=".config/opencode/AGENTS.md")
        self.publish_remote()
        home = self.root / "unselected-home"
        codex_home = self.root / "unselected-codex"
        environment = self.isolated_environment(home, codex_home)
        installed = self.run_core("install", "--agent", "codex", "--global", env=environment)
        self.assertEqual(installed.returncode, 0, installed.stdout + installed.stderr)
        plan_path = self.root / "unselected-plan.json"
        planned = self.run_core(
            "update", "plan", "--global", "--version", NEXT_TAG, "--from", str(self.remote),
            "--save", str(plan_path), env=environment,
        )
        self.assertEqual(planned.returncode, 0, planned.stdout + planned.stderr)
        before = {path: path.read_bytes() for path in (home / ".agentsmith" / "state.json", codex_home / "AGENTS.md")}

        applied = self.run_core("update", "apply", "--plan", str(plan_path), env=environment)

        self.assertNotEqual(applied.returncode, 0, applied.stdout + applied.stderr)
        self.assertIn("outside the managed surface: home:.config/opencode/AGENTS.md", applied.stderr)
        self.assertFalse((home / ".config").exists())
        self.assertEqual({path: path.read_bytes() for path in before}, before)

    def test_global_pi_update_uses_pi_home_root_and_rolls_back(self) -> None:
        self.commit_and_tag(CURRENT_VERSION)
        self.commit_and_tag(NEXT_VERSION)
        self.publish_remote()
        home = self.root / "pi-update-home"
        pi_home = self.root / "pi agent ü"
        environment = self.isolated_environment(home, self.root / "pi-update-codex", PI_CODING_AGENT_DIR=str(pi_home))
        installed = self.run_core("install", "--agent", "pi", "--global", "--profile", "software-dev", env=environment)
        self.assertEqual(installed.returncode, 0, installed.stdout + installed.stderr)
        rules = pi_home / "AGENTS.md"
        managed_paths = [home / ".agentsmith" / "state.json", rules]
        before = {path: path.read_bytes() for path in managed_paths}
        plan_path = self.root / "pi-plan.json"
        planned = self.run_core(
            "update", "plan", "--global", "--version", NEXT_TAG, "--from", str(self.remote),
            "--save", str(plan_path), env=environment,
        )
        self.assertEqual(planned.returncode, 0, planned.stdout + planned.stderr)
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
        self.assertEqual(plan["roots"]["pi_home"], str(pi_home.resolve()))
        self.assertIn(
            {"root": "pi_home", "path": "AGENTS.md"},
            [{"root": item["root"], "path": item["path"]} for item in plan["proposed_changes"]],
        )

        applied = self.run_core("update", "apply", "--plan", str(plan_path), env=environment)

        self.assertEqual(applied.returncode, 0, applied.stdout + applied.stderr)
        self.assertIn(NEXT_RELEASE_PROBE, rules.read_text(encoding="utf-8"))
        self.assertFalse((home / ".pi").exists())
        rolled_back = self.run_core("update", "rollback", "--receipt", str(self.receipt_from(applied)), env=environment)
        self.assertEqual(rolled_back.returncode, 0, rolled_back.stdout + rolled_back.stderr)
        self.assertEqual({path: path.read_bytes() for path in managed_paths}, before)

    def test_global_freehand_guard_update_keeps_policy_and_hook_and_rolls_back(self) -> None:
        self.commit_and_tag(CURRENT_VERSION)
        self.commit_and_tag(NEXT_VERSION)
        self.publish_remote()
        home = self.root / "freehand-update-home"
        # A FreeHand folder outside HOME is the case a missing shadow override would write for real.
        freehand_home = self.root / "freehand home ü"
        environment = self.isolated_environment(home, self.root / "freehand-update-codex",
                                                FREEHAND_HOME=str(freehand_home))
        installed = self.run_core("install", "--agent", "freehand", "--global", "--profile", "software-dev",
                                  "--with-guard", env=environment)
        self.assertEqual(installed.returncode, 0, installed.stdout + installed.stderr)
        rules, config = freehand_home / "AGENTS.md", freehand_home / "config.json"
        policy = home / ".agentsmith" / "guard-policy.json"
        kept = {path: path.read_bytes() for path in (config, policy)}
        managed_paths = [home / ".agentsmith" / "state.json", rules, *kept]
        before = {path: path.read_bytes() for path in managed_paths}

        def snapshot() -> dict[Path, bytes]:
            return {path: path.read_bytes() for root in (home, freehand_home) for path in root.rglob("*")
                    if path.is_file() and path.name != "update-integrity.key"}

        untouched = snapshot()
        plan_path = self.root / "freehand-plan.json"
        planned = self.run_core(
            "update", "plan", "--global", "--version", NEXT_TAG, "--from", str(self.remote),
            "--save", str(plan_path), env=environment,
        )
        self.assertEqual(planned.returncode, 0, planned.stdout + planned.stderr)
        self.assertEqual(snapshot(), untouched)
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
        self.assertEqual(plan["roots"]["freehand_home"], str(freehand_home.resolve()))
        changes = [(item["root"], item["path"]) for item in plan["proposed_changes"]]
        self.assertIn(("freehand_home", "AGENTS.md"), changes)
        self.assertNotIn(("freehand_home", "config.json"), changes)
        self.assertNotIn(("home", ".agentsmith/guard-policy.json"), changes)

        applied = self.run_core("update", "apply", "--plan", str(plan_path), env=environment)

        self.assertEqual(applied.returncode, 0, applied.stdout + applied.stderr)
        self.assertIn(NEXT_RELEASE_PROBE, rules.read_text(encoding="utf-8"))
        self.assertEqual({path: path.read_bytes() for path in kept}, kept)
        self.assertFalse((home / ".freehand").exists())
        # The pinned hook still runs after the update: it blocks reset --hard and allows a status.
        command = json.loads(config.read_text(encoding="utf-8"))["hooks"]["pre_bash"][0]["command"]
        for shell, expected in (("git reset --hard", 2), ("git status", 0)):
            payload = json.dumps({"event": "pre_bash", "session": "s", "cwd": str(self.root), "command": shell})
            hook = subprocess.run(command if os.name == "nt" else shlex.split(command), input=payload.encode(),
                                  capture_output=True, env=environment, timeout=60)
            self.assertEqual(hook.returncode, expected, (shell, hook.stderr))
        rolled_back = self.run_core("update", "rollback", "--receipt", str(self.receipt_from(applied)), env=environment)
        self.assertEqual(rolled_back.returncode, 0, rolled_back.stdout + rolled_back.stderr)
        self.assertEqual({path: path.read_bytes() for path in managed_paths}, before)

    def test_global_pi_plan_never_writes_the_live_pi_dir(self) -> None:
        self.commit_and_tag(CURRENT_VERSION)
        self.commit_and_tag(NEXT_VERSION)
        self.publish_remote()
        home = self.root / "pi-live-home"
        # An explicit agent folder outside HOME is the case a missing shadow override would hit.
        pi_home = self.root / "live pi agent"
        environment = self.isolated_environment(home, self.root / "pi-live-codex", PI_CODING_AGENT_DIR=str(pi_home))
        installed = self.run_core("install", "--agent", "pi", "--global", "--with-skills", env=environment)
        self.assertEqual(installed.returncode, 0, installed.stdout + installed.stderr)
        (pi_home / "settings.json").write_text('{"user": "owned"}\n', encoding="utf-8")

        def snapshot() -> dict[Path, tuple[bytes, int]]:
            return {
                path: (path.read_bytes(), path.stat().st_mode & 0o777)
                for root in (home, pi_home)
                for path in root.rglob("*")
                if path.is_file() and path.name != "update-integrity.key"
            }

        before = snapshot()

        planned = self.run_core(
            "update", "plan", "--global", "--version", NEXT_TAG, "--from", str(self.remote),
            "--save", str(self.root / "pi-live-plan.json"), env=environment,
        )

        self.assertEqual(planned.returncode, 0, planned.stdout + planned.stderr)
        self.assertEqual(snapshot(), before)

    def test_relative_pi_dir_leaves_foreign_text_intact_in_a_non_pi_update(self) -> None:
        self.commit_and_tag(CURRENT_VERSION)
        self.commit_and_tag(NEXT_VERSION)
        self.publish_remote()
        home = self.root / "relative-pi-home"
        codex_home = self.root / "relative-pi-codex"
        # Pi is not installed, so its folder setting must not affect this update at all.
        environment = self.isolated_environment(home, codex_home, PI_CODING_AGENT_DIR=".")
        installed = self.run_core("install", "--agent", "codex", "--global", env=environment, cwd=self.root)
        self.assertEqual(installed.returncode, 0, installed.stdout + installed.stderr)
        rules = codex_home / "AGENTS.md"
        foreign = "\nMy notes live in keep.me and release v1.2.3 (see ./docs).\n"
        rules.write_text(rules.read_text(encoding="utf-8") + foreign, encoding="utf-8")
        plan_path = self.root / "relative-pi-plan.json"
        planned = self.run_core(
            "update", "plan", "--global", "--version", NEXT_TAG, "--from", str(self.remote),
            "--save", str(plan_path), env=environment, cwd=self.root,
        )
        self.assertEqual(planned.returncode, 0, planned.stdout + planned.stderr)
        self.assertNotIn("pi_home", json.loads(plan_path.read_text(encoding="utf-8"))["roots"])

        applied = self.run_core("update", "apply", "--plan", str(plan_path), env=environment, cwd=self.root)

        self.assertEqual(applied.returncode, 0, applied.stdout + applied.stderr)
        text = rules.read_text(encoding="utf-8")
        self.assertIn(NEXT_RELEASE_PROBE, text)
        self.assertTrue(text.endswith(foreign), text[-300:])

    def test_update_plan_refuses_pi_and_codex_sharing_one_rules_file(self) -> None:
        self.commit_and_tag(CURRENT_VERSION)
        self.commit_and_tag(NEXT_VERSION)
        self.publish_remote()
        home = self.root / "shared-rules-home"
        codex_home = self.root / "shared-rules-codex"
        environment = self.isolated_environment(home, codex_home, PI_CODING_AGENT_DIR=str(self.root / "own pi agent"))
        installed = self.run_core("install", "--agent", "codex,pi", "--global", env=environment)
        self.assertEqual(installed.returncode, 0, installed.stdout + installed.stderr)
        shared = {**environment, "PI_CODING_AGENT_DIR": str(codex_home)}
        before = (codex_home / "AGENTS.md").read_bytes()

        planned = self.run_core(
            "update", "plan", "--global", "--version", NEXT_TAG, "--from", str(self.remote), env=shared,
        )

        self.assertNotEqual(planned.returncode, 0, planned.stdout + planned.stderr)
        self.assertIn("same instruction file", planned.stderr)
        self.assertEqual((codex_home / "AGENTS.md").read_bytes(), before)

    def test_global_pi_refuses_a_relative_agent_dir(self) -> None:
        self.commit_and_tag(CURRENT_VERSION)
        self.commit_and_tag(NEXT_VERSION)
        self.publish_remote()
        home = self.root / "relative-agent-home"
        environment = self.isolated_environment(
            home, self.root / "relative-agent-codex", PI_CODING_AGENT_DIR="relative pi agent",
        )

        refused = self.run_core("install", "--agent", "pi", "--global", env=environment, cwd=self.root)

        self.assertNotEqual(refused.returncode, 0, refused.stdout + refused.stderr)
        self.assertIn("PI_CODING_AGENT_DIR", refused.stderr)
        self.assertFalse((self.root / "relative pi agent").exists())
        self.assertFalse((home / ".agentsmith").exists())

        absolute = {**environment, "PI_CODING_AGENT_DIR": str(self.root / "absolute pi agent")}
        installed = self.run_core("install", "--agent", "pi", "--global", env=absolute, cwd=self.root)
        self.assertEqual(installed.returncode, 0, installed.stdout + installed.stderr)
        planned = self.run_core(
            "update", "plan", "--global", "--version", NEXT_TAG, "--from", str(self.remote),
            env=environment, cwd=self.root,
        )
        self.assertNotEqual(planned.returncode, 0, planned.stdout + planned.stderr)
        self.assertIn("PI_CODING_AGENT_DIR", planned.stderr)

    def test_rollback_rejects_receipt_with_changed_pi_home(self) -> None:
        self.commit_and_tag(CURRENT_VERSION)
        self.commit_and_tag(NEXT_VERSION)
        self.publish_remote()
        home = self.root / "pi-receipt-home"
        pi_home = self.root / "pi receipt agent"
        environment = self.isolated_environment(home, self.root / "pi-receipt-codex", PI_CODING_AGENT_DIR=str(pi_home))
        installed = self.run_core("install", "--agent", "pi", "--global", env=environment)
        self.assertEqual(installed.returncode, 0, installed.stdout + installed.stderr)
        plan_path = self.root / "pi-receipt-plan.json"
        planned = self.run_core(
            "update", "plan", "--global", "--version", NEXT_TAG, "--from", str(self.remote),
            "--save", str(plan_path), env=environment,
        )
        self.assertEqual(planned.returncode, 0, planned.stdout + planned.stderr)
        applied = self.run_core("update", "apply", "--plan", str(plan_path), env=environment)
        self.assertEqual(applied.returncode, 0, applied.stdout + applied.stderr)
        updated = (pi_home / "AGENTS.md").read_bytes()
        moved = {**environment, "PI_CODING_AGENT_DIR": str(self.root / "another pi agent")}

        refused = self.run_core("update", "rollback", "--receipt", str(self.receipt_from(applied)), env=moved)

        self.assertNotEqual(refused.returncode, 0, refused.stdout + refused.stderr)
        self.assertIn("PI_CODING_AGENT_DIR", refused.stderr)
        self.assertEqual((pi_home / "AGENTS.md").read_bytes(), updated)

    def test_rollback_accepts_receipt_recorded_before_pi_home(self) -> None:
        self.commit_and_tag(CURRENT_VERSION)
        self.commit_and_tag(NEXT_VERSION)
        self.publish_remote()
        home = self.root / "old-receipt-home"
        codex_home = self.root / "old-receipt-codex"
        environment = self.isolated_environment(home, codex_home)
        installed = self.run_core("install", "--agent", "codex", "--global", env=environment)
        self.assertEqual(installed.returncode, 0, installed.stdout + installed.stderr)
        before = (codex_home / "AGENTS.md").read_bytes()
        plan_path = self.root / "old-receipt-plan.json"
        planned = self.run_core(
            "update", "plan", "--global", "--version", NEXT_TAG, "--from", str(self.remote),
            "--save", str(plan_path), env=environment,
        )
        self.assertEqual(planned.returncode, 0, planned.stdout + planned.stderr)
        applied = self.run_core("update", "apply", "--plan", str(plan_path), env=environment)
        self.assertEqual(applied.returncode, 0, applied.stdout + applied.stderr)
        receipt_path = self.receipt_from(applied)
        # Without Pi the receipt keeps the earlier shape: no pi_home root at all.
        self.assertEqual(
            set(json.loads(receipt_path.read_text(encoding="utf-8"))["roots"]), {"target", "home", "codex_home"},
        )

        rolled_back = self.run_core("update", "rollback", "--receipt", str(receipt_path), env=environment)

        self.assertEqual(rolled_back.returncode, 0, rolled_back.stdout + rolled_back.stderr)
        self.assertEqual((codex_home / "AGENTS.md").read_bytes(), before)

    def test_pre_manifest_reconstruction_ignores_new_global_rule_files(self) -> None:
        # No release before the manifest wrote these files, so they never prove an installation.
        home = self.root / "pre-manifest-new-rules"
        environment = self.isolated_environment(home, self.root / "pre-manifest-new-codex")
        installed = self.run_core("install", "--agent", "opencode,pi", "--global", "--profile", "software-dev", env=environment)
        self.assertEqual(installed.returncode, 0, installed.stdout + installed.stderr)
        (home / ".agentsmith" / "state.json").unlink()

        with mock.patch.dict(os.environ, environment, clear=False), self.assertRaisesRegex(
            runtime.CliError, "no managed instruction markers"
        ):
            runtime.reconstruct_pre_manifest_installation(home.resolve(), "global", {})

    def test_global_non_native_install_records_no_native_safety(self) -> None:
        home = self.root / "non-native-home"
        environment = self.isolated_environment(home, self.root / "non-native-codex")
        installed = self.run_core("install", "--agent", "opencode", "--global", "--safety", "trusted", env=environment)
        self.assertEqual(installed.returncode, 0, installed.stdout + installed.stderr)
        state_path = home / ".agentsmith" / "state.json"
        state = json.loads(state_path.read_text(encoding="utf-8"))
        self.assertNotIn("opencode", state.get("native_safety", {}))

        # An earlier release recorded safety for every agent; that record must not
        # make a cautious rerun announce a migration of Codex's configuration.
        state["native_safety"] = {"opencode": "trusted"}
        state_path.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
        rerun = self.run_core("install", "--agent", "opencode", "--global", env=environment)

        self.assertEqual(rerun.returncode, 0, rerun.stdout + rerun.stderr)
        self.assertNotIn("config.toml", rerun.stdout + rerun.stderr)
        self.assertNotIn("migrating", rerun.stdout + rerun.stderr)
        self.assertNotIn("opencode", json.loads(state_path.read_text(encoding="utf-8")).get("native_safety", {}))

    def test_cautious_rerun_cannot_make_the_next_update_restore_trusted_safety(self) -> None:
        self.commit_and_tag(CURRENT_VERSION)
        self.commit_and_tag(NEXT_VERSION)
        cloned = subprocess.run(
            ["git", "clone", "-q", "--no-local", "--bare", str(self.seed), str(self.remote)],
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(cloned.returncode, 0, cloned.stdout + cloned.stderr)
        target = self.root / "safety project"
        target.mkdir()
        environment = {
            **os.environ,
            "HOME": str(self.root / "safety-home"),
            "CODEX_HOME": str(self.root / "safety-codex"),
        }
        trusted = self.run_core(
            "install", "--agent", "codex", "--profile", "software-dev", "--target", str(target),
            "--safety", "trusted", env=environment,
        )
        self.assertEqual(trusted.returncode, 0, trusted.stdout + trusted.stderr)
        cautious = self.run_core(
            "install", "--agent", "codex", "--profile", "software-dev", "--target", str(target),
            env=environment,
        )
        self.assertEqual(cautious.returncode, 0, cautious.stdout + cautious.stderr)
        state_path = target / ".agentsmith" / "state.json"
        self.assertEqual(json.loads(state_path.read_text(encoding="utf-8"))["installation"]["safety"], {"codex": "cautious"})
        plan_path = self.root / "cautious-plan.json"
        planned = self.run_core(
            "update", "plan", "--target", str(target), "--version", NEXT_TAG,
            "--from", str(self.remote), "--save", str(plan_path), env=environment,
        )
        self.assertEqual(planned.returncode, 0, planned.stdout + planned.stderr)
        self.assertEqual(json.loads(plan_path.read_text(encoding="utf-8"))["installation"]["safety"], {"codex": "cautious"})
        applied = self.run_core("update", "apply", "--plan", str(plan_path), env=environment)
        self.assertEqual(applied.returncode, 0, applied.stdout + applied.stderr)
        config = (Path(environment["CODEX_HOME"]) / "config.toml").read_text(encoding="utf-8")
        self.assertIn('approval_policy = "on-request"', config)
        self.assertIn('sandbox_mode = "workspace-write"', config)

    def test_update_plan_rejects_a_symbolic_link_in_a_managed_path(self) -> None:
        self.commit_and_tag(CURRENT_VERSION)
        self.commit_and_tag(NEXT_VERSION)
        cloned = subprocess.run(
            ["git", "clone", "-q", "--no-local", "--bare", str(self.seed), str(self.remote)],
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(cloned.returncode, 0, cloned.stdout + cloned.stderr)
        target = self.root / "symlink project"
        target.mkdir()
        environment = {
            **os.environ,
            "HOME": str(self.root / "symlink-home"),
            "CODEX_HOME": str(self.root / "symlink-codex"),
        }
        installed = self.run_core(
            "install", "--agent", "codex", "--profile", "software-dev", "--target", str(target),
            env=environment,
        )
        self.assertEqual(installed.returncode, 0, installed.stdout + installed.stderr)
        moved_state = self.root / "moved-agentsmith-state"
        shutil.move(str(target / ".agentsmith"), moved_state)
        (target / ".agentsmith").symlink_to(moved_state, target_is_directory=True)

        planned = self.run_core(
            "update", "plan", "--target", str(target), "--version", NEXT_TAG,
            "--from", str(self.remote), env=environment,
        )

        self.assertNotEqual(planned.returncode, 0)
        self.assertIn("symbolic link", planned.stderr)


class RootTranslationTests(unittest.TestCase):
    def test_a_path_shared_by_two_roots_translates_the_same_way_every_run(self) -> None:
        # A global plan's target root is HOME itself. Live text must map to the shadow HOME, and
        # must not depend on set order: plan and apply translate in different processes. The roots
        # are real absolute paths for this platform (drive letter and separators on Windows), as
        # update_roots() produces; a POSIX literal is not absolute on Windows and is never translated.
        base = Path(tempfile.gettempdir()) / "agentsmith update ü"
        live, shadow_target, shadow_home = base / "home", base / "shadow target", base / "shadow home"
        text = json.dumps({"file": str(live / ".claude" / "agentsmith-statusline.py")})
        expected = json.dumps({"file": str(shadow_home / ".claude" / "agentsmith-statusline.py")})
        probe = (
            "import sys\n"
            f"sys.path.insert(0, {str(ROOT)!r})\n"
            "import agentsmith\n"
            f"text, live = {text!r}, {str(live)!r}\n"
            "print(agentsmith.translate_root_paths(text.encode(), {'target': live, 'home': live},\n"
            f"    {{'target': {str(shadow_target)!r}, 'home': {str(shadow_home)!r}}}).decode())\n"
        )
        outputs = set()
        for seed in range(12):
            result = subprocess.run(
                [sys.executable, "-c", probe], text=True, encoding="utf-8", capture_output=True, check=False,
                env={**os.environ, "PYTHONHASHSEED": str(seed), "PYTHONIOENCODING": "utf-8"},
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            outputs.add(result.stdout.strip())
        self.assertEqual(outputs, {expected})

if __name__ == "__main__":
    unittest.main()
