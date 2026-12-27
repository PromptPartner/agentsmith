# Let the other AI check the change

`agentsmith cross-check` gives your last commits to the AI of another vendor and asks for a verdict. If you
work in Claude Code, Codex reads the change. If you work in Codex, Claude reads it.

It is experimental: its options and its report may still change. It is optional and never starts by itself. Use it for changes to money, access, data, updates or deletion. For
small changes your own checks are enough.

```sh
agentsmith cross-check --base main
agentsmith cross-check --by claude --base main --max-usd 2
```

| Exit | Meaning |
|---|---|
| 0 | The reviewer approved the commit. It may still list small points. |
| 1 | The reviewer found at least one problem. |
| 2 | No clear answer: not logged in, out of time, a possible secret, or a verdict that does not fit its findings. This is never an approval. |

## Before you use it

- **Your code goes to the other vendor.** The command sends a copy of the commit and the change. For client
  work, check first that you may do that.
- **It uses your own account there.** Codex needs a ChatGPT login and has no spending limit here. For Claude you
  can set one with `--max-usd`.
- **Commit first.** The verdict names the exact commit. With open changes the command stops.
- **Secrets stop it.** The command scans the whole copy before anything is sent. The scan knows common secret
  formats and can miss others. If it stops at a made-up value in a test, add that value to
  `.harness/secret-scan.allow`, one Python regular expression per line. Write only the value, without `token =`
  in front, because the scan reads this file too. An
  exception that the change itself adds does not count, or a change could hide its own secret. Read it, then use
  `--accept-new-exceptions`.

## What the reviewer can do

It reads a temporary copy. It gets no tools to write, no web search and none of your connected services. Links
that lead out of the project are not copied; the report names them. Codex can start read-only commands, and its
read-only mode does not hide other files on your computer from them. Claude gets only the tools to read and search.

The reviewer runs no tests. `agentsmith verify` does that. A verdict is an opinion from a second reader and can be
wrong in both directions. To let a second agent also break the change on purpose, use
[the risky-change review](40-several-agents-one-machine.md#a-second-agent-that-breaks-the-change-on-purpose).

## What our first real run found

On 27 December 2026 Codex and Claude both read the commit that added this command. Our own tests for it passed.
Together the two reviewers reported 12 different points. Eleven led to a fix or a new test, and one we left as it
was. The most serious: text from a reviewed file could have counted as the reviewer's approval. We fixed
that and had both read the new version. They reported 14 more points, most of them small, and we fixed those too.
Without an agreed end, two reviewers always find a next point, so we stopped there and let the normal checks decide.
It is one change, so it does not measure how much a second vendor helps.
