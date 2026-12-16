# Principles & influences

This harness didn't invent its ideas — it earns them from real incidents on a production project,
and it stands on a body of public work by people who thought hard about how to build *with* AI
agents rather than just prompt them. This page credits that work and maps each idea to the part of
the harness it shows up in. If a rule here looks obvious, it's because someone below paid for the
lesson first.

The single closest match to this harness's framing is Google's whitepaper **"The New SDLC With
Vibe Coding — From ad-hoc prompting to Agentic Engineering"** (Addy Osmani, Shubham Saboo &
Sokratis Kartakis, May 2026). Where this page quotes "the model is ~10%, the harness is ~90%" or
"static vs dynamic context," that's their framing — the rules in `core/` are our earned application
of it.

## At a glance — harness principle → who said it first

| Harness principle | Strongest source |
|---|---|
| **Agent = Model + Harness** — most failures are *configuration* failures | Google, *The New SDLC With Vibe Coding* (Osmani/Saboo/Kartakis, 2026); reinforced by Karpathy |
| **Static vs dynamic context** — keep the always-loaded file lean | Google *New SDLC* whitepaper; Anthropic, *Effective context engineering*; 12-Factor Agents |
| **Hand off before the window fills** — recall degrades as tokens grow | Anthropic ("context rot"); Dex Horthy, 12-Factor Agents ("the dumb zone"); Karpathy (LLM-as-OS) |
| **Prove it** — evidence before assertion, failing test first | Kent Beck (TDD); Addy Osmani (the "70% problem"); Chip Huyen (evals) |
| **Understand before you change** | G.K. Chesterton — Chesterton's Fence, 1929 |
| **Fix the system, not the symptom** — regression-gate every rule change | *Self-Harness* (Shanghai AI Lab, 2026); Google whitepaper's "quality flywheel" / "factory model" |
| **No secrets, ever** — enforced by a deterministic hook | Google whitepaper (the canonical commit-blocking hook example); Simon Willison (prompt injection) |
| **Write rules the way you'd write code** — the no-op test, single source of truth, leading words | Matt Pocock, *writing-for-agents* |
| **Preserve a shared architectural language** — concepts, boundaries, invariants, ownership, rationale | Armin Ronacher, *The Tower Keeps Rising*; OpenAI's Codex harness is complementary implementation evidence |

## The people and the work

