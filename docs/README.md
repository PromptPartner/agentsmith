# AgentSmith documentation

AgentSmith gives an AI agent rules for your project, a profile for the kind of work (code, data, documents, research, design, marketing, operations or security), and a checkable path from a task to evidence and a handoff. **State: December 2026** — the default **lean** rules are tuned for Claude Opus 5.6 and GPT-6.3; see [rule tiers](33-rule-tiers.md). Start with the route that matches what you want to do.

| I want to… | Start here |
|---|---|
| Try the full loop in a disposable project | [Your first hour](02-your-first-hour.md), then the [First Verified Loop proof](demos/first-verified-loop/README.md) |
| Install it in a real project | [Install and configure](../INSTALL.md), then [pick a profile](07-how-to-pick-a-profile.md) |
| Understand what “verified” means | [Verification and evidence](03-verify-means-evidence.md) |
| Choose lean or guided rules for your model | [Rule tiers](33-rule-tiers.md) |
| Check an agent's actual support | [Compatibility contract](22-compatibility-contract.md) and [registry](../config/agents.json) |
| Run longer work safely | [Autonomous runs](21-autonomous-runs.md) (parallel [work graphs](24-parallel-work-graphs.md) are frozen) |
| Fix a problem | [Troubleshooting](17-troubleshooting.md) |

## How the loop works

![Flow from project rules and profile through bounded agent work, automated checks and real-path exercise, evidence, and handoff/resume.](../site/assets/agentsmith-flow.svg)

1. **Project rules and profile:** the agreement describes boundaries; the profile says what “done” means.
2. **Bounded agent work:** the agent takes one clear task and makes an inspectable change.
3. **Checks and real path:** automated checks test deterministic behavior; a real invocation checks the path a person would use.
4. **Evidence:** the result is recorded so a completion claim can be checked.
5. **Handoff and resume:** the next session can validate saved state and continue.

The [First Verified Loop](06-your-first-loop.md) walks through this sequence. The [public evidence bundle](demos/first-verified-loop/README.md) shows one concrete run and its limits.

## Full guide

| Topic | Pages |
|---|---|
| Foundations | [Harness philosophy](01-harness-philosophy.md) · [Rule tiers](33-rule-tiers.md) · [Why rules get ignored](04-why-your-agent-ignored-the-rule.md) · [Operating modes](05-operating-modes.md) |
| Adapt the system | [Choose a profile](07-how-to-pick-a-profile.md) · [Add a profile](08-how-to-add-a-profile.md) · [Adapt it to your team](09-adapting-it-to-your-team.md) · [Best practices](10-best-practices.md) |
| Build and operate | [Designing UIs](11-designing-uis.md) · [What's built in](12-whats-built-in.md) · [Platforms](13-platforms-and-tools.md) · [Project tracker](14-project-tracker-guide.md) · [Wayfinding specs](20-wayfinding-spec-flow.md) · [Development pipeline](28-development-pipeline.md) · [Updating installs](23-updating-existing-installations.md) |
| Trust and reference | [Safety](15-safety-model.md) · [Securing what you build](16-securing-what-you-build.md) · [Influences](18-influences.md) · [Glossary](19-glossary.md) · [Parallel work graph security](24-parallel-work-graphs-security.md) · [Offline native-client qualification](25-native-qualification.md) |

Product templates, demos, and the [spec format](specs/README.md) remain public. Your project research and specs belong in its `docs/research/` and `docs/specs/`, committed where that work is authorized to live.

- [Loops and earned autonomy](39-loops-and-autonomy.md) — the short map: think, work and learn, and the four steps to less supervision.

- [Optional capability effects](local-capabilities.md) — selection and lifecycle records.

- [Local project memory](project-memory.md) — manual recall and optional startup references.

- [Data checks](35-data-checks.md) — experimental: row counts, sums, control totals, keys, schema and one traced record as verify phases, and checks for finished workbooks, documents and presentations.

- [Personal assistants](37-personal-assistants.md) — experimental: rules, skills, MCP servers and the guard for OpenClaw and Hermes.

- [Configuration audit](27-config-audit.md) — selected local checks, completeness and explicit CI gates.

- [Artifact audit](34-artifact-audit.md) — experimental: check a skill, plugin, MCP configuration or pack before you install it.

- [Pack format](38-pack-format.md) — the promise for `agentsmith-pack.toml` schema 1: every key and limit, a complete example, and how packs are installed, removed and locked.

- [Plugin export](36-plugin-export.md) — experimental: write a pack as an Agent Plugins folder, and what such a plugin cannot carry.

- [Risk map](29-risk-map.md) — the tier of a change from a committed path policy and a fixed floor (always human; dependency files at least C).

- [CI watch](30-ci-watch.md) — one end state for a commit's CI, read-only, from the runs for its exact SHA.

- [Factory readiness](31-factory-readiness.md) — readiness checks, the six numbers, the rework and review numbers and the sweep (stalled, waiting and over-cap runs), derived and read-only; untrusted issue intake with your verdict.

- [Inbox](31-inbox.md) — everything that waits on the operator, derived on every call; local issue claims.

- [Review lenses](32-review-lenses.md) — report-only specialist reviews: triggers, depth, briefs and the trial record (frozen since December 2026).
- [Several agents on one machine](40-several-agents-one-machine.md) — house rules for parallel agents, dangerous tests that refuse to run on your own machine, and a reviewer that breaks the change on purpose.
- [Cross-check](41-cross-check.md) — let the other vendor's AI read a commit and give a verdict; what is sent, and what it can and cannot do.
