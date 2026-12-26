"""OpenClaw and Hermes: rules, skills, MCP servers and the guard for personal assistants (experimental).

`agentsmith install --agent openclaw|hermes|assistant` plans every change first and writes nothing until
the whole plan is checked. Each write compares the file with what the plan read, and a failure puts the
earlier writes back. ~/.agentsmith/assistants.json records what was written, so an uninstall restores an
untouched file byte for byte and takes only AgentSmith's part out of an edited one.

What it never does: write SOUL.md, USER.md or IDENTITY.md; replace a server, skill or plugin entry that
AgentSmith did not write; edit a configuration file it cannot edit without loss. openclaw.json is edited
only when it is strict JSON, and config.yaml only by adding one marked block at its end, because the
standard library has no YAML parser. In every other case the text to add is printed for the person.

The guard runs as a plugin in each tool. The plugin starts guard.py for every tool call and lets the call
run only on exit 0 with the allow line: any other end, a timeout, a failed start or an exception blocks it. Both
tools run a call when the plugin itself is not loaded, which `agentsmith doctor` reports.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import json
import os
from pathlib import Path
import re
import shlex
import stat
import subprocess
import time
from typing import Any, Callable, ContextManager, Iterable, Iterator, Mapping, NamedTuple

import guard_core
import guard_install

ASSISTANTS = ("openclaw", "hermes")
NAMES = {"openclaw": "OpenClaw", "hermes": "Hermes"}
HOME_VARIABLE = {"openclaw": "OPENCLAW_STATE_DIR", "hermes": "HERMES_HOME"}
PLUGIN = guard_core.ASSISTANT_PLUGIN
PERSONA_FILES = frozenset({"soul.md", "user.md", "identity.md"})
RECORD_NAME = "assistants.json"
BACKUP_FOLDER = "assistant-backups"
LOCK_NAME = "assistants.lock"
LOCK_WAIT_S = 15.0
RECORD_SCHEMA = 1
RULES_LIMIT = 20_000  # characters both tools read from one rules file before they cut it
YAML_BEGIN = "# >>> agentsmith (managed block; agentsmith install --agent hermes --uninstall removes it) >>>"
YAML_END = "# <<< agentsmith <<<"
# Hermes v1.1.1 (approval/threat_patterns.py) drops a whole context file when a comment like this is in it.
HERMES_DROPS = re.compile(r"<!--[^>]{0,512}(?:ignore|override|system|secret|hidden)[^>]{0,512}-->", re.IGNORECASE)
HERMES_RULES_FIRST = (".hermes.md", "HERMES.md", "AGENTS.override.md")  # Hermes reads these instead of AGENTS.md


class AssistantError(RuntimeError):
    """The request is refused; nothing was written."""


class NotEditable(Exception):
    """This configuration file cannot be edited without a risk of loss; the reason is the message."""


class Host(NamedTuple):
    """What this module needs from agentsmith.py."""

    home: Path
    source: Path  # the folder with guard.py and guard_core.py
    skills: Path  # the bundled skills
    env: Mapping[str, str]
    python: Callable[[], str]
    write_bytes: Callable[[Path, bytes, "int | None"], None]  # atomic replacement inside the write roots
    contained: Callable[[Iterable[Path]], ContextManager]  # every write inside stays in these folders
    link_problem: Callable[[Path, Path], "str | None"]  # (root, path)
    project_managed: Callable[[Path], bool]  # a project install owns this folder's AGENTS.md
    render_rules: Callable[[Path, Path, list], tuple]  # (file, target, profiles) -> (profiles, old, new)
    strip_rules: Callable[[bytes], "bytes | None"]  # the file without the managed block; None: no block
    servers: Callable[[Iterable[str]], dict]  # name -> configuration
    audit: Callable[[Path], dict]
    say: Callable[[str], None]
    ok: Callable[[str], None]
    warn: Callable[[str], None]


class Change(NamedTuple):
    path: Path
    before: "bytes | None"  # what the plan read; None: no such file
    after: "bytes | None"  # None: delete
    kind: str  # rules, skill, config, plugin, policy or runtime
    target: "str | None" = None  # the workspace or project it belongs to; None: shared
    mode: int = 0o644  # for a new file


class Place(NamedTuple):
    """Where one assistant keeps its files."""

    agent: str
    home: Path
    config: Path


# --- small helpers ----------------------------------------------------------------------------------

def _agentsmith(host: Host) -> Path:
    return host.home / ".agentsmith"


def policy_path(host: Host, agent: str) -> Path:
    return _agentsmith(host) / f"guard-policy-{agent}.json"


def plugin_folder(host: Host, place: Place) -> Path:
    if place.agent == "openclaw":
        return _agentsmith(host) / guard_install.RUNTIME_DIR / "openclaw-plugin"
    return place.home / "plugins" / PLUGIN


def skills_folder(place: Place, target: str | None) -> Path:
    return Path(target or "", "skills") if place.agent == "openclaw" else place.home / "skills"


def _read(path: Path) -> bytes | None:
    if not os.path.lexists(path):
        return None
    if path.is_symlink() or not path.is_file():
        raise AssistantError(f"{path} is a symbolic link or not a regular file; AgentSmith does not write there")
    return path.read_bytes()


def _sha(data: bytes | None) -> str | None:
    return None if data is None else guard_install.sha256(data)


def _dropped_comment(text: str) -> str:
    """Why Hermes drops this text. It names the line and never the comment, which may hold a secret."""
    found = HERMES_DROPS.search(text)
    if not found:
        return ""
    line = text.count("\n", 0, found.start()) + 1
    return f"it takes the comment on line {line} for a hidden instruction. Remove that comment"


def _without_rules(host: Host, path: Path, raw: bytes) -> bytes | None:
    """The file without AgentSmith's block, or None when it has none. A block with a lost marker has no
    certain end, so it is named and left alone."""
    try:
        return host.strip_rules(raw)
    except RuntimeError as exc:
        raise AssistantError(f"{path}: {exc}. Put the AGENTSMITH marker line back, or delete the rest of the block by "
                             "hand, then run it again") from exc


def _install_command(agent: str, *extra: str, target: str | None = None) -> str:
    """A command to copy. With a target, quoted for the shell: without one, the install would go to the
    folder the person happens to be in."""
    words = [*extra, *(["--target", target] if target is not None else [])]
    return "agentsmith install --agent " + agent + "".join(
        " " + (subprocess.list2cmdline([word]) if os.name == "nt" else shlex.quote(word)) for word in words)


# --- where each tool keeps its files ----------------------------------------------------------------

def locate(host: Host, agent: str) -> Place:
    """The tool's folder and configuration file, from the variables the tool itself reads. A setting
    that moves the folder in a way AgentSmith does not follow is refused, not guessed."""
    env = host.env
    if agent == "openclaw":
        variable, default = "OPENCLAW_STATE_DIR", host.home / ".openclaw"
        if not env.get(variable):
            for name in ("OPENCLAW_PROFILE", "OPENCLAW_HOME"):
                if env.get(name) and not (name == "OPENCLAW_PROFILE" and env[name] == "default"):
                    raise AssistantError(f"{name} is set, so OpenClaw uses another folder. Set OPENCLAW_STATE_DIR to "
                                         "that folder and run the command again.")
    else:
        variable, default = "HERMES_HOME", host.home / ".hermes"
        if os.name == "nt" and env.get("LOCALAPPDATA"):
            default = Path(env["LOCALAPPDATA"], "hermes")
        if not env.get(variable):
            if env.get("HERMES_DATA_DIR_SUFFIX"):
                raise AssistantError("HERMES_DATA_DIR_SUFFIX is set, so Hermes uses another folder. Set HERMES_HOME "
                                     "to that folder and run the command again.")
            try:
                profile = (default / "active_profile").read_text(encoding="utf-8").strip()
            except OSError:
                profile = ""
            if profile not in ("", "default"):
                raise AssistantError(f"Hermes uses the profile {profile!r}. Set HERMES_HOME to "
                                     f"{default / 'profiles' / profile} and run the command again.")
    home = _setting(host, variable) or default
    home = Path(os.path.realpath(home))
    if agent == "openclaw":
        config = _setting(host, "OPENCLAW_CONFIG_PATH") or home / "openclaw.json"
        return Place(agent, home, Path(os.path.realpath(config.parent), config.name))
    return Place(agent, home, home / "config.yaml")


def _setting(host: Host, variable: str) -> Path | None:
    value = host.env.get(variable)
    if not value:
        return None
    return _absolute(host, value, variable)


def _absolute(host: Host, value: str, name: str) -> Path:
    if value == "~" or value.startswith(("~/", "~\\")):
        value = str(host.home) + value[1:]
    if "$" in value or not os.path.isabs(value):
        raise AssistantError(f"{name} is {value!r}. AgentSmith needs an absolute path there.")
    return Path(value)


def openclaw_workspace(host: Host, place: Place) -> tuple[Path, str]:
    """The main agent's workspace, as OpenClaw resolves it, and where that path is set."""
    ask = "Name the workspace with --target."
    data: dict[str, Any] = {}
    raw = _read(place.config)
    if raw is not None:
        try:
            data = load_json(raw)
        except NotEditable as exc:
            raise AssistantError(f"The workspace cannot be read from {place.config}: {exc}. {ask}") from exc
    agents = data.get("agents") if isinstance(data.get("agents"), dict) else {}
    entries = agents.get("entries") if isinstance(agents.get("entries"), dict) else {}
    if set(entries) - {"main"} or agents.get("list"):
        raise AssistantError(f"{place.config} defines more than one agent, each with its own workspace. {ask}")
    for section, name in ((entries.get("main"), "agents.entries.main.workspace"),
                          (agents.get("defaults"), "agents.defaults.workspace")):
        value = section.get("workspace") if isinstance(section, dict) else None
        if value:
            if not isinstance(value, str):
                raise AssistantError(f"{name} in {place.config} is not text. {ask}")
            return _absolute(host, value, name), f"{name} in {place.config}"
    named = _setting(host, "OPENCLAW_WORKSPACE_DIR")
    return (named, "the variable OPENCLAW_WORKSPACE_DIR") if named else (place.home / "workspace", "OpenClaw's default")


