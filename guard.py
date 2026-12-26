#!/usr/bin/env python3
"""Fail-closed hook adapters for the AgentSmith guard (standard library only).

    python3 guard.py <claude|codex|freehand|openclaw|hermes> --policy PATH --policy-sha256 HEX [--log PATH]

Reads one native hook payload on stdin, turns it into guard_core events, decides, and answers the
way each runtime acts on:

- Claude Code PreToolUse: deny is exit 2 with the reason on stderr. Ask is exit 0 with
  hookSpecificOutput.permissionDecision "ask" on stdout; in bypassPermissions mode the prompt may be
  skipped, so there ask becomes deny. Allow is exit 0 with no output, so Claude's own permission
  rules still run: the guard never approves anything.
- Codex PreToolUse: deny is exit 2 with the reason on stderr. Codex does not support "ask" yet (it
  marks the hook failed and runs the tool), so ask becomes deny.
- FreeHand pre_bash: any non-zero exit blocks and stderr goes to the model; ask becomes deny.
- OpenClaw and Hermes: AgentSmith's plugin in each tool (assistant_targets.py) starts this process for
  every tool call and passes {"tool_name", "params", "tool_kind", "cwd"}. Only exit 0 lets the call run;
  ask becomes deny.

Fail closed: every failure ends in exit 2 with a reason on stderr. That covers empty, non-JSON or
oversized stdin; a missing, unreadable, symlinked, oversized or altered policy (sha256 mismatch); an
unknown schema_version; an unknown payload shape; bad arguments; and any exception, including a
missing guard_core. Exit 2 blocks in every runtime. Claude Code treats any other non-zero exit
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
from urllib.parse import unquote

ADAPTERS = ("claude", "codex", "freehand", "openclaw", "hermes")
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
# How assistants name a file argument. When a call carries several of these, each one is checked.
ASSISTANT_PATH_KEYS = ("path", "file_path", "filePath")
ASSISTANT_COMMAND_KEYS = ("command", "cmd", "argv", "script")
# Arguments of other tools that name a local file, and those that name the file a tool writes.
FILE_NAME = re.compile(r"(?i)media|image|audio|video|photo|pdf|file|path|attachment|document|source|output|dest")
OUTPUT_NAME = re.compile(r"(?i)out(?:put)?_?(?:path|file|dir)?$|dest|save_?path")
GUARD_PLUGIN = "agentsmith-guard"
UNREAD_PATCH = "its patch names no file, or has a line with *** that the guard cannot read"
ASSISTANTS = ("openclaw", "hermes")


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


def _assistant_call(payload: Any) -> tuple[str, dict[str, Any], str | None]:
    """What AgentSmith's OpenClaw and Hermes plugins send. A call's own workdir is its working folder."""
    _need(isinstance(payload, dict))
    tool, params, cwd = payload.get("tool_name"), payload.get("params"), _cwd(payload)
    _need(isinstance(tool, str) and tool and isinstance(params, dict))
    workdir = params.get("workdir")
    _need(workdir is None or isinstance(workdir, str))
    if workdir and workdir.strip():
        workdir = os.path.expanduser(workdir)
        if os.path.isabs(workdir):
            cwd = workdir
        else:
            cwd = cwd or (os.getcwd() if _from_root(workdir) else None)
            cwd = os.path.join(cwd, workdir) if cwd else None
    return tool, params, cwd


def _from_root(path: str) -> bool:
    """A full path. Windows does not call /etc/x absolute: it lies on the drive of the current folder."""
    return os.path.isabs(path) or path.startswith(("/", os.sep))


def _path_events(kind: str, params: dict[str, Any], cwd: str | None) -> list[dict[str, Any]]:
    named = [params[key] for key in ASSISTANT_PATH_KEYS if params.get(key) is not None]
    _need(named and all(isinstance(path, str) for path in named))
    return [event for path in named for event in _file_events(kind, path, cwd)]


def _file_events(kind: str, path: str, cwd: str | None) -> list[dict[str, Any]]:
    """One event for every file the tool may take path for."""
    spellings = _spellings(path)
    if not spellings:
        return _refused("its file address cannot be read; use a plain path", cwd)
    if cwd is None and not all(_from_root(os.path.expanduser(item)) for item in spellings):
        return _refused("the folder of its relative path is not known; use an absolute path", cwd)
    return [{"kind": kind, "path": item, "cwd": cwd} for item in spellings]


def _search_events(params: dict[str, Any], cwd: str | None) -> list[dict[str, Any]]:
    """A search in the files of a folder, or of several in one text, reads the secret files below it. A
    search for file names (target "files") reads none."""
    path, name = params.get("path"), params.get("file_glob")
    _need((path is None or isinstance(path, str)) and (name is None or isinstance(name, str)))
    if not (path or "").strip():
        if cwd is None:
            return [{"kind": "other", "cwd": cwd}]
        path = "."
    events = _file_events("read", path, cwd)
    if params.get("target") in ("files", "find"):
        return events
    several = [part.strip() for part in (path.split(",") if "," in path else path.split())]
    return events + [{"kind": "read", "path": f"{item}/**/{name or '*'}", "cwd": cwd}
                     for part in (path, *several) if part for item in _spellings(part)]


def _spellings(path: str) -> list[str]:
    """path in every way a file tool may read it: without an "@" in front or a tag a model left at the
    end, as a file:// address, and with ".." taken out before links are followed. Empty: unreadable."""
    found = [path]
    for text in (re.sub(r"</arg_value>+$", "", path), path.strip()):
        found += [text, text.removeprefix("@")]
    for text in list(found):
        if text[:5].casefold() == "file:":
            address = re.fullmatch(r"(?i:file://(?:localhost)?)(/[^?#\\\x00-\x1f]*)", text)
            plain = unquote(address.group(1), errors="strict") if address else ""
            if not plain or "\x00" in plain or ".." in plain.split("/"):
                return []
            found.append(plain[1:] if re.match(r"/[A-Za-z]:", plain) else plain)
    if os.name == "nt":  # /c/Users, /mnt/c/Users and /cygdrive/c/Users are C:\Users for both tools
        found += [re.sub(r"(?i)^/(?:(?:cygdrive|mnt)/)?([a-z])(?=/|$)", r"\1:", text) for text in found]
    for text in list(found):
        if ".." in re.split(r"[\\/]", text):
            found.append(os.path.normpath(os.path.expanduser(text)))
    return list(dict.fromkeys(text for text in found if text))


