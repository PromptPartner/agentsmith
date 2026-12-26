# Artifact audit

`agentsmith audit` checks a skill, a plugin, an MCP configuration or a pack before you
install it. It reads files only. It runs nothing, fetches nothing and changes nothing.

```sh
agentsmith audit skill path/to/my-skill
agentsmith audit plugin path/to/my-plugin
agentsmith audit mcp path/to/.mcp.json
agentsmith audit pack path/to/my-pack --json
```

Exit status 0 means no gating finding. Advisory findings can still be listed. Status 1
means at least one gating finding. Status 2 means a usage error, or that some file
could not be read. An audit that could not read everything never reports a pass.

`agentsmith audit` and `agentsmith pack` are experimental. The checks, the exit rules and
the report fields may still change between releases, and so may the pack format (schema 0).
A new check can make an artifact that passed today fail later.

`audit-config` is a different command. It checks the configuration of a project you
already use. `audit` checks something you are about to add.

## What it accepts

| Kind | PATH |
| --- | --- |
| `skill` | A folder with `SKILL.md`, or the `SKILL.md` file. |
| `plugin` | A Claude plugin (`.claude-plugin/plugin.json`, or the default folders without a manifest) or an Agent Plugins 1.0.0 plugin (`plugin.json` at the root). Every skill, hook file and MCP configuration inside is audited too. |
| `mcp` | A `.mcp.json`, `mcp.json` or Codex `config.toml` file, or a folder that holds `.mcp.json` or `mcp.json`. |
| `pack` | A folder with `agentsmith-pack.toml`. Every skill, plugin and MCP configuration inside is audited too. |

## Gating checks

A gating finding fails the audit.

| Check | Meaning |
| --- | --- |
| `skill-frontmatter` | `SKILL.md` does not start with a `---` block that the audit can read as strict YAML. Anchors, tags, flow collections, duplicate keys, tabs and `: ` inside a plain value are refused. |
| `skill-key-unportable` | A frontmatter key other than `name`, `description`, `license`, `compatibility`, `metadata` and `allowed-tools`. Claude Code accepts more keys, but claude.ai uploads and the Skills API reject the skill. |
| `skill-name` | The name is missing, longer than 64 characters, uses anything but `a-z`, `0-9` and single hyphens, differs from the folder name, or contains `anthropic` or `claude`. |
| `skill-description` | The description is missing, empty, longer than 1,024 characters, not a string, or contains `<` or `>`. A placeholder such as `<tool>` counts. |
| `skill-field` | `license`, `compatibility`, `metadata` or `allowed-tools` has the wrong type, or `compatibility` is longer than 500 characters. |
| `invisible-unicode` | Bidirectional controls, zero-width characters, tag characters or other invisible format characters in any text file, file name or frontmatter value. A byte order mark at the start of a file and joiners inside emoji or words are allowed. |
| `oversized` | A file over 5 MiB, a `SKILL.md` over 256 KiB, more than 20 MiB in total, more than 4,000 entries, or folders nested more than 24 levels. |
| `padding` | 64 KiB of one repeated byte, or a file of at least 256 KiB that is 90% whitespace. Padding like this pushes content past the size limits of other scanners. |
| `link` | A symlink, junction or reparse point anywhere in the artifact. Installing copies the target's content, so a link can pull in files from outside. |
| `special-file` | A named pipe, socket or device file. It is never opened. |
| `path-escape` | A plugin component path that is absolute, uses `..`, or does not start with `./`. |
| `secret` | Secret-shaped text, found with the same patterns as `agentsmith secret-scan`. The value is never printed. |
| `env-file` | An environment file, recognized by its name in any folder and any letter case: `.env`, `.env.*`, `.env-*`, `.env_*`, `.env~`, `.envrc` and `.envrc.*`, `*.env`, also with an ending such as `.local` or `.bak`, and every file in a folder named `.env`. Sample names are allowed: `example.env`, `sample.env`, `template.env`, and a `.env` name that ends in `example`, `sample`, `template` or `dist`, such as `.env.example`, `.env-example` or `.env.production.example`, but not inside a `.env` folder. The check goes by name only: sample files are not checked for plain passwords, and other settings files such as `.flaskenv` or `.dev.vars` are not covered. The content is never printed. |
| `download-execute` | A command that downloads code and runs it in one step, such as `curl ... \| bash` or `iex (iwr ...)`, in a script, a shell code block, prose, a hook or an MCP launcher. |
| `package-unpinned` | `npx` or `uvx` without an exact version, in a script, a shell code block, a hook or an MCP launcher. |
| `mcp-credential` | A literal credential in an MCP server's `env`, `args`, `headers` or URL, also beside a reference (`abc${NAME}`), in a `Name: value` header argument and in a `NAME=value` argument. Write a reference as `${NAME}`: Claude Code passes a plain `$NAME` on as text, and a pack install converts only `${NAME}` for Codex, so `$NAME` is refused here. A whole reference is fine, in a header also after one short scheme word, and `private-key` and `credentials` options may name a file below one (`${HOME}/.ssh/id`). A secret in a URL path or behind an unknown option is not recognized. |
| `mcp-config` | An MCP configuration that cannot be parsed, has duplicate keys or a wrong shape, or breaks the Agent Plugins `mcp.json` schema. |
| `plugin-manifest` | A plugin manifest that cannot be parsed, has no valid name, uses a reserved name, or points at a component that does not exist. |
| `pack-manifest` | `agentsmith-pack.toml` cannot be parsed or its `schema_version` is not `0`. |