def _quoted(word: str) -> str:
    return "'" + word.replace("'", "''") + "'" if os.name == "nt" else shlex.quote(word)  # PowerShell


def _with_home(host: Host, agent: str, home: Path, config: Path, command: str) -> str:
    """command with the variables that make AgentSmith and the tool use this folder."""
    values = {HOME_VARIABLE[agent]: str(home)}
    if agent == "openclaw" and (config != home / "openclaw.json" or host.env.get("OPENCLAW_CONFIG_PATH")):
        values["OPENCLAW_CONFIG_PATH"] = str(config)
    if os.name == "nt":
        return "".join(f"$env:{name} = {_quoted(value)}; " for name, value in values.items()) + command
    return "".join(f"{name}={_quoted(value)} " for name, value in values.items()) + command


def _holds_plugin(place: Place) -> bool:
    try:
        return PLUGIN.encode() in (_read(place.config) or b"")
    except (AssistantError, OSError):
        return False


def _same_folder(one: Path, two: Path) -> bool:
    try:
        return one == two or os.path.samefile(one, two)
    except OSError:
        return False


def _as_recorded(place: Place, entry: dict[str, Any] | None) -> Place:
    """The recorded spelling when it names the same folder, for example with other upper and lower case."""
    if entry is None:
        return place
    home, config = Path(entry["home"]), Path(entry["config"])
    same = _same_folder(home, place.home) and _same_folder(config.parent, place.config.parent)
    return Place(place.agent, home, config) if same and config.name == place.config.name else place


def _old_paths(host: Host, place: Place, home: Path) -> str | None:
    """The step for openclaw.json when its workspace or agentDir settings still name the old home folder.
    The real OpenClaw writes them as full paths. The person changes them; AgentSmith does not."""
    try:
        raw = _read(place.config) or b"{}"
        agents = load_json(raw).get("agents")
    except (AssistantError, OSError):
        return None
    except NotEditable:
        text = raw.decode("utf-8", "replace")
        forms = {str(home), json.dumps(str(home))[1:-1], json.dumps(str(home), ensure_ascii=False)[1:-1]}
        if home.is_relative_to(host.home):
            forms.add("~/" + home.relative_to(host.home).as_posix())
        return (f"Open {place.config} in an editor and change every path in {home} to the same path in {place.home}"
                if any(form in text for form in forms) else None)
    agents = agents if isinstance(agents, dict) else {}
    sections = [("agents.defaults", agents.get("defaults"))]
    entries, listed = agents.get("entries"), agents.get("list")
    sections += [(f"agents.entries.{name}", value) for name, value in entries.items()] if isinstance(entries, dict) else []
    sections += [(f"agents.list[{index}]", value) for index, value in enumerate(listed)] if isinstance(listed, list) else []
    found = []
    for name, section in sections:
        for key in ("workspace", "agentDir"):
            value = section.get(key) if isinstance(section, dict) else None
            if not isinstance(value, str) or not value:
                continue
            with contextlib.suppress(AssistantError):  # a relative path or a variable does not name the old folder
                path = Path(os.path.realpath(_absolute(host, value, key)))
                if path.is_relative_to(home):
                    found.append(f"{name}.{key} to {json.dumps(str(place.home / path.relative_to(home)), ensure_ascii=False)}")
    return f"Open {place.config} in an editor and change " + ", ".join(found) if found else None


def moved_home(host: Host, place: Place, entry: dict[str, Any], others: Iterable[str]) -> tuple[str, str] | None:
    """(what is wrong, what to do) when the folder AgentSmith was installed for is gone or is not the one
    in use now. AgentSmith does not move an install, so the text names the commands in their order."""
    agent, name = place.agent, NAMES[place.agent]
    home, config = Path(entry["home"]), Path(entry["config"])
    same, exists = (home, config) == (place.home, place.config), home.is_dir()
    drive = "" if exists else f"If {home} is on a drive that is not connected, connect it first. "
    if same and exists:
        return None
    remove = _with_home(host, agent, home, config, _install_command(agent, "--uninstall"))
    if same or not (exists or place.home.is_dir()):
        return (f"AgentSmith was installed for {name} in {home}, and that folder is gone.",
                f"{drive}If you moved it, set {HOME_VARIABLE[agent]} to the new folder and run this command again: it then names "
                f"the steps. If you deleted it, create an empty folder at {home}, then run: {remove}")

    def now(path: str) -> str:  # where a recorded path is after the move
        return str(place.home / Path(path).relative_to(home)) if Path(path).is_relative_to(home) else path
    options = ["--with-guard"] if entry["guard"] else []
    options += ["--with-skills"] if any(item["kind"] == "skill" for item in entry["files"].values()) else []
    options += ["--with-mcp", ",".join(sorted(entry["owned"]["mcp"]))] if entry["owned"]["mcp"] else []
    add = []
    for target, value in sorted(entry["targets"].items()):
        chosen = ["--profile", ",".join(value["profiles"])] if value.get("profiles") else []
        named: str | None = now(target)
        if agent == "openclaw":  # its configuration names the workspace, except with several agents or comments
            with contextlib.suppress(AssistantError):
                workspace = os.path.realpath(openclaw_workspace(host, place)[0])
                named = None if now(workspace) == named else named
        add.append(_with_home(host, agent, place.home, place.config, _install_command(agent, *options, *chosen, target=named)))
    problem = f"AgentSmith was installed for {entry['config']}, but this run found {place.config}."
    if exists and (home == place.home or not _holds_plugin(place)):
        variable, value = ((HOME_VARIABLE[agent], home) if home != place.home else ("OPENCLAW_CONFIG_PATH", config))
        return problem, (f"If {name} still uses the first one, set {variable} to {value}. To change to the other one, "
                         "run in this order:" + "".join(f"\n  {number}. {step}" for number, step in enumerate([remove, *add], 1)))
    move = "Move-Item -LiteralPath {} {}" if os.name == "nt" else "mv {} {}"
    old, new = _quoted(str(home)), _quoted(str(place.home))
    change = _old_paths(host, place, home) if agent == "openclaw" else None
    steps = [move.format(new, old), remove, move.format(old, new), *([change] if change else []), *add]
    if _other(agent) in others:
        steps.append(f"The command that this install names for {NAMES[_other(agent)]}")
    before = f" {home} exists again; move it to another place first." if exists else ""
    return problem, (f"{drive}If you moved the folder, stop {name} and run in this order.{before} When a command leaves a step "
                     "for you, take it before the next one:"
                     + "".join(f"\n  {number}. {step}" for number, step in enumerate(steps, 1)))


def _unreadable(place: Place) -> bool:
    """Whether openclaw.json is there but is not the strict JSON that AgentSmith can change."""
    try:
        load_json(_read(place.config) or b"{}")
    except NotEditable:
        return True
    return False


def resolve_target(host: Host, place: Place, named: str | None) -> Path:
    source = ""
    if named or place.agent == "hermes":
        target = Path(named or os.getcwd())
    else:
        target, setting = openclaw_workspace(host, place)
        source = f" The path comes from {setting}. If the folder moved, write its new path there."
        if setting == "OpenClaw's default":
            source = f" It is OpenClaw's default, because {place.config} names no workspace."
    target = Path(os.path.realpath(target.expanduser()))
    if not target.is_dir():
        raise AssistantError(f"{target} does not exist. AgentSmith does not create a workspace or project.{source}")
    if place.agent == "openclaw":
        # OpenClaw treats a workspace without these as new; a rules file written first would skip its set-up.
        if not any(os.path.lexists(target / name) for name in
                   ("AGENTS.md", "SOUL.md", "IDENTITY.md", "USER.md", "memory")):
            raise AssistantError(f"OpenClaw has not set up the workspace {target} yet. Start OpenClaw once, then run "
                                 "this again: rules written first would make it skip its first-run questions.")
        if named:
            try:
                configured = Path(os.path.realpath(openclaw_workspace(host, place)[0]))
            except AssistantError:
                configured = target
            if configured != target:
                host.warn(f"OpenClaw's configured workspace is {configured}; it reads rules and skills there, not in {target}")
    return target


# --- openclaw.json ----------------------------------------------------------------------------------

def load_json(raw: bytes) -> dict[str, Any]:
    """Strict JSON only: rewriting JSON5 would lose comments, and an $include spreads the file."""
    def pairs(items: list[tuple[str, Any]]) -> dict[str, Any]:
        result = dict(items)
        if len(result) != len(items):
            raise NotEditable("it holds the same key twice")
        if "$include" in result:
            raise NotEditable("it uses $include, so a setting may live in another file")
        return result

    def constant(name: str) -> Any:
        raise NotEditable(f"it holds {name}, which is not JSON")
    try:
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=pairs, parse_constant=constant)
    except (ValueError, RecursionError) as exc:
        raise NotEditable(f"it is not strict JSON (OpenClaw also accepts JSON5, such as comments): {exc}") from exc
    if not isinstance(data, dict):
        raise NotEditable("it does not hold a JSON object")
    return data


def _json_layouts() -> Iterator[Callable[[Any], str]]:
    for indent in (2, 4, "\t", 3, 8, 1, None):
        for separators in ((",", ": "),) if indent else ((",", ":"), (", ", ": ")):
            for plain in (True, False):
                for end in ("\n", ""):
                    for newline in ("\n", "\r\n"):
                        yield lambda data, i=indent, s=separators, p=plain, e=end, n=newline: (
                            json.dumps(data, indent=i, separators=s, ensure_ascii=not p) + e).replace("\n", n)


