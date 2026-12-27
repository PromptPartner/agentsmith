# Review of a risky change

For changes to money, access, data, updates or deletion. The reviewer is a fresh agent, or a model from
another vendor. The one who built the change does not fill this in.

## Rules for the reviewer

1. Read the request and the change. Do not start from the builder's explanation.
2. Work in your own copy. Break the change on purpose in several places, one at a time: remove a check,
   turn a condition around, leave out a step, let the second call fail. First show that each break took effect.
3. Run the tests after each break. A break that no test notices is a finding.
4. Run the risky path yourself once, and once with two of the same action at the same time.
5. Put everything back. Compare with the original commit to show that nothing is left over.

## Verdict

- Commit (full ID):
- Breaks tried / noticed by a test:
- Breaks that no test noticed:
- What I ran myself, with the result:
- Required runs, each as passed, failed or open:
- Verdict: `approved`, `code approved, runs open`, or `changes needed`

A new commit cancels the verdict.
