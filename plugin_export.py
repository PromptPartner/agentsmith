"""Write an AgentSmith pack as an Agent Plugins folder (experimental; standard library only).

`agentsmith export plugin PACK --output FOLDER` reads and audits the pack as `install --pack` does, then
writes the parts the portable format has (https://agent-plugins.org, version 1.0.0):

    plugin.json        name, version, description and license
    skills/SKILL/      each pack skill, byte for byte
    mcp.json           each connector that can run outside a project
    LICENSE, NOTICE    copied when the pack has them at its root

A plugin has no place for a profile overlay or a verify phase, so the report names each one left out.
The target is 1.0.0 because Codex documents that version and Codex 0.180.0 refuses a 1.1.0 manifest;
1.1.0 adds nothing a pack could fill.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import posixpath
import re
import secrets
import shutil
import signal
import tempfile
import threading
from typing import Any, Iterable, Iterator

import packs

SPEC_VERSION = "1.0.0"
CARRIED_ROOT_FILES = frozenset({"LICENSE", "LICENSE.md", "LICENSE.txt", "NOTICE", "NOTICE.md", "NOTICE.txt"})
# The whole value is one environment reference; a header may name its scheme first ("Bearer ${TOKEN}").
REFERENCE_ONLY = {"env": re.compile(r"\$\{[A-Za-z_][A-Za-z0-9_]*\}"),
                  "headers": re.compile(r"(?:(?i:bearer|basic|token) )?\$\{[A-Za-z_][A-Za-z0-9_]*\}")}
PLUGIN_VARIABLES = frozenset({"${PLUGIN_ROOT}", "${PLUGIN_DATA}"})


@dataclass
class Plugin:
    name: str
    files: dict[str, tuple[bytes, bool]]  # relative POSIX path -> (bytes, executable)
    not_carried: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def report(self) -> list[str]:
        lines = [f"Not carried: {item}" for item in self.not_carried] + [f"Note: {item}" for item in self.notes]
        # File names come from the pack; escape what a console might not print.
        return [line.encode("ascii", "backslashreplace").decode("ascii") for line in lines]


def names_missing_file(word: str, pack_files: Iterable[str], carried: Iterable[str]) -> bool:
    """True when a command word names a file or folder the plugin does not hold: one of the project the
    pack was meant to be installed in, or a pack file that stays behind. The server starts in the plugin
    folder, so a relative path is read from there. A bare word such as docs is often a setting, so it counts
    only when a pack file has exactly that name."""
    word = re.sub(r"^-[A-Za-z](?=\.{1,2}/)", "", word.replace("\\", "/"))  # -r./hook.js
    for value in {word, word.partition("=")[2]}:
        value = value.partition("?")[0]
        rooted = value.startswith(("./", "${PLUGIN_ROOT}/"))
        path = posixpath.normpath(value.removeprefix("${PLUGIN_ROOT}/")) if value else ""
        if value.startswith("${PLUGIN_ROOT}/") and path == ".":
            continue  # the plugin folder itself
        if (path in {".", "..", ".agentsmith"} or path.startswith("../") or ".agentsmith/" in path
                or re.match(r"(?:\$\{?(?:PWD|CLAUDE_PROJECT_DIR)\b)", value)):
            return True

        def held(files: Iterable[str]) -> bool:
            return any(file == path or ((rooted or "/" in value) and file.startswith(path + "/")) for file in files)
        if path and not held(carried) and (rooted or held(pack_files)):
            return True
    return False


def server_entry(name: str, connector: dict[str, Any]) -> dict[str, Any]:
    """The mcp.json entry of one pack connector. Literal env and header values are refused: nothing tells
    a setting from a secret reliably, and everything in a plugin is readable by whoever gets it."""
    for table, pattern in REFERENCE_ONLY.items():
        for key, value in connector.get(table, {}).items():
            if not pattern.fullmatch(value):
                raise packs.PackError(
                    f"connector {name} {table} {key} holds a literal value; an exported plugin keeps environment "
                    f"references only, so write it as ${{NAME}} in {packs.MANIFEST}")
    if "command" in connector:
        entry: dict[str, Any] = {"type": "stdio", "command": connector["command"]}
        keys = ("args", "env")
    else:
        entry = {"type": "sse" if connector.get("type") == "sse" else "streamable-http", "url": connector["url"]}
        keys = ("headers",)
    entry.update({key: connector[key] for key in keys if key in connector})
    return entry


def render(value: dict[str, Any]) -> bytes:
    return (json.dumps(value, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def build(pack: packs.Pack, audit_module: Any) -> Plugin:
    """The plugin's files in memory, audited as a plugin; pack is already loaded and audited as a pack."""
    schema = f"https://agent-plugins.org/schemas/{SPEC_VERSION}/"
    manifest = {"$schema": schema + "plugin.schema.json", "name": pack.name, "version": pack.version,
                "description": pack.description, **({"license": pack.license} if pack.license else {})}
    plugin = Plugin(pack.name, {"plugin.json": (render(manifest), False)})
    used = {packs.MANIFEST}
    for skill, folder in pack.skills:
        for relative, value in pack.skill_files(folder).items():
            plugin.files[f"skills/{skill}/{relative}"] = value
            used.add(f"{folder}/{relative}")
    for relative in sorted(CARRIED_ROOT_FILES & set(pack.files)):
        plugin.files[relative] = pack.files[relative]
        used.add(relative)

    if pack.profile is not None:
        used.add(pack.profile)
        plugin.not_carried.append(f"profile overlay ({pack.profile}); a plugin has no place for standing rules")
    for label, _ in pack.verify:
        plugin.not_carried.append(f"verify phase {label}; a plugin has no place for checks, so nothing runs it")

    if pack.requires:
        plugin.not_carried.append("[requires]; a plugin has no place for it, so name what the pack needs in its README")

    servers: dict[str, Any] = {}
    for name, connector in pack.connectors.items():
        entry = server_entry(name, connector)
        if "command" in entry and any(
                names_missing_file(word, pack.files, plugin.files) for word in [entry["command"], *entry.get("args", [])]):
            plugin.not_carried.append(f"connector {name}; its command names a project or pack file, and a plugin's server "
                                      "starts in the plugin folder, where that file is missing")
            continue
        servers[name] = entry
        references = {match.group(0) for match in audit_module.ENV_REFERENCE.finditer(json.dumps(entry))}
        if references - PLUGIN_VARIABLES:
            plugin.notes.append(
                f"connector {name} names {', '.join(sorted(references - PLUGIN_VARIABLES))}. Agent Plugins clients do not "
                "fill in environment references: the server gets this text as written. Whoever installs the plugin "
                "must set the value in their own client.")
    if pack.profile is not None or pack.verify:
        plugin.notes.append("plugin.json has the pack's own description; edit it if it promises a part named above")
    if servers:
        plugin.notes.append(f"read the arguments and URLs of {', '.join(servers)} in mcp.json before you share the plugin: "
                            "the audit knows common credential forms only, not a secret in a URL path or behind an "
                            "unknown option")
        plugin.files["mcp.json"] = (render({"$schema": schema + "mcp.schema.json", "mcpServers": servers}), False)
    plugin.not_carried += [f"pack file {relative}" for relative in sorted(set(pack.files) - used)]
    if not pack.skills and not servers:
        raise packs.PackError(f"pack {pack.name} has no skill and no connector that a plugin can carry")

    for relative, (data, _) in sorted(plugin.files.items()):
        if relative.startswith("skills/"):
            for number, line in enumerate(data.decode("utf-8", "replace").splitlines(), 1):
                if ".agentsmith/" in line:
                    plugin.notes.append(f"{relative}:{number} names a path under .agentsmith/, which exists only where "
                                        "AgentSmith installed the pack")
    plugin.notes.append("Claude Code finds the skills in this folder but does not read plugin.json or mcp.json at the "
                        "root; it uses .claude-plugin/plugin.json and .mcp.json")

    with tempfile.TemporaryDirectory(prefix="agentsmith-plugin-audit-") as temporary:
        root = Path(temporary) / pack.name
        root.mkdir()
        write_files(plugin.files, root)
        packs.require_pass(audit_module.audit("plugin", root), f"exported plugin {pack.name}")
    return plugin