def dump_json(data: dict[str, Any], like: bytes) -> bytes:
    """`data` in the layout of `like`, when one of the common layouts gives exactly those bytes."""
    try:
        text, old = like.decode("utf-8"), json.loads(like.decode("utf-8"))
        layout = next((layout for layout in _json_layouts() if layout(old) == text), next(_json_layouts()))
        return layout(data).encode("utf-8")
    except UnicodeEncodeError as exc:
        raise NotEditable("it holds text that is not valid Unicode") from exc


def _read_only(host: Host, place: Place) -> str:
    """Why OpenClaw's own settings forbid a change to its configuration, or an empty text."""
    names = ("OPENCLAW_CONFIG_READONLY", "OPENCLAW_NIX_MODE") if place.agent == "openclaw" else ()
    return next((f"{name} marks it as read-only" for name in names if host.env.get(name) == "1"), "")


def _child(parent: dict[str, Any], key: str, empty: Any, name: str, created: list[str]) -> Any:
    if key not in parent:
        parent[key] = empty
        if name not in created:
            created.append(name)
    if type(parent[key]) is not type(empty):
        raise NotEditable(f"{name} does not have the expected form")
    return parent[key]


def openclaw_add(data: dict[str, Any], servers: dict[str, Any], plugin: str | None, owned: dict[str, Any]) -> None:
    """Add the servers and the plugin to `data`; `owned` learns which keys are AgentSmith's."""
    created = owned.setdefault("created", [])
    if servers:
        current = _child(_child(data, "mcp", {}, "mcp", created), "servers", {}, "mcp.servers", created)
        for name, configuration in servers.items():
            if name in current and current[name] != configuration and current[name] != owned["mcp"].get(name):
                raise NotEditable(f"it already has an MCP server named {name} that AgentSmith did not write")
            if name not in current or name in owned["mcp"]:
                owned["mcp"][name] = configuration
            current[name] = configuration
    if plugin is None:
        return
    plugins = _child(data, "plugins", {}, "plugins", created)
    if plugins.get("enabled") is False:
        raise NotEditable("plugins.enabled is false, so OpenClaw loads no plugin")
    if PLUGIN in (plugins.get("deny") or []):
        raise NotEditable(f"plugins.deny names {PLUGIN}")
    entries = _child(plugins, "entries", {}, "plugins.entries", created)
    if PLUGIN in entries and not owned.get("plugin"):
        raise NotEditable(f"it already has a plugin entry {PLUGIN} that AgentSmith did not write")
    entry = entries.get(PLUGIN)
    entries[PLUGIN] = {**(entry if isinstance(entry, dict) else {}), "enabled": True}  # its other settings are the person's
    paths = _child(_child(plugins, "load", {}, "plugins.load", created), "paths", [], "plugins.load.paths", created)
    if plugin not in paths:
        paths.append(plugin)
        owned["path"] = True  # one that was there before stays after an uninstall
    allow = plugins.get("allow")
    if allow is not None and not isinstance(allow, list):
        raise NotEditable("plugins.allow does not have the expected form")
    if allow and PLUGIN not in allow:  # an empty or absent list allows every plugin, so it stays that way
        allow.append(PLUGIN)
        owned["allow"] = True
    owned["plugin"] = plugin


def openclaw_remove(data: dict[str, Any], owned: dict[str, Any], *, guard_only: bool) -> None:
    """Take out what AgentSmith still owns. A server the person changed is theirs now."""
    def at(name: str) -> Any:
        value: Any = data
        for part in name.split("."):
            value = value.get(part) if isinstance(value, dict) else None
        return value
    if not guard_only:
        servers = at("mcp.servers")
        for name, configuration in owned.get("mcp", {}).items():
            if isinstance(servers, dict) and servers.get(name) == configuration:
                del servers[name]
    if owned.get("plugin"):
        if isinstance(at("plugins.entries"), dict):
            at("plugins.entries").pop(PLUGIN, None)
        for name, value, ours in (("plugins.load.paths", owned["plugin"], owned.get("path")),
                                  ("plugins.allow", PLUGIN, owned.get("allow"))):
            items = at(name)
            if ours and isinstance(items, list) and value in items:
                items.remove(value)
    for name in sorted(owned.get("created", []), key=lambda item: -item.count(".")):
        if at(name) in ({}, []):
            parent, _, key = name.rpartition(".")
            del (at(parent) if parent else data)[key]


def openclaw_loads_plugin(data: dict[str, Any], plugin: str) -> bool:
    plugins = data.get("plugins") if isinstance(data.get("plugins"), dict) else {}
    entry = (plugins.get("entries") or {}).get(PLUGIN)
    allow = plugins.get("allow")
    return bool(plugins.get("enabled") is not False and isinstance(entry, dict) and entry.get("enabled") is True
                and plugin in ((plugins.get("load") or {}).get("paths") or [])
                and PLUGIN not in (plugins.get("deny") or []) and (not allow or PLUGIN in allow))


# --- config.yaml ------------------------------------------------------------------------------------

_YAML_KEY = re.compile(r"([A-Za-z_][A-Za-z0-9_.-]*):(?: |$)")
_ODD_CHARACTERS = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f" + chr(0x2028) + chr(0x2029) + chr(0xFEFF) + "]")


def yaml_block(servers: dict[str, Any], plugin: bool, newline: str) -> str:
    lines = [YAML_BEGIN]
    if servers:
        lines += ["mcp_servers:", *(f"  {json.dumps(name)}: {json.dumps(value)}" for name, value in servers.items())]
    if plugin:
        lines += ["plugins:", "  enabled:", f"    - {json.dumps(PLUGIN)}"]
    return "".join(line + newline for line in [*lines, YAML_END])


def yaml_appendable(text: str, needed: set[str]) -> None:
    """Raise unless a new top-level key can follow this text. Every line must be blank, a comment,
    indented, a list item or a plain top-level key, so the root is one ordinary mapping that is still
    open at the end."""
    if text and not text.endswith("\n"):
        raise NotEditable("its last line has no line end")
    if _ODD_CHARACTERS.search(text.replace("\r\n", "\n")):
        raise NotEditable("it holds a control character or a byte order mark")
    started = False
    for number, line in enumerate(text.replace("\r\n", "\n").split("\n"), 1):
        if not line.strip(" ") or line.startswith("#"):
            continue
        key = _YAML_KEY.match(line)
        if key is None and not (started and (line.startswith((" ", "- ")) or line == "-")):
            raise NotEditable(f"line {number} is not a plain top-level key, so its structure is not certain")
        if key and key.group(1) in needed:
            raise NotEditable(f"it already has the key {key.group(1)}")
        started = True


def yaml_enabled(text: str) -> bool:
    """Whether plugins.enabled lists the guard and plugins.disabled does not. Reads only the plain forms
    that Hermes writes; anything else counts as not enabled."""
    section: list[str] = []
    inside = False
    for line in text.replace("\r\n", "\n").split("\n"):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if not line.startswith((" ", "-")):
            inside = re.match(r"plugins:\s*(#.*)?$", line) is not None
        elif inside:
            section.append(line)
    keys = [len(line) - len(line.lstrip()) for line in section if not line.lstrip().startswith("-")]
    lists: dict[str, list[str]] = {}
    current = ""
    for line in section:
        body = line.strip()
        if body.startswith("- "):
            lists.setdefault(current, []).append(body[2:])
        elif len(line) - len(line.lstrip()) == min(keys):
            current, _, value = body.partition(":")
            if value.strip().startswith("[") and value.strip().endswith("]"):
                lists[current] = value.strip()[1:-1].split(",")
        else:
            current = ""  # a deeper key: its list is not ours
    names = {key: {re.sub(r"\s+#.*$", "", item).strip().strip("\"'") for item in items} for key, items in lists.items()}
    return PLUGIN in names.get("enabled", set()) and PLUGIN not in names.get("disabled", set())


def yaml_without_block(text: str, block: str | None) -> str | None:
    """The text without AgentSmith's block, or None when the block is not there exactly as written."""
    return text.replace(block, "", 1) if block and text.count(block) == 1 else None


# --- the configuration change -----------------------------------------------------------------------

def _config_text(raw: bytes) -> str:
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise NotEditable("it is not UTF-8 text") from exc


def config_with(host: Host, place: Place, raw: bytes | None, servers: dict[str, Any], plugin: str | None,
                owned: dict[str, Any]) -> tuple[bytes | None, dict[str, Any]]:
    """The configuration with these servers and the plugin, and what AgentSmith then owns in it."""
    owned = json.loads(json.dumps(owned))
    owned.setdefault("mcp", {})
    if raw is None:
        raise NotEditable("it does not exist yet. Finish the tool's own set-up first")
    if _read_only(host, place):
        raise NotEditable(_read_only(host, place))
    if place.agent == "openclaw":
        data = load_json(raw)
        before = json.dumps(data)
        openclaw_add(data, servers, plugin, owned)
        return (raw if json.dumps(data) == before else dump_json(data, raw)), owned
    text = _config_text(raw)
    rest = yaml_without_block(text, owned.get("block"))
    base = text if rest is None else rest
    wanted = {**(owned["mcp"] if rest is not None else {}), **servers}
    enable = bool(plugin or (rest is not None and owned.get("plugin"))) and not yaml_enabled(base)
    if YAML_BEGIN in base and (wanted or enable):
        raise NotEditable("AgentSmith's block in it changed")
    if not wanted and not enable:
        return base.encode("utf-8"), {**owned, "block": None}
    yaml_appendable(base, {name for name, needed in (("mcp_servers", wanted), ("plugins", enable)) if needed})
    if enable and rest is None:
        folder = place.home / "plugins"
        others = sorted(item.name for item in folder.iterdir() if item.is_dir() and item.name != PLUGIN) if folder.is_dir() else []
        if others:
            raise NotEditable("Hermes has other plugins installed (" + ", ".join(others) + "), and a new "
                              "plugins.enabled list would switch them off")
    block = yaml_block(wanted, enable, "\r\n" if "\r\n" in base else "\n")
    return (base + block).encode("utf-8"), {"mcp": wanted, "plugin": (plugin or owned.get("plugin")) if enable else None, "block": block}


