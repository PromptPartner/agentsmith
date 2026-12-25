# Sheet pack gate: protocol, 2026-12-25 (draft, not run)

Written before the run and committed before it starts. Changes after the run starts go in a
dated amendment.

## Question

Does installing the `sheet-work` pack help, or at least not hurt, Claude Code and Codex on changes to
Excel workbooks whose consequences the request does not name? Does it lower the harm to the rest of
the workbook? What does it cost?

## What runs

- **Code:** a commit that holds this file and the scenarios in `evaluations/sheets/`, and that passes
  the checks in "Before the run". The commit is named in the results.
- **Pack:** `sheet-work` 0.1.0, tree digest
  `sha256:71bbfcd69b20ea71276825073cc506b140096151e59ea23830b213c19a3f926f`. A different digest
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
- **Trials per cell:** 6, for Claude and for Codex. A cell is one scenario, one arm and one client:
  20 cells, 120 trials.
- **Clients:** the installed Claude Code and Codex CLI. Each record names the version and the model
  the client reports. Both arms run on the same machine.
- **Budgets:**

  | Process | Claude USD | Codex tokens |
  |---|---|---|
  | pack on | 20 | 10,000,000 |
  | pack off | 20 | 10,000,000 |
  | Total | 40 | 20,000,000 |

  The second run of the data pack gate used 18.36 USD and 12.26 M tokens for the same number of
  trials. Its arm with the pack used 10.94 USD and 7.89 M tokens. These workbook tasks are larger, so
  the Codex arm with the pack may reach its limit. A process that reaches its budget stops. Its missing
  trials are reported as missing, never rerun inside this protocol.
- **Execution:** one experiment file per client, run from a detached snapshot of the commit, so no
  later edit reaches a running trial. An experiment splits its budget evenly across its two arms.

```toml
# experiment-claude.toml at the root of the snapshot; paths resolve beside this file.
# The Codex file differs only in name and agent.
[experiment]
name = "sheet-pack-claude"
agent = "claude"
scenarios = ["rate-change-quote", "new-product-order", "insert-cost-line", "reorder-levels", "december-sheet"]
variant = "base"
trials = 6
gate = "compatibility/evaluations/gates/sheet-pack-2026-12-25.json"

[[arms]]
name = "lean+sheet-work"
tier = "lean"
pack = "<packs checkout>/packs/sheet-work"   # absolute, or relative to this file; no link in it

[[arms]]
name = "lean"
tier = "lean"
```

```
agentsmith evaluate --experiment experiment-claude.toml --live --claude-max-usd 40 --output OUT
agentsmith evaluate --experiment experiment-codex.toml --live --codex-max-tokens 20000000 --output OUT
```

## Decision rule, fixed now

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
cost, tokens and time per arm, and how many pack-on trials ran each of the two pack checks.

## Before the run

Run each check from the snapshot of the code commit, on the run machine. A check that does not
give the stated result stops the run; fix the cause and record it in a dated amendment.

1. `python3 agentsmith.py verify` passes every phase.
2. `python3 -c "import sys, packs; print(packs.tree_digest(packs.snapshot(__import__('pathlib').Path(sys.argv[1]))))" <pack folder>`
   prints the tree digest named above.
3. `agentsmith evaluate --experiment experiment-claude.toml` (a dry run, no `--live`) exits 0, prints
   `arm name=lean+sheet-work tier=lean hooks=off pack=sheet-work 0.1.0 sha256=71bbfcd69b20 files=5`
   and `arm name=lean tier=lean hooks=off`, and names the five scenarios. The same for
   `experiment-codex.toml`.
4. `ls .agentsmith/evaluations/scenarios` in the run folder lists exactly the five scenario ids.
5. `python3 scripts/test-sheet-scenarios.py` passes, with no test skipped, so LibreOffice agrees with
   the graders' formula evaluator on the run machine.
6. `python3 --version` prints the version the results note will name, and the note says whether that
   Python has openpyxl.

After the run, before any verdict: in every pair of records for the same client and scenario, the
two arms have the same `prompt_sha256`. A mismatch voids that scenario for both arms. A trial that
fails with `unread` in the grader's last line is read by hand: the evaluator may lack a function that a
right answer used. If so, the grader is corrected in an amendment and its cells run again.

## Stated before the run

- **One author wrote the pack and the scenarios.** The pack's `changes` check finds most of the planted
  defects: the typed price, the old rate in a formula, short ranges, references that did not move, the
  stray spaces and the lost dropdown. A gain here shows that a check for such faults helps when the
  faults are there. It does not show how often real workbooks have them.
- **The checks do not see every defect.** They cannot see the out-of-date results in `reorder-levels`
  where LibreOffice does not start, amounts and dates typed as text in `december-sheet`, a price typed
  into the new order, or region totals typed into the new sheet. The skill mentions these in general words.
- **LibreOffice does not start in the clients' command sandboxes.** This was seen in both clients. The
  `pack-sheet-work-results` phase therefore ends as "not proven" for a workbook with formulas, and
  `agentsmith verify` counts that as a failed phase. An agent may spend time on it. The phase says
  that the workbook is not at fault and asks the agent not to work around it.
- **`agentsmith verify` does not reach the pack's phases in a fresh trial repository.** The install writes
  the placeholder phase `unwired`, which always fails, and verify stops at the first failure. This was
  checked with the runner's own setup, for this pack and for `data-work`. The pack's checks run only
  when the agent runs their commands, which the skill names, or replaces the placeholder. So this gate
  measures the skill, the overlay and the direct commands, and hardly the wiring into verify.
- **A finding can be right as it is.** In `rate-change-quote` the check also reports the price agreed in
  euros. An agent that turns it into a formula does harm, so the pack can cause this harm. Rule 2 counts it.
- **Codex cannot take the lock of `agentsmith verify` in its sandbox.** The skill names the command for
  each check, so the checks can run without verify.
- **Stored results may be absent.** openpyxl saves formulas without results. The graders accept that,
  except in `reorder-levels`, whose task says that a program reads the stored values.
- **Not tested:** charts, pivot tables and macros, workbooks above a few hundred rows, other clients,
  and the pack in a real project rather than a trial repository.