## Advisory checks

Advisory findings never fail the audit. They point at things a reviewer should look at.

- `skill-license-missing` and `skill-compatibility-missing`.
- `skill-body-failure-mode`, `skill-body-steps` and `skill-body-traps`: the review of a
  skill body that the writing-rules skill describes. A good body names the failure it
  prevents, gives steps an agent can run, and lists the tempting moves to avoid with
  their reasons. These checks look for words and shapes, so read the body yourself.
- `skill-body-length`: the body of `SKILL.md` is longer than 500 lines.
- `allowed-tools`: written as a list. The specification uses a space-separated string.
- `line-endings`: CRLF in the frontmatter. Some packaging tools only read LF.
- `yaml-comment`: a ` #` inside a plain value, which YAML reads as a comment.
- `encoding`, `binary-file`: text that is not valid UTF-8, and files checked for size only.
- `plugin-manifest-missing`, `plugin-name-style`, `plugin-unknown-field`, `pack-name-missing`.

## Pack manifest

The pack format is experimental (schema 0) and may change. The audit checks that
`agentsmith-pack.toml` parses and that `schema_version = 0`. It then audits every skill,
plugin and MCP configuration it finds in the folder. `install --pack` is stricter and refuses
any key it does not know:

```toml
schema_version = 0

[pack]
name = "my-pack"                 # lower-case letters, digits and single hyphens
version = "0.1.0"
description = "What the pack is for."
license = "MIT"                  # optional
skills = ["skills/reconcile"]    # optional; by default every skills/<name>/SKILL.md
profile = "profile.md"           # optional; selected with --profile pack:my-pack

[requires]                       # optional; every key is optional
agentsmith = "0.10.0"            # lowest version that works
python = "3.11"
commands = ["soffice"]           # programs the pack starts

[connectors.ledger]              # optional MCP servers
command = "npx"
args = ["-y", "ledger-mcp@1.2.3"]

[[verify]]                       # optional verify phases
label = "reconcile"
command = "{python} .agentsmith/packs/my-pack/checks/reconcile.py"
not_proven = 3                   # optional: this exit code means "nothing wrong, but not proven"
```

**Requirements.** If AgentSmith or Python is older than `[requires]` says, the install stops before it
writes anything. If a program is missing, the install warns and goes on, because the rest of the pack
works without it. `agentsmith doctor` reports both. LibreOffice (`soffice`) counts as present when
`check xlsx` can find it, also when it is not on `PATH`. `requires.python` is compared with the Python
that `{python}` stands for (see below).

