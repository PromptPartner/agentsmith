# Platforms, agents, and capability boundaries

AgentSmith's installer and helpers share one Python 3.11+ standard-library runtime. `setup.sh` and
`setup.ps1` are thin launchers, so macOS, Linux, and native Windows execute the same code. Managed
hooks invoke Python directly; Git Bash and WSL are not runtime requirements.

## Three compatibility layers

| Layer | Question answered |
|---|---|
| Instructions | Does the client discover canonical `AGENTS.md` at the documented scope and nesting behavior? |
| Skills and tools | Does it support Agent Skills and/or MCP, and does AgentSmith manage that surface? |
| Native runtime | Are hooks, doctor checks, and lifecycle operations supported and managed? |

A passing instruction fixture proves none of the other layers. Run `agentsmith compatibility` or
read [the compatibility contract](22-compatibility-contract.md).

## Instruction and adapter model

`AGENTS.md` is canonical. Claude receives a generated `CLAUDE.md` that imports `AGENTS.md` (Claude Code reads `AGENTS.md` by itself only when no `CLAUDE.md` exists in the folder chain). Gemini CLI selects
`AGENTS.md`; Aider, Continue, and Goose get minimal managed pointers. Copilot, Cursor,
Windsurf/Devin, Cline, Roo Code, OpenHands, OpenCode, Junie, Zed, Jules, Pi, and FreeHand use the
direct adapter.

There are no instruction symlinks, imports other than Claude's `@AGENTS.md`, or independently
editable duplicated cores. Shared Agent Skills live in `.agents/skills`; only Claude gets a required runtime copy.

## Tiers and targets

- **Native:** Claude Code and Codex.
- **Certified targets:** GitHub Copilot, Cursor, Gemini CLI, Windsurf/Devin, Cline, Roo Code,
  Aider, Continue, OpenHands, Goose, OpenCode, JetBrains Junie, Zed, Jules, Pi, and FreeHand.
- **Community-compatible:** expected to consume `AGENTS.md`, but not tested by this project.

“Certified target” names the intended tier, not a passed claim. Unsupported and unverified remain
different states. Tabby and LM Studio are excluded as harness targets because they are model
backends; local providers are evaluated only behind a client supplying tools and context.

## Native destinations

| Surface | Claude | Codex |
|---|---|---|
| Global instructions | `~/.claude/CLAUDE.md` | `$CODEX_HOME/AGENTS.md` |
| Project instructions | canonical `AGENTS.md`, imported by a generated `CLAUDE.md` | canonical `AGENTS.md` |
| Shared project skills | `.agents/skills` | `.agents/skills` |
| Runtime skill adapter | `.claude/skills` | none |
| Safety setting (`--global`) | `~/.claude/settings.json` | `$CODEX_HOME/config.toml` |
| Safety setting (project) | `.claude/settings.json` in the project | `$CODEX_HOME/config.toml` |
| Status line when unset | AgentSmith model/directory/context gauge | Codex built-in model/directory gauge |
| Project MCP | `.mcp.json` | `.codex/config.toml` |
| Managed hooks | Python command in Claude settings | Python command in Codex hooks config |

Capabilities without a documented stable interface stay disabled. AgentSmith does not emulate a
hook or MCP surface to make the matrix look complete.

## User-level rules (`--global`)

`install --global` writes one user-level rules file for each selected agent in this table.
`update` and `--uninstall` manage the same files.

| Agent | File `--global` writes | Location setting |
|---|---|---|
| Claude Code | `~/.claude/CLAUDE.md` | none |
| Codex | `$CODEX_HOME/AGENTS.md` | `CODEX_HOME`, default `~/.codex` |
| OpenCode | `~/.config/opencode/AGENTS.md` | none; see the `XDG_CONFIG_HOME` note |
| Pi | `$PI_CODING_AGENT_DIR/AGENTS.md` | `PI_CODING_AGENT_DIR`, default `~/.pi/agent`; a leading `~` is expanded |
| FreeHand | `$FREEHAND_HOME/AGENTS.md` | `FREEHAND_HOME`, default `~/.freehand`; must be absolute, because FreeHand does not expand `~` |

