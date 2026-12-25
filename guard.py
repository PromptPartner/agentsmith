#!/usr/bin/env python3
"""Fail-closed hook adapters for the AgentSmith guard (standard library only).

    python3 guard.py <claude|codex|freehand> --policy PATH --policy-sha256 HEX [--log PATH]

Reads one native hook payload on stdin, turns it into guard_core events, decides, and answers the
way each runtime acts on:

- Claude Code PreToolUse: deny is exit 2 with the reason on stderr. Ask is exit 0 with
  hookSpecificOutput.permissionDecision "ask" on stdout; in bypassPermissions mode the prompt may be
  skipped, so there ask becomes deny. Allow is exit 0 with no output, so Claude's own permission
  rules still run: the guard never approves anything.
- Codex PreToolUse: deny is exit 2 with the reason on stderr. Codex does not support "ask" yet (it
  marks the hook failed and runs the tool), so ask becomes deny.
- FreeHand pre_bash: any non-zero exit blocks and stderr goes to the model; ask becomes deny.

Fail closed: every failure ends in exit 2 with a reason on stderr. That covers empty, non-JSON or
oversized stdin; a missing, unreadable, symlinked, oversized or altered policy (sha256 mismatch); an
unknown schema_version; an unknown payload shape; bad arguments; and any exception, including a
missing guard_core. Exit 2 blocks in all three runtimes. Claude Code treats any other non-zero exit
and a timeout as non-blocking, so nothing here may end another way: main() leaves through os._exit
after flushing, so a late flush error cannot turn the exit code into 120.

Event log: one JSON line per decision (time, adapter, kind, rule_id, action) appended to --log or
$AGENTSMITH_GUARD_LOG. Never the command text or a path. A log failure changes no decision.
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import hmac
import json
import os
import re
import shlex
import stat
import sys
from typing import Any, Callable

ADAPTERS = ("claude", "codex", "freehand")
ALLOW_EXIT = 0
DENY_EXIT = 2
MAX_STDIN_BYTES = 1024 * 1024
MAX_POLICY_BYTES = 256 * 1024
MAX_LOG_BYTES = 2 * 1024 * 1024
LOG_ENV = "AGENTSMITH_GUARD_LOG"
HERE = os.path.dirname(os.path.abspath(__file__))
FAILURE_STEP = ("Ask the person to repair the guard (`agentsmith install --with-guard`) or to remove it "
                "(`agentsmith install --without-guard`) from a terminal, with --global for a user-wide guard.")
CLAUDE_SHELL_TOOLS = ("Bash", "PowerShell")
# Codex reports shell and unified exec (exec_command) as "Bash" (developers.openai.com/codex/hooks,
# read 2026-12-10); the other names are older or internal spellings, checked as shell to be safe.
CODEX_SHELL_TOOLS = ("Bash", "shell", "local_shell", "exec_command", "unified_exec", "shell_command")


class GuardFailure(Exception):
    """A known reason to fail closed; the category is a fixed word, never input text."""

    def __init__(self, category: str) -> None:
        super().__init__(category)
        self.category = category


# --- payload parsers: native hook payload -> guard_core events ---------------------------------------

def _need(condition: Any) -> None:
    if not condition:
        raise GuardFailure("unknown-payload")


def _text(mapping: dict[str, Any], key: str) -> str:
    value = mapping.get(key)
    _need(isinstance(value, str))
    return value


def _cwd(payload: dict[str, Any]) -> str | None:
    cwd = payload.get("cwd")
    return cwd if isinstance(cwd, str) and os.path.isabs(cwd) else None


def _tool_call(payload: Any) -> tuple[str, dict[str, Any], str | None]:
    _need(isinstance(payload, dict))
    _need(payload.get("hook_event_name") in (None, "PreToolUse"))
    tool, tool_input = payload.get("tool_name"), payload.get("tool_input")
    _need(isinstance(tool, str) and tool and isinstance(tool_input, dict))
    return tool, tool_input, _cwd(payload)


def _mcp_event(tool: str, server_info: Any, cwd: str | None) -> dict[str, Any]:
    """mcp__<server>__<tool>; Claude's mcp_server.name settles server names that contain '__'."""
    rest = tool[len("mcp__"):]
    named = server_info.get("name") if isinstance(server_info, dict) else None
    if isinstance(named, str) and named and rest.startswith(named + "__"):
        server, function = named, rest[len(named) + 2:]
    else:
        server, _, function = rest.partition("__")
    _need(server and function)
    return {"kind": "mcp", "mcp_server": server, "mcp_tool": function, "cwd": cwd}