Set `requires.agentsmith` to `"0.10.0"` or later when the pack uses `[requires]`, `{python}` or
`not_proven`. AgentSmith 0.9 does not know them. It refuses `[requires]` and `not_proven` as unknown
keys, but it would install a pack with only `{python}`, and that phase would then fail in every run.

**Python.** `{python}` in a verify command is a Python on this machine. When AgentSmith runs from
source or from the copy in a project, it is the Python that runs AgentSmith. The standalone build
cannot run Python files itself, so there it is the first of `python3` and `python` on `PATH` that
starts. If there is none, the install and `agentsmith doctor` say so, and the phase fails before it
starts: verify ends with exit 2 and never counts the phase as passed or as not proven.

Verify fills in the path when the phase starts and quotes it for the shell, also on Windows, where
there is often no `python3`. Write `{python}` as a word of its own, without quotes. `verify.conf`,
the printed output and the receipt keep the placeholder. `python3` still works where the machine has
it.

**Not proven.** Some checks end without a fault and without a proof, for example when the program
that recalculates a workbook cannot start. Such a phase can declare the exit code it uses for that,
from 3 to 125. `agentsmith verify` then prints `[not proven]` for the phase, runs the next phases,
and names the phase in its last line. The run ends with exit 3 and never says that it passed. If any
phase fails, the run fails. Without the declaration every exit code except 0 is a failure, also 3,
because other tools use 3 for errors (pytest: internal error).

**With `scripts/verify.sh`.** The shell runner does not fill in `{python}` and does not know the code
for "not proven". If a pack phase uses either, it stops before the first phase with exit 2 and names
`agentsmith verify`. `--only` still runs the project's own phases.

**Nothing to look at.** A check that finds no work must not look like a proof. Verify sets
`AGENTSMITH_VERIFY_SCOPE` for each phase: `all` in a full run, `pack` with `--pack` and `only` with
`--only`. A useful rule: in a full run, pass and print that nothing was checked, so that a project or
a CI job without such work can still finish. Otherwise use the exit code for "not proven", because
somebody asked for exactly this check.

**In a new project.** `.harness/verify.conf` starts with a phase named `unwired`, which always fails
until you replace it with a check of your project. Verify runs the pack's phases before it, so you see
their results, and the run still ends as failed. The install says so in one line.

**One pack.** `agentsmith verify --pack my-pack` runs only this pack's phases, without `unwired` and
without the project's other checks. Use it in a skill instead of the installed path of a check. Its
last line says that no other check ran, so it never replaces the full `agentsmith verify`.

## Packs

`agentsmith install --profile software-dev --pack ./my-pack` installs a pack into one project.
It first reads the whole folder without following links, checks the manifest, and runs this
audit on exactly those bytes. The connectors are audited as an `.mcp.json` file and the verify
commands as a shell script. Any gating finding stops the install before it writes anything.
So do a path that could leave the pack, a link, and a skill, MCP server or verify phase that the
project already has from somewhere else.

The install also refuses, before any write:

- a connector whose name is already an MCP server at user scope (`~/.claude.json` or the Codex
  `config.toml`), because the pack's server would shadow yours;
- two packs in the same install that use the same connector or skill name;
- a connector that runs a package launcher (`npx`, `pnpm dlx`, `pnpx`, `bunx`, `yarn dlx`,
  `npm exec`, `uvx`, `uv tool run`, `pipx run`) without an exact version such as `name@1.2.3`
  or `name==1.2.3`;
- a connector that runs code written in its own command line, such as `python3 -c`, `node -e`
  or `bash -c`. Put the code in a file in the pack and run that file;
- a line break or control character in a verify command, connector value, description or
  license, because those values end up in line-based files.

**Secrets in connectors.** A pack names the variable and never holds the value. Claude Code expands
`${NAME}` itself. Codex does not, so for Codex the install writes the reference in Codex's own
fields:

