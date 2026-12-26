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
the report fields may still change between releases. The [pack format](38-pack-format.md) is stable.
A new check can make an artifact that passed today fail later.

`audit-config` is a different command. It checks the configuration of a project you
already use. `audit` checks something you are about to add.

## What it accepts

| Kind | PATH |
| --- | --- |
| `skill` | A folder with `SKILL.md`, or the `SKILL.md` file. |
| `plugin` | A Claude plugin (`.claude-plugin/plugin.json`, or the default folders without a manifest) or an Agent Plugins 1.0.0 or 1.1.0 plugin (`plugin.json` at the root). Every skill, hook file and MCP configuration inside is audited too. |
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
| `path-escape` | A plugin component path that is absolute, uses `..`, or does not start with `./`, or the working folder (`cwd`) of an Agent Plugins MCP server that leaves the plugin. |
| `secret` | Secret-shaped text, found with the same patterns as `agentsmith secret-scan`. The value is never printed. |
| `env-file` | An environment file, recognized by its name in any folder and any letter case: `.env`, `.env.*`, `.env-*`, `.env_*`, `.env~`, `.envrc` and `.envrc.*`, `*.env`, also with an ending such as `.local` or `.bak`, and every file in a folder named `.env`. Sample names are allowed: `example.env`, `sample.env`, `template.env`, and a `.env` name that ends in `example`, `sample`, `template` or `dist`, such as `.env.example`, `.env-example` or `.env.production.example`, but not inside a `.env` folder. The check goes by name only: sample files are not checked for plain passwords, and other settings files such as `.flaskenv` or `.dev.vars` are not covered. The content is never printed. |
| `download-execute` | A command that downloads code and runs it in one step, such as `curl ... \| bash` or `iex (iwr ...)`, in a script, a shell code block, prose, a hook or an MCP launcher. |
| `hook-command` | A hook command that deletes the home folder or the whole disk, uses `sudo` or a similar program, sends a private key or a login file over the network, or decodes hidden code and runs it, such as `base64 -d \| sh` or Python that runs a download. It is checked in hooks only, because a hook starts by itself. A command over 16 KiB fails too. The check knows common spellings only. It reads the command text and does not follow variables or open the script that a hook starts. |
| `package-unpinned` | `npx` or `uvx` without an exact version, in a script, a shell code block, a hook or an MCP launcher. |
| `mcp-credential` | A literal credential in an MCP server's `env`, `args`, `headers` or URL, also beside a reference (`abc${NAME}`), in a `Name: value` header argument and in a `NAME=value` argument. Write a reference as `${NAME}`: Claude Code passes a plain `$NAME` on as text, and a pack install converts only `${NAME}` for Codex, so `$NAME` is refused here. A whole reference is fine, in a header also after one short scheme word, and `private-key` and `credentials` options may name a file below one (`${HOME}/.ssh/id`). A secret in a URL path or behind an unknown option is not recognized. |
| `mcp-config` | An MCP configuration that cannot be parsed, has duplicate keys or a wrong shape, or breaks the Agent Plugins `mcp.json` rules. One of them: `cwd` starts with `./`, `${PLUGIN_ROOT}` or `${PLUGIN_DATA}`. |
| `plugin-manifest` | A plugin manifest that cannot be parsed, has no valid name, uses a reserved name, or points at a component that does not exist. |
| `plugin-hooks` | The `hooks.json` of an Agent Plugins 1.1.0 plugin has something that makes a client skip a hook: another version than `plugin.json`, an unknown event or field, an empty list, or a command that is more than one program name. In a 1.0.0 plugin the file is advisory, because that version has no hooks. |
| `pack-manifest` | `agentsmith-pack.toml` cannot be parsed, or this release does not read its `schema_version`. |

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
- `plugin-manifest-missing`, `plugin-name-style`, `plugin-unknown-field`, `pack-name-missing`,
  `pack-schema-old` (the pack uses schema 0; the message says how to change it).

## Packs

The [pack format](38-pack-format.md) page describes `agentsmith-pack.toml`, and how a pack is installed,
removed and locked. `audit pack` checks the schema number, and audits every skill, plugin and MCP
configuration that it finds in the folder. It does not check every key: `agentsmith install --pack PATH
--dry-run` does, and it also audits the connectors and the verify commands in `agentsmith-pack.toml`.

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

The Agent Plugins rules were checked on 2026-12-26 against the
[Agent Plugins 1.1.0 specification](https://agent-plugins.org/specification) and the schemas of 1.0.0 and
1.1.0. The other frontmatter and plugin rules were checked on 2026-12-11 against the
[Agent Skills specification](https://agentskills.io/specification), the
[Agent Skills overview](https://platform.claude.com/docs/en/agents-and-tools/agent-skills/overview),
[Claude Code skills](https://code.claude.com/docs/en/skills),
[Claude Code plugins reference](https://code.claude.com/docs/en/plugins-reference) and
the skill-creator `quick_validate.py` script in
[anthropics/skills](https://github.com/anthropics/skills).
