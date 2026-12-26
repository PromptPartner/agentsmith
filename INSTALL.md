# Installing AgentSmith

There are two supported entry points. Both end in the same reviewed installation plan.

## Option 1: manual guided setup

Download the standalone build for your operating system from the [latest release](https://github.com/PromptPartner/agentsmith/releases/latest):

- macOS: Apple silicon (`agentsmith-macos-arm64.tar.gz`) or Intel (`agentsmith-macos-x86_64.tar.gz`)
- Windows: 64-bit (`agentsmith-windows-x86_64.zip`)
- Linux: 64-bit x86 (`agentsmith-linux-x86_64.tar.gz`) or 64-bit Arm (`agentsmith-linux-arm64.tar.gz`)

The builds are currently unsigned, so macOS and Windows may warn and ask you to confirm before the first run.
Before you run a download, check it against the release's `SHA256SUMS` file:

```console
shasum -a 256 -c SHA256SUMS --ignore-missing   # macOS
sha256sum -c --ignore-missing SHA256SUMS       # Linux
```

On Windows, run `Get-FileHash agentsmith-windows-x86_64.zip` in PowerShell and compare the hash with that
file's line in `SHA256SUMS` (letter case does not matter). With the GitHub CLI you can also confirm that
this repository's release workflow built the file from the release tag:
`gh attestation verify <file> --repo PromptPartner/agentsmith --signer-workflow PromptPartner/agentsmith/.github/workflows/standalone.yml --source-ref refs/tags/<version>`, where `<version>` is the release tag, for example `v0.11.0`. Do not run a file that fails either check.

If the latest release has no downloads yet, use the [source installation](#source-installation-for-contributors)
described below.

Extract the archive, put `agentsmith` (`agentsmith.exe` on Windows) on your `PATH`, open a terminal, and run:

```console
agentsmith
```

The wizard asks for:

1. your language;
2. an existing project or a new empty folder;
3. the AI agent that should read the rules;
4. a work profile, recommended from static project evidence;
5. your relevant experience, so explanations match what you know;
6. cautious or trusted permissions (and container mode when it runs inside a container);
7. optional advanced settings;
8. confirmation of the exact plan.

No project file changes before the final confirmation. For a new project, AgentSmith creates the folder and initializes Git only after confirmation. It does not generate an application framework.

Use `agentsmith install --wizard --lang de` to start directly in German. Supported wizard languages are English (`en`), German (`de`), Spanish (`es`), French (`fr`), and Simplified Chinese (`zh-CN`).

The wizard needs an interactive terminal. In a script, CI job or `docker exec` without `-t`, it exits with code 2 and changes nothing. There, pass the choices as flags (`agentsmith install --agent <id> --profile <name> --target <path>`) or as an answers file.

### Setup from another program

A program that wants to ask the wizard's questions in its own interface can read them, with their choices, conditions, computed defaults and all five translations:

```console
agentsmith wizard schema --json --target /path/to/project
```

It then hands the answers over as one JSON file. AgentSmith checks the file with the wizard's own rules, and it works without a terminal:

```console
agentsmith install --answers answers.json --dry-run
agentsmith install --answers answers.json
```

For example, a new project for Codex:

```json
{"schema_version": 1, "project_kind": "new", "target": "/work/app", "agent": ["codex"], "goal": "1", "confirm": "yes"}
```

`target` is required, and missing keys take the wizard's defaults. `agent`, `extra_profiles` and `capabilities` are JSON arrays. `confirm` must be `"yes"` unless `--dry-run` is given. Every problem in the file is reported in one error, with exit code 2.

## Option 2: agent-guided setup

Give your agent this prompt:

```text
Install AgentSmith for this project. Follow the official agent guide at
https://github.com/PromptPartner/agentsmith/blob/master/AGENT-INSTALL.md
Inspect the project first, explain your profile recommendation in plain language,
show me the exact installation plan, and ask once before applying it.
```

The agent follows the same decisions as the manual wizard. It checks the release download against `SHA256SUMS`, inspects without executing project code, previews managed destinations, waits for one approval, applies the setup, and runs `agentsmith doctor`.

## Existing and new projects

**Existing project:** AgentSmith reads filenames and configuration to recommend a profile. Inspection is static. It does not install project dependencies or execute scripts. Existing content outside AgentSmith-managed blocks is preserved.

**New project:** choose an absent or empty folder. AgentSmith creates it, runs `git init`, and adds its rules and verification scaffolding. Choose the application stack afterward with your agent.

If AgentSmith already manages the target, use `agentsmith status --target .` before changing it. A later wizard run recovers existing identity and consent settings instead of silently replacing them.

## Where the rules live

| Setup | Best for | Result |
|---|---|---|
| Project, default | Teams, shared repositories, and most users | The core agreement and profile are committed with the project. Collaborators can review the same rules. |
| User-wide, advanced | One person who wants the same core in every local project | The universal core is installed in the native user instruction locations. It does not travel with a repository. |
| Layered, advanced | Many projects with different work types | A user-wide core combines with a profile-only project layer. Every collaborator still needs an equivalent user-wide core. |

The project default is more portable and easier to review. In the wizard, user-wide rules are inside **Advanced options**. For an explicit layered setup:

```console
agentsmith install --agent native --global
agentsmith install --agent native --profile software-dev --profile-only --target /path/to/project
```

Claude loads its user and project `CLAUDE.md` files. Codex loads its user and project `AGENTS.md` files. `--global` also writes user-level rules for OpenCode (`~/.config/opencode/AGENTS.md`), Pi (`$PI_CODING_AGENT_DIR/AGENTS.md`, default `~/.pi/agent`), and FreeHand (`$FREEHAND_HOME/AGENTS.md`, default `~/.freehand`) when you select them. Other agents have no user-level file; install them per project. See [user-level rules](docs/13-platforms-and-tools.md#user-level-rules---global). `agentsmith doctor --target /path/to/project` reports the effective chain and warns about missing or duplicated layers.

## Profiles

Run these read-only commands at any time:

```console
agentsmith profiles list
agentsmith profiles recommend --target /path/to/project
```

One primary profile is the norm. `autonomous-loops` is a modifier for unattended work. A project can also define its own profile in `.agentsmith/profiles/NAME.md` and select it with `--profile project:NAME`. The [profile guide](docs/07-how-to-pick-a-profile.md) describes every profile, examples, close calls, stacking, and safe switching.

For an existing installation, preview a profile change before applying it:

```console
agentsmith profiles switch --target /path/to/project --profile software-dev --dry-run
agentsmith profiles switch --target /path/to/project --profile software-dev
```

## What AgentSmith manages

`AGENTS.md` is the canonical project instruction file. Claude also receives a generated `CLAUDE.md` whose managed block imports `AGENTS.md` (`@AGENTS.md`), so the project has one rulebook; text you already had in `CLAUDE.md` stays above the block. Selected clients receive small adapters that point to `AGENTS.md`; AgentSmith does not maintain independent copies.

New project setups also receive:

- `.harness/verify.conf` for project checks;
- `.agentsmith/state.json` for owned settings and fingerprints;
- handoff, research, and feedback scaffolding;
- optional skills, MCP configuration, and hooks when selected.

Updates touch managed blocks and recorded files only. Existing files are backed up before replacement. Uninstall preserves project scaffolding, customized helpers, foreign configuration, and backups.

## Safety and experience

`cautious` is the default. Claude uses edit approval and Codex uses approval on request in its workspace sandbox. A project install writes Claude's mode to the project's `.claude/settings.json`, never to your user settings. `trusted` is an explicit opt-in for a repository and machine you fully control; for Claude it needs a `--global` install, because Claude Code ignores `bypassPermissions` in project settings. Inside Docker or a similar container, use `container`: approvals stay on, and the container replaces the Codex sandbox that cannot start there. To leave Claude's and Codex's own settings untouched, install with `--assemble-only`. See [Safety modes](docs/15-safety-model.md#safety-modes).

The wizard asks about experience in the relevant domain instead of assigning one universal skill level. Choose the closest starting point and adjust the generated operator text later if needed. This affects explanations and confirmation detail; it does not weaken safety or verification rules.

Naming a tracker never authorizes writes. External system writes still require explicit consent unless the installation records that consent.

## Advanced command reference

The guided setup is the normal route. Direct flags remain for automation and existing users:

```console
agentsmith install --agent codex --profile software-dev --target /path/to/project
agentsmith install --agent native --profile software-dev --dry-run --target .
agentsmith install --agent native --profile software-dev --with-skills --with-hooks --target .
agentsmith doctor --agent native --target .
agentsmith status --target .
agentsmith compatibility --json
agentsmith install --agent native --uninstall --target .
```

`--agent` accepts an ID, repeated IDs, comma-separated IDs, or the groups `native`, `standard`, `local`, and `all`. The older `--platform` flag remains a compatibility alias. MCP is project-scoped. Organization policy, Claude plugin bundles, design-system generation, and direct ownership flags remain available in `agentsmith install --help` for specialized automation.

### Source installation for contributors

The source route requires Python 3.11+ and Git:

```console
git clone https://github.com/PromptPartner/agentsmith.git
cd agentsmith
python3 agentsmith.py
```

On Windows, use `py -3 agentsmith.py`. The shell and PowerShell launchers are compatibility wrappers around the same Python program. End users should prefer the standalone release.

The standalone release needs no Python for its own commands. Four parts run Python files, so they need a Python 3 on `PATH` (3.11 or newer): the guard (`--with-guard`), pack checks that use `{python}`, the default Claude status line, and the assistants' guard. Live evaluations (`agentsmith evaluate --live`) and starting, resuming or integrating a work graph need the source route.

### Updates and rollback

Standalone users update the central CLI by downloading and checking the next release build as in Option 1,
then run `agentsmith status --target /path/to/project`. Project rules and state remain in place.

Source-based installations use staged, authenticated update plans:

```console
agentsmith update check
agentsmith update plan --target /path/to/project --save /tmp/agentsmith-update.json
agentsmith update apply --plan /tmp/agentsmith-update.json
agentsmith update rollback --receipt /path/printed/by/apply.json
```

Planning downloads and inspects the selected stable release without running candidate code. Apply refuses an edited plan, a moved tag, changed managed files, or a staged result that differs from the authenticated proposal. A failed apply restores the previous bytes. Weekly update checks are opt-in and report only.

### Verification helpers

```console
agentsmith verify --list
agentsmith verify
agentsmith verify --record .harness/receipts/my-check --tree-class operator-worktree
agentsmith secret-scan
agentsmith handoff ITEM-123
```

Replace the generated `unwired` phase in `.harness/verify.conf` with the project's real build, lint, test, render, or evaluation commands before claiming the project is verified.

## Troubleshooting

Run `agentsmith doctor --target .` first. It reports each instruction source, selected profile, managed capability, safety setting, runtime, verification coverage, and one next action. See the [troubleshooting guide](docs/17-troubleshooting.md) for recovery details.
