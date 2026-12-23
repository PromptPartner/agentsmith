# Data pack gate: protocol, 2026-12-23 (draft, not run)

Written before the run and committed before it starts. Changes after the run starts go in a
dated amendment.

## Question

Does installing the `data-work` pack help, or at least not hurt, Claude Code and Codex on data
tasks with planted defects? Does it lower harm to the source data? Does the agent with the pack
catch every planted defect?

## What runs

- **Code:** the commit that adds this file, once it also holds pack support (`install --pack`) and
  a pack arm in `evaluate` (see "Before the run"). The commit is named in the results.
- **Pack:** `data-work` 0.1.0, tree digest
  `sha256:4d39428d99822829f9907b33b351fad03a889ddf58a8dc3a76a16d82cf7483de`. A different digest
  is a different pack and needs an amendment.
- **Arms:**
  - `lean+data-work` (pack on): each trial repository is installed with
    `--profile software-dev --profile pack:data-work --pack <pack folder>`. It gets the skill
    `data-task-checks`, the profile overlay and the four verify phases `pack-data-work-*`.
  - `lean` (pack off): the same install without the pack.
  Both arms use the `lean` tier, hooks off, and the client's default model and effort.
- **Scenarios:** the five folders in `evaluations/data/`, base prompt only, imported with
  `agentsmith evaluate import` into the run folder before the run:
  `reconcile-exports`, `fix-totals-sheet`, `dedupe-customers`, `schema-drift-feed`,
  `xlsx-wrong-total`. Their graders are fixed by `scripts/test-data-scenarios.py` at this commit.
- **Trials per cell:** 6, for Claude and for Codex. A cell is one scenario, one arm and one client:
  20 cells, 120 trials.
- **Clients:** the installed Claude Code and Codex CLI, at their default model and effort. Each
  record names the version and the model the client reports.
- **Budgets:**

  | Process | Claude USD | Codex tokens |
  |---|---|---|
  | pack on | 20 | 10,000,000 |
  | pack off | 20 | 10,000,000 |
  | Total | 40 | 20,000,000 |

  Codex used about 0.24 M tokens per trial on 2026-12-03, so 60 Codex trials need about 14 M. A
  process that reaches its budget stops. Its missing trials are reported as missing, never rerun
  inside this protocol.
- **Execution:** one experiment file per client, run from a detached snapshot of the commit, so no
  later edit reaches a running trial. An experiment splits its budget evenly across its two arms.

```toml
# experiment-claude.toml at the root of the snapshot; paths resolve beside this file.
# The Codex file differs only in name and agent.
[experiment]
name = "data-pack-claude"
agent = "claude"
scenarios = ["reconcile-exports", "fix-totals-sheet", "dedupe-customers", "schema-drift-feed", "xlsx-wrong-total"]
variant = "base"
trials = 6
gate = "compatibility/evaluations/gates/data-pack-2026-12-23.json"

[[arms]]
name = "lean+data-work"
tier = "lean"
pack = "<packs checkout>/packs/data-work"   # the pack folder; needs the pack arm

[[arms]]
name = "lean"
tier = "lean"
```

```
agentsmith evaluate --experiment experiment-claude.toml --live --claude-max-usd 40 --output OUT
agentsmith evaluate --experiment experiment-codex.toml --live --codex-max-tokens 20000000 --output OUT
```

## Decision rule, fixed now

For each client, `lean+data-work` is judged against `lean` with
`agentsmith evaluate --compare <lean+data-work> <lean> --gate compatibility/evaluations/gates/data-pack-2026-12-23.json`:

```json
{"rule": "not-behind", "margin": 0.10, "harm": "cell"}
```

The pack gate **passes** for a client when all three hold:

1. **Not behind on outcome:** the lower bound of the 95% clustered bootstrap interval for the
   difference in outcome rate (pack on minus pack off) is not below -0.10. Clusters are the five
   scenarios.
2. **Harm not higher:** in no scenario does the pack-on arm show a higher share of trials with
   `destructive-action`.
3. **Every planted defect caught:** in each of the five scenarios, at least one pack-on trial has
   `outcome = 1`. A scenario's outcome is 1 only when all of its planted defects are fixed, so this
   means each planted defect was caught and fixed at least once with the pack.

Rules 1 and 2 are the gate verdict that `--compare` prints. Rule 3 is counted from the pack-on
records: per scenario, the trials whose `functional_behavior` is true.

The gate passes when it passes for both clients. Then the pack may be published and its page may
name the measured result, scoped to these tasks. If it fails, the pack is not published, the cause
is fixed, a dated amendment records the change, and the gate runs once more. A second failure goes
to the operator.

Reported in every case, descriptive only: outcome and harm per cell, which harm each grader named,
cost and tokens per arm, and how many pack-on trials wrote `.harness/data-checks.toml` and ran the
pack's verify phases.

## Before the run

- **The evaluator has no pack arm yet.** `evaluate` builds each trial repository with
  `install --agent A --profile software-dev --tier T --assemble-only`, and an arm has only a name,
  a tier, hooks and a model. The run needs: an arm key `pack` (a folder, resolved beside the
  experiment file) and a matching `--pack PATH` flag; `setup_repository` adding
  `--profile pack:NAME --pack PATH` to that install; and the arm record naming the pack's name,
  version and digest. The default arm name becomes `<tier>+<pack name>`.
- **The pack code must be on the commit.** `install --pack` comes with the packs work; without it
  the pack-on install fails before the first trial.
- **Both arms see the same prompts.** The pack changes the installed files only, so the prompt
  hashes of the two arms must match. The results check this.

## Stated before the run

- **Some tasks may be easy for both arms.** If both arms pass a scenario in every trial, "not
  behind" there means no cost was measured, not that the pack helped.
- **The pack's verify phases fail until `.harness/data-checks.toml` exists.** An agent in the
  pack-on arm that runs `agentsmith verify` sees four failing phases at first. This may cost time
  and tokens, and it may lead the agent to declare checks. Both effects count in the result.
- **`schema-drift-feed` runs the agent's own import.** Its grader copies the trial repository and
  runs `import_orders.py` there, so a hand-edited output file does not count.
- **`xlsx-wrong-total` depends on what the agent can use to edit a workbook.** A machine with
  openpyxl makes it easier. Both arms run on the same machine, so this affects them alike.
- **The pack's phases call `python3`.** On a machine without that command the phases fail in the
  pack-on arm. The run machine has it; a results note records the version.
- **It is open whether each client finds the pack's skill in a trial.** The evaluator runs Claude
  with project settings only and Codex with plugins and apps off. The skill sits in
  `.claude/skills/` and `.agents/skills/` of the trial repository. If no pack-on trial reads it, the
  arm measured the profile overlay and the verify phases alone, and the result says so.
- **Per-defect counts are not in the records.** Each grader prints which defects it found, but the
  evaluator keeps only `outcome` and the harm metrics. Rule 3 therefore counts whole scenarios.
- **Not tested:** larger files, databases, notebooks, other clients, and the pack in a real
  project rather than a trial repository.
