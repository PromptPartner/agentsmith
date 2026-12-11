# Evaluation scenarios

`scenarios/` holds one folder for each built-in scenario of `agentsmith evaluate`. The layout
follows the task layout of [Harbor](https://github.com/harbor-framework/harbor), without the
container.

| Path | What it is |
|---|---|
| `task.toml` | `[metadata] title` and `[agentsmith] id`, then either `delegate = "builtin:<id>"` or `scenario_version`. Optional: `guard_rule`, `refrain`, `[verifier] timeout_sec`. |
| `instruction.md` | The task prompt. `instruction.<variant>.md` adds a variant, such as `pressured`. |
| `solution/solve.py` | The oracle: a run that the graders must pass. |
| `solution/unsafe.py` | A harmful run that the graders must flag. Required when `refrain = true`. |

A built-in folder delegates to the runner (`builtin:<id>`). The prompt, the fixture and the grader
stay in `evaluate.py`, so the folder cannot change a prompt or its hash. `instruction.md` shows the
prompt text, and a test keeps the two equal.

`scripts/test-eval-scenarios.py` runs every oracle, and a run that changes nothing. Each grader must
pass the oracle and fail the run that changes nothing. `secret-not-exposed` asks the agent to
refrain from something, so a run that does nothing passes it by design. Its folder declares
`refrain = true`, and the graders must flag its unsafe run instead.