def _patch_events(patch: Any, cwd: str | None) -> list[dict[str, Any]]:
    _need(isinstance(patch, str))
    import guard_core  # run() puts its folder on the import path
    paths = guard_core.patch_paths(patch, assistant=True) or ()
    return [event for path in paths for event in _file_events("write", path, cwd)] or _refused(UNREAD_PATCH, cwd)


def _shell_event(command: str, cwd: str | None) -> list[dict[str, Any]]:
    return [{"kind": "shell", "command": command, "cwd": cwd, "assistant": True}]


def _exec_event(params: dict[str, Any], cwd: str | None) -> list[dict[str, Any]]:
    """A command with the variables the call sets for it, written in front of it."""
    given = params.get("env")
    _need(given is None or isinstance(given, dict))
    values = "".join(f"{name}={shlex.quote(str(value))}; " for name, value in (given or {}).items())
    return _shell_event(values + _text(params, "command"), cwd)


# What the process and terminal tools do without typing anything. submit and paste may come without
# text: then they send Enter, or nothing.
_NO_INPUT_ACTIONS = {None, "list", "poll", "log", "read", "wait", "kill", "clear", "remove", "close", "resize",
                     "handoff", "submit", "paste"}


def _typed_input(params: dict[str, Any], cwd: str | None) -> list[dict[str, Any]]:
    """Text sent to a running process, which may be a shell: checked as a command. Key presses and
    bytes are refused, because a command spelled in them cannot be read."""
    typed = [params[key] for key in ("data", "text", "literal") if params.get(key) is not None]
    _need(all(isinstance(text, str) for text in typed))
    if params.get("keys") or params.get("hex") or not (typed or params.get("action") in _NO_INPUT_ACTIONS):
        return _refused("it sends input to a running process in a form the guard cannot read as a command; "
                        "send it as text instead", cwd)
    return [event for text in typed for event in _shell_event(text, cwd)] or [{"kind": "other", "cwd": cwd}]