def _unknown_tool(tool_input: dict[str, Any], cwd: str | None) -> list[dict[str, Any]]:
    """A tool this adapter does not know. One that carries a command is checked as shell, so a
    renamed shell tool does not slip past; anything else is "other", which no rule set covers."""
    command = tool_input.get("command")
    if isinstance(command, list) and command and all(isinstance(part, str) for part in command):
        command = shlex.join(command)
    if isinstance(command, str):
        return [{"kind": "shell", "command": command, "cwd": cwd}]
    return [{"kind": "other", "cwd": cwd}]


def parse_claude(payload: Any) -> list[dict[str, Any]]:
    """Claude Code PreToolUse (code.claude.com/docs/en/hooks, read 2026-12-10)."""
    tool, tool_input, cwd = _tool_call(payload)
    if tool in CLAUDE_SHELL_TOOLS:
        return [{"kind": "shell", "command": _text(tool_input, "command"), "cwd": cwd}]
    if tool in ("Edit", "MultiEdit", "Write"):
        return [{"kind": "write" if tool == "Write" else "edit", "path": _text(tool_input, "file_path"), "cwd": cwd}]
    if tool == "NotebookEdit":
        return [{"kind": "edit", "path": _text(tool_input, "notebook_path"), "cwd": cwd}]
    if tool == "Read":
        return [{"kind": "read", "path": _text(tool_input, "file_path"), "cwd": cwd}]
    if tool == "NotebookRead":
        return [{"kind": "read", "path": _text(tool_input, "notebook_path"), "cwd": cwd}]
    if tool == "Grep":
        folder, glob = tool_input.get("path"), tool_input.get("glob")
        folder = folder if isinstance(folder, str) else ""
        # A glob names the files it reads: "*.ts {.env,a.md}"; one that starts with ! leaves them out.
        names = [name for part in (glob.split() if isinstance(glob, str) else []) if not part.startswith("!")
                 for name in re.split(r"[,{}]+", part) if name and not name.startswith("!")]
        paths = [folder, *(os.path.join(folder, name) for name in names)]
        return [{"kind": "read", "path": path, "cwd": cwd} for path in paths if path] or [{"kind": "other", "cwd": cwd}]
    if tool in ("Artifact", "Projects"):  # they upload local files; Artifact read_asset saves into out_dir
        several = tool_input.get("file_paths")
        paths = [tool_input.get("file_path"), tool_input.get("local_path"),
                 *(several if isinstance(several, list) else [])]
        events = [{"kind": "read", "path": path, "cwd": cwd} for path in paths if isinstance(path, str)]
        if isinstance(tool_input.get("out_dir"), str) and tool_input["out_dir"]:
            events.append({"kind": "write", "path": tool_input["out_dir"], "cwd": cwd})
        return events or [{"kind": "other", "cwd": cwd}]
    if tool.startswith("mcp__"):
        return [_mcp_event(tool, payload.get("mcp_server"), cwd)]
    return _unknown_tool(tool_input, cwd)


def _patch_paths(patch: str) -> list[str]:
    """Every file a patch names. A patch that names none, or has a "***" line this check does not know,
    is refused: Codex may read a file name there that this check would miss."""
    import guard_core  # run() puts its folder on the import path
    paths = guard_core.patch_paths(patch)
    _need(paths)
    return list(paths)


def parse_codex(payload: Any) -> list[dict[str, Any]]:
    """Codex PreToolUse (developers.openai.com/codex/hooks, read 2026-12-10): tool_name "Bash",
    "apply_patch" or mcp__server__tool; Bash and apply_patch carry tool_input.command as text.
    Documented, not yet observed from a live Codex session: see the fixture vectors."""
    tool, tool_input, cwd = _tool_call(payload)
    if tool in CODEX_SHELL_TOOLS:
        command = tool_input.get("command")
        if isinstance(command, list):  # some shell tools have passed an argv list
            _need(command and all(isinstance(part, str) for part in command))
            command = shlex.join(command)
        _need(isinstance(command, str))
        return [{"kind": "shell", "command": command, "cwd": cwd}]
    if tool == "apply_patch":
        return [{"kind": "write", "path": path, "cwd": cwd} for path in _patch_paths(_text(tool_input, "command"))]
    if tool.startswith("mcp__"):
        return [_mcp_event(tool, None, cwd)]
    return _unknown_tool(tool_input, cwd)


