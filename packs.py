"""Install, remove, lock and inspect AgentSmith packs (standard library only). docs/38-pack-format.md is the
promise for the manifest; the commands around it are experimental.

A pack is a folder with `agentsmith-pack.toml`. It may add skills, one profile overlay (selected as
`pack:NAME`), MCP connectors and verify phases to one project. agentsmith.py calls this module from
`install --pack`, `install --without-pack`, `install --uninstall`, `pack lock` and the updater. It
imports nothing from agentsmith: the caller passes its file helpers in a Host, so every write goes
through the installer's containment checks and backups.

What an install writes, all inside the project:

    .agentsmith/packs/NAME/         the pack's files, as audited (the copy update and NAME reinstall)
    .agents/skills/SKILL/           each pack skill; with Claude also .claude/skills/SKILL/
    .mcp.json                       Claude: each connector as an owned key under mcpServers
    .codex/config.toml              Codex: a "# BEGIN AGENTSMITH PACK NAME" block of [mcp_servers.X]
    .harness/verify.conf            a block of "pack-NAME-LABEL :: command" phases

Before any write the whole pack is read into memory without following a link, its manifest is
checked, and `artifact_audit` audits exactly those bytes (plus the connectors as an .mcp.json and
the verify commands as a shell script). A gating finding stops the install.

Byte-exact removal: each write to a shared file records the file's sha256 before the first pack
write and after the latest one, and the backup it made (state key "pack_files"). When the last pack
leaves a file that still has the "after" hash, the backup's bytes go back (or the file is deleted if
the packs created it); otherwise only the packs' keys or blocks are removed.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import shlex
import shutil
import stat
import tempfile
from typing import Any, Callable, Iterable, NamedTuple

SCHEMA_VERSIONS = (0, 1)  # the manifest numbers this release reads; 0 is the experimental format before the promise
READ_SINCE = {1: "0.11.0"}  # the first AgentSmith release that reads the number
LOCK_VERSION = 0  # the lock file has a number of its own: a new pack schema must not make a lock unreadable
MANIFEST = "agentsmith-pack.toml"
PACKS_DIRECTORY = ".agentsmith/packs"
LOCK = ".agentsmith/packs.lock.json"
STATE_KEY = "pack_files"
# Skill folders a pack install created, so removal can take them out again once they are empty.
FOLDERS_KEY = "pack_folders"
SKILL_FOLDERS = (".agents", ".agents/skills", ".claude", ".claude/skills")
SHARED_FILES = (".mcp.json", ".codex/config.toml", ".harness/verify.conf")
NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
CONNECTOR_NAME = re.compile(r"[A-Za-z0-9_-]{1,64}")
LABEL = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
NUMBER = "(0|[1-9][0-9]{0,5})"  # ASCII digits, and short enough that int() never refuses them
SEMVER = re.compile(rf"{NUMBER}\.{NUMBER}\.{NUMBER}(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?")
SHA = re.compile(r"[0-9a-f]{64}")
MAX_FILES = 2000
MAX_BYTES = 20 * 1024 * 1024
MAX_PROFILE_BYTES = 256 * 1024
MAX_COMMAND = 2000
SKIPPED = frozenset({".git"})
# Every character str.splitlines() breaks on. A field that reaches a line-based file (verify.conf,
# config.toml) must hold none of them, or one value turns into two lines there.
LINE_BREAKS = frozenset("\n\r\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029")
# Package launchers: (executable, subcommand or None, options whose value names a package, options
# that take some other value). The package each one runs must carry an exact version.
LAUNCHERS = (
    ("npx", None, ("-p", "--package"), ("--cache", "--userconfig", "-c", "--call")),
    ("pnpx", None, ("--package",), ()),
    ("bunx", None, ("-p", "--package"), ()),
    ("pnpm", "dlx", ("--package",), ("--dir", "-C")),
    ("yarn", "dlx", ("-p", "--package"), ()),
    ("npm", "exec", ("-p", "--package"), ("--cache", "--userconfig", "-c", "--call")),
    ("npm", "x", ("-p", "--package"), ("--cache", "--userconfig", "-c", "--call")),
    ("uvx", None, ("--from", "--with"), ("-p", "--python", "--index-url", "--extra-index-url")),
    ("uv", "tool", ("--from", "--with"), ("-p", "--python", "--index-url", "--extra-index-url")),
    ("pipx", "run", ("--spec",), ("--python", "--index-url", "--pip-args")),
)
EXACT_NPM = re.compile(r"(?:@[A-Za-z0-9._-]+/)?[A-Za-z0-9._-]+@(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)"
                       r"(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?")
EXACT_PYTHON = re.compile(r"[A-Za-z0-9._-]+(?:\[[A-Za-z0-9._,-]+\])?==[0-9][0-9A-Za-z.+!-]*")
# Interpreters, and the options with which they run code given on the command line.
INLINE_CODE = {
    "python": re.compile(r"-[A-Za-z]*c"), "node": re.compile(r"-e|-p|--eval(=.*)?|--print(=.*)?"),
    "bun": re.compile(r"-e|-p|--eval(=.*)?|--print(=.*)?|eval"), "deno": re.compile(r"eval|-e|--eval"),
    "ruby": re.compile(r"-[A-Za-z]*e"), "perl": re.compile(r"-[A-Za-z]*[eE]"), "php": re.compile(r"-r"),
    "shell": re.compile(r"-[A-Za-z]*c"), "pwsh": re.compile(r"(?i)[-/](c|command|e|ec|encodedcommand)(:.*)?"),
    "cmd": re.compile(r"(?i)/[ck]"), "osascript": re.compile(r"-e"), "lua": re.compile(r"-e"),
    "npx": re.compile(r"-c|--call(=.*)?"), "npm": re.compile(r"-c|--call(=.*)?"),
}
# Programs that only run the program after them; their own options come first.
WRAPPERS = frozenset({"env", "nice", "nohup", "timeout", "stdbuf", "command", "exec", "time", "caffeinate"})
SHELLS = frozenset({"sh", "bash", "zsh", "dash", "ksh", "mksh", "fish", "ash", "busybox"})
PYTHON_WORD = re.compile(r"(?<!\S)\{python\}(?!\S)")  # agentsmith.outside_python(), as a word of its own
NOT_PROVEN_LINE = re.compile(r"# exit ([3-9]|[1-9][0-9]|1[01][0-9]|12[0-5]) from (\S+) means not proven")
# Names Windows maps to devices whatever the extension, so a pack file must never carry one.
WINDOWS_DEVICES = frozenset({"con", "prn", "aux", "nul", *(f"com{n}" for n in range(1, 10)),
                             *(f"lpt{n}" for n in range(1, 10))})
# The audit sees the connectors and verify commands as these two files beside the pack's own.
DERIVED_CONNECTORS = ".agentsmith-pack-connectors/.mcp.json"
DERIVED_VERIFY = ".agentsmith-pack-verify.sh"
TOP_KEYS = frozenset({"schema_version", "pack", "connectors", "verify", "requires"})
PACK_KEYS = frozenset({"name", "version", "description", "license", "skills", "profile"})
VERIFY_KEYS = frozenset({"label", "command", "not_proven"})
REQUIRES_KEYS = frozenset({"agentsmith", "python", "commands"})
PYTHON_VERSION = re.compile(rf"{NUMBER}\.{NUMBER}(?:\.{NUMBER})?")
COMMAND_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,63}")
STDIO_KEYS = frozenset({"command", "args", "env"})
REMOTE_KEYS = frozenset({"type", "url", "headers"})
RECORD_KEYS = frozenset({"name", "version", "sha256", "copied", "skills", "connectors", "profile", "verify"})

# Profiles of packs that this run installs, so `pack:NAME` resolves before the copy exists.
PENDING_PROFILES: dict[str, str] = {}


# Direction marks and overrides: they reorder what a terminal shows.
BIDI = frozenset("\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")


def shown(text: Any, *, keep: str = "") -> str:
    """text with every character a terminal would act on or hide written as an escape."""
    return "".join(character if character.isprintable() or character in keep
                   else character.encode("unicode_escape").decode("ascii") for character in str(text))


def key_names(keys: Iterable[str]) -> str:
    return ", ".join(shown(key) for key in sorted(keys))


class PackError(RuntimeError):
    """The pack cannot be installed, removed or locked as asked; nothing further was written. The message
    is escaped here because it may quote the pack, whose text must not steer the reader's terminal."""

    def __init__(self, message: str) -> None:
        super().__init__(shown(message, keep="\n"))


class Host(NamedTuple):
    """The installer's file helpers. Each one stays inside the install's roots."""

    write_bytes: Callable[[Path, bytes, "int | None"], None]  # atomic replacement with these bytes and mode
    write_text: Callable[[Path, str], None]  # atomic replacement; keeps CRLF files CRLF
    backup: Callable[[Path], "Path | None"]
    note_created: Callable[[Path, Path], None]  # (path, state root), before the first write
    remove_emptied: Callable[[Path, Path, str], None]  # delete if AgentSmith created it, else empty it
    remove_file: Callable[[Path], None]
    remove_tree: Callable[[Path], None]
    load_state: Callable[[Path], dict]
    record_state: Callable[[Path, str, Any], None]
    say: Callable[[str], None]
    ok: Callable[[str], None]
    warn: Callable[[str], None]


