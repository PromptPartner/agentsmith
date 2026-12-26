"""Read-only audit of a skill, plugin, MCP configuration or pack before it is installed.

Standard library only. Nothing in the artifact is executed, fetched or changed. A gating finding
fails the audit; an advisory finding is reported and never fails it. Findings never carry file
content: secrets are named by pattern, characters by code point, and every label is escaped.
"""
from __future__ import annotations

import codecs
import json
import os
from pathlib import Path, PurePosixPath
import re
import shlex
import stat
from typing import Any
import unicodedata
from urllib.parse import urlsplit

SCHEMA_VERSION = 1
KINDS = ("skill", "plugin", "mcp", "pack")
MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_SKILL_MD_BYTES = 256 * 1024
MAX_TOTAL_BYTES = 20 * 1024 * 1024
MAX_ENTRIES = 4000
MAX_DEPTH = 24
PADDING_RUN = 64 * 1024
PADDING_WHITESPACE_MIN = 256 * 1024
PADDING_WHITESPACE_SHARE = 0.9
PACK_MANIFEST = "agentsmith-pack.toml"
AGENT_PLUGIN_VERSIONS = ("1.0.0", "1.1.0")  # hooks.json and the three newer manifest fields exist since 1.1.0

# Agent Skills fields; claude.ai uploads and the Skills API refuse any other key with a hard error.
PORTABLE_KEYS = ("name", "description", "license", "compatibility", "metadata", "allowed-tools")
CLAUDE_CODE_KEYS = frozenset({
    "when_to_use", "argument-hint", "arguments", "disable-model-invocation", "user-invocable",
    "disallowed-tools", "model", "effort", "context", "agent", "background", "hooks", "paths", "shell",
})
SKILL_NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
RESERVED_SKILL_WORDS = ("anthropic", "claude")
CLAUDE_RESERVED_NAMES = frozenset({"claude", "anthropic", "claude-code", "claude-mods"})
CLAUDE_RESERVED_PREFIXES = ("claude-", "anthropic-", "anthropics-", "cc-plugin-")
CLAUDE_PATH_KEYS = ("skills", "commands", "agents", "hooks", "mcpServers", "lspServers", "outputStyles", "workflows")
CLAUDE_KNOWN_KEYS = frozenset({
    "$schema", "name", "version", "displayName", "description", "author", "homepage", "repository",
    "license", "keywords", "metadata", "defaultEnabled", "engines", "network", "dependencies", "types",
    "channels", "experimental", "userConfig", *CLAUDE_PATH_KEYS,
})
AGENT_PLUGIN_KEYS = frozenset({"$schema", "name", "version", "description", "author", "homepage",
                               "repository", "license", "keywords", "extensions"})
AGENT_PLUGIN_KEYS_1_1 = frozenset({"displayName", "privacyPolicyUrl", "termsOfServiceUrl"})
AGENT_HOOK_EVENTS = frozenset({"SessionStart", "UserPromptSubmit", "Stop", "PreToolUse", "PostToolUse"})
AGENT_PLUGIN_NAME = re.compile(r"[a-z0-9](?:[a-z0-9.-]{0,62}[a-z0-9])?")
SCRIPT_SUFFIXES = frozenset({".sh", ".bash", ".zsh", ".ksh", ".fish", ".command", ".ps1", ".psm1",
                             ".bat", ".cmd"})
MARKDOWN_SUFFIXES = frozenset({".md", ".markdown", ".mdx"})
SHELL_FENCES = frozenset({"", "sh", "bash", "shell", "zsh", "ksh", "fish", "console", "terminal",
                          "shell-session", "shellsession", "ps1", "powershell", "pwsh", "cmd", "bat", "batch"})
SECRET_NAME = re.compile(r"(?i)(?:password|passwd|secret|token|api[_-]?key|apikey|access[_-]?key|"
                         r"private[_-]?key|credentials?)$")
SECRET_FLAG = re.compile(r"(?i)--?(?:[a-z0-9]+[-_])*(?:token|api[-_]?key|apikey|password|passwd|secret|"
                         r"access[-_]?key|private[-_]?key|credentials?)"
                         # A personal access token; --include-pat and the like take a pattern.
                         r"|(?i:--?(?:(?:github|gh|gitlab|gl|azure|azdo|ado|devops|bitbucket|jira|figma)[-_])*pat)")
SECRET_HEADER = re.compile(r"(?i)(?:proxy-)?authorization|.*(?:api[-_]?key|apikey|token|secret)")
SECRET_QUERY = re.compile(r"(?i)[?&](?:(?:access_|auth_)?token|(?:api|access)[_-]?key|apikey|key|(?:client_)?secret|password)"
                          r"=([^&#]+)")
# These names hold a method or a plain setting (none, oauth, prod) as often as a credential, so only a
# value that looks random counts.
VAGUE_NAME = re.compile(r"(?i)--?auth|(?!--?(?:in|ex)clude)(?:.*[-_])?pat")
VAGUE_HEADER = re.compile(r"(?i)(?:x-)?(?:key|auth)")
AUTH_QUERY = re.compile(r"(?i)[?&]auth=([^&#]+)")
HEADER_FLAG = re.compile(r"-H=?|(?i:--?(?:[a-z0-9]+[-_])*headers?)=?")
# "Name: value", alone or attached to its flag. Without a header flag the colon needs a space after it,
# so that a scope such as token:read is not read as a header.
HEADER_ARGUMENT = re.compile(r"(?s)(--?[A-Za-z][\w-]*=|-H)?([A-Za-z][A-Za-z0-9_-]*):(\s*)(.+)")
ASSIGNMENT_ARGUMENT = re.compile(r"(?s)(?:--?[A-Za-z][A-Za-z-]*=|-e)?([A-Za-z_][A-Za-z0-9_]*)=(.+)")
# These files hold real values by convention: .env, .env.local, .env-prod, .envrc, prod.env, prod.env.bak. After
# "prod.env" only known endings count, because jest.env.js is code. Sample names are meant to be shared.
ENV_FILE = re.compile(r"(?is)\.env(?:rc)?(?:[._-].*|~)?|.*\.env(?:\.(?:local|dev|development|test|ci|stag(?:e|ing)|prod|production"
                      r"|bak|backup|old|orig|save|swp|tmp))*~?")
ENV_SAMPLE = re.compile(r"(?i)\.env(?:[._-][\w-]+)*[._-](?:example|sample|template|dist)|(?:example|sample|template)\.env")
# Claude Code passes a plain $NAME on as text (seen with 2.1.358), and a pack install converts only ${NAME}
# for Codex, so in a credential $NAME is no reference.
FILLED_REFERENCE = r"\$\{[A-Za-z_][A-Za-z0-9_]*\}"
ENV_REFERENCE = re.compile(r"\$\{[A-Za-z_][A-Za-z0-9_]*\}|\$[A-Za-z_][A-Za-z0-9_]*")

# Download-and-execute shapes the shared recognizer cannot see: a download piped through `sudo`, `env`,
# `tee` or an absolute path into a shell or interpreter, process and command substitution, PowerShell.
_FETCH = r"(?:curl|wget|iwr|irm|invoke-webrequest|invoke-restmethod)"
_SHELLS = r"(?:ba|z|da|k|fi|c|tc)?sh"
_PIPE_INTO = (r"\|\s*(?:sudo\s+(?:-\S+\s+)*)?(?:(?:/\S*/)?env\s+(?:-\S+\s+|[A-Za-z_]\w*=\S*\s+)*)?"
              rf"(?:(?:/\S*/)?{_SHELLS}(?:\.exe)?\b(?!\s+-c\b)"
              r"|(?:/\S*/)?(?:python[0-9.]*|perl|ruby|node|php)\b(?=\s*(?:-\s*)?(?:$|[;&|)#]))"
              r"|iex\b|invoke-expression\b|pwsh\b|powershell(?:\.exe)?\b)")
FETCH = re.compile(rf"\b{_FETCH}\b", re.IGNORECASE)
PIPE_INTO = re.compile(_PIPE_INTO, re.IGNORECASE)
SUBSTITUTION = (
    re.compile(rf"\b{_SHELLS}\s+(?:-\S+\s+)*<\(\s*{_FETCH}\b", re.IGNORECASE),
    re.compile(rf"(?:^|[\s;&|(])(?:source|\.)\s+<\(\s*{_FETCH}\b", re.IGNORECASE),
    re.compile(rf"\b(?:{_SHELLS}\s+(?:-\S+\s+)*-c|eval)\s+[\"']?\$\(\s*{_FETCH}\b", re.IGNORECASE),
)
POWERSHELL_RUN = re.compile(r"\b(?:iex|invoke-expression)\b", re.IGNORECASE)
POWERSHELL_FETCH = re.compile(r"\b(?:iwr|irm|invoke-webrequest|invoke-restmethod|downloadstring)\b", re.IGNORECASE)
PIPE_INTO_IEX = re.compile(r"\|\s*(?:iex|invoke-expression)\b", re.IGNORECASE)


def downloads_and_runs(line: str) -> bool:
    """Whether one line downloads code and runs it. Each search starts once, after the first hit, so a
    long hostile line costs linear time."""
    fetch = FETCH.search(line)
    if fetch and PIPE_INTO.search(line, fetch.end()):
        return True
    if any(pattern.search(line) for pattern in SUBSTITUTION):
        return True
    run = POWERSHELL_RUN.search(line)
    if run and POWERSHELL_FETCH.search(line, run.end()):
        return True
    fetched = POWERSHELL_FETCH.search(line)
    return bool(fetched and PIPE_INTO_IEX.search(line, fetched.end()))


# Double-quoted text is matched in runs with a possessive repeat; one repeat per character kept a
# backtracking record per character (123 MB for a 1 MB quoted line).
LITERAL_QUOTES = re.compile(r"'[^']*'|\"(?:[^\"\\$`]+|\\.)*+\"")
# The shared recognizer in config_audit can only match a line that names a download tool or a package
# launcher, so other lines, and very long ones, go to the cheaper regular expressions alone.
LEXER_LIMIT = 16 * 1024
LEXER_TRIGGER = re.compile(r"(?i)curl|wget|iwr|invoke-webrequest|npx|uvx")
UNICODE_CANDIDATE = re.compile(r"[^\t\n\r\f\x20-\x7e]")
UNPINNED_FALLBACK = re.compile(r"(?:^|[;&|]\s*)(?:npx|uvx)\s+(?:-\S+\s+)*(\S+)")

RULES_CHECKED = (
    {"rule": "Agent Skills frontmatter fields and limits", "source": "https://agentskills.io/specification",
     "checked": "2026-12-11"},
    {"rule": "No XML tags in a skill name or description; no reserved words in a name",
     "source": "https://platform.claude.com/docs/en/agents-and-tools/agent-skills/overview", "checked": "2026-12-11"},
    {"rule": "claude.ai uploads and the Skills API accept only six frontmatter keys",
     "source": "https://code.claude.com/docs/en/skills", "checked": "2026-12-11"},
    {"rule": "The skill packaging check refuses any < or > in a description",
     "source": "https://github.com/anthropics/skills/blob/main/skills/skill-creator/scripts/quick_validate.py",
     "checked": "2026-12-11"},
    {"rule": "Claude plugin manifest, reserved names and component paths",
     "source": "https://code.claude.com/docs/en/plugins-reference", "checked": "2026-12-11"},
    {"rule": "Agent Plugins 1.0.0 and 1.1.0 manifest, mcp.json and hooks.json",
     "source": "https://agent-plugins.org/specification", "checked": "2026-12-26"},
)
LIMITATIONS = (
    "Static checks only: nothing in the artifact was run, fetched or changed, and a pass is no containment claim.",
    "Command recognition is a bounded pattern check, not a shell parser; review complex scripts by hand.",
    "Binary files and bundles are checked for size and padding only.",
)