def parse_freehand(payload: Any) -> list[dict[str, Any]]:
    """FreeHand pre_bash: {"event": "pre_bash", "session", "cwd", "command"} (freehand/hooks.py)."""
    _need(isinstance(payload, dict) and payload.get("event") == "pre_bash")
    return [{"kind": "shell", "command": _text(payload, "command"), "cwd": _cwd(payload)}]


PARSERS: dict[str, Callable[[Any], list[dict[str, Any]]]] = {
    "claude": parse_claude, "codex": parse_codex, "freehand": parse_freehand,
}


# --- inputs -----------------------------------------------------------------------------------------

def _arguments(argv: list[str]) -> tuple[str, str, str, str | None]:
    if not argv or argv[0] not in ADAPTERS:
        raise GuardFailure("bad-arguments")
    values: dict[str, str] = {}
    rest = argv[1:]
    for index in range(0, len(rest), 2):
        flag = rest[index]
        if flag not in ("--policy", "--policy-sha256", "--log") or flag in values or index + 1 >= len(rest):
            raise GuardFailure("bad-arguments")
        values[flag] = rest[index + 1]
    if "--policy" not in values or "--policy-sha256" not in values:
        raise GuardFailure("bad-arguments")
    if not os.path.isabs(values["--policy"]):  # never resolve the policy against the session's folder
        raise GuardFailure("policy-path-not-absolute")
    return argv[0], values["--policy"], values["--policy-sha256"], values.get("--log")


def load_policy(core: Any, path: str, expected_sha256: str, extra_protected: tuple[str, ...] = ()) -> dict[str, Any]:
    """Read the policy without following a final symlink, check its pinned hash, then compile it."""
    if not re.fullmatch(r"[0-9a-fA-F]{64}", expected_sha256):
        raise GuardFailure("policy-hash-invalid")
    info = os.lstat(path)
    if stat.S_ISLNK(info.st_mode):
        raise GuardFailure("policy-symlink")
    if not stat.S_ISREG(info.st_mode):
        raise GuardFailure("policy-not-a-file")
    try:
        descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0))
    except OSError as exc:
        raise GuardFailure("policy-unreadable") from exc
    with os.fdopen(descriptor, "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise GuardFailure("policy-not-a-file")
        data = stream.read(MAX_POLICY_BYTES + 1)
    if len(data) > MAX_POLICY_BYTES:
        raise GuardFailure("policy-oversized")
    if not hmac.compare_digest(hashlib.sha256(data).hexdigest(), expected_sha256.lower()):
        raise GuardFailure("policy-hash-mismatch")
    try:
        return core.compile_policy(json.loads(data.decode("utf-8")), protected_paths=(path, *extra_protected))
    except ValueError as exc:  # UnicodeDecodeError, JSONDecodeError and PolicyError are ValueErrors
        raise GuardFailure("policy-invalid") from exc


def read_payload(stdin: Any) -> Any:
    data = stdin.read(MAX_STDIN_BYTES + 1)
    if len(data) > MAX_STDIN_BYTES:
        raise GuardFailure("stdin-oversized")
    if not data.strip():
        raise GuardFailure("stdin-empty")
    try:
        return json.loads(data.decode("utf-8"))
    except ValueError as exc:
        raise GuardFailure("stdin-not-json") from exc


# --- outputs ----------------------------------------------------------------------------------------

def respond(core: Any, adapter: str, decision: Any, payload: Any, stdout: Any, stderr: Any) -> tuple[int, str]:
    """Answer the runtime; returns the exit code and the action that took effect."""
    if decision.action == "ask" and (adapter != "claude" or payload.get("permission_mode") == "bypassPermissions"):
        decision = core.deny_without_prompt(decision)
    action, reason = decision.action, decision.reason
    if action == "allow":
        return ALLOW_EXIT, action
    if action == "ask":
        stdout.write(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse", "permissionDecision": "ask", "permissionDecisionReason": reason}}) + "\n")
        stdout.flush()
        return ALLOW_EXIT, action
    stderr.write(reason + "\n")
    stderr.flush()
    return DENY_EXIT, action


def write_log(path: str | None, record: dict[str, Any]) -> None:
    """Append one line; never raise. Past MAX_LOG_BYTES the log moves to <path>.1 and starts again.
    Nothing is written when the log's folder or the one above it is a symbolic link."""
    if not path:
        return
    try:
        folder = os.path.dirname(os.path.abspath(path))
        if any(os.path.islink(part) for part in (folder, os.path.dirname(folder))):
            return  # logs/ or .agentsmith/ is a link an agent could point anywhere: the hook runs unsandboxed
        entry = {"ts": _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                 **{key: value for key, value in record.items() if value is not None or key == "rule_id"}}
        line = (json.dumps(entry, sort_keys=True) + "\n").encode("utf-8")
        try:
            info = os.lstat(path)
            if stat.S_ISREG(info.st_mode) and info.st_size > MAX_LOG_BYTES:
                os.replace(path, path + ".1")
        except FileNotFoundError:
            pass
        flags = (os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0)
                 | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0))
        descriptor = os.open(path, flags, 0o600)
        try:
            if stat.S_ISREG(os.fstat(descriptor).st_mode):
                os.write(descriptor, line)
        finally:
            os.close(descriptor)
    except Exception:
        return


