#!/usr/bin/env bash
# Universal verification runner — the single "is this work shippable?" entry point
# referenced by the core "Verify before you call it done" rule (R5).
#
# It runs a list of PHASES defined in .harness/verify.conf, in order, and exits
# non-zero on the first failure with a one-line pointer at what to look at. The
# phases are whatever THIS project needs — code build/test, a markdown link
# check, a data-validation script, a spell-check, a dry-run — the runner doesn't
# care, it just executes and reports. Same entry point for the agent and the human.
#
# Usage:
#   ./scripts/verify.sh                # run every phase in .harness/verify.conf
#   ./scripts/verify.sh --only <tag>   # run only phases whose label contains <tag>; none = failure
#   ./scripts/verify.sh --list         # list configured phases, don't run
#   ./scripts/verify.sh --wait         # wait for another gate in this worktree instead of failing
#   ./scripts/verify.sh --help
#
# .harness/verify.conf format — one phase per line, "Label :: shell command":
#   build      :: <your build command>
#   tests      :: <your test command>
#   lint       :: <your lint command>
#   links      :: <your link/spell/render check>
# Lines starting with # and blank lines are ignored. See verify.conf.example.
#
# A phase that a pack added may need `agentsmith verify`: only that runner fills in {python} and
# knows the exit code for "not proven". The same holds for a phase below a line such as
# "# at least 20 results: Ran (\d+) tests". This script then stops before the first phase and says so.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
CONF="$ROOT_DIR/.harness/verify.conf"

if [ -t 1 ]; then
  RED=$'\033[0;31m'; GREEN=$'\033[0;32m'; YELLOW=$'\033[0;33m'
  CYAN=$'\033[0;36m'; BOLD=$'\033[1m'; RESET=$'\033[0m'
else
  RED=''; GREEN=''; YELLOW=''; CYAN=''; BOLD=''; RESET=''
fi

ONLY=""
LIST_ONLY=false
WAIT=false

usage() { sed -n '2,28p' "$0" | sed 's/^# \{0,1\}//'; }

while [ $# -gt 0 ]; do
  case "$1" in
    --only) shift; ONLY="${1:-}"; [ -z "$ONLY" ] && { echo "${RED}--only needs a tag${RESET}"; exit 2; } ;;
    --list) LIST_ONLY=true ;;
    --wait) WAIT=true ;;
    --help|-h) usage; exit 0 ;;
    *) echo "${RED}Unknown option: $1${RESET}"; usage; exit 2 ;;
  esac
  shift
done

if [ ! -f "$CONF" ]; then
  echo "${RED}No phase config at .harness/verify.conf${RESET}"
  echo "${YELLOW}Create it (see .harness/verify.conf.example) — list the commands that prove this project is shippable.${RESET}"
  exit 2
fi

