<div align="center">
  <img src="site/assets/promptpartner-mark-amber.svg" width="72" height="72" alt="PromptPartner mark">
  <p>
    <a href="https://github.com/PromptPartner/agentsmith/actions/workflows/verify.yml"><img alt="Verification" src="https://github.com/PromptPartner/agentsmith/actions/workflows/verify.yml/badge.svg?branch=master"></a>
    <a href="https://github.com/PromptPartner/agentsmith/releases/latest"><img alt="Latest release" src="https://img.shields.io/github/v/release/PromptPartner/agentsmith"></a>
    <a href="LICENSE"><img alt="MIT license" src="https://img.shields.io/badge/license-MIT-14213D.svg"></a>
  </p>
  <p>
    <strong>English</strong> · <a href="README.de.md">Deutsch</a> · <a href="README.es.md">Español</a> · <a href="README.fr.md">Français</a> · <a href="README.zh-CN.md">简体中文</a>
  </p>
</div>

# AgentSmith — the open-source agent harness

**Proof before done.**

Turn agent work into results you can check: code, data, documents, research, design, marketing,
operations and security. A work profile sets what “done” means for each kind.

> **State: December 2026.** Tuned for **Claude Opus 5.6** in Claude Code and **GPT-6.3** in Codex.
> The default **lean** rules hold only what a frontier model cannot know or must not decide alone;
> your project's checks enforce the rest. [What changed and why](docs/33-rule-tiers.md).
>
> **Why:** current frontier models already work the way most process rules asked. In a test fixed
> before the run, with Claude Opus 5.5 and GPT-6.2, on five small coding tasks, the lean rules were not behind the full rules (Claude
> 29/30 against 30/30, Codex 30/30 against 30/30) and cost 19% and 7% less. Older or smaller
> models keep the full rules with `--tier guided`. [Results](compatibility/evaluations/head-to-head/2026-12-03-tiers-results.md).

Your agent can do the work. AgentSmith makes it prove the result. It runs your project's own
checks, records a receipt for each result, and in unattended runs keeps a separate checker between
"the agent says done" and "done". It also measures, with and without your rules, what those rules
actually change.

- **Lean rules for frontier models.** About 100 lines: who you are, when to stop and ask,
  secrets, destructive Git, identity, and what "done" means for your kind of work. Process rules
  that current models already follow are gone.
- **Checks, not reminders.** `agentsmith verify` runs the checks in `.harness/verify.conf` and
  writes a receipt; an optional pre-commit hook blocks secret-shaped commits.
- **Measured, not assumed.** The head-to-head evaluation runs the same tasks with lean, guided or
  no rules and judges them by a rule fixed beforehand. So far the tasks are coding tasks. We
  publish our results, including "not shown".
- **A supervised software factory.** It takes one approved spec to a checked change: one agent builds it,
  your checks run, and a separate checker reviews the evidence. Runs have a sandbox, no network, budgets
  and an attempt cap, and a person merges. This part works with Claude Code and Codex, and needs an
  install from source; the standalone app does not run it yet.
- **Checks for data and office files.** `agentsmith check` finds missing rows, wrong totals and broken keys
  in data files, errors in Excel workbooks, and leftovers such as comments and placeholder text in Word and
  PowerPoint files. It is experimental.
- **OpenClaw and Hermes, experimental.** AgentSmith installs its rules, skills and tool-call guard in one
  assistant workspace. It does not run checked work there yet. [What works today](docs/37-personal-assistants.md).
- **Guided tier for other models.** `--tier guided` adds the full process rules for smaller or
  local models that measurably need them.

