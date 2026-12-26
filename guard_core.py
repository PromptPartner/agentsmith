"""AgentSmith guard core: a fail-closed policy decision for one agent tool call (standard library only).

The guard sits in front of an agent's tool calls (Claude Code and Codex PreToolUse, FreeHand pre_bash)
and answers allow, ask or deny. This module is the decision; guard.py holds the runtime adapters and
the fail-closed process contract. It imports nothing from agentsmith, so it can be copied into
another runtime on its own.

Policy, JSON, schema_version 1 (unknown keys or values are refused, omitted ones take the default)::

    {
      "schema_version": 1,
      "mode": "enforce",              # or "observe": decide and record, but allow
      "rules": {                      # each "off", "ask" or "deny"
        "destructive-git": "deny",    # reset --hard, clean, force/delete/mirror push, filter-branch,
                                      # filter-repo, branch -D, checkout/restore/switch that discard work,
                                      # stash drop/clear, update-ref -d, reflog expire, rebase of a
                                      # default branch or --root
        "outside-write": "deny",      # Edit/Write outside allow_roots; shell > >> tee to a path outside
        "secret-exposure": "deny",    # reading .env*, *.pem, *.key, *_key, id_* keys, ~/.ssh/,
                                      # ~/.aws/credentials, ~/.config/gh/hosts.yml; env/printenv dumps
        "mcp-write": "ask"            # MCP tools classed "write" get this level; "destructive" ones
                                      # and deny-list matches are denied
      },
      "allow_roots": ["/abs/project"],  # absolute or ~; required while outside-write is on
      "mcp": {
        "default": "allow",             # unlisted MCP tools: allow, ask or deny
        "tools": {"github/create_issue": "write", "github/get_*": "read"},  # "server/tool" globs
        "deny": ["*/delete_*"]
      },
      "protected_paths": ["/abs/codex-home/hooks.json"]  # optional; absolute or ~; more files
                                                        # guard-integrity protects
    }

guard-integrity is always on and cannot be switched off or softened, in observe mode too. It denies
writes to the policy file; to the hook configuration: .claude/settings*.json, the Codex hooks.json,
config.toml and requirements.toml (in .codex or /etc/codex), and .freehand/config.json (guard.py adds
the files under a CODEX_HOME or FREEHAND_HOME with another folder name by path, and the installer
lists the ones it resolved in protected_paths); to any other file in protected_paths; and to the
guard, state and runtime files in .agentsmith/ (the folder itself, its top-level files, config/,
update-backups/, update-receipts/, anything named guard*, and any other folder not left open).
profiles/, logs/, evaluations/ and templates/ stay writable, because people author profiles there.
Shell writes count: redirections, tee, rm, mv, cp, install, ln, chmod, chown, truncate, patch, the
files that a patch given to apply_patch, patch, git apply or git am names,
sed -i, perl -i, git checkout/restore/rm/mv, and the PowerShell and cmd equivalents (Set-Content,
Remove-Item, del, copy, ...). It also denies AgentSmith calls that remove, replace or re-pin the
guard: --without-guard, --with-guard (it pins whatever the policy file now says), install --uninstall
or uninstall, including the unique prefixes argparse accepts (--uninst), and update apply or update
rollback (update plan and update check stay allowed).

The guard-integrity and secret-exposure checks follow what the same text says about paths: cd, pushd,
popd and ( ), the variables it sets, $HOME and $(pwd), and env -C. This stops after a fixed number of
steps; past it, each path is read as written, from the folder the call starts in.

How far to trust it: static shell analysis can be evaded. Variables set elsewhere, aliases, eval of built strings,
scripts written to disk and then run, git aliases and remote shells all hide a command from it.
Inline interpreter code (python -c, node -e, perl -e, or a script fed on standard input) is only
searched for a protected path written out literally; a name built from pieces passes. Text with a
backslash is read twice, once as POSIX shell and once with the backslash as a folder separator
(PowerShell, cmd), and the stricter reading wins; so is text with a PowerShell <# #> comment or a cmd
REM or :: line. A '#' that starts a word begins a comment to the end of the line, as in bash. This is
a tripwire that stops the common, accidental destructive call and tells the person why; the boundary is the sandbox the runtime provides. Text that cannot be
parsed is denied when it contains a trigger word of an enabled rule, and allowed otherwise.
"""
from __future__ import annotations

import fnmatch
import functools
import itertools
import json
import os
import re
import shlex
import tempfile
from typing import Any, Iterable, Iterator, NamedTuple

SCHEMA_VERSION = 1
MODES = ("enforce", "observe")
LEVELS = ("off", "ask", "deny")
RULE_SETS = ("destructive-git", "outside-write", "secret-exposure", "mcp-write")
INTEGRITY = "guard-integrity"
DEFAULT_RULES = {"destructive-git": "deny", "outside-write": "deny", "secret-exposure": "deny", "mcp-write": "ask"}
MCP_DEFAULTS = ("allow", "ask", "deny")
MCP_CLASSES = ("read", "write", "destructive")
EVENT_KINDS = ("shell", "edit", "write", "read", "mcp", "refused", "other")
MAX_NESTING = 4
_MAX_SUBSHELLS = 20  # deeper ( ) count as the twentieth
# What the plugins in OpenClaw and Hermes wait for before they let a call run. Exit 0 alone also comes
# from a program that is not the guard.
ALLOW_LINE = "agentsmith-guard: allow\n"

ASK_PERSON = "If it is intended, ask the person to run it themselves or to change the guard policy."
APPROVE_ONLY_IF = "Approve it only if it is intended."
GUARD_RECOVERY = ("To change the guard, the person runs `agentsmith install --with-guard` or `--without-guard` "
                  "from a terminal.")

_SEVERITY = {"allow": 0, "ask": 1, "deny": 2}
_PRIORITY = (INTEGRITY, *RULE_SETS)  # breaks ties between equally severe hits
_POLICY_KEYS = {"schema_version", "mode", "rules", "allow_roots", "mcp", "protected_paths", "secret_paths"}
_MCP_KEYS = {"default", "tools", "deny"}
_MCP_NAME = re.compile(r"[^/\s]+/[^/\s]+")


class PolicyError(ValueError):
    """The policy is not one this version understands; the guard denies until it is fixed."""

    category = "policy-invalid"


class ShellParseError(ValueError):
    """The command text could not be split into simple commands."""


class Decision(NamedTuple):
    action: str  # allow, ask or deny
    rule_id: str | None  # the rule set that decided; None for a plain allow
    reason: str  # short, for the model and the person; empty for a plain allow
    observed: str | None = None  # observe mode: what enforce mode would have done
    detail: str = ""  # what the rule found, without the recovery step


# --- policy -----------------------------------------------------------------------------------------

def compile_policy(raw: Any, *, protected_paths: Iterable[str] = ()) -> dict[str, Any]:
    """Validate a policy strictly and return its normalised form.

    protected_paths are extra files guard-integrity protects, such as the policy file and the event
    log, which the adapter knows; the policy may list more under the same key. secret_paths in the
    policy are files secret-exposure covers, with their backups, whatever their name is."""
    if not isinstance(raw, dict):
        raise PolicyError("the policy must be a JSON object")
    unknown = sorted(map(str, set(raw) - _POLICY_KEYS))
    if unknown:
        raise PolicyError(f"unknown policy key(s): {', '.join(unknown)}")
    version = raw.get("schema_version")
    if type(version) is not int or version != SCHEMA_VERSION:
        raise PolicyError(f"unsupported schema_version {version!r}; this guard reads {SCHEMA_VERSION}")
    mode = raw.get("mode", "enforce")
    if mode not in MODES:
        raise PolicyError(f"mode must be one of: {', '.join(MODES)}")
    rules_raw = raw.get("rules", {})
    if not isinstance(rules_raw, dict):
        raise PolicyError("rules must be an object")
    rules = dict(DEFAULT_RULES)
    for name, level in rules_raw.items():
        if name == INTEGRITY:
            if level != "deny":
                raise PolicyError("guard-integrity is always deny and cannot be changed")
            continue
        if name not in DEFAULT_RULES:
            raise PolicyError(f"unknown rule set {name!r}")
        if level not in LEVELS:
            raise PolicyError(f"rule {name} must be one of: {', '.join(LEVELS)}")
        rules[name] = level
    rules[INTEGRITY] = "deny"
    roots_raw = raw.get("allow_roots", [])
    if not isinstance(roots_raw, list) or not all(isinstance(root, str) and root.strip() for root in roots_raw):
        raise PolicyError("allow_roots must be a list of paths")
    roots = []
    for root in roots_raw:
        expanded = os.path.expanduser(root)
        if not os.path.isabs(expanded):
            raise PolicyError(f"allow_roots entries must be absolute or start with ~: {root!r}")
        roots.append(os.path.realpath(expanded))
    if rules["outside-write"] != "off" and not roots:
        raise PolicyError("outside-write needs at least one allow_roots entry, or set it to off")
    listed = {}
    for key, extra in (("protected_paths", protected_paths), ("secret_paths", ())):
        paths = raw.get(key, [])
        if not isinstance(paths, list) or not all(isinstance(path, str) and path.strip() for path in paths):
            raise PolicyError(f"{key} must be a list of paths")
        for path in paths:
            if not os.path.isabs(os.path.expanduser(path)):
                raise PolicyError(f"{key} entries must be absolute or start with ~: {path!r}")
        listed[key] = sorted({os.path.realpath(os.path.expanduser(path)) for path in (*extra, *paths) if path})
    return {"schema_version": SCHEMA_VERSION, "mode": mode, "rules": rules, "allow_roots": roots,
            "mcp": _compile_mcp(raw.get("mcp", {})), **listed}