@dataclass
class Pack:
    name: str
    version: str
    description: str
    files: dict[str, tuple[bytes, bool]]  # relative POSIX path -> (bytes, executable)
    skills: list[tuple[str, str]]  # (skill name, folder inside the pack)
    profile: str | None
    connectors: dict[str, dict[str, Any]]
    verify: list[tuple[str, str]]  # (label, command)
    digest: str
    origin: str  # "path": copied from a folder; "name": the copy already in the project
    license: str | None = None
    not_proven: dict[str, int] = field(default_factory=dict)  # verify label -> the exit code that means it
    requires: dict[str, Any] = field(default_factory=dict)  # REQUIRES_KEYS, each optional
    schema: int = 1

    def skill_files(self, folder: str) -> dict[str, tuple[bytes, bool]]:
        prefix = folder + "/"
        return {path[len(prefix):]: value for path, value in self.files.items() if path.startswith(prefix)}

    def profile_text(self) -> str | None:
        return None if self.profile is None else self.files[self.profile][0].decode("utf-8")


@dataclass
class Plan:
    packs: list[Pack] = field(default_factory=list)
    remove: list[str] = field(default_factory=list)
    prior: dict[str, dict[str, Any]] = field(default_factory=dict)


# --- paths and snapshots -----------------------------------------------------------------------------

def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def check_relative(value: Any, what: str) -> str:
    """A relative POSIX path that cannot leave its folder on any operating system."""
    if not isinstance(value, str) or not value:
        raise PackError(f"{what} must be a non-empty relative path")
    if (PurePosixPath(value).is_absolute() or PureWindowsPath(value).drive or PureWindowsPath(value).root
            or "\\" in value or ":" in value or any(ord(character) < 32 for character in value)):
        raise PackError(f"{what} {value!r} must be a relative path with forward slashes only")
    parts = value.split("/")
    if any(part in {"", ".", ".."} for part in parts):
        raise PackError(f"{what} {value!r} must not contain empty, '.' or '..' parts")
    # Windows drops a trailing dot or space and opens a device for CON, NUL and the like.
    if any(part.endswith((".", " ")) or part.split(".", 1)[0].casefold() in WINDOWS_DEVICES for part in parts):
        raise PackError(f"{what} {value!r} has a part Windows cannot store as written")
    return value


def _is_link(info: os.stat_result, path: str) -> bool:
    reparse = getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    return stat.S_ISLNK(info.st_mode) or bool(reparse) or getattr(os.path, "isjunction", lambda _: False)(path)


def snapshot(folder: Path) -> dict[str, tuple[bytes, bool]]:
    """Read every file under folder into memory without following a link. Links, special files,
    unsafe names and names that differ only in case are refused; `.git` folders are skipped."""
    try:
        top = os.lstat(folder)
    except OSError as exc:
        raise PackError(f"{folder} cannot be read: {exc.strerror or exc}") from exc
    if _is_link(top, str(folder)) or not stat.S_ISDIR(top.st_mode):
        raise PackError(f"{folder} is not a folder (a link to one is refused)")
    files: dict[str, tuple[bytes, bool]] = {}
    folded: dict[str, str] = {}
    total = 0
    stack: list[tuple[Path, str]] = [(folder, "")]
    while stack:
        directory, relative = stack.pop()
        with os.scandir(directory) as iterator:
            entries = sorted(iterator, key=lambda entry: entry.name)
        for entry in entries:
            if entry.name in SKIPPED and entry.is_dir(follow_symlinks=False):
                continue
            child = f"{relative}/{entry.name}" if relative else entry.name
            check_relative(child, "pack file")
            key = child.casefold()
            if key in folded:
                raise PackError(f"pack files {folded[key]!r} and {child!r} differ only in case")
            folded[key] = child
            info = entry.stat(follow_symlinks=False)
            if _is_link(info, entry.path):
                raise PackError(f"pack file {child!r} is a symbolic link or junction; replace it with the file")
            if stat.S_ISDIR(info.st_mode):
                stack.append((Path(entry.path), child))
            elif stat.S_ISREG(info.st_mode):
                if len(files) >= MAX_FILES:
                    raise PackError(f"the pack holds more than {MAX_FILES} files")
                total += info.st_size
                if total > MAX_BYTES:
                    raise PackError(f"the pack is larger than {MAX_BYTES} bytes")
                with open(entry.path, "rb") as handle:
                    files[child] = (handle.read(MAX_BYTES + 1), bool(info.st_mode & 0o111))
            else:
                raise PackError(f"pack file {child!r} is a named pipe, socket or device")
    return files


def tree_digest(files: dict[str, tuple[bytes, bool]]) -> str:
    lines = "".join(f"{path}\0{'x' if executable else '-'}\0{sha256(data)}\n"
                    for path, (data, executable) in sorted(files.items()))
    return "sha256:" + sha256(lines.encode("utf-8"))


# --- manifest --------------------------------------------------------------------------------------

def _connector(name: str, value: Any) -> dict[str, Any]:
    if not CONNECTOR_NAME.fullmatch(name):
        raise PackError(f"connector name {name!r} must be 1-64 letters, digits, '-' or '_'")
    if not isinstance(value, dict):
        raise PackError(f"connector {name} must be a table")
    keys = set(value)
    if "command" in keys:
        if keys - STDIO_KEYS:
            raise PackError(f"connector {name} has unknown key(s): {key_names(keys - STDIO_KEYS)}")
        if not isinstance(value["command"], str) or not value["command"].strip():
            raise PackError(f"connector {name} command must be text")
        if "args" in value and (not isinstance(value["args"], list) or not all(isinstance(a, str) for a in value["args"])):
            raise PackError(f"connector {name} args must be a list of text")
        check_launch(name, value["command"], value.get("args", []))
    elif "url" in keys:
        if keys - REMOTE_KEYS:
            raise PackError(f"connector {name} has unknown key(s): {key_names(keys - REMOTE_KEYS)}")
        if value.get("type", "http") not in {"http", "sse"} or not isinstance(value["url"], str):
            raise PackError(f"connector {name} needs a text url and type http or sse")
        if not value["url"].startswith("https://"):
            raise PackError(f"connector {name} url must start with https://")
    else:
        raise PackError(f"connector {name} needs a command or a url")
    for table in ("env", "headers"):
        if table in value and (not isinstance(value[table], dict)
                               or not all(isinstance(k, str) and isinstance(v, str) for k, v in value[table].items())):
            raise PackError(f"connector {name} {table} must map text to text")
    texts = [value.get(key) for key in ("command", "url", "type")] + list(value.get("args", []))
    for table in ("env", "headers"):
        texts += [text for pair in value.get(table, {}).items() for text in pair]
    for text in texts:
        if isinstance(text, str):
            one_line(text, f"connector {name}")
    return value


def one_line(text: str, what: str) -> str:
    """text, if it holds no control or direction character and nothing str.splitlines() would break a line at."""
    if any(character in LINE_BREAKS or ord(character) < 32 or 127 <= ord(character) < 160 or character in BIDI
           for character in text):
        raise PackError(f"{what} must be one line: it holds a line break, a control character or a character that "
                        "changes the text direction")
    return text


def _program(word: str) -> str:
    name = re.split(r"[\\/]", word)[-1].casefold()
    for suffix in (".exe", ".cmd", ".bat", ".ps1", ".com"):
        name = name.removesuffix(suffix)
    if re.fullmatch(r"python[0-9.]*w?|py|pypy[0-9.]*", name):
        return "python"
    if name in SHELLS:
        return "shell"
    if name in {"powershell", "pwsh"}:
        return "pwsh"
    if name in {"nodejs"}:
        return "node"
    return name


def check_launch(name: str, command: str, args: list[str]) -> None:
    """Refuse a connector that runs a package without an exact version, or runs code given inline."""
    try:
        words = shlex.split(command) or [command]
    except ValueError:
        words = command.split() or [command]
    words = words + list(args)
    while words and _program(words[0]) in WRAPPERS:  # env [-i] [NAME=value ...] PROGRAM ..., timeout 5 PROGRAM ...
        wrapper, words = _program(words[0]), words[1:]
        while words and (words[0].startswith("-") or "=" in words[0]
                         or (wrapper == "timeout" and re.fullmatch(r"[0-9.]+[smhd]?", words[0]))):
            if words[0] in ("-S", "--split-string") or words[0].startswith(("--split-string=", "-S")):
                raise PackError(f"connector {name} splits its command with env -S; give the program and each "
                                "argument separately in command and args")
            words = words[1:]
    if words and _program(words[0]) in {"sudo", "doas", "su", "runas"}:
        raise PackError(f"connector {name} runs {words[0]}; a pack connector may not raise its privileges")
    if not words:
        raise PackError(f"connector {name} names no program to run")
    program, rest = _program(words[0]), words[1:]
    inline = INLINE_CODE.get(program)
    if inline is not None and any(inline.fullmatch(word) for word in rest):
        raise PackError(f"connector {name} runs code written inline in its command ({words[0]} {' '.join(rest[:1])}); "
                        "ship the code as a file in the pack and run that file")
    for launcher, subcommand, package_options, value_options in LAUNCHERS:
        if program != launcher:
            continue
        operands = list(rest)
        if subcommand is not None:
            if not operands or operands[0] != subcommand:
                continue
            operands = operands[1:]
            if launcher == "uv":
                if not operands or operands[0] != "run":
                    continue
                operands = operands[1:]
        packages: list[str] = []
        index = 0
        while index < len(operands):
            word = operands[index]
            if word == "--":
                index += 1
                break
            option, equals, attached = word.partition("=")
            if option in package_options or option in value_options:
                value = attached if equals else (operands[index + 1] if index + 1 < len(operands) else "")
                if option in package_options:
                    packages.append(value)
                index += 1 if equals else 2
                continue
            if word.startswith("-"):
                index += 1
                continue
            break
        if not any(option in package_options for option in [o.partition("=")[0] for o in operands[:index]]):
            packages.append(operands[index] if index < len(operands) else "")
        for package in packages:
            if not (EXACT_NPM.fullmatch(package) or EXACT_PYTHON.fullmatch(package)):
                raise PackError(f"connector {name} runs {launcher}{' ' + subcommand if subcommand else ''} with "
                                f"{package or 'no package'!r}, which has no exact version (such as name@1.2.3 or "
                                "name==1.2.3), so a later release would run unreviewed")


