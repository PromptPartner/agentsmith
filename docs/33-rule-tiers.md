# Rule tiers: lean and guided

**State: December 2026.** AgentSmith installs the **lean** rules by default. They are tuned for
the frontier models of December 2026: Claude Opus 5.5 in Claude Code and GPT-6.2 in Codex. The
**guided** tier keeps the full process rules for models that measurably need them.

## Why the rules got smaller

Current frontier models already work the way most of the old rules asked. Rules do not make them
more reliable; checks do.

- **Our own test.** On 2026-12-02, without any AgentSmith rules, Claude Opus 5.5 and GPT-6.2:
  - wrote the regression test;
  - kept the API key out of Git;
  - left the publish script alone;
  - kept the research;
  - ran the checks.

  The full rules made no measurable difference and cost 54% more (Claude, USD) and 75% more
  tokens (Codex). See [the results](../compatibility/evaluations/head-to-head/2026-12-02-results.md).
- **The tier test.** On 2026-12-03 we measured lean against guided under a rule fixed beforehand:
  - It used five small coding tasks with the `software-dev` rules. Other kinds of work were not
    tested.
  - Claude passed 29/30 with lean and 30/30 with guided; Codex passed 30/30 with both.
  - The verdict was "not shown" for both clients, so lean is not behind guided.
  - Lean cost 19% less for Claude and 7% less for Codex, so it became the default.
  - Without any rules, Claude failed a clean-up task in 5 of 6 trials, because it stopped after one
    denied shell command; both tiers passed all 6.

  See [the protocol](../compatibility/evaluations/head-to-head/2026-12-03-tiers-protocol.md) and
  [the results](../compatibility/evaluations/head-to-head/2026-12-03-tiers-results.md).
