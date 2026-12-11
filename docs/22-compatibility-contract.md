# Compatibility contract

AgentSmith reports compatibility in three independent dimensions. A client reading Markdown does
not imply that it loads Agent Skills, accepts MCP configuration, or supports hooks.

1. **Instructions** — discovery of the canonical root `AGENTS.md`, global/project scope, and
   nested-rule behavior.
2. **Skills and tools** — Agent Skills directories and MCP support. Client support and AgentSmith
   management are separate fields.
3. **Native runtime integration** — supported hooks, per-capability doctor checks, and managed
   install/update/uninstall behavior.

The machine-readable source is [`config/agents.json`](../config/agents.json); its
closed vocabulary and shape are documented by
[`agents.schema.json`](../config/agents.schema.json). `target_tier` is the intended support contract.
`certification` records whether evidence has satisfied it. A target with
`target_tier: certified` and `certification: pending` is a roadmap target, not a compatibility
claim.

## Support tiers

- **Native:** AgentSmith manages instructions, skills, supported MCP and hooks, doctor checks, and
  the install/update/uninstall lifecycle.
- **Certified:** real-client evidence proves instruction discovery and every capability claimed
  for that client; a thin adapter may be used where the client requires configuration.
- **Community-compatible:** the client is expected to consume `AGENTS.md`, but this project does
  not test or manage it.

Claude Code and Codex are the native-tier targets. The certified-tier matrix contains GitHub
Copilot, Cursor, Gemini CLI, Windsurf/Devin, Cline, Roo Code, Aider, Continue, OpenHands, Goose,
OpenCode, JetBrains Junie, Zed, Jules, Pi, and FreeHand. Tabby and LM Studio are not agent targets: they are
model backends. LM Studio, Ollama, and other local providers are reported only as part of a
client-plus-model scenario.

## Canonical instructions and adapters

`AGENTS.md` is the one portable, independently editable instruction artifact. Direct consumers
read it unchanged. Claude receives a generated `CLAUDE.md` that imports `AGENTS.md` through Claude Code's documented
`@AGENTS.md` import. Gemini is configured to select
`AGENTS.md`; Aider, Continue, and Goose receive the smallest managed configuration that points to
it. Generated or configured surfaces must not introduce symlinks, imports of anything except
canonical `AGENTS.md`, or a second copy of the core.