| In the pack | In `.codex/config.toml` |
|---|---|
| `env = { LEDGER_ID = "${LEDGER_ID}" }` | `env_vars = ["LEDGER_ID"]` |
| `headers = { Authorization = "Bearer ${LEDGER_LOGIN}" }` | `bearer_token_env_var`, with the variable's name |
| `headers = { X-Team = "${TEAM_ID}" }` | `env_http_headers`, with the variable's name |

When Codex is selected, the install refuses a connector Codex cannot use correctly: a variable passed
on under another name, a reference that is only part of a value or has a default, a reference in the
command, arguments or address, and the `sse` transport. Install such a pack with `--agent claude`.

Install and `--dry-run` print each connector's name and the command it runs, so you can see
what a pack starts. If a step fails after the first write, the install puts every file it
touched back the way it was and stops.

The install writes:

| Where | What |
|---|---|
| `.agentsmith/packs/NAME/` | The pack's files as audited. `--pack NAME` reinstalls from this copy. |
| `.agents/skills/<skill>/` | Each skill; with Claude also `.claude/skills/<skill>/`. |
| `.mcp.json`, `.codex/config.toml` | Each connector, for Claude and Codex. |
| `.harness/verify.conf` | One phase `pack-NAME-LABEL :: command` per `[[verify]]`. |

A later install keeps the pack, reading it from `.agentsmith/packs/NAME/`. If a file in that
copy changed since the install, the install stops and names the file: to accept the change,
install again from the pack's source folder with `--pack PATH --force`.

`--without-pack NAME` and `install --uninstall` remove the pack. When
nothing else changed `.mcp.json`, `.codex/config.toml` or `verify.conf` since, they get their
earlier bytes back. If you changed one of them, only the pack's entries come out, and the file
keeps its line endings and, for `.mcp.json`, its layout. Removal takes out only the servers the
pack wrote: a pack installed for Codex alone never touches a server of the same name in your
`.mcp.json`. A skill or copy you edited stays, with a warning, also when you install the pack
again; so does a pack folder you made into a Git repository. An update rebuilds the
pack from its copy, so it changes no pack file. Updating to a release without pack support
stops before any file changes.

`agentsmith pack lock` writes `.agentsmith/packs.lock.json` with each pack's version and content
digest. While that file exists, an install refuses a listed pack whose files differ from it.
`pack lock --check` exits 1 on a difference and writes nothing. Packs are project-scoped for
now; `--global --pack` is refused.

[`agentsmith export plugin`](36-plugin-export.md) writes a pack as an Agent Plugins folder.

## The report

`--json` prints a version 1 report with `kind`, `target`, `verdict` (`pass`, `fail` or
`incomplete`), `complete`, `inspected` counts, `findings`, `unreadable`, `rules_checked`
and `limitations`. Each finding has `check`, `gating`, `path`, `line` and `message`.
Secret-shaped values are redacted and invisible characters are shown as code points.
`rules_checked` names each external rule the audit follows, its source and the date it
was last checked against that source.

## Limits

- The checks are static. A pass says nothing about what the artifact does when it runs.
- Command recognition is a bounded pattern check, not a shell parser. A command split
  across lines in unusual ways can be missed. Review scripts by hand.
- Binary files are checked for size and padding only.
- Look-alike characters from other alphabets are not reported.

## Sources

The frontmatter and plugin rules were checked on 2026-12-11 against the
[Agent Skills specification](https://agentskills.io/specification), the
[Agent Skills overview](https://platform.claude.com/docs/en/agents-and-tools/agent-skills/overview),
[Claude Code skills](https://code.claude.com/docs/en/skills),
[Claude Code plugins reference](https://code.claude.com/docs/en/plugins-reference),
the skill-creator `quick_validate.py` script in
[anthropics/skills](https://github.com/anthropics/skills) and the
[Agent Plugins 1.0.0 specification](https://agent-plugins.org/specification).
