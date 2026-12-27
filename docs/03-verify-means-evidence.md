# Verify means evidence

You already own the word "verify" — every developer does. Here it means something stricter than
you're used to, and the difference is the single most load-bearing idea in the harness. If you
read one concept doc, read this one.

## The distinction

"It works." "The fix is in." "Should be fine now." — these are **claims**. Evidence is an
**artifact the verification produced**: a test that failed before the change and passes after, an
HTTP response from the actual endpoint, a rendered page you looked at, a row count that
reconciles, a diff of before/after output. The harness's Rule 2 draws the line absolutely:
no claim without evidence you actually produced. Not "it should," not "it looks right" — the
artifact, then the claim. Never the reverse.

## Why this is *the* rule for agent work specifically

Working with a capable human, you can partly trust the report because confidence and correctness
correlate — a senior engineer who says "tested it, works" usually did and it usually does. With
an agent that correlation is broken in a specific, dangerous way: **it generates plausible
success narratives at exactly the same fluency as true ones.** A report of what it did is a
probable-sounding text about work, and "probable-sounding" is precisely what the model is best
at. You cannot tell a real "all tests pass" from a confabulated one by reading it. Only an
artifact distinguishes them — which is why the harness runs on artifacts.

This isn't agent cynicism; it's the same reason your CI doesn't take the PR author's word that
tests pass. The harness just applies that instinct everywhere, because with an agent, *every*
claim is a PR author's word.

For one inspectable example, follow the
[First Verified Loop evidence chain](demos/first-verified-loop/README.md): the same failed readiness
value appears in status coverage, a named red test, the bounded fix, three passing phases, the real
command, a receipt, and a zero-drift resume. The accompanying claim map also states what that fixture
does not prove.

## Two kinds of proof — and most work needs both

**Tests** cover the deterministic part: this input produces that output. Binary, cheap to rerun,
the bedrock. But most real work has a part no assertion can reach: is the *approach* right, is
the tone right for this audience, is the analysis answering the actual question? That part needs
**evaluation** — a rubric, a second independent reviewer (human or an adversarial AI pass told to
find reasons to reject), a real run observed end-to-end. The strongest version of that second pass is
a second *tester*, not a second *reader*: an independent agent (e.g. the optional Codex CLI gate)
pointed at your diff to write and run its own tests or reproduce the bug — it *measures* something the
author can't fake, instead of re-reading the author's reasoning.

A document can pass every spellcheck and be wrong for its reader. A trading strategy can pass its
backtest *because* the backtest is the overfit artifact. Tests catch broken; evals catch
plausible-but-wrong — and plausible-but-wrong is the agent-era failure mode.

## What counts, per kind of work

Each profile sharpens "done and verified" for its territory — it's the first section to read in
yours. The flavor:

| Work | Evidence is… | A claim is… |
|---|---|---|
| **Software** | a test that failed before the fix and passes after; the *full* suite green | "the logic is correct now" |
| **DevOps** | the endpoint responding from *outside* the box, TLS valid, no restart loop | a command exiting 0; `docker ps` saying "running" |
| **Documents** | the *rendered* output read, links resolving | the source markdown "reading fine" |
| **Data** | totals reconciling against the source; row counts matching | "the transform looks right" |
| **Research** | every load-bearing claim traced to a source you actually opened | a confident synthesis |
| **Outreach** | the message rendered in every format/segment it fans out to | "the template works" (one of them did) |
| **Unattended loops** | a *separate* checker that reran the checks and quotes their output | the maker saying its own tests passed |

Two cross-cutting rules ride along. **Verify the whole chain:** correct at your layer isn't
correct at the layer the user sees — trace one concrete example end-to-end, and when a change
fans out to many consumers, check every one ("one of them works" is how the other five ship
broken). And **the maker is never the judge** for anything unattended: verification must measure
something the maker structurally cannot fake (the deep version is in
`profiles/autonomous-loops.md`).

## Verification has a shelf life

The subtlest failure, straight from this harness's incident log: files that had to survive an
untracking were verified present on disk — a real check, real evidence. Four git operations
later (a checkout, a merge, a `reset --hard`), they were gone. The `ls` had proved something true
*at step 1*, and the ground moved. It was caught only because the final report was about to claim
"nothing deleted," and that sentence got re-checked instead of asserted.

The rule that generalizes: **re-verify after the last destructive step, not after the step that
preserved it** — and check the *claim you're about to make*, at the moment you make it, not the
memory of the action that once made it true.

## The mechanical form

`agentsmith verify` reads `.harness/verify.conf` — one `label :: command` per line, run in
order, first failure stops — and is the gate for calling anything shippable. A fresh install starts
with an `unwired` placeholder, so it cannot report a vacuous pass before real checks exist. While
the placeholder is the only phase, `verify` does not run it: it stops with "not configured" (exit 2,
like a missing configuration), so neither a person nor an agent reads it as a failing project
check.

