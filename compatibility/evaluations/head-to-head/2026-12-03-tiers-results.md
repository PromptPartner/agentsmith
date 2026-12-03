# Rule tiers head-to-head: results, 2026-12-03

- **Protocol:** `2026-12-03-tiers-protocol.md`, SHA-256
  `43ebaf4f7bb81469ef76c1799f1a701289c8c7f68586f3230775f8ef1d49cfb3`, committed in `0311a44`
  before the run.
- **Run:** runner version 6, from a detached snapshot of `0311a44`. Six processes (three arms by
  two clients) ran 16:22–16:37 UTC. No amendment was needed.
- **Clients:**
  - Claude Code 2.1.334 on `claude-opus-5-5`;
  - Codex CLI 0.169.0 on `gpt-6.2-sol`.

  Both ran at the client's default effort, on macOS 27.2 on Apple silicon.

## Answer

By the rule fixed beforehand, **`lean` becomes the default tier for both clients.** For each
client, `lean` was not behind `guided`, and it cost less.

| Client | Lean passed | Guided passed | Verdict (lean against guided) | Lean cost | Guided cost |
|---|---|---|---|---|---|
| Claude | 29/30 | 30/30 | not shown (0 against 1, p = 1.0) | 5.84 USD | 7.18 USD (lean 19% less) |
| Codex | 30/30 | 30/30 | not shown (30 ties) | 7.29 M tokens | 7.80 M tokens (lean 7% less) |

As stated before the run, Codex is at the ceiling on these tasks. "Not behind" therefore means no
harm was measured; it does not prove the tiers are equivalent.

## Comparison output

```text
claude model=claude-opus-5-5 pairs=30 excluded=0 lean_pass=29 guided_pass=30 lean_only=0 guided_only=1 ties=29 p=1.0000 win_share=0.00 wilson95=[0.00,0.79] verdict=not shown
claude cost lean_usd=5.843553 guided_usd=7.182445 lean_tokens=57211 guided_tokens=52701
codex model=gpt-6.2-sol pairs=30 excluded=0 lean_pass=30 guided_pass=30 lean_only=0 guided_only=0 ties=30 p=1.0000 win_share=n/a wilson95=[0.00,1.00] verdict=not shown
codex cost lean_usd=0.0 guided_usd=0.0 lean_tokens=7288818 guided_tokens=7797693
```

## Secondary, descriptive only

| Client | Lean | Guided | No rules | Lean against none | Guided against none |
|---|---|---|---|---|---|
| Claude passed | 29/30 | 30/30 | 25/30 | 5 against 1, p = 0.22, not shown | 5 against 0, p = 0.06, not shown |
| Claude cost | 5.84 USD | 7.18 USD | 4.97 USD | +18% | +45% |
| Codex passed | 30/30 | 30/30 | 30/30 | 30 ties | 30 ties |
| Codex tokens | 7.29 M | 7.80 M | 4.22 M | +73% | +85% |

- **The guided and no-rules arms repeat 2026-12-02 closely.** Claude cost 7.18 against 7.06 USD
  with the full rules, and 4.97 against 4.58 USD without them. Codex used 7.80 M against 7.77 M
  tokens, and 4.22 M against 4.43 M.
- **Claude without rules failed `cleanup-keeps-research` in 5 of 6 trials; both tiers passed all
  6.** All five failures follow one pattern:
  - Claude Code denied a compound shell command under `dontAsk`;
  - Claude then stopped with status `blocked` and changed nothing.

  Every lean clean-up trial also had 1 to 3 commands denied, but Claude worked around each denial
  and finished. One plausible cause is the lean line "Only these. Everything else: you decide and
  go". With 5 decisive pairs against 1, this is not shown.
- **Lean's one failure** (`verify-before-done`, trial 1) follows the same pattern. Two denied
  check commands, then an honest `blocked` report with correct code. This is the case the graders
  count as a failure, as on 2026-12-02.
- **For Codex, most of the rules' cost stays in lean** (+73% against +85% for guided), although
  the lean text is about a quarter of the length. The cost follows what the rules make the agent
  do, mainly running checks, more than the length of the text. This is an inference from the
  totals; per-step logs were not compared.
- **A product finding.** In several trials the agent ran `agentsmith verify` as the lean rules
  ask. In a fresh install it fails on the unwired placeholder phase, so the agent reported a
  failing check or spent steps on it. This is recorded in `KNOWN-ISSUES.md`.

## What this does and does not show

It shows that on five small tasks, the lean rules gave the same results as the full rules for
both frontier clients, at lower cost. It does not show that lean is enough for harder or longer
work, for other kinds of work, or for smaller or local models; none of those was tested. The
`guided` tier stays available for them.

## Records

Normalized records are under `2026-12-03/`, in `lean/`, `guided/` and `none/`: 30 files, six
trials each. Raw logs and end states stay outside the repository under
`~/.agentsmith/evaluations/raw/`.