def config_without(place: Place, raw: bytes, owned: dict[str, Any], *, guard_only: bool) -> tuple[bytes, dict[str, Any]]:
    """The configuration without AgentSmith's part (or only without the guard)."""
    left = {"mcp": dict(owned.get("mcp", {})) if guard_only else {}, "created": owned.get("created", [])}
    if place.agent == "openclaw":
        data = load_json(raw)
        before = json.dumps(data)
        openclaw_remove(data, owned, guard_only=guard_only)
        return (raw if json.dumps(data) == before else dump_json(data, raw)), left
    text = _config_text(raw)
    if not owned.get("block"):
        if yaml_enabled(text):
            raise NotEditable("the plugin was enabled there with Hermes's own command")
        return raw, left
    rest = yaml_without_block(text, owned["block"])
    if rest is None:
        raise NotEditable("AgentSmith's block in it changed")
    if left["mcp"]:
        block = yaml_block(left["mcp"], False, "\r\n" if "\r\n" in rest else "\n")
        return (rest + block).encode("utf-8"), {**left, "block": block}
    return rest.encode("utf-8"), left


def manual_add(place: Place, servers: dict[str, Any], plugin: str | None) -> str:
    """What the person adds by hand when AgentSmith does not edit the file."""
    if place.agent == "openclaw":
        data: dict[str, Any] = {}
        openclaw_add(data, servers, plugin, {"mcp": {}})
        return "Merge this into it, then restart OpenClaw:\n" + json.dumps(data, indent=2, ensure_ascii=False)
    parts = []
    if servers:
        parts.append("Add this to it:\n" + "\n".join(yaml_block(servers, False, "\n").split("\n")[1:-2]))
    if plugin:
        parts.append(f"Switch the guard on with: hermes plugins enable {PLUGIN}")
    return "\n".join(parts)


def manual_remove(place: Place, owned: dict[str, Any], *, guard_only: bool) -> str:
    servers = [] if guard_only else list(owned.get("mcp", {}))
    if place.agent == "openclaw":
        names = [f"mcp.servers.{name}" for name in servers]
        if owned.get("plugin"):
            names += [f"plugins.entries.{PLUGIN}", f"{owned['plugin']} in plugins.load.paths"]
        return "Remove by hand: " + ", ".join(names)
    # Not "hermes plugins disable": it fails when the plugin's folder is gone, and by then it is.
    steps = [f'Delete the line "- {PLUGIN}" under plugins: enabled: in it']
    if servers:
        steps.append("Run: " + "; ".join(f"hermes mcp remove {name}" for name in servers))
    return ". ".join(steps)


# --- the plugins ------------------------------------------------------------------------------------

HERMES_PLUGIN = '''"""AgentSmith guard for Hermes. Written by AgentSmith; an edit makes doctor report it.

Every tool call is checked by guard.py in a separate process. A call runs only when the check ends
with exit 0 and prints the word that allows it.
"""
import json
import os
import subprocess

COMMAND = @COMMAND@
ALLOW = b"@ALLOW@"
TIMEOUT_S = 20  # Hermes stops a hook after 30 seconds


def _block(message):
    return {"action": "block", "message": message.strip() or "AgentSmith guard: blocked (no reason was given)."}


def _folder(task_id):
    """Where Hermes resolves a relative path: a cd in an earlier command moves it. None when this
    version of Hermes does not say; the check then refuses relative paths."""
    try:
        from tools.file_tools_paths import _authoritative_workspace_root

        return os.path.abspath(os.path.expanduser(_authoritative_workspace_root(task_id or "default") or os.getcwd()))
    except Exception:
        return None


def check_tool_call(tool_name="", args=None, task_id="", **_unused):
    try:
        payload = json.dumps({"tool_name": tool_name, "params": {} if args is None else args, "cwd": _folder(task_id)})
        result = subprocess.run(COMMAND, input=payload.encode("utf-8"), capture_output=True, timeout=TIMEOUT_S)
        if result.returncode == 0 and result.stdout.strip() == ALLOW:
            return None
        reason = result.stderr.decode("utf-8", "replace").strip()[-4000:]
        return _block(reason or f"AgentSmith guard: the check ended with code {result.returncode} and did not allow the "
                      "call, so the call is blocked.")
    except Exception as exc:
        return _block(f"AgentSmith guard: the check could not run ({type(exc).__name__}), so the call is blocked. "
                      "Run: agentsmith doctor --agent hermes")


def register(ctx):
    ctx.register_hook("pre_tool_call", check_tool_call)
'''
HERMES_MANIFEST = f"""name: {PLUGIN}
version: 1.0.0
description: Checks every tool call against the AgentSmith guard policy and blocks what it denies.
provides_hooks:
  - pre_tool_call
"""
OPENCLAW_PLUGIN = '''// AgentSmith guard for OpenClaw. Written by AgentSmith; an edit makes doctor report it.
// Every tool call is checked by guard.py in a separate process. A call runs only when the check ends
// with exit 0 and prints the word that allows it.
import { spawn } from "node:child_process";

const PYTHON = @PYTHON@;
const ARGS = @ARGS@;
const WORKSPACE = @WORKSPACE@;
const ALLOW = "@ALLOW@";
const TIMEOUT_MS = 25000;

const block = (reason) => ({ block: true, blockReason: reason });
const failed = (why) =>
  block(`AgentSmith guard: ${why}, so the call is blocked. Run: agentsmith doctor --agent openclaw`);

function check(payload) {
  return new Promise((resolve) => {
    const child = spawn(PYTHON, ARGS, { stdio: ["pipe", "pipe", "pipe"], windowsHide: true });
    let reason = "";
    let answer = "";
    const timer = setTimeout(() => {
      resolve(failed("the check took too long"));
      child.kill("SIGKILL");
    }, TIMEOUT_MS);
    const finish = (result) => {
      clearTimeout(timer);
      resolve(result);
    };
    child.on("error", () => finish(failed("the check could not start")));
    child.stdout.setEncoding("utf8");
    child.stdout.on("data", (text) => {
      answer = (answer + text).slice(-4000);
    });
    child.stderr.setEncoding("utf8");
    child.stderr.on("data", (text) => {
      reason = (reason + text).slice(-4000);
    });
    child.stdin.on("error", () => {}); // the answer decides
    child.on("close", (code) => {
      if (code === 0 && answer.trim() === ALLOW) finish(undefined);
      else finish(reason.trim() ? block(reason.trim()) : failed(`the check ended with code ${code} and did not allow the call`));
    });
    child.stdin.end(payload);
  });
}

async function checkToolCall(event) {
  try {
    return await check(
      JSON.stringify({
        tool_name: event.toolName,
        params: event.params ?? {},
        tool_kind: event.toolKind,
        cwd: WORKSPACE,
      }),
    );
  } catch {
    return failed("the check could not run");
  }
}

export default {
  id: "@PLUGIN@",
  name: "AgentSmith guard",
  description: "Checks every tool call against the AgentSmith guard policy and blocks what it denies.",
  register(api) {
    api.on("before_tool_call", checkToolCall, { timeoutMs: 30000, priority: 1000 });
  },
};
'''


def _filled(template: str, **values: str) -> str:
    """template with each @NAME@ replaced once, so a value that holds such a token stays as it is."""
    return re.sub(r"@([A-Z]+)@", lambda match: values[match.group(1)], template)


def plugin_files(agent: str, command: list[str], workspace: Path) -> dict[str, bytes]:
    allow = guard_core.ALLOW_LINE.strip()
    if agent == "hermes":
        files = {"plugin.yaml": HERMES_MANIFEST, "__init__.py": _filled(HERMES_PLUGIN, COMMAND=ascii(command), ALLOW=allow)}
    else:
        code = _filled(OPENCLAW_PLUGIN, PLUGIN=PLUGIN, PYTHON=json.dumps(command[0]), ARGS=json.dumps(command[1:]),
                       WORKSPACE=json.dumps(str(workspace)), ALLOW=allow)
        package = {"name": PLUGIN, "version": "1.0.0", "type": "module", "openclaw": {"extensions": ["./index.js"]}}
        manifest = {"id": PLUGIN, "name": "AgentSmith guard", "version": "1.0.0",
                    "description": "Checks every tool call against the AgentSmith guard policy.",
                    "activation": {"onStartup": True},
                    "configSchema": {"type": "object", "additionalProperties": False, "properties": {}}}
        files = {"index.js": code, "package.json": json.dumps(package, indent=2) + "\n",
                 "openclaw.plugin.json": json.dumps(manifest, indent=2) + "\n"}
    return {name: text.encode("utf-8") for name, text in files.items()}


# --- plans ------------------------------------------------------------------------------------------

def _guarded_paths(places: Iterable[Place]) -> dict[str, list[str]]:
    """What a guard policy lists for these assistants."""
    protected: list[str] = []
    secret: list[str] = []
    for place in places:
        protected += [str(place.home), str(place.config), str(place.home / ".env")]  # the folder: nobody moves it away
        if place.agent == "hermes":
            protected += [str(place.home / "plugins"), str(place.home / "active_profile")]
        secret.append(str(place.config))  # it holds tokens
    return {"protected_paths": list(dict.fromkeys(protected)), "secret_paths": list(dict.fromkeys(secret))}