**Andrej Karpathy** — coined "Software 2.0" and "vibe coding," and popularized **context
engineering** over prompt engineering: *"the delicate art and science of filling the context window
with just the right information for the next step."* His **LLM-as-OS** framing (context window = a
scarce memory budget) and the **"autonomy slider"** (keep a human in the loop; dial autonomy up and
down rather than chase full autonomy) sit underneath this harness's conductor/orchestrator modes and
its hand-off-early discipline.
→ [Software Is Changing (Again)](https://www.latent.space/p/s3) · [the context-engineering post](https://x.com/karpathy/status/1937902205765607626)

**Addy Osmani** (Director, Google Cloud AI Developer Experience) — the **"70% Problem"**: *"AI gets
you 70% of the way to a working solution, but that last 30% is where things get tricky."* That last
30% — edge cases, security, maintainability — is exactly what `prove-it` and end-to-end verification
exist to close. He also draws the line we build on: AI-assisted engineering is *not* the same as vibe
coding — it has structure, verification, and accountability. Lead author of the *New SDLC* whitepaper
below.
→ [The 70% problem](https://addyo.substack.com/p/the-70-problem-hard-truths-about) · [Beyond Vibe Coding](https://beyond.addy.ie/)

**Google — *The New SDLC With Vibe Coding*** (Osmani, Saboo & Kartakis, May 2026) — the source of the
harness's spine: **"Agent = Model + Harness"** (the model is one input; the prompts, tools, context
policies, hooks, sub-agents, and observability are the harness), the **~10% model / ~90% harness**
split, **static vs dynamic context** as a first-class architectural decision (it even names the three
rule files we assemble — `CLAUDE.md`, `AGENTS.md`, `GEMINI.md`), the **"quality flywheel"** and
**"factory model"** ("the developer's primary output is not code — it's the system that produces
code"), and the canonical **no-secrets hook** ("blocking a commit if the agent tries to push a
hard-coded password").
→ [whitepaper](https://www.kaggle.com/whitepaper-the-new-SDLC-with-vibe-coding) · [author's companion post](https://addyosmani.com/blog/new-sdlc-vibe-coding/)

Osmani's later **Agent Harness Engineering** and **Agentic Code Quality** essays sharpen the
operational consequence: a failure should become a bounded harness improvement, and quality must be
measured through deterministic constraints around the agent rather than code-reading volume alone.
→ [Agent Harness Engineering](https://addyosmani.com/blog/agent-harness-engineering/) · [Agentic Code Quality](https://addyosmani.com/blog/agentic-code-quality/)

**Anthropic** (makers of Claude / Claude Code) — the operating-discipline backbone. *Building
Effective Agents* argues for **the simplest pattern that works** (don't over-scaffold). *Effective
context engineering* names **"context rot"** (recall degrades as the window fills) and prescribes
*"the smallest possible set of high-signal tokens"* — the direct justification for keeping `core/`
lean and handing off early. The CLAUDE.md format and "keep it tight" guidance come from Claude Code
best practices.
→ [Building Effective Agents](https://www.anthropic.com/engineering/building-effective-agents) · [Effective context engineering](https://www.anthropic.com/engineering/effective-context-engineering-for-ai-agents) · [Claude Code best practices](https://code.claude.com/docs/en/best-practices)

Its 2026 long-running-app harness work adds a concrete planner → generator → evaluator architecture,
structured cross-session artifacts, and criteria-based grading; its observed Claude Code research
still defines success through verifiable evidence and retained human judgment.
→ [Harness design for long-running application development](https://www.anthropic.com/engineering/harness-design-long-running-apps) · [Agentic coding and persistent returns to expertise](https://www.anthropic.com/research/claude-code-expertise)

**OpenAI — Codex harness engineering** — demonstrates repository-local knowledge as the system of
record, a short `AGENTS.md` as a progressively disclosed index, and mechanical enforcement of
architectural dependency directions and invariants. Its Agents SDK work adds sandboxed execution
and checkpoint rehydration for durable long-horizon runs.
→ [Harness engineering: leveraging Codex in an agent-first world](https://openai.com/index/harness-engineering/) · [The next evolution of the Agents SDK](https://openai.com/index/the-next-evolution-of-the-agents-sdk/)

**Armin Ronacher — *The Tower Keeps Rising*** — the primary source for the **shared architectural
language** observation: software coordination depends on a common understanding of concepts,
boundaries, invariants, ownership, and why the system has its shape. Agents can keep landing locally
reasonable changes after that common model has collapsed, so passing tests alone do not preserve
architectural legibility. OpenAI's Codex article above is an implementation response to this class
of problem; Ronacher gets primary credit for the observation itself.
→ [The Tower Keeps Rising](https://lucumr.pocoo.org/2026/7/13/the-tower-keeps-rising/)

Karpathy's 2026 **From Vibe Coding to Agentic Engineering** conversation completes the shift from
the 2025 term to the disciplined practice: higher agent leverage does not outsource understanding,
taste, judgment, or the need for verifiable work.
→ [Sequoia AI Ascent conversation](https://www.youtube.com/watch?v=96jN2OCOfLs)

**Dex Horthy — 12-Factor Agents** — *"own your context window," "own your prompts,"* deterministic
code with targeted LLM decisions, and **"the dumb zone"** (recall falls off past roughly 40% context
fill). This is the engineering articulation of the static/dynamic split and why we hand off before
the window is full.
→ [12-Factor Agents](https://github.com/humanlayer/12-factor-agents)

**Simon Willison** — coined **"prompt injection"** (2022) and sharpened the **vibe coding vs vibe
engineering** distinction: the latter means staying *"proudly and confidently accountable for the
software you produce."* That's the harness's security posture (no-secrets, treat untrusted input as
hostile) and its "accountable, not vibes" stance.
→ [prompt injection](https://simonwillison.net/tags/prompt-injection/) · [vibe engineering](https://simonw.substack.com/p/vibe-engineering)

**Kent Beck — Test-Driven Development** — red → green → refactor, *write the failing test first.*
This is `prove-it` in its original form: no failing test demonstrating the bug means no proof, so no
fix ships.
→ [TDD](https://www.martinfowler.com/bliki/TestDrivenDevelopment.html) · [Canon TDD](https://newsletter.kentbeck.com/p/canon-tdd)

**G.K. Chesterton — Chesterton's Fence** (*The Thing*, 1929) — don't take the fence down until you
understand why it was put up. Verbatim our `understand-before-you-change` rule.
→ [the original passage](https://www.chesterton.org/taking-a-fence-down/)

**Self-Harness: Harnesses That Improve Themselves** (Shanghai AI Laboratory, 2026) — the academic
form of `core/60-evolving-the-harness.md`: an agent improves its own harness through a loop of
**find the failure pattern → propose a minimal, targeted edit → accept it only after regression
testing.** Bounded edits, regression-gated. That's exactly "fix the system, not the symptom."
→ [arXiv:2606.09498](https://arxiv.org/abs/2606.09498)

**Chip Huyen — *AI Engineering*** (O'Reilly, 2025) — systematizes context construction, evaluation,
and **LLM-as-judge** for foundation-model apps; a grounding text for the evidence/eval discipline the
harness leans on (the `code-review` + `codex` review gates are this idea in practice).
→ [AI Engineering](https://www.oreilly.com/library/view/ai-engineering/9781098166298/)

**Matt Pocock — *writing-for-agents*, *grill-with-docs*, *wayfinder*, and *research*** (MIT, 2026) — the source
for `writing-rules`, the repository-grilling workflow, and the decision-map concepts in
`wayfinder`. This
harness's entire product is prose an agent reads, and this is the reference for writing it. Its
central idea is the **two loads**: *context load*, what always-loaded material costs the agent's
window every turn, versus *cognitive load*, what it costs the human to remember which document
exists and when to reach for it — *"You are the index. Not a cost to minimise: it is the price of
human agency."* Naming both halves completed what `core/60` only had one side of. Three more travel
with it: a **context pointer** (a skill's `description` and a `CLAUDE.md` line naming a doc are *the
same object*, and the pointer's wording, not its target, decides how reliably the agent reaches
through it); **leading words** (a compact concept already in the model's pretraining, repeated as a
token and never as a sentence, that anchors a region of behaviour in the fewest tokens); and the
**no-op test** — delete the line and ask whether behaviour changed. That last one is the sharpest
correction to this repo: `lint-leanness.sh` measures *length*, and Matt's point is that an agent
told to "streamline" optimises for length because length is what it can see. The real test is
behavioural. Applying it to `core/60` found two adjacent bullets stating one meaning, and the merge
paid for the new pointer.
→ [mattpocock/skills](https://github.com/mattpocock/skills) · [the reference](https://github.com/mattpocock/skills/blob/main/skills/productivity/writing-for-agents/SKILL.md)

His `grill-with-docs` combines a frontier-based interview with live glossary and ADR updates for a
change that can be settled in one session. Agentsmith collapses its two runtime skill dependencies
into one portable skill and closes the documented paper-trail gap by carrying every settled answer
into the repository plan before the next question round.
→ [the upstream skill](https://github.com/mattpocock/skills/blob/main/skills/engineering/grill-with-docs/SKILL.md) · [the upstream workflow notes](https://github.com/mattpocock/skills/blob/main/docs/engineering/grill-with-docs.md)

His `wayfinder` contributes destination, frontier, fog, and decision-index concepts for work too
large or uncertain to plan in one pass. Agentsmith adapts those concepts to a repository-native
terminal spec and retains its own external-write consent and decision/implementation ticket split.
→ [the upstream skill](https://github.com/mattpocock/skills/blob/main/skills/engineering/wayfinder/SKILL.md)

His `research` skill hands the reading to a background agent with a fresh context and holds it to
primary sources, tracing each claim to the source that owns it. Agentsmith's `new-research` now
runs research that way instead of only creating the note, and keeps its own check step (two
sources or a single-source label, one search for counter-evidence) and the fixed
`docs/research/` home that R9 protects.
→ [the upstream skill](https://github.com/mattpocock/skills/blob/main/skills/engineering/research/SKILL.md)

**SkillLens** (Huang et al., Microsoft, 2026; MIT) — a study of which agent skills actually help.
Three qualities predicted a skill's value best: it names the specific way agents fail in that
domain, it gives steps concrete enough to run, and it lists tempting actions to avoid, each with
its reason. Asking a model to judge skill text without such criteria did no better than chance.
`writing-rules` adapts the three as a review check for `SKILL.md` files. Idea adapted, no text
copied.
→ [arXiv 2605.23899](https://arxiv.org/abs/2605.23899) · [the rubric](https://github.com/microsoft/SkillLens/blob/main/data/meta_skills/quality_rubric_3dim.md)

**Cobus Greyling — *Loop Engineering*** (MIT, 2026) — the source for `profiles/autonomous-loops.md`.
Its framing draws the line this harness sits on: **`Harness = single session setup` / `Loop = harness
+ schedule + state + verification chain`** — Agentsmith is the harness, the profile governs the layer
above it. We adapted the methodology only (the L1→L3 autonomy ladder, the REJECT-by-default
maker/checker split, attempt caps, budget + kill switch, the path denylist, state-as-spine) and took
none of its tooling — the scheduler and subagent primitives are already native (R10). The sharpest
idea, from its own honest post-mortem: **a checker is worthless unless it measures something the
maker structurally cannot fake** — an LLM second opinion cannot catch an overfit backtest, because
the backtest *is* the overfit artifact.
→ [loop-engineering](https://github.com/cobusgreyling/loop-engineering) · [the essay](https://cobusgreyling.substack.com/p/loop-engineering)

**Michael Shimeles — `evidence-driven-testing` and `new-feature`** — prompted two bounded additions:
durable command evidence tied to the tested revision/environment, and local collision checks that
account for both file scope and shared resources outside a worktree. AgentSmith independently adapts
the concepts; the pinned snapshot has no repository-wide license, so no upstream code was copied and
its recorder, publishing, and GitHub-query workflows were not adopted.
→ [evidence skill](https://github.com/michaelshimeles/skills/blob/5d403ea66775c04df222a1e9b302ef64ae45c712/evidence-driven-testing/SKILL.md) · [worktree skill](https://github.com/michaelshimeles/skills/blob/5d403ea66775c04df222a1e9b302ef64ae45c712/new-feature/SKILL.md) · [pinned commit](https://github.com/michaelshimeles/skills/commit/5d403ea66775c04df222a1e9b302ef64ae45c712)

## The software-factory work

These sources shaped the autonomous-run hardening, evidence-cited checks, delivery and readiness
work of late 2026.

**Cole Medin — `ai-software-factory` and `factory-mission-control`** — the most useful source,
because he publishes his failures with numbers. Neither repository carries a licence, so
AgentSmith took ideas only and copied no code, text, prompts or templates. The ideas taken:
checker verdict lines that must cite evidence and are checked by a script; a deterministic merge
gate with protected governance paths; a check result bound to the head commit; infrastructure
failures that do not spend an attempt; and checker calibration against hand-labelled cases (from
his MIT-licensed Archon). A sweep for runs that fall silent is next on that list. The lessons came
from his own logs: his loop reviewer sent back 0 of 37 pull requests, 5 of 12 escaped defects had
been graded PASS, and he later removed holdout scenarios because they cost about an hour per pull
request and found nothing that review and CI had not found. **Archon** (MIT) was considered as the
engine and not adopted; AgentSmith keeps its own controller.
→ [DECISIONS.md](https://github.com/coleam00/ai-software-factory/blob/main/DECISIONS.md) (17 and 26 Oct 2026) · [incidents](https://github.com/coleam00/ai-software-factory/blob/main/docs/incidents.md) · [holdouts removed](https://github.com/coleam00/ai-software-factory/commit/7dff9c5054) (4 Nov) · [mission-control PRD](https://github.com/coleam00/factory-mission-control/blob/main/docs/mission-control.prd.md) · [Archon](https://github.com/coleam00/Archon/blob/dev/README.md)

**Harness comparisons, 2026** — swapping one general-purpose harness for another moved success by
a few points at most, while cost moved up to five times; one study found runs stopped at the wall
clock that already held a passing patch. AgentSmith therefore reports spend per landed change, keeps
a finished candidate when a cap stops a run, and does not claim the engine raises pass rates.
→ [HarnessTax](https://www.samcodeman.com/writing/harnesstax-coding-agent-harness-benchmark) (17 Sep, corrected 17 Oct) · [arXiv 2610.04433](https://arxiv.org/html/2610.04433v1) (3 Oct) · [arXiv 2609.11987](https://arxiv.org/abs/2609.11987) (8 Sep) · [arXiv 2609.40303](https://arxiv.org/html/2609.40303v1) (30 Sep)

**SpecBench** and **StrongDM** — agents saturate the tests they can see, while hidden tests expose
large gaps; StrongDM keeps scenarios outside the code like a holdout set. AgentSmith adapted this
as opt-in hidden acceptance tests that a person writes, that only reject and whose cost each run
records. StrongDM's "no human review" rule was not adopted.
→ [SpecBench, arXiv 2605.21384](https://arxiv.org/html/2605.21384v1) (20 May) · [StrongDM software factory](https://factory.strongdm.ai/) (6 Feb)

**GitHub, Devin and Cursor** — none of them lets the agent merge on its own authority. Cursor's
Bugbot reads its configuration from the base branch, which the pull request under review cannot
change, and approval names the exact commit. AgentSmith's delivery step follows this: the risk
policy is read at the base, the auto-merge eligibility line is bound to the head commit, and a
human merges.
→ [GitHub Agent Merge](https://github.blog/changelog/2026-10-28-agent-merge-watches-and-fixes-pull-requests-in-the-cloud/) (28 Oct) · [Devin release notes](https://docs.devin.ai/release-notes/overview) (Oct) · [Cursor cloud-agent release notes](https://cursor.com/docs/release-notes/cloud-agents) (7 Sep) · [Cursor Bugbot](https://cursor.com/docs/bugbot)

**Claude Code and Codex, October 2026** — Claude Code added fail-closed hooks, a safety-event
record and a setting that blocks writes outside the working directory; Codex's auto-review stops a
turn after repeated denials. AgentSmith's circuit breaker and its use of reported permission
denials follow the same shape for its own unattended roles.
→ [Claude Code changelog](https://code.claude.com/docs/en/changelog) (2.1.295–2.1.314, 8–30 Oct) · [Codex auto-review](https://learn.chatgpt.com/docs/sandboxing/auto-review) · [Codex releases](https://github.com/openai/codex/releases) (0.160–0.166, Oct)

**Simon Willison and Matthew Green** — Willison argued that hard budget caps should be the default,
and quoted Green on agents in separate sandboxes passing instructions through a shared package
cache. Hence budgets that refuse to start when missing, and private temporary and cache folders for
the verifier and checker.
→ [hard budget caps](https://simonwillison.net/2026/Oct/3/default-hard-budget-caps/) (3 Oct) · [Matthew Green](https://simonwillison.net/2026/Oct/1/matthew-green/) (1 Oct)

## The rule tiers

**Freehand** (Zeng et al., Microsoft, December 2026) — a minimal harness that beat each frontier
model's own harness at lower cost, while weaker models still did better with theirs. AgentSmith
cites it as outside evidence for lean rules on frontier models and for keeping `guided` for
smaller ones. It tested whole harnesses, not instruction files or safety rules, and most of its
single comparisons are underpowered; [Rule tiers](33-rule-tiers.md) gives the numbers and the
limits. No code or text was taken.
→ [arXiv 2612.02442](https://arxiv.org/abs/2612.02442) · [code](https://github.com/microsoft/FreeHand)

## Complementary work (not influences)

These shaped nothing in `core/` — they sit *alongside* it, at a different layer.

**[pm-skills](https://github.com/phuryn/pm-skills) — by `phuryn`.** A marketplace of 100+
product-management skills, commands, and plugins for agents — discovery → strategy → execution →
launch → growth. Where this harness is about *how* to build so AI-written software keeps existing,
pm-skills is about *what* to build and why: the upstream product decisions that determine whether a
thing is worth maintaining at all. It targets the same runtimes (Claude Code, Codex CLI), so the
two compose cleanly on one machine.
→ [github.com/phuryn/pm-skills](https://github.com/phuryn/pm-skills)

---

*The mental models here are theirs; the specific rules in `core/` are earned from real incidents on
a production project. For the longer "why," see [`01-harness-philosophy.md`](01-harness-philosophy.md).*

This page is the public attribution summary. Working research notes are kept in the private
project archive.

## CodeAF verifier baseline

The autonomous-run verifier baseline and its `incomplete` result port rules from [CodeAF](https://github.com/Agent-Field/CodeAF) (Apache-2.0): one baseline of the base commit, the tree before the first change, inherited by every later attempt (`internal/verify/baseline.go`), and an empty or hung suite treated as an incomplete observation, with the verify command run under pipefail (`internal/seniordev/app/full_verification.go`). AgentSmith implements the logic in its own controller; no CodeAF code or runtime dependency is imported. See [Autonomous runs](21-autonomous-runs.md).

## ECC hook effect disclosures

Capability effect categories borrow the design from [ECC](https://github.com/affaan-m/ECC/blob/ef648e01899ba3e8dc6371642deaaf64b4477775/scripts/lib/install/hook-consent.js) (MIT, Affaan Mustafa). AgentSmith implements its own records in the existing installation lifecycle; no ECC code or runtime dependency is imported.

Local memory retrieval also borrows ECC’s design contracts for Markdown provenance, bounded lexical recall and explicit incompleteness. The implementation is original Python; [project memory](project-memory.md) describes its narrower scope.

The native configuration audit adopts selected ECC/[AgentShield](https://github.com/affaan-m/agentshield) check categories with an original Python implementation. It uses the existing secret detector and redactor and adds neither AgentShield nor Node. See [audit scope and provenance](27-config-audit.md).

## SkillOpt evaluation statistics

The evaluation gate (`eval_stats.py`) follows the paired McNemar test and the task-clustered bootstrap of [SkillOpt](https://github.com/microsoft/SkillOpt) (MIT, Microsoft): trials are paired across two arms, and the interval resamples whole tasks because trials of one task are not independent. AgentSmith implements its own statistics with the Python standard library; no SkillOpt code or runtime dependency is imported. See the [compatibility contract](22-compatibility-contract.md).

## Harbor task layout

Evaluation scenario folders (`evaluations/scenarios/`) borrow the task layout of [Harbor](https://github.com/harbor-framework/harbor) (Apache-2.0): `task.toml`, `instruction.md`, an `environment/` folder, an oracle in `solution/`, and a verifier in `tests/` that writes a reward. AgentSmith runs these folders in its own temporary repositories without a container; no Harbor code or runtime dependency is imported. See [`evaluations/README.md`](../evaluations/README.md).
