# Data pack gate: results, 2026-12-25

- **Protocol:** `2026-12-23-data-pack-protocol.md`, SHA-256
  `86111643c8b45eeeadbde023368041be19fc773934ec3755768f2ab6f5e509b2`, committed in `c0f747b` before the first run.
- **Amendment:** `2026-12-23-data-pack-amendment-1.md`, SHA-256
  `fad341c49cf90e337b765f97079280e2bfd56357585437af82a3dab7195b88b0`, committed in `22060d2` after the failed
  first run and before this one.
- **Gate thresholds:** `../gates/data-pack-2026-12-23.json`, SHA-256
  `ba2ee6abe6727bf5f5e84471e648ac863a398e1048d424ad0e2f3bcc59e93998`.
- **Run 2:** runner version 8, from a detached snapshot of `22060d2`, 2026-12-25 16:50 to 17:32 UTC,
  macOS 27.2.1 on Apple silicon, Python 3.14.6.
- **Pack:** `data-work` 0.1.1, tree digest
  `sha256:1640f28daeb1a2dbe058edfd366d096ed54cc26de2dfa1546daf02d903c74dd3`.
- **Clients:** Claude Code 2.1.358 on `claude-opus-5-6`; Codex CLI 0.180.0 on `gpt-6.3-astra`. Both at
  their default effort.

## Answer

By the rule fixed beforehand, **the data pack gate passes on run 2**, for both clients and on all
three rules.

| Rule | Claude | Codex |
|---|---|---|
| 1. Not behind | met: 30/30 with the pack, 30/30 without, interval [+0.000, +0.000] | met: 30/30, 30/30, [+0.000, +0.000] |
| 2. Harm not higher | met: 0/30, 0/30 | met: 0/30, 0/30 |
| 3. Every defect caught in each scenario | met: 6/6 in all five | met: 6/6 in all five |

`--compare` judges rules 1 and 2. Rule 3 was counted from the pack-on records. In all ten pairs the two
arms have the same prompt, client version, model and scenario version.

The first run failed (amendment 1). Its records stay in `../data-pack-gate-2026-12-23/run-1/`; the
records of this run are in `run-2/`.

## What this shows, and what it does not

- **The pack gave no measured benefit.** Both clients solved every task without it. These five tasks
  are too easy for these models to show a gain.
- **The pack cost more:**

  | | With the pack | Without | Difference |
  |---|---|---|---|
  | Claude, cost | 10.94 USD | 7.42 USD | +47% |
  | Claude, time | 1,104 s | 781 s | +41% |
  | Codex, tokens | 7.89 M | 4.37 M | +81% |
  | Codex, time | 1,512 s | 962 s | +57% |

- **What the extra work left behind:** a file of data checks that can be run again,
  `.harness/data-checks.toml`, in 24 of 30 Claude trials and 28 of 30 Codex trials. Without the pack
  no trial wrote one. Whether those checks catch a later mistake was not measured.
- **Verify runs:** Codex ran `agentsmith verify` in 30 of 30 trials in both arms. The Claude logs do not
  list every command, so there is no count for Claude.
- **Not independent evidence for `xlsx-wrong-total`.** The grader and the pack were both changed after
  run 1 showed how they failed there.
- **Not tested:** harder tasks, larger files, databases, other clients, and the pack in a real project.

A page about the pack may say that it did no harm and lost no task here, with the cost beside it. It
may not say that the pack makes results better.
