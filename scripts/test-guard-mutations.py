#!/usr/bin/env python3
"""Mutation sweep over AgentSmith's own guards: every planted bug must turn its named tests red.

A guard whose tests still pass while the guard is broken is not tested. Each mutant replaces one
exact snippet in a throwaway copy of the tracked files and runs the tests named for it. The sweep
fails when a mutant survives, when a snippet no longer occurs exactly once (the guard moved, so
update the mutant), or when a named test already fails on the unmutated copy (then it proves
nothing). One control mutant only edits a docstring and must survive, so a sweep that reports
every mutant as killed cannot pass.
"""

from __future__ import annotations

import _fixture_git  # first: keeps every Git fixture out of an inherited repository
_fixture_git.isolate()
import argparse
from dataclasses import dataclass
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time


ROOT = Path(__file__).resolve().parent.parent
RUN = "scripts/autonomous-run.py"
SCANNER = "scripts/test-secret-scan.py"
RISK = "scripts/test-risk-map.py"
STATE = "scripts/test-autonomous-state.py"
SHAPE = "scripts/test-run-shape.py"
HIDDEN = "scripts/test-hidden-and-rework.py"
DELIVER = "scripts/test-deliver.py"
GUARD = "scripts/test-guard.py"
VECTORS = "VectorTests.test_golden_vectors_decide_as_recorded"
GUARD_INSTALL = "scripts/test-guard-install.py"


@dataclass(frozen=True)
class Mutant:
    id: str
    path: str
    original: str
    mutated: str
    tests: tuple[tuple[str, tuple[str, ...]], ...]  # (test script, unittest ids it must fail)
    survives: bool = False  # only for the control