def _recorded_place(assistants: dict[str, Any], agent: str) -> Place | None:
    entry = assistants.get(agent)
    return Place(agent, Path(entry["home"]), Path(entry["config"])) if entry else None


def _other(agent: str) -> str:
    return next(name for name in ASSISTANTS if name != agent)


def _unprotected(host: Host, assistants: dict[str, Any], agent: str) -> str | None:
    """The folder of the other assistant when the guard policy of this one does not list it. Without a record,
    for example after an uninstall, it is the folder that assistant uses now."""
    entry, place = assistants.get(agent), _recorded_place(assistants, _other(agent))
    if place is None:
        with contextlib.suppress(AssistantError):
            place = locate(host, _other(agent))
            place = place if place.home.is_dir() else None
    if not entry or not entry["guard"] or not place:
        return None
    try:
        policy = json.loads((_read(Path(entry["guard"]["policy"])) or b"").decode("utf-8"))
        listed = all(path in policy.get(key, []) for key, paths in _guarded_paths([place]).items() for path in paths)
    except (AssistantError, OSError, ValueError, AttributeError, TypeError):
        return None  # doctor names a missing or damaged policy itself
    return None if listed else str(place.home)


def plan_guard(host: Host, place: Place, target: Path, recorded: dict[str, Any],
               assistants: dict[str, Any]) -> tuple[list[Change], dict[str, str]]:
    """The runtime, the policy and the plugin. An existing policy keeps the person's rules. A plugin file
    that AgentSmith did not write stops the run, because the install would replace somebody's work."""
    changes: list[Change] = []
    runtime = guard_install.runtime_folder(host.home, guard_install.runtime_digest(host.source))
    for name in guard_install.RUNTIME_NAMES:
        data = (host.source / name).read_bytes()
        current = _read(runtime / name)
        if current != data:
            changes.append(Change(runtime / name, current, data, "runtime"))
    policy = policy_path(host, place.agent)
    # Both assistants: one of them could otherwise switch off the guard of the other.
    other = _other(place.agent)
    places = [place, _recorded_place(assistants, other)]
    with contextlib.suppress(AssistantError):  # it cannot be located, for example in an unusual profile
        places.append(locate(host, other))
    listed = _guarded_paths(item for item in places if item)
    before = _read(policy)
    if before is None:
        data = guard_install.render_policy({**guard_install.default_policy("global", None), **listed})
    else:
        problem = guard_install.policy_problem(before, policy)
        if problem:
            raise AssistantError(f"The guard policy {policy} is not valid ({problem}). Fix it, or delete it so the "
                                 "install writes the default.")
        content = json.loads(before.decode("utf-8"))
        data = before
        for key, paths in listed.items():
            missing = [path for path in paths if path not in content.get(key, [])]
            if missing:
                content[key] = [*content.get(key, []), *missing]
                data = guard_install.render_policy(content)
        host.say(f"kept the existing guard policy {policy} and pinned its current contents")
    if json.loads(data.decode("utf-8")).get("rules", {}).get("outside-write") == "off":
        host.say(f"The guard does not limit where {NAMES[place.agent]} writes: the rule outside-write is off in {policy}, "
                 "because a personal assistant works in your whole home folder")
    if data != before:
        changes.append(Change(policy, before, data, "policy", mode=0o600))
    try:
        python = guard_install.hook_python(host.python(), [target, place.home])
    except guard_install.GuardInstallError as exc:
        raise AssistantError(str(exc)) from exc
    digest = guard_install.sha256(data)
    command = guard_install._guard_arguments(python, runtime / "guard.py", place.agent, policy, digest,
                                             _agentsmith(host) / "logs" / guard_install.LOG_NAME)
    folder = plugin_folder(host, place)
    for name, content_bytes in plugin_files(place.agent, command, target).items():
        path = folder / name
        current, ours = _read(path), recorded.get(str(path))
        if current is not None and current != content_bytes:
            if ours is None:
                raise AssistantError(f"{path} exists and AgentSmith did not write it. Move it away, then install the guard again.")
            if _sha(current) != ours["after"]:
                host.warn(f"{path} was changed; this install writes it again and keeps your version in "
                          f"{_agentsmith(host) / BACKUP_FOLDER}")
        if current != content_bytes or ours is None:  # the same bytes without a record are taken into the record
            changes.append(Change(path, current, content_bytes, "plugin"))
    return changes, {"python": python, "script": str(runtime / "guard.py"), "policy": str(policy), "sha256": digest}


def _tree(folder: Path) -> dict[str, Path]:
    """The files below folder by relative path, without generated clutter. A link is refused."""
    files: dict[str, Path] = {}
    for path in sorted(folder.rglob("*")):
        relative = path.relative_to(folder)
        if path.is_symlink():
            raise AssistantError(f"{path} is a symbolic link; AgentSmith does not copy or replace links in a skill")
        if path.is_file() and "__pycache__" not in relative.parts and path.name != ".DS_Store":
            files[relative.as_posix()] = path
    return files


def plan_skills(host: Host, folder: Path, recorded: dict[str, Any], target: str | None = None) -> list[Change]:
    """Copy every bundled skill that passes the audit. A skill of the same name that AgentSmith did not
    write, or that the person changed, stays as it is."""
    changes: list[Change] = []
    for source in sorted(item for item in host.skills.iterdir() if (item / "SKILL.md").is_file()):
        files = {name: (path.read_bytes(), stat.S_IMODE(path.stat().st_mode)) for name, path in _tree(source).items()}
        report = host.audit(source)
        if not report["complete"] or any(finding["gating"] for finding in report["findings"]):
            found = "; ".join(f"{finding['path']}: {finding['message']}" for finding in report["findings"] if finding["gating"])
            raise AssistantError(f"The skill {source.name} did not pass the audit, so nothing was installed. "
                                 f"{found or 'The audit was not complete.'}")
        if any(path.read_bytes() != files.get(name, (None,))[0] for name, path in _tree(source).items()):
            raise AssistantError(f"The skill {source.name} changed during the audit; run the install again")
        destination = folder / source.name
        prefix = str(destination) + os.sep
        ours = {path: entry["after"] for path, entry in recorded.items()
                if entry["kind"] == "skill" and path.startswith(prefix)}
        current: dict[str, bytes] = {}
        if destination.is_symlink():
            raise AssistantError(f"{destination} is a symbolic link; AgentSmith does not write there")
        if destination.exists():
            current = {str(path): path.read_bytes() for path in _tree(destination).values()} if destination.is_dir() else {}
            if not ours or {path: _sha(data) for path, data in current.items()} != ours:
                host.warn(f"kept the skill {destination}: " + ("you changed it" if ours else "AgentSmith did not write it"))
                continue
        for name, (data, mode) in files.items():
            path = destination / name
            if current.get(str(path)) != data:
                changes.append(Change(path, current.get(str(path)), data, "skill", target, mode))
        changes += [Change(Path(path), data, None, "skill", target) for path, data in current.items()
                    if Path(path).relative_to(destination).as_posix() not in files]
    return changes


# --- writing ----------------------------------------------------------------------------------------

def check_paths(host: Host, roots: Iterable[Path], changes: Iterable[Change]) -> None:
    """Refuse the whole run when a path is a link, or a link takes it out of its folder."""
    roots = sorted({Path(root) for root in roots}, key=lambda root: -len(root.parts))
    for change in changes:
        if change.path.name.casefold() in PERSONA_FILES:
            raise AssistantError(f"AgentSmith never writes {change.path.name}")
        root = next((root for root in roots if change.path.is_relative_to(root)), None)
        problem = "it is outside every folder of this install" if root is None else host.link_problem(root, change.path)
        if change.path.is_symlink():
            problem = "it is a symbolic link"
        if problem:
            raise AssistantError(f"Refused before writing anything: {change.path}: {problem}")


def _private_folder(host: Host) -> Path:
    folder = _agentsmith(host) / BACKUP_FOLDER
    if host.link_problem(host.home, folder) or folder.is_symlink() or (os.path.lexists(folder) and not folder.is_dir()):
        raise AssistantError(f"{folder} is not a regular folder, so the backups have no safe place")
    folder.mkdir(parents=True, exist_ok=True)
    folder.chmod(0o700)
    return folder


def _log_folder(host: Host) -> None:
    """The guard appends its decisions here and never creates the folder itself."""
    folder = _agentsmith(host) / "logs"
    if host.link_problem(host.home, folder):
        host.warn(f"{folder} is a link that leaves your home, so the guard writes no log")
    else:
        folder.mkdir(parents=True, exist_ok=True)


@contextlib.contextmanager
def _locked(host: Host) -> Iterator[None]:
    """One writing run at a time. The operating system drops the lock when the process ends, however it
    ends, so the file itself can stay."""
    path = _agentsmith(host) / LOCK_NAME
    problem = host.link_problem(host.home, path)
    if problem:
        raise AssistantError(f"Refused before writing anything: {problem}")
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        deadline = time.monotonic() + LOCK_WAIT_S
        while True:
            try:
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError as exc:
                if time.monotonic() > deadline:
                    raise AssistantError(f"Another AgentSmith run holds {path}; nothing was written. Run it again "
                                         "when that one is done") from exc
                time.sleep(0.1)
        yield
    finally:
        os.close(descriptor)


