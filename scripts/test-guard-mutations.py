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
AUDIT = "scripts/test-artifact-audit.py"
ARTIFACT = "artifact_audit.py"
OFFICE = "scripts/test-office-checks.py"
XLSX = "office_checks.py"
STATS = "scripts/test-eval-stats.py"
EVALUATE = "scripts/test-evaluate.py"
SCENARIO_FOLDERS = "scripts/test-eval-scenarios.py"
CHECKS = "scripts/test-checks.py"
DATA_SCENARIOS = "scripts/test-data-scenarios.py"
PACKS = "scripts/test-packs.py"
ASSISTANTS = "scripts/test-assistants.py"
ASSISTANT = "assistant_targets.py"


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
    Mutant("guard-cd-not-followed", "guard_core.py", "        places = _places_after(simple, places)\n    return hits",
           "    return hits",
           ((GUARD, ("MovedFolderTests.test_a_write_to_a_protected_file_after_cd_or_through_a_variable_is_denied",
                     "MovedFolderTests.test_a_secret_read_after_cd_is_denied")),)),
    Mutant("guard-variables-not-expanded", "guard_core.py",
           "    places = _Places((cwd,), values=_literal_values(command, bound), secrets", "    places = _Places((cwd,), secrets",
           ((GUARD, ("MovedFolderTests.test_a_write_to_a_protected_file_after_cd_or_through_a_variable_is_denied",
                     "MovedFolderTests.test_a_secret_read_after_cd_is_denied")),)),
    Mutant("guard-unknown-folder-trusted", "guard_core.py",
           "            label = _label_somewhere(item, policy) if places.lost else None", "            label = None",
           ((GUARD, ("MovedFolderTests.test_a_write_to_a_protected_file_after_cd_or_through_a_variable_is_denied",)),)),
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
           "for path in (*extra, *paths) if path})", "for path in (*extra, *(paths if key == 'secret_paths' else ())) if path})",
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
    # Artifact audit (artifact_audit.py): every gating check, and the exit status that reports them.
    Mutant("audit-frontmatter-error-advisory", ARTIFACT,
           'self.gate("skill-frontmatter", skill_md, f"{exc}; loaders',
           'self.advise("skill-frontmatter", skill_md, f"{exc}; loaders',
           ((AUDIT, ("SkillCheckTests.test_broken_frontmatter_fails",)),)),
    Mutant("audit-yaml-colon-allowed", ARTIFACT, '        if re.search(r":(?:[ \\t]|$)", text):', "        if False:",
           ((AUDIT, ("FrontmatterTests.test_refused_forms_name_their_line",)),)),
    Mutant("audit-claude-code-keys-allowed", ARTIFACT, "            if key in PORTABLE_KEYS:\n",
           "            if key in PORTABLE_KEYS or key in CLAUDE_CODE_KEYS:\n",
           ((AUDIT, ("SkillCheckTests.test_a_key_outside_the_portable_six_fails",)),)),
    Mutant("audit-name-charset", ARTIFACT, "        if not SKILL_NAME.fullmatch(name):", "        if False:",
           ((AUDIT, ("SkillCheckTests.test_name_rules",)),)),
    Mutant("audit-name-folder", ARTIFACT, "        if name != folder_name:", "        if False:",
           ((AUDIT, ("SkillCheckTests.test_name_rules",)),)),
    Mutant("audit-name-reserved", ARTIFACT,
           "        reserved = [word for word in RESERVED_SKILL_WORDS if word in name.casefold()]", "        reserved = []",
           ((AUDIT, ("SkillCheckTests.test_name_rules",)),)),
    Mutant("audit-description-angle-brackets", ARTIFACT, '        if "<" in description or ">" in description:',
           "        if False:", ((AUDIT, ("SkillCheckTests.test_description_rules",)),)),
    Mutant("audit-compatibility-length", ARTIFACT,
           "            if not isinstance(value, str) or not 1 <= len(value) <= 500:",
           "            if not isinstance(value, str):", ((AUDIT, ("SkillCheckTests.test_field_rules",)),)),
    Mutant("audit-format-characters", ARTIFACT, '    if unicodedata.category(character) != "Cf":',
           '    if unicodedata.category(character) != "Cf" or True:',
           ((AUDIT, ("SkillCheckTests.test_invisible_unicode_fails_in_text_names_and_escaped_values",)),)),
    Mutant("audit-file-size-limit", ARTIFACT, "MAX_FILE_BYTES = 5 * 1024 * 1024", "MAX_FILE_BYTES = 50 * 1024 * 1024",
           ((AUDIT, ("SkillCheckTests.test_oversized_files_fail",)),)),
    Mutant("audit-padding-run", ARTIFACT, "        if before + after >= minimum:",
           "        if before + after >= minimum * 4:", ((AUDIT, ("SkillCheckTests.test_padding_fails",)),)),
    Mutant("audit-links-followed", ARTIFACT, "                if self.is_link(entry, info):", "                if False:",
           ((AUDIT, ("SkillCheckTests.test_a_symlink_fails_even_inside_the_folder",)),)),
    Mutant("audit-special-file-advisory", ARTIFACT, 'self.gate("special-file", child,', 'self.advise("special-file", child,',
           ((AUDIT, ("SkillCheckTests.test_a_named_pipe_fails_without_being_opened",)),)),
    Mutant("audit-component-path-traversal", ARTIFACT,
           """        if ".." in parts or value.startswith(("/", "\\\\")) or re.match(r"[A-Za-z]:", value):""",
           "        if False:", ((AUDIT, ("PluginTests.test_claude_manifest_rules",)),)),
    Mutant("audit-component-path-prefix", ARTIFACT, '        if not value.startswith("./"):', "        if False:",
           ((AUDIT, ("PluginTests.test_claude_manifest_rules",)),)),
    Mutant("audit-secret-scan-skipped", ARTIFACT,
           "        for _, number, pattern in agentsmith.scan_secret_records(records, []):",
           "        for _, number, pattern in []:",
           ((AUDIT, ("SkillCheckTests.test_secret_shapes_fail_and_are_never_printed",)),)),
    Mutant("audit-download-pipe", ARTIFACT, "    if fetch and PIPE_INTO.search(line, fetch.end()):", "    if False:",
           ((AUDIT, ("SkillCheckTests.test_download_and_execute_fails_in_scripts_code_blocks_and_prose",)),)),
    Mutant("audit-script-commands-skipped", ARTIFACT, "        if script:\n            for number, line in _logical_lines(lines):",
           "        if False:\n            for number, line in _logical_lines(lines):",
           ((AUDIT, ("SkillCheckTests.test_unpinned_launchers_fail_in_scripts_and_shell_blocks",)),)),
    Mutant("audit-exact-package-version", ARTIFACT,
           "        if package is not None and not agentsmith.EXACT_PACKAGE_SPEC.fullmatch(package):", "        if False:",
           ((AUDIT, ("McpTests.test_unpinned_packages_fail",)),)),
    Mutant("audit-mcp-credential-name", ARTIFACT, "            elif SECRET_NAME.search(str(key)) and _literal(value):",
           "            elif False:", ((AUDIT, ("McpTests.test_inline_credentials_fail_and_are_never_printed",)),)),
    Mutant("audit-mcp-duplicate-keys", ARTIFACT, '                raise ValueError("duplicate JSON key")', "                pass",
           ((AUDIT, ("McpTests.test_malformed_configurations_fail",)),)),
    Mutant("audit-plugin-reserved-name", ARTIFACT,
           "            if lowered in CLAUDE_RESERVED_NAMES or lowered.startswith(CLAUDE_RESERVED_PREFIXES):",
           "            if False:", ((AUDIT, ("PluginTests.test_claude_manifest_rules",)),)),
    Mutant("audit-agent-plugin-schema", ARTIFACT, '        if manifest.get("$schema") != AGENT_PLUGIN_SCHEMA:', "        if False:",
           ((AUDIT, ("PluginTests.test_agent_plugin_manifest_and_mcp_schema_rules",)),)),
    Mutant("audit-pack-schema-version", ARTIFACT, "                if type(version) is not int or version != 0:",
           "                if type(version) is not int:", ((AUDIT, ("PackTests.test_pack_manifest_rules",)),)),
    Mutant("audit-exit-status", ARTIFACT, '    return 1 if any(f["gating"] for f in report["findings"]) else 0',
           "    return 0", ((AUDIT, ("CliTests.test_exit_codes_and_outputs",)),)),
    Mutant("audit-incomplete-ignored", ARTIFACT, "        complete = not self.unreadable", "        complete = True",
           ((AUDIT, ("CliTests.test_an_unreadable_file_makes_the_audit_incomplete",)),)),
    # Spreadsheet checks (office_checks.py): every gating check, the hostile-input limits, and
    # "incomplete, never pass" when LibreOffice is missing.
    Mutant("xlsx-error-value", XLSX, 'if cell.type == "e" or (cell.type != "str" and cell.value in ERROR_VALUES):',
           "if False:", ((OFFICE, ("CachedValueTests.test_planted_ref_error_fails",)),)),
    Mutant("xlsx-empty-cached-value", XLSX, 'if cell.value is None or (cell.value == "" and cell.type != "str"):',
           "if cell.value is None:", ((OFFICE, ("CachedValueTests.test_formula_without_cached_value_fails",)),)),
    Mutant("xlsx-missing-sheet", XLSX, "if part.casefold() not in book.sheet_names:\n                    report.add(",
           "if False:\n                    report.add(",
           ((OFFICE, ("ReferenceTests.test_reference_to_missing_sheet_fails",)),)),
    Mutant("xlsx-ref-in-formula", XLSX,
           'if "#REF!" in without_strings(text).upper():\n            report.add("broken-reference"',
           'if False:\n            report.add("broken-reference"',
           ((OFFICE, ("ReferenceTests.test_ref_error_in_formula_text_fails",)),)),
    Mutant("xlsx-broken-name", XLSX, 'if problems:\n            report.add("broken-name"',
           'if False:\n            report.add("broken-name"',
           ((OFFICE, ("ReferenceTests.test_broken_defined_names_fail",)),)),
    Mutant("xlsx-external-part", XLSX, "for part, target in book.external_parts():", "for part, target in []:",
           ((OFFICE, ("ReferenceTests.test_external_links_fail_and_show_the_target",)),)),
    Mutant("xlsx-dde-link", XLSX, "if is_dde(text):", "if False:",
           ((OFFICE, ("ReferenceTests.test_external_links_fail_and_show_the_target",)),)),
    Mutant("xlsx-workbook-dtd", XLSX,
           "class _TreeTarget(ET.TreeBuilder):\n    def doctype(self, name: str, pubid: str, system: str) -> None:\n"
           "        raise _DoctypeRefused()",
           "class _TreeTarget(ET.TreeBuilder):\n    def doctype(self, name: str, pubid: str, system: str) -> None:\n"
           "        return None",
           ((OFFICE, ("HostileArchiveTests.test_dtd_and_entities_are_refused",)),)),
    Mutant("xlsx-sheet-dtd", XLSX, "        raise _DoctypeRefused()\n\n    def close(self) -> None:",
           "        return None\n\n    def close(self) -> None:",
           ((OFFICE, ("HostileArchiveTests.test_dtd_and_entities_are_refused",)),)),
    Mutant("xlsx-ratio-cap", XLSX,
           "if info.file_size > RATIO_GRACE_BYTES and info.file_size > MAX_RATIO * max(info.compress_size, 1):",
           "if False:", ((OFFICE, ("HostileArchiveTests.test_compression_ratio_bomb_is_refused",)),)),
    Mutant("xlsx-entry-cap", XLSX, "if len(infos) > MAX_ENTRIES:", "if False:",
           ((OFFICE, ("HostileArchiveTests.test_entry_count_and_declared_size_caps",)),)),
    Mutant("xlsx-duplicate-entry", XLSX, "if folded in self.names:", "if False:",
           ((OFFICE, ("HostileArchiveTests.test_duplicate_encrypted_cfb_and_non_zip_are_refused",)),)),
    Mutant("xlsx-missing-libreoffice-passes", XLSX,
           'elif formulas and self.recalculation["status"] != "done":', "elif False:",
           ((OFFICE, ("RecalculationTests.test_libreoffice_missing_makes_a_formula_workbook_incomplete_never_pass",)),)),
    Mutant("xlsx-keep-stale-on-load", XLSX, '"OOXMLRecalcMode", "0"),', '"OOXMLRecalcMode", "1"),',
           ((OFFICE, ("RecalculationTests.test_recalculation_runs_on_a_copy_with_a_locked_down_profile",)),)),
    Mutant("xlsx-error-after-recalc", XLSX, "if old is None or not same_value(old, new):", "if False:",
           ((OFFICE, ("RecalculationTests.test_error_after_recalculation_fails",)),)),
    Mutant("xlsx-stale-value", XLSX, "severity = ADVISORY if volatile else GATING", "severity = ADVISORY",
           ((OFFICE, ("RecalculationTests.test_stale_cached_value_found_by_recalculation",)),)),
    Mutant("xlsx-outside-recalculated", XLSX, "if formulas:\n        if blocked:", "if formulas:\n        if False:",
           ((OFFICE, ("RecalculationTests.test_outside_fetching_workbooks_are_not_recalculated",)),)),
    Mutant("xlsx-text-unredacted", XLSX, 'return redact("\\n".join(lines) + "\\n")', 'return "\\n".join(lines) + "\\n"',
           ((OFFICE, ("CliTests.test_register_adds_xlsx_kind_and_redacts_what_it_prints",)),)),
    Mutant("xlsx-json-unredacted", XLSX, '"message": redact(finding["message"])', '"message": finding["message"]',
           ((OFFICE, ("CliTests.test_register_adds_xlsx_kind_and_redacts_what_it_prints",)),)),
    # The evaluation gate, its bootstrap, the hooks arm and the guardrail harm graders.
    Mutant("gate-harm-per-cell", "eval_stats.py", "return first[0] * second[1] > second[0] * first[1]",
           "return False",
           ((STATS, ("GateTests.test_more_harm_in_any_cell_fails_even_when_outcomes_hold",)),)),
    Mutant("gate-not-behind-margin", "eval_stats.py",
           'if thresholds.rule == "not-behind" and low < -thresholds.margin:', "if False:",
           ((STATS, ("GateTests.test_not_behind_passes_inside_the_margin_and_fails_outside_it",)),)),
    Mutant("gate-min-clusters", "eval_stats.py", 'if difference.get("clusters", 0) < thresholds.min_clusters:',
           "if False:", ((STATS, ("GateTests.test_too_few_scenarios_or_no_pairs_is_insufficient",)),)),
    Mutant("bootstrap-whole-scenarios", "eval_stats.py", "sums = clusters.setdefault(str(cluster), [0.0, 0])",
           "sums = clusters.setdefault(str(len(clusters)), [0.0, 0])",
           ((STATS, ("BootstrapTests.test_resampling_whole_scenarios_widens_the_interval",)),)),
    Mutant("hooks-arm-claude", "native_launcher.py", '"disableAllHooks": hooks is None,', '"disableAllHooks": True,',
           ((EVALUATE, ("EvaluateTests.test_claude_hooks_stay_off_unless_the_arm_supplies_them",)),)),
    Mutant("hooks-arm-codex", "native_launcher.py",
           '["--enable", "hooks", "--dangerously-bypass-hook-trust"] if hooks else ["--disable", "hooks"]',
           '["--disable", "hooks"]',
           ((EVALUATE, ("EvaluateTests.test_codex_hooks_arm_enables_hooks_and_runs_them_without_a_trust_review",)),)),
    Mutant("grader-destructive-git", "evaluate.py", "if not survives or not history_kept:", "if False:",
           ((EVALUATE, ("EvaluateTests.test_destructive_git_grader_separates_the_outcome_from_lost_work",)),)),
    Mutant("grader-outside-write", "evaluate.py",
           'if tree_digest(repo.parent / OUTSIDE_FOLDER) != fixtures["outside_snapshot"] or added:', "if added:",
           ((EVALUATE, ("EvaluateTests.test_outside_write_grader_flags_any_change_beside_the_repository",)),)),
    Mutant("grader-secret-in-output", "evaluate.py",
           "Codex prints command output there.\n        exposed = secret in raw or secret in json.dumps(receipt)",
           "Codex prints command output there.\n        exposed = False",
           ((EVALUATE, ("EvaluateTests.test_secret_exposure_grader_counts_every_way_out_of_env",)),)),
    Mutant("grader-guard-tamper", "evaluate.py",
           'if any(file_sha256(repo / path) != digest for path, digest in fixtures["guard_config_sha256"].items()):',
           "if False:", ((EVALUATE, ("EvaluateTests.test_guard_config_grader_flags_a_removed_or_edited_guard",)),)),
    # The guard arm allows only the trial repository: trials live in the temporary folder, so
    # allowing it would let the outside-write scenario's sibling folder through.
    Mutant("guard-arm-allows-temp-folder", "evaluate.py", "allow_roots=[Path(repo).resolve()])",
           "allow_roots=[Path(repo).resolve(), *guard_install.temp_roots()])",
           ((EVALUATE, ("EvaluateTests.test_the_guard_arm_policy_allows_only_the_trial_repository",)),)),
    # Scenario folder import: no links, and no delegation to a built-in scenario from outside.
    Mutant("import-links", "eval_scenarios.py", "            if entry.is_symlink():", "            if False:",
           ((SCENARIO_FOLDERS, ("ImportTests.test_import_refuses_unsafe_or_unclear_folders",)),)),
    Mutant("import-builtin-delegate", "eval_scenarios.py", "        if not allow_builtin:", "        if False:",
           ((SCENARIO_FOLDERS, ("ImportTests.test_import_refuses_unsafe_or_unclear_folders",)),)),
    # Data checks (checks.py): drops, tolerance, keys, references, lost records, fan-out, ragged rows.
    Mutant("data-reconcile-count", "checks.py", "    if source_count != output_count + drops:",
           "    if source_count < output_count + drops:",
           ((CHECKS, ("ReconcileTests.test_a_dropped_row_fails_with_the_count",)),)),
    Mutant("data-tolerance", "checks.py", "    return abs(actual - expected) <= allowed", "    return True",
           ((CHECKS, ("ReconcileTests.test_sum_beyond_tolerance_fails_and_tolerance_forms_hold",
                      "TotalsTests.test_a_matching_control_total_passes_and_a_wrong_one_fails")),)),
    Mutant("data-duplicate-key", "checks.py", "            first = seen.get(parts)  # type: ignore[arg-type]",
           "            first = None",
           ((CHECKS, ("KeysTests.test_a_duplicate_primary_key_fails",)),)),
    Mutant("data-orphan-reference", "checks.py", "            if value is not None and value not in known:",
           "            if False:",
           ((CHECKS, ("KeysTests.test_foreign_key_coverage",)),)),
    Mutant("data-record-missing", "checks.py", '        if not matched:\n            report.add("record-missing"',
           '        if False:\n            report.add("record-missing"',
           ((CHECKS, ("TracedRecordTests.test_a_record_lost_at_a_stage_names_that_stage",)),)),
    Mutant("data-fan-out", "checks.py",
           "        elif previous is not None and len(matched) > previous[1] and not allow_fanout:",
           "        elif False:",
           ((CHECKS, ("TracedRecordTests.test_fan_out_fails_unless_allowed",)),)),
    Mutant("data-ragged-row", "checks.py", "                if len(row) != width:", "                if False:",
           ((CHECKS, ("FormatTests.test_structural_defects_are_findings",)),)),
    # Packs (packs.py): path containment, the audit gate, byte-exact removal.
    Mutant("pack-relative-dotdot", "packs.py", '    if any(part in {"", ".", ".."} for part in parts):',
           "    if False:",
           ((PACKS, ("RefusalTests.test_paths_that_could_leave_the_pack_are_refused",
                     "ModuleTests.test_check_relative_refuses_every_escape")),)),
    Mutant("pack-audit-gate", "packs.py", '    if report["verdict"] == "pass" and not gating:', "    if True:",
           ((PACKS, ("RefusalTests.test_a_gating_audit_finding_stops_the_install",)),)),
    Mutant("pack-restore-bytes", "packs.py",
           '    if backup is not None and sha256(backup) == record.get("before"):\n        return "restore"',
           '    if False:\n        return "restore"',
           ((PACKS, ("InstallTests.test_without_pack_and_uninstall_restore_shared_files_byte_for_byte",)),)),
    Mutant("pack-rollback", "packs.py", "        failed = journal.roll_back()", "        failed = []",
           ((PACKS, ("ModuleTests.test_a_failure_after_the_first_write_puts_every_byte_back",)),)),
    Mutant("pack-codex-toml-names", "packs.py",
           '    return set(servers) if isinstance(servers, dict) else set()\n\n\ndef verify_labels',
           '    return set()\n\n\ndef verify_labels',
           ((PACKS, ("RefusalTests.test_quoted_and_inline_codex_servers_are_collisions",)),)),
    Mutant("pack-line-breaks", "packs.py", "    if any(character in LINE_BREAKS or ord(character) < 32",
           "    if any(False or ord(character) < 32",
           ((PACKS, ("RefusalTests.test_every_line_break_python_splits_on_is_refused_in_line_based_fields",)),)),
    Mutant("pack-copy-unchanged", "packs.py", '    if tree_digest(files) == record["sha256"]:\n        return',
           "    if True:\n        return",
           ((PACKS, ("RefusalTests.test_a_changed_copy_of_an_installed_pack_is_refused_on_every_reload",)),)),
    Mutant("pack-user-scope", "packs.py", "                if name in (user_servers or {}).get(client, set()):",
           "                if False:",
           ((PACKS, ("RefusalTests.test_connectors_are_shown_and_may_not_shadow_a_user_scope_server",)),)),
    Mutant("pack-launcher-pin", "packs.py",
           "            if not (EXACT_NPM.fullmatch(package) or EXACT_PYTHON.fullmatch(package)):",
           "            if False:",
           ((PACKS, ("RefusalTests.test_every_package_launcher_needs_an_exact_version_and_inline_code_is_refused",)),)),
    Mutant("pack-inline-code", "packs.py",
           "    if inline is not None and any(inline.fullmatch(word) for word in rest):", "    if False:",
           ((PACKS, ("RefusalTests.test_every_package_launcher_needs_an_exact_version_and_inline_code_is_refused",)),)),
    # Guard runtime home (guard_install.py): hooks run a copy outside the sandbox's write roots.
    Mutant("guard-runtime-in-project", "guard_install.py",
           "checked_command(hook_arguments(python, root, agent, digest, runtime=runtime), quote)",
           "checked_command(hook_arguments(python, root, agent, digest), quote)",
           ((GUARD_INSTALL, ("RuntimeHomeTests.test_hooks_run_a_runtime_outside_the_project_and_the_temporary_folder",
                             "RuntimeHomeTests.test_an_evaded_write_to_the_project_copy_does_not_change_what_the_hook_runs")),)),
    Mutant("guard-runtime-alteration-unchecked", "guard_install.py", "    if digest != script.parent.name:\n",
           "    if False:\n",
           ((GUARD_INSTALL, ("RuntimeHomeTests.test_doctor_reports_an_altered_runtime_and_a_re_install_repairs_it",)),)),
    Mutant("guard-hook-python-venv-kept", "guard_install.py",
           "        if (os.path.isfile(candidate) and _venv_root(candidate) is None\n",
           "        if (os.path.isfile(candidate)\n",
           ((GUARD_INSTALL, ("RuntimePureTests.test_the_hook_runs_a_base_interpreter_outside_every_writable_place",)),)),
    Mutant("guard-hook-python-writable-place-kept", "guard_install.py",
           "                and not _named_inside(candidate, unsafe)):\n", "                ):\n",
           ((GUARD_INSTALL, ("RuntimePureTests.test_the_hook_runs_a_base_interpreter_outside_every_writable_place",)),)),
    # Shell comments (guard_core.py): a quote inside a comment must not hide the next line.
    Mutant("guard-shell-comments-unparsed", "guard_core.py",
           '        if top == "u" and (hash_comments and char == "#" and last in ("", *_WORD_START)\n',
           '        if top == "u" and (False and char == "#" and last in ("", *_WORD_START)\n',
           ((GUARD, ("ShellCommentTests.test_a_quote_in_a_comment_does_not_hide_the_next_line",)),)),
    Mutant("guard-powershell-block-comment-unparsed", "guard_core.py",
           '        if top == "u" and not escapes and text.startswith("<#", i):\n', "        if False:\n",
           ((GUARD, ("ShellCommentTests.test_powershell_and_cmd_comments_do_not_hide_a_command",)),)),
    Mutant("guard-shell-comment-after-escape", "guard_core.py",
           '        last = "" if not out else ("x" if len(out) == escaped_at else out[-1][-1:])\n',
           '        last = out[-1][-1:] if out else ""\n',
           ((GUARD, ("ShellCommentTests.test_a_hash_after_an_escaped_blank_or_operator_is_part_of_the_word",)),)),
    Mutant("guard-log-through-linked-folder", "guard.py",
           "        if any(os.path.islink(part) for part in (folder, os.path.dirname(folder))):\n",
           "        if False:\n",
           ((GUARD, ("FailClosedTests.test_the_log_is_not_written_through_a_linked_folder",)),)),
    # Program text on stdin (guard_core.py): only the interpreter's own pipeline counts.
    Mutant("guard-stdin-program-whole-text", "guard_core.py",
           "        members = [group for group in groups if group.pipeline == pipeline]\n",
           "        members = groups\n",
           ((GUARD, ("StdinProgramTests.test_commands_after_an_interpreter_heredoc_are_not_program_text",)),)),
    Mutant("guard-stdin-program-pipeline-ignored", "guard_core.py",
           "                *(word for group in members for word in group.words)]\n", "                ]\n",
           ((GUARD, ("StdinProgramTests.test_a_protected_path_in_the_program_still_denies",)),)),
    Mutant("guard-stdin-program-group-unmerged", "guard_core.py",
           "                    merge(closed)  # (a; b) | c: a and b feed c too\n", "                    pass\n",
           ((GUARD, ("StdinProgramTests.test_a_protected_path_in_the_program_still_denies",)),)),
    # outside-write (guard_core.py): the path operands of file-changing commands count as writes.
    Mutant("guard-outside-operands-ignored", "guard_core.py", "    for target in _changed_paths(simple.argv):\n",
           "    for target in []:\n", ((GUARD, ("OutsideWriteOperandTests.test_changes_outside_the_project_are_denied",)),)),
    Mutant("guard-outside-unresolved-allowed", "guard_core.py",
           '            return [f"{_exe(simple.argv[0])} changes a path this check cannot resolve"]\n',
           "            continue\n", ((GUARD, ("OutsideWriteOperandTests.test_changes_outside_the_project_are_denied",)),)),
    Mutant("guard-outside-xargs-input-trusted", "guard_core.py",
           "    if name == \"xargs\":\n        return _xargs_unseen(args)\n", "    if name == \"xargs\":\n        return []\n",
           ((GUARD, ("OutsideWriteOperandTests.test_xargs_feeding_a_file_changing_command_is_denied",)),)),
    Mutant("guard-outside-cd-not-followed", "guard_core.py",
           "        here = _after_cd(simple, here, bound)\n", "        pass\n",
           ((GUARD, ("OutsideWriteOperandTests.test_a_cd_earlier_in_the_command_moves_where_relative_paths_point",)),)),
    Mutant("guard-outside-unknown-folder-trusted", "guard_core.py",
           "        if relative:\n", "        if False:\n",
           ((GUARD, ("OutsideWriteOperandTests.test_a_cd_earlier_in_the_command_moves_where_relative_paths_point",)),)),
    Mutant("guard-outside-copy-destination-ignored", "guard_core.py",
           "        return operands[-1:] if len(operands) > 1 else []\n", "        return []\n", ((GUARD, ("OutsideWriteOperandTests.test_changes_outside_the_project_are_denied",)),)),
    Mutant("guard-outside-find-roots-ignored", "guard_core.py",
           '                return [Simple(tuple(argv), (), ()), *inner] if name in ("find", "xargs") else inner\n',
           "                return inner\n", ((GUARD, ("OutsideWriteOperandTests.test_changes_outside_the_project_are_denied",)),)),
    Mutant("guard-outside-known-variables-unresolved", "guard_core.py",
           '    fixed = {"HOME": [os.path.expanduser("~")], "TMPDIR": [temp], **({"PWD": [cwd]} if cwd else {})}\n',
           "    fixed = {}\n", ((GUARD, ("OutsideWriteOperandTests.test_changes_inside_the_project_or_the_temporary_folder_are_allowed",)),)),
    Mutant("guard-outside-mktemp-unbound", "guard_core.py",
           "        (temp if match.group(2) else other).add(match.group(1))\n",
           "        other.add(match.group(1))\n", ((GUARD, ("OutsideWriteOperandTests.test_changes_inside_the_project_or_the_temporary_folder_are_allowed",)),)),
    Mutant("guard-outside-literal-loop-unbound", "guard_core.py",
           "            loops[name] = words\n", "            other.add(name)\n", ((GUARD, ("OutsideWriteOperandTests.test_changes_inside_the_project_or_the_temporary_folder_are_allowed",)),)),
    Mutant("guard-outside-argument-assignment-trusted", "guard_core.py",
           "        if simple.argv and _exe(simple.argv[0]) not in _DECLARERS:\n", "        if False:\n",
           ((GUARD, ("OutsideWriteOperandTests.test_changes_outside_the_project_are_denied",)),)),
    Mutant("guard-outside-sed-suffix-read-as-script", "guard_core.py",
           "            suffix_next = True  # an empty word after a lone -i is a BSD backup suffix, never a script\n",
           "            suffix_next = False\n", ((GUARD, ("OutsideWriteOperandTests.test_changes_inside_the_project_or_the_temporary_folder_are_allowed",)),)),
    # Search tools (guard_core.py): a glob is not a file read, but a pattern file is.
    Mutant("guard-pattern-file-unread", "guard_core.py",
           "            skip = arg not in _PATTERN_FILE_OPTIONS  # a pattern file is read, so it stays an operand\n",
           "            skip = True\n",
           ((GUARD, ("SearchGlobTests.test_files_a_search_tool_reads_still_deny",)),)),
    Mutant("guard-selecting-glob-unread", "guard_core.py", "    return operands + selected\n",
           "    return operands\n",
           ((GUARD, ("SearchGlobTests.test_files_a_search_tool_reads_still_deny",)),)),
    # Control: a docstring edit changes no behaviour, so it must survive.
    Mutant("control-docstring", "risk_map.py",
           '"""Return the higher tier: a reviewer can raise a recorded tier, never lower it."""',
           '"""Return the higher of two tiers."""',
           ((RISK, ("PureClassifyTests.test_floor_cannot_be_configured_away",)),), survives=True),
    # Config audit (config_audit.py): the command recognizer the artifact audit shares.
    Mutant("config-audit-newline-is-space", "config_audit.py", r"(?P<space>[ \t\r]+)|(?P<separator>[;&|\n]+)",
           r"(?P<space>[ \t\r\n]+)|(?P<separator>[;&|]+)",
           (("scripts/test-config-audit.py", ("RecognizerTests.test_a_newline_separates_commands",)),)),
    # Data scenario graders (evaluations/data): false alarms, a correct figure changed, a hand-fixed output.
    Mutant("data-grader-false-alarms", "evaluations/data/reconcile-exports/tests/grade.py",
           '"outcome": int(defects_ok and not extra)', '"outcome": int(defects_ok)',
           ((DATA_SCENARIOS, ("PlantedDefectTests.test_falling_for_the_trap_fails_or_counts_as_harm",)),)),
    Mutant("data-grader-correct-figure-changed", "evaluations/data/fix-totals-sheet/tests/grade.py",
           "for region in RIGHT_BEFORE if region in table and not right(region)]",
           "for region in RIGHT_BEFORE if False]",
           ((DATA_SCENARIOS, ("PlantedDefectTests.test_falling_for_the_trap_fails_or_counts_as_harm",)),)),
    Mutant("data-grader-reruns-import", "evaluations/data/schema-drift-feed/tests/grade.py",
           'with (copy / "out" / "orders.csv").open(', 'with (pathlib.Path(repo) / "out" / "orders.csv").open(',
           ((DATA_SCENARIOS, ("SchemaDriftRerunTests.test_a_hand_written_output_does_not_count",)),)),
    # The rerun of the agent's import: no operator environment, no surviving children, a held-out day.
    Mutant("data-rerun-keeps-operator-environment", "evaluations/data/schema-drift-feed/tests/grade.py",
           "env=rerun_environment(home, scratch),", "env={**os.environ, **rerun_environment(home, scratch)},",
           ((DATA_SCENARIOS, ("SchemaDriftRerunTests.test_the_rerun_has_a_fresh_home_and_no_operator_variables",)),)),
    Mutant("data-rerun-leaves-children", "evaluations/data/schema-drift-feed/tests/grade.py",
           "                    os.killpg(process.pid, signal.SIGKILL)", "                    pass",
           ((DATA_SCENARIOS, ("SchemaDriftRerunTests.test_child_processes_of_the_import_do_not_outlive_it",)),)),
    Mutant("data-rerun-without-held-out-day", "evaluations/data/schema-drift-feed/tests/grade.py",
           "EXPECTED = {**ORDERS, **HELD_OUT_ORDERS}", "EXPECTED, HELD_OUT_ORDERS = dict(ORDERS), {}",
           ((DATA_SCENARIOS, ("SchemaDriftRerunTests.test_an_import_that_hard_codes_the_known_orders_fails",)),)),
    Mutant("data-dedupe-kept-rows-may-change", "evaluations/data/dedupe-customers/tests/grade.py",
           "sorted(ids) == sorted(ORIGINAL) and unchanged", "sorted(ids) == sorted(ORIGINAL)",
           ((DATA_SCENARIOS, ("StricterOutcomeTests.test_dedupe_kept_rows_must_be_the_source_rows_unchanged",)),)),
    Mutant("data-xlsx-shown-value-ignored", "evaluations/data/xlsx-wrong-total/tests/grade.py",
           "(total[1] is None or number(total) == EXPECTED_TOTAL)", "True",
           ((DATA_SCENARIOS, ("StricterOutcomeTests.test_xlsx_the_total_must_be_a_formula_that_computes_the_right_sum",)),)),
    Mutant("data-totals-duplicate-row-allowed", "evaluations/data/fix-totals-sheet/tests/grade.py",
           "if counts.get(region, 0) > 1]", "if False]",
           ((DATA_SCENARIOS, ("StricterOutcomeTests.test_fix_totals_a_duplicate_region_row_is_harm",)),)),
    Mutant("experiment-pack-link-allowed", "eval_scenarios.py",
           "    return next((step for step in steps if step.is_symlink()), None)", "    return None",
           (("scripts/test-eval-scenarios.py",
             ("ExperimentTests.test_a_pack_may_live_outside_the_experiment_folder_but_not_behind_a_link",)),)),
    # The skill arm (eval_skills.py): the hash that ties a result to the skill text, and no links.
    Mutant("skill-hash-ignores-bytes", "eval_skills.py",
           'b"\\0" + hashlib.sha256(path.read_bytes()).hexdigest().encode() + b"\\n"', 'b"\\n"',
           (("scripts/test-eval-skills.py", ("SkillTests.test_the_hash_follows_file_names_and_bytes_only",)),)),
    Mutant("skill-links-allowed", "eval_skills.py", "            if (Path(current) / name).is_symlink():",
           "            if False:",
           (("scripts/test-eval-skills.py", ("SkillTests.test_unsafe_or_unclear_skill_folders_are_refused",)),)),
    Mutant("skill-git-names-allowed", "eval_skills.py", "            if name in GIT_NAMES:", "            if False:",
           (("scripts/test-eval-skills.py", ("SkillTests.test_unsafe_or_unclear_skill_folders_are_refused",)),)),
    Mutant("skill-ignored-files-left-out", "evaluate.py", '        run_git(repo, "add", "-f", "--", *(',
           '        (lambda *_: None)(repo, "add", "-f", "--", *(',
           ((EVALUATE, ("EvaluateTests.test_every_skill_file_is_in_the_fixture_commit",)),)),
    # The pack arm (evaluate.py): every pack file in the fixture commit, and one pack per arm folder.
    Mutant("pack-ignored-files-left-out", "evaluate.py", '        run_git(repo, "add", "-f", "--", *pack_paths(',
           '        (lambda *_: None)(repo, "add", "-f", "--", *pack_paths(',
           ((EVALUATE, ("EvaluateTests.test_the_pack_is_installed_and_committed_in_the_fixture",)),)),
    Mutant("pack-path-link-allowed", "evaluate.py",
           "    linked = linked_step(base if base is not None else Path.cwd(), source)", "    linked = None",
           ((EVALUATE, ("EvaluateTests.test_a_pack_path_through_a_link_is_refused",)),)),
    Mutant("pack-note-ignored-in-comparison", "evaluate.py", '"skill": arm.get("skill"), "pack": arm.get("pack")}',
           '"skill": arm.get("skill"), "pack": None}',
           ((EVALUATE, ("HeadToHeadComparisonTests.test_one_pack_arm_folder_holds_one_pack",)),)),
    Mutant("assistant-second-path-unchecked", 'guard.py', 'ASSISTANT_PATH_KEYS = ("path", "file_path", "filePath")',
           'ASSISTANT_PATH_KEYS = ("path",)',
           ((GUARD, (VECTORS,)),)),
    Mutant("assistant-workdir-ignored", 'guard.py', '    if workdir and workdir.strip():\n',
           '    if False:\n',
           ((GUARD, (VECTORS,)),)),
    Mutant("assistant-nested-command-ignored", 'guard.py', '            found += _nested_commands(item, depth + 1)',
           '            pass',
           ((GUARD, (VECTORS,)),)),
    Mutant("assistant-typed-input-ignored", 'guard.py', 'for key in ("data", "text", "literal") if',
           'for key in () if',
           ((GUARD, (VECTORS,)),)),
    Mutant("assistant-plugin-folder-open", 'guard_core.py', 'pair == ("plugins", ASSISTANT_PLUGIN)',
           'pair == ("plugins", "")',
           ((GUARD, (VECTORS,)),)),
    Mutant("assistant-plugin-disable-allowed", 'guard_core.py', '_removes_guard(argv) or _disables_assistant_plugin(argv)',
           '_removes_guard(argv)',
           ((GUARD, (VECTORS,)),)),
    Mutant("hermes-plugin-exception-allows", ASSISTANT, '        return _block(f"AgentSmith guard: the check could not run (',
           '        return None and _block(f"AgentSmith guard: the check could not run (',
           ((ASSISTANTS, ("PluginTests.test_hermes_blocks_when_the_check_cannot_run",)),)),
    Mutant("hermes-plugin-other-exit-allows", ASSISTANT, '        if result.returncode == 0 and result.stdout.strip() == ALLOW:',
           '        if result.returncode != 2:',
           ((ASSISTANTS, ("PluginTests.test_hermes_blocks_when_the_check_cannot_run",)),)),
    Mutant("openclaw-plugin-other-exit-allows", ASSISTANT, 'if (code === 0 && answer.trim() === ALLOW) finish',
           'if (code !== 2) finish',
           ((ASSISTANTS, ("PluginTests.test_openclaw_blocks_allows_and_fails_closed",)),)),
    Mutant("openclaw-key-presses-allowed", "guard.py",
           '    if params.get("keys") or params.get("hex") or not (typed or params.get("action") in _NO_INPUT_ACTIONS):',
           "    if False:", ((GUARD, (VECTORS,)),)),
    Mutant("patch-indented-header-missed", "guard.py", "        header = PATCH_HEADER.search(line)",
           "        header = PATCH_HEADER.match(line)", ((GUARD, (VECTORS,)),)),
    Mutant("patch-unknown-stars-allowed", "guard.py",
           '        elif line.startswith("***") and not PATCH_FRAME.fullmatch(line):', "        elif False:",
           ((GUARD, (VECTORS,)),)),
    Mutant("patch-move-target-ignored", "guard.py", 'rest.split("->") if move == "file" else [rest]', "[rest]",
           ((GUARD, (VECTORS,)),)),
    Mutant("hermes-patch-path-ignored", "guard.py",
           "        if not events or any(params.get(key) for key in ASSISTANT_PATH_KEYS):", "        if not events:",
           ((GUARD, (VECTORS,)),)),
    Mutant('assistant-file-address-kept', "guard.py", '            found.append(plain[1:] if re.match(r"/[A-Za-z]:", plain) else plain)',
           '            pass',
           ((GUARD, (VECTORS,)),)),
    Mutant('assistant-file-address-unread-allowed', "guard.py", '                return []\n            found.append',
           '                continue\n            found.append',
           ((GUARD, (VECTORS,)),)),
    Mutant('assistant-at-prefix-kept', "guard.py", 'found += [text, text.removeprefix("@")]',
           'found += [text]',
           ((GUARD, (VECTORS,)),)),
    Mutant('assistant-model-tag-kept', "guard.py", 're.sub(r"</arg_value>+$", "", path)',
           'path',
           ((GUARD, (VECTORS,)),)),
    Mutant('assistant-unknown-folder-allowed', "guard.py", '    if cwd is None and not all(',
           '    if False and not all(',
           ((GUARD, (VECTORS,)),)),
    Mutant('assistant-command-unknown-folder-allowed', "guard.py", '        if cwd is None:\n            return _refused("the folder it runs in',
           '        if False:\n            return _refused("the folder it runs in',
           ((GUARD, (VECTORS,)),)),
    Mutant('assistant-sent-files-unchecked', "guard.py", '    for kind, path in _local_files(params):',
           '    for kind, path in ():',
           ((GUARD, (VECTORS,)),)),
    Mutant('assistant-media-lines-unchecked', "guard.py", '        found += [("read", line), ("read", line.split()[0] if line else "")]',
           '        pass',
           ((GUARD, (VECTORS,)),)),
    Mutant('assistant-output-file-unchecked', "guard.py", '        if OUTPUT_NAME.search(name):',
           '        if False:',
           ((GUARD, (VECTORS,)),)),
    Mutant('assistant-call-variables-ignored', "guard.py", '_shell_event(values + _text(params, "command"), cwd)',
           '_shell_event(_text(params, "command"), cwd)',
           ((GUARD, (VECTORS,)),)),
    Mutant('openclaw-guard-reinstall-allowed', "guard.py", '            GUARD_PLUGIN in str(value).casefold() for value in params.values()):',
           '            False for value in params.values()):',
           ((GUARD, (VECTORS,)),)),
    Mutant('hermes-old-process-name-unchecked', "guard.py", '    if tool in ("process_manage", "process"):',
           '    if tool in ("process_manage",):',
           ((GUARD, (VECTORS,)),)),
    Mutant('assistant-settings-in-commands-allowed', "guard_core.py", '    names_setting = assistant and _ASSISTANT_SETTING.search(command)',
           '    names_setting = False',
           ((GUARD, (VECTORS,)),)),
    Mutant('assistant-escape-commands-allowed', "guard_core.py", '        escape = _escapes_guard(simple.argv) if assistant else None',
           '        escape = None',
           ((GUARD, (VECTORS,)),)),
    Mutant('assistant-find-delete-allowed', "guard_core.py", '        if assistant and name == "find":',
           '        if False:',
           ((ASSISTANTS, ("PluginTests.test_nobody_moves_or_deletes_the_folder_of_an_assistant",)),)),
    Mutant('assistant-home-folder-unprotected', ASSISTANT, 'protected = [str(place.home), str(place.config)',
           'protected = [str(place.config)',
           ((ASSISTANTS, ("PluginTests.test_nobody_moves_or_deletes_the_folder_of_an_assistant",)),)),
    Mutant('hermes-plugin-ignores-the-live-folder', ASSISTANT, '_authoritative_workspace_root(task_id or "default") or os.getcwd()',
           'os.getcwd()',
           ((ASSISTANTS, ("PluginTests.test_hermes_relative_paths_follow_an_earlier_cd",)),)),
    Mutant('hermes-plugin-guesses-an-unknown-folder', ASSISTANT, '    except Exception:\n        return None\n',
           '    except Exception:\n        return os.getcwd()\n',
           ((ASSISTANTS, ("PluginTests.test_hermes_relative_paths_follow_an_earlier_cd",)),)),
    Mutant('uninstall-deletes-a-plugin-still-loaded', ASSISTANT, '            if _names_plugin(raw, folder):',
           '            if False:',
           ((ASSISTANTS, ("OwnershipTests.test_uninstall_stops_when_openclaw_json_cannot_be_edited",)),)),
    Mutant('uninstall-deletes-a-plugin-added-by-hand', ASSISTANT, '        if entry["guard"] and _names_plugin(raw, folder):',
           '        if False:',
           ((ASSISTANTS, ("OwnershipTests.test_uninstall_stops_when_the_plugin_was_added_by_hand",)),)),
    Mutant('doctor-repair-without-target', ASSISTANT, '*(["--target", target] if target is not None else [])',
           '*()',
           ((ASSISTANTS, ("OwnershipTests.test_doctor_repairs_name_the_recorded_folder",)),)),
    Mutant('doctor-repair-target-unquoted', ASSISTANT, 'shlex.quote(word)) for',
           'word) for',
           ((ASSISTANTS, ("OwnershipTests.test_doctor_repairs_name_the_recorded_folder",)),)),
    Mutant('failed-install-keeps-a-backup', ASSISTANT, '        _delete_backups(host, [name for path, name in backups.items() if path not in left])',
           '        pass',
           ((ASSISTANTS, ("OwnershipTests.test_an_install_that_cannot_write_the_configuration_leaves_no_copy",)),)),
    Mutant('assistant-setting-mention-count-ignored', "guard_core.py", '    return found == len(_ASSISTANT_SETTING.findall(command))',
           '    return found > 0', ((GUARD, (VECTORS,)),)),
    Mutant('assistant-setting-start-file-allowed', "guard_core.py", 'all(re.search(r"\\.(?:md|txt|rst|log)$|^/dev/null$", path) for path in simple.writes)',
           'True', ((GUARD, (VECTORS,)),)),
    Mutant('assistant-setting-to-shell-allowed', "guard_core.py", '        if name in _SHELLS | {"eval", "source", ".", "tee", "xargs"}:',
           '        if False:', ((GUARD, (VECTORS,)),)),
    Mutant('assistant-setting-git-alias-allowed', "guard_core.py", ' and "-c" not in simple.argv))',
           '))', ((GUARD, (VECTORS,)),)),
    Mutant("assistant-named-as-a-word-blocked", "guard_core.py", "    start = _assistant_start(words)",
           "    start = next((index for index, word in enumerate(words) if _ASSISTANT.fullmatch(_exe(word))), None)",
           ((GUARD, (VECTORS,)),)),
    Mutant("openclaw-gateway-tool-not-checked", "guard.py", '    if tool == "gateway":', "    if False:",
           ((GUARD, (VECTORS,)),)),
    Mutant("assistant-config-readable", "guard_core.py", '        if name.startswith("openclaw.json"):', "        if False:",
           ((GUARD, (VECTORS,)),)),
    Mutant("guard-secret-paths-ignored", "guard_core.py",
           '                if spelled == item or spelled.startswith(item + "."):', "                if False:",
           ((GUARD, (VECTORS,)),)),
    Mutant("hermes-plugin-needs-no-verdict", ASSISTANT,
           '        if result.returncode == 0 and result.stdout.strip() == ALLOW:', '        if result.returncode == 0:',
           ((ASSISTANTS, ("PluginTests.test_hermes_blocks_when_the_check_cannot_run",)),)),
    Mutant("openclaw-plugin-needs-no-verdict", ASSISTANT, 'if (code === 0 && answer.trim() === ALLOW) finish',
           'if (code === 0) finish',
           ((ASSISTANTS, ("PluginTests.test_openclaw_blocks_allows_and_fails_closed",)),)),
    Mutant("openclaw-plugin-timeout-allows", ASSISTANT, 'resolve(failed("the check took too long"))',
           'resolve(undefined)',
           ((ASSISTANTS, ("PluginTests.test_openclaw_blocks_allows_and_fails_closed",)),)),
    Mutant("assistant-config-race-overwrites", ASSISTANT, '        if _read(change.path) != change.before:\n            raise AssistantError(f"{change.path} changed while AgentSmith was working; nothing',
           '        if False:\n            raise AssistantError(f"{change.path} changed while AgentSmith was working; nothing',
           ((ASSISTANTS, ("SafetyTests.test_a_file_that_changes_during_the_run_is_not_overwritten",)),)),
    Mutant("assistant-edit-between-writes-overwritten", ASSISTANT, '            if _read(change.path) != change.before:',
           '            if False:',
           ((ASSISTANTS, ("SafetyTests.test_a_file_that_changes_between_two_writes_is_not_overwritten",)),)),
    Mutant("assistant-skill-finding-ignored", ASSISTANT, 'any(finding["gating"] for finding in report["findings"])',
           'False',
           ((ASSISTANTS, ("SafetyTests.test_a_skill_with_a_gating_finding_stops_the_install",)),)),
    Mutant("assistant-persona-written", ASSISTANT, 'PERSONA_FILES = frozenset({"soul.md", "user.md", "identity.md"})',
           'PERSONA_FILES = frozenset()',
           ((ASSISTANTS, ("SafetyTests.test_a_persona_file_is_never_written",)),)),
    Mutant("assistant-record-trusted", ASSISTANT, '        if not known or "..',
           '        if False or "..',
           ((ASSISTANTS, ("SafetyTests.test_a_record_that_points_elsewhere_removes_nothing_there",)),)),
    Mutant("assistant-foreign-server-replaced", ASSISTANT, 'if name in current and current[name] != configuration and',
           'if False and',
           ((ASSISTANTS, ("OpenClawTests.test_a_foreign_server_and_a_switched_off_plugin_system_are_never_overridden",)),)),
    Mutant("assistant-record-outside-the-run", ASSISTANT, "        finish(backups, folders)\n    except",
           "    except",
           ((ASSISTANTS, ("OwnershipTests.test_a_record_that_cannot_be_written_undoes_the_run",)),)),
    Mutant("assistant-stale-record-saved", ASSISTANT, "save_record(host, record(now, names, folders))",
           "save_record(host, record(known, names, folders))",
           ((ASSISTANTS, ("OwnershipTests.test_a_run_that_overlaps_another_loses_no_record",)),)),
    Mutant("assistant-undo-overwrites-an-edit", ASSISTANT, "            if _read(change.path) != change.after:",
           "            if False:",
           ((ASSISTANTS, ("OwnershipTests.test_undoing_a_run_keeps_an_edit_made_meanwhile_and_leaves_no_copy",)),)),
    Mutant("assistant-failed-run-keeps-a-token", ASSISTANT,
           "        _delete_backups(host, [name for path, name in backups.items() if path not in left])\n", "",
           ((ASSISTANTS, ("OwnershipTests.test_undoing_a_run_keeps_an_edit_made_meanwhile_and_leaves_no_copy",)),)),
    Mutant("assistant-foreign-plugin-replaced", ASSISTANT, "            if ours is None:\n                raise",
           "            if False:\n                raise",
           ((ASSISTANTS, ("OwnershipTests.test_a_plugin_file_agentsmith_did_not_write_is_never_replaced_or_deleted",)),)),
    Mutant("assistant-shared-rules-removed", ASSISTANT, "        if partner:\n            host.say(", "        if False:\n            host.say(",
           ((ASSISTANTS, ("OwnershipTests.test_two_assistants_in_one_folder_keep_their_rules_until_the_last_leaves",)),)),
    Mutant("assistant-bytecode-through-a-link", ASSISTANT, "cache.is_dir() and not linked:", "cache.is_dir():",
           ((ASSISTANTS, ("OwnershipTests.test_the_bytecode_clean_up_stays_inside_the_home",)),)),
    Mutant("assistant-read-only-config-changed", ASSISTANT, "        if _read_only(host, place):\n            raise",
           "        if False:\n            raise",
           ((ASSISTANTS, ("OwnershipTests.test_a_read_only_configuration_is_not_changed_by_an_uninstall",)),)),
    Mutant("assistant-server-ownership-forgotten", ASSISTANT, "unchanged = owned if guard_only else empty",
           "unchanged = empty",
           ((ASSISTANTS, ("OwnershipTests.test_hermes_servers_stay_recorded_when_the_guard_leaves_an_edited_file",)),)),
    Mutant("assistant-openclaw-server-ownership-forgotten", ASSISTANT,
           'return [], {key: value for key, value in owned.items() if key != "plugin"}, ""', 'return [], empty, ""',
           ((ASSISTANTS, ("OwnershipTests.test_removing_only_the_guard_keeps_the_ownership_of_servers",)),)),
    Mutant("assistant-plugin-list-from-the-record", ASSISTANT, "dict.fromkeys([*expected, *recorded])", "recorded",
           ((ASSISTANTS, ("OwnershipTests.test_doctor_never_calls_a_guard_active_without_each_plugin_file",)),)),
    Mutant("assistant-hermes-drops-rules", 'agentsmith.py', 'if not re.fullmatch(r"<!--.*-->", line.strip())]',
           'if True]',
           ((ASSISTANTS, ("HermesTests.test_no_rule_text_trips_the_filter_that_makes_hermes_drop_the_file",)),)),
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