MUTANTS: tuple[Mutant, ...] = (
    # Secret scanner (agentsmith.py), the pre-commit hook and `secret-scan`.
    Mutant("secret-github-token", "agentsmith.py",
           '    ("GitHub token", re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}")),\n', "",
           ((SCANNER, ("SecretScanTests.test_all_nine_shapes_are_named_and_redacted_on_stdin",)),)),
    Mutant("secret-openai-length", "agentsmith.py", 'r"sk-[A-Za-z0-9]{20,}"', 'r"sk-[A-Za-z0-9]{48,}"',
           ((SCANNER, ("SecretScanTests.test_all_nine_shapes_are_named_and_redacted_on_stdin",)),)),
    Mutant("secret-assigned-length", "agentsmith.py", '[:=]\\s*[\\"\'][^\\"\' \\t]{8,}"',
           '[:=]\\s*[\\"\'][^\\"\' \\t]{64,}"',
           ((SCANNER, ("SecretScanTests.test_all_nine_shapes_are_named_and_redacted_on_stdin",)),)),
    Mutant("secret-pem-rsa-only", "agentsmith.py", 'r"BEGIN [A-Z ]*PRIVATE KEY"', 'r"BEGIN RSA PRIV' 'ATE KEY"',  # split so the scanner does not flag this file
           ((SCANNER, ("SecretScanTests.test_every_private_key_label_is_caught_not_only_rsa",)),)),
    # Risk tiers (risk_map.py): the floor, the raise-only rule, empty and special changes.
    Mutant("tier-raise-lowers", "risk_map.py", "return max(recorded, proposed, key=TIERS.index)",
           "return min(recorded, proposed, key=TIERS.index)",
           ((RISK, ("HistoryTests.test_a_floor_path_added_then_removed_still_counts",
                    "CliTests.test_text_output_names_tier_and_lenses")),)),
    Mutant("tier-codeowners-floor", "risk_map.py", ' \\\n            or name == "codeowners":', ":",
           ((RISK, ("PureClassifyTests.test_floor_cannot_be_configured_away",)),)),
    Mutant("tier-env-floor", "risk_map.py", 'name.startswith((".env", "id_"))', 'name.startswith(("id_",))',
           ((RISK, ("PureClassifyTests.test_floor_cannot_be_configured_away",)),)),
    Mutant("tier-migrations-floor", "risk_map.py", 'if "migrations" in parts:', "if False:",
           ((RISK, ("PureClassifyTests.test_floor_cannot_be_configured_away",)),)),
    Mutant("tier-empty-change", "risk_map.py", 'tier = "human" if not rows else "A"', 'tier = "A"',
           ((RISK, ("RangeTests.test_empty_range_is_human",)),)),
    Mutant("tier-special-entries", "risk_map.py", '"C" if special or floor else "A"', '"C" if floor else "A"',
           ((RISK, ("RangeTests.test_symlinks_and_submodules_are_at_least_c",)),)),
    # Run budgets and run shape (scripts/autonomous-run.py).
    Mutant("budget-max-attempts", RUN, "or attempts > 3:", "or attempts > 9:",
           ((STATE, ("AutonomousStateTests.test_attempts_are_capped_at_three",)),)),
    Mutant("budget-zero-cap", RUN, 'elif not positive_number(value, whole=field == "codex_goal_tokens"):',
           'elif value not in (None, 0) and not positive_number(value, whole=field == "codex_goal_tokens"):',
           ((STATE, ("AutonomousStateTests.test_missing_or_zero_budget_refuses_instead_of_meaning_no_cap",)),)),
    Mutant("budget-codex-overrun", RUN,
           'if runtime == "codex" and cap is not None and int(state.get("codex_tokens_used", 0)) > cap:', "if False:",
           ((STATE, ("AutonomousStateTests.test_unbounded_caps_launch_without_a_client_cap_or_goal_budget",)),)),
    Mutant("identical-rejection-streak", RUN, "if last is not None and signature != last:", "if last is not None:",
           ((SHAPE, ("RunShapeGuardRunTests.test_two_identical_rejections_end_the_attempts_before_the_cap",)),)),
    Mutant("attention-budget-limit", RUN, "if len(waiting) >= limit and", "if len(waiting) > limit and",
           ((STATE, ("AttentionBudgetTests.test_five_waiting_runs_refuse_a_sixth_and_four_let_it_proceed",)),)),
    Mutant("windows-pipe", RUN, "return any(len(run) != 2 for run in", "return any(len(run) == 1 for run in",
           ((STATE, ("AutonomousStateTests.test_windows_refuses_a_verify_pipeline_it_cannot_fail_closed",)),)),
    Mutant("spec-non-goals", RUN, ',\n                          ("Non-goals", "out-of-scope item"))', ")",
           ((STATE, ("AutonomousStateTests.test_prepare_refuses_a_spec_without_acceptance_edge_case_or_out_of_scope_item",)),)),
    # Checker citations: no model decides whether an acceptance's evidence holds.
    Mutant("citation-no-evidence", RUN, 'if not checker["evidence"]:\n        return "checker accepted without',
           'if checker["evidence"] is None:\n        return "checker accepted without',
           ((STATE, ("AutonomousStateTests.test_an_acceptance_without_valid_citations_is_a_checker_defect",)),)),
    Mutant("citation-hash", RUN, "if hashlib.sha256(contents[name]).hexdigest() != digest:", "if False:",
           ((STATE, ("AutonomousStateTests.test_evidence_that_changes_after_the_verifier_finished_is_not_trusted",)),)),
    Mutant("citation-excerpt", RUN, "elif excerpt not in text:", "elif False:",
           ((STATE, ("AutonomousStateTests.test_a_citation_is_checked_against_the_bytes_that_were_hashed",)),)),
    # Hidden acceptance tests: the tripwire that notices a role reading them.
    Mutant("tripwire-ignored-files", RUN, "    for name in filter(None, ignored):\n        held = file_holds(",
           "    for name in []:\n        held = file_holds(",
           ((HIDDEN, ("HiddenTestProbeTests.test_a_maker_that_hides_what_it_read_in_an_ignored_file_stops_the_run",)),)),
    Mutant("tripwire-token-seen", RUN, 'token_seen = any(tripwire["token"] in text for text in surfaces.values())',
           "token_seen = False",
           ((HIDDEN, ("HiddenTestProbeTests.test_a_maker_that_shows_the_canary_stops_the_run",)),)),
    # Landing guards in `deliver`.
    Mutant("leak-home-path", RUN,
           "elif any(HOME_PATH.search(line) for _, line in lines if not any(rule.search(line) for rule in allow)):",
           "elif False:",
           ((DELIVER, ("LandingContractTests.test_the_leak_check_refuses_a_home_folder_unless_an_allow_rule_covers_it",)),)),
    Mutant("pr-body-limit", RUN, "if len(body) > PR_BODY_MAX_CHARS:", "if len(body) > PR_BODY_MAX_CHARS * 2:",
           ((DELIVER, ("DeliverTests.test_a_body_over_github_s_limit_refuses_the_delivery",)),)),
    Mutant("package-missing-exists", RUN, "elif answer == 200:", "elif answer in (200, 404):",
           ((DELIVER, ("PackageExistenceTests.test_new_packages_are_looked_up_and_an_invented_one_refuses",)),)),
    # The tool-call guard (guard.py, guard_core.py): it must fail closed and keep its rule sets.
    Mutant("guard-exception-allows", "guard.py", "        return _fail_closed(adapter, exc, stderr, log_path)\n",
           "        return ALLOW_EXIT\n",
           ((GUARD, ("FailClosedTests.test_an_exception_inside_the_guard_denies",
                     "FailClosedTests.test_a_missing_core_module_denies")),)),
    Mutant("guard-missing-policy-allows", "guard.py", '            raise GuardFailure("policy-missing")',
           "            return ALLOW_EXIT",
           ((GUARD, ("FailClosedTests.test_a_missing_policy_denies",)),)),
    Mutant("guard-hash-check-skipped", "guard.py",
           "    if not hmac.compare_digest(hashlib.sha256(data).hexdigest(), expected_sha256.lower()):",
           "    if False:",
           ((GUARD, ("FailClosedTests.test_a_policy_hash_mismatch_denies",)),)),
    Mutant("guard-ask-reaches-a-runtime-without-ask", "guard.py",
           '    if decision.action == "ask" and (adapter != "claude" or payload.get("permission_mode") == "bypassPermissions"):',
           "    if False:",
           ((GUARD, ("VectorTests.test_golden_vectors_end_to_end_through_the_adapters",)),)),
    Mutant("guard-reset-hard-dropped", "guard_core.py", '    if sub == "reset" and "--hard" in longs:', "    if False:",
           ((GUARD, (VECTORS,)),)),
    Mutant("guard-outside-root-inverted", "guard_core.py",
           "    return resolved is None or not any(_inside(resolved, root) for root in roots)",
           "    return resolved is None or any(_inside(resolved, root) for root in roots)",
           ((GUARD, (VECTORS,)),)),
    Mutant("guard-integrity-claude-settings", "guard_core.py",
           '        if parent == ".claude" and fnmatch.fnmatchcase(name, "settings*.json"):', "        if False:",
           ((GUARD, (VECTORS,)),)),
    Mutant("guard-secret-env-file", "guard_core.py",
           '    if name.startswith(".env") and name not in _ENV_TEMPLATES:', "    if False:",
           ((GUARD, (VECTORS,)),)),
    Mutant("guard-agentsmith-runtime-writable", "guard_core.py",
           '        if rest[0] not in _AGENTSMITH_OPEN or ".." in rest or any(item.startswith("guard") for item in rest):',
           "        if False:",
           ((GUARD, (VECTORS,)),)),
    Mutant("guard-uninstall-prefix-ignored", "guard_core.py",
           '    return len(flag) >= 3 and flag.startswith("--") and option.startswith(flag)',
           "    return flag == option",
           ((GUARD, (VECTORS,)),)),
    Mutant("guard-program-text-ignored", "guard_core.py",
           "    texts = [*simple.code, *(program[1] if program else [])]", "    texts = []",
           ((GUARD, (VECTORS,)),)),
    Mutant("guard-backslash-reading-dropped", "guard_core.py",
           "            commands = [*commands, *parse_shell(command, escapes=False)]",
           "            commands = list(commands)",
           ((GUARD, (VECTORS,)),)),
    Mutant("guard-link-target-folder-ignored", "guard_core.py",
           "            targets.extend(_link_targets(argv[1:]))", "            pass",
           ((GUARD, (VECTORS,)),)),
    Mutant("guard-update-apply-allowed", "guard_core.py",
           '            and (_word_prefix(command[1], "apply") or _word_prefix(command[1], "rollback"))):',
           "            and False):",
           ((GUARD, (VECTORS,)),)),
    Mutant("guard-with-guard-allowed", "guard_core.py",
           '    if any(_option_prefix(word, "--with-guard") for word in words):', "    if False:",
           ((GUARD, (VECTORS,)),)),
    Mutant("guard-freehand-home-unprotected", "guard.py",
           '        client_files += [os.path.join(freehand_home, "config.json")] if freehand_home else []\n', "",
           ((GUARD, ("ClientHomeTests.test_a_client_home_in_an_unusual_folder_is_protected_by_path",)),)),
    # Guard installation (guard_install.py): the hook blocks on failure, the policy stays pinned,
    # and removal puts back only bytes it can prove.
    Mutant("guard-install-claude-fails-open", "guard_install.py",
           '            handler["onFailure"] = "block"  # a hook that cannot start or times out blocks the call\n', "",
           ((GUARD_INSTALL, ("PureTests.test_claude_hook_has_no_matcher_and_blocks_on_failure",)),)),
    Mutant("guard-install-restore-unchecked", "guard_install.py",
           '    if backup is not None and sha256(backup) == record.get("before"):', "    if backup is not None:",
           ((GUARD_INSTALL, ("PureTests.test_restore_needs_both_recorded_hashes",)),)),
    Mutant("guard-install-edited-policy-deleted", "guard_install.py",
           '                and sha256(policy.read_bytes()) == record.get("after")):', "                ):",
           ((GUARD_INSTALL, ("ProjectInstallTests.test_an_edited_policy_fails_closed_until_the_person_pins_it",)),)),
    Mutant("guard-install-doctor-hash-unchecked", "guard_install.py",
           '    if sha256(data) != parsed["sha256"].lower():', "    if False:",
           ((GUARD_INSTALL, ("ProjectInstallTests.test_an_edited_policy_fails_closed_until_the_person_pins_it",)),)),
    Mutant("guard-install-repin-forgets-original", "guard_install.py",
           'if isinstance(prior, dict) and before is not None and sha256(before) == prior.get("after"):',
           "if False:",
           ((GUARD_INSTALL, ("ProjectInstallTests.test_a_re_pin_keeps_the_bytes_from_before_the_guard",)),)),
    Mutant("guard-install-hook-by-interpreter-name", "guard_install.py", "    if len(words) < 3:\n",
           '    if len(words) < 3 or not Path(words[0]).name.lower().startswith(("python", "py.")):\n',
           ((GUARD_INSTALL, ("PureTests.test_any_interpreter_name_counts_when_the_script_is_the_agentsmith_guard",)),)),
    Mutant("guard-install-command-unchecked", "guard_install.py", "if parse_command(command) != expected:",
           "if False:",
           ((GUARD_INSTALL, ("PureTests.test_install_refuses_a_hook_command_it_cannot_read_back",)),)),
    Mutant("guard-install-repin-misses-other-hooks", "guard_install.py",
           "    configs += _pinned_elsewhere(host, policy, configs + retired, scope_configs)\n", "",
           ((GUARD_INSTALL, ("ProjectInstallTests.test_a_re_pin_for_one_agent_reaches_every_hook_on_that_policy",)),)),
    Mutant("guard-removal-default-agent-only", "agentsmith.py",
           "configs=guard_config_paths(target, agents, args.global_mode, retired=True) if named else scope_configs,",
           "configs=guard_config_paths(target, agents, args.global_mode, retired=True),",
           ((GUARD_INSTALL, ("ProjectInstallTests.test_uninstall_without_agent_removes_every_project_guard",
                             "GlobalInstallTests.test_global_uninstall_without_agent_removes_every_client_guard")),)),
    Mutant("guard-global-change-runs-full-install", "agentsmith.py",
           "and (args.with_guard or args.without_guard) and guard_only_change(args):",
           "and (args.with_guard or args.without_guard) and not args.global_mode:",
           ((GUARD_INSTALL, ("GlobalInstallTests.test_global_without_guard_and_no_agent_removes_every_client_and_keeps_the_record",
                             "GlobalInstallTests.test_global_re_pin_without_agent_repairs_the_freehand_guard_only")),)),
    Mutant("guard-capability-dropped-while-hooks-remain", "agentsmith.py",
           'capabilities["guard"] = bool(in_place)', 'capabilities["guard"] = bool(args.with_guard)',
           ((GUARD_INSTALL,
             ("ProjectInstallTests.test_without_guard_for_one_agent_keeps_the_guard_recorded_while_another_remains",)),)),
    Mutant("guard-project-claude-hook-in-shared-file", "agentsmith.py",
           'paths.append(("claude", target / ".claude" / "settings.local.json"))',
           'paths.append(("claude", target / ".claude" / "settings.json"))',
           ((GUARD_INSTALL, ("ProjectInstallTests.test_with_guard_pins_the_policy_in_both_project_hooks",)),)),
    Mutant("guard-install-keeps-retired-hook", "guard_install.py",
           "    for agent, path in retired:\n        _take_out(host, root, agent, path, records, dry_run)\n", "",
           ((GUARD_INSTALL, ("ProjectInstallTests.test_a_guard_in_the_shared_settings_moves_to_the_local_file",)),)),
    Mutant("guard-shared-machine-paths-unnamed", "agentsmith.py", "if result.returncode == 1:  # 0: ignored",
           "if False:  # 0: ignored",
           ((GUARD_INSTALL,
             ("ProjectInstallTests.test_files_that_hold_machine_paths_are_named_when_git_would_commit_them",)),)),
    Mutant("guard-eval-roots-unchecked", "guard_install.py",
           "    if not roots or not all(str(root).strip() and Path(root).is_absolute() for root in roots):\n",
           "    if False:\n",
           ((GUARD_INSTALL, ("EvaluationHookTests.test_allow_roots_must_be_absolute_and_not_empty",)),)),
    Mutant("guard-eval-policy-through-link", "guard_install.py", "    _write_new_file(policy, data)\n",
           "    policy.write_bytes(data)\n",
           ((GUARD_INSTALL, ("EvaluationHookTests.test_the_policy_is_not_written_through_a_link",)),)),
    Mutant("guard-eval-temp-note-fixed", "guard_install.py",
           '"temp_folder_allowed": all(_inside_any(folder, allowed) for folder in temp_roots())}',
           '"temp_folder_allowed": False}',
           ((GUARD_INSTALL, ("EvaluationHookTests.test_the_events_say_whether_the_policy_allows_the_temporary_folder",)),)),
    Mutant("doctor-calls-guard-unused", "agentsmith.py", "installed - set(counts) - {\"guard\"})",
           "installed - set(counts))",
           (("scripts/test-doctor.py", ("HookFiringLogTests.test_the_guard_is_not_called_unused_for_logging_elsewhere",)),)),
    Mutant("guard-policy-protected-paths-ignored", "guard_core.py",
           "for path in (*protected_paths, *listed) if path})", "for path in protected_paths if path})",
           (("scripts/test-guard.py",
             ("ClientHomeTests.test_client_files_named_in_the_policy_stay_protected_without_the_environment",)),)),
    Mutant("guard-install-client-homes-not-pinned", "agentsmith.py", "            protected_paths=guard_client_files(),\n",
           "",
           ((GUARD_INSTALL,
             ("GlobalInstallTests.test_the_policy_protects_client_homes_whatever_the_hook_environment_holds",)),)),
    Mutant("guard-change-for-unrecorded-agent", "agentsmith.py", "    if installation is not None and missing:\n",
           "    if False:\n",
           ((GUARD_INSTALL, ("ProjectInstallTests.test_a_guard_change_for_an_agent_the_project_does_not_record_is_refused",
                             "GlobalInstallTests.test_a_guard_change_for_an_agent_the_global_record_does_not_list_is_refused")),)),
    Mutant("update-freehand-home-not-shadowed", "agentsmith.py",
           '        "FREEHAND_HOME": str(shadow_roots["freehand_home"]),\n', "",
           (("scripts/test-update.py",
             ("UpdateCheckTests.test_global_freehand_guard_update_keeps_policy_and_hook_and_rolls_back",)),)),
    # Control: a docstring edit changes no behaviour, so it must survive.
    Mutant("control-docstring", "risk_map.py",
           '"""Return the higher tier: a reviewer can raise a recorded tier, never lower it."""',
           '"""Return the higher of two tiers."""',
           ((RISK, ("PureClassifyTests.test_floor_cannot_be_configured_away",)),), survives=True),
)