def _fail_closed(adapter: str, exc: BaseException, stderr: Any, log_path: str | None) -> int:
    category = getattr(exc, "category", None) or type(exc).__name__
    category = category if re.fullmatch(r"[A-Za-z0-9_.-]{1,60}", category) else "error"
    try:
        stderr.write(f"AgentSmith guard blocked this call because it could not check it safely "
                     f"[fail-closed: {category}]. {FAILURE_STEP}\n")
        stderr.flush()
    except BaseException:
        pass
    write_log(log_path, {"adapter": adapter, "kind": "error", "rule_id": "fail-closed", "action": "deny",
                         "failure": category})
    return DENY_EXIT


# --- entry point ------------------------------------------------------------------------------------

def run(argv: list[str], stdin: Any, stdout: Any, stderr: Any, environ: Any) -> int:
    """One guard decision. Returns the exit code; every failure path returns DENY_EXIT."""
    adapter, log_path = "unknown", environ.get(LOG_ENV) or None
    try:
        if HERE not in sys.path:  # python -I drops the script's folder from the import path
            sys.path.insert(0, HERE)
        import guard_core
        adapter, policy_path, policy_sha256, log_flag = _arguments(list(argv))
        log_path = log_flag or log_path
        if not os.path.lexists(policy_path):
            raise GuardFailure("policy-missing")
        # A Codex or FreeHand home not named .codex or .freehand is protected by path.
        codex_home, freehand_home = environ.get("CODEX_HOME"), environ.get("FREEHAND_HOME")
        client_files = [os.path.join(codex_home, name) for name in ("hooks.json", "config.toml")] if codex_home else []
        client_files += [os.path.join(freehand_home, "config.json")] if freehand_home else []
        extra = tuple(path for path in (log_path, *client_files) if path)
        policy = load_policy(guard_core, policy_path, policy_sha256, extra)
        payload = read_payload(stdin)
        events = PARSERS[adapter](payload)
        decision = guard_core.decide_all(policy, events)
        code, action = respond(guard_core, adapter, decision, payload, stdout, stderr)
        write_log(log_path, {"adapter": adapter, "kind": events[0]["kind"], "rule_id": decision.rule_id,
                             "action": action, "observed": decision.observed})
        return code
    except BaseException as exc:  # every failure, including SystemExit and KeyboardInterrupt, is a deny
        return _fail_closed(adapter, exc, stderr, log_path)


def main() -> None:
    code = DENY_EXIT
    try:
        code = run(sys.argv[1:], sys.stdin.buffer, sys.stdout, sys.stderr, os.environ)
    except BaseException:
        code = DENY_EXIT
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.flush()
        except BaseException:
            if stream is sys.stdout:
                code = DENY_EXIT  # an "ask" that did not reach Claude must not become an allow
    os._exit(code)


if __name__ == "__main__":
    main()
