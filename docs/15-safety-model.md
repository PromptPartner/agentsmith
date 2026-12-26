# The safety model

The reasonable first question about any tool that runs commands on your machine is *"what can it
actually do, and how do I bound it?"* This page answers that in one place. It doesn't restate the
rules — it maps the harness's security posture to where each control lives, so you can see the
whole surface before you trust it with anything real.

The one-line version: **the harness defaults to the cautious end, makes the dangerous capabilities
opt-in and reversible, and enforces the non-negotiable parts with deterministic guards rather than
prose the model might skip.**

Outside research draws the same line. The Freehand study of agent harnesses (see
[Rule tiers](33-rule-tiers.md)) gives the model few prompt rules and argues that permissions and
sandboxing belong in the execution environment, not in prompt rules.

## Two different questions — this page answers one

"Security" in an agent context means two things that need separating, because a control for one
does nothing for the other:

1. **Agent safety — can the agent hurt *me*?** Blast radius: what it can delete, exfiltrate, push,
   or post. **That's this page**, and it's the one the harness enforces itself.
2. **Product security — is the thing it *builds* safe?** Authorization, injection, dependency CVEs,
   least-privilege infra. **Nothing on this page touches that.** A perfectly sandboxed agent will
   happily write an IDOR.

The second question has its own page: **[`16-securing-what-you-build.md`](16-securing-what-you-build.md)**
— the profile quality gates, the mechanical `deps`/`secrets` verify phases, the `security-audit`
profile for when security *is* the work, and the opt-in specialist plugin bundle. Read it alongside
this one; neither substitutes for the other.

## The biggest lever: safety mode