def tracked_files(root: Path) -> list[str]:
    """The files `git add -A` would stage: tracked ones plus untracked ones Git does not ignore, so a
    new guard and its tests are swept before their first commit."""
    listed = subprocess.run(["git", "-C", str(root), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                            capture_output=True, text=True, check=False)
    if listed.returncode == 0 and listed.stdout:
        return [name for name in listed.stdout.split("\0") if name]
    return [str(path.relative_to(root)) for path in root.rglob("*")
            if path.is_file() and ".git" not in path.relative_to(root).parts]


def copy_tree(root: Path, destination: Path) -> None:
    """Copy the working files into a fresh one-commit repository: several guards and their tests
    read Git (the tracked-tree secret scan, the run state root), so a plain folder is not enough."""
    for name in tracked_files(root):
        source = root / name
        if source.is_file() or source.is_symlink():
            target = destination / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target, follow_symlinks=False)
    quiet = ["-c", "user.name=AgentSmith Mutants", "-c", "user.email=mutants@example.com",
             "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null"]
    # No automatic gc or maintenance: a detached repack can still be writing in .git when the
    # copy is deleted.
    for arguments in (["init", "-q"], ["config", "gc.auto", "0"], ["config", "maintenance.auto", "false"],
                      ["add", "-A"], ["commit", "-qm", "mutation sweep copy"]):
        subprocess.run(["git", "-C", str(destination), *quiet, *arguments], capture_output=True, check=True)