def agent_schema(version: str, file: str) -> str:
    """The $schema value of plugin.json ("plugin"), mcp.json ("mcp") or hooks.json ("hooks")."""
    return f"https://agent-plugins.org/schemas/{version}/{file}.schema.json"


def agent_version(data: Any, file: str) -> str | None:
    """The Agent Plugins version that this file's $schema names, if the audit knows it."""
    named = data.get("$schema") if isinstance(data, dict) else None
    return next((version for version in AGENT_PLUGIN_VERSIONS if named == agent_schema(version, file)), None)


def _extensions_ok(value: Any) -> bool:
    return isinstance(value, dict) and all(isinstance(item, dict) for item in value.values())


class AuditInputError(Exception):
    """PATH is missing or is not the named kind of artifact (exit status 2)."""


class FrontmatterError(ValueError):
    def __init__(self, message: str, line: int) -> None:
        super().__init__(message)
        self.line = line


class NonString:
    """A plain YAML scalar that a YAML loader would not read as text (bool, int, null, ...)."""

    __slots__ = ("kind", "text")

    def __init__(self, kind: str, text: str) -> None:
        self.kind, self.text = kind, text

    def __eq__(self, other: object) -> bool:
        return isinstance(other, NonString) and (self.kind, self.text) == (other.kind, other.text)

    def __repr__(self) -> str:
        return f"NonString({self.kind!r}, {self.text!r})"


def yaml_kind(value: Any) -> str:
    if isinstance(value, str):
        return "str"
    if isinstance(value, dict):
        return "map"
    if isinstance(value, list):
        return "list"
    return value.kind if isinstance(value, NonString) else type(value).__name__


# --- strict YAML subset for SKILL.md frontmatter -------------------------------------------------

_KEY_LINE = re.compile(r"([A-Za-z0-9_][A-Za-z0-9_.-]*)[ \t]*:(?:[ \t]+(.*))?$")
_YAML_BOOL = frozenset("yes Yes YES no No NO true True TRUE false False FALSE on On ON off Off OFF".split())
_YAML_NULL = frozenset({"", "~", "null", "Null", "NULL"})
_YAML_INT = re.compile(r"[-+]?(?:0b[01_]+|0x[0-9a-fA-F_]+|0[0-7_]+|0|[1-9][0-9_]*(?::[0-5]?[0-9])*)")
_YAML_FLOAT = re.compile(r"[-+]?(?:[0-9][0-9_]*\.[0-9_]*(?:[eE][-+][0-9]+)?|\.[0-9_]+(?:[eE][-+][0-9]+)?"
                         r"|[0-9][0-9_]*(?::[0-5]?[0-9])+\.[0-9_]*|\.(?:inf|Inf|INF))|\.(?:nan|NaN|NAN)")
_YAML_TIMESTAMP = re.compile(r"[0-9]{4}-[0-9]{1,2}-[0-9]{1,2}(?:(?:[Tt]|[ \t]+)[0-9]{1,2}:[0-9]{2}:[0-9]{2}"
                             r"(?:\.[0-9]*)?(?:[ \t]*(?:Z|[-+][0-9]{1,2}(?::[0-9]{2})?))?)?")
_ESCAPES = {"0": "\0", "a": "\a", "b": "\b", "t": "\t", "\t": "\t", "n": "\n", "v": "\v", "f": "\f",
            "r": "\r", "e": "\x1b", " ": " ", '"': '"', "/": "/", "\\": "\\", "N": "\x85", "_": "\xa0",
            "L": "\u2028", "P": "\u2029"}
_HEX_ESCAPES = {"x": 2, "u": 4, "U": 8}


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _blank_or_comment(line: str) -> bool:
    stripped = line.strip()
    return not stripped or stripped.startswith("#")


def _resolve_plain(text: str) -> Any:
    if text in _YAML_NULL:
        return NonString("null", text)
    if text in _YAML_BOOL:
        return NonString("bool", text)
    if _YAML_INT.fullmatch(text):
        return NonString("int", text)
    if _YAML_FLOAT.fullmatch(text):
        return NonString("float", text)
    if _YAML_TIMESTAMP.fullmatch(text):
        return NonString("timestamp", text)
    return text


class _YamlSubset:
    """Block mappings, scalars and one nested level, read the way a YAML loader reads them.

    Anything outside that subset raises FrontmatterError: the audit refuses what it cannot parse.
    """

    def __init__(self, lines: list[str], first_line: int) -> None:
        self.lines, self.base, self.notes = lines, first_line, []

    def error(self, index: int, message: str) -> None:
        raise FrontmatterError(message, self.base + index)

    def tab_check(self, index: int) -> None:
        line = self.lines[index]
        if "\t" in line[: len(line) - len(line.lstrip(" \t"))]:
            self.error(index, "a tab indents this line; YAML forbids tabs in indentation")

    def parse(self) -> dict[str, Any]:
        return self.mapping(0, 0, depth=0)

    def mapping(self, index: int, indent: int, depth: int) -> Any:
        result: dict[str, Any] = {}
        while index < len(self.lines):
            line = self.lines[index]
            if _blank_or_comment(line):
                index += 1
                continue
            self.tab_check(index)
            current = _indent(line)
            if current < indent:
                break
            if current > indent:
                self.error(index, "this line is indented more than the keys around it")
            match = _KEY_LINE.match(line[indent:])
            if not match:
                self.error(index, "expected `key: value` here")
            key = match.group(1)
            if key in result:
                self.error(index, f"duplicate key {key}")
            result[key], index = self.value(match.group(2) or "", index, indent, depth)
        return (result, index) if depth else result

    def value(self, rest: str, index: int, indent: int, depth: int) -> tuple[Any, int]:
        text = rest.strip()
        if not text or text.startswith("#"):
            return self.nested(index, indent, depth)
        first = text[0]
        if first in "|>":
            return self.block_scalar(text, index, indent)
        if first in "'\"":
            return self.quoted(text, index)
        if first in "[{":
            self.error(index, "flow collections ([...] or {...}) are not supported; use a block list or quote the text")
        if first in "&*!":
            self.error(index, "anchors, aliases and tags are not supported")
        if first in "@`%,]}" or (first in "-?:" and (len(text) == 1 or text[1] in " \t")):
            self.error(index, f"a plain value cannot start with {first!r}; quote the value")
        return self.plain(text, index, indent)

    def nested(self, index: int, indent: int, depth: int) -> tuple[Any, int]:
        key_index, index = index, index + 1
        while index < len(self.lines) and _blank_or_comment(self.lines[index]):
            index += 1
        if index >= len(self.lines):
            return NonString("null", ""), index
        self.tab_check(index)
        line = self.lines[index]
        current, stripped = _indent(line), line.strip()
        is_item = stripped == "-" or stripped.startswith("- ")
        if current < indent or (current == indent and not (is_item and depth == 0)):
            return NonString("null", ""), index
        if depth:
            self.error(key_index, "nesting deeper than one level is not supported")
        if is_item:
            return self.sequence(index, current)
        if _KEY_LINE.match(stripped):
            return self.mapping(index, current, depth=1)
        return self.value(stripped, index, indent, depth)

    def sequence(self, index: int, indent: int) -> tuple[list[Any], int]:
        items: list[Any] = []
        while index < len(self.lines):
            line = self.lines[index]
            if _blank_or_comment(line):
                index += 1
                continue
            self.tab_check(index)
            stripped = line.strip()
            if _indent(line) != indent or not (stripped == "-" or stripped.startswith("- ")):
                if _indent(line) > indent:
                    self.error(index, "this line is indented more than the list items around it")
                break
            item, index = self.value(stripped[1:], index, indent, depth=1)
            items.append(item)
        return items, index

    def plain(self, text: str, index: int, indent: int) -> tuple[Any, int]:
        value, ended = self.plain_segment(text, index)
        index, blanks = index + 1, 0
        while not ended and index < len(self.lines):
            line = self.lines[index]
            if not line.strip():
                blanks += 1
                index += 1
                continue
            self.tab_check(index)
            if _indent(line) <= indent or line.lstrip().startswith("#"):
                break
            segment, ended = self.plain_segment(line.strip(), index)
            value += ("\n" * blanks if blanks else " ") + segment
            blanks, index = 0, index + 1
        return _resolve_plain(value), index

    def plain_segment(self, text: str, index: int) -> tuple[str, bool]:
        comment = re.search(r"[ \t]#", text)
        if comment:
            self.notes.append((self.base + index, "a ' #' starts a YAML comment, so the value ends before it; "
                                                  "quote the value if the # belongs to it"))
            text = text[: comment.start()]
        text = text.rstrip()
        if re.search(r":(?:[ \t]|$)", text):
            self.error(index, "a plain value cannot contain ': ' or end with ':'; quote the value")
        return text, bool(comment)

    def quoted(self, text: str, index: int) -> tuple[str, int]:
        quote, start, out = text[0], index, []
        remaining = text[1:]
        while True:
            position, closed, escaped_break = 0, None, False
            while position < len(remaining):
                character = remaining[position]
                if quote == "'" and character == "'":
                    if remaining[position + 1: position + 2] == "'":
                        out.append("'")
                        position += 2
                        continue
                    closed = position
                    break
                if quote == '"' and character == "\\":
                    if position + 1 >= len(remaining):
                        escaped_break = True
                        break
                    decoded, position = self.escape(remaining, position, index)
                    out.append(decoded)
                    continue
                if quote == '"' and character == '"':
                    closed = position
                    break
                out.append(character)
                position += 1
            if closed is not None:
                tail = remaining[closed + 1:]
                if tail.strip() and not re.match(r"[ \t]+#", tail):
                    self.error(index, "unexpected text after the closing quote")
                return "".join(out), index + 1
            if not escaped_break:
                while out and out[-1] in " \t":
                    out.pop()
            index, blanks = index + 1, 0
            while index < len(self.lines) and not self.lines[index].strip():
                blanks += 1
                index += 1
            if index >= len(self.lines):
                self.error(start, "a quoted value is not closed")
            if not escaped_break:
                out.append("\n" * blanks if blanks else " ")
            remaining = self.lines[index].lstrip(" \t")

    def escape(self, text: str, position: int, index: int) -> tuple[str, int]:
        code = text[position + 1]
        if code in _ESCAPES:
            return _ESCAPES[code], position + 2
        width = _HEX_ESCAPES.get(code)
        digits = text[position + 2: position + 2 + width] if width else ""
        if width and re.fullmatch(r"[0-9A-Fa-f]+", digits) and len(digits) == width and int(digits, 16) <= 0x10FFFF:
            return chr(int(digits, 16)), position + 2 + width
        self.error(index, f"unknown escape \\{code} in a double-quoted value")
        raise AssertionError("unreachable")

    def block_scalar(self, header: str, index: int, indent: int) -> tuple[str, int]:
        match = re.fullmatch(r"([|>])([+-]?)([1-9]?)([+-]?)(?:[ \t]+#.*)?[ \t]*", header)
        if not match or (match.group(2) and match.group(4)):
            self.error(index, "unreadable block scalar header")
        style, chomp, explicit = match.group(1), match.group(2) or match.group(4), match.group(3)
        position, collected = index + 1, []
        while position < len(self.lines):
            line = self.lines[position]
            if line.strip() and _indent(line) <= indent:
                break
            collected.append(line if line.strip() else "")
            position += 1
        filled = [line for line in collected if line]
        if not filled:
            return "", position
        content_indent = indent + int(explicit) if explicit else _indent(filled[0])
        if content_indent <= indent:
            self.error(index + 1, "a block scalar's lines must be indented")
        lines = []
        for offset, line in enumerate(collected):
            if line and (_indent(line) < content_indent or "\t" in line[:content_indent]):
                self.error(index + 1 + offset, "a line in a block scalar is indented less than its first line")
            lines.append(line[content_indent:] if line else "")
        trailing = 0
        while lines and not lines[-1]:
            lines.pop()
            trailing += 1
        if style == "|":
            text = "\n".join(lines)
        else:
            text, previous, blanks = "", None, 0
            for line in lines:
                if not line:
                    blanks += 1
                    continue
                kind = "more" if line[0] in " \t" else "normal"
                if previous is None:
                    text += "\n" * blanks
                elif previous == kind == "normal":
                    text += "\n" * blanks if blanks else " "
                else:
                    text += "\n" * (blanks + 1)
                text, previous, blanks = text + line, kind, 0
        if chomp == "+":
            text += "\n" * (1 + trailing)
        elif chomp != "-":
            text += "\n"
        return text, position


