# What's built in

The core and profiles supply judgment; this page inventories executable machinery. Every optional
surface should solve a concrete problem because each one adds maintenance and failure modes.

## Shared runtime

`agentsmith.py` is the Python 3.11+ standard-library core for installation, managed-block
reconciliation, doctor output, compatibility reporting, behavioral evaluation, helpers, secret
checks, and hook handling.
`setup.sh` and `setup.ps1` only discover Python and delegate arguments.

Project installs carry `.agentsmith/agentsmith.py` plus POSIX and Windows command shims. This keeps
helpers and managed hooks native on macOS, Linux, and Windows without Git Bash or WSL.

## Rules and adapters

- `AGENTS.md` is the canonical project instruction artifact.
- Claude gets a generated `CLAUDE.md` that imports `AGENTS.md`.
- Gemini CLI, Aider, Continue, and Goose get managed pointers to `AGENTS.md`.
- Eleven other certification targets use the direct `AGENTS.md` adapter.
- `--global` writes user-level rules for Claude, Codex, OpenCode, and Pi, and warns for any other
  selected agent; see [user-level rules](13-platforms-and-tools.md#user-level-rules---global).
- Foreign configuration is backed up and preserved; uninstall removes only owned content.
- Claude receives a default model/directory/context status line only when no explicit choice exists;
  Codex's native default remains active without redundant managed TOML.

## Rule tier

- `--tier lean` (the default since v0.7.0) installs the rules a frontier model needs: consent,
  secrets, destructive Git, identity, and what "done" means. `--tier guided` adds the full process
  rules for models that measurably need them. See [rule tiers](33-rule-tiers.md).

## Optional capability flags

- `--with-skills` installs the bundled skills into `.agents/skills`; Claude also receives its
  required `.claude/skills` adapter.
- `--with-mcp <name[,name]>` manages supported Claude/Codex MCP surfaces while preserving foreign
  servers and manually owned name conflicts.
- `--with-handoff-hooks` installs the written handoff reminder on supported native hook surfaces.
- `--with-ui-design-hook` adds a scoped reminder to consult `DESIGN.md` for UI edits.
  Both reminders are meant for the guided tier; frontier models do not need them.
  `--without-handoff-hooks` and `--without-ui-design-hook` remove them again.
- `--with-hooks` installs the Python secret gate as a git pre-commit hook when no foreign hook would
  be overwritten.
- `--with-guard` checks every Claude Code, Codex and FreeHand tool call before it runs. It blocks
  destructive Git, writes outside the project, secret reads and changes to the guard itself, and it
  blocks the call when it cannot check it. [OpenClaw and Hermes](37-personal-assistants.md) are
  experimental, and for them the rule against writes outside the project is off. It is a tripwire, not a boundary: a command it cannot see
  through passes, and the sandbox is what stops it. Off by default; `--without-guard` removes it and
  puts the settings files back. See [the tool-call guard](../hooks/README.md#tool-call-guard).
- Omitted `--safety` maps native clients to cautious approval/workspace settings;
  `--safety trusted` is an explicit opt-in. Managed trusted updates warn and back up before the
  cautious migration. `--safety container` keeps approvals but turns off the Codex sandbox for
  Docker-style containers; `--assemble-only` leaves native settings untouched
  ([Safety modes](15-safety-model.md#safety-modes)).

Capabilities without a documented stable client interface stay disabled. AgentSmith does not
emulate hooks or MCP to make matrix cells green.

## Portable helper commands

| Command | Purpose |
|---|---|
| `agentsmith demo first-loop --target <new-path>` | Copy the deterministic dependency-free launch-readiness exercise into a new or empty explicit target; refuse broad, non-empty, or symbolic targets. |
| `agentsmith status [--target <path>] [--json]` | Explain effective topology, profiles, instruction sources, managed capabilities, verification coverage, and one reasoned next action without changing state. A copy of the AgentSmith source whose origin is not `PromptPartner/agentsmith` reports topology `copied` and points at `AGENT-INSTALL.md`. |
| `agentsmith install --answers <file> [--dry-run]` | Apply wizard answers from a JSON file without a terminal, checked with the wizard's own rules; every problem is reported at once. |
| `agentsmith profiles list [--json]` | List the shipped work profiles from their source files and name each verification preset. |
| `agentsmith profiles recommend [--target <path>] [--json]` | Rank deterministic profile choices from repository evidence without calling a model or changing files. |
| `agentsmith profiles switch --target <path> --profile <name[,name...]> [--dry-run]` | Preview or update only managed instructions and the existing profile selection; preserve foreign instruction bytes and custom verification. |
| `agentsmith verify [--pack <name>] [--wait] [--record <directory> --tree-class <class>]` | Run `.harness/verify.conf`, one gate per worktree at a time; `--pack` runs one installed pack's phases only; optionally retain a redacted receipt naming the tested tree and tree class. |
| `agentsmith verify discover [--target <path>] [--json] [--save <plan>]` | Build a read-only, schema-v1 coverage plan from allow-listed detectors; repository commands and hint bodies are never run. |
| `agentsmith verify apply --plan <plan> [--target <path>] [--dry-run]` | Preview or apply a current target-bound plan, preserving foreign config and backing up changed bytes. |
| `agentsmith handoff` | Scaffold durable session memory with branch/HEAD/dirty facts. |
| `agentsmith resume [handoff-file] [--target <path>] [--json]` | Validate the newest or named handoff, allow only a bounded status recovery command, compare Git drift without optional locks, and synthesize a safe kickoff without echoing stored prose or changing state. |
| `agentsmith new-research` | Create a durable research note that is archived, never silently deleted. |
| `agentsmith new-feedback` | Create the five-stage post-incident record. |
| `agentsmith doctor` | Inspect effective instruction sources and actual installed safety, skills, MCP, hooks, scanner, and runtime state. |
| `agentsmith inbox [--issues] [--json]` | List what waits on you (escalated, dead, interrupted and awaiting-human runs, unlanded accepted work, integration candidates, specs and manifests, open issues), derived and re-checked against Git on every call ([inbox](31-inbox.md)). |

### Experimental commands

`agentsmith --help` lists these commands and marks them experimental. They work and are tested,
but their options, report fields and file formats may still change between releases. The
[pack format](38-pack-format.md) is stable since schema 1.

| Command | Purpose |
|---|---|
| `agentsmith audit skill\|plugin\|mcp\|pack PATH [--json]` | Read-only check of a skill, plugin, MCP configuration or pack before you install it; exit 1 on a gating finding ([artifact audit](34-artifact-audit.md)). |
| `agentsmith check reconcile\|schema\|totals\|keys\|traced-record [--json]` | Run one data check on CSV, TSV, JSON or JSON Lines files, for a verify phase: row counts and sums between two files, structure and column types, a control total, key uniqueness and references, or one record followed through named files. Exit 0 passed, 1 failed, 2 could not run ([data checks](35-data-checks.md)). |
| `agentsmith check xlsx <file>... [--json] [--allow CODE] [--soffice PATH]` | Experimental. Check a workbook for error values, formulas with no stored result, text amounts inside a total, references to missing sheets, broken names and links to other workbooks. When it has formulas, LibreOffice recalculates a copy and the values are compared. Exit 0 passed, 1 failed, 2 could not run, 3 incomplete (the formulas could not be verified, for example without LibreOffice) ([data checks](35-data-checks.md#finished-office-files)). |
| `agentsmith check docx\|pptx <file>... [--json] [--allow CODE]` | Experimental. Check a finished document or presentation for tracked changes, comments, broken cross-references, placeholder text, TODO markers and links to files that do not travel with it, including headers, footers, footnotes and speaker notes. Exit 0 passed, 1 failed, 2 could not run, 3 incomplete (a part the file names is not in it) ([data checks](35-data-checks.md#finished-office-files)). |
| `agentsmith install --profile P --pack PATH\|NAME`, `--without-pack NAME`, `agentsmith pack lock [--check]` | Audit an AgentSmith pack and install its skills, profile (`--profile pack:NAME`), MCP connectors and verify phases into one project, remove one again, or pin the installed packs by content digest ([packs](38-pack-format.md)). |

### For programs and CI

These commands are internal: hooks, skills, CI jobs and other programs call them. They keep
working and keep their own `--help`, but `agentsmith --help` does not list them, so the public
surface stays small.

| Command | Purpose |
|---|---|
| `agentsmith hook <name>` | Entry point for the managed native and Git hooks. |
| `agentsmith memory startup` | Reference-only startup discovery that the memory-startup hook calls. |
| `agentsmith secret-scan [--all|FILE...|-]` | Scan staged additions by default, or the tracked tree/files/stdin, with redacted findings. |
| `agentsmith graph <action> --graph <file>` | Validate, run, and clean up a committed local work graph ([parallel work graphs](24-parallel-work-graphs.md); frozen since December 2026). |
| `agentsmith wizard schema --json [--target <path>] [--lang <code>]` | Print the install wizard's questions, choices, conditions, computed defaults and translations, so another program can ask them. |
| `agentsmith evaluate --agent claude\|codex\|native [--instructions lean\|guided\|none] [--suite foundation\|head-to-head\|guardrail\|project] [--hooks SOURCE] [--model NAME] [--skill SOURCE] [--pack FOLDER]` | Dry-run or execute isolated, budgeted native-client behavior scenarios: the nine certification scenarios, five head-to-head tasks whose prompts leave the rule out, four guardrail tasks graded for outcome and harm, or the project's own imported scenarios. Each result reports cost, tokens, duration and the model the client reported next to pass or fail. `--hooks guard` runs the arm with the AgentSmith guard, and `--hooks FILE` with other hooks; `--model` asks both clients for one model; `--skill` installs one skill in every trial repository and records its hash, and `--pack` does the same for one pack. `--compare FIRST_DIR SECOND_DIR` judges one arm against another. |
| `agentsmith evaluate import PATH` | Check a scenario folder (task, prompt, environment, verifier) and copy it into `.agentsmith/evaluations/scenarios/`. Nothing in it runs during the import; the output lists the files that will run as code. |
| `agentsmith evaluate --experiment FILE` | Run the arms of an `experiment.toml` one after another, each into its own folder (an arm may name hooks, a model or one skill), with the budgets split across the arms; with a gate file, judge the first arm against the second. |
| `agentsmith evaluate --compare FIRST_DIR SECOND_DIR [--gate THRESHOLDS]` | Pair the records of two arms and report `ahead`, `behind` or `not shown` by a fixed exact McNemar rule, with the pass-rate difference, harm and hook blocks. `--gate` judges each client by thresholds fixed before the run and exits 1 unless all pass. |
| `agentsmith compatibility` | Render the registry and static-context measurement without overstating evidence. |
| `agentsmith agents list [--json]` | Print the supported agent registry. |
| `agentsmith validate-integration --checkpoint <file>` | Validate a structured integration checkpoint without installing or launching packages. |
| `agentsmith audit-config` | Advisory static audit of selected native configuration ([config audit](27-config-audit.md)). |
| `agentsmith risk classify --base <ref> --head <ref> [--json]` | Tier (A, B, C or human) and triggered lenses for a commit range, from the policy committed at the base ([risk map](29-risk-map.md)). |
| `agentsmith lens plan\|brief\|record\|report` | Report-only review lenses: which lenses a change triggers and how deep, the attended brief, and the trial record ([review lenses](32-review-lenses.md); frozen since December 2026). |
| `agentsmith ci watch --pr <n>\|--sha <sha> [--json]` | Report-only watch of a commit's GitHub runs, ending in one named state with an exit code ([CI watch](30-ci-watch.md)). |
| `agentsmith cross-check [--by codex\|claude] [--base <ref>] [--json]` | Send the current commit to the other vendor's AI for a read-only verdict. Optional; uses your own account there ([cross-check](41-cross-check.md)). |
| `agentsmith factory readiness\|numbers\|sweep\|export\|defect add\|minutes add` | Derived readiness checks, the six numbers and the rework and review numbers (rework causes, the making and verifying spend split, budget stops, approval theatre, lens addressed rate) for autonomous work, and `sweep`: one read-only pass that lists stalled runs, runs waiting on you and runs past their round cap, with an exit status for cron or launchd; read-only except export and the operator logs ([factory readiness](31-factory-readiness.md)). |
| `agentsmith factory intake <issue> [--verdict ...] [--draft-spec <path>]` | Read one GitHub issue (read only), remove hidden text, label it untrusted, and record your verdict locally; optionally write a `status: draft` spec. Nothing is posted to the issue ([intake](31-factory-readiness.md#intake)). |
| `agentsmith export plugin PACK --output FOLDER` | Experimental. Audit a pack and write its skills and connectors as an Agent Plugins folder; the output names what a plugin cannot carry ([plugin export](36-plugin-export.md)). |

The [First Verified Loop public proof](demos/first-verified-loop/README.md) exercises the portable
status, verification, receipt, handoff, and resume commands together. Its lifecycle artifacts also
show a clean install and an existing-config install without turning fixture evidence into a
real-client compatibility claim.

## Skills

The bundled skills are dynamic context: handoff, verify, harness-doctor, harness-help,
new-research, new-feedback, writing-rules, grill-with-docs, wayfinder, autonomous-run, and the
example skill.
Every `SKILL.md` declares compatibility metadata. Runtime-specific behavior uses explicit context,
not the directory in which a skill happened to be installed.

The autonomous-run verifier uses `sandbox-exec` on macOS, Bubblewrap on Linux, and a classic
AppContainer launcher on Windows. Windows support remains subject to the native file, network,
cleanup, and lifecycle evidence gate; the file, network, and cleanup boundary passed on
`3b44ae4`, while the complete native lifecycle and aggregate are separate release checks. An
unavailable or incomplete boundary returns 126.
Concurrent local controllers also reserve conservative path prefixes
and optional manifest resource keys under a repository coordination lock before execution begins.

## Verification and CI

The repository's strict conformance suite validates the 17-agent contract, registry schema,
selector groups, Python-only launchers and hooks, canonical instructions, Unicode paths, CRLF
foreign config, idempotence, and uninstall ownership:

```bash
python3 scripts/test-agent-conformance.py --strict
python3 compatibility/test_registry.py
python3 scripts/test-first-verified-loop-contracts.py --fvl02
python3 scripts/test-first-verified-loop-contracts.py --fvl03
python3 scripts/test-first-verified-loop-contracts.py --fvl04
python3 scripts/test-first-verified-loop-contracts.py --fvl05
python3 scripts/test-first-verified-loop-contracts.py --fvl06
python3 scripts/test-first-verified-loop-contracts.py --fvl07
python3 scripts/test-first-verified-loop-contracts.py --fvl08
python3 scripts/test-evaluate.py
python3 scripts/test-statusline.py
```

CI runs those checks and the fake-client evaluation harness natively on Ubuntu, macOS, and Windows.
The fixture harness proves runner behavior, not Claude or Codex behavior. Existing POSIX-only
guardrail tests remain a separate Ubuntu job; they do not stand in for Windows runtime evidence.
The FVL-08 reporter reruns the native release subset from a clean checkout, writes hashed-output
receipts, and aggregates only three reports with one matching commit and Git tree.
