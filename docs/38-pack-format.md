# Pack format

A pack is a folder with a file named `agentsmith-pack.toml`. It can add skills, one profile, MCP
connectors and verify phases to a project. This page is the promise for `schema_version = 1`.
AgentSmith 0.11.0 is the first release that reads it. A pack that works with 0.11.0 also installs in every
later release that reads schema 1. [What the promise covers](#what-the-promise-covers) names the limits.

The format is stable. The commands that use it (`install --pack`, `pack lock`, `audit pack`,
`export plugin`) are still experimental, so their options and output may change.

## A complete example

Four files in a folder named `monthly-report`:

**`agentsmith-pack.toml`**

```toml
schema_version = 1

[pack]
name = "monthly-report"
version = "0.1.0"
description = "A check that the lines of the monthly report add up to its total."
license = "MIT"
profile = "profile.md"

[requires]
python = "3.11"

[connectors.ledger]
command = "npx"
args = ["-y", "ledger-mcp@1.2.3"]
env = { LEDGER_ID = "${LEDGER_ID}" }

[[verify]]
label = "totals"
command = "{python} .agentsmith/packs/monthly-report/checks/totals.py"
not_proven = 3
```

**`skills/monthly-report/SKILL.md`**

```markdown
---
name: monthly-report
description: Prepare the monthly report. Use when the lines or the total of the report change.
license: MIT
compatibility: Needs Python 3.11 or later.
---

# Monthly report

A report whose lines do not add up to its total sends a wrong number to its readers.

1. Write the lines to `report/lines.csv` with the columns `item` and `amount`.
2. Write the total from the ledger to `report/total.txt`.
3. Run `agentsmith verify --pack monthly-report` and correct the lines until it passes.

Do not copy the sum of the lines into `report/total.txt`, because the check then compares the lines
with themselves.
```

**`profile.md`**

```markdown
## Monthly report

Run `agentsmith verify --pack monthly-report` before you say that the report is finished.
```

**`checks/totals.py`**

```python
import csv
import os
from decimal import Decimal
from pathlib import Path

lines, total = Path("report/lines.csv"), Path("report/total.txt")
if not lines.exists() or not total.exists():
    print("totals: no report to check")
    raise SystemExit(0 if os.environ.get("AGENTSMITH_VERIFY_SCOPE") == "all" else 3)
with lines.open(encoding="utf-8", newline="") as handle:
    found = sum((Decimal(row["amount"]) for row in csv.DictReader(handle)), Decimal(0))
wanted = Decimal(total.read_text(encoding="utf-8").strip())
print(f"totals: the lines add up to {found}, the total is {wanted}")
raise SystemExit(0 if found == wanted else 1)
```

Check it, install it and run its check:

```sh
agentsmith audit pack ./monthly-report
agentsmith install --profile software-dev,pack:monthly-report --pack ./monthly-report
agentsmith verify --pack monthly-report
```

## The keys

AgentSmith refuses a pack that breaks a rule below. It does so before it writes anything, and the
message names the key. An unknown key is an error too, so a typing error never passes in silence.
`install --pack PATH --dry-run` checks all rules without installing. `audit pack` checks the number,
the skills and the connectors it finds as files, but not every key.

At the top of the file:

| Key | Type | Rule |
|---|---|---|
| `schema_version` | whole number, required | `1` |

**`[pack]`**, required:

| Key | Type | Rule |
|---|---|---|
| `name` | text, required | 1 to 64 lower-case letters, digits and single hyphens, such as `my-pack` |
| `version` | text, required | three numbers, such as `0.1.0`; `-rc.1` or `+build` may follow |
| `description` | text, required | one line, 1 to 1,024 characters |
| `license` | text | one line |
| `skills` | list of text | folders in the pack that hold a `SKILL.md`. Without the key: every `skills/<name>/SKILL.md`. The folder's name follows the rule for `name`, and occurs once |
| `profile` | text | one `.md` file in the pack, UTF-8, at most 256 KiB. It is used when a person selects `--profile pack:NAME` |

**`[requires]`**, optional:

| Key | Type | Rule |
|---|---|---|
| `agentsmith` | text | the lowest AgentSmith version that works, such as `0.12.0` |
| `python` | text | the lowest Python version that works, such as `3.11` |
| `commands` | list of text | programs that the pack starts, such as `soffice`, each once |

If AgentSmith or Python is too old, the install stops. If a program is missing, the install warns and
goes on, because the rest of the pack works without it. `agentsmith doctor` reports both. LibreOffice
(`soffice`) counts as present when `check xlsx` can find it, also when it is not on `PATH`. You do not
need `agentsmith = "0.11.0"`: the schema number already says that.

**`[connectors.NAME]`**, optional, one table for each MCP server. `NAME` has 1 to 64 letters, digits,
`-` and `_`. A connector has either a `command` or a `url`:

| Key | Type | Rule |
|---|---|---|
| `command` | text | the program. No `sudo`, no code in the command line (`python3 -c`, `node -e`, `bash -c`, `cmd /c`) |
| `args` | list of text | with `command`. A package that a launcher such as `npx` or `uvx` runs has an exact version: `name@1.2.3` or `name==1.2.3` |
| `env` | table of text | with `command` |
| `url` | text | starts with `https://` |
| `type` | text | with `url`: `http` (used when the key is missing) or `sse` |
| `headers` | table of text | with `url` |

Every value is one line. Write a secret as `${NAME}`, never as its value.

**`[[verify]]`**, optional, one entry for each phase:

| Key | Type | Rule |
|---|---|---|
| `label` | text, required | 1 to 64 lower-case letters, digits, `-` and `_`, starting with a letter or digit; different in each entry |
| `command` | text, required | one line, at most 2,000 characters |
| `not_proven` | whole number | an exit code from 3 to 125 |

The pack as a whole has at most 2,000 files and 20 MiB. It holds no links and no file with
secret settings, such as `.env`, `.env.local` or `.envrc`; an `.env.example` is fine. File names use
forward slashes, do not differ only in case, and can be stored on Windows.

## How a check runs

A check runs in the project's root folder. The pack's files are in `.agentsmith/packs/NAME/`. Exit 0 is
a pass, and every other code is a failure, except the one in `not_proven`.

**`{python}`** is a Python on the person's machine. Verify fills in its path when the phase starts and
quotes it for the shell, also on Windows, where there is often no `python3`. Write it as a word of its
own, without quotes. `verify.conf`, the printed output and the receipt keep the placeholder. `python3`
still works where the machine has it. Which Python it is depends on how AgentSmith runs:

- From source or from the copy in a project: the Python that runs AgentSmith.
- From the standalone program, which has no Python to share: the first of `python3` and `python` on
  `PATH` that starts. If there is none, the install warns and `agentsmith doctor` reports it. The phase
  then does not start, and verify ends with exit 2. That is neither a pass nor "not proven".

`requires.python` is compared with the same Python.

**`not_proven`** is for a check that can end without a fault and without a proof, for example when the
program that recalculates a workbook cannot start. `agentsmith verify` then prints `[not proven]`,
runs the next phases, and names the phase in its last line. The run ends with exit 3 and never says
that it passed. If any phase fails, the run fails. Without the key, 3 is a failure like any other code,
because other tools use it for errors (pytest: internal error).

**`AGENTSMITH_VERIFY_SCOPE`** says which run the check is part of:

| Value | Run |
|---|---|
| `all` | the full `agentsmith verify` |
| `pack` | `agentsmith verify --pack NAME` |
| `only` | `agentsmith verify --only TAG` |

Use it when there is nothing to check, because an empty check must not look like a proof. In a full
run, pass and print that nothing was checked, so that a project without such work can still finish.
Otherwise use the `not_proven` code, because somebody asked for exactly this check. The example does
this.

**One pack.** `agentsmith verify --pack NAME` runs only this pack's phases. Use it in a skill instead of
the installed path of a check. Its last line says that no other check ran, so it never replaces the
full `agentsmith verify`.

**In a new project,** `.harness/verify.conf` starts with a phase named `unwired`, which always fails
until you replace it with a check of your project. Verify runs the pack's phases before it, so you see
their results, and the run still ends as failed. The install says so in one line.

**With `scripts/verify.sh`.** The shell runner does not fill in `{python}` and does not know
`not_proven`. If a pack phase uses either, it stops before the first phase with exit 2 and names
`agentsmith verify`. `--only` still runs the project's own phases.

## What the promise covers

- **Stays:** every key, type, limit and meaning on this page. A limit may become higher.
- **May be added without a new number:** a new optional key or table, or a new value of a key. An older
  release refuses a pack that uses it. So set `requires.agentsmith` to the release that added it. When
  an older release refuses a key or a value, its message then names that version. It cannot do so when the
  file is not valid TOML or when `schema_version` is not a whole number.
- **Needs a new number:** a key that is removed, a lower limit, or another meaning.

These parts are not promised, and a pack must not depend on them:

- the [audit](34-artifact-audit.md). A new check can refuse a pack that passed before;
- the skills, MCP servers and package launchers that AgentSmith knows. A new AgentSmith skill can have the
  name of yours;
- how a connector is written for each client, and which connectors a client can use;
- the text of messages, the lines in `verify.conf`, the lock file and the install records;
- what [`export plugin`](36-plugin-export.md) carries.

## Other numbers

**Schema 0** was the experimental format of AgentSmith 0.9 and 0.10. AgentSmith 0.11 and 0.12 still read
it. A later release may stop, and its release notes will say so. `install --pack` with a folder and
`audit pack` say in one line how to change the file: write `schema_version = 1`. All keys stay as they
are. The change gives the pack new content, so raise its `version`; a project with a lock file then
needs `agentsmith pack lock`. A schema 0 pack that is already installed keeps working, also with its
lock. You can remove an installed pack whatever its number is.

**Schema 1** is read for at least two minor releases after the first release that reads a schema 2.

**A higher number** than the release knows is refused before its keys are read. The message names the
version in `requires.agentsmith` when it is higher than the running one, and asks for an update
otherwise.

**AgentSmith 0.9 and 0.10** refuse a schema 1 pack before they write anything. Both print this line:

```text
[error] Pack refused before any write: agentsmith-pack.toml schema_version must be the integer 0
```

AgentSmith 0.9 does not know `[requires]`. It prints this line instead for every pack with that table,
whatever its number is:

```text
[error] Pack refused before any write: agentsmith-pack.toml has unknown key(s): requires (schema 0)
```

The fix is to update AgentSmith. Neither line names the version that the pack needs, so write "needs
AgentSmith 0.11.0 or later" in your pack's README.

## Installing, removing and locking

`agentsmith install --profile software-dev --pack ./my-pack` installs a pack into one project.
It first reads the whole folder without following links, checks the manifest, and runs the
[audit](34-artifact-audit.md) on exactly those bytes. The connectors are audited as an `.mcp.json`
file and the verify commands as a shell script. Any gating finding stops the install before it writes
anything.
So do a path that could leave the pack, a link, and a skill, MCP server or verify phase that the
project already has from somewhere else.

The install also refuses, before any write:

- a connector whose name is already an MCP server at user scope (`~/.claude.json` or the Codex
  `config.toml`), because the pack's server would shadow yours;
- two packs in the same install that use the same connector or skill name;
- a connector that runs a package launcher (`npx`, `pnpm dlx`, `pnpx`, `bunx`, `yarn dlx`,
  `npm exec`, `uvx`, `uv tool run`, `pipx run`) without an exact version such as `name@1.2.3`
  or `name==1.2.3`;
- a connector that runs code written in its own command line, such as `python3 -c`, `node -e`,
  `bash -c` or `cmd /c`. This includes `cmd /c npx name@1.2.3`: use `npx` itself as the `command`. Put
  other code in a file in the pack and run that file;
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