def parse_frontmatter(text: str) -> tuple[dict[str, Any], str, int, list[tuple[int, str]], bool]:
    """Return (data, body, body's first line number, advisory notes, CRLF seen) or raise FrontmatterError."""
    if text.startswith("\ufeff"):
        raise FrontmatterError("a byte order mark comes before the opening ---; save the file as UTF-8 without one", 1)
    raw = text.split("\n")
    crlf = any(line.endswith("\r") for line in raw)
    lines = [line[:-1] if line.endswith("\r") else line for line in raw]
    if lines[0] != "---":
        raise FrontmatterError("the file does not start with a --- line, so no frontmatter is read", 1)
    try:
        end = lines.index("---", 1)
    except ValueError:
        raise FrontmatterError("the frontmatter has no closing --- line", 1) from None
    parser = _YamlSubset(lines[1:end], first_line=2)
    data = parser.parse()
    return data, "\n".join(lines[end + 1:]), end + 2, parser.notes, crlf


# --- characters ---------------------------------------------------------------------------------

def _emoji(character: str) -> bool:
    point = ord(character)
    return point >= 0x1F000 or 0x2600 <= point <= 0x27BF or point == 0xFE0F


def _invisible(text: str, position: int) -> bool:
    character = text[position]
    point = ord(character)
    if point < 0x80:
        return (point < 0x20 and character not in "\t\n\r\f") or point == 0x7F
    if 0x80 <= point <= 0x9F or point in (0x115F, 0x1160, 0x3164, 0xFFA0) or 0xE0100 <= point <= 0xE01EF:
        return True
    if unicodedata.category(character) != "Cf":
        return False
    if point == 0xFEFF and position == 0:
        return False
    if point in (0x200C, 0x200D) and 0 < position < len(text) - 1:
        before, after = text[position - 1], text[position + 1]
        if point == 0x200D and _emoji(before) and _emoji(after):
            return False
        if ord(before) > 0x7F and ord(after) > 0x7F and before.isalpha() and after.isalpha():
            return False
    return True


def _code_point(character: str) -> str:
    name = unicodedata.name(character, "")
    return f"U+{ord(character):04X}" + (f" {name}" if name else "")


def _display(value: str, limit: int = 120) -> str:
    """Printable ASCII only: secrets redacted, everything else escaped, long values cut."""
    import agentsmith
    value = agentsmith.redact_secret_text(value)[0]
    escaped = "".join(c if 0x20 <= ord(c) < 0x7F else f"\\u{{{ord(c):x}}}" for c in value)
    return escaped if len(escaped) <= limit else escaped[: limit - 3] + "..."


# --- the audit ----------------------------------------------------------------------------------

def _join(folder: str, name: str) -> str:
    return f"{folder}/{name}" if folder else name


def _parent(relative: str) -> str:
    parent = PurePosixPath(relative).parent.as_posix()
    return "" if parent == "." else parent


def _decode(data: bytes) -> tuple[str | None, bool]:
    """Text and whether it was valid; None for binary data (NUL bytes outside UTF-16)."""
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        try:
            return data.decode("utf-16"), True
        except UnicodeError:
            return None, False
    if b"\0" in data[:8192]:
        return None, False
    try:
        return data.decode("utf-8"), True
    except UnicodeError:
        return data.decode("utf-8", errors="replace"), False


