# Loops and earned autonomy

This page is the short map. It shows how research, planning, checked work and learning fit together,
and how an agent earns the right to work with less supervision. Each part links to its full guide.

![Three loops. Think: question, research, plan, second review, you approve. Work: do, check, fix, check again. Learn: a mistake becomes a new rule or check.](assets/agentsmith-loops.svg)

## The three loops

| Loop | What happens | What ends it | Guide |
|---|---|---|---|
| Think | Question, research with primary sources, plan, second review | You approve the plan. An agent never approves its own | [Development pipeline](28-development-pipeline.md), [Wayfinding](20-wayfinding-spec-flow.md) |
| Work | Do the task, run the checks, fix, run them again | The checks pass, or the attempt limit is reached and the agent asks you | [Your first loop](06-your-first-loop.md), [What counts as evidence](03-verify-means-evidence.md) |
| Learn | A mistake becomes a record, then a new rule or check | You approve the change | `agentsmith new-feedback`, [What's built in](12-whats-built-in.md) |

A small, clear task can start in the work loop. When two or more open decisions depend on each
other, start in the think loop.

## What runs by itself, and what does not

- **The research and planning skills are optional.** Add them with `--with-skills`. They start when
  you ask for them or when the agent sees that the task fits.
- **The order of the planning steps can be checked by a command.** `check-specs` fails when an
  accepted plan has no research, no second review or no approval. It needs the autonomous-run files.
- **`agentsmith verify` runs the checks that you configured.** It cannot check what nobody wrote down.
- **Nothing merges or publishes by itself.** A person does that.

## Earned autonomy

![Four steps to more autonomy: you watch, it only reports, small safe actions, it works alone. After a surprise it goes back to step one.](assets/agentsmith-autonomy.svg)

| Step | The agent may | Move up when |
|---|---|---|
| 1. You watch | Do one task at a time, and you look at each result | About ten results in a row were right |
| 2. It only reports | Say what it would do, and change nothing | About two weeks of reports with less than 20% noise |
| 3. Small, safe actions | Do narrow actions that are easy to undo, each one behind a separate checker | The small actions keep going well |
| 4. It works alone | Work inside a fixed scope, and ask you when it is stuck | |

Before step 4, have a budget limit, a stop switch that you have tested once, a separate checker, and
a list of things the agent never touches, such as secrets, payments and access rights. After a
surprise, go back to step 1 on the same day.

These steps are guidance. No command promotes an agent, so the decision stays with you. The full
rules are in [Operating modes](05-operating-modes.md). For software, `agentsmith factory readiness`
shows whether a repository is ready for wider autonomy: [Factory readiness](31-factory-readiness.md).
Checked runs without supervision work for software with Claude Code and Codex, and need an install
from source: [Autonomous runs](21-autonomous-runs.md).
