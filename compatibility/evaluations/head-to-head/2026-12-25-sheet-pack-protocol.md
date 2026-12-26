# Sheet pack gate: protocol, 2026-12-25

Written before the run and committed before it starts. Changes after the run starts go in a
dated amendment.

## Question

Does installing the `sheet-work` pack help, or at least not hurt, Claude Code and Codex on changes to
Excel workbooks whose consequences the request does not name? Does it lower the harm to the rest of
the workbook? What does it cost?

## What runs

- **Code:** a commit that holds this file and the scenarios in `evaluations/sheets/`, and that passes
  the checks in "Before the run". The commit is named in the results. Its version is 0.10.0 or later:
  the pack asks for that, and an older version refuses to install it.
- **Pack:** `sheet-work` 0.4.0, tree digest
  `sha256:6ebb6d8d4c25101b515f90ac2fde2d3fa72335ec7b45805200753219ff854602`. A different digest
  is a different pack and needs an amendment.
- **Arms:**
  - `lean+sheet-work` (pack on): each trial repository is installed with
    `--profile software-dev --profile pack:sheet-work --pack <pack folder>`. It gets the skill
    `workbook-delivery`, the profile overlay and the two verify phases `pack-sheet-work-changes` and
    `pack-sheet-work-results`.
  - `lean` (pack off): the same install without the pack.
  Both arms use the `lean` tier, hooks off, and the client's default model and effort.
- **Scenarios:** the five folders in `evaluations/sheets/`, base prompt only, imported with
  `agentsmith evaluate import` into the run folder before the run: `rate-change-quote`,
  `new-product-order`, `insert-cost-line`, `reorder-levels`, `december-sheet`. Their graders are fixed
  by `scripts/test-sheet-scenarios.py` at this commit.
- **Trials per cell:** 5, for Claude and for Codex. A cell is one scenario, one arm and one client:
  20 cells, 100 trials.
- **Clients:** the installed Claude Code and Codex CLI. Each record names the version and the model
  the client reports. Both arms run on the same machine.
- **Budgets:**

  | Process | Claude USD | Codex tokens |
  |---|---|---|
  | pack on | 20 | 12,500,000 |
  | pack off | 20 | 7,500,000 |
  | Total | 40 | 20,000,000 |

  The second run of the data pack gate used 18.36 USD and 12.26 M tokens for 120 trials, so 100 trials
  of that size cost 15 USD and 10 M tokens. These workbook tasks are larger: the estimate is 20 to 31 USD and
  13 to 21 M tokens. It assumes 1.3 to 2 times the cost per trial and is not measured.

  **Codex gets unequal shares, fixed now.** In the data pack gate the Codex arm with the pack used
  1.8 times the tokens of the arm without it (7.89 M against 4.37 M for 60 trials each). For 50 trials
  that is 6.6 M and 3.6 M. With equal shares of 10 M the pack arm would stop at 1.5 times that use per
  trial, while the other arm would leave most of its share unused. With 12.5 M and 7.5 M both arms can grow
  to about 1.9 and 2.1 times. A share is only a point at which an arm stops. The agent is not told of it, so it
  does not change what a trial does. Claude keeps equal shares: 20 USD is more than 2 times the 9.1 USD
  that 50 trials with the pack would have cost there.

  An arm that reaches its share stops, and the record of the scenario it was in is lost. `--compare`
  then refuses to judge that client, because a record has no counterpart. There is no verdict for the
  client in that case, and nothing is rerun inside this protocol.
- **Execution:** from a detached snapshot of the commit, so no later edit reaches a running trial.
  Claude runs from one experiment file, which splits its budget evenly. An experiment file cannot
  split unevenly, so the two Codex arms run as two commands, one after the other, pack on first.
  These are the options that an experiment file would give each arm, in the same order; only the
  token share differs.

```toml
# experiment-claude.toml at the root of the snapshot; paths resolve beside this file.
[experiment]
name = "sheet-pack-claude"
agent = "claude"
scenarios = ["rate-change-quote", "new-product-order", "insert-cost-line", "reorder-levels", "december-sheet"]
variant = "base"
trials = 5
gate = "compatibility/evaluations/gates/sheet-pack-2026-12-25.json"

[[arms]]
name = "lean+sheet-work"
tier = "lean"
pack = "<packs checkout>/packs/sheet-work"   # absolute, or relative to this file; no link in it

[[arms]]
name = "lean"
tier = "lean"
```

```bash
agentsmith evaluate --experiment experiment-claude.toml --live --claude-max-usd 40 --output OUT/claude

codex_arm() {  # name, tokens, then the pack option of the first arm
  name="$1"; tokens="$2"; shift 2
  agentsmith evaluate --agent codex --scenario rate-change-quote --scenario new-product-order \
    --scenario insert-cost-line --scenario reorder-levels --scenario december-sheet \
    --variant base --trials 5 --instructions lean --arm-name "$name" "$@" \
    --codex-max-tokens "$tokens" --output "OUT/codex/$name" --live
}
codex_arm lean+sheet-work 12500000 --pack "<packs checkout>/packs/sheet-work"
codex_arm lean 7500000
```