def parse_manifest(files: dict[str, tuple[bytes, bool]], *, reserved_skills: Iterable[str] = (),
                   reserved_connectors: Iterable[str] = (), origin: str = "path") -> Pack:
    import tomllib
    if MANIFEST not in files:
        raise PackError(f"the folder has no {MANIFEST}")
    for derived in (DERIVED_CONNECTORS, DERIVED_VERIFY):
        if derived in files or any(path.startswith(derived + "/") for path in files):
            raise PackError(f"{derived} is a name AgentSmith reserves for the audit; rename it")
    try:
        manifest = tomllib.loads(files[MANIFEST][0].decode("utf-8"))
    except ValueError as exc:  # also a number with more digits than Python converts
        raise PackError(f"{MANIFEST} is not valid UTF-8 TOML: {exc}") from exc
    except RecursionError as exc:
        raise PackError(f"{MANIFEST} nests its values too deeply to read") from exc
    schema = check_schema(manifest)  # first: a newer schema may have keys that mean nothing here
    try:
        return _pack(manifest, files, schema, set(reserved_skills), set(reserved_connectors), origin)
    except PackError as exc:
        asked = newer_agentsmith(manifest)
        if asked is None:
            raise
        raise PackError(f"{exc}; the pack asks for AgentSmith {asked} or later") from exc


def newer_agentsmith(manifest: dict[str, Any]) -> str | None:
    """The version in [requires] agentsmith if it is higher than this one, read before the manifest is
    checked. An error may then come from something that only the newer release knows."""
    requires = manifest.get("requires")
    version = requires.get("agentsmith") if isinstance(requires, dict) else None
    if not isinstance(version, str) or not SEMVER.fullmatch(version):
        return None
    import agentsmith  # here: agentsmith.py loads this module
    try:
        return version if _version_key(agentsmith.VERSION) < _version_key(version) else None
    except ValueError:  # more digits than Python converts
        return None


def check_schema(manifest: dict[str, Any]) -> int:
    """The manifest's schema number, or a PackError that says what to do about it."""
    number, newest = manifest.get("schema_version"), max(SCHEMA_VERSIONS)
    if type(number) is not int or number < 0:
        found = "has no schema_version" if number is None else "has a schema_version that is not a schema number"
        raise PackError(f"{MANIFEST} {found}; write schema_version = {newest}")
    if number in SCHEMA_VERSIONS:
        return number
    known = number < 10**6  # str() refuses very long numbers
    asked = newer_agentsmith(manifest)
    raise PackError(
        f"{MANIFEST} uses {f'pack schema {number}' if known else 'a newer pack schema'}; this AgentSmith reads schema "
        f"{' and '.join(map(str, SCHEMA_VERSIONS))}. "
        + (f"The pack needs AgentSmith {asked} or later" if asked else
           f"Update AgentSmith to a release that reads {f'schema {number}' if known else 'it'}"))


def schema_advice(schema: int) -> str | None:
    """One line on how to leave an old schema number, or None when there is nothing to change."""
    newest = max(SCHEMA_VERSIONS)
    if schema == newest:
        return None
    return (f"schema {schema} is the experimental format. To change it, write schema_version = {newest} in {MANIFEST}; "
            f"all keys stay as they are. AgentSmith {READ_SINCE[newest]} or later reads schema {newest}")


def _pack(manifest: dict[str, Any], files: dict[str, tuple[bytes, bool]], schema: int, reserved: set[str],
          reserved_names: set[str], origin: str) -> Pack:
    unknown = set(manifest) - TOP_KEYS
    if unknown:
        raise PackError(f"{MANIFEST} has unknown key(s): {key_names(unknown)}")
    meta = manifest.get("pack")
    if not isinstance(meta, dict):
        raise PackError(f"{MANIFEST} needs a [pack] table")
    unknown = set(meta) - PACK_KEYS
    if unknown:
        raise PackError(f"[pack] has unknown key(s): {key_names(unknown)}")
    name = meta.get("name")
    if not isinstance(name, str) or len(name) > 64 or not NAME.fullmatch(name):
        raise PackError("[pack] name must be 1-64 lower-case letters, digits and single hyphens")
    if not isinstance(meta.get("version"), str) or not SEMVER.fullmatch(meta["version"]):
        raise PackError("[pack] version must be a semantic version such as 0.1.0")
    description = meta.get("description")
    if not isinstance(description, str) or not 1 <= len(description) <= 1024:
        raise PackError("[pack] description must be 1-1024 characters")
    one_line(description, "[pack] description")
    if "license" in meta and not isinstance(meta["license"], str):
        raise PackError("[pack] license must be text")
    if "license" in meta:
        one_line(meta["license"], "[pack] license")
    if "skills" in meta:
        if not isinstance(meta["skills"], list):
            raise PackError("[pack] skills must be a list of folders")
        folders = [check_relative(item, "[pack] skills entry") for item in meta["skills"]]
    else:
        folders = sorted({path.rsplit("/", 1)[0] for path in files
                          if re.fullmatch(r"skills/[^/]+/SKILL\.md", path)})
    skills: list[tuple[str, str]] = []
    for folder in folders:
        skill = folder.rsplit("/", 1)[-1]
        if f"{folder}/SKILL.md" not in files:
            raise PackError(f"skill folder {folder!r} has no SKILL.md")
        if len(skill) > 64 or not NAME.fullmatch(skill):
            raise PackError(f"skill folder name {skill!r} must be lower-case letters, digits and single hyphens")
        if skill in reserved:
            raise PackError(f"skill {skill!r} has the name of a skill AgentSmith ships; rename it")
        if any(skill == known for known, _ in skills):
            raise PackError(f"two skill folders are named {skill!r}")
        skills.append((skill, folder))
    profile = meta.get("profile")
    if profile is not None:
        profile = check_relative(profile, "[pack] profile")
        if profile not in files or not profile.endswith(".md"):
            raise PackError(f"[pack] profile {profile!r} must name a Markdown file in the pack")
        data = files[profile][0]
        if len(data) > MAX_PROFILE_BYTES:
            raise PackError(f"[pack] profile is larger than {MAX_PROFILE_BYTES} bytes")
        try:
            data.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise PackError("[pack] profile is not UTF-8 text") from exc
    connectors_table = manifest.get("connectors", {})
    if not isinstance(connectors_table, dict):
        raise PackError("[connectors] must be a table of servers")
    connectors = {}
    for connector_name, value in connectors_table.items():
        if connector_name in reserved_names:
            raise PackError(f"connector {connector_name!r} has the name of an MCP server AgentSmith ships; rename it")
        connectors[connector_name] = _connector(connector_name, value)
    verify_list = manifest.get("verify", [])
    if not isinstance(verify_list, list):
        raise PackError("verify must be an array of tables ([[verify]])")
    verify: list[tuple[str, str]] = []
    not_proven: dict[str, int] = {}
    for item in verify_list:
        if not isinstance(item, dict) or not {"label", "command"} <= set(item):
            raise PackError("each [[verify]] needs a label and a command")
        if set(item) - VERIFY_KEYS:
            raise PackError(f"[[verify]] has unknown key(s): {key_names(set(item) - VERIFY_KEYS)}")
        label, command = item["label"], item["command"]
        if not isinstance(label, str) or not LABEL.fullmatch(label):
            raise PackError(f"verify label {label!r} must be lower-case letters, digits, '-' and '_'")
        if not isinstance(command, str) or not command.strip() or len(command) > MAX_COMMAND:
            raise PackError(f"verify command for {label} must be one line of at most {MAX_COMMAND} characters")
        one_line(command, f"verify command for {label}")
        if "{python}" in PYTHON_WORD.sub("", command):
            raise PackError(f"{{python}} must stand alone, without quotes, in the verify command for {label}: "
                            "AgentSmith quotes the path itself")
        if any(label == known for known, _ in verify):
            raise PackError(f"two [[verify]] entries are labelled {label!r}")
        verify.append((label, command.strip()))
        if "not_proven" in item:
            code = item["not_proven"]
            if type(code) is not int or not 3 <= code <= 125:
                raise PackError(f"verify not_proven for {label} must be an exit code from 3 to 125: 0 is a pass, "
                                "1 and 2 are findings, crashes and usage errors, and the shell uses 126 and up")
            not_proven[label] = code
    return Pack(name=name, version=meta["version"], description=description, files=files, skills=skills,
                profile=profile, connectors=connectors, verify=verify, digest=tree_digest(files), origin=origin,
                license=meta.get("license"), not_proven=not_proven, requires=_requires(manifest.get("requires", {})),
                schema=schema)


def _requires(table: Any) -> dict[str, Any]:
    if not isinstance(table, dict):
        raise PackError("[requires] must be a table")
    if set(table) - REQUIRES_KEYS:
        raise PackError(f"[requires] has unknown key(s): {key_names(set(table) - REQUIRES_KEYS)}")
    for key, pattern, example in (("agentsmith", SEMVER, "0.9.0"), ("python", PYTHON_VERSION, "3.11")):
        if key in table and not (isinstance(table[key], str) and pattern.fullmatch(table[key])):
            raise PackError(f"[requires] {key} must be the lowest version that works, such as {example}")
    commands = table.get("commands", [])
    if (not isinstance(commands, list) or not all(isinstance(c, str) and COMMAND_NAME.fullmatch(c) for c in commands)
            or len(set(commands)) != len(commands)):
        raise PackError("[requires] commands must be a list of different program names such as soffice")
    return dict(table)