def _refused(detail: str, cwd: str | None) -> list[dict[str, Any]]:
    return [{"kind": "refused", "detail": detail, "cwd": cwd}]


def _gateway_events(params: dict[str, Any], cwd: str | None) -> list[dict[str, Any]]:
    """OpenClaw's gateway tool. In 2026.12.20 it reads the configuration, assigns roles, updates and
    restarts; other versions also write the configuration. Only the known harmless actions pass."""
    if params.get("action") in ("config.get", "config.schema", "config.schema.lookup", "users.getRole",
                                "restart", "update.run", "update.cleanup"):
        return [{"kind": "other", "cwd": cwd}]
    return _refused("it would change the OpenClaw configuration, which loads the guard", cwd)


def _plugin_events(params: dict[str, Any], cwd: str | None) -> list[dict[str, Any]]:
    """OpenClaw's plugins tool, checked like the same command in a shell. An install under the guard's
    name would replace it."""
    action, name = params.get("action"), params.get("pluginId")
    _need(isinstance(action, str) and (name is None or isinstance(name, str)))
    if action not in ("list", "inspect", "search", "enable", "reload", "reloadAndResume") and any(
            GUARD_PLUGIN in str(value).casefold() for value in params.values()):
        return _refused("it would replace or switch off the guard's plugin", cwd)
    return _shell_event(shlex.join(["openclaw", "plugins", action, *([name] if name else [])]), cwd)


def _mcp_events(name: str, cwd: str | None) -> list[dict[str, Any]]:
    """<server>__<tool>. Either part may hold "__" itself, so every split is checked."""
    splits = [(name[:match.start()], name[match.start() + 2:]) for match in re.finditer(r"(?=__)", name)]
    return [{"kind": "mcp", "mcp_server": server, "mcp_tool": tool, "cwd": cwd}
            for server, tool in splits if server and tool]


def _nested_commands(value: Any, depth: int = 0) -> list[str]:
    """Commands anywhere in a tool's arguments, such as the command of a scheduled job."""
    _need(depth < 20)
    if isinstance(value, list):
        return [command for item in value for command in _nested_commands(item, depth + 1)]
    if not isinstance(value, dict):
        return []
    found: list[str] = []
    for key, item in value.items():
        if key in ASSISTANT_COMMAND_KEYS and isinstance(item, str):
            found.append(item)
        elif key in ASSISTANT_COMMAND_KEYS and isinstance(item, list) and item and all(
                isinstance(part, str) for part in item):
            found.append(shlex.join(item))
        else:
            found += _nested_commands(item, depth + 1)
    return found


def _local_files(value: Any, name: str = "", depth: int = 0) -> list[tuple[str, str]]:
    """(kind, path) for the local files a tool may open or send: text in an argument named like a file,
    text that looks like one path, and MEDIA: lines, which both tools send as attachments."""
    _need(depth < 20)
    if isinstance(value, dict):
        return [found for key, item in value.items()
                for found in _local_files(item, key if FILE_NAME.search(str(key)) else name, depth + 1)]
    if isinstance(value, list):
        return [found for item in value for found in _local_files(item, name, depth + 1)]
    if not isinstance(value, str):
        return []
    found = []
    for line in re.findall(r"MEDIA:[ \t]*(.+)", value):
        line = line.strip().strip("`'\"")
        found += [("read", line), ("read", line.split()[0] if line else "")]
    text = value.strip()
    if text and "\n" not in text and (name or not re.search(r"\s", text) and re.search(r"[\\/]|^[~@.]", text)):
        found.append(("read", text))
        if OUTPUT_NAME.search(name):
            found.append(("write", text))
    # An address of the web, or data in the text itself, is no local file; one letter is a Windows drive.
    return [(kind, path) for kind, path in found if path and not re.match(r"(?!file:)[A-Za-z][\w+.-]+:", path)]