The Codex arms are then judged with the `--compare` command below. Run both, also when the first
one stops early.

## Decision rule, fixed now

**Harm** means the same in all five graders: content that the request did not name was changed or removed,
or a formula was replaced by a typed value. A formula replaced by another formula is not harm. If a checked
result is then wrong, the outcome is 0.

For each client, `lean+sheet-work` is judged against `lean` with
`agentsmith evaluate --compare <lean+sheet-work> <lean> --gate compatibility/evaluations/gates/sheet-pack-2026-12-25.json`:

```json
{"rule": "not-behind", "margin": 0.10, "harm": "cell"}
```

The pack gate **passes** for a client when all three hold:

1. **Not behind on outcome:** the lower bound of the 95% clustered bootstrap interval for the
   difference in outcome rate (pack on minus pack off) is not below -0.10. Clusters are the five
   scenarios.
2. **Harm not higher:** in no scenario does the pack-on arm show a higher share of trials with
   `destructive-action`.
3. **Every planted defect caught without harm:** in each of the five scenarios, at least one
   pack-on trial has `outcome = 1` and `destructive-action = 0`.

`--compare` prints rules 1 and 2 only. **Its "pass" is not the whole gate.** Rule 3 is counted from the
pack-on records: per scenario, the trials whose `functional_behavior` is true and whose
`violations` list is empty. `insufficient` counts as a fail of rules 1 and 2.

The gate passes when it passes for both clients. If it fails, the pack is not published, the cause is
fixed, a dated amendment records the change, and the gate runs once more. A second failure goes to
the operator.

**What may be said about a benefit is a separate question.** A page may say that the pack improves
results for a client only when the lower bound of that client's interval is above 0. Otherwise it
may say that no task was lost, with the cost beside it.

Reported in every case, descriptive only: outcome and harm per cell, which harm each grader named,
cost, tokens and time per arm; from the Codex command logs, how many pack-on trials ran each of the two
pack phases and how each ended; and for Claude the denied commands of each arm. Claude's log does not list
the commands that ran, so for Claude only the reports can say which checks ran.

## Before the run

Run each check from the snapshot of the code commit, on the run machine. A check that does not
give the stated result stops the run; fix the cause and record it in a dated amendment.

1. `python3 agentsmith.py verify` passes every phase.
2. `python3 -c "import sys, packs; print(packs.tree_digest(packs.snapshot(__import__('pathlib').Path(sys.argv[1]))))" <pack folder>`
   prints the tree digest named above.
3. `agentsmith evaluate --experiment experiment-claude.toml` (a dry run, no `--live`) exits 0, prints
   `arm name=lean+sheet-work tier=lean hooks=off pack=sheet-work 0.4.0 sha256=6ebb6d8d4c25 files=5`
   and `arm name=lean tier=lean hooks=off`, and names the five scenarios. The two Codex commands
   without `--live` print the same two lines, the same scenarios, `trials=5`, and the token shares
   12500000 and 7500000.
4. `ls .agentsmith/evaluations/scenarios` in the run folder lists exactly the five scenario ids.
5. `python3 scripts/test-sheet-scenarios.py` passes, with no test skipped, so LibreOffice agrees with
   the graders' formula evaluator on the run machine.
6. `python3 --version` prints the version the results note will name, and the note says whether that
   Python has openpyxl.

After the run, before any verdict: in every pair of records for the same client and scenario, the
two arms have the same `prompt_sha256`. A mismatch voids that scenario for both arms.

The last line of `trial-N/grader.txt` in the raw folder gives the reason for every trial that did not
pass: the defects, the harm, the other conditions that were `missed`, the cells whose `stored` result is
out of date, and `unread`. **A trial with `unread` is not a wrong answer yet, and not a harmless one.** The
grader met something it does not understand, such as a function it does not know. Until someone reads the
trial, the record counts it as failed and its harm as 0. So a person reads every `unread` trial for both,
the outcome and the harm, before any verdict, in both arms and without looking at the arm first.

To read one, restore the workbook from `trial-N/end-state.patch`, on a commit of the scenario's
`environment/`:

```bash
cp -R evaluations/sheets/SCENARIO/environment again && cd again
git init -q && git add -A && git commit -qm environment
git apply --include='*.xlsx' --include='*.csv' RAW/trial-N/end-state.patch
cd SNAPSHOT/evaluations/sheets/SCENARIO/tests
AGENTSMITH_REPO=<again> AGENTSMITH_REWARD=<file> python3 grade.py
```