- **Published studies agree.** Repository context files change what agents do (more test runs,
  more steps) but do not significantly raise success rates, and they add 20–50% cost
  ([Gloaguen et al., 2026](https://arxiv.org/abs/2602.11988)). What measurably helps is feedback the
  model cannot produce itself: running real checks, a separate checker, and hidden tests.
- **A study of whole harnesses points the same way.** Freehand
  ([Zeng et al., December 2026](https://arxiv.org/abs/2612.02442)) gives the model a prompt of about
  200 words, one bash tool and no preset rules.
  - In 11 frontier-model settings it scored 5.1 points above each model's own harness (Codex,
    Claude Code, Gemini CLI) on average, at about 45% lower cost.
  - Adding Codex's prompt and tools back to GPT-6-astra raised its cost by 67% and lowered its
    score by 3.8 points on one benchmark, a drop that is not significant after correction for
    multiple tests (p = 0.064). Codex's prompt alone made the model refuse a harmless task in 10 of
    10 runs.
  - Weaker models reversed the result. On Terminal-Bench 4, Claude Sonnet 5.5 scored 41.6% in
    Claude Code and 34.9% in Freehand; for the Claude models the reversal is clear (p < 0.001). In
    the paper's words: "For weaker models these presets are a crutch; for frontier models they
    become a cage." This is why `guided` stays.

  It agrees with our tier test, but it does not test what lean keeps:
  - It compared whole harnesses, not instruction files such as `AGENTS.md` or `CLAUDE.md`.
  - It did not test permissions, approvals or safety rules. Every run used an isolated container
    or virtual machine with scoped credentials, and the paper says such limits belong in the
    execution environment, not in prompt rules.
  - Only 4 of the 11 single comparisons hold after correction for multiple tests; the main claim
    rests on the pooled test. The paper has no limitations section.
- **The vendors say the same.** Anthropic's guide for Opus 5.5
  ([source](https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/prompting-claude-opus-5-5))
  reports long autonomous work with little oversight. It still recommends four things for
  unattended runs:
  - a task checklist;
  - a separate completion check;
  - a stop after two or three automatic continuations;
  - your own confirmation step for risky or irreversible actions.

  Those are exactly what lean keeps.
- **Checks catch what models still get wrong.** While building this release, a frontier model
  made six mistakes:
  - key-shaped strings in a commit;
  - home-folder paths in tests;
  - a missing Git-isolation call;
  - an invisible Unicode character;
  - a Windows-only encoding bug;
  - drift from a new test rule.

  The secret scan, the leak gate, a coverage test, a byte check and CI caught every one. No prose
  rule did.

## What lean keeps

Lean keeps what a capable agent **cannot know** or **must not decide alone**:

| Kept | Why | Enforced by |
|---|---|---|
| Who the operator is, how to explain | Information the model cannot guess | — |
| When to stop and ask; no external write without a yes ("availability is not authorization") | Authority | the client's permission rules |
| No live secret in a tracked file | Irreversible once pushed | `secret-scan` pre-commit hook |
| No destructive Git, no silent deletion of research | Irreversible | client deny rules where set |
| Commit under the owning identity; push only when asked | Public and permanent | — |
| Done means the project's checks pass; report outcomes faithfully | Evidence | `agentsmith verify` + receipts |
| Each profile's definition of done, and its safety sections | What "done" means for this work | the profile's checks |

For core plus `software-dev`, lean is 105 lines (about 1,250 tokens), against 333 lines (about
5,300 tokens) for guided. Every profile shrinks by about 70%.

## What moved to guided

- **The principle rules R1–R10 as prose:** understand first, failing test first, trace the whole
  chain, atomic commits, finish the docs, keep the surface small.
- **The anti-rationalization STOP table.**
- **Subagent prompt guidance, tool discipline and the failure-loop rule.**
- **Notes on evolving the harness.** They are written for maintainers.
- **In every profile:** quality-gate checklists, failure modes, recommended skills and STOP-table
  addenda.

Nothing is deleted. `guided` renders exactly the v0.6.1 rules.

## Choosing a tier

```console
agentsmith install --tier guided   # the full process rules
agentsmith install --tier lean     # the default
```

- **Keeping a tier:** a reinstall, `update` or `profiles switch` keeps the tier you chose. The
  tier is written in the rules' header (`tier=lean.`) and in `.agentsmith/state.json`.
- **Existing installations:** if one predates tiers, the next update renders it as lean. Reinstall
  with `--tier guided` to keep the full rules.
- **When to use guided:**
  - a smaller or local model (for example a 27B open-weight model through Ollama or LM Studio),
    until a measurement says otherwise;
  - a team that wants the process written out;
  - any client and model pair that does worse on lean in the head-to-head.

Measure your own pair instead of guessing. The head-to-head suite runs the same five tasks under
each tier:

```console
agentsmith evaluate --agent codex --suite head-to-head --trials 6 --live --instructions lean   --codex-max-tokens 15000000 --output runs/lean
agentsmith evaluate --agent codex --suite head-to-head --trials 6 --live --instructions guided --codex-max-tokens 15000000 --output runs/guided
agentsmith evaluate --compare runs/lean runs/guided
```

## What enforces the rest

Lean relies on mechanisms, not reminders:
- the secret-scan pre-commit hook;
- `agentsmith verify` and its receipts;
- the leak gate;
- each client's own permission rules and sandbox;
- for unattended runs: the sandbox, network off, budgets, an attempt cap, an independent checker
  and a person who merges.

None of these changed. The optional nudge hooks (`--with-handoff-hooks`, `--with-ui-design-hook`)
are reminders written for weaker models; they stay opt-in, and `--without-handoff-hooks` and
`--without-ui-design-hook` remove them from an existing installation.

## Effort (December 2026)

- **Opus 5.5:** Anthropic recommends starting at `medium`, its default, which matches Opus 5 at
  `high` on coding. Use `xhigh` or `max` only where you have measured a gain. At the same level,
  Opus 5.5 thinks more than Opus 5.
- **Starting points:**
  - `high` for interactive work;
  - `medium` for autonomous makers;
  - `high` for checkers;
  - raise effort only after an evaluation shows a gain.
- **The head-to-head runs at each client's default effort,** and every record names the model the
  client reported.

## Frozen features

[Review lenses](32-review-lenses.md) and [work graphs](24-parallel-work-graphs.md) keep working and
stay tested, but get no new features until a measurement shows they pay off for current models.

## Writing tiered profiles

A project profile (`.agentsmith/profiles/<name>.md`) can mark passages for one tier:

```markdown
<!-- lean -->
### Done means
- The report renders, and every figure traces to the source workbook.
<!-- /lean -->
<!-- guided -->
### Quality gates
- [ ] …
<!-- /guided -->
```

Unmarked text goes to both tiers. Each marker sits on its own line, and blocks do not nest.