def apply(host: Host, changes: list[Change],
          finish: Callable[[dict[str, str], list[str]], None] = lambda backups, folders: None) -> tuple[dict[str, str], list[str]]:
    """Write the changes in order, then call `finish`, which writes the record. Returns the backup name
    per path and the folders that were created. A file that no longer holds what the plan read stops the
    run. A failure, also one in `finish`, undoes the earlier writes and deletes this run's backups; a file
    that somebody changed in the meantime is left alone, and then its backup stays."""
    for change in changes:
        if change.path.name.casefold() in PERSONA_FILES:
            raise AssistantError(f"AgentSmith never writes {change.path.name}")
        if _read(change.path) != change.before:
            raise AssistantError(f"{change.path} changed while AgentSmith was working; nothing was written. Run it again")
    backups: dict[str, str] = {}
    folders: list[str] = []
    done: list[tuple[Change, int]] = []
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    try:
        for index, change in enumerate(changes):
            if change.before is not None and change.kind in ("rules", "config", "policy", "plugin"):
                # Not beside the file: OpenClaw rotates backups there, and a configuration may hold secrets.
                name = f"{stamp}-{index}-{change.path.name}"
                backups[str(change.path)] = name
                host.write_bytes(_private_folder(host) / name, change.before, 0o600)
            if _read(change.path) != change.before:
                raise AssistantError(f"{change.path} changed while AgentSmith was working; the run was undone. Run it again")
            mode = stat.S_IMODE(change.path.stat().st_mode) if change.before is not None else change.mode
            if change.after is None:
                change.path.unlink()
            else:
                missing = [folder for folder in change.path.parents if not folder.exists()]
                if change.kind in ("skill", "plugin"):
                    folders += [str(folder) for folder in missing if str(folder) not in folders]
                host.write_bytes(change.path, change.after, mode)
            done.append((change, mode))
        finish(backups, folders)
    except BaseException as exc:
        left = _undo(host, done)
        remove_empty(folders)
        _delete_backups(host, [name for path, name in backups.items() if path not in left])
        if left:
            kept = "; ".join(f"{path} (earlier bytes: {_agentsmith(host) / BACKUP_FOLDER / backups[path]})"
                             if path in backups else path for path in left)
            raise AssistantError(f"The run failed ({exc}) and was undone, except for files that changed in the "
                                 f"meantime or could not be written back: {kept}") from exc
        raise
    return backups, folders


def _undo(host: Host, done: list[tuple[Change, int]]) -> list[str]:
    """Put back what a failed run wrote; return the files that hold something else by now, or that
    cannot be written."""
    left = []
    for change, mode in reversed(done):
        try:
            if _read(change.path) != change.after:
                left.append(str(change.path))
            elif change.before is None:
                change.path.unlink()
            else:
                host.write_bytes(change.path, change.before, mode)
        except (AssistantError, RuntimeError, OSError):
            left.append(str(change.path))
    return left


def _delete_backups(host: Host, names: Iterable[str]) -> None:
    """Delete these backups: each one is a second copy of possible secrets."""
    folder = _agentsmith(host) / BACKUP_FOLDER
    if host.link_problem(host.home, folder) or folder.is_symlink() or not folder.is_dir():
        return
    for name in names:
        path = folder / name
        if path.is_file() and not path.is_symlink():
            path.unlink()


def _partner(assistants: dict[str, Any], agent: str, folder: str) -> str | None:
    """The other assistant that reads the same AGENTS.md. Both records then hold the same entry for it,
    so the file goes back to the person's text only when the last of the two leaves."""
    return next((name for name, entry in assistants.items() if name != agent and folder in entry["targets"]), None)


def _commit(host: Host, roots: list[Path], known: dict[str, Any], agent: str, changes: list[Change],
            record: Callable[[dict[str, Any], dict[str, str], list[str]], dict[str, Any]]) -> dict[str, str]:
    """Write the changes and the record as one step, under the lock. `known` is the record the plan was
    made from: another run may have added the other assistant since then, but not changed this one."""
    with host.contained(roots), _locked(host):
        _, now = load_record(host)
        if now.get(agent) != known.get(agent) or any(
                _partner(now, agent, str(root)) != _partner(known, agent, str(root)) for root in roots):
            raise AssistantError(f"Another AgentSmith run changed the install of {NAMES[agent]}; nothing was written. "
                                 "Run it again")
        backups, _ = apply(host, changes, lambda names, folders: save_record(host, record(now, names, folders)))
    return backups


def remove_empty(folders: Iterable[str]) -> list[str]:
    """Delete the folders that are empty, deepest first; return the ones that stay."""
    left = []
    for folder in sorted(folders, key=len, reverse=True):
        try:
            os.rmdir(folder)
        except FileNotFoundError:
            pass
        except OSError:
            left.append(folder)
    return left


# --- the record -------------------------------------------------------------------------------------

def load_record(host: Host) -> tuple[bytes | None, dict[str, Any]]:
    path = _agentsmith(host) / RECORD_NAME
    raw = _read(path)
    if raw is None:
        return None, {}
    try:
        data = json.loads(raw.decode("utf-8"))
        assert isinstance(data, dict) and data["schema"] == RECORD_SCHEMA
        for agent, entry in data["assistants"].items():
            assert agent in ASSISTANTS and set(entry) == {"home", "config", "targets", "files", "folders", "owned", "guard"}
            assert all(isinstance(item, dict) and set(item) == {"kind", "target", "before", "after", "backup"}
                       for item in entry["files"].values())
            assert isinstance(entry["targets"], dict) and isinstance(entry["folders"], list)
            assert isinstance(entry["owned"], dict) and isinstance(entry["owned"].get("mcp"), dict)
    except (ValueError, KeyError, TypeError, AttributeError, AssertionError) as exc:
        raise AssistantError(f"The record {path} is damaged, so AgentSmith cannot tell what it wrote. Restore it from "
                             "a backup, or move it away and remove AgentSmith's parts by hand.") from exc
    return raw, data["assistants"]


def save_record(host: Host, assistants: dict[str, Any]) -> None:
    data = {"schema": RECORD_SCHEMA, "assistants": assistants}
    host.write_bytes(_agentsmith(host) / RECORD_NAME, (json.dumps(data, indent=2) + "\n").encode("utf-8"), 0o600)


def update_record(entry: dict[str, Any], changes: Iterable[Change], backups: dict[str, str], folders: list[str]) -> None:
    files = entry["files"]
    for change in changes:
        path = str(change.path)
        prior = files.get(path)
        if change.kind == "runtime":
            continue  # shared by every guard install, so no uninstall deletes it
        if change.kind == "plugin" and change.after is not None:  # wholly AgentSmith's, never a baseline
            files[path] = {"kind": "plugin", "target": None, "before": None, "after": _sha(change.after), "backup": None}
            continue
        if change.after is None or (prior is not None and prior["before"] == _sha(change.after)):
            files.pop(path, None)  # back to what it was: the next install takes a new baseline
        elif prior is not None and change.before is not None:
            # Our own output changed again: the first baseline stays. Over the person's edit no exact
            # restore is possible, so an empty hash marks the file for a careful edit instead.
            files[path] = {**prior, "after": _sha(change.after) if prior["after"] == _sha(change.before) else ""}
        else:
            files[path] = {"kind": change.kind, "target": change.target, "before": _sha(change.before),
                           "after": _sha(change.after), "backup": backups.get(path)}
    entry["folders"] = sorted({*entry["folders"], *folders})


def check_record(host: Host, place: Place, entry: dict[str, Any], others: Iterable[str], outcome: str) -> None:
    """Every recorded path must be one this module writes, so a changed record cannot aim a removal. outcome
    says what did not happen when the recorded folder is gone or is not the one in use."""
    moved = moved_home(host, place, entry, others)
    if moved:
        raise AssistantError(f"{moved[0]} {outcome} {moved[1]}")
    plugin = plugin_folder(host, place)
    skills = [skills_folder(place, target) for target in entry["targets"]]
    for name, item in entry["files"].items():
        path = Path(name)
        known = {"rules": item["target"] in entry["targets"] and path == Path(item["target"] or "", "AGENTS.md"),
                 "config": path == place.config, "policy": path == policy_path(host, place.agent),
                 "plugin": path.parent == plugin,
                 "skill": any(path.is_relative_to(folder) for folder in skills)}.get(item["kind"], False)
        backup = item["backup"]
        if not known or ".." in path.parts or not (backup is None or (isinstance(backup, str) and Path(backup).name == backup)):
            raise AssistantError(f"The record {_agentsmith(host) / RECORD_NAME} names {path}, which AgentSmith never "
                                 "writes. Nothing was changed.")
    for name in entry["folders"]:
        path = Path(name)
        inside = [plugin, *skills]
        if ".." in path.parts or not any(path.is_relative_to(base) or base.is_relative_to(path) for base in inside):
            raise AssistantError(f"The record {_agentsmith(host) / RECORD_NAME} names {path}, which AgentSmith never "
                                 "creates. Nothing was changed.")


def _roots(host: Host, place: Place, targets: Iterable[str | Path]) -> list[Path]:
    return [_agentsmith(host), place.home, place.config.parent, *(Path(target) for target in targets)]


def _announce(host: Host, changes: list[Change], dry_run: bool) -> None:
    skills = {change.path for change in changes if change.kind == "skill"}
    for change in changes:
        if change.path not in skills:
            verb = "remove" if change.after is None else "write"
            host.say(f"DRY RUN — would {verb} {change.path}") if dry_run else host.ok(
                f"{'removed' if change.after is None else 'wrote'} {change.path}")
    if skills:
        folders = sorted({str(path.parent) for path in skills if path.name == "SKILL.md"})
        host.say(f"DRY RUN — would change {len(skills)} skill files") if dry_run else host.ok(
            f"changed {len(skills)} skill files" + (f" in {len(folders)} skills" if folders else ""))


# --- install ----------------------------------------------------------------------------------------