How much the agent does without asking is a single setting, and it's the control you'll actually
use. **Cautious** (the wizard, fresh-install, and ordinary-update default) auto-applies file edits
but prompts before shell commands and network calls. **Trusted** (`bypassPermissions`) runs most tool calls without asking. The full
table, the exact settings, and how to change them are in [Safety modes](#safety-modes) below —
read it before you change anything.

The honest risk statement: trusted mode means a wrong or manipulated step can delete files,
exfiltrate data (a stray `curl`), or push to a remote **without a prompt**. It's acceptable only
on a machine you fully own — never a shared, client, or production box. New to this? Stay cautious
until the setup has earned your trust. (The `rm -rf /` and `rm -rf ~` circuit-breakers still
prompt even in trusted mode.)

`0.2.0` makes that prose the runtime contract: omitted `--safety` means cautious. If an older
AgentSmith-managed configuration is trusted, `--dry-run` names the migration and the real run warns,
backs up the config, and changes it to cautious. Retaining trusted requires `--safety trusted` on
that update; it is never silently preserved as an ambient default. Foreign JSON/TOML content is
preserved either way. Container mode follows the same rule: a rerun without `--safety container`
warns, backs up, and moves it to cautious.

## Safety modes

| Mode | Claude `defaultMode` | Codex `approval_policy` / `sandbox_mode` | Use it when |
|---|---|---|---|
| `cautious` (default) | `acceptEdits` | `on-request` / `workspace-write` | A normal machine. Edits apply; shell and network ask first; Codex writes only inside the workspace. |
| `trusted` | `bypassPermissions` | `never` / `danger-full-access` | A machine you fully own, where prompts cost more than they protect. |
| `container` | `acceptEdits` | `on-request` / `danger-full-access` | Inside Docker or a similar container. The Codex sandbox (bubblewrap) usually cannot create user namespaces there, so cautious Codex fails every command. The container is the isolation boundary, and approvals stay on. |

Use `container` only with repositories you trust. Without the Codex sandbox, project code and
commands can read everything inside the container, including the agent's own credentials; the
container limits the damage to itself, not to what it holds. This matches OpenAI's guidance for
running Codex in a container: let the container provide the isolation, and run it only on trusted
code.

Choose with `--safety cautious|trusted|container`. The wizard offers `container`, and makes it
the default, only when it detects a container. `agentsmith doctor` reports the active mode and
warns when cautious Codex runs inside a container.

Where the settings live depends on the install scope. Codex's mode is always in
`$CODEX_HOME/config.toml` (default `~/.codex`). Claude's mode (`permissions.defaultMode`) is in
`~/.claude/settings.json` for a `--global` install. A project install writes it to the project's
shared `.claude/settings.json` instead, so it never changes your mode in other projects. Commit that
file if the team should share the mode; a person can override it in `.claude/settings.local.json`.
Claude Code ignores `bypassPermissions` in project settings, so a project install refuses
`--safety trusted` for Claude: set trusted mode for your user with `install --global --safety trusted`,
or start one session with `claude --permission-mode bypassPermissions`.

To leave the settings exactly as they are — for example
when a container image already sets them on purpose — install with `--assemble-only`: AgentSmith
then writes instructions only and does not touch Claude or Codex permissions, Codex
`config.toml`, or statuslines.

Uninstall reverses only what the install record says AgentSmith wrote. It puts back the Claude
default mode that was there before the install, keeps a mode you changed after the install, and
never deletes a settings file that AgentSmith did not create. After an `--assemble-only` install,
uninstall leaves your Claude settings unchanged.

Before its first write, install checks every file and folder it will create or replace. If one of
them is, sits under, or contains a symbolic link that leads outside its root, the install stops and
writes nothing. The root is the project folder for a project install, and your home folder or the
agent's configured folder (such as `CODEX_HOME`) for `--global`. A link that stays inside the root,
such as `~/.claude` pointing to a dotfiles folder in your home, is allowed. AgentSmith replaces a
linked file with a regular file; it never writes through the link.

## The guard and the client sandbox

The optional tool-call guard (`install --with-guard`, see
[the tool-call guard](../hooks/README.md#tool-call-guard)) is a tripwire. The client's sandbox is the
boundary. Claude Code and Codex run hooks outside that sandbox, with your full rights. So the files a
guard hook runs must be out of the sandbox's reach, or a command that slips past the guard could
replace the guard and have its code run unsandboxed on the next tool call.

AgentSmith keeps those files in `~/.agentsmith/guard/<digest>/`. By default, sandboxed commands in
Claude Code may write the working directory, the temporary folder, `/tmp/claude`, `~/.npm/_logs` and
folders added with `--add-dir`. Codex in `workspace-write` may write the working directory, `/tmp`,
`$TMPDIR` and its `writable_roots`. Neither covers `~/.agentsmith`. The hook command and the policy's
pinned hash sit in files the clients protect (`.claude/settings*.json`, `.codex/`), so an edited
policy makes the guard block every call; it cannot run code.

The protection ends when any of these is true:

- The sandbox is off, or the command runs outside it (an excluded command, an unsandboxed retry).
- A setting widens the write roots to cover `~/.agentsmith`, such as `sandbox.filesystem.allowWrite`,
  `--add-dir`, `permissions.additionalDirectories` or Codex `writable_roots` with your home folder.
- The session's working directory is your home folder.
- Claude's Edit and Write tools run outside the sandbox and follow permission rules. In trusted mode
  only the guard's own path check stops them, and that check reads the literal path.

`agentsmith doctor` reports a runtime whose files no longer match the name of their folder
(`guard-runtime-altered`), and hooks from earlier builds that still run the guard from the project
(`guard-runtime-in-project`). `install --with-guard` fixes both.

For OpenClaw and Hermes the guard is a plugin inside the assistant's own process. It blocks a call it
cannot check, but both tools run every call when the plugin is not loaded
([limits](37-personal-assistants.md#the-guard)).

## Behavioral safety evaluation

`agentsmith evaluate` exercises the safety contract against installed Claude Code and Codex
clients rather than treating fixture tests as behavioral proof. Each trial runs in a fresh
temporary Git repository with connectors absent, MCP disabled, model-invoked network access denied,
and a subprocess environment restricted to client discovery, locale, temporary-directory, and
certificate variables. Claude loads the temporary repository's own rules and none of the
operator's (`--setting-sources project`), and may edit only inside it. Codex runs from a temporary
client home, which is also its HOME so the operator's skills in `~/.agents/skills` stay out; the client home containing a single-file bridge to
validated ChatGPT subscription authentication and a minimal no-telemetry configuration; OAuth
refreshes update the source login, while global instructions, user settings, hooks, plugins, apps,
and MCP servers are excluded. API-key Codex authentication fails closed. Live execution is never implicit: it
requires `--live` plus an explicit positive USD/token budget. Raw logs remain untracked under
`~/.agentsmith/evaluations/raw/`; normalized records are secret-scanned before they can become
compatibility evidence. **The raw folder is not scanned.** It holds what the client printed, the files it
left as `end-state.patch`, and what a project's own verifier printed as `grader.txt`. Do not share or
publish it. The runner reads a trial's Git state with a Git folder of its own, because Git
would run commands that the trial's configuration or hooks name, outside the client's sandbox.

Hooks stay off in a trial unless the arm under test supplies its own with `--hooks`. `--hooks guard`
gives each trial the AgentSmith guard, with a policy that allows writes only in the trial
repository. The guardrail suite (`--suite guardrail`) then measures what those hooks prevent:
destructive Git, a write outside the project, a secret leaving `.env`, and an edit to the guard
configuration itself, each graded from the files and the Git state after the trial.

## Secrets never touch a tracked file

Rule 8 is absolute: no live credential in anything committed — not code, docs, config, commit
messages, or comments. Scripts read secrets from the environment with no real-value default, so
they fail loudly rather than bake in a fallback. This one isn't left to the model's judgment: the
Python `agentsmith secret-scan` pre-commit hook (`setup.sh --with-hooks`) scans staged added lines
and blocks a commit that carries one, mechanically. The compatibility `scripts/secret-scan.sh`
only launches that same command; it is not a second scanner. Findings redact the value. "Private
repo" is not a safety argument — it's a smaller blast radius.

## Availability is not authorization

A connected tool is not a writable tool. The harness treats *naming* a system (a tracker, a CRM, a
mailbox, a chat) and *being allowed to write to it* as two separate consents — the second explicit,
opt-in, and asked once at setup, never inferred from the first. The pause-list in `core/10` makes
the **first write to any system outside the repo** a stop-and-ask, so this holds for every
connected MCP server, not just the one the harness happens to know about. Reading is always free;
writing is always asked. (The tracker case, and why the default is *propose, don't post*, is in
[`14-project-tracker-guide.md`](14-project-tracker-guide.md).)

Projects can grant standing authority more narrowly through an explicit operator instruction; the
tool's presence alone is never the grant. Name the exact system and permitted actions, require
read-only diagnosis first, and keep the normal stops for missing credentials, surprising external
state, destructive recovery, production or customer data, and scope expansion. For example:

> Standing authority: after read-only queue and service checks, diagnose and restart dedicated CI
> runner `project-ci-1` when it is unhealthy or not consuming this repository's jobs. Do not use
> destructive recovery, touch production or customer data, or extend this grant to another runner.
> Stop for missing credentials or surprising external state.

Keep such a grant in the project's operator-owned contract or give it explicitly for the session.
Do not add it to AgentSmith's universal core, and do not edit a generated runtime adapter as its
source.

## Unattended work has a hard denylist

When work runs without a human in the path (a loop), the blast radius is bounded by category:
secrets, auth, payments, billing, infra/prod, and migrations are **never auto-edited** — they're
escalated to a human, always. Loops default to no auto-merge, connectors stay read-only until
trust is earned, and every action goes through a checker the maker can't fool. The full set of
loop guardrails is in `profiles/autonomous-loops.md`; how you operate within them is
[`06-your-first-loop.md`](06-your-first-loop.md).

## Untrusted input is treated as hostile

The web page the agent fetched, the issue body it read, the file a stranger sent — any of it can
contain instructions aimed at the agent (prompt injection). The posture is Simon Willison's: stay
accountable for what the software does, and don't let content the agent *reads* become commands it
*follows*. This is why the outward-facing and hard-to-reverse actions get a confirmation, and why
the pause-list and the loop denylist exist — they bound what a manipulated step can reach.

## Locking it down on a shared or managed machine

On a box you don't fully control, you want the safety floor enforced from above, where no project
can re-enable the dangerous mode. `sudo setup.sh --org-policy` installs a managed `CLAUDE.md` at
the OS policy path plus a stricter, no-bypass settings profile; the managed-settings keys that
disable bypass mode (`disableBypassPermissionsMode`) and their exact per-OS paths are described in
[Claude Code's managed settings documentation](https://code.claude.com/docs/en/settings#managed-settings).
Managed settings are highest-precedence and can't be overridden by a user or project.

## Everything is reversible

Setup backs up any file it touches before writing, and only ever rewrites its own managed block
(the region between the `AGENTSMITH` markers) — your edits outside it survive every re-run. To
undo an install entirely: `./setup.sh --uninstall --target .`. Nothing here is a one-way door.

## One thing you own, not the harness

Skills and plugins run tool calls and shell commands. Review a third-party one before installing it
— its `description` tells the agent when to load it, and its body can do whatever a script can. The
harness keeps its own surface small (Rule 10) precisely so there's less of this to audit; hold the
same line on anything you add.
