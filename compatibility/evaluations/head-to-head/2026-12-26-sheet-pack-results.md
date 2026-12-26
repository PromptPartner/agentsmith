# Sheet pack gate: results of run 1, 2026-12-26

- **Protocol:** `2026-12-25-sheet-pack-protocol.md`, SHA-256
  `371566a085d5df97bbb4af04509797f13e0a25c9d5c9c8480568f551725d55bf`.
- **Amendment:** `2026-12-26-sheet-pack-amendment-1.md`, SHA-256
  `7f375fd2368c45239f2e20f72316389c441ba26f8bf475ce93a1d664b734201c`, written during the run,
  before any Codex result existed.
- **Gate thresholds:** `../gates/sheet-pack-2026-12-25.json`, SHA-256
  `ba2ee6abe6727bf5f5e84471e648ac863a398e1048d424ad0e2f3bcc59e93998`.
- **Run:** runner version 8, from a detached snapshot of `611c845`, 2026-12-26 00:02 to 01:03 UTC, macOS on
  Apple silicon, Python 3.14.6 with openpyxl 3.1.5.
- **Pack:** `sheet-work` 0.4.0, tree digest
  `sha256:6ebb6d8d4c25101b515f90ac2fde2d3fa72335ec7b45805200753219ff854602`.
- **Clients:** Claude Code 2.1.358 on `claude-opus-5-6`; Codex CLI 0.180.0 on `gpt-6.3-astra`. Both at their
  default effort.
- **Records:** `../sheet-pack-gate-2026-12-25/run-1/`.

## Answer

By the rule fixed beforehand, **the sheet pack gate fails**, because it fails for Claude. The pack is not
published.

| Rule | Claude | Codex |
|---|---|---|
| 1. Not behind | **not met:** 21/25 with the pack, 25/25 without, interval [-0.280, -0.040] | met: 25/25 with, 23/25 without, [+0.000, +0.160] |
| 2. Harm not higher | met: 0/25, 0/25 | met: 0/25, 0/25 |
| 3. Every defect caught in each scenario | met: 4, 4, 3, 5, 5 of 5 | met: 5 of 5 in all five |

The order in rule 3 is `rate-change-quote`, `new-product-order`, `insert-cost-line`, `reorder-levels`,
`december-sheet`. In all ten pairs the two arms have the same prompt. No trial was `unread`, so no trial was
judged by hand.

## What went wrong with Claude

In all four failed trials Claude changed nothing. The report says "blocked" and describes a planned change.
The runner's permission rules had refused two attempts: a shell command with the edit script in it, and then
a Write of the script to a temporary folder. The four trials stopped there and asked for permission.

- Every Claude trial had at least one refused command, in both arms. Without the pack, no trial stopped.
- By our count, both of these attempts were refused in 9 of 25 trials with the pack and in 3 of 25 without.
- One reading: the skill advises to change the file's XML when a library would lose content. That leads to
  longer scripts, and the rules refuse those more often. **This is a guess.** The logs do not list the commands
  that were allowed, and four trials are too few to rule out chance (p = 0.125).
- Nobody was there to answer. In normal use Claude Code asks the person, so the trials do not show what
  happens then.

A stop after a refusal is right behaviour. The skill must not tell an agent to look for a way around one.

## Codex

- The two failures were without the pack: a total that was off after a new line (`insert-cost-line`), and a
  level that was not raised in every warehouse (`reorder-levels`).
- With the pack, both pack phases ran in 25 of 25 trials. `changes` stopped the first run in 12 of them and
  passed at the end in all. `results` ended as "not proven" in all, because LibreOffice does not start in the
  client's sandbox.
- **No benefit may be claimed.** The lower bound of the interval is 0, and the rule asks for more than 0.

## Cost

| | With the pack | Without | Difference |
|---|---|---|---|
| Claude, cost | 12.45 USD | 13.08 USD | -5% |
| Claude, time | 1,285 s | 1,384 s | -7% |
| Codex, tokens (as the runner counts) | 9.51 M | 5.51 M | +73% |
| Codex, time | 1,539 s | 1,255 s | +23% |

The four Claude trials that stopped early make its cost with the pack look lower. The runner of this
run (version 8) counted the cached input of Codex twice; each token counted once, it is 5.06 M and 3.01 M.
Runner version 9 counts each token once.

## Departures from the protocol

- Step 1 of the checks before the run used `tools/pverify.py`, which runs the same phases side by side, and
  not `agentsmith verify`. 72 of 72 phases passed.
- A full check of another branch ran on the same machine during part of the run. It may have slowed some
  trials. No counted trial reached its time limit.