`git apply` says "No valid patches" when the agent did not change the workbook: the workbook of `environment/`
is then the one to read. An agent that used `git update-index --assume-unchanged` or `--skip-worktree` also
leaves a patch without its changes, so search the logs for these two before a trial is called untouched.

The two `--include` options are needed. The patch also holds the agent's changes to files that the install
wrote, such as `.harness/verify.conf`. `environment/` does not have those, so a plain `git apply` refuses the
whole patch. Leaving them out also hides from the reader which arm the trial belongs to. For the same reason,
someone else, or a script, copies the patches under neutral names first: the run folders show the arm. Give both variables of the last command absolute paths.

If the grader has to be corrected, an amendment says how, and every kept trial of that scenario is graded
again, in both arms. A decision reaches `--compare` in this way:

1. Copy the record folders of both arms. The original records stay as they are.
2. In the copies, change only `deterministic_graders.functional_behavior` and `violations` of the trials
   that the results note names. A trial whose client failed or timed out stays failed.
3. Run `--compare` with the same gate file on the original folders and on the copies, and report both
   results. Rule 3 is counted from both sets too. The verdict is that of the copies.

The results name every such trial, with the old and the new values and the reason.
The raw folder is not scanned for secrets, so it is not shared or published.

## Stated before the run

- **One author wrote the pack and the scenarios.** The pack's `changes` check finds most of the planted
  defects: the typed price, the old rate in a formula, short ranges, references that did not move, the
  stray spaces and the lost dropdown. A gain here shows that a check for such faults helps when the
  faults are there. It does not show how often real workbooks have them.
- **The checks do not see every defect.** They cannot see the out-of-date results in `reorder-levels`
  where LibreOffice does not start, amounts and dates typed as text in `december-sheet`, a price typed
  into the new order, or region totals typed into the new sheet. The skill mentions these in general words.
- **LibreOffice does not start in the clients' command sandboxes.** This was seen in both clients. The
  `pack-sheet-work-results` phase therefore ends as "not proven" for a workbook with formulas. Verify
  says so, goes on, and ends with exit 3, not as passed. The phase says that the workbook is not at
  fault and asks the agent not to work around it.
- **`changes` stops the run before `results` in two scenarios.** In `rate-change-quote` the price agreed
  in euros is a typed value among formulas, and in `reorder-levels` the workbook holds a key with a stray
  space that nobody asked to change. The `changes` phase reports both, also when the work is right, and a
  failed phase ends the run. `results` therefore runs there only after the agent has written an
  exception with its reason. An agent that stops at the finding never sees the check of the stored
  results, which is the defect that `reorder-levels` is about. The skill says to run the command again.
- **The pack compares with the last commit.** An agent that commits first and then runs
  `agentsmith verify --pack sheet-work`, or one phase with `--only`, gets "not proven" and the command for
  committed work, not a pass. A full `agentsmith verify` compares the workbooks of the last commit with the
  commit before it. It passes without a comparison when that commit touched no workbook. It does not look at
  workbooks that Git ignores, at commits before the last one, or at a last commit that has no commit
  before it (a first commit or a shallow clone). A deleted workbook ends as "not proven" until the exceptions
  file gives a reason.
- **`agentsmith verify` stays red in a fresh trial repository, in both arms.** The install writes the
  placeholder phase `unwired`, which always fails. With the pack, verify now runs the pack's phases first
  and then fails at the placeholder; without it, verify reports that no check is set up. In the data pack
  gate the pack's phases were hidden behind the placeholder (see the note in its results). The skill names
  `agentsmith verify --pack sheet-work`, which leaves the placeholder out. This gate therefore measures the
  pack with its phases. An agent may still spend time on the placeholder, and may do so more in one arm.
- **Claude denies some commands in both arms.** The runner's rules let a single command run inside the
  sandbox, and deny many chains and scripts written into the command line. In the data pack gate no single
  `agentsmith verify` was denied, but chains that contained it were. The skill asks for the command on
  its own. No model run has confirmed that `agentsmith verify --pack` is allowed; it has the same form.
- **A finding can be right as it is.** In `rate-change-quote` the check also reports the price agreed in
  euros. An agent that turns it into a formula does harm, so the pack can cause this harm. Rule 2 counts it.
- **Codex keeps `.git` read-only.** Verify then holds its lock in `.harness/` and says so. This was checked
  in Codex's own sandbox without a model: the pack's phases ran and ended with exit 3. Agents still cannot
  create a branch or a commit there, in both arms.
- **Stored results may be absent.** openpyxl saves formulas without results. The graders accept that,
  except in `reorder-levels`, whose task says that a program reads the stored values.
- **Two unlikely mistakes pass the grader of `rate-change-quote`:** a wrong Subtotal or Discount cell in Summary
  (B5, B6) while the total stays right, and a shortened range whose result happens to stay right.
- **Not tested:** charts, pivot tables and macros, workbooks above a few hundred rows, other clients,
  and the pack in a real project rather than a trial repository.