# Parse "Label :: command" lines (skip comments/blanks).
LABELS=(); CMDS=(); IN_PACK=false; DECLARED="|"; NEEDS_CLI=""; COUNTS=false
while IFS= read -r line || [ -n "$line" ]; do
  [ -z "${line//[[:space:]]/}" ] && continue
  case "$line" in
    "# BEGIN AGENTSMITH PACK "*) IN_PACK=true ;;
    "# END AGENTSMITH PACK "*) IN_PACK=false ;;
    "# exit "*" from "*" means not proven") name="${line#*" from "}"; DECLARED="$DECLARED${name%" means not proven"}|" ;;
  esac
  [[ "$line" =~ ^[[:space:]]*#[[:space:]]*[Aa][Tt][[:space:]]+[Ll][Ee][Aa][Ss][Tt][^[:alnum:]_].*(:|[Rr][Ee][Ss][Uu][Ll][Tt]) ]] && COUNTS=true
  [[ "$line" =~ ^[[:space:]]*# ]] && continue
  counts=$COUNTS; COUNTS=false
  label="${line%%::*}"; cmd="${line#*::}"
  label="$(echo "$label" | sed 's/[[:space:]]*$//;s/^[[:space:]]*//')"
  cmd="$(echo "$cmd" | sed 's/^[[:space:]]*//')"
  [ -z "$cmd" ] && continue
  if [ -n "$ONLY" ] && [[ "$label" != *"$ONLY"* ]]; then continue; fi
  if $IN_PACK && { [[ " $cmd " == *" {python} "* ]] || [[ "$DECLARED" == *"|$label|"* ]]; }; then NEEDS_CLI="$NEEDS_CLI $label"; fi
  if $counts; then NEEDS_CLI="$NEEDS_CLI $label"; fi
  LABELS+=("$label"); CMDS+=("$cmd")
done < "$CONF"
if $COUNTS; then NEEDS_CLI="$NEEDS_CLI (a results line with no phase below)"; fi

TOTAL=${#LABELS[@]}
if [ "$TOTAL" -eq 0 ]; then
  if [ -n "$ONLY" ]; then empty="No phase label contains --only '$ONLY'."; else empty="verify.conf defines no phases."; fi
  # A listing asserts nothing; a run that executes no phase proves nothing, so it cannot pass.
  if $LIST_ONLY; then echo "${YELLOW}${empty}${RESET}"; exit 0; fi
  echo "${RED}verify.sh: ${empty} Nothing ran, so this is not a pass.${RESET}"; exit 1
fi

if $LIST_ONLY; then
  echo "${BOLD}Configured phases:${RESET}"
  for i in "${!LABELS[@]}"; do printf '  %d. %s :: %s\n' "$((i+1))" "${LABELS[$i]}" "${CMDS[$i]}"; done
  exit 0
fi

if [ -n "$NEEDS_CLI" ]; then
  echo "${RED}verify.sh: these phases need \`agentsmith verify\`:$NEEDS_CLI. Nothing ran, so this is not a pass.${RESET}"
  echo "${YELLOW}Run \`agentsmith verify\` (or .agentsmith/agentsmith verify), or one phase of your own with --only.${RESET}"
  exit 2
fi

# Hooks, `git rebase --exec` and wrappers export Git's repository variables (`git rev-parse
# --local-env-vars`, the ref namespace, `git -c` overrides). A phase that inherits them runs its
# test fixtures against that repository: one such run re-initialized a shared repository as bare.
unset GIT_ALTERNATE_OBJECT_DIRECTORIES GIT_CONFIG GIT_CONFIG_PARAMETERS GIT_CONFIG_COUNT \
  GIT_OBJECT_DIRECTORY GIT_DIR GIT_WORK_TREE GIT_IMPLICIT_WORK_TREE GIT_GRAFT_FILE GIT_INDEX_FILE \
  GIT_NO_REPLACE_OBJECTS GIT_REPLACE_REF_BASE GIT_PREFIX GIT_SHALLOW_FILE GIT_COMMON_DIR GIT_NAMESPACE
while IFS= read -r name; do
  case "$name" in GIT_CONFIG_KEY_*|GIT_CONFIG_VALUE_*) unset "$name" ;; esac
done < <(compgen -e)

# One gate per worktree: two at once (two agents, a hook and a manual run) interleave fixtures and
# receipts. The lock lives in the worktree's own Git directory and is shared with `agentsmith
# verify`; a gate started by the holder itself (a phase that runs a gate) shares the holder's lock.
# Outside a Git repository the lookup fails; `|| true` keeps `set -e` from ending the gate there.
LOCK="$(git -C "$ROOT_DIR" rev-parse --absolute-git-dir 2>/dev/null || true)/agentsmith-verify.lock"
[ "$LOCK" = "/agentsmith-verify.lock" ] && LOCK="$ROOT_DIR/.harness/verify.lock"
if [ "${AGENTSMITH_VERIFY_LOCK:-}" != "$LOCK" ]; then
  while ! ( set -o noclobber
            printf '{"pid": %s, "started_at": "%s", "runner": "verify.sh", "target": "%s"}\n' \
              "$$" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$ROOT_DIR" > "$LOCK" ) 2>/dev/null; do
    holder="$(cat "$LOCK" 2>/dev/null || true)"
    pid="$(printf '%s' "$holder" | sed -n 's/.*"pid": *\([0-9][0-9]*\).*/\1/p')"
    started="$(printf '%s' "$holder" | sed -n 's/.*"started_at": *"\([^"]*\)".*/\1/p')"
    if [ -n "$pid" ] && ! kill -0 "$pid" 2>/dev/null; then
      rm -f "$LOCK"; continue   # the holder is gone; reclaim its lock
    fi
    if [ -z "$holder" ] && [ -f "$LOCK" ]; then
      # Being written right now; still empty after 10 s, its writer died between create and write.
      empty_waits=$(( ${empty_waits:-0} + 1 ))
      if [ "$empty_waits" -gt 10 ]; then rm -f "$LOCK"; fi
      sleep 1; continue
    fi
    if ! $WAIT; then
      echo "${RED}verify.sh: another verification gate is running in this worktree: pid ${pid:-unknown}, started ${started:-at an unknown time} ($LOCK); wait for it to finish, or pass --wait${RESET}"
      exit 2
    fi
    sleep 1
  done
  trap 'rm -f "$LOCK"' EXIT
  # A gate in a sandbox that cannot write to the Git folder holds this lock instead.
  SPARE="$ROOT_DIR/.harness/verify.lock"
  while [ "$LOCK" != "$SPARE" ] && [ -f "$SPARE" ]; do
    pid="$(sed -n 's/.*"pid": *\([0-9][0-9]*\).*/\1/p' "$SPARE" 2>/dev/null || true)"
    if [ -z "$pid" ] || ! kill -0 "$pid" 2>/dev/null; then break; fi
    if ! $WAIT; then
      echo "${RED}verify.sh: another verification gate is running in this worktree: pid $pid ($SPARE); wait for it to finish, or pass --wait${RESET}"
      exit 2
    fi
    sleep 1
  done
  export AGENTSMITH_VERIFY_LOCK="$LOCK"
fi

cd "$ROOT_DIR"
START=$SECONDS
for i in "${!LABELS[@]}"; do
  echo; echo "${BOLD}${CYAN}[$((i+1))/$TOTAL] ${LABELS[$i]}${RESET}"
  echo "  ${CMDS[$i]}"
  if ! bash -c "${CMDS[$i]}"; then
    echo; echo "${BOLD}${RED}verify.sh: phase '${LABELS[$i]}' failed.${RESET}"
    echo "${YELLOW}Run that command directly to iterate, then re-run verify.sh.${RESET}"
    exit 1
  fi
done

echo; echo "${BOLD}${GREEN}verify.sh: all $TOTAL phase(s) passed in $((SECONDS-START))s.${RESET}"
