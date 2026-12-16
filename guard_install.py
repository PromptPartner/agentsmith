"""Install, remove and inspect the AgentSmith guard hooks (standard library only).

agentsmith.py calls this module for `install --with-guard`, `install --without-guard`,
`install --uninstall` and `doctor`. It imports nothing from agentsmith: the caller passes its file
helpers in a Host, so every write goes through the installer's containment checks and backups.
An evaluation run calls guard_hook_events, which writes a policy with the same writer into the run's
own folder. By default that policy allows only the repository, not the temporary folder an install
allows, and the returned mapping says so (GuardHookEvents.policy).

What it writes, per scope. The guard every hook runs (guard.py + guard_core.py) goes to
~/.agentsmith/guard/<digest>/ for both scopes (install_runtime explains why); the copies a project
also gets in .agentsmith/ serve its own agentsmith runtime, and no hook runs them.

    project  <target>/.agentsmith/guard-policy.json; Claude <target>/.claude/settings.local.json
             (the per-person file: the hook holds paths for this machine, and Claude adds hooks
             from every settings file); Codex <target>/.codex/hooks.json (Codex has no per-person
             project file). FreeHand reads hooks only from its user configuration, so a project
             install skips it. A guard hook found in .claude/settings.json (where the first guard
             builds put it) moves out of that shared file on the next --with-guard; uninstall
             looks there too.
    global   ~/.agentsmith/guard-policy.json (outside-write off); Claude ~/.claude/settings.json;
             Codex $CODEX_HOME/hooks.json; FreeHand $FREEHAND_HOME/config.json.

Every hook runs `<python> -I ~/.agentsmith/guard/<digest>/guard.py <adapter> --policy <path>
--policy-sha256 <hex> --log <root>/.agentsmith/logs/guard-events.jsonl`, with a base Python outside
any virtual environment, the temporary folder and the project (hook_python). Hooks from earlier
builds run <root>/.agentsmith/guard.py; they are still found, re-pinned and removed, and doctor
names them. The pinned hash makes an edited policy fail closed until the person runs `install --with-guard` again, which keeps a valid policy and pins
it. Claude gets no matcher and `"onFailure": "block"` (Claude Code 2.1.295 or newer), so a hook that
cannot start or times out blocks too; Codex gets matcher "*"; FreeHand blocks on any non-zero exit.

Byte-exact removal: each hook write records the file's sha256 before and after it and the name of
the backup it made (state key "guard_files"). Removal puts the backup's bytes back when the file
still has the "after" hash and the backup the "before" hash, deletes a file the guard created (and
its folder, if the guard created that too and it is empty again), and otherwise removes only the
guard's entries and says the file changed since install.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from typing import Any, Callable, Iterable, NamedTuple

import guard_core

AGENTS = ("claude", "codex", "freehand")
HOOK_NAME = "guard"
POLICY_NAME = "guard-policy.json"
RUNTIME_DIR = "guard"  # ~/.agentsmith/guard/<digest>/ holds the runtime every hook runs
RUNTIME_NAMES = ("guard.py", "guard_core.py")  # what a hook runs; guard_install.py stays out
LOG_NAME = "guard-events.jsonl"
STATE_KEY = "guard_files"
HOOK_TIMEOUT_S = 30
CLAUDE_MIN_VERSION = (2, 1, 295)  # the first release with the onFailure hook field


class GuardInstallError(RuntimeError):
    """The guard cannot be installed or removed as asked; nothing further was written."""


class Host(NamedTuple):
    """The installer's file helpers. Each one stays inside the install's roots."""

    write_bytes: Callable[[Path, bytes], None]  # atomic replacement with these exact bytes
    write_text: Callable[[Path, str], None]  # atomic replacement; keeps CRLF files CRLF
    backup: Callable[[Path], "Path | None"]
    note_created: Callable[[Path, Path], None]  # (path, state root), before the first write
    remove_emptied: Callable[[Path, Path, str], None]  # delete if AgentSmith created it, else empty it
    load_state: Callable[[Path], dict]
    record_state: Callable[[Path, str, Any], None]
    say: Callable[[str], None]
    ok: Callable[[str], None]
    warn: Callable[[str], None]


# --- policy -----------------------------------------------------------------------------------------

def policy_path(root: Path) -> Path:
    return root / ".agentsmith" / POLICY_NAME


def temp_roots() -> list[str]:
    """The temporary folders agents write to: the platform's, and /tmp where it is a different one."""
    roots = [os.path.realpath(tempfile.gettempdir())]
    if os.name != "nt" and os.path.isdir("/tmp"):
        roots.append(os.path.realpath("/tmp"))
    return list(dict.fromkeys(roots))


