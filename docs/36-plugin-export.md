# Export a pack as a plugin

`agentsmith export plugin` turns an AgentSmith pack into an
[Agent Plugins](https://agent-plugins.org) folder, a portable format that several agent tools read.
The command is experimental, like the pack format itself.

```sh
agentsmith export plugin ./my-pack --output ./my-plugin
```

The command first reads and audits the pack the way `install --pack` does. A finding that would
stop an install stops the export. `--output` must name a folder that does not exist yet, outside
the pack, so no file of yours is replaced. Exit 0 means the plugin was written; exit 2 means the
export was refused and nothing was written.

The copy that `install` puts in a project can export too. It does not hold the skills AgentSmith
ships, so it cannot tell you that a skill or connector has a name `install --pack` would refuse;
the output says so.

## What the plugin holds

| From the pack | In the plugin |
|---|---|
| `name`, `version`, `description`, `license` | `plugin.json` |
| Each skill | `skills/<skill>/`, byte for byte |
| Each connector | An entry in `mcp.json`, except the ones described below |
| `LICENSE` and `NOTICE` files at the pack's root | The same files |

The same pack gives the same file bytes on Linux, macOS and Windows. The executable bit of a
script is kept on Linux and macOS; Windows has none.

## What a plugin cannot carry

The output has one `Not carried` line for each of these:

- **The profile overlay.** The format has no place for standing rules.
- **Verify phases.** The format has no place for checks. Whoever installs the plugin gets the
  skills without the checks that `agentsmith verify` would run.
- **Other pack files**, such as the scripts the verify phases run.
- **A connector that runs a project file**, for example `.agentsmith/packs/my-pack/server.js` or
  `./server.js`. A plugin's server starts in the plugin folder, where that file is missing. A bare
  file name such as `server.js` is not recognized, so check those connectors yourself.

A `Note` line names each skill line that mentions a path under `.agentsmith/`. The description in
`plugin.json` is the pack's own; if it promises a profile or checks, edit it before you share the
plugin.

## Secrets

Everyone who gets a plugin can read every file in it. The export therefore accepts only an
environment reference as the value of an `env` or `headers` entry: `${NAME}`, or in a header
`Bearer ${NAME}` (also `Basic` and `Token`). Any other value is refused, also a harmless one such
as `info`, because no check can tell a setting from a secret every time. The audit also refuses
credentials it recognizes in a connector's arguments and URL. It cannot recognize every one, so
read those before you share a plugin.

Agent Plugins clients replace only `${PLUGIN_ROOT}` and `${PLUGIN_DATA}`. They pass any other
reference to the server as plain text: Codex 0.180.0 started a test server with the text
`${LEDGER_TOKEN}` as its token. A `Note` line names each such reference. Whoever installs the
plugin sets the real value in their own client.

## Which tools read it

| | Codex | Claude Code |
|---|---|---|
| Manifest | `plugin.json` | `.claude-plugin/plugin.json`, optional |
| Skills | `skills/` | `skills/` |
| MCP servers | `mcp.json` | `.mcp.json` |

Claude Code finds the skills in an exported folder. It does not read the exported `plugin.json`
or `mcp.json`, and `claude plugin validate` checks only the skills there: version 2.1.358 passed
a folder whose two JSON files were broken. Use `agentsmith audit plugin FOLDER` to check all
three parts.

The export writes format version 1.0.0. Version 1.1.0 is published too, but it adds only parts a
pack does not have, and Codex 0.180.0 refuses to install a plugin that declares it.

## Sources

Checked on 2026-12-25: the Agent Plugins specification
[1.0.0](https://github.com/agentplugins/agent-plugins-spec/blob/v1.0.0/spec/1.0.0.md) and
[1.1.0](https://agent-plugins.org/specification), the
[Agent Skills specification](https://agentskills.io/specification), the
[Claude Code plugins reference](https://code.claude.com/docs/en/plugins-reference) and the
[Codex plugin guide](https://developers.openai.com/codex/plugins/build).