def remove_tree(path: Path) -> None:
    """Delete the copy, retrying briefly: a test's Git child can outlive its test by a moment."""
    for attempt in range(5):
        try:
            shutil.rmtree(path)
            return
        except FileNotFoundError:
            return
        except OSError:
            if attempt == 4:
                raise
            time.sleep(0.2 * (2 ** attempt))


def tests_fail(copy: Path, tests: tuple[tuple[str, tuple[str, ...]], ...]) -> tuple[bool, str]:
    """Whether any named test fails in `copy`, and the tail of the first failing output."""
    for script, ids in tests:
        result = subprocess.run([sys.executable, script, *ids], cwd=copy, text=True, capture_output=True,
                                timeout=900, check=False)
        if result.returncode:
            return True, (result.stdout + result.stderr)[-600:]
    return False, ""


def sweep(root: Path, mutants: tuple[Mutant, ...]) -> int:
    problems: list[str] = []
    started = time.monotonic()
    temporary = tempfile.mkdtemp(prefix="agentsmith-mutants-")
    try:
        copy = Path(temporary) / "repo"
        copy.mkdir()
        copy_tree(root, copy)
        # Every named test must pass before any mutation, or a "kill" would mean nothing.
        baseline: dict[str, set[str]] = {}
        for mutant in mutants:
            for script, ids in mutant.tests:
                baseline.setdefault(script, set()).update(ids)
        for script, ids in sorted(baseline.items()):
            failed, output = tests_fail(copy, ((script, tuple(sorted(ids))),))
            if failed:
                problems.append(f"baseline: {script} fails without any mutation\n{output}")
        if problems:
            print("\n".join(problems))
            return 1
        for mutant in mutants:
            path = copy / mutant.path
            text = path.read_text(encoding="utf-8")
            count = text.count(mutant.original)
            if count != 1:
                problems.append(f"{mutant.id}: its snippet occurs {count} times in {mutant.path}; update the mutant")
                print(f"STALE     {mutant.id}")
                continue
            path.write_text(text.replace(mutant.original, mutant.mutated), encoding="utf-8")
            try:
                killed, _ = tests_fail(copy, mutant.tests)
            finally:
                path.write_text(text, encoding="utf-8")
            expected = not mutant.survives
            label = "killed" if killed else "survived"
            print(f"{'ok' if killed == expected else 'PROBLEM':<9} {mutant.id}: {label}")
            if killed != expected:
                problems.append(f"{mutant.id}: {label}, expected {'survival' if mutant.survives else 'a kill'}")
    finally:
        remove_tree(Path(temporary))
    print(f"{len(mutants)} mutants in {time.monotonic() - started:.0f}s")
    for problem in problems:
        print(f"  - {problem}")
    return 1 if problems else 0


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--mutant", action="append", help="run only this mutant ID; repeatable")
    parser.add_argument("--list", action="store_true", help="list mutant IDs and the tests named for them")
    args = parser.parse_args(argv)
    if args.list:
        for mutant in MUTANTS:
            print(mutant.id, " ".join(f"{script}:{','.join(ids)}" for script, ids in mutant.tests))
        return 0
    selected = MUTANTS
    if args.mutant:
        unknown = sorted(set(args.mutant) - {mutant.id for mutant in MUTANTS})
        if unknown:
            parser.error(f"unknown mutant(s): {', '.join(unknown)}")
        selected = tuple(mutant for mutant in MUTANTS if mutant.id in args.mutant)
    os.environ.setdefault("PYTHONDONTWRITEBYTECODE", "1")
    return sweep(ROOT, selected)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