def _compile_mcp(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise PolicyError("mcp must be an object")
    unknown = sorted(map(str, set(raw) - _MCP_KEYS))
    if unknown:
        raise PolicyError(f"unknown mcp key(s): {', '.join(unknown)}")
    default = raw.get("default", "allow")
    if default not in MCP_DEFAULTS:
        raise PolicyError(f"mcp.default must be one of: {', '.join(MCP_DEFAULTS)}")
    tools = raw.get("tools", {})
    if not isinstance(tools, dict):
        raise PolicyError("mcp.tools must be an object")
    for name, kind in tools.items():
        if not _MCP_NAME.fullmatch(name):
            raise PolicyError(f"mcp.tools keys are server/tool names or globs: {name!r}")
        if kind not in MCP_CLASSES:
            raise PolicyError(f"mcp.tools values must be one of: {', '.join(MCP_CLASSES)}")
    deny = raw.get("deny", [])
    if not isinstance(deny, list) or not all(isinstance(name, str) and _MCP_NAME.fullmatch(name) for name in deny):
        raise PolicyError("mcp.deny must be a list of server/tool names or globs")
    return {"default": default, "tools": dict(tools), "deny": list(deny)}


# --- decision ---------------------------------------------------------------------------------------

def decide(policy: dict[str, Any], event: Any) -> Decision:
    """Decide one normalised event. No side effects; it reads only path metadata (symlinks).

    event: {"kind": "shell"|"edit"|"write"|"read"|"mcp"|"refused"|"other", "command"?, "path"?,
            "mcp_server"?, "mcp_tool"?, "detail"?, "assistant"?, "cwd"}. assistant marks a command from
            OpenClaw or Hermes itself, which may not start a copy of them without the guard. A "refused"
            call is one the adapter knows to change the guard or knows it cannot check; detail says why."""
    kind, cwd = _check_event(event)
    rules = policy["rules"]
    hits: list[tuple[str, str, str]] = []  # (rule_id, action, detail)
    if kind == "shell":
        assistant = event.get("assistant") is True
        hits = _shell_hits(policy, event["command"], cwd, assistant)
        if "\\\r\n" in event["command"]:  # Git Bash on Windows drops the CR and joins the lines
            hits = [*hits, *_shell_hits(policy, event["command"].replace("\r\n", "\n"), cwd, assistant)]
    elif kind in ("edit", "write"):
        hits = _write_hits(policy, event["path"], cwd)
    elif kind == "read" and rules["secret-exposure"] != "off":
        label = _secret_label(event["path"], cwd, policy["secret_paths"])
        if label:
            hits = [("secret-exposure", rules["secret-exposure"], f"it reads {label}")]
    elif kind == "mcp" and rules["mcp-write"] != "off":
        hit = _mcp_hit(policy, event["mcp_server"], event["mcp_tool"])
        hits = [hit] if hit else []
    elif kind == "refused":
        hits = [(INTEGRITY, "deny", event["detail"])]
    return _choose(policy, hits)


def decide_all(policy: dict[str, Any], events: Iterable[Any]) -> Decision:
    """The most severe decision over several events (one call that touches several files)."""
    decisions = [decide(policy, event) for event in events]
    if not decisions:
        raise ValueError("no events to decide")
    return max(decisions, key=lambda d: (_SEVERITY[d.action], _SEVERITY[d.observed or "allow"]))


def _check_event(event: Any) -> tuple[str, str | None]:
    if not isinstance(event, dict):
        raise ValueError("an event must be an object")
    kind = event.get("kind")
    if kind not in EVENT_KINDS:
        raise ValueError(f"unknown event kind {kind!r}")
    required = {"shell": ("command",), "edit": ("path",), "write": ("path",), "read": ("path",),
                "mcp": ("mcp_server", "mcp_tool"), "refused": ("detail",)}
    for field in required.get(kind, ()):
        if not isinstance(event.get(field), str):
            raise ValueError(f"a {kind} event needs a text {field}")
    cwd = event.get("cwd")
    if cwd is not None and not isinstance(cwd, str):
        raise ValueError("cwd must be text or null")
    return kind, (cwd if cwd and os.path.isabs(cwd) else None)


def _choose(policy: dict[str, Any], hits: list[tuple[str, str, str]]) -> Decision:
    if not hits:
        return Decision("allow", None, "")
    rule_id, action, detail = max(hits, key=lambda hit: (_SEVERITY[hit[1]], -_PRIORITY.index(hit[0])))
    reason = _reason(rule_id, action, detail)
    if policy["mode"] == "observe" and rule_id != INTEGRITY:
        return Decision("allow", rule_id, f"Observe mode, not enforced. {reason}", observed=action, detail=detail)
    return Decision(action, rule_id, reason, detail=detail)


def _reason(rule_id: str, action: str, detail: str) -> str:
    if action == "ask":
        return f"AgentSmith guard asks the person to approve this call [{rule_id}]: {detail}. {APPROVE_ONLY_IF}"
    step = GUARD_RECOVERY if rule_id == INTEGRITY else ASK_PERSON
    return f"AgentSmith guard blocked this call [{rule_id}]: {detail}. {step}"


def deny_without_prompt(decision: Decision) -> Decision:
    """An "ask" for a runtime that cannot ask: deny, and say why."""
    detail = f"{decision.detail}, and this runtime cannot ask the person here"
    return decision._replace(action="deny", reason=_reason(decision.rule_id or "guard", "deny", detail), detail=detail)


# --- paths ------------------------------------------------------------------------------------------

_SEPARATORS = re.compile(r"[\\/]+")
_HOOK_FOLDERS = {".claude", ".codex", ".freehand", ".agentsmith"}
# Codex reads hooks from hooks.json and config.toml ([hooks], or [features] hooks = false), and
# managed hooks from requirements.toml; /etc/codex is the system layer.
_CODEX_HOOK_FILES = {"hooks.json", "config.toml", "requirements.toml"}
# Folders in .agentsmith/ that hold what people and evaluations author, not the guard, the state or
# the runtime. Everything else there is protected, so a new runtime folder is protected by default.
_AGENTSMITH_OPEN = {"profiles", "logs", "evaluations", "templates"}
_ENV_TEMPLATES = {".env.example", ".env.sample", ".env.template", ".env.dist", ".env.defaults", ".env.schema"}
_DEVICES = {"/dev/null", "/dev/stdout", "/dev/stderr", "/dev/tty", "nul", "-"}


def _parts(path: str) -> list[str]:
    return [part.casefold() for part in _SEPARATORS.split(path) if part not in ("", ".")]


def _resolve(path: str, cwd: str | None) -> str | None:
    """Absolute, symlink-resolved path; None when a relative path has no working folder."""
    if not path or "\x00" in path:
        return None
    expanded = os.path.expanduser(path)
    if not os.path.isabs(expanded):
        if cwd is None:
            return None
        expanded = os.path.join(cwd, expanded)
    try:
        return os.path.realpath(expanded)
    except (OSError, ValueError):
        return None


def _inside(path: str, root: str) -> bool:
    path, root = os.path.normcase(path), os.path.normcase(root)
    return path == root or path.startswith(root.rstrip("\\/") + os.sep)


def _outside_roots(path: str, cwd: str | None, roots: list[str]) -> bool:
    resolved = _resolve(path, cwd)
    return resolved is None or not any(_inside(resolved, root) for root in roots)


def _protected_label(path: str, cwd: str | None, policy: dict[str, Any]) -> str | None:
    """What guard-integrity protects at this path, or None. Names compare without case, because the
    default macOS and Windows file systems ignore it."""
    candidates = [path]
    resolved = _resolve(path, cwd)
    if resolved:
        candidates.append(resolved)
    protected = {os.path.normcase(item).casefold() for item in policy["protected_paths"]}
    for candidate in candidates:
        if os.path.normcase(candidate).casefold() in protected:
            return "the guard's own files, or a file or folder its policy lists"
        parts = _parts(candidate)
        if not parts:
            continue
        name, parent = parts[-1], (parts[-2] if len(parts) > 1 else "")
        if _agentsmith_protected(parts):
            return "AgentSmith's guard, state or runtime files in .agentsmith"
        if parent == ".claude" and fnmatch.fnmatchcase(name, "settings*.json"):
            return "Claude Code settings, which hold the hook configuration"
        if (parent == ".codex" or parts[-3:-1] == ["etc", "codex"]) and name in _CODEX_HOOK_FILES:
            return "the Codex configuration, which holds or switches off its hooks"
        if parent == ".freehand" and name == "config.json":
            return "the FreeHand configuration, which holds its hooks"
        if any(pair == ("plugins", ASSISTANT_PLUGIN) for pair in zip(parts, parts[1:])):
            return "the plugin that runs the guard in an assistant"
        if name in _HOOK_FOLDERS:
            return f"the {name} folder, which holds hook configuration"
    return None


def _agentsmith_protected(parts: list[str]) -> bool:
    """A path below .agentsmith/ that holds the guard, the state or the runtime. A ".." there is
    protected, because where it lands is not known without the file system."""
    for index, part in enumerate(parts):
        if part != ".agentsmith" or index + 1 == len(parts):
            continue
        rest = parts[index + 1:]
        if rest[0] not in _AGENTSMITH_OPEN or ".." in rest or any(item.startswith("guard") for item in rest):
            return True
    return False


def _secret_label_of(path: str) -> str | None:
    parts = _parts(path)
    if not parts:
        return None
    name = parts[-1]
    if name.startswith(".env") and name not in _ENV_TEMPLATES:
        return "an environment file (.env)"
    if name.endswith((".pem", ".key", "_key")):
        return "a private key file"
    if re.fullmatch(r"id_[a-z0-9_]+", name):
        return "an SSH private key"
    if ".ssh" in parts[:-1]:
        return "a file in ~/.ssh"
    if parts[-2:] == [".aws", "credentials"]:
        return "AWS credentials"
    if parts[-3:] == [".config", "gh", "hosts.yml"]:
        return "GitHub CLI credentials"
    if name in (".netrc", "_netrc"):
        return "a .netrc credentials file"
    if name == "environ" and "proc" in parts:
        return "a process environment"
    if any(part == ".openclaw" or part.startswith(".openclaw-") for part in parts[:-1]):
        if name.startswith("openclaw.json"):
            return "the OpenClaw configuration, which holds its gateway token"
        if name in ("auth-profiles.json", "oauth.json") or "credentials" in parts:
            return "OpenClaw's saved credentials"
    if ".hermes" in parts[:-1] and (name == "auth.json" or name.startswith("config.yaml")):
        return "the Hermes configuration, which can hold keys"
    if "assistant-backups" in parts:
        return "AgentSmith's backups of an assistant's configuration"
    return None


# Secret files by the end of their path, for a pattern that reaches them; "*" stands for any one folder.
_SECRET_ENDS = ((".openclaw", "openclaw.json"), (".openclaw", ".env"), (".openclaw", "agents", "*", "agent", "auth-profiles.json"),
                (".hermes", "config.yaml"), (".hermes", "auth.json"), (".hermes", ".env"),
                (".hermes", "profiles", "*", "config.yaml"), (".aws", "credentials"), (".config", "gh", "hosts.yml"))


def _pattern_reaches_secret(path: str, listed: Iterable[str]) -> bool:
    """Whether a path with wildcards or braces matches a secret file or its .bak copy. FOLDER/**/NAME, as
    guard.py writes the search of a folder, reaches every file below it that is in no hidden folder."""
    parts = _parts(re.sub(r"\{[^{}]*\}", "*", path))
    if not any(map(_GLOB_CHARS.search, parts)):
        return False
    deep = parts.index("**") if "**" in parts else None
    folder, name = (parts[:-1] if deep is None else parts[:deep]), parts[-1]

    def same(items: Iterable[str], patterns: list[str]) -> bool:
        # As in a shell, a wildcard does not stand for the dot of a hidden name.
        return all(item == "*" or fnmatch.fnmatchcase(item, pattern) and item.startswith(".") <= pattern.startswith((".", "["))
                   for item, pattern in zip(items, patterns))

    for secret in (*_SECRET_ENDS, *map(_parts, listed)):
        if not secret or not (same(secret[-1:], [name]) or same([secret[-1] + ".bak"], [name])):
            continue
        whole = secret not in _SECRET_ENDS  # a listed file has its full path
        for count in range(1, len(secret)) if deep is not None and folder else (len(secret) - 1,):
            if (len(folder) == count if whole else len(folder) >= count) and same(secret[:count], folder[-count:]) and (
                    not any(item.startswith(".") for item in secret[count:-1]) and secret[:count] != (".config",)):
                return True
    return False


def _secret_label(path: str, cwd: str | None, listed: Iterable[str] = ()) -> str | None:
    label = _secret_label_of(path)
    if label is None:
        resolved = _resolve(path, cwd)
        label = _secret_label_of(resolved) if resolved else None
        if resolved and label is None:
            spelled = os.path.normcase(resolved).casefold()
            for item in (os.path.normcase(entry).casefold() for entry in listed):
                if spelled == item or spelled.startswith(item + "."):  # the file, or a backup next to it
                    return "a file the guard policy lists as secret"
            if _pattern_reaches_secret(resolved, listed):
                return "a file that holds secrets, through a wildcard or a folder search"
    return label


def _write_hits(policy: dict[str, Any], path: str, cwd: str | None) -> list[tuple[str, str, str]]:
    hits = []
    label = _protected_label(path, cwd, policy)
    if label:
        hits.append((INTEGRITY, "deny", f"it writes to {label}"))
    level = policy["rules"]["outside-write"]
    if level != "off" and _outside_roots(path, cwd, policy["allow_roots"]):
        hits.append(("outside-write", level, "it writes outside the allowed folders"))
    return hits


# --- MCP --------------------------------------------------------------------------------------------

def _mcp_hit(policy: dict[str, Any], server: str, tool: str) -> tuple[str, str, str] | None:
    name = f"{server}/{tool}"
    mcp = policy["mcp"]
    if any(fnmatch.fnmatchcase(name, pattern) for pattern in mcp["deny"]):
        return ("mcp-write", "deny", f"MCP tool {name} is on the policy's deny list")
    classes = [kind for pattern, kind in mcp["tools"].items() if fnmatch.fnmatchcase(name, pattern)]
    if classes:
        kind = max(classes, key=MCP_CLASSES.index)
        if kind == "destructive":
            return ("mcp-write", "deny", f"MCP tool {name} is classed destructive")
        if kind == "write":
            return ("mcp-write", policy["rules"]["mcp-write"], f"MCP tool {name} is classed write")
        return None
    if mcp["default"] != "allow":
        return ("mcp-write", mcp["default"], f"MCP tool {name} is not classed in the policy")
    return None


# --- shell ------------------------------------------------------------------------------------------

_PUNCTUATION = ";&|<>()\n"
_ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\+?=")
_OPENERS, _CLOSERS = {"{", "if", "while", "until", "for", "select", "case"}, {"}", "fi", "done", "esac"}
_RESERVED = {"{", "}", "!", "if", "then", "else", "elif", "fi", "do", "done", "while", "until"}
_HEREDOC = re.compile(r"<<(-?)[ \t]*(?:'([^'\n]*)'|\"([^\"\n]*)\"|\\?([A-Za-z0-9_.-]+))")
_SHELLS = {"sh", "bash", "zsh", "dash", "ksh", "mksh", "ash", "fish", "powershell", "pwsh", "cmd"}
_WRAPPERS = {"sudo", "doas", "command", "builtin", "exec", "nohup", "time", "nice", "ionice", "stdbuf",
             "timeout", "xargs", "find", "watch", "setsid", "caffeinate", "chronic", "unbuffer", "flock"}
_READERS = {"cat", "tac", "less", "more", "most", "head", "tail", "bat", "batcat", "nl", "strings", "xxd", "od",
            "hexdump", "base64", "base32", "grep", "egrep", "fgrep", "rg", "ag", "ack", "awk", "gawk", "mawk",
            "sed", "sort", "uniq", "cut", "paste", "column", "diff", "cmp", "jq", "yq", "cp", "scp", "rsync",
            "curl", "wget", "nc", "ncat", "source", ".", "open", "xdg-open", "vi", "vim", "nvim", "view", "nano",
            "emacs", "code", "pbcopy", "tar", "zip", "gzip", "7z", "dotenv", "get-content", "gc", "type",
            "select-string", "sls", "format-hex"}
_WRITERS = {"cp", "mv", "rm", "rmdir", "ln", "install", "rsync", "touch", "truncate", "chmod", "chown", "chgrp",
            "chflags", "chattr", "unlink", "shred", "dd", "trash", "srm", "patch", "rename",
            # PowerShell cmdlets and aliases, and cmd built-ins
            "set-content", "add-content", "out-file", "clear-content", "remove-item", "move-item", "copy-item",
            "new-item", "rename-item", "set-item", "clear-item", "set-acl", "sc", "ac", "ri", "mi", "cpi", "ni",
            "rni", "del", "erase", "rd", "move", "copy", "ren", "xcopy", "robocopy", "attrib", "icacls", "takeown",
            "mklink"}
# Interpreters, and the short options whose value (or the rest of the option word) is program text.
_INTERPRETERS = ((re.compile(r"python[0-9.]*|py|pypy[0-9.]*"), "c", ()),
                 (re.compile(r"node(?:js)?|bun"), "ep", ("--eval", "--print")),
                 (re.compile(r"perl[0-9.]*|ruby[0-9.]*|lua[0-9.]*|luajit|osascript|rscript"), "eE", ()),
                 (re.compile(r"php[0-9.]*"), "r", ()))
_CODE_SPLIT = re.compile(r"[\s'\"`(),;=+\[\]{}<>|&!*?$]+")
_AGENTSMITH = {"agentsmith", "agentsmith.py", "setup.sh", "setup.ps1"}
# OpenClaw and Hermes as a command, as a package (npx openclaw@latest) and as the file or module they start from.
_ASSISTANT = re.compile(r"openclaw(?:\.m?js|\.ps1)?(?:@.*)?|hermes(?:\.py|\.ps1)?|hermes_cli(?:\.\w+)*")
_ASSISTANT_NAMES = r"(?:OPENCLAW_(?:STATE_DIR|CONFIG_PATH|PROFILE|HOME)|HERMES_(?:HOME|SAFE_MODE|IGNORE_USER_CONFIG|DATA_DIR_SUFFIX))"
# A command that sets or removes one of the variables that choose the assistant's folder or skip its plugins.
_ASSISTANT_SETTING = re.compile(
    rf"(?<![\w${{]){_ASSISTANT_NAMES}\s*\+?=(?!=)|\$env:{_ASSISTANT_NAMES}\s*="
    rf"|(?:\b(?:setenv|unset|set(?:\s+-\w+)*)\s+|\s-u\s*|--unset[\s=]){_ASSISTANT_NAMES}\b", re.IGNORECASE)
_PACKAGE_RUNNERS = {"npx", "bunx", "npm", "pnpm", "yarn", "bun", "uv", "uvx", "pipx", "poetry", "corepack", "volta", "mise"}
_SCRIPT_RUNNERS = r"node|deno|python[0-9.]*|py|pypy[0-9.]*"
ASSISTANT_PLUGIN = "agentsmith-guard"  # the folder and ID of the guard plugin in OpenClaw and Hermes
_COPIERS = {"cp", "scp", "rsync"}  # the last operand is the destination, not something read
_PATTERN_FIRST = {"grep", "egrep", "fgrep", "rg", "ag", "ack", "awk", "gawk", "mawk", "sed", "jq", "yq"}
_PATTERN_OPTIONS = {"-e", "--regexp", "-f", "--file", "--expression"}
_PATTERN_FILE_OPTIONS = {"-f", "--file"}  # the pattern comes from a file, which is read
# Search tools' file-name glob options. An excluding glob names no file they read (--exclude-from
# reads one); a selecting glob names the files they read, unless '!' negates it.
_SEARCHERS = {"grep", "egrep", "fgrep", "rg", "ag", "ack"}
_EXCLUDE_GLOBS = {"--exclude", "--exclude-dir"}
_SELECT_GLOBS = {"--include", "-g", "--glob", "--iglob"}
_INTERESTING = ({"git", "git-filter-repo", "eval", "env", "printenv", "set", "export", "declare", "typeset", "tee",
                 "perl", "ruby", "python", "python3", "node", "deno", "bun", "php"} | _SHELLS | _READERS | _WRITERS
                | _AGENTSMITH | {"openclaw", "hermes", "apply_patch", "applypatch", "find"})
_GIT_VALUE_OPTIONS = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--super-prefix", "--config-env"}
_DEFAULT_BRANCHES = {"main", "master", "trunk", "develop", "production"}
_GIT_TRIGGERS = {"--hard", "clean", "--force", "-f", "--force-with-lease", "--mirror", "--delete", "filter-branch",
                 "filter-repo", "-D", "drop", "clear", "update-ref", "checkout", "restore", "switch", "rebase",
                 "reflog"}
_SECRET_VARIABLE = re.compile(r"(?i)token|secret|passw|api_?key|private|credential|auth")


class Simple(NamedTuple):
    """One simple command: its words, the files its redirections write and read, and text that an
    interpreter here reads as its program from standard input. The other fields serve _follow: the
    assignments the command consists of, the subshells it runs in, its place in the text, the folder
    env -C gives it, and whether a pipe feeds it. given holds the assignments in front of the command,
    patch the text a patch command may read."""
    argv: tuple[str, ...]
    writes: tuple[str, ...]
    reads: tuple[str, ...]
    code: tuple[str, ...] = ()
    sets: tuple[str, ...] = ()
    scope: tuple[int, ...] = ()
    order: tuple[int, ...] = ()
    chdir: str = ""
    piped: bool = False
    given: tuple[str, ...] = ()
    patch: tuple[str, ...] = ()


def _exe(word: str) -> str:
    name = _SEPARATORS.split(word)[-1].casefold()
    for suffix in (".exe", ".cmd", ".bat"):
        if name.endswith(suffix):
            return name[: -len(suffix)]
    return name


def parse_shell(command: str, depth: int = 0, escapes: bool = True, hash_comments: bool = True,
                whole_words: bool = False, outer: tuple[str, ...] = ()) -> list[Simple]:
    """Split shell text into simple commands, following sh -c, eval, wrappers, command substitution
    and here-documents that feed a shell. A bounded static recognizer, not a shell. With escapes
    off, a backslash is a plain character, as in a PowerShell or cmd path. hash_comments is off for
    the script of cmd /c, where '#' starts no comment. With whole_words, $(pwd)/x stays one word. outer
    holds the here-document bodies of the text around this one, which a marker in it may name."""
    if depth > MAX_NESTING:
        raise ShellParseError("shell nesting exceeds the inspection limit")
    text, bodies = _cut_heredocs(command, escapes, hash_comments)
    if whole_words:
        text = _quote_substitutions(text)
    commands: list[Simple] = []
    children = itertools.count(1)

    def child(found: list[Simple], group: Group | None, *place: int) -> list[Simple]:
        """Commands of a nested script: they run in a subshell of their own, at this place in the text."""
        scope = (*(group.scope if group else ()), -next(children))
        return [simple._replace(scope=(*scope, *simple.scope), order=(*place, *simple.order)) for simple in found]

    # Backticks run their text even inside double quotes. Quote context is not tracked here, so a
    # backtick inside single quotes is parsed too: the tripwire errs toward a deny.
    for inner in text.split("`")[1::2]:
        if inner.strip():
            commands.extend(child(parse_shell(inner, depth + 1, escapes, outer=tuple(bodies)), None, -1, len(commands)))
    plain: list[str] = []  # \( \) and \; as find takes them; shlex would read them as operators
    if escapes and "find" in text:
        text = _PLAIN_WORD.sub(lambda match: plain.append(match.group()) or f"\x00plain{len(plain) - 1}\x00", text)
    lexer = shlex.shlex(text, posix=True, punctuation_chars=_PUNCTUATION)
    if not escapes:
        lexer.escape = ""
    lexer.whitespace = " \t\r"  # a newline separates commands, so it is punctuation here
    lexer.whitespace_split = True
    lexer.commenters = ""  # _cut_heredocs removed the comments: shlex would end one at any '#'
    try:
        tokens = list(lexer)
    except ValueError as exc:
        raise ShellParseError(str(exc)) from exc
    if plain:  # inside a longer quoted word the text stays as written
        tokens = [token if _PLAIN_MARK.fullmatch(token) else
                  _PLAIN_MARK.sub(lambda match: plain[int(match.group(1))], token) for token in tokens]
    groups = _group(tokens)
    if plain:
        for group in groups:
            group.words[:] = [_PLAIN_MARK.sub(lambda match: plain[int(match.group(1))].strip("\\'\""), word)
                              if _PLAIN_MARK.fullmatch(word) else word for word in group.words]
    owners = {index: position for position, group in enumerate(groups) for index in group.bodies}
    # A body no command here owns stands in a quoted word ("$(bash <<EOF ...)"): any shell may read it.
    # Following leaves it out: there it is mostly a message that quotes a command.
    fed = [(body, owners.get(index, len(groups) - 1)) for index, body in enumerate(bodies)
           if index in owners or (groups and not whole_words)]
    fed.extend((text, position) for position, group in enumerate(groups) for text in group.here_strings)
    pipelines: dict[int, list[Group]] = {}
    for group in groups:
        pipelines.setdefault(group.pipeline, []).append(group)
    patches = _PatchTexts(groups, pipelines, bodies or list(outer))
    stdin_pipelines: dict[int, int] = {}
    for position, group in enumerate(groups):
        for word in (*group.words, *group.writes, *group.reads):
            for inner in _substitutions(word):
                commands.extend(child(parse_shell(inner, depth + 1, escapes, outer=tuple(bodies)), group, position, 0,
                                      len(commands)))
        expanded = _expand(group.words, tuple(group.writes), tuple(group.reads), depth, escapes)
        # A nested script (bash -c 'apply_patch "$0"' PATCH) reads the same input and arguments.
        expanded = [simple._replace(patch=(*simple.patch, *patches.of(group.pipeline)))
                    if _patcher(simple.argv) else simple for simple in expanded]
        # The last command _expand returns is this group's own; the others come from a nested script
        # (sh -c, eval), which its own parse_shell call already examined.
        if expanded and (_interpreter_program(expanded[-1].argv) or ("", []))[0] == "stdin":
            stdin_pipelines[group.pipeline] = position
        commands.extend(simple._replace(scope=(*group.scope, *simple.scope), order=(position, 1, step, *simple.order),
                                        piped=simple.piped or group.piped) for step, simple in enumerate(expanded))
    # Here-document text is data, unless something here runs a shell that reads its script from stdin.
    if any(simple.argv and _exe(simple.argv[0]) in _SHELLS and _command_flag(simple.argv) is None
           for simple in commands):
        for body, position in fed:
            body += "\n" if body.endswith("\\") else ""  # it joins the empty rest of the text
            commands.extend(child(parse_shell(body, depth + 1, escapes), groups[position], position, 2, len(commands)))
    # An interpreter that reads its program from stdin gets it from a here-document or here-string of
    # its pipeline, or from another command in it: all of that text is possible program text. Commands
    # after ; && || or a newline are not.
    for pipeline, position in sorted(stdin_pipelines.items()):
        members = pipelines[pipeline]
        code = [*(bodies[index] for group in members for index in group.bodies if index < len(bodies)),
                *(text for group in members for text in group.here_strings),
                *(word for group in members for word in group.words)]
        commands.append(Simple((), (), (), tuple(code), scope=groups[position].scope, order=(position, 3)))
    return commands


def _quote_substitutions(text: str) -> str:
    """text with every unquoted $(...) and `...` in double quotes, so the word around it stays whole."""
    out: list[str] = []
    i, size, quote = 0, len(text), ""
    while i < size:
        char = text[i]
        if char == "\\" and quote != "'":
            out.append(text[i:i + 2])
            i += 2
            continue
        end = 0
        if quote:
            quote = "" if char == quote else quote
        elif char in "'\"":
            quote = char
        elif char == "`":
            end = text.find("`", i + 1) + 1
        elif text.startswith("$(", i) and not text.startswith("$((", i):
            end = _closing(text, i + 2)
        if end:
            out.append('"' + text[i:end].replace("\\", "\\\\").replace('"', '\\"') + '"')
            i = end
        else:
            out.append(char)
            i += 1
    return "".join(out)


def _closing(text: str, start: int) -> int:
    """The index after the parenthesis that closes the one before start, or the end of text."""
    depth, quote, i = 1, "", start
    while i < len(text):
        char = text[i]
        if char == "\\" and quote != "'":
            i += 1
        elif quote:
            quote = "" if char == quote else quote
        elif char in "'\"":
            quote = char
        elif char in "()":
            depth += 1 if char == "(" else -1
            if not depth:
                return i + 1
        i += 1
    return len(text)


_WORD_START = " \t\r\n;&|()<>"
_BODY_MARK = "\x00heredoc"  # stands for here-document body N in the text _cut_heredocs returns
_PLAIN_WORD = re.compile(r"""(?<=\s)(?:\\[();]|'[();]'|"[();]")(?=\s|\Z)""")
_PLAIN_MARK = re.compile(r"\x00plain(\d+)\x00")
_CONTINUED = re.compile(r"\\\n")  # not before a Windows line end: there the backslash escapes the \r
_CMD_COMMENT = re.compile(r"(?i)(?:rem|::)(?=\s|$)")


def _cut_heredocs(text: str, escapes: bool = True, hash_comments: bool = True) -> tuple[str, list[str]]:
    """Remove comments and here-document bodies (the bodies are returned separately). Quote-aware, so
    `echo "a <<b # c"` has neither. A '#' that starts a word begins a comment to the end of the line,
    as in bash; inside a word (a#b) it is a plain character. With escapes off (the PowerShell and cmd
    reading) a backslash is a plain character, <# ... #> is a comment, and so is a line that starts a
    command with REM or ::. A backslash at the end of a line joins the next one, except in single quotes,
    a comment or a here-document whose delimiter is quoted."""
    if escapes and "<<" not in text and "#" not in text and not _CONTINUED.search(text):
        return text, []
    out: list[str] = []
    bodies: list[str] = []
    pending: list[tuple[str, bool, bool]] = []
    stack = ["u"]  # u: unquoted, s: single quotes, d: double quotes, a: arithmetic
    escaped_at = -1  # len(out) right after an escaped character was appended
    i, size = 0, len(text)
    while i < size:
        char, top = text[i], stack[-1]
        if char == "\n" and pending:
            out.append(char)
            i += 1
            for delimiter, strip_tabs, joins in pending:
                body = []
                while i < size:
                    end = text.find("\n", i)
                    line = text[i:] if end < 0 else text[i:end]
                    i = size if end < 0 else end + 1
                    if (line.lstrip("\t") if strip_tabs else line) == delimiter:
                        break
                    # An even number of backslashes is escaped backslashes, which join nothing.
                    while joins and (len(line) - len(line.rstrip("\\"))) % 2 and i < size:
                        body.append(line[:-1])
                        end = text.find("\n", i)
                        line = text[i:] if end < 0 else text[i:end]
                        i = size if end < 0 else end + 1
                    body.append(line + "\n")
                bodies.append("".join(body)[:-1])
            pending = []
            continue
        if char == "\\" and top != "s" and escapes and _CONTINUED.match(text, i):
            i = text.index("\n", i) + 1
            continue
        # An escaped character (`a\ #`) is part of the word, so the '#' after it starts no comment.
        last = "" if not out else ("x" if len(out) == escaped_at else out[-1][-1:])
        if top == "u" and (hash_comments and char == "#" and last in ("", *_WORD_START)
                           or not escapes and last.strip() in ("", ";", "&", "|", "(")
                           and _cmd_comment_at(text, i, out)):
            end = text.find("\n", i)
            i = size if end < 0 else end  # the newline itself still ends the command
            continue
        if top == "u" and not escapes and text.startswith("<#", i):
            end = text.find("#>", i + 2)
            out.append(" ")
            i = size if end < 0 else end + 2
            continue
        if top == "s":
            if char == "'":
                stack.pop()
        elif top == "a":
            if text.startswith("))", i):
                stack.pop()
                out.append("))")
                i += 2
                continue
        elif char == "\\" and escapes:
            out.append(text[i:i + 2])
            escaped_at = len(out)
            i += 2
            continue
        elif top == "d" and char == '"':
            stack.pop()
        elif text.startswith("$((", i) or (top == "u" and text.startswith("((", i)):
            stack.append("a")
        elif text.startswith("$(", i):
            stack.append("u")
            out.append("$(")
            i += 2
            continue
        elif top == "u":
            if char == "'":
                stack.append("s")
            elif char == '"':
                stack.append("d")
            elif char == "(":
                stack.append("u")
            elif char == ")" and len(stack) > 1:
                stack.pop()
            elif text.startswith("<<<", i):
                out.append("<<<")
                i += 3
                continue
            elif text.startswith("<<", i):
                match = _HEREDOC.match(text, i)
                if match:
                    delimiter = next(group for group in match.groups()[1:] if group is not None)
                    # A marker in place of the operator, so the body stays with its command.
                    out.append(f" << {_BODY_MARK}{len(bodies) + len(pending)} ")
                    joins = match.group(4) is not None and "\\" not in match.group()
                    pending.append((delimiter, match.group(1) == "-", joins))
                    i = match.end()
                    continue
        out.append(char)
        i += 1
    return "".join(out), bodies


def _cmd_comment_at(text: str, index: int, out: list[str]) -> bool:
    """Whether cmd's REM or :: starts a command at index: only blanks since the last separator."""
    if not _CMD_COMMENT.match(text, index):
        return False
    before = "".join(out[-64:]).rstrip(" \t")
    return not before or before[-1] in "\n;&|("


class Group(NamedTuple):
    """One simple command's tokens, before expansion, and the pipeline it belongs to."""
    words: list[str]
    writes: list[str]
    reads: list[str]
    bodies: list[int]  # here-document bodies (indexes) fed to it
    here_strings: list[str]
    pipeline: int
    scope: tuple[int, ...] = ()  # the ( ) subshells it runs in, outermost first
    piped: bool = False  # a pipe feeds it


def _group(tokens: list[str]) -> list[Group]:
    """Group tokens into simple commands, collecting redirection targets, here-documents and
    here-strings. Commands joined by | or |& share a pipeline number, and so does every command of a
    ( ) or { } group whose output is piped on."""
    groups: list[Group] = []
    current = Group([], [], [], [], [], 0)
    opened: list[int] = []  # the pipeline number at each open ( or {
    closed: int | None = None  # the number at the open of a group that just closed
    subshells: list[int] = []
    numbers = itertools.count(1)
    lists = [0]  # where the command list of each open ( or { starts in groups; a & puts it in a subshell
    functions: list[bool] = []  # whether each open { is a function body, which runs only when called

    merged: list[tuple[int, int]] = []  # (groups so far, their highest number from here on)

    i = 0
    while i < len(tokens):
        token = tokens[i]
        if token and all(char in _PUNCTUATION for char in token):
            if ("<" in token or ">" in token) and not any(char in token for char in "()\n"):
                target = tokens[i + 1] if i + 1 < len(tokens) else ""
                if target and not all(char in _PUNCTUATION for char in target):
                    i += 1
                else:
                    target = ""
                if token == "<<<":
                    current.here_strings.append(target)
                elif token.startswith("<<"):
                    if target.startswith(_BODY_MARK) and target[len(_BODY_MARK):].isdigit():
                        current.bodies.append(int(target[len(_BODY_MARK):]))
                elif ">" in token:
                    if target and not (token.endswith("&") and re.fullmatch(r"\d+-?|-", target)):
                        current.writes.append(target)
                    if "<" in token and target:
                        current.reads.append(target)
                elif token == "<" and target:
                    current.reads.append(target)
            else:
                if any(current[:5]):
                    groups.append(current)
                piped = "|" in token and "||" not in token  # |, |&, or | before a newline or after )
                for char in token:
                    if char == ")" and opened:
                        closed = opened.pop()
                pipeline = current.pipeline + (0 if piped else 1)
                del lists[max(len(lists) - token.count(")"), 1):]
                if "&" in token.replace("&&", "").replace("|&", ""):
                    level, number = max(len(subshells) - token.count(")"), 0), next(numbers)
                    for index in range(max(lists[-1], len(groups) - 100), len(groups)):  # a longer list keeps its place
                        scope = groups[index].scope
                        groups[index] = groups[index]._replace(scope=(*scope[:level], number, *scope[level:]))
                    lists[-1] = len(groups)
                elif not piped and "&&" not in token and "||" not in token:
                    lists[-1] = len(groups)
                lists.extend(len(groups) for char in token if char == "(")
                for char in token:
                    if char == "(" and len(subshells) < _MAX_SUBSHELLS:
                        subshells.append(next(numbers))
                    elif char == ")" and subshells:
                        subshells.pop()
                current = Group([], [], [], [], [], pipeline, tuple(subshells), piped)
                if piped and closed is not None:
                    merged.append((len(groups), closed))  # (a; b) | c: a and b feed c too
                    current = current._replace(pipeline=closed)
                if piped or not any(char == ")" for char in token):
                    closed = None
                opened.extend(current.pipeline for char in token if char == "(")
        else:
            named = len(current.words) == 2 and current.words[0] == "function"
            if token == "{" and (named or not current.words):
                functions.append((named or (i > 0 and tokens[i - 1].startswith("()")))
                                 and len(subshells) < _MAX_SUBSHELLS)
                lists.append(len(groups))
                if functions[-1]:
                    subshells.append(next(numbers))
                    current = current._replace(scope=tuple(subshells))
            elif token == "}" and not current.words and functions:
                del lists[max(len(lists) - 1, 1):]
                if functions.pop() and subshells:
                    subshells.pop()
            if not current.words and token == "{":
                opened.append(current.pipeline)
            elif not current.words and token == "}" and opened:
                closed = opened.pop()
            elif closed is not None and token != "}":
                closed = None
            current.words.append(token)
        i += 1
    if any(current[:5]):
        groups.append(current)
    highest = current.pipeline
    for index in range(len(groups) - 1, -1, -1):  # once, at the end: a pass for each | is far too slow
        while merged and merged[-1][0] > index:
            highest = min(highest, merged.pop()[1])
        if groups[index].pipeline > highest:
            groups[index] = groups[index]._replace(pipeline=highest)
    return groups


def _substitutions(word: str) -> list[str]:
    """$(...) command substitutions still inside one word, as in a double-quoted string."""
    found = []
    start = word.find("$(")
    while start >= 0:
        depth, j = 1, start + 2
        while j < len(word) and depth:
            depth += {"(": 1, ")": -1}.get(word[j], 0)
            j += 1
        found.append(word[start + 2: j - 1 if depth == 0 else j])
        start = word.find("$(", j)
    return [inner for inner in found if inner.strip()]


def _command_flag(argv: tuple[str, ...] | list[str]) -> int | None:
    """Index of the -c style flag whose next word is a command string, or None."""
    if _exe(argv[0]) in ("powershell", "pwsh", "cmd"):
        for index, flag in enumerate(argv[1:], 1):
            if flag.casefold() in ("-c", "-command", "-commandwithargs", "-cwa", "/c", "/k"):
                return index
        return None
    index = 1
    while index < len(argv):
        flag = argv[index]
        if flag in ("-o", "+o", "-O", "+O", "--rcfile", "--init-file"):
            index += 2
            continue
        if flag == "--command" or re.fullmatch(r"-[A-Za-z]*c[A-Za-z]*", flag):
            return index
        if not flag.startswith(("-", "+")):
            return None  # a script path: what follows are its arguments
        index += 1
    return None


def _expand(words: list[str], writes: tuple[str, ...], reads: tuple[str, ...], depth: int,
            escapes: bool = True) -> list[Simple]:
    """The command(s) a simple command really runs: past assignments, env, wrappers, sh -c and eval."""
    argv = list(words)
    if argv and argv[0] == "function":  # function name { body; }: the body starts after the brace
        argv = argv[argv.index("{") + 1:] if "{" in argv else []
    sets = []
    while argv and (argv[0] in _RESERVED or _ASSIGNMENT.match(argv[0])):
        word = argv.pop(0)
        if word not in _RESERVED:
            sets.append(word)
    if not argv:
        return [Simple((), writes, reads, sets=tuple(sets))] if writes or reads or sets else []
    if sets:
        return [simple._replace(given=(*sets, *simple.given)) for simple in _expand(argv, writes, reads, depth, escapes)]
    name = _exe(argv[0])
    if name in _SHELLS:
        index = _command_flag(argv)
        if index is not None and index + 1 < len(argv):
            # sh -c takes one word (later words are $0, $1, ...); cmd /c and PowerShell take the rest.
            whole_rest = name in ("powershell", "pwsh", "cmd")
            script = " ".join(argv[index + 1:]) if whole_rest else argv[index + 1]
            nested = parse_shell(script, depth + 1, escapes, hash_comments=name != "cmd")
            return [*(simple._replace(scope=(0, *simple.scope)) for simple in nested),
                    Simple((argv[0],), writes, reads)]
        return [Simple(tuple(argv), writes, reads)]
    if name == "eval":
        return [*parse_shell(" ".join(argv[1:]), depth + 1, escapes), Simple(("eval",), writes, reads)]
    if name == "env":
        index, folder = 1, ""
        while index < len(argv):
            word = argv[index]
            if word in ("-C", "--chdir") and index + 1 < len(argv):
                folder = argv[index + 1]
            elif word.startswith("--chdir="):
                folder = word.split("=", 1)[1]
            if word in ("-S", "--split-string"):
                return [*parse_shell(" ".join(argv[index + 1:]), depth + 1, escapes),
                        Simple(("env", "-S"), writes, reads)]
            if word in ("-u", "--unset", "-C", "--chdir"):
                index += 2
            elif word.startswith("-") or _ASSIGNMENT.match(word):
                index += 1
            else:
                given = tuple(word for word in argv[1:index] if _ASSIGNMENT.match(word))
                return [simple._replace(chdir=folder or simple.chdir, given=(*given, *simple.given))
                        for simple in _expand(argv[index:], writes, reads, depth, escapes)]
        return [Simple(("env",), writes, reads)]  # no command: env prints the environment
    if name in _WRAPPERS:
        for index in range(1, len(argv)):
            if _exe(argv[index]) in _INTERESTING or _interpreter_program(argv[index:]):
                end = argv.index(";", index) if name == "find" and ";" in argv[index:] else len(argv)
                inner = _expand(argv[index:end], writes, reads, depth, escapes)
                # find -exec rm changes what find found: its own roots count for outside-write; xargs
                # hands its command paths from input the check cannot see.
                return [Simple(tuple(argv), (), ()), *inner] if name in ("find", "xargs") else inner
    return [Simple(tuple(argv), writes, reads)]


def _value_candidates(argument: str) -> list[str]:
    """An argument and the file names it may carry: of=FILE, --data=@FILE, @FILE."""
    candidates = [argument]
    if "=" in argument:
        candidates.append(argument.split("=", 1)[1])
    candidates.extend(candidate[1:] for candidate in list(candidates) if candidate.startswith("@"))
    return [candidate for candidate in candidates if candidate]


def _git_call(argv: tuple[str, ...]) -> tuple[str, list[str]] | None:
    """(subcommand, its arguments) for a git invocation, past git's own options."""
    if not argv:
        return None
    name = _exe(argv[0])
    if name == "git-filter-repo":
        return "filter-repo", list(argv[1:])
    if name != "git":
        return None
    index = 1
    while index < len(argv) and argv[index].startswith("-"):
        index += 2 if argv[index] in _GIT_VALUE_OPTIONS else 1
    if index >= len(argv):
        return None
    return argv[index], list(argv[index + 1:])


def _options(args: list[str]) -> tuple[set[str], set[str], list[str], bool]:
    """Long options, short option letters, positionals and whether `--` was given."""
    longs: set[str] = set()
    shorts: set[str] = set()
    positionals: list[str] = []
    dashdash = False
    for arg in args:
        if dashdash:
            positionals.append(arg)
        elif arg == "--":
            dashdash = True
        elif arg.startswith("--"):
            longs.add(arg.split("=", 1)[0])
        elif arg.startswith("-") and len(arg) > 1:
            shorts.update(arg[1:])
        else:
            positionals.append(arg)
    return longs, shorts, positionals, dashdash


def _rebase_targets(args: list[str]) -> list[str]:
    bare, skip = [], False
    for arg in args:
        if skip:
            skip = False
        elif arg in ("--onto", "-s", "--strategy", "-X", "--strategy-option", "-x", "--exec"):
            skip = True
        elif not arg.startswith("-"):
            bare.append(arg)
    return bare


def _git_labels(argv: tuple[str, ...]) -> list[str]:
    call = _git_call(argv)
    if call is None:
        return []
    sub, args = call
    longs, shorts, positionals, dashdash = _options(args)
    labels = []
    if sub == "reset" and "--hard" in longs:
        labels.append("git reset --hard discards uncommitted work")
    elif sub == "clean" and not ("n" in shorts or "--dry-run" in longs):
        labels.append("git clean deletes untracked files")
    elif sub == "push":
        if ({"--force", "--force-with-lease", "--force-if-includes"} & longs or "f" in shorts
                or any(spec.startswith("+") for spec in positionals[1:])):
            labels.append("git push --force overwrites published history")
        if ({"--delete", "--mirror", "--prune"} & longs or "d" in shorts
                or any(spec.startswith(":") for spec in positionals[1:])):
            labels.append("git push deletes or overwrites remote branches")
    elif sub in ("filter-branch", "filter-repo"):
        labels.append(f"git {sub} rewrites the whole history")
    elif sub == "rebase":
        targets = _rebase_targets(args)
        if "--root" in longs or (len(targets) >= 2 and targets[-1] in _DEFAULT_BRANCHES):
            labels.append("git rebase rewrites published history")
    elif sub == "branch":
        if "D" in shorts or "M" in shorts or (("d" in shorts or "--delete" in longs)
                                                and ("f" in shorts or "--force" in longs)):
            labels.append("git branch -D deletes a branch with unmerged work")
    elif sub == "checkout":
        if (dashdash or "." in positionals or "f" in shorts or "--force" in longs
                or (len(positionals) >= 2 and not ({"b", "B"} & shorts or "--orphan" in longs))):
            labels.append("git checkout of paths discards uncommitted changes")
    elif sub == "switch":
        if "f" in shorts or {"--force", "--discard-changes"} & longs:
            labels.append("git switch --discard-changes discards uncommitted changes")
    elif sub == "restore":
        staged_only = ("S" in shorts or "--staged" in longs) and not ("W" in shorts or "--worktree" in longs)
        if not staged_only:
            labels.append("git restore discards uncommitted changes")
    elif sub == "stash" and positionals[:1] in (["drop"], ["clear"]):
        labels.append(f"git stash {positionals[0]} deletes stashed work")
    elif sub == "update-ref" and ("d" in shorts or "--delete" in longs):
        labels.append("git update-ref -d deletes a reference")
    elif sub == "reflog" and positionals[:1] in (["expire"], ["delete"]):
        labels.append("git reflog expire removes the record that makes recovery possible")
    return labels


def _option_prefix(word: str, option: str) -> bool:
    """True when argparse would read word as option: the option itself or a prefix of it."""
    flag = word.split("=", 1)[0]
    return len(flag) >= 3 and flag.startswith("--") and option.startswith(flag)


def _removes_guard(words: Iterable[str]) -> str | None:
    """Why a call that may be AgentSmith would remove or replace the guard, or None. A command name
    held in a variable may be AgentSmith too."""
    words = list(words)
    if not words or not (words[0].startswith(("$", "%")) or any(_exe(word) in _AGENTSMITH for word in words)):
        return None
    if any(_option_prefix(word, "--without-guard") for word in words):
        return "it would remove the guard from inside the session"
    if any(_option_prefix(word, "--with-guard") for word in words):
        return "it would re-pin the guard's policy from inside the session"
    if "uninstall" in words[1:] or any(_option_prefix(word, "--uninstall") for word in words):
        return "it would uninstall AgentSmith, and with it the guard, from inside the session"
    start = next((index for index, word in enumerate(words) if _exe(word) in _AGENTSMITH), 0)
    command = [word for word in words[start + 1:] if not word.startswith("-")][:2]
    if (len(command) == 2 and _word_prefix(command[0], "update")
            and (_word_prefix(command[1], "apply") or _word_prefix(command[1], "rollback"))):
        return ("it would apply or roll back an AgentSmith update, which replaces the guard's runtime; "
                "a person runs it from a terminal")
    return None


# Gateway methods that change the configuration, as `openclaw gateway call <method>` names them.
_GATEWAY_CHANGE = re.compile(r"config\.(?!get$|schema)|plugins\.(?!list$|inspect$|search$)|users\.(?!get|list)|[$`]")


# What the plugins command may do with the guard's plugin: look at it, load it again or switch it on.
_PLUGIN_READS = {"list", "ls", "show", "info", "inspect", "search", "doctor", "validate", "check", "check-updates",
                 "capabilities", "enable", "reload"}


def _disables_assistant_plugin(words: Iterable[str]) -> str | None:
    """Why an OpenClaw or Hermes command would switch off the guard's plugin there, or None."""
    words = list(words)
    start = next((index for index, word in enumerate(words) if _ASSISTANT.fullmatch(_exe(word))), None)
    if start is None:
        return None
    rest = [word.casefold() for word in words[start + 1:] if not word.startswith("-")]
    if "call" in rest and any(_GATEWAY_CHANGE.match(word) for word in rest[rest.index("call") + 1:][:1]):
        return "it would change the assistant's configuration, which loads the guard"
    for index, word in enumerate(rest[:-1]):
        action, operands = rest[index + 1], rest[index + 2:]
        if (word in ("plugins", "plugin", "hooks") and action not in _PLUGIN_READS
                and any(ASSISTANT_PLUGIN in item for item in operands)):
            return "it would replace or switch off the guard's plugin from inside the session"
        if word in ("plugins", "plugin") and action in ("disable", "uninstall", "remove", "rm"):
            if not operands or any(ASSISTANT_PLUGIN in item or item[:1] in ("$", "*", "`") for item in operands):
                return "it would switch off the guard's plugin from inside the session"
        if word == "config" and action not in ("get", "show", "path", "file", "schema", "validate", "check"):
            if any("plugins" in item for item in operands):
                return "it would change the plugin settings that load the guard"
    return None


def _assistant_start(words: list[str]) -> int | None:
    """Where a command names the assistant it runs. As a plain argument, as in `git log --grep hermes`, it
    is only a word."""
    for index, word in enumerate(words):
        if _ASSISTANT.fullmatch(_exe(word)):
            before = words[1:index]
            if index == 0 or _exe(words[0]) in _PACKAGE_RUNNERS or words[index - 1] == "-m" or (
                    re.fullmatch(_SCRIPT_RUNNERS, _exe(words[0])) and all(item.startswith("-") for item in before)):
                return index
    return None


def _only_mentions_settings(command: str, commands: list[Simple]) -> bool:
    """Whether the assistant's variables stand only in text that is searched, printed or sent. Every place
    in the text has to be found again in such a command, so a setting this misreads is still blocked."""
    found = 0
    for simple in commands:
        name = _exe(simple.argv[0]) if simple.argv else ""
        if name in _SHELLS | {"eval", "source", ".", "tee", "xargs"}:
            return False
        git = _git_call(simple.argv)
        first = next((word for word in simple.argv[1:] if not word.startswith("-")), "")
        text = (name in ("echo", "printf", "grep", "egrep", "fgrep", "rg") or (_ASSISTANT.fullmatch(name) and first in (
            "message", "chat", "agent")) or (git is not None and git[0] in ("commit", "log", "grep") and "-c" not in simple.argv))
        if text and all(re.search(r"\.(?:md|txt|rst|log)$|^/dev/null$", path) for path in simple.writes):
            found += sum(len(_ASSISTANT_SETTING.findall(word)) for word in simple.argv[1:])
    return found == len(_ASSISTANT_SETTING.findall(command))


# Words in a request to OpenClaw's setup agent that may lead to a change of the guard's plugin or of the
# whole configuration. A model reads the request, so only the words can be checked.
_SETUP_CHANGE = re.compile(r"plug-?in|extension|agentsmith|\bguard|\breset|\brestor|\breinstall|\buninstall|\bprofile"
                           r"|\bimport\b(?!\s+memory\b)|\bconfig\b", re.IGNORECASE)


def _asks_for_change(message: str) -> str | None:
    """Why a request to OpenClaw's setup agent, which changes the configuration, is not allowed, or None.
    Its typed commands are checked like the same command in a shell."""
    words = message.split()
    if words[:1] in (["config"], ["plugin"], ["plugins"]) and (
            words[0] == "config" or words[1:2] in (["list"], ["search"], ["install"])):
        return _disables_assistant_plugin(["openclaw", *words]) or _escapes_guard(["openclaw", *words])
    if words != ["validate", "config"] and _SETUP_CHANGE.search(message):
        return "it asks OpenClaw's setup agent for a change that may switch off the guard"
    return None


def _values(args: list[str], *options: str) -> list[str]:
    """The values these options have in args, as --option VALUE or --option=VALUE."""
    return [args[index + 1] for index, word in enumerate(args[:-1]) if word in options] + [
        word.split("=", 1)[1] for word in args if "=" in word and word.split("=", 1)[0] in options]


def _replaces_settings(command: str, args: list[str]) -> str | None:
    """Why a subcommand of OpenClaw or Hermes would reset, import or bypass the configuration, or None."""
    def given(*options: str) -> bool:
        return any(_option_prefix(word, option) for word in args for option in options)
    action = args[0].casefold() if args else ""
    if command in ("setup", "onboard"):
        if given("--reset", "--import-from", "--import-source") or "import" in _values(args, "--flow"):
            return "it would reset or import the assistant's configuration, which loads the guard"
        return next(filter(None, map(_asks_for_change, _values(args, "--message", "-m"))), None)
    if command == "migrate" and action not in ("list", "plan", "xai", "relay") and "--dry-run" not in args:
        return "it would import another setup over the assistant's configuration, which loads the guard"
    if command == "gateway" and given("--dev", "--reset"):
        return "it would start the assistant with another profile, which may not have the guard"
    if command == "configure" and "plugins" in _values(args, "--section"):
        return "it would change the plugin settings that load the guard"
    if command == "console":
        return "it opens a console whose commands this check cannot read"
    if command == "agent" and action == "exec":
        overrides = _values(args, "--config-override")
        if given("--isolated", "--config", "--auth-env-only") or not all(map(_leaves_plugins, overrides)):
            return "it would start the assistant with other settings, which may not have the guard"
    return None


def _leaves_plugins(override: str) -> bool:
    """Whether a JSON object laid over the configuration for one run is readable and names no plugins."""
    try:
        data = json.loads(override)
    except ValueError:
        return False
    return isinstance(data, dict) and "plugins" not in data


def _escapes_guard(words: Iterable[str]) -> str | None:
    """Why a command that an assistant runs would start, or prepare, an assistant without the guard."""
    words = list(words)
    start = _assistant_start(words)
    if start is None:
        return None
    args = words[start + 1:]
    if any(_option_prefix(word, option) for word in args for option in ("--safe-mode", "--ignore-user-config")):
        return "it would start the assistant without its plugins, and so without the guard"
    commands: list[int] = []  # where the subcommand may stand: a word after an option may be its value
    for index, word in enumerate(args):
        if not word.startswith("-"):
            commands.append(index)
            if index == 0 or not args[index - 1].startswith("-"):
                break
    lead = args[:commands[-1]] if commands else args
    if any(_option_prefix(word, "--profile") for word in args) or any(
            word == "--dev" or re.match(r"-p", word) for word in lead):
        return "it would start the assistant with another profile, which may not have the guard"
    for index in commands:
        command, *rest = [word.casefold() for word in args[index:] if not word.startswith("-")]
        action = rest[0] if rest else ""
        if command[:1] in ("$", "`") or (command in ("plugins", "plugin", "config", "profile") and action[:1] in ("$", "`")):
            return "it starts the assistant with a command this check cannot read"
        if command in ("reset", "uninstall", "import", "restore"):
            return "it would replace or remove the assistant's configuration, which loads the guard"
        reason = _replaces_settings(command, args[index + 1:])
        if reason:
            return reason
        if command == "profile" and action not in ("", "list", "show", "export"):
            return "it would change the assistant's profile, which may not have the guard"
        if command == "config" and action not in ("", "get", "show", "path", "env-path", "file", "schema", "validate", "check"):
            key = rest[1] if len(rest) > 1 else ""
            whole = action not in ("set", "unset") or any(word.startswith("--b") for word in args)  # --batch-file
            if whole or not re.fullmatch(r"[a-z_][\w.\[\]\"'-]*", key):
                return "it would change the assistant's configuration in a way this check cannot read"
    return None


_HOME_SET = re.compile(r"(?:HOME|USERPROFILE)\+?=|\$env:(?:HOME|USERPROFILE)(?:=|$)", re.IGNORECASE)


def _starts_in_another_home(commands: list[Simple]) -> bool:
    """Whether an assistant starts after the text gave it another home folder, where no guard is installed."""
    moved = False
    for simple in commands:
        argv = simple.argv
        sets = [*simple.sets, *(argv[1:] if argv and _exe(argv[0]) in _DECLARERS | {"set"} else argv[:1])]
        moved = moved or any(map(_HOME_SET.match, sets))
        if _assistant_start(list(argv)) is not None and (moved or any(map(_HOME_SET.match, simple.given))):
            return True
    return False


def _word_prefix(word: str, name: str) -> bool:
    """True when word is name or a prefix of it (update plan and update check never match)."""
    return bool(word) and name.startswith(word.casefold())


def _interpreter_program(argv: tuple[str, ...] | list[str]) -> tuple[str, list[str]] | None:
    """For an interpreter: ("inline", program texts), ("stdin", []) or ("file", []). None otherwise."""
    if not argv:
        return None
    name = _exe(argv[0])
    if name == "deno":
        return ("inline", list(argv[2:3])) if list(argv[1:2]) == ["eval"] else ("file", [])
    found = next(((letters, longs) for pattern, letters, longs in _INTERPRETERS if pattern.fullmatch(name)), None)
    if found is None:
        return None
    letters, longs = found
    code: list[str] = []
    source = "stdin"
    args = list(argv[1:])
    index = 0
    while index < len(args):
        arg = args[index]
        if arg == "-" or arg == "--":
            source = "stdin" if arg == "-" else "file"
            break
        if arg in ("--version", "--help", "-V", "-h"):
            source = "file"  # prints and exits: no program is read
            break
        if arg.startswith("--"):
            flag, equals, value = arg.partition("=")
            if flag in longs:
                if equals:
                    code.append(value)
                elif index + 1 < len(args):
                    code.append(args[index + 1])
                    index += 1
        elif arg.startswith("-") and len(arg) > 1:
            hit = next((position for position, char in enumerate(arg[1:]) if char in letters), None)
            if hit is not None:
                rest = arg[hit + 2:]
                if rest:
                    code.append(rest)
                elif index + 1 < len(args):
                    code.append(args[index + 1])
                    index += 1
        else:
            source = "file"  # a script path: what follows are its arguments
            break
        index += 1
    return ("inline", code) if code else (source, [])


def _integrity_shell(policy: dict[str, Any], simple: Simple, cwd: str | None,
                     assistant: bool = False) -> list[tuple[str, str, str]]:
    argv = simple.argv
    if "--without-guard" in argv:
        return [(INTEGRITY, "deny", "it would remove the guard from inside the session")]
    removal = _removes_guard(argv) or _disables_assistant_plugin(argv)
    if removal:
        return [(INTEGRITY, "deny", removal)]
    targets = list(simple.writes)
    if argv:
        name = _exe(argv[0])
        git = _git_call(argv)
        in_place = any(re.match(r"-[A-Za-z]*i", arg) or arg.startswith("--in-place") for arg in argv[1:])
        if (name == "tee" or name in _WRITERS or (name in ("sed", "perl", "ruby") and in_place)
                or (git is not None and git[0] in ("rm", "mv", "checkout", "restore"))):
            targets.extend(candidate for arg in argv[1:] for candidate in _value_candidates(arg))
        if name == "ln":
            targets.extend(_link_targets(argv[1:]))
        if name == "find" and _find_plan(argv, assistant).acts:
            for root in _find_roots(argv[1:]):
                label = _find_label(argv, root, _parts(root), None, None, policy, assistant)
                if label:
                    return [(INTEGRITY, "deny", f"its find changes {label}")]
    for target in targets:
        label = _protected_label(target, cwd, policy)
        if label:
            return [(INTEGRITY, "deny", f"it writes to {label}")]
    program = _interpreter_program(argv)
    texts = [*simple.code, *(program[1] if program else [])]
    for token in (token for text in texts for token in _CODE_SPLIT.split(text) if token):
        label = _protected_label(token, cwd, policy)
        if label:
            return [(INTEGRITY, "deny", f"its program text names {label}")]
    return []


# What a find that deletes or changes files can reach in the folders that guard-integrity protects.
_HOOK_FILES = {".claude": ("settings.json", "settings.local.json"), ".codex": tuple(sorted(_CODEX_HOOK_FILES)),
               ".freehand": ("config.json",),
               ".agentsmith": ("guard-policy.json", "guard-events.jsonl", "guard.py", "guard_core.py")}
# The same for a command from an assistant. A name that ends in / is a folder.
_PLUGIN_FILES = ("__init__.py", "plugin.yaml", "index.js", "package.json", "openclaw.plugin.json")
_PLUGIN_BELOW = ("plugins/", f"plugins/{ASSISTANT_PLUGIN}/", *(f"plugins/{ASSISTANT_PLUGIN}/{name}" for name in _PLUGIN_FILES))
_ASSISTANT_FILES = {".openclaw": ("openclaw.json", ".env", *_PLUGIN_BELOW),
                    ".hermes": ("config.yaml", ".env", "active_profile", *_PLUGIN_BELOW)}
# Files with secrets, by the folder that holds them, for a find that hands what it finds to a reader.
_SECRET_FOLDERS = {".ssh": ("id_rsa", "id_dsa", "id_ecdsa", "id_ed25519", "config", "known_hosts"),
                   ".aws": ("credentials",), "gh": ("hosts.yml",), "assistant-backups": ("openclaw.json.bak",),
                   ".openclaw": ("openclaw.json", ".env", "credentials/oauth.json", "agents/*/agent/auth-profiles.json"),
                   ".hermes": ("config.yaml", "auth.json", ".env", "profiles/*/config.yaml")}
_FIND_NAMES = {"-name", "-iname"}
_FIND_PATHS = {"-path", "-ipath", "-wholename", "-iwholename"}
_FIND_REGEX = {"-regex", "-iregex"}


class _FindPlan(NamedTuple):
    """A find expression: its alternatives (what -o separates) as (tests, it acts, it prunes), with a
    test as (option, value, negated). acts: something in it deletes or changes a file."""
    alternatives: tuple[tuple[tuple[tuple[str, str, bool], ...], str, bool], ...]
    acts: bool
    depths: tuple[int, int]


def _find_roots(args: Iterable[str]) -> list[str]:
    """The folders a find starts in."""
    roots: list[str] = []
    for arg in args:
        if not roots and re.fullmatch(r"-[HLPEXdsx]+|-O[0-9]", arg):
            continue
        if arg.startswith(("-", "(", "!")):
            break
        roots.append(arg)
    return roots or ["."]


@functools.lru_cache(maxsize=1024)
def _find_plan(argv: tuple[str, ...], assistant: bool = False, reads: bool = False) -> _FindPlan:
    """With assistant, each command that writes to the files found counts, not only one that removes them,
    and a -regex can match every file. With reads, an act is a command that reads the files instead; a
    -regex can match every file there too."""
    alternatives: list[tuple[list[tuple[str, str, bool]], list[str], list[bool]]] = [([], [], [])]
    least, most, grouped, negated, index = 0, 10_000, False, False, 1
    while index < len(argv):
        arg, value = argv[index], argv[index + 1] if index + 1 < len(argv) else ""
        index += 1
        tests, acts, prunes = alternatives[-1]
        if arg in ("!", "-not"):
            negated = not negated
            continue
        if arg == "(":
            grouped = True
            if negated:  # a group that is ruled out: what it names is not followed
                while index < len(argv) and argv[index - 1] != ")":
                    index += 1
        elif arg in ("-o", "-or", ","):
            alternatives.append(([], [], []))
        elif arg == "-delete":
            acts.extend(() if reads else ("delete",))
        elif arg == "-prune":
            prunes.append(True)
        elif arg in ("-exec", "-execdir", "-ok", "-okdir"):
            name, start = _exe(value), index
            while index < len(argv) and argv[index] not in (";", "+"):
                index += 1
            if reads:
                if name in _READERS and (name not in ("cp", "rsync", "scp") or argv[index - 1] != "{}"):
                    acts.append("exec")
            elif name in _REMOVERS or name in ("mv", "truncate") or (name in ("sed", "perl", "ruby") and any(
                    re.match(r"-[A-Za-z]*i", word) or word.startswith("--in-place") for word in argv[start:index])):
                acts.append("exec")
            elif assistant and name in _WRITERS and (name not in _CHANGE_DESTINATION or "{}" in argv[index - 1]):
                acts.append("exec")
        elif arg in ("-mindepth", "-maxdepth") and re.fullmatch(r"[0-9]{1,4}", value):
            least, most = (int(value), most) if arg == "-mindepth" else (least, int(value))
        elif arg == "-empty" or arg == "-type" or arg in _FIND_NAMES | _FIND_PATHS | _FIND_REGEX:
            if not (assistant or reads) or arg not in _FIND_REGEX:
                tests.append((arg, value, negated))
            index += arg != "-empty"
        negated = False
    acting = [act for _, acts, _ in alternatives for act in acts]
    # In parentheses an action after them belongs to each alternative.
    return _FindPlan(tuple((tuple(tests), "exec" if "exec" in (acting if grouped else acts) else
                            "delete" if (acting if grouped else acts) else "",
                            bool(prunes) and "delete" not in acting)  # -delete switches -prune off
                           for tests, acts, prunes in alternatives), bool(acting), (least, most))


def _find_matches(tests: tuple[tuple[str, str, bool], ...], path: str, folder: bool) -> bool:
    """Whether these find tests can hold for a path. A test on the time or size can; -empty and -regex
    are taken not to, so a find with one of them passes."""
    name = path.rsplit("/", 1)[-1]
    for option, value, negated in tests:
        if option in _FIND_NAMES:
            holds = fnmatch.fnmatchcase(name, value.casefold() if option == "-iname" else value)
        elif option in _FIND_PATHS:
            holds = fnmatch.fnmatchcase(path.casefold(), value.casefold())
        else:
            holds = option == "-type" and ("d" if folder else "f") in value
        if holds == negated:
            return False
    return True


def _find_label(argv: tuple[str, ...], root: str, place: list[str], cwd: str | None, home: str | None,
                policy: dict[str, Any], assistant: bool = False) -> str | None:
    """The protected file or folder that a find started in root (the folder place) changes, or None.
    From a folder above the protected ones it must name one: `find . -name settings.json -delete`. A
    broad `find . -mtime +30 -delete` passes."""
    if not place:
        return None
    holders = [_parts(folder) for folder in (cwd, home) if folder]
    known = [([*holder, hook], file) for holder in holders for hook, files in _HOOK_FILES.items()
             if hook != ".freehand" or holder == holders[-1] for file in ("", *files)]
    if place[-1] in _HOOK_FOLDERS:
        known.extend((place, file) for file in ("", *_HOOK_FILES[place[-1]]))
    elif _agentsmith_protected(place):
        known.append((place, "guard"))
    known.extend((parts[:-1], parts[-1]) for parts in map(_parts, policy["protected_paths"]) if parts)
    if assistant:
        homes = [place[:index + 1] for index, part in enumerate(place) if part in _ASSISTANT_FILES]
        homes += [[*_parts(home), name] for name in _ASSISTANT_FILES] if home else []
        known.extend((folder, file) for folder in homes for file in ("", *_ASSISTANT_FILES[folder[-1]]))
        plugins = [parts for parts in (place, *map(_parts, policy["protected_paths"])) if parts[-1:] == [ASSISTANT_PLUGIN]]
        known.extend((parts[:-1], f"{ASSISTANT_PLUGIN}/{name}") for parts in plugins for name in _PLUGIN_FILES)
    for path in _find_reaches(_find_plan(argv, assistant), root, place, known):
        return _protected_label(path, None, policy) or "the guard's own files"
    return None


def _find_reads(argv: tuple[str, ...], root: str, place: list[str], home: str | None,
                listed: Iterable[str]) -> str | None:
    """The secret file that a find started in root (the folder place) hands to a reader, or None. From a
    folder above the secret ones it must name one: `find . -type f -exec grep -l x {} +` passes."""
    plan = _find_plan(argv, reads=True)
    if not plan.acts or not place:
        return None
    values = [value for tests, act, _ in plan.alternatives if act for option, value, negated in tests
              if option in _FIND_NAMES | _FIND_PATHS and not negated]
    for path in (root, *(f"{root}/{value}" for value in values)):
        label = _secret_label_of(path)
        if label and not (path == root and place[-1] in _SECRET_FOLDERS) and not path.endswith(".pub"):
            return label
    known = [(parts[:-1], parts[-1]) for parts in map(_parts, listed) if parts]
    folders = [place[:index + 1] for index, part in enumerate(place) if part in _SECRET_FOLDERS]
    folders += [[*_parts(home), *([".config"] if name == "gh" else []), name] for name in _SECRET_FOLDERS] if home else []
    for folder in folders:
        inside = place[len(folder):] if place[:len(folder)] == folder else []
        for file in _SECRET_FOLDERS[folder[-1]]:
            steps = file.split("/")  # a * is the folder the find starts in, or any
            known.append((folder, "/".join(inside[index] if step == "*" and index < len(inside) else step
                                           for index, step in enumerate(steps))))
        if inside and folder[-1] == ".ssh":  # every file below it counts
            known.append((place, "id_rsa"))
    for path in _find_reaches(plan, root, place, known):
        return _secret_label_of(path) or "a file the guard policy lists as secret"
    return None


def _find_reaches(plan: _FindPlan, root: str, place: list[str], known: list[tuple[list[str], str]]) -> Iterator[str]:
    """The files of known, as (the folder that counts as named, the rest), on which the find acts."""
    for holder, file in known:
        full = [*holder, *filter(None, file.split("/"))]
        file = "" if file.endswith("/") else file
        if full[:len(place)] != place or not plan.depths[0] <= len(full) - len(place) <= plan.depths[1]:
            continue
        # The path as find prints it: the root as written, then the rest.
        steps = [root.rstrip("/") or "/"]
        for part in full[len(place):]:
            steps.append(f"{steps[-1]}/{part}")
        if any(prunes and _find_matches(tests, step, True) for tests, _, prunes in plan.alternatives
               for step in steps[1:-1]):
            continue
        for tests, act, _ in plan.alternatives:
            named = len(place) >= len(holder) or any(not negated and (
                (option in _FIND_NAMES and value[:1] not in ("*", "?", "["))
                or (option in _FIND_PATHS and holder[-1] in value.casefold())) for option, value, negated in tests)
            if named and (act == "exec" or (act and file)) and _find_matches(tests, steps[-1], not file):
                yield "/".join(full)


def _link_targets(args: tuple[str, ...]) -> list[str]:
    """Where ln's link targets land: a relative target is read from the link's folder, not from here."""
    operands, folder, skip = [], None, False
    for index, arg in enumerate(args):
        if skip:
            skip = False
        elif arg in ("-t", "--target-directory"):
            folder, skip = (args[index + 1] if index + 1 < len(args) else None), True
        elif arg.startswith("--target-directory="):
            folder = arg.split("=", 1)[1]
        elif not arg.startswith("-"):
            operands.append(arg)
    if folder is None:
        if len(operands) < 2:
            return []
        folder, operands = os.path.dirname(operands[-1]), operands[:-1]
    return [os.path.join(folder, target) for target in operands if not os.path.isabs(target)]


def _secret_shell(simple: Simple, cwd: str | None, listed: Iterable[str] = ()) -> list[str]:
    labels = [f"it reads {label}" for label in (_secret_label(source, cwd, listed) for source in simple.reads) if label]
    argv = simple.argv
    if not argv:
        return labels
    name, args = _exe(argv[0]), argv[1:]
    if name == "env" and not args:
        labels.append("env prints every environment variable")
    elif name == "printenv":
        names = [arg for arg in args if not arg.startswith("-")]
        if not names:
            labels.append("printenv prints every environment variable")
        elif any(_SECRET_VARIABLE.search(variable) for variable in names):
            labels.append("printenv prints a secret-named variable")
    elif (name == "set" and not args) or (name in ("export", "declare", "typeset")
                                          and all(arg in ("-p", "-x", "-px", "-xp") for arg in args)):
        labels.append(f"{name} prints the environment")
    elif name == "find":
        found = next(filter(None, (_find_reads(argv, root, _parts(root), None, listed) for root in _find_roots(args))), None)
        labels += [f"its find reads {found}"] if found else []
    elif name in _READERS:
        for arg in _read_operands(name, args):
            label = next(filter(None, (_secret_label(candidate, cwd, listed) for candidate in _value_candidates(arg))), None)
            if label:
                labels.append(f"{name} reads {label}")
                break
    return labels


def _read_operands(name: str, args: tuple[str, ...]) -> list[str]:
    """The arguments a reader may read as files. A copy's destination is written, not read, and the
    first operand of grep, awk, sed or jq is a pattern or program unless -e or -f supplied it. A file
    named by -f is read. A search tool's --exclude glob names no file it reads; an --include, -g or
    --glob value names the files it reads, unless '!' negates it."""
    operands, skip, pattern_given = [], False, False
    selected: list[str] = []  # files a selecting glob names; never the pattern
    glob_value = False
    for arg in args:
        if glob_value:
            glob_value = False
            if not arg.startswith("!"):
                selected.append(arg)
        elif skip:
            skip = False
        elif arg in _PATTERN_OPTIONS and name in _PATTERN_FIRST:
            skip = arg not in _PATTERN_FILE_OPTIONS  # a pattern file is read, so it stays an operand
            pattern_given = True
        elif arg.startswith(("--regexp=", "--file=", "--expression=")):
            pattern_given = True
            if arg.startswith("--file="):
                operands.append(arg)
        elif name in _SEARCHERS and arg in _EXCLUDE_GLOBS:
            skip = True
        elif name in _SEARCHERS and arg in _SELECT_GLOBS:
            glob_value = True
        elif name in _SEARCHERS and "=" in arg and arg.partition("=")[0] in _EXCLUDE_GLOBS | _SELECT_GLOBS:
            option, _, value = arg.partition("=")
            if option in _SELECT_GLOBS and not value.startswith("!"):
                selected.append(value)
        else:
            operands.append(arg)
    if name in _COPIERS:
        files = [arg for arg in operands if not arg.startswith("-")]
        return files[:-1] if len(files) > 1 else files
    if name in _PATTERN_FIRST and not pattern_given:
        first = next((index for index, arg in enumerate(operands) if not arg.startswith("-")), None)
        if first is not None:
            operands.pop(first)
    return operands + selected


# Commands whose path operands they change, for outside-write. Options listed take a value.
_CHANGE_ALL = {"rm", "rmdir", "unlink", "shred", "touch", "mkdir", "truncate", "mv", "tee", "chmod", "chown", "chgrp"}
_CHANGE_DESTINATION = {"cp", "install", "ln", "rsync"}
_CHANGE_FIRST_IS_VALUE = {"chmod", "chown", "chgrp"}  # the mode or owner comes first
_CHANGE_VALUE_OPTIONS = {
    "truncate": {"-s", "--size", "-r", "--reference"}, "mkdir": {"-m", "--mode"}, "shred": {"-n", "--iterations",
    "-s", "--size"}, "touch": {"-r", "--reference", "-d", "--date", "-t"}, "cp": {"-S", "--suffix"},
    "mv": {"-S", "--suffix"}, "ln": {"-S", "--suffix"}, "install": {"-m", "--mode", "-o", "--owner", "-g", "--group",
    "-S", "--suffix"}, "rsync": {"-e", "--rsh", "--exclude", "--include", "--exclude-from", "--include-from",
    "--files-from", "--filter", "-f"}}
_GLOB_CHARS = re.compile(r"[*?\[]")
_VARIABLE = re.compile(r"\$(?:\{([A-Za-z_]\w*)\}|([A-Za-z_]\w*))")
_ASSIGNMENT = re.compile(r"(?:^|[\s;&|('\"])([A-Za-z_]\w*)=([\"']*\$\(\s*mktemp\b)?")
_MKTEMP_CALL = re.compile(r"^\$\(\s*mktemp(?:\s+-[dtuq]+)*\s*\)$")
_DECLARERS = {"export", "local", "readonly", "declare", "typeset"}
_FOR_LITERAL = re.compile(r"\bfor\s+([A-Za-z_]\w*)\s+in\s+([^;\n]*?)\s*(?:;|\n)\s*do\b")
_TEMP = "\x00temp"


def _bindings(command: str, commands: list[Simple]) -> dict[str, list[str]]:
    """Variables whose values the text fixes: NAME=$(mktemp ...) is a temporary path, and
    for NAME in literal words takes each word. A name set any other way anywhere is left unknown,
    and so is one whose NAME= only shows up as an argument (echo "t=$(mktemp)" sets nothing)."""
    other, temp = set(), set()
    for simple in commands:
        if simple.argv and _exe(simple.argv[0]) not in _DECLARERS:
            other.update(match.group(1) for arg in simple.argv[1:]
                         for match in [re.match(r"([A-Za-z_]\w*)=", arg)] if match)
    for match in _ASSIGNMENT.finditer(command):
        (temp if match.group(2) else other).add(match.group(1))
    loops: dict[str, list[str]] = {}
    for match in _FOR_LITERAL.finditer(command):
        try:
            words = shlex.split(match.group(2))
        except ValueError:
            words = ["$"]
        name = match.group(1)
        if name in loops or any("$" in word or "`" in word or _GLOB_CHARS.search(word) for word in words):
            other.add(name)
        else:
            loops[name] = words
    bound = {name: [_TEMP] for name in temp - other - set(loops)}
    bound.update({name: words for name, words in loops.items() if name not in other and name not in temp})
    return bound


_XARGS_VALUE_OPTIONS = {"-a", "--arg-file", "-d", "--delimiter", "-E", "-e", "-I", "-J", "-L", "-l", "-n",
                        "--max-args", "-P", "--max-procs", "-R", "-s", "--max-chars"}
_UNSEEN = "`input`"  # a path the command takes from its input; _resolvable reads it as unknown


def _xargs_unseen(args: list[str]) -> list[str]:
    """xargs adds the paths it reads to its command: a command that changes its path operands then
    changes paths the check cannot see. A copy with a fixed destination (-t DIR, or -I with the
    destination written out) changes only that destination, which the inner command shows."""
    index, replace = 0, None
    while index < len(args) and args[index].startswith("-") and args[index] != "--":
        option = args[index]
        if option in ("-I", "-J") and index + 1 < len(args):
            replace = args[index + 1]
        elif option.startswith("--replace") or option.startswith("-i"):
            replace = option.split("=", 1)[1] if "=" in option else (option[2:] or "{}")
        elif option.startswith(("-I", "-J")):
            replace = option[2:]
        index += 2 if option in _XARGS_VALUE_OPTIONS else 1
    inner = args[index + 1 if index < len(args) and args[index] == "--" else index:]
    if not inner:
        return []
    name = _exe(inner[0])
    if name in _CHANGE_DESTINATION:
        rest = inner[1:]
        fixed = any(arg in ("-t", "--target-directory") or arg.startswith("--target-directory=") for arg in rest) \
            or (replace is not None and rest and replace not in rest[-1])
        return [] if fixed else [_UNSEEN]
    if name in _CHANGE_ALL or (name in ("sed", "perl") and any(
            re.match(r"-[A-Za-z]*i", arg) or arg.startswith("--in-place") for arg in inner[1:])):
        return [_UNSEEN]
    return []


def _changed_paths(argv: tuple[str, ...]) -> list[str]:
    """The paths a file-changing command writes, removes or changes, by its operands."""
    if not argv:
        return []
    name, args = _exe(argv[0]), list(argv[1:])
    if name == "xargs":
        return _xargs_unseen(args)
    if name == "dd":
        return [arg[3:] for arg in args if arg.startswith("of=")]
    if name == "find":
        deletes = "-delete" in args or any(
            option in ("-exec", "-execdir", "-ok", "-okdir") and index + 1 < len(args)
            and _exe(args[index + 1]) in _WRITERS for index, option in enumerate(args))
        return _find_roots(args) if deletes else []
    in_place = name in ("sed", "perl") and any(
        re.match(r"-[A-Za-z]*i", arg) or arg.startswith("--in-place") for arg in args)
    if name not in _CHANGE_ALL and name not in _CHANGE_DESTINATION and not in_place:
        return []
    operands, target, skip, script_given, ended, suffix_next = [], None, None, False, False, False
    for arg in args:
        if in_place and name == "sed" and arg == "-i" and not ended and skip is None:
            suffix_next = True  # an empty word after a lone -i is a BSD backup suffix, never a script
            continue
        if arg != "":
            suffix_next = False
        if skip is not None:
            if skip in ("-t", "--target-directory"):
                target = arg
            skip = None
        elif suffix_next and arg == "":
            suffix_next = False
        elif ended or not arg.startswith("-") or arg == "-":
            operands.append(arg)
        elif arg == "--":
            ended = True
        elif arg in ("-t", "--target-directory") and name in _CHANGE_DESTINATION | {"mv"}:
            skip = arg
        elif arg.startswith("--target-directory="):
            target = arg.split("=", 1)[1]
        elif in_place and arg in ("-e", "--expression", "-f", "--file"):
            skip, script_given = arg, True
        elif in_place and name == "perl" and re.fullmatch(r"-[A-Za-z]*e", arg):
            skip, script_given = arg, True  # -pie 'code': the next word is the program
        elif arg in _CHANGE_VALUE_OPTIONS.get(name, ()) and not in_place:
            skip = arg
    if in_place:
        return operands if script_given else operands[1:]
    if name in _CHANGE_FIRST_IS_VALUE and not any(arg.startswith("--reference") for arg in args):
        operands = operands[1:]
    if name in _CHANGE_DESTINATION:
        if target is not None:
            return [target]
        if name == "install" and ("-d" in args or "--directory" in args):
            return operands
        operands = [operand for operand in operands if not re.match(r"^[^/]*[^/\\]:", operand)] if name == "rsync" \
            else operands  # host:path is a remote destination
        return operands[-1:] if len(operands) > 1 else []
    if name == "mv" and target is not None:
        return [*operands, target]
    return operands


def _resolvable(target: str, cwd: str | None, bound: dict[str, list[str]] | None = None) -> list[str] | None:
    """The paths target can name, with ~, $HOME, $TMPDIR, $PWD and the variables the text fixes
    (see _bindings) resolved and a glob cut to the folder it starts in; None when a variable stays unknown."""
    temp = os.environ.get("TMPDIR") or tempfile.gettempdir()
    fixed = {"HOME": [os.path.expanduser("~")], "TMPDIR": [temp], **({"PWD": [cwd]} if cwd else {})}
    fixed.update({name: [temp if value == _TEMP else value for value in values]
                  for name, values in (bound or {}).items() if name not in fixed})
    expansions = [temp if _MKTEMP_CALL.match(target) else target]
    while any(_VARIABLE.search(text) for text in expansions):
        if len(expansions) > 64:
            return None
        grown = []
        for text in expansions:
            match = _VARIABLE.search(text)
            if not match:
                grown.append(text)
                continue
            values = fixed.get(match.group(1) or match.group(2))
            if values is None:
                return None
            grown.extend(text[:match.start()] + value + text[match.end():] for value in values)
        expansions = grown
    resolved = []
    for text in expansions:
        if "$" in text or "`" in text:
            return None
        glob = _GLOB_CHARS.search(text)
        if glob:
            cut = text[:glob.start()]
            text = (cut if cut.endswith(("/", "\\")) else os.path.dirname(cut)) or "."
        resolved.append(text)
    return resolved


_UNKNOWN_DIR = "\x00unknown-folder"  # after a cd the check cannot follow


def _after_cd(simple: Simple, here: str | None, bound: dict[str, list[str]] | None) -> str | None:
    """The working folder after simple runs: cd and pushd move it, popd and cd - go somewhere this
    check does not track. The move counts for the rest of the text, also past a subshell's end,
    which only makes the check stricter."""
    if not simple.argv or _exe(simple.argv[0]) not in ("cd", "pushd", "popd", "chdir"):
        return here
    if _exe(simple.argv[0]) == "popd":
        return _UNKNOWN_DIR
    args = [arg for arg in simple.argv[1:] if arg not in ("-L", "-P", "-e", "-@", "--")]
    target = args[0] if args else "~"
    if target == "-" or target.startswith(("+", "-")):
        return _UNKNOWN_DIR
    base = None if here == _UNKNOWN_DIR else here
    resolved = _resolvable(target, base, bound)
    if not resolved or len(resolved) != 1:
        return _UNKNOWN_DIR
    path = os.path.expanduser(resolved[0])
    if not os.path.isabs(path):
        if base is None:
            return _UNKNOWN_DIR
        path = os.path.join(base, path)
    return os.path.normpath(path)


def _outside_shell(policy: dict[str, Any], simple: Simple, cwd: str | None,
                   bound: dict[str, list[str]] | None = None) -> list[str]:
    if cwd == _UNKNOWN_DIR:
        # After a cd this check cannot follow, a relative path could point anywhere.
        relative = [target for target in (*simple.writes, *_changed_paths(simple.argv))
                    if target and target.casefold() not in _DEVICES and not target.startswith("/dev/fd/")
                    and not os.path.isabs(os.path.expanduser(target))]
        if relative:
            return [f"{_exe(simple.argv[0]) if simple.argv else 'a redirection'} changes a path this check "
                    "cannot resolve"]
        cwd = None
    for target in simple.writes:
        if not target or target.casefold() in _DEVICES or target.startswith("/dev/fd/"):
            continue
        # A redirection to a variable the check cannot resolve stays allowed, as before this rule
        # covered file-changing commands.
        for resolved in (_resolvable(target, cwd, bound) or []) if "$" in target else [target]:
            if (os.path.isabs(os.path.expanduser(resolved)) or cwd) and \
                    _outside_roots(resolved, cwd, policy["allow_roots"]):
                return ["it writes outside the allowed folders"]
    for target in _changed_paths(simple.argv):
        if not target or target.casefold() in _DEVICES or target.startswith("/dev/fd/"):
            continue
        resolved = _resolvable(target, cwd, bound)
        if resolved is None:
            return [f"{_exe(simple.argv[0])} changes a path this check cannot resolve"]
        for path in resolved:
            if (os.path.isabs(os.path.expanduser(path)) or cwd) and _outside_roots(path, cwd, policy["allow_roots"]):
                return [f"{_exe(simple.argv[0])} changes files outside the allowed folders"]
    return []


# --- patches ------------------------------------------------------------------------------------------
# A patch names the files it changes: Codex's own format (apply_patch) and diffs (patch, git apply).

_CODEX_PATCHERS = {"apply_patch", "applypatch"}
_CODEX_PATCH_FLAG = "--codex-run-as-apply-patch"
_PATCH_HEADER = re.compile(r"(?i)\*\*\*\s*(?:(Add|Delete|Update)\s+File|Move\s+(to|File))\s*: ?(.*)")
_PATCH_FRAME = re.compile(r"(?i)\*\*\*\s*(?:Begin Patch|End Patch|End of File|Environment ID:.*)")
_BODY_MARKED = re.compile(re.escape(_BODY_MARK) + r"(\d+)")
_HUNK = re.compile(r"@@ -\d+(?:,(\d+))? \+\d+(?:,(\d+))? @@")
_DIFF_NAME = re.compile(r"(?:---|\+\+\+|\*\*\*|Index:) (.*)")
_DIFF_MOVE = re.compile(r"(?:rename|copy) (?:from|to) (.*)")
_MAX_PATCHED = 10_000  # paths judged for all patches of one call; a single patch may have more
_GIT_APPLY_LONG = ("--3way", "--allow-empty", "--allow-overlap", "--apply", "--build-fake-ancestor", "--cached",
                   "--check", "--directory", "--exclude", "--ignore-space-change", "--ignore-whitespace",
                   "--include", "--index", "--intent-to-add", "--numstat", "--reject", "--reverse", "--stat",
                   "--summary", "--unsafe-paths", "--whitespace")
_LONG_VALUES = {"--strip", "--directory", "--output", "--input", "--exclude", "--include", "--build-fake-ancestor",
                "--fuzz", "--ifdef", "--reject-file", "--prefix", "--suffix", "--version-control"}
_PATCH_LONG = {"--strip": "p", "--directory": "d", "--output": "o", "--input": "i"}


@functools.lru_cache(maxsize=1024)
def patch_paths(patch: str, assistant: bool = False) -> tuple[str, ...] | None:
    """Every file a patch in Codex's format names, or None when it has a *** line this check does not
    know. Codex trims a line before it reads a header, but in an update only its end: an indented line is
    context. With assistant, what OpenClaw and Hermes read counts too: "Move File: a -> b", an indented
    "Move to" right after an update header, and a name with and without the blanks around it."""
    paths, updating, fresh = [], False, False  # fresh: the line before was an update header
    for line in patch.split("\n"):
        if assistant:
            line = line.replace("\ufeff", " ")  # OpenClaw trims this mark like a blank
        text = line.rstrip() if updating else line.strip()
        header = _PATCH_HEADER.match(text)
        if assistant and fresh and not header:
            header = _PATCH_HEADER.match(line.strip())
            header = header if header and (header.group(2) or "").casefold() == "to" else None
        fresh = False
        if header:
            kind, move, path = header.groups()
            names = [path]
            if (move or "").casefold() == "file":
                names = [name.strip() for name in path.split("->")]
                if not assistant or len(names) != 2:
                    return None
                updating = False
            if not all(name.strip() for name in names):
                return None
            if kind:
                updating = fresh = kind.casefold() == "update"
            if assistant:  # Hermes trims the name; both tools expand a leading ~
                paths.extend(spelling for name in names for spelling in dict.fromkeys((name.strip(), name.rstrip())))
            else:  # a leading ~ or space is part of the name for Codex
                paths.append("./" + path if path[0] == "~" or path[0].isspace() else path)
        elif text.startswith("***") and not _PATCH_FRAME.fullmatch(text):
            return None
    return tuple(paths)


@functools.lru_cache(maxsize=1024)
def _diff_names(text: str, git: bool) -> tuple[tuple[str, int], ...]:
    """The names in a diff's headers, each with how many folders -p takes off less there: git writes
    rename and copy names without the a/ or b/. The lines of a hunk are content, not headers. A hunk
    counts only right after a file header or another hunk, where the tools read one; for git, a header
    is a --- and a +++ line, and nothing stands in front of it."""
    before, expected = "", False  # the line before, and whether a hunk can start here
    names: list[tuple[str, int]] = []
    old = new = indent = 0  # lines left in the hunk, and the blanks patch allows before every line
    for line in text.split("\n"):
        if old > 0 or new > 0:
            mark = line[indent:indent + 1]
            if mark in ("", " ", "-", "+", "\\", "\r"):
                old -= mark not in ("+", "\\")
                new -= mark not in ("-", "\\")
                continue
            old = new = 0
        bare = line.rstrip() if git else line.strip()
        hunk = _HUNK.match(bare) if expected else None
        expected = bool(hunk) or (bare.startswith("+++ ") and (not git or before.startswith("--- ")))
        before = bare
        if hunk:
            old, new = (int(count[:9]) if count else 1 for count in hunk.groups())
            indent = len(line) - len(line.lstrip())
        elif bare.startswith("diff --git "):
            names.extend((name, 0) for name in bare[11:].split())
        else:
            move = _DIFF_MOVE.match(bare)
            match = move or _DIFF_NAME.match(bare)
            if match:  # a time may follow the name, after a tab or a space
                whole = match.group(1).split("\t")[0].strip()
                names.extend((name, 1 if move else 0) for name in dict.fromkeys((whole, *whole.split()[:1])))
    return tuple(dict.fromkeys(
        (re.sub(r"\\([0-7]{3})", lambda code: chr(int(code.group(1), 8) % 256), name.strip('"')), less)
        for name, less in names if name and name != "/dev/null"))


@functools.lru_cache(maxsize=1024)
def _diff_files(text: str, strips: tuple[int, ...], git: bool) -> tuple[str, ...]:
    """The paths a diff names, with each number of folders in strips taken off. The last part stays,
    as patch does when the number is too high."""
    found: dict[str, None] = {}
    for name, less in _diff_names(text, git):
        parts = re.split(r"/+", name)
        found.update(dict.fromkeys("/".join(parts[min(max(strip - less, 0), len(parts) - 1):]) for strip in strips))
    return tuple(name for name in found if name)


def _patcher(argv: tuple[str, ...]) -> str:
    """codex, patch or git for a command that applies a patch, else an empty text."""
    if not argv:
        return ""
    name = _exe(argv[0])
    if name in _CODEX_PATCHERS or (name == "codex" and _CODEX_PATCH_FLAG in argv):
        return "codex"
    if name in ("patch", "gpatch"):
        return "patch"
    return "git" if name == "git" and (_git_call(argv) or ("", []))[0] in ("apply", "am") else ""


class _PatchTexts:
    """The texts a patch command may read: its arguments, the here-documents and here-strings of its
    pipeline, and what the same text put into the file or the variable it names."""

    def __init__(self, groups: list[Group], pipelines: dict[int, list[Group]], bodies: list[str]) -> None:
        self.groups, self.pipelines, self.bodies = groups, pipelines, bodies
        self.fed: dict[int, list[Group]] | None = None
        self.found: dict[int, tuple[str, ...]] = {}
        self.stored: dict[str, tuple[str, ...]] | None = None

    def of(self, pipeline: int) -> tuple[str, ...]:
        if pipeline not in self.found:
            if self.stored is None or self.fed is None:
                self.stored, self.fed = self._stored(), self._fed()
            members = [*self.pipelines[pipeline], *self.fed.get(pipeline, ())]
            texts = list(self._texts(members))
            tokens = [token for group in members for token in (*group.words, *group.reads, *group.here_strings)]
            names = dict.fromkeys(name for token in tokens for name in self._names(token))
            texts.extend(text for name in names for text in self.stored.get(name, ()))
            self.found[pipeline] = tuple(dict.fromkeys(texts))
        return self.found[pipeline]

    def _texts(self, members: list[Group]) -> list[str]:
        words = [word for group in members for word in (*group.words, *group.here_strings)]
        marked = [int(mark) for word in words for mark in _BODY_MARKED.findall(word)]
        indexes = dict.fromkeys([*(index for group in members for index in group.bodies), *marked])
        # printf '%s\\n' LINE LINE, and a patch in one line with \\n for each line end
        lines = [word.replace("\\n", "\n") if "\n" not in word else word for word in words]
        return [*(self.bodies[index] for index in indexes if index < len(self.bodies)), "\n".join(lines)]

    def _fed(self) -> dict[int, list[Group]]:
        """The redirections after a ( ), { }, if or loop, for each pipeline inside it: (git apply) <<EOF."""
        fed: dict[int, list[Group]] = {}
        for position, group in enumerate(self.groups):
            closes = group.words[:1] and group.words[0] in _CLOSERS
            if not (group.bodies or group.here_strings or group.reads) or (group.words and not closes):
                continue
            depth = 1
            for index in range(position - 1, max(position - 200, -1), -1):
                inside = self.groups[index]
                if closes:
                    leading = list(itertools.takewhile(lambda word: word in _RESERVED | _OPENERS, inside.words))
                    depth += sum(word in _CLOSERS for word in leading) - sum(word in _OPENERS for word in leading)
                elif len(inside.scope) <= len(group.scope):
                    break
                fed.setdefault(inside.pipeline, []).append(group)
                if depth <= 0:
                    break
        return fed

    def _stored(self) -> dict[str, tuple[str, ...]]:
        """What this text writes to a file (by its last name) or sets as a variable (by $NAME)."""
        stored: dict[str, list[str]] = {}
        for members in self.pipelines.values():
            files = [name for group in members for name in group.writes]
            files += [word for group in members if "tee" in group.words[:1] for word in group.words[1:]]
            if files:
                texts = self._texts(members)
                for name in files:
                    stored.setdefault(_exe(name), []).extend(texts)
            for group in members:
                for word in group.words:
                    match = re.match(r"([A-Za-z_]\w*)=(.*)", word, re.DOTALL)
                    if match:
                        stored.setdefault("$" + match.group(1), []).extend(
                            self._texts([Group([match.group(2)], [], [], [], [], 0)]))
                    elif group.words[0] not in _DECLARERS:
                        break
        return {name: tuple(texts) for name, texts in stored.items()}

    @staticmethod
    def _names(token: str) -> list[str]:
        names = ["$" + match.group(1) for match in _NAMED.finditer(token)] if "$" in token else []
        return names if len(token) > 4096 else [*names, *(_exe(name) for name in _value_candidates(token))]


@functools.lru_cache(maxsize=1024)
def _patched_files(argv: tuple[str, ...], texts: tuple[str, ...]) -> tuple[str, tuple[str, ...]] | None:
    """(a folder or file as the shell command spells it, the names in it) for the files a patch command
    changes, or None for a patch this check cannot read. No names: that file itself, or nothing."""
    kind, nothing = _patcher(argv), ("", ())
    if kind == "codex":
        names: list[str] = []
        for text in texts:
            paths = patch_paths(text)
            if paths is None and re.search(r"(?i)\*\*\*\s*Begin Patch", text):
                return None
            names.extend(paths or ())
        return "", tuple(dict.fromkeys(names))
    values, operands, longs = {}, [], set()
    folder, args = "", list(argv[1:])
    if kind == "git":
        while args and args[0].startswith("-"):
            if args[0] == "-C" and len(args) > 1:
                folder = os.path.join(folder, args[1])
            del args[:2 if args[0] in _GIT_VALUE_OPTIONS else 1]
        args = args[1:]
    takes = "pdioBDFVYgrxz" if kind == "patch" else "pC"  # the short options with a value
    index = 0
    while index < len(args):
        arg = args[index]
        index += 1
        if arg.startswith("--"):
            option, equals, value = arg.partition("=")
            known = _GIT_APPLY_LONG if kind == "git" else ("--dry-run", *sorted(_LONG_VALUES))
            whole = [name for name in known if name.startswith(option)]  # both take a shortened option
            option = whole[0] if len(whole) == 1 else option
            longs.add(option)
            if option in _LONG_VALUES:
                if not equals and index < len(args):
                    value, index = args[index], index + 1
                if option in _PATCH_LONG:
                    values[_PATCH_LONG[option]] = value
        elif arg.startswith("-") and len(arg) > 1:
            place = next((at for at, char in enumerate(arg) if at and char in takes), None)
            if place is not None:
                value = arg[place + 1:]
                if not value and index < len(args):
                    value, index = args[index], index + 1
                values[arg[place]] = value
        else:
            operands.append(arg)
    if longs & ({"--dry-run"} if kind == "patch" else {"--check", "--cached", "--stat", "--numstat", "--summary"}) and (
            kind == "patch" or not any(option == "--apply" or option.startswith("--no-") for option in longs)):
        return nothing  # these change no file, unless --apply or a --no- option takes that back
    folder = os.path.join(folder, values.get("d", ""))
    if kind == "patch" and (values.get("o") or operands):
        return os.path.join(folder, values.get("o") or operands[0]), ()
    # Without -p, git takes off one folder or none, and patch may take off any number.
    strips = (1, 0) if kind == "git" else tuple(range(20))
    if re.fullmatch(r"[0-9]{1,4}", values.get("p", "")):
        strips = (int(values["p"]),)
    return folder, tuple(dict.fromkeys(name for text in texts for name in _diff_files(text, strips, kind == "git")))


def _patch_hits(policy: dict[str, Any], simple: Simple, here: str | None, cwd: str | None,
                bound: dict[str, list[str]], judged: dict[Any, int]) -> list[tuple[str, str, str]]:
    """What the files a patch command names are to guard-integrity, from cwd, and to outside-write,
    from the folder a cd before it leads to."""
    changed = _patched_files(simple.argv, simple.patch)
    if changed is None:
        return [(INTEGRITY, "deny", "it applies a patch with a line this check cannot read")]
    folder, names = changed
    folder = os.path.join(simple.chdir, folder)
    if (folder, names, here) in judged:
        return []
    judged[folder, names, here] = len(names)
    if len(judged) > 1 and sum(judged.values()) > _MAX_PATCHED:
        return [(INTEGRITY, "deny", "it applies patches in too many places to check")]
    files = [os.path.join(folder, name) for name in names] if names else [folder] if folder else []
    for file in files:
        label = _protected_label(file, cwd, policy)
        if label:
            return [(INTEGRITY, "deny", f"its patch changes {label}")]
    level = policy["rules"]["outside-write"]
    if level == "off" or not files:
        return []
    folders = _resolvable(folder, None if here == _UNKNOWN_DIR else here, bound) if folder else [""]
    if folders is None:  # git -C "$REPO" apply: in a folder nobody named, only a full path counts
        folders, here = [""], _UNKNOWN_DIR
    for path in (os.path.join(start, name) for start in folders for name in (names or [""])):
        if path.casefold() in _DEVICES:
            continue
        # Windows does not call /etc/x absolute: it lies on the drive of the current folder.
        base = None if here == _UNKNOWN_DIR or os.path.isabs(os.path.expanduser(path)) else here
        full = os.path.isabs(os.path.expanduser(path)) or path.startswith(("/", os.sep))
        if (full or base) and _outside_roots(path, base, policy["allow_roots"]):
            return [("outside-write", level, "its patch changes files outside the allowed folders")]
    return []


# --- following cd and variables ---------------------------------------------------------------------
# The checks above read each path as written, from the folder the call starts in. The ones here add
# what the same text says about paths: a cd, a subshell, a variable it sets. They only ever add a
# deny, and only for a path the text itself names. What stays unknown is allowed.

_UNKNOWN_NAME = "agentsmith-unknown"
_UNKNOWN = f"/{_UNKNOWN_NAME}" * 8  # a folder the text does not name; deep, so that .. stays inside it
_MAX_STEPS = 3000  # paths and texts looked at for one call; past it, only the checks above count
_MAX_TEXT = 100_000  # characters; a longer text is not followed, since splitting it again costs too much
_GUARD_ONLY = {"guard-policy.json", "guard-events.jsonl", "settings.local.json"}
# For a command from an assistant: its configuration, and the folder that holds the guard's plugin.
_ASSISTANT_ONLY, _ASSISTANT_FOLDERS = {"openclaw.json"}, {".openclaw", ".hermes", ASSISTANT_PLUGIN}
# The same, by the last two parts of a longer path. The plugins folder counts only when it is removed.
_ASSISTANT_PATHS = {(".openclaw", "openclaw.json"), (".openclaw", ".env"), (".hermes", "config.yaml"), (".hermes", ".env"),
                    (".hermes", "active_profile")}
_COPY_LAST = {"copy", "copy-item", "cpi", "xcopy", "robocopy"}
_REMOVERS = {"rm", "rmdir", "unlink", "shred", "srm", "trash", "remove-item", "ri", "del", "erase", "rd",
             "move-item", "mi", "move", "rename-item", "rni", "ren", "rename"}
_NOT_CONTENT = {"chmod", "chown", "chgrp", "touch"}  # a glob here changes no file's content
_SENDERS = {"curl", "wget", "nc", "ncat"}  # their operands are addresses and data; @FILE is a file
# In program text: a quoted file name, and the calls around it that change that file.
_PROGRAM_FILE = re.compile(r"""(?i)(['"])([^'"\n]{0,300}\.(?:jsonl?|toml|py|conf))\1""")
_PROGRAM_PATH = re.compile(r"""(['"])([^'"\n]{1,300})\1""")  # for an assistant, whose folder is protected too
_CHANGED_AFTER = re.compile(r"""(?i)\s*,\s*(?:mode\s*=\s*)?['"][wax]|"""
                            r"""\s*\)\s*\.(?:write|unlink|rename|replace|open\(\s*['"][wax])""")
_CHANGED_BEFORE = re.compile(r"(?i)(?:"
                             r"(?:write|unlink|remove|rename|truncate|move|rm)\w*\(\s*[^()]*|copy\w*\([^()]*,\s*)$")
_KEY_NAME = re.compile(r"(?i)\.(?:pem|key)$|id_(?:rsa|dsa|ecdsa|ed25519)")
_NAMED = re.compile(r"\$\{?([A-Za-z_]\w*|\d)")


class _TooMuch(Exception):
    """The text needs more steps than one call may cost."""


class _Shell:
    """The state one shell is in while the text runs: its folder (several when a loop variable names
    it), the folder before that, the pushd stack, and the variables the text has set."""

    def __init__(self, folders: list[str]) -> None:
        self.folders, self.previous = folders, [_UNKNOWN]
        self.stack: list[list[str]] = []
        self.values: dict[str, list[str]] = {}

    def fork(self) -> "_Shell":
        copy = _Shell(self.folders)
        copy.previous, copy.stack, copy.values = self.previous, list(self.stack), dict(self.values)
        return copy


class _Follower:
    def __init__(self, policy: dict[str, Any], cwd: str | None, assistant: bool = False) -> None:
        self.policy, self.cwd, self.steps = policy, os.path.normpath(cwd) if cwd else "", 0
        self.assistant = assistant
        self.names = sorted({"settings.json", "settings.local.json", "config.json", *_CODEX_HOOK_FILES,
                             *(re.split(r"[\\/]", path)[-1] for path in policy["protected_paths"])})

    def spend(self, count: int) -> None:
        self.steps += count
        if self.steps > _MAX_STEPS:
            raise _TooMuch

    def hits(self, commands: list[Simple]) -> list[tuple[str, str, str]]:
        level, found = self.policy["rules"]["secret-exposure"], []
        shells = {(): _Shell([self.cwd])}
        for simple in sorted(commands, key=lambda item: item.order):
            shells = {scope: shell for scope, shell in shells.items() if simple.scope[:len(scope)] == scope}
            if simple.scope not in shells:
                parent = shells[max(shells, key=len)]
                self.spend(1 + len(parent.values) // 50)
                shells[simple.scope] = parent.fork()
            shell = shells[simple.scope]
            label = self.changed(simple, shell)
            if label:
                found.append((INTEGRITY, "deny", label))
            label = self.read(simple, shell) if level != "off" else None
            if label:
                found.append(("secret-exposure", level, label))
            self.move(simple, shell)
        return found

    # What a text can stand for.

    def spell(self, text: str, shell: _Shell) -> list[str]:
        """text with its variables and $(pwd) written out; what the text does not say is _UNKNOWN."""
        self.spend(1 + len(text) // 200)
        if "$" not in text and "`" not in text:
            return [text]
        outs, i = [""], 0
        while i < len(text):
            char, end = text[i], i + 1
            values: list[str] | None = [char]
            if char == "`":
                end = text.find("`", i + 1) + 1 or len(text)
                values = self.output(text[i + 1:end - 1], shell)
            elif text.startswith("$(", i):
                end = _closing(text, i + 2)
                values = self.output(text[i + 2:end - 1], shell)
            elif char == "$":
                end, values = self.variable(text, i, shell)
            else:
                while end < len(text) and text[end] not in "$`":
                    end += 1
                values = [text[i:end]]
            if not values:  # unknown, or a loop over no words
                outs = [out + (_UNKNOWN_NAME if out else _UNKNOWN) for out in outs]
            else:
                count, longest = len(outs) * len(values), max(map(len, outs)) + max(map(len, values))
                self.spend(count - 1 + count * longest // 200)  # before the texts are built: A="$A$A" doubles
                outs = [out + value for out in outs for value in values]
            i = end
        return list(dict.fromkeys(outs))

    def output(self, command: str, shell: _Shell) -> list[str] | None:
        return self.here(shell) if command.split() in (["pwd"], ["pwd", "-P"], ["pwd", "-L"]) else None

    def here(self, shell: _Shell) -> list[str]:
        return [folder or _UNKNOWN for folder in shell.folders]

    def variable(self, text: str, start: int, shell: _Shell) -> tuple[int, list[str] | None]:
        """The end of the $NAME or ${...} at start, and its values, or None for an unknown one."""
        named = _NAMED.match(text, start)
        if not text.startswith("${", start):
            end = named.end() if named else min(start + 2, len(text))
            return end, self.known(named.group(1), shell) if named else None
        depth, end = 1, start + 2
        while end < len(text) and depth:
            depth += {"{": 1, "}": -1}.get(text[end], 0)
            end += 1
        rest = text[named.end():end - 1] if named else "?"
        values = self.known(named.group(1), shell) if named else None
        if not rest:
            return end, values
        default = re.match(r":?[-=]", rest)  # ${NAME:-default}
        if not default:
            return end, None
        return end, values if values is not None else self.spell(rest[default.end():], shell)

    def known(self, name: str, shell: _Shell) -> list[str] | None:
        if name in shell.values:
            return shell.values[name]
        return {"HOME": [os.path.expanduser("~")], "PWD": self.here(shell)}.get(name)

    def paths(self, text: str, shell: _Shell) -> list[tuple[str, bool]]:
        """The full paths text can name here, each with whether the checks above did not see it."""
        found = []
        for spelled in self.spell(text, shell):
            if "://" in spelled or not spelled:
                continue
            path = os.path.expanduser(spelled.replace("\\", "/"))
            for folder in [""] if os.path.isabs(path) else shell.folders:
                full = os.path.normpath(os.path.join(folder, path))
                if len(full) > 4096:
                    raise _TooMuch  # longer than a path can be
                self.spend(1 + len(full) // 60)
                found.append((full, spelled != text or (not os.path.isabs(path) and folder != self.cwd)))
        return found

    # What one command changes and reads.

    def changed(self, simple: Simple, shell: _Shell) -> str | None:
        """What guard-integrity protects among the files simple changes, or None."""
        place = self.elsewhere(simple.chdir, shell) if simple.chdir else shell
        for target in simple.writes:
            label = self.changed_label(target, shell, False, False)
            if label:
                return f"it writes to {label}"
        argv = simple.argv
        folder, names = _patched_files(argv, simple.patch) or ("", ()) if _patcher(argv) else ("", ())
        for name in names or ([""] if folder else []):
            label = self.changed_label(os.path.join(folder, name) if name else folder, place, False, False, new=True)
            if label:
                return f"its patch changes {label}"
        if argv and _exe(argv[0]) == "git":
            index = 1
            while index + 1 < len(argv) and argv[index].startswith("-"):
                if argv[index] == "-C":
                    place = self.elsewhere(argv[index + 1], place)
                index += 2 if argv[index] in _GIT_VALUE_OPTIONS else 1
        if argv and _exe(argv[0]) == "find" and _find_plan(argv, self.assistant).acts:
            home = os.path.expanduser("~")
            for root in _find_roots(argv[1:]):
                for path, _ in self.paths(root, place):
                    self.spend(20)
                    label = _find_label(argv, root, _parts(path), self.cwd, home, self.policy, self.assistant)
                    if label:
                        return f"its find changes {label}"
        for target, removes, glob in _file_changes(argv):
            label = self.changed_label(target, place, removes, glob)
            if label:
                return f"it writes to {label}"
        if place.folders == [self.cwd]:
            return None
        program = _interpreter_program(argv)
        for text in (*simple.code, *(program[1] if program else [])):
            for match in (_PROGRAM_PATH if self.assistant else _PROGRAM_FILE).finditer(text):
                if (_CHANGED_AFTER.match(text, match.end())
                        or _CHANGED_BEFORE.search(text[max(0, match.start() - 80):match.start()])):
                    label = self.changed_label(match.group(2), place, False, False, bare=False)
                    if label:
                        return f"its program text changes {label}"
        return None

    def changed_label(self, target: str, shell: _Shell, removes: bool, glob: bool, bare: bool = True,
                      new: bool = False) -> str | None:
        """The protected file target names, or None. With new, the checks above did not see target."""
        if not target or target == _UNSEEN or target.casefold() in _DEVICES:
            return None
        for path, moved in self.paths(target, shell):
            parts = _parts(path)
            if not parts:
                continue
            items = [path] if moved or new else []
            if glob and _GLOB_CHARS.search(parts[-1]):  # a pattern changes each protected file it matches
                items = [os.path.join(os.path.dirname(path), name) for name in self.names
                         if fnmatch.fnmatchcase(name.casefold(), parts[-1])]
            label = self.unnamed(path, removes) if bare and moved else None
            if label:
                return label
            if _in_unknown_folder(path):  # only the guard's own names count
                continue
            if parts[-1] in _HOOK_FOLDERS and not removes:
                continue  # putting a file into the folder; the file's own path is checked instead
            for item in items:
                self.spend(1 + len(item) // 60)
                label = _protected_label(item, None, self.policy)
                if label:
                    return label
        return None

    def unnamed(self, path: str, removes: bool) -> str | None:
        """What a name says about a path in a folder the text does not name, or None."""
        parts = _parts(path) or [""]
        name, end = parts[-1], tuple(parts[-2:])
        if _in_unknown_folder(path) and (name in _GUARD_ONLY or (
                self.assistant and (name in _ASSISTANT_ONLY or (removes and name in _ASSISTANT_FOLDERS)))):
            return f"{name}, in a folder this check cannot name"
        if self.assistant and _below_unknown_folder(path) and (
                end in _ASSISTANT_PATHS or (removes and end == (".hermes", "plugins"))):
            return f"{'/'.join(end)}, in a folder this check cannot name"
        return None

    def read(self, simple: Simple, shell: _Shell) -> str | None:
        """The secret file simple reads, or None."""
        place = self.elsewhere(simple.chdir, shell) if simple.chdir else shell
        name = _exe(simple.argv[0]) if simple.argv else ""
        for source in simple.reads:
            label = self.secret(source, shell)
            if label:
                return f"it reads {label}"
        if name == "find":
            for root in _find_roots(simple.argv[1:]):
                for path, _ in self.paths(root, place):
                    self.spend(20)
                    label = _find_reads(simple.argv, root, _parts(path), os.path.expanduser("~"), self.policy["secret_paths"])
                    if label:
                        return f"its find reads {label}"
        if name not in _READERS or (name == "." and any(arg.startswith("-") for arg in simple.argv)):
            return None  # find . -name x: the . is a folder, not the command that reads a script
        for arg in _read_operands(name, simple.argv[1:]):
            if name in _SENDERS:
                candidates = [arg.split("@", 1)[1]] if arg.startswith("@") or "=@" in arg else []
            else:
                candidates = _value_candidates(arg)
            for candidate in candidates:
                # After a pipe an operand is rarely a file: ls | cut -d ' ' -f 1
                named = any(match.group(1) in shell.values for match in _NAMED.finditer(candidate))
                if candidate.startswith(("-", "+")) or candidate.isdigit() or (simple.piped and not named):
                    continue
                label = self.secret(candidate, place)
                if label:
                    return f"{name} reads {label}"
        return None

    def secret(self, source: str, shell: _Shell) -> str | None:
        for path, moved in self.paths(source, shell):
            label = _secret_label(path, None, self.policy["secret_paths"]) if moved else None
            if path.endswith(".pub"):
                continue  # a public key
            if label and (".ssh" in _parts(path) or "private key" not in label or _KEY_NAME.search(path)):
                return label  # api_key and id_token in a variable are names far more often than files
        return None

    # What one command does to the shell.

    def elsewhere(self, target: str, shell: _Shell) -> _Shell:
        """shell as it is after cd target."""
        moved = shell.fork()
        moved.folders = list(dict.fromkeys(path for path, _ in self.paths(target, shell))) or [_UNKNOWN]
        if any(_GLOB_CHARS.search(folder) for folder in moved.folders):
            moved.folders = [re.sub(r"[^\\/]*[*?\[][^\\/]*", _UNKNOWN_NAME, folder) for folder in moved.folders]
        return moved

    def move(self, simple: Simple, shell: _Shell) -> None:
        argv = list(simple.argv)
        while len(argv) > 1 and argv[0] in ("command", "builtin"):
            argv.pop(0)
        name = _exe(argv[0]) if argv else ""
        if name == "for" and argv[2:3] == ["in"]:
            shell.values[argv[1]] = [value for word in argv[3:] for value in self.spell(word, shell)]
        for word in (*simple.sets, *(argv[1:] if name in _DECLARERS else ())):
            match = re.match(r"([A-Za-z_]\w*)(\+?)=", word)
            if match:
                shell.values[match.group(1)] = [_UNKNOWN] if match.group(2) else self.spell(word[match.end():], shell)
        if name in ("popd", "pop-location"):
            shell.previous, shell.folders = shell.folders, shell.stack.pop() if shell.stack else [_UNKNOWN]
        if name not in ("cd", "chdir", "pushd", "sl", "set-location", "push-location"):
            return
        args = [arg for arg in argv[1:] if arg == "-" or not arg.startswith("-")]
        if len(args) > 1 and args[0].casefold() == "/d":
            args.pop(0)
        before, pushes = shell.folders, name.startswith("push")
        if pushes and not args:  # swaps the two top folders
            shell.folders = shell.stack.pop() if shell.stack else [_UNKNOWN]
        elif args[:1] in (["-"], ["~-"]):
            shell.folders = shell.previous
        elif args and args[0].startswith("+"):
            shell.folders = [_UNKNOWN]
        else:
            shell.folders = self.elsewhere(args[0] if args else "~", shell).folders
        if pushes:
            shell.stack.append(before)
        shell.previous = before


def _in_unknown_folder(path: str) -> bool:
    # Windows puts the current drive in front of the unknown folder.
    return set(_parts(os.path.splitdrive(path)[1])[:-1]) == {_UNKNOWN_NAME}


def _below_unknown_folder(path: str) -> bool:
    return _parts(os.path.splitdrive(path)[1])[:1] == [_UNKNOWN_NAME]


def _file_changes(argv: tuple[str, ...]) -> list[tuple[str, bool, bool]]:
    """The files a command changes, by its operands: (path, it removes or moves the path away, a
    pattern in the name counts). A copy changes its destination, or the same name inside it."""
    if not argv:
        return []
    name, args = _exe(argv[0]), list(argv[1:])
    git = _git_call(argv)
    if git:
        sub, args = git
        if sub not in ("rm", "mv", "checkout", "restore") or "--cached" in args or (
                sub == "restore" and {"--staged", "-S"} & set(args) and not {"--worktree", "-W"} & set(args)):
            return []  # changes the index, not the file
        operands = [arg for arg in args if not arg.startswith("-") and (sub in ("rm", "mv") or "." in arg)]
        return [(arg, sub in ("rm", "mv"), sub == "rm") for arg in operands]
    if name == "find" and "(" in args:
        return []  # _find_label reads the groups
    if name == "find":
        return [(os.path.join(root, args[index + 1]), True, True) for root in _changed_paths(argv)
                for index, arg in enumerate(args[:-1]) if arg in ("-name", "-iname")]
    operands = [arg for arg in args if not arg.startswith("-")]
    if name in _COPY_LAST:
        return [(arg, False, False) for arg in operands[-1:]]
    if name in _CHANGE_DESTINATION or name == "mv":
        changed = _changed_paths(argv)
        into = changed[-1:]
        sources = [arg for arg in operands if arg not in into]
        inside = [(os.path.join(folder, re.split(r"[\\/]", source)[-1]), False, False)
                  for folder in into for source in sources[:200]
                  if not source.endswith(("/", ".")) and "$" not in source]
        away = [(arg, True, True) for arg in changed[:-1]] if name == "mv" else []
        return [*away, *((arg, False, False) for arg in into), *inside]
    if name == "mkdir":
        return []
    changed = _changed_paths(argv)
    if not changed and (name in _WRITERS or (name == "ruby" and any(re.match(r"-[A-Za-z]*i", arg) for arg in args))):
        changed = operands
    return [(arg, name in _REMOVERS, name not in _NOT_CONTENT) for arg in changed]


def _followed_hits(policy: dict[str, Any], command: str, cwd: str | None,
                   assistant: bool = False) -> list[tuple[str, str, str]]:
    """What following the text adds. The backslash reading of _shell_hits starts from the first folder
    again. Text that does not parse, or that costs too much, adds nothing."""
    hits: list[tuple[str, str, str]] = []
    if len(command) > _MAX_TEXT:
        return hits
    for escapes in (True, False) if "\\" in command else (True,):
        try:
            hits.extend(_Follower(policy, cwd, assistant).hits(
                parse_shell(command, escapes=escapes, whole_words=escapes)))
        except (ShellParseError, RecursionError, _TooMuch):
            continue
    return hits


def _shell_hits(policy: dict[str, Any], command: str, cwd: str | None,
                assistant: bool = False) -> list[tuple[str, str, str]]:
    rules = policy["rules"]
    setting = [(INTEGRITY, "deny", "it would point the assistant at another folder or start it without its plugins")]
    names_setting = assistant and _ASSISTANT_SETTING.search(command)
    try:
        commands = parse_shell(command)
    except (ShellParseError, RecursionError):
        return setting if names_setting else _fallback_hits(policy, command, cwd, assistant)
    if names_setting and not _only_mentions_settings(command, commands):
        return setting
    if "\\" in command or "<#" in command or _CMD_COMMENT.search(command):
        # PowerShell and cmd read a backslash as a folder separator, not an escape, and have comments
        # of their own (<# #>, REM, ::). A text that only parses as POSIX shell keeps its POSIX reading.
        try:
            commands = [*commands, *parse_shell(command, escapes=False)]
        except (ShellParseError, RecursionError):
            pass
    hits: list[tuple[str, str, str]] = []
    if assistant and _starts_in_another_home(commands):
        hits.append((INTEGRITY, "deny", "it would start the assistant with another home folder, which may not have the guard"))
    bound = _bindings(command, commands)
    here = cwd  # where relative paths point; a cd moves it for the commands after it
    judged: dict[Any, int] = {}  # the patches looked at, each once for each folder
    for simple in commands:
        hits.extend(_integrity_shell(policy, simple, cwd, assistant))
        if _patcher(simple.argv):
            hits.extend(_patch_hits(policy, simple, here, cwd, bound, judged))
        escape = _escapes_guard(simple.argv) if assistant else None
        if escape:
            hits.append((INTEGRITY, "deny", escape))
        checks = (("destructive-git", lambda: _git_labels(simple.argv)),
                  ("secret-exposure", lambda: _secret_shell(simple, cwd, policy["secret_paths"])),
                  ("outside-write", lambda: _outside_shell(policy, simple, here, bound)))
        for rule_id, labels in checks:
            if rules[rule_id] != "off":
                hits.extend((rule_id, rules[rule_id], label) for label in labels())
        here = _after_cd(simple, here, bound)
    return [*hits, *_followed_hits(policy, command, cwd, assistant)]


def _fallback_hits(policy: dict[str, Any], command: str, cwd: str | None, assistant: bool = False) -> list[tuple[str, str, str]]:
    """Text that does not parse: deny when an enabled rule's trigger words appear, allow otherwise."""
    rules = policy["rules"]
    if _CONTINUED.search(command):  # the shell may join these lines, or not
        command += "\n" + _CONTINUED.sub("", command)
    words = [word for word in re.split(r"[\s;&|<>()'\"`]+", command) if word]
    names, listed = {_exe(word) for word in words}, policy["secret_paths"]
    hits: list[tuple[str, str, str]] = []
    if ("--without-guard" in words or _removes_guard(words) or _disables_assistant_plugin(words)
            or (assistant and any(_escapes_guard(words[index:]) or any(map(_HOME_SET.match, words[:index]))
                                  for index, word in enumerate(words) if _ASSISTANT.fullmatch(_exe(word))))
            or any(_protected_label(word, cwd, policy) for word in words)):
        hits.append((INTEGRITY, "deny", "it could not be parsed and names the guard's own files"))
    if (rules["destructive-git"] != "off" and names & {"git", "git-filter-repo"}
            and (set(words) & _GIT_TRIGGERS or any(word.startswith("+") for word in words))):
        hits.append(("destructive-git", rules["destructive-git"],
                     "it could not be parsed and contains destructive git words"))
    if rules["secret-exposure"] != "off" and ("printenv" in names or any(
            _secret_label_of(word) or (listed and _secret_label(word, cwd, listed)) for word in words)):
        hits.append(("secret-exposure", rules["secret-exposure"], "it could not be parsed and names a secret file"))
    if rules["outside-write"] != "off" and (">" in command or "tee" in names) and any(
            os.path.isabs(os.path.expanduser(word)) and word.casefold() not in _DEVICES
            and _outside_roots(word, cwd, policy["allow_roots"]) for word in words):
        hits.append(("outside-write", rules["outside-write"],
                     "it could not be parsed and writes outside the allowed folders"))
    return hits