def _read_no_follow(path: Path, limit: int) -> bytes:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0)
    descriptor = os.open(path, flags)
    with os.fdopen(descriptor, "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise OSError("not a regular file")
        return stream.read(limit + 1)


def _longest_run(data: bytes, minimum: int) -> int:
    """Length of the first run of one repeated byte that is at least `minimum` long, else 0.

    Any such run covers a whole aligned block of minimum // 2 bytes, so only uniform blocks are
    measured: linear time, where a back-referencing regex is quadratic on long near-miss runs.
    """
    step = max(1, minimum // 2)
    for start in range(0, len(data) - step + 1, step):
        block = data[start:start + step]
        byte = block[:1]
        if block.count(byte) != step:
            continue
        before = start - len(data[:start].rstrip(byte))
        after = len(data) - start - len(data[start:].lstrip(byte))
        if before + after >= minimum:
            return before + after
    return 0


def _strict_json(text: str) -> Any:
    def no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate JSON key")
            result[key] = value
        return result
    return json.loads(text, object_pairs_hook=no_duplicates)


_REFERENCES = rf"[\"']?{FILLED_REFERENCE}(?:[\s:.,;/@\"'-]*{FILLED_REFERENCE})*[\s:.,;/@\"'-]*"
_KNOWN_SCHEME = r"(?:bearer|basic|token|digest|apikey|api-key|key)"
# Services invent their own words (SSWS, GenieKey, DeepL-Auth-Key). Ten letters without a digit keep a real
# credential out of this place.
_ANY_SCHEME = r"(?:[a-z]{1,10}|(?:[a-z]{1,10}-){1,2}(?:key|token))"
ONLY_REFERENCES = re.compile(rf"(?i)\s*(?:{_KNOWN_SCHEME}\s+)?(?:(?:token|key)=)?{_REFERENCES}")
SCHEME_AND_REFERENCES = re.compile(rf"(?i)\s*(?:{_ANY_SCHEME}\s+)?(?:(?:token|key)=)?{_REFERENCES}")
KEY_FILE_NAME = re.compile(r"(?i)(?:credentials?|private[-_]?key)$")
KEY_FILE_PATH = re.compile(rf"{FILLED_REFERENCE}((?:[/\\][\w .@~()-]+)+)")


def _literal(value: str, *, scheme: bool = False) -> bool:
    """A credential-bearing value that holds a literal rather than only environment references. A secret can
    hide beside a reference, so only separators and a known scheme word (Bearer ${X}) may stand there; with
    scheme, as in a header, any one short word may."""
    allowed = SCHEME_AND_REFERENCES if scheme else ONLY_REFERENCES
    return bool(value.strip()) and not allowed.fullmatch(value)


def _random_looking(value: str) -> bool:
    """Whether a word of value, references left out, looks generated: long, with letters and several digits."""
    return any(re.fullmatch(r"[A-Za-z0-9+/=_.-]{16,}", word) and re.search(r"[A-Za-z]", word)
               and sum(character.isdigit() for character in word) >= 3 for word in re.sub(FILLED_REFERENCE, "", value).split())


def _literal_for(name: str, value: str) -> bool:
    """_literal for a flag or variable of this name. A private key or credentials option may hold the path of
    a file below a reference, such as ${HOME}/.ssh/id; a part that looks random needs a file extension."""
    path = KEY_FILE_PATH.fullmatch(value) if KEY_FILE_NAME.search(name) else None
    if path and not any(_random_looking(part) and "." not in part for part in re.split(r"[/\\]", path[1])):
        return False
    return _literal(value, scheme=name.lower().endswith("token"))


def _credential_setting(name: str, value: str) -> bool:
    """Whether a flag (--api-key) or a variable (API_KEY) of this name holds a literal credential."""
    if SECRET_FLAG.fullmatch(name) if name.startswith("-") else SECRET_NAME.search(name):
        return _literal_for(name, value)
    return bool(VAGUE_NAME.fullmatch(name)) and _random_looking(value)


def _credential_header(name: str, value: str) -> bool:
    if VAGUE_HEADER.fullmatch(name):
        return _random_looking(value)
    return bool(SECRET_HEADER.fullmatch(name)) and _literal(value, scheme=True)


def _credential_argument(argument: str, before: str) -> bool:
    """One MCP argument that writes a credential as a header or an assignment; before is the argument before it."""
    header = HEADER_ARGUMENT.fullmatch(argument)
    if header and (header[3] or HEADER_FLAG.fullmatch(header[1] or before)) and _credential_header(header[2], header[4]):
        return True
    assignment = ASSIGNMENT_ARGUMENT.fullmatch(argument)
    return bool(assignment) and _credential_setting(assignment[1], assignment[2])


def _env_file(relative: str) -> bool:
    """Whether this file is an environment file by its name, or lies in a folder named .env."""
    *folders, name = PurePosixPath(relative).parts
    return (any(folder.casefold() == ".env" for folder in folders)
            or bool(ENV_FILE.fullmatch(name)) and not ENV_SAMPLE.fullmatch(name))


# Hook commands. A hook starts by itself, without a person who reads the command first, so forms that a
# script may have a reason for are findings here.
_HOOK_SHELLS = frozenset({"sh", "bash", "zsh", "dash", "ksh", "fish"})
_POWERSHELLS = frozenset({"powershell", "pwsh"})
_INLINE_OPTION = re.compile(r"-[A-Za-z]*[ceErp]|--(?:eval|print|command)")
_INTERPRETER = re.compile(r"python[0-9.]*|py|node|nodejs|deno|bun|perl|ruby|php")
_BEFORE_COMMAND = frozenset({"if", "then", "else", "elif", "do", "while", "until", "!", "{", "(", "&", "time"})
_RUNS_ANOTHER = frozenset({"env", "command", "builtin", "exec", "nohup", "nice", "timeout", "stdbuf", "caffeinate", "xargs"})
_VALUE_OPTIONS = frozenset({"-n", "-u", "-k", "-s", "-I", "-P", "-L"})
_RAISES_RIGHTS = frozenset({"sudo", "doas", "pkexec", "runas", "su"})
_HOME_OR_ROOT = re.compile(r"(?i)(?:~\w*|\$HOME|\$\{HOME(?::?[?-][^}]*)?\}|\$env:(?:USERPROFILE|HOME|HOMEPATH|SystemDrive)"
                           r"|%(?:USERPROFILE|HOMEPATH|SystemDrive)%|[a-z]:(?:[\\/]Users(?:[\\/][^\\/]+)?)?|/(?:home|Users)(?:/[^/]+)?|/root|/)[\\/.*]*")
# A path as cmd and PowerShell write it. Outside quotes a POSIX shell drops each backslash, and with it the folders.
_WINDOWS_PATH = re.compile(r"(?i)(?:(?:%\w+%){1,2}|\$HOME|\$\{HOME\}|\$env:\w+|\$\{env:\w+\}|~|\b[a-z]:|\.(?:ssh|gnupg|aws|kube|docker))"
                           r"(?:\\+[^\s\\\"'|;&<>()]+)+")
_POWERSHELL_RUN = re.compile(r"(?i)(?:iex|invoke-expression)\b")
# With one of these, `find` picks out some files; without any it takes the whole folder.
_FIND_WHOLE = frozenset({"-type", "-mindepth", "-maxdepth", "-depth", "-xdev", "-mount", "-print", "-print0"})
_WHOLE_FOLDER = re.compile(r"[./\\]*\*?")
_NETWORK = frozenset({"curl", "wget", "nc", "ncat", "netcat", "socat", "ssh", "ftp", "telnet", "http", "https", "xh", "scp",
                      "rsync", "invoke-webrequest", "invoke-restmethod", "iwr", "irm"})
_READERS = frozenset({"cat", "tar", "zip", "gzip", "bzip2", "xz", "base64", "base32", "xxd", "od", "hexdump", "openssl", "gpg",
                      "head", "tail", "sed", "awk", "grep", "jq", "strings", "get-content", "gc", "type"})
_UPLOAD_OPTION = re.compile(r"(?i)(?:-T|--upload-file|--post-file|--body-file|-InFile)")
_KEY_NAME = re.compile(r"(?i)id_(?:rsa|dsa|ecdsa|ed25519)\w*|.+\.(?:pem|key|p12|pfx|ppk|kdbx)|\.(?:netrc|npmrc|pypirc|pgpass|git-credentials)")
_KEY_PLACES = ((".aws", "credentials"), (".kube", "config"), (".docker", "config.json"), ("gh", "hosts.yml"))
_DECODE = re.compile(r"(?i)\bbase(?:64|32)\s+(?:-\S+\s+)*(?:-[a-z]*d[a-z]*\b|--decode\b)|\bxxd\s+(?:-\S+\s+)*-[a-z]*r|FromBase64String"
                     r"|\bopenssl\s+(?:base64|enc)\s(?:[^|;&]{0,200}\s)?-d\b")
_RUNS_SUBSTITUTION = re.compile(r"(?:\b(?:ba|z|da|k)?sh\b(?:\s+-\S+)*|\beval|(?:^|[\s;&|(])(?:source|\.))\s+(?:<<<\s*)?[\"']?(?:\$\(|`|<\()")
_CODE_RUN = re.compile(r"(?<![.\w])(?:exec|eval|execfile)\b|\bnew\s+Function\b")
_CODE_CALL = re.compile(r"(?:os\.system|popen|subprocess\.\w+|\bexecSync|\bspawnSync)\s*\(")
_CODE_SOURCE = re.compile(r"b64decode|b32decode|base64|\batob\b|fromhex|unhexlify|urlopen|urlretrieve|requests\.get|\bfetch\s*\("
                          r"|\bhttps?\.get\b|LWP|Net::HTTP|open-uri|URI\.open")


def _program_name(word: str) -> str:
    return re.split(r"[\\/]", word)[-1].casefold().removesuffix(".exe")


def _key_file(word: str) -> bool:
    """Whether a word names a file that holds a private key or a login."""
    path = word.strip("\"'()<>@").replace("\\", "/")
    parts = PurePosixPath(path).parts
    if "://" in path or not parts or parts[-1].casefold().endswith(".pub"):
        return False
    name = parts[-1].casefold()
    if ".ssh" in parts:
        return name not in ("known_hosts", "config", "authorized_keys")
    return (".gnupg" in parts or bool(_KEY_NAME.fullmatch(name)) or parts[-2:] in _KEY_PLACES or _env_file(path))


def _remote(word: str) -> bool:
    """Whether scp and rsync read a word as host:path; C:/x and $env:NAME/x are paths on this machine."""
    return bool(re.match(r"(?!\$env:|\$\{env:)[^/:]{2,}:", word, re.I))


class _HookCommand:
    """What a hook command does that no hook should. A bounded reading of shell text, not a shell."""

    def __init__(self, command: str) -> None:
        self.reasons: dict[str, None] = {}
        self.at_home = False  # after `cd ~`, so that `rm -rf *` means the home folder
        if len(command) > LEXER_LIMIT:
            self.reasons["is too long to check"] = None
            return
        self.read(_WINDOWS_PATH.sub(lambda path: re.sub(r"\\+", "/", path.group()), command))

    def read(self, text: str, depth: int = 0) -> list[list[str]]:
        """Judge every command in text; return them, those in substitutions included."""
        if depth > 4:
            self.reasons["nests its commands too deeply to check"] = None
            return []
        try:
            return self.read_commands(text, depth)
        except ValueError:  # an open quote, as in PowerShell or a plain mistake: read the words alone
            return self.read_commands(re.sub(r"[\"'\\]", " ", text), depth)

    def read_commands(self, text: str, depth: int) -> list[list[str]]:
        import config_audit
        found = []
        for statement, visible in self.statements(text):
            commands = [words for words in self.commands(statement) if words]
            nested = [words for inner in self.substitutions(statement, visible) for words in self.read(inner, depth + 1)]
            for words in commands:
                name = _program_name(words[0])
                self.judge(name, words[1:])
                if name in _POWERSHELLS:
                    start = next((index for index, word in enumerate(words) if index and config_audit.POWERSHELL_COMMAND.fullmatch(word)), None)
                    # Without -Command, the first word that is no option is the command.
                    nested += self.read(" ".join(words[start + 1:]) if start else next((word for word in words[1:] if " " in word), ""), depth + 1)
                elif name in _HOOK_SHELLS | {"cmd"}:
                    for index, word in enumerate(words[1:-1], 1):
                        if re.fullmatch(r"-[a-z]*c[a-z]*", word) or word.casefold() == "/c":
                            nested += self.read(words[index + 1] if name in _HOOK_SHELLS else " ".join(words[index + 1:]), depth + 1)
                            break
                elif name == "eval":
                    nested += self.read(" ".join(words[1:]), depth + 1)
            self.sends_key(commands, nested)
            substitution = _RUNS_SUBSTITUTION.search(visible)
            if substitution and _DECODE.search(visible, substitution.end()) or self.pipes_decoded(commands):
                self.reasons["decodes hidden code and runs it"] = None
            found += commands + nested
        self.runs_decoded_file(found)
        return found

    @staticmethod
    def statements(text: str) -> list[tuple[str, str]]:
        """The parts between ; && || & and line breaks, each also with its single-quoted text blanked."""
        import config_audit
        parts, start, position, visible, word_start = [], 0, 0, [], True
        while position < len(text):
            if word_start and text[position] == "#":
                line_end = text.find("\n", position)
                line_end = len(text) if line_end < 0 else line_end
                visible.append(" " * (line_end - position))
                position = line_end
                continue
            match = config_audit._PIECE.match(text, position)
            if match is None:
                raise ValueError("an open quote")
            piece, kind = match.group(), match.lastgroup
            word_start = kind in ("space", "separator")
            if kind == "separator" and piece not in ("|", "|&") and not (piece == "&" and text[position - 1:position] in ("<", ">")):
                parts.append((text[start:position], "".join(visible)))
                start, visible = match.end(), []
            else:
                visible.append(" " * len(piece) if kind in ("single", "ansi") else piece)
            position = match.end()
        parts.append((text[start:], "".join(visible)))
        return parts

    @staticmethod
    def substitutions(statement: str, visible: str) -> list[str]:
        """The outermost $( ), <( ) and backtick texts."""
        found, position = [], 0
        opening = re.compile(r"[$<>]\(|`")
        while match := opening.search(visible, position):
            end = match.end()
            if match.group() == "`":
                close = visible.find("`", end)
                close = len(visible) if close < 0 else close
            else:
                level, close = 1, end
                while close < len(visible):
                    level += {"(": 1, ")": -1}.get(visible[close], 0)
                    if not level:
                        break
                    close += 1
            found.append(statement[end:close])
            position = close + 1
        return found

    def commands(self, statement: str) -> list[list[str]]:
        """The commands of one pipeline, without what only starts another command. sudo is judged and passed over."""
        import config_audit
        groups: list[list[str]] = [[]]
        for word in config_audit._split_words(statement):
            if word is None:
                groups.append([])
            else:
                groups[-1].append(word)
        return [self.without_prefix(words) for words in groups]

    def without_prefix(self, words: list[str]) -> list[str]:
        index = 0
        while index < len(words):
            words[index] = words[index].lstrip("({") or "{"
            name = _program_name(words[index])
            if name in _BEFORE_COMMAND or re.match(r"[A-Za-z_]\w*=", words[index]):
                index += 1
                continue
            raises = name in _RAISES_RIGHTS
            if raises:
                self.reasons[f"runs {name}, which raises its rights"] = None
            elif name not in _RUNS_ANOTHER or name == "command" and words[index + 1:index + 2] in (["-v"], ["-V"]):
                break
            index += 1
            while index < len(words) and (words[index].startswith("-") or name == "timeout" and words[index][:1].isdigit()):
                index += 2 if words[index] in _VALUE_OPTIONS and not (raises and words[index] == "-n") else 1
        return words[index:]

    def judge(self, name: str, rest: list[str]) -> None:
        if name in ("cd", "pushd", "set-location"):
            self.at_home = not rest or bool(_HOME_OR_ROOT.fullmatch(rest[0].rstrip(")}")))
        options = [word.casefold() for word in rest if word.startswith(("-", "/"))]
        if name == "rm":
            recursive = any(word == "--recursive" or re.fullmatch(r"-[a-z]*r[a-z]*", word) for word in options)
        else:
            recursive = (name in ("remove-item", "ri", "rd", "rmdir", "del", "erase", "rm")
                         and any(word == "/s" or re.fullmatch(r"-r(?:e(?:c(?:u(?:r(?:se?)?)?)?)?)?", word) for word in options))
        if recursive:
            for word in rest:
                target = word.rstrip(")}") if "${" not in word else word.rstrip(")")
                if target and not target.startswith("-") and (_HOME_OR_ROOT.fullmatch(target)
                                                              or self.at_home and _WHOLE_FOLDER.fullmatch(target)):
                    self.reasons["deletes the home folder or the whole disk"] = None
        if name == "find" and self.finds_all_of_home(rest):
            self.reasons["deletes the home folder or the whole disk"] = None
        if name in _POWERSHELLS and any(re.fullmatch(r"-(?:e|ec|en[a-z]*)", word) for word in options):
            self.reasons["decodes hidden code and runs it"] = None
        if _INTERPRETER.fullmatch(name):
            for index, word in enumerate(rest):
                if _INLINE_OPTION.fullmatch(word):
                    code = " ".join(rest[index + 1:])
                    call = _CODE_CALL.search(code)
                    if (_CODE_RUN.search(code) and _CODE_SOURCE.search(code)
                            or call and _CODE_SOURCE.search(code, call.end())):
                        self.reasons["runs code that it downloads or decodes"] = None
                    break

    def finds_all_of_home(self, rest: list[str]) -> bool:
        """`find ~ -delete`, but not `find ~ -name .DS_Store -delete`."""
        action = next((index for index, word in enumerate(rest) if word == "-delete" or word in ("-exec", "-execdir")
                       and _program_name("".join(rest[index + 1:index + 2])) == "rm"), None)
        if action is None:
            return False
        words = [word for word in rest[:action] if word not in ("-H", "-L", "-P")]
        first = next((index for index, word in enumerate(words) if word.startswith(("-", "!", "("))), len(words))
        return (all(word in _FIND_WHOLE for word in words[first:] if word.startswith(("-", "!", "(")))
                and any(_HOME_OR_ROOT.fullmatch(word) or self.at_home and _WHOLE_FOLDER.fullmatch(word) for word in words[:first] or ["."]))

    def sends_key(self, commands: list[list[str]], nested: list[list[str]]) -> None:
        senders = [words for words in commands if _program_name(words[0]) in _NETWORK]
        if not senders:
            return
        sent = [word for words in commands + nested if _program_name(words[0]) in _READERS for word in words[1:]]
        for words in commands:
            for index, word in enumerate(words):
                if word.startswith("<"):
                    sent += [word, *words[index + 1:index + 2]]
        for words in senders:
            if _program_name(words[0]) in ("scp", "rsync"):
                operands, skip = [], False
                for word in words[1:]:
                    if not skip and not word.startswith("-"):
                        operands.append(word)
                    skip = word in ("-i", "-F", "-o", "-e", "-P", "-J")
                if operands and _remote(operands[-1]):
                    sent += [word for word in operands[:-1] if not _remote(word)]
                continue
            for index, word in enumerate(words[1:], 1):
                option, _, value = word.partition("=")
                if _UPLOAD_OPTION.fullmatch(option):
                    sent += [value, *words[index + 1:index + 2]]
                elif word.startswith("-T"):
                    sent.append(word[2:])
                elif "@" in word:
                    sent.append(word.partition("@")[2])
        if any(_key_file(word) for word in sent):
            self.reasons["sends a file with a key or login over the network"] = None

    @staticmethod
    def pipes_decoded(commands: list[list[str]]) -> bool:
        """`... | base64 -d | sh`: a decoder, and after it a program that runs its input. Also PowerShell's `iex (...)`."""
        decoded = False
        for words in commands:
            name = _program_name(words[0])
            if decoded and (name in _HOOK_SHELLS or _INTERPRETER.fullmatch(name)) and all(
                    word.startswith("-") and not _INLINE_OPTION.fullmatch(word) for word in words[1:]):
                return True
            decoded = decoded or bool(_DECODE.search(" ".join(words)))
            if decoded and _POWERSHELL_RUN.match(words[0]):
                return True
        return False

    def runs_decoded_file(self, commands: list[list[str]]) -> None:
        """`base64 -d x > y; sh y`"""
        written = set()
        for words in commands:
            if written and any(word.removeprefix("./") in written for word in
                               (words[:1] if _program_name(words[0]) not in _HOOK_SHELLS | {"source", "."} else words[1:])):
                self.reasons["decodes hidden code and runs it"] = None
            if _DECODE.search(" ".join(words)):
                for index, word in enumerate(words):
                    name = "" if word == "-o" else word.rpartition(">")[2] if ">" in word else None
                    if name is not None:
                        written |= {following.removeprefix("./") for following in ([name] if name else words[index + 1:index + 2])}


class _Audit:
    def __init__(self, kind: str, root: Path, target: str) -> None:
        self.kind, self.root = kind, root
        self.findings: list[dict[str, Any]] = []
        self.unreadable: list[dict[str, str]] = []
        self.files: dict[str, bytes] = {}
        self.texts: dict[str, str] = {}
        self.invalid_utf8: set[str] = set()
        self.unicode_flagged: set[str] = set()
        self.dirs: set[str] = {""}
        self.counts = {"files": 0, "bytes": 0, "skills": 0, "plugins": 0, "mcp_configs": 0}
        self.checked_skills: set[str] = set()
        self.checked_mcp: set[str] = set()
        self.entries = 0
        self.total_exceeded = False
        self.target = target

    # findings
    def gate(self, check: str, path: str, message: str, line: int | None = None) -> None:
        self.add(check, True, path, message, line)

    def advise(self, check: str, path: str, message: str, line: int | None = None) -> None:
        self.add(check, False, path, message, line)

    def add(self, check: str, gating: bool, path: str, message: str, line: int | None) -> None:
        record = {"check": check, "gating": gating, "path": _display(path or "."), "line": line, "message": message}
        if record not in self.findings:
            self.findings.append(record)

    def cannot_read(self, path: str, reason: str, exc: BaseException | None = None) -> None:
        entry = {"path": _display(path or "."), "reason": reason}
        if exc is not None:
            entry["error_type"] = type(exc).__name__
        self.unreadable.append(entry)

    # inventory
    def walk(self) -> None:
        stack: list[tuple[Path, str, int]] = [(self.root, "", 0)]
        while stack:
            directory, relative, depth = stack.pop()
            try:
                with os.scandir(directory) as iterator:
                    children = sorted(iterator, key=lambda entry: entry.name)
            except OSError as exc:
                self.cannot_read(relative, "folder cannot be listed", exc)
                continue
            for entry in reversed(children):
                self.entries += 1
                if self.entries > MAX_ENTRIES:
                    self.gate("oversized", relative, f"more than {MAX_ENTRIES} files and folders; the rest was not inspected")
                    return
                child = _join(relative, entry.name)
                self.check_name(child, entry.name)
                try:
                    info = entry.stat(follow_symlinks=False)
                except OSError as exc:
                    self.cannot_read(child, "cannot be inspected", exc)
                    continue
                if self.is_link(entry, info):
                    self.link_finding(child, Path(entry.path))
                elif stat.S_ISDIR(info.st_mode):
                    if depth + 1 > MAX_DEPTH:
                        self.gate("oversized", child, f"folders nest deeper than {MAX_DEPTH} levels; this one was not inspected")
                        continue
                    self.dirs.add(child)
                    stack.append((Path(entry.path), child, depth + 1))
                elif stat.S_ISREG(info.st_mode):
                    self.read(Path(entry.path), child, info.st_size)
                else:
                    self.gate("special-file", child, "a named pipe, socket or device; it was not opened")

    def add_single_file(self, path: Path, relative: str) -> None:
        self.check_name(relative, path.name)
        try:
            info = os.lstat(path)
        except OSError as exc:
            self.cannot_read(relative, "cannot be inspected", exc)
            return
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            self.link_finding(relative, path)
        elif stat.S_ISREG(info.st_mode):
            self.read(path, relative, info.st_size)
        else:
            self.gate("special-file", relative, "not a regular file; it was not opened")

    @staticmethod
    def is_link(entry: os.DirEntry, info: os.stat_result) -> bool:
        reparse = getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        return entry.is_symlink() or bool(reparse) or getattr(os.path, "isjunction", lambda _: False)(entry.path)

    def link_finding(self, relative: str, path: Path) -> None:
        try:
            inside = path.resolve(strict=False).is_relative_to(self.root.resolve())
        except (OSError, RuntimeError):
            inside = False
        where = "inside the artifact" if inside else "outside the artifact"
        self.gate("link", relative, f"a symbolic link or junction pointing {where}; installs copy the target's "
                                    "content, so replace the link with the file itself")

    def check_name(self, relative: str, name: str) -> None:
        hidden = sorted({_code_point(c) for i, c in enumerate(name) if _invisible(name, i)})
        if hidden:
            self.gate("invisible-unicode", relative, "the file or folder name contains " + ", ".join(hidden))

    def read(self, path: Path, relative: str, size: int) -> None:
        self.counts["files"] += 1
        if _env_file(relative):
            self.gate("env-file", relative, "an environment file holds real settings and often secrets; remove it, or ship "
                                            "a sample without values as .env.example")
        limit = MAX_SKILL_MD_BYTES if PurePosixPath(relative).name == "SKILL.md" else MAX_FILE_BYTES
        if size > limit:
            self.gate("oversized", relative, f"{size} bytes, over the {limit}-byte limit; not inspected")
            return
        if self.counts["bytes"] + size > MAX_TOTAL_BYTES:
            if not self.total_exceeded:
                self.gate("oversized", relative, f"the artifact holds more than {MAX_TOTAL_BYTES} bytes; "
                                                 "files from here on were not inspected")
                self.total_exceeded = True
            return
        try:
            data = _read_no_follow(path, limit)
        except OSError as exc:
            self.cannot_read(relative, "cannot be read", exc)
            return
        if len(data) > limit:
            self.gate("oversized", relative, f"over the {limit}-byte limit; not inspected")
            return
        self.counts["bytes"] += len(data)
        self.files[relative] = data
        self.check_padding(relative, data)
        text, valid = _decode(data)
        if text is None:
            self.advise("binary-file", relative, "binary content: checked for size and padding only")
            return
        if not valid:
            self.invalid_utf8.add(relative)
            self.advise("encoding", relative, "not valid UTF-8; checked with the bad bytes replaced")
        self.texts[relative] = text
        self.check_text(relative, text)

    # checks on every file
    def check_padding(self, relative: str, data: bytes) -> None:
        run = _longest_run(data, PADDING_RUN)
        if run:
            self.gate("padding", relative, f"{run} repeats of one byte; padding like this hides "
                                           "content from scanners with size limits")
            return
        if len(data) >= PADDING_WHITESPACE_MIN:
            spaces = sum(data.count(byte) for byte in (b" ", b"\t", b"\n", b"\r"))
            if spaces >= PADDING_WHITESPACE_SHARE * len(data):
                self.gate("padding", relative, f"{spaces} of {len(data)} bytes are whitespace; padding like this "
                                               "hides content from scanners with size limits")

    def check_text(self, relative: str, text: str) -> None:
        import agentsmith
        reported = 0
        lines = text.split("\n")
        for number, line in enumerate(lines, 1):
            for candidate in UNICODE_CANDIDATE.finditer(line):
                column = candidate.start()
                if _invisible(line, column) and not (number == 1 and column == 0 and ord(line[0]) == 0xFEFF):
                    self.unicode_flagged.add(relative)
                    if reported < 5:
                        self.gate("invisible-unicode", relative,
                                  f"{_code_point(line[column])} at column {column + 1}; it hides or reorders text", number)
                    reported += 1
        if reported > 5:
            self.gate("invisible-unicode", relative, f"{reported - 5} more invisible or bidirectional characters")
        # Same records as agentsmith.file_secret_records builds, from the one bounded read above. An
        # environment reference carries no credential, so it is masked first, as config_audit does.
        records = ((relative, number, ENV_REFERENCE.sub("[ENV]", line)) for number, line in enumerate(text.splitlines(), 1))
        for _, number, pattern in agentsmith.scan_secret_records(records, []):
            self.gate("secret", relative, f"secret-shaped text ({pattern}); remove it and rotate the value if it is live", number)
        suffix = PurePosixPath(relative).suffix.casefold()
        script = suffix in SCRIPT_SUFFIXES or text.startswith("#!")
        for number, line in enumerate(lines, 1):
            if downloads_and_runs(LITERAL_QUOTES.sub("''", line) if script else line):
                self.gate("download-execute", relative, "downloads code and runs it in the same step", number)
        if script:
            for number, line in _logical_lines(lines):
                self.check_command(relative, number, line, regexes=False)
        elif suffix in MARKDOWN_SUFFIXES:
            for number, line in _shell_block_lines(text):
                self.check_command(relative, number, line, regexes=False)

    def check_command(self, relative: str, line: int | None, command: str, *, regexes: bool = True,
                      configuration: Any = None, where: str = "") -> None:
        import agentsmith
        import config_audit
        prefix = f"{where}: " if where else ""
        lexable = len(command) <= LEXER_LIMIT and bool(LEXER_TRIGGER.search(command))
        executes = (regexes or not lexable) and downloads_and_runs(command)
        try:
            executes = executes or (lexable and config_audit._download_execute(command))
        except (ValueError, RecursionError):
            pass
        if executes:
            self.gate("download-execute", relative, prefix + "downloads code and runs it in the same step", line)
        try:
            if not lexable:
                raise ValueError("not lexed")
            unpinned = config_audit._unpinned(command)
        except (ValueError, RecursionError):
            unpinned = any(not re.search(r"(?:@|==)\d+\.\d+(?:\.\d+)?(?:[-+][A-Za-z0-9.-]+)?$", match.group(1))
                           for match in UNPINNED_FALLBACK.finditer(command))
        package = agentsmith.executable_package_spec(configuration) if configuration is not None else None
        if package is not None and not agentsmith.EXACT_PACKAGE_SPEC.fullmatch(package):
            unpinned = True
        if unpinned:
            self.gate("package-unpinned", relative, prefix + "runs a package launcher (npx or uvx) without an exact "
                                                    "version, so a later release runs unreviewed", line)

    def check_hook_command(self, relative: str, command: str, where: str, configuration: Any = None) -> None:
        self.check_command(relative, None, command, configuration=configuration, where=where)
        for reason in _HookCommand(command).reasons:
            self.gate("hook-command", relative, f"{where}: the hook {reason}")

    # skills
    def check_skill(self, folder: str) -> None:
        if folder in self.checked_skills:
            return
        self.checked_skills.add(folder)
        skill_md = _join(folder, "SKILL.md")
        if skill_md not in self.files:
            if not any(f["path"] == _display(skill_md) for f in self.findings) and not any(
                    u["path"] == _display(skill_md) for u in self.unreadable):
                self.gate("skill-frontmatter", skill_md, "SKILL.md is missing")
            return
        self.counts["skills"] += 1
        text = self.texts.get(skill_md)
        if text is None or skill_md in self.invalid_utf8:
            self.gate("skill-frontmatter", skill_md, "SKILL.md is not UTF-8 text")
            return
        try:
            data, body, body_line, notes, crlf = parse_frontmatter(text)
        except FrontmatterError as exc:
            self.gate("skill-frontmatter", skill_md, f"{exc}; loaders that cannot read it drop every field", exc.line)
            return
        for line, note in notes:
            self.advise("yaml-comment", skill_md, note, line)
        if crlf:
            self.advise("line-endings", skill_md, "CRLF line endings; the reference packaging check expects LF after ---")
        folder_name = PurePosixPath(folder).name if folder else self.root.name
        self.check_skill_keys(skill_md, data)
        self.check_skill_name(skill_md, data, folder_name)
        self.check_skill_description(skill_md, data)
        self.check_skill_fields(skill_md, data)
        if skill_md not in self.unicode_flagged:
            for key, value in _strings(data):
                hidden = sorted({_code_point(c) for i, c in enumerate(value) if _invisible(value, i)})
                if hidden:
                    self.gate("invisible-unicode", skill_md, f"the {_display(key)} value holds " + ", ".join(hidden))
        if "license" not in data:
            self.advise("skill-license-missing", skill_md, "no license field; say under which terms the skill may be reused")
        if "compatibility" not in data:
            self.advise("skill-compatibility-missing", skill_md, "no compatibility field; name what the skill needs "
                                                                 "(tools, network, runtime)")
        self.review_body(skill_md, body, body_line)

    def check_skill_keys(self, path: str, data: dict[str, Any]) -> None:
        for key in data:
            if key in PORTABLE_KEYS:
                continue
            if key in CLAUDE_CODE_KEYS:
                message = (f"{key} is a Claude Code extension; claude.ai uploads and the Skills API refuse a "
                           "SKILL.md that has it")
            else:
                message = (f"{_display(key)} is not an Agent Skills field; claude.ai uploads and the Skills API "
                           "refuse it, and Claude Code ignores it")
            self.gate("skill-key-unportable", path, message)

    def check_skill_name(self, path: str, data: dict[str, Any], folder_name: str) -> None:
        if "name" not in data:
            self.gate("skill-name", path, "no name field")
            return
        name = data["name"]
        if not isinstance(name, str):
            self.gate("skill-name", path, f"the name is a YAML {yaml_kind(name)}, not text; quote it")
            return
        if not 1 <= len(name) <= 64:
            self.gate("skill-name", path, f"the name has {len(name)} characters; the limit is 1 to 64")
        if not SKILL_NAME.fullmatch(name):
            self.gate("skill-name", path, f"name {_display(name, 70)!r}: use only a-z, 0-9 and single hyphens "
                                          "inside the name (no XML tags)")
        reserved = [word for word in RESERVED_SKILL_WORDS if word in name.casefold()]
        if reserved:
            self.gate("skill-name", path, f"the name contains the reserved word {reserved[0]!r}")
        if name != folder_name:
            self.gate("skill-name", path, f"the name differs from its folder name {_display(folder_name, 70)!r}")

    def check_skill_description(self, path: str, data: dict[str, Any]) -> None:
        if "description" not in data:
            self.gate("skill-description", path, "no description field; agents choose skills by it")
            return
        description = data["description"]
        if not isinstance(description, str):
            self.gate("skill-description", path, f"the description is a YAML {yaml_kind(description)}, not text; quote it")
            return
        if not description.strip():
            self.gate("skill-description", path, "the description is empty")
        if len(description) > 1024:
            self.gate("skill-description", path, f"the description has {len(description)} characters; the limit is 1,024")
        if "<" in description or ">" in description:
            self.gate("skill-description", path, "the description contains < or >; XML tags (a placeholder such as "
                                                 "<tool> counts) are refused, and the packaging check refuses any angle bracket")

    def check_skill_fields(self, path: str, data: dict[str, Any]) -> None:
        if "compatibility" in data:
            value = data["compatibility"]
            if not isinstance(value, str) or not 1 <= len(value) <= 500:
                self.gate("skill-field", path, "compatibility must be text of 1 to 500 characters")
        if "license" in data:
            value = data["license"]
            if not isinstance(value, str) or not value.strip():
                self.gate("skill-field", path, "license must be non-empty text")
        if "metadata" in data:
            value = data["metadata"]
            if not isinstance(value, dict) or not all(isinstance(item, str) for item in value.values()):
                self.gate("skill-field", path, "metadata must map text keys to text values; quote numbers and dates")
        if "allowed-tools" in data:
            value = data["allowed-tools"]
            if isinstance(value, list) and all(isinstance(item, str) for item in value):
                self.advise("allowed-tools", path, "allowed-tools is a list; the specification defines one "
                                                   "space-separated string, which every client reads")
            elif not isinstance(value, str):
                self.gate("skill-field", path, "allowed-tools must be a space-separated string")

    def review_body(self, path: str, body: str, first_line: int) -> None:
        lines = [line.rstrip("\r") for line in body.split("\n")]
        while lines and not lines[-1].strip():
            lines.pop()
        if len(lines) > 500:
            self.advise("skill-body-length", path, f"the body has {len(lines)} lines; the specification suggests "
                                                   "under 500 and moving detail to reference files")
        prose, fences, ordered = [], 0, 0
        inside = False
        for line in lines:
            if re.match(r"\s{0,3}(```|~~~)", line):
                inside = not inside
                fences += not inside
                continue
            if inside:
                continue
            prose.append(line)
            ordered += bool(re.match(r"\s*\d+[.)]\s", line))
        text = "\n".join(prose)
        if not re.search(r"(?i)\b(?:fail(?:s|ed|ure|ing)?|break(?:s|ing)?|broke(?:n)?|wrong|mistake|los(?:e|es|t)|"
                         r"leak(?:s|ed)?|corrupt\w*|regress\w*|silently|overwrit\w*|bug)\b", text):
            self.advise("skill-body-failure-mode", path, "the failure it prevents: no line names a specific way agents "
                                                         "go wrong in this domain")
        if not ((ordered >= 2 or fences >= 1) and ("`" in text or fences >= 1)):
            self.advise("skill-body-steps", path, "steps an agent can run: no numbered steps or code naming the "
                                                  "command, file or tool")
        traps = any(re.search(r"(?i)\b(?:never|don't|do not|avoid|must not)\b", line)
                    and re.search(r"(?i)\b(?:because|since|otherwise|instead|so that|or else)\b", line) for line in prose)
        if not traps and not any(re.match(r"(?i)#+\s.*\b(?:traps?|pitfalls?|gotchas?|anti-patterns?|mistakes?|avoid)\b",
                                          line) for line in prose):
            self.advise("skill-body-traps", path, "the traps, with their reasons: no line lists a tempting move to "
                                                  "avoid and why it fails")

    # MCP
    def check_mcp_file(self, relative: str, agent_plugin: str | None = None) -> None:
        if relative in self.checked_mcp:
            return
        self.checked_mcp.add(relative)
        text = self.texts.get(relative)
        if text is None:
            if relative in self.files:
                self.gate("mcp-config", relative, "not a text file")
            return
        self.counts["mcp_configs"] += 1
        try:
            if relative.endswith(".toml"):
                import tomllib
                data = tomllib.loads(text)
            else:
                data = _strict_json(text)
        except (ValueError, RecursionError) as exc:
            self.gate("mcp-config", relative, f"not strict {'TOML' if relative.endswith('.toml') else 'JSON'} "
                                              f"({type(exc).__name__}); clients may refuse or misread it")
            return
        if agent_plugin is not None:
            self.check_agent_mcp_schema(relative, data, agent_plugin)
        servers = _server_map(data)
        if servers is None:
            self.gate("mcp-config", relative, "no MCP server map (mcpServers or mcp_servers) found")
            return
        where = next((key for key in ("mcpServers", "mcp_servers") if key in data), "servers")
        self.check_servers(relative, servers, where)

    def check_servers(self, relative: str, servers: dict[str, Any], where: str) -> None:
        for name, entry in servers.items():
            label = f"{where}.{_display(str(name), 60)}"
            if not isinstance(entry, dict):
                self.gate("mcp-config", relative, f"{label} is not an object")
                continue
            command, args = entry.get("command"), entry.get("args", [])
            if not isinstance(args, list) or not all(isinstance(item, str) for item in args):
                self.gate("mcp-config", relative, f"{label}.args must be a list of strings")
                args = []
            if isinstance(command, list) and all(isinstance(item, str) for item in command):
                command = shlex.join(command)
            if isinstance(command, str):
                full = command + (" " + shlex.join(args) if args else "")
                self.check_command(relative, None, full, configuration=entry, where=label)
            elif command is not None:
                self.gate("mcp-config", relative, f"{label}.command must be text or a list of strings")
            self.check_credentials(relative, label, entry, args)

    def check_credentials(self, relative: str, label: str, entry: dict[str, Any], args: list[str]) -> None:
        import agentsmith
        import config_audit

        def flag(location: str, why: str) -> None:
            self.gate("mcp-credential", relative, f"{location}: {why}; use an environment reference such as ${{NAME}}")

        env = entry.get("env", {})
        if not isinstance(env, dict):
            self.gate("mcp-config", relative, f"{label}.env must be an object")
            env = {}
        for key, value in env.items():
            location = f"{label}.env.{_display(str(key), 60)}"
            if not isinstance(value, str):
                self.gate("mcp-config", relative, f"{location} must be text")
            elif agentsmith.redact_secret_text(value)[1] or config_audit._transport_credential(str(key), value):
                flag(location, "secret-shaped literal")
            elif _credential_setting(str(key), value):
                flag(location, "a credential written inline")
        for index, argument in enumerate(args):
            location = f"{label}.args[{index}]"
            before = args[index - 1] if index else ""
            inline = _credential_argument(argument, before)
            # The value attached to a flag, or the argument after a flag without one.
            for flag_text, value in ((argument.partition("=")[0], argument.partition("=")[2]), (before, argument)):
                if value and flag_text.startswith("-") and not (flag_text is before and argument.startswith("-")):
                    inline = inline or _credential_setting(flag_text, value)
            if inline:
                flag(location, "a credential written inline")
                continue
            if agentsmith.redact_secret_text(argument)[1] or config_audit._transport_credential("", argument):
                flag(location, "secret-shaped literal")
        headers = entry.get("headers", {})
        if not isinstance(headers, dict):
            self.gate("mcp-config", relative, f"{label}.headers must be an object")
            headers = {}
        for key, value in headers.items():
            location = f"{label}.headers.{_display(str(key), 60)}"
            if not isinstance(value, str):
                self.gate("mcp-config", relative, f"{location} must be text")
            elif (config_audit._transport_credential(str(key), value) or agentsmith.redact_secret_text(value)[1]
                  or _credential_header(str(key), value)):
                flag(location, "a credential written inline")
        url = entry.get("url")
        if isinstance(url, str):
            query = (any(_literal(match[1]) for match in SECRET_QUERY.finditer(url))
                     or any(_random_looking(match[1]) for match in AUTH_QUERY.finditer(url)))
            if config_audit._transport_credential("url", url) or agentsmith.redact_secret_text(url)[1]:
                flag(f"{label}.url", "a password or secret in the URL")
            elif query:
                flag(f"{label}.url", "a credential in the query string")

    def check_agent_command(self, check: str, relative: str, label: str, command: Any) -> None:
        """One program name, or a ./ path that stays in the plugin: what Agent Plugins lets a client start."""
        def bad(message: str) -> None:
            self.gate(check, relative, message + " (Agent Plugins clients skip it)")

        if not isinstance(command, str) or not command or re.search(r"\s", command):
            bad(f"{label}.command must be one executable, without spaces or shell syntax")
        elif "/" in command or "\\" in command:
            if not command.startswith("./"):
                bad(f"{label}.command must be a bare name or a ./ path inside the plugin")
            elif ".." in PurePosixPath(command.replace("\\", "/")).parts:
                self.gate("path-escape", relative, f"{label}.command leaves the plugin folder")

    def check_agent_mcp_schema(self, relative: str, data: Any, version: str) -> None:
        def bad(message: str) -> None:
            self.gate("mcp-config", relative, message + " (Agent Plugins clients skip it)")

        if not isinstance(data, dict):
            bad("mcp.json must be an object")
            return
        if agent_version(data, "mcp") != version:
            bad(f"$schema must be {agent_schema(version, 'mcp')}, the version that plugin.json names")
        extra = sorted(set(data) - {"$schema", "mcpServers"})
        if extra:
            bad("top-level fields other than $schema and mcpServers: " + ", ".join(_display(k, 40) for k in extra))
        servers = data.get("mcpServers")
        if not isinstance(servers, dict):
            bad("mcpServers must be an object")
            return
        for name, entry in servers.items():
            label = f"mcpServers.{_display(str(name), 60)}"
            if not isinstance(entry, dict):
                continue
            kind = entry.get("type")
            if kind == "stdio":
                allowed = {"type", "command", "args", "env", "cwd"}
                self.check_agent_command("mcp-config", relative, label, entry.get("command"))
                if "cwd" in entry:
                    cwd = entry["cwd"]
                    below = re.fullmatch(r"(?s)(?:\./|\$\{PLUGIN_(?:ROOT|DATA)\}(?:/|\Z))(.*)", cwd) if isinstance(cwd, str) else None
                    if below is None:
                        bad(f"{label}.cwd must be a ./ path, or start with ${{PLUGIN_ROOT}} or ${{PLUGIN_DATA}}")
                    elif os.path.normpath(below[1].replace("\\", "/")).replace(os.sep, "/").split("/")[0] == "..":
                        self.gate("path-escape", relative, f"{label}.cwd leaves the plugin folder")
                env = entry.get("env", {})
                if isinstance(env, dict) and {"PLUGIN_ROOT", "PLUGIN_DATA"} & set(env):
                    bad(f"{label}.env must not set PLUGIN_ROOT or PLUGIN_DATA")
            elif kind in ("streamable-http", "sse"):
                allowed = {"type", "url", "headers"}
                url = entry.get("url")
                parts = urlsplit(url) if isinstance(url, str) else None
                if parts is None or parts.scheme not in ("http", "https") or not parts.hostname:
                    bad(f"{label}.url must be an absolute http or https URL")
                elif parts.username or parts.password or parts.fragment:
                    bad(f"{label}.url must have no user name, password or fragment")
                elif parts.scheme == "http" and parts.hostname not in ("localhost", "127.0.0.1", "::1"):
                    bad(f"{label}.url must use https unless it is a loopback address")
            else:
                bad(f"{label}.type must be stdio, streamable-http or sse")
                continue
            if version != "1.0.0":
                allowed |= {"extensions"}
                if "extensions" in entry and not _extensions_ok(entry["extensions"]):
                    bad(f"{label}.extensions must be an object of objects")
            extra = sorted(set(entry) - allowed)
            if extra:
                bad(f"{label} has fields its type does not allow: " + ", ".join(_display(k, 40) for k in extra))

    # plugins
    def check_plugin(self, folder: str) -> bool:
        claude = _join(folder, ".claude-plugin/plugin.json")
        agent = _join(folder, "plugin.json")
        found = False
        if claude in self.files or claude in self.texts:
            self.check_claude_plugin(folder, claude)
            found = True
        if agent in self.files:
            self.check_agent_plugin(folder, agent)
            found = True
        default_layout = (any(_join(folder, name) in self.dirs for name in ("skills", "commands", "agents", "hooks"))
                          or _join(folder, ".mcp.json") in self.files)
        if not found and default_layout:
            self.advise("plugin-manifest-missing", folder or ".", "no .claude-plugin/plugin.json; Claude Code "
                                                                  "loads the default layout and names the plugin after its folder")
            self.check_claude_plugin(folder, None)
            found = True
        return found

    def load_manifest(self, relative: str) -> Any:
        text = self.texts.get(relative)
        if text is None:
            self.gate("plugin-manifest", relative, "the manifest is not text")
            return None
        try:
            return _strict_json(text)
        except (ValueError, RecursionError) as exc:
            self.gate("plugin-manifest", relative, f"the manifest is not strict JSON ({type(exc).__name__})")
            return None

    def check_claude_plugin(self, folder: str, manifest_path: str | None) -> None:
        self.counts["plugins"] += 1
        manifest: dict[str, Any] = {}
        if manifest_path is not None:
            loaded = self.load_manifest(manifest_path)
            if loaded is not None and not isinstance(loaded, dict):
                self.gate("plugin-manifest", manifest_path, "the manifest must be a JSON object")
            elif isinstance(loaded, dict):
                manifest = loaded
                self.check_claude_manifest(folder, manifest_path, manifest)
        skill_roots = [_join(folder, "skills")]
        mcp_files = [_join(folder, ".mcp.json")]
        hook_files = [_join(folder, "hooks/hooks.json")]
        for key in CLAUDE_PATH_KEYS:
            if key not in manifest:
                continue
            value = manifest[key]
            if isinstance(value, dict):
                if key == "mcpServers":
                    self.check_servers(manifest_path or folder, value, "mcpServers")
                elif key == "hooks":
                    self.check_hooks(manifest_path or folder, value)
                elif key == "commands":
                    for entry in value.values():
                        if isinstance(entry, dict) and isinstance(entry.get("source"), str):
                            self.check_component_path(folder, manifest_path, key, entry["source"])
                continue
            items = value if isinstance(value, list) else [value]
            for item in items:
                if isinstance(item, dict) and key in ("mcpServers", "lspServers", "hooks"):
                    if key == "mcpServers":
                        self.check_servers(manifest_path or folder, item, "mcpServers")
                    elif key == "hooks":
                        self.check_hooks(manifest_path or folder, item)
                    continue
                if not isinstance(item, str):
                    self.gate("plugin-manifest", manifest_path or folder, f"{key} must be a path, a list of paths or an object")
                    continue
                resolved = self.check_component_path(folder, manifest_path, key, item)
                if resolved is None:
                    continue
                if key == "skills":
                    skill_roots.append(resolved)
                elif key == "mcpServers" and resolved.endswith(".json"):
                    mcp_files.append(resolved)
                elif key == "mcpServers" and resolved.endswith((".mcpb", ".dxt")):
                    self.advise("binary-file", resolved, "an MCP bundle; its contents were not inspected")
                elif key == "hooks" and resolved.endswith(".json"):
                    hook_files.append(resolved)
        for root in dict.fromkeys(skill_roots):
            if root not in self.dirs:
                continue
            if _join(root, "SKILL.md") in self.files:
                self.check_skill(root)
            for directory in sorted(self.dirs):
                if _parent(directory) == root and _join(directory, "SKILL.md") in self.files:
                    self.check_skill(directory)
        for relative in dict.fromkeys(mcp_files):
            if relative in self.files:
                self.check_mcp_file(relative)
        for relative in dict.fromkeys(hook_files):
            if relative in self.texts:
                try:
                    data = _strict_json(self.texts[relative])
                except (ValueError, RecursionError) as exc:
                    self.gate("plugin-manifest", relative, f"hooks file is not strict JSON ({type(exc).__name__})")
                    continue
                self.check_hooks(relative, data)

    def check_claude_manifest(self, folder: str, path: str, manifest: dict[str, Any]) -> None:
        name = manifest.get("name")
        if not isinstance(name, str) or not name:
            self.gate("plugin-manifest", path, "name is required and must be text")
        else:
            if re.search(r"[\s@:/\\]", name) or any(_invisible(name, i) or ord(c) < 0x20 for i, c in enumerate(name)):
                self.gate("plugin-manifest", path, "the name must have no spaces, @, :, path separators, control or "
                                                   "bidirectional characters")
            lowered = name.casefold()
            if lowered in CLAUDE_RESERVED_NAMES or lowered.startswith(CLAUDE_RESERVED_PREFIXES):
                self.gate("plugin-manifest", path, f"the name {_display(name, 60)!r} is reserved")
            elif not SKILL_NAME.fullmatch(name):
                self.advise("plugin-name-style", path, "the name is not kebab-case; claude plugin validate warns")
        for key in manifest:
            if key not in CLAUDE_KNOWN_KEYS:
                self.advise("plugin-unknown-field", path, f"unknown field {_display(key, 40)}; Claude Code strips it")

    def check_component_path(self, folder: str, manifest_path: str | None, key: str, value: str) -> str | None:
        where = manifest_path or folder
        if key == "mcpServers" and value.startswith("https://"):
            self.gate("download-execute", where, "mcpServers points at a remote bundle, which installs code this "
                                                 "audit cannot inspect")
            return None
        if key == "skills" and value in (".", "./"):
            return folder
        parts = PurePosixPath(value.replace("\\", "/")).parts
        if ".." in parts or value.startswith(("/", "\\")) or re.match(r"[A-Za-z]:", value):
            self.gate("path-escape", where, f"{key} path {_display(value, 60)!r} leaves the plugin folder")
            return None
        if not value.startswith("./"):
            self.gate("path-escape", where, f"{key} path {_display(value, 60)!r} must be relative and start with ./")
            return None
        relative = _join(folder, PurePosixPath(value[2:]).as_posix()).rstrip("/")
        if relative == "." or relative.endswith("/."):
            relative = relative[:-2] if relative.endswith("/.") else ""
        exists = relative in self.files or relative in self.dirs
        if not exists:
            self.gate("plugin-manifest", where, f"{key} path {_display(value, 60)!r} does not exist in the plugin")
            return None
        if key == "agents" and not relative.endswith(".md"):
            self.gate("plugin-manifest", where, "agents entries must be .md files")
        return relative

    def check_hooks(self, relative: str, data: Any) -> None:
        def visit(node: Any, location: str) -> None:
            if isinstance(node, dict):
                command = node.get("command")
                if isinstance(command, str) and node.get("type", "command") == "command":
                    args = node.get("args")
                    if isinstance(args, list) and all(isinstance(item, str) for item in args):
                        command = shlex.join([command, *args])  # started without a shell
                    self.check_hook_command(relative, command, location)
                for key, child in node.items():
                    visit(child, f"{location}.{_display(str(key), 40)}")
            elif isinstance(node, list):
                for index, child in enumerate(node):
                    visit(child, f"{location}[{index}]")
        visit(data, "hooks")

    def check_agent_plugin(self, folder: str, path: str) -> None:
        self.counts["plugins"] += 1
        manifest = self.load_manifest(path)
        version = agent_version(manifest, "plugin") or AGENT_PLUGIN_VERSIONS[-1]
        if isinstance(manifest, dict):
            self.check_agent_manifest(path, manifest, version)
        elif manifest is not None:
            self.gate("plugin-manifest", path, "plugin.json must be a JSON object")
        skills = _join(folder, "skills")
        for directory in sorted(self.dirs):
            if _parent(directory) == skills and _join(directory, "SKILL.md") in self.files:
                self.check_skill(directory)
        mcp = _join(folder, "mcp.json")
        if mcp in self.files:
            self.check_mcp_file(mcp, agent_plugin=version)
        hooks = _join(folder, "hooks.json")
        if hooks in self.files:
            self.check_agent_hooks(hooks, version)

    def check_agent_hooks(self, relative: str, version: str) -> None:
        """hooks.json at the plugin root (Agent Plugins 1.1.0). A client skips what is wrong here, so the
        plugin would run without a hook its author counts on; each command is checked in any case."""
        portable = version != "1.0.0"
        if not portable:
            self.advise("plugin-hooks", relative, "Agent Plugins 1.0.0 has no hooks.json, so its clients ignore the "
                                                  "file; plugin.json must name 1.1.0")

        def bad(message: str) -> None:
            if portable:
                self.gate("plugin-hooks", relative, message + " (Agent Plugins clients skip it)")

        try:
            data = _strict_json(self.texts.get(relative, ""))
        except (ValueError, RecursionError) as exc:
            bad(f"not strict JSON ({type(exc).__name__})")
            return
        if not isinstance(data, dict):
            bad("hooks.json must be an object")
            return
        if agent_version(data, "hooks") != version:
            bad(f"$schema must be {agent_schema(version, 'hooks')}, the version that plugin.json names")
        extra = sorted(set(data) - {"$schema", "hooks"})
        if extra:
            bad("top-level fields other than $schema and hooks: " + ", ".join(_display(k, 40) for k in extra))
        events = data.get("hooks")
        if not isinstance(events, dict):
            bad("hooks must be an object")
            return
        for event, handlers in events.items():
            where = f"hooks.{_display(str(event), 40)}"
            if event not in AGENT_HOOK_EVENTS:
                bad(f"{where} is not an event of Agent Plugins {version}")
            if not isinstance(handlers, list) or not handlers:
                bad(f"{where} must be a list with at least one handler")
                continue
            for index, handler in enumerate(handlers):
                label = f"{where}[{index}]"
                if not isinstance(handler, dict):
                    bad(f"{label} is not an object")
                    continue
                command, args = handler.get("command"), handler.get("args", [])
                if portable:
                    self.check_agent_command("plugin-hooks", relative, label, command)
                if not isinstance(args, list) or not all(isinstance(item, str) for item in args):
                    bad(f"{label}.args must be a list of strings")
                    args = []
                if "extensions" in handler and not _extensions_ok(handler["extensions"]):
                    bad(f"{label}.extensions must be an object of objects")
                extra = sorted(set(handler) - {"command", "args", "extensions"})
                if extra:
                    bad(f"{label} has unknown fields: " + ", ".join(_display(k, 40) for k in extra))
                if isinstance(command, str):
                    self.check_hook_command(relative, command + (" " + shlex.join(args) if args else ""), label,
                                            {"command": command, "args": args})

    def check_agent_manifest(self, path: str, manifest: dict[str, Any], version: str) -> None:
        def bad(message: str) -> None:
            self.gate("plugin-manifest", path, message)

        if agent_version(manifest, "plugin") is None:
            bad("$schema must be " + " or ".join(agent_schema(known, "plugin") for known in AGENT_PLUGIN_VERSIONS))
        newer = AGENT_PLUGIN_KEYS_1_1 if version != "1.0.0" else frozenset()
        name = manifest.get("name")
        if not isinstance(name, str) or not AGENT_PLUGIN_NAME.fullmatch(name) or "--" in name or ".." in name:
            bad("name must be 1 to 64 of a-z, 0-9, - and ., start and end with a letter or digit, "
                "and have no -- or ..")
        for key in ("version", "description", "homepage", "repository", "license", *sorted(newer)):
            if key in manifest and not isinstance(manifest[key], str):
                bad(f"{key} must be text")
        author = manifest.get("author")
        if author is not None and (not isinstance(author, dict) or set(author) - {"name", "email", "url"}
                                   or not all(isinstance(value, str) for value in author.values())):
            bad("author must be an object with text name, email and url only")
        keywords = manifest.get("keywords")
        if keywords is not None and (not isinstance(keywords, list) or not all(isinstance(k, str) for k in keywords)):
            bad("keywords must be a list of strings")
        if version != "1.0.0":
            if "extensions" in manifest and not _extensions_ok(manifest["extensions"]):
                bad("extensions must be an object of objects")
        elif "extensions" in manifest and not isinstance(manifest["extensions"], dict):
            self.advise("plugin-unknown-field", path, "extensions is not an object; clients report and ignore it")
        for key in sorted(set(manifest) - AGENT_PLUGIN_KEYS - newer):
            self.advise("plugin-unknown-field", path, f"unknown field {_display(key, 40)}; clients report and ignore it")

    # packs
    def check_pack(self) -> None:
        text = self.texts.get(PACK_MANIFEST)
        if text is None:
            self.gate("pack-manifest", PACK_MANIFEST, "the pack manifest is not text")
        else:
            import packs  # here, so the other kinds load nothing they do not need
            import tomllib
            try:
                manifest = tomllib.loads(text)
            except (ValueError, RecursionError):  # ValueError: also a number with more digits than Python converts
                self.gate("pack-manifest", PACK_MANIFEST, "the pack manifest is not valid TOML")
                manifest = None
            if manifest is not None:
                try:
                    advice = packs.schema_advice(packs.check_schema(manifest))
                except packs.PackError as exc:
                    self.gate("pack-manifest", PACK_MANIFEST, str(exc))
                else:
                    if advice:
                        self.advise("pack-schema-old", PACK_MANIFEST, advice)
                pack = manifest.get("pack")
                if not isinstance(pack, dict) or not isinstance(pack.get("name"), str):
                    self.advise("pack-name-missing", PACK_MANIFEST, "no [pack] name; packs are listed and locked by it")
        for directory in sorted(self.dirs):
            if _join(directory, ".claude-plugin/plugin.json") in self.files or self.is_agent_plugin(directory):
                self.check_plugin(directory)
        for relative in sorted(self.files):
            name = PurePosixPath(relative).name
            if name == "SKILL.md":
                self.check_skill(_parent(relative))
            elif name in (".mcp.json", "mcp.json"):
                self.check_mcp_file(relative)

    def is_agent_plugin(self, folder: str) -> bool:
        manifest = _join(folder, "plugin.json")
        if manifest not in self.texts:
            return False
        if _join(folder, "skills") in self.dirs or any(_join(folder, name) in self.files for name in ("mcp.json", "hooks.json")):
            return True
        return "agent-plugins.org" in self.texts[manifest]

    def report(self) -> dict[str, Any]:
        self.findings.sort(key=lambda f: (not f["gating"], f["path"], f["line"] or 0, f["check"], f["message"]))
        complete = not self.unreadable
        gating = any(f["gating"] for f in self.findings)
        return {
            "schema_version": SCHEMA_VERSION, "kind": self.kind, "target": _display(self.target, 200),
            "verdict": "incomplete" if not complete else ("fail" if gating else "pass"),
            "complete": complete, "inspected": dict(self.counts), "findings": self.findings,
            "unreadable": self.unreadable, "rules_checked": [dict(rule) for rule in RULES_CHECKED],
            "limitations": list(LIMITATIONS),
        }


def _strings(value: Any, key: str = "") -> list[tuple[str, str]]:
    if isinstance(value, str):
        return [(key, value)]
    if isinstance(value, dict):
        return [item for child_key, child in value.items() for item in _strings(child, child_key)]
    if isinstance(value, list):
        return [item for child in value for item in _strings(child, key)]
    return []


def _server_map(data: Any) -> dict[str, Any] | None:
    if not isinstance(data, dict):
        return None
    for key in ("mcpServers", "mcp_servers"):
        if key in data:
            return data[key] if isinstance(data[key], dict) else None
    # A bare map of servers, as a Claude plugin's MCP file may hold.
    servers = {k: v for k, v in data.items() if not k.startswith(("_", "$"))}
    if servers and all(isinstance(v, dict) and ({"command", "url", "type"} & set(v)) for v in servers.values()):
        return servers
    return None


def _logical_lines(lines: list[str]) -> list[tuple[int, str]]:
    """Join backslash-continued lines; each result keeps its first line number."""
    result, buffer, start = [], "", 0
    for number, line in enumerate(lines, 1):
        line = line.rstrip("\r")
        if not buffer:
            start = number
        if line.endswith("\\") and not line.endswith("\\\\"):
            buffer += line[:-1] + " "
            continue
        result.append((start, buffer + line))
        buffer = ""
    if buffer:
        result.append((start, buffer))
    return result


def _shell_block_lines(text: str) -> list[tuple[int, str]]:
    """Lines inside Markdown code fences whose language is a shell (or unnamed), prompts removed."""
    lines = [line.rstrip("\r") for line in text.split("\n")]
    result, fence, block = [], None, []
    for number, line in enumerate(lines, 1):
        opener = re.match(r"\s{0,3}(`{3,}|~{3,})\s*([^\s`]*)", line)
        if fence is None:
            if opener:
                language = opener.group(2).casefold().lstrip("{.").rstrip("}")
                fence = (opener.group(1), language in SHELL_FENCES)
                block = []
            continue
        if re.match(r"\s{0,3}" + re.escape(fence[0][0]) + "{" + str(len(fence[0])) + r",}\s*$", line):
            if fence[1]:
                result.extend(_logical_lines_numbered(block))
            fence = None
            continue
        block.append((number, re.sub(r"^\s*(?:\$|PS[^>]*>|>)\s+", "", line)))
    return result


def _logical_lines_numbered(block: list[tuple[int, str]]) -> list[tuple[int, str]]:
    joined = _logical_lines([line for _, line in block])
    return [(block[start - 1][0], line) for start, line in joined]


def audit(kind: str, path: Path | str) -> dict[str, Any]:
    """Audit one artifact and return the version 1 report; raise AuditInputError for a bad PATH."""
    if kind not in KINDS:
        raise AuditInputError(f"unknown artifact kind {kind!r}; use one of {', '.join(KINDS)}")
    given = Path(path)
    if not os.path.lexists(given):
        raise AuditInputError(f"{_display(str(given))} does not exist")
    root = given.resolve()
    if kind == "mcp":
        return _audit_mcp(given, root)
    if root.is_file():
        expected = {"skill": "SKILL.md", "pack": PACK_MANIFEST, "plugin": "plugin.json"}[kind]
        if root.name != expected:
            raise AuditInputError(f"{_display(str(given))} is a file; give the {kind} folder")
        root = root.parent
        if kind == "plugin" and root.name == ".claude-plugin":
            root = root.parent
    if not root.is_dir():
        raise AuditInputError(f"{_display(str(given))} is not a folder")
    markers = {"skill": ["SKILL.md"], "pack": [PACK_MANIFEST],
               "plugin": [".claude-plugin/plugin.json", "plugin.json", "skills", ".mcp.json", "commands", "agents", "hooks"]}
    if not any(os.path.lexists(root / marker) for marker in markers[kind]):
        raise AuditInputError(f"{_display(str(given))} has no {' or '.join(markers[kind][:2])}; it is not a {kind}")
    run = _Audit(kind, root, str(given))
    run.walk()
    if kind == "skill":
        run.check_skill("")
    elif kind == "plugin":
        run.check_plugin("")
    else:
        run.check_pack()
    return run.report()


def _audit_mcp(given: Path, root: Path) -> dict[str, Any]:
    if root.is_dir():
        candidates = [name for name in (".mcp.json", "mcp.json") if os.path.lexists(root / name)]
        if not candidates:
            raise AuditInputError(f"{_display(str(given))} holds no .mcp.json or mcp.json")
        run = _Audit("mcp", root, str(given))
        for name in candidates:
            run.add_single_file(root / name, name)
    else:
        if not root.is_file():
            raise AuditInputError(f"{_display(str(given))} is not a file or folder")
        run = _Audit("mcp", root.parent, str(given))
        candidates = [root.name]
        run.add_single_file(given if given.is_symlink() else root, root.name)
    for name in candidates:
        if name in run.files:
            text = run.texts.get(name, "")
            named = [version for version in AGENT_PLUGIN_VERSIONS if agent_schema(version, "mcp") in text]
            run.check_mcp_file(name, agent_plugin=named[0] if name == "mcp.json" and named else None)
    return run.report()


def exit_code(report: dict[str, Any]) -> int:
    if not report["complete"]:
        return 2
    return 1 if any(f["gating"] for f in report["findings"]) else 0


def render_text(report: dict[str, Any]) -> str:
    gating = sum(1 for f in report["findings"] if f["gating"])
    verdict = {"pass": "PASS", "fail": "FAIL", "incomplete": "INCOMPLETE"}[report["verdict"]]
    counts = report["inspected"]
    lines = [f"Artifact audit ({report['kind']} {report['target']}): {verdict}. {gating} gating, "
             f"{len(report['findings']) - gating} advisory; {counts['files']} files, {counts['bytes']} bytes inspected."]
    for finding in report["findings"]:
        where = finding["path"] + (f":{finding['line']}" if finding["line"] else "")
        lines.append(f"[{'gating' if finding['gating'] else 'advisory'}] {finding['check']} {where}: {finding['message']}")
    for item in report["unreadable"]:
        lines.append(f"unreadable: {item['path']}: {item['reason']}")
    lines.extend(report["limitations"])
    return "\n".join(lines) + "\n"