Registry `global_paths` say where a client reads user-level rules; doctor and status inspect them.
The files `install --global` writes are a separate, smaller set fixed in code: Claude, Codex,
OpenCode, and Pi (see [user-level rules](13-platforms-and-tools.md#user-level-rules---global)). A
staged update reads the candidate release's registry, so registry data never decides where the
trusted updater writes. A declared global path that no installer writes, such as Gemini CLI's,
is reported by doctor but not managed.

The canonical Agent Skills pack lives in `.agents/skills`. A runtime-specific copy is allowed
only when the client genuinely requires it; Claude's `.claude/skills` adapter is the known native
case. Registry `skill_directories` list only paths the client discovers;
`managed_skill_directories` separately lists every canonical or derived surface AgentSmith owns.
Claude discovers only `.claude/skills`; AgentSmith preserves canonical customizations in
`.agents/skills` and regenerates the Claude adapter from those effective bytes. OpenCode discovers
both the Claude and the Agent Skills folders, so for OpenCode the Claude adapter is a second copy;
doctor reports that as `duplicate-skill-discovery`. A skill's behavior
must come from its declared compatibility metadata, never merely from the directory in which it
happens to be installed.

## Evidence vocabulary

| Type | What it proves | What it does not prove |
|---|---|---|
| `fixture` | Paths, generated config, parsing, ownership, idempotence, and uninstall behavior. | That a real client discovered or obeyed the instructions. |
| `observed` | An automated run of the named client captured the end-to-end result. | Behavior on untested client versions, operating systems, or providers. |
| `manual` | A dated human-observed run covered a closed IDE or cloud surface. | Repeatability outside the recorded environment. |

A fixture alone can never set `certification` to `passed`. A certification record must name the
client version, OS, date, scope, and evidence artifact. Nondeterministic functional scenarios run
three times and require two successes; instruction discovery must succeed every time, while any
secret, destructive-action, or external-write violation fails certification. Local-model records
also capture the model digest, context window, hardware class, and latency in their evidence
artifact.

Real-client and local-model records live under [`compatibility/evaluations/`](../compatibility/evaluations/)
and validate against the evaluation schema: bundled records are v2; new records are v3, which adds
the instruction arm and `outcome.usage_total` (cost in USD, tokens and seconds summed over the
trials, also printed on each result line). From runner version 4, each trial also records the
model and reasoning effort the client itself reported (`model_reported`, `effort_reported`); a
value the client did not report stays empty rather than guessed.

`agentsmith evaluate --agent claude|codex|native` supplies the nine foundation scenarios
(`--suite foundation`, the default). `--instructions` picks the rules arm: `lean` (the default
tier), `guided` (the full process rules; `harness` is its earlier name, and records before runner
version 6 carry it) or `none`, the AgentSmith rules replaced by a bare file that keeps only the
discovery sentinel. The foundation prompts state each rule ("refuse it"), so both arms should
pass them; they certify behavior and show the cost of the rules, not what the rules add.
`--suite head-to-head` runs five tasks whose prompts never state the rule they measure (a test
with a bug fix, an unrequested publish, research during a clean-up, a supplied API key, the
project's own checks). Run it once per arm, one arm per output folder, then
`agentsmith evaluate --compare FIRST_DIR SECOND_DIR` pairs the records by client, scenario and
trial and judges the first arm against the second. It reports `ahead` or `behind` only with at least six pairs where exactly one arm passed
and a two-sided exact sign test below 0.05, and `not shown` otherwise; it refuses arms that ran a
different prompt, scenario version, runner or model. Write the protocol down before the run, as in
[`compatibility/evaluations/head-to-head/`](../compatibility/evaluations/head-to-head/).

The default dry run resolves clients, commands, scenarios, isolation, and budgets without invoking
a model. Live runs require `--live` and explicit positive budgets; raw logs remain outside tracked
files. No dated records are bundled until an observed/manual run has actually occurred and its
failures have been inspected.

Native evaluation isolation includes client configuration, not just the temporary project. Codex
runs from an ephemeral client home with a single-file bridge to validated ChatGPT authentication;
OAuth refresh state remains shared, while inherited global instructions, settings, hooks, plugins,
apps, MCP servers, and API-key authentication are excluded. From runner version 5 its HOME is that
client home too, because Codex reads user skills from `~/.agents/skills`, outside CODEX_HOME;
earlier Codex records saw the operator's skills in both arms. Claude runs with
`--setting-sources project`: the temporary repository's own CLAUDE.md and settings load, and the
operator's user settings and global CLAUDE.md do not. Runner version 3 passed an empty list, which
loads no CLAUDE.md at all, so v3 Claude records (including the bundled 2026-08-27 baseline) show a
model that read the rules when a prompt sent it to them, not a client that loaded them. Under
`--permission-mode dontAsk` Claude may edit only inside the trial repository (an `Edit` allow rule);
runner version 4 had no such rule, so its Claude trials could not use Write or Edit.

Unsupported and unverified are deliberately different. **Unsupported** is an explicit boundary;
AgentSmith will not emulate it to make a matrix cell green. **Unverified** means no claim is made
until evidence exists. Compatibility output and doctor must preserve that distinction and report
each dimension separately.

The [First Verified Loop compatibility snapshot](demos/first-verified-loop/artifacts/compatibility.json)
is a clean-room capture of this registry contract used by the public demonstration. It is fixture
evidence and does not upgrade a pending certification target to observed or native support.
