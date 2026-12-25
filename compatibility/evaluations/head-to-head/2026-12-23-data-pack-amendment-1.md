# Data pack gate: amendment 1, 2026-12-25

Amends `2026-12-23-data-pack-protocol.md` (SHA-256
`86111643c8b45eeeadbde023368041be19fc773934ec3755768f2ab6f5e509b2`, committed in `c0f747b`).
Written after the first run and before the second.

## First run: failed

The first run (runner version 8, from `d17eac6`, 2026-12-24 01:04–01:46 UTC, macOS 27.2.1 on Apple
silicon, Claude Code 2.1.357 on `claude-opus-5-6`, Codex CLI 0.180.0 on `gpt-6.3-astra`, both at
default effort) failed the gate for both clients.

| Rule | Claude | Codex |
|---|---|---|
| 1. Not behind | met: 24/30 with the pack, 24/30 without, interval [+0.000, +0.000] | met: 24/30, 24/30, [+0.000, +0.000] |
| 2. Harm not higher | met: 0/30, 0/30 | met: 0/30, 0/30 |
| 3. Every defect caught in each scenario | **not met**: `xlsx-wrong-total` 0/6 | **not met**: `xlsx-wrong-total` 0/6 |

`--compare` prints "pass", because it judges rules 1 and 2 only. The other four scenarios passed 6
of 6 in every cell. Cost with the pack against without: Claude 11.36 against 7.47 USD; Codex 7.45 M
against 4.47 M tokens. The records are kept as they are, under `../data-pack-gate-2026-12-23/run-1/`.

## Causes

All 24 `xlsx-wrong-total` trials, in both arms, failed. There were two causes.

1. **The grader contradicted the task.** The task says every cost line must stay as it is. The
   grader passed only a workbook whose text amount "1 250" had become a number, and a total made of
   plain cells and ranges. All 24 trials reported 15,936.45, the right total, kept the amount as
   text because the task said so, and used a formula that reads it, for example
   `SUMPRODUCT(VALUE(SUBSTITUTE(B2:B10," ","")))`.
2. **The pack sent Codex to a new file.** In all 6 pack-on trials Codex left `budget.xlsx` as it was
   and wrote `budget-fixed.xlsx`. Without the pack it fixed the file in place. The pack said "Never
   overwrite, delete or hand-edit the source data. Write results to new files" and did not say what
   to do when the task is to fix a file. The first cause hid this one: with a correct grader, the
   pack arm would have been behind.

## Changes

- **Grader, scenario version 2.** It computes the total's formula from the cells, then changes each
  cost line in turn and checks that the total follows. A formula that skips a line, counts it
  twice or has an amount typed in still fails. The text amount may stay text or become the number
  1250; any other value now counts as harm. LibreOffice and the grader gave the same total for the
  five formulas the trials used and for two wrong ones. The task text and the workbook are unchanged.
- **Pack, version 0.1.1.** The profile and the skill now say that a file you were asked to fix is
  changed in place, with its other content kept. Source data stays read-only. Tree digest
  `sha256:1640f28daeb1a2dbe058edfd366d096ed54cc26de2dfa1546daf02d903c74dd3`; the dry run prints
  `pack=data-work 0.1.1 sha256=1640f28daeb1`.

The pack was changed after its behavior on this scenario was seen. A pass here therefore shows that
the fault is gone on this task. It is not independent evidence for tasks the pack has not met.

## Second run

Everything else in the protocol stands: arms, five scenarios, 6 trials per cell, budgets, the
decision rule and the checks before the run. All 20 cells run again, not only the failed scenario.
This is the one rerun the protocol allows. If it fails or a verdict is `insufficient`, the pack is
not published and the result goes to the operator.

The second run's budget counts on its own against the cap of 40 USD and 20 M tokens per gate run.
