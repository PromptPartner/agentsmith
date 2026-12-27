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
