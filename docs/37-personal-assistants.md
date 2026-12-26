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
  alone and prints the text to add. It cannot read the workspace from such a file either, so name it with
  `--target`. Doctor then reports that it cannot check whether the plugin is on.
- **`config.yaml`** only gets one marked block at its end, and only when the file does not have those
  settings yet. Otherwise AgentSmith prints the text to add, or the command
  `hermes plugins enable agentsmith-guard`. Expect this step if you have used Hermes before.

Before a skill is copied, the [artifact audit](34-artifact-audit.md) checks it. A finding that blocks
stops the install.

## The guard

Each policy also protects the folder of the other assistant, so OpenClaw cannot switch off the guard of
Hermes, and the other way round. A folder that moves later needs the steps in
[Move a home folder](#move-a-home-folder).

The plugins send each tool call to the same policy as the
[tool-call guard](../hooks/README.md#tool-call-guard) for coding agents. A call runs only when the check
says "allow". It is blocked when the check finds a problem, crashes, takes too long, cannot start, or
ends without an answer.

**The rule against writes outside the project is off for the assistants.** A personal assistant works in
your whole home folder, so the guard does not stop a write to `~/Documents` or `~/.zshrc`. The install
says so too. The guard still protects its own files, the assistant's configuration and your keys.

For the assistants, the guard also blocks:

- reading `openclaw.json`, Hermes's `config.yaml` and `auth.json`, and AgentSmith's backups of them,
  because they hold tokens. A wildcard that reaches one of them counts too, such as
  `cat ~/.openclaw/*.json`;
- a content search with the search tool in a folder that holds keys or these files, such as `~/.ssh` or
  `~/.hermes`. A search in `~/.hermes/memories` or in the workspace is allowed;
- changing the OpenClaw configuration or user roles with the `gateway` tool;
- switching off, removing, updating or installing over the guard's plugin, with a tool or a command. The
  guard recognizes the plugin by the name `agentsmith-guard`, so it does not recognize a source that has
  another name;
- commands that start the assistant without its plugins, with another profile or with another home folder,
  such as `openclaw agent exec --isolated` or `HOME=/tmp/x hermes chat`;
- commands that reset, import or replace its configuration: `setup --reset` and `onboard --reset`,
  `migrate`, `import`, `config patch`, `configure --section plugins` and `hermes console`. Previews such as
  `openclaw migrate plan` stay allowed;
- a request to OpenClaw's setup agent (`openclaw setup --message`, or the `openclaw` tool) that names
  plugins, the guard, a reset or an import. A model reads such a request, so other wording can pass;
- deleting or moving `~/.openclaw` or `~/.hermes`, and a `find` that deletes or changes their configuration or
  the guard's plugin. `find ~/.hermes -name '*.log' -delete` is allowed;
- sending or opening a key file as media, an attachment or an image;
- a patch with a file line that the guard does not know, and a relative path when Hermes does not say
  which folder it is in;
- key presses and raw bytes sent to a running terminal. The guard cannot read a command in them, so the
  assistant has to send text.

The guard has limits that you should know:

- It is a tripwire. A command that it cannot see through passes. Use the assistant's own sandbox and
  approvals as the boundary.
- **A folder search in a shell command passes.** `grep -r KEY ~/.ssh` prints the text of your keys, and the
  guard does not stop it. An archive passes too: `tar czf copy.tgz ~/.hermes` packs the whole folder with
  its tokens. A `find` with `-exec` and a reader such as `cat` or `cp` is blocked in these folders, but one that
  hands its files to a pipe or a script passes.
- **MCP file tools are not checked by path.** An MCP server that reads or writes files can read your keys or
  change `config.yaml`. Limit its folders in the server's own settings, or deny its tools in the
  [guard policy](../hooks/README.md#tool-call-guard).
- After a `cd` to a folder that the command does not name, the guard does not know where a path leads. It
  then blocks only names that belong to these tools or to the guard: `cd "$DIR" && rm -rf .hermes` and
  `cd "$DIR" && echo x > openclaw.json` are blocked, and so is `cd "$DIR" && rm .hermes/config.yaml`.
  `cd "$DIR" && echo x > config.yaml` and `cd "$DIR/sub" && rm openclaw.json` pass.
- **Both tools run every call when the plugin is not loaded.** That happens when the plugin is switched
  off, and in Hermes also in safe mode. `agentsmith doctor --agent assistant --strict` finds a plugin
  that is switched off or changed. It reads files and cannot see whether a running assistant loaded it.
- Because writes in your home folder are allowed, an assistant can change a shell start file such as
  `~/.zshrc`. A setting there can start the assistant without plugins the next time.
- A command that is typed into a running terminal in several pieces is checked piece by piece.
- A file name in the assistant's chat answer, such as a `MEDIA:` line, is not a tool call. The guard does
  not see it.
- Another plugin that changes a call after the check is not checked again.
- OpenClaw paths are judged from the installed workspace, and Hermes paths from the folder that the last
  `cd` of the task left. AgentSmith manages one OpenClaw workspace at a time.

## Move a home folder

AgentSmith does not follow a home folder that you move. Neither guard protects the new folder until you
install again. To move `~/.hermes`, stop Hermes and run in this order:

```bash
agentsmith install --agent hermes --uninstall
mv ~/.hermes ~/new-hermes
export HERMES_HOME=~/new-hermes
agentsmith install --agent hermes --with-guard --target /path/to/project
```

The last command names one more command, for OpenClaw. Run it too, so the guard of OpenClaw protects the
new folder. Set the variable in the place where the assistant starts as well. If a command leaves a step for
you, take it before the next one.

OpenClaw needs one more step, because its set-up writes full paths into `openclaw.json`:

```bash
agentsmith install --agent openclaw --uninstall
mv ~/.openclaw ~/new-openclaw
export OPENCLAW_STATE_DIR=~/new-openclaw
# now change the old paths in ~/new-openclaw/openclaw.json, see below
agentsmith install --agent openclaw --with-guard
```

Look for the old folder in `agents.defaults.workspace`, and in `workspace` and `agentDir` of each agent under
`agents.entries`. Write the new path there. AgentSmith does not change these settings for you. Without this
step the last command stops, and it names the file and the setting.

If you moved the folder first, move it back and start with the uninstall. The install and the uninstall
then stop with exit code 2, change nothing and print these commands with your paths. `agentsmith doctor`
warns for both assistants, and with `--strict` it ends with exit code 1. For OpenClaw the printed steps name
only the settings that still hold the old folder.

Between the uninstall and the last install, the moved assistant has no guard. Doctor then warns when the
guard of the other assistant does not protect the new folder. It finds that folder through
`HERMES_HOME` or `OPENCLAW_STATE_DIR`, so set the variable in the shell where you run doctor.

If the old folder is on a drive that is not connected, connect the drive first. If you deleted the
folder, create an empty one at the same place and run the uninstall. It clears the record.

## Remove

```bash
agentsmith install --agent openclaw --without-guard
agentsmith install --agent hermes --uninstall
```

A file that nobody changed since the install gets its earlier bytes back, also a guard policy that you
had before. In a file that you changed, only AgentSmith's part is removed, and `openclaw.json` keeps its
layout when that is one of the common ones. When OpenClaw and Hermes use the same folder, the rules stay
until the last of the two is removed.

When AgentSmith cannot edit `openclaw.json`, it stops before it removes anything. This happens when the
file has comments, or when `OPENCLAW_CONFIG_READONLY` or `OPENCLAW_NIX_MODE` is set. The message names the
file and the entries to take out. Take them out, then run the command again.

Hermes rewrites `config.yaml` when it starts, so its uninstall often leaves one step for you: delete the
line `- agentsmith-guard` under `plugins:` and `enabled:` in that file. You can also run
`hermes plugins disable agentsmith-guard` yourself before the uninstall. After it, that command fails,
because the plugin is gone.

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
| OpenClaw: `git reset --hard`, a read of `openclaw.json`, a write to it as `file://` and as `@~/`, `openclaw config patch --file` and a move of `~/.openclaw` are blocked; a normal command and a normal write run | the same runs |
| Hermes: a write to the plugin with `write_file` after a `cd`, a delete of it in a patch, and `rm -rf ~/.hermes` are blocked; a normal relative write runs | calls through Hermes's own tool function, without a model |
| Calls are blocked when the guard's Python is missing or hangs | the installed Hermes plugin; automated tests for OpenClaw |
| A second install changes nothing; `openclaw.json` and `config.yaml` get their bytes back after uninstall | the same runs |
| The guard leaves Hermes's own plugins switched on | the plugin list before and after the install |
| The other refusals above, changed files, links, damaged records, skill findings, Windows paths | automated tests only |
| The gateway, chat apps and scheduled jobs | not tested |
| A real model follows the rules or uses the skills well | not tested |
| Linux and Windows with the real tools | not tested |