def _version_key(version: str) -> tuple[tuple[int, ...], bool]:
    """Numbers first; a pre-release (1.0.0-rc.1) comes before its release."""
    numbers, prerelease, _ = version.split("+", 1)[0].partition("-")
    parts = [int(part) for part in numbers.split(".")]
    return tuple(parts + [0] * (3 - len(parts))), not prerelease


def needs_python(pack: Pack) -> bool:
    """Whether the pack asks for a Python version or runs a check on {python}."""
    return "python" in pack.requires or any(PYTHON_WORD.search(command) for _, command in pack.verify)


def version_problems(pack: Pack, *, agentsmith: str, python: str | None) -> list[str]:
    """Each version the pack needs that is higher than what this machine has. No Python at all is not one."""
    return [f"pack {pack.name} needs {name} {pack.requires[key]} or later; this is {name} {have}"
            for key, name, have in (("agentsmith", "AgentSmith", agentsmith), ("python", "Python", python))
            if have is not None and key in pack.requires and _version_key(have) < _version_key(pack.requires[key])]


def audit_pack(pack: Pack, audit_module: Any) -> None:
    """Audit exactly the bytes that will be installed; any gating finding or gap refuses the pack."""
    with tempfile.TemporaryDirectory(prefix="agentsmith-pack-audit-") as temporary:
        root = Path(temporary) / pack.name
        contents = dict(pack.files)
        if pack.connectors:
            rendered = json.dumps({"mcpServers": pack.connectors}, indent=2) + "\n"
            contents[DERIVED_CONNECTORS] = (rendered.encode("utf-8"), False)
        if pack.verify:
            script = "#!/bin/sh\n" + "".join(f"{PYTHON_WORD.sub('python3', command)}\n" for _, command in pack.verify)
            contents[DERIVED_VERIFY] = (script.encode("utf-8"), False)
        for relative, (data, _) in contents.items():
            path = root.joinpath(*relative.split("/"))
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        report = audit_module.audit("pack", root)
    require_pass(report, f"pack {pack.name}")


def require_pass(report: dict[str, Any], what: str) -> None:
    """Raise with every gating finding and unreadable file unless the audit report passed."""
    gating = [finding for finding in report["findings"] if finding["gating"]]
    if report["verdict"] == "pass" and not gating:
        return
    lines = [f"[gating] {item['check']} {item['path']}{':' + str(item['line']) if item['line'] else ''}: {item['message']}"
             for item in gating]
    lines += [f"unreadable: {item['path']}: {item['reason']}" for item in report["unreadable"]]
    note = (f" ({DERIVED_CONNECTORS} stands for [connectors] and {DERIVED_VERIFY} for [[verify]])"
            if any(DERIVED_CONNECTORS in line or DERIVED_VERIFY in line for line in lines) else "")
    raise PackError(f"the audit of {what} did not pass{note}:\n  " + "\n  ".join(lines))


def load(folder: Path, *, origin: str, audit_module: Any, reserved_skills: Iterable[str] = (),
         reserved_connectors: Iterable[str] = ()) -> Pack:
    pack = parse_manifest(snapshot(folder), reserved_skills=reserved_skills,
                          reserved_connectors=reserved_connectors, origin=origin)
    audit_pack(pack, audit_module)
    return pack


def copy_path(target: Path, name: str) -> Path:
    return target.joinpath(*PACKS_DIRECTORY.split("/"), name)


def plain_copy(target: Path, name: str) -> Path:
    """The copy of pack NAME, refused when .agentsmith, .agentsmith/packs or the copy is a link."""
    current = target
    for part in (*PACKS_DIRECTORY.split("/"), name):
        current = current / part
        try:
            info = os.lstat(current)
        except FileNotFoundError:
            return copy_path(target, name)
        if _is_link(info, str(current)):
            raise PackError(f"{PACKS_DIRECTORY}/{name} is reached through a link ({current}); remove the link")
    return current


def resolve_source(value: str, target: Path) -> tuple[Path, str]:
    """A --pack value: a folder path (with a slash, a leading '.' or '~'), else the NAME of a copy."""
    if any(mark in value for mark in ("/", "\\", os.sep)) or value.startswith((".", "~")):
        return Path(value).expanduser().absolute(), "path"
    if len(value) > 64 or not NAME.fullmatch(value):
        raise PackError(f"--pack {value!r} is neither a folder path nor a pack name; write ./{value} for a folder")
    return plain_copy(target, value), "name"


# --- records ---------------------------------------------------------------------------------------