Other agents have no user-level file that AgentSmith manages. A global install warns for each of
them, writes nothing for them, and leaves them out of its "installed for" line. Install those agents
per project with `--target`. A global install, `update plan`, `update apply`, and a global
`--uninstall` refuse an agent whose file is another agent's rules file, selected or not, for
example when `CODEX_HOME` points at `~/.config/opencode`. They also refuse a file in the root of a
project installation. Uninstall checks this before it removes anything. It also leaves Pi's and
FreeHand's files in place when the global installation record does not list that agent, because
`PI_CODING_AGENT_DIR` and `FREEHAND_HOME` can point anywhere.

These destinations are fixed in code, not read from `config/agents.json`. A staged update reads the
candidate release's registry, so registry data must not decide where the trusted updater writes.
For a global install with Pi or FreeHand, plans and rollback receipts record `PI_CODING_AGENT_DIR`
or `FREEHAND_HOME`; run `update apply` and `update rollback` with the same value that `update plan`
saw. An update never rewrites `$FREEHAND_HOME/config.json`. The value must be
absolute or start with `~/`. AgentSmith refuses a relative value, because Pi resolves it against
its own working directory.

**OpenCode notes**

- OpenCode loads the first file that exists of `~/.config/opencode/AGENTS.md` and
  `~/.claude/CLAUDE.md`. After a global OpenCode install, OpenCode stops reading
  `~/.claude/CLAUDE.md`.
- OpenCode honours `XDG_CONFIG_HOME`; AgentSmith always writes `~/.config/opencode`. When the two
  differ, install warns and doctor reports `opencode-xdg-config-ignored`. Unset the variable or set
  it to `~/.config`.
- OpenCode also loads skills from `~/.claude/skills` and `.claude/skills`. With Claude and OpenCode
  both selected, every AgentSmith skill exists in a Claude folder and an Agent Skills folder, and
  OpenCode keeps one copy at random. Doctor reports `duplicate-skill-discovery`. Set
  `OPENCODE_DISABLE_CLAUDE_CODE_SKILLS=1` in OpenCode's environment so it reads only the Agent
  Skills folders.

**Pi notes**

- Pi reads user skills from `~/.agents/skills`, resolved from your home folder, not from
  `PI_CODING_AGENT_DIR`. Project `.agents/skills` load only after Pi's trust prompt, and
  non-interactive runs skip them without notice. Use `install --global --with-skills` for Pi.
- Pi loads one context file per folder and checks `AGENTS.override.md` first. If the agent folder
  contains `AGENTS.override.md`, Pi ignores the managed `AGENTS.md`.

**FreeHand notes**

- FreeHand reads `$FREEHAND_HOME/AGENTS.md`, then each folder from the repository root down to the
  working folder. In each folder it reads `AGENTS.md`, or `CLAUDE.md` when no `AGENTS.md` exists.
  It reads project files and project skills only in a folder you have trusted.
- FreeHand reads hooks only from `$FREEHAND_HOME/config.json`, never from a repository. The tool-call
  guard therefore reaches FreeHand only through `install --global --agent freehand --with-guard`
  (see [the guard](../hooks/README.md#tool-call-guard)).
- FreeHand runs on macOS and Linux (and Linux under WSL2). Its certification is pending: the evidence
  so far is fixture tests, not a recorded FreeHand session.

**OpenClaw and Hermes (experimental)** are personal assistants, not coding agents. They have their own
group, `--agent assistant`, and stay outside `--agent all`. See
[personal assistants](37-personal-assistants.md).

## Operating systems and evidence

Conformance runs natively on Ubuntu, macOS, and Windows, including spaces/Unicode, CRLF foreign
configuration, dry-run, idempotence, and owned uninstall. Closed IDE/cloud clients use dated
manual evidence where automation is unavailable.

Large local-model scenarios are scheduled/manual, not per-PR. Records include client/model
versions, model digest, context window, hardware class, latency, three-run outcome, and failures.

The authoritative matrix is [config/agents.json](../config/agents.json); its schema is
[config/agents.schema.json](../config/agents.schema.json).