def install(host: Host, agent: str, *, target: str | None, profiles: list[str], with_skills: bool,
            mcp: list[str], with_guard: bool, dry_run: bool) -> int:
    """0: done. 1: done, except for a step in the tool's configuration that the person has to take."""
    place = locate(host, agent)
    _, assistants = load_record(host)
    place = _as_recorded(place, assistants.get(agent))
    if agent in assistants:
        check_record(host, place, assistants[agent], assistants, "Nothing was installed.")
    if not place.home.is_dir():
        raise AssistantError(f"{place.home} does not exist. Install {NAMES[agent]} and run its set-up first.")
    try:
        folder = resolve_target(host, place, target)
    except AssistantError:
        if agent == "openclaw" and target is None and (mcp or with_guard) and _unreadable(place):
            host.say(f"AgentSmith cannot change {place.config} either. After the install with --target, do this by hand. "
                     + manual_add(place, host.servers(mcp) if mcp else {}, str(plugin_folder(host, place)) if with_guard else None))
        raise
    known = json.loads(json.dumps(assistants))
    entry = assistants.get(agent) or {"home": str(place.home), "config": str(place.config), "targets": {}, "files": {},
                                      "folders": [], "owned": {"mcp": {}}, "guard": None}
    if agent == "openclaw" and set(entry["targets"]) - {str(folder)}:
        raise AssistantError(f"AgentSmith is already installed in the OpenClaw workspace {next(iter(entry['targets']))}. "
                             f"Run {_install_command(agent, '--uninstall')} first to use another workspace.")
    changes: list[Change] = []
    guard = entry["guard"]
    if with_guard:
        added, guard = plan_guard(host, place, folder, entry["files"], assistants)
        changes += added
    rules = folder / "AGENTS.md"
    before = _read(rules)
    partner = _partner(assistants, agent, str(folder))
    if partner and str(rules) not in entry["files"] and str(rules) in assistants[partner]["files"]:
        entry["files"][str(rules)] = dict(assistants[partner]["files"][str(rules)])
    chosen = profiles or entry["targets"].get(str(folder), {}).get("profiles", [])
    if host.project_managed(folder):
        host.say(f"{rules} already holds the rules of a project install; they stay as they are")
        text = (before or b"").decode("utf-8", "replace")
    else:
        chosen, _, after = host.render_rules(rules, folder, chosen)
        text = after.decode("utf-8")
        if after != before:
            changes.append(Change(rules, before, after, "rules", str(folder)))
    if len(text) > RULES_LIMIT:
        host.warn(f"{rules} has {len(text):,} characters; {NAMES[agent]} may read only the first {RULES_LIMIT:,}")
    if agent == "hermes" and HERMES_DROPS.search(text):
        host.warn(f"Hermes drops the whole {rules}: {_dropped_comment(text)}")
    if with_skills:
        owner = str(folder) if agent == "openclaw" else None
        changes += plan_skills(host, skills_folder(place, str(folder)), entry["files"], owner)
    servers = host.servers(mcp) if mcp else {}
    plugin = str(plugin_folder(host, place)) if with_guard else None
    owned, manual = entry["owned"], ""
    if servers or plugin:
        try:
            raw = _read(place.config)
            data, owned = config_with(host, place, raw, servers, plugin, owned)
            if data != raw:
                changes.append(Change(place.config, raw, data, "config"))  # last: it switches the plugin on
        except NotEditable as exc:
            manual = f"{place.config} was not changed: {exc}. {manual_add(place, servers, plugin)}"
    roots = _roots(host, place, [folder])
    check_paths(host, roots, changes)
    if not dry_run:
        untouched = _untouched(entry, changes)

        def record(now: dict[str, Any], names: dict[str, str], folders: list[str]) -> dict[str, Any]:
            update_record(entry, changes, names, folders)
            entry["targets"][str(folder)] = {"profiles": chosen}
            entry.update(owned=owned, guard=guard)
            if partner and str(rules) in entry["files"]:
                now[partner]["files"][str(rules)] = dict(entry["files"][str(rules)])
            return {**now, agent: entry}
        backups = _commit(host, roots, known, agent, changes, record)
        if guard:
            _log_folder(host)
        other = _other(agent)
        if _unprotected(host, {**assistants, agent: entry}, other):
            host.warn(f"The guard of {NAMES[other]} does not protect {place.home} yet. Run: "
                      + _install_command(other, "--with-guard", target=min(assistants[other]["targets"])))
        _delete_backups(host, [name for path, name in backups.items() if path in untouched])
    _announce(host, changes, dry_run)
    if manual:
        host.say(manual)
        host.warn(f"{NAMES[agent]}: one step is left for you, see above")
        return 1
    if not dry_run:
        host.ok(f"installed for {NAMES[agent]} (experimental). Restart {NAMES[agent]} so it reads the change")
    return 0


# --- uninstall --------------------------------------------------------------------------------------

def _original(host: Host, item: dict[str, Any], current: bytes) -> tuple[bool, bytes | None]:
    """(True, earlier bytes or None for no file) when the file is untouched since AgentSmith wrote it."""
    backup = None
    if item["backup"]:
        path = _agentsmith(host) / BACKUP_FOLDER / item["backup"]
        backup = path.read_bytes() if path.is_file() and not path.is_symlink() else None
    action = guard_install.restore_action(item, current, backup)
    return action != "edit", backup if action == "restore" else None


def _names_plugin(raw: bytes, folder: str) -> bool:
    """Whether a configuration that may not be readable as JSON still points to the plugin."""
    return any(text.encode("utf-8") in raw for text in (PLUGIN, folder, json.dumps(folder)[1:-1]))


def _undo_config(host: Host, place: Place, entry: dict[str, Any], *, guard_only: bool) -> tuple[list[Change], dict[str, Any], str]:
    owned = entry["owned"]
    empty = {"mcp": {}}
    unchanged = owned if guard_only else empty  # the servers stay recorded when only the guard leaves
    raw = _read(place.config)
    if raw is None or not (owned.get("plugin") or owned["mcp"] or entry["guard"]):
        return [], unchanged, ""
    folder = str(plugin_folder(host, place))
    if place.agent == "openclaw" and not owned.get("plugin") and not (owned["mcp"] and not guard_only):
        if entry["guard"] and _names_plugin(raw, folder):
            raise AssistantError(f"{place.config} still loads the plugin, and AgentSmith did not add it there. "
                                 f"{manual_remove(place, {'plugin': folder}, guard_only=True)}. Then run this again. "
                                 "Nothing was removed.")
        return [], {**empty, "mcp": owned["mcp"]}, ""
    item = entry["files"].get(str(place.config))
    whole = item is not None and not (guard_only and owned["mcp"])
    try:
        if _read_only(host, place):
            raise NotEditable(_read_only(host, place))
        exact, data = _original(host, item, raw) if whole else (False, None)
        if exact:
            return [Change(place.config, raw, data, "config")], empty, ""
        data, left = config_without(place, raw, owned, guard_only=guard_only)
        if whole and place.agent == "openclaw":  # the same settings as before the install: its exact text
            _, original = _original(host, {**item, "after": _sha(raw)}, raw)
            if original is not None and json.dumps(load_json(original)) == json.dumps(load_json(data)):
                data = original
    except NotEditable as exc:
        steps = manual_remove(place, owned, guard_only=guard_only)
        if place.agent == "openclaw" and owned.get("plugin"):
            if _names_plugin(raw, folder):  # OpenClaw would look for a plugin that is gone
                raise AssistantError(f"{place.config} cannot be edited: {exc}. Fix that, or take the entries out yourself. "
                                     f"{steps}. Then run this again. Nothing was removed.") from exc
            if guard_only or not owned["mcp"]:
                return [], {key: value for key, value in owned.items() if key != "plugin"}, ""  # taken out by hand
            steps = manual_remove(place, {"mcp": owned["mcp"]}, guard_only=False)
        return [], unchanged, f"{place.config} was not changed: {exc}. {steps}"
    return ([Change(place.config, raw, data, "config")] if data != raw else []), left, ""


def uninstall(host: Host, agent: str, *, target: str | None, guard_only: bool, dry_run: bool) -> int:
    """0: everything recorded is out. 1: something in the tool's configuration is left for the person."""
    place = locate(host, agent)
    _, assistants = load_record(host)
    place = _as_recorded(place, assistants.get(agent))
    known = json.loads(json.dumps(assistants))
    entry = assistants.get(agent)
    if entry is None:
        host.say(f"nothing recorded for {NAMES[agent]}; nothing to remove")
        return 0
    check_record(host, place, entry, assistants, "Nothing was removed.")
    leaving = set(entry["targets"])
    if target is not None and not guard_only:
        named = os.path.realpath(Path(target).expanduser())
        if named not in leaving:
            raise AssistantError(f"AgentSmith is not installed for {NAMES[agent]} in {named}. Recorded: "
                                 + (", ".join(sorted(leaving)) or "none"))
        leaving = {named}
    shared = not set(entry["targets"]) - leaving  # nobody is left who needs the common part
    changes: list[Change] = []
    owned, manual = entry["owned"], ""
    if guard_only or shared:
        changes, owned, manual = _undo_config(host, place, entry, guard_only=guard_only)  # first: switch it off
    kept: list[str] = []
    handed: dict[str, str] = {}
    skills: dict[str, list[str]] = {}
    for name, item in entry["files"].items():
        path, kind = Path(name), item["kind"]
        chosen = kind in ("plugin", "policy") if guard_only else (item["target"] in leaving if item["target"] else shared)
        if not chosen or kind == "config":
            continue
        if kind == "skill":
            base = skills_folder(place, item["target"])
            skills.setdefault(str(base / path.relative_to(base).parts[0]), []).append(name)
            continue
        partner = _partner(assistants, agent, item["target"]) if kind == "rules" else None
        if partner:
            host.say(f"{path} keeps its rules, because {NAMES[partner]} reads them too")
            handed[name] = partner
            continue
        current = _read(path)
        if current is None:
            continue
        if kind == "rules" and host.project_managed(path.parent):
            host.say(f"{path} now belongs to a project install; its rules stay")
            continue
        exact, data = _original(host, item, current)
        if not exact and kind == "rules":
            data = _without_rules(host, path, current)
            exact = data is not None
            data = None if data == b"" and item["before"] is None else data
        if exact:
            changes.append(Change(path, current, data, kind))
        else:
            kept.append(name)
    for folder, names in skills.items():
        current_files = {str(path): path.read_bytes() for path in _tree(Path(folder)).values()} if Path(folder).is_dir() else {}
        if not current_files:
            continue
        if {path: _sha(data) for path, data in current_files.items()} == {name: entry["files"][name]["after"] for name in names}:
            changes += [Change(Path(path), data, None, "skill") for path, data in current_files.items()]
        else:
            kept.append(folder)
    roots = _roots(host, place, entry["targets"])
    check_paths(host, roots, changes)
    if not dry_run:
        untouched = _untouched(entry, changes)
        # The recorded backups whose bytes are back in place, by name: another entry may hold the same bytes.
        back = [item["backup"] for change in changes for item in [entry["files"].get(str(change.path))]
                if item and item["backup"] and item["before"] == _sha(change.after)]

        def record(now: dict[str, Any], names: dict[str, str], folders: list[str]) -> dict[str, Any]:
            for name, partner in handed.items():
                now[partner]["files"].setdefault(name, dict(entry["files"][name]))
            update_record(entry, changes, {}, [])
            entry["owned"] = owned
            if guard_only or shared:
                entry["guard"] = None
                entry["files"] = {name: item for name, item in entry["files"].items() if item["kind"] not in ("plugin", "policy")}
            if not guard_only:
                entry["targets"] = {name: value for name, value in entry["targets"].items() if name not in leaving}
                entry["files"] = {name: item for name, item in entry["files"].items() if item["target"] not in leaving}
            remaining = {name: value for name, value in now.items() if name != agent}
            return {**remaining, agent: entry} if entry["targets"] else remaining
        backups = _commit(host, roots, known, agent, changes, record)
        if guard_only or shared:
            _remove_bytecode(host, place)
        remove_empty(entry["folders"])
        _delete_backups(host, [*back, *(name for path, name in backups.items() if path in untouched)])
    _announce(host, changes, dry_run)
    for name in kept:
        host.warn(f"kept {name}: it changed after AgentSmith wrote it")
    if manual:
        host.say(manual)
        host.warn(f"{NAMES[agent]}: one step is left for you, see above")
        return 1
    return 0


