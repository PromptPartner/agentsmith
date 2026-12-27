# Several agents on one machine

A Git worktree separates files. It does not separate memory, caches, ports, locks, processes or the
scratch folder. These two tools come from a private project that has worked with many parallel agents
since early 2026. Both exist because something broke first.

## House rules for each agent

Put these rules into the brief of every agent. `agentsmith install` copies them to
`.harness/templates/parallel-agents-brief.md`.

1. Work only in your own worktree. Remove only your own, and only after the merge.
2. Use your own cache folder and your own scratch folder. Never wipe a shared cache.
3. Stop a process only by the ID of a process that you started. Never stop processes by name.
4. Do not start heavy runs side by side. Take the agreed turn or lock, and wait for it.
5. Put your task name in every file, port note, container and network that you create.
6. You are finished only when your own background jobs have ended.

**How many agents?** Start with two. Look at memory and disk while they run their tests, not while they
write. If a test runs into its time limit only when others are working, the machine is full. That is not a
flaky test.

## Dangerous tests must not reach the machine you work on

Tests for an installer, a firewall, remote access or a service can change the machine they run on. In the
private project such a test used stand-ins for the real programs. One path went around them, and the
development server lost its remote access. A written rule followed. Nine days later it happened again. A
refusal in code has stopped such starts since.

1. Save this script as `scripts/refuse-on-host.sh`. It is also in `templates/` of the AgentSmith repository.
2. Write the name of each machine you work on into `.harness/protected-hosts`, one per line. `uname -n`
   prints the name. Commit the file, or the script refuses on every other machine too. In a public
   repository the names become public.
3. Make this the first line of each dangerous test: `bash scripts/refuse-on-host.sh "installer test" || exit $?`

```bash
#!/usr/bin/env bash
# First line of a dangerous test:  bash scripts/refuse-on-host.sh "installer test" || exit $?
# .harness/protected-hosts holds one machine name per line. There is no off switch, and doubt is a refusal.
set -euo pipefail
list="$(cd "$(dirname "$0")/.." && pwd)/.harness/protected-hosts"
short() { tr 'A-Z' 'a-z' | tr -d '\r' | sed 's/#.*//; s/^[[:space:]]*//; s/[[:space:]]*$//; s/\..*//'; }
here="$(uname -n | short)"
[ -r "$list" ] || { echo "REFUSED: cannot read $list" >&2; exit 2; }
names="$(short < "$list" | sed '/^$/d')"
names="${names#$'\xef\xbb\xbf'}"  # an invisible mark that some editors write first
[ -n "$here" ] && [ -n "$names" ] || { echo "REFUSED: no machine name to compare in $list or from uname -n" >&2; exit 2; }
# Compared by the shell itself: a helper program that fails here would look like "not on the list".
case $'\n'"$names"$'\n' in
  *$'\n'"$here"$'\n'*) echo "REFUSED: ${1:-this} must not run on $here. Use a throwaway machine." >&2; exit 1 ;;
esac
```

A missing or empty list is a refusal, exit 2. A protected machine is a refusal, exit 1. The domain part and
upper or lower case do not matter.

**On your build server, a refusal must count as a failure.** Otherwise the test disappears there and nobody
sees it. The `|| exit $?` above does that. Do not turn it into a skip.

**What it does not do:** it stops only tests that call it. A command that a person or an agent types by hand is
not caught. For that, use the [guard](../hooks/README.md#tool-call-guard) and give agents no administrator rights.

## A second agent that breaks the change on purpose

The one who built a change tests the cases they thought of, and the gate runs the same cases again. For
money, access, data, updates and deletion, give a fresh agent
`.harness/templates/risky-change-review.md`. It breaks the change on purpose and names every break that no
test noticed. Do not use it for each small change: it costs time and tokens.
