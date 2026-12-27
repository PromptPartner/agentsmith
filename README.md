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

# AgentSmith — the open-source agent harness for Claude Code, Codex and more

**AI does the work. AgentSmith makes it work like a good employee.**

**Proof before done.**

**Your AI says “done”. How do you know?**

Claude Code and Codex have the wrong names: they can do much more than code. They work through spreadsheets, write offers, do research, prepare campaigns and build software. They are fast, and they sound sure. But the missing rows, the wrong source and the broken page are still yours to find, often after you have sent the file.

AgentSmith makes the AI show its work. It gives the agent your rules, says what “done” means for each kind of work, and keeps the proof. You give it bigger work, and you see what was checked before you put your name on it.

## Why a great model is not enough

The best new employee in the world still does not know your company on day one. A smarter model does not change that. It does not know your price rules, or which mistake costs you a customer, or what you are ready to sign.

|  | The AI agent alone | With AgentSmith |
|---|---|---|
| Your rules | It knows what you remember to tell it | Written down once, loaded in each session |
| “Done” | The agent decides | You decide, for each kind of work |
| Proof | You have its word | You see what was checked, and what was not |
| A mistake | It can come back next week | It becomes a new rule or check that you approve |
| Risky actions | Depends on the settings of the tool | It must stop and ask. An optional guard blocks destructive Git commands and reads of secret files |

For a small, clear task you may not need this, and [our own test](compatibility/evaluations/head-to-head/2026-12-02-results.md) says so. AgentSmith is for work where a mistake costs you something.

## How it works

1. **You say what you need,** in normal words.
2. **The AI gets your rules** and learns what “done” means for this kind of work.
3. **It does the work and checks it.** Are rows missing? Is the source real? Does the software really run?
4. **You get the result with the proof:** what was checked, and what was not.

For software it can go further: one agent builds, a second one checks, and a person decides at the end.

![AgentSmith in four steps: you say what you need, the AI gets your rules, it works and checks, you get the result with proof. Mistakes become new rules or checks that a person approves.](docs/assets/agentsmith-explainer.svg)

## Three loops: think, work, learn

A good employee does not start typing at once, and does not stop at the first draft. AgentSmith gives the AI the same habit:

1. **Think.** The AI researches with real sources and writes a plan. A second reviewer looks at it, and you approve it.
2. **Work.** It does the work, checks it, fixes it and checks again. After too many failed tries it must stop and ask you.
3. **Learn.** A mistake becomes a new rule or check. You approve it, and the next task starts better.

![Three loops. Think: question, research, plan, second review, you approve. Work: do, check, fix, check again. Learn: a mistake becomes a new rule or check.](docs/assets/agentsmith-loops.svg)

A small task can go directly to “Work”. The skills for research and planning are optional: add them with `--with-skills`. More: [loops and earned autonomy](docs/39-loops-and-autonomy.md).

## Autonomy is earned, not switched on

You would not give a new employee the keys on day one. The same is true for an AI. It starts with you watching, then it only reports, then it does small and safe actions, and only then it works alone inside clear limits. After a surprise it goes back to step one, the same day.

![Four steps to more autonomy: you watch, it only reports, small safe actions, it works alone. After a surprise it goes back to step one.](docs/assets/agentsmith-autonomy.svg)

This is a guide, and you decide each step. Unattended runs exist for software today, with a budget, a stop switch and a separate checker. A person merges the result.

## What you can hand over

| Work | For example | Before it is “done” |
|---|---|---|
| Data and spreadsheets | Clean a list, build a monthly report | No rows lost, totals match, one record followed from start to end |
| Documents and offers | Proposals, reports, manuals | Facts match the sources, links work, the finished file was opened |
| Research | Markets, competitors, due diligence | Each important claim has a source that says it |
| Marketing | Campaigns, newsletters, web pages | Facts and audience checked, a person approves the sending |
| Office work | Sorting, planning, summaries | Nothing left out, right place, approval where needed |
| Design | Slides, diagrams, images | Looked at as a finished file, fits the brand |
| Software and IT | Features, fixes, servers | Tests pass and the real thing was run |
| Security reviews | Systems and access rights | Findings reproduced, fixes tested again |

Some of these checks are commands that run by themselves. Others are review steps for the agent and for you. The [work profiles](#work-profiles) show the details.

## It learns from mistakes, with you in control

When something goes wrong, `agentsmith new-feedback` starts a record with five steps: what happened, why it was possible, the smallest fix, where the fix lives, and how you know that it works. The best fix is a check, because an agent cannot forget a check. This is not an AI that rewrites itself: a person approves each change.

PromptPartner has used its own version of this harness for more than 12 months and improves it every month. The public repository started in July 2026.

## Which agents it works with

| Agent | What you get today |
|---|---|
| Claude Code, Codex | All features. The test records with the real programs are [public](compatibility/evaluations) |
| 16 more, such as Cursor, GitHub Copilot and Gemini CLI | The rules in the place each tool reads them. Not yet tested with the real programs |
| OpenClaw, Hermes | Experimental: rules, skills and a guard that blocks dangerous actions, in one workspace. [What works today](docs/37-personal-assistants.md) |

## Questions people ask

### Are Claude Code and Codex not good enough alone?

For a small, clear task they often are. We tested five small coding tasks, and both models did about as well without AgentSmith. We [published that](compatibility/evaluations/head-to-head/2026-12-02-results.md). But a strong model still does not know your rules, and when it says “done” you only have its word. AgentSmith gives you the rules, the checks and the proof around it.

### Will the next model make this unnecessary?

It will make some rules unnecessary, and we remove those. For Opus 5.5 and GPT-6.2 we cut the default rules to about 100 lines, [after a test](compatibility/evaluations/head-to-head/2026-12-03-tiers-results.md). What stays is what no model can know: how you work, what “done” means for you, and what needs your approval.

### Is Claude Code not already an agent harness?

Yes. Claude Code and Codex are harnesses: they give a model tools, files and a place to work. AgentSmith is the layer on top. It adds your rules, your checks and the proof, and it keeps them when you change the tool or the model.

### Why does an AI say “done” when it is not?

A language model writes text that fits. “All tests pass” is easy to write, also when no test was run. So AgentSmith does not rely on the word of the agent. `agentsmith verify` runs your checks as real commands and saves the result.

### Can I write a CLAUDE.md or AGENTS.md file myself?

You can, and it is a good start. AgentSmith writes these files for you and adds what a text file cannot do: checks that run, a receipt for each result, and a fixed way to turn a mistake into a new check.

### I do not write code. Is this for me?

Yes. There are work profiles for data, documents, research, marketing, operations and design. For setup you open a terminal once, or you ask your AI agent to do it. Software has the most automatic checks today. In other work, more of the checks are review steps for the agent and for you.

### Does it give better results, and does it cost more?

We have not proven better results, and we say so. In our coding test Claude passed 29 of 30 tasks with the full rules and 27 of 30 without, which is too close to call. Codex passed all of them both ways. The full rules also used more: 54% more cost with Claude and 75% more tokens with Codex. The lean rules, now the default, used [19% and 7% less than the full rules](compatibility/evaluations/head-to-head/2026-12-03-tiers-results.md).

### What is the catch?

It takes some setup time, and the rules and checks use some extra tokens. AgentSmith itself is free, MIT licensed and runs on your computer, without an account. You pay for your AI tool as before, and it handles your data as before. Setup shows the plan before it writes anything, and you can [uninstall it](INSTALL.md). PromptPartner built it for its own work and still uses its own version.

## What is in the current version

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