![AgentSmith, state December 2026: lean rules and your project's checks around Claude Code or Codex; understand and bound the task, verify and keep proof, then continue and improve.](docs/assets/agentsmith-explainer.svg)

**Try the difference on one task.** [Run the disposable demo](docs/02-your-first-hour.md):
reproduce a failure, make a bounded fix, and inspect the proof. Or
[inspect the existing evidence bundle](docs/demos/first-verified-loop/README.md), including
the failing test, verification, real-path output, receipt, and handoff/resume.

Once your checks are trustworthy, explore [finite maker/checker runs](docs/21-autonomous-runs.md)
with approved scope and explicit limits.

## Set up AgentSmith

Choose one route. Both use the same guided setup and produce the same project files.

### 1. Manual setup

1. Download the standalone build for macOS, Windows, or Linux from the [latest release](https://github.com/PromptPartner/agentsmith/releases/latest). The macOS and Windows builds are currently unsigned, so your operating system may ask you to confirm before running them.
2. Open a terminal and run `agentsmith`.
3. Answer the guided questions. AgentSmith shows the exact plan before it writes anything.

The wizard can configure an existing project or create an empty folder and initialize Git for a new one. The standalone app includes its runtime; Python is not required.

### 2. Ask your agent

Paste this into Claude Code, Codex, or another supported agent:

```text
Install AgentSmith for this project. Follow the official agent guide at
https://github.com/PromptPartner/agentsmith/blob/master/AGENT-INSTALL.md
Inspect the project first, explain your profile recommendation in plain language,
show me the exact installation plan, and ask once before applying it.
```

The agent inspects the repository without running project code, recommends a profile from evidence, previews the managed files, installs AgentSmith, and runs the doctor check.

> Building AgentSmith from source is for contributors and advanced automation. See the [installation reference](INSTALL.md).

## New project or existing project?

| Starting point | What AgentSmith does | What it does not do |
|---|---|---|
| Existing project | Inspects the files, recommends a profile, preserves foreign content, and adds managed rules and verification scaffolding. | It does not execute the project during inspection or replace existing project configuration. |
| New project | Creates or validates an empty folder, initializes Git, and adds AgentSmith. | It does not choose or generate an application framework. Your agent can build the application after setup. |

Project setup is the default because the rules travel with the repository and can be reviewed by collaborators. A user-wide core for every project is available under **Advanced options**. A layered setup combines that user-wide core with a small project-specific profile. See [project, user-wide, and layered setups](INSTALL.md#where-the-rules-live).

## Work profiles

A profile tells the agent what “done” means for the work at hand. The wizard recommends one profile and shows the file evidence behind its choice. You can accept it or view the full list.

| Profile | Use it for | Main proof |
|---|---|---|
| `software-dev` | Features, fixes, refactors, apps, libraries, and product UI | Build, checks, tests, security pass, real invocation |
| `devops-setup` | Installers, CI, containers, configuration, and deployments | Dry run, idempotence, rollback, real deployment path |
| `marketing-outreach` | Campaigns, email, newsletters, landing copy, and CRM work | Audience and factual review, links, rendering, send approval |
| `document-creation` | Reports, proposals, specifications, manuals, and wikis | Source accuracy, structure, links, rendered file review |
| `data-crunching` | Data cleaning, analysis, SQL, metrics, and ETL | Reproducibility, totals, edge cases, output inspection |
| `general-admin` | Triage, scheduling, organization, summaries, and routine operations | Completeness, faithful output, destination and approval checks |
| `deep-research` | Due diligence, market research, and cited investigations | Source quality, claim coverage, citations, synthesis review |
| `creative-design` | Diagrams, decks, brand assets, images, and video | Brief, visual and export review, accessibility, brand consistency |
| `security-audit` | Threat models, security reviews, penetration tests, and IAM audits | Reproduction, severity evidence, remediation, retest |

`autonomous-loops` is an advanced modifier for scheduled or unattended work. Combine it with the main work profile; do not use it by itself. The [profile guide](docs/07-how-to-pick-a-profile.md) explains close calls, switching, and stacking.

## What gets installed

- `AGENTS.md` is the canonical project agreement, in the lean tier unless you choose `--tier guided`. Claude Code also receives a generated `CLAUDE.md` that imports it, so there is one rulebook.
- `.harness/verify.conf` defines the real checks for this project.
- `.agentsmith/state.json` records only AgentSmith-owned settings so updates and removal preserve foreign content.
- Optional skills, MCP servers, and hooks are available in the collapsed advanced step.
- `--with-guard` adds a tool-call guard that blocks destructive Git, writes outside the project and secret reads before they run. It is off by default and is a tripwire, not a sandbox. See [the tool-call guard](hooks/README.md#tool-call-guard).

The cautious permission mode is the default. AgentSmith never treats a connected external service as permission to write to it.

## See the proof

The [First Verified Loop](docs/demos/first-verified-loop/README.md) records a failing test before the fix, passing verification afterward, a real command invocation, a receipt, and a resumable handoff. The [support registry](config/agents.json) separates instruction support from tested native behavior.

## Documentation and community

- [Installation reference](INSTALL.md)
- [Documentation map](docs/README.md)
- [How verification becomes evidence](docs/03-verify-means-evidence.md)
- [Agent compatibility](docs/22-compatibility-contract.md)
- [Contributing](CONTRIBUTING.md) and [support](SUPPORT.md)
- [Security policy](SECURITY.md) and [code of conduct](CODE_OF_CONDUCT.md)

MIT licensed. Built by [PromptPartner](https://promptpartner.ai/).

Optional integrations disclose their effects before installation. See [capability selection](docs/local-capabilities.md).

Recall local notes with `agentsmith memory search "topic"` or `agentsmith memory read docs/research/note.md`. Optional `--with-memory-startup` adds reference-only startup suggestions; see [project memory](docs/project-memory.md). Orca delivery requires host observation.

Two commands are experimental, so their options and reports may still change. `agentsmith audit skill|plugin|mcp|pack PATH` reads a skill, plugin, MCP configuration or pack before you install it and exits 1 on a gating finding; see [artifact audit](docs/34-artifact-audit.md). `agentsmith check` runs one check as a verify phase: row counts, sums, schema, keys or one traced record in data files, errors and stale totals in a workbook (`xlsx`), or leftovers such as tracked changes, comments and placeholder text in a finished document or presentation (`docx`, `pptx`); see [data checks](docs/35-data-checks.md).

`agentsmith audit-config` provides a read-only advisory report for selected project configuration. `--include-user` adds native user settings; `--fail-on high` adds a CI gate. See [configuration audit](docs/27-config-audit.md) for scope and limits.
