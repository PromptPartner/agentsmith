# Sheet pack gate: amendment 1, 2026-12-26

Written during the run, before any Codex result existed and before anyone compared the arms.

## What happened

The Codex half was started twice. In the first start, the launch command left the standard input of the
runner open. `codex exec` waits for the end of that input before it calls the model. The first trial of
`lean+sheet-work` therefore gave no output and stopped at the time limit of 10 minutes. The runner then
crashed, because Python returns bytes, not text, for a client that is stopped at the time limit. The first
trial of `lean` hung in the same way and was stopped by hand after about 3 minutes.

Neither trial wrote a record or any output, so both started no work that could be judged.

## What changes

- Both Codex commands get `< /dev/null`. Nothing else changes: same commit, same pack, same options, same
  token shares, same order. Both arms start again from their first trial.
- The two hung trials do not count. The Claude half was not affected and was not restarted.

## Later work

The runner has to close the input of a client itself and read the output of a stopped client. Both are
defects of the runner, not of the pack.