def write_files(files: dict[str, tuple[bytes, bool]], root: Path) -> None:
    for relative, (data, executable) in sorted(files.items()):
        path = root.joinpath(*relative.split("/"))
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "xb") as handle:
            handle.write(data)
        path.chmod(0o755 if executable else 0o644)


def put_in_place(built: Path, output: Path) -> None:
    """Rename built to output, never onto anything already there. A POSIX rename replaces an empty folder,
    so the name is claimed with mkdir first, which only one process can win; if a file arrives in the
    claimed folder the rename fails and rmdir leaves that folder alone. Windows refuses any existing name."""
    claimed = False
    try:
        if os.name != "nt":
            output.mkdir()
            claimed = True
        os.rename(built, output)
    except BaseException as exc:
        if claimed:
            try:
                output.rmdir()
            except OSError:
                pass
        if isinstance(exc, OSError) and os.path.lexists(output):
            raise packs.PackError(f"{output} already exists; name a new folder") from exc
        raise


def write(plugin: Plugin, output: Path) -> None:
    """Build the plugin in a temporary folder beside output, then rename it into place, so output is
    either complete or absent and cleaning up touches only that temporary folder."""
    if not output.parent.is_dir():
        raise packs.PackError(f"{output.parent} does not exist or is not a folder; create it first")
    # The name is chosen first, so a signal cannot fall between making the folder and knowing its name.
    staging = output.parent / f".agentsmith-export-{secrets.token_hex(8)}"
    try:
        staging.mkdir(mode=0o700)
        built = staging / "plugin"
        built.mkdir()  # the staging folder is private; this one gets the person's usual mode
        write_files(plugin.files, built)
        with signals_ignored():  # only a rename and the removal of an empty folder
            put_in_place(built, output)
            shutil.rmtree(staging, ignore_errors=True)
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def stop_signals() -> dict[int, Any]:
    """The signals that ask this process to stop, with their handlers. One that the caller ignores, as nohup
    does with SIGHUP, stays out, as does one handled outside Python. Only the main thread can set handlers."""
    if threading.current_thread() is not threading.main_thread():
        return {}
    numbers = [getattr(signal, name) for name in ("SIGTERM", "SIGHUP", "SIGINT") if hasattr(signal, name)]
    return {number: handler for number in numbers if (handler := signal.getsignal(number)) not in (None, signal.SIG_IGN)}


