# Hooks

Two kinds live here:
- **Claude Code and Codex session hooks** (this file, below) — handoff automation and UI reminders,
  installed globally for the selected runtime, and the optional
  [tool-call guard](#tool-call-guard) (`guard.py`), which also covers FreeHand.
- **Git guardrails** (`hooks/git/`) — pre-commit / commit-msg / pre-push checks, installed per repo
  via `scripts/install-git-hooks.sh`. See the **Git guardrails** section at the bottom.

## Handoff hooks

The keyword hook automates the harness's handoff discipline (core/50) in both Claude Code and
Codex: bring work to a safe state and emit a recall prompt before a session ends mid-edit. The
same script understands each runtime's `UserPromptSubmit` payload and emits its expected context
shape.

Install the native hook set for the selected platform with:

```bash
./setup.sh --platform claude --with-handoff-hooks
./setup.sh --platform codex  --with-handoff-hooks
./setup.sh --platform both   --with-handoff-hooks
```

Both clients receive absolute commands pointing at the installed Python runtime. Claude stores hook
definitions in `settings.json`; Codex stores them in `$CODEX_HOME/hooks.json`. Both merges are
idempotent and preserve unrelated hooks. Codex requires a one-time trust review after installation:
open `/hooks`, inspect the definitions, and approve them.

## What you get

These hooks automate the **cue inside the current session**, not the session transition itself.
The keyword hook injects the handoff protocol, and Claude's Stop hook can prevent one stop long
enough for the agent to run it. Neither hook proves that the tree is safe, verifies the handoff
note, or opens a fresh context. Complete the safe-state + note steps, then start a fresh chat with
the generated kickoff block. A controller that verifies those steps and creates the successor
session would be a separate rollover orchestrator; it is not part of the current hook set.

### 1. `handoff-on-keyword.sh` — UserPromptSubmit — **reliable**
When your prompt contains **"handoff"** or **"wrap up"**, it injects the handoff protocol
(safe-state → handoff note → paste-ready recall prompt). This is the path to trust: it keys off
the prompt text, which the hook always receives. This is the recommended primary trigger.

### 2. `context-budget-nudge.sh` — Stop — **best-effort / experimental**
Claude Code only. This hook is not installed for Codex because it depends on Claude's status line;
Codex therefore gets the reliable keyword hook, but no percentage-triggered handoff.

Percentage automation is **disabled by default** because no occupancy percentage is a reliable
quality boundary across models and tasks. Set `HANDOFF_PCT_THRESHOLD` to an integer from 1–100 to
enable a user-calibrated cue. When context **used** reaches that value, the hook nudges **once per
session** toward a handoff. Treat the value as a personal workflow heuristic: calibrate it on the
models, tasks, and conversation histories you actually use. When a valid threshold signal exists,
the Stop response blocks that stop once and returns the handoff reason to the agent. It still does
not execute or verify the handoff itself.

Existing installations that relied on the former implicit 30% value become silent after updating
unless `HANDOFF_PCT_THRESHOLD` is explicitly set. The status-line gauge and reliable keyword hook
continue to work without that variable.

> **Honest caveat.** No Claude Code hook receives the live context-% — only the **statusline**
> does. So this hook reads the % that AgentSmith's installed `agentsmith-statusline.py` writes to a temp file
> (`$TMPDIR/claude-ctx-<session>.pct`). That makes it inherently fragile: the file can be stale
> (the statusline hasn't re-rendered since the last turn) or missing (statusline not installed).
> Files older than 300 seconds are ignored; `HANDOFF_SIGNAL_MAX_AGE_SECONDS` can set a 1–3600
> second freshness window.
> The dependable signals remain the **"handoff" keyword** above and the **human-watched
> `ctx:NN%` gauge** in the status line. Treat this as a backstop, not a guarantee. Full
> feasibility and automatic-rollover decisions are retained in the private project archive.

## Manual wiring

If you'd rather edit `settings.json` yourself instead of `--with-handoff-hooks`:

```json
{
  "hooks": {
    "UserPromptSubmit": [
      { "hooks": [ { "type": "command", "command": "bash ~/.claude/hooks/handoff-on-keyword.sh" } ] }
    ],
    "Stop": [
      { "hooks": [ { "type": "command", "command": "bash ~/.claude/hooks/context-budget-nudge.sh" } ] }
    ]
  }
}
```

Keep only the `UserPromptSubmit` entry if you want the reliable half without the experimental one.
To enable the experimental hook, export a calibrated `HANDOFF_PCT_THRESHOLD` before starting Claude
Code; an unset or invalid value fails open and produces no cue.

Codex uses the same event in `$CODEX_HOME/hooks.json`; setup writes an absolute, safely quoted
command because `CODEX_HOME` may contain spaces. A minimal definition is:

```json
{
  "hooks": {
    "UserPromptSubmit": [
      { "hooks": [ { "type": "command", "command": "bash \"/absolute/path/to/CODEX_HOME/hooks/handoff-on-keyword.sh\"" } ] }
    ]
  }
}
```

After adding or changing a Codex command hook, review it through `/hooks`; Codex skips untrusted
non-managed hooks.

Hook schemas can shift between runtime versions — if a hook seems inert, check the current hook
docs. The scripts fail safe: no `jq`, bad input, or stale signal is a no-op, never a blocked prompt.

---

## UI design-system nudge (`ui-design-reminder.sh`) — PreToolUse — opt-in

A third session hook, for the `software-dev` profile's design-system discipline. It recognizes
Claude `Edit`/`Write`/`MultiEdit` file paths and every affected path in a Codex `apply_patch`. On a
**UI file** (`*.tsx *.jsx *.vue *.svelte *.css *.scss *.less *.astro`, or a path under
`components/`/`ui/`) it injects a **once-per-session**, **non-blocking** reminder to consult
`DESIGN.md`. It self-gates on a project-root `DESIGN.md` and returns only PreToolUse
`additionalContext`: it never blocks or auto-approves the edit. Unknown or malformed patch input
is a silent no-op.

Install it at setup with `--with-ui-design-hook` (the wizard lists it under advanced capabilities):

```bash
./setup.sh --profile software-dev --design-system stub --with-ui-design-hook   # DESIGN.md + the hook
```

Or wire it by hand (global `~/.claude/settings.json`):

```json
{
  "hooks": {
    "PreToolUse": [
      { "matcher": "Edit|Write|MultiEdit",
        "hooks": [ { "type": "command", "command": "bash ~/.claude/hooks/ui-design-reminder.sh" } ] }
    ]
  }
}
```

For Codex, put the equivalent entry in `$CODEX_HOME/hooks.json` with matcher `^apply_patch$` and
an absolute command path to `$CODEX_HOME/hooks/ui-design-reminder.sh`, then approve it through
`/hooks`.

Non-regression tests: `bash scripts/test-handoff-on-keyword.sh`,
`bash scripts/test-context-budget-nudge.sh`, and `bash scripts/test-ui-design-reminder.sh`. They
exercise both runtime schemas, fail-open and threshold behavior, once-per-session behavior, and
Codex add/update/delete/multi-file patches.

## Tool-call guard

The guard checks each tool call before it runs and blocks the risky ones. It is off by default.

```bash
agentsmith install --profile software-dev --with-guard     # a new project install with the guard
agentsmith install --with-guard                            # add it to a project already installed
agentsmith install --global --agent claude,codex,freehand --with-guard   # every session of these clients
agentsmith install --without-guard                         # take it out again; add --global for the user-wide one
```

**It is a tripwire, not a boundary.** The guard reads the command or file path that an agent is about
to use and compares it with a few rules. A command it cannot see through, such as a script written to
disk and then run, passes. The client's sandbox or a container is the boundary, and it stops what the
guard misses ([safety model](../docs/15-safety-model.md)).

The rules live in `.agentsmith/guard-policy.json` (`~/.agentsmith/` for `--global`):

| Rule set | Default | What it blocks |
|---|---|---|
| `destructive-git` | deny | `reset --hard`, `clean`, forced or deleting pushes, `branch -D`, history rewrites, checkouts that throw work away |
| `outside-write` | deny in a project, off for `--global` and for OpenClaw and Hermes | edits and shell writes outside the project folder and the temporary folder: redirections, and the paths that `rm`, `rmdir`, `unlink`, `shred`, `mv` (every operand), `cp`, `install`, `ln` and `rsync` (the destination, or the `-t` folder), `touch`, `mkdir`, `truncate`, `chmod`, `chown`, `chgrp`, `tee`, `dd of=`, `sed -i`, `perl -i` and `find` with `-delete` or `-exec rm` change, and the files a patch given to `apply_patch`, `patch`, `git apply` or `git am` names. `~`, `$HOME`, `$TMPDIR`, `$PWD`, a variable set from `$(mktemp)` and a `for` variable over plain words are resolved; any other variable or command output in such a path is blocked, since the guard cannot check it. A `cd` or `pushd` earlier in the same command moves where relative paths point; after one the guard cannot follow, a relative path is blocked. `xargs` running one of these commands is blocked, because its paths come from input the guard cannot see, unless a copy names a fixed destination |
| `secret-exposure` | deny | reading `.env` files, private keys, `~/.ssh/`, cloud and GitHub credentials, the OpenClaw and Hermes configuration and its backups, also through a wildcard such as `cat ~/.aws/*`, through the `glob` of Claude's Grep or as an upload with Artifact or Projects; dumping the environment |
| `mcp-write` | ask | MCP tools the policy marks as write tools (Claude asks the person, Codex blocks); tools marked destructive are blocked |
| `guard-integrity` | always on | changes to the policy, the hook files and the guard, and agent calls of `--with-guard`, `--without-guard`, uninstall, `update apply` and `update rollback` |

The hook files include the Codex and FreeHand files in `CODEX_HOME` and `FREEHAND_HOME`. The install
writes the ones it found into the policy's `protected_paths` list, so they stay protected when a
client starts the hook without those variables. Add your own files to that list if you want. A
`secret_paths` list in the policy does the same for `secret-exposure`: each file in it, and a copy next
to it such as `name.bak`, cannot be read.

How the guard is wired:

| Client | Where | Shape |
|---|---|---|
| Claude Code | `.claude/settings.local.json` (`~/.claude/settings.json` for `--global`) | `PreToolUse`, no matcher, so every tool including MCP tools; `"onFailure": "block"` |
| Codex | `.codex/hooks.json` (`$CODEX_HOME/hooks.json` for `--global`) | `PreToolUse`, matcher `*`: shell, `apply_patch` and MCP tools |
| FreeHand | `$FREEHAND_HOME/config.json`, `--global` only | `pre_bash`; FreeHand's only tool is bash |
| OpenClaw (experimental) | a plugin named in `openclaw.json` | `before_tool_call`, every tool ([setup](../docs/37-personal-assistants.md)) |
| Hermes (experimental) | a plugin in `~/.hermes/plugins`, enabled in `config.yaml` | `pre_tool_call`, every tool |

The hook command holds paths on this machine, so a project's Claude guard goes in
`.claude/settings.local.json`, the file Claude Code keeps for one person. Codex has no such file
for a project, so its guard stays in `.codex/hooks.json`. The install names either file when Git
would commit it; add it to `.gitignore`. A guard hook found in `.claude/settings.json` moves to the
local file on the next `--with-guard`, and uninstall looks for it there too.

Claude Code and Codex run hooks outside their sandbox, with your full rights. The sandbox lets an
agent write the project and the temporary folder, so the guard code a hook runs is kept elsewhere:
`~/.agentsmith/guard/<digest>/guard.py` and `guard_core.py`, for project and `--global` installs. The
folder is named by the SHA-256 of the two files, so projects share it and each release gets its own.
In the default configuration neither client's sandbox lets a command write there; see the
[safety model](../docs/15-safety-model.md#the-guard-and-the-client-sandbox) for what changes that. The
hook runs the base Python that the installing Python resolves to, never one in a virtual environment,
the temporary folder or the project; if there is none, the install stops and says so. The `.agentsmith/guard.py` copy in a project serves its
`agentsmith` command; no hook runs it.

The hook command carries the policy's SHA-256. If the policy changes after install, the guard blocks
every call until you pin the new policy with `agentsmith install --with-guard` from a terminal. The
guard also blocks when it cannot read its policy, its input or itself. Every decision adds one line to
`.agentsmith/logs/guard-events.jsonl` with the rule and the action, never the command text. When
`logs/` or `.agentsmith/` is a symbolic link, the guard writes no log line, because the hook runs
outside the sandbox and the link could point anywhere.

`guard-integrity` and `secret-exposure` follow a path through the command text: `cd`, `cd -`, `pushd`,
`popd` and `( )`, `Set-Location`, `env -C`, the variables a POSIX shell text sets (`D=…`, `export`,
`for`), `$HOME` and `$(pwd)`. Variables set in PowerShell or cmd syntax are not followed. So
`cd .claude && rm settings.json` and `D=~/.ssh; cat $D/config` are blocked. After a `cd` to a folder
the text does not name, such as `cd "$DIR"`, only names that belong to the guard are blocked:
`guard-policy.json`, `guard-events.jsonl` and `settings.local.json` (for OpenClaw and Hermes also
`openclaw.json`, `.hermes/config.yaml` and `.env` in both folders, and a delete or move of `.openclaw`, `.hermes`,
`.hermes/plugins` or `agentsmith-guard`). `cd "$DIR" && echo x > settings.json`
is allowed, because most projects have files with that name; `cd "$DIR/.claude" && echo x > settings.json`
is blocked.

The guard reads the file names in a patch: in the Codex `apply_patch` tool, and in the shell for
`apply_patch`, `patch`, `git apply` and `git am`. It respects `-p`, `-d` and `--directory`, and finds the
patch in an argument, a here-document, a pipe, or a file or variable that the same command writes.

A `find` that deletes, moves or edits files (`-delete`, `-exec rm`, `-exec mv`, `-exec sed -i`) is blocked when
its folder, names, paths, type and depth can reach a protected file: `find .claude -delete`,
`find . -name settings.json -delete`. `find .claude -name '*.bak' -delete` passes.

Know these limits before you rely on it:

- A path the text does not spell out passes: a name read from input (`ls | xargs rm`), an array, a
  script argument, or a name a program builds. So does a file written by a tool the guard does not
  know as a writer (`curl -o`, `tar -x`, `sponge`, `prettier --write`).
- A patch that the text does not show passes: `git apply fix.diff`, `git apply *.diff`, `curl … | patch -p1`.
  So does one the guard cannot connect to the command: a function or a variable as the command name
  (`A=apply_patch; $A <<'EOF'`), a process substitution (`patch -p1 < <(cat <<'EOF' …)`), `"$(cat p.txt)"`, a
  patch file that is moved or copied first, a patch read with `read`, and one that goes through a variable
  into a file (`P=$(cat <<'EOF' …); echo "$P" > f.diff; git apply f.diff`). A damaged diff after a stray
  `@@` line can also hide a file name from the guard that macOS `patch` still finds.
- `git apply --unsafe-paths` can change a file outside the project that the guard does not see: a name such as
  `b//full/path`, or `../../x` after `git -C "$REPO"`. Without that option Git refuses such names.
- After a folder the text does not name (`git -C "$REPO" apply`, `cd "$DIR" && patch -p1`), a patch is blocked
  only for the guard's own names and for full paths outside the allowed folders.
- Several patches in one command may name about 3,000 files together (10,000 names, since a name can count
  more than once); more is blocked. A single patch has no such limit.
- These forms still pass:
  - text that Codex types into a shell that is already open (its `write_stdin` tool): Codex sends no hook for it;
  - PowerShell and cmd variables: `$d='.claude'; Remove-Item $d\settings.json`, `%D%\settings.json`;
  - a `cd` before `&` in cmd, where `&` runs the commands in order: `cd .claude & del settings.json`. The
    guard reads `&` as a POSIX shell does, where such a `cd` has no effect on the next command;
  - brace lists: `rm .claude/settings.{json,local.json}`;
  - a wildcard in the folder of a `cd`: `cd .cla* && rm settings.json`;
  - a broad `find` from a folder above the protected ones, which names none of them:
    `find . -type f -mtime +30 -delete`, `find . -name '*.json' -delete`; a `find` with `-regex`; and one that
    hands its files to a script or a pipe (`-exec sh -c 'rm "$1"' _ {} \;`, `find .claude | xargs rm`);
  - a `find` that names its files with a wildcard (`find .claude/* -delete`) or with `-f`, one that only reaches
    the logs in `.agentsmith/logs`, and one with `-exec` and `tee`, `chmod`, `env rm` or a script language
    (for OpenClaw and Hermes, `-regex`, `chmod` and a `cp` onto the file are blocked in their folders and the
    protected ones);
  - a broad `find` from a folder above the secret ones that reads what it finds:
    `find . -type f -exec grep -l TODO {} +`. One that starts in `~/.ssh`, `~/.aws` or a similar folder, or names
    a secret file, is blocked (`find src -name .env -exec cat {} +`);
  - a loop over `*.json` after a `cd` that writes with `>`: `for f in *.json; do echo > $f; done`
    (with `rm "$f"` it is blocked);
  - a `cd` in a function body, for the commands after the call: `f() { cd .claude; }; f; rm settings.json`;
  - a name put together inside program text: `os.remove('.cla' + 'ude/settings.json')`.
- A loop or `if` that runs in the background still moves the folder for the commands after it, so
  `for i in 1; do cd .claude; done & rm settings.json` is blocked although the `cd` has no effect there.
- Paths are followed only in a command of at most 100,000 characters, and only for a fixed number of
  steps. Past either limit the guard reads each path as written, from the folder the call starts in.
  Reading the command itself has no limit, so a very long one can delay the call. On a laptop, most texts
  of 100,000 characters took under 1 second and the slowest about 4. Texts of 1,000,000 characters took up
  to 34 seconds, which is more than the hook's timeout of 30 seconds.
- Claude Code needs version 2.1.295 or newer for `onFailure`. With an older version, a guard that
  cannot start lets the call through. `agentsmith doctor` warns (`guard-client-too-old`).
- Codex reads a project's `.codex/hooks.json` only in a project you trust, and runs a hook only
  after you approve it in `/hooks`; until then the guard does nothing. Codex lets the call through
  when a hook fails. Its hooks do not see hosted tools such as web search. `agentsmith doctor` lists these as `guard-codex-trust-review` and
  `guard-codex-fail-open`.
- FreeHand reads hooks only from its user configuration, so a project install cannot guard it.

Without `--profile`, `--with-guard` and `--without-guard` change only the guard of the installation in
that scope, for the clients it records, and install nothing else. `--agent` may name only clients
the installation lists; for another one, the command stops and shows the install that adds it.
The first `install --global --with-guard` also writes the user-wide rules. A re-pin reaches every guard hook that uses the policy.
Without `--agent`, `--without-guard` and uninstall take the guard out of every client in that scope.

`install --without-guard` and uninstall remove only what the guard wrote. A settings file that has not
changed since the install goes back to its exact earlier bytes, and a file the guard created is
deleted. If you changed the file in between, only the guard's entry is removed and your change stays.
An edited policy is kept. The shared folder in `~/.agentsmith/guard/` stays, because other projects
may use it; delete it by hand when no guard uses it. `update` keeps each hook on the runtime it had;
`install --with-guard` moves it to the current one. `agentsmith doctor` shows a `guard` row per client
and reports a missing runtime, a runtime whose files no longer match their folder name
(`guard-runtime-altered`), a hook that still runs the project copy (`guard-runtime-in-project`) or an
older runtime (`guard-runtime-outdated`), a policy that no longer matches its hash, or a hook that does
not block on failure.

Tests: `python3 scripts/test-guard.py` (rules and the fail-closed matrix) and
`python3 scripts/test-guard-install.py` (install, doctor and removal).

---

## Git guardrails (`hooks/git/`)

The supported installer path is deliberately narrow:

```bash
./setup.sh --agent native --profile software-dev --with-hooks --target .
```

It installs only a thin pre-commit dispatcher to the Python `agentsmith secret-scan` command. If a
foreign pre-commit hook exists, setup preserves it and prints the command to integrate manually;
it never overwrites foreign hook logic.

The older shell hook bundle remains available as an explicit manual tool. It is not installed by
`--with-hooks`:

```bash
./scripts/install-git-hooks.sh --minimal                    # secret scan only
./scripts/install-git-hooks.sh --protect-main --conventional
./scripts/install-git-hooks.sh --branch-naming --tests-green
./scripts/install-git-hooks.sh --all
```

That manual installer manages `.git/hooks/{pre-commit,commit-msg,pre-push}` and recognizes its own
legacy markers. Review those scripts before opting in; protect-main, conventional commits,
branch-naming, and tests-green are not part of the current Python install contract.

| Guardrail | Git hook | Default | What it does |
|-----------|----------|---------|--------------|
| **secret-scan** | pre-commit | always | No live secrets in a commit (Rule 8). |
| **protect-main** | pre-commit | recommended | Refuse commits on `main`/`master` — branch first. (The very first commit, before the branch is born, is allowed.) Override `PROTECTED_BRANCHES`. |
| **conventional-commit** | commit-msg | recommended | Subject must be `type(scope): why`. Merge/revert/fixup pass. Override `CC_TYPES`. |
| **branch-naming** | pre-push | opt-in | Branch must match `BRANCH_PATTERN` (default `you/ai-123-slug`) so PRs auto-link. Base branches exempt. |
| **tests-green** | pre-push | legacy opt-in | Runs the legacy `scripts/verify.sh`; new installs should call `agentsmith verify`. |

Every guardrail is bypassable for a single commit/push with `--no-verify` (use sparingly), and each
fails safe. They're plain scripts — test one directly, e.g. `hooks/git/conventional-commit.sh msg.txt`.

Installation previews disclose hook effects and persist the selected effect versions. See [capability selection](../docs/local-capabilities.md).

`memory-startup` is separately selected. Its scoped `SessionStart` registration matches startup/resume only; it supplies local references through `hookSpecificOutput.additionalContext`, with a two-second watchdog. See [memory limits and selection](../docs/project-memory.md).

## Firing log — track every workaround, delete it when it stops firing

A hook is a workaround for something the model or the client does not do on its own. When the
underlying gap closes, the hook keeps costing time and context but no longer acts. To make that
visible, every shipped hook appends one JSON line when it actually acts (nudges, blocks or adds
context). A hook run that does nothing writes nothing.

- **Where:** `<runtime root>/.agentsmith/logs/hook-events.jsonl`, that is, beside the installed
  runtime: the project's `.agentsmith/` for a project install, `~/.agentsmith/` for a global one.
  The `logs/` folder carries its own `.gitignore`, so the log never shows up in `git status`.
  The shell guardrails in `hooks/git/` log to `<repo>/.agentsmith/logs/` only when
  `<repo>/.agentsmith/` exists. A runtime run from a source checkout does not log.
- **What:** `{"ts", "hook", "event", "outcome"}` only, for example
  `{"ts":"2026-10-26T09:00:00Z","hook":"handoff-on-keyword","event":"UserPromptSubmit","outcome":"nudged"}`.
  No prompt text, file paths, commit messages or secrets.
- **Size:** once the log passes 64 KiB, the next Python hook keeps its newest half. The shell
  guardrails only append, and stop appending at 128 KiB.
- **Failure and safety:** a log that cannot be written is skipped; the hook still runs and returns
  as before, even on a full disk. A cloned repository controls `.agentsmith/`, so the hooks write
  only to a regular file and never through a symbolic link, FIFO or other special file.

`agentsmith doctor` prints the firings per hook for the last 30 days and warns
(`hook-unused-30-days`, advisory) about an installed hook that did not fire in that window, once
the install is older than 30 days. Treat that as a removal candidate, not an order: a safety gate
such as the secret scan may rightly never block.