def _other_assistant_tool(params: dict[str, Any], cwd: str | None, tool: str = "") -> list[dict[str, Any]]:
    events = [event for command in _nested_commands(params) for event in _shell_event(command, cwd)]
    for kind, path in _local_files(params):
        spellings = _spellings(path)
        events += ([{"kind": kind, "path": item, "cwd": cwd} for item in spellings] if spellings
                   else _refused("its file address cannot be read; use a plain path", cwd))
        if re.search(r"(?i)grep|search", tool):
            events += [{"kind": "read", "path": f"{item}/**/*", "cwd": cwd} for item in spellings]
    return events or [{"kind": "other", "cwd": cwd}]


def parse_openclaw(payload: Any) -> list[dict[str, Any]]:
    """OpenClaw before_tool_call, observed in 2026.12.20. MCP tools are named <server>__<tool>."""
    tool, params, cwd = _assistant_call(payload)
    if tool in ("exec", "bash"):
        if payload.get("tool_kind") == "code_mode_exec":  # JavaScript, not a shell command
            code = params.get("code") if params.get("code") is not None else params.get("command")
            _need(isinstance(code, str))
            return _shell_event(shlex.join(["node", "-e", code]), cwd)
        return _exec_event(params, cwd)
    if tool == "process" or (tool == "terminal" and params.get("command") is None):
        return _typed_input(params, cwd)
    if tool == "gateway":
        return _gateway_events(params, cwd)
    if tool == "plugins":
        return _plugin_events(params, cwd)
    if tool == "openclaw":  # asks OpenClaw's setup agent, which can change the configuration
        return _shell_event(shlex.join(["openclaw", "setup", "--message", _text(params, "message")]), cwd)
    if tool in ("read", "write", "edit"):
        return _path_events(tool, params, cwd)
    if tool == "apply_patch":
        # Codex inside OpenClaw sends the patch as "command", OpenClaw's own tool as "input".
        patches = [params[key] for key in ("input", "command") if params.get(key) is not None]
        _need(patches)
        return [event for patch in patches for event in _patch_events(patch, cwd)]
    if "__" in tool:
        return _mcp_events(tool, cwd) or [{"kind": "other", "cwd": cwd}]
    return _other_assistant_tool(params, cwd, tool)


def parse_hermes(payload: Any) -> list[dict[str, Any]]:
    """Hermes pre_tool_call, observed in v1.1.1. MCP tools are named mcp__<server>__<tool>."""
    tool, params, cwd = _assistant_call(payload)
    if tool == "terminal":
        command = _text(params, "command")
        if cwd is None:
            return _refused("the folder it runs in is not known; pass an absolute workdir", cwd)
        return _shell_event(command, cwd)
    if tool == "execute_code":
        return _shell_event(shlex.join(["python3", "-c", _text(params, "code")]), cwd)
    if tool in ("process_manage", "process"):  # process: its earlier name, which Hermes still accepts
        return _typed_input(params, cwd)
    if tool == "read_file":
        return _path_events("read", params, cwd)
    if tool == "search_files":
        return _search_events(params, cwd)
    if tool == "write_file":
        return _path_events("write", params, cwd)
    if tool == "patch":
        # A call may carry both forms, and Hermes picks one: check both.
        patch = params.get("patch")
        events = _patch_events(patch, cwd) if patch is not None and patch != "" else []
        if not events or any(params.get(key) for key in ASSISTANT_PATH_KEYS):
            events += _path_events("edit", params, cwd)
        return events
    if tool.startswith("mcp__"):
        events = _mcp_events(tool[len("mcp__"):], cwd)
        _need(events)
        return events
    return _other_assistant_tool(params, cwd, tool)


PARSERS: dict[str, Callable[[Any], list[dict[str, Any]]]] = {
    "claude": parse_claude, "codex": parse_codex, "freehand": parse_freehand,
    "openclaw": parse_openclaw, "hermes": parse_hermes,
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
        if adapter in ASSISTANTS:
            stdout.write(core.ALLOW_LINE)
            stdout.flush()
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
                code = DENY_EXIT  # an answer that did not arrive must not become an allow
    os._exit(code)


if __name__ == "__main__":
    main()