@contextmanager
def signals_ignored() -> Iterator[None]:
    before = stop_signals()
    try:
        for number in before:
            signal.signal(number, signal.SIG_IGN)
        yield
    finally:
        for number, handler in before.items():
            signal.signal(number, handler)


@contextmanager
def termination_unwinds() -> Iterator[None]:
    """Turn a stop signal into an exception, so that the temporary folders are removed on the way out. The
    first one makes the process ignore the rest, which would otherwise interrupt that cleanup."""
    before = stop_signals()

    def stop(number: int, _frame: Any) -> None:
        for each in before:
            signal.signal(each, signal.SIG_IGN)
        if number == signal.SIGINT:
            raise KeyboardInterrupt
        raise SystemExit(128 + number)
    try:
        for number in before:
            signal.signal(number, stop)
        yield
    finally:
        for number, handler in before.items():
            signal.signal(number, handler)


def inside(folder: Path, output: Path) -> bool:
    """Whether output lies in folder, by file identity: names differ in case or Unicode form on some systems."""
    for parent in output.resolve().parents:
        try:
            if os.path.samefile(parent, folder):
                return True
        except OSError:
            continue  # a parent that does not exist yet
    return False


def export(source: Path, output: Path, *, audit_module: Any, reserved_skills: Iterable[str] = (),
           reserved_connectors: Iterable[str] = ()) -> Plugin:
    if inside(source, output):
        raise packs.PackError(f"{output} is inside the pack; name a folder outside it")
    if os.path.lexists(output):
        raise packs.PackError(f"{output} already exists; name a new folder")
    with termination_unwinds():
        pack = packs.load(source, origin="path", audit_module=audit_module, reserved_skills=reserved_skills,
                          reserved_connectors=reserved_connectors)
        plugin = build(pack, audit_module)
        write(plugin, output)
    return plugin
