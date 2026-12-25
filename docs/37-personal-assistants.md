# Personal assistants: OpenClaw and Hermes

**Experimental.** AgentSmith can install its rules, skills, MCP servers and tool-call guard for two
personal assistants. OpenClaw and Hermes run on your computer and answer you in chat apps. The checks so
far used OpenClaw 2026.12.20 and Hermes 1.1.1 on macOS.

## Install

Look at the plan first. A dry run writes nothing.

```bash
agentsmith install --agent openclaw --profile general-admin --with-guard --dry-run
agentsmith install --agent openclaw --profile general-admin --with-guard
agentsmith install --agent hermes --target ~/my-project --with-skills --with-guard
agentsmith doctor --agent assistant
```

- `--agent assistant` means both. The two are not part of `--agent all`, and you cannot mix them with
  coding agents in one command.
- `--target` names the OpenClaw workspace or the Hermes project folder. Without it, AgentSmith uses the
  workspace from `openclaw.json`, or the current folder for Hermes.
- Restart the assistant after an install, so it reads the change.
- Exit code 1 with a printed step means that the rest is installed and one step is left for you.

## What it writes

| | OpenClaw | Hermes |
|---|---|---|
| Rules | a marked block in the workspace's `AGENTS.md` | a marked block in the project's `AGENTS.md` |
| Skills | `<workspace>/skills` | `~/.hermes/skills` |
| MCP servers | single entries in `mcp.servers` of `openclaw.json` | `mcp_servers` in `config.yaml` |
| Guard | a `before_tool_call` plugin in `~/.agentsmith/guard/openclaw-plugin` | a `pre_tool_call` plugin in `~/.hermes/plugins/agentsmith-guard` |

`OPENCLAW_STATE_DIR` and `HERMES_HOME` move the home folders, as they do in the tools themselves.
AgentSmith never writes `SOUL.md`, `USER.md` or `IDENTITY.md`. Those files describe you and your
assistant.

The Python standard library cannot rewrite YAML or commented JSON without losing something. So
AgentSmith edits a configuration only when that is safe:

- **`openclaw.json`** must be strict JSON. With comments or trailing commas, AgentSmith leaves the file
  alone and prints the text to add.
- **`config.yaml`** only gets one marked block at its end, and only when the file does not have those
  settings yet. Otherwise AgentSmith prints the text to add, or the command
  `hermes plugins enable agentsmith-guard`. Expect this step if you have used Hermes before.

Before a skill is copied, the [artifact audit](34-artifact-audit.md) checks it. A finding that blocks
stops the install.

## The guard

The plugins send each tool call to the same policy as the
[tool-call guard](../hooks/README.md#tool-call-guard) for coding agents. A call runs only when the check
says "allow". It is blocked when the check finds a problem, crashes, takes too long, cannot start, or
ends without an answer.

For the assistants, the guard also blocks:

- reading `openclaw.json`, Hermes's `config.yaml` and `auth.json`, and AgentSmith's backups of them,
  because they hold tokens;
- changing the OpenClaw configuration or user roles with the `gateway` tool;
- key presses and raw bytes sent to a running terminal. The guard cannot read a command in them, so the
  assistant has to send text.

The guard has limits that you should know:

- It is a tripwire. A command that it cannot see through passes. Use the assistant's own sandbox and
  approvals as the boundary.
- **Both tools run every call when the plugin is not loaded.** That happens when the plugin is switched
  off, and in Hermes also in safe mode. `agentsmith doctor --agent assistant --strict` finds a plugin
  that is switched off or changed. It reads files and cannot see whether a running assistant loaded it.
- Another plugin that changes a call after the check is not checked again.
- OpenClaw paths are judged from the installed workspace, and Hermes paths from the folder where Hermes
  runs. AgentSmith manages one OpenClaw workspace at a time.

## Remove

```bash
agentsmith install --agent openclaw --without-guard
agentsmith install --agent hermes --uninstall
```

A file that nobody changed since the install gets its earlier bytes back, also a guard policy that you
had before. In a file that you changed, only AgentSmith's part is removed, and `openclaw.json` keeps its
layout when that is one of the common ones. When OpenClaw and Hermes use the same folder, the rules stay
until the last of the two is removed. When `OPENCLAW_CONFIG_READONLY` or `OPENCLAW_NIX_MODE` is set,
AgentSmith leaves `openclaw.json` alone and prints the step for you. Hermes rewrites `config.yaml` when it starts, so its uninstall often
ends with one command for you: `hermes plugins disable agentsmith-guard`.

AgentSmith keeps copies of the files it changed in `~/.agentsmith/assistant-backups/`. On macOS
and Linux only you can read that folder. On Windows AgentSmith sets no access rights, so the folder has
those of your user folder. It deletes a copy when the original is restored. If you edited the file in between, the copy stays,
and it can hold secrets from your configuration. Delete it when you no longer need it.

`agentsmith update` and `agentsmith status` do not cover the assistants. Run the same install command
again after an AgentSmith update.

## When Hermes ignores the rules

Hermes 1.1.1 drops a whole `AGENTS.md` when a comment in it looks like a hidden instruction. The word
"system" in an HTML comment is enough. AgentSmith's own comments no longer hold such a word. A project
file from an earlier AgentSmith version may still hold one; run the same install command there again.
For a comment of your own, doctor reports `assistant-rules-blocked` and names the line to remove.

## What was tested

| Claim | Evidence |
|---|---|
| Rules are in the prompt, skills are listed, the plugin is loaded | run of both pinned tools with a local stub model |
| A denied command, a write to the assistant's configuration and a command that switches the plugin off are blocked; a normal command runs | the same runs |
| Calls are blocked when the guard's Python is missing or hangs | the same runs |
| `openclaw.json` gets its bytes back after uninstall | the same run |
| Changed files, links, damaged records, skill findings, Windows paths | automated tests only |
| A real model follows the rules or uses the skills well | not tested |
| Linux and Windows with the real tools | not tested |
