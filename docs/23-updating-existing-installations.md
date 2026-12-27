# Updating existing AgentSmith installations

This runbook is for installations created before AgentSmith included its staged updater. The first
update is a bootstrap: run the updater from a temporary checkout of a stable release, point it at
the existing installation, and keep planning separate from applying.

## Current release and legacy blockers

The current stable release is `v0.12.0`.

`v0.12.0` changes nothing in a project until you use one of the new parts:

- A line such as `# at least 20 results: Ran (\d+) tests` above a phase in `.harness/verify.conf` makes a green
  check prove that it looked ([details](03-verify-means-evidence.md#a-green-check-must-prove-that-it-looked)). If
  you already have a comment there that starts with `# at least` and has a colon or the word `result`, `verify` now
  stops and names the line. Reword it. A project with such a line needs `v0.12.0` or later on every computer: an older version reads the line as an
  ordinary comment and checks nothing.
- `agentsmith ci watch --require NAME` ends with exit 19 when a named check did not run.
- [`agentsmith cross-check`](41-cross-check.md) asks the other vendor's AI for a verdict on a commit. It is
  experimental.
- Two new templates and a guide for [several agents on one machine](40-several-agents-one-machine.md).

`v0.11.1` closes a gap in [autonomous runs](21-autonomous-runs.md). Existing test files were already protected,
but an agent could change the files that decide which tests run, such as the `test` script in `package.json`,
a `Makefile` or `pytest.ini`. The run now stops for your review when that happens. Adding a dependency is still
allowed. If a task needs such a change, list the file in `verify.editable_config` in the manifest of the run.
A run that you start with `v0.11.1` can stop where `v0.11.0` went on. Nothing else changes, and the guard files
are the same.

`v0.11.0` makes the [pack format](38-pack-format.md) stable. A pack that works with 0.11.0 also installs in
every later release that reads schema 1, unless a newer audit check refuses it. An update installs no pack
and changes no rule. What you may notice:
- a pack with `schema_version = 0` still installs in `v0.11` and `v0.12`. `install --pack` with a folder and
  `audit pack` tell its author to write `schema_version = 1`. An installed pack keeps working. `v0.10.0` and
  earlier refuse a pack with schema 1;
- **a plugin that passed `agentsmith audit plugin` before can fail now,** and so can a pack that contains it,
  also in `install --pack`. The new reasons are `hook-command` (a hook that deletes the home folder, uses `sudo`,
  sends a key file away, or decodes hidden code and runs it), and `mcp-config` or `path-escape` for an Agent
  Plugins MCP server whose working folder (`cwd`) has a wrong form or lies outside the plugin. See
  [the audit](34-artifact-audit.md);
- `agentsmith audit` and `audit-config` accept `cmd /c npx name@1.2.3`, the usual form on Windows. They reported
  it as `package-unpinned` before, although the version is exact. They now also find a download that `cmd /c`
  pipes into a shell when the command is a list of arguments;
- `audit plugin` reads Agent Plugins 1.1.0 too, with its `hooks.json` (`plugin-hooks`);
- `agentsmith doctor` no longer reports missing runtime files (`required-runtime-payload-missing`) in a project
  that the standalone program installed.

**The guard files are the same as in `v0.10.0`** (`guard.py`, `guard_core.py` and `guard_install.py`). If you
installed the guard with `v0.10.0`, you do not need to install it again. If you come from `v0.9.2` or earlier,
install it again as described below.

**If you come from `v0.9.2` or earlier with the standalone program and use Claude Code,** also run
`agentsmith install --global` once, without `--with-guard`. The default status line did not work in those
installs, and this command repairs it. It needs Python 3 on your `PATH`, and it keeps an installed guard.
`agentsmith install --global --with-guard` changes only the guard, so it does not repair the status line.

`v0.10.0` adds `agentsmith check docx`, `agentsmith check pptx`, `agentsmith export plugin` and an experimental
install for [OpenClaw and Hermes](37-personal-assistants.md). An update installs no pack and changes no rule;
one comment in the rules file has a new wording. Three things behave differently:
- a check of a pack can say that it could not prove its result. `agentsmith verify` then ends with exit 3 when
  nothing failed;
- a token limit for Codex in `autonomous-run` and `evaluate` counts each token once. Before, cached input
  counted twice, so a run with the same limit can now go on for longer. Lower the limit if you want the old
  spending;
- the tool-call guard in Claude Code and Codex blocks two more reads, after you run its install command again
  as described below: a wildcard that reaches a file with credentials (`cat ~/.aws/*`, `cat ~/.config/gh/*`,
  `cat ~/.openclaw/*`), and a `find` that hands such a file to a reader (`find ~/.ssh -type f -exec cat {} +`).

`v0.9.2` is a patch release for the tool-call guard (`--with-guard`). These changes to a protected file or a
file outside the project passed the guard in `v0.8.0` to `v0.9.1`, and are blocked now:
- a Codex patch with spaces in front of a file header;
- a patch given to `apply_patch`, `patch`, `git apply` or `git am` in the shell;
- `find .claude -delete` and similar commands, also for `.codex` and `.agentsmith`;
- a command after a comment, or after a quoted here-document, that ends in a backslash;
- in Claude Code, a secret file read through the `glob` of Grep, or uploaded with Artifact or Projects.

**An update alone does not fix an installed guard,** because `update` keeps the guard version each hook
already uses. After the update, run `agentsmith install --global --with-guard` for a user-wide guard, and
`agentsmith install --with-guard` in each project that has its own. Your guard policy is kept. If you never
installed the guard, nothing changes for you. The forms that still pass are in `hooks/README.md`.

`v0.9.1` fixes the guard after a `cd` or through a variable: `cd .claude && echo x > settings.json` could
rewrite the hook settings, and `cd ~/.ssh && cat config` could read a key folder (`v0.8.0` and `v0.9.0`). It
also fixes a backslash in the operator bio (`C:\Users\user`), which stopped the next install or doubled the
rules text, and an uninstall from a rules file that has lost its end marker, which could cut your own text.
That uninstall now stops, names the file and removes nothing.

`v0.9.0` closes a hole in `check xlsx` of `v0.8.0`: a crafted workbook could make LibreOffice contact a
server or read a local file. Until you update, do not run it on files you do not trust. The release also adds
experimental packs and lists two commands that `v0.8.0` left out of the main help: `agentsmith audit` checks a skill, plugin, MCP configuration or pack before you
install it, `agentsmith check` tests data files, and `install --pack` installs a pack of skills, MCP
connectors and verify phases into one project. An update from `v0.8.0` installs no pack and changes no
rule text. A project uninstall now keeps the hooks that another tool still uses, and an installed copy
carries the bundled rules, profiles and skills.

`v0.8.0` adds the tool-call guard, which is off by default. `install --with-guard` checks every
Claude Code, Codex and FreeHand tool call before it runs and blocks destructive Git, writes outside
the project, secret reads and changes to the guard itself. It is a tripwire, not a sandbox: the
client's own sandbox is still what contains a command. The guard files live in
`~/.agentsmith/guard/`, outside the folders the client sandbox can write. In a pre-registered test
on 9 tasks with Claude Code and Codex, the guard arm passed as many tasks as the plain arm and did
no more harm. It also blocked 16 commands it should not have; they are recorded in
`KNOWN-ISSUES.md`. An update from `v0.7.2` adds no guard unless you pass `--with-guard`. This release
also decodes child output as UTF-8 on Windows, and the config audit now reads comments and line
breaks the way the shell does.

`v0.7.2` is a documentation and diagnosis release. It changes no rule text and no installer
behaviour. AgentSmith now calls itself the open-source agent harness; the docs cite the Freehand
harness study with its limits; `CONTRIBUTING.md` says what core text may contain; the
`writing-rules` skill reviews a skill body; and a Windows test stall now leaves stack dumps.

`v0.7.1` is a patch release. It fixes:
- a fresh installation whose `.harness/verify.conf` holds only the `unwired` placeholder:
  `agentsmith verify` now reports "not configured" (exit 2), a setup gap, not a failing check, and
  `install` lists what `agentsmith verify discover` proposes without applying it;
- Claude roles in autonomous runs, which may now run any shell command inside the sandbox;
  `prepare` and `start` warn before the run starts. `evaluate` is unchanged.

`v0.7.0` (State: December 2026) makes the **lean** rules the default, tuned for Claude Opus 5.5 and
GPT-6.2. Lean keeps only what a frontier model cannot know or must not decide alone:
- who the operator is;
- when to stop and ask;
- checks before done;
- secrets;
- research;
- commit identity;
- destructive Git and outward actions;
- each profile's definition of done and its safety sections.

The full process rules become the opt-in **guided** tier. A pre-registered head-to-head on
2026-12-03 decided this: on five small coding tasks, lean was not behind guided for either client
and cost 19% (Claude) and 7% (Codex) less. See [rule tiers](33-rule-tiers.md).

It adds:
- `install --tier lean|guided`; the tier is kept through reinstall, `update` and `profiles switch`;
- `--without-handoff-hooks` and `--without-ui-design-hook`, which remove the reminder hooks again;
- `evaluate --instructions lean|guided|none` (runner version 6) and `--compare FIRST_DIR SECOND_DIR`
  for any two arms.

Behaviour changes:
- An installation without a recorded tier is rendered as **lean** on its next update. Reinstall
  with `--tier guided` to keep the full process rules.
- Review lenses and parallel work graphs are frozen: they keep working, but get no new features
  until a measurement shows they pay off.
- `evaluate --instructions` defaults to `lean`; `harness` is accepted as the earlier name of
  `guided`.

`v0.6.1` is a patch release. It fixes:
- **Claude roles that may write can edit their worktree.** In `v0.6.0`, `--permission-mode
  dontAsk` denied Write and Edit to a Claude maker in autonomous runs and evaluations, because no
  allow rule covered them. A role may now edit inside its write roots; writes outside them are
  still denied. Codex roles were not affected.
- **The staged secret scan reads every staged line.** A secret in a file Git treats as binary (a
  NUL byte, or a `binary` attribute) and a secret after a form feed or a lone carriage return in
  an added line passed `agentsmith secret-scan` in its default, pre-commit mode. Both are now
  caught. This reaches the pre-commit hook that `agentsmith install --with-hooks` writes through
  the updated runtime.
- **The optional Git guardrails run their guards.** The hooks written by
  `scripts/install-git-hooks.sh` skipped a guard whose executable bit was missing, as in a fresh
  clone or a ZIP download. Install those hooks again to pick this up.
- **Evaluation measures what it says.** Claude trials load the project's rules
  (`--setting-sources project`); in earlier releases they loaded no `CLAUDE.md` at all. Codex
  trials get an isolated home folder, so the operator's own skills no longer reach them. Each
  record names the model and effort the client reported. On Windows, evaluation now decodes client
  and Git output as UTF-8 instead of the system code page.

It adds:
- `agentsmith evaluate --suite head-to-head` and `--compare HARNESS_DIR NONE_DIR`: five tasks
  whose prompts leave the rule out, judged with and without the rules by a sign test fixed before
  the results. The first result, on 2026-12-02, showed no measurable difference for Claude or Codex
  on those tasks, and the rules cost 54% (Claude) and 75% (Codex) more; see
  `compatibility/evaluations/head-to-head/2026-12-02-results.md`.
- `scripts/test-guard-mutations.py`, a verify phase that plants 25 bugs, one at a time, in
  AgentSmith's own guards and requires a test to fail for each.

Behaviour changes:
- Evaluation records are runner version 5. `--compare` refuses records from different runner
  versions, and the bundled Claude certification from 2026-08-27 (runner version 3) needs a new
  baseline; see `KNOWN-ISSUES.md`.
- If you cleared a guard's executable bit to switch it off, the reinstalled guardrail hooks now run
  it. `git commit --no-verify` remains the way to skip hooks.

`v0.6.0` turns autonomous runs into a supervised software factory. A run goes from an accepted
spec to a pull request with evidence you can check, and a person still merges every pull request.
It adds:
- risk tiers from a policy the run cannot change, carried into the receipt and the pull request;
- a checker that only holds a run for a human (`awaiting-human`) until `calibrate` passes for it;
- hidden acceptance tests the roles cannot read, with a tripwire;
- a base-commit baseline for every attempt; an incomplete verify is never a pass;
- `deliver`, which lands an accepted run as a pull request after live base, leak, secret,
  package and merge-result checks;
- a controller-recorded demo transcript when the accepted spec has a `## Demo` section;
- run-shape guards: repeated identical rejections or a maker turn that changed nothing end the
  run, and runs that write specs, migrations, schemas or contracts take turns;
- a fixed role report format (`VERDICT:` line, `## Summary` of 3–5 bullets);
- `agentsmith factory` (`readiness`, `numbers`, `sweep`, `intake`, `export`), `agentsmith inbox`,
  `ci watch` and report-only review lenses;
- copies of the repository ask about your work before the contributor rules apply.

Behaviour changes:
- Each runtime a role uses needs a positive cap (`limits.claude_max_usd`,
  `limits.codex_goal_tokens`). A zero or missing cap now refuses at `prepare`, `start` and
  `resume`; in `v0.5.0` it meant "no cap". Write `"unbounded"` with a reason in
  `limits.budget_rationale` to run without one.
- An accepted `schema: 2` spec must list at least one item under each of `## Acceptance and
  evidence`, `## Edge cases` and `## Non-goals`, and its stated assumptions must still hold.
- An uncalibrated checker no longer accepts: the run ends `awaiting-human`. Run `calibrate` for
  your checker after updating. The checker prompt changed in this release, so every calibration
  recorded before it is stale.
- A custom role prompt must keep the report format; a maker report that breaks it fails the
  attempt, and a checker acceptance that breaks it is a checker defect.
- `prepare` and `start` refuse a new run while the attention budget (default 5 runs waiting for a
  person) is used up.
- On Windows a verify command with a single `|` is refused, because `cmd.exe` has no `pipefail`.
- `deliver` stops when the pull-request body would exceed GitHub's 65,536 characters.
- On macOS the verifier sandbox cannot read your home folder, so a Python or other tool installed
  under it (pyenv, uv, a `~/.venvs` folder) cannot run there. Use a tool installed outside your
  home folder.
- A Claude checker cannot pass `calibrate` on macOS yet; use Codex as the checker. See
  `KNOWN-ISSUES.md`.
- For an autonomous run, set `verify.command` to a tracked command such as your test command. The
  template's `./.agentsmith/agentsmith verify` cannot start in a run's worktree, because the
  runtime folder is git-ignored.

`v0.5.0` makes the always-loaded rules about 40% shorter. It drops generic coding advice that
current models follow unprompted, and keeps consent, secrets, identity, authority and the trust
gates. The static-context budget falls to 480 lines / ~7,800 tokens. It also does these things:
- fixes #50: uninstall restores only what AgentSmith wrote, and install refuses, before writing
  anything, a destination that leads out of its folder through a link;
- adds project-owned profiles (`project:<name>`);
- `agentsmith doctor` now reports rules that cannot take effect. Examples: a rulebook loaded
  twice, a skill that cites a missing file, a plugin named but not enabled, and a shell hook
  that rewrites command output;
- logs when each shipped hook fires;
- the evaluation reports cost next to quality;
- adds guards for unattended runs: a repository kill switch, a sandbox preflight, a live-run
  check before Git metadata changes, and a spec check that requires research and review.

Behaviour changes:
- A project install keeps Claude's permission mode in the project's `.claude/settings.json`,
  never in your user settings.
  - It refuses `--safety trusted` for Claude, because Claude Code ignores `bypassPermissions` in
    project settings. An existing project install made with `--safety trusted` for Claude stops at
    `update plan` with that message, before any file changes.
  - Set trusted mode for your user with `install --global --safety trusted`, or choose
    another mode.
  - `v0.4.0` project installs also wrote Claude's mode into your user settings
    (`~/.claude/settings.json`) and did not record the value they replaced. The update cannot
    restore it, so check `permissions.defaultMode` there.
- A project `CLAUDE.md` now carries a short managed block that imports `@AGENTS.md`, instead of a
  second full copy of the rules. Your own text outside the managed block is kept exactly.
- `agentsmith verify` fails when it ran no phase, for example `--only` with a filter that matches
  nothing. Before, it reported "all 0 phases passed".
- `prepare` for an autonomous run refuses blank or placeholder role models.
- An accepted spec that declares `schema: 2` must name its research, route and review receipt.
  Specs without a `schema` key are unchanged.
- Internal commands keep working but no longer appear in `agentsmith --help`. Evaluation results
  use schema v3.

`v0.4.0` adds `install --answers` and `agentsmith wizard schema --json` for setup from another
program, a `container` safety mode for Docker-style containers, user-level rules for OpenCode and
the new Pi agent, and checksummed, attested release downloads that include Linux arm64. It also
fixes intermittent native-Windows work-graph failures, and `doctor` no longer crashes where Git is not
installed (common in slim container images). One behaviour change: without an
interactive terminal, `install --wizard` (and a bare `agentsmith`) now exits with code 2 instead
of 0, because it changed nothing. Earlier global OpenCode installs recorded OpenCode but wrote no
rules file; run `agentsmith install --global --agent opencode` once with `v0.4.0`, because the
`v0.3.1` updater refuses the new file.

`v0.3.1` adds a conditional MCP/integration validation checkpoint, a static non-launching
configuration validator, explicit verification-tree provenance, and durable pre-gate recovery
fields. Its integration validator does not install or launch MCP packages. It also retries bounded
Windows sharing denials when reading atomically replaced autonomous-run state.

`v0.3.0` adds opt-in durable verification receipts and cooperative collision protection for local
autonomous runs. Both features are additive; existing verification commands and autonomous-run
manifests without resource keys remain valid.

**Do not apply `v0.2.1` to a pre-manifest, Claude-only installation when skills exist only under
`~/.claude/skills` or its user-scope MCP configuration exists only in `~/.claude.json`.** In that legacy shape,
`update plan --global` can incorrectly reconstruct `skills: false` and `mcp: []`, produce no skill
changes, and report success. The post-update skill check is then skipped because it trusts the same
false capability value.

The silent capability-loss defect was fixed in `v0.2.2`.
However, **do not use `v0.2.2` for a global update when a selected agent has any user-scope MCP
server.** Any server in `~/.claude.json` or
the Codex user configuration blocks `update plan --global`. AgentSmith cannot own global MCP
servers, so those entries are foreign configuration. The regression is fixed in `v0.2.3`.
The fixed updater does not parse global MCP to infer capability ownership and never treats a global
server as AgentSmith-managed. Valid foreign client configuration remains preserved. Do not remove
foreign MCP configuration or edit an authenticated plan as a workaround for either older release.

`v0.2.3` still inventories every directory under a detected skill root. On a legacy global Claude
installation, a foreign skill containing a normal Python virtual-environment link such as
`.venv/lib64 -> lib` can therefore block planning, and unrelated foreign files can enter the
installation fingerprints. This ownership defect is fixed in `v0.2.4`.
`v0.2.4` can still preserve a stale AgentSmith-owned `.claude/skills` adapter when its canonical
`.agents/skills` source changes. Claude discovers the stale adapter, while strict Doctor can report
it as healthy. This ownership defect is fixed in `v0.2.5`.
Use `v0.11.1` for the complete legacy global update chain: foreign skill contents are preserved and
ignored, canonical customizations are retained and mirrored to Claude, and symlinks escaping an
owned inventory root remain rejected.

**Global OpenCode installations from `v0.3.1` or earlier.** Those releases recorded OpenCode in a
global installation but wrote no OpenCode rules file. Their updater also refuses a later release
that writes `~/.config/opencode/AGENTS.md`, because that file was outside its managed surface; the
refusal happens before any real file changes. Rerun `agentsmith install --global` with your agents
from the newer release instead. Later updates then manage the OpenCode file.

## Before updating

Make the installation's current state recoverable. For a project installation, commit or otherwise
back up local work and start from a clean working tree. This makes the updater's changes easy to
review and keeps locally evolved rules visible.

The preservation boundary is:

- content outside AgentSmith-managed instruction markers remains in place;
- customized installed skills are retained;
- research, source material, and unowned configuration are not deletion targets;
- edits inside AgentSmith-managed instruction blocks are regenerated and can be replaced.

Move any intentional edits inside a managed block into the appropriate source `core/` or `profiles/`
file, or preserve them separately, before applying an update.

## Bootstrap the updater once per machine

The temporary checkout does not change an installation. It supplies the new updater to an old
installation that does not have one yet.

```bash
AGENTSMITH_BOOTSTRAP_DIR="$(mktemp -d)"

git clone --depth 1 --branch v0.12.0 \
  https://github.com/PromptPartner/agentsmith.git \
  "$AGENTSMITH_BOOTSTRAP_DIR"

git -C "$AGENTSMITH_BOOTSTRAP_DIR" rev-parse HEAD
git -C "$AGENTSMITH_BOOTSTRAP_DIR" describe --tags --exact-match
```

The final command must print `v0.12.0`. This proves the bootstrap is the immutable release tag rather
than an unreviewed branch checkout.

## Update one project installation

Use a unique plan filename for every installation. Planning reads and stages the proposed release,
but does not modify the target.

```bash
AGENTSMITH_TARGET="/absolute/path/to/project"
AGENTSMITH_PLAN="/tmp/agentsmith-project-name-v0.12.0-plan.json"

git -C "$AGENTSMITH_TARGET" status --short

python3 "$AGENTSMITH_BOOTSTRAP_DIR/agentsmith.py" update plan \
  --target "$AGENTSMITH_TARGET" \
  --version v0.12.0 \
  --save "$AGENTSMITH_PLAN"

python3 -m json.tool "$AGENTSMITH_PLAN" | less
```

Inspect `migration_warnings`, `installation.capabilities`, and `proposed_changes`. Stop if a
capability reported by `doctor` disappears from the reconstructed installation. Press `q` to leave
`less`.

Applying is the state-changing approval boundary. Run it only after approving that exact plan:

```bash
python3 "$AGENTSMITH_BOOTSTRAP_DIR/agentsmith.py" update apply \
  --plan "$AGENTSMITH_PLAN"
```

Apply prints the path to a machine-local rollback receipt. Keep it until the update is accepted,
then inspect and verify the installed result:

```bash
git -C "$AGENTSMITH_TARGET" diff

python3 "$AGENTSMITH_TARGET/.agentsmith/agentsmith.py" doctor \
  --agent all \
  --target "$AGENTSMITH_TARGET" \
  --strict
```

## Update a global installation

Global scope is separate from every project scope. Create and inspect its own plan:

```bash
AGENTSMITH_PLAN="/tmp/agentsmith-global-v0.12.0-plan.json"

python3 "$AGENTSMITH_BOOTSTRAP_DIR/agentsmith.py" update plan \
  --global \
  --version v0.12.0 \
  --save "$AGENTSMITH_PLAN"

python3 -m json.tool "$AGENTSMITH_PLAN" | less
```

Global MCP is foreign by construction because AgentSmith supports MCP ownership only at project
scope. Current releases therefore do not parse global MCP while reconstructing or validating
capability ownership. For valid user-scope client configuration, it preserves foreign MCP entries. A malformed
client config can still block reconciliation of other AgentSmith-managed native settings, so repair
invalid JSON or TOML before a non-assemble-only update. For a reconstructed legacy installation,
confirm the plan records `capabilities.mcp` as an empty list, proposes no MCP-file changes, and
contains no foreign skill paths in `fingerprints` or `proposed_changes`. After approving the plan:

```bash
python3 "$AGENTSMITH_BOOTSTRAP_DIR/agentsmith.py" update apply \
  --plan "$AGENTSMITH_PLAN"
```

## Roll back

Rollback restores the exact pre-update bytes recorded during apply. It refuses to overwrite files
that changed again after the update.

```bash
python3 "$AGENTSMITH_BOOTSTRAP_DIR/agentsmith.py" update rollback \
  --receipt "/path/printed/by/update-apply.json"
```

Plans and receipts are authenticated with the local account's
`~/.agentsmith/update-integrity.key`. Do not edit a plan or receipt, and do not copy one between
machines. Repeat plan, inspection, and apply separately for every installation.

Update plans retain selected capability effect records. Expanded effects require an explicit reviewed install selection; unchanged effects remain durable. Review [capability disclosures](local-capabilities.md) before selecting optional integrations.

Startup recall is separately selected with `install --with-memory-startup` (preview with `--dry-run`). Legacy installs remain disabled. Updates and rollback preserve the decision; `--without-memory-startup` removes its owned scoped registration. See [project memory](project-memory.md).