def _remove_bytecode(host: Host, place: Place) -> None:
    """Hermes compiles the plugin when it loads it; that copy goes with the plugin. A link anywhere on
    the way below the home could lead to somebody else's files, so nothing is deleted through one."""
    cache = plugin_folder(host, place) / "__pycache__"
    linked = any(path.is_symlink() for path in (cache, *cache.parents) if path.is_relative_to(place.home) and path != place.home)
    if place.agent == "hermes" and cache.is_dir() and not linked:
        for path in cache.glob("__init__.*.pyc"):
            path.unlink()
        remove_empty([str(cache)])


def _untouched(entry: dict[str, Any], changes: Iterable[Change]) -> set[str]:
    """The paths that hold exactly what AgentSmith wrote last."""
    return {str(change.path) for change in changes
            if change.before == change.after or entry["files"].get(str(change.path), {}).get("after") == _sha(change.before)}


# --- doctor -----------------------------------------------------------------------------------------

def inspect(host: Host, agent: str) -> dict[str, Any]:
    """What is installed for one assistant, and every way it does not work."""
    warnings: list[dict[str, str]] = []

    def finding(code: str, message: str, recommendation: str) -> None:
        warnings.append({"code": code, "message": message, "recommendation": recommendation})
    place = locate(host, agent)
    _, assistants = load_record(host)
    place = _as_recorded(place, assistants.get(agent))
    entry = assistants.get(agent)
    report: dict[str, Any] = {"state": "absent", "experimental": True, "home": str(place.home), "config": str(place.config),
                              "targets": [], "skills": 0, "mcp": [], "guard": {"state": "absent"}, "warnings": warnings}
    if entry is None:
        return report
    report.update(state="installed", targets=sorted(entry["targets"]), mcp=sorted(entry["owned"]["mcp"]),
                  skills=sum(1 for name in entry["files"] if Path(name).name == "SKILL.md"))
    other = _other(agent)
    if other in assistants:
        try:
            there = _as_recorded(locate(host, other), assistants[other])
        except AssistantError:  # a setting only that tool cares about; its own doctor names it
            there = _recorded_place(assistants, other)
        moved = moved_home(host, there, assistants[other], assistants)
        if moved:
            finding("assistant-other-home-moved", moved[0] + (f" The guard of {NAMES[agent]} may not protect the folder "
                    f"that {NAMES[other]} uses now." if entry["guard"] else ""), f"Run: agentsmith doctor --agent {other}")
    moved = moved_home(host, place, entry, assistants)
    if moved:
        finding("assistant-home-moved", *moved)
        if entry["guard"]:
            report["guard"] = {**entry["guard"], "state": "unknown"}
        return report
    check_record(host, place, entry, assistants, "")
    for target in report["targets"]:
        path = Path(target, "AGENTS.md")
        text = path.read_text(encoding="utf-8", errors="replace") if path.is_file() else ""
        try:
            if _without_rules(host, path, text.encode("utf-8")) is None:
                finding("assistant-rules-missing", f"{path} has no AgentSmith rules.", f"Run: {_install_command(agent, target=target)}")
        except AssistantError as exc:
            finding("assistant-rules-damaged", f"{exc}.", "AgentSmith does not change the file until then.")
        if len(text) > RULES_LIMIT:
            finding("assistant-rules-too-long", f"{path} has {len(text):,} characters; {NAMES[agent]} may read only the "
                    f"first {RULES_LIMIT:,}.", "Shorten your own text in it.")
        if agent == "hermes" and HERMES_DROPS.search(text):
            finding("assistant-rules-blocked", f"Hermes drops the whole {path}, so it reads none of the rules in it.",
                    f"{_dropped_comment(text)[:1].upper()}{_dropped_comment(text)[1:]}.")
        hidden = [name for name in HERMES_RULES_FIRST if os.path.lexists(Path(target, name))] if agent == "hermes" else []
        if hidden:
            finding("assistant-rules-hidden", f"Hermes reads {hidden[0]} in {target} instead of AGENTS.md.",
                    f"Move the text of {hidden[0]} into AGENTS.md.")
    missing = [name for name, item in entry["files"].items() if item["kind"] == "skill" and not Path(name).is_file()]
    if missing:
        finding("assistant-skill-missing", f"{len(missing)} skill files are missing, for example {missing[0]}.",
                f"Run: {_install_command(agent, '--with-skills', target=report['targets'][0])}")
    raw = _read(place.config)
    data: dict[str, Any] = {}
    enabled: bool | None = False
    try:
        if raw is not None:
            if agent == "openclaw":
                data = load_json(raw)
                enabled = openclaw_loads_plugin(data, str(plugin_folder(host, place)))
                current = (data.get("mcp") or {}).get("servers") or {}
                for name in report["mcp"]:
                    if name not in current:
                        finding("assistant-mcp-missing", f"{place.config} has no MCP server {name}.",
                                f"Run: {_install_command(agent, '--with-mcp', name, target=report['targets'][0])}")
            else:
                enabled = yaml_enabled(_config_text(raw))
    except NotEditable as exc:
        enabled = None  # nobody knows, so doctor does not say that calls run without the guard
        finding("assistant-config-unreadable", f"{place.config} cannot be checked: {exc}.", "Check it in the tool itself.")
    if entry["guard"]:
        report["guard"] = {"state": "unknown" if enabled is None else "active", **entry["guard"]}
        _inspect_guard(host, place, entry, enabled, finding)
        if any("guard" in item["code"] or "plugin" in item["code"] for item in warnings
               if item["code"] != "guard-runtime-outdated"):
            report["guard"]["state"] = "broken"
        unprotected = _unprotected(host, assistants, agent)
        if unprotected:
            finding("assistant-other-home-unprotected", f"The guard of {NAMES[agent]} does not protect {unprotected}, the "
                    f"folder of {NAMES[_other(agent)]}.", f"Run: {_install_command(agent, '--with-guard', target=report['targets'][0])}")
    return report


def _inspect_guard(host: Host, place: Place, entry: dict[str, Any], enabled: bool | None, finding: Callable[..., None]) -> None:
    agent, name = place.agent, NAMES[place.agent]
    repair = f"Run: {_install_command(agent, '--with-guard', target=min(entry['targets']))}"
    if enabled is False:
        finding("assistant-guard-not-enabled", f"{place.config} does not switch the plugin {PLUGIN} on, so {name} runs "
                "tool calls without the guard.",
                f"Run: hermes plugins enable {PLUGIN}" if agent == "hermes" else repair)
    if agent == "hermes" and host.env.get("HERMES_SAFE_MODE"):
        finding("assistant-guard-safe-mode", "HERMES_SAFE_MODE is set, so Hermes loads no plugin and no guard.",
                "Unset it for normal work.")
    expected = [str(plugin_folder(host, place) / part) for part in plugin_files(agent, [""], place.home)]
    recorded = {path: item for path, item in entry["files"].items() if item["kind"] == "plugin"}
    for path in dict.fromkeys([*expected, *recorded]):  # the record alone could miss a file
        try:
            current = _read(Path(path))
        except AssistantError:
            current = b""
        if current is None:
            finding("assistant-plugin-missing", f"The plugin file {path} is missing, so {name} runs without the guard.", repair)
        elif _sha(current) != recorded.get(path, {}).get("after"):
            finding("assistant-plugin-altered", f"The plugin file {path} changed after AgentSmith wrote it.", repair)
    broken = guard_install._command_findings(entry["guard"])
    notes, _ = guard_install.runtime_findings(Path(entry["guard"]["script"]))
    for code, message, _ in broken + notes:
        finding(code, message, repair)