def default_policy(scope: str, target: Path | None, allow_roots: Iterable[str | Path] | None = None,
                   protected_paths: Iterable[str | Path] = ()) -> dict[str, Any]:
    """The policy a new install writes. A global guard cannot know each project, so it does not
    check where files are written. A project allows its folder and the temporary folder unless
    allow_roots names the folders instead. protected_paths are client files the installer resolved
    (the Codex and FreeHand homes may be any folder), so the guard protects them even when the
    hook's environment does not name those homes."""
    rules = dict(guard_core.DEFAULT_RULES)
    roots: list[str] = []
    if scope == "global":
        rules["outside-write"] = "off"
    elif allow_roots is not None:
        roots = list(dict.fromkeys(str(root) for root in allow_roots))
    else:
        roots = list(dict.fromkeys([str(target), *temp_roots()]))
    policy = {"schema_version": guard_core.SCHEMA_VERSION, "mode": "enforce", "rules": rules,
              "allow_roots": roots, "mcp": {"default": "allow", "tools": {}, "deny": []}}
    pinned = list(dict.fromkeys(str(path) for path in protected_paths))
    if pinned:
        policy["protected_paths"] = pinned
    return policy


def render_policy(policy: dict[str, Any]) -> bytes:
    return (json.dumps(policy, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def policy_problem(data: bytes, path: Path) -> str | None:
    """Why the guard would refuse this policy, or None."""
    try:
        guard_core.compile_policy(json.loads(data.decode("utf-8")), protected_paths=(str(path),))
    except ValueError as exc:  # UnicodeDecodeError, JSONDecodeError and PolicyError
        return str(exc)
    return None


# --- hook commands ----------------------------------------------------------------------------------

def _guard_arguments(python: str, script: Path, adapter: str, policy: Path, policy_sha256: str,
                     log: Path) -> list[str]:
    return [python, "-I", str(script), adapter, "--policy", str(policy), "--policy-sha256", policy_sha256,
            "--log", str(log)]


def hook_arguments(python: str, root: Path, adapter: str, policy_sha256: str, *,
                   runtime: Path | None = None) -> list[str]:
    """The guard call for root's policy and log. runtime is the folder that holds guard.py; without it
    the hook runs root/.agentsmith/guard.py, the layout of earlier builds."""
    folder = root / ".agentsmith"
    return _guard_arguments(python, (runtime or folder) / "guard.py", adapter, folder / POLICY_NAME, policy_sha256,
                            folder / "logs" / LOG_NAME)


# --- the runtime a hook runs ------------------------------------------------------------------------
#
# Claude Code and Codex run hooks outside their OS sandbox, with the person's full rights, while the
# sandbox lets the agent write the project and the temporary folder. A guard.py there could be
# replaced by a command the guard's shell analysis misses, and the next hook would run it unsandboxed.
# So hooks run a copy in ~/.agentsmith/guard/<digest>/, outside both clients' default write roots.
# The folder is named by the sha256 of its files: projects share it, a new release gets a new one,
# and doctor can tell when its bytes no longer match the name.

def runtime_digest(source: Path) -> str:
    """sha256 over guard.py and guard_core.py in source: the name of their runtime folder."""
    digest = hashlib.sha256()
    for name in RUNTIME_NAMES:
        digest.update(f"{name}\0{sha256(Path(source, name).read_bytes())}\n".encode("utf-8"))
    return digest.hexdigest()


def runtime_folder(home: Path, digest: str) -> Path:
    return home / ".agentsmith" / RUNTIME_DIR / digest


def install_runtime(host: Host, *, source: Path, home: Path, root: Path, dry_run: bool) -> Path:
    """Copy guard.py and guard_core.py from source to their runtime folder under home and return it.
    A file already there with the right bytes is kept; one with other bytes is replaced. The copies
    are recorded in root's state as shared: other installs may run them, so removal never deletes them."""
    folder = runtime_folder(home, runtime_digest(source))
    if dry_run:
        host.say(f"DRY RUN — would copy the guard runtime to {folder}")
        return folder
    records = _records(host, root)
    recorded = dict(records)
    for name in RUNTIME_NAMES:
        data = Path(source, name).read_bytes()
        path = folder / name
        current = path.read_bytes() if path.is_file() and not path.is_symlink() else None
        if current != data:
            if os.path.lexists(path):
                host.warn(f"replaced {path}: it did not hold the bytes its folder name promises")
            host.write_bytes(path, data)
        records[str(path)] = {"before": None, "after": sha256(data), "backup": None, "shared": True}
    if records != recorded:
        host.record_state(root, STATE_KEY, records)
    host.ok(f"guard runtime in {folder}")
    return folder


def _runtime_layout(script: Path) -> str | None:
    """"project" for <x>/.agentsmith/guard.py, "home" for <x>/.agentsmith/guard/<digest>/guard.py."""
    if script.name != "guard.py":
        return None
    if script.parent.name == ".agentsmith":
        return "project"
    if (re.fullmatch(r"[0-9a-f]{64}", script.parent.name) and script.parent.parent.name == RUNTIME_DIR
            and script.parent.parent.parent.name == ".agentsmith"):
        return "home"
    return None


def _named_inside(path: str, roots: Iterable[str]) -> bool:
    """Whether the file at path, itself unresolved (a link there can be swapped), lies in a root."""
    path = os.path.abspath(path)
    spellings = {path, os.path.join(os.path.realpath(os.path.dirname(path)), os.path.basename(path))}
    for root in roots:
        for base in {os.path.abspath(root), os.path.realpath(root)}:
            base = os.path.normcase(base).rstrip("\\/") + os.sep
            if any(os.path.normcase(spelled).startswith(base) for spelled in spellings):
                return True
    return False


def _venv_root(path: str) -> str | None:
    """The virtual environment holding an interpreter at path (pyvenv.cfg beside or above its folder)."""
    folder = os.path.dirname(os.path.abspath(path))
    for candidate in (folder, os.path.dirname(folder)):
        if os.path.isfile(os.path.join(candidate, "pyvenv.cfg")):
            return candidate
    return None


def _venv_home(venv: str) -> str | None:
    """The base interpreter's folder that pyvenv.cfg names (its "home" key)."""
    try:
        lines = Path(venv, "pyvenv.cfg").read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None
    for line in lines:
        key, equals, value = line.partition("=")
        if equals and key.strip().casefold() == "home" and value.strip():
            return value.strip()
    return None


def hook_python(python: str, roots: Iterable[str | Path], *, temp: Iterable[str] | None = None) -> str:
    """The interpreter for the hook command, which runs outside the sandbox: the base interpreter that
    python resolves to. Refused when that still lies in a virtual environment (whose site-packages
    .pth files run at start-up even under -I), in the temporary folder, or in one of roots (the
    project): an agent may change all three."""
    unsafe = [str(root) for root in roots] + list(temp_roots() if temp is None else temp)
    resolved = os.path.realpath(python)
    candidates = [resolved]
    venv = _venv_root(resolved) or _venv_root(python)
    home = _venv_home(venv) if venv else None
    if home:
        names = (os.path.basename(resolved), os.path.basename(python), "python3", "python", "python.exe")
        candidates += [os.path.realpath(os.path.join(home, name)) for name in dict.fromkeys(names)]
    for candidate in candidates:
        if (os.path.isfile(candidate) and _venv_root(candidate) is None
                and not _named_inside(candidate, unsafe)):
            return candidate
    raise GuardInstallError(f"The guard's Python {python} lies in a virtual environment, the temporary folder or "
                            "the project, where an agent can change what it runs, and no base interpreter was "
                            "found for it. Run the install with a Python installed outside those places.")


def checked_command(arguments: list[str], quote: Callable[..., str]) -> str:
    """The hook command for these guard arguments, refused unless parse_command reads it back: a hook
    the installer cannot recognise later could never be re-pinned or removed."""
    command = quote(*arguments)
    expected = {"python": arguments[0], "script": str(Path(arguments[2])), "adapter": arguments[3],
                "policy": arguments[5], "sha256": arguments[7], "log": arguments[9]}
    if parse_command(command) != expected:
        raise GuardInstallError(f"Refusing to write a guard hook that AgentSmith could not find again: {command}")
    return command


class GuardHookEvents(dict):
    """The hook-event mapping guard_hook_events returns, ready to put under "hooks". Its `policy`
    attribute records what the arm's policy allows: path, sha256, allow_roots and
    temp_folder_allowed. The attribute is not a key, so it never reaches the client's settings."""

    policy: dict[str, Any]


def _inside_any(folder: str, roots: Iterable[str]) -> bool:
    folder = os.path.normcase(os.path.realpath(folder))
    for root in roots:
        root = os.path.normcase(os.path.realpath(root))
        if folder == root or folder.startswith(root.rstrip("\\/") + os.sep):
            return True
    return False


def _write_new_file(path: Path, data: bytes) -> None:
    """Replace path with data in one step, never through a link at that name."""
    if path.is_symlink() or (os.path.lexists(path) and not path.is_file()):
        raise ValueError(f"Refusing to write the guard policy {path}: it is a link or not a regular file")
    with tempfile.NamedTemporaryFile("wb", dir=path.parent, prefix=f".{path.name}.", delete=False) as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
        temporary = Path(handle.name)
    try:
        os.replace(temporary, path)  # replaces a link swapped in meanwhile instead of following it
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def guard_hook_events(client: str, repo: Path, arm_dir: Path, hook_log: Path, *,
                      allow_roots: Iterable[str | Path] | None = None, python: str | None = None,
                      protected_paths: Iterable[str | Path] = ()) -> GuardHookEvents:
    """The hook events an evaluation run gives `client` ("claude", "codex" or "freehand").

    Writes a project policy with the writer `install --with-guard` uses to arm_dir/guard-policy.json,
    pins its sha256, and returns the event mapping the installer registers, for example
    {"PreToolUse": [...]}, ready to put under "hooks" in Claude settings or Codex hooks.json.
    Only `repo` is writable unless allow_roots names the folders (each absolute; at least one).
    Unlike an install, the temporary folder is not allowed: trials live there, so allowing it would
    allow the outside-write target too. The mapping's `policy` attribute says so
    (temp_folder_allowed). With allow_roots=[repo, *temp_roots()] the policy is byte for byte the
    installed one when protected_paths also matches. guard.py runs from beside this module, with
    this Python unless `python` names another."""
    if client not in AGENTS:
        raise ValueError(f"The guard has no adapter for {client!r}; use one of: {', '.join(AGENTS)}.")
    repo = Path(repo).resolve()
    roots = [repo] if allow_roots is None else list(allow_roots)
    if not roots or not all(str(root).strip() and Path(root).is_absolute() for root in roots):
        raise ValueError(f"allow_roots must name at least one folder, each by an absolute path: {roots!r}")
    data = render_policy(default_policy("project", repo, roots, protected_paths))
    arm = Path(arm_dir).resolve()
    arm.mkdir(parents=True, exist_ok=True)
    policy = arm / POLICY_NAME
    _write_new_file(policy, data)
    log = Path(hook_log).resolve()
    log.parent.mkdir(parents=True, exist_ok=True)
    arguments = _guard_arguments(python or sys.executable, Path(__file__).resolve().with_name("guard.py"), client,
                                 policy, sha256(data), log)
    command = subprocess.list2cmdline(arguments) if os.name == "nt" else shlex.join(arguments)
    events = GuardHookEvents(add_hook(client, {}, command)["hooks"])
    allowed = [str(root) for root in roots]
    events.policy = {"path": str(policy), "sha256": sha256(data), "allow_roots": allowed,
                     "temp_folder_allowed": all(_inside_any(folder, allowed) for folder in temp_roots())}
    return events


def parse_command(command: Any) -> dict[str, str] | None:
    """The guard call a hook command makes, or None: `<interpreter> [-I] <script> <adapter> ...`, where
    script is <folder>/.agentsmith/guard/<digest>/guard.py or, from earlier builds,
    <folder>/.agentsmith/guard.py. The script decides, not the interpreter's name, so a hook that runs
    python3.14t or pypy3 is found again. Only those two layouts count, so another tool's guard.py is
    never treated, or removed, as AgentSmith's."""
    if not isinstance(command, str):
        return None
    try:
        words = [word.strip('"') for word in shlex.split(command, posix=os.name != "nt")]
    except ValueError:
        return None
    if len(words) < 3:
        return None
    index = 2 if words[1] == "-I" else 1
    script = Path(words[index]) if index < len(words) else Path()
    if _runtime_layout(script) is None:
        return None
    rest = words[index + 1:]
    if not rest or rest[0] not in AGENTS:
        return None
    options = dict(zip(rest[1::2], rest[2::2]))
    return {"python": words[0], "script": str(script), "adapter": rest[0], "policy": options.get("--policy", ""),
            "sha256": options.get("--policy-sha256", ""), "log": options.get("--log", "")}


def is_guard_command(command: Any) -> bool:
    return parse_command(command) is not None


# --- the three configuration shapes -----------------------------------------------------------------

def _event(agent: str) -> str:
    return "pre_bash" if agent == "freehand" else "PreToolUse"


def _entries(agent: str, data: dict[str, Any]) -> list[Any]:
    hooks = data.get("hooks")
    if hooks is None:
        return []
    if not isinstance(hooks, dict):
        raise ValueError("its hooks field is not an object")
    entries = hooks.get(_event(agent), [])
    if agent == "freehand" and isinstance(entries, (str, dict)):
        entries = [entries]  # FreeHand accepts one entry without a list
    if not isinstance(entries, list):
        raise ValueError(f"its hooks.{_event(agent)} field is not a list")
    return entries


def guard_handlers(agent: str, data: dict[str, Any]) -> list[tuple[dict[str, Any] | None, dict[str, Any]]]:
    """(group, handler) for each guard hook; FreeHand has no groups."""
    found: list[tuple[dict[str, Any] | None, dict[str, Any]]] = []
    for entry in _entries(agent, data):
        if agent == "freehand":
            if isinstance(entry, dict) and is_guard_command(entry.get("command")):
                found.append((None, entry))
            elif isinstance(entry, str) and is_guard_command(entry):
                found.append((None, {"command": entry}))
            continue
        handlers = entry.get("hooks") if isinstance(entry, dict) else None
        for handler in handlers if isinstance(handlers, list) else []:
            if isinstance(handler, dict) and is_guard_command(handler.get("command")):
                found.append((entry, handler))
    return found


def _drop_guard(agent: str, entries: list[Any]) -> tuple[list[Any], bool]:
    kept: list[Any] = []
    changed = False
    for entry in entries:
        if agent == "freehand":
            command = entry.get("command") if isinstance(entry, dict) else entry
            if is_guard_command(command):
                changed = True
            else:
                kept.append(entry)
            continue
        handlers = entry.get("hooks") if isinstance(entry, dict) else None
        if not isinstance(handlers, list):
            kept.append(entry)
            continue
        retained = [handler for handler in handlers
                    if not (isinstance(handler, dict) and is_guard_command(handler.get("command")))]
        if len(retained) == len(handlers):
            kept.append(entry)
        else:
            changed = True
            if retained:
                kept.append({**entry, "hooks": retained})
    return kept, changed


def add_hook(agent: str, data: dict[str, Any], command: str) -> dict[str, Any]:
    """A copy of data with exactly one guard hook for agent; foreign hooks stay where they are."""
    result = copy.deepcopy(data)
    entries, _ = _drop_guard(agent, _entries(agent, result))
    if agent == "freehand":
        entries.append({"command": command, "timeout_s": HOOK_TIMEOUT_S})
    else:
        handler: dict[str, Any] = {"type": "command", "command": command, "timeout": HOOK_TIMEOUT_S}
        if agent == "claude":
            handler["onFailure"] = "block"  # a hook that cannot start or times out blocks the call
            entries.append({"hooks": [handler]})  # no matcher: every tool, MCP tools included
        else:
            entries.append({"matcher": "*", "hooks": [handler]})
    result.setdefault("hooks", {})[_event(agent)] = entries
    return result


def remove_hook(agent: str, data: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    """A copy of data without guard hooks, and whether there were any. An event or hooks object
    the removal empties is removed too."""
    result = copy.deepcopy(data)
    entries, changed = _drop_guard(agent, _entries(agent, result))
    if not changed:
        return result, False
    hooks = result["hooks"]
    if entries:
        hooks[_event(agent)] = entries
    else:
        hooks.pop(_event(agent), None)
    if not hooks:
        result.pop("hooks")
    return result, True


def render_config(agent: str, data: dict[str, Any]) -> str:
    # FreeHand writes its own config.json with indent=1; Claude and Codex files as AgentSmith does.
    return json.dumps(data, indent=1 if agent == "freehand" else 2, ensure_ascii=False) + "\n"


def restore_action(record: Any, current: bytes | None, backup: bytes | None) -> str:
    """How to take the guard out of a file: "restore" the backup's bytes, "delete" a file the guard
    created, or "edit" out only the guard's entries. Byte-exact only when both hashes still match."""
    if not isinstance(record, dict) or current is None or sha256(current) != record.get("after"):
        return "edit"
    if record.get("before") is None:
        return "delete"
    if backup is not None and sha256(backup) == record.get("before"):
        return "restore"
    return "edit"


# --- install and remove -----------------------------------------------------------------------------

def _read_config(path: Path) -> tuple[bytes | None, dict[str, Any]]:
    if not os.path.lexists(path):
        return None, {}
    raw = path.read_bytes()
    try:
        data = json.loads(raw.decode("utf-8")) if raw.strip() else {}
    except ValueError as exc:
        raise GuardInstallError(f"Refusing to modify invalid JSON {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise GuardInstallError(f"Refusing to modify {path}: it does not hold a JSON object")
    return raw, data


def _records(host: Host, root: Path) -> dict[str, Any]:
    records = host.load_state(root).get(STATE_KEY)
    return dict(records) if isinstance(records, dict) else {}


def _same_file(first: str, second: Path) -> bool:
    return bool(first) and os.path.normcase(os.path.realpath(first)) == os.path.normcase(os.path.realpath(second))


def _pinned_elsewhere(host: Host, policy: Path, configs: list[tuple[str, Path]],
                      scope_configs: Iterable[tuple[str, Path]]) -> list[tuple[str, Path]]:
    """Files of this scope outside `configs` whose guard hook runs this policy. A re-pin must reach them
    too: a hook left on the old hash blocks every call of its client."""
    chosen = {(agent, str(path)) for agent, path in configs}
    found = []
    for agent, path in scope_configs:
        if (agent, str(path)) in chosen:
            continue
        try:
            handlers = guard_handlers(agent, _read_config(path)[1])
        except (GuardInstallError, ValueError) as exc:
            host.warn(f"could not check {path} for a guard hook to re-pin: {exc}")
            continue
        if any(_same_file((parse_command(handler.get("command")) or {}).get("policy", ""), policy)
               for _, handler in handlers):
            found.append((agent, path))
            chosen.add((agent, str(path)))
    return found


def install(host: Host, *, root: Path, scope: str, target: Path | None, configs: Iterable[tuple[str, Path]],
            python: str, quote: Callable[..., str], dry_run: bool,
            scope_configs: Iterable[tuple[str, Path]] = (), retired: Iterable[tuple[str, Path]] = (),
            protected_paths: Iterable[str | Path] = (), runtime_source: Path | None = None,
            home: Path | None = None) -> None:
    """Write or keep the policy, then register one guard hook per (agent, configuration file). With
    runtime_source and home, the guard is first copied to its runtime folder under home and each hook
    runs it from there (see install_runtime), with a base Python (see hook_python). Any other
    file in scope_configs whose guard hook runs this policy gets the new pin as well. A guard hook in a
    retired file (where an earlier build put it) is taken out once the new one is written."""
    configs = list(configs)
    retired = list(retired)
    policy = policy_path(root)
    records = _records(host, root)
    recorded = dict(records)
    configs += _pinned_elsewhere(host, policy, configs + retired, scope_configs)
    for agent, path in configs:  # read every file first: a bad one stops the install before any write
        try:
            _entries(agent, _read_config(path)[1])
        except ValueError as exc:
            raise GuardInstallError(f"Refusing to modify {path}: {exc}") from exc
    if os.path.lexists(policy):
        if policy.is_symlink() or not policy.is_file():
            raise GuardInstallError(f"The guard policy {policy} is not a regular file; remove it and run the install again")
        data = policy.read_bytes()
        problem = policy_problem(data, policy)
        if problem:
            raise GuardInstallError(f"The guard policy {policy} is not valid ({problem}). Fix it, or delete it so the "
                                    "install writes the default, then run the install again.")
        host.say(f"kept the existing guard policy {policy} and pinned its current contents")
    else:
        data = render_policy(default_policy(scope, target, protected_paths=protected_paths))
    digest = sha256(data)
    # Every command is checked before the first write, so a refused one leaves nothing behind.
    python = hook_python(python, [target] if target is not None else [])
    runtime = runtime_folder(home, runtime_digest(runtime_source)) if runtime_source and home else None
    commands = {agent: checked_command(hook_arguments(python, root, agent, digest, runtime=runtime), quote)
                for agent, _ in configs}
    if runtime_source and home:
        install_runtime(host, source=runtime_source, home=home, root=root, dry_run=dry_run)
        records = {**_records(host, root), **records}  # keep the runtime records it just wrote
        recorded = dict(records)
    if not os.path.lexists(policy):
        if dry_run:
            host.say(f"DRY RUN — would write the guard policy {policy}")
        else:
            host.write_bytes(policy, data)
            records[str(policy)] = {"before": None, "after": digest, "backup": None}
            host.ok(f"wrote the guard policy {policy}")
    for agent, path in configs:
        command = commands[agent]
        before, current = _read_config(path)
        rendered = render_config(agent, add_hook(agent, current, command))
        if before is not None and before.replace(b"\r\n", b"\n") == rendered.encode("utf-8"):
            host.ok(f"guard hook already current in {path}")
            continue
        if dry_run:
            host.say(f"DRY RUN — would register the guard hook in {path}")
            continue
        host.note_created(path, root)
        new_folder = not os.path.lexists(path.parent)
        saved = host.backup(path) if before is not None else None
        host.write_text(path, rendered)
        after = sha256(path.read_bytes())
        prior = records.get(str(path))
        if isinstance(prior, dict) and before is not None and sha256(before) == prior.get("after"):
            records[str(path)] = {**prior, "after": after}  # a re-pin over our own write keeps the original
        elif guard_handlers(agent, current):
            records.pop(str(path), None)  # the old bytes hold a guard hook: never restore them
        else:
            records[str(path)] = {"before": sha256(before) if before is not None else None, "after": after,
                                  "backup": saved.name if saved else None}
            if new_folder:
                records[str(path)]["created_folder"] = True  # removed again once it is empty
        host.ok(f"registered the guard hook in {path}")
    for agent, path in retired:
        _take_out(host, root, agent, path, records, dry_run)
    if not dry_run and records != recorded:
        host.record_state(root, STATE_KEY, records)


def _backup_bytes(path: Path, record: Any) -> bytes | None:
    name = record.get("backup") if isinstance(record, dict) else None
    # Only a sibling backup of this very file: the record must never point anywhere else.
    if not isinstance(name, str) or Path(name).name != name or not name.startswith(path.name + ".bak."):
        return None
    candidate = path.with_name(name)
    if candidate.is_symlink() or not candidate.is_file():
        return None
    return candidate.read_bytes()


def _take_out(host: Host, root: Path, agent: str, path: Path, records: dict[str, Any], dry_run: bool) -> None:
    """Take the guard hook out of one file: its earlier bytes back, the file deleted if the guard made
    it, or only the guard's entry removed when the file changed since."""
    try:
        current, data = _read_config(path)
        found = bool(guard_handlers(agent, data))
    except (GuardInstallError, ValueError) as exc:
        host.warn(f"guard hook not removed from {path}: {exc}. Remove its guard.py entry by hand.")
        return
    if not found:
        records.pop(str(path), None)
        return
    if dry_run:
        host.say(f"DRY RUN — would remove the guard hook from {path}")
        return
    record = records.pop(str(path), None)
    action = restore_action(record, current, _backup_bytes(path, record))
    if action == "restore":
        host.write_bytes(path, _backup_bytes(path, record) or b"")
        host.ok(f"restored {path} to its contents before the guard")
    elif action == "delete":
        host.remove_emptied(path, root, "{}\n")
        host.ok(f"removed {path}, which the guard created")
        folder = path.parent
        if record.get("created_folder") and folder.is_dir() and not folder.is_symlink() and not any(folder.iterdir()):
            folder.rmdir()
            host.ok(f"removed the empty folder {folder}, which the guard created")
    else:
        remaining, _ = remove_hook(agent, data)
        host.backup(path)
        if remaining:
            host.write_text(path, render_config(agent, remaining))
        else:
            host.remove_emptied(path, root, "{}\n")
        if record is not None:
            host.warn(f"{path} changed after the guard was installed, so only the guard's entry was removed")
        host.ok(f"removed the guard hook from {path}")


def remove(host: Host, *, root: Path, configs: Iterable[tuple[str, Path]], scope_configs: Iterable[tuple[str, Path]],
           dry_run: bool) -> bool:
    """Take the guard hook out of each configuration file, then the policy once no hook uses it.

    scope_configs are every file this scope's guard may use; the policy stays while one still has a
    guard hook (an uninstall of one agent leaves the others guarded). Returns whether one does."""
    records = _records(host, root)
    recorded = dict(records)
    for agent, path in configs:
        _take_out(host, root, agent, path, records, dry_run)
    policy = policy_path(root)
    still_used = []
    for agent, path in scope_configs:
        try:
            still_used += guard_handlers(agent, _read_config(path)[1])
        except (GuardInstallError, ValueError):
            continue
    if not still_used and not dry_run:
        for key in [key for key, record in records.items() if isinstance(record, dict) and record.get("shared")]:
            records.pop(key)  # the shared runtime stays: other installs may still run it
    if os.path.lexists(policy) and not still_used and not dry_run:
        record = records.pop(str(policy), None)
        if (isinstance(record, dict) and policy.is_file() and not policy.is_symlink()
                and sha256(policy.read_bytes()) == record.get("after")):
            policy.unlink()
            host.ok(f"removed the guard policy {policy}")
        else:
            host.warn(f"kept the guard policy {policy}: it differs from the one AgentSmith wrote")
    elif os.path.lexists(policy) and not still_used:
        host.say(f"DRY RUN — would remove the guard policy {policy} if it is unchanged")
    if not dry_run and records != recorded:
        host.record_state(root, STATE_KEY, records)
    return bool(still_used)


# --- doctor -----------------------------------------------------------------------------------------

def parse_version(text: str | None) -> tuple[int, int, int] | None:
    match = re.search(r"(\d+)\.(\d+)\.(\d+)", text or "")
    return (int(match.group(1)), int(match.group(2)), int(match.group(3))) if match else None


def claude_version_supported(text: str | None) -> bool | None:
    """True from Claude Code 2.1.295 on (onFailure), False before, None when unknown."""
    version = parse_version(text)
    return None if version is None else version >= CLAUDE_MIN_VERSION


def client_version(executable: str) -> str | None:
    """`<client> --version` from PATH, or None. Bounded, so doctor never waits on a client."""
    found = shutil.which(executable)
    if not found:
        return None
    try:
        result = subprocess.run([found, "--version"], capture_output=True, text=True, timeout=15, check=False,
                                encoding="utf-8", errors="replace")
    except (OSError, subprocess.SubprocessError):
        return None
    return (result.stdout or result.stderr).strip() or None


def _python_exists(python: str) -> bool:
    return os.path.isfile(python) if os.path.isabs(python) else shutil.which(python) is not None


def _command_findings(parsed: dict[str, str]) -> list[tuple[str, str, str]]:
    """Problems that make every guarded call fail (closed in Claude and FreeHand)."""
    repair = "Run `agentsmith install --with-guard` again (add --global for a user-wide guard)."
    findings = []
    if not _python_exists(parsed["python"]):
        findings.append(("guard-interpreter-missing", f"The guard's Python {parsed['python']} does not exist.", repair))
    script = Path(parsed["script"])
    for needed in (script, script.with_name("guard_core.py")):
        if not needed.is_file():
            findings.append(("guard-runtime-missing", f"The guard runtime file {needed} is missing.", repair))
    policy = Path(parsed["policy"]) if parsed["policy"] else None
    if policy is None or not policy.is_absolute() or not os.path.lexists(policy):
        findings.append(("guard-policy-missing", f"The guard policy {parsed['policy'] or '(none)'} is missing.", repair))
        return findings
    if policy.is_symlink() or not policy.is_file():
        findings.append(("guard-policy-invalid", f"The guard policy {policy} is not a regular file.", repair))
        return findings
    data = policy.read_bytes()
    if sha256(data) != parsed["sha256"].lower():
        findings.append(("guard-policy-hash-mismatch",
                         f"The guard policy {policy} changed after it was pinned, so the guard blocks every call.",
                         "If you changed it on purpose, run `agentsmith install --with-guard` to pin it; otherwise "
                         "restore it."))
    problem = policy_problem(data, policy)
    if problem:
        findings.append(("guard-policy-invalid", f"The guard policy {policy} is not valid: {problem}.",
                         "Fix the policy, or delete it and run `agentsmith install --with-guard`."))
    return findings


def runtime_findings(script: Path) -> tuple[list[tuple[str, str, str]], bool]:
    """What doctor says about the guard.py a hook runs, and whether that makes the guard broken."""
    repair = "Run `agentsmith install --with-guard` again (add --global for a user-wide guard)."
    layout = _runtime_layout(script)
    if layout == "project":
        return [("guard-runtime-in-project", f"The guard hook runs {script}, in a folder the agent's sandbox may "
                 "write. A command the guard misses could replace it, and the next hook would run that code "
                 "outside the sandbox.", repair + " The hook then runs a copy in ~/.agentsmith/guard/.")], False
    if layout != "home" or not all((script.parent / name).is_file() for name in RUNTIME_NAMES):
        return [], False  # a missing file is reported as guard-runtime-missing
    try:
        digest = runtime_digest(script.parent)
    except OSError:
        return [], False
    if digest != script.parent.name:
        return [("guard-runtime-altered", f"The guard runtime in {script.parent} changed after it was installed, "
                 "so the hook may not run AgentSmith's guard.", repair + " It writes the files back.")], True
    here = Path(__file__).resolve().parent
    if all((here / name).is_file() for name in RUNTIME_NAMES) and runtime_digest(here) != digest:
        return [("guard-runtime-outdated", f"The guard hook runs the runtime in {script.parent}, not the one "
                 "this AgentSmith ships.", repair)], False
    return [], False


def inspect(agent: str, sources: Iterable[Path], *, recorded: bool,
            version: "str | Callable[[], str | None] | None" = None) -> dict[str, Any]:
    """The guard's state for one agent across its configuration files.

    state: "active", "broken" (every call fails or the hook cannot run), "missing" (selected but no
    hook found) or "absent". findings are (code, message, recommendation) triples. version may be a
    callable, so the client is asked only when a guard hook exists."""
    hooks: list[dict[str, Any]] = []
    findings: list[tuple[str, str, str]] = []
    broken = False
    paths = [Path(path) for path in sources]
    for path in paths:
        try:
            handlers = guard_handlers(agent, _read_config(path)[1])
        except (GuardInstallError, ValueError, OSError) as exc:
            findings.append(("guard-config-unreadable", f"{path} cannot be read: {exc}.", "Fix the file's JSON."))
            continue
        for group, handler in handlers:
            parsed = parse_command(handler.get("command")) or {}
            hooks.append({"path": str(path), "policy": parsed.get("policy", ""), "adapter": parsed.get("adapter", "")})
            problems = _command_findings(parsed)
            runtime_notes, altered = runtime_findings(Path(parsed.get("script", "")))
            broken |= bool(problems) or altered
            findings += problems + runtime_notes
            matcher = group.get("matcher") if isinstance(group, dict) else None
            if agent in ("claude", "codex") and matcher not in (None, "", "*"):
                findings.append(("guard-hook-matcher", f"The guard hook in {path} has matcher {matcher!r}, so some "
                                 "tools are not checked.", "Run `agentsmith install --with-guard` again."))
            if agent == "claude" and handler.get("onFailure") != "block":
                findings.append(("guard-hook-fails-open", f"The guard hook in {path} has no \"onFailure\": \"block\", "
                                 "so Claude Code runs the tool when the hook cannot start or times out.",
                                 "Run `agentsmith install --with-guard` again."))
    if hooks and agent == "claude":
        version = version() if callable(version) else version
        supported = claude_version_supported(version)
        if supported is False:
            findings.append(("guard-client-too-old", f"Claude Code {version} ignores \"onFailure\": \"block\" (it needs "
                             "2.1.295 or newer), so a guard that cannot start lets the call through.",
                             "Update Claude Code."))
        elif supported is None:
            findings.append(("guard-client-version-unknown", "The Claude Code version could not be read, so doctor "
                             "cannot tell whether a guard that cannot start blocks the call (2.1.295 or newer).",
                             "Run `claude --version` and update Claude Code if it is older."))
    if hooks and agent == "codex":
        findings.append(("guard-codex-trust-review", "Codex skips a new or changed hook until the person trusts it in "
                         "`/hooks`, and reads project hooks only in a trusted project.",
                         "For a project guard, trust the project in Codex first; then run /hooks and trust the "
                         "AgentSmith guard entry. Until both are done, Codex runs without the guard."))
        findings.append(("guard-codex-fail-open", "Codex runs the tool when a hook errors or answers in a way it does "
                         "not support; only exit 2 from the guard blocks. Hosted tools such as web search are not "
                         "checked.", "Keep the Codex sandbox on; the guard is a tripwire, the sandbox is the boundary."))
    if not hooks and recorded:
        findings.append(("guard-hook-missing", f"The guard is selected for {agent}, but no guard hook was found in "
                         + ", ".join(str(path) for path in paths) + ".",
                         "Run `agentsmith install --with-guard` again, or --without-guard to deselect it."))
    state = "broken" if broken else ("active" if hooks else ("missing" if recorded else "absent"))
    return {"state": state, "paths": [str(path) for path in paths], "hooks": hooks, "findings": findings}
