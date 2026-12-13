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
AUDIT = "scripts/test-artifact-audit.py"
ARTIFACT = "artifact_audit.py"
OFFICE = "scripts/test-office-checks.py"
XLSX = "office_checks.py"
STATS = "scripts/test-eval-stats.py"
EVALUATE = "scripts/test-evaluate.py"
SCENARIO_FOLDERS = "scripts/test-eval-scenarios.py"
CHECKS = "scripts/test-checks.py"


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
    # Control: a docstring edit changes no behaviour, so it must survive.
    Mutant("control-docstring", "risk_map.py",
           '"""Return the higher tier: a reviewer can raise a recorded tier, never lower it."""',
           '"""Return the higher of two tiers."""',
           ((RISK, ("PureClassifyTests.test_floor_cannot_be_configured_away",)),), survives=True),
)


def tracked_files(root: Path) -> list[str]:
    listed = subprocess.run(["git", "-C", str(root), "ls-files", "-z"], capture_output=True, text=True, check=False)
    if listed.returncode == 0 and listed.stdout:
        return [name for name in listed.stdout.split("\0") if name]
    return [str(path.relative_to(root)) for path in root.rglob("*")
            if path.is_file() and ".git" not in path.relative_to(root).parts]


def copy_tree(root: Path, destination: Path) -> None:
    """Copy the tracked files into a fresh one-commit repository: several guards and their tests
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
