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

from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
from typing import Any, Iterable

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


def names_project_file(word: str) -> bool:
    """True when a command word points at a file of the project the pack was meant to be installed in."""
    value = word.rsplit("=", 1)[-1].replace("\\", "/")
    return value.startswith(("./", "../")) or ".agentsmith/" in value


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

    servers: dict[str, Any] = {}
    for name, connector in pack.connectors.items():
        entry = server_entry(name, connector)
        if "command" in entry and any(map(names_project_file, [entry["command"], *entry.get("args", [])])):
            plugin.not_carried.append(f"connector {name}; it runs a project file, and a plugin's server starts in the "
                                      "plugin folder, where that file is missing")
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


def write(plugin: Plugin, output: Path) -> None:
    """Write into a folder this call creates. mkdir fails on anything already there, so no file of the
    person's can be replaced; after an error only the new folder is removed."""
    try:
        output.mkdir()
    except FileExistsError as exc:
        raise packs.PackError(f"{output} already exists; name a new folder") from exc
    except FileNotFoundError as exc:
        raise packs.PackError(f"{output.parent} does not exist; create it first") from exc
    try:
        write_files(plugin.files, output)
    except BaseException:
        shutil.rmtree(output, ignore_errors=True)
        raise


def export(source: Path, output: Path, *, audit_module: Any, reserved_skills: Iterable[str] = (),
           reserved_connectors: Iterable[str] = ()) -> Plugin:
    if source.resolve() in output.resolve().parents:
        raise packs.PackError(f"{output} is inside the pack; name a folder outside it")
    if os.path.lexists(output):
        raise packs.PackError(f"{output} already exists; name a new folder")
    pack = packs.load(source, origin="path", audit_module=audit_module, reserved_skills=reserved_skills,
                      reserved_connectors=reserved_connectors)
    plugin = build(pack, audit_module)
    write(plugin, output)
    return plugin