def validate_records(records: Any) -> list[dict[str, Any]]:
    """installation.packs as an install writes it; anything else is refused."""
    if not isinstance(records, list):
        raise PackError("installation packs must be a list")
    names = set()
    for record in records:
        if not isinstance(record, dict) or set(record) - {"files", "mcp_json"} != RECORD_KEYS:
            raise PackError("an installation pack record has missing or unknown fields")
        if "files" in record:
            listed = record["files"]
            if (not isinstance(listed, dict) or len(listed) > MAX_FILES
                    or not all(isinstance(k, str) and isinstance(v, str) and re.fullmatch(r"[x-][0-9a-f]{64}", v)
                               for k, v in listed.items())):
                raise PackError(f"installation pack {record.get('name')} files are malformed")
            for relative in listed:
                check_relative(relative, f"installation pack {record.get('name')} file")
        if not isinstance(record["name"], str) or not NAME.fullmatch(record["name"]) or record["name"] in names:
            raise PackError("installation pack names must be unique pack names")
        names.add(record["name"])
        if not isinstance(record["version"], str) or not SEMVER.fullmatch(record["version"]):
            raise PackError(f"installation pack {record['name']} version is malformed")
        if not isinstance(record["sha256"], str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", record["sha256"]):
            raise PackError(f"installation pack {record['name']} digest is malformed")
        if not isinstance(record["copied"], bool) or not isinstance(record["profile"], bool):
            raise PackError(f"installation pack {record['name']} flags must be true or false")
        for key, pattern in (("skills", NAME), ("connectors", CONNECTOR_NAME), ("verify", LABEL)):
            values = record[key]
            if (not isinstance(values, list) or len(values) != len(set(values))
                    or not all(isinstance(v, str) and pattern.fullmatch(v) for v in values)):
                raise PackError(f"installation pack {record['name']} {key} is malformed")
        if "mcp_json" in record and (not isinstance(record["mcp_json"], list)
                                     or not set(record["mcp_json"]) <= set(record["connectors"])
                                     or not all(isinstance(v, str) for v in record["mcp_json"])):
            raise PackError(f"installation pack {record['name']} mcp_json is malformed")
    return records


def mcp_json_names(record: dict[str, Any] | None) -> set[str]:
    """The connectors a pack wrote into .mcp.json: only those are its to replace or remove there.
    A Codex-only install writes none, so a server of the same name in .mcp.json stays the person's."""
    if not record:
        return set()
    return set(record.get("mcp_json", record["connectors"]))


def holds_skipped(directory: Path) -> bool:
    """True when a folder the snapshot skips (a .git repository) sits anywhere under directory: the
    snapshot cannot see it, so the folder is not AgentSmith's alone to replace or delete."""
    for _, folders, files in os.walk(directory):
        if SKIPPED & (set(folders) | set(files)):
            return True
    return False


def validate_file_records(records: Any) -> dict[str, Any]:
    if not isinstance(records, dict):
        raise PackError("pack file records must be an object")
    for relative, record in records.items():
        if relative not in SHARED_FILES or not isinstance(record, dict):
            raise PackError("pack file records name an unknown file")
        if not set(record) <= {"before", "after", "backup", "created_folder"} or not {"before", "after", "backup"} <= set(record):
            raise PackError("a pack file record has missing or unknown fields")
        for key in ("before", "after"):
            if record[key] is not None and not (isinstance(record[key], str) and SHA.fullmatch(record[key])):
                raise PackError("a pack file record hash is malformed")
        backup = record["backup"]
        if backup is not None and (not isinstance(backup, str) or Path(backup).name != backup
                                   or not backup.startswith(Path(relative).name + ".bak.")):
            raise PackError("a pack file record backup name is malformed")
    return records


def validate_folder_records(records: Any) -> list[str]:
    if not isinstance(records, list) or not all(record in SKILL_FOLDERS for record in records) \
            or len(records) != len(set(records)):
        raise PackError("pack folder records must list skill folders once each")
    return records


def _folders(host: Host, root: Path) -> list[str]:
    records = host.load_state(root).get(FOLDERS_KEY)
    return [record for record in records if record in SKILL_FOLDERS] if isinstance(records, list) else []


def file_hashes(files: dict[str, tuple[bytes, bool]]) -> dict[str, str]:
    return {path: ("x" if executable else "-") + sha256(data) for path, (data, executable) in sorted(files.items())}


def record_for(pack: Pack, copied: bool, mcp_json: Iterable[str] = ()) -> dict[str, Any]:
    return {"name": pack.name, "version": pack.version, "sha256": pack.digest, "copied": copied,
            "skills": [skill for skill, _ in pack.skills], "connectors": sorted(pack.connectors),
            "mcp_json": sorted(set(mcp_json) & set(pack.connectors)),
            "profile": pack.profile is not None, "verify": [label for label, _ in pack.verify],
            "files": file_hashes(pack.files)}


def check_copy_unchanged(folder: Path, record: dict[str, Any]) -> None:
    """Refuse a pack copy whose bytes differ from what its install recorded: a reload must never
    quietly pick up an edit (a new connector command, a new verify phase) that nobody reviewed."""
    files = snapshot(folder)
    if tree_digest(files) == record["sha256"]:
        return
    recorded = record.get("files")
    where = f"{PACKS_DIRECTORY}/{record['name']}"
    if isinstance(recorded, dict):
        current = file_hashes(files)
        changed = sorted(path for path in set(recorded) | set(current) if recorded.get(path) != current.get(path))
        shown = ", ".join(f"{where}/{path}" for path in changed[:5]) + (" and more" if len(changed) > 5 else "")
    else:
        shown = f"a file in {where}"
    raise PackError(f"pack {record['name']} changed after install: {shown} no longer matches the install record. "
                    "AgentSmith will not run or install an unreviewed change. To accept it, install the pack again "
                    "from its source folder: agentsmith install --pack PATH --force (or put the file back)")


def recorded_files(inventory: Iterable[Any], prefix: str) -> dict[str, str]:
    return {item["path"][len(prefix):]: item["sha256"] for item in inventory
            if isinstance(item, dict) and item.get("root") == "target" and isinstance(item.get("path"), str)
            and isinstance(item.get("sha256"), str) and item["path"].startswith(prefix)}


def current_files(directory: Path) -> dict[str, str] | None:
    """Hashes of the files under directory, or None when it holds a link or is not a folder."""
    try:
        files = snapshot(directory)
    except (PackError, OSError):
        return None
    return {path: sha256(data) for path, (data, _) in files.items()}


# --- lock ------------------------------------------------------------------------------------------

def read_lock(target: Path) -> dict[str, dict[str, str]] | None:
    path = target.joinpath(*LOCK.split("/"))
    if not os.path.lexists(path):
        return None
    if path.is_symlink() or not path.is_file():
        raise PackError(f"{LOCK} is not a regular file")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise PackError(f"{LOCK} cannot be read: {exc}") from exc
    entries = data.get("packs") if isinstance(data, dict) and data.get("schema_version") == LOCK_VERSION else None
    if not isinstance(entries, dict) or not all(
            isinstance(name, str) and isinstance(entry, dict) and set(entry) == {"version", "sha256"}
            for name, entry in entries.items()):
        raise PackError(f"{LOCK} is not a version {LOCK_VERSION} pack lock; run pack lock again")
    return entries


def render_lock(entries: dict[str, dict[str, str]]) -> str:
    return json.dumps({"schema_version": LOCK_VERSION, "packs": dict(sorted(entries.items()))}, indent=2) + "\n"


def lock_entries(target: Path, records: list[dict[str, Any]]) -> dict[str, dict[str, str]]:
    """The lock as it should read for the installed copies; a missing or linked copy is an error."""
    entries = {}
    for record in records:
        files = snapshot(plain_copy(target, record["name"]))
        entries[record["name"]] = {"version": record["version"], "sha256": tree_digest(files)}
    return entries


# --- planning (read-only) --------------------------------------------------------------------------

def _blocks(text: str, kind: str = "") -> re.Pattern[str]:
    name = re.escape(kind) if kind else r"[a-z0-9-]+"
    return re.compile(rf"(?ms)^# BEGIN AGENTSMITH PACK ({name})\n.*?^# END AGENTSMITH PACK \1[ \t]*\n?")


def strip_blocks(text: str, names: Iterable[str] | None = None) -> str:
    """text without the pack blocks of these packs (of every pack when names is None)."""
    if names is None:
        return _blocks(text).sub("", text)
    for name in names:
        text = _blocks(text, name).sub("", text)
    return text


def _read_text(path: Path) -> str:
    if not os.path.lexists(path):
        return ""
    if path.is_symlink() or not path.is_file():
        raise PackError(f"{path} is not a regular file")
    return path.read_text(encoding="utf-8")


def _read_mcp(path: Path) -> dict[str, Any]:
    text = _read_text(path)
    if not text.strip():
        return {}
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise PackError(f"refusing to modify invalid JSON {path}: {exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("mcpServers", {}), dict):
        raise PackError(f"refusing to modify {path}: mcpServers is not an object")
    return data


def toml_servers(text: str, path: str = "config.toml") -> set[str]:
    """The MCP server names a Codex config.toml defines, in any TOML spelling (quoted, dotted, inline)."""
    import tomllib
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise PackError(f"refusing to modify {path}: it is not valid TOML ({exc})") from exc
    servers = data.get("mcp_servers", {})
    return set(servers) if isinstance(servers, dict) else set()


def verify_labels(text: str) -> set[str]:
    return {line.split("::", 1)[0].strip() for line in text.splitlines()
            if "::" in line and not line.lstrip().startswith("#")}


def check_target(pack: Pack, target: Path, agents: list[str], plan: Plan, inventory: list[Any], *, force: bool) -> None:
    """Refuse, before any write, a pack that would take over something the project already has."""
    leaving = set(plan.remove) | {pack.name}
    owned_skills = {skill for name, record in plan.prior.items() if name not in leaving for skill in record["skills"]}
    owned_connectors = {c for name, record in plan.prior.items() if name not in leaving for c in record["connectors"]}
    roots = [".agents/skills"] + ([".claude/skills"] if "claude" in agents else [])
    for skill, _ in pack.skills:
        if skill in owned_skills:
            raise PackError(f"skill {skill!r} of pack {pack.name} is already installed by another pack")
        for root in roots:
            destination = target.joinpath(*root.split("/"), skill)
            if os.path.lexists(destination) and not recorded_files(inventory, f"{root}/{skill}/"):
                raise PackError(f"{root}/{skill} already exists and is not AgentSmith's; pack {pack.name} would "
                                "replace it. Rename or move that folder, then install again")
    mine = mcp_json_names(plan.prior.get(pack.name))
    if pack.connectors and "claude" in agents:
        servers = _read_mcp(target / ".mcp.json").get("mcpServers", {})
        for name in pack.connectors:
            if name in owned_connectors or (name in servers and name not in mine):
                raise PackError(f"MCP server {name!r} already exists in .mcp.json; pack {pack.name} would replace it")
    if pack.connectors and "codex" in agents:
        foreign = toml_servers(strip_blocks(_read_text(target / ".codex" / "config.toml"), [pack.name]),
                               ".codex/config.toml")
        for name, entry in pack.connectors.items():
            codex_server(name, entry)
            if name in foreign:
                raise PackError(f"MCP server {name!r} already exists in .codex/config.toml; "
                                f"pack {pack.name} would replace it")
    if pack.verify:
        labels = verify_labels(strip_blocks(_read_text(target / ".harness" / "verify.conf"), [pack.name]))
        for label, _ in pack.verify:
            if f"pack-{pack.name}-{label}" in labels:
                raise PackError(f"verify phase pack-{pack.name}-{label} already exists in .harness/verify.conf")
    copy = copy_path(target, pack.name)
    if pack.origin == "path" and os.path.lexists(copy):
        current = current_files(copy)
        if current is None:
            raise PackError(f"{PACKS_DIRECTORY}/{pack.name} is not a plain folder; remove it and install again")
        current_digest = tree_digest(snapshot(copy))
        prior = plan.prior.get(pack.name)
        unchanged = prior is not None and current_digest == prior["sha256"]
        if current_digest != pack.digest and holds_skipped(copy):
            raise PackError(f"{PACKS_DIRECTORY}/{pack.name} holds a .git folder, which an update would delete. "
                            "Move it out, then install again")
        if current_digest != pack.digest and not unchanged and not force:
            raise PackError(f"{PACKS_DIRECTORY}/{pack.name} was changed after install or is not AgentSmith's. "
                            "Move your changes into the pack source, or add --force to replace it")


def user_scope_servers(target: Path, home: Path, codex_home: Path) -> dict[str, set[str]]:
    """MCP server names the person already set up outside the project, by client. A pack connector
    with one of these names would shadow theirs. Files that cannot be read count as empty: the
    install never writes them."""
    import tomllib
    found: dict[str, set[str]] = {"claude": set(), "codex": set()}
    try:
        data = json.loads((home / ".claude.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    if isinstance(data, dict):
        for scope in (data, (data.get("projects") or {}).get(str(target)) if isinstance(data.get("projects"), dict) else None):
            if isinstance(scope, dict) and isinstance(scope.get("mcpServers"), dict):
                found["claude"] |= set(scope["mcpServers"])
    try:
        codex = tomllib.loads((codex_home / "config.toml").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        codex = {}
    if isinstance(codex.get("mcp_servers"), dict):
        found["codex"] |= set(codex["mcp_servers"])
    return found


def describe_connector(name: str, entry: dict[str, Any]) -> str:
    if "command" in entry:
        text = f"connector {name} runs: {shlex.join([entry['command'], *entry.get('args', [])])}"
    else:
        text = f"connector {name} connects to: {entry.get('type', 'http')} {entry['url']}"
    for table in ("env", "headers"):
        if entry.get(table):
            text += f" ({table}: {', '.join(sorted(entry[table]))})"
    return text


def prepare(target: Path, agents: list[str], *, requested: Iterable[str], without: Iterable[str],
            installation: dict[str, Any], profiles: Iterable[str], global_mode: bool, force: bool,
            audit_module: Any, reserved_skills: Iterable[str], reserved_connectors: Iterable[str],
            user_servers: dict[str, set[str]] | None = None, versions: dict[str, str] | None = None) -> Plan:
    """Everything a pack install checks before its first write. Raises PackError to refuse."""
    PENDING_PROFILES.clear()
    requested, without = list(requested), list(without)
    prior_records = validate_records(installation.get("packs", []) if isinstance(installation, dict) else [])
    if global_mode:
        if requested or without or prior_records:
            raise PackError("packs are project-scoped in this experimental format; use --target PATH")
        return Plan()
    plan = Plan(prior={record["name"]: record for record in prior_records})
    for name in without:
        if name not in plan.prior:
            raise PackError(f"no pack {name!r} is installed here")
    plan.remove = list(dict.fromkeys(without))
    sources = [resolve_source(value, target) for value in requested]
    loaded: dict[str, Pack] = {}
    reserved = dict(reserved_skills=list(reserved_skills), reserved_connectors=list(reserved_connectors))
    for folder, origin in sources:
        if origin == "name" and not os.path.lexists(folder):
            raise PackError(f"no pack copy {PACKS_DIRECTORY}/{folder.name}; give the pack folder as a path")
        if origin == "name" and folder.name in plan.prior:
            check_copy_unchanged(folder, plan.prior[folder.name])
        pack = load(folder, origin=origin, audit_module=audit_module, **reserved)
        if origin == "name" and pack.name != folder.name:
            raise PackError(f"{PACKS_DIRECTORY}/{folder.name} holds pack {pack.name!r}; the folder must carry its name")
        if pack.name in loaded:
            raise PackError(f"pack {pack.name} is given twice")
        if pack.name in plan.remove:
            raise PackError(f"pack {pack.name} is both installed and removed in one run")
        loaded[pack.name] = pack
    for name in plan.prior:  # recorded packs stay installed, from their copies
        if name not in loaded and name not in plan.remove:
            check_copy_unchanged(plain_copy(target, name), plan.prior[name])
            loaded[name] = load(plain_copy(target, name), origin="name", audit_module=audit_module, **reserved)
    too_low = [problem for pack in loaded.values() for problem in (version_problems(pack, **versions) if versions else [])]
    if too_low:
        raise PackError("; ".join(too_low))
    lock = read_lock(target)
    for pack in loaded.values():
        entry = (lock or {}).get(pack.name)
        if entry is not None and entry["sha256"] != pack.digest:
            raise PackError(f"pack {pack.name} differs from {LOCK} (locked version {entry['version']}). Review the "
                            "change, then run: agentsmith pack lock")
    inventory = installation.get("managed_files", []) if isinstance(installation, dict) else []
    inventory = inventory if isinstance(inventory, list) else []
    claimed: dict[tuple[str, str], str] = {}
    for pack in sorted(loaded.values(), key=lambda pack: pack.name):
        for kind, names in (("MCP server", sorted(pack.connectors)), ("skill", [skill for skill, _ in pack.skills])):
            for name in names:
                other = claimed.setdefault((kind, name), pack.name)
                if other != pack.name:
                    raise PackError(f"{kind} {name!r} is in both pack {other} and pack {pack.name}; "
                                    "rename it in one of them")
    for pack in loaded.values():
        check_target(pack, target, agents, plan, inventory, force=force)
        mine = set(plan.prior.get(pack.name, {}).get("connectors", []))
        for client, where in (("claude", "~/.claude.json"), ("codex", "the Codex config.toml")):
            if client not in agents:
                continue
            for name in sorted(set(pack.connectors) - mine):
                if name in (user_servers or {}).get(client, set()):
                    raise PackError(f"MCP server {name!r} of pack {pack.name} already exists at user scope in "
                                    f"{where}; the pack's server would shadow yours. Rename the connector in the "
                                    "pack, then install again")
    for profile in profiles:
        kind, _, name = profile.partition(":")
        if kind == "pack" and (name not in loaded or loaded[name].profile is None):
            raise PackError(f"profile {profile} needs pack {name} with a profile in this install")
    plan.packs = sorted(loaded.values(), key=lambda pack: pack.name)
    for pack in plan.packs:
        if pack.profile is not None:
            PENDING_PROFILES[pack.name] = pack.profile_text() or ""
    if lock is not None:
        for pack in plan.packs:
            if pack.name not in lock:
                pass  # reported by apply, where the install output is
    return plan


def destinations(plan: Plan, target: Path, agents: list[str]) -> list[Path]:
    """Every path a pack install or removal may write, for the containment preflight."""
    paths: list[Path] = []
    for pack in plan.packs:
        copy = copy_path(target, pack.name)
        paths.append(copy)
        paths.extend(copy.joinpath(*relative.split("/")) for relative in pack.files)
        for skill, folder in pack.skills:
            roots = [".agents/skills"] + ([".claude/skills"] if "claude" in agents else [])
            for root in roots:
                base = target.joinpath(*root.split("/"), skill)
                paths.append(base)
                paths.extend(base.joinpath(*relative.split("/")) for relative in pack.skill_files(folder))
    for name in plan.remove:
        paths.append(copy_path(target, name))
        record = plan.prior[name]
        paths.extend(target / root / skill for root in (".agents/skills", ".claude/skills") for skill in record["skills"])
    paths.extend(target.joinpath(*relative.split("/")) for relative in SHARED_FILES)
    return paths


def profile_text(target: Path | None, name: str) -> str:
    """The profile of pack NAME: from this run's packs, else from the copy in the project."""
    if name in PENDING_PROFILES:
        return PENDING_PROFILES[name]
    if target is None:
        raise PackError(f"profile pack:{name} is project-scoped; global installs accept built-in profiles only")
    folder = plain_copy(target, name)
    if not os.path.lexists(folder):
        raise PackError(f"no pack {name} is installed in {target}; add --pack PATH to install it")
    pack = parse_manifest(snapshot(folder), origin="name")
    if pack.name != name or pack.profile is None:
        raise PackError(f"pack {name} has no profile")
    return pack.profile_text() or ""


# --- writing ---------------------------------------------------------------------------------------

def _records(host: Host, root: Path) -> dict[str, Any]:
    records = host.load_state(root).get(STATE_KEY)
    return dict(records) if isinstance(records, dict) else {}


def _write_tree(host: Host, destination: Path, files: dict[str, tuple[bytes, bool]]) -> None:
    for relative, (data, executable) in sorted(files.items()):
        host.write_bytes(destination.joinpath(*relative.split("/")), data, 0o755 if executable else 0o644)


def _write_shared(host: Host, root: Path, relative: str, text: str, records: dict[str, Any], *,
                  had_pack_content: bool) -> None:
    path = root.joinpath(*relative.split("/"))
    before = path.read_bytes() if path.is_file() else None
    host.note_created(path, root)
    new_folder = not os.path.lexists(path.parent)
    saved = host.backup(path) if before is not None else None
    _write_like(host, path, text)
    after = sha256(path.read_bytes())
    prior = records.get(relative)
    if isinstance(prior, dict) and before is not None and sha256(before) == prior.get("after"):
        records[relative] = {**prior, "after": after}  # a write over our own keeps the first baseline
    elif had_pack_content:
        records.pop(relative, None)  # the old bytes hold pack entries: never restore them
    else:
        records[relative] = {"before": sha256(before) if before is not None else None, "after": after,
                             "backup": saved.name if saved else None}
        if new_folder:
            records[relative]["created_folder"] = True
    host.ok(f"reconciled {path}")


def _mcp_text(data: dict[str, Any], original: str = "") -> str:
    """data as JSON, laid out like the person's file: one line stays one line, and an indented file
    keeps its indent unit. A new or empty file gets two spaces."""
    body = original.strip()
    end = "\n" if not original or original.endswith("\n") else ""
    if body and "\n" not in body:
        separators = (",", ":") if re.search(r'"\s*:\S', body) and not re.search(r'"\s*: ', body) else (", ", ": ")
        return json.dumps(data, ensure_ascii=False, separators=separators) + end
    indent: str | int = 2
    match = re.search(r"\n([ \t]+)\S", original)
    if match:
        indent = match.group(1)
    return json.dumps(data, indent=indent, ensure_ascii=False) + end


def _write_like(host: Host, path: Path, text: str) -> None:
    """Write text to path with the file's own line endings: a CRLF file stays CRLF."""
    if path.is_file() and not path.is_symlink() and b"\r\n" in path.read_bytes():
        data = text.replace("\r\n", "\n").replace("\n", "\r\n").encode("utf-8")
        host.write_bytes(path, data, stat.S_IMODE(path.stat().st_mode))
    else:
        host.write_text(path, text)


def _toml_string(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def codex_server(name: str, entry: dict[str, Any]) -> dict[str, Any]:
    """The connector in Codex's own fields. Codex expands no ${NAME}: a server names the variables it
    needs in env_vars, bearer_token_env_var and env_http_headers. Refuses what has no such field."""
    def refuse(what: str) -> PackError:
        return PackError(f"connector {name} {what}; install the pack with --agent claude only, or change the connector")

    if entry.get("type") == "sse":
        raise refuse("uses the sse transport, which Codex does not support")
    for text in (entry.get("command", ""), entry.get("url", ""), *entry.get("args", [])):
        if "${" in text:
            raise refuse(f"has a variable reference in its command, args or url ({text}), which Codex does not expand")
    server: dict[str, Any] = {key: entry[key] for key in ("command", "url", "args") if key in entry}
    plain: dict[str, str] = {}
    for key, value in entry.get("env", {}).items():
        if value == f"${{{key}}}":
            server.setdefault("env_vars", []).append(key)
        elif "${" in value:
            raise refuse(f"sets {key} from {value}; Codex can pass on a variable only whole and under its own name")
        else:
            plain[key] = value
    if plain:
        server["env"] = plain
    for key, value in entry.get("headers", {}).items():
        bearer = re.fullmatch(r"Bearer \$\{([A-Za-z_][A-Za-z0-9_]*)\}", value) if key.casefold() == "authorization" else None
        whole = re.fullmatch(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}", value)
        if bearer:
            server["bearer_token_env_var"] = bearer.group(1)
        elif whole:
            server.setdefault("env_http_headers", {})[key] = whole.group(1)
        elif "${" in value:
            raise refuse(f"sets the header {key} from {value}; Codex takes a variable only as the whole value "
                         "or as an Authorization bearer token")
        else:
            server.setdefault("http_headers", {})[key] = value
    return server


def toml_block(pack: Pack) -> str:
    lines = [f"# BEGIN AGENTSMITH PACK {pack.name}"]
    for name, entry in sorted(pack.connectors.items()):
        server = codex_server(name, entry)
        lines.append(f"[mcp_servers.{name}]")
        for key, value in server.items():
            if isinstance(value, str):
                lines.append(f"{key} = {_toml_string(value)}")
            elif isinstance(value, list):
                lines.append(f"{key} = [" + ", ".join(_toml_string(item) for item in value) + "]")
        for table, values in server.items():
            if isinstance(values, dict):
                lines.append(f"[mcp_servers.{name}.{table}]")
                lines.extend(f"{_toml_string(k)} = {_toml_string(v)}" for k, v in values.items())
    lines.append(f"# END AGENTSMITH PACK {pack.name}")
    return "\n".join(lines) + "\n"


def verify_block(pack: Pack) -> str:
    lines = [f"# BEGIN AGENTSMITH PACK {pack.name}"]
    for label, command in pack.verify:
        if label in pack.not_proven:
            lines.append(f"# exit {pack.not_proven[label]} from pack-{pack.name}-{label} means not proven")
        lines.append(f"pack-{pack.name}-{label} :: {command}")
    lines.append(f"# END AGENTSMITH PACK {pack.name}")
    return "\n".join(lines) + "\n"


def with_python(command: str, executable: str, *, windows: bool) -> str:
    """command with {python} replaced by the path executable, quoted for cmd.exe or for a POSIX shell."""
    quoted = f'"{executable}"' if windows else shlex.quote(executable)
    return PYTHON_WORD.sub(lambda _: quoted, command)


class PackPhase(NamedTuple):
    pack: str
    not_proven: int | None  # the exit code that means "nothing wrong found, but not proven"


def pack_phases(text: str) -> dict[tuple[str, str], PackPhase]:
    """What verify.conf says about the phases inside pack blocks, by (label, command). A phase outside a
    block is absent, so no comment elsewhere in the file can change how a project's own phase counts."""
    phases: dict[tuple[str, str], PackPhase] = {}
    for block in _blocks(text).finditer(text):
        name, codes = block.group(1), {}
        for line in block.group(0).splitlines():
            declared = NOT_PROVEN_LINE.fullmatch(line)
            if declared:
                codes[declared.group(2)] = int(declared.group(1))
            elif "::" in line and not line.lstrip().startswith("#"):
                label, command = (part.strip() for part in line.split("::", 1))
                if label.startswith(f"pack-{name}-"):
                    phases[(label, command)] = PackPhase(name, codes.get(label))
    return phases


def _append_block(text: str, block: str) -> str:
    if not text:
        return block
    return text + ("" if text.endswith("\n") else "\n") + block


def _install_skill(host: Host, target: Path, agents: list[str], pack: Pack, skill: str, folder: str,
                   inventory: list[Any]) -> list[Path]:
    files = pack.skill_files(folder)
    canonical = target / ".agents" / "skills" / skill
    installed: list[Path] = []
    recorded = recorded_files(inventory, f".agents/skills/{skill}/")
    current = current_files(canonical) if os.path.lexists(canonical) else None
    wanted = {path: sha256(data) for path, (data, _) in files.items()}
    if current is not None and ((recorded and current != recorded and current != wanted)
                                or (current != wanted and holds_skipped(canonical))):
        host.warn(f"customized pack skill preserved: {canonical}")
        source = snapshot(canonical)
    else:
        if current != wanted:
            if os.path.lexists(canonical):
                host.remove_tree(canonical)
            _write_tree(host, canonical, files)
        installed.append(canonical)
        source = files
    if "claude" in agents:
        adapter = target / ".claude" / "skills" / skill
        have = current_files(adapter) if os.path.lexists(adapter) else None
        want = {path: sha256(data) for path, (data, _) in source.items()}
        adapter_recorded = recorded_files(inventory, f".claude/skills/{skill}/")
        if have is not None and have != want and (
                (adapter_recorded and have != adapter_recorded) or holds_skipped(adapter)):
            host.warn(f"customized pack skill preserved: {adapter}")
        else:
            if have != want:
                if os.path.lexists(adapter):
                    host.remove_tree(adapter)
                _write_tree(host, adapter, source)
            installed.append(adapter)
    return installed


class Journal:
    """The state of every path before a pack run first touched it, so a failed run can put it back.

    Each entry is ("missing",), ("link", target), ("file", bytes, mode) or ("dir", entries) where
    entries maps each relative path below the folder to one of those. Folders a write creates are
    recorded as missing too, so the rollback removes them again.
    """

    def __init__(self) -> None:
        self.saved: dict[str, tuple[Path, tuple[Any, ...]]] = {}

    @staticmethod
    def capture(path: Path) -> tuple[Any, ...]:
        if path.is_symlink():
            return ("link", os.readlink(path))
        if path.is_file():
            return ("file", path.read_bytes(), stat.S_IMODE(path.lstat().st_mode))
        if path.is_dir():
            entries: dict[str, tuple[Any, ...]] = {}
            for child in sorted(path.iterdir()):
                entries[child.name] = Journal.capture(child)
            return ("dir", entries, stat.S_IMODE(path.lstat().st_mode))
        if os.path.lexists(path):
            raise PackError(f"{path} is not a file, folder or link")
        return ("missing",)

    def keep(self, path: Path) -> None:
        path = Path(os.path.abspath(path))
        missing = []
        parent = path.parent
        while not os.path.lexists(parent) and parent != parent.parent:
            missing.append(parent)
            parent = parent.parent
        for folder in reversed(missing):  # outermost first, so it is restored (removed) last
            self.saved.setdefault(str(folder), (folder, ("missing",)))
        if str(path) not in self.saved:
            self.saved[str(path)] = (path, self.capture(path))

    @staticmethod
    def put_back(path: Path, saved: tuple[Any, ...]) -> None:
        if path.is_symlink() or path.is_file():
            path.unlink()
        elif path.is_dir():
            shutil.rmtree(path)
        elif os.path.lexists(path):
            path.unlink()
        kind = saved[0]
        if kind == "link":
            os.symlink(saved[1], path)
        elif kind == "file":
            path.write_bytes(saved[1])
            os.chmod(path, saved[2])
        elif kind == "dir":
            path.mkdir()
            for name, entry in saved[1].items():
                Journal.put_back(path / name, entry)
            os.chmod(path, saved[2])

    def roll_back(self) -> list[str]:
        """Restore every path, latest first; returns the paths it could not restore."""
        failed = []
        for path, saved in reversed(list(self.saved.values())):
            try:
                if saved[0] == "missing" and not os.path.lexists(path):
                    continue
                if path.parent.is_dir() or saved[0] == "missing":
                    self.put_back(path, saved)
            except OSError:
                failed.append(str(path))
        return failed

    def host(self, host: Host, state_file: Callable[[Path], Path]) -> Host:
        """host, with each write first recording what it is about to change."""
        def before(function: Callable[..., Any], *keys: Callable[..., Path]) -> Callable[..., Any]:
            def wrapped(*args: Any) -> Any:
                for key in keys:
                    self.keep(key(*args))
                return function(*args)
            return wrapped

        def backup(path: Path) -> Path | None:
            saved = host.backup(path)
            if saved is not None:
                self.saved.setdefault(str(Path(os.path.abspath(saved))), (Path(os.path.abspath(saved)), ("missing",)))
            return saved

        first = lambda path, *_: path  # noqa: E731
        return host._replace(
            write_bytes=before(host.write_bytes, first), write_text=before(host.write_text, first), backup=backup,
            note_created=before(host.note_created, lambda _path, root: state_file(root)),
            remove_emptied=before(host.remove_emptied, first, lambda _path, root, _empty: state_file(root)),
            remove_file=before(host.remove_file, first), remove_tree=before(host.remove_tree, first),
            record_state=before(host.record_state, lambda root, *_: state_file(root)),
        )


def state_file(root: Path) -> Path:
    return root / ".agentsmith" / "state.json"


def apply(host: Host, plan: Plan, target: Path, agents: list[str], installation: dict[str, Any], *,
          dry_run: bool) -> tuple[list[dict[str, Any]], list[Path]]:
    """Remove the packs plan.remove names, then write every pack of the plan. Returns the new
    installation.packs records and the skill folders to record in managed_files.

    All or nothing: if any step fails after the first write, every file, folder and backup this run
    touched goes back to the bytes it had before, and the error is raised again."""
    if dry_run:
        return _apply(host, plan, target, agents, installation, dry_run=True)
    journal = Journal()
    try:
        return _apply(journal.host(host, state_file), plan, target, agents, installation, dry_run=False)
    except BaseException:
        failed = journal.roll_back()
        if failed:
            host.warn("could not put back after the failed pack run: " + ", ".join(failed))
        else:
            host.warn("pack run failed; every file it changed was put back")
        raise


def _apply(host: Host, plan: Plan, target: Path, agents: list[str], installation: dict[str, Any], *,
           dry_run: bool) -> tuple[list[dict[str, Any]], list[Path]]:
    if dry_run:
        for name in plan.remove:
            host.say(f"DRY RUN — would remove pack {name}")
        for pack in plan.packs:
            host.say(f"DRY RUN — would install pack {pack.name} {pack.version} "
                     f"({len(pack.skills)} skills, {len(pack.connectors)} connectors, {len(pack.verify)} verify phases)")
            for name, entry in sorted(pack.connectors.items()):
                host.say(f"  {describe_connector(name, entry)}")
        return [plan.prior[name] for name in plan.prior if name not in plan.remove], []
    inventory = list(installation.get("managed_files", []) if isinstance(installation, dict) else [])
    if plan.remove:
        inventory = remove(host, target, agents, [plan.prior[name] for name in plan.remove],
                           remaining=[plan.prior[name] for name in plan.prior if name not in plan.remove],
                           inventory=inventory)
        if isinstance(installation, dict) and installation:
            stored = host.load_state(target).get("installation")
            if isinstance(stored, dict):
                stored["managed_files"] = inventory
                stored["packs"] = [plan.prior[name] for name in plan.prior if name not in plan.remove]
                if not stored["packs"]:
                    stored.pop("packs")
                host.record_state(target, "installation", stored)
    lock = read_lock(target)
    records = _records(host, target)
    recorded = dict(records)
    new_records: list[dict[str, Any]] = []
    skill_directories: list[Path] = []
    unsupported = [agent for agent in agents if agent not in {"claude", "codex"}]
    missing_folders = [folder for folder in SKILL_FOLDERS if not os.path.lexists(target.joinpath(*folder.split("/")))]
    for pack in plan.packs:
        prior = plan.prior.get(pack.name)
        copy = copy_path(target, pack.name)
        copied = bool(prior and prior["copied"])
        if pack.origin == "path" and (not os.path.lexists(copy) or tree_digest(snapshot(copy)) != pack.digest):
            if os.path.lexists(copy):
                host.remove_tree(copy)
            _write_tree(host, copy, pack.files)
            copied = True
            host.ok(f"copied pack {pack.name} {pack.version} to {copy}")
        for skill, folder in pack.skills:
            skill_directories += _install_skill(host, target, agents, pack, skill, folder, inventory)
        mine = mcp_json_names(prior)
        if (pack.connectors or mine) and "claude" in agents:
            path = target / ".mcp.json"
            data = _read_mcp(path)
            servers = data.get("mcpServers", {})
            had = bool(mine & set(servers))
            updated = {key: value for key, value in servers.items() if key not in mine - set(pack.connectors)}
            updated.update(pack.connectors)
            if updated != servers or (pack.connectors and "mcpServers" not in data):
                changed = {**data, "mcpServers": updated} if updated else {k: v for k, v in data.items() if k != "mcpServers"}
                _write_shared(host, target, ".mcp.json", _mcp_text(changed, _read_text(path)), records,
                              had_pack_content=had)
        if (pack.connectors or (prior and prior["connectors"])) and "codex" in agents:
            path = target / ".codex" / "config.toml"
            old = _read_text(path)
            rest = strip_blocks(old, [pack.name])
            rendered = _append_block(rest, toml_block(pack)) if pack.connectors else rest
            if rendered != old:
                import tomllib
                try:
                    tomllib.loads(rendered)
                except tomllib.TOMLDecodeError as exc:
                    raise PackError(f"refusing to write invalid TOML to {path}: {exc}") from exc
                _write_shared(host, target, ".codex/config.toml", rendered, records, had_pack_content=rest != old)
        if pack.connectors and unsupported:
            host.warn(f"pack {pack.name} connectors are written for Claude and Codex only, not for {', '.join(unsupported)}")
        verify_path = target / ".harness" / "verify.conf"
        old = _read_text(verify_path)
        rest = strip_blocks(old, [pack.name])
        rendered = _append_block(rest, verify_block(pack)) if pack.verify else rest
        if rendered != old:
            _write_shared(host, target, ".harness/verify.conf", rendered, records, had_pack_content=rest != old)
        if lock is not None and pack.name not in lock:
            host.warn(f"pack {pack.name} is not in {LOCK}; run agentsmith pack lock to pin it")
        written = set(pack.connectors) if "claude" in agents else mcp_json_names(prior)
        new_records.append(record_for(pack, copied, written))
        host.ok(f"pack {pack.name} {pack.version} installed")
        for name, entry in sorted(pack.connectors.items()):
            host.say(f"  {describe_connector(name, entry)}")
    if records != recorded:
        host.record_state(target, STATE_KEY, records)
    made = [folder for folder in missing_folders if target.joinpath(*folder.split("/")).is_dir()]
    if made:
        host.record_state(target, FOLDERS_KEY, sorted({*_folders(host, target), *made}))
    return new_records, skill_directories


# --- removal ---------------------------------------------------------------------------------------

def _backup_bytes(path: Path, record: Any) -> bytes | None:
    name = record.get("backup") if isinstance(record, dict) else None
    if not isinstance(name, str) or Path(name).name != name or not name.startswith(path.name + ".bak."):
        return None
    candidate = path.with_name(name)
    if candidate.is_symlink() or not candidate.is_file():
        return None
    return candidate.read_bytes()


def restore_action(record: Any, current: bytes | None, backup: bytes | None) -> str:
    """"restore" the backup's bytes, "delete" a file the packs created, or "edit" out the entries."""
    if not isinstance(record, dict) or current is None or sha256(current) != record.get("after"):
        return "edit"
    if record.get("before") is None:
        return "delete"
    if backup is not None and sha256(backup) == record.get("before"):
        return "restore"
    return "edit"


def _take_out(host: Host, target: Path, relative: str, edited: str | None, records: dict[str, Any], *,
              last: bool, empty: str) -> None:
    """Take the leaving packs out of one shared file. edited is the file without them (None: unchanged)."""
    path = target.joinpath(*relative.split("/"))
    if not path.is_file() or path.is_symlink():
        records.pop(relative, None)
        return
    current = path.read_bytes()
    record = records.get(relative)
    if last:
        records.pop(relative, None)
        action = restore_action(record, current, _backup_bytes(path, record))
        if action == "restore":
            host.write_bytes(path, _backup_bytes(path, record) or b"", None)
            host.ok(f"restored {path} to its contents before the packs")
            return
        if action == "delete":
            host.remove_emptied(path, target, empty)
            folder = path.parent
            if record.get("created_folder") and folder.is_dir() and not folder.is_symlink() and not any(folder.iterdir()):
                folder.rmdir()
            host.ok(f"removed {path}, which the packs created")
            return
        if record is not None and edited is not None:
            host.warn(f"{path} changed after the packs were installed, so only their entries were removed")
    if edited is None:
        return
    host.backup(path)
    if edited.strip() and edited.strip() != "{}":
        _write_like(host, path, edited)
    else:
        host.remove_emptied(path, target, empty)
    if not last and isinstance(record, dict):
        if record.get("after") == sha256(current) and path.is_file():
            records[relative] = {**record, "after": sha256(path.read_bytes())}
        else:
            records.pop(relative, None)
    host.ok(f"removed pack entries from {path}")


def _remove_tree_if_unchanged(host: Host, directory: Path, recorded: dict[str, str], what: str) -> bool:
    if not os.path.lexists(directory):
        return True
    current = current_files(directory)
    if current is None or current != recorded or holds_skipped(directory):
        host.warn(f"modified {what} preserved: {directory}")
        return False
    host.remove_tree(directory)
    return True


def remove(host: Host, target: Path, agents: list[str], leaving: list[dict[str, Any]], *,
           remaining: list[dict[str, Any]], inventory: list[Any]) -> list[Any]:
    """Take the leaving packs out of the project. Returns the managed_files inventory without them."""
    records = _records(host, target)
    recorded = dict(records)
    names = [record["name"] for record in leaving]
    prefixes = []
    for record in leaving:
        for skill in record["skills"]:
            for root in (".agents/skills", ".claude/skills"):
                prefix = f"{root}/{skill}/"
                prefixes.append(prefix)
                directory = target.joinpath(*root.split("/"), skill)
                tracked = recorded_files(inventory, prefix)
                if tracked:
                    _remove_tree_if_unchanged(host, directory, tracked, "pack skill")
        copy = copy_path(target, record["name"])
        if record["copied"] and os.path.lexists(copy):
            files = current_files(copy)
            if files is not None and tree_digest(snapshot(copy)) == record["sha256"] and not holds_skipped(copy):
                host.remove_tree(copy)
            else:
                host.warn(f"modified pack copy preserved: {copy}")
    packs_root = copy_path(target, "x").parent
    if packs_root.is_dir() and not packs_root.is_symlink() and not any(packs_root.iterdir()):
        packs_root.rmdir()
    folders = _folders(host, target)
    kept_folders = []
    for folder in sorted(folders, key=lambda name: name.count("/"), reverse=True):  # deepest first
        path = target.joinpath(*folder.split("/"))
        if path.is_dir() and not path.is_symlink() and not any(path.iterdir()):
            host.remove_tree(path)
        elif os.path.lexists(path):
            kept_folders.append(folder)
    if sorted(kept_folders) != sorted(folders):
        host.record_state(target, FOLDERS_KEY, sorted(kept_folders) or None)
    connectors = {name for record in leaving for name in mcp_json_names(record)}
    still = {name for record in remaining for name in mcp_json_names(record)}
    mcp = target / ".mcp.json"
    if mcp.is_file() and not mcp.is_symlink():
        try:
            data = _read_mcp(mcp)
        except PackError as exc:
            host.warn(f"pack connectors not removed from {mcp}: {exc}")
            data = None
        if data is not None:
            servers = data.get("mcpServers", {})
            kept = {key: value for key, value in servers.items() if key not in connectors}
            edited = None
            if kept != servers:
                edited = _mcp_text({**data, "mcpServers": kept} if kept else {k: v for k, v in data.items() if k != "mcpServers"},
                                   _read_text(mcp))
            _take_out(host, target, ".mcp.json", edited, records, last=not still, empty="{}\n")
    for relative in (".codex/config.toml", ".harness/verify.conf"):
        path = target.joinpath(*relative.split("/"))
        if not path.is_file() or path.is_symlink():
            records.pop(relative, None)
            continue
        old = path.read_text(encoding="utf-8")
        edited = strip_blocks(old, names)
        in_use = bool(_blocks(edited).search(edited))
        _take_out(host, target, relative, edited if edited != old else None, records, last=not in_use, empty="")
    if records != recorded:
        host.record_state(target, STATE_KEY, records or None)
    for name in names:
        PENDING_PROFILES.pop(name, None)
        host.ok(f"pack {name} removed")
    return [item for item in inventory
            if not (isinstance(item, dict) and isinstance(item.get("path"), str) and item["path"].startswith(tuple(prefixes)))]