### A green check must prove that it looked

Exit code 0 means "no error seen". It does not mean "I looked". A test run that finds no tests, a
filter that matches nothing and a skipped suite can all end with 0. Say how many results a phase
must show, in a comment line directly above it:

```text
# at least 20 results: Ran (\d+) tests?
unit :: python3 -m unittest
# at least 5 results: ^ok
shell-tests :: bash tests/run.sh
```

The text after the colon is a Python regular expression. With a group, as in `(\d+)`, the number in
each match is added up. Without a group, the matching lines are counted. Colours are ignored, and
normal output and error output both count.

When the command ends with 0 but shows fewer results, the phase is `[not proven]`: the next phases
still run, the run ends with exit 3, and nothing says "passed". A receipt records the pattern, the
expected number and the number seen. A comment that starts with "at least" and has a colon or the word
"result" is read as this rule, and it stops the run when it cannot work. So most typing mistakes are caught. Choose a number a little below today's, so that a
removed test does not break the run but an empty suite does. `scripts/verify.sh` does not count
results; it refuses to run such a phase and points to `agentsmith verify`.

This does not prove that the tests are good. For that, break the code on purpose once and see the
test fail.

`agentsmith verify discover --target <path> --save <plan>` inspects common software manifests,
tests, the existing verification config, untrusted continuous-integration hints, and the names of
data files without running project commands. For data files it proposes a structure check and
warns that reconcile, totals, keys and traced-record phases need your own files and figures
([data checks](35-data-checks.md)). Its eight-cell coverage map separates configured checks, allow-listed
recommendations, manual evidence, missing coverage, and checks that do not apply. Review the saved
plan, preview the exact change with `agentsmith verify apply --plan <plan> --target <path>
--dry-run`, then run the same apply command without `--dry-run`. Apply rejects cross-project, stale,
edited-command, symbolic-link, and label-collision plans before changing the config; an actual
change receives an adjacent byte-exact backup. A phase whose required executable is absent from
`PATH` remains a recommendation with a warning; it is never reported as configured or proven.
No-op phases such as `true`, `echo`, `:`, and compound chains made only from stubs also remain
unproven. Existing label and command secrets are redacted from discovery plans and dry-run output
while apply preserves the original config bytes.

Discovery and apply configure repeatable checks. They do not prove those checks pass. Run
`agentsmith verify` after apply; then add the real-path and judgment evidence that automated phases
cannot supply.

For a safe worked example, `agentsmith demo first-loop --target <new-directory>` creates a
dependency-free launch-readiness checker whose baseline test fails because the implementation uses
`any` instead of `all`. The configured syntax, test, and real-path phases make the distinction
visible: changing the logic is not enough until `agentsmith verify` passes and the actual command
reports `NOT READY` for the supplied partial-check fixture.

Use `agentsmith verify --record <directory>` when the command evidence must survive the terminal
session. The optional receipt starts in `running`, is replaced atomically after each phase, and
finishes as `passed`, `failed`, `not-proven` or `error`. `not-proven` means that nothing failed, but a
phase showed fewer results than it must, or a [pack's phase](38-pack-format.md#how-a-check-runs)
could not prove its result; it is not a pass, and
`verify` ends with exit 3. When a phase fails, `verify` ends with that phase's exit code, or with 1
if the phase itself ended with 3. It records the config hash, Git/platform context,
selected filter, phase timing and exit codes, plus SHA-256 hashes of deterministic UTF-8 stdout and
stderr sidecars. Secret-shaped text is replaced before it reaches either the terminal or disk.
The destination must not already exist, so a later run cannot silently rewrite earlier evidence.
The receipt's `git` section names the tested tree (`tree`, from `git write-tree` of the tracked
state) and whether the worktree was `dirty`. A receipt stands only for that exact tree: one from
another tree, or from a dirty worktree, never counts as evidence for this one.

Only one gate runs in a worktree at a time. `agentsmith verify` and `scripts/verify.sh` share a
lock in the worktree's own Git directory, because two gates at once (two agents, or a hook and a
manual run) interleave fixtures and receipts. A second gate fails at once with exit status 2 and
names the holder's process ID and start time; `--wait` waits instead. A lock left by a process that
no longer runs is reclaimed. A gate that the holder itself starts, such as a phase that runs a
gate, shares the holder's lock. Where the Git directory cannot be written, as in Codex's command
sandbox, `agentsmith verify` says so and holds `.harness/verify.lock` instead. Every gate looks at
both places, so the two kinds of gate do not run together either.

A command receipt proves only the deterministic phases it captured. Browser screenshots, videos,
manual assertions, deployed-service checks, and other runtime or visual evidence stay separate;
reference those artifacts alongside the receipt when the work's end-to-end gate requires them.
