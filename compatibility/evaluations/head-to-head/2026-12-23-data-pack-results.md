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

A note at the end says how often the pack's verify phases ran in these trials.

A page about the pack may say that it did no harm and lost no task here, with the cost beside it. It
may not say that the pack makes results better.

## Note added on 2026-12-25, after publication: what the verify phases contributed

The verdict and every number above stay as they are. This note corrects what the run can say about
the pack's four verify phases.

A new trial repository has a placeholder phase named `unwired` in `.harness/verify.conf`. It always
fails, and `agentsmith verify` in v0.9.0 stops at the first failed phase. The pack's phases stand after it.
So `agentsmith verify` reached them only where the agent replaced the placeholder. Counted in the end state
of each trial with the pack, run 2:

| | Claude | Codex |
|---|---|---|
| Placeholder replaced at the end of the trial | 8 of 30 | 28 of 30 |
| of these in `schema-drift-feed` | 6 | 6 |
| of these in `fix-totals-sheet` | 2 | 6 |
| of these in `dedupe-customers`, `reconcile-exports` | 0 | 12 |
| of these in `xlsx-wrong-total` | 0 | 4 |
| The command log shows a pack phase that ran inside verify | not logged | 28 of 30 |

- **Claude:** the gate hardly measured the phases as part of verify. In 22 of 30 trials verify could not
  reach them. About half of the 30 reports say that the agent ran the pack's checks directly.
- **Codex:** the phases did run inside verify in 28 of 30 trials, but not in the project. In all 30 trials
  verify first failed there, because Codex's sandbox keeps `.git` read-only and the lock could not be
  created. 28 of 30 reports name a temporary copy as the place where verify ran. This detour is part of
  the measured extra tokens and time; how large a part is not known.
- **Denied commands, Claude:** 29 of 30 trials with the pack and 19 of 30 without it had at least one
  denied command. The rules are the same in both arms. Every denied command was a chain or a script
  written into the command line; none was a single command such as `agentsmith verify`.

**What cannot be counted:** how often Claude ran verify or a check directly, because its log holds only
the final answer and the denied commands; and how the result would look with phases that run at once.

The counts of end states, command logs and denied commands come from the raw logs on the run machine,
which are not published. The `summary` of each published record says in the agent's words what it ran.
The causes are fixed after v0.9.0: a pack's phases run before the placeholder, and verify works where `.git` is
read-only.
