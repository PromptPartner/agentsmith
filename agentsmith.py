#!/usr/bin/env python3
"""Agentsmith's cross-platform installer and runtime.

Python 3.11+ and the standard library are the compatibility boundary.  The two
setup launchers do nothing except find a suitable interpreter and execute this
file, so macOS, Linux, and native Windows exercise the same implementation.
"""

from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import difflib
import hashlib
import hmac
import io
import errno
import json
import os
from pathlib import Path
import platform
import re
import secrets
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import tomllib
from typing import Any, Iterable, Iterator
import urllib.error
import urllib.request


VERSION = "0.12.0"
OFFICIAL_REMOTE = "https://github.com/PromptPartner/agentsmith.git"
ROOT = Path(__file__).resolve().parent
# core/, profiles/ and skills/ sit at the top of a checkout or a standalone build. A project's runtime
# copy keeps them in .agentsmith/bundled/, because .agentsmith/profiles/ holds the project's own profiles.
BUNDLED_FOLDER = "bundled"
BUNDLED_ROOT = ROOT / BUNDLED_FOLDER if (ROOT / BUNDLED_FOLDER).is_dir() else ROOT
REGISTRY_PATH = ROOT / "config" / "agents.json"
PROFILE_CATALOG_PATH = ROOT / "config" / "profiles.json"
WIZARD_LOCALES_PATH = ROOT / "config" / "wizard-locales.json"
BEGIN = "<!-- BEGIN AGENTSMITH — universal agent harness (managed by agentsmith — edit core/profiles, not here) -->"
END = "<!-- END AGENTSMITH -->"
LEGACY_BEGIN = "<!-- BEGIN AGENTSMITH — universal agent harness (managed by setup.sh — edit core/profiles, not here) -->"
OLDER_BEGIN = "<!-- BEGIN UNIVERSAL CLAUDE HARNESS (managed by setup.sh — edit core/profiles, not here) -->"
OLDER_END = "<!-- END UNIVERSAL CLAUDE HARNESS -->"
TEXT_BEGIN = "# BEGIN AGENTSMITH MANAGED"
TEXT_END = "# END AGENTSMITH MANAGED"
TRACKER_ASK = (
    "**writes are NOT authorized** — draft the entry and surface it for the operator to post; "
    "never create or comment on items yourself. Offer once; if they say yes, that's durable for this session."
)
TRACKER_ALLOWED = (
    "**writes are authorized** (the operator opted in at setup) — file it directly, and make agent work "
    "visible there (a note when work starts and when it lands)."
)
AGENT_IDS = (
    "claude", "codex", "github-copilot", "cursor", "gemini-cli", "windsurf-devin", "cline", "roo-code", "aider",
    "continue", "openhands", "goose", "opencode", "jetbrains-junie", "zed", "jules", "pi", "freehand",
)
GROUPS = {
    "native": ("claude", "codex"),
    "standard": AGENT_IDS[2:],
    "local": ("codex", "cline", "roo-code", "aider", "continue", "openhands", "goose", "opencode"),
    "all": AGENT_IDS,
}
# User-level rules file per agent: (update root, path inside it). It lives in code, not in
# config/agents.json, because a staged update reads the candidate release's registry, and
# release data must not widen where the trusted updater writes. Entry order is the order a
# global re-run recovers operator identity from.
GLOBAL_INSTRUCTION_TARGETS: dict[str, tuple[str, str]] = {
    "codex": ("codex_home", "AGENTS.md"),
    "claude": ("home", ".claude/CLAUDE.md"),
    "opencode": ("home", ".config/opencode/AGENTS.md"),
    "pi": ("pi_home", "AGENTS.md"),
    "freehand": ("freehand_home", "AGENTS.md"),
}
# Personal assistants (experimental): their own group, outside every group above. Only install and
# doctor accept them, and never together with a coding agent (see assistant_targets.py).
ASSISTANT_IDS = ("openclaw", "hermes")
ASSISTANT_GROUP = "assistant"
SAFETY_MODES = ("cautious", "trusted", "container")
# The native settings each safety mode writes. Container keeps human approval but turns off the
# Codex sandbox: bubblewrap cannot create user namespaces in a default Docker container, so the
# container itself is the isolation boundary there.
NATIVE_SAFETY = {
    "cautious": {"claude": {"defaultMode": "acceptEdits"},
                 "codex": {"approval_policy": "on-request", "sandbox_mode": "workspace-write"}},
    "trusted": {"claude": {"defaultMode": "bypassPermissions"},
                "codex": {"approval_policy": "never", "sandbox_mode": "danger-full-access"}},
    "container": {"claude": {"defaultMode": "acceptEdits"},
                  "codex": {"approval_policy": "on-request", "sandbox_mode": "danger-full-access"}},
}
# State key recording the Claude default mode AgentSmith wrote and the value it replaced.
CLAUDE_MODE_RECORD = "claude_permission_mode"
# State key listing the configuration files AgentSmith created, so uninstall deletes only those.
CREATED_RECORD = "created_files"
CODE_PROFILES = {"software-dev", "devops-setup"}
DEMO_TEMPLATE_FILES = (
    ".harness/verify.conf",
    "ACCEPTED_TASK.md",
    "README.md",
    "checks.json",
    "exercise.py",
    "readiness.py",
    "test_readiness.py",
)
RUNTIME_FILES = (
    ".agentsmith/agentsmith.py",
    ".agentsmith/work_graph.py",
    ".agentsmith/project_memory.py",
    ".agentsmith/config_audit.py",
    ".agentsmith/inbox.py",
    ".agentsmith/risk_map.py",
    ".agentsmith/lenses.py",
    ".agentsmith/ci_watch.py",
    ".agentsmith/cross_check.py",
    ".agentsmith/factory.py",
    ".agentsmith/agentsmith",
    ".agentsmith/agentsmith.cmd",
    ".agentsmith/config/agents.json",
    ".agentsmith/config/profiles.json",
    ".agentsmith/config/wizard-locales.json",
    ".agentsmith/evaluate.py",
    ".agentsmith/native_launcher.py",
    ".agentsmith/windows_verifier_sandbox.py",
    ".agentsmith/guard.py",
    ".agentsmith/guard_core.py",
    ".agentsmith/guard_install.py",
    ".agentsmith/office_checks.py",
    ".agentsmith/checks.py",
    *(f".agentsmith/templates/first-loop/{path}" for path in DEMO_TEMPLATE_FILES),
    ".agentsmith/artifact_audit.py",
    ".agentsmith/eval_stats.py",
    ".agentsmith/eval_scenarios.py",
    ".agentsmith/packs.py",
    ".agentsmith/eval_skills.py",
    ".agentsmith/plugin_export.py",
    ".agentsmith/assistant_targets.py",
)


def runtime_data_sources() -> dict[str, Path]:
    """What an install reads besides code, by its path in the runtime copy: the core rules, built-in
    profiles and bundled skills, the verify presets, the templates and the status line helper. With
    them a runtime copy can install a project on its own (live evaluations, profile changes)."""
    sources = [*sorted((BUNDLED_ROOT / "core").glob("*.md")), *sorted((BUNDLED_ROOT / "profiles").glob("*.md"))]
    skills = BUNDLED_ROOT / "skills"
    if skills.is_dir():
        sources += sorted(path for folder in skills.iterdir() if (folder / "SKILL.md").is_file()
                          for path in folder.rglob("*") if path.is_file()
                          and not any(part.startswith(".") for part in path.relative_to(skills).parts))
    mapped = {f".agentsmith/{BUNDLED_FOLDER}/{path.relative_to(BUNDLED_ROOT).as_posix()}": path for path in sources}
    for path in (ROOT / "config" / "statusline.py", ROOT / "config" / "mcp.example.json",
                 *sorted((ROOT / "config" / "verify-presets").glob("*.conf")),
                 *sorted((ROOT / "templates").glob("*.md")), ROOT / "templates" / "autonomous-run.json"):
        if path.is_file():
            mapped[f".agentsmith/{path.relative_to(ROOT).as_posix()}"] = path
    return mapped


def all_runtime_files() -> tuple[str, ...]:
    """Every file of the runtime copy this version writes: code (RUNTIME_FILES) and runtime data."""
    return (*RUNTIME_FILES, *runtime_data_sources())
STATE_GUARD_FILES = "guard_files"  # guard_install.STATE_KEY, readable without importing it
# What a user-wide guard needs in ~/.agentsmith when no other hook brings the whole runtime.
GUARD_RUNTIME_FILES = (".agentsmith/guard.py", ".agentsmith/guard_core.py", ".agentsmith/guard_install.py")
AUTONOMOUS_PAYLOADS = (".agentsmith/autonomous-run.py", ".harness/templates/autonomous-run.json")
SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("PEM private key", re.compile(r"BEGIN [A-Z ]*PRIVATE KEY")),
    ("AWS access key id", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("AWS temporary access key id", re.compile(r"ASIA[0-9A-Z]{16}")),
    ("GitHub token", re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}")),
    ("Slack token", re.compile(r"xox[baprs]-[A-Za-z0-9-]{10,}")),
    ("OpenAI-style key", re.compile(r"sk-[A-Za-z0-9]{20,}")),
    ("Anthropic-style key", re.compile(r"sk-ant-[A-Za-z0-9_-]{20,}")),
    ("Google API key", re.compile(r"AIza[0-9A-Za-z_-]{35}")),
    (
        "assigned secret literal",
        re.compile(
            r"\b(password|passwd|pwd|secret|token|api[_-]?key)[\"' ]*[:=]\s*[\"'][^\"' \t]{8,}",
            re.IGNORECASE,
        ),
    ),
)
PEM_PRIVATE_KEY_BEGIN = re.compile(
    r"-----BEGIN (?P<label>[A-Z0-9 ]*PRIVATE KEY)-----"
)
CONTEXT_SESSION_ID = re.compile(r"^[A-Za-z0-9._-]{1,128}$")


class CliError(RuntimeError):
    pass


class VerifyLockHeld(CliError):
    """Another verification gate holds this worktree's lock (exit 2)."""


def say(message: str) -> None:
    print(f"» {message}")


def ok(message: str) -> None:
    # Native Windows may start Python with a legacy CP-1252 console. Keep the
    # installer usable before the operator has configured UTF-8 output.
    print(f"  [ok] {message}")


def warn(message: str) -> None:
    print(f"  ! {message}", file=sys.stderr)


def require_python() -> None:
    if sys.version_info < (3, 11):
        raise CliError(
            f"Agentsmith requires Python 3.11 or newer; found {sys.version.split()[0]}. "
            "Install Python 3.11+ and rerun the same command."
        )


def load_registry() -> dict[str, Any]:
    try:
        data = json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise CliError(f"Cannot load agent registry {REGISTRY_PATH}: {exc}") from exc
    return data


def csv(values: Iterable[str] | None) -> list[str]:
    result: list[str] = []
    for value in values or ():
        result.extend(part.strip() for part in value.split(",") if part.strip())
    return result


def resolve_agents(agent_values: Iterable[str] | None, platform: str | None) -> list[str]:
    if agent_values and platform:
        raise CliError("--agent and --platform cannot be combined; --platform is the backward-compatible alias")
    requested = csv(agent_values)
    if platform:
        requested = {"both": ["claude", "codex"]}.get(platform, [platform])
    if not requested:
        requested = ["claude"]  # migration-compatible default
    expanded: list[str] = []
    for value in requested:
        choices = GROUPS.get(value, (value,))
        for choice in choices:
            if choice in (*ASSISTANT_IDS, ASSISTANT_GROUP):
                raise CliError(f"'{choice}' is a personal assistant. Only 'install' and 'doctor' accept it, on its own.")
            if choice not in AGENT_IDS:
                raise CliError(f"Unknown agent or group '{value}'. Run 'agentsmith agents list'.")
            if choice not in expanded:
                expanded.append(choice)
    return expanded


def detect_container(root: Path = Path("/"), environ: dict[str, str] | None = None,
                     system: str | None = None) -> list[str]:
    """Return evidence that this Linux process runs inside a container; empty means none found."""
    if (system or platform.system()) != "Linux":
        return []
    environ = os.environ if environ is None else environ
    evidence = [f"/{name}" for name in (".dockerenv", "run/.containerenv") if (root / name).exists()]
    if environ.get("container"):
        evidence.append(f"container={environ['container']}")
    if environ.get("KUBERNETES_SERVICE_HOST"):
        evidence.append("KUBERNETES_SERVICE_HOST")
    try:
        cgroup = (root / "proc" / "1" / "cgroup").read_text(encoding="utf-8", errors="replace")
    except OSError:
        cgroup = ""
    markers = [marker for marker in ("docker", "kubepods", "containerd", "libpod", "lxc") if marker in cgroup]
    if markers:
        evidence.append(f"/proc/1/cgroup: {', '.join(markers)}")
    return evidence


def home_dir() -> Path:
    # PowerShell passes HOME through on every OS; Path.home() can ignore that on Windows.
    return Path(os.environ.get("HOME") or os.environ.get("USERPROFILE") or str(Path.home())).expanduser()


def codex_home() -> Path:
    return Path(os.environ.get("CODEX_HOME") or home_dir() / ".codex").expanduser()


def pi_home() -> Path:
    # Pi's agent folder. Pi expands a leading "~" in the variable itself.
    configured = os.environ.get("PI_CODING_AGENT_DIR")
    if not configured:
        return home_dir() / ".pi" / "agent"
    if configured == "~":
        return home_dir()
    if configured.startswith(("~/", "~\\")):
        return home_dir() / configured[2:]
    return Path(configured)


def absolute_pi_home() -> Path:
    """Pi's agent folder for a managed write or update; a relative setting is refused."""
    path = pi_home()
    if not path.is_absolute():
        raise CliError(
            f"PI_CODING_AGENT_DIR is a relative path ({os.environ.get('PI_CODING_AGENT_DIR')!r}); Pi resolves "
            "it against its own working directory, so AgentSmith cannot know where Pi reads its rules. "
            "Set an absolute path or one that starts with ~/ and rerun."
        )
    return path


def freehand_home() -> Path:
    # FreeHand's folder. FreeHand does not expand "~" in FREEHAND_HOME, so AgentSmith does not either.
    configured = os.environ.get("FREEHAND_HOME")
    return Path(configured) if configured else home_dir() / ".freehand"


def absolute_freehand_home() -> Path:
    """FreeHand's folder for a managed write or update; a relative setting is refused."""
    path = freehand_home()
    if not path.is_absolute():
        raise CliError(
            f"FREEHAND_HOME is a relative path ({os.environ.get('FREEHAND_HOME')!r}); FreeHand resolves it against "
            "its own working directory and does not expand ~, so AgentSmith cannot know where FreeHand reads its "
            "rules and hooks. Set an absolute path and rerun."
        )
    return path


def global_roots() -> dict[str, Path]:
    return {"home": home_dir(), "codex_home": codex_home(), "pi_home": pi_home(), "freehand_home": freehand_home()}


def update_roots(target: Path, installation: dict[str, Any]) -> dict[str, Path]:
    """Resolved roots an update may touch. Pi's folder is one only for a global install with Pi."""
    roots = {"target": target, "home": home_dir().resolve(), "codex_home": codex_home().resolve()}
    if installation["scope"] == "global" and "pi" in installation["agents"]:
        roots["pi_home"] = absolute_pi_home().resolve()
    if installation["scope"] == "global" and "freehand" in installation["agents"]:
        roots["freehand_home"] = absolute_freehand_home().resolve()
    return roots


def project_installation_at(directory: Path) -> bool:
    path = state_path(directory)
    if not path.is_file():
        return False
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return True  # unreadable ownership state is never treated as the global record
    installation = state.get("installation") if isinstance(state, dict) else None
    return not (isinstance(installation, dict) and installation.get("scope") == "global")


def global_instruction_destinations(agents: Iterable[str]) -> dict[str, Path]:
    """Live user-level rules file per selected agent, for install, update and uninstall alike.

    Markers alone cannot prove which installation owns a file, so refuse a destination that is any
    other agent's rules file (selected or not) or that sits in a project installation's root."""
    roots = global_roots()
    selected = [agent_id for agent_id in GLOBAL_INSTRUCTION_TARGETS if agent_id in agents]
    if "pi" in selected:
        roots["pi_home"] = absolute_pi_home()
    if "freehand" in selected:
        roots["freehand_home"] = absolute_freehand_home()
    destinations: dict[str, Path] = {}
    for agent_id in selected:
        root_name, relative = GLOBAL_INSTRUCTION_TARGETS[agent_id]
        path = roots[root_name] / relative
        resolved = path.resolve()
        for other, (other_root, other_relative) in GLOBAL_INSTRUCTION_TARGETS.items():
            if (
                other != agent_id
                and roots[other_root].is_absolute()
                and (roots[other_root] / other_relative).resolve() == resolved
            ):
                raise CliError(
                    f"{agent_id} and {other} resolve to the same instruction file {path}; give each its own "
                    "location (for example a different CODEX_HOME, PI_CODING_AGENT_DIR or FREEHAND_HOME) or install them "
                    "separately"
                )
        if project_installation_at(path.parent):
            raise CliError(
                f"{agent_id}'s user-level rules file {path} lies in the root of a project installation; "
                f"point {agent_id} at its own folder and rerun"
            )
        destinations[agent_id] = path
    return destinations


def global_instruction_path(agent_id: str) -> Path | None:
    if agent_id not in GLOBAL_INSTRUCTION_TARGETS:
        return None
    root_name, relative = GLOBAL_INSTRUCTION_TARGETS[agent_id]
    return global_roots()[root_name] / relative


def ignored_opencode_config_home() -> Path | None:
    """Return XDG_CONFIG_HOME when OpenCode would read rules there instead of ~/.config."""
    configured = os.environ.get("XDG_CONFIG_HOME")
    if not configured:
        return None
    path = Path(configured).expanduser()
    return None if path.resolve() == (home_dir() / ".config").resolve() else path


def resolve_central_runtime(runtime_record: dict[str, Any]) -> Path:
    command = str(runtime_record.get("path") or "agentsmith")
    located = shutil.which(command)
    if located:
        return Path(located).resolve()
    if getattr(sys, "frozen", False) and Path(sys.executable).name == Path(command).name:
        return Path(sys.executable).resolve()
    return Path(command)


# Roots an install may write in, as (spelled, resolved) pairs. While set, every low-level writer
# refuses a destination that leaves its own root: defence in depth behind the install preflight.
WRITE_ROOTS: tuple[tuple[Path, Path], ...] | None = None


@contextlib.contextmanager
def contained_writes(roots: Iterable[Path]) -> Iterator[None]:
    global WRITE_ROOTS
    prior = WRITE_ROOTS
    pairs = [(root, root.resolve()) for root in roots]
    # A nested call (the Git hook writer) extends the active roots with its spelled forms.
    for spelled, resolved in prior or ():
        pairs.append((spelled, resolved))
    WRITE_ROOTS = tuple(dict.fromkeys(pairs))
    try:
        yield
    finally:
        WRITE_ROOTS = prior


def write_root(path: Path) -> Path | None:
    """The resolved root that spells `path` most specifically, or None when no active root does.

    Each write must stay in its own root: a project file that a link turns into a HOME file
    stays refused, although HOME is also a root of the same install."""
    best: tuple[int, Path] | None = None
    for spelled, resolved in WRITE_ROOTS or ():
        for base in (spelled, resolved):
            if path == base or path.is_relative_to(base):
                if best is None or len(base.parts) > best[0]:
                    best = (len(base.parts), resolved)
    return best[1] if best else None


def guard_write(path: Path) -> Path:
    """Refuse a write whose destination resolves, through any link, outside its root."""
    if WRITE_ROOTS is not None:
        resolved = path.resolve(strict=False)
        own = write_root(path)
        allowed = [own] if own is not None else [resolved_root for _, resolved_root in WRITE_ROOTS]
        if not any(resolved == root or resolved.is_relative_to(root) for root in allowed):
            raise CliError(
                f"Refused to write {path}: a symbolic link makes it resolve outside its install root ({resolved})"
            )
    return path


def contained_directory_descriptor(directory: Path) -> int | None:
    """Open `directory` (created if absent) through descriptors that never follow a link.

    The walk starts at the directory's resolved install root and opens each resolved component
    with O_NOFOLLOW, so a component swapped for a link after the check fails instead of being
    followed. Returns None where the platform lacks directory descriptors (Windows) or no install
    roots are active; callers then fall back to path-based writes."""
    no_follow, directory_flag = getattr(os, "O_NOFOLLOW", 0), getattr(os, "O_DIRECTORY", 0)
    if WRITE_ROOTS is None or not (no_follow and directory_flag and os.open in os.supports_dir_fd):
        return None
    resolved = directory.resolve(strict=False)
    root = write_root(directory)
    roots = [root] if root is not None else [resolved_root for _, resolved_root in WRITE_ROOTS]
    root = next((candidate for candidate in roots if resolved == candidate or resolved.is_relative_to(candidate)), None)
    if root is None:
        raise CliError(f"Refused to write in {directory}: it resolves outside its install root ({resolved})")
    flags = os.O_RDONLY | directory_flag | no_follow
    root.mkdir(parents=True, exist_ok=True)  # a configured root such as CODEX_HOME may not exist yet
    descriptor = os.open(root, os.O_RDONLY | directory_flag)
    try:
        for part in resolved.relative_to(root).parts:
            try:
                child = os.open(part, flags, dir_fd=descriptor)
            except FileNotFoundError:
                os.mkdir(part, 0o777, dir_fd=descriptor)
                child = os.open(part, flags, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = child
    except OSError as exc:
        os.close(descriptor)
        raise CliError(
            f"Refused to write in {directory}: a folder on the way changed into a link or a file ({exc.strerror})"
        ) from exc
    return descriptor


def contained_link_problem(root: Path, path: Path) -> str | None:
    """Explain why `path` is unsafe to write under `root`, or return None.

    Unsafe means the path is, sits under, or contains a symbolic link (dangling or not) that
    resolves outside the root. Links that stay inside the root are allowed: writers replace a
    linked file instead of writing through it."""
    resolved_root = root.resolve()
    try:
        relative = path.relative_to(root)
    except ValueError:
        try:
            relative = path.relative_to(resolved_root)
        except ValueError:
            return f"{path} is outside its root {root}"
    if ".." in relative.parts:
        return f"{path} escapes its root {root}"
    current = resolved_root
    for part in relative.parts:
        current = current / part
        if current.is_symlink() and not current.resolve(strict=False).is_relative_to(resolved_root):
            return f"symbolic link {current} resolves outside {root}"
    if not path.resolve(strict=False).is_relative_to(resolved_root):
        return f"{path} resolves outside {root} through a symbolic link"
    return None


def containment_preflight(destinations: Iterable[tuple[Path, Path]]) -> None:
    """Refuse the whole install before its first write when any destination escapes its root."""
    problems = list(dict.fromkeys(
        problem for root, path in destinations
        if (problem := contained_link_problem(root, path)) is not None
    ))
    if problems:
        raise CliError(
            "Install refused before writing anything: " + "; ".join(problems)
            + ". Remove or repoint the link, or choose another target."
        )


def contained_copy(source: Path, destination: Path) -> None:
    """Copy bytes and permission bits by atomic replacement, so a linked destination is replaced, not followed."""
    atomic_write_bytes(destination, source.read_bytes(), stat.S_IMODE(source.stat().st_mode))


def contained_mkdir(path: Path) -> None:
    descriptor = contained_directory_descriptor(guard_write(path))
    if descriptor is None:
        path.mkdir(parents=True, exist_ok=True)
    else:
        os.close(descriptor)


def backup(path: Path) -> Path | None:
    if not path.exists() or not path.is_file():
        return None
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    candidate = path.with_name(f"{path.name}.bak.{stamp}")
    counter = 0
    # lexists: a dangling link at the candidate name must not receive the copy.
    while os.path.lexists(candidate):
        counter += 1
        candidate = path.with_name(f"{path.name}.bak.{stamp}.{counter}")
    if WRITE_ROOTS is None:
        shutil.copy2(path, candidate)
    else:
        atomic_write_bytes(candidate, path.read_bytes(), stat.S_IMODE(path.stat().st_mode))
    return candidate


def atomic_write(path: Path, content: str) -> None:
    guard_write(path)
    newline = "\r\n" if path.exists() and "\r\n" in path.read_text(encoding="utf-8", errors="replace") else "\n"
    content = content.replace("\r\n", "\n").replace("\n", newline)
    if WRITE_ROOTS is not None and write_through_descriptor(path, content.encode("utf-8"), None):
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", newline="", dir=path.parent, delete=False) as handle:
        handle.write(content)
        temp = Path(handle.name)
    try:
        replace_with_retry(temp, path)
    except Exception:
        temp.unlink(missing_ok=True)
        raise


def replace_with_retry(source: Path, destination: Path) -> None:
    delays = (0.05, 0.1, 0.2)
    for attempt in range(len(delays) + 1):
        try:
            source.replace(destination)
            return
        except PermissionError:
            if attempt == len(delays):
                raise
            time.sleep(delays[attempt])


def write_through_descriptor(path: Path, content: bytes, mode: int | None) -> bool:
    """Atomically replace `path` inside a link-free verified folder; False where unsupported.

    The temporary file is created with O_EXCL | O_NOFOLLOW and renamed within the same directory
    descriptor, so neither the folder nor the final name can redirect the write."""
    descriptor = contained_directory_descriptor(path.parent)
    if descriptor is None:
        return False
    temporary = f".{path.name}.{secrets.token_hex(8)}.tmp"
    try:
        handle_descriptor = os.open(
            temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=descriptor
        )
        try:
            with os.fdopen(handle_descriptor, "wb") as handle:
                handle.write(content)
                handle.flush()
                if mode is not None:
                    os.fchmod(handle.fileno(), mode)
                os.fsync(handle.fileno())
            os.replace(temporary, path.name, src_dir_fd=descriptor, dst_dir_fd=descriptor)
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(temporary, dir_fd=descriptor)
            raise
    finally:
        os.close(descriptor)
    return True


def atomic_write_bytes(path: Path, content: bytes, mode: int | None = None) -> None:
    guard_write(path)
    if WRITE_ROOTS is not None and write_through_descriptor(path, content, mode):
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("wb", dir=path.parent, delete=False) as handle:
        handle.write(content)
        handle.flush()
        os.fsync(handle.fileno())
        temp = Path(handle.name)
    if mode is not None:
        temp.chmod(mode)
    try:
        replace_with_retry(temp, path)
    except Exception:
        temp.unlink(missing_ok=True)
        raise


def managed_markers(text: str) -> tuple[str, str] | None:
    for begin, end in ((BEGIN, END), (LEGACY_BEGIN, END), (OLDER_BEGIN, OLDER_END)):
        if begin in text:
            return begin, end
    return None


def validated_managed_markers(text: str, path: Path | None = None) -> tuple[str, str] | None:
    pairs = ((BEGIN, END), (LEGACY_BEGIN, END), (OLDER_BEGIN, OLDER_END))
    begin_count = sum(text.count(begin) for begin, _ in pairs)
    end_count = sum(text.count(end) for end in {END, OLDER_END})
    label = f" in {path}" if path is not None else ""
    if begin_count == 0 and end_count == 0:
        return None
    if begin_count > 1 or end_count > 1:
        raise CliError(f"Multiple managed instruction blocks are not allowed{label}")
    markers = managed_markers(text)
    if markers is None or begin_count != 1 or end_count != 1:
        raise CliError(f"Managed instruction markers are malformed{label}")
    begin, end = markers
    if end not in text or text.find(end) < text.find(begin):
        raise CliError(f"Managed instruction markers are malformed{label}")
    return markers


def reconcile_markdown(path: Path, block: str, *, force: bool, dry_run: bool) -> None:
    old, rendered = render_profile_switch_document(path, block, force=force)
    if dry_run:
        say(f"DRY RUN — would reconcile {path}")
        return
    if rendered == old:
        ok(f"managed instructions already current in {path}")
        return
    prior = backup_file_exclusive(path, old, "Instruction") if old else None
    mode = path.stat().st_mode & 0o777 if path.is_file() else None
    atomic_write_bytes(path, rendered, mode=mode)
    suffix = f" (backup: {prior.name})" if prior else ""
    ok(f"reconciled managed instructions in {path}{suffix}")


def without_managed_block(raw: bytes, markers: tuple[str, str]) -> bytes:
    """The document without its managed block. Works on bytes so the user's text survives exactly, line
    endings included. Install wrote the block with one line break before it (when text preceded it)
    and one after; those go too."""
    newline = b"\r\n" if b"\r\n" in raw else b"\n"
    begin, end = (marker.encode("utf-8") for marker in markers)
    start = raw.find(begin)
    finish = raw.find(end, start) + len(end)
    before, after = raw[:start], raw[finish:]
    if after.startswith(newline):
        after = after[len(newline):]
    if before.endswith(newline):
        before = before[:-len(newline)]
    return before + after


def remove_managed_markdown(path: Path, *, dry_run: bool) -> None:
    if not path.exists():
        return
    markers = validated_managed_markers(path.read_text(encoding="utf-8"), path)
    if not markers:
        return
    if dry_run:
        say(f"DRY RUN — would remove managed instructions from {path}")
        return
    backup(path)
    remaining = without_managed_block(path.read_bytes(), markers)
    if not remaining:
        path.unlink()  # the file held nothing but the block
    else:
        atomic_write_bytes(path, remaining, mode=stat.S_IMODE(path.stat().st_mode))
    ok(f"removed managed instructions from {path}")


def recover_identity(paths: Iterable[Path]) -> dict[str, str]:
    values: dict[str, str] = {}
    for path in paths:
        if not path.exists():
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        match = re.search(r"\*\*(.+?)\*\* is the lead\. Role: \*\*(.+?)\*\*\.", text)
        if match:
            values.setdefault("operator_name", match.group(1))
            values.setdefault("operator_role", match.group(2))
            tail = text[match.end():]
            bio = next((line.strip() for line in tail.splitlines() if line.strip()), "")
            if bio and not bio.startswith("When you explain"):
                values.setdefault("operator_bio", bio)
        tier = re.search(r"Generated\. Profiles: [^.]+\. core=(?:true|false)\. tier=(lean|guided)\.", text)
        if tier:
            values.setdefault("tier", tier.group(1))
        tracker = re.search(r"The team's record is \*\*(.+?)\*\*", text)
        if not tracker:
            tracker = re.search(r"File it in \*\*(.+?)\*\*", text)
        if tracker:
            values.setdefault("tracker", tracker.group(1))
            values.setdefault("tracker_writes", "allowed" if "writes are authorized" in text else "ask")
        if values:
            break
    return values


def detect_profile(target: Path) -> str:
    names = {p.name for p in target.iterdir()} if target.exists() else set()
    if names & {"go.mod", "package.json", "tsconfig.json", "Cargo.toml", "pyproject.toml", "requirements.txt", "pom.xml", "Gemfile", "composer.json"}:
        return "software-dev"
    if names & {"Dockerfile", "ansible.cfg", "Vagrantfile"} or any(target.glob("*.tf")):
        return "devops-setup"
    if any(target.glob("*.ipynb")) or any(target.glob("*.csv")) or (target / "notebooks").is_dir():
        return "data-crunching"
    if (target / "docs").is_dir() or names & {"mkdocs.yml", "_config.yml"}:
        return "document-creation"
    if any(target.glob(ext) for ext in ("*.py", "*.js", "*.ts", "*.go", "*.rs")):
        return "software-dev"
    return "general-admin"


PROFILE_NAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
PROJECT_PROFILE_DIRECTORY = (".agentsmith", "profiles")
PROJECT_PROFILE_MAX_BYTES = 256 * 1024


def project_profile_relative(name: str) -> str:
    return "/".join((*PROJECT_PROFILE_DIRECTORY, f"{name}.md"))


def project_profile_paths(installation: dict[str, Any]) -> set[str]:
    """Target-relative paths of the project profiles an installation records."""
    return {
        project_profile_relative(profile.removeprefix("project:"))
        for profile in installation.get("profiles", [])
        if isinstance(profile, str) and profile.startswith("project:")
    }


def parse_profile_selector(selector: str) -> tuple[str | None, str]:
    """Split a --profile value into (kind, name); kind is builtin, project, pack, or None for a bare name."""
    kind, separator, name = selector.partition(":")
    if not separator:
        kind, name = None, selector
    elif kind not in {"builtin", "project", "pack"}:
        raise CliError(f"Profile selector {selector!r} is not valid; use NAME, builtin:NAME, project:NAME or pack:NAME")
    if not PROFILE_NAME.fullmatch(name):
        raise CliError(
            f"Profile name {name!r} in {selector!r} is not a plain identifier "
            "(lower-case letters, digits, '-' and '_', starting with a letter or digit)"
        )
    return kind, name


def read_project_profile(target: Path, name: str) -> str:
    """Read <target>/.agentsmith/profiles/<name>.md without following any link; regular files only."""
    relative = project_profile_relative(name)
    display = f"project:{name} ({relative})"
    no_follow = getattr(os, "O_NOFOLLOW", 0)
    directory_flag = getattr(os, "O_DIRECTORY", 0)
    descriptor = -1
    directories: list[int] = []
    try:
        if no_follow and directory_flag and os.open in os.supports_dir_fd:
            flags = os.O_RDONLY | directory_flag | no_follow
            directories.append(os.open(target, flags))
            for part in PROJECT_PROFILE_DIRECTORY:
                directories.append(os.open(part, flags, dir_fd=directories[-1]))
            # O_NONBLOCK: opening a named pipe for reading would otherwise wait for a writer forever.
            file_flags = os.O_RDONLY | no_follow | getattr(os, "O_NONBLOCK", 0)
            descriptor = os.open(f"{name}.md", file_flags, dir_fd=directories[-1])
        else:
            # Windows has no directory descriptors: refuse any link or junction on the way, then
            # pin the opened file by identity so a swap after the check is detected.
            current = target
            for part in (*PROJECT_PROFILE_DIRECTORY, f"{name}.md"):
                current = current / part
                details = os.lstat(current)
                if stat.S_ISLNK(details.st_mode) or getattr(details, "st_file_attributes", 0) & 0x400:
                    raise CliError(f"Project profile {display} refused: {current} is a link")
            if not stat.S_ISREG(details.st_mode):
                raise CliError(f"Project profile {display} is not a regular file")
            descriptor = os.open(current, os.O_RDONLY | getattr(os, "O_BINARY", 0))
            opened = os.fstat(descriptor)
            if (opened.st_dev, opened.st_ino) != (details.st_dev, details.st_ino):
                raise CliError(f"Project profile {display} changed while it was opened")
        details = os.fstat(descriptor)
        if not stat.S_ISREG(details.st_mode):
            raise CliError(f"Project profile {display} is not a regular file")
        if details.st_size > PROJECT_PROFILE_MAX_BYTES:
            raise CliError(f"Project profile {display} is larger than {PROJECT_PROFILE_MAX_BYTES} bytes")
        with os.fdopen(descriptor, "rb") as handle:
            descriptor = -1
            payload = handle.read(PROJECT_PROFILE_MAX_BYTES + 1)
    except FileNotFoundError as exc:
        raise CliError(f"No project profile {display}: create {target / relative} or pick a built-in profile") from exc
    except OSError as exc:
        # ELOOP / ENOTDIR come from a link where a folder or file was expected.
        raise CliError(f"Project profile {display} refused: {exc.strerror or exc} (links and non-regular files are not read)") from exc
    finally:
        if descriptor >= 0:
            os.close(descriptor)
        for opened_directory in reversed(directories):
            os.close(opened_directory)
    try:
        text = payload.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise CliError(f"Project profile {display} is not UTF-8 text") from exc
    if any(marker in text for marker in (BEGIN, END, LEGACY_BEGIN, OLDER_BEGIN, OLDER_END, "<!-- BEGIN AGENTSMITH", "<!-- END AGENTSMITH")):
        raise CliError(f"Project profile {display} contains an AgentSmith managed-block marker; remove it")
    return text


def resolve_profiles(selectors: list[str], target: Path | None) -> list[tuple[str, str]]:
    """Resolve --profile selectors to (recorded selector, source text).

    A bare name prefers the built-in profile, so existing installs never change meaning; it falls
    back to the project profile only when no built-in has that name. Built-ins are recorded by bare
    name and project profiles as project:NAME, so a later built-in cannot silently take over."""
    resolved: list[tuple[str, str]] = []
    seen: set[str] = set()
    for selector in selectors:
        kind, name = parse_profile_selector(selector)
        builtin = BUNDLED_ROOT / "profiles" / f"{name}.md"
        if kind == "pack":
            try:
                recorded, text = f"pack:{name}", packs_module().profile_text(target, name)
            except packs_module().PackError as exc:
                raise CliError(f"Profile {selector!r}: {exc}") from exc
            if any(marker in text for marker in (BEGIN, END, LEGACY_BEGIN, OLDER_BEGIN, OLDER_END,
                                                 "<!-- BEGIN AGENTSMITH", "<!-- END AGENTSMITH")):
                raise CliError(f"Profile {selector!r} contains an AgentSmith managed-block marker; remove it")
        elif kind == "project" or (kind is None and not builtin.is_file() and target is not None
                                 and os.path.lexists(target.joinpath(*PROJECT_PROFILE_DIRECTORY, f"{name}.md"))):
            if target is None:
                raise CliError(f"Profile {selector!r} is project-owned; --global installs accept built-in profiles only")
            recorded, text = f"project:{name}", read_project_profile(target, name)
        else:
            if not builtin.is_file():
                available = ", ".join(path.stem for path in sorted((BUNDLED_ROOT / "profiles").glob("*.md")))
                raise CliError(f"No such profile '{selector}'. Available: {available}; or add .agentsmith/profiles/{name}.md and use project:{name}")
            recorded, text = name, builtin.read_text(encoding="utf-8")
        if recorded in seen:
            raise CliError(f"Profile {recorded} is selected more than once (from {selector!r})")
        seen.add(recorded)
        resolved.append((recorded, text))
    return resolved


# Rule tiers (December 2026). `lean` keeps what a frontier agent cannot know or must not decide
# alone: who the operator is, consent, secrets, destructive Git, identity, and what "done" means.
# `guided` adds the full process rules for models that measurably need them (docs/33).
RULE_TIERS = ("lean", "guided")
DEFAULT_RULE_TIER = "lean"
TIER_BLOCK = re.compile(r"^<!-- (lean|guided) -->\n(.*?)^<!-- /\1 -->\n?", re.MULTILINE | re.DOTALL)


def render_tier(text: str, tier: str) -> str:
    """Keep the passages marked for this tier, drop the other tier's, and keep unmarked text."""
    if tier not in RULE_TIERS:
        raise CliError(f"Unknown rule tier {tier!r}; choose one of: {', '.join(RULE_TIERS)}")
    rendered = TIER_BLOCK.sub(lambda match: match.group(2) if match.group(1) == tier else "", text)
    return re.sub(r"\n{3,}", "\n\n", rendered)


def build_instructions(
    args: argparse.Namespace, profiles: list[str], include_core: bool, recovery: dict[str, str],
    target: Path | None = None,
) -> str:
    operator_name = args.operator_name or recovery.get("operator_name") or "the project lead"
    operator_role = args.operator_role or recovery.get("operator_role") or "owner / decision-maker"
    operator_bio = args.operator_bio or recovery.get("operator_bio") or (
        "They decide direction and accept the risk; you are the technical co-pilot — proactive, "
        "evidence-driven, and honest about trade-offs."
    )
    tracker = args.tracker or recovery.get("tracker") or "your project's tracker (or a KNOWN-ISSUES.md at the repo root)"
    tracker_writes = args.tracker_writes or recovery.get("tracker_writes") or "ask"
    tier = getattr(args, "tier", None) or recovery.get("tier") or DEFAULT_RULE_TIER
    resolved = resolve_profiles(profiles, target)
    profiles = [selector for selector, _ in resolved]
    parts = [BEGIN, f"<!-- Generated. Profiles: {','.join(profiles) or 'none'}. core={str(include_core).lower()}. tier={tier}. Edit core/ or profiles/, then re-run setup. -->", ""]
    if include_core:
        for source in sorted((BUNDLED_ROOT / "core").glob("*.md")):
            parts.extend((render_tier(source.read_text(encoding="utf-8"), tier).rstrip(), "", ""))
    if profiles:
        parts.extend(("---", "", f"# Work-Type Profile(s): {','.join(profiles)}", ""))
        for _, text in resolved:
            parts.extend((render_tier(text, tier).rstrip(), "", ""))
    parts.append(END)
    replacements = {
        "OPERATOR_NAME": operator_name,
        "OPERATOR_ROLE": operator_role,
        "OPERATOR_BIO": operator_bio,
        "TRACKER": tracker,
        "TRACKER_POLICY": TRACKER_ALLOWED if tracker_writes == "allowed" else TRACKER_ASK,
    }
    rendered = "\n".join(parts)
    for key, value in replacements.items():
        rendered = rendered.replace("{{" + key + "}}", value)
    return re.sub(r"\{\{([A-Z_]+)\}\}", r"[TODO: set \1]", rendered)


CLAUDE_IMPORT_LINE = "@AGENTS.md"


def claude_import_block(block: str) -> str:
    """Claude's project block: the canonical block's metadata plus an import of AGENTS.md.

    Claude Code reads AGENTS.md only when no CLAUDE.md exists in the folder chain, and an existing
    CLAUDE.md would otherwise need a second full copy of the rules. The documented @AGENTS.md
    import (code.claude.com/docs/en/memory) keeps AGENTS.md the one rulebook in a project."""
    metadata = next((line for line in block.splitlines() if line.startswith("<!-- Generated. Profiles: ")), None)
    if metadata is None:
        raise CliError("Managed instruction block has no generator metadata")
    return "\n".join((
        BEGIN, metadata,
        "<!-- Claude Code loads the project rules from AGENTS.md through the import below. -->",
        "", CLAUDE_IMPORT_LINE, END,
    ))


def project_instruction_block(path: Path, target: Path, block: str) -> str:
    """The block a project instruction file carries: the full rules, or Claude's import."""
    return claude_import_block(block) if path == target / "CLAUDE.md" else block


def note_created(path: Path, state_root: Path, *, dry_run: bool) -> None:
    """Record, before the first write, whether AgentSmith creates `path`.

    The record always exists after an install, so uninstall can tell a file it created from a
    file the user had before, even when both end up empty."""
    if dry_run:
        return
    created = load_state(state_root).get(CREATED_RECORD)
    known = created if isinstance(created, list) else []
    updated = [*known, str(path)] if not os.path.lexists(path) and str(path) not in known else known
    if updated is not created:
        record_state(state_root, CREATED_RECORD, updated, dry_run=False)


def remove_emptied_file(path: Path, state_root: Path | None, empty: str) -> None:
    """Delete a configuration file that uninstall emptied, but only if AgentSmith created it."""
    created = load_state(state_root).get(CREATED_RECORD) if state_root is not None else None
    if not isinstance(created, list):
        path.unlink()  # state written before 0.5.0 has no creation record; keep that behaviour
        return
    if str(path) in created:
        path.unlink()
        record_state(state_root, CREATED_RECORD, [item for item in created if item != str(path)], dry_run=False)
    else:
        atomic_write(path, empty)


def merge_json(path: Path, mutation: Any, *, dry_run: bool, state_root: Path | None = None) -> None:
    if dry_run:
        say(f"DRY RUN — would reconcile {path}")
        return
    if state_root is not None:
        note_created(path, state_root, dry_run=False)
    original = path.read_text(encoding="utf-8") if path.exists() else ""
    try:
        data = json.loads(original) if original.strip() else {}
    except json.JSONDecodeError as exc:
        raise CliError(f"Refusing to modify invalid JSON {path}: {exc}") from exc
    mutation(data)
    rendered = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    if original == rendered:
        ok(f"managed JSON already current in {path}")
        return
    if original:
        backup(path)
    atomic_write(path, rendered)
    json.loads(path.read_text(encoding="utf-8"))
    ok(f"reconciled {path}")


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def available_statusline_path(base: Path, prior_files: dict[str, Any]) -> Path:
    prior = next((Path(raw) for raw in prior_files if Path(raw).suffix == base.suffix), None)
    if prior is not None:
        return prior
    if not base.exists():
        return base
    counter = 1
    while True:
        candidate = base.with_name(f"{base.stem}-{counter}{base.suffix}")
        if not candidate.exists():
            return candidate
        counter += 1


def statusline_owner(target: Path, global_mode: bool) -> str:
    return "global" if global_mode else f"project:{target.resolve()}"


def claude_statusline_installation(prior: dict[str, Any] | None, python: str
                                   ) -> tuple[dict[str, str], list[tuple[Path, str]]]:
    source = ROOT / "config" / "statusline.py"
    prior_files = prior.get("files", {}) if isinstance(prior, dict) else {}
    if not isinstance(prior_files, dict):
        prior_files = {}
    destination = available_statusline_path(
        home_dir() / ".claude" / "agentsmith-statusline.py", prior_files
    )
    files = [(destination, source.read_text(encoding="utf-8"))]
    if os.name == "nt":
        wrapper = available_statusline_path(
            home_dir() / ".claude" / "agentsmith-statusline.ps1", prior_files
        )
        python_literal = python.replace("'", "''")
        script_literal = str(destination).replace("'", "''")
        files.append(
            (
                wrapper,
                # Preserve Claude's JSON bytes; Windows PowerShell pipelines re-encode native stdin.
                f"& '{python_literal}' '{script_literal}'\n"
                "exit $LASTEXITCODE\n",
            )
        )
        command = f'powershell -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "{wrapper.as_posix()}"'
    else:
        command = native_command(python, str(destination))
    return {"type": "command", "command": command}, files


def statusline_python() -> str | None:
    found = outside_python()
    if found is None:
        return None
    # From source the resolved path, as before. A Python from PATH keeps its name, which outlives an update of it.
    return found[0] if getattr(sys, "frozen", False) else str(Path(found[0]).resolve())


def install_default_statuslines(
    agents: list[str], target: Path, global_mode: bool, *, dry_run: bool
) -> None:
    """Activate defaults only where a client has no active built-in or explicit choice."""
    if "claude" not in agents:
        return
    settings_path = home_dir() / ".claude" / "settings.json"
    original = settings_path.read_text(encoding="utf-8") if settings_path.exists() else ""
    try:
        data = json.loads(original) if original.strip() else {}
    except json.JSONDecodeError as exc:
        raise CliError(f"Refusing to modify invalid JSON {settings_path}: {exc}") from exc
    if not isinstance(data, dict):
        raise CliError(f"Refusing to replace non-object Claude settings in {settings_path}")

    state = load_state(home_dir())
    ownership = state.get("native_statuslines", {})
    if not isinstance(ownership, dict):
        ownership = {}
    prior = ownership.get("claude")
    prior_value = prior.get("value") if isinstance(prior, dict) else None
    current_is_owned = isinstance(prior, dict) and data.get("statusLine") == prior_value
    if "statusLine" in data and not current_is_owned:
        if "claude" in ownership and not dry_run:
            ownership.pop("claude", None)
            record_state(home_dir(), "native_statuslines", ownership, dry_run=False)
        return

    python = statusline_python()
    if python is None:
        warn("the Claude status line was not set: it runs on Python, and none was found on PATH. Install Python, "
             "then run the install again")
        return
    value, assets = claude_statusline_installation(prior if isinstance(prior, dict) else None, python)
    if dry_run:
        say(f"DRY RUN — would activate the default Claude status line in {settings_path}")
        return

    prior_files = prior.get("files", {}) if isinstance(prior, dict) else {}
    if not isinstance(prior_files, dict):
        prior_files = {}
    installed_files: dict[str, str] = {}
    for path, content in assets:
        rendered = content.replace("\r\n", "\n")
        if path.exists() and path.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n") != rendered:
            expected_hash = prior_files.get(str(path))
            if expected_hash and file_sha256(path) != expected_hash:
                warn(f"modified AgentSmith status-line helper preserved: {path}")
                installed_files[str(path)] = expected_hash
                continue
            backup(path)
        if not path.exists() or path.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n") != rendered:
            atomic_write(path, rendered)
        installed_files[str(path)] = file_sha256(path)

    def activate(current: dict[str, Any]) -> None:
        current["statusLine"] = value

    merge_json(settings_path, activate, dry_run=False, state_root=home_dir())
    owners = prior.get("owners", []) if isinstance(prior, dict) else []
    if not isinstance(owners, list):
        owners = []
    owner = statusline_owner(target, global_mode)
    owners = list(dict.fromkeys([*owners, owner]))
    ownership["claude"] = {"value": value, "files": installed_files, "owners": owners}
    record_state(home_dir(), "native_statuslines", ownership, dry_run=False)
    if data.get("disableAllHooks") is True:
        warn("Claude's explicit disableAllHooks=true also disables its configured status line")


def remove_default_statuslines(
    agents: list[str], target: Path, global_mode: bool, *, dry_run: bool
) -> None:
    if "claude" not in agents:
        return
    state = load_state(home_dir())
    ownership = state.get("native_statuslines", {})
    if not isinstance(ownership, dict) or not isinstance(ownership.get("claude"), dict):
        return
    prior = ownership["claude"]
    settings_path = home_dir() / ".claude" / "settings.json"
    data: dict[str, Any] = {}
    if settings_path.exists():
        try:
            loaded = json.loads(settings_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise CliError(f"Refusing to modify invalid JSON {settings_path}: {exc}") from exc
        if not isinstance(loaded, dict):
            raise CliError(f"Refusing to replace non-object Claude settings in {settings_path}")
        data = loaded
    owned_value_active = data.get("statusLine") == prior.get("value")
    if "statusLine" in data and not owned_value_active:
        if not dry_run:
            ownership.pop("claude", None)
            record_state(home_dir(), "native_statuslines", ownership, dry_run=False)
        return

    owners = prior.get("owners", [])
    if not isinstance(owners, list):
        owners = []
    owner = statusline_owner(target, global_mode)
    if owners and owner not in owners:
        return
    remaining_owners = [value for value in owners if value != owner]
    if remaining_owners:
        if not dry_run:
            prior["owners"] = remaining_owners
            ownership["claude"] = prior
            record_state(home_dir(), "native_statuslines", ownership, dry_run=False)
        return
    if owned_value_active:
        if dry_run:
            say(f"DRY RUN — would remove AgentSmith's default Claude status line from {settings_path}")
        else:
            data.pop("statusLine", None)
            backup(settings_path)
            if data:
                atomic_write(settings_path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")
            else:
                remove_emptied_file(settings_path, home_dir(), "{}\n")

    files = prior.get("files", {})
    if isinstance(files, dict) and (owned_value_active or "statusLine" not in data):
        for raw_path, expected_hash in files.items():
            path = Path(raw_path)
            if not path.is_file():
                continue
            if not isinstance(expected_hash, str) or file_sha256(path) != expected_hash:
                warn(f"modified AgentSmith status-line helper preserved: {path}")
                continue
            if dry_run:
                say(f"DRY RUN — would remove AgentSmith's status-line helper {path}")
            else:
                path.unlink()
    if not dry_run:
        ownership.pop("claude", None)
        record_state(home_dir(), "native_statuslines", ownership, dry_run=False)


def state_path(target: Path) -> Path:
    return target / ".agentsmith" / "state.json"


def load_state(target: Path) -> dict[str, Any]:
    path = state_path(target)
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        warn(f"invalid ownership state ignored: {path}")
        return {}


def load_update_state(target: Path) -> dict[str, Any]:
    path = state_path(target)
    if not path.exists():
        return {}
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise CliError(f"Cannot use malformed update state {path}: {exc}") from exc
    if not isinstance(state, dict):
        raise CliError(f"Cannot use non-object update state {path}")
    return state


def record_state(target: Path, key: str, value: Any, *, dry_run: bool) -> None:
    if dry_run:
        return
    state = load_state(target)
    state[key] = value
    path = state_path(target)
    rendered = json.dumps(state, indent=2, ensure_ascii=False) + "\n"
    if not path.exists() or path.read_text(encoding="utf-8") != rendered:
        atomic_write(path, rendered)


def source_release_identity() -> dict[str, str | None]:
    """Describe this runtime without mistaking an installed project for the source checkout."""
    identity: dict[str, str | None] = {"release": None, "commit": None}
    if not shutil.which("git"):
        return identity
    probe = subprocess.run(
        ["git", "-C", str(ROOT), "rev-parse", "--show-toplevel", "HEAD"],
        text=True, encoding="utf-8", errors="replace",
        capture_output=True,
        check=False,
    )
    lines = probe.stdout.splitlines()
    if probe.returncode or len(lines) != 2:
        return identity
    try:
        source_root = Path(lines[0]).resolve()
    except OSError:
        return identity
    if source_root != ROOT.resolve():
        return identity
    unstaged = subprocess.run(["git", "-C", str(ROOT), "diff", "--quiet"], check=False)
    staged = subprocess.run(["git", "-C", str(ROOT), "diff", "--cached", "--quiet"], check=False)
    if unstaged.returncode or staged.returncode:
        return identity
    identity["commit"] = lines[1]
    tag = subprocess.run(
        ["git", "-C", str(ROOT), "describe", "--tags", "--exact-match", "--match", "v[0-9]*"],
        text=True, encoding="utf-8", errors="replace",
        capture_output=True,
        check=False,
    )
    candidate = tag.stdout.strip()
    if tag.returncode == 0 and candidate == f"v{VERSION}":
        identity["release"] = candidate
    return identity


# Effect revisions change only when the disclosed behavior expands. Legacy choices
# are grandfathered for these existing capabilities; new ones require selection.
CAPABILITY_EFFECTS = {
    "memory_startup": {"version": 1, "files": "SessionStart registration and local runtime", "process_control": "local bounded Python retrieval on startup/resume; fail open", "egress": "no separate export; existing agent provider processes reference context", "context": "up to three local document references and freshness warnings; no bodies", "records": "selection ownership and configuration backups; no transcript capture"},
    "hooks": {"version": 1, "files": "Git pre-commit launcher and local runtime", "process_control": "may reject a commit containing secrets", "egress": "none", "context": "none", "records": "installation ownership and backups"},
    "handoff_hooks": {"version": 1, "files": "native hook configuration and local runtime", "process_control": "local Python on prompt/stop events; fail open", "egress": "no separate export; existing agent provider processes injected context", "context": "handoff references and budget reminders", "records": "local budget signals; installation ownership and backups"},
    "ui_design_hook": {"version": 1, "files": "native hook configuration and local runtime", "process_control": "local Python before edits; fail open", "egress": "no separate export; existing agent provider processes injected context", "context": "DESIGN.md reminder", "records": "installation ownership and backups"},
    "skills": {"version": 1, "files": "portable skills and client adapters", "process_control": "agent may invoke skill procedures", "egress": "existing agent provider processes skill context; procedures may call services", "context": "skill instructions on discovery/invocation", "records": "procedure-dependent; ownership and backups"},
    "mcp": {"version": 1, "files": "selected MCP declarations", "process_control": "client launches selected server processes", "egress": "selected servers may access network and send tool data", "context": "server tools and responses", "records": "server-dependent; ownership and backups"},
    "guard": {"version": 1, "files": "guard policy, PreToolUse or pre_bash hook registration, and local runtime", "process_control": "local Python before every tool call; may block the call; fails closed", "egress": "none", "context": "the reason for a blocked call", "records": "decision log with rule and action only (no command text or paths); ownership and backups"},
}


def capability_effects(capabilities: dict[str, Any]) -> dict[str, Any]:
    return {name: dict(effect) for name, effect in CAPABILITY_EFFECTS.items() if capabilities.get(name)}


def review_capability_effects(prior: dict[str, Any], args: argparse.Namespace) -> None:
    capabilities = prior.get("capabilities", {})
    recorded = prior.get("effects", {})
    for name, effect in capability_effects(capabilities).items():
        explicit = bool(getattr(args, "with_" + name, False))
        if getattr(args, "without_" + name, False):
            continue
        legacy = name in {"hooks", "handoff_hooks", "ui_design_hook", "skills", "mcp"}
        if ("effects" in prior or not legacy) and recorded.get(name) != effect and not explicit:
            raise CliError(f"Capability {name} effects changed; review install --dry-run and explicitly select --with-{name.replace('_', '-')}")


def check_candidate_effects(checkout: Path, installation: dict[str, Any]) -> None:
    """Inspect declarations without executing release code during planning."""
    import ast
    source = checkout / "agentsmith.py"
    try:
        tree = ast.parse(source.read_text(encoding="utf-8"))
        assignments = [node for node in tree.body if isinstance(node, ast.Assign)
                       and any(isinstance(target, ast.Name) and target.id == "CAPABILITY_EFFECTS" for target in node.targets)]
        candidate = ast.literal_eval(assignments[0].value) if len(assignments) == 1 else None
    except (OSError, ValueError, SyntaxError) as exc:
        raise CliError("Cannot inspect candidate capability effects") from exc
    selected = capability_effects(installation["capabilities"])
    if candidate is None:
        # Releases predating disclosures have only the five original capabilities.
        if installation["capabilities"].get("memory_startup"):
            raise CliError("Candidate does not support reviewed startup recall")
        return
    if not isinstance(candidate, dict) or any(candidate.get(name) != effect for name, effect in selected.items()):
        raise CliError("Candidate capability effects expanded; review that release's install --dry-run and explicitly select its capabilities before updating")


def show_capability_effects(capabilities: dict[str, Any]) -> None:
    for name, effect in capability_effects(capabilities).items():
        say(f"Capability {name} (effects v{effect['version']}):")
        for kind in ("files", "process_control", "egress", "context", "records"):
            say(f"  {kind}: {effect[kind]}")


def record_installation_manifest(
    target: Path,
    agents: list[str],
    profiles: list[str],
    args: argparse.Namespace,
    recovery: dict[str, str],
    installed_skill_directories: list[Path],
) -> None:
    if args.dry_run:
        return
    manifest_root = home_dir() if args.global_mode else target
    state = load_state(manifest_root)
    prior_installation = state.get("installation", {})
    source = source_release_identity()
    if not source.get("commit") and isinstance(prior_installation, dict):
        prior_source = prior_installation.get("source")
        if isinstance(prior_source, dict):
            source = {
                "release": prior_source.get("release") if isinstance(prior_source.get("release"), str) else None,
                "commit": prior_source.get("commit") if isinstance(prior_source.get("commit"), str) else None,
            }
    requested_mcp = csv(args.with_mcp)
    available_mcp = json.loads((ROOT / "config" / "mcp.example.json").read_text(encoding="utf-8"))["mcpServers"]
    prior_capabilities = prior_installation.get("capabilities", {}) if isinstance(prior_installation, dict) else {}
    if not isinstance(prior_capabilities, dict):
        prior_capabilities = {}
    prior_mcp = prior_capabilities.get("mcp", [])
    if not isinstance(prior_mcp, list):
        prior_mcp = []
    mcp_names = list(dict.fromkeys(
        name for name in [*prior_mcp, *requested_mcp]
        if isinstance(name, str) and name in available_mcp
    ))
    safety = {} if args.assemble_only else {
        agent_id: args.safety
        for agent_id in agents
        if agent_id in {"claude", "codex"}
    }
    state["schema_version"] = 1
    managed_root = (home_dir() if args.global_mode else target).resolve()
    managed_root_name = "home" if args.global_mode else "target"
    managed_files_by_path: dict[str, dict[str, str]] = {}
    prior_managed_files = prior_installation.get("managed_files", []) if isinstance(prior_installation, dict) else []
    if isinstance(prior_managed_files, list):
        for item in prior_managed_files:
            if not isinstance(item, dict) or set(item) != {"root", "path", "sha256"}:
                continue
            relative = Path(item["path"]) if isinstance(item["path"], str) else Path()
            if (
                item["root"] == managed_root_name
                and len(relative.parts) >= 4
                and relative.parts[:2] in {(".agents", "skills"), (".claude", "skills")}
                and isinstance(item["sha256"], str)
                and re.fullmatch(r"[0-9a-f]{64}", item["sha256"])
            ):
                managed_files_by_path[item["path"]] = dict(item)
    for skill_directory in installed_skill_directories:
        try:
            relative_directory = skill_directory.relative_to(managed_root)
        except ValueError as exc:
            raise CliError(f"Installed skill directory is outside its managed root: {skill_directory}") from exc
        if (
            len(relative_directory.parts) != 3
            or relative_directory.parts[:2] not in {(".agents", "skills"), (".claude", "skills")}
        ):
            raise CliError(f"Installed skill directory is outside a managed skill surface: {skill_directory}")
        prefix = relative_directory.as_posix() + "/"
        managed_files_by_path = {
            path: item for path, item in managed_files_by_path.items() if not path.startswith(prefix)
        }
        if not skill_directory.is_dir():
            continue
        for path in sorted(skill_directory.rglob("*")):
            if path.is_file():
                relative_path = path.relative_to(managed_root).as_posix()
                managed_files_by_path[relative_path] = {
                    "root": managed_root_name,
                    "path": relative_path,
                    "sha256": file_sha256(path),
                }
    managed_files = [managed_files_by_path[path] for path in sorted(managed_files_by_path)]
    # Doctor hash-checks these, so an edited or replaced runtime is reported, not just a missing one.
    runtime_files = [
        {"path": relative, "sha256": file_sha256(managed_root / relative)}
        for relative in (*all_runtime_files(), AUTONOMOUS_PAYLOADS[0])
        if (managed_root / relative).is_file() and not (managed_root / relative).is_symlink()
    ]
    state["installation"] = {
        "installed_version": VERSION,
        "source": source,
        "scope": "global" if args.global_mode else "project",
        "agents": agents,
        "profiles": profiles,
        "include_core": not args.profile_only,
        "tier": getattr(args, "tier", None) or recovery.get("tier") or DEFAULT_RULE_TIER,
        "assemble_only": bool(args.assemble_only),
        "runtime": {
            "mode": "central-standalone" if getattr(sys, "frozen", False) else "project-python",
            "path": Path(sys.executable).name if getattr(sys, "frozen", False) else ".agentsmith/agentsmith.py",
        },
        "safety": safety,
        "operator": {
            "name": args.operator_name or recovery.get("operator_name") or "the project lead",
            "role": args.operator_role or recovery.get("operator_role") or "owner / decision-maker",
            "bio": args.operator_bio or recovery.get("operator_bio") or (
                "They decide direction and accept the risk; you are the technical co-pilot — proactive, "
                "evidence-driven, and honest about trade-offs."
            ),
        },
        "tracker": {
            "name": args.tracker or recovery.get("tracker") or "your project's tracker (or a KNOWN-ISSUES.md at the repo root)",
            "writes": args.tracker_writes or recovery.get("tracker_writes") or "ask",
        },
        "capabilities": {
            "handoff_hooks": bool(args.with_handoff_hooks or prior_capabilities.get("handoff_hooks"))
            and not getattr(args, "without_handoff_hooks", False),
            "hooks": bool(args.with_hooks or prior_capabilities.get("hooks")),
            "mcp": mcp_names,
            "skills": bool(args.with_skills or prior_capabilities.get("skills")),
            "ui_design_hook": bool(args.with_ui_design_hook or prior_capabilities.get("ui_design_hook"))
            and not getattr(args, "without_ui_design_hook", False),
        },
        "managed_files": managed_files,
        "runtime_files": runtime_files,
        # The installed runtime ships no core/ folder; doctor checks a profile-only layer against this.
        "core_sections": core_section_names(),
    }
    if args.with_memory_startup or getattr(args, "without_memory_startup", False) or "memory_startup" in prior_capabilities:
        state["installation"]["capabilities"]["memory_startup"] = bool(args.with_memory_startup and not args.without_memory_startup)
    if getattr(args, "with_guard", False) or getattr(args, "without_guard", False) or "guard" in prior_capabilities:
        state["installation"]["capabilities"]["guard"] = bool(
            (getattr(args, "with_guard", False) or prior_capabilities.get("guard")) and not getattr(args, "without_guard", False)
        )
    state["installation"]["effects"] = capability_effects(state["installation"]["capabilities"])
    # Present only while a pack is installed, so a release without pack support refuses to update it.
    pack_records = getattr(args, "pack_records", None)
    if pack_records is None and isinstance(prior_installation, dict):
        pack_records = prior_installation.get("packs")
    if pack_records:
        state["installation"]["packs"] = pack_records
    path = state_path(manifest_root)
    rendered = json.dumps(state, indent=2, ensure_ascii=False) + "\n"
    if not path.exists() or path.read_text(encoding="utf-8") != rendered:
        atomic_write(path, rendered)


def reconcile_text_block(path: Path, block: str, *, dry_run: bool) -> None:
    if dry_run:
        say(f"DRY RUN — would reconcile {path}")
        return
    old = path.read_text(encoding="utf-8") if path.exists() else ""
    pattern = re.compile(rf"(?ms)^\s*{re.escape(TEXT_BEGIN)}\n.*?^{re.escape(TEXT_END)}\s*\n?")
    foreign = pattern.sub("", old).rstrip()
    rendered = (foreign + "\n\n" if foreign else "") + block.rstrip() + "\n"
    if old == rendered:
        ok(f"managed config already current in {path}")
        return
    if old:
        backup(path)
    atomic_write(path, rendered)
    ok(f"reconciled {path}")


def mcp_source(names: Iterable[str]) -> dict[str, Any]:
    source = json.loads((ROOT / "config" / "mcp.example.json").read_text(encoding="utf-8"))["mcpServers"]
    selected: dict[str, Any] = {}
    for name in names:
        if name not in source:
            warn(f"unknown MCP server '{name}' skipped")
            continue
        selected[name] = {k: v for k, v in source[name].items() if k != "_use"}
    return selected


EXACT_PACKAGE_SPEC = re.compile(
    r"^(?:@[A-Za-z0-9._-]+/[A-Za-z0-9._-]+|[A-Za-z0-9._-]+)@"
    r"(?P<version>(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)"
    r"(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?)$"
)


def executable_package_spec(configuration: Any) -> str | None:
    """Return an npx package operand from structured configuration without running it."""
    if not isinstance(configuration, dict):
        return None
    command = configuration.get("command")
    args = configuration.get("args")
    if not isinstance(command, str) or not isinstance(args, list):
        return None
    executable = Path(command).name.casefold().removesuffix(".cmd").removesuffix(".exe")
    if executable != "npx":
        return None
    for value in args:
        if isinstance(value, str) and value and not value.startswith("-"):
            return value
    return None


def executable_package_version(configuration: Any) -> str:
    package = executable_package_spec(configuration)
    match = EXACT_PACKAGE_SPEC.fullmatch(package or "")
    return match.group("version") if match else ""


def integration_issue(issues: list[dict[str, str]], index: int, code: str, message: str) -> None:
    issues.append({"integration": f"integration-{index}", "code": code, "message": message})


def integration_flag(configuration: dict[str, Any], argument: str, environment: str) -> bool:
    args = configuration.get("args") if isinstance(configuration.get("args"), list) else []
    env = configuration.get("env") if isinstance(configuration.get("env"), dict) else {}
    value = env.get(environment)
    return any(
        isinstance(item, str) and (item == argument or item.startswith(argument + "="))
        for item in args
    ) or (isinstance(value, str) and value.casefold() in {"1", "true", "yes"})


def validate_integration_checkpoint(document: Any) -> dict[str, Any]:
    """Validate declared checkpoint facts without installing or launching an integration."""
    issues: list[dict[str, str]] = []
    limit = "Static declarations only; no authority, side effects, invocation, response minimization, or cleanup was inferred."
    if not isinstance(document, dict) or document.get("schema_version") != 1:
        return {
            "schema_version": 1,
            "complete": False,
            "integrations_checked": 0,
            "issues": [{
                "integration": "document",
                "code": "unsupported-checkpoint-schema",
                "message": "checkpoint must be a schema_version 1 object",
            }],
            "limits": limit,
        }
    integrations = document.get("integrations")
    if not isinstance(integrations, list) or not integrations:
        integrations = []
        issues.append({
            "integration": "document",
            "code": "integrations-missing",
            "message": "checkpoint must contain at least one integration",
        })

    for index, integration in enumerate(integrations, 1):
        if not isinstance(integration, dict):
            integration_issue(issues, index, "integration-malformed", "integration entry must be an object")
            continue
        configuration = integration.get("configuration")
        configuration = configuration if isinstance(configuration, dict) else {}
        args = configuration.get("args") if isinstance(configuration.get("args"), list) else []
        env = configuration.get("env") if isinstance(configuration.get("env"), dict) else {}
        diagnostics = configuration.get("diagnostics")
        diagnostics = diagnostics if isinstance(diagnostics, dict) else {}

        package = executable_package_spec(configuration)
        pinned_version = executable_package_version(configuration)
        if package is not None and not pinned_version:
            integration_issue(
                issues, index, "executable-package-unpinned",
                "pin the executable package to an exact semantic version in durable configuration",
            )
        package_record = integration.get("package")
        discovered = package_record.get("discovered_version") if isinstance(package_record, dict) else None
        if pinned_version and (not isinstance(discovered, str) or not discovered):
            integration_issue(
                issues, index, "package-discovery-unrecorded",
                "record the discovered upstream version separately from the durable package pin",
            )
        elif pinned_version and discovered != pinned_version:
            integration_issue(
                issues, index, "package-pin-differs-from-discovery",
                "the durable package pin must match the recorded discovered version",
            )

        consumers = integration.get("consumers")
        if not isinstance(consumers, list) or not consumers or any(
            not isinstance(item, dict)
            or not isinstance(item.get("name"), str) or not item["name"].strip()
            or not isinstance(item.get("credential_class"), str) or not item["credential_class"].strip()
            for item in consumers
        ):
            integration_issue(
                issues, index, "consumers-or-credentials-missing",
                "enumerate every named consumer and its credential class",
            )
        for field in ("capabilities", "authentication_mode", "data_scope", "owner"):
            value = integration.get(field)
            if value is None or value == "" or value == []:
                integration_issue(issues, index, f"{field.replace('_', '-')}-missing", f"record {field.replace('_', ' ')}")
        authority = integration.get("authority")
        authority = authority if isinstance(authority, dict) else {}
        if any(not authority.get(field) for field in ("read", "write", "credential_privilege")):
            integration_issue(
                issues, index, "authority-declaration-incomplete",
                "record read authority, write authority, and credential privilege separately",
            )

        native_cli = integration.get("native_cli")
        native_cli = native_cli if isinstance(native_cli, dict) else {}
        if native_cli.get("available") is True and native_cli.get("adequate") is True and integration.get("mcp_install_planned") is True:
            integration_issue(
                issues, index, "native-cli-already-adequate",
                "use the adequate native CLI instead of adding another MCP installation",
            )

        name = integration.get("name")
        playwright = (
            isinstance(name, str) and "playwright" in name.casefold()
        ) or any(isinstance(value, str) and "playwright" in value.casefold() for value in args)
        resources = integration.get("resources")
        resources = resources if isinstance(resources, dict) else {}
        profile = resources.get("profile")
        profile = profile if isinstance(profile, dict) else {}
        browser_cache = resources.get("browser_cache")
        browser_cache = browser_cache if isinstance(browser_cache, dict) else {}
        profile_configured = integration_flag(configuration, "--isolated", "PLAYWRIGHT_MCP_ISOLATED")
        if not profile_configured:
            profile_configured = any(
                isinstance(value, str) and (value == "--user-data-dir" or value.startswith("--user-data-dir="))
                for value in args
            )
        cache_path = env.get("PLAYWRIGHT_BROWSERS_PATH")
        shared_cache_preserved = (
            browser_cache.get("mode") == "shared"
            and (
                env.get("PLAYWRIGHT_SKIP_BROWSER_GC") == "1"
                or browser_cache.get("preservation") in {"trusted-snapshot", "skip-browser-gc"}
            )
        )
        if playwright and (profile.get("mode") != "isolated" or not profile_configured):
            integration_issue(
                issues, index, "playwright-profile-not-isolated",
                "configure an isolated Playwright profile before launch",
            )
        if playwright and not (
            browser_cache.get("mode") == "isolated" and isinstance(cache_path, str) and bool(cache_path.strip())
        ) and not shared_cache_preserved:
            integration_issue(
                issues, index, "playwright-cache-unprotected",
                "configure an isolated browser cache or declare shared-cache preservation",
            )

        no_sandbox = integration_flag(configuration, "--no-sandbox", "PLAYWRIGHT_MCP_NO_SANDBOX")
        sandbox = integration.get("sandbox_exception")
        sandbox = sandbox if isinstance(sandbox, dict) else {}
        if no_sandbox:
            reason = sandbox.get("runtime_reason")
            if sandbox.get("enabled") is not True or not isinstance(reason, str) or not reason.strip():
                integration_issue(
                    issues, index, "sandbox-exception-unjustified",
                    "--no-sandbox requires an explicit runtime reason",
                )
            compensated = (
                sandbox.get("compensating_isolation") is True
                and profile.get("mode") == "isolated"
                and browser_cache.get("mode") == "isolated"
            )
            if not compensated:
                integration_issue(
                    issues, index, "sandbox-exception-uncompensated",
                    "--no-sandbox requires compensating isolated profile and browser cache",
                )

        if diagnostics.get("emit_full_argv") is not False:
            integration_issue(
                issues, index, "full-argv-output-forbidden",
                "diagnostics must suppress complete process argument vectors",
            )
        if diagnostics.get("emit_full_environment") is not False:
            integration_issue(
                issues, index, "full-environment-output-forbidden",
                "diagnostics must suppress complete environment blocks",
            )

        validation = integration.get("validation")
        validation = validation if isinstance(validation, dict) else {}
        if not isinstance(validation.get("client_auto_start_observed"), bool):
            integration_issue(
                issues, index, "auto-start-state-unrecorded",
                "record client auto-start separately from capability listing and invocation",
            )
        for field, code, message in (
            ("configured", "configuration-not-confirmed", "record configured state explicitly"),
            ("authenticated", "authentication-not-confirmed", "record authenticated state explicitly"),
            ("read_tested", "read-not-tested", "a real read remains untested"),
            ("capability_listing_completed", "capabilities-not-listed", "capability listing remains incomplete"),
            ("harmless_tool_invocation_observed", "harmless-call-not-observed", "observe the declared harmless tool invocation"),
            ("tool_schema_inspected", "tool-schema-not-inspected", "inspect the tool schema before invocation"),
        ):
            if validation.get(field) is not True:
                integration_issue(issues, index, code, message)
        harmless_call = validation.get("declared_harmless_call")
        if not isinstance(harmless_call, str) or not harmless_call.strip():
            integration_issue(issues, index, "harmless-call-undeclared", "name the harmless validation call before invoking it")
        bounded_side_effects = validation.get("bounded_side_effects")
        if not isinstance(bounded_side_effects, list):
            integration_issue(
                issues, index, "bounded-side-effects-undeclared",
                "declare the harmless call's bounded side effects before invocation",
            )
        if validation.get("least_privilege_accepted") is not True:
            integration_issue(
                issues, index, "least-privilege-unaccepted",
                "successful access remains incomplete until least privilege or excess privilege is explicitly accepted",
            )
        if validation.get("response_status") == 403 and validation.get("scope_widening_recommended") is True:
            integration_issue(
                issues, index, "scope-widening-after-403",
                "a 403 does not justify broader credential scopes; resolve service or plan capability separately",
            )
        minimum = validation.get("minimum_response_fields")
        received = validation.get("received_response_fields")
        retained = validation.get("retained_response_fields")
        if not all(isinstance(value, list) and all(isinstance(item, str) for item in value) for value in (minimum, received, retained)):
            integration_issue(
                issues, index, "response-field-declaration-incomplete",
                "record minimum, received, and retained response field names",
            )
        else:
            minimum_set, received_set, retained_set = set(minimum), set(received), set(retained)
            if not minimum_set <= received_set or not minimum_set <= retained_set:
                integration_issue(
                    issues, index, "minimum-response-fields-missing",
                    "received and retained evidence must contain the declared minimum fields",
                )
            if not retained_set <= minimum_set:
                integration_issue(
                    issues, index, "response-fields-over-retained",
                    "suppress response fields beyond the declared minimum from retained evidence",
                )

        protected = resources.get("protected_artifacts")
        protected = protected if isinstance(protected, list) else []
        for artifact in protected:
            if isinstance(artifact, dict) and artifact.get("before_sha256") != artifact.get("after_sha256"):
                integration_issue(
                    issues, index, "protected-artifact-mutated",
                    "a protected artifact changed during the validation window",
                )
                break
        shared_store = resources.get("shared_store")
        shared_store = shared_store if isinstance(shared_store, dict) else {}
        if not isinstance(shared_store.get("observation_window"), str) or not shared_store["observation_window"].strip():
            integration_issue(
                issues, index, "shared-store-window-missing",
                "define the shared-store observation window before validation",
            )
        drift = shared_store.get("observed_drift")
        if isinstance(drift, list) and drift and shared_store.get("causality") == "ambiguous":
            integration_issue(
                issues, index, "ambiguous-shared-store-causality",
                "stop: shared-store drift has ambiguous causality while other writers may be active",
            )

        operation = integration.get("operation")
        operation = operation if isinstance(operation, dict) else {}
        if operation.get("can_reprime") is True and operation.get("write_capable") is not True:
            integration_issue(
                issues, index, "write-capable-operation-misclassified",
                "automatic re-priming makes this operation potentially write-capable",
            )

        lifecycle = integration.get("lifecycle")
        lifecycle = lifecycle if isinstance(lifecycle, dict) else {}
        expected_children = lifecycle.get("expected_children")
        if not isinstance(expected_children, list) or not expected_children:
            integration_issue(
                issues, index, "expected-child-identities-missing",
                "record expected child-process identities before launch",
            )
        launched = {pid for pid in lifecycle.get("launched_pids", []) if isinstance(pid, int)}
        alive = {pid for pid in lifecycle.get("alive_pids_after_cleanup", []) if isinstance(pid, int)}
        if integration.get("kind") == "mcp" and configuration.get("command") and not launched:
            integration_issue(
                issues, index, "launched-pids-missing",
                "record exact server and browser PIDs launched by validation",
            )
        if launched & alive:
            integration_issue(
                issues, index, "launched-process-survived",
                "cleanup is incomplete because an exact PID launched by validation is still alive",
            )

    return {
        "schema_version": 1,
        "complete": not issues,
        "integrations_checked": len(integrations),
        "issues": issues,
        "limits": limit,
    }


def cmd_validate_integration(args: argparse.Namespace) -> int:
    path = Path(args.checkpoint).expanduser().resolve()
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise CliError(f"Cannot read integration checkpoint {path}: {exc.strerror or 'read failed'}") from exc
    except json.JSONDecodeError as exc:
        raise CliError(
            f"Integration checkpoint is not valid JSON at line {exc.lineno}, column {exc.colno}"
        ) from exc
    report = validate_integration_checkpoint(document)
    if args.debug:
        print(
            f"debug: schema={report['schema_version']} integrations={report['integrations_checked']} "
            "configuration-values=withheld"
        )
    for issue in report["issues"]:
        print(f"FAIL {issue['integration']} {issue['code']}: {issue['message']}")
    print(report["limits"])
    if report["complete"]:
        ok(f"integration checkpoint complete for {report['integrations_checked']} integration(s)")
        return 0
    warn(f"integration checkpoint incomplete ({len(report['issues'])} issue(s))")
    return 1


def cmd_graph(args: argparse.Namespace) -> int:
    """Validate, inspect, or explicitly start a committed local work graph."""
    import work_graph

    if getattr(sys, "frozen", False) and args.graph_command in {"start", "resume", "integrate"}:
        raise CliError(f"graph {args.graph_command} starts AgentSmith's own Python files, which the standalone build "
                       "cannot do. Run it from a checkout of AgentSmith: python3 agentsmith.py graph")
    try:
        contract = work_graph.load_contract(args.target or os.getcwd(), args.graph)
        if args.graph_command == "validate":
            report = work_graph.validation_report(contract)
        elif args.graph_command == "status":
            report = work_graph.status(contract)
        elif args.graph_command == "start":
            report = work_graph.start_graph(contract)
        elif args.graph_command == "stop":
            report = work_graph.stop_graph(contract)
        elif args.graph_command == "resume":
            report = work_graph.resume_graph(contract)
        elif args.graph_command == "integrate":
            report = work_graph.integrate_graph(contract)
        else:
            report = work_graph.cleanup_graph(contract, preview=args.preview)
    except work_graph.GraphError as exc:
        raise CliError(str(exc)) from exc
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
    elif args.graph_command == "validate":
        ok(f"work graph {report['graph_id']} is valid at {report['contract_commit']}")
        say(f"{report['node_count']} nodes; maximum {report['max_parallel']} parallel runs")
    elif args.graph_command == "integrate":
        ok(f"local candidate {report['candidate_branch']} verified at {report['candidate_commit']}")
        say("push, PR, merge, release, and deployment still require separate operator authority")
    elif args.graph_command == "cleanup":
        say(f"work graph {report['graph_id']}: cleanup {'preview' if args.preview else 'applied'}")
        for artifact in report["artifacts"]:
            say(f"  {artifact['disposition']}: {artifact['kind']} {artifact['path']}")
    else:
        say(f"work graph {report['graph_id']}: {report['status']}")
        for node in report["nodes"]:
            tier = f" (risk tier {node['risk_tier']})" if node.get("risk_tier") else ""
            say(f"  {node['run_id']}: {node['status']}{tier} — {node['reason']}")
        say(f"next: {report['next_action']['command']}")
    return 2 if args.graph_command in {"start", "resume"} and report["status"] != "completed" else 0


def toml_value(value: Any) -> str:
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, list):
        return "[" + ", ".join(toml_value(item) for item in value) + "]"
    if isinstance(value, bool):
        return str(value).lower()
    raise TypeError(type(value).__name__)


def reconcile_codex_toml(
    path: Path, safety: str | None, mcp: dict[str, Any], *, dry_run: bool, state_root: Path | None = None
) -> None:
    old = path.read_text(encoding="utf-8") if path.exists() else ""
    managed_pattern = re.compile(rf"(?ms)^\s*{re.escape(TEXT_BEGIN)}\n.*?^{re.escape(TEXT_END)}\s*\n?")
    old_match = managed_pattern.search(old)
    old_block = old_match.group(0) if old_match else ""
    foreign = managed_pattern.sub("", old).lstrip("\n")
    available = json.loads((ROOT / "config" / "mcp.example.json").read_text(encoding="utf-8"))["mcpServers"]
    prior_names = set(re.findall(r"(?m)^\[mcp_servers\.([A-Za-z0-9_-]+)\]\s*$", old_block))
    manual_names = set(re.findall(r"(?m)^\[mcp_servers\.([A-Za-z0-9_-]+)(?:\.[^]]+)?\]\s*$", foreign))
    selected = dict(mcp)
    for name in prior_names:
        if name in available and name not in selected:
            selected[name] = {key: value for key, value in available[name].items() if key != "_use"}
    for name in sorted(manual_names & set(selected)):
        warn(f"manual MCP server '{name}' wins; managed duplicate skipped")
        selected.pop(name)
    lines = [TEXT_BEGIN]
    if safety:
        lines.extend(f'{key} = "{value}"' for key, value in NATIVE_SAFETY[safety]["codex"].items())
    for name, entry in sorted(selected.items()):
        lines.extend(("", f"[mcp_servers.{name}]"))
        for key, value in entry.items():
            if key != "env":
                lines.append(f"{key} = {toml_value(value)}")
        if entry.get("env"):
            lines.extend(("", f"[mcp_servers.{name}.env]"))
            for key, value in entry["env"].items():
                lines.append(f"{key} = {toml_value(value)}")
    lines.append(TEXT_END)
    block = "\n".join(lines) + "\n"
    first_table = re.search(r"(?m)^\s*\[", foreign)
    if first_table:
        prefix, tables = foreign[:first_table.start()], foreign[first_table.start():]
        rendered = prefix.rstrip("\n") + ("\n" if prefix.strip() else "") + block + tables.lstrip("\n")
    else:
        rendered = foreign.rstrip("\n") + ("\n" if foreign.strip() else "") + block
    if old == rendered:
        ok(f"managed Codex TOML already current in {path}")
        return
    if dry_run:
        say(f"DRY RUN — would reconcile {path}")
        return
    import tomllib
    try:
        tomllib.loads(rendered)
    except Exception as exc:
        raise CliError(f"Refusing to write invalid generated TOML {path}: {exc}") from exc
    if state_root is not None:
        note_created(path, state_root, dry_run=False)
    if old:
        backup(path)
    atomic_write(path, rendered)
    ok(f"reconciled {path}")
    if not dry_run:
        with path.open("rb") as handle:
            tomllib.load(handle)


def install_skills(target: Path, agents: list[str], *, force: bool, dry_run: bool) -> list[Path]:
    target = target.resolve()
    # Validate every root before the first skill write. In particular, never let
    # a client adapter symlink redirect a managed copy outside the install root.
    canonical = safe_update_path(target, ".agents/skills")
    adapter = safe_update_path(target, ".claude/skills") if "claude" in agents else None
    installed_directories: list[Path] = []
    stored = load_state(target).get("installation")
    installation = stored if isinstance(stored, dict) else {}
    inventory = installation.get("managed_files", [])
    inventory = inventory if isinstance(inventory, list) else []
    expected_root = "home" if installation.get("scope") == "global" else "target"

    def recorded_skill(name: str) -> dict[str, str]:
        prefix = f".agents/skills/{name}/"
        return {
            item["path"][len(prefix):]: item["sha256"]
            for item in inventory
            if isinstance(item, dict)
            and item.get("root") == expected_root
            and isinstance(item.get("path"), str)
            and item["path"].startswith(prefix)
            and isinstance(item.get("sha256"), str)
        }

    def replace_directory(source: Path, destination: Path) -> None:
        guard_write(destination.parent)
        if destination.is_symlink():
            destination.unlink()
        elif destination.is_dir():
            shutil.rmtree(destination)
        elif destination.exists():
            destination.unlink()
        shutil.copytree(source, destination)

    sources = [
        source for source in sorted((BUNDLED_ROOT / "skills").iterdir())
        if source.is_dir() and (source / "SKILL.md").exists()
    ]
    owned_names: set[str] = set()
    if dry_run:
        say(f"DRY RUN — would reconcile canonical skills in {canonical}")
    else:
        contained_mkdir(canonical)
        for source in sources:
            destination = canonical / source.name
            recorded = recorded_skill(source.name)
            owned = bool(recorded)
            if destination.is_dir() and owned:
                current = {
                    path.relative_to(destination).as_posix(): file_sha256(path)
                    for path in inventory_files(target, destination)
                }
                if current == recorded:
                    replace_directory(source, destination)
                    installed_directories.append(destination)
                else:
                    warn(f"customized canonical skill preserved: {destination}")
            elif destination.exists() and not force:
                warn(f"foreign canonical skill collision preserved: {destination}")
                continue
            else:
                replace_directory(source, destination)
                installed_directories.append(destination)
                owned = True
            if owned:
                owned_names.add(source.name)
        ok(f"canonical skills reconciled in {canonical}")

    if "claude" in agents:
        if adapter is None:
            raise CliError("Claude skill adapter root was not resolved")
        if dry_run:
            say(f"DRY RUN — would regenerate owned Claude skill adapters in {adapter}")
        else:
            contained_mkdir(adapter)
            for name in sorted(owned_names):
                source = canonical / name
                if not source.is_dir():
                    continue
                destination = adapter / name
                if directory_snapshot(destination, target) != directory_snapshot(source):
                    replace_directory(source, destination)
                installed_directories.append(destination)
            ok(f"owned Claude skill adapters regenerated in {adapter}")
    return installed_directories


def install_adapters(target: Path, agents: list[str], *, dry_run: bool) -> None:
    if "gemini-cli" in agents:
        gemini_path = target / ".gemini" / "settings.json"
        existing_gemini: dict[str, Any] = {}
        if gemini_path.exists():
            try:
                existing_gemini = json.loads(gemini_path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                pass
        existing_names = existing_gemini.get("context", {}).get("fileName", [])
        if isinstance(existing_names, str):
            existing_names = [existing_names]
        def gemini(data: dict[str, Any]) -> None:
            context = data.setdefault("context", {})
            current = context.get("fileName", [])
            if isinstance(current, str):
                current = [current]
            context["fileName"] = list(dict.fromkeys([*current, "AGENTS.md"]))
        merge_json(gemini_path, gemini, dry_run=dry_run, state_root=target)
        prior_owned = load_state(target).get("gemini_context_added", False)
        record_state(target, "gemini_context_added", prior_owned or "AGENTS.md" not in existing_names, dry_run=dry_run)
    if "aider" in agents:
        path = target / ".aider.conf.yml"
        existing = path.read_text(encoding="utf-8") if path.exists() else ""
        if re.search(r"(?m)^\s*-\s*AGENTS\.md\s*(?:#.*)?$", existing):
            pass
        elif re.search(r"(?m)^read\s*:\s*$", existing):
            rendered = re.sub(r"(?m)^(read\s*:\s*)$", r"\1\n  - AGENTS.md # agentsmith-managed", existing, count=1)
            if not dry_run:
                backup(path); atomic_write(path, rendered)
        else:
            reconcile_text_block(path, f"{TEXT_BEGIN}\nread:\n  - AGENTS.md\n{TEXT_END}", dry_run=dry_run)
    if "continue" in agents:
        block = textwrap.dedent(f"""\
            {TEXT_BEGIN}
            ---
            name: Agentsmith canonical project instructions
            alwaysApply: true
            ---
            Read and follow the repository-root `AGENTS.md`. It is the canonical managed instruction file;
            nearer user instructions retain precedence. Do not maintain a second copy of its contents here.
            {TEXT_END}
            """)
        reconcile_text_block(target / ".continue" / "rules" / "agentsmith.md", block, dry_run=dry_run)
    if "goose" in agents:
        reconcile_text_block(
            target / ".goosehints",
            f"{TEXT_BEGIN}\nRead and follow the repository-root AGENTS.md as this project's canonical instructions.\n{TEXT_END}",
            dry_run=dry_run,
        )


def copy_runtime(target: Path, *, dry_run: bool) -> Path:
    if getattr(sys, "frozen", False):
        runtime = Path(sys.executable).resolve()
        if dry_run:
            say(f"DRY RUN — would use installed standalone runtime {runtime}")
        return runtime
    # Validate the complete bundled dependency before the first runtime write.
    demo_source = demo_template_path()
    destination = target / ".agentsmith" / "agentsmith.py"
    if not dry_run:
        # contained_copy replaces a linked destination instead of writing through it.
        contained_copy(ROOT / "agentsmith.py", destination)
        config_destination = destination.parent / "config"
        for source in (REGISTRY_PATH, PROFILE_CATALOG_PATH, WIZARD_LOCALES_PATH):
            contained_copy(source, config_destination / source.name)
        for helper_name in ("native_launcher.py", "evaluate.py", "work_graph.py",
                            "windows_verifier_sandbox.py", "project_memory.py", "config_audit.py",
                            "ci_watch.py", "cross_check.py", "factory.py", "risk_map.py", "lenses.py", "inbox.py",
                            "guard.py", "guard_core.py", "guard_install.py",
                            "artifact_audit.py", "office_checks.py", "eval_stats.py",
                            "eval_scenarios.py", "checks.py", "packs.py", "eval_skills.py",
                            "plugin_export.py", "assistant_targets.py"):
            helper_source = ROOT / helper_name
            if helper_source.exists():
                contained_copy(helper_source, destination.parent / helper_name)
        for relative, source in runtime_data_sources().items():
            if not same_path(source, target / relative):  # a runtime copy reinstalling its own project
                contained_copy(source, target / relative)
        demo_destination = destination.parent / "templates" / "first-loop"
        for relative in DEMO_TEMPLATE_FILES:
            source = demo_source / relative
            if not source.is_file() or source.is_symlink():
                raise CliError(f"Bundled first-loop template file is missing or unsafe: {source}")
            contained_copy(source, demo_destination / relative)
        posix_launcher = destination.parent / "agentsmith"
        windows_launcher = destination.parent / "agentsmith.cmd"
        atomic_write(posix_launcher, textwrap.dedent("""\
            #!/bin/sh
            set -eu
            DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
            if command -v python3 >/dev/null 2>&1; then exec python3 "$DIR/agentsmith.py" "$@"; fi
            if command -v python >/dev/null 2>&1; then exec python "$DIR/agentsmith.py" "$@"; fi
            echo "Agentsmith requires Python 3.11+ (tried python3 and python)." >&2
            exit 127
            """))
        posix_launcher.chmod(posix_launcher.stat().st_mode | 0o111)
        atomic_write(windows_launcher, textwrap.dedent("""\
            @echo off
            where python3 >nul 2>nul && goto python3
            where python >nul 2>nul && goto python
            where py >nul 2>nul && goto py
            echo Agentsmith requires Python 3.11+ ^(tried python3, python, and py -3^). 1>&2
            exit /b 127
            :python3
            python3 "%~dp0agentsmith.py" %*
            exit /b %errorlevel%
            :python
            python "%~dp0agentsmith.py" %*
            exit /b %errorlevel%
            :py
            py -3 "%~dp0agentsmith.py" %*
            exit /b %errorlevel%
            """))
    return destination


def claude_settings_root(target: Path, global_mode: bool) -> Path:
    """Where Claude's managed default mode lives: user settings for --global, else the project's.

    A project install must not change the mode of every other project, so it writes the shared
    project file <target>/.claude/settings.json that Claude Code documents for team settings."""
    return home_dir() if global_mode else target


def claude_permission_mode(path: Path) -> tuple[dict[str, Any], Any]:
    """Return Claude settings and their permissions.defaultMode (None when absent or null)."""
    if not path.exists():
        return {}, None
    try:
        data = json.loads(path.read_text(encoding="utf-8") or "{}")
    except json.JSONDecodeError as exc:
        raise CliError(f"Refusing to modify invalid JSON {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise CliError(f"Refusing to replace non-object Claude settings in {path}")
    permissions = data.get("permissions", {})
    return data, permissions.get("defaultMode") if isinstance(permissions, dict) else None


def write_claude_permission_mode(path: Path, state_root: Path, mode: str, *, dry_run: bool) -> None:
    """Set Claude's default mode and record what it replaced, so uninstall can put it back."""
    data, current = claude_permission_mode(path)
    record = load_state(state_root).get(CLAUDE_MODE_RECORD)
    if isinstance(record, dict) and record.get("value") == current:
        prior, created = record.get("prior"), bool(record.get("created"))
        shape = {key: record[key] for key in ("prior_present", "permissions_present") if key in record}
    else:
        prior, created = current, not path.exists()
        permissions = data.get("permissions")
        # A missing key and an explicit null are different settings; uninstall restores either.
        shape = {"prior_present": isinstance(permissions, dict) and "defaultMode" in permissions,
                 "permissions_present": "permissions" in data}

    def claude_settings(data: dict[str, Any]) -> None:
        permissions = data.setdefault("permissions", {})
        if not isinstance(permissions, dict):
            raise CliError("Refusing to replace non-object Claude permissions configuration")
        permissions["defaultMode"] = mode

    merge_json(path, claude_settings, dry_run=dry_run, state_root=state_root)
    record_state(state_root, CLAUDE_MODE_RECORD, {"value": mode, "prior": prior, "created": created, **shape},
                 dry_run=dry_run)


def remove_claude_permission_mode(path: Path, state_root: Path, *, dry_run: bool) -> None:
    """Undo only the default mode the install record says AgentSmith wrote, and only if unchanged."""
    state = load_state(state_root)
    record = state.get(CLAUDE_MODE_RECORD)
    legacy = state.get("native_safety", {}).get("claude") if isinstance(state.get("native_safety"), dict) else None
    if isinstance(record, dict) and isinstance(record.get("value"), str):
        written, prior, created = record["value"], record.get("prior"), bool(record.get("created"))
        prior_present = bool(record.get("prior_present", prior is not None))
        permissions_present = bool(record.get("permissions_present", prior_present))
    elif legacy in SAFETY_MODES:
        # Releases before 0.5.0 recorded only the mode, not what it replaced or whether the file existed.
        written, prior, created = NATIVE_SAFETY[legacy]["claude"]["defaultMode"], None, False
        prior_present = permissions_present = False
    else:
        return
    if path.is_file():
        data, current = claude_permission_mode(path)
        if current != written:
            warn(f"Claude's default mode in {path} changed since install ({current!r}); preserved")
        elif prior != written or not prior_present:
            permissions = data["permissions"]
            if prior_present:
                permissions["defaultMode"] = prior
            else:
                permissions.pop("defaultMode", None)
                if not permissions and not permissions_present:
                    data.pop("permissions", None)
            if dry_run:
                say(f"DRY RUN — would restore Claude's default mode in {path}")
                return
            backup(path)
            if data or not created:
                atomic_write(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")
            else:
                path.unlink()
    if not dry_run and CLAUDE_MODE_RECORD in state:
        state.pop(CLAUDE_MODE_RECORD)
        atomic_write(state_path(state_root), json.dumps(state, indent=2, ensure_ascii=False) + "\n")


def install_native_config(target: Path, agents: list[str], args: argparse.Namespace) -> None:
    selected_mcp = mcp_source(csv(args.with_mcp))
    prior_safety = getattr(args, "prior_managed_safety", {})
    claude_root = claude_settings_root(target, args.global_mode)
    for agent_id in agents:
        prior = prior_safety.get(agent_id)
        if prior in {"trusted", "container"} and args.safety == "cautious":
            destination = (
                claude_root / ".claude" / "settings.json"
                if agent_id == "claude"
                else codex_home() / "config.toml"
            )
            if args.dry_run:
                say(
                    f"DRY RUN — would migrate AgentSmith-managed {agent_id} safety "
                    f"from {prior} to cautious in {destination}"
                )
            else:
                warn(
                    f"WARNING: migrating AgentSmith-managed {agent_id} safety from {prior} to "
                    f"cautious; the existing config will be backed up: {destination}"
                )
    if "claude" in agents and not args.assemble_only:
        write_claude_permission_mode(
            claude_root / ".claude" / "settings.json", claude_root,
            NATIVE_SAFETY[args.safety]["claude"]["defaultMode"], dry_run=args.dry_run,
        )
    if "codex" in agents and not args.assemble_only:
        if args.safety == "container" and not detect_container():
            warn("WARNING: --safety container turns off the Codex sandbox, but no container was detected; "
                 "on this machine Codex would run commands without a sandbox")
        reconcile_codex_toml(codex_home() / "config.toml", args.safety, {}, dry_run=args.dry_run, state_root=home_dir())
    if not args.assemble_only:
        install_default_statuslines(agents, target, args.global_mode, dry_run=args.dry_run)
    if not args.assemble_only and not args.dry_run:
        # Record each mode beside the settings it governs: Codex's config is always user-level,
        # Claude's is project-level for a project install.
        roots = [(home_dir(), {"codex"} | ({"claude"} if args.global_mode else set()))]
        if not args.global_mode and "claude" in agents:
            roots.append((target, {"claude"}))
        for state_root, owned in roots:
            selected = [agent_id for agent_id in agents if agent_id in owned]
            native_safety = load_state(state_root).get("native_safety", {})
            if not isinstance(native_safety, dict):
                native_safety = {}
            # Only Claude and Codex have a safety setting; earlier releases recorded every agent.
            native_safety = {key: value for key, value in native_safety.items() if key in {"claude", "codex"}}
            for agent_id in selected:
                native_safety[agent_id] = args.safety
            record_state(state_root, "native_safety", native_safety, dry_run=False)
    if selected_mcp and not args.global_mode:
        if "claude" in agents:
            mcp_path = target / ".mcp.json"
            existing_servers: dict[str, Any] = {}
            if mcp_path.exists():
                try:
                    existing_servers = json.loads(mcp_path.read_text(encoding="utf-8")).get("mcpServers", {})
                except json.JSONDecodeError:
                    pass
            def claude_mcp(data: dict[str, Any]) -> None:
                servers = data.setdefault("mcpServers", {})
                for name, value in selected_mcp.items():
                    servers.setdefault(name, value)
            merge_json(mcp_path, claude_mcp, dry_run=args.dry_run, state_root=target)
            prior_state = load_state(target).get("claude_mcp_added", [])
            added = sorted(set(prior_state) | {name for name in selected_mcp if name not in existing_servers})
            record_state(target, "claude_mcp_added", added, dry_run=args.dry_run)
        if "codex" in agents:
            reconcile_codex_toml(target / ".codex" / "config.toml", None, selected_mcp, dry_run=args.dry_run, state_root=target)


def install_claude_plugin_bundles(agents: list[str], requested: str | None, *, dry_run: bool) -> None:
    """--with-plugins: Claude marketplace plugin bundles. Not AgentSmith packs (install --pack)."""
    bundles = csv([requested] if requested else [])
    if not bundles:
        return
    if "claude" not in agents:
        warn("--with-plugins is Claude-only and was ignored because Claude is not selected")
        return
    known = {
        "dev-workflow": (
            [("marketplace", "shinpr/claude-code-workflows")],
            ["dev-workflows@claude-code-workflows", "dev-workflows-frontend@claude-code-workflows", "feature-dev@claude-plugins-official", "frontend-design@claude-plugins-official", "qodo-skills@claude-plugins-official"],
        ),
        "stack-lsp": (
            [("marketplace", "gopherguides/gopher-ai"), ("marketplace", "Piebald-AI/claude-code-lsps")],
            ["go-dev@gopher-ai", "tailwind@gopher-ai", "gopls@claude-code-lsps", "typescript-lsp@claude-plugins-official", "gopls-lsp@claude-plugins-official"],
        ),
        "security": (
            [("marketplace", "briiirussell/cybersecurity-skills")],
            ["claude-security@claude-plugins-official", "cybersecurity-skills@cybersecurity-skills"],
        ),
    }
    unknown = sorted(set(bundles) - set(known))
    if unknown:
        raise CliError(f"Unknown Claude plugin bundle(s): {', '.join(unknown)}")
    if dry_run:
        say(f"DRY RUN — would install Claude plugin bundle(s): {', '.join(bundles)}")
        return
    if not shutil.which("claude"):
        warn("Claude CLI is not on PATH; plugin bundles were not installed")
        return
    for bundle in bundles:
        marketplaces, plugins = known[bundle]
        for _, repository in marketplaces:
            result = subprocess.run(["claude", "plugin", "marketplace", "add", repository])
            if result.returncode:
                warn(f"Claude marketplace add reported an issue: {repository}")
        for plugin in plugins:
            result = subprocess.run(["claude", "plugin", "install", plugin])
            if result.returncode:
                warn(f"Claude plugin install reported an issue: {plugin}")


def self_update(args: argparse.Namespace) -> int:
    warn("install --self-update is deprecated and updates only a clean Git checkout; use 'agentsmith update' for installed scopes")
    if not shutil.which("git"):
        raise CliError("Self-update needs git on PATH")
    if subprocess.run(["git", "-C", str(ROOT), "diff", "--quiet"]).returncode or subprocess.run(
        ["git", "-C", str(ROOT), "diff", "--cached", "--quiet"]
    ).returncode:
        raise CliError("Self-update refused: the harness checkout is dirty; commit or stash first")
    branch = subprocess.run(
        ["git", "-C", str(ROOT), "symbolic-ref", "--short", "HEAD"], capture_output=True, text=True, encoding="utf-8", errors="replace"
    )
    if branch.returncode:
        raise CliError("Self-update refused: the harness checkout is on a detached HEAD")
    remote = args.update_from or os.environ.get("HARNESS_REMOTE")
    if not remote and (ROOT / ".harness" / "remote").exists():
        remote = (ROOT / ".harness" / "remote").read_text(encoding="utf-8").strip()
    if not remote:
        result = subprocess.run(["git", "-C", str(ROOT), "remote", "get-url", "origin"], capture_output=True, text=True, encoding="utf-8", errors="replace")
        if result.returncode:
            raise CliError("Self-update needs --from, HARNESS_REMOTE, .harness/remote, or an origin remote")
        remote = result.stdout.strip()
    if args.dry_run:
        say(f"DRY RUN — would fast-forward {branch.stdout.strip()} from {remote} and reassemble managed targets")
        return 0
    before = subprocess.run(
        ["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True, text=True, encoding="utf-8", errors="replace", check=True
    ).stdout.strip()
    git_env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    fetched = subprocess.run(["git", "-C", str(ROOT), "fetch", remote, branch.stdout.strip()], env=git_env)
    if fetched.returncode:
        raise CliError("Self-update fetch failed; the checkout was not changed")
    merged = subprocess.run(["git", "-C", str(ROOT), "merge", "--ff-only", "FETCH_HEAD"], env=git_env)
    if merged.returncode:
        raise CliError("Self-update refused a non-fast-forward update; resolve the branch manually")
    after = subprocess.run(
        ["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True, text=True, encoding="utf-8", errors="replace", check=True
    ).stdout.strip()
    if before == after:
        ok(f"harness checkout already current ({after[:9]})")
        return 0
    ok(f"harness checkout fast-forwarded ({before[:9]} -> {after[:9]})")
    if not args.no_reassemble:
        reassemble_managed_targets(args)
    return 0


def stable_release_tags(remote: str, *, timeout_seconds: int = 10) -> list[tuple[tuple[int, int, int], str]]:
    """Return stable semantic-version tags advertised by a Git remote."""
    if not shutil.which("git"):
        raise CliError("Update checks need git on PATH")
    git_env = {
        **os.environ,
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_ASKPASS": "/usr/bin/false" if os.name != "nt" else "",
    }
    try:
        result = subprocess.run(
            ["git", "ls-remote", "--tags", "--refs", "--", remote],
            text=True, encoding="utf-8", errors="replace",
            capture_output=True,
            check=False,
            timeout=timeout_seconds,
            env=git_env,
        )
    except subprocess.TimeoutExpired as exc:
        raise CliError(f"Update check timed out after {timeout_seconds} seconds; no installation changes were made") from exc
    except OSError as exc:
        raise CliError(f"Update check could not start git: {exc}") from exc
    if result.returncode:
        detail = result.stderr.strip().splitlines()[-1] if result.stderr.strip() else "remote unavailable"
        raise CliError(f"Update check failed ({detail}); no installation changes were made")
    releases: list[tuple[tuple[int, int, int], str]] = []
    for line in result.stdout.splitlines():
        fields = line.split()
        if len(fields) != 2:
            continue
        match = re.fullmatch(r"refs/tags/(v(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*))", fields[1])
        if match:
            releases.append(((int(match.group(2)), int(match.group(3)), int(match.group(4))), match.group(1)))
    return sorted(set(releases))


def cmd_update_check(args: argparse.Namespace) -> int:
    remote = args.update_from or OFFICIAL_REMOTE
    releases = stable_release_tags(remote)
    if not releases:
        raise CliError(f"No stable semantic-version tags were found at {remote}")
    latest_version, tag = releases[-1]
    current_match = re.fullmatch(r"(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)", VERSION)
    if not current_match:
        raise CliError(f"Installed version {VERSION!r} is not a stable semantic version")
    current_version = tuple(int(current_match.group(index)) for index in range(1, 4))
    payload = {
        "current_version": VERSION,
        "latest_version": ".".join(str(part) for part in latest_version),
        "tag": tag,
        "update_available": latest_version > current_version,
        "remote": remote,
    }
    if args.json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    elif payload["update_available"]:
        say(f"Agentsmith {payload['latest_version']} is available ({tag}); run 'agentsmith update plan' to inspect it")
    else:
        ok(f"Agentsmith {VERSION} is the latest stable release")
    return 0


def resolve_stable_release(remote: str, requested_tag: str | None) -> dict[str, str]:
    releases = stable_release_tags(remote)
    if not releases:
        raise CliError(f"No stable semantic-version tags were found at {remote}")
    release_by_tag = {tag: version for version, tag in releases}
    tag = requested_tag or releases[-1][1]
    if tag not in release_by_tag:
        raise CliError(f"Release {tag!r} is not an advertised stable semantic-version tag at {remote}")
    version_tuple = release_by_tag[tag]
    version = ".".join(str(part) for part in version_tuple)
    git_env = {
        **os.environ,
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_ASKPASS": "/usr/bin/false" if os.name != "nt" else "",
    }
    with tempfile.TemporaryDirectory(prefix="agentsmith-release-") as temporary:
        checkout = Path(temporary) / "checkout"
        try:
            cloned = subprocess.run(
                ["git", "clone", "--quiet", "--no-checkout", "--single-branch", "--branch", tag, "--", remote, str(checkout)],
                text=True, encoding="utf-8", errors="replace",
                capture_output=True,
                check=False,
                timeout=30,
                env=git_env,
            )
        except subprocess.TimeoutExpired as exc:
            raise CliError("Release checkout timed out; no installation changes were made") from exc
        if cloned.returncode:
            detail = cloned.stderr.strip().splitlines()[-1] if cloned.stderr.strip() else "clone failed"
            raise CliError(f"Could not stage release {tag} ({detail}); no installation changes were made")
        commit_result = subprocess.run(
            ["git", "-C", str(checkout), "rev-parse", f"refs/tags/{tag}^{{commit}}"],
            text=True, encoding="utf-8", errors="replace",
            capture_output=True,
            check=False,
            env=git_env,
        )
        commit = commit_result.stdout.strip()
        if commit_result.returncode or not re.fullmatch(r"[0-9a-f]{40,64}", commit):
            raise CliError(f"Release tag {tag} does not resolve to a valid Git commit")
        tree = subprocess.run(
            ["git", "-C", str(checkout), "ls-tree", "-r", commit],
            text=True, encoding="utf-8", errors="replace",
            capture_output=True,
            check=False,
            env=git_env,
        )
        unsafe_entry = next(
            (line for line in tree.stdout.splitlines() if line.startswith(("120000 ", "160000 "))),
            None,
        )
        if tree.returncode or unsafe_entry:
            raise CliError(f"Release {tag} contains an unsupported symbolic link or submodule")
        checked_out = subprocess.run(
            ["git", "-C", str(checkout), "checkout", "--quiet", "--detach", commit],
            text=True, encoding="utf-8", errors="replace",
            capture_output=True,
            check=False,
            env=git_env,
        )
        if checked_out.returncode:
            raise CliError(f"Release commit {commit[:12]} could not be checked out")
        for candidate in checkout.rglob("*"):
            if candidate.is_symlink():
                raise CliError(f"Release {tag} contains a symbolic link, which staged updates do not accept: {candidate.relative_to(checkout)}")
        runtime = checkout / "agentsmith.py"
        try:
            runtime_text = runtime.read_text(encoding="utf-8")
        except OSError as exc:
            raise CliError(f"Release {tag} has no readable agentsmith.py runtime") from exc
        declared = re.search(r'^VERSION = "([^"]+)"$', runtime_text, re.MULTILINE)
        if not declared or declared.group(1) != version:
            actual = declared.group(1) if declared else "missing"
            raise CliError(f"Release {tag} declares version {actual!r}, expected {version!r}")
    return {"tag": tag, "version": version, "commit": commit}


def checkout_planned_release(remote: str, release: dict[str, str], destination: Path) -> Path:
    resolved = resolve_stable_release(remote, release["tag"])
    if resolved != release:
        raise CliError("The selected release tag moved or changed after planning; create a new plan")
    git_env = {
        **os.environ,
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_ASKPASS": "/usr/bin/false" if os.name != "nt" else "",
    }
    result = subprocess.run(
        [
            "git", "clone", "--quiet", "--no-checkout", "--single-branch", "--branch", release["tag"],
            "--", remote, str(destination),
        ],
        text=True, encoding="utf-8", errors="replace",
        capture_output=True,
        check=False,
        timeout=30,
        env=git_env,
    )
    if result.returncode:
        detail = result.stderr.strip().splitlines()[-1] if result.stderr.strip() else "clone failed"
        raise CliError(f"Could not restage release {release['tag']} ({detail})")
    checked_out = subprocess.run(
        ["git", "-C", str(destination), "checkout", "--quiet", "--detach", release["commit"]],
        text=True, encoding="utf-8", errors="replace",
        capture_output=True,
        check=False,
        env=git_env,
    )
    if checked_out.returncode:
        raise CliError(f"Could not check out planned commit {release['commit'][:12]}")
    return destination


def validate_installation_manifest(state: dict[str, Any]) -> dict[str, Any]:
    allowed_state = {
        "schema_version", "installation", "gemini_context_added", "native_statuslines",
        "native_safety", "claude_mcp_added", "skills_installed", "update_policy", CLAUDE_MODE_RECORD, CREATED_RECORD,
        "guard_files", "pack_files", "pack_folders",
    }
    unknown_state = sorted(set(state) - allowed_state)
    if unknown_state:
        raise CliError(f"Installation state has unknown field(s): {', '.join(unknown_state)}")
    if state.get("schema_version") != 1:
        raise CliError("Installation state has an unsupported schema; rerun install with explicit choices before planning an update")
    installation = state.get("installation")
    if not isinstance(installation, dict):
        raise CliError("Installation state has no manifest; rerun install with explicit choices before planning an update")
    allowed_installation = {
        "installed_version", "source", "scope", "agents", "profiles", "include_core",
        "assemble_only", "tier", "runtime", "safety", "operator", "tracker", "capabilities", "managed_files", "effects",
        "runtime_files", "core_sections", "packs",
    }
    unknown_installation = sorted(set(installation) - allowed_installation)
    if unknown_installation:
        raise CliError(f"Installation manifest has unknown field(s): {', '.join(unknown_installation)}")
    if "assemble_only" not in installation:
        raise CliError(
            "Installation manifest does not record the --assemble-only choice; rerun install with "
            "the intended choice (include --assemble-only to keep native configuration disabled)"
        )
    if not isinstance(installation["assemble_only"], bool):
        raise CliError("Installation manifest assemble_only field must be true or false; rerun install explicitly")
    required = allowed_installation - {"runtime", "effects", "runtime_files", "core_sections", "tier", "packs"}
    if "tier" in installation and installation["tier"] not in RULE_TIERS:
        raise CliError(f"Installation manifest tier must be one of: {', '.join(RULE_TIERS)}")
    missing = sorted(required - set(installation))
    if missing:
        raise CliError(f"Installation manifest is missing field(s): {', '.join(missing)}")
    if installation["scope"] not in {"project", "global"}:
        raise CliError("Installation manifest scope must be project or global")
    if not isinstance(installation["include_core"], bool):
        raise CliError("Installation manifest include_core field must be true or false")
    agents = installation["agents"]
    if (
        not isinstance(agents, list)
        or not agents
        or any(not isinstance(agent, str) or agent not in AGENT_IDS for agent in agents)
        or len(agents) != len(set(agents))
    ):
        raise CliError("Installation manifest agents field must contain unique supported agent IDs")
    profiles = installation["profiles"]
    if (
        not isinstance(profiles, list)
        or any(not isinstance(profile, str) or not profile for profile in profiles)
        or len(profiles) != len(set(profiles))
    ):
        raise CliError("Installation manifest profiles field must contain unique profile names")
    for profile in profiles:
        kind, name = parse_profile_selector(profile)
        if kind == "builtin" or (kind in {"project", "pack"} and installation["scope"] != "project"):
            raise CliError(f"Installation manifest profile {profile!r} is not a recorded selector for this scope")
    for name in ("source", "safety", "operator", "tracker", "capabilities"):
        if not isinstance(installation[name], dict):
            raise CliError(f"Installation manifest {name} field must be an object")
    if any(value not in SAFETY_MODES for value in installation["safety"].values()):
        raise CliError(f"Installation manifest safety values must be one of {', '.join(SAFETY_MODES)}")
    if not isinstance(installation["managed_files"], list):
        raise CliError("Installation manifest managed_files field must be a list")
    if "effects" in installation and not isinstance(installation["effects"], dict):
        raise CliError("Installation effects must be an object")
    runtime = installation.get("runtime")
    if runtime is not None and (
        not isinstance(runtime, dict)
        or runtime.get("mode") not in {"central-standalone", "project-python"}
        or not isinstance(runtime.get("path"), str)
        or not runtime["path"]
    ):
        raise CliError("Installation manifest runtime field is invalid; rerun install explicitly")
    runtime_files = installation.get("runtime_files", [])
    if not isinstance(runtime_files, list) or any(
        not isinstance(item, dict) or set(item) != {"path", "sha256"}
        or not isinstance(item["path"], str) or not isinstance(item["sha256"], str)
        for item in runtime_files
    ):
        raise CliError("Installation manifest runtime_files field is invalid; rerun install explicitly")
    core_sections = installation.get("core_sections", [])
    if not isinstance(core_sections, list) or not all(isinstance(name, str) for name in core_sections):
        raise CliError("Installation manifest core_sections field is invalid; rerun install explicitly")
    if "packs" in installation or "pack_files" in state or "pack_folders" in state:
        packs = packs_module()
        try:
            records = packs.validate_records(installation.get("packs", []))
            packs.validate_file_records(state.get("pack_files", {}))
            packs.validate_folder_records(state.get("pack_folders", []))
        except packs.PackError as exc:
            raise CliError(f"Installation manifest: {exc}; rerun install explicitly") from exc
        if records and installation["scope"] != "project":
            raise CliError("Installation manifest records packs for a global install; packs are project-scoped")
        with_profile = {record["name"] for record in records if record["profile"]}
        for profile in profiles:
            if profile.startswith("pack:") and profile.removeprefix("pack:") not in with_profile:
                raise CliError(f"Installation manifest profile {profile!r} names no recorded pack profile")
    return installation


def detected_skill_capability(target: Path, scope: str, agents: list[str]) -> bool:
    skill_root = home_dir() if scope == "global" else target
    roots = [skill_root / ".agents" / "skills"]
    if "claude" in agents:
        roots.append(skill_root / ".claude" / "skills")
    return any(root.is_dir() for root in roots)


def configured_mcp_names(target: Path, scope: str, agents: list[str]) -> set[str]:
    names: set[str] = set()
    if "claude" in agents:
        path = home_dir() / ".claude.json" if scope == "global" else target / ".mcp.json"
        if path.is_file():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise CliError(f"Cannot infer Claude MCP configuration from {path}; rerun install explicitly") from exc
            servers = data.get("mcpServers", {}) if isinstance(data, dict) else None
            if not isinstance(servers, dict):
                raise CliError(f"Cannot infer Claude MCP configuration from {path}; rerun install explicitly")
            names.update(servers)
    if "codex" in agents:
        path = codex_home() / "config.toml" if scope == "global" else target / ".codex" / "config.toml"
        if path.is_file():
            try:
                data = tomllib.loads(path.read_text(encoding="utf-8"))
            except (OSError, tomllib.TOMLDecodeError) as exc:
                raise CliError(f"Cannot infer Codex MCP configuration from {path}; rerun install explicitly") from exc
            servers = data.get("mcp_servers", {})
            if not isinstance(servers, dict):
                raise CliError(f"Cannot infer Codex MCP configuration from {path}; rerun install explicitly")
            names.update(servers)
    return names


def supported_mcp_names() -> set[str]:
    source = json.loads((ROOT / "config" / "mcp.example.json").read_text(encoding="utf-8"))["mcpServers"]
    return set(source)


def managed_mcp_names(target: Path, scope: str, agents: list[str]) -> set[str]:
    if scope == "global":
        return set()
    return configured_mcp_names(target, scope, agents) & supported_mcp_names()


def reconstruct_pre_manifest_installation(target: Path, scope: str, state: dict[str, Any]) -> dict[str, Any]:
    instruction_candidates = (
        [home_dir() / ".claude" / "CLAUDE.md", codex_home() / "AGENTS.md"]
        if scope == "global"
        else [target / "AGENTS.md", target / "CLAUDE.md"]
    )
    managed_instructions = [
        path for path in instruction_candidates
        if path.is_file() and managed_markers(path.read_text(encoding="utf-8", errors="replace"))
    ]
    if not managed_instructions:
        raise CliError("Pre-manifest install has no managed instruction markers; rerun install with explicit choices")
    metadata_values: set[tuple[tuple[str, ...], bool]] = set()
    for path in managed_instructions:
        text = path.read_text(encoding="utf-8", errors="replace")
        metadata = re.search(r"Generated\. Profiles: ([^.]+)\. core=(true|false)\.", text)
        if not metadata:
            raise CliError(f"Cannot infer profiles and core choice from {path}; rerun install explicitly")
        profiles = () if metadata.group(1) == "none" else tuple(metadata.group(1).split(","))
        metadata_values.add((profiles, metadata.group(2) == "true"))
    if len(metadata_values) != 1:
        raise CliError("Managed instruction copies disagree about profiles or core choice; rerun install explicitly")
    profiles, include_core = next(iter(metadata_values))
    home_state = load_state(home_dir().resolve())
    native_safety = home_state.get("native_safety", {})
    native_safety = native_safety if isinstance(native_safety, dict) else {}
    agents: list[str] = []
    if scope == "global":
        if (home_dir() / ".claude" / "CLAUDE.md") in managed_instructions:
            agents.append("claude")
        if (codex_home() / "AGENTS.md") in managed_instructions:
            agents.append("codex")
    else:
        claude_copy = target / "CLAUDE.md"
        if claude_copy in managed_instructions:
            agents.append("claude")
        native_candidates = {key for key in native_safety if key in {"claude", "codex"}}
        if native_candidates == {"codex"}:
            agents.append("codex")
        elif native_candidates - set(agents):
            raise CliError("Pre-manifest native agent ownership is ambiguous; rerun install with explicit --agent choices")
        adapters = {
            "gemini-cli": target / ".gemini" / "settings.json",
            "aider": target / ".aider.conf.yml",
            "continue": target / ".continue" / "rules" / "agentsmith.md",
            "goose": target / ".goosehints",
        }
        for agent_id, path in adapters.items():
            if path.is_file():
                agents.append(agent_id)
    agents = list(dict.fromkeys(agents))
    if not agents:
        raise CliError("Pre-manifest agent selection cannot be inferred; rerun install with explicit --agent choices")
    native_agents = [agent_id for agent_id in agents if agent_id in {"claude", "codex"}]
    native_evidence = [native_safety.get(agent_id) for agent_id in native_agents]
    if native_agents and all(agent_id not in native_safety for agent_id in native_agents):
        assemble_only = True
        safety: dict[str, str] = {}
    elif native_agents and all(
        agent_id in native_safety and value in SAFETY_MODES
        for agent_id, value in zip(native_agents, native_evidence, strict=True)
    ):
        assemble_only = False
        safety = dict(zip(native_agents, native_evidence, strict=True))
    elif native_agents:
        raise CliError(
            "Pre-manifest --assemble-only state is mixed or ambiguous; rerun install with explicit choices"
        )
    else:
        assemble_only = False
        safety = {}
    recovery = recover_identity(managed_instructions)
    runtime = target / ".agentsmith" / "agentsmith.py" if scope == "project" else Path(__file__).resolve()
    installed_version = VERSION
    if runtime.is_file():
        declared = re.search(r'^VERSION = "([^"]+)"$', runtime.read_text(encoding="utf-8", errors="replace"), re.MULTILINE)
        if declared:
            installed_version = declared.group(1)
    config_paths = []
    if "claude" in agents:
        config_paths.append(home_dir() / ".claude" / "settings.json")
    if "codex" in agents:
        config_paths.append(codex_home() / "config.toml")
    config_texts = []
    for path in config_paths:
        if path.is_file():
            config_texts.append(path.read_text(encoding="utf-8", errors="replace"))
    combined_config = "\n".join(config_texts)
    mcp_names = sorted(managed_mcp_names(target, scope, agents))
    skills = detected_skill_capability(target, scope, agents)
    return {
        "installed_version": installed_version,
        "source": {"release": None, "commit": None},
        "scope": scope,
        "agents": agents,
        "profiles": list(profiles),
        "include_core": include_core,
        "tier": recovery.get("tier", DEFAULT_RULE_TIER),
        "assemble_only": assemble_only,
        "safety": safety,
        "operator": {
            "name": recovery.get("operator_name", "the project lead"),
            "role": recovery.get("operator_role", "owner / decision-maker"),
            "bio": recovery.get("operator_bio", (
                "They decide direction and accept the risk; you are the technical co-pilot — proactive, "
                "evidence-driven, and honest about trade-offs."
            )),
        },
        "tracker": {
            "name": recovery.get("tracker", "your project's tracker (or a KNOWN-ISSUES.md at the repo root)"),
            "writes": recovery.get("tracker_writes", "ask"),
        },
        "capabilities": {
            "handoff_hooks": "handoff-on-keyword" in combined_config,
            "hooks": False,
            "mcp": mcp_names,
            "skills": skills,
            "ui_design_hook": "ui-design-reminder" in combined_config,
        },
        "managed_files": [],
    }


def fingerprint_entry(root_name: str, root: Path, path: Path) -> dict[str, Any]:
    relative = path.relative_to(root).as_posix()
    return {
        "root": root_name,
        "path": relative,
        "sha256": file_sha256(path) if path.is_file() else None,
        "mode": path.stat().st_mode & 0o777 if path.is_file() else None,
    }


def safe_update_path(root: Path, relative: str | Path) -> Path:
    """Return a contained updater path after rejecting every symbolic-link component."""
    root = root.resolve()
    relative_path = Path(relative)
    if relative_path.is_absolute() or ".." in relative_path.parts or not relative_path.parts:
        raise CliError(f"Update path escapes its declared root: {relative}")
    candidate = root.joinpath(relative_path)
    current = root
    for part in relative_path.parts:
        current = current / part
        if current.is_symlink():
            raise CliError(f"Update refused to follow symbolic link {current}")
    try:
        candidate.resolve(strict=False).relative_to(root)
    except (OSError, ValueError) as exc:
        raise CliError(f"Update path escapes its declared root: {candidate}") from exc
    return candidate


def safe_inventory_path(root: Path, relative: str | Path) -> Path:
    """Return a contained read-only path, allowing only symlinks that resolve inside root."""
    root = root.resolve()
    relative_path = Path(relative)
    if relative_path.is_absolute() or ".." in relative_path.parts or not relative_path.parts:
        raise CliError(f"Update inventory path escapes its declared root: {relative}")
    candidate = root.joinpath(relative_path)
    try:
        candidate.resolve(strict=False).relative_to(root)
    except (OSError, ValueError) as exc:
        raise CliError(f"Update inventory path escapes its declared root: {candidate}") from exc
    return candidate


def has_symlink_component(root: Path, relative: str | Path) -> bool:
    current = root.resolve()
    for part in Path(relative).parts:
        current = current / part
        if current.is_symlink():
            return True
    return False


def inventory_files(root: Path, directory: Path) -> list[Path]:
    """List regular inventory files without following contained links or reading escaping links."""
    root = root.resolve()
    relative_directory = directory.relative_to(root)
    checked_directory = safe_inventory_path(root, relative_directory)
    if checked_directory.is_symlink() or not checked_directory.is_dir():
        return []
    result: list[Path] = []
    for child in checked_directory.rglob("*"):
        relative = child.relative_to(root)
        checked = safe_inventory_path(root, relative)
        if has_symlink_component(root, relative):
            continue
        if checked.is_file():
            result.append(checked)
    return result


def installation_fingerprints(
    target: Path, installation: dict[str, Any], *, infer_legacy_skill_ownership: bool
) -> tuple[dict[str, str], list[dict[str, Any]], list[dict[str, str]]]:
    roots = update_roots(target, installation)
    candidates: set[tuple[str, Path]] = set()
    foreign_skill_directories: set[tuple[str, str]] = set()

    def add(root_name: str, relative: str) -> None:
        root = roots[root_name]
        path = safe_update_path(root, relative)
        if path.is_dir():
            for checked in inventory_files(root, path):
                candidates.add((root_name, checked))
        else:
            candidates.add((root_name, path))

    def add_owned_skills(root_name: str, skill_root: Path, classification: dict[Path, dict[str, set[str]]]) -> None:
        groups = classification.get(skill_root, {})
        for name in sorted(groups.get("managed", set()) | groups.get("stale", set())):
            add(root_name, (skill_root / name).relative_to(roots[root_name]).as_posix())
        for name in groups.get("foreign", set()):
            relative = (skill_root / name).relative_to(roots[root_name]).as_posix()
            foreign_skill_directories.add((root_name, relative))

    if installation["scope"] == "project":
        for relative in (
            "AGENTS.md", "CLAUDE.md", *all_runtime_files(), ".agentsmith/autonomous-run.py", ".agentsmith/state.json",
            ".harness/templates", ".harness/verify.conf",
            # A project profile is an input to the staged install, so the plan authenticates it.
            *sorted(project_profile_paths(installation)),
        ):
            add("target", relative)
        adapters = {
            "gemini-cli": ".gemini/settings.json",
            "aider": ".aider.conf.yml",
            "continue": ".continue/rules/agentsmith.md",
            "goose": ".goosehints",
        }
        for agent_id in installation["agents"]:
            if agent_id in adapters:
                add("target", adapters[agent_id])
        project_claude_settings = "claude" in installation["agents"] and (
            not installation["assemble_only"] or "memory_startup" in installation.get("capabilities", {})
        )
        if project_claude_settings:
            add("target", ".claude/settings.json")
        if "memory_startup" in installation.get("capabilities", {}) and "codex" in installation["agents"]:
            add("target", ".codex/hooks.json")
        if installation["capabilities"].get("mcp"):
            if "claude" in installation["agents"]:
                add("target", ".mcp.json")
            if "codex" in installation["agents"]:
                add("target", ".codex/config.toml")
        if installation["capabilities"].get("skills"):
            skill_agent = "claude" if "claude" in installation["agents"] else "codex"
            classification = classify_skill_directories(
                skill_agent, target, installation, infer_bundled_ownership=infer_legacy_skill_ownership
            )
            add_owned_skills("target", target / ".agents" / "skills", classification)
            if skill_agent == "claude":
                add_owned_skills("target", target / ".claude" / "skills", classification)
        # A pack's copy is the staged install's input; its skills and shared files are its outputs.
        for record in installation.get("packs", []):
            add("target", f".agentsmith/packs/{record['name']}")
            for skill in record["skills"]:
                add("target", f".agents/skills/{skill}")
                if "claude" in installation["agents"]:
                    add("target", f".claude/skills/{skill}")
            if record["connectors"]:
                add("target", ".mcp.json")
                add("target", ".codex/config.toml")
        if installation.get("packs"):
            add("target", ".agentsmith/packs.lock.json")
    else:
        for agent_id in global_instruction_destinations(installation["agents"]):
            add(*GLOBAL_INSTRUCTION_TARGETS[agent_id])
        if installation["capabilities"].get("skills"):
            skill_target = roots["home"]
            skill_agent = "claude" if "claude" in installation["agents"] else "codex"
            classification = classify_skill_directories(
                skill_agent, skill_target, installation, infer_bundled_ownership=infer_legacy_skill_ownership
            )
            add_owned_skills("home", skill_target / ".agents" / "skills", classification)
            if skill_agent == "claude":
                add_owned_skills("home", skill_target / ".claude" / "skills", classification)
        if (installation["capabilities"].get("handoff_hooks") or installation["capabilities"].get("ui_design_hook")
                or installation["capabilities"].get("memory_startup")):
            for relative in all_runtime_files():
                add("home", relative)
        elif installation["capabilities"].get("guard"):
            for relative in GUARD_RUNTIME_FILES:
                add("home", relative)
    add("home", ".agentsmith/state.json")
    home_state = load_update_state(roots["home"])
    native_statuslines = home_state.get("native_statuslines", {})
    claude_statusline = native_statuslines.get("claude", {}) if isinstance(native_statuslines, dict) else {}
    statusline_files = claude_statusline.get("files", {}) if isinstance(claude_statusline, dict) else {}
    if isinstance(statusline_files, dict):
        for raw_path in statusline_files:
            if not isinstance(raw_path, str):
                continue
            try:
                relative = Path(raw_path).relative_to(roots["home"]).as_posix()
            except ValueError:
                continue
            if re.fullmatch(r"\.claude/agentsmith-statusline(?:-\d+)?\.(?:py|ps1)", relative):
                add("home", relative)
    if "claude" in installation["agents"]:
        add("home", ".claude/settings.json")
    if "codex" in installation["agents"]:
        add("codex_home", "config.toml")
        add("codex_home", "hooks.json")
    entries = [fingerprint_entry(root_name, roots[root_name], path) for root_name, path in candidates]
    entries.sort(key=lambda item: (item["root"], item["path"]))
    preserved_foreign = [
        {"root": root_name, "path": path}
        for root_name, path in sorted(foreign_skill_directories)
    ]
    return {name: str(path) for name, path in roots.items()}, entries, preserved_foreign


def infer_legacy_skill_inventory(
    target: Path,
    installation: dict[str, Any],
    fingerprints: list[dict[str, Any]],
) -> bool:
    """Record inferred owned names so staged migration can preserve canonical edits only."""
    if not installation["capabilities"].get("skills"):
        return False
    skill_target = home_dir().resolve() if installation["scope"] == "global" else target
    skill_agent = "claude" if "claude" in installation["agents"] else "codex"
    classification = classify_skill_directories(
        skill_agent, skill_target, installation, infer_bundled_ownership=True
    )
    owned_prefixes: set[str] = set()
    customized_canonical_prefixes: set[str] = set()
    adapter_owned = False
    for root, groups in classification.items():
        for name in groups["managed"] | groups["stale"]:
            prefix = (root / name).relative_to(skill_target).as_posix() + "/"
            owned_prefixes.add(prefix)
            if prefix.startswith(".claude/skills/"):
                adapter_owned = True
            elif name in groups["stale"]:
                customized_canonical_prefixes.add(prefix)
    root_name = "home" if installation["scope"] == "global" else "target"
    installation["managed_files"] = [
        {
            "root": item["root"],
            "path": item["path"],
            # A legacy canonical edit has no trustworthy old baseline. A valid
            # non-matching sentinel adopts the name while preserving its bytes.
            "sha256": "0" * 64 if any(
                item["path"].startswith(prefix) for prefix in customized_canonical_prefixes
            ) else item["sha256"],
        }
        for item in fingerprints
        if item["root"] == root_name
        and item["sha256"] is not None
        and any(item["path"].startswith(prefix) for prefix in owned_prefixes)
    ]
    return adapter_owned


def update_integrity_key(*, create: bool) -> bytes:
    key_path = safe_update_path(home_dir().resolve(), ".agentsmith/update-integrity.key")
    if key_path.exists():
        if not key_path.is_file():
            raise CliError(f"Update integrity key is not a regular file: {key_path}")
        try:
            key = key_path.read_bytes()
        except OSError as exc:
            raise CliError(f"Cannot read update integrity key {key_path}: {exc}") from exc
        if len(key) != 32:
            raise CliError(f"Update integrity key has an invalid length: {key_path}")
        return key
    if not create:
        raise CliError(f"Update integrity key is missing: {key_path}; create a new plan on this machine")
    key = secrets.token_bytes(32)
    atomic_write_bytes(key_path, key, 0o600)
    try:
        key_path.chmod(0o600)
    except OSError as exc:
        raise CliError(f"Cannot secure update integrity key {key_path}: {exc}") from exc
    return key


def plan_integrity(payload: dict[str, Any], key: bytes) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return "hmac-sha256:" + hmac.new(key, canonical, hashlib.sha256).hexdigest()


def cmd_update_plan(args: argparse.Namespace) -> int:
    if args.global_mode == bool(args.target):
        raise CliError("Update planning requires exactly one of --global or --target PATH")
    target = home_dir().resolve() if args.global_mode else Path(args.target).expanduser().resolve()
    safe_update_path(target, ".agentsmith/state.json")
    state = load_update_state(target)
    expected_scope = "global" if args.global_mode else "project"
    migration_warnings: list[str] = []
    reconstructed = False
    if "schema_version" in state or "installation" in state:
        installation = validate_installation_manifest(state)
    else:
        reconstructed = True
        installation = reconstruct_pre_manifest_installation(target, expected_scope, state)
        migration_warnings.append(
            "Pre-manifest installation choices were reconstructed from managed markers and ownership state; "
            "apply will persist schema version 1."
        )
    if installation["scope"] != expected_scope:
        raise CliError(f"Installation manifest scope is {installation['scope']!r}, not {expected_scope!r}")
    if installation.get("runtime", {}).get("mode") == "central-standalone":
        raise CliError(
            "Standalone CLI updates use the release download; download the latest release, check it against "
            "its SHA256SUMS file, then rerun 'agentsmith status'. The staged source updater is for source-based "
            "installations."
        )
    if expected_scope == "global" and installation["capabilities"].get("mcp"):
        raise CliError(
            "Update planning refused: detected global MCP configuration, but global MCP ownership is not supported; "
            "rerun install with explicit choices after preserving that configuration"
        )
    recorded_effects = installation.get("effects")
    if recorded_effects is not None and recorded_effects != capability_effects(installation["capabilities"]):
        raise CliError("Capability effects changed; explicitly review and rerun install before updating")
    installation.setdefault("effects", capability_effects(installation["capabilities"]))
    remote = args.update_from or OFFICIAL_REMOTE
    release = resolve_stable_release(remote, args.version)
    roots, fingerprints, foreign_skill_directories = installation_fingerprints(
        target, installation, infer_legacy_skill_ownership=reconstructed
    )
    if reconstructed and infer_legacy_skill_inventory(target, installation, fingerprints):
        migration_warnings.append(
            "Claude skill adapter directories are derived from canonical skills; apply will replace "
            "AgentSmith-owned adapter bytes and preserve their previous content in the rollback receipt."
        )
    payload: dict[str, Any] = {
        "schema_version": 1,
        "created_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "scope": expected_scope,
        "target": str(target),
        "roots": roots,
        "remote": remote,
        "release": release,
        "installation": installation,
        "fingerprints": fingerprints,
        "foreign_skill_directories": foreign_skill_directories,
        "proposed_changes": [],
        "preserved_foreign_content": [
            "Content outside AgentSmith-managed markers and owned configuration remains in place.",
            "Modified helpers, research, source material, and unowned configuration are not deletion targets.",
        ],
        "migration_warnings": migration_warnings,
        "verification": [
            "repeat the staged release installer with the recorded manifest choices",
            "require the exact create/replace paths, hashes, and modes recorded in proposed_changes",
            "run agentsmith doctor --strict for the selected install",
            "compare post-update state and write a rollback receipt",
        ],
    }
    with tempfile.TemporaryDirectory(prefix="agentsmith-plan-") as temporary:
        _, proposed = stage_planned_update(payload, Path(temporary), execute_candidate=False)
        payload["proposed_changes"] = proposed_change_manifest(payload, proposed)
    payload["integrity"] = plan_integrity(payload, update_integrity_key(create=True))
    rendered = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    if args.save:
        destination = Path(args.save).expanduser().resolve()
        atomic_write(destination, rendered)
        ok(f"saved read-only installation plan for {release['tag']} to {destination}")
    else:
        print(rendered, end="")
    return 0


def load_update_document(path: Path, kind: str) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise CliError(f"Cannot read {kind} {path}: {exc}") from exc
    if not isinstance(payload, dict):
        raise CliError(f"{kind.capitalize()} must be a JSON object")
    integrity = payload.get("integrity")
    unsigned = {key: value for key, value in payload.items() if key != "integrity"}
    expected_integrity = plan_integrity(unsigned, update_integrity_key(create=False))
    if not isinstance(integrity, str) or not hmac.compare_digest(integrity, expected_integrity):
        raise CliError(f"{kind.capitalize()} integrity check failed; do not apply an edited or partial file")
    return payload


def validated_plan(path: Path) -> dict[str, Any]:
    plan = load_update_document(path, "plan")
    allowed = {
        "schema_version", "created_at", "scope", "target", "roots", "remote", "release",
        "installation", "fingerprints", "proposed_changes", "preserved_foreign_content",
        "foreign_skill_directories", "migration_warnings", "verification", "integrity",
    }
    required = allowed - {"foreign_skill_directories"}
    unknown = sorted(set(plan) - allowed)
    missing = sorted(required - set(plan))
    if unknown or missing:
        detail = f"unknown: {', '.join(unknown)}" if unknown else f"missing: {', '.join(missing)}"
        raise CliError(f"Plan fields are not supported ({detail})")
    if plan["schema_version"] != 1 or plan["scope"] not in {"project", "global"}:
        raise CliError("Plan schema or scope is not supported")
    if not isinstance(plan["target"], str) or not isinstance(plan["remote"], str) or not plan["remote"]:
        raise CliError("Plan target and remote must be non-empty strings")
    expected_target = home_dir().resolve() if plan["scope"] == "global" else Path(plan["target"]).resolve()
    release = plan["release"]
    if not isinstance(release, dict) or set(release) != {"tag", "version", "commit"}:
        raise CliError("Plan release identity is malformed")
    if not re.fullmatch(r"v(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)", release.get("tag", "")):
        raise CliError("Plan release tag is not a stable semantic version")
    if release["tag"] != f"v{release.get('version')}" or not re.fullmatch(r"[0-9a-f]{40,64}", release.get("commit", "")):
        raise CliError("Plan release version or commit is malformed")
    installation = validate_installation_manifest({"schema_version": 1, "installation": plan["installation"]})
    if installation["scope"] != plan["scope"]:
        raise CliError("Plan scope and installation manifest disagree")
    expected_roots = {name: str(root) for name, root in update_roots(expected_target, installation).items()}
    if plan["roots"] != expected_roots or Path(plan["target"]).resolve() != expected_target:
        raise CliError(
            "Plan roots do not match the current target, HOME, CODEX_HOME, PI_CODING_AGENT_DIR, and FREEHAND_HOME"
        )
    if plan["scope"] == "global":
        global_instruction_destinations(installation["agents"])
    if not isinstance(plan["fingerprints"], list):
        raise CliError("Plan fingerprints must be a list")
    for item in plan["fingerprints"]:
        if not isinstance(item, dict) or set(item) != {"root", "path", "sha256", "mode"}:
            raise CliError("Plan contains a malformed fingerprint")
        if item["root"] not in expected_roots or not isinstance(item["path"], str):
            raise CliError("Plan fingerprint has an unknown root or path")
        relative = Path(item["path"])
        if relative.is_absolute() or ".." in relative.parts or not relative.parts:
            raise CliError("Plan fingerprint path escapes its declared root")
        safe_update_path(Path(expected_roots[item["root"]]), relative)
        if item["sha256"] is not None and not re.fullmatch(r"[0-9a-f]{64}", item["sha256"]):
            raise CliError("Plan fingerprint hash is malformed")
        if item["mode"] is not None and (not isinstance(item["mode"], int) or not 0 <= item["mode"] <= 0o777):
            raise CliError("Plan fingerprint mode is malformed")
    foreign_skill_directories = plan.get("foreign_skill_directories", [])
    if not isinstance(foreign_skill_directories, list):
        raise CliError("Plan foreign skill directories must be a list")
    foreign_paths: set[tuple[str, str]] = set()
    for item in foreign_skill_directories:
        if not isinstance(item, dict) or set(item) != {"root", "path"}:
            raise CliError("Plan contains a malformed foreign skill directory")
        root_name, relative = item["root"], item["path"]
        if root_name not in {"target", "home"} or not isinstance(relative, str):
            raise CliError("Plan foreign skill directory has an unknown root or path")
        expected_root_name = "home" if plan["scope"] == "global" else "target"
        relative_path = Path(relative)
        parts = relative_path.parts
        if root_name != expected_root_name:
            raise CliError("Plan foreign skill directory has the wrong scope root")
        if (
            relative_path.is_absolute()
            or ".." in parts
            or len(parts) != 3
            or tuple(parts[:2]) not in {(".agents", "skills"), (".claude", "skills")}
            or (parts[0] == ".claude" and "claude" not in installation["agents"])
        ):
            raise CliError("Plan foreign skill directory is outside the skill roots")
        identity = (root_name, relative)
        if identity in foreign_paths:
            raise CliError("Plan contains a duplicate foreign skill directory")
        foreign_paths.add(identity)
    if not isinstance(plan["proposed_changes"], list):
        raise CliError("Plan proposed changes must be a list")
    proposed_paths: set[tuple[str, str]] = set()
    for item in plan["proposed_changes"]:
        if not isinstance(item, dict) or set(item) != {
            "root", "path", "operation", "before_sha256", "before_mode", "after_sha256", "after_mode"
        }:
            raise CliError("Plan contains a malformed proposed change")
        if item["root"] not in expected_roots or item["operation"] not in {"create", "replace", "delete"}:
            raise CliError("Plan proposed change has an unknown root or operation")
        if not isinstance(item["path"], str) or not allowed_update_path(item["root"], item["path"], installation):
            raise CliError("Plan proposed change is outside managed update surfaces")
        safe_update_path(Path(expected_roots[item["root"]]), item["path"])
        for name in ("before_sha256", "after_sha256"):
            if item[name] is not None and not re.fullmatch(r"[0-9a-f]{64}", item[name]):
                raise CliError("Plan proposed change hash is malformed")
        for name in ("before_mode", "after_mode"):
            if item[name] is not None and (not isinstance(item[name], int) or not 0 <= item[name] <= 0o777):
                raise CliError("Plan proposed change mode is malformed")
        if item["operation"] == "delete":
            if item["after_sha256"] is not None or item["after_mode"] is not None:
                raise CliError("Plan delete operation has a staged file result")
            if item["before_sha256"] is None or item["before_mode"] is None:
                raise CliError("Plan delete operation has no existing-file baseline")
        elif item["after_sha256"] is None or item["after_mode"] is None:
            raise CliError("Plan proposed change has no staged result")
        if item["operation"] == "create" and (item["before_sha256"] is not None or item["before_mode"] is not None):
            raise CliError("Plan create operation has an existing-file baseline")
        if item["operation"] == "replace" and (item["before_sha256"] is None or item["before_mode"] is None):
            raise CliError("Plan replace operation has no existing-file baseline")
        identity = (item["root"], item["path"])
        if identity in proposed_paths:
            raise CliError("Plan contains a duplicate proposed change")
        proposed_paths.add(identity)
    return plan


def recheck_plan_fingerprints(plan: dict[str, Any]) -> None:
    for item in plan["fingerprints"]:
        path = safe_update_path(Path(plan["roots"][item["root"]]), item["path"])
        actual = file_sha256(path) if path.is_file() else None
        actual_mode = path.stat().st_mode & 0o777 if path.is_file() else None
        if actual != item["sha256"] or actual_mode != item["mode"]:
            raise CliError(f"Update refused: {item['root']}:{item['path']} changed after planning")
    for item in plan.get("foreign_skill_directories", []):
        path = Path(plan["roots"][item["root"]]).joinpath(item["path"])
        if not path.exists():
            raise CliError(f"Update refused: foreign skill collision disappeared after planning: {item['path']}")


def copy_plan_inputs_to_shadow(plan: dict[str, Any], shadow_roots: dict[str, Path]) -> None:
    current = {"target": Path(plan["target"]), "home": home_dir(), "codex_home": codex_home(), "pi_home": pi_home(),
               "freehand_home": freehand_home()}
    # Installed files spell roots as configured, so translate that spelling too, but only for a
    # planned root and only when it is absolute: a relative setting such as "." is not a path in text.
    live_roots = {
        name: current[name] if current[name].is_absolute() else Path(planned)
        for name, planned in plan["roots"].items()
    }
    for item in plan["fingerprints"]:
        if item["sha256"] is None:
            continue
        source = safe_update_path(Path(plan["roots"][item["root"]]), item["path"])
        destination = safe_update_path(shadow_roots[item["root"]], item["path"])
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)
        original = destination.read_bytes()
        translated = translate_root_paths(original, live_roots, shadow_roots)
        if translated != original:
            destination.write_bytes(translated)


def preserve_foreign_skill_collisions(plan: dict[str, Any], shadow_roots: dict[str, Path]) -> None:
    """Represent authenticated foreign top-level names without reading or copying their contents."""
    for item in plan.get("foreign_skill_directories", []):
        destination = safe_update_path(shadow_roots[item["root"]], item["path"])
        destination.mkdir(parents=True, exist_ok=True)


def prepare_owned_skills(plan: dict[str, Any], shadow_roots: dict[str, Path]) -> set[tuple[str, str]]:
    inventory = plan["installation"].get("managed_files", [])
    grouped: dict[tuple[str, str], list[dict[str, str]]] = {}
    for item in inventory:
        if not isinstance(item, dict) or set(item) != {"root", "path", "sha256"}:
            raise CliError("Installation managed-file inventory is malformed")
        parts = Path(item["path"]).parts
        if len(parts) < 4 or (parts[0], parts[1]) not in {(".agents", "skills"), (".claude", "skills")}:
            continue
        prefix = Path(*parts[:3]).as_posix()
        grouped.setdefault((item["root"], prefix), []).append(item)
    preserved: set[tuple[str, str]] = set()
    for (root_name, prefix), items in grouped.items():
        source_root = Path(plan["roots"][root_name])
        actual_root = safe_update_path(source_root, prefix)
        recorded = {item["path"]: item["sha256"] for item in items}
        current: dict[str, str] = {}
        if actual_root.is_dir():
            for checked in inventory_files(source_root, actual_root):
                relative = checked.relative_to(source_root)
                current[relative.as_posix()] = file_sha256(checked)
        shadow_skill = safe_update_path(shadow_roots[root_name], prefix)
        if prefix.startswith(".claude/skills/"):
            # Claude's tree is a derived runtime adapter, not a customization surface.
            # Removing the staged copy forces the candidate installer to regenerate it
            # from the effective canonical skill bytes.
            if shadow_skill.exists():
                shutil.rmtree(shadow_skill)
        elif current == recorded:
            # Unchanged: the staged install writes it again, a bundled skill from the release and a
            # pack skill from its copy (install_arguments_from_manifest passes --pack NAME).
            if shadow_skill.exists():
                shutil.rmtree(shadow_skill)
        else:
            preserved.add((root_name, prefix))
    return preserved


def retain_customized_skill_baselines(
    plan: dict[str, Any], shadow_roots: dict[str, Path], preserved: set[tuple[str, str]]
) -> None:
    if not preserved:
        return
    state_root = shadow_roots["home"] if plan["scope"] == "global" else shadow_roots["target"]
    state = load_state(state_root)
    installation = state.get("installation")
    if not isinstance(installation, dict):
        raise CliError("Staged installer did not write an installation manifest")
    new_inventory = installation.get("managed_files", [])
    kept_new = [
        item for item in new_inventory
        if not any(item.get("root") == root_name and item.get("path", "").startswith(prefix + "/") for root_name, prefix in preserved)
    ]
    prior = plan["installation"].get("managed_files", [])
    kept_prior = [
        item for item in prior
        if any(item.get("root") == root_name and item.get("path", "").startswith(prefix + "/") for root_name, prefix in preserved)
    ]
    installation["managed_files"] = [*kept_new, *kept_prior]
    atomic_write(state_path(state_root), json.dumps(state, indent=2, ensure_ascii=False) + "\n")


def retain_reconstructed_skill_baselines(plan: dict[str, Any], shadow_roots: dict[str, Path]) -> None:
    reconstructed = any(
        isinstance(warning, str) and warning.startswith("Pre-manifest installation choices were reconstructed")
        for warning in plan["migration_warnings"]
    )
    if not reconstructed or not plan["installation"]["capabilities"].get("skills"):
        return
    state_root = shadow_roots["home"] if plan["scope"] == "global" else shadow_roots["target"]
    state = load_state(state_root)
    installation = state.get("installation")
    if not isinstance(installation, dict):
        raise CliError("Staged installer did not write an installation manifest")
    inventory = installation.get("managed_files", [])
    existing = {
        (item.get("root"), item.get("path"))
        for item in inventory
        if isinstance(item, dict)
    }
    for item in plan["fingerprints"]:
        parts = Path(item["path"]).parts
        identity = (item["root"], item["path"])
        if (
            item["sha256"] is not None
            and len(parts) >= 4
            and tuple(parts[:2]) == (".agents", "skills")
            and identity not in existing
        ):
            inventory.append({"root": item["root"], "path": item["path"], "sha256": item["sha256"]})
            existing.add(identity)
    installation["managed_files"] = sorted(inventory, key=lambda item: (item["root"], item["path"]))
    atomic_write(state_path(state_root), json.dumps(state, indent=2, ensure_ascii=False) + "\n")


def seed_reconstructed_installation(plan: dict[str, Any], shadow_roots: dict[str, Path]) -> None:
    """Give the staged installer authenticated legacy ownership before it reconciles skills."""
    reconstructed = any(
        isinstance(warning, str) and warning.startswith("Pre-manifest installation choices were reconstructed")
        for warning in plan["migration_warnings"]
    )
    if not reconstructed:
        return
    state_root = shadow_roots["home"] if plan["scope"] == "global" else shadow_roots["target"]
    state = load_state(state_root)
    state["schema_version"] = 1
    state["installation"] = plan["installation"]
    atomic_write(state_path(state_root), json.dumps(state, indent=2, ensure_ascii=False) + "\n")


def install_arguments_from_manifest(plan: dict[str, Any], shadow_target: Path) -> list[str]:
    installation = plan["installation"]
    arguments = ["install", "--agent", ",".join(installation["agents"])]
    if plan["scope"] == "global":
        arguments.append("--global")
    else:
        arguments += ["--target", str(shadow_target)]
    for profile in installation["profiles"]:
        arguments += ["--profile", profile]
    if not installation["include_core"]:
        arguments.append("--profile-only")
    if installation["assemble_only"]:
        arguments.append("--assemble-only")
    safety_values = set(installation["safety"].values())
    if len(safety_values) > 1:
        raise CliError("Update cannot reproduce mixed native safety settings; reinstall each scope explicitly")
    if safety_values:
        arguments += ["--safety", next(iter(safety_values))]
    operator = installation["operator"]
    arguments += ["--operator-name", operator["name"], "--operator-role", operator["role"], "--operator-bio", operator["bio"]]
    tracker = installation["tracker"]
    arguments += ["--tracker", tracker["name"], "--tracker-writes", tracker["writes"]]
    capabilities = installation["capabilities"]
    if capabilities.get("skills"):
        arguments.append("--with-skills")
    for name in capabilities.get("mcp", []):
        arguments += ["--with-mcp", name]
    if capabilities.get("handoff_hooks"):
        arguments.append("--with-handoff-hooks")
    if capabilities.get("ui_design_hook"):
        arguments.append("--with-ui-design-hook")
    if capabilities.get("memory_startup"):
        arguments.append("--with-memory-startup")
    elif "memory_startup" in capabilities:
        arguments.append("--without-memory-startup")
    if capabilities.get("hooks"):
        arguments.append("--with-hooks")
    # The staged install rebuilds each pack from its copy in the shadow target, which brings back
    # the unchanged pack skills that prepare_owned_skills took out of the shadow.
    for record in installation.get("packs", []):
        arguments += ["--pack", record["name"]]
    # No --with-guard: the staged install would pin a policy written with shadow paths, whose hash no
    # longer matches once the paths are translated back. The guard's policy and hooks carry over as
    # they are; a selected guard only gets the release's guard.py and guard_core.py.
    return arguments


def shadow_files(root: Path) -> dict[str, tuple[bytes, int]]:
    result: dict[str, tuple[bytes, int]] = {}
    for path in root.rglob("*"):
        relative = path.relative_to(root)
        checked = safe_update_path(root, relative)
        if (
            checked.is_file()
            and ".git" not in relative.parts
            and not re.search(r"\.bak\.\d{8}-\d{6}(?:\.\d+)?$", checked.name)
        ):
            result[relative.as_posix()] = (checked.read_bytes(), checked.stat().st_mode & 0o777)
    return result


def translate_root_paths(
    content: bytes,
    source_roots: dict[str, str | Path],
    destination_roots: dict[str, str | Path],
) -> bytes:
    try:
        text = content.decode("utf-8")
    except UnicodeDecodeError:
        return content
    # One destination per source spelling, chosen in a fixed order: a global plan's target root
    # is HOME itself, and a set of pairs would pick the shadow target or HOME at random, so plan
    # and apply (separate processes) could disagree. HOME and the client roots win over target.
    replacements: dict[str, str] = {}
    order = sorted(source_roots, key=lambda name: name == "target")
    for root_name in order:
        source_root = Path(source_roots[root_name])
        if not source_root.is_absolute():
            continue  # "." or "pi" would rewrite ordinary text, not a path
        destination_root = Path(destination_roots[root_name])
        resolved_source = source_root.resolve()
        for old, new in (
            (str(source_root), str(destination_root)),
            (str(resolved_source), str(destination_root)),
            (source_root.as_posix(), destination_root.as_posix()),
            (resolved_source.as_posix(), destination_root.as_posix()),
        ):
            replacements.setdefault(old, new)
            replacements.setdefault(json.dumps(old, ensure_ascii=False)[1:-1], json.dumps(new, ensure_ascii=False)[1:-1])
            # JSON written with the default ensure_ascii spells non-ASCII as \uXXXX escapes. Only an
            # old path that actually has escapes gets that pair; otherwise it would compete with
            # the literal pair for the same text.
            escaped = json.dumps(old)[1:-1]
            if escaped != json.dumps(old, ensure_ascii=False)[1:-1]:
                replacements.setdefault(escaped, json.dumps(new)[1:-1])
    for old, new in sorted(replacements.items(), key=lambda item: (-len(item[0]), item[0])):
        text = text.replace(old, new)
    return text.encode("utf-8")


def translate_hook_configuration(content: bytes, source_roots: dict[str, Path], destination_roots: dict[str, str]) -> bytes:
    """Translate owned launcher argv before quoting for its destination shell."""
    original = json.loads(content)
    translated = json.loads(translate_root_paths(content, source_roots, destination_roots))
    def visit(before: Any, after: Any) -> None:
        if isinstance(before, dict) and isinstance(after, dict):
            command = before.get("command")
            if isinstance(command, str) and managed_hook_name(command) is not None:
                words = [word.strip('"') for word in shlex.split(command, posix=os.name != "nt")]
                after["command"] = native_command(*[
                    translate_root_paths(word.encode("utf-8"), source_roots, destination_roots).decode("utf-8")
                    for word in words
                ])
            for key in before:
                visit(before[key], after[key])
        elif isinstance(before, list) and isinstance(after, list):
            for old, new in zip(before, after):
                visit(old, new)
    visit(original, translated)
    return (json.dumps(translated, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def refresh_translated_statusline_hashes(
    plan: dict[str, Any], translated_files: dict[str, dict[str, tuple[bytes, int]]]
) -> None:
    """Make statusline ownership hashes describe final, path-translated file bytes."""
    home_files = translated_files.get("home", {})
    state_entry = home_files.get(".agentsmith/state.json")
    if state_entry is None:
        return
    content, mode = state_entry
    try:
        state = json.loads(content.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise CliError("Staged home state is not valid UTF-8 JSON") from exc
    ownership = state.get("native_statuslines", {}) if isinstance(state, dict) else {}
    claude = ownership.get("claude", {}) if isinstance(ownership, dict) else {}
    recorded_files = claude.get("files", {}) if isinstance(claude, dict) else {}
    if not isinstance(recorded_files, dict):
        return
    home_root = Path(plan["roots"]["home"])
    changed = False
    for raw_path, recorded_hash in list(recorded_files.items()):
        if not isinstance(raw_path, str) or not isinstance(recorded_hash, str):
            continue
        try:
            relative = Path(raw_path).relative_to(home_root).as_posix()
        except ValueError:
            continue
        translated = home_files.get(relative)
        if translated is None:
            continue
        final_hash = hashlib.sha256(translated[0]).hexdigest()
        if final_hash != recorded_hash:
            recorded_files[raw_path] = final_hash
            changed = True
    if changed:
        home_files[".agentsmith/state.json"] = (
            (json.dumps(state, indent=2, ensure_ascii=False) + "\n").encode("utf-8"),
            mode,
        )


def selected_global_agent(agent_id: str, installation: dict[str, Any]) -> bool:
    """A newer user-level rules file is an update surface only for a global install that selected its agent."""
    if not installation:  # a rollback receipt is checked against its own recorded changes
        return True
    return installation.get("scope") == "global" and agent_id in installation.get("agents", [])


def allowed_update_path(root_name: str, relative: str, installation: dict[str, Any]) -> bool:
    path = Path(relative)
    if ".." in path.parts or path.is_absolute():
        return False
    if root_name == "target":
        exact = {
            "AGENTS.md", "CLAUDE.md", ".harness/verify.conf", ".aider.conf.yml", ".goosehints",
            ".gemini/settings.json", ".continue/rules/agentsmith.md", ".mcp.json", ".codex/config.toml",
            *RUNTIME_FILES, ".agentsmith/autonomous-run.py", ".agentsmith/state.json",
        }
        if not installation or "claude" in installation["agents"] and (
            not installation.get("assemble_only") or "memory_startup" in installation.get("capabilities", {})
        ):
            # Project hooks and, since 0.5.0, a project install's Claude default mode.
            exact.add(".claude/settings.json")
        if not installation or "memory_startup" in installation.get("capabilities", {}):
            if not installation or "codex" in installation["agents"]:
                exact.add(".codex/hooks.json")
        if installation:
            exact |= project_profile_paths(installation)
            if installation.get("packs"):
                exact.add(".agentsmith/packs.lock.json")
                if any(relative.startswith(f".agentsmith/packs/{record['name']}/") for record in installation["packs"]):
                    return True
        elif re.fullmatch(r"\.agentsmith/profiles/[a-z0-9][a-z0-9_-]{0,63}\.md", relative):
            return True
        prefixes = (".harness/templates/", ".agents/skills/", ".claude/skills/")
        return relative in exact or relative.startswith(prefixes) or runtime_data_path(relative)
    if root_name == "home":
        return (
            relative in {".agentsmith/state.json", *RUNTIME_FILES}
            or runtime_data_path(relative)
            or relative in {".claude/CLAUDE.md", ".claude/settings.json"}
            or (relative == ".config/opencode/AGENTS.md" and selected_global_agent("opencode", installation))
            or bool(re.fullmatch(r"\.claude/agentsmith-statusline(?:-\d+)?\.(?:py|ps1)", relative))
            or relative.startswith((".agents/skills/", ".claude/skills/"))
        )
    if root_name == "codex_home":
        return relative in {"AGENTS.md", "config.toml", "hooks.json"}
    if root_name == "pi_home":
        return relative == "AGENTS.md" and selected_global_agent("pi", installation)
    if root_name == "freehand_home":
        # config.json holds the person's own FreeHand settings; an update never rewrites it.
        return relative == "AGENTS.md" and selected_global_agent("freehand", installation)
    return False


def runtime_data_path(relative: str) -> bool:
    """A path where a release may put runtime data (runtime_data_sources), even one this version lacks."""
    return bool(re.fullmatch(
        rf"\.agentsmith/(?:{BUNDLED_FOLDER}/(?:core|profiles|skills)/.+|config/verify-presets/[^/]+\.conf"
        r"|templates/[^/]+\.(?:md|json)|config/(?:statusline\.py|mcp\.example\.json))",
        relative,
    ))


def trusted_stage_install(
    checkout: Path,
    release_version: str,
    arguments: list[str],
    shadow_env: dict[str, str],
) -> None:
    """Run today's trusted installer logic against data files from a candidate release."""
    global ROOT, BUNDLED_ROOT, REGISTRY_PATH, VERSION
    prior_root, prior_bundled, prior_registry, prior_version = ROOT, BUNDLED_ROOT, REGISTRY_PATH, VERSION
    prior_environment = {name: os.environ.get(name) for name in shadow_env}
    output, errors = io.StringIO(), io.StringIO()
    try:
        ROOT = checkout
        BUNDLED_ROOT = checkout / BUNDLED_FOLDER if (checkout / BUNDLED_FOLDER).is_dir() else checkout
        REGISTRY_PATH = checkout / "config" / "agents.json"
        VERSION = release_version
        os.environ.update(shadow_env)
        parsed = parser().parse_args(arguments)
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
            result = cmd_install(parsed)
        if result:
            raise CliError(f"Trusted staged installer returned {result}")
    except Exception as exc:
        detail = (output.getvalue() + errors.getvalue()).strip()[-1000:]
        suffix = f"\n{detail}" if detail else ""
        raise CliError(f"Trusted planning install failed before real files changed: {exc}{suffix}") from exc
    finally:
        ROOT, BUNDLED_ROOT, REGISTRY_PATH, VERSION = prior_root, prior_bundled, prior_registry, prior_version
        for name, value in prior_environment.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


def stage_planned_update(
    plan: dict[str, Any], temporary_root: Path, *, execute_candidate: bool
) -> tuple[Path, list[tuple[str, str, bytes | None, int | None]]]:
    checkout = checkout_planned_release(plan["remote"], plan["release"], temporary_root / "release")
    check_candidate_effects(checkout, plan["installation"])
    shadow_roots = {
        "target": temporary_root / "target",
        "home": temporary_root / "home",
        "codex_home": temporary_root / "codex-home",
        "pi_home": temporary_root / "pi-home",
        "freehand_home": temporary_root / "freehand-home",
    }
    for root in shadow_roots.values():
        root.mkdir(parents=True, exist_ok=True)
    copy_plan_inputs_to_shadow(plan, shadow_roots)
    seed_reconstructed_installation(plan, shadow_roots)
    preserved_skills = prepare_owned_skills(plan, shadow_roots)
    preserve_foreign_skill_collisions(plan, shadow_roots)
    shadow_env = {
        "HOME": str(shadow_roots["home"]),
        "USERPROFILE": str(shadow_roots["home"]),
        "CODEX_HOME": str(shadow_roots["codex_home"]),
        # Without these, a staged install would write the user's real Pi or FreeHand folder.
        "PI_CODING_AGENT_DIR": str(shadow_roots["pi_home"]),
        "FREEHAND_HOME": str(shadow_roots["freehand_home"]),
        "GIT_TERMINAL_PROMPT": "0",
    }
    install_arguments = install_arguments_from_manifest(plan, shadow_roots["target"])
    if execute_candidate:
        candidate_env = {
            name: os.environ[name]
            for name in (
                "PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "COMSPEC", "TEMP", "TMP", "TMPDIR",
                "LANG", "LC_ALL", "PYTHONIOENCODING",
            )
            if name in os.environ
        }
        install = subprocess.run(
            [sys.executable, str(checkout / "agentsmith.py"), *install_arguments],
            text=True, encoding="utf-8", errors="replace",
            capture_output=True,
            check=False,
            timeout=120,
            env={**candidate_env, **shadow_env, "PYTHONIOENCODING": "utf-8"},
        )
        if install.returncode:
            detail = (install.stdout + install.stderr).strip()[-1000:]
            raise CliError(f"Staged release install failed before real files changed:\n{detail}")
    else:
        trusted_stage_install(checkout, plan["release"]["version"], install_arguments, shadow_env)
    retain_customized_skill_baselines(plan, shadow_roots, preserved_skills)
    retain_reconstructed_skill_baselines(plan, shadow_roots)
    # The Pi shadow folder always exists so a candidate never reaches the real one, but it maps
    # back to a live root only when the plan has one.
    planned_shadow = {name: shadow_roots[name] for name in plan["roots"]}
    translated_files: dict[str, dict[str, tuple[bytes, int]]] = {}
    for root_name, shadow_root in shadow_roots.items():
        translated_files[root_name] = {}
        for relative, (content, mode) in shadow_files(shadow_root).items():
            if root_name not in plan["roots"] or not allowed_update_path(root_name, relative, plan["installation"]):
                raise CliError(f"Release attempted an update outside the managed surface: {root_name}:{relative}")
            is_hook_configuration = relative in {".claude/settings.json", ".codex/hooks.json", "hooks.json"}
            translated_files[root_name][relative] = (
                translate_hook_configuration(content, planned_shadow, plan["roots"]) if is_hook_configuration else translate_root_paths(content, planned_shadow, plan["roots"]),
                mode,
            )
    refresh_translated_statusline_hashes(plan, translated_files)
    proposed: list[tuple[str, str, bytes | None, int | None]] = []
    owned_by_project = project_profile_paths(plan["installation"]) if plan["scope"] == "project" else set()
    for root_name, files in translated_files.items():
        for relative, (content, mode) in files.items():
            actual = safe_update_path(Path(plan["roots"][root_name]), relative)
            if actual.exists() and not actual.is_file():
                raise CliError(f"Update refused to replace non-file path {actual}")
            current = actual.read_bytes() if actual.is_file() else None
            current_mode = actual.stat().st_mode & 0o777 if actual.is_file() else None
            if root_name == "target" and relative in owned_by_project and (current, current_mode) != (content, mode):
                raise CliError(f"Release attempted to change the project-owned profile {relative}")
            if current != content or current_mode != mode:
                proposed.append((root_name, relative, content, mode))
    staged_paths = {
        (root_name, relative)
        for root_name, files in translated_files.items()
        for relative in files
    }
    for item in plan["fingerprints"]:
        identity = (item["root"], item["path"])
        if (
            item["sha256"] is not None
            and item["path"].startswith(".claude/skills/")
            and identity not in staged_paths
        ):
            # The adapter is derived, so an authenticated live file absent from
            # the regenerated tree is planned as a rollback-backed deletion.
            proposed.append((item["root"], item["path"], None, None))
    proposed.sort(key=lambda item: (item[0], item[1]))
    return checkout, proposed


def proposed_change_manifest(
    plan: dict[str, Any], proposed: list[tuple[str, str, bytes | None, int | None]]
) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for root_name, relative, content, mode in proposed:
        actual = safe_update_path(Path(plan["roots"][root_name]), relative)
        existed = actual.is_file()
        before = actual.read_bytes() if existed else None
        result.append({
            "root": root_name,
            "path": relative,
            "operation": "delete" if content is None else ("replace" if existed else "create"),
            "before_sha256": hashlib.sha256(before).hexdigest() if before is not None else None,
            "before_mode": actual.stat().st_mode & 0o777 if existed else None,
            "after_sha256": hashlib.sha256(content).hexdigest() if content is not None else None,
            "after_mode": mode,
        })
    return result


def proposal_mismatch_summary(expected: list[dict[str, Any]], actual: list[dict[str, Any]]) -> str:
    """Describe proposal drift without exposing staged file contents or hash values."""
    expected_by_path = {(item["root"], item["path"]): item for item in expected}
    actual_by_path = {(item["root"], item["path"]): item for item in actual}
    details: list[str] = []
    for identity in sorted(expected_by_path.keys() | actual_by_path.keys()):
        root_name, relative = identity
        if identity not in actual_by_path:
            details.append(f"missing {root_name}:{relative}")
            continue
        if identity not in expected_by_path:
            details.append(f"unexpected {root_name}:{relative}")
            continue
        changed = sorted(
            field for field in expected_by_path[identity]
            if expected_by_path[identity][field] != actual_by_path[identity].get(field)
        )
        if changed:
            details.append(f"changed {root_name}:{relative} ({', '.join(changed)})")
    return "; ".join(details) or "proposal ordering differs"


def validate_post_update_health(plan: dict[str, Any]) -> None:
    installation = plan["installation"]
    state_root = Path(plan["roots"]["home"] if plan["scope"] == "global" else plan["roots"]["target"])
    installed = validate_installation_manifest(load_update_state(state_root))
    for field in (
        "scope", "agents", "profiles", "include_core", "assemble_only", "safety", "operator", "tracker",
        "capabilities", "packs",
    ):
        if installed.get(field) != installation.get(field):
            raise CliError(f"Post-update health check failed: installation manifest changed {field}")
    if installed.get("installed_version") != plan["release"]["version"]:
        raise CliError("Post-update health check failed: installed runtime version does not match the release")
    if installed.get("source") != {
        "release": plan["release"]["tag"],
        "commit": plan["release"]["commit"],
    }:
        raise CliError("Post-update health check failed: installed source identity does not match the release")

    for item in plan["proposed_changes"]:
        path = safe_update_path(Path(plan["roots"][item["root"]]), item["path"])
        actual_hash = file_sha256(path) if path.is_file() else None
        actual_mode = path.stat().st_mode & 0o777 if path.is_file() else None
        if actual_hash != item["after_sha256"] or actual_mode != item["after_mode"]:
            raise CliError(f"Post-update health check failed: {item['root']}:{item['path']} does not match the plan")

    target = Path(plan["roots"]["target"])
    instruction_paths: list[Path] = []
    if plan["scope"] == "global":
        for agent_id, (root_name, relative) in GLOBAL_INSTRUCTION_TARGETS.items():
            if agent_id in installation["agents"]:
                instruction_paths.append(Path(plan["roots"][root_name]) / relative)
    else:
        instruction_paths.append(target / "AGENTS.md")
        if "claude" in installation["agents"]:
            instruction_paths.append(target / "CLAUDE.md")
    for path in instruction_paths:
        if not path.is_file() or not managed_markers(path.read_text(encoding="utf-8", errors="replace")):
            raise CliError(f"Post-update health check failed: managed instructions are missing or malformed in {path}")

    capabilities = installation["capabilities"]
    reconstructed = any(
        isinstance(warning, str) and warning.startswith("Pre-manifest installation choices were reconstructed")
        for warning in plan["migration_warnings"]
    )
    if reconstructed:
        observed_skills = detected_skill_capability(target, plan["scope"], installation["agents"])
        if observed_skills and not capabilities.get("skills"):
            raise CliError("Post-update health check failed: installed skill evidence was omitted from the manifest")
        managed_mcp = managed_mcp_names(target, plan["scope"], installation["agents"])
        if managed_mcp - set(capabilities.get("mcp", [])):
            raise CliError("Post-update health check failed: installed MCP evidence was omitted from the manifest")
    runtime_root = Path(plan["roots"]["home"]) if plan["scope"] == "global" else target
    needs_runtime = plan["scope"] == "project" or capabilities.get("handoff_hooks") or capabilities.get("ui_design_hook") or capabilities.get("memory_startup")
    runtime = runtime_root / ".agentsmith" / "agentsmith.py"
    if needs_runtime:
        required_payloads = list(RUNTIME_FILES)
        if plan["scope"] == "project" and "software-dev" in installation["profiles"]:
            required_payloads.extend(AUTONOMOUS_PAYLOADS)
        for relative in required_payloads:
            if not safe_update_path(runtime_root, relative).is_file():
                raise CliError(f"Post-update health check failed: managed runtime file is missing: {relative}")
        declared = re.search(
            r'^VERSION = "([^"]+)"$', runtime.read_text(encoding="utf-8", errors="replace"), re.MULTILINE
        )
        if not declared or declared.group(1) != plan["release"]["version"]:
            raise CliError("Post-update health check failed: managed runtime did not reach the planned version")

    if capabilities.get("skills"):
        skill_root = Path(plan["roots"]["home"]) if plan["scope"] == "global" else target
        inventory_root = "home" if plan["scope"] == "global" else "target"
        required_roots = [(skill_root / ".agents" / "skills", ".agents/skills/")]
        if "claude" in installation["agents"]:
            required_roots.append((skill_root / ".claude" / "skills", ".claude/skills/"))
        inventory = installed.get("managed_files", [])
        if not inventory or any(
            not safe_update_path(Path(plan["roots"][item["root"]]), item["path"]).is_file()
            for item in inventory
        ):
            raise CliError("Post-update health check failed: managed skill inventory is missing a file")
        for root, prefix in required_roots:
            owned = [
                item for item in inventory
                if item.get("root") == inventory_root
                and isinstance(item.get("path"), str)
                and item["path"].startswith(prefix)
                and item["path"].endswith("/SKILL.md")
            ]
            if not root.is_dir() or not owned:
                raise CliError(f"Post-update health check failed: managed skill inventory is missing for {prefix}")
            if any(
                not safe_update_path(Path(plan["roots"][item["root"]]), item["path"]).is_file()
                for item in owned
            ):
                raise CliError(f"Post-update health check failed: managed skill inventory is stale for {prefix}")
        if "claude" in installation["agents"]:
            canonical_names = {
                Path(item["path"]).parts[2]
                for item in inventory
                if item.get("root") == inventory_root
                and isinstance(item.get("path"), str)
                and len(Path(item["path"]).parts) >= 4
                and tuple(Path(item["path"]).parts[:2]) == (".agents", "skills")
            }
            for name in canonical_names:
                canonical = skill_root / ".agents" / "skills" / name
                adapter = skill_root / ".claude" / "skills" / name
                if directory_snapshot(canonical, skill_root) != directory_snapshot(adapter, skill_root):
                    raise CliError(
                        f"Post-update health check failed: Claude skill adapter diverges from canonical skill {name}"
                    )

    requested_mcp = set(capabilities.get("mcp", []))
    if requested_mcp and plan["scope"] == "global":
        raise CliError("Post-update health check failed: global MCP ownership is not supported")
    if requested_mcp:
        rows = {row["id"]: row for row in compatibility_rows(installation["agents"])}
        for agent_id in installation["agents"]:
            if agent_id not in {"claude", "codex"}:
                continue
            mcp = inspect_mcp(agent_id, rows[agent_id], target)
            if not requested_mcp.issubset(set(mcp["managed_names"])):
                raise CliError(f"Post-update health check failed: managed MCP is incomplete for {agent_id}")

    if capabilities.get("handoff_hooks") or capabilities.get("ui_design_hook"):
        for agent_id in set(installation["agents"]) & {"claude", "codex"}:
            config = Path(plan["roots"]["home"]) / ".claude" / "settings.json" if agent_id == "claude" else Path(plan["roots"]["codex_home"]) / "hooks.json"
            commands, parse_state = hook_commands(config)
            if parse_state != "parsed":
                raise CliError(f"Post-update health check failed: hook configuration is {parse_state} for {agent_id}")
            if capabilities.get("handoff_hooks") and not any(
                str(runtime) in command and "hook handoff-on-keyword" in command for command in commands
            ):
                raise CliError(f"Post-update health check failed: handoff hook is missing for {agent_id}")
            if capabilities.get("ui_design_hook") and not any(
                str(runtime) in command and "hook ui-design-reminder" in command for command in commands
            ):
                raise CliError(f"Post-update health check failed: UI design hook is missing for {agent_id}")

    for agent_id in installation["agents"]:
        if agent_id not in {"claude", "codex"}:
            continue
        if plan["scope"] == "global":
            config = home_dir() / ".claude/settings.json" if agent_id == "claude" else codex_home() / "hooks.json"
        else:
            config = target / (".claude/settings.json" if agent_id == "claude" else ".codex/hooks.json")
        commands, _ = hook_commands(config)
        active = any(managed_hook_name(command) == "memory-startup" for command in commands)
        if active != bool(capabilities.get("memory_startup")):
            raise CliError(f"Post-update health check failed: startup recall selection and registration disagree for {agent_id} (selected={bool(capabilities.get('memory_startup'))}, detected={active}, handlers={len(commands)})")

    if capabilities.get("hooks"):
        hook_dir = subprocess.run(
            ["git", "-C", str(target), "rev-parse", "--git-path", "hooks"],
            text=True, encoding="utf-8", errors="replace",
            capture_output=True,
            check=False,
        )
        if hook_dir.returncode:
            raise CliError("Post-update health check failed: managed Git hook target is not a repository")
        resolved = Path(hook_dir.stdout.strip())
        if not resolved.is_absolute():
            resolved = target / resolved
        pre_commit = resolved / "pre-commit"
        text = pre_commit.read_text(encoding="utf-8", errors="replace") if pre_commit.is_file() else ""
        if str(runtime) not in text or "hook git-pre-commit" not in text:
            raise CliError("Post-update health check failed: managed Git pre-commit hook is missing or stale")

    if not installation["assemble_only"]:
        for agent_id, expected_safety in installation["safety"].items():
            claude_root = target if plan["scope"] == "project" else None
            if inspect_safety(agent_id, expected=expected_safety, claude_root=claude_root)["state"] != expected_safety:
                raise CliError(f"Post-update health check failed: native safety does not match the manifest for {agent_id}")

    if "effects" in installed and installed["effects"] != capability_effects(installation["capabilities"]):
        raise CliError("Post-update health check failed: capability effects require reviewed selection")


def prepare_restoration(
    changes: list[dict[str, Any]], roots: dict[str, str], backup_root: Path
) -> list[tuple[Path, bytes | None, int | None]]:
    seen: set[tuple[str, str]] = set()
    prepared: list[tuple[Path, bytes | None, int | None]] = []
    for change in reversed(changes):
        identity = (change["root"], change["path"])
        if identity in seen:
            raise CliError(f"Rollback receipt contains a duplicate change path: {change['root']}:{change['path']}")
        seen.add(identity)
        path = safe_update_path(Path(roots[change["root"]]), change["path"])
        if change["existed"]:
            backup_path = safe_update_path(backup_root, Path(change["root"]) / change["path"])
            if not backup_path.is_file():
                raise CliError(f"Rollback backup is missing for {change['root']}:{change['path']}")
            try:
                content = backup_path.read_bytes()
            except OSError as exc:
                raise CliError(f"Cannot read rollback backup for {change['root']}:{change['path']}: {exc}") from exc
            if hashlib.sha256(content).hexdigest() != change["before_sha256"]:
                raise CliError(f"Rollback backup hash mismatch for {change['root']}:{change['path']}")
            prepared.append((path, content, change["before_mode"]))
        else:
            if path.is_dir():
                raise CliError(f"Rollback refused to remove unexpected directory {path}")
            prepared.append((path, None, None))
    return prepared


def restore_changes(changes: list[dict[str, Any]], roots: dict[str, str], backup_root: Path) -> None:
    prepared = prepare_restoration(changes, roots, backup_root)
    for path, content, mode in prepared:
        if content is not None:
            if mode is None:
                raise CliError(f"Rollback restoration mode is missing for {path}")
            atomic_write_bytes(path, content, mode)
        elif path.exists():
            path.unlink()


def cmd_update_apply(args: argparse.Namespace) -> int:
    if getattr(sys, "frozen", False):
        raise CliError("update apply starts the new release's Python files, which the standalone build cannot do. "
                       "Download the build of the next release and use it in place of this one: "
                       "https://github.com/PromptPartner/agentsmith/releases/latest")
    plan_path = Path(args.plan).expanduser().resolve()
    plan = validated_plan(plan_path)
    recheck_plan_fingerprints(plan)
    update_home = home_dir().resolve()
    receipt_root = safe_update_path(update_home, ".agentsmith/update-receipts")
    update_id = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ-") + plan["integrity"][-12:]
    backup_root = safe_update_path(update_home, Path(".agentsmith/update-backups") / update_id)
    changes: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="agentsmith-apply-") as temporary:
        temporary_root = Path(temporary)
        checkout, proposed = stage_planned_update(plan, temporary_root, execute_candidate=True)
        actual_proposal = proposed_change_manifest(plan, proposed)
        if actual_proposal != plan["proposed_changes"]:
            detail = proposal_mismatch_summary(plan["proposed_changes"], actual_proposal)
            raise CliError(
                "Update refused: staged managed changes do not match the authenticated plan: " + detail
            )
        if plan["scope"] == "global":
            global_instruction_destinations(plan["installation"]["agents"])  # re-check just before writing
        try:
            for root_name, relative, content, mode in proposed:
                actual = safe_update_path(Path(plan["roots"][root_name]), relative)
                existed = actual.is_file()
                before_content = actual.read_bytes() if existed else b""
                before_mode = actual.stat().st_mode & 0o777 if existed else None
                if existed:
                    backup_path = safe_update_path(backup_root, Path(root_name) / relative)
                    backup_path.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(actual, backup_path)
                if content is None:
                    if not existed:
                        raise CliError(f"Planned deletion target disappeared before apply: {root_name}:{relative}")
                    actual.unlink()
                else:
                    if mode is None:
                        raise CliError(f"Planned file mode is missing: {root_name}:{relative}")
                    atomic_write_bytes(actual, content, mode)
                changes.append({
                    "root": root_name,
                    "path": relative,
                    "existed": existed,
                    "before_sha256": hashlib.sha256(before_content).hexdigest() if existed else None,
                    "before_mode": before_mode,
                    "after_sha256": hashlib.sha256(content).hexdigest() if content is not None else None,
                    "after_mode": mode,
                })
            validate_post_update_health(plan)
            doctor_arguments = ["doctor", "--agent", ",".join(plan["installation"]["agents"]), "--strict"]
            doctor_arguments += ["--target", plan["target"]]
            doctor = subprocess.run(
                [sys.executable, str(checkout / "agentsmith.py"), *doctor_arguments],
                text=True, encoding="utf-8", errors="replace",
                capture_output=True,
                check=False,
                timeout=120,
                env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "PYTHONIOENCODING": "utf-8"},
            )
            if doctor.returncode:
                raise CliError(f"Post-update doctor failed:\n{(doctor.stdout + doctor.stderr).strip()[-1000:]}")
        except Exception:
            restore_changes(changes, plan["roots"], backup_root)
            raise
    receipt: dict[str, Any] = {
        "schema_version": 1,
        "created_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "scope": plan["scope"],
        "plan_integrity": plan["integrity"],
        "release": plan["release"],
        "roots": plan["roots"],
        "backup_root": str(backup_root),
        "changes": changes,
    }
    receipt["integrity"] = plan_integrity(receipt, update_integrity_key(create=False))
    receipt_path = receipt_root / f"{update_id}.json"
    try:
        receipt_root.mkdir(parents=True, exist_ok=True)
        backup_root.mkdir(parents=True, exist_ok=True)
        receipt_root.chmod(0o700)
        backup_root.chmod(0o700)
        atomic_write(receipt_path, json.dumps(receipt, indent=2, ensure_ascii=False) + "\n")
    except Exception:
        restore_changes(changes, plan["roots"], backup_root)
        raise
    ok(f"applied {plan['release']['tag']} after fingerprint and health checks")
    say(f"rollback receipt: {receipt_path}")
    return 0


def cmd_update_rollback(args: argparse.Namespace) -> int:
    receipt_path = Path(args.receipt).expanduser().resolve()
    receipt = load_update_document(receipt_path, "receipt")
    allowed = {
        "schema_version", "created_at", "scope", "plan_integrity", "release", "roots",
        "backup_root", "changes", "integrity",
    }
    if set(receipt) != allowed or receipt["schema_version"] != 1:
        raise CliError("Rollback receipt has unsupported fields or schema")
    update_home = home_dir().resolve()
    expected_backup_parent = safe_update_path(update_home, ".agentsmith/update-backups")
    raw_backup_root = Path(receipt["backup_root"])
    try:
        backup_relative = raw_backup_root.relative_to(update_home)
    except ValueError as exc:
        raise CliError("Rollback receipt points outside the local update-backup directory") from exc
    backup_root = safe_update_path(update_home, backup_relative)
    if backup_root.parent != expected_backup_parent:
        raise CliError("Rollback receipt points outside the local update-backup directory")
    if receipt["scope"] not in {"project", "global"}:
        raise CliError("Rollback receipt scope is invalid")
    expected_home = str(home_dir().resolve())
    expected_codex = str(codex_home().resolve())
    if receipt["roots"].get("home") != expected_home or receipt["roots"].get("codex_home") != expected_codex:
        raise CliError("Rollback receipt does not match the current HOME and CODEX_HOME")
    # Receipts written before Pi support carry no pi_home root and cannot name one in a change.
    if "pi_home" in receipt["roots"] and receipt["roots"]["pi_home"] != str(pi_home().resolve()):
        raise CliError("Rollback receipt does not match the current PI_CODING_AGENT_DIR")
    if "freehand_home" in receipt["roots"] and receipt["roots"]["freehand_home"] != str(freehand_home().resolve()):
        raise CliError("Rollback receipt does not match the current FREEHAND_HOME")
    if receipt["scope"] == "global" and receipt["roots"].get("target") != expected_home:
        raise CliError("Global rollback receipt target does not match HOME")
    for change in receipt["changes"]:
        if not isinstance(change, dict) or set(change) != {
            "root", "path", "existed", "before_sha256", "before_mode", "after_sha256", "after_mode"
        }:
            raise CliError("Rollback receipt contains a malformed change")
        deletion = change["after_sha256"] is None and change["after_mode"] is None
        if not deletion and (
            not isinstance(change["after_sha256"], str)
            or not re.fullmatch(r"[0-9a-f]{64}", change["after_sha256"])
        ):
            raise CliError("Rollback receipt contains a malformed post-update hash")
        if not deletion and (
            not isinstance(change["after_mode"], int) or not 0 <= change["after_mode"] <= 0o777
        ):
            raise CliError("Rollback receipt contains a malformed post-update mode")
        if (change["after_sha256"] is None) != (change["after_mode"] is None):
            raise CliError("Rollback receipt contains a partial post-update file result")
        if not isinstance(change["existed"], bool):
            raise CliError("Rollback receipt contains a malformed existence flag")
        if change["existed"] and (
            not isinstance(change["before_sha256"], str)
            or not re.fullmatch(r"[0-9a-f]{64}", change["before_sha256"])
            or not isinstance(change["before_mode"], int)
            or not 0 <= change["before_mode"] <= 0o777
        ):
            raise CliError("Rollback receipt contains a malformed pre-update baseline")
        if not change["existed"] and (change["before_sha256"] is not None or change["before_mode"] is not None):
            raise CliError("Rollback receipt create operation has an existing-file baseline")
        if change["root"] not in receipt["roots"] or Path(change["path"]).is_absolute() or ".." in Path(change["path"]).parts:
            raise CliError("Rollback receipt contains an unsafe path")
        if not allowed_update_path(change["root"], change["path"], {}):
            raise CliError("Rollback receipt contains a path outside managed update surfaces")
        current = safe_update_path(Path(receipt["roots"][change["root"]]), change["path"])
        actual_hash = file_sha256(current) if current.is_file() else None
        actual_mode = current.stat().st_mode & 0o777 if current.is_file() else None
        if actual_hash != change["after_sha256"] or actual_mode != change["after_mode"]:
            raise CliError(f"Rollback refused: {change['root']}:{change['path']} changed after update")
    restore_changes(receipt["changes"], receipt["roots"], backup_root)
    ok(f"rolled back {len(receipt['changes'])} file(s) from {receipt_path}")
    return 0


def cmd_update_configure(args: argparse.Namespace) -> int:
    policy = {"auto_check": args.auto_check}
    root = home_dir().resolve()
    state = load_update_state(root)
    state["update_policy"] = policy
    atomic_write(state_path(root), json.dumps(state, indent=2, ensure_ascii=False) + "\n")
    if args.auto_check == "weekly":
        ok("weekly report-only update checks enabled; installation still requires 'update apply --plan'")
    else:
        ok("automatic update checks disabled")
    return 0


def maybe_report_automatic_update() -> None:
    try:
        state = load_state(home_dir().resolve())
        policy = state.get("update_policy")
        if not isinstance(policy, dict) or policy.get("auto_check") != "weekly":
            return
        now = dt.datetime.now(dt.timezone.utc)
        raw_attempt = policy.get("last_attempt_at")
        if isinstance(raw_attempt, str):
            try:
                last_attempt = dt.datetime.fromisoformat(raw_attempt)
            except ValueError:
                last_attempt = None
            if last_attempt and last_attempt.tzinfo and now - last_attempt < dt.timedelta(days=7):
                return
        policy = {**policy, "last_attempt_at": now.isoformat()}
        record_state(home_dir().resolve(), "update_policy", policy, dry_run=False)
        releases = stable_release_tags(OFFICIAL_REMOTE, timeout_seconds=3)
        if not releases:
            return
        latest, tag = releases[-1]
        current = tuple(int(part) for part in VERSION.split(".")) if re.fullmatch(r"\d+\.\d+\.\d+", VERSION) else (0, 0, 0)
        policy["last_checked_at"] = now.isoformat()
        record_state(home_dir().resolve(), "update_policy", policy, dry_run=False)
        if latest > current:
            say(f"update available: {tag}; run 'agentsmith update plan' when you want to inspect it")
    except (CliError, OSError) as exc:
        warn(f"weekly update check skipped: {exc}")


def reassemble_managed_targets(args: argparse.Namespace) -> None:
    """Refresh managed instructions in the installation scope selected for self-update."""
    target = Path(args.target or os.getcwd()).expanduser().resolve()
    roots = global_roots()
    global_candidates = [
        roots[root_name] / relative
        for root_name, relative in GLOBAL_INSTRUCTION_TARGETS.values()
        if roots[root_name].is_absolute()  # a relative Pi folder could name a project file
    ]
    project_candidates = [target / "AGENTS.md", target / "CLAUDE.md"]
    if args.global_mode:
        candidates = global_candidates
    elif args.target:
        candidates = project_candidates
    else:
        candidates = [*global_candidates, *project_candidates]
    refreshed = 0
    seen: set[Path] = set()
    for path in candidates:
        if path in seen or not path.exists():
            continue
        seen.add(path)
        text = path.read_text(encoding="utf-8", errors="replace")
        if not managed_markers(text):
            continue
        metadata = re.search(r"Generated\. Profiles: ([^.]+)\. core=(true|false)\.", text)
        if not metadata:
            warn(f"{path}: managed block has no generator metadata; rerun install with an explicit profile")
            continue
        profiles = [] if metadata.group(1) == "none" else metadata.group(1).split(",")
        profile_target = target if path in project_candidates else None
        try:
            resolve_profiles(profiles, profile_target)
        except CliError as exc:
            warn(f"{path}: profile(s) {', '.join(profiles)} cannot be assembled ({exc}); skipped")
            continue
        identity_sources = [target / "AGENTS.md", path] if path in project_candidates else [path]
        block = build_instructions(
            args, profiles, metadata.group(2) == "true", recover_identity(identity_sources), profile_target
        )
        if path in project_candidates:
            block = project_instruction_block(path, target, block)
        reconcile_markdown(path, block, force=False, dry_run=False)
        refreshed += 1
    if refreshed:
        ok(f"reassembled {refreshed} managed instruction target(s)")
    else:
        warn("no managed instruction targets found in the global locations or current project")


def validate_design_system_source(source: str | None) -> None:
    if not source or source in {"skip", "stub", "generate"}:
        return
    if not source.startswith("catalog:"):
        raise CliError("--design-system must be skip, stub, generate, or catalog:<slug>")
    slug = source.removeprefix("catalog:")
    if not re.fullmatch(r"[A-Za-z0-9._-]+", slug):
        raise CliError("catalog design-system slug may contain only letters, numbers, dot, underscore, and hyphen")


def scaffold_design_system(target: Path, source: str | None, *, dry_run: bool) -> None:
    if not source or source == "skip":
        return
    validate_design_system_source(source)
    destination = target / "DESIGN.md"
    if os.path.lexists(destination):
        ok("DESIGN.md already present; left unchanged")
        return
    if dry_run:
        say(f"DRY RUN — would scaffold {destination} from {source}")
        return
    if source.startswith("catalog:"):
        slug = source.removeprefix("catalog:")
        url = f"https://raw.githubusercontent.com/VoltAgent/awesome-design-md/main/design-md/{slug}/DESIGN.md"
        try:
            with urllib.request.urlopen(url, timeout=15) as response:
                payload = response.read()
            if not payload.strip():
                raise CliError(f"catalog:{slug} returned an empty DESIGN.md")
            atomic_write(destination, payload.decode("utf-8"))
            ok(f"added DESIGN.md from catalog:{slug}; review and adapt it to the project")
            return
        except (OSError, UnicodeError, urllib.error.URLError, CliError) as exc:
            warn(f"could not fetch catalog:{slug} ({exc}); using the bundled template")
    contained_copy(ROOT / "templates" / "design-system.md", destination)
    if source == "generate":
        ok("added DESIGN.md template; generate its contents with the project's approved design workflow")
    else:
        ok("added DESIGN.md template; fill in its TODOs")


def org_policy_install(args: argparse.Namespace, agents: list[str]) -> int:
    if agents != ["claude"]:
        raise CliError("--org-policy is Claude-only; select exactly --agent claude")
    configured = os.environ.get("HARNESS_ORG_DIR")
    if configured:
        org_dir = Path(configured).expanduser()
    elif os.name == "nt":
        org_dir = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "ClaudeCode"
    elif sys.platform == "darwin":
        org_dir = Path("/Library/Application Support/ClaudeCode")
    else:
        org_dir = Path("/etc/claude-code")
    instructions_path = org_dir / "CLAUDE.md"
    settings_path = org_dir / "managed-settings.json"
    state_file = org_dir / ".agentsmith-org-state.json"
    if args.uninstall:
        remove_managed_markdown(instructions_path, dry_run=args.dry_run)
        if state_file.exists() and settings_path.exists() and not args.dry_run:
            state = json.loads(state_file.read_text(encoding="utf-8"))
            settings = json.loads(settings_path.read_text(encoding="utf-8"))
            permissions = settings.setdefault("permissions", {})
            for key, prior in state.get("permissions", {}).items():
                if prior is None:
                    permissions.pop(key, None)
                else:
                    permissions[key] = prior
            if not permissions:
                settings.pop("permissions", None)
            backup(settings_path)
            if settings:
                atomic_write(settings_path, json.dumps(settings, indent=2, ensure_ascii=False) + "\n")
            else:
                settings_path.unlink()
            state_file.unlink()
        return 0
    profiles = csv(args.profile)
    recovery = recover_identity([instructions_path])
    block = build_instructions(args, profiles, True, recovery)
    reconcile_markdown(instructions_path, block, force=args.force, dry_run=args.dry_run)
    prior_settings: dict[str, Any] = {}
    if settings_path.exists():
        try:
            prior_settings = json.loads(settings_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise CliError(f"Refusing to modify invalid organization JSON {settings_path}: {exc}") from exc
    if not args.dry_run and not state_file.exists():
        previous_permissions = prior_settings.get("permissions", {})
        atomic_write(
            state_file,
            json.dumps(
                {"permissions": {key: previous_permissions.get(key) for key in ("disableBypassPermissionsMode", "disableAutoMode")}},
                indent=2,
            ) + "\n",
        )
    def harden(data: dict[str, Any]) -> None:
        permissions = data.setdefault("permissions", {})
        permissions["disableBypassPermissionsMode"] = "disable"
        permissions["disableAutoMode"] = "disable"
    merge_json(settings_path, harden, dry_run=args.dry_run)
    ok(f"Claude organization policy installed in {org_dir}")
    return 0


def guard_module() -> Any:
    """guard_install, which sits beside this file in the repository and in the installed runtime, and
    inside the standalone build. Found from this file's folder when agentsmith.py is loaded by path."""
    try:
        import guard_install
    except ImportError:
        here = str(Path(__file__).resolve().parent)
        if here in sys.path:
            raise
        sys.path.append(here)
        import guard_install
    return guard_install


def packs_module() -> Any:
    """packs, found like guard_install: beside this file, in the installed runtime, or in the build."""
    try:
        import packs
    except ImportError:
        here = str(Path(__file__).resolve().parent)
        if here in sys.path:
            raise
        sys.path.append(here)
        import packs
    return packs


def assistant_module() -> Any:
    """assistant_targets, found like guard_install: beside this file, in the installed runtime, or in the build."""
    guard_module()  # adds this file's folder to the import path where that is needed
    import assistant_targets
    return assistant_targets


def assistant_selection(args: argparse.Namespace) -> list[str]:
    """The personal assistants --agent names, or [] when it names none."""
    requested = csv(args.agent or [])
    known = {ASSISTANT_GROUP: ASSISTANT_IDS, **{name: (name,) for name in ASSISTANT_IDS}}
    if not any(value in known for value in requested):
        return []
    if getattr(args, "platform", None) or any(value not in known for value in requested):
        raise CliError("OpenClaw and Hermes are personal assistants: select them on their own "
                       "(--agent openclaw, hermes or assistant), without a coding agent")
    return list(dict.fromkeys(agent for value in requested for agent in known[value]))


def assistant_host(args: argparse.Namespace | None) -> Any:
    import artifact_audit

    def render_rules(path: Path, target: Path, profiles: list[str]) -> tuple[list[str], bytes, bytes]:
        selected = [selector for selector, _ in resolve_profiles(profiles, target)]
        block = build_instructions(args, selected, True, recover_identity([path]), target)
        # The source comments of core/ and profiles/ say nothing to an assistant, and Hermes drops a file
        # with a comment that names, for example, "system". The block's own three marker lines stay.
        head, metadata, *body = block.split("\n")
        body = [line for line in body[:-1] if not re.fullmatch(r"<!--.*-->", line.strip())] + body[-1:]
        block = "\n".join([head, metadata, *body])
        return selected, *render_profile_switch_document(path, block)

    def strip_rules(raw: bytes) -> bytes | None:
        markers = validated_managed_markers(raw.decode("utf-8", "replace"))
        return without_managed_block(raw, markers) if markers else None

    def project_managed(target: Path) -> bool:
        installation = load_state(target).get("installation")
        return isinstance(installation, dict) and installation.get("scope") == "project"
    return assistant_module().Host(
        home=Path(os.path.realpath(home_dir())), source=ROOT, skills=BUNDLED_ROOT / "skills", env=os.environ,
        python=guard_python, write_bytes=atomic_write_bytes, contained=contained_writes,
        link_problem=contained_link_problem, project_managed=project_managed, render_rules=render_rules,
        strip_rules=strip_rules, servers=mcp_source, audit=lambda path: artifact_audit.audit("skill", path),
        say=say, ok=ok, warn=warn,
    )


# Install options that mean something for OpenClaw and Hermes; any other one is refused by name.
ASSISTANT_OPTIONS = frozenset({
    "agent", "platform", "command", "target", "profile", "operator_name", "operator_role", "operator_bio", "tracker",
    "tracker_writes", "tier", "with_skills", "with_mcp", "with_guard", "without_guard", "dry_run", "uninstall",
})


def cmd_install_assistants(args: argparse.Namespace, agents: list[str]) -> int:
    """`install` for OpenClaw and Hermes (experimental)."""
    flags = argparse.ArgumentParser(add_help=False)
    add_common_install_flags(flags)
    for action in flags._actions:
        if action.dest not in ASSISTANT_OPTIONS and getattr(args, action.dest, action.default) != action.default:
            raise CliError(f"{action.option_strings[0]} does not apply to OpenClaw and Hermes")
    if args.target and len(agents) > 1:
        raise CliError("--target names one folder; install OpenClaw and Hermes one at a time to use it")
    writes = args.profile or args.with_skills or args.with_mcp or args.with_guard
    if (args.without_guard or args.uninstall) and writes:
        raise CliError("--without-guard and --uninstall only remove; run them without --profile and --with-... options")
    module, host, code = assistant_module(), assistant_host(args), 0

    def run(host: Any, agent: str, dry_run: bool) -> int:
        if args.uninstall or args.without_guard:
            return module.uninstall(host, agent, target=args.target, guard_only=not args.uninstall, dry_run=dry_run)
        return module.install(host, agent, target=args.target, profiles=csv(args.profile), with_skills=args.with_skills,
                              mcp=csv(args.with_mcp), with_guard=args.with_guard, dry_run=dry_run)
    try:
        if len(agents) > 1 and not args.dry_run:  # plan all of them first, so a refusal comes before any write
            silent = host._replace(**dict.fromkeys(("say", "ok", "warn"), lambda message: None))
            for agent in agents:
                run(silent, agent, True)
        for agent in agents:
            code |= run(host, agent, args.dry_run)
    except (module.AssistantError, OSError) as exc:
        raise CliError(str(exc)) from exc
    return code


def cmd_doctor_assistants(args: argparse.Namespace, agents: list[str]) -> int:
    if args.target:
        raise CliError("--target does not apply to OpenClaw and Hermes; doctor checks every recorded folder")
    module, host = assistant_module(), assistant_host(None)
    try:
        result = {agent: module.inspect(host, agent) for agent in agents}
    except (module.AssistantError, OSError) as exc:
        raise CliError(str(exc)) from exc
    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        for agent, report in result.items():
            print(f"{module.NAMES[agent]} (experimental): {report['state']}")
            for label, value in (("rules in", ", ".join(report["targets"]) or "none"), ("skills", report["skills"]),
                                 ("MCP servers", ", ".join(report["mcp"]) or "none"), ("guard", report["guard"]["state"])):
                print(f"  {label}: {value}")
            for item in report["warnings"]:
                print(f"  WARN {item['code']}: {item['message']} {item['recommendation']}")
    return 1 if args.strict and any(report["warnings"] for report in result.values()) else 0


def pack_host() -> Any:
    def remove_tree(path: Path) -> None:
        guard_write(path)
        if path.is_symlink() or path.is_file():
            path.unlink()
        elif path.is_dir():
            shutil.rmtree(path)

    def remove_file(path: Path) -> None:
        guard_write(path)
        path.unlink()

    def store(root: Path, key: str, value: Any) -> None:
        if value is None:
            state = load_state(root)
            if key in state:
                state.pop(key)
                atomic_write(state_path(root), json.dumps(state, indent=2, ensure_ascii=False) + "\n")
            return
        record_state(root, key, value, dry_run=False)

    return packs_module().Host(
        write_bytes=atomic_write_bytes, write_text=atomic_write, backup=backup,
        note_created=lambda path, root: note_created(path, root, dry_run=False),
        remove_emptied=remove_emptied_file, remove_file=remove_file, remove_tree=remove_tree,
        load_state=load_state, record_state=store, say=say, ok=ok, warn=warn,
    )


def managed_hook_name(command: str) -> str | None:
    try:
        guard_install = guard_module()
    except ImportError:  # a partial runtime copy; its commands are then judged by the rules below
        guard_install = None
    if guard_install is not None and guard_install.is_guard_command(command):
        return guard_install.HOOK_NAME
    try:
        words = [word.strip('"') for word in shlex.split(command, posix=os.name != "nt")]
    except ValueError:
        return None
    if len(words) >= 4 and Path(words[1]).name == "agentsmith.py" and re.fullmatch(r"python(?:[0-9.]+)?(?:\.exe)?", Path(words[0]).name, re.I) and words[2] == "hook":
        return words[3]
    if len(words) >= 3 and Path(words[0]).name.lower() in {"agentsmith", "agentsmith.exe"} and words[1] == "hook":
        return words[2]
    return None


def append_unique_hook(data: dict[str, Any], event: str, command: str, matcher: str | None = None) -> None:
    hooks = data.setdefault("hooks", {}).setdefault(event, [])
    hook_name = managed_hook_name(command)
    retained_groups = []
    for group in hooks:
        retained = [handler for handler in group.get("hooks", []) if not (
            hook_name is not None and managed_hook_name(handler.get("command", "")) == hook_name
        )]
        if retained:
            retained_groups.append({**group, "hooks": retained})
    hooks[:] = retained_groups
    entry: dict[str, Any] = {"hooks": [{"type": "command", "command": command}]}
    if matcher:
        entry["matcher"] = matcher
    hooks.append(entry)


def native_command(*arguments: str) -> str:
    return subprocess.list2cmdline(list(arguments)) if os.name == "nt" else shlex.join(arguments)


def runtime_command(runtime: Path, *arguments: str) -> str:
    if getattr(sys, "frozen", False):
        return native_command(str(runtime), *arguments)
    return native_command(sys.executable, str(runtime), *arguments)


def install_hooks(target: Path, agents: list[str], args: argparse.Namespace) -> None:
    startup_paths = (("claude", (home_dir() if args.global_mode else target) / ".claude/settings.json"),
                     ("codex", codex_home() / "hooks.json" if args.global_mode else target / ".codex/hooks.json"))
    if getattr(args, "without_memory_startup", False):
        for agent_id, path in startup_paths:
            if agent_id in agents:
                remove_owned_hooks(path, dry_run=args.dry_run, hook_name="memory-startup",
                                   state_root=home_dir() if args.global_mode else target)
    reminder_paths = (("claude", home_dir() / ".claude" / "settings.json"), ("codex", codex_home() / "hooks.json"))
    removed_reminders = []
    if getattr(args, "without_handoff_hooks", False):
        removed_reminders += ["handoff-on-keyword", "context-budget-nudge"]
    if getattr(args, "without_ui_design_hook", False):
        removed_reminders.append("ui-design-reminder")
    for agent_id, path in reminder_paths:
        if agent_id in agents:
            for hook_name in removed_reminders:
                remove_owned_hooks(path, dry_run=args.dry_run, hook_name=hook_name, state_root=home_dir())
    if not (args.with_handoff_hooks or args.with_ui_design_hook or args.with_hooks or args.with_memory_startup):
        return
    runtime = copy_runtime(home_dir() if args.global_mode else target, dry_run=args.dry_run)
    if args.with_memory_startup:
        for agent_id, path in startup_paths:
            if agent_id in agents:
                def startup_hook(data: dict[str, Any]) -> None:
                    append_unique_hook(data, "SessionStart", runtime_command(runtime, "hook", "memory-startup", "--memory-scope", "global" if args.global_mode else "project"), "^(startup|resume)$")
                merge_json(path, startup_hook, dry_run=args.dry_run, state_root=home_dir() if args.global_mode else target)
    if args.with_handoff_hooks and "claude" in agents:
        def claude(data: dict[str, Any]) -> None:
            append_unique_hook(data, "UserPromptSubmit", runtime_command(runtime, "hook", "handoff-on-keyword"))
            append_unique_hook(data, "Stop", runtime_command(runtime, "hook", "context-budget-nudge"))
        merge_json(home_dir() / ".claude" / "settings.json", claude, dry_run=args.dry_run, state_root=home_dir())
    if args.with_handoff_hooks and "codex" in agents:
        def codex(data: dict[str, Any]) -> None:
            append_unique_hook(data, "UserPromptSubmit", runtime_command(runtime, "hook", "handoff-on-keyword"))
        merge_json(codex_home() / "hooks.json", codex, dry_run=args.dry_run, state_root=home_dir())
    if args.with_ui_design_hook:
        for agent, path in (("claude", home_dir() / ".claude" / "settings.json"), ("codex", codex_home() / "hooks.json")):
            if agent in agents:
                def ui(data: dict[str, Any]) -> None:
                    append_unique_hook(data, "PreToolUse", runtime_command(runtime, "hook", "ui-design-reminder"), "^(Edit|Write|apply_patch)$")
                merge_json(path, ui, dry_run=args.dry_run, state_root=home_dir())
    if args.with_hooks and not args.global_mode:
        install_git_hooks(target, runtime, dry_run=args.dry_run)
    elif args.with_hooks:
        warn("--with-hooks is project-scoped and was ignored with --global")


def git_hooks_location(target: Path) -> tuple[Path, Path] | None:
    """Git's hooks folder for the target and the root it must stay in, or None outside a repository.

    The root is the target itself or the repository's common Git folder: a linked worktree keeps
    its hooks in the main checkout. A core.hooksPath elsewhere (for example a shared folder that
    every repository uses) is outside both, so the install refuses it instead of writing there."""
    if not shutil.which("git"):
        return None
    result = subprocess.run(
        ["git", "-C", str(target), "rev-parse", "--git-path", "hooks", "--git-common-dir"],
        # Git prints paths as UTF-8 on every platform; the Windows locale (CP-1252) would turn "ü"
        # into "Ã¼" and send the hook to another folder. surrogateescape keeps undecodable POSIX
        # path bytes intact for the filesystem instead of failing.
        text=True, encoding="utf-8", errors="surrogateescape", capture_output=True, check=False,
    )
    lines = result.stdout.splitlines()
    if result.returncode or len(lines) != 2:
        return None
    # normpath collapses ".." left in Git's answer and turns Git for Windows' forward slashes into
    # native separators, so the containment comparison sees one spelling per folder.
    hooks, common = (
        Path(os.path.normpath(path if path.is_absolute() else target / path))
        for path in (Path(line.strip()) for line in lines)
    )
    try:
        hooks.relative_to(target)
        return hooks, target
    except ValueError:
        return hooks, common


def install_git_hooks(target: Path, runtime: Path, *, dry_run: bool) -> None:
    location = git_hooks_location(target)
    if location is None:
        warn("--with-hooks skipped: target is not a git repository")
        return
    hooks, hooks_root = location
    # Git supplies its own POSIX launcher on Windows; no separately installed Git Bash/WSL is
    # required. The hook delegates immediately to the exact interpreter that ran setup.
    invocation = runtime_command(runtime, "hook", "git-pre-commit")
    command = f"#!/bin/sh\nexec {invocation}\n"
    if dry_run:
        say(f"DRY RUN — would install {hooks / 'pre-commit'}")
        return
    path = hooks / "pre-commit"
    # Git chooses the hooks folder; a linked worktree keeps it in the main checkout, outside the target.
    with contained_writes([hooks_root]):
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and " hook git-pre-commit" not in path.read_text(encoding="utf-8", errors="replace"):
            warn(f"foreign pre-commit hook preserved; add Agentsmith manually: {path}")
            return
        atomic_write(path, command)
    path.chmod(path.stat().st_mode | 0o111)
    ok(f"installed native-Python git hook {path}")


def guard_config_paths(
    target: Path, agents: Iterable[str], global_mode: bool, *, strict: bool = True, retired: bool = False
) -> list[tuple[str, Path]]:
    """The hook configuration file the guard uses for each selected agent in one scope. FreeHand
    reads hooks only from its user configuration, so only a global install reaches it. A project's
    Claude guard lives in .claude/settings.local.json, because its command holds paths for this
    machine; retired=True adds .claude/settings.json, where the first guard builds put it."""
    agents = list(agents)
    paths: list[tuple[str, Path]] = []
    if "claude" in agents and global_mode:
        paths.append(("claude", home_dir() / ".claude" / "settings.json"))
    elif "claude" in agents:
        paths.append(("claude", target / ".claude" / "settings.local.json"))
        if retired:
            paths.append(("claude", target / ".claude" / "settings.json"))
    if "codex" in agents:
        paths.append(("codex", codex_home() / "hooks.json" if global_mode else target / ".codex" / "hooks.json"))
    if "freehand" in agents and global_mode:
        home = absolute_freehand_home() if strict else freehand_home()
        if home.is_absolute():
            paths.append(("freehand", home / "config.json"))
    return paths


def guard_client_files() -> list[Path]:
    """The Codex and FreeHand files that hold or switch off hooks, resolved now. The guard reads the
    homes from its own environment too, but a hook may start without them."""
    files = [codex_home() / "hooks.json", codex_home() / "config.toml"]
    if freehand_home().is_absolute():  # a relative FREEHAND_HOME has no fixed place to protect
        files.append(freehand_home() / "config.json")
    return [path.resolve() if path.is_absolute() else path for path in files if path.is_absolute()]


def warn_if_git_shares(target: Path, path: Path) -> None:
    """Name a project hook file that holds paths for this machine when Git would commit it."""
    if not shutil.which("git"):
        return
    try:
        relative = path.relative_to(target).as_posix()
    except ValueError:
        return
    result = subprocess.run(["git", "-C", str(target), "check-ignore", "-q", "--", relative],
                            capture_output=True, check=False)
    if result.returncode == 1:  # 0: ignored; 128: not a repository, so nothing to commit
        advice = ("Codex has no per-person project hooks file" if path.name == "hooks.json"
                  else "Claude Code reads it as your own settings")
        warn(f"{path} holds paths for this machine and Git would commit it ({advice}); add {relative} to .gitignore")


def guard_host() -> Any:
    guard_install = guard_module()
    return guard_install.Host(
        write_bytes=atomic_write_bytes, write_text=atomic_write, backup=backup,
        note_created=lambda path, root: note_created(path, root, dry_run=False),
        remove_emptied=remove_emptied_file, load_state=load_state,
        record_state=lambda root, key, value: record_state(root, key, value, dry_run=False),
        say=say, ok=ok, warn=warn,
    )


def guard_python() -> str:
    """The interpreter a guard hook runs."""
    found = outside_python()
    if found is None:
        raise CliError("The guard runs on Python, and none was found on PATH. Install Python 3.11 or newer, then run "
                       "the install again.")
    return found[0]


def outside_python() -> tuple[str, str] | None:
    """(path, version) of the Python that runs what is not part of AgentSmith: pack checks, guard hooks, the
    status line. That is this one. The standalone build is no Python that can run a file, so there it is the
    first on PATH that starts: Windows has a `python3` that only offers to install one."""
    if not getattr(sys, "frozen", False):
        return sys.executable, "{}.{}.{}".format(*sys.version_info[:3])
    for name in ("python3", "python"):
        found = shutil.which(name)
        if not found:
            continue
        found = os.path.abspath(found)
        try:
            asked = subprocess.run([found, "-I", "-c", "import sys; print('%d.%d.%d' % sys.version_info[:3])"],
                                   stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8",
                                   errors="replace", timeout=30, check=False, env=outside_environment())
        except (OSError, subprocess.SubprocessError):
            continue
        version = asked.stdout.strip()
        if asked.returncode == 0 and re.fullmatch(r"3(\.[0-9]+){2}", version):
            return found, version
    return None


def outside_environment() -> dict[str, str]:
    """This environment for a program that is not part of AgentSmith. On Linux the standalone build puts its
    own libraries first in LD_LIBRARY_PATH; another Python would load those instead of its own."""
    environment = dict(os.environ)
    bundle = getattr(sys, "_MEIPASS", None) if getattr(sys, "frozen", False) else None
    if bundle and bundle in environment.get("LD_LIBRARY_PATH", "").split(os.pathsep):
        original = environment.pop("LD_LIBRARY_PATH_ORIG", None)
        environment.pop("LD_LIBRARY_PATH")
        if original:
            environment["LD_LIBRARY_PATH"] = original
    return environment


def copy_guard_runtime(root: Path, *, dry_run: bool) -> None:
    """guard.py and guard_core.py (and the installer module the runtime imports) in root/.agentsmith."""
    if dry_run:
        say(f"DRY RUN — would copy the guard runtime to {root / '.agentsmith'}")
        return
    for name in ("guard.py", "guard_core.py", "guard_install.py"):
        source = ROOT / name
        if not source.is_file() or source.is_symlink():
            if name == "guard_install.py" and getattr(sys, "frozen", False):
                continue  # the standalone build carries it inside the executable
            raise CliError(f"Bundled guard runtime file is missing or unsafe: {source}")
        contained_copy(source, root / ".agentsmith" / name)


def install_guard(target: Path, agents: list[str], args: argparse.Namespace) -> bool | None:
    """--with-guard writes or pins the policy and registers the hooks; --without-guard removes them.
    With neither, a selected guard keeps its policy and hooks and only gets the current runtime.

    Without --agent, --without-guard (and uninstall) take the guard out of every client of the scope.
    Returns whether a guard hook is in place afterwards, or None when nothing was asked."""
    root = home_dir() if args.global_mode else target
    state = load_state(root)
    prior = state.get("installation", {})
    selected = isinstance(prior, dict) and isinstance(prior.get("capabilities"), dict) and prior["capabilities"].get("guard")
    if not args.with_guard and not args.without_guard:
        if selected:
            copy_guard_runtime(root, dry_run=args.dry_run)
        return
    try:
        guard_install = guard_module()
    except ImportError as exc:
        if args.with_guard or selected or state.get(STATE_GUARD_FILES):
            raise CliError("This copy of AgentSmith has no guard_install.py, so it cannot change the guard. "
                           "Run the command from a complete release.") from exc
        return None  # an uninstall where no guard was ever installed: nothing to remove
    scope_configs = guard_config_paths(target, guard_install.AGENTS, args.global_mode, strict=False, retired=True)
    try:
        if args.without_guard:
            named = bool(getattr(args, "agent", None) or getattr(args, "platform", None))
            return guard_install.remove(
                guard_host(), root=root,
                configs=guard_config_paths(target, agents, args.global_mode, retired=True) if named else scope_configs,
                scope_configs=scope_configs, dry_run=args.dry_run,
            )
        if "freehand" in agents and not args.global_mode:
            warn("FreeHand reads hooks only from its user configuration ($FREEHAND_HOME/config.json), so a project "
                 "install cannot guard it. Run install --global --agent freehand --with-guard for that.")
        configs = guard_config_paths(target, agents, args.global_mode)
        if not configs:
            warn("--with-guard wrote nothing: none of the selected agents runs the guard (claude, codex, freehand)")
            return None
        copy_guard_runtime(root, dry_run=args.dry_run)
        if not args.dry_run:
            contained_mkdir(root / ".agentsmith" / "logs")  # the guard appends its decision log here
        retired = [item for item in guard_config_paths(target, agents, args.global_mode, retired=True)
                   if item not in configs]
        guard_install.install(
            guard_host(), root=root, scope="global" if args.global_mode else "project",
            target=None if args.global_mode else target, configs=configs, python=guard_python(),
            quote=native_command, dry_run=args.dry_run, scope_configs=scope_configs, retired=retired,
            protected_paths=guard_client_files(),
            runtime_source=ROOT, home=home_dir(),  # hooks run unsandboxed: their guard copy lives outside the project
        )
        if not args.global_mode and not args.dry_run:
            for _, path in configs:
                warn_if_git_shares(target, path)
        return True
    except guard_install.GuardInstallError as exc:
        raise CliError(str(exc)) from exc


def guard_only_change(args: argparse.Namespace) -> bool:
    """Whether `install --with-guard` or `--without-guard` without --profile changes only the guard.

    A project always does. A global run does when it asks for nothing else and either removes the
    guard or finds a global installation; the first `--global --with-guard` still installs the rules."""
    if not args.global_mode:
        return True
    others = [name for name in CAPABILITY_EFFECTS if name != "guard" and getattr(args, "with_" + name, False)]
    others += [name for name in ("memory_startup", "handoff_hooks", "ui_design_hook")
               if getattr(args, "without_" + name, False)]
    if others:
        return False
    installation = load_state(home_dir()).get("installation")
    return bool(args.without_guard) or (isinstance(installation, dict) and installation.get("scope") == "global")


def change_guard_only(args: argparse.Namespace, target: Path) -> int:
    """`install --with-guard` or `--without-guard` with no profile: change only the guard of the
    installation in this scope (the project at target, or the user's with --global), for its recorded
    agents unless --agent names others. The record keeps its agents, and nothing else is installed."""
    scope = "global" if args.global_mode else "project"
    root = home_dir() if args.global_mode else target
    installation = load_state(root).get("installation")
    if not isinstance(installation, dict) or installation.get("scope") != scope:
        if not (args.global_mode and args.without_guard):
            raise CliError(f"No AgentSmith project installation at {target}. Add --profile to install one, or "
                           "--global for the user-wide guard.")
        installation = None  # no record to update, but any user-wide guard hook still comes out
    recorded = [agent_id for agent_id in (installation or {}).get("agents", []) if agent_id in AGENT_IDS]
    agents = resolve_agents(args.agent, args.platform) if (args.agent or args.platform) else recorded
    missing = [agent_id for agent_id in agents if agent_id not in recorded]
    if installation is not None and missing:
        # A guard for a client the record does not list is one that uninstall and update never see.
        place = ["--global"] if args.global_mode else ["--target", str(target)]
        profiles = [str(name) for name in installation.get("profiles", []) if name]
        command = native_command("agentsmith", "install", *place, "--agent", ",".join(recorded + missing),
                                 *(["--profile", ",".join(profiles)] if profiles else []),
                                 *(["--with-guard"] if args.with_guard else []))
        raise CliError(f"{', '.join(missing)} {'is' if len(missing) == 1 else 'are'} not installed here, so "
                       f"AgentSmith did not change the guard. To add it, run: {command}")
    if args.with_guard:
        show_capability_effects({"guard": True})
    roots = [path for path in global_roots().values() if path.is_absolute()] if args.global_mode else [target]
    with contained_writes([*roots, home_dir() / ".agentsmith" / "guard"]):
        in_place = install_guard(target, agents, args)
        if args.dry_run or installation is None:
            ok("guard " + ("installed" if args.with_guard else "removed") + f" for {root}")
            return 0
        capabilities = dict(installation.get("capabilities", {}))
        capabilities["guard"] = bool(in_place)
        installation["capabilities"] = capabilities
        installation["effects"] = capability_effects(capabilities)
        recorded_files = {item.get("path"): item for item in installation.get("runtime_files", []) if isinstance(item, dict)}
        for relative in GUARD_RUNTIME_FILES:
            path = root / relative
            if path.is_file() and not path.is_symlink():
                recorded_files[relative] = {"path": relative, "sha256": file_sha256(path)}
        installation["runtime_files"] = [recorded_files[key] for key in sorted(recorded_files)]
        record_state(root, "installation", installation, dry_run=False)
    ok("guard " + ("installed" if args.with_guard else "removed") + f" for {root}")
    return 0


def scaffold_project(target: Path, profiles: list[str], agents: list[str], args: argparse.Namespace) -> None:
    if args.dry_run:
        say(f"DRY RUN — would scaffold cross-platform helpers under {target / '.agentsmith'}")
        return
    for path in (
        target / ".agentsmith",
        target / "docs/research/_archive",
        target / "docs/feedback/_archive",
        target / ".harness/handoffs",
        target / ".planning",
    ):
        contained_mkdir(path)
    copy_runtime(target, dry_run=False)
    templates = target / ".harness" / "templates"
    contained_mkdir(templates)
    for source in (ROOT / "templates").glob("*.md"):
        destination = templates / source.name
        if not os.path.lexists(destination):
            contained_copy(source, destination)
    conf = target / ".harness" / "verify.conf"
    if not conf.exists():
        chunks = [f"# Generated for profile(s): {','.join(profiles)}", "# Commands run with the native OS shell.", ""]
        for profile in profiles:
            if profile.startswith("project:"):
                continue  # a project profile states its own gates; no bundled preset applies
            preset = ROOT / "config" / "verify-presets" / f"{profile}.conf"
            if preset.exists():
                # Presets name the POSIX launcher; write the one this platform and install can run.
                text = preset.read_text(encoding="utf-8")
                checks = optional_check_module("checks")
                if checks is not None:
                    text = checks.preset_for_target(text, target)
                chunks.append(text.rstrip())
        chunks.append('unwired :: echo "wire real verification phases in .harness/verify.conf" && exit 1')
        atomic_write(conf, "\n".join(chunks) + "\n")
    if "software-dev" in profiles:
        template = ROOT / "templates" / "autonomous-run.json"
        if not template.is_file() or template.is_symlink():
            raise CliError(f"Bundled autonomous manifest template is missing or unsafe: {template}")
        template_destination = templates / template.name
        if not os.path.lexists(template_destination):
            contained_copy(template, template_destination)
        source = autonomous_source()
        destination = target / ".agentsmith" / "autonomous-run.py"
        if not source.is_file() or source.is_symlink():
            raise CliError(f"Bundled autonomous controller is missing or unsafe: {source}")
        if not same_path(source, destination):
            contained_copy(source, destination)


def autonomous_source() -> Path:
    """The autonomous controller an install copies: scripts/ in a checkout, the copy beside a runtime."""
    checkout = ROOT / "scripts" / "autonomous-run.py"
    return checkout if checkout.is_file() or ROOT.name != ".agentsmith" else ROOT / "autonomous-run.py"


def instruction_paths(target: Path, agents: list[str], global_mode: bool) -> tuple[list[Path], list[Path]]:
    if global_mode:
        return [], list(global_instruction_destinations(agents).values())
    canonical = [target / "AGENTS.md"]
    generated = [target / "CLAUDE.md"] if "claude" in agents else []
    return canonical, generated


def remove_owned_text_block(path: Path, *, dry_run: bool, state_root: Path | None = None) -> None:
    if not path.exists():
        return
    old = path.read_text(encoding="utf-8")
    rendered = re.sub(
        rf"(?ms)^\s*{re.escape(TEXT_BEGIN)}\n.*?^{re.escape(TEXT_END)}\s*\n?", "", old
    ).lstrip("\n")
    if rendered == old:
        return
    if dry_run:
        say(f"DRY RUN — would remove Agentsmith's managed block from {path}")
        return
    backup(path)
    if rendered.strip():
        atomic_write(path, rendered)
    else:
        remove_emptied_file(path, state_root, "")


def hook_runtime(command: str) -> Path | None:
    """The runtime an AgentSmith hook command runs: the script after the interpreter, or the program."""
    try:
        words = [word.strip('"') for word in shlex.split(command, posix=os.name != "nt")]
    except ValueError:
        return None
    if len(words) >= 2 and Path(words[1]).name == "agentsmith.py":
        return Path(words[1])
    return Path(words[0]) if words else None


def same_path(first: Path, second: Path) -> bool:
    return os.path.normcase(os.path.realpath(first)) == os.path.normcase(os.path.realpath(second))


def hook_belongs_to(command: str, runtime: Path) -> bool:
    """True when a user-wide hook was written by the project whose runtime is runtime.

    A hook that runs another .agentsmith/agentsmith.py (the user-wide one or another project's) is not
    this project's. The standalone binary or a bare `agentsmith` names no project, so such a hook is
    taken as the project's only while no global install records user-wide hooks."""
    named = hook_runtime(command)
    if named is not None and named.name == "agentsmith.py":
        return same_path(named, runtime)
    record = load_state(home_dir()).get("installation")
    capabilities = record.get("capabilities", {}) if isinstance(record, dict) and record.get("scope") == "global" else {}
    return not any(isinstance(capabilities, dict) and capabilities.get(name)
                   for name in ("handoff_hooks", "ui_design_hook", "memory_startup"))


def remove_owned_hooks(
    path: Path, *, dry_run: bool, hook_name: str | None = None, state_root: Path | None = None,
    keep: tuple[str, ...] = (), runtime: Path | None = None,
) -> None:
    """Remove AgentSmith's hooks from one hook file. hook_name limits it to one hook; runtime limits
    it to the hooks that run that runtime (a project uninstall in a user-wide file)."""
    if not path.exists():
        return
    data = json.loads(path.read_text(encoding="utf-8"))
    changed = False
    hooks = data.get("hooks", {})
    for event in list(hooks):
        kept = []
        for entry in hooks[event]:
            handlers = entry.get("hooks", [])
            retained = [hook for hook in handlers if not (
                managed_hook_name(hook.get("command", "")) not in (None, *keep)
                and (hook_name is None or managed_hook_name(hook.get("command", "")) == hook_name)
                and (runtime is None or hook_belongs_to(hook.get("command", ""), runtime))
            )]
            changed |= len(retained) != len(handlers)
            if retained:
                kept.append({**entry, "hooks": retained})
        if kept:
            hooks[event] = kept
        else:
            hooks.pop(event, None)
    if not hooks:
        data.pop("hooks", None)
    if not changed:
        return
    if dry_run:
        say(f"DRY RUN — would remove Agentsmith's hook definitions from {path}")
        return
    backup(path)
    if data:
        atomic_write(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    else:
        remove_emptied_file(path, state_root, "{}\n")


def remove_owned_skills(
    target: Path, agents: list[str], ownership: dict[str, Any], *, dry_run: bool
) -> None:
    destinations = [target / ".agents" / "skills"]
    if "claude" in agents:
        destinations.append(target / ".claude" / "skills")
    installation = ownership.get("installation", {})
    inventory = installation.get("managed_files", []) if isinstance(installation, dict) else []
    inventory = inventory if isinstance(inventory, list) else []
    expected_root = "home" if isinstance(installation, dict) and installation.get("scope") == "global" else "target"
    for destination in destinations:
        for source in sorted((BUNDLED_ROOT / "skills").iterdir()):
            installed = destination / source.name
            if not source.is_dir() or not installed.is_dir():
                continue
            prefix = installed.relative_to(target).as_posix() + "/"
            recorded = {
                item["path"][len(prefix):]: item["sha256"]
                for item in inventory
                if isinstance(item, dict)
                and item.get("root") == expected_root
                and isinstance(item.get("path"), str)
                and item["path"].startswith(prefix)
                and isinstance(item.get("sha256"), str)
            }
            if not recorded:
                continue
            installed_files = {
                path.relative_to(installed).as_posix(): file_sha256(path)
                for path in installed.rglob("*") if path.is_file()
            }
            if recorded != installed_files:
                warn(f"modified skill preserved during uninstall: {installed}")
                continue
            if dry_run:
                say(f"DRY RUN — would remove managed skill {installed}")
            else:
                shutil.rmtree(installed)


def uninstall(args: argparse.Namespace, agents: list[str], target: Path) -> int:
    ownership = load_state(home_dir() if args.global_mode else target)
    guard_agents = list(agents)  # the guard's entries are AgentSmith's wherever the record points
    if args.global_mode:
        # PI_CODING_AGENT_DIR and FREEHAND_HOME can point anywhere, so their files are removed only
        # when the global record says AgentSmith installed that agent. Claude, Codex and OpenCode keep
        # their existing behaviour: every global install replaces the record, which would block valid
        # uninstalls.
        record = ownership.get("installation")
        for movable in ("pi", "freehand"):
            if movable in agents and isinstance(record, dict) and movable not in record.get("agents", []):
                warn(
                    f"The global installation record does not list {movable}, so its rules file is left in place. "
                    f"If AgentSmith installed it, run install --global --agent {movable} first, then uninstall."
                )
                agents = [agent_id for agent_id in agents if agent_id != movable]
        global_instruction_destinations(agents)  # refuse before anything is removed
    canonical, generated = instruction_paths(target, agents, args.global_mode)
    for path in [*canonical, *generated]:  # refuse a block with a lost or doubled marker before anything is removed
        if path.exists():
            validated_managed_markers(path.read_text(encoding="utf-8"), path)
    # The guard comes out first: its files still hold the bytes it recorded, so they go back exactly.
    without_guard = argparse.Namespace(**{**vars(args), "without_guard": True, "with_guard": False})
    guard_in_place = bool(install_guard(target, guard_agents, without_guard))
    if not args.global_mode:
        remove_installed_packs(target, agents, dry_run=args.dry_run)
    remove_default_statuslines(agents, target, args.global_mode, dry_run=args.dry_run)
    for path in [*canonical, *generated]:
        remove_managed_markdown(path, dry_run=args.dry_run)
    if not args.global_mode:
        gemini_path = target / ".gemini" / "settings.json"
        if "gemini-cli" in agents and ownership.get("gemini_context_added", True) and gemini_path.exists():
            if args.dry_run:
                say(f"DRY RUN — would remove Agentsmith's context filename from {gemini_path}")
            else:
                data = json.loads(gemini_path.read_text(encoding="utf-8"))
                context = data.get("context", {})
                current = context.get("fileName", [])
                if isinstance(current, str):
                    current = [current]
                context["fileName"] = [value for value in current if value != "AGENTS.md"]
                if not context["fileName"]:
                    context.pop("fileName", None)
                if not context:
                    data.pop("context", None)
                backup(gemini_path)
                if data:
                    atomic_write(gemini_path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")
                else:
                    remove_emptied_file(gemini_path, target, "{}\n")
        for path in (target / ".continue/rules/agentsmith.md", target / ".goosehints", target / ".aider.conf.yml"):
            if path.exists():
                if args.dry_run:
                    say(f"DRY RUN — would remove Agentsmith's adapter block from {path}")
                else:
                    text = re.sub(rf"(?ms)^\s*{re.escape(TEXT_BEGIN)}\n.*?^{re.escape(TEXT_END)}\s*\n?", "", path.read_text(encoding="utf-8"))
                    text = re.sub(r"(?m)^\s*-\s*AGENTS\.md\s*# agentsmith-managed\s*$", "", text).strip()
                    if text: atomic_write(path, text + "\n")
                    else: path.unlink()
        if "codex" in agents:
            remove_owned_text_block(target / ".codex" / "config.toml", dry_run=args.dry_run, state_root=target)
        if "claude" in agents:
            mcp_path = target / ".mcp.json"
            owned_names = ownership.get("claude_mcp_added", [])
            if mcp_path.exists() and owned_names:
                data = json.loads(mcp_path.read_text(encoding="utf-8"))
                servers = data.get("mcpServers", {})
                for name in owned_names:
                    servers.pop(name, None)
                if not servers:
                    data.pop("mcpServers", None)
                if not args.dry_run:
                    backup(mcp_path)
                    if data: atomic_write(mcp_path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")
                    else: remove_emptied_file(mcp_path, target, "{}\n")
        # A project uninstall leaves a user-wide guard, and every hook another runtime runs, in place.
        project_runtime = target / ".agentsmith" / "agentsmith.py"
        remove_owned_hooks(home_dir() / ".claude" / "settings.json", dry_run=args.dry_run, state_root=home_dir(),
                           keep=("guard",), runtime=project_runtime)
        remove_owned_hooks(codex_home() / "hooks.json", dry_run=args.dry_run, state_root=home_dir(), keep=("guard",),
                           runtime=project_runtime)
        if "claude" in agents:
            remove_owned_hooks(target / ".claude/settings.json", dry_run=args.dry_run, hook_name="memory-startup",
                               state_root=target)
            remove_claude_permission_mode(target / ".claude" / "settings.json", target, dry_run=args.dry_run)
        if "codex" in agents:
            remove_owned_hooks(target / ".codex/hooks.json", dry_run=args.dry_run, hook_name="memory-startup",
                               state_root=target)
    else:
        if "codex" in agents:
            remove_owned_text_block(codex_home() / "config.toml", dry_run=args.dry_run, state_root=home_dir())
        if "claude" in agents:
            remove_claude_permission_mode(home_dir() / ".claude" / "settings.json", home_dir(), dry_run=args.dry_run)
    if ownership.get("skills_installed"):
        remove_owned_skills(
            home_dir() if args.global_mode else target, agents, ownership, dry_run=args.dry_run
        )
    if args.global_mode:
        if "claude" in agents:
            remove_owned_hooks(home_dir() / ".claude/settings.json", dry_run=args.dry_run, hook_name="memory-startup",
                               state_root=home_dir())
        if "codex" in agents:
            remove_owned_hooks(codex_home() / "hooks.json", dry_run=args.dry_run, hook_name="memory-startup",
                               state_root=home_dir())
    manifest_root = home_dir() if args.global_mode else target
    prior = load_state(manifest_root).get("installation", {})
    for name in ("memory_startup", "guard"):
        if isinstance(prior, dict) and name in prior.get("capabilities", {}):
            if name == "guard" and guard_in_place:
                continue  # --agent named some clients; the others keep their guard
            prior["capabilities"][name] = False
            prior.get("effects", {}).pop(name, None)
            record_state(manifest_root, "installation", prior, dry_run=args.dry_run)
    ok("uninstall removed only Agentsmith-owned instruction/config blocks; scaffolding was retained")
    return 0


def pack_reserved_names() -> tuple[list[str], list[str]]:
    """The skill and MCP server names AgentSmith ships, which no pack may use."""
    connectors = json.loads((ROOT / "config" / "mcp.example.json").read_text(encoding="utf-8"))["mcpServers"]
    return [path.name for path in sorted((BUNDLED_ROOT / "skills").iterdir()) if (path / "SKILL.md").is_file()], list(connectors)


def prepare_packs(args: argparse.Namespace, target: Path, agents: list[str], profiles: list[str]) -> Any:
    """Read, check and audit every pack of this install before the first write, or return None."""
    # Not split at commas: a --pack value may be a folder path.
    requested = [value for value in getattr(args, "pack", None) or [] if value.strip()]
    without = csv(getattr(args, "without_pack", None))
    installation = load_state(home_dir() if args.global_mode else target).get("installation", {})
    installation = installation if isinstance(installation, dict) else {}
    if not (requested or without or installation.get("packs") or any(p.startswith("pack:") for p in profiles)):
        return None
    packs = packs_module()
    import artifact_audit
    reserved_skills, reserved_connectors = pack_reserved_names()
    try:
        plan = packs.prepare(
            target, agents, requested=requested, without=without, installation=installation, profiles=profiles,
            global_mode=args.global_mode, force=args.force, audit_module=artifact_audit,
            reserved_skills=reserved_skills, reserved_connectors=reserved_connectors,
            user_servers=packs.user_scope_servers(target, home_dir(), codex_home()), versions=pack_versions(),
        )
    except (packs.PackError, OSError) as exc:
        raise CliError(f"Pack refused before any write: {exc}") from exc
    for pack in plan.packs:
        advice = packs.schema_advice(pack.schema) if pack.origin == "path" else None  # not for a copy: its author changes it
        if advice:
            warn(f"pack {pack.name}: {advice}")
        for message in missing_pack_python(pack) + missing_pack_commands(pack):
            warn(message)
    return plan


def pack_versions() -> dict[str, str | None]:
    """What a pack's [requires] is compared with. The Python is the one that {python} stands for."""
    found = outside_python()
    return {"agentsmith": VERSION, "python": found[1] if found else None}


def missing_pack_python(pack: Any) -> list[str]:
    """One message when the pack needs a Python and the standalone build finds none on PATH."""
    if not packs_module().needs_python(pack) or outside_python():
        return []
    version = f"{pack.requires['python']} or later" if "python" in pack.requires else "3"
    return [f"pack {pack.name} needs Python {version}, and none was found on PATH. Install Python; until then its "
            "checks fail"]


def missing_pack_commands(pack: Any) -> list[str]:
    """One message when programs the pack names are not on this machine; its other parts still work."""
    def found(name: str) -> bool:
        if name in ("soffice", "libreoffice"):  # often installed without being on PATH
            import office_checks
            return office_checks.find_libreoffice() is not None
        return shutil.which(name) is not None

    missing = [name for name in pack.requires.get("commands", []) if not found(name)]
    return [f"pack {pack.name} needs {', '.join(missing)}, not found on this machine; what depends on it will not "
            "work until you install it"] if missing else []


def pack_requirement_findings(target: Path) -> list[dict[str, str]]:
    """What the installed packs need and this machine lacks, read from their copies in the project."""
    installation = load_state(target).get("installation")
    records = installation.get("packs") if isinstance(installation, dict) else None
    if not records:
        return []
    sys.dont_write_bytecode = True
    packs = packs_module()
    findings = []
    try:
        for record in packs.validate_records(records):
            pack = packs.parse_manifest(packs.snapshot(packs.plain_copy(target, record["name"])))
            findings += [doctor_warning("pack-version-too-low", problem, "Update it, or remove the pack: agentsmith "
                                        f"install --without-pack {pack.name}")
                         for problem in packs.version_problems(pack, **pack_versions())]
            findings += [doctor_warning("pack-python-missing", message, "Install Python and put it on PATH.")
                         for message in missing_pack_python(pack)]
            findings += [doctor_warning("pack-command-missing", message, "Install the program.")
                         for message in missing_pack_commands(pack)]
    except (packs.PackError, OSError) as exc:
        findings.append(doctor_warning("pack-unreadable", f"An installed pack cannot be read: {exc}",
                                       "Install the pack again from its source folder."))
    return findings


def apply_packs(plan: Any, target: Path, agents: list[str], args: argparse.Namespace) -> list[Path]:
    packs = packs_module()
    installation = load_state(target).get("installation", {})
    try:
        records, directories = packs.apply(pack_host(), plan, target, agents,
                                           installation if isinstance(installation, dict) else {}, dry_run=args.dry_run)
    except packs.PackError as exc:
        raise CliError(str(exc)) from exc
    args.pack_records = records
    return directories


def remove_installed_packs(target: Path, agents: list[str], *, dry_run: bool) -> None:
    """Uninstall takes every pack out first; its shared files then still hold the bytes it recorded."""
    installation = load_state(target).get("installation")
    records = installation.get("packs") if isinstance(installation, dict) else None
    if not records:
        return
    packs = packs_module()
    try:
        packs.validate_records(records)
    except packs.PackError as exc:
        raise CliError(f"Installation manifest: {exc}") from exc
    if dry_run:
        say(f"DRY RUN — would remove pack(s) {', '.join(record['name'] for record in records)}")
        return
    inventory = installation.get("managed_files", [])
    installation["managed_files"] = packs.remove(pack_host(), target, agents, records, remaining=[],
                                                 inventory=inventory if isinstance(inventory, list) else [])
    installation.pop("packs")
    record_state(target, "installation", installation, dry_run=False)


def install_destinations(target: Path, agents: list[str], profiles: list[str], args: argparse.Namespace) -> list[tuple[Path, Path]]:
    """Every path this install may create or replace, each paired with the root it must stay inside.

    A path listed here that the run does not write costs nothing; a path the run writes but this
    list misses is caught later by guard_write, after earlier writes, so keep the list complete."""
    home = home_dir()
    hooks = bool(args.with_handoff_hooks or args.with_ui_design_hook or args.with_memory_startup or args.with_hooks
                 or args.with_guard)
    native = not args.assemble_only
    paths: list[tuple[Path, Path]] = []

    def add(root: Path, *relatives: str) -> None:
        paths.extend((root, root / relative) for relative in relatives)

    if args.global_mode:
        roots = {**global_roots(), **({"pi_home": absolute_pi_home()} if "pi" in agents else {}),
                 **({"freehand_home": absolute_freehand_home()} if "freehand" in agents else {})}
        for agent_id, path in global_instruction_destinations(agents).items():
            paths.append((roots[GLOBAL_INSTRUCTION_TARGETS[agent_id][0]], path))
        add(home, ".agentsmith/state.json")
        install_root = home
    else:
        add(target, "AGENTS.md", ".agentsmith/state.json", ".harness/verify.conf", ".harness/handoffs",
            ".planning", "docs/research/_archive", "docs/feedback/_archive")
        add(target, *(f".harness/templates/{source.name}" for source in (ROOT / "templates").glob("*.md")))
        if "claude" in agents:
            add(target, "CLAUDE.md", ".claude/settings.json", ".mcp.json")
        if "codex" in agents:
            add(target, ".codex/config.toml", ".codex/hooks.json")
        adapters = {"gemini-cli": ".gemini/settings.json", "aider": ".aider.conf.yml",
                    "continue": ".continue/rules/agentsmith.md", "goose": ".goosehints"}
        add(target, *(adapters[agent_id] for agent_id in agents if agent_id in adapters))
        if "software-dev" in profiles:
            add(target, *AUTONOMOUS_PAYLOADS)
        if args.design_system and args.design_system != "skip":
            add(target, "DESIGN.md")
        if args.with_hooks and (location := git_hooks_location(target)) is not None:
            hooks, hooks_root = location
            paths.append((hooks_root, hooks / "pre-commit"))
        install_root = target
    if not getattr(sys, "frozen", False) and (not args.global_mode or hooks):
        add(install_root, *all_runtime_files())
    if args.with_guard or args.without_guard:
        add(install_root, ".agentsmith/guard-policy.json", *GUARD_RUNTIME_FILES)
        add(home, ".agentsmith/guard")  # the runtime every guard hook runs, outside the project
        if not args.global_mode and "claude" in agents:
            add(target, ".claude/settings.local.json")
        if args.global_mode and "freehand" in agents:
            add(absolute_freehand_home(), "config.json")
    if args.with_skills:
        names = [source.name for source in sorted((BUNDLED_ROOT / "skills").iterdir()) if (source / "SKILL.md").is_file()]
        add(install_root, *(f".agents/skills/{name}" for name in names))
        if "claude" in agents:
            add(install_root, *(f".claude/skills/{name}" for name in names))
    if native or hooks:
        add(home, ".agentsmith/state.json")
        if "claude" in agents:
            add(home, ".claude/settings.json")
            # The helper name is chosen at write time (a taken name moves on to "-1"), so ask the
            # same code which files it would write.
            ownership = load_state(home).get("native_statuslines", {})
            prior = ownership.get("claude") if isinstance(ownership, dict) else None
            _, helpers = claude_statusline_installation(prior if isinstance(prior, dict) else None,
                                                        statusline_python() or "")
            paths.extend((home, helper) for helper, _ in helpers)
        if "codex" in agents:
            add(codex_home(), "config.toml", "hooks.json")
    return paths


def cmd_install(args: argparse.Namespace) -> int:
    assistants = assistant_selection(args)
    if assistants:
        return cmd_install_assistants(args, assistants)
    agents = resolve_agents(args.agent, args.platform)
    if args.self_update:
        return self_update(args)
    if args.update_plugins:
        if "claude" not in agents:
            raise CliError("--update-plugins is Claude-only; select --agent claude or native")
        if args.dry_run:
            say("DRY RUN — would ask the Claude CLI to update installed plugins")
            return 0
        if not shutil.which("claude"):
            raise CliError("Claude CLI is not on PATH; update in-app with /plugin update")
        result = subprocess.run(["claude", "plugin", "update"])
        return result.returncode
    if args.org_policy:
        return org_policy_install(args, agents)
    target = Path(args.target or os.getcwd()).expanduser().resolve()
    if getattr(args, "initialize_git", False):
        if target.exists() and (not target.is_dir() or any(target.iterdir())):
            raise CliError(f"New project target must be absent or empty: {target}")
        if args.dry_run:
            say(f"DRY RUN — would create {target} and initialize Git")
        else:
            target.mkdir(parents=True, exist_ok=True)
            if not shutil.which("git"):
                raise CliError("Creating a new project requires Git on PATH")
            result = subprocess.run(["git", "init", "-q"], cwd=target)
            if result.returncode:
                raise CliError(f"Git initialization failed for {target}")
    validate_design_system_source(args.design_system)
    if args.global_mode and args.target:
        raise CliError("--target cannot be combined with --global; global destinations are fixed by each runtime")
    if args.global_mode and csv(args.with_mcp):
        raise CliError("--with-mcp is project-scoped; global MCP ownership is not supported")
    if args.global_mode and args.assemble_only and not args.dry_run:
        warn("--assemble-only skips runtime config but still WRITES global instruction files; use --dry-run to write nothing")
    if args.tracker_writes and args.tracker_writes not in {"ask", "allowed"}:
        raise CliError("--tracker-writes must be 'ask' or 'allowed'")
    if args.also_agents_md:
        warn("--also-agents-md is deprecated: project AGENTS.md is now always canonical")
    if args.also_gemini_md:
        warn("--also-gemini-md is deprecated: select --agent gemini-cli to point Gemini at canonical AGENTS.md")
    if args.with_rtk:
        warn("--with-rtk no longer adds proprietary instruction imports; configure output compression outside canonical AGENTS.md")
    profiles = csv(args.profile)
    if profiles == ["auto"]:
        profiles = [detect_profile(target)]
        say(f"auto-detected profile: {profiles[0]}")
    if args.uninstall:
        roots = [root for root in global_roots().values() if root.is_absolute()]
        with contained_writes([*roots, *([] if args.global_mode else [target])]):
            return uninstall(args, agents, target)
    if not profiles and (args.with_guard or args.without_guard) and guard_only_change(args):
        return change_guard_only(args, target)
    if not profiles and not args.global_mode:
        raise CliError("Pick a profile with --profile <name[,name]> or use --global")
    pack_plan = prepare_packs(args, target, agents, profiles)
    # Resolve and record each selector once, before any write: built-ins by bare name, project
    # profiles as project:NAME. A global install has no project, so it accepts built-ins only.
    profile_target = None if args.global_mode else target
    profiles = [selector for selector, _ in resolve_profiles(profiles, profile_target)]
    if not args.global_mode and "claude" in agents and not args.assemble_only and args.safety == "trusted":
        raise CliError(
            "--safety trusted cannot apply to Claude in a project install: Claude Code ignores "
            "permissions.defaultMode bypassPermissions in project settings. Use --safety cautious for this "
            "project, set trusted mode for your user with 'install --global --safety trusted', or start "
            "Claude with --permission-mode bypassPermissions."
        )
    prior_installation = load_state(home_dir() if args.global_mode else target).get("installation", {})
    if not isinstance(prior_installation, dict):
        raise CliError("Malformed installation selection; inspect state before reinstalling")
    review_capability_effects(prior_installation, args)
    args.with_memory_startup = bool(args.with_memory_startup or prior_installation.get("capabilities", {}).get("memory_startup")) and not args.without_memory_startup
    if args.with_memory_startup and not set(agents) & {"claude", "codex"}:
        raise CliError("memory-startup requires a selected Claude or Codex native client")
    requested = dict(prior_installation.get("capabilities", {}))
    for name in CAPABILITY_EFFECTS:
        if getattr(args, "with_" + name, False):
            requested[name] = True
    for name in ("memory_startup", "handoff_hooks", "ui_design_hook", "guard"):
        if getattr(args, "without_" + name, False):
            requested[name] = False
    show_capability_effects(requested)
    canonical, generated = instruction_paths(target, agents, args.global_mode)
    written_agents = agents
    if args.global_mode:
        written_agents = [agent_id for agent_id in agents if agent_id in GLOBAL_INSTRUCTION_TARGETS]
        for agent_id in agents:
            if agent_id not in written_agents:
                warn(
                    f"{agent_id} has no user-level instruction file that AgentSmith manages; --global wrote "
                    "nothing for it. Install it per project with --target PATH instead."
                )
        ignored_config = ignored_opencode_config_home()
        if "opencode" in agents and ignored_config is not None:
            warn(
                f"XDG_CONFIG_HOME is {ignored_config}, so OpenCode reads its rules from "
                f"{ignored_config / 'opencode' / 'AGENTS.md'}, but AgentSmith manages only "
                f"{home_dir() / '.config' / 'opencode' / 'AGENTS.md'}. Unset XDG_CONFIG_HOME or set it to "
                f"{home_dir() / '.config'} so OpenCode reads the managed rules."
            )
    ownership_safety = load_state(home_dir()).get("native_safety", {})
    if not isinstance(ownership_safety, dict):
        ownership_safety = {}
    if not args.global_mode:
        project_safety = load_state(target).get("native_safety", {})
        ownership_safety = {
            key: value for key, value in ownership_safety.items() if key != "claude"
        } | ({"claude": project_safety["claude"]} if isinstance(project_safety, dict) and "claude" in project_safety else {})
    prior_managed_safety: dict[str, str] = {
        agent_id: value
        for agent_id, value in ownership_safety.items()
        if agent_id in agents and agent_id in {"claude", "codex"} and value in SAFETY_MODES
    }
    had_managed_instructions = any(
        path.exists() and managed_markers(path.read_text(encoding="utf-8", errors="replace"))
        for path in (*canonical, *generated)
    )
    if args.global_mode and had_managed_instructions and "claude" in agents and "claude" not in prior_managed_safety:
        claude_path = home_dir() / ".claude" / "settings.json"
        try:
            claude_data = json.loads(claude_path.read_text(encoding="utf-8")) if claude_path.exists() else {}
        except json.JSONDecodeError:
            claude_data = {}
        if claude_data.get("permissions", {}).get("defaultMode") == "bypassPermissions":
            prior_managed_safety["claude"] = "trusted"
    if "codex" in agents and "codex" not in prior_managed_safety:
        codex_path = codex_home() / "config.toml"
        codex_text = codex_path.read_text(encoding="utf-8", errors="replace") if codex_path.exists() else ""
        managed = re.search(
            rf"(?ms)^{re.escape(TEXT_BEGIN)}\n(.*?)^{re.escape(TEXT_END)}",
            codex_text,
        )
        if managed and 'approval_policy = "never"' in managed.group(1) and 'sandbox_mode = "danger-full-access"' in managed.group(1):
            prior_managed_safety["codex"] = "trusted"
        elif managed and 'approval_policy = "on-request"' in managed.group(1) and 'sandbox_mode = "danger-full-access"' in managed.group(1):
            prior_managed_safety["codex"] = "container"
    args.prior_managed_safety = prior_managed_safety
    recovery = recover_identity([*canonical, *generated])
    block = build_instructions(args, profiles, not args.profile_only, recovery, profile_target)
    if args.export_instructions:
        print(block)
        return 0
    # One containment check before the first write: a half install is worse than a refusal.
    destinations = install_destinations(target, agents, profiles, args)
    if pack_plan is not None:
        destinations += [(target, path) for path in packs_module().destinations(pack_plan, target, agents)]
    containment_preflight(destinations)
    if "software-dev" in profiles and not args.global_mode:
        # The autonomous payloads refuse even a link that stays inside the project.
        for relative in AUTONOMOUS_PAYLOADS:
            safe_update_path(target, relative)
    with contained_writes(root for root, _ in destinations):
        for path in canonical:
            reconcile_markdown(path, block, force=args.force, dry_run=args.dry_run)
        for path in generated:
            # Claude's project copy imports canonical AGENTS.md; its global file is the full block.
            claude_block = block if args.global_mode else project_instruction_block(path, target, block)
            reconcile_markdown(path, claude_block, force=args.force, dry_run=args.dry_run)
        if not args.global_mode:
            install_adapters(target, agents, dry_run=args.dry_run)
            scaffold_project(target, profiles, agents, args)
            scaffold_design_system(target, args.design_system, dry_run=args.dry_run)
        install_native_config(target, agents, args)
        install_claude_plugin_bundles(agents, args.with_plugins, dry_run=args.dry_run)
        installed_skill_directories: list[Path] = []
        if args.with_skills:
            skill_root = home_dir() if args.global_mode else target
            installed_skill_directories = install_skills(
                skill_root, agents, force=args.force, dry_run=args.dry_run
            )
            record_state(skill_root, "skills_installed", True, dry_run=args.dry_run)
        install_hooks(target, agents, args)
        if pack_plan is not None:
            installed_skill_directories += apply_packs(pack_plan, target, agents, args)
        # Last write to the hook files, so uninstall can put back the bytes from before the guard.
        install_guard(target, agents, args)
        record_installation_manifest(target, agents, profiles, args, recovery, installed_skill_directories)
        ok(f"installed for {', '.join(written_agents) or 'no selected agent'}; canonical project instructions: AGENTS.md")
        if not args.global_mode and not args.dry_run:
            announce_unwired_verification(target)
        return 0


def announce_unwired_verification(target: Path) -> None:
    """Name the setup gap a fresh verify.conf leaves, and what discovery proposes; apply nothing."""
    conf = target / ".harness" / "verify.conf"
    if not conf.is_file() or conf.is_symlink():
        return
    phases = parse_verify_conf(conf)
    placeholders = [phase for phase in phases if verification_is_placeholder(*phase)]
    if placeholders and pack_phase_details(conf):
        sys.stdout.flush()
        warn("`agentsmith verify` runs the pack's phases, but it stays red until you replace the `unwired` line in "
             ".harness/verify.conf with a check of this project")
        return
    if not phases or len(placeholders) < len(phases):
        return
    sys.stdout.flush()  # keep the warning after the install lines when output is piped
    warn("verification is not configured yet: .harness/verify.conf holds only the `unwired` placeholder, "
         "so `agentsmith verify` reports a setup gap until you wire your checks")
    try:
        proposals = build_verification_plan(target)["proposed_phases"]
    except CliError:
        proposals = []
    if proposals:
        say("Discovery proposes (read-only; nothing was run or applied):")
        for phase in proposals:
            print(f"    {phase['label']} :: {phase['command']}")
    say("Review and wire: agentsmith verify discover --target . --save .harness/verification-plan.json, "
        "then agentsmith verify apply --target . --plan .harness/verification-plan.json")


def cmd_agents_list(args: argparse.Namespace) -> int:
    registry = load_registry()
    rows = registry.get("agents", [])
    if args.json:
        print(json.dumps(rows, indent=2, ensure_ascii=False))
        return 0
    print("ID                TIER       INSTRUCTIONS  SKILLS       MCP          HOOKS")
    for agent in rows:
        skills_tools = agent.get("skills_tools", {})
        native_runtime = agent.get("native_runtime", {})
        print(
            f"{agent['id']:<17} {agent.get('target_tier','unknown'):<10} "
            f"{agent.get('instructions',{}).get('discovery','unknown'):<13} "
            f"{skills_tools.get('agent_skills',{}).get('client_support','unknown'):<12} "
            f"{skills_tools.get('mcp',{}).get('client_support','unknown'):<12} "
            f"{native_runtime.get('hooks',{}).get('client_support','unknown')}"
        )
    print(f"\nPersonal assistants (experimental; install and doctor only, on their own; group: {ASSISTANT_GROUP}):")
    for assistant in registry.get("assistants", []):
        print(f"{assistant['id']:<17} {assistant['name']}")
    return 0


def compatibility_rows(selected: list[str] | None = None) -> list[dict[str, Any]]:
    rows = load_registry().get("agents", [])
    return [row for row in rows if not selected or row["id"] in selected]


def cmd_compatibility(args: argparse.Namespace) -> int:
    assistants = assistant_selection(args)
    if assistants:
        rows = [row for row in load_registry().get("assistants", []) if row["id"] in assistants]
    else:
        rows = compatibility_rows(resolve_agents(args.agent, None) if args.agent else None)
    payload = {
        "contract_version": load_registry().get("contract_version"),
        "python": ">=3.11",
        "instruction_tokens": estimate_instruction_tokens(),
        "agents": rows,
    }
    if args.json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        print(f"Instruction baseline: ~{payload['instruction_tokens']} tokens (unchanged semantic core)")
        for row in rows:
            skills_tools = row.get("skills_tools", {})
            native_runtime = row.get("native_runtime", {})
            evidence = row.get("evidence", [])
            levels = ",".join(dict.fromkeys(item.get("type", "unknown") for item in evidence)) or "none"
            print(
                f"{row['id']}: instructions={row.get('instructions',{}).get('discovery','unknown')} "
                f"skills={skills_tools.get('agent_skills',{}).get('client_support','unknown')} "
                f"mcp={skills_tools.get('mcp',{}).get('client_support','unknown')} "
                f"hooks={native_runtime.get('hooks',{}).get('client_support','unknown')} "
                f"evidence={levels}"
            )
    return 0


# Static-context budget for one assembled rulebook. scripts/lint-leanness.sh carries the same
# defaults; scripts/test-assemble.sh fails if the two disagree.
STATIC_CONTEXT_MAX_LINES = 480
STATIC_CONTEXT_MAX_TOKENS = 7800

# Installed helper runtimes intentionally do not duplicate source core/profile trees, so they
# report this figure. scripts/test-assemble.sh keeps it within 10% of the live source estimate.
INSTRUCTION_TOKENS_FALLBACK = 1252


def estimate_instruction_tokens() -> int:
    # The published baseline is one self-contained coding project (core + software-dev),
    # not the core in isolation. Keep the same chars/4 calibration as lint-leanness.sh.
    sources = [*sorted((BUNDLED_ROOT / "core").glob("*.md")), BUNDLED_ROOT / "profiles" / "software-dev.md"]
    if all(path.exists() for path in sources):
        return sum(len(render_tier(path.read_text(encoding="utf-8"), DEFAULT_RULE_TIER)) for path in sources) // 4
    return INSTRUCTION_TOKENS_FALLBACK


def doctor_warning(code: str, message: str, recommendation: str = "") -> dict[str, str]:
    return {"code": code, "message": message, "recommendation": recommendation}


def doctor_git(directory: Path, *arguments: str) -> subprocess.CompletedProcess[str] | None:
    """Run a read-only Git query for doctor; None when Git is not installed (common in slim container images)."""
    if not shutil.which("git"):
        return None
    return subprocess.run(
        ["git", "-C", str(directory), *arguments],
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        check=False,
    )


def doctor_project_root(target: Path) -> Path:
    discovered = doctor_git(target, "rev-parse", "--show-toplevel")
    if discovered and discovered.returncode == 0 and discovered.stdout.strip():
        return Path(discovered.stdout.strip()).resolve()
    return target.resolve()


def resolve_doctor_path(value: str, base: Path | None = None) -> Path:
    runtime_home = home_dir()
    rendered = value
    for marker, destination in (
        ("${PI_CODING_AGENT_DIR}", pi_home()),
        ("$PI_CODING_AGENT_DIR", pi_home()),
        ("${FREEHAND_HOME}", freehand_home()),
        ("$FREEHAND_HOME", freehand_home()),
        ("${CODEX_HOME}", codex_home()),
        ("$CODEX_HOME", codex_home()),
        ("${HOME}", runtime_home),
        ("$HOME", runtime_home),
    ):
        rendered = rendered.replace(marker, str(destination))
    if rendered == "~":
        path = runtime_home
    elif rendered.startswith(("~/", "~\\")):
        path = runtime_home / rendered[2:]
    else:
        path = Path(rendered).expanduser()
    return path.resolve() if path.is_absolute() else ((base or Path.cwd()) / path).resolve()


def managed_block(text: str) -> str:
    markers = validated_managed_markers(text)
    if not markers:
        return ""
    begin, end = markers
    start = text.find(begin)
    finish = text.find(end, start + len(begin))
    return "" if finish < 0 else text[start:finish + len(end)]


def instruction_source(path: Path, scope: str) -> dict[str, Any]:
    record: dict[str, Any] = {
        "scope": scope,
        "path": str(path),
        "exists": path.is_file(),
        "managed": False,
        "managed_status": "missing",
        "generated_core": None,
        "profiles": [],
        "sha256": "",
        "fingerprint_sha256": "",
        "tokens": 0,
        "core_tokens": 0,
    }
    if not path.is_file():
        return record
    payload = path.read_bytes()
    text = payload.decode("utf-8", errors="replace")
    try:
        block = managed_block(text)
    except CliError:
        record.update(
            {
                "managed_status": "malformed",
                "sha256": hashlib.sha256(payload).hexdigest(),
                "fingerprint_sha256": hashlib.sha256(payload).hexdigest(),
                "tokens": max(1, len(text) // 4),
            }
        )
        return record
    has_begin = any(begin in text for begin, _ in ((BEGIN, END), (LEGACY_BEGIN, END), (OLDER_BEGIN, OLDER_END)))
    record.update(
        {
            "managed": bool(block),
            "managed_status": "managed" if block else ("malformed" if has_begin else "unmanaged"),
            "sha256": hashlib.sha256(payload).hexdigest(),
            "fingerprint_sha256": hashlib.sha256(payload).hexdigest(),
            "tokens": max(1, len(text) // 4),
        }
    )
    if not block:
        return record
    metadata = re.search(r"Generated\. Profiles: ([^.]+)\. core=(true|false)\.", block)
    if not metadata:
        record["managed_status"] = "malformed"
        return record
    record["profiles"] = [] if metadata.group(1) == "none" else metadata.group(1).split(",")
    record["generated_core"] = metadata.group(2) == "true"
    imported = path.parent / "AGENTS.md"
    if CLAUDE_IMPORT_LINE in block.splitlines() and imported.is_file():
        # Claude loads the imported rulebook with this file, so its cost counts here.
        imported_text = imported.read_text(encoding="utf-8", errors="replace")
        record["tokens"] += max(1, len(imported_text) // 4)
        with contextlib.suppress(CliError):
            block = managed_block(imported_text) or block
    if record["generated_core"]:
        core = re.split(r"\n---\n\n# Work-Type Profile\(s\):", block, maxsplit=1)[0]
        record["core_tokens"] = max(1, len(core) // 4)
    return record


def instruction_chain(agent: dict[str, Any], target: Path) -> tuple[list[dict[str, Any]], Path]:
    discovery = agent.get("instructions", {})
    project_root = doctor_project_root(target)
    sources: list[dict[str, Any]] = []
    for raw in discovery.get("global_paths", []):
        sources.append(instruction_source(resolve_doctor_path(str(raw)), "global"))
    try:
        relative = target.resolve().relative_to(project_root)
        directories = [project_root]
        current = project_root
        for part in relative.parts:
            current /= part
            directories.append(current)
    except ValueError:
        directories = [target.resolve()]
        project_root = target.resolve()
    names = [str(value) for value in discovery.get("project_paths", ["AGENTS.md"])] or ["AGENTS.md"]
    for index, directory in enumerate(directories):
        candidates = [resolve_doctor_path(name, directory) for name in names]
        selected = next((candidate for candidate in candidates if candidate.is_file()), None)
        if selected:
            sources.append(instruction_source(selected, "project" if index == 0 else "nested"))
        elif index == 0:
            sources.append(instruction_source(candidates[0], "project"))
    return sources, project_root


TOOL_NAMES = {"claude": "Claude Code", "codex": "Codex"}


def loaded_rule_files(agent_id: str, target: Path) -> list[Path] | None:
    """Return the instruction files a native client really loads from `target`, in load order.

    Each client has its own discovery rule (checked against the vendors' docs, 2026-10-25):
    - Claude Code reads ~/.claude/CLAUDE.md, then CLAUDE.md, .claude/CLAUDE.md and CLAUDE.local.md
      from the working directory and every ancestor up to, not including, the filesystem root.
      It reads AGENTS.md and .claude/AGENTS.md (same walk) only when none of those three exists in
      the working directory or any ancestor; ~/.claude/CLAUDE.md does not count for that test.
    - Codex reads $CODEX_HOME/AGENTS.override.md, else $CODEX_HOME/AGENTS.md, then one file per
      folder from the Git root down to the working directory: AGENTS.override.md, else AGENTS.md.
      So ~/AGENTS.md is outside its chain for a repository below home.
    Claude Code also loads every file these import with `@path` (with_claude_imports). This models
    its default "Project instructions" setting, claude-md-or-agents-md.
    Other clients return None and keep the registry-declared chain.
    """
    resolved = target.resolve()
    if agent_id == "claude":
        user = (home_dir() / ".claude" / "CLAUDE.md").resolve()
        folders = [folder for folder in reversed((resolved, *resolved.parents)) if folder.parent != folder]

        def found(names: tuple[str, ...]) -> list[Path]:
            files = [(folder / name).resolve() for folder in folders for name in names]
            return [path for path in dict.fromkeys(files) if path.is_file() and path != user]

        project = found(("CLAUDE.md", ".claude/CLAUDE.md", "CLAUDE.local.md"))
        return with_claude_imports(([user] if user.is_file() else []) + (project or found(("AGENTS.md", ".claude/AGENTS.md"))))
    if agent_id == "codex":
        loaded = [path for path in (codex_home() / "AGENTS.override.md", codex_home() / "AGENTS.md") if path.is_file()][:1]
        root = doctor_project_root(resolved)
        folders = [resolved] if root not in (resolved, *resolved.parents) else [
            folder for folder in reversed((resolved, *resolved.parents)) if folder == root or root in folder.parents
        ]
        for folder in folders:
            loaded += [path for path in (folder / "AGENTS.override.md", folder / "AGENTS.md") if path.is_file()][:1]
        return [path.resolve() for path in loaded]
    return None


CLAUDE_IMPORT_DEPTH = 4
CLAUDE_IMPORT = re.compile(r"(?:^|(?<=\s))@((?:\\ |[^\s`\"'])+)")


def claude_imports(path: Path) -> list[Path]:
    """The files one instruction file imports with `@path`, per code.claude.com/docs/en/memory.

    Relative paths resolve from the importing file, `~/` from home, absolute paths as given; a
    backslash escapes a space; quoted paths, Markdown code spans and fenced code blocks are not
    imports. Only existing files count.
    """
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    found: list[Path] = []
    fence = ""
    for line in text.splitlines():
        marker = re.match(r"\s*(`{3,}|~{3,})", line)
        if marker:
            fence = "" if fence and marker.group(1).startswith(fence) else (fence or marker.group(1)[:3])
            continue
        if fence:
            continue
        for match in CLAUDE_IMPORT.finditer(re.sub(r"(`+).*?\1", "", line)):
            raw = match.group(1).replace("\\ ", " ")
            for candidate in dict.fromkeys((raw, raw.rstrip(".,;:!?)"))):
                if candidate.startswith("~/"):
                    resolved = home_dir() / candidate[2:]
                elif Path(candidate).is_absolute():
                    resolved = Path(candidate)
                else:
                    resolved = path.parent / candidate
                if resolved.is_file():
                    found.append(resolved.resolve())
                    break
    return found


def with_claude_imports(files: list[Path]) -> list[Path]:
    """Add what each file imports, recursively and at most CLAUDE_IMPORT_DEPTH hops, once each."""
    result: list[Path] = []

    def visit(path: Path, depth: int) -> None:
        if path in result:
            return
        result.append(path)
        if depth < CLAUDE_IMPORT_DEPTH:
            for imported in claude_imports(path):
                visit(imported, depth + 1)

    for path in files:
        visit(path, 0)
    return result


def claude_plugin_enabled(plugin: str, target: Path) -> bool:
    """Resolve Claude Code's enabledPlugins ("name@marketplace": bool) for one plugin name.

    Precedence (code.claude.com/docs/en/settings-reference#enabledplugins, 2026-10-26): local
    .claude/settings.local.json over project .claude/settings.json over ~/.claude/settings.json.
    """
    resolved: dict[str, bool] = {}
    for path in (home_dir() / ".claude" / "settings.json", target / ".claude" / "settings.json",
                 target / ".claude" / "settings.local.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
        except (OSError, json.JSONDecodeError):
            continue
        plugins = data.get("enabledPlugins") if isinstance(data, dict) else None
        if isinstance(plugins, dict):
            resolved.update({key: value for key, value in plugins.items() if isinstance(value, bool)})
    return any(value for key, value in resolved.items() if key.split("@", 1)[0] == plugin)


CORE_SECTION_MARKER = re.compile(r"<!-- CORE · ([^·]+?) ·")


def core_section_names() -> list[str]:
    """The core sections this release ships, from each core file's marker; empty in an installed runtime."""
    names = []
    for source in sorted((BUNDLED_ROOT / "core").glob("*.md")):
        match = CORE_SECTION_MARKER.search(source.read_text(encoding="utf-8", errors="replace"))
        if match:
            names.append(match.group(1).strip())
    return names


def owned_instruction_file(path: Path, project_root: Path) -> bool:
    """True when the file belongs to this project or to a current install.

    That is a user-level rules file an install writes, any file inside this project (a clone may
    lack the untracked install record), or the rules of another project-scope install.
    """
    resolved = path.resolve()
    global_files = {candidate.resolve() for candidate in map(global_instruction_path, GLOBAL_INSTRUCTION_TARGETS) if candidate}
    if resolved in global_files or project_root.resolve() in resolved.parents:
        return True
    installation = load_state(resolved.parent).get("installation")
    return resolved.name in {"AGENTS.md", "CLAUDE.md"} and isinstance(installation, dict) and installation.get("scope") == "project"


def inspect_instructions(agent_id: str, agent: dict[str, Any], target: Path) -> tuple[dict[str, Any], list[dict[str, str]]]:
    sources, project_root = instruction_chain(agent, target)
    warnings: list[dict[str, str]] = []
    existing = [source for source in sources if source["exists"]]
    malformed = [source for source in existing if source["managed_status"] == "malformed"]
    for source in malformed:
        warnings.append(
            doctor_warning(
                "malformed-instruction-metadata",
                f"Managed instruction metadata is malformed in {source['path']}",
                "Re-run install for this target after preserving any foreign content.",
            )
        )
    loaded = loaded_rule_files(agent_id, target)
    loaded_records = [instruction_source(path, "loaded") for path in loaded] if loaded is not None else existing
    own_text = {
        source["path"]: Path(source["path"]).read_text(encoding="utf-8", errors="replace")
        for source in loaded_records if source["exists"]
    }
    # A file carries the core only if its own text holds the core sections: an import-only
    # CLAUDE.md says core=true, but the AGENTS.md it imports is the copy that loads (and counts).
    full_cores = [source for source in loaded_records if source["generated_core"] is True
                  and CORE_SECTION_MARKER.search(own_text.get(source["path"], ""))]
    duplicate_tokens = max(0, sum(source["core_tokens"] for source in full_cores) - max(
        (source["core_tokens"] for source in full_cores), default=0
    ))
    tool = TOOL_NAMES.get(agent_id, agent_id)
    if len(full_cores) > 1:
        warnings.append(
            doctor_warning(
                "duplicate-managed-core",
                f"{tool} loads the full managed core from {len(full_cores)} files: "
                + ", ".join(source["path"] for source in full_cores) + ".",
                "If collaborators can rely on the global layer, reinstall the project with --profile-only; keep the full project copy when self-containment is intentional.",
            )
        )
    for source in loaded_records:
        text = Path(source["path"]).read_text(encoding="utf-8", errors="replace") if source["exists"] else ""
        old_marker = LEGACY_BEGIN in text or OLDER_BEGIN in text
        if not (old_marker or (source["managed_status"] != "unmanaged" and source["exists"])):
            continue
        if source["managed_status"] == "missing" or (
            not old_marker and owned_instruction_file(Path(source["path"]), project_root)
        ):
            continue
        why = (" Claude Code reads AGENTS.md here only because no CLAUDE.md exists in this folder or above it."
               if agent_id == "claude" and Path(source["path"]).name == "AGENTS.md" else "")
        warnings.append(
            doctor_warning(
                "legacy-managed-block",
                f"{tool} loads {source['path']}, which holds an AgentSmith block outside this project that no "
                f"current install owns (for example, one left by an earlier setup.sh-era install).{why}",
                "Keep the rules through a current install instead, then delete the block from that file by hand; "
                "uninstall does not touch it.",
            )
        )
    project_installation = load_state(target).get("installation")
    if isinstance(project_installation, dict) and project_installation.get("include_core") is False:
        present = {
            name.strip()
            for source in loaded_records if source["exists"]
            for name in CORE_SECTION_MARKER.findall(Path(source["path"]).read_text(encoding="utf-8", errors="replace"))
        }
        recorded = project_installation.get("core_sections")
        expected = core_section_names() or (
            [name for name in recorded if isinstance(name, str)] if isinstance(recorded, list) else []
        )
        missing = [name for name in expected if name not in present] if expected else ([] if present else ["all"])
        if missing:
            warnings.append(doctor_warning(
                "profile-only-core-missing",
                f"This project installed profile-only rules, but {tool} loads no file with these core sections: "
                + ", ".join(missing) + ". The consent, secrets and identity rules live there.",
                f"Install the core for {tool} at user level (agentsmith install --global), or reinstall "
                "the project without --profile-only.",
            ))
    if agent_id == "claude" and not claude_plugin_enabled("superpowers", target):
        for source in loaded_records:
            text = Path(source["path"]).read_text(encoding="utf-8", errors="replace") if source["exists"] else ""
            named = sorted(set(re.findall(r"superpowers:[a-z0-9-]+", text)))
            if named:
                warnings.append(doctor_warning(
                    "superpowers-not-enabled",
                    f"{source['path']} names {', '.join(named[:4])}{' and more' if len(named) > 4 else ''}, "
                    "but the superpowers plugin is not enabled in Claude Code's settings.",
                    "Enable it with /plugin, or accept that the rule falls back to doing the step by hand.",
                ))
    canonical = project_root / "AGENTS.md"
    if agent_id == "claude" and canonical.is_file() and managed_block(canonical.read_text(encoding="utf-8", errors="replace")):
        generated = project_root / "CLAUDE.md"
        if not generated.is_file():
            warnings.append(
                doctor_warning(
                    "missing-generated-copy",
                    f"Claude generated copy is missing: {generated}",
                    "Re-run install with --agent claude for this project.",
                )
            )
        else:
            canonical_record = instruction_source(canonical, "project")
            generated_record = instruction_source(generated, "project")
            canonical_meta = (canonical_record["generated_core"], canonical_record["profiles"])
            generated_meta = (generated_record["generated_core"], generated_record["profiles"])
            canonical_block = managed_block(canonical.read_text(encoding="utf-8"))
            generated_block = managed_block(generated.read_text(encoding="utf-8"))
            expected_blocks = {canonical_block}
            with contextlib.suppress(CliError):
                expected_blocks.add(claude_import_block(canonical_block))
            if canonical_meta != generated_meta or generated_block not in expected_blocks:
                warnings.append(
                    doctor_warning(
                        "conflicting-generator-metadata",
                        "Canonical AGENTS.md and Claude's generated copy disagree.",
                        "Re-run install so CLAUDE.md is regenerated from canonical AGENTS.md.",
                    )
                )
    path = next((source["path"] for source in reversed(existing)), str(project_root / "AGENTS.md"))
    state = "malformed" if malformed else ("healthy" if existing else "missing")
    return {
        "declared": str(agent.get("instructions", {}).get("discovery", "unverified")),
        "state": state,
        "path": path,
        "sources": sources,
        "combined_tokens": sum(max(1, len(text) // 4) for text in own_text.values()),
        "duplicate_tokens": duplicate_tokens,
        "loaded_files": [source["path"] for source in loaded_records if source["exists"]],
    }, warnings


def directory_snapshot(path: Path, root: Path | None = None) -> dict[Path, bytes]:
    if path.is_symlink() or not path.is_dir():
        return {}
    boundary = root.resolve() if root is not None else path.parent.resolve()
    normalized = path.resolve()
    snapshot = {
        item.relative_to(normalized): item.read_bytes()
        for item in inventory_files(boundary, normalized)
    }
    for item in normalized.rglob("*"):
        if item.is_symlink():
            snapshot[item.relative_to(normalized)] = (
                b"\0AGENTSMITH-SYMLINK\0" + os.fsencode(os.readlink(item))
            )
    return snapshot


def classify_skill_directories(
    agent_id: str,
    target: Path,
    installation: dict[str, Any] | None = None,
    *,
    infer_bundled_ownership: bool | None = None,
) -> dict[Path, dict[str, set[str]]]:
    canonical_root = target / ".agents" / "skills"
    roots = [canonical_root]
    adapter_root = target / ".claude" / "skills"
    if agent_id == "claude":
        roots.append(adapter_root)
    bundled_root = BUNDLED_ROOT / "skills"
    bundled = (
        {path.name: directory_snapshot(path, bundled_root) for path in bundled_root.iterdir() if path.is_dir()}
        if bundled_root.is_dir()
        else None
    )
    if installation is None:
        stored_installation = load_state(target).get("installation")
        if infer_bundled_ownership is None:
            infer_bundled_ownership = not isinstance(stored_installation, dict)
        installation = stored_installation
    if infer_bundled_ownership is None:
        infer_bundled_ownership = False
    installation = installation if isinstance(installation, dict) else {}
    inventory = installation.get("managed_files", [])
    inventory = inventory if isinstance(inventory, list) else []
    inventory_root = "home" if installation.get("scope") == "global" else "target"
    result: dict[Path, dict[str, set[str]]] = {
        root: {"managed": set(), "stale": set(), "foreign": set()} for root in roots
    }

    def recorded_files(installed: Path) -> dict[str, str]:
        prefix = installed.relative_to(target).as_posix() + "/"
        return {
            item["path"]: item["sha256"]
            for item in inventory
            if isinstance(item, dict)
            and item.get("root") == inventory_root
            and isinstance(item.get("path"), str)
            and isinstance(item.get("sha256"), str)
            and item["path"].startswith(prefix)
        }

    canonical_groups = result[canonical_root]
    if canonical_root.is_dir():
        for installed in canonical_root.iterdir():
            if not installed.is_dir():
                continue
            if infer_bundled_ownership and bundled is not None and installed.name in bundled:
                state = "managed" if directory_snapshot(installed, target) == bundled[installed.name] else "stale"
                canonical_groups[state].add(installed.name)
                continue
            recorded = recorded_files(installed)
            current = {
                path.relative_to(target).as_posix(): file_sha256(path)
                for path in inventory_files(target, installed)
            }
            if not recorded:
                canonical_groups["foreign"].add(installed.name)
            elif current == recorded:
                canonical_groups["managed"].add(installed.name)
            else:
                canonical_groups["stale"].add(installed.name)

    if agent_id != "claude":
        return result

    adapter_groups = result[adapter_root]
    canonical_owned = canonical_groups["managed"] | canonical_groups["stale"]
    if adapter_root.is_dir():
        for installed in adapter_root.iterdir():
            if not installed.is_dir():
                continue
            inferred_owned = bool(
                infer_bundled_ownership and bundled is not None and installed.name in bundled
            )
            if installed.name not in canonical_owned and not inferred_owned:
                adapter_groups["foreign"].add(installed.name)
                continue
            canonical = canonical_root / installed.name
            if canonical.is_dir():
                matches = directory_snapshot(installed, target) == directory_snapshot(canonical, target)
            else:
                matches = bool(bundled is not None and directory_snapshot(installed, target) == bundled[installed.name])
            adapter_groups["managed" if matches else "stale"].add(installed.name)
    return result


def inspect_skills(agent_id: str, agent: dict[str, Any], target: Path) -> dict[str, Any]:
    classifications = classify_skill_directories(agent_id, target)
    roots = list(classifications)
    canonical = classifications[roots[0]]
    managed_names = canonical["managed"] | canonical["stale"]
    canonical_customized_names = set(canonical["stale"])
    adapter_diverged_names: set[str] = set()
    if agent_id == "claude":
        adapter = classifications[roots[1]]
        adapter_present = adapter["managed"] | adapter["stale"]
        adapter_diverged_names = set(adapter["stale"]) | (managed_names - adapter_present)
    foreign_names = set().union(*(groups["foreign"] for groups in classifications.values()))
    state = (
        "stale" if adapter_diverged_names
        else "customized" if canonical_customized_names
        else "managed" if managed_names
        else "foreign" if foreign_names
        else "missing"
    )
    return {
        "declared": str(agent.get("skills_tools", {}).get("agent_skills", {}).get("client_support", "unverified")),
        "state": state,
        "path": str(roots[0]),
        "paths": [str(path) for path in roots],
        "managed_names": sorted(managed_names),
        "stale_names": sorted(canonical_customized_names | adapter_diverged_names),
        "canonical_customized_names": sorted(canonical_customized_names),
        "adapter_diverged_names": sorted(adapter_diverged_names),
        "foreign_names": sorted(foreign_names),
    }


# Files a skill tells the user to create when needed. No install ships them, and their absence is
# the normal state: while .harness/AUTONOMY_PAUSED exists, autonomous runs refuse to start.
SKILL_ON_DEMAND_PATHS = frozenset({".harness/AUTONOMY_PAUSED"})
SKILL_PATH_REFERENCE = re.compile(r"(?<![\w./-])(?:\.agentsmith|\.harness|scripts|templates)/[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*/?")


def missing_skill_paths(target: Path, names: Iterable[str]) -> dict[str, list[str]]:
    """Paths a managed skill tells the agent to use that this install does not have.

    Skills often name the installed path and the source-checkout path as alternatives (for
    example `.harness/templates/plan.md` or `templates/plan.md`), so a citation counts as present
    when any cited path with the same file name exists. Paths with a placeholder (`<id>`, `*`),
    folder paths and on-demand markers (SKILL_ON_DEMAND_PATHS) are created at run time and are
    skipped.
    """
    result: dict[str, list[str]] = {}
    for name in sorted(names):
        skill = target / ".agents" / "skills" / name / "SKILL.md"
        try:
            text = skill.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        cited = []
        for match in SKILL_PATH_REFERENCE.finditer(text):
            path = match.group(0).rstrip(".")
            if (path.endswith("/") or path in SKILL_ON_DEMAND_PATHS
                    or text[match.end():match.end() + 1] in {"<", "*", "{"}):
                continue
            cited.append(path)
        present = {Path(path).name for path in cited if (target / path).exists()}
        missing = sorted({path for path in cited if Path(path).name not in present})
        if missing:
            result[name] = missing
    return result


def opencode_duplicate_skill_names(target: Path) -> list[str]:
    """Return skill names OpenCode discovers in both a Claude and an Agent Skills folder."""
    switches = ("OPENCODE_DISABLE_CLAUDE_CODE", "OPENCODE_DISABLE_CLAUDE_CODE_SKILLS", "OPENCODE_DISABLE_EXTERNAL_SKILLS")
    if any(os.environ.get(name, "").strip().lower() in {"1", "true"} for name in switches):
        return []

    def names(folder: str) -> set[str]:
        found: set[str] = set()
        for base in (home_dir(), target):
            root = base / folder / "skills"
            if root.is_dir():
                found.update(entry.name for entry in root.iterdir() if entry.is_dir())
        return found

    return sorted(names(".claude") & names(".agents"))


def inspect_mcp(agent_id: str, agent: dict[str, Any], target: Path) -> dict[str, Any]:
    declared = str(agent.get("skills_tools", {}).get("mcp", {}).get("client_support", "unverified"))
    managed_names: list[str] = []
    foreign_names: list[str] = []
    if agent_id == "claude":
        path = target / ".mcp.json"
        try:
            servers = json.loads(path.read_text(encoding="utf-8")).get("mcpServers", {}) if path.exists() else {}
        except json.JSONDecodeError:
            return {"declared": declared, "state": "malformed", "path": str(path), "managed_names": [], "foreign_names": []}
        owned = load_state(target).get("claude_mcp_added", [])
        owned = owned if isinstance(owned, list) else []
        managed_names = sorted(name for name in owned if name in servers)
        foreign_names = sorted(name for name in servers if name not in owned)
    elif agent_id == "codex":
        path = target / ".codex" / "config.toml"
        text = path.read_text(encoding="utf-8", errors="replace") if path.exists() else ""
        try:
            servers = tomllib.loads(text).get("mcp_servers", {}) if text else {}
        except tomllib.TOMLDecodeError:
            return {"declared": declared, "state": "malformed", "path": str(path), "managed_names": [], "foreign_names": []}
        block = re.search(rf"(?ms)^{re.escape(TEXT_BEGIN)}\n(.*?)^{re.escape(TEXT_END)}", text)
        managed_names = sorted(set(re.findall(r"^\[mcp_servers\.([^]]+)\]", block.group(1), re.MULTILINE))) if block else []
        foreign_names = sorted(name for name in servers if name not in managed_names)
    else:
        path = target / "AGENTS.md"
        servers = {}
    state = "managed" if managed_names else ("foreign" if foreign_names else "missing")
    return {
        "declared": declared,
        "state": state,
        "path": str(path),
        "managed_names": managed_names,
        "foreign_names": foreign_names,
    }


def hook_commands(path: Path) -> tuple[list[str], str]:
    if not path.exists():
        return [], "missing"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return [], "malformed"
    commands: list[str] = []
    def walk(value: Any) -> None:
        if isinstance(value, dict):
            if isinstance(value.get("command"), str):
                commands.append(value["command"])
            for child in value.values():
                walk(child)
        elif isinstance(value, list):
            for child in value:
                walk(child)
    walk(data.get("hooks", {}))
    return commands, "parsed"


# Pre-tool hooks known to rewrite shell commands so the agent sees filtered output, with the way to
# get raw output. Unknown hooks are not classified: doctor cannot tell what a foreign command does.
OUTPUT_REWRITERS = (
    ("rtk", re.compile(r"(?:^|[\s/\\\"'])rtk(?:\.exe)?[\"']?\s+hook\b"), "prefix the command with `rtk proxy`"),
)


def output_rewriting_hooks(agent_id: str, target: Path) -> list[dict[str, str]]:
    """Find known output-rewriting PreToolUse hooks on the shell tool in every settings file the client reads."""
    if agent_id == "claude":
        paths = [home_dir() / ".claude" / "settings.json", target / ".claude" / "settings.json",
                 target / ".claude" / "settings.local.json"]
    elif agent_id == "codex":
        paths = [codex_home() / "hooks.json", target / ".codex" / "hooks.json"]
    else:
        return []
    found: list[dict[str, str]] = []
    for path in dict.fromkeys(paths):
        try:
            data = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
        except (OSError, json.JSONDecodeError):
            continue
        groups = data.get("hooks", {}).get("PreToolUse", []) if isinstance(data, dict) and isinstance(data.get("hooks"), dict) else []
        for group in groups if isinstance(groups, list) else []:
            if not isinstance(group, dict):
                continue
            matcher = group.get("matcher") or "*"
            try:
                shell = matcher == "*" or any(re.fullmatch(f"(?:{matcher})", tool) for tool in ("Bash", "shell"))
            except (re.error, TypeError):
                shell = False
            handlers = group.get("hooks", [])
            for handler in handlers if shell and isinstance(handlers, list) else []:
                command = handler.get("command") if isinstance(handler, dict) else None
                for name, pattern, raw in OUTPUT_REWRITERS if isinstance(command, str) else ():
                    if pattern.search(command):
                        found.append({"tool": name, "command": command, "path": str(path), "raw": raw})
    return found


def inspect_hooks(agent_id: str, agent: dict[str, Any], target: Path) -> dict[str, Any]:
    config = home_dir() / ".claude" / "settings.json" if agent_id == "claude" else codex_home() / "hooks.json"
    commands, parse_state = hook_commands(config) if agent_id in {"claude", "codex"} else ([], "missing")
    runtime = (target / ".agentsmith" / "agentsmith.py").resolve()
    if agent_id in {"claude", "codex"}:
        project_config = target / (".claude/settings.json" if agent_id == "claude" else ".codex/hooks.json")
        project_commands, project_state = hook_commands(project_config)
        commands += project_commands
        if project_state == "malformed":
            parse_state = "malformed"
    managed_commands = [command for command in commands if managed_hook_name(command) is not None]
    legacy_commands = [
        command for command in commands
        if any(name in command for name in ("handoff-on-keyword.sh", "context-budget-nudge.sh", "ui-design-reminder.sh"))
    ]
    # The guard runs guard.py, not agentsmith.py; doctor checks it on its own row.
    stale_commands = [command for command in managed_commands
                      if str(runtime) not in command and managed_hook_name(command) != "guard"] + legacy_commands
    git_hook = ""
    scanner_current = False
    git_root = doctor_project_root(target)
    hook_dir = doctor_git(git_root, "rev-parse", "--git-path", "hooks")
    if hook_dir and hook_dir.returncode == 0:
        resolved = Path(hook_dir.stdout.strip())
        if not resolved.is_absolute():
            resolved = git_root / resolved
        git_hook_path = resolved / "pre-commit"
        git_hook = str(git_hook_path)
        if git_hook_path.exists():
            hook_text = git_hook_path.read_text(encoding="utf-8", errors="replace")
            scanner_current = str(runtime) in hook_text and "hook git-pre-commit" in hook_text
            if "agentsmith" in hook_text.casefold() and not scanner_current:
                stale_commands.append(hook_text.strip())
    current_runtime = bool(managed_commands) and not stale_commands
    state = "malformed" if parse_state == "malformed" else (
        "stale" if stale_commands else ("managed" if managed_commands or scanner_current else ("foreign" if commands else "missing"))
    )
    return {
        "declared": str(agent.get("native_runtime", {}).get("hooks", {}).get("client_support", "unverified")),
        "state": state,
        "path": str(config),
        "commands": commands,
        "managed_commands": managed_commands,
        "stale_commands": stale_commands,
        "current_runtime": current_runtime,
        "scanner_path": git_hook,
        "scanner_current": scanner_current,
    }


def inspect_guard(agent_id: str, target: Path) -> dict[str, Any]:
    """The guard's hooks for one agent in this project and in the user's configuration."""
    try:
        guard_install = guard_module()
    except ImportError:  # a partial runtime copy; the runtime row reports the missing file
        return {"state": "unknown", "paths": [], "hooks": [], "findings": []}
    if agent_id not in guard_install.AGENTS:
        return {"state": "unsupported", "paths": [], "hooks": [], "findings": []}
    sources = [path for _, path in guard_config_paths(target, [agent_id], False, retired=True)]
    sources += [path for _, path in guard_config_paths(target, [agent_id], True, strict=False)]
    recorded = False
    for root in (target, home_dir()):
        installation = load_state(root).get("installation", {})
        capabilities = installation.get("capabilities", {}) if isinstance(installation, dict) else {}
        recorded |= bool(isinstance(capabilities, dict) and capabilities.get("guard")
                         and agent_id in installation.get("agents", [])
                         and (agent_id != "freehand" or installation.get("scope") == "global"))
    return guard_install.inspect(agent_id, list(dict.fromkeys(sources)), recorded=recorded,
                                 version=lambda: guard_install.client_version("claude"))


def inspect_statusline(agent_id: str) -> dict[str, Any]:
    if agent_id == "claude":
        path = home_dir() / ".claude" / "settings.json"
        if not path.exists():
            return {"declared": "supported", "state": "missing", "active": False, "path": str(path)}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return {"declared": "supported", "state": "malformed", "active": False, "path": str(path)}
        if not isinstance(data, dict):
            return {"declared": "supported", "state": "malformed", "active": False, "path": str(path)}
        value = data.get("statusLine")
        ownership = load_state(home_dir()).get("native_statuslines", {})
        owned = ownership.get("claude", {}) if isinstance(ownership, dict) else {}
        if "statusLine" not in data:
            state = "missing"
        elif not value or data.get("disableAllHooks") is True:
            state = "disabled"
        elif isinstance(owned, dict) and value == owned.get("value"):
            files = owned.get("files", {})
            current = isinstance(files, dict) and bool(files) and all(
                Path(raw).is_file()
                and isinstance(expected_hash, str)
                and file_sha256(Path(raw)) == expected_hash
                for raw, expected_hash in files.items()
            )
            state = "managed" if current else "stale"
        else:
            state = "configured"
        return {
            "declared": "supported",
            "state": state,
            "active": state in {"managed", "configured"} or (
                state == "stale"
                and isinstance(owned, dict)
                and isinstance(owned.get("files"), dict)
                and bool(owned["files"])
                and all(Path(raw).is_file() for raw in owned["files"])
            ),
            "path": str(path),
        }
    if agent_id == "codex":
        path = codex_home() / "config.toml"
        if not path.exists():
            return {"declared": "supported", "state": "builtin", "active": True, "path": str(path)}
        try:
            data = tomllib.loads(path.read_text(encoding="utf-8"))
        except tomllib.TOMLDecodeError:
            return {"declared": "supported", "state": "malformed", "active": False, "path": str(path)}
        tui = data.get("tui", {})
        if not isinstance(tui, dict):
            state = "malformed"
        elif "status_line" not in tui:
            state = "builtin"
        elif not isinstance(tui.get("status_line"), list) or not all(
            isinstance(value, str) for value in tui["status_line"]
        ):
            state = "malformed"
        elif tui["status_line"] == []:
            state = "disabled"
        else:
            state = "configured"
        return {
            "declared": "supported",
            "state": state,
            "active": state in {"builtin", "configured"},
            "path": str(path),
        }
    return {"declared": "unsupported", "state": "unsupported", "active": False, "path": ""}


def inspect_runtime(agent: dict[str, Any], target: Path) -> dict[str, Any]:
    installation = load_state(target).get("installation", {})
    runtime_record = installation.get("runtime", {}) if isinstance(installation, dict) else {}
    central = isinstance(runtime_record, dict) and runtime_record.get("mode") == "central-standalone"
    path = resolve_central_runtime(runtime_record) if central else target / ".agentsmith" / "agentsmith.py"
    expected = Path(__file__).resolve()
    if not path.exists():
        state = "missing"
    elif central:
        state = "current"
    elif hashlib.sha256(path.read_bytes()).digest() == hashlib.sha256(expected.read_bytes()).digest():
        state = "current"
    else:
        state = "stale"
    autonomous = target / ".agentsmith" / "autonomous-run.py"
    expected_autonomous = autonomous_source()
    autonomous_state = "missing"
    if autonomous.exists():
        autonomous_state = "current" if expected_autonomous.exists() and autonomous.read_bytes() == expected_autonomous.read_bytes() else "stale"
    ownership = load_state(target)
    installation = ownership.get("installation", {}) if isinstance(ownership, dict) else {}
    if not isinstance(installation, dict):
        installation = {}
    required_payloads = []
    if installation.get("scope") == "project" and not installation.get("assemble_only"):
        if central:  # the program is the runtime; only an active guard has files of its own in the project
            capabilities = installation.get("capabilities")
            if isinstance(capabilities, dict) and capabilities.get("guard"):
                recorded = installation.get("runtime_files")
                paths = {item.get("path") for item in recorded if isinstance(item, dict)} if isinstance(recorded, list) else set()
                required_payloads = [relative for relative in GUARD_RUNTIME_FILES if relative in paths]
        else:
            required_payloads = list(all_runtime_files())
        if "software-dev" in installation.get("profiles", []):
            required_payloads.extend(AUTONOMOUS_PAYLOADS)
    missing_payloads = [relative for relative in required_payloads
                        if not (target / relative).is_file() or (target / relative).is_symlink()]
    modified_files: list[str] = []
    for root, record in ((target, installation), (home_dir(), load_state(home_dir()).get("installation", {}))):
        recorded = record.get("runtime_files", []) if isinstance(record, dict) else []
        for item in recorded if isinstance(recorded, list) else []:
            if not isinstance(item, dict) or not isinstance(item.get("path"), str):
                continue
            path_on_disk = root / item["path"]
            if path_on_disk.is_file() and not path_on_disk.is_symlink() and file_sha256(path_on_disk) != item.get("sha256"):
                modified_files.append(item["path"] if root == target else str(path_on_disk))
    # Availability is diagnostic, not permission to launch or an installation failure.
    dependencies = {name: {"available": shutil.which(name) is not None,
                           "path": shutil.which(name) or ""}
                    for name in ("git", "claude", "codex")}
    sandbox = "sandbox-exec" if sys.platform == "darwin" else "bwrap" if sys.platform.startswith("linux") else ""
    dependencies["verifier_sandbox"] = {"available": bool(sandbox and shutil.which(sandbox)),
                                        "path": (shutil.which(sandbox) or "") if sandbox else ""}
    return {
        "declared": str(agent.get("native_runtime", {}).get("lifecycle", {}).get("agentsmith_management", "unverified")),
        "state": state,
        "path": str(path),
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else "",
        "autonomous_path": str(autonomous),
        "autonomous_state": autonomous_state,
        "required_payloads": required_payloads,
        "missing_payloads": missing_payloads,
        "modified_files": sorted(dict.fromkeys(modified_files)),
        "dependencies": dependencies,
        "ownership_state_path": str(target / ".agentsmith" / "state.json"),
        "ownership_state_present": (target / ".agentsmith" / "state.json").is_file(),
    }


def inspect_safety(agent_id: str, expected: str | None = None, claude_root: Path | None = None) -> dict[str, Any]:
    """Name the safety mode the native settings show; `expected` decides between modes that share them.

    `claude_root` is a project directory: its shared settings win over the user settings when they
    set a mode, as in Claude Code's own precedence. None reads only the user settings."""
    if agent_id == "claude":
        path = home_dir() / ".claude" / "settings.json"
        project = claude_root / ".claude" / "settings.json" if claude_root is not None else None
        if project is not None and project.is_file():
            try:
                project_data = json.loads(project.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                return {"state": "malformed", "path": str(project), "values": {}}
            permissions = project_data.get("permissions") if isinstance(project_data, dict) else None
            if isinstance(permissions, dict) and "defaultMode" in permissions:
                path = project
        if not path.exists():
            return {"state": "missing", "path": str(path), "values": {}}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return {"state": "malformed", "path": str(path), "values": {}}
        mode = data.get("permissions", {}).get("defaultMode") if isinstance(data.get("permissions", {}), dict) else None
        values = {"defaultMode": mode}
        return {"state": safety_state("claude", values, expected), "path": str(path), "values": values}
    if agent_id == "codex":
        path = codex_home() / "config.toml"
        if not path.exists():
            return {"state": "missing", "path": str(path), "values": {}}
        try:
            data = tomllib.loads(path.read_text(encoding="utf-8"))
        except tomllib.TOMLDecodeError:
            return {"state": "malformed", "path": str(path), "values": {}}
        values = {"approval_policy": data.get("approval_policy"), "sandbox_mode": data.get("sandbox_mode")}
        return {"state": safety_state("codex", values, expected), "path": str(path), "values": values}
    return {"state": "unsupported", "path": "", "values": {}}


def safety_state(agent_id: str, values: dict[str, Any], expected: str | None) -> str:
    matches = [mode for mode in SAFETY_MODES if NATIVE_SAFETY[mode][agent_id] == values]
    if expected in matches:
        return str(expected)
    return matches[0] if matches else "foreign"


def container_safety_advisory(agent_id: str, state: str, evidence: list[str]) -> dict[str, str] | None:
    """Cautious Codex inside a container cannot start its sandbox, so every command would fail."""
    if agent_id != "codex" or state != "cautious" or not evidence:
        return None
    return doctor_warning(
        "codex-cautious-in-container",
        f"Codex cautious safety needs its sandbox, which usually cannot start in a container ({', '.join(evidence)}).",
        "Re-run install with --safety container, or with --assemble-only to keep your own Codex settings.",
    )


def git_text(directory: Path, *arguments: str) -> str | None:
    """stdout of a read-only Git query, or None when Git is missing or the query fails."""
    try:
        result = doctor_git(directory, *arguments)
    except OSError:
        return None
    return result.stdout if result is not None and result.returncode == 0 else None


def managed_block_behind_default(target: Path) -> list[dict[str, str]]:
    """Report a managed block that the default branch has updated while this branch has not."""
    root_text = git_text(target, "rev-parse", "--show-toplevel")
    if not root_text:
        return []
    root = Path(root_text.strip())
    default = (git_text(root, "symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD") or "").strip()
    if not default:
        default = next((name for name in ("main", "master")
                        if git_text(root, "rev-parse", "--verify", "--quiet", f"refs/heads/{name}") is not None), "")
    base = (git_text(root, "merge-base", "HEAD", default) or "").strip() if default else ""
    if not base:
        return []

    def block(text: str | None) -> str:
        try:
            return managed_block(text) if text else ""
        except CliError:
            return ""

    findings = []
    for name in ("AGENTS.md", "CLAUDE.md"):
        path = root / name
        current = block(path.read_text(encoding="utf-8", errors="replace") if path.is_file() else None)
        newer = block(git_text(root, "show", f"{default}:{name}"))
        if current and newer and current != newer and current == block(git_text(root, "show", f"{base}:{name}")):
            findings.append(doctor_warning(
                "managed-block-behind-default-branch",
                f"The managed block in {path} is older than the one on {default}; this branch runs outdated rules.",
                f"Merge or rebase onto {default}, or re-run install, before relying on these rules.",
            ))
    return findings


FEEDBACK_OPEN_DAYS = 30
HARNESS_REVIEW_DAYS = 60
HARNESS_REVIEW_RECORDS = 10


def feedback_surface_problem(root: Path, surface: str) -> str:
    """Why a feedback record's Surface no longer holds, or "" when it holds or names nothing checkable.

    Grammar: `file: <path> | text: <literal line>` (the text part is optional) or `verify: <phase>`.
    """
    value = re.sub(r"<!--.*?-->", "", surface).strip()
    phase = re.fullmatch(r"verify:\s*(\S+)", value)
    if phase:
        config = root / ".harness" / "verify.conf"
        text = config.read_text(encoding="utf-8", errors="replace") if config.is_file() else ""
        found = re.search(rf"(?m)^\s*{re.escape(phase.group(1))}\s*::", text)
        return "" if found else f"verify phase {phase.group(1)} is gone"
    named = re.fullmatch(r"file:\s*([^|]+?)\s*(?:\|\s*text:\s*(.+))?", value)
    if not named:
        return ""
    path = root / named.group(1)
    if not path.is_file():
        return f"{named.group(1)} is gone"
    if named.group(2) and named.group(2).strip() not in path.read_text(encoding="utf-8", errors="replace"):
        return f"{named.group(1)} no longer contains the recorded text"
    return ""


def feedback_findings(target: Path) -> list[dict[str, str]]:
    """Feedback records left open too long, and a harness review that is overdue (docs/feedback/README.md)."""
    folder = doctor_project_root(target) / "docs" / "feedback"
    if not folder.is_dir():
        return []
    today = dt.date.today()

    def date_in(text: str, pattern: str) -> dt.date | None:
        match = re.search(pattern, text)
        try:
            return dt.date.fromisoformat(match.group(1)) if match else None
        except ValueError:
            return None

    records: list[tuple[str, dt.date | None, str]] = []
    gone: list[str] = []
    for path in sorted(folder.glob("[0-9][0-9][0-9][0-9]-*.md")):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        status = re.search(r"\*\*Status:\*\*\s*([a-z-]+)", text)
        records.append((path.name, date_in(text, r"\*\*Date:\*\*\s*(\d{4}-\d{2}-\d{2})"), status.group(1) if status else ""))
        if status and status.group(1) == "applied":
            surface = re.search(r"(?m)^- \*\*Surface:\*\*(.*)$", text)
            problem = feedback_surface_problem(folder.parent.parent, surface.group(1) if surface else "")
            if problem:
                gone.append(f"{path.name} ({problem})")
    findings = []
    if gone:
        findings.append(doctor_warning(
            "feedback-surface-missing",
            "Applied feedback records whose named surface is gone: " + "; ".join(gone),
            "Restore the rule, file or verify phase, or reopen the record: the fix it describes no longer holds.",
        ))
    stale = [name for name, date, status in records
             if status == "open" and date and (today - date).days > FEEDBACK_OPEN_DAYS]
    if stale:
        findings.append(doctor_warning(
            "feedback-open-too-long",
            f"Feedback records open for more than {FEEDBACK_OPEN_DAYS} days: " + ", ".join(stale),
            "Land each bounded edit and set Status to applied, or mark it wont-fix with one line of why.",
        ))
    readme = folder / "README.md"
    review_text = readme.read_text(encoding="utf-8", errors="replace") if readme.is_file() else ""
    reviewed = date_in(review_text, r"_Last harness review:\s*(\d{4}-\d{2}-\d{2})")
    since = [date for _, date, _ in records if date and (reviewed is None or date > reviewed)]
    if since and (len(since) >= HARNESS_REVIEW_RECORDS
                  or (today - (reviewed or min(since))).days > HARNESS_REVIEW_DAYS):
        findings.append(doctor_warning(
            "harness-review-overdue",
            f"{len(since)} feedback record(s) since the last harness review "
            f"({reviewed.isoformat() if reviewed else 'none recorded'}).",
            f"Run the harness review, then record it as `_Last harness review: YYYY-MM-DD_` in {readme}"
            + ("." if readme.is_file() else " (a missing file counts as never reviewed; `agentsmith new-feedback` creates it)."),
        ))
    return findings


WORKTREE_LIMIT = 10
DISK_FREE_MIN_BYTES = 5 * 1024 ** 3


def workspace_findings(target: Path, *, worktree_limit: int = WORKTREE_LIMIT,
                       free_min: int = DISK_FREE_MIN_BYTES) -> list[dict[str, str]]:
    """Stale or many Git worktrees, and low free disk: the slow failures of parallel agent work."""
    findings = []
    listing = git_text(target, "worktree", "list", "--porcelain")
    if listing:
        entries = [block.splitlines() for block in listing.strip().split("\n\n") if block.strip()]
        paths = [next((line[9:] for line in entry if line.startswith("worktree ")), "") for entry in entries]
        prunable = [path for path, entry in zip(paths, entries) if any(line.startswith("prunable") for line in entry)]
        if prunable:
            findings.append(doctor_warning(
                "stale-worktrees",
                "Git still lists worktrees whose folders are gone: " + ", ".join(prunable),
                "Check that nothing unmerged lives only there, then run `git worktree prune`.",
            ))
        if len(entries) - 1 > worktree_limit:
            findings.append(doctor_warning(
                "many-worktrees",
                f"This repository has {len(entries) - 1} linked worktrees (more than {worktree_limit}).",
                "Remove the worktrees of merged or abandoned work; each one holds disk and stale state.",
            ))
    try:
        free = shutil.disk_usage(target).free
    except OSError:
        free = None
    if free is not None and free < free_min:
        findings.append(doctor_warning(
            "low-disk-space",
            f"Only {free / 1024 ** 3:.1f} GiB is free on the disk that holds {target}.",
            "Free space before long runs: builds, worktrees and logs fail midway when the disk fills.",
        ))
    return findings


def hook_firing_counts(target: Path) -> tuple[dict[str, int], list[str]]:
    """Count hook firings in the last HOOK_LOG_WINDOW_DAYS from the project and user logs."""
    now = dt.datetime.now(dt.timezone.utc)
    cutoff = now - dt.timedelta(days=HOOK_LOG_WINDOW_DAYS)
    # Allow a little clock skew; a later time is a broken clock or a planted line, not a firing.
    latest = now + dt.timedelta(minutes=5)
    counts: dict[str, int] = {}
    paths: list[str] = []
    for root in dict.fromkeys((target.resolve() / ".agentsmith", home_dir().resolve() / ".agentsmith")):
        path = root / HOOK_LOG_DIR / HOOK_LOG_NAME
        if path.is_symlink() or not path.is_file():
            continue
        paths.append(str(path))
        try:
            lines = path.read_bytes()[-HOOK_LOG_MAX_BYTES:].decode("utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            try:
                event = json.loads(line)
                when = dt.datetime.strptime(event["ts"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)
                hook = event["hook"]
            except (ValueError, KeyError, TypeError):
                continue
            if isinstance(hook, str) and re.fullmatch(r"[a-z0-9-]{1,64}", hook) and cutoff <= when <= latest:
                counts[hook] = counts.get(hook, 0) + 1
    return dict(sorted(counts.items())), paths


def hook_firing_report(target: Path, hooks: dict[str, Any], counts: dict[str, int], logs: list[str]) -> tuple[dict[str, Any], list[dict[str, str]]]:
    installed = {name for name in (managed_hook_name(command) for command in hooks["managed_commands"]) if name}
    if hooks["scanner_current"]:
        installed.add("git-pre-commit")
    # A hook installed inside the window has not had the chance to fire, so silence proves nothing yet.
    # Every install rewrites state.json, so its age is the time since the last install.
    record = state_path(target) if load_state(target).get("installation") else state_path(home_dir())
    try:
        age_days = (time.time() - record.stat().st_mtime) / 86400
    except OSError:
        age_days = 0.0
    # The guard logs to its own guard-events.jsonl and runs on every tool call; its row in the
    # doctor report says whether it is active, so silence here would be a false alarm.
    unused = sorted(installed - set(counts) - {"guard"}) if age_days >= HOOK_LOG_WINDOW_DAYS else []
    warnings = []
    if unused:
        warnings.append(doctor_warning(
            "hook-unused-30-days",
            f"These installed hooks did not fire in the last {HOOK_LOG_WINDOW_DAYS} days: " + ", ".join(unused),
            "Advisory: a hook that never acts only costs time; consider removing it. A safety gate "
            "that never blocks may still be worth keeping.",
        ))
    return {"window_days": HOOK_LOG_WINDOW_DAYS, "counts": counts, "installed": sorted(installed),
            "unused": unused, "logs": logs}, warnings


def cmd_doctor(args: argparse.Namespace) -> int:
    assistants = assistant_selection(args)
    if assistants:
        return cmd_doctor_assistants(args, assistants)
    selected = resolve_agents(args.agent, args.platform)
    target = Path(args.target or os.getcwd()).resolve()
    rows = {row["id"]: row for row in compatibility_rows(selected)}
    result: dict[str, Any] = {}
    unhealthy = False
    firing_counts, firing_logs = hook_firing_counts(target)
    # Findings about the project, not one agent; every agent's report carries them.
    project_findings = managed_block_behind_default(target) + feedback_findings(target) + workspace_findings(target) \
        + pack_requirement_findings(target)
    for agent_id in selected:
        agent = rows[agent_id]
        instructions, warnings = inspect_instructions(agent_id, agent, target)
        skills = inspect_skills(agent_id, agent, target)
        mcp = inspect_mcp(agent_id, agent, target)
        hooks = inspect_hooks(agent_id, agent, target)
        guard = inspect_guard(agent_id, target)
        statusline = inspect_statusline(agent_id)
        runtime = inspect_runtime(agent, target)
        installation = load_state(target).get("installation", {})
        installation = installation if isinstance(installation, dict) else {}
        global_installation = load_state(home_dir()).get("installation", {})
        global_installation = global_installation if isinstance(global_installation, dict) else {}
        recorded_safety = {**global_installation.get("safety", {}), **installation.get("safety", {})}
        safety = inspect_safety(agent_id, expected=recorded_safety.get(agent_id),
                                claude_root=target if installation.get("scope") == "project" else None)
        capabilities = {
            "instructions": instructions,
            "skills": skills,
            "mcp": mcp,
            "hooks": hooks,
            "statusline": statusline,
            "runtime": runtime,
        }
        if runtime["missing_payloads"]:
            warnings.append(doctor_warning(
                "required-runtime-payload-missing",
                "Required installed runtime payloads are missing or unsafe: " + ", ".join(runtime["missing_payloads"]),
                "Re-run install or the reviewed update to restore the managed runtime.",
            ))
        if runtime["modified_files"]:
            warnings.append(doctor_warning(
                "runtime-file-modified",
                "Installed runtime files differ from what install recorded: " + ", ".join(runtime["modified_files"]),
                "Hooks, verify receipts and runs from this runtime are not the shipped code. Re-run install "
                "or the reviewed update to restore it.",
            ))
        if AUTONOMOUS_PAYLOADS[0] in runtime["required_payloads"]:
            unavailable = [name for name, dependency in runtime["dependencies"].items() if not dependency["available"]]
            if unavailable:
                warnings.append(doctor_warning(
                    "autonomous-adapter-unavailable", "Autonomous execution dependencies are unavailable: " + ", ".join(unavailable),
                    "Install or select supported local adapters before starting an autonomous run.",
                ))
        for name in ("skills", "mcp", "hooks", "statusline", "runtime"):
            capability = capabilities[name]
            if capability["declared"] in {"supported", "native"} and capability["state"] == "missing":
                warnings.append(
                    doctor_warning(
                        "declared-capability-missing",
                        f"{name} is declared available for {agent_id}, but no matching installed state was found.",
                        f"Re-run install with the intended {name} option if this project needs it.",
                    )
                )
        for rewriter in output_rewriting_hooks(agent_id, target):
            warnings.append(doctor_warning(
                "output-rewriting-hook",
                f"{TOOL_NAMES.get(agent_id, agent_id)} runs `{rewriter['command']}` before shell commands "
                f"({rewriter['path']}); {rewriter['tool']} rewrites commands, so the agent sees filtered output.",
                f"Output quoted as proof (tests, verify) must come from a raw run: {rewriter['raw']}, "
                "or quote the verify receipt.",
            ))
        if hooks["state"] == "stale":
            warnings.append(
                doctor_warning(
                    "stale-managed-command",
                    "A managed hook or scanner command points at a stale/foreign AgentSmith runtime.",
                    "Re-run install with the relevant hook flags; foreign commands will be preserved.",
                )
            )
        if skills["canonical_customized_names"]:
            warnings.append(
                doctor_warning(
                    "canonical-skill-customized",
                    "Canonical AgentSmith skill customizations are present: "
                    + ", ".join(skills["canonical_customized_names"]),
                    "Review or retain these supported canonical customizations; Claude adapters mirror them.",
                )
            )
        if skills["adapter_diverged_names"]:
            warnings.append(
                doctor_warning(
                    "skill-adapter-diverged",
                    "Claude's derived skill adapter differs from canonical content: "
                    + ", ".join(skills["adapter_diverged_names"]),
                    "Re-run install with --with-skills to regenerate owned adapters.",
                )
            )
        for skill_name, paths in missing_skill_paths(target, skills["managed_names"]).items():
            warnings.append(doctor_warning(
                "skill-path-missing",
                f"Skill {skill_name} cites {', '.join(paths)}, which this install does not have.",
                "Re-run install with the profile that ships these files, or tell the skill's user what to use instead.",
            ))
        duplicate_skills = opencode_duplicate_skill_names(target) if agent_id == "opencode" else []
        if duplicate_skills:
            warnings.append(
                doctor_warning(
                    "duplicate-skill-discovery",
                    "OpenCode finds these skills in both .claude/skills and .agents/skills and keeps one "
                    "copy at random: " + ", ".join(duplicate_skills),
                    "Set OPENCODE_DISABLE_CLAUDE_CODE_SKILLS=1 in OpenCode's environment so it reads only .agents/skills.",
                )
            )
        ignored_config = ignored_opencode_config_home() if agent_id == "opencode" else None
        opencode_rules = global_instruction_path("opencode")
        if ignored_config is not None and opencode_rules is not None and opencode_rules.is_file():
            warnings.append(
                doctor_warning(
                    "opencode-xdg-config-ignored",
                    f"OpenCode reads user rules from {ignored_config / 'opencode' / 'AGENTS.md'} because "
                    f"XDG_CONFIG_HOME is set, so {opencode_rules} is not loaded.",
                    f"Unset XDG_CONFIG_HOME or set it to {home_dir() / '.config'}.",
                )
            )
        expanded = any(capabilities[name]["state"] == "managed" for name in ("skills", "mcp", "hooks"))
        advisory = container_safety_advisory(agent_id, safety["state"], detect_container())
        if advisory:
            warnings.append(advisory)
        if safety["state"] == "trusted" and expanded:
            warnings.append(
                doctor_warning(
                    "trusted-expanded-surface",
                    "Trusted safety is combined with managed MCP, skills, or hooks.",
                    "Use cautious safety unless this expanded tool surface is deliberately trusted.",
                )
            )
        hook_firings, firing_warnings = hook_firing_report(target, hooks, firing_counts, firing_logs)
        warnings.extend(firing_warnings)
        warnings.extend(doctor_warning(code, message, recommendation) for code, message, recommendation in guard["findings"])
        warnings.extend(dict(finding) for finding in project_findings)
        selected_capabilities = {**global_installation.get("capabilities", {}), **installation.get("capabilities", {})}
        effect_records = {"project": installation.get("effects", {}), "user": global_installation.get("effects", {})}
        result[agent_id] = {**capabilities, "safety": safety, "warnings": warnings, "hook_firings": hook_firings,
                            "effects": {**effect_records["user"], **effect_records["project"]},
                            "effect_records": effect_records, "selected_capabilities": selected_capabilities,
                            "memory_startup": {"selected": bool(selected_capabilities.get("memory_startup")),
                                               "native_delivery": "unverified", "orca_delivery": "unverified"},
                            "guard": {key: guard[key] for key in ("state", "paths", "hooks")}}
        unhealthy |= instructions["state"] in {"missing", "malformed"}
        unhealthy |= bool(skills["adapter_diverged_names"])
        unhealthy |= bool(runtime["missing_payloads"])
        unhealthy |= bool(runtime["modified_files"])
        unhealthy |= guard["state"] == "broken"  # a broken guard blocks every tool call
    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        for agent_id, capabilities in result.items():
            print(agent_id)
            show_capability_effects(capabilities.get("selected_capabilities", {}))
            for name in ("instructions", "skills", "mcp", "hooks", "statusline", "runtime"):
                state = capabilities[name]
                print(f"  {name:<12} {state['state']:<9} declared={state['declared']}{' path=' + state['path'] if state['path'] else ''}")
            print(f"  {'safety':<12} {capabilities['safety']['state']:<9} path={capabilities['safety']['path']}")
            guard_row = capabilities["guard"]
            print(f"  {'guard':<12} {guard_row['state']:<9} hooks={len(guard_row['hooks'])}"
                  + "".join(f" path={item['path']}" for item in guard_row["hooks"]))
            instruction_state = capabilities["instructions"]
            print(
                f"  instruction tokens combined={instruction_state['combined_tokens']} "
                f"duplicate={instruction_state['duplicate_tokens']}"
            )
            for source in instruction_state["sources"]:
                fingerprint = source["sha256"][:12] if source["sha256"] else "-"
                profiles = ",".join(source["profiles"]) or "-"
                print(
                    f"    {source['scope']:<7} {source['managed_status']:<9} core={source['generated_core']} "
                    f"profiles={profiles} tokens={source['tokens']} sha256={fingerprint} path={source['path']}"
                )
            firings = capabilities["hook_firings"]
            shown = ", ".join(f"{name}={count}" for name, count in firings["counts"].items()) or "none"
            print(f"  hook firings ({firings['window_days']} days): {shown}")
            for warning in capabilities["warnings"]:
                suffix = f" Fix: {warning['recommendation']}" if warning["recommendation"] else ""
                print(f"  WARNING [{warning['code']}] {warning['message']}{suffix}")
    return 1 if unhealthy and args.strict else 0


def profile_catalog() -> list[dict[str, Any]]:
    """Load stable public metadata and prove it matches the shipped profile sources."""
    try:
        payload = json.loads(PROFILE_CATALOG_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise CliError(f"Cannot load profile catalog {PROFILE_CATALOG_PATH}: {exc}") from exc
    profiles = payload.get("profiles", [])
    if not isinstance(profiles, list):
        raise CliError("Profile catalog must contain a profiles list")
    source_names = {path.stem for path in (BUNDLED_ROOT / "profiles").glob("*.md")}
    catalog_names = {item.get("name") for item in profiles if isinstance(item, dict)}
    if source_names and source_names != catalog_names:
        raise CliError("Profile catalog and profile source files do not match")
    result: list[dict[str, Any]] = []
    for item in sorted(profiles, key=lambda value: value["name"]):
        name = item["name"]
        preset = ROOT / "config" / "verify-presets" / f"{name}.conf"
        result.append({
            **item,
            "work_types": [item["label"]],
            "verification_preset": (
                f"config/verify-presets/{preset.name}" if preset.is_file() else "profile-defined manual gates"
            ),
        })
    return result


def profile_purpose(name: str) -> str:
    if name.startswith("project:"):
        return f"Project-owned profile in {project_profile_relative(name.removeprefix('project:'))}."
    match = next((item for item in profile_catalog() if item["name"] == name), None)
    return match["purpose"] if match else "Profile source is unavailable; inspect the installation metadata."


def status_capability(state: str, summary: str) -> dict[str, str]:
    allowed = {"managed", "customized", "not-configured", "missing", "drifted", "unknown"}
    return {"state": state if state in allowed else "unknown", "summary": summary}


def status_instruction_chain(
    target: Path,
    project_installation: dict[str, Any] | None,
    global_installation: dict[str, Any] | None,
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    agents: list[str] = []
    for installation in (global_installation, project_installation):
        if not isinstance(installation, dict):
            continue
        for agent_id in installation.get("agents", []):
            if isinstance(agent_id, str) and agent_id in AGENT_IDS and agent_id not in agents:
                agents.append(agent_id)
    if not agents:
        agents = ["codex"]

    rows = {row["id"]: row for row in compatibility_rows(agents)}
    discovered: dict[str, dict[str, Any]] = {}
    source_agents: dict[str, set[str]] = {}
    for agent_id in agents:
        for source in instruction_chain(rows[agent_id], target)[0]:
            key = str(Path(source["path"]).resolve())
            discovered.setdefault(key, source)
            source_agents.setdefault(key, set()).add(agent_id)
    if "claude" in agents:
        adapter = target / "CLAUDE.md"
        if adapter.is_file():
            key = str(adapter.resolve())
            discovered[key] = instruction_source(adapter.resolve(), "generated-adapter")
            source_agents.setdefault(key, set()).add("claude")

    expected_profiles: dict[str, list[str]] = {}
    expected_core: dict[str, bool] = {}
    if isinstance(global_installation, dict):
        for source in discovered.values():
            if source["scope"] == "global":
                expected_profiles[source["path"]] = [
                    value for value in global_installation.get("profiles", []) if isinstance(value, str)
                ]
                expected_core[source["path"]] = bool(global_installation.get("include_core", True))
    if isinstance(project_installation, dict):
        for source in discovered.values():
            if source["scope"] in {"project", "nested", "generated-adapter"}:
                expected_profiles[source["path"]] = [
                    value for value in project_installation.get("profiles", []) if isinstance(value, str)
                ]
                expected_core[source["path"]] = bool(project_installation.get("include_core", True))

    duplicate_paths: set[str] = set()
    for agent_id in agents:
        full_cores = [
            source["path"]
            for key, source in discovered.items()
            if agent_id in source_agents.get(key, set())
            and source["exists"]
            and source["generated_core"] is True
        ]
        if len(full_cores) > 1:
            duplicate_paths.update(full_cores)
    warnings: list[dict[str, str]] = []
    result: list[dict[str, Any]] = []
    scope_order = {"global": 0, "project": 1, "nested": 2, "generated-adapter": 3}
    for source in sorted(discovered.values(), key=lambda item: (scope_order[item["scope"]], item["path"])):
        state = source["managed_status"]
        if source["path"] in duplicate_paths:
            state = "duplicated"
        elif source["managed"] and source["path"] in expected_profiles and (
            source["profiles"] != expected_profiles[source["path"]]
            or source["generated_core"] != expected_core[source["path"]]
        ):
            state = "drifted"
        if state == "unmanaged":
            state = "unmanaged"
        elif state not in {"managed", "missing", "drifted", "duplicated", "malformed"}:
            state = "malformed"
        result.append(
            {
                "scope": source["scope"],
                "path": str(Path(source["path"]).resolve()),
                "state": state,
                "profiles": list(source["profiles"]),
                "includes_core": source["generated_core"],
            }
        )
    if duplicate_paths:
        warnings.append(
            doctor_warning(
                "duplicate-managed-core",
                "More than one active instruction source contains the full managed core.",
                "Keep the project self-contained or switch it to profile-only after confirming the global layer is available.",
            )
        )
    for source in result:
        if source["state"] in {"drifted", "malformed"}:
            warnings.append(
                doctor_warning(
                    "instruction-drift",
                    f"Instruction source does not match its installation record: {source['path']}",
                    "Review foreign content, then re-run the matching install or profile switch.",
                )
            )
    return result, warnings


def status_verification(target: Path) -> tuple[dict[str, Any], list[dict[str, str]]]:
    config = safe_update_path(target, ".harness/verify.conf")
    try:
        plan = build_verification_plan(target)
    except CliError as exc:
        empty = {category: {"state": "missing", "evidence": []} for category in VERIFICATION_CATEGORIES}
        return (
            {
                "config_path": str(config),
                "configured_phases": [],
                "coverage": empty,
                "gaps": ["Verification discovery could not inspect this target."],
            },
            [doctor_warning("verification-unavailable", str(exc), "Run verify discover after resolving the path or configuration problem.")],
        )
    phases = [
        {
            "label": phase["label"],
            "command": phase["command"],
            "source": "agentsmith" if phase["origin"] == "agentsmith-placeholder" else "user",
        }
        for phase in plan["existing_phases"]
    ]
    coverage = {
        name: {"state": cell["state"], "evidence": list(cell["evidence"])}
        for name, cell in plan["coverage"].items()
    }
    gaps = sorted(
        {
            cell["gap"]
            for cell in plan["coverage"].values()
            if isinstance(cell.get("gap"), str) and cell["gap"]
        }
    )
    warnings = [doctor_warning(item["code"], item["message"], "") for item in plan["warnings"]]
    warnings.extend(doctor_warning(item["code"], item["message"], "Review verify discover output.") for item in plan["unresolved"])
    return {
        "config_path": str(config),
        "configured_phases": phases,
        "coverage": coverage,
        "gaps": gaps,
    }, warnings


AGENTSMITH_ORIGIN = re.compile(r"(?i)^(?:https?://|ssh://git@|git@)github\.com[:/]PromptPartner/agentsmith(?:\.git)?/?$")


def origin_remote_url(target: Path) -> str | None:
    """The origin remote as Git records it locally; never contacts the remote."""
    try:
        result = subprocess.run(
            ["git", "-C", str(target), "config", "--get", "remote.origin.url"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", check=False, timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    return result.stdout.strip() or None


def is_copied_agentsmith_source(target: Path) -> bool:
    """A clone or copy of the AgentSmith source whose origin is not AgentSmith itself.

    Its AGENTS.md is AgentSmith's own contributor agreement. A user who copied the folder needs the
    setup questions first, not that agreement. A legacy install in a user's own project has no
    AgentSmith source tree, so it stays `legacy`."""
    if not ((target / "agentsmith.py").is_file() and (target / "core").is_dir() and (target / "AGENT-INSTALL.md").is_file()):
        return False
    url = origin_remote_url(target)
    return url is None or not AGENTSMITH_ORIGIN.match(url)


def build_status(target: Path) -> dict[str, Any]:
    target = target.expanduser().resolve()
    if not target.is_dir():
        raise CliError(f"Status target is not a directory: {target}")
    project_state = load_state(target)
    global_state = load_state(home_dir().resolve())
    project_installation = project_state.get("installation")
    global_installation = global_state.get("installation")
    project_installation = project_installation if isinstance(project_installation, dict) else None
    global_installation = global_installation if isinstance(global_installation, dict) else None
    chain, warnings = status_instruction_chain(target, project_installation, global_installation)

    if project_installation and bool(project_installation.get("include_core", True)):
        topology_kind = "self-contained-project"
        topology_summary = "The project carries its own managed core and work profile instructions."
        topology_source = str(state_path(target).resolve())
    elif project_installation and global_installation:
        topology_kind = "layered"
        topology_summary = "A global managed core is combined with project profile instructions."
        topology_source = f"{state_path(home_dir().resolve()).resolve()} -> {state_path(target).resolve()}"
    elif project_installation:
        topology_kind = "incomplete"
        topology_summary = "The project expects a global layer, but no global installation record is available."
        topology_source = str(state_path(target).resolve())
    elif any(source["scope"] == "project" and source["state"] in {"managed", "drifted", "duplicated", "malformed"}
             for source in chain) and is_copied_agentsmith_source(target):
        topology_kind = "copied"
        topology_summary = ("This folder is a copy of the AgentSmith source. Its AGENTS.md is AgentSmith's "
                            "contributor agreement, not rules for your work.")
        topology_source = str((target / "AGENTS.md").resolve())
    elif global_installation:
        topology_kind = "global-only"
        topology_summary = "Only the global AgentSmith installation record applies to this target."
        topology_source = str(state_path(home_dir().resolve()).resolve())
    elif any(source["state"] in {"managed", "drifted", "duplicated", "malformed"} for source in chain):
        topology_kind = "legacy"
        topology_summary = "Managed instructions exist without a current installation record."
        topology_source = next(source["path"] for source in chain if source["state"] != "missing")
    else:
        topology_kind = "unmanaged"
        topology_summary = "No managed AgentSmith installation was found for this target."
        topology_source = str(target)

    active_installation = project_installation or global_installation or {}
    profile_source = "project" if project_installation else "global" if global_installation else "unknown"
    active_profiles = [
        {"name": name, "source": profile_source, "purpose": profile_purpose(name)}
        for name in active_installation.get("profiles", [])
        if isinstance(name, str)
    ]
    if not active_profiles:
        legacy_profiles = next((source["profiles"] for source in reversed(chain) if source["profiles"]), [])
        active_profiles = [
            {"name": name, "source": "legacy", "purpose": profile_purpose(name)} for name in legacy_profiles
        ]

    installations = [item for item in (global_installation, project_installation) if isinstance(item, dict)]
    capabilities: dict[str, Any] = {
        "skills": False,
        "mcp": [],
        "hooks": False,
        "handoff_hooks": False,
        "ui_design_hook": False,
        "memory_startup": False,
    }
    safety: dict[str, Any] = {}
    managed_files: list[Any] = []
    for installation in installations:
        installation_safety = installation.get("safety", {})
        if isinstance(installation_safety, dict):
            safety.update(installation_safety)
        installed_capabilities = installation.get("capabilities", {})
        if isinstance(installed_capabilities, dict):
            capabilities["skills"] = bool(capabilities["skills"] or installed_capabilities.get("skills"))
            for name in ("hooks", "handoff_hooks", "ui_design_hook", "memory_startup"):
                capabilities[name] = bool(capabilities[name] or installed_capabilities.get(name))
            installed_mcp = installed_capabilities.get("mcp", [])
            if isinstance(installed_mcp, list):
                capabilities["mcp"] = list(dict.fromkeys([*capabilities["mcp"], *installed_mcp]))
        installed_files = installation.get("managed_files", [])
        if isinstance(installed_files, list):
            managed_files.extend(installed_files)
    runtime_candidates: list[Path] = []
    for root, installation in ((target, project_installation), (home_dir().resolve(), global_installation)):
        if not installation:
            continue
        runtime_record = installation.get("runtime", {})
        if isinstance(runtime_record, dict) and runtime_record.get("mode") == "central-standalone" and isinstance(runtime_record.get("path"), str):
            runtime_candidates.append(resolve_central_runtime(runtime_record))
        else:
            runtime_candidates.append(root / ".agentsmith" / "agentsmith.py")
    runtime = next(
        (path for path in runtime_candidates if path.is_file()),
        runtime_candidates[0] if runtime_candidates else target / ".agentsmith" / "agentsmith.py",
    )
    managed_capabilities = {
        "safety": status_capability("managed" if safety else "not-configured", f"{len(safety)} managed agent safety setting(s)." if safety else "No managed native safety setting is recorded."),
        "skills": status_capability("managed" if capabilities.get("skills") else "not-configured", "Managed skills are installed." if capabilities.get("skills") else "Managed skills are not enabled."),
        "mcp": status_capability("managed" if capabilities.get("mcp") else "not-configured", f"{len(capabilities.get('mcp', []))} managed MCP server(s)." if isinstance(capabilities.get("mcp"), list) and capabilities.get("mcp") else "Managed MCP servers are not enabled."),
        "hooks": status_capability("managed" if any(capabilities.get(name) for name in ("hooks", "handoff_hooks", "ui_design_hook", "memory_startup")) else "not-configured", "Managed hooks are enabled." if any(capabilities.get(name) for name in ("hooks", "handoff_hooks", "ui_design_hook", "memory_startup")) else "Managed hooks are not enabled."),
        "runtime": status_capability("managed" if runtime.is_file() else "missing", f"Runtime present at {runtime}." if runtime.is_file() else "No project-local AgentSmith runtime was found."),
        "owned_files": status_capability("managed" if managed_files else "not-configured", f"{len(managed_files)} managed file(s) are recorded." if managed_files else "No additional managed-file inventory is recorded."),
    }
    verification, verification_warnings = status_verification(target)
    warnings.extend(verification_warnings)

    if topology_kind == "unmanaged":
        next_action = {
            "command": native_command("agentsmith", "profiles", "recommend", "--target", str(target)),
            "reason": "Choose an evidence-backed work profile before installing managed instructions.",
        }
    elif topology_kind == "copied":
        next_action = {
            "command": native_command("agentsmith", "install", "--wizard", "--target", "<your-project>"),
            "reason": ("Follow AGENT-INSTALL.md and ask its setup questions before any other work: "
                       f"{(target / 'AGENT-INSTALL.md').resolve()}. Without the CLI, use its no-CLI path."),
        }
    elif any(source["state"] in {"drifted", "malformed"} for source in chain):
        next_action = {
            "command": native_command("agentsmith", "doctor", "--target", str(target)),
            "reason": "Resolve instruction drift before changing the active profile.",
        }
    else:
        next_action = {
            "command": native_command("agentsmith", "verify", "discover", "--target", str(target)),
            "reason": "Review configured and uncovered evidence before running the project checks.",
        }
    return {
        "schema_version": 1,
        "target": str(target),
        "topology": {"kind": topology_kind, "source": topology_source, "summary": topology_summary},
        "active_profiles": active_profiles,
        "instruction_chain": chain,
        "managed_capabilities": managed_capabilities,
        "verification": verification,
        "warnings": warnings,
        "next_action": next_action,
    }


def cmd_status(args: argparse.Namespace) -> int:
    status = build_status(Path(args.target or os.getcwd()))
    if args.json:
        print(json.dumps(status, indent=2, ensure_ascii=False))
        return 0
    print(f"Topology: {status['topology']['kind']}")
    print(f"  {status['topology']['summary']}")
    print("Active profiles:")
    if status["active_profiles"]:
        for profile in status["active_profiles"]:
            print(f"  {profile['name']} ({profile['source']}): {profile['purpose']}")
    else:
        print("  none")
    print("Instruction chain:")
    for source in status["instruction_chain"]:
        print(f"  {source['scope']}: {source['state']} — {source['path']}")
    print("Managed capabilities:")
    for name, capability in status["managed_capabilities"].items():
        print(f"  {name}: {capability['state']} — {capability['summary']}")
    print("Verification:")
    print(f"  config: {status['verification']['config_path']}")
    for name, cell in status["verification"]["coverage"].items():
        print(f"  {name.replace('_', ' ')}: {cell['state']}")
    for warning in status["warnings"]:
        suffix = f" {warning['recommendation']}" if warning["recommendation"] else ""
        print(f"WARNING [{warning['code']}]: {warning['message']}{suffix}")
    print(f"Next action: {status['next_action']['reason']}")
    print(f"  {status['next_action']['command']}")
    return 0


def project_profile_catalog(target: Path) -> list[dict[str, Any]]:
    """The project's own profiles, named by selector. Links and odd names are skipped, never read."""
    directory = target.joinpath(*PROJECT_PROFILE_DIRECTORY)
    if contained_link_problem(target, directory) or not directory.is_dir() or directory.is_symlink():
        return []
    result = []
    for path in sorted(directory.glob("*.md")):
        if path.is_symlink() or not path.is_file() or not PROFILE_NAME.fullmatch(path.stem):
            continue
        result.append({
            "name": f"project:{path.stem}",
            "kind": "project",
            "purpose": profile_purpose(f"project:{path.stem}"),
            "examples": [],
            "verification_focus": "the gates written in the profile",
            "not_for": "other projects; it lives in this repository",
            "work_types": ["project-owned"],
            "verification_preset": "profile-defined manual gates",
        })
    return result


def cmd_profiles_list(args: argparse.Namespace) -> int:
    profiles = profile_catalog()
    if getattr(args, "target", None):
        profiles = sorted(
            [*profiles, *project_profile_catalog(Path(args.target).expanduser().resolve())],
            key=lambda profile: profile["name"],
        )
    if args.json:
        payload = {
            "schema_version": 1,
            "profiles": [
                {key: profile[key] for key in ("name", "purpose", "work_types", "verification_preset")}
                for profile in profiles
            ],
        }
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return 0
    for profile in profiles:
        print(f"{profile['name']} ({profile['kind']}): {profile['purpose']}")
        if profile["examples"]:
            print(f"  Examples: {', '.join(profile['examples'])}")
        print(f"  Verification focus: {profile['verification_focus']}")
        print(f"  Not for: {profile['not_for']}")
    return 0


def profile_recommendation(target: Path) -> dict[str, Any]:
    target = target.expanduser().resolve()
    plan = build_verification_plan(target)
    signals: list[dict[str, str]] = []
    profile_names: list[str] = []
    stack_profiles = {
        "python": "software-dev",
        "node": "software-dev",
        "go": "software-dev",
        "rust": "software-dev",
        "shell": "devops-setup",
        "documentation": "document-creation",
    }
    for stack in plan["detected_stacks"]:
        profile = stack_profiles[stack["name"]]
        if profile not in profile_names:
            profile_names.append(profile)
        for source in stack["evidence_paths"]:
            signals.append(
                {
                    "kind": f"{stack['name']}-evidence",
                    "source_path": source,
                    "detail": f"{stack['name'].title()} work signal under repository root {stack['root']}.",
                }
            )
    if not profile_names:
        inferred = detect_profile(target)
        profile_names.append(inferred)
        signals.append(
            {
                "kind": "repository-shape",
                "source_path": str(target),
                "detail": f"The repository shape maps to the {inferred} profile.",
            }
        )
    profile_names = profile_names[:2]
    gaps = [
        name.replace("_", " ")
        for name, cell in plan["coverage"].items()
        if cell["state"] != "configured"
    ]
    recommendations = [
        {
            "rank": index,
            "profile": name,
            "reason": f"Repository evidence matches {name} work and its verification model.",
            "tradeoffs": [
                "The profile changes the active quality gates, not the project files or verification commands.",
                "Review uncovered verification cells after switching.",
            ],
            "coverage_gaps": gaps,
        }
        for index, name in enumerate(profile_names, 1)
    ]
    command = native_command(
        "agentsmith", "profiles", "switch", "--target", str(target), "--profile", profile_names[0], "--dry-run"
    )
    return {
        "schema_version": 1,
        "target": str(target),
        "signals": sorted(signals, key=lambda item: (item["source_path"], item["kind"])),
        "recommendations": recommendations,
        "ambiguous": len(profile_names) > 1 or bool(plan["unresolved"]),
        "next_action": {
            "command": command,
            "reason": "Preview the managed instruction changes before switching profiles.",
        },
    }


def cmd_profiles_recommend(args: argparse.Namespace) -> int:
    payload = profile_recommendation(Path(args.target or os.getcwd()))
    if args.json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return 0
    for signal in payload["signals"]:
        print(f"Evidence: {signal['detail']} ({signal['source_path']})")
    for recommendation in payload["recommendations"]:
        print(f"{recommendation['rank']}. {recommendation['profile']}: {recommendation['reason']}")
    print(f"Next action: {payload['next_action']['reason']}")
    print(f"  {payload['next_action']['command']}")
    return 0


def render_profile_switch_document(path: Path, block: str, *, force: bool = False) -> tuple[bytes, bytes]:
    old = path.read_bytes() if path.exists() else b""
    try:
        text = old.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise CliError(f"Managed instruction reconciliation cannot preserve non-UTF-8 file {path}: {exc}") from exc
    newline = "\r\n" if b"\r\n" in old else "\n"
    replacement = block.replace("\r\n", "\n").replace("\n", newline).rstrip("\r\n")
    markers = validated_managed_markers(text, path)
    if markers:
        begin, end = markers
        pattern = re.compile(re.escape(begin) + r".*?" + re.escape(end), re.DOTALL)
        # A function, because subn reads a backslash in a replacement text (C:\Users) as an escape.
        rendered, count = pattern.subn(lambda _: replacement, text, count=1)
        if count != 1:
            raise CliError(f"Managed instruction reconciliation refused malformed markers in {path}")
    elif text and not force:
        # Exactly one line break before and after the block, whatever the text ends with, so
        # uninstall can remove precisely what install added and restore the original bytes.
        rendered = text + newline + replacement + newline
    else:
        rendered = replacement + newline
    return old, rendered.encode("utf-8")


def profile_switch_args(installation: dict[str, Any]) -> argparse.Namespace:
    operator = installation.get("operator", {})
    operator = operator if isinstance(operator, dict) else {}
    tracker = installation.get("tracker", {})
    tracker = tracker if isinstance(tracker, dict) else {}
    return argparse.Namespace(
        operator_name=operator.get("name"),
        operator_role=operator.get("role"),
        operator_bio=operator.get("bio"),
        tracker=tracker.get("name"),
        tracker_writes=tracker.get("writes"),
        tier=installation.get("tier") if installation.get("tier") in RULE_TIERS else None,
    )


def cmd_profiles_switch(args: argparse.Namespace) -> int:
    target = Path(args.target).expanduser().resolve()
    if not target.is_dir():
        raise CliError(f"Profile switch target is not a directory: {target}")
    state_file = safe_update_path(target, ".agentsmith/state.json")
    if not state_file.is_file():
        raise CliError("Profile switch requires an existing project installation manifest; run install first")
    try:
        state = json.loads(state_file.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise CliError(f"Cannot read project installation manifest {state_file}: {exc}") from exc
    if not isinstance(state, dict):
        raise CliError("Profile switch requires a valid project-scoped installation manifest")
    installation = validate_installation_manifest(state)
    if installation.get("scope") != "project":
        raise CliError("Profile switch requires a valid project-scoped installation manifest")
    profiles = csv(args.profile)
    if not profiles:
        raise CliError("Profile switch requires --profile NAME[,NAME...]")
    if len(profiles) != len(set(profiles)):
        raise CliError("Profile switch profile names must be unique")
    profiles = [selector for selector, _ in resolve_profiles(profiles, target)]
    agents = installation.get("agents", [])
    if not isinstance(agents, list) or not agents or any(agent not in AGENT_IDS for agent in agents):
        raise CliError("Project installation manifest has no valid managed agent selection")

    canonical, generated = instruction_paths(target, agents, False)
    destinations = [safe_update_path(target, path.relative_to(target)) for path in (*canonical, *generated)]
    for path in destinations:
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        validated_managed_markers(text, path)
    switch_args = profile_switch_args(installation)
    recovery = {
        "operator_name": str(switch_args.operator_name or ""),
        "operator_role": str(switch_args.operator_role or ""),
        "operator_bio": str(switch_args.operator_bio or ""),
        "tracker": str(switch_args.tracker or ""),
        "tracker_writes": str(switch_args.tracker_writes or "ask"),
    }
    block = build_instructions(
        switch_args,
        profiles,
        bool(installation.get("include_core", True)),
        recovery,
        target,
    )
    line_count = len(block.splitlines())
    token_estimate = len(block) // 4
    if line_count > STATIC_CONTEXT_MAX_LINES or token_estimate > STATIC_CONTEXT_MAX_TOKENS:
        raise CliError(
            f"Profile stack exceeds the static-context budget ({line_count} lines, ~{token_estimate} tokens); "
            "switch between dominant profiles instead of stacking them"
        )
    rendered = [
        (path, *render_profile_switch_document(path, project_instruction_block(path, target, block)))
        for path in destinations
    ]
    verification = build_verification_plan(target)
    config = safe_update_path(target, ".harness/verify.conf")
    gaps = [name.replace("_", " ") for name, cell in verification["coverage"].items() if cell["state"] != "configured"]
    next_state = json.loads(json.dumps(state))
    next_state["installation"]["profiles"] = profiles
    next_state_text = json.dumps(next_state, indent=2, ensure_ascii=False) + "\n"
    original_state_bytes = state_file.read_bytes()

    if args.dry_run:
        print("Profile switch dry run — no files changed.")
        for path, old, new in rendered:
            if old != new:
                print(f"Would update managed instructions in {path}")
            text = old.decode("utf-8") if old else ""
            block_text = managed_block(text)
            if (text.replace(block_text, "", 1) if block_text else text).strip():
                print(f"Preserve foreign content byte-for-byte in {path}")
        if state_file.read_text(encoding="utf-8") != next_state_text:
            print(f"Would update active profiles in {state_file}")
        print(f"Preserve every non-profile installation field in {state_file}")
        print(f"Preserve the hand-written verification configuration byte-for-byte: {config}")
        print("Unrepresented profile gates: " + (", ".join(gaps) if gaps else "none detected"))
        return 0

    changed = [(path, old, new) for path, old, new in rendered if old != new]
    for path, old, _ in changed:
        if not path.is_file() or path.read_bytes() != old:
            raise CliError(f"Profile switch is stale: instruction file changed during preflight: {path}")
    if state_file.read_bytes() != original_state_bytes:
        raise CliError("Profile switch is stale: installation manifest changed during preflight")
    backups: list[Path] = []
    try:
        for path, old, _ in changed:
            if old:
                backups.append(backup_file_exclusive(path, old, "Instruction"))
    except Exception:
        for created in backups:
            created.unlink(missing_ok=True)
        raise
    modes = {path: path.stat().st_mode & 0o777 if path.is_file() else None for path, _, _ in changed}
    try:
        for path, _, new in changed:
            atomic_write_bytes(path, new, mode=modes[path])
        if state_file.read_text(encoding="utf-8") != next_state_text:
            state_mode = state_file.stat().st_mode & 0o777
            atomic_write_bytes(state_file, next_state_text.encode("utf-8"), mode=state_mode)
    except Exception as exc:
        for path, old, _ in changed:
            try:
                atomic_write_bytes(path, old, mode=modes[path])
            except Exception:
                pass
        raise CliError(f"Profile switch failed and restored the original instruction bytes: {exc}") from exc
    ok(f"switched active project profile(s) to {', '.join(profiles)}")
    for path in backups:
        say(f"instruction backup: {path}")
    say(f"preserved verification configuration: {config}")
    say("unrepresented profile gates: " + (", ".join(gaps) if gaps else "none detected"))
    return 0


def parse_verify_conf(path: Path) -> list[tuple[str, str]]:
    phases = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        if not raw.strip() or raw.lstrip().startswith("#") or "::" not in raw:
            continue
        label, command = raw.split("::", 1)
        if command.strip():
            phases.append((label.strip(), command.strip()))
    return phases


LEAST_RESULTS_LINE = re.compile(r"# at least ([1-9][0-9]{0,8}) results: (\S.*)")
TERMINAL_COLOUR = re.compile(r"\x1b\[[0-9;]*m")


def least_results(conf: Path) -> dict[tuple[str, str], tuple[int, str]]:
    """How many results each phase must show, by (label, command), from the line directly above it:
    "# at least 20 results: PATTERN". A comment that starts with "at least" and has a colon or the word
    "result" was meant as one. If it cannot work it is an error: read as an ordinary comment, it would
    leave a check that proves less than its author thinks."""
    declared: dict[tuple[str, str], tuple[int, str]] = {}
    waiting: tuple[int, str] | None = None
    where = 0
    for number, raw in enumerate([*conf.read_text(encoding="utf-8").splitlines(), ""], 1):
        line = raw.strip()
        if waiting is not None:
            if line.startswith("#") or "::" not in line or not line.split("::", 1)[1].strip():
                raise CliError(f"{conf} line {where}: '# at least N results: PATTERN' must stand directly above its phase")
            label, command = line.split("::", 1)
            phase = (label.strip(), command.strip())
            if declared.get(phase, waiting) != waiting:
                raise CliError(f"{conf} line {where}: the same phase has two different '# at least' lines")
            declared[phase], waiting = waiting, None
        elif re.match(r"#\s*at\s+least\b.*(:|result)", line, re.IGNORECASE):
            where = number
            match = LEAST_RESULTS_LINE.fullmatch(raw.lstrip())  # a space at the end belongs to the pattern
            if match is None:
                raise CliError(f"{conf} line {number}: write '# at least N results: PATTERN', with N of 1 or more")
            try:
                re.compile(match.group(2))
            except re.error as exc:
                raise CliError(f"{conf} line {number}: the '# at least' pattern is not a valid regular expression: {exc}") from exc
            waiting = (int(match.group(1)), match.group(2))
    return declared


def results_seen(pattern: str, *outputs: Path) -> int:
    """The results in a phase's output. A pattern with a group reads a number from each match and adds them
    up; one without a group counts the lines it matches."""
    compiled, seen = re.compile(pattern), 0
    for output in outputs:
        with output.open(encoding="utf-8", errors="replace") as lines:
            for line in lines:
                line = TERMINAL_COLOUR.sub("", line).rstrip("\r\n")
                if not compiled.groups:
                    seen += compiled.search(line) is not None
                    continue
                for match in compiled.finditer(line):
                    number = (match.group(1) or "").replace(",", "")
                    seen += int(number) if re.fullmatch(r"[0-9]{1,12}", number) else 0
    return seen


VERIFICATION_CATEGORIES = (
    "build",
    "type_check",
    "lint_static_analysis",
    "unit_integration_tests",
    "dependency_risk",
    "secret_scan",
    "real_path_exercise",
    "judgment_evaluation",
)
VERIFICATION_STATES = {"configured", "recommended", "manual", "missing", "not-applicable"}
VERIFICATION_PLACEHOLDERS = {
    "python3 -c \"raise SystemExit('configure .harness/verify.conf')\"",
    'echo "wire real verification phases in .harness/verify.conf" && exit 1',
}
VERIFICATION_SCAN_SKIPS = {
    ".git", ".hg", ".svn", ".tox", ".venv", "__pycache__", "coverage", "dist", "node_modules",
    "target", "vendor", "venv",
}


def verification_is_placeholder(label: str, command: str) -> bool:
    return label == "unwired" and command in VERIFICATION_PLACEHOLDERS


VERIFICATION_SETUP_GAP = """[not configured] .harness/verify.conf holds only the generated `unwired` placeholder, so no project check ran.
This is a setup gap, not a failing check, and it never counts as verified.
Report it as "verification is not configured"; wiring the checks is the operator's call.
To wire them: agentsmith verify discover --target . --save .harness/verification-plan.json
Then review and apply: agentsmith verify apply --target . --plan .harness/verification-plan.json
Or replace the `unwired` line with one real check, for example: test :: pytest -q"""


def verification_relative_path(value: str, context: str, *, allow_dot: bool = False) -> Path:
    if not isinstance(value, str) or not value or "\0" in value:
        raise CliError(f"Verification plan {context} must be a non-empty relative path")
    path = Path(value)
    if value == "." and allow_dot:
        return path
    if path.is_absolute() or ".." in path.parts or not path.parts or value == ".":
        raise CliError(f"Verification plan {context} escapes the target: {value!r}")
    return path


def verification_repository_files(target: Path) -> list[Path]:
    """Return only files whose names can provide discovery evidence; never follow links."""
    selected: list[Path] = []
    manifest_names = {
        "Cargo.toml", "Makefile", "go.mod", "package.json", "pyproject.toml", "requirements.txt",
        "setup.cfg", "setup.py",
    }
    for directory, names, files in os.walk(target, followlinks=False):
        current = Path(directory)
        names[:] = sorted(
            name for name in names
            if name not in VERIFICATION_SCAN_SKIPS and not (current / name).is_symlink()
        )
        relative_directory = current.relative_to(target)
        for name in sorted(files):
            path = current / name
            if path.is_symlink() or not path.is_file():
                continue
            relative = path.relative_to(target)
            parts = relative.parts
            in_ci = len(parts) >= 3 and parts[:2] == (".github", "workflows") and path.suffix in {".yml", ".yaml"}
            in_tests = "tests" in parts[:-1] and (
                path.suffix in {".py", ".js", ".jsx", ".ts", ".tsx", ".go", ".rs"}
                or ".test." in name or ".spec." in name
            )
            root_readme = relative_directory == Path() and name.lower() in {"readme.md", "readme.rst"}
            docs_source = parts and parts[0] in {"doc", "docs"} and path.suffix.lower() in {".md", ".rst"}
            if name in manifest_names or name.startswith("requirements") and name.endswith(".txt"):
                selected.append(path)
            elif in_ci or in_tests or path.suffix == ".sh" or root_readme or docs_source:
                selected.append(path)
    configuration = safe_update_path(target, ".harness/verify.conf")
    if configuration.is_file() and not configuration.is_symlink() and configuration not in selected:
        selected.append(configuration)
    return sorted(set(selected), key=lambda path: path.relative_to(target).as_posix())


def verification_stack_root(target: Path, path: Path, roots: list[Path]) -> Path:
    containing = [root for root in roots if path == root or root in path.parents]
    return max(containing, key=lambda item: len(item.parts), default=target)


def verification_phase_categories(label: str, command: str) -> list[str]:
    label_tokens = set(re.findall(r"[a-z0-9]+", label.lower()))
    try:
        arguments = [item.strip('"').lower() for item in shlex.split(command, posix=os.name != "nt")]
    except ValueError:
        arguments = []
    executable = arguments[0] if arguments else ""
    tail = arguments[1:]
    python_module = tail[1] if executable in {"python", "python3", "py"} and len(tail) >= 2 and tail[0] == "-m" else ""
    # `agentsmith check <kind>` and `secret-scan` count through any launcher: on PATH or the project's own.
    launcher = executable.replace("\\", "/").rsplit("/", 1)[-1]
    data_check = None
    if launcher in {"agentsmith", "agentsmith.cmd", "agentsmith.exe"} and tail[:1] == ["check"] and len(tail) > 1:
        data_check = check_kind_categories().get(tail[1])
    categories: list[str] = []
    if label_tokens & {"build", "compile"} or (
        executable in {"go", "cargo"} and tail[:1] == ["build"]
    ) or (executable == "npm" and tail[:2] == ["run", "build"]):
        categories.append("build")
    if label_tokens & {"typecheck", "typing", "types"} or executable in {"mypy", "pyright", "tsc"} or python_module in {"mypy", "pyright"} or (
        executable == "npm" and tail[:2] == ["run", "typecheck"]
    ):
        categories.append("type_check")
    if label_tokens & {"lint", "static", "syntax"} or executable in {"ruff", "flake8", "shellcheck"} or python_module in {"ruff", "flake8"} or (
        executable == "cargo" and tail[:1] == ["clippy"]
    ) or (executable == "go" and tail[:1] == ["vet"]) or (executable == "bash" and tail[:1] == ["-n"]) or (
        data_check == "lint_static_analysis"
    ):
        categories.append("lint_static_analysis")
    if label_tokens & {"test", "tests", "unit", "integration"} or executable == "pytest" or python_module in {"unittest", "pytest"} or (
        executable in {"npm", "go", "cargo"} and tail[:1] == ["test"]
    ) or data_check == "unit_integration_tests":
        categories.append("unit_integration_tests")
    if label_tokens & {"audit", "vulnerability", "vulnerabilities", "dependency", "dependencies"} or executable in {"pip-audit", "govulncheck"} or python_module == "pip_audit" or (
        executable in {"cargo", "npm"} and tail[:1] == ["audit"]
    ):
        categories.append("dependency_risk")
    if label_tokens & {"secret", "secrets"} or executable in {"gitleaks", "trufflehog"} or (
        launcher in {"agentsmith", "agentsmith.cmd", "agentsmith.exe"} and tail[:1] == ["secret-scan"]
    ):
        categories.append("secret_scan")
    if label_tokens & {"exercise", "e2e", "smoke"} or "end-to-end" in label.lower() or data_check == "real_path_exercise":
        categories.append("real_path_exercise")
    if label_tokens & {"evaluation", "rubric", "review", "judgment"}:
        categories.append("judgment_evaluation")
    return categories


def verification_command_tool(command: str) -> str | None:
    try:
        arguments = shlex.split(command, posix=os.name != "nt")
    except ValueError:
        return None
    while arguments and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", arguments[0]):
        arguments.pop(0)
    if arguments and arguments[0].lower() == "env":
        arguments.pop(0)
        while arguments and (arguments[0].startswith("-") or re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", arguments[0])):
            arguments.pop(0)
    if not arguments:
        return None
    executable = arguments[0].strip('"')
    shell_builtins = {"!", ".", ":", "[", "case", "cd", "echo", "exit", "false", "for", "if", "printf", "set", "test", "true", "while", "{"}
    return None if executable.lower() in shell_builtins else executable


def verification_tool_available(tool: str | None, target: Path) -> bool:
    """Verify runs every phase from the project root, so a relative tool path is looked up there."""
    if tool is None:
        return True
    if ("/" in tool or "\\" in tool) and not Path(tool).is_absolute():
        return shutil.which(str(target / tool)) is not None
    return shutil.which(tool) is not None


def verification_command_is_noop(command: str) -> bool:
    """Identify direct success/output stubs that cannot prove a verification claim."""
    try:
        lexer = shlex.shlex(command, posix=os.name != "nt", punctuation_chars=";&|")
        lexer.whitespace_split = True
        arguments = list(lexer)
    except ValueError:
        return False
    operators = {"&&", "||", ";", "|", "&"}
    segments: list[list[str]] = [[]]
    joins: list[str] = []
    for argument in arguments:
        if argument in operators:
            joins.append(argument)
            segments.append([])
        else:
            segments[-1].append(argument)
    if not segments or any(not segment for segment in segments) or len(joins) != len(segments) - 1:
        return False
    if "&" in joins:
        return True

    def classify(segment: list[str]) -> tuple[bool, bool | None, bool]:
        words = list(segment)
        while words and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", words[0]):
            words.pop(0)
        if words and words[0].strip('"').lower() == "env":
            words.pop(0)
            while words and (words[0].startswith("-") or re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", words[0])):
                words.pop(0)
        if not words:
            return False, False, False
        executable = words[0].strip('"').lower().replace("\\", "/").rsplit("/", 1)[-1]
        tail = [item.strip('"') for item in words[1:]]
        if executable in {"echo", "printf"}:
            return True, True, False
        if executable in {":", "true"}:
            return True, True, False
        if executable == "false":
            return True, False, False
        if executable == "cd":
            return True, None, False
        if executable == "exit" and (not tail or len(tail) == 1 and re.fullmatch(r"\d+", tail[0])):
            return True, not tail or tail == ["0"], True
        return False, False, False

    status: bool | None = None
    for index, segment in enumerate(segments):
        join = joins[index - 1] if index else None
        should_execute = index == 0 or join in {";", "|"} or join == "&&" and status is not False or join == "||" and status is not True
        if not should_execute:
            continue
        no_op, status, terminates = classify(segment)
        if not no_op:
            return False
        if terminates:
            return True
    return True


def verification_proposal(
    category: str,
    label: str,
    command: str,
    detector: str,
    source_path: str,
    reason: str,
    *,
    confidence: str = "high",
    requires_review: bool = False,
) -> dict[str, Any]:
    return {
        "category": category,
        "label": label,
        "command": command,
        "detector": detector,
        "source_path": source_path,
        "reason": reason,
        "confidence_class": confidence,
        "requires_review": requires_review,
    }


def verification_python_metadata(path: Path, warnings: list[dict[str, str]]) -> dict[str, Any]:
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, tomllib.TOMLDecodeError) as exc:
        warnings.append({
            "code": "unreadable-python-manifest",
            "message": f"Could not inspect {path.name} as TOML: {exc}",
        })
        return {}
    return data if isinstance(data, dict) else {}


def build_verification_plan(target: Path) -> dict[str, Any]:
    target = target.expanduser().resolve()
    if not target.is_dir():
        raise CliError(f"Verification discovery target is not a directory: {target}")
    files = verification_repository_files(target)
    relative = {path: path.relative_to(target).as_posix() for path in files}
    warnings: list[dict[str, str]] = []

    manifest_stacks = {
        "pyproject.toml": "python", "requirements.txt": "python", "setup.cfg": "python", "setup.py": "python",
        "package.json": "node", "go.mod": "go", "Cargo.toml": "rust",
    }
    stack_evidence: dict[tuple[str, Path], set[str]] = {}
    roots_by_stack: dict[str, list[Path]] = {name: [] for name in ("python", "node", "go", "rust")}
    for path in files:
        name = path.name
        stack = manifest_stacks.get(name)
        if stack is None and name.startswith("requirements") and name.endswith(".txt"):
            stack = "python"
        if stack is None:
            continue
        root = path.parent
        roots_by_stack[stack].append(root)
        stack_evidence.setdefault((stack, root), set()).add(relative[path])

    python_roots = roots_by_stack["python"]
    for path in files:
        rel = relative[path]
        if "tests" in path.relative_to(target).parts[:-1] and path.suffix == ".py":
            root = verification_stack_root(target, path, python_roots)
            stack_evidence.setdefault(("python", root), set()).add(rel)
    has_primary_stacks = bool(stack_evidence)
    if not has_primary_stacks:
        shell_files = [path for path in files if path.suffix == ".sh"]
        documentation = [
            path for path in files
            if path.name.lower() in {"readme.md", "readme.rst"}
            or path.relative_to(target).parts[0] in {"doc", "docs"}
        ]
        if shell_files:
            stack_evidence[("shell", target)] = {relative[path] for path in shell_files}
        if documentation and not shell_files:
            stack_evidence[("documentation", target)] = {relative[path] for path in documentation}

    detected_stacks = [
        {
            "name": name,
            "root": "." if root == target else root.relative_to(target).as_posix(),
            "evidence_paths": sorted(paths),
        }
        for (name, root), paths in sorted(
            stack_evidence.items(), key=lambda item: (item[0][1].relative_to(target).as_posix(), item[0][0])
        )
    ]

    configuration = safe_update_path(target, ".harness/verify.conf")
    existing_phases: list[dict[str, Any]] = []
    existing_runtime: list[tuple[dict[str, Any], str, str, bool]] = []
    if configuration.is_file() and not configuration.is_symlink():
        try:
            configuration.read_text(encoding="utf-8")
        except (OSError, UnicodeError) as exc:
            raise CliError(f"Cannot read verification config {configuration}: {exc}") from exc
        for label, command in parse_verify_conf(configuration):
            categories = verification_phase_categories(label, command)
            safe_label, _ = redact_secret_text(label)
            safe_command, _ = redact_secret_text(command)
            phase = {
                "label": safe_label,
                "command": safe_command,
                "categories": categories,
                "origin": "agentsmith-placeholder" if verification_is_placeholder(label, command) else "user",
            }
            existing_phases.append(phase)
            existing_runtime.append((phase, label, command, verification_command_is_noop(command)))

    evidence: list[dict[str, str]] = []
    manifests = [path for path in files if any(relative[path] in item["evidence_paths"] for item in detected_stacks)
                 and path.name in manifest_stacks]
    for path in manifests:
        details = {
            "pyproject.toml": "Python project metadata",
            "package.json": "Node.js project metadata; package-script bodies remain untrusted",
            "go.mod": "Go module metadata",
            "Cargo.toml": "Rust package metadata",
            "setup.cfg": "Python project configuration",
            "setup.py": "Python project metadata",
            "requirements.txt": "Python dependency declaration",
        }
        evidence.append({"kind": "manifest", "path": relative[path], "detail": details.get(path.name, "Project metadata")})

    test_files: list[Path] = []
    for path in files:
        parts = path.relative_to(target).parts
        if "tests" not in parts[:-1]:
            continue
        test_files.append(path)
        detail = "test source"
        if path.suffix == ".py":
            try:
                source = path.read_text(encoding="utf-8")
            except (OSError, UnicodeError):
                source = ""
            detail = "standard-library unittest module" if re.search(r"(?:^|\n)\s*(?:import|from)\s+unittest\b", source) else "Python test module"
        evidence.append({"kind": "test", "path": relative[path], "detail": detail})

    if configuration.is_file() and not configuration.is_symlink():
        phases = parse_verify_conf(configuration)
        detail = (
            "untouched generated unwired placeholder"
            if len(phases) == 1 and verification_is_placeholder(*phases[0])
            else "existing project verification configuration"
        )
        evidence.append({"kind": "configuration", "path": ".harness/verify.conf", "detail": detail})
    ci_files = [
        path for path in files
        if len(path.relative_to(target).parts) >= 3 and path.relative_to(target).parts[:2] == (".github", "workflows")
    ]
    for path in ci_files:
        evidence.append({
            "kind": "ci-hint",
            "path": relative[path],
            "detail": "untrusted command hint; never executed or copied into a proposal",
        })
    task_files = [path for path in files if path.name == "Makefile"]
    for path in task_files:
        evidence.append({
            "kind": "task-runner-hint",
            "path": relative[path],
            "detail": "untrusted recipe hint; never executed or copied into a proposal",
        })
    if not has_primary_stacks:
        for path in files:
            if path.suffix == ".sh":
                evidence.append({"kind": "source", "path": relative[path], "detail": "shell source file"})
    # Data work is seen by file names alone: discovery reads no data bytes, and data files can run to
    # gigabytes, so they are evidence (a new or removed one still makes a saved plan stale) but are
    # left out of the content fingerprint.
    checks = optional_check_module("checks")
    hashed_paths = {item["path"] for item in evidence}
    data = checks.discover_data(target) if checks is not None else {"signals": [], "total": 0, "tabular": [], "roots": []}
    for path, detail in data["signals"]:
        evidence.append({"kind": "source", "path": path, "detail": detail})

    unresolved: list[dict[str, Any]] = []
    software_stacks = [item for item in detected_stacks if item["name"] in {"python", "node", "go", "rust"}]
    stack_names = {item["name"] for item in software_stacks}
    stack_roots = {item["root"] for item in software_stacks}
    nested_stack_roots = sorted(root for root in stack_roots if root != ".")
    if len(stack_roots) > 1 or nested_stack_roots:
        unresolved.append({
            "code": "monorepo-ambiguity",
            "message": (
                "Software metadata was detected below the target root; review each root before composing "
                "one verification configuration."
            ),
            "paths": sorted(stack_roots),
        })
    if len(stack_names) > 1:
        unresolved.append({
            "code": "mixed-stack-ambiguity",
            "message": "Several software stacks were detected; discovery will not silently choose one toolchain.",
            "paths": sorted({path for item in software_stacks for path in item["evidence_paths"]}),
        })
    ambiguous = bool(unresolved)
    proposed: list[dict[str, Any]] = []

    if not ambiguous:
        for stack in detected_stacks:
            name = stack["name"]
            root = stack["root"]
            sources = stack["evidence_paths"]
            if name == "python":
                pyproject_rel = next((item for item in sources if item.endswith("pyproject.toml")), None)
                metadata: dict[str, Any] = {}
                if pyproject_rel:
                    metadata = verification_python_metadata(target / pyproject_rel, warnings)
                    if isinstance(metadata.get("build-system"), dict):
                        proposed.append(verification_proposal(
                            "build", "build", "python3 -m build", "python-build-system", pyproject_rel,
                            "pyproject.toml declares a build backend.", requires_review=True,
                        ))
                    tool = metadata.get("tool", {})
                    if isinstance(tool, dict) and "mypy" in tool:
                        proposed.append(verification_proposal(
                            "type_check", "typecheck", "python3 -m mypy .", "python-mypy", pyproject_rel,
                            "pyproject.toml configures mypy.", requires_review=True,
                        ))
                    if isinstance(tool, dict) and "ruff" in tool:
                        proposed.append(verification_proposal(
                            "lint_static_analysis", "lint", "python3 -m ruff check .", "python-ruff", pyproject_rel,
                            "pyproject.toml configures Ruff.", requires_review=True,
                        ))
                python_tests = [path for path in test_files if relative[path] in sources]
                unittest_source = next(
                    (
                        relative[path] for path in python_tests
                        if "unittest" in path.read_text(encoding="utf-8", errors="replace")
                    ),
                    None,
                )
                if unittest_source:
                    proposed.append(verification_proposal(
                        "unit_integration_tests", "tests", "python3 -m unittest discover -s tests",
                        "python-stdlib-unittest", unittest_source,
                        "A unittest module is present under tests/.",
                    ))
                elif python_tests:
                    proposed.append(verification_proposal(
                        "unit_integration_tests", "tests", "python3 -m pytest", "python-pytest",
                        relative[python_tests[0]], "Python test modules are present under tests/.",
                        requires_review=True,
                    ))
            elif name == "node":
                package_rel = next(item for item in sources if item.endswith("package.json"))
                try:
                    package = json.loads((target / package_rel).read_text(encoding="utf-8"))
                except (OSError, UnicodeError, json.JSONDecodeError) as exc:
                    warnings.append({"code": "unreadable-node-manifest", "message": f"Could not inspect {package_rel}: {exc}"})
                    package = {}
                scripts = package.get("scripts", {}) if isinstance(package, dict) else {}
                scripts = scripts if isinstance(scripts, dict) else {}
                node_commands = {
                    "build": ("build", "build", "npm run build"),
                    "typecheck": ("type_check", "typecheck", "npm run typecheck"),
                    "lint": ("lint_static_analysis", "lint", "npm run lint"),
                    "test": ("unit_integration_tests", "tests", "npm test"),
                }
                for script, (category, label, command) in node_commands.items():
                    if script in scripts:
                        proposed.append(verification_proposal(
                            category, label, command, f"node-package-{script}", package_rel,
                            f"package.json declares a {script} script; its body remains untrusted.",
                            requires_review=True,
                        ))
            elif name == "go":
                source = next(item for item in sources if item.endswith("go.mod"))
                proposed.extend((
                    verification_proposal("build", "build", "go build ./...", "go-module", source, "A Go module is present."),
                    verification_proposal("lint_static_analysis", "static-analysis", "go vet ./...", "go-module", source, "A Go module is present."),
                    verification_proposal("unit_integration_tests", "tests", "go test ./...", "go-module", source, "A Go module is present."),
                ))
            elif name == "rust":
                source = next(item for item in sources if item.endswith("Cargo.toml"))
                proposed.extend((
                    verification_proposal("build", "build", "cargo build", "rust-cargo", source, "A Cargo package is present."),
                    verification_proposal("lint_static_analysis", "lint", "cargo clippy --all-targets --all-features", "rust-cargo", source, "A Cargo package is present."),
                    verification_proposal("unit_integration_tests", "tests", "cargo test", "rust-cargo", source, "A Cargo package is present."),
                ))
            elif name == "shell":
                shell_sources = sorted(path for path in sources if path.endswith(".sh"))
                if shell_sources:
                    command = native_command("bash", "-n", *shell_sources)
                    proposed.append(verification_proposal(
                        "lint_static_analysis", "shell-syntax", command, "shell-bash-syntax", shell_sources[0],
                        "Shell source files can be parsed without executing them.",
                    ))
        if data["roots"]:
            proposed.append(verification_proposal(
                "lint_static_analysis", "data-structure",
                checks.launcher_command(target, "check", "schema", *data["roots"]),
                "data-files-structure", data["tabular"][0],
                "Data files are present; the check parses them and names any row that does not fit its header.",
                confidence="medium", requires_review=True,
            ))

    proposed.sort(key=lambda item: (VERIFICATION_CATEGORIES.index(item["category"]), item["label"], item["source_path"]))
    existing_commands = {label: command for _, label, command, _ in existing_runtime}
    colliding_labels = sorted({
        phase["label"] for phase in proposed
        if phase["label"] in existing_commands and existing_commands[phase["label"]] != phase["command"]
    })
    if colliding_labels:
        unresolved.append({
            "code": "phase-label-collision",
            "message": (
                "Proposed phase labels conflict with different existing commands: "
                + ", ".join(colliding_labels)
                + ". Resolve the labels explicitly before apply."
            ),
            "paths": [".harness/verify.conf"],
        })
    configured_by_category: dict[str, list[str]] = {category: [] for category in VERIFICATION_CATEGORIES}
    unavailable_by_category: dict[str, set[str]] = {category: set() for category in VERIFICATION_CATEGORIES}
    unavailable_warnings: set[tuple[str, str]] = set()
    for phase, _, command, is_noop in existing_runtime:
        if is_noop:
            warnings.append({
                "code": "no-op-phase",
                "message": f"Existing phase '{phase['label']}' is a no-op and does not prove its claimed coverage.",
            })
            continue
        tool = verification_command_tool(command)
        available = verification_tool_available(tool, target)
        for category in phase["categories"]:
            if available:
                configured_by_category[category].append(phase["label"])
            else:
                unavailable_by_category[category].add(tool)
                unavailable_warnings.add((tool, phase["label"]))
    for phase in proposed:
        tool = verification_command_tool(phase["command"])
        if tool is not None and not verification_tool_available(tool, target):
            unavailable_by_category[phase["category"]].add(tool)
            unavailable_warnings.add((tool, phase["label"]))
    for tool, label in sorted(unavailable_warnings):
        warnings.append({
            "code": "tool-unavailable",
            "message": f"Tool '{tool}' required by phase '{label}' is not available on PATH; the phase remains unverified.",
        })
    if data["total"] > len(data["signals"]):
        warnings.append({
            "code": "data-evidence-truncated",
            "message": f"{data['total']} data files were found; the first {len(data['signals'])} are listed as evidence.",
        })
    if data["total"] and not {
        checks.command_check_kind(command) for _, _, command, _ in existing_runtime
    } & checks.HAND_WRITTEN_KINDS:
        warnings.append({
            "code": "data-checks-by-hand",
            "message": (
                "Data files were found. Discovery cannot tell which output reconciles to which input, which "
                "column is a key, or what the control total is, so add reconcile, totals, keys and "
                "traced-record phases yourself; 'agentsmith check <kind> --help' explains each."
            ),
        })
    proposed_by_category = {
        category: [phase["source_path"] for phase in proposed if phase["category"] == category]
        for category in VERIFICATION_CATEGORIES
    }
    coverage: dict[str, dict[str, Any]] = {}
    gap_messages = {
        "build": "No allow-listed build configuration was detected.",
        "type_check": "No allow-listed type checker configuration was detected.",
        "lint_static_analysis": "No allow-listed linter configuration was detected.",
        "unit_integration_tests": "No allow-listed test configuration was detected.",
        "dependency_risk": "No allow-listed dependency-risk check was detected.",
        "secret_scan": "No project secret-scan phase is configured.",
    }
    for category in VERIFICATION_CATEGORIES:
        if configured_by_category[category]:
            coverage[category] = {"state": "configured", "evidence": configured_by_category[category], "gap": None}
        elif proposed_by_category[category]:
            missing_tools = sorted(unavailable_by_category[category])
            gap = f"Required tool is not available on PATH: {', '.join(missing_tools)}." if missing_tools else None
            coverage[category] = {"state": "recommended", "evidence": proposed_by_category[category], "gap": gap}
        elif category == "real_path_exercise":
            source = "readiness.py accepts a checks fixture" if (target / "readiness.py").is_file() else ""
            coverage[category] = {
                "state": "manual", "evidence": [source] if source else [],
                "gap": "Discovery cannot prove the visible command result.",
            }
        elif category == "judgment_evaluation":
            coverage[category] = {
                "state": "manual", "evidence": [],
                "gap": "A human or independent rubric must judge explanation quality.",
            }
        else:
            coverage[category] = {"state": "missing", "evidence": [], "gap": gap_messages[category]}

    python_metadata = {}
    root_pyproject = target / "pyproject.toml"
    if root_pyproject.is_file() and not root_pyproject.is_symlink():
        python_metadata = verification_python_metadata(root_pyproject, [])
    if {item["name"] for item in detected_stacks} == {"python"}:
        if not isinstance(python_metadata.get("build-system"), dict) and coverage["build"]["state"] == "missing":
            coverage["build"] = {
                "state": "not-applicable", "evidence": ["pyproject.toml has no build backend"], "gap": None,
            }
        project = python_metadata.get("project", {}) if isinstance(python_metadata, dict) else {}
        dependencies = project.get("dependencies") if isinstance(project, dict) else None
        if dependencies == [] and coverage["dependency_risk"]["state"] == "missing":
            coverage["dependency_risk"] = {
                "state": "not-applicable", "evidence": ["The fixture declares no third-party dependencies."], "gap": None,
            }
    if {item["name"] for item in detected_stacks} <= {"shell", "documentation"} and detected_stacks:
        if coverage["build"]["state"] == "missing":
            coverage["build"] = {"state": "not-applicable", "evidence": ["No build artifact was detected."], "gap": None}

    input_paths = sorted(hashed_paths)
    fingerprint_files = [
        {"path": path, "sha256": file_sha256(safe_update_path(target, path))}
        for path in input_paths
    ]
    canonical = json.dumps(fingerprint_files, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return {
        "schema_version": 1,
        "target": str(target),
        "generated_at": verify_timestamp(),
        "input_fingerprint": {
            "algorithm": "sha256",
            "value": hashlib.sha256(canonical).hexdigest(),
            "files": fingerprint_files,
        },
        "detected_stacks": detected_stacks,
        "evidence": evidence,
        "existing_phases": existing_phases,
        "proposed_phases": proposed,
        "coverage": coverage,
        "unresolved": unresolved,
        "warnings": warnings,
    }


def verification_exact_fields(value: Any, fields: set[str], context: str) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) != fields:
        unknown = sorted(set(value) - fields) if isinstance(value, dict) else []
        missing = sorted(fields - set(value)) if isinstance(value, dict) else sorted(fields)
        raise CliError(f"Verification plan {context} fields are malformed (missing={missing}, unknown={unknown})")
    return value


def verification_nonempty_string(value: Any, context: str, *, single_line: bool = False) -> str:
    if not isinstance(value, str) or not value:
        raise CliError(f"Verification plan {context} must be a non-empty string")
    if single_line and any(character in value for character in "\r\n"):
        raise CliError(f"Verification plan {context} must stay on one line")
    return value


def validate_verification_plan(plan: Any) -> dict[str, Any]:
    top = verification_exact_fields(plan, {
        "schema_version", "target", "generated_at", "input_fingerprint", "detected_stacks", "evidence",
        "existing_phases", "proposed_phases", "coverage", "unresolved", "warnings",
    }, "top-level")
    if type(top["schema_version"]) is not int or top["schema_version"] != 1:
        raise CliError("Verification plan schema version is not supported")
    target = verification_nonempty_string(top["target"], "target")
    if not Path(target).is_absolute():
        raise CliError("Verification plan target must be absolute")
    generated = verification_nonempty_string(top["generated_at"], "generated_at")
    try:
        parsed_generated = dt.datetime.fromisoformat(generated.replace("Z", "+00:00"))
    except ValueError as exc:
        raise CliError("Verification plan generated_at is not a valid date-time") from exc
    if parsed_generated.tzinfo is None:
        raise CliError("Verification plan generated_at must include a timezone")

    fingerprint = verification_exact_fields(top["input_fingerprint"], {"algorithm", "value", "files"}, "input_fingerprint")
    if fingerprint["algorithm"] != "sha256" or not isinstance(fingerprint["value"], str) or not re.fullmatch(r"[0-9a-f]{64}", fingerprint["value"]):
        raise CliError("Verification plan input fingerprint is malformed")
    if not isinstance(fingerprint["files"], list):
        raise CliError("Verification plan fingerprint files must be a list")
    fingerprint_paths: list[str] = []
    for index, raw in enumerate(fingerprint["files"]):
        item = verification_exact_fields(raw, {"path", "sha256"}, f"input_fingerprint.files[{index}]")
        path = verification_nonempty_string(item["path"], f"input_fingerprint.files[{index}].path")
        verification_relative_path(path, f"input_fingerprint.files[{index}].path")
        if not isinstance(item["sha256"], str) or not re.fullmatch(r"[0-9a-f]{64}", item["sha256"]):
            raise CliError("Verification plan contains a malformed input hash")
        fingerprint_paths.append(path)
    if fingerprint_paths != sorted(set(fingerprint_paths)):
        raise CliError("Verification plan fingerprint paths must be unique and sorted")

    if not isinstance(top["detected_stacks"], list):
        raise CliError("Verification plan detected_stacks must be a list")
    for index, raw in enumerate(top["detected_stacks"]):
        item = verification_exact_fields(raw, {"name", "root", "evidence_paths"}, f"detected_stacks[{index}]")
        if item["name"] not in {"python", "node", "go", "rust", "shell", "documentation"}:
            raise CliError("Verification plan contains an unsupported detected stack")
        verification_relative_path(item["root"], f"detected_stacks[{index}].root", allow_dot=True)
        if not isinstance(item["evidence_paths"], list) or not item["evidence_paths"]:
            raise CliError("Verification plan stack evidence must be a non-empty list")
        for path in item["evidence_paths"]:
            verification_relative_path(path, f"detected_stacks[{index}].evidence_paths")
        if len(item["evidence_paths"]) != len(set(item["evidence_paths"])):
            raise CliError("Verification plan stack evidence paths must be unique")

    if not isinstance(top["evidence"], list):
        raise CliError("Verification plan evidence must be a list")
    for index, raw in enumerate(top["evidence"]):
        item = verification_exact_fields(raw, {"kind", "path", "detail"}, f"evidence[{index}]")
        if item["kind"] not in {"manifest", "source", "test", "configuration", "ci-hint", "task-runner-hint"}:
            raise CliError("Verification plan contains an unsupported evidence kind")
        verification_relative_path(item["path"], f"evidence[{index}].path")
        verification_nonempty_string(item["detail"], f"evidence[{index}].detail")

    if not isinstance(top["existing_phases"], list):
        raise CliError("Verification plan existing_phases must be a list")
    for index, raw in enumerate(top["existing_phases"]):
        item = verification_exact_fields(raw, {"label", "command", "categories", "origin"}, f"existing_phases[{index}]")
        verification_nonempty_string(item["label"], f"existing_phases[{index}].label", single_line=True)
        verification_nonempty_string(item["command"], f"existing_phases[{index}].command", single_line=True)
        if not isinstance(item["categories"], list) or len(item["categories"]) != len(set(item["categories"])) or not set(item["categories"]) <= set(VERIFICATION_CATEGORIES):
            raise CliError("Verification plan existing phase categories are malformed")
        if item["origin"] not in {"user", "agentsmith-placeholder", "agentsmith"}:
            raise CliError("Verification plan existing phase origin is malformed")

    if not isinstance(top["proposed_phases"], list):
        raise CliError("Verification plan proposed_phases must be a list")
    for index, raw in enumerate(top["proposed_phases"]):
        item = verification_exact_fields(raw, {
            "category", "label", "command", "detector", "source_path", "reason", "confidence_class", "requires_review",
        }, f"proposed_phases[{index}]")
        if item["category"] not in VERIFICATION_CATEGORIES:
            raise CliError("Verification plan proposal category is malformed")
        for key in ("label", "command", "detector", "source_path", "reason"):
            verification_nonempty_string(item[key], f"proposed_phases[{index}].{key}", single_line=True)
        if "::" in item["label"]:
            raise CliError("Verification plan proposal label contains the phase delimiter")
        verification_relative_path(item["source_path"], f"proposed_phases[{index}].source_path")
        if item["confidence_class"] not in {"high", "medium", "low"} or not isinstance(item["requires_review"], bool):
            raise CliError("Verification plan proposal confidence or review flag is malformed")
    proposal_labels = [item["label"] for item in top["proposed_phases"]]
    if len(proposal_labels) != len(set(proposal_labels)):
        raise CliError("Verification plan contains a duplicate proposed phase label")

    coverage = verification_exact_fields(top["coverage"], set(VERIFICATION_CATEGORIES), "coverage")
    for category in VERIFICATION_CATEGORIES:
        cell = verification_exact_fields(coverage[category], {"state", "evidence", "gap"}, f"coverage.{category}")
        if cell["state"] not in VERIFICATION_STATES or not isinstance(cell["evidence"], list):
            raise CliError(f"Verification plan coverage.{category} is malformed")
        if not all(isinstance(item, str) for item in cell["evidence"]):
            raise CliError(f"Verification plan coverage.{category}.evidence is malformed")
        if cell["gap"] is not None and not isinstance(cell["gap"], str):
            raise CliError(f"Verification plan coverage.{category}.gap is malformed")

    for collection, fields in (("unresolved", {"code", "message", "paths"}), ("warnings", {"code", "message"})):
        if not isinstance(top[collection], list):
            raise CliError(f"Verification plan {collection} must be a list")
        for index, raw in enumerate(top[collection]):
            item = verification_exact_fields(raw, fields, f"{collection}[{index}]")
            verification_nonempty_string(item["code"], f"{collection}[{index}].code")
            verification_nonempty_string(item["message"], f"{collection}[{index}].message")
            if collection == "unresolved":
                if not isinstance(item["paths"], list) or len(item["paths"]) != len(set(item["paths"])):
                    raise CliError("Verification plan unresolved paths are malformed")
                for path in item["paths"]:
                    verification_relative_path(path, f"{collection}[{index}].paths", allow_dot=True)
    return top


def load_verification_plan(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise CliError(f"Cannot read verification plan {path}: {exc}") from exc
    return validate_verification_plan(payload)


def recheck_verification_fingerprint(plan: dict[str, Any], target: Path) -> None:
    files = plan["input_fingerprint"]["files"]
    canonical = json.dumps(files, sort_keys=True, separators=(",", ":")).encode("utf-8")
    if hashlib.sha256(canonical).hexdigest() != plan["input_fingerprint"]["value"]:
        raise CliError("Verification plan fingerprint integrity failed; create a fresh discovery plan")
    for item in files:
        try:
            path = safe_update_path(target, item["path"])
        except CliError as exc:
            raise CliError(f"Verification plan symbolic-link safety check failed: {exc}") from exc
        if not path.is_file() or file_sha256(path) != item["sha256"]:
            raise CliError(f"Verification plan is stale: {item['path']} changed after discovery")


def validate_trusted_verification_proposals(plan: dict[str, Any], target: Path) -> None:
    fresh = build_verification_plan(target)
    if plan["input_fingerprint"] != fresh["input_fingerprint"]:
        raise CliError(
            "Verification plan is stale: its discovery-input set is incomplete or no longer current; "
            "create a fresh discovery plan"
        )
    if plan["proposed_phases"] and not any(
        item["path"] == ".harness/verify.conf" for item in plan["input_fingerprint"]["files"]
    ):
        raise CliError(
            "Verification apply requires an existing fingerprinted .harness/verify.conf; install the harness first"
        )
    if plan["proposed_phases"] != fresh["proposed_phases"]:
        raise CliError(
            "Verification plan proposals are not the current trusted detector results; "
            "create and review a fresh discovery plan"
        )
    semantic_fields = (
        "detected_stacks", "evidence", "existing_phases", "coverage", "unresolved", "warnings",
    )
    if any(plan[field] != fresh[field] for field in semantic_fields):
        raise CliError(
            "Verification plan is stale: discovery evidence or coverage changed; create a fresh discovery plan"
        )


def render_verification_apply(plan: dict[str, Any], target: Path) -> tuple[Path, bytes, bytes]:
    configuration = safe_update_path(target, ".harness/verify.conf")
    if configuration.exists() and not configuration.is_file():
        raise CliError(f"Verification config is not a regular file: {configuration}")
    before = configuration.read_bytes() if configuration.is_file() else b""
    try:
        text = before.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise CliError(f"Verification config is not UTF-8: {configuration}") from exc
    existing = parse_verify_conf(configuration) if configuration.is_file() else []
    labels: dict[str, str] = {}
    for label, command in existing:
        if label in labels and labels[label] != command:
            safe_label, _ = redact_secret_text(label)
            raise CliError(f"Verification phase label collision already exists for '{safe_label}'")
        labels[label] = command
    for proposal in plan["proposed_phases"]:
        prior = labels.get(proposal["label"])
        if prior is not None and prior != proposal["command"]:
            raise CliError(
                f"Verification phase label collision for '{proposal['label']}'; resolve it explicitly before apply"
            )

    newline = "\r\n" if b"\r\n" in before and b"\n" not in before.replace(b"\r\n", b"") else "\n"
    lines = text.splitlines(keepends=True)
    if plan["proposed_phases"]:
        kept: list[str] = []
        for line in lines:
            body = line.rstrip("\r\n")
            if "::" in body:
                label, command = body.split("::", 1)
                if verification_is_placeholder(label.strip(), command.strip()):
                    continue
            kept.append(line)
        lines = kept
    rendered = "".join(lines)
    additions: list[str] = []
    for proposal in plan["proposed_phases"]:
        if labels.get(proposal["label"]) == proposal["command"]:
            continue
        additions.extend((
            f"# AgentSmith proposal: {proposal['detector']} from {proposal['source_path']} — {proposal['reason']}",
            f"{proposal['label']} :: {proposal['command']}",
        ))
    if additions:
        if rendered and not rendered.endswith(("\n", "\r")):
            rendered += newline
        rendered += newline.join(additions) + newline
    return configuration, before, rendered.encode("utf-8")


def backup_file_exclusive(path: Path, content: bytes, kind: str) -> Path:
    """Create an adjacent backup exclusively, without following a pre-planted link."""
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    counter = 0
    while True:
        suffix = stamp if counter == 0 else f"{stamp}.{counter}"
        candidate = path.with_name(f"{path.name}.bak.{suffix}")
        if candidate.is_symlink():
            raise CliError(f"{kind} backup refused symbolic link {candidate}")
        flags = (
            os.O_WRONLY
            | os.O_CREAT
            | os.O_EXCL
            | getattr(os, "O_BINARY", 0)
            | getattr(os, "O_NOFOLLOW", 0)
        )
        try:
            descriptor = os.open(candidate, flags, 0o600)
        except FileExistsError:
            if candidate.is_symlink():
                raise CliError(f"{kind} backup refused symbolic link {candidate}")
            counter += 1
            continue
        except OSError as exc:
            raise CliError(f"Cannot create {kind.lower()} backup {candidate}: {exc}") from exc
        try:
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(content)
                handle.flush()
                os.fsync(handle.fileno())
            candidate.chmod(path.stat().st_mode & 0o777)
        except Exception:
            candidate.unlink(missing_ok=True)
            raise
        return candidate


def backup_verification_config(path: Path, content: bytes) -> Path:
    return backup_file_exclusive(path, content, "Verification")


def cmd_verify_discover(args: argparse.Namespace) -> int:
    target = Path(args.target or os.getcwd()).expanduser().resolve()
    plan = build_verification_plan(target)
    rendered = json.dumps(plan, indent=2, ensure_ascii=False) + "\n"
    if args.save:
        destination = Path(args.save).expanduser()
        if not destination.is_absolute():
            destination = Path.cwd() / destination
        destination = destination.resolve()
        if destination.exists():
            raise CliError(f"Refusing to overwrite existing verification plan {destination}")
        atomic_write_bytes(destination, rendered.encode("utf-8"))
    if args.json:
        print(rendered, end="")
        return 0
    print(f"Verification discovery for {target}")
    stacks = ", ".join(item["name"] for item in plan["detected_stacks"]) or "none"
    print(f"Detected stacks: {stacks}")
    for category in VERIFICATION_CATEGORIES:
        cell = plan["coverage"][category]
        print(f"  {category.replace('_', ' ')}: {cell['state']}")
    if plan["proposed_phases"]:
        print("Recommended phases (review before apply):")
        for phase in plan["proposed_phases"]:
            print(f"  Why: {phase['reason']}")
            print(f"  Add: {phase['label']} :: {phase['command']}")
    else:
        print("No automatic phase proposal is safe for this repository yet.")
    if plan["unresolved"]:
        for item in plan["unresolved"]:
            print(f"Unresolved [{item['code']}]: {item['message']}")
    for item in plan["warnings"]:
        print(f"Warning [{item['code']}]: {item['message']}")
    print("Discovery did not run repository commands and does not prove the configured checks pass.")
    if args.save:
        print(f"Saved the reviewable plan to {destination}")
    return 0


def cmd_verify_apply(args: argparse.Namespace) -> int:
    plan_path = Path(args.plan).expanduser().resolve()
    plan = load_verification_plan(plan_path)
    target = Path(args.target or plan["target"]).expanduser().resolve()
    if str(target) != plan["target"]:
        raise CliError(
            f"Verification plan target {plan['target']} does not match requested target {target}; no files changed"
        )
    if not target.is_dir():
        raise CliError(f"Verification apply target is not a directory: {target}")
    recheck_verification_fingerprint(plan, target)
    validate_trusted_verification_proposals(plan, target)
    configuration, before, after = render_verification_apply(plan, target)
    if args.dry_run:
        before_text = before.decode("utf-8").splitlines(keepends=True)
        after_text = after.decode("utf-8").splitlines(keepends=True)
        context = max(len(before_text), len(after_text), 3)
        diff = difflib.unified_diff(
            before_text,
            after_text,
            fromfile=str(configuration),
            tofile=f"{configuration} (proposed)",
            n=context,
        )
        rendered_diff = "".join(diff)
        rendered_diff, _ = redact_secret_text(rendered_diff)
        print(rendered_diff if rendered_diff else f"No changes proposed for {configuration}", end="" if rendered_diff else "\n")
        return 0
    if before == after:
        ok(f"verification configuration already matches the reviewed plan at {configuration}")
        return 0
    if configuration.is_file() and file_sha256(configuration) != hashlib.sha256(before).hexdigest():
        raise CliError("Verification plan is stale: .harness/verify.conf changed during apply")
    backup_path = backup_verification_config(configuration, before) if configuration.is_file() else None
    if backup_path is not None and backup_path.read_bytes() != before:
        raise CliError(f"Verification backup did not preserve the original bytes: {backup_path}")
    mode = configuration.stat().st_mode & 0o777 if configuration.is_file() else None
    atomic_write_bytes(configuration, after, mode=mode)
    suffix = f" (backup: {backup_path.name})" if backup_path else ""
    ok(f"applied reviewed verification plan to {configuration}{suffix}")
    return 0


def import_check_module(name: str) -> Any:
    """Load a bundled module from this file's folder, writing no bytecode next to an installed runtime.

    The parser needs it on every call, and programs that load this file by path do not put its folder
    on sys.path; loading by location also keeps an unrelated installed package of the same name out.
    """
    import importlib
    import importlib.util
    previous = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        source = ROOT / f"{name}.py"
        if getattr(sys, "frozen", False) or not source.is_file():
            return importlib.import_module(name)
        loaded = sys.modules.get(name)
        if loaded is not None and Path(getattr(loaded, "__file__", None) or "").resolve() == source.resolve():
            return loaded
        spec = importlib.util.spec_from_file_location(name, source)
        if spec is None or spec.loader is None:
            raise CliError(f"Cannot load bundled module {source}")
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        try:
            spec.loader.exec_module(module)
        except BaseException:
            sys.modules.pop(name, None)
            raise
        return module
    finally:
        sys.dont_write_bytecode = previous


def optional_check_module(name: str) -> Any | None:
    """Helper modules are optional, as in copy_runtime: agentsmith.py runs alone, only their command needs them."""
    try:
        return import_check_module(name)
    except ImportError:
        return None


# Each module adds its kinds to `agentsmith check` through `register(kinds, *, redact)`, where `kinds` is the
# subparsers action, and maps each kind to a coverage category in its CHECK_CATEGORIES. A new check module
# is one more name here and a hiddenimports entry in agentsmith.spec.
CHECK_MODULES = ("checks", "office_checks")


def check_kind_categories() -> dict[str, str]:
    """The coverage category of each check kind, from the CHECK_CATEGORIES of every module present."""
    categories: dict[str, str] = {}
    for module in map(optional_check_module, CHECK_MODULES):
        if module is not None:
            categories.update(getattr(module, "CHECK_CATEGORIES", {}))
    return categories


def register_check_kinds(check: argparse.ArgumentParser) -> None:
    modules = [module for module in map(optional_check_module, CHECK_MODULES) if module is not None]
    if not modules:
        # Keep the command, so running it says what is missing instead of listing no kinds.
        check.add_argument("arguments", nargs=argparse.REMAINDER, help=argparse.SUPPRESS)
        return
    kinds = check.add_subparsers(dest="check_kind", required=True, metavar="KIND")
    redact = lambda text: redact_secret_text(text)[0]  # noqa: E731
    for module in modules:
        module.register(kinds, redact=redact)
    # A kind in INTERNAL_CHECK_KINDS keeps working, but the listing leaves it out.
    kinds._choices_actions = [action for action in kinds._choices_actions if action.dest not in INTERNAL_CHECK_KINDS]


def cmd_check(args: argparse.Namespace) -> int:
    handler = getattr(args, "check_handler", None)
    if handler is None:
        raise CliError(f"agentsmith check needs checks.py beside {Path(__file__).name}; "
                       "install or update AgentSmith from a full release")
    return handler(args)


def verify_timestamp() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def pem_private_key_label(match: re.Match[str]) -> str:
    return match.group("label")


def pem_private_key_end(label: str) -> re.Pattern[str]:
    return re.compile(
        rf"^[ \t]*-----END {re.escape(label)}-----[ \t]*(?:\r?\n|\Z)",
        re.MULTILINE,
    )


def redact_pem_private_keys(value: str) -> tuple[str, int]:
    output: list[str] = []
    cursor = 0
    count = 0
    while begin := PEM_PRIVATE_KEY_BEGIN.search(value, cursor):
        output.extend((value[cursor:begin.start()], "[REDACTED]"))
        count += 1
        end = pem_private_key_end(pem_private_key_label(begin)).search(value, begin.end())
        if end is None:
            cursor = len(value)
            break
        cursor = end.end()
    output.append(value[cursor:])
    return "".join(output), count


def redact_secret_text(value: str) -> tuple[str, list[str]]:
    redacted, pem_count = redact_pem_private_keys(value)
    categories: list[str] = []
    if pem_count:
        categories.append("PEM private key")
    for category, pattern in SECRET_PATTERNS:
        redacted, count = pattern.subn("[REDACTED]", redacted)
        if count:
            categories.append(category)
    return redacted, categories


def verification_git_metadata(root: Path) -> dict[str, Any]:
    available = shutil.which("git") is not None
    result: dict[str, Any] = {"available": available, "head": None, "branch": None, "dirty": None}
    if not available:
        return result
    inside = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "--is-inside-work-tree"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if inside.returncode or inside.stdout.strip() != "true":
        return result

    def git_value(*arguments: str) -> str | None:
        observed = subprocess.run(
            ["git", "-C", str(root), *arguments],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        value = observed.stdout.strip()
        return value if observed.returncode == 0 and value else None

    result["head"] = git_value("rev-parse", "HEAD")
    result["branch"] = git_value("symbolic-ref", "--quiet", "--short", "HEAD")
    status = subprocess.run(
        ["git", "-C", str(root), "status", "--porcelain"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    result["dirty"] = bool(status.stdout) if status.returncode == 0 else None
    # The tree of the tracked state (the index), so a receipt can be tied to exactly one tree.
    result["tree"] = git_value("write-tree")
    return result


def verification_receipt_problem(receipt: dict[str, Any], root: Path) -> str | None:
    """Why a recorded receipt does not prove the tree at `root` now, or None.

    A receipt binds the tree of the tracked state and the dirty flag it ran on. A receipt from
    another tree, or from a dirty tree, never stands for this one."""
    recorded = receipt.get("git") if isinstance(receipt.get("git"), dict) else {}
    if not recorded.get("tree"):
        return "the receipt names no tree, so it cannot be tied to this one"
    if recorded.get("dirty") is not False:
        return "the receipt ran on a tree with uncommitted changes"
    current = verification_git_metadata(root)
    if current.get("dirty") is not False:
        return "this worktree has uncommitted changes"
    if current.get("tree") != recorded["tree"]:
        return f"the receipt is for tree {recorded['tree'][:12]}, not this tree {str(current.get('tree'))[:12]}"
    return None


def write_verification_receipt(path: Path, receipt: dict[str, Any]) -> None:
    receipt["updated_at"] = verify_timestamp()
    rendered = json.dumps(receipt, indent=2, ensure_ascii=False) + "\n"
    rendered, late_categories = redact_secret_text(rendered)
    if late_categories:
        receipt["redactions"] = sorted(set(receipt.get("redactions", [])) | set(late_categories))
        rendered, _ = redact_secret_text(json.dumps(receipt, indent=2, ensure_ascii=False) + "\n")
    payload = rendered.encode("utf-8")
    atomic_write_bytes(path, payload)


def stream_redacted_output(source: Any, destination: Any, display: Any,
                           categories: set[str], failures: list[BaseException]) -> None:
    pem_label: str | None = None
    try:
        for chunk in iter(source.readline, ""):
            output: list[str] = []
            remaining = chunk
            while remaining:
                if pem_label is not None:
                    end = pem_private_key_end(pem_label).search(remaining)
                    if end is None:
                        remaining = ""
                        continue
                    remaining = remaining[end.end():]
                    pem_label = None
                begin = PEM_PRIVATE_KEY_BEGIN.search(remaining)
                if begin is None:
                    safe, found = redact_secret_text(remaining)
                    output.append(safe)
                    categories.update(found)
                    remaining = ""
                    continue
                safe_prefix, found = redact_secret_text(remaining[:begin.start()])
                output.extend((safe_prefix, "[REDACTED]"))
                categories.update(found)
                categories.add("PEM private key")
                after_begin = remaining[begin.end():]
                pem_label = pem_private_key_label(begin)
                end = pem_private_key_end(pem_label).search(after_begin)
                if end is None:
                    if chunk.endswith("\n"):
                        output.append("\n")
                    remaining = ""
                else:
                    remaining = after_begin[end.end():]
                    pem_label = None
            redacted = "".join(output)
            destination.write(redacted)
            destination.flush()
            display.write(redacted)
            display.flush()
    except BaseException as exc:  # propagated on the controller thread after both streams close
        failures.append(exc)
    finally:
        source.close()


# `git rev-parse --local-env-vars`, plus the ref namespace and `git -c` overrides. Hooks,
# `git rebase --exec` and wrappers export them; a phase that inherits them runs its test fixtures
# against that repository instead of their own temporary ones.
INHERITED_GIT_ENV = frozenset({
    "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_CONFIG", "GIT_CONFIG_PARAMETERS", "GIT_CONFIG_COUNT",
    "GIT_OBJECT_DIRECTORY", "GIT_DIR", "GIT_WORK_TREE", "GIT_IMPLICIT_WORK_TREE", "GIT_GRAFT_FILE",
    "GIT_INDEX_FILE", "GIT_NO_REPLACE_OBJECTS", "GIT_REPLACE_REF_BASE", "GIT_PREFIX",
    "GIT_SHALLOW_FILE", "GIT_COMMON_DIR", "GIT_NAMESPACE",
})


def verify_phase_env(args: argparse.Namespace) -> dict[str, str]:
    """The environment every verification phase starts from: this one, minus inherited Git repository state,
    plus what the run covers. A check with nothing to look at is fine in a full run (all), but proves
    nothing when somebody asked for exactly this check (pack, only)."""
    kept = {key: value for key, value in outside_environment().items()
            if key.upper() not in INHERITED_GIT_ENV
            and not key.upper().startswith(("GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_"))}
    kept["AGENTSMITH_VERIFY_SCOPE"] = "only" if args.only else "pack" if args.pack else "all"
    return kept


def recorded_verify_phase(command: str, root: Path, stdout_path: Path,
                          stderr_path: Path, env: dict[str, str]) -> tuple[int, set[str]]:
    categories: set[str] = set()
    failures: list[BaseException] = []
    process: subprocess.Popen[str] | None = None
    with (
        stdout_path.open("w", encoding="utf-8", newline="") as stdout_file,
        stderr_path.open("w", encoding="utf-8", newline="") as stderr_file,
    ):
        process = subprocess.Popen(
            command,
            cwd=root,
            shell=True,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
        assert process.stdout is not None and process.stderr is not None
        workers = [
            threading.Thread(
                target=stream_redacted_output,
                args=(process.stdout, stdout_file, sys.stdout, categories, failures),
                daemon=True,
            ),
            threading.Thread(
                target=stream_redacted_output,
                args=(process.stderr, stderr_file, sys.stderr, categories, failures),
                daemon=True,
            ),
        ]
        for worker in workers:
            worker.start()
        try:
            return_code = process.wait()
        except KeyboardInterrupt:
            process.terminate()
            process.wait()
            for worker in workers:
                worker.join()
            raise
        for worker in workers:
            worker.join()
        if failures:
            raise RuntimeError(f"could not capture verification output: {failures[0]}")
        stdout_file.flush()
        stderr_file.flush()
        os.fsync(stdout_file.fileno())
        os.fsync(stderr_file.fileno())
    return return_code, categories


VERIFY_LOCK_NAME = "agentsmith-verify.lock"
# A lock file that stays empty this long is a writer that died between creating and filling it.
VERIFY_LOCK_EMPTY_SECONDS = 10


def verify_process_is_live(pid: Any) -> bool:
    try:
        number = int(pid)
    except (TypeError, ValueError):
        return False
    if number <= 0:
        return False
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.restype = wintypes.HANDLE
        handle = kernel32.OpenProcess(0x1000, False, number)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return ctypes.get_last_error() != 87  # only "no such process" proves it gone
        try:
            code = wintypes.DWORD()
            return not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)) or code.value == 259  # STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(number, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def verify_lock_path(root: Path) -> Path:
    """One lock per worktree, in its own Git directory; outside Git, in the project's .harness folder."""
    found = subprocess.run(["git", "-C", str(root), "rev-parse", "--absolute-git-dir"], capture_output=True,
                           text=True, encoding="utf-8", errors="replace", check=False)
    if found.returncode == 0 and found.stdout.strip():
        return Path(found.stdout.strip()) / VERIFY_LOCK_NAME
    return root / ".harness" / "verify.lock"


def verify_lock_state(path: Path) -> tuple[str, dict[str, Any]]:
    """free, live or stale, and what the lock file says about its holder."""
    try:
        text = path.read_text(encoding="utf-8")
        holder = json.loads(text) if text.strip() else {}
        age = time.time() - path.stat().st_mtime
    except FileNotFoundError:
        return "free", {}
    except (OSError, ValueError):
        holder, age = {}, 0.0
    holder = holder if isinstance(holder, dict) else {}
    pid = holder.get("pid")
    stale = age > VERIFY_LOCK_EMPTY_SECONDS if pid is None else not verify_process_is_live(pid)
    return ("stale" if stale else "live"), holder


def acquire_verify_lock(root: Path, *, wait: bool = False, poll_seconds: float = 0.5,
                        denied_seconds: float = 5.0 if os.name == "nt" else 0.0) -> Path | None:
    """Hold the worktree's verification lock, or fail fast naming its holder (wait with --wait).
    Two gates in one worktree interleave fixtures and receipts. A gate that the holder itself
    started (a phase that runs the gate again) shares the holder's lock instead of waiting for it.

    A command sandbox may keep the Git folder read-only (Codex's workspace-write does). The lock is
    then .harness/verify.lock. Every gate takes its own lock first and then looks at the other
    place, so a sandboxed gate and a normal one still never run together. Windows also denies the
    creation of a file that is just being deleted, so there a denial counts only after some seconds."""
    primary, spare = verify_lock_path(root), root / ".harness" / "verify.lock"
    if os.environ.get("AGENTSMITH_VERIFY_LOCK") == str(primary):
        return None
    lock, deadline = primary, time.monotonic() + denied_seconds
    while True:
        blocked = lock
        try:
            descriptor = os.open(lock, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
        except FileExistsError:
            state, holder = verify_lock_state(lock)
            if state == "free":
                continue  # released between the two calls
            if state == "stale":
                try:
                    remove_verify_lock_file(lock)  # the holder is gone; reclaim its lock
                except OSError as exc:
                    if lock == spare or exc.errno not in (errno.EPERM, errno.EACCES, errno.EROFS):
                        raise
                    lock = spare
                continue
        except OSError as exc:
            if exc.errno not in (errno.EPERM, errno.EACCES, errno.EROFS):
                raise
            if time.monotonic() < deadline:
                time.sleep(0.05)
                continue
            if lock == spare:
                raise CliError(f"cannot create the verification lock: {lock.parent} is not writable. Run verify where "
                               "the project folder can be written") from exc
            print(f"{primary.parent} is not writable here, so the verification lock is {spare}", file=sys.stderr)
            lock = spare
            continue
        else:
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                handle.write(json.dumps({"pid": os.getpid(), "started_at": verify_timestamp(),
                                         "runner": "agentsmith verify", "target": str(root)}) + "\n")
            blocked = spare if lock == primary else primary
            state, holder = verify_lock_state(blocked) if primary != spare else ("free", {})
            if state != "live":
                os.environ["AGENTSMITH_VERIFY_LOCK"] = str(primary)  # phases started by this gate share it
                return lock
            remove_verify_lock_file(lock)
        if not wait:
            raise VerifyLockHeld(
                f"another verification gate is running in this worktree: pid {holder.get('pid')}, started "
                f"{holder.get('started_at', 'at an unknown time')} ({blocked}); wait for it to finish, or pass --wait")
        time.sleep(poll_seconds)


def remove_verify_lock_file(path: Path, *, timeout: float = 5.0) -> None:
    """Delete a lock file, retrying a sharing denial: Windows refuses to delete a file that another
    process has open, such as a waiting gate that is reading who holds it."""
    deadline = time.monotonic() + timeout
    while True:
        try:
            path.unlink()
            return
        except FileNotFoundError:
            return
        except PermissionError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.05)


def release_verify_lock(path: Path | None) -> None:
    if path is None:
        return
    os.environ.pop("AGENTSMITH_VERIFY_LOCK", None)
    try:
        holder = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if isinstance(holder, dict) and holder.get("pid") == os.getpid():
        remove_verify_lock_file(path)


def cmd_verify(args: argparse.Namespace) -> int:
    action = getattr(args, "verify_action", None)
    if action == "discover":
        incompatible = any(
            getattr(args, name, None)
            for name in ("only", "pack", "list", "record", "tree_class", "plan", "dry_run")
        )
        if incompatible:
            raise CliError("verify discover accepts only --target, --json, and --save")
        return cmd_verify_discover(args)
    if action == "apply":
        incompatible = any(
            getattr(args, name, None)
            for name in ("only", "pack", "list", "record", "tree_class", "json", "save")
        )
        if incompatible:
            raise CliError("verify apply accepts only --plan, --target, and --dry-run")
        if not getattr(args, "plan", None):
            raise CliError("verify apply requires --plan PLAN")
        return cmd_verify_apply(args)
    if any(getattr(args, name, None) for name in ("json", "save", "plan", "dry_run")):
        raise CliError("verify execution does not accept discovery/apply options")
    root = Path(args.target or os.getcwd()).resolve()
    tree_class = getattr(args, "tree_class", None)
    args.pack = getattr(args, "pack", None)
    conf = root / ".harness" / "verify.conf"
    if not conf.exists():
        raise CliError(f"No verification config at {conf}")
    details = pack_phase_details(conf)
    phases = [(label, cmd) for label, cmd in verify_run_order(parse_verify_conf(conf), details)
              if (not args.only or args.only in label)
              and (not args.pack or (label, cmd) in details and details[label, cmd].pack == args.pack)]
    if args.pack and args.pack not in {detail.pack for detail in details.values()}:
        known = ", ".join(sorted({detail.pack for detail in details.values()})) or "none"
        raise CliError(f"no installed pack {args.pack!r} has a phase in {conf}; packs with phases: {known}")
    if args.record and args.list:
        raise CliError("--record cannot be combined with --list")
    if args.record and not tree_class:
        raise CliError("--record requires an explicit tree class (--tree-class)")
    if tree_class and not args.record:
        raise CliError("--tree-class is meaningful only with --record")
    empty = (
        f"No verification phase label contains --only {args.only!r} in {conf}" if args.only
        else f"{conf} defines no phases"
    )
    if args.list:
        # A listing asserts nothing, so an empty one is information, not a failed gate.
        if not phases:
            warn(empty)
        for index, (label, command) in enumerate(phases, 1):
            print(f"{index}. {label} :: {command}")
        return 0
    if not phases:
        raise CliError(f"{empty}; a run that executes no phase proves nothing, so it cannot pass")
    if all(verification_is_placeholder(label, command) for label, command in phases):
        # A fresh install's config: no project check exists yet. Running the placeholder would read
        # as one failing check, and agents reported it that way (2026-12-03 head-to-head).
        print(VERIFICATION_SETUP_GAP, file=sys.stderr)
        return 2
    lock = acquire_verify_lock(root, wait=getattr(args, "wait", False))
    try:
        return execute_verification(args, root, conf, phases, tree_class, details)
    finally:
        release_verify_lock(lock)


NOT_PROVEN_EXIT = 3  # for the whole run: nothing failed, and at least one phase is not proven


def pack_phase_details(conf: Path) -> dict[tuple[str, str], Any]:
    """packs.pack_phases of this verify.conf; empty, without loading packs, when it holds no pack block."""
    text = conf.read_text(encoding="utf-8")
    sys.dont_write_bytecode = True  # a check leaves no compiled file in the project: it would make the tree dirty
    return packs_module().pack_phases(text) if "# BEGIN AGENTSMITH PACK " in text else {}


def verify_shell_command(command: str, detail: Any) -> str:
    """What the shell runs: only a pack phase's {python} is filled in; what is printed keeps the placeholder."""
    if detail is None or "{python}" not in command:
        return command
    found = outside_python()
    if found is None:
        raise CliError("this pack phase runs on Python, and none was found on PATH, so it did not start. Install "
                       "Python 3.11 or newer, then run the verification again")
    if not found[0]:
        raise CliError("a pack phase uses {python}, but this Python does not know its own path; start AgentSmith "
                       "with the full path of an interpreter")
    return packs_module().with_python(command, found[0], windows=os.name == "nt")


def verify_phase_status(return_code: int, detail: Any) -> str:
    """passed, failed or not-proven. Only a pack phase that declared this exit code is not proven."""
    if return_code == 0:
        return "passed"
    return "not-proven" if detail is not None and return_code == detail.not_proven else "failed"


def report_not_proven(label: str, return_code: int, results: dict[str, Any] | None = None) -> None:
    sys.stdout.flush()
    if results is not None and return_code == 0:
        print(f"[not proven] {label}: the command ended without an error, but {results['seen']} results seen, "
              f"at least {results['at_least']} expected (pattern: {redact_secret_text(results['pattern'])[0]}). "
              "It may have checked nothing.", flush=True)
        return
    print(f"[not proven] {label}: exit {return_code}. It found nothing wrong, but it could not prove its result; "
          "its output above says why.", flush=True)


def verify_run_order(phases: list[tuple[str, str]], details: dict[tuple[str, str], Any]) -> list[tuple[str, str]]:
    """The placeholder always fails, and a failed phase ends the run: pack phases after it go before it."""
    first = next((index for index, phase in enumerate(phases) if verification_is_placeholder(*phase)), len(phases))
    late = [phase for phase in phases[first:] if phase in details]
    return phases[:first] + late + [phase for phase in phases[first:] if phase not in details]


def report_failed_phase(label: str, command: str, return_code: int, not_proven: list[str], *, packs: bool) -> int:
    """Name the failed phase and return the run's exit code: the phase's own, except the one that means
    "not proven" for the whole run, which becomes 1."""
    warn(f"verification phase '{label}' failed with exit {return_code}"
         + (f"; also not proven: {', '.join(not_proven)}" if not_proven else "")
         + ("; the pack phases above ran. To finish, replace the `unwired` line in .harness/verify.conf with a "
            "check of this project" if packs and verification_is_placeholder(label, command) else ""))
    return 1 if return_code == NOT_PROVEN_EXIT else return_code


def report_finished_verification(total: int, not_proven: list[str], pack: str | None) -> int:
    """The last line of a run without a failed phase, and its exit code."""
    if not_proven:
        warn(f"nothing failed, but {len(not_proven)} of {total} verification phases not proven: "
             f"{', '.join(not_proven)}. This does not count as verified")
        return NOT_PROVEN_EXIT
    ok(f"all {total} phases of pack {pack} passed; no other check of the project ran" if pack
       else f"all {total} verification phases passed")
    return 0


def execute_verification(args: argparse.Namespace, root: Path, conf: Path, phases: list[tuple[str, str]],
                         tree_class: str | None, details: dict[tuple[str, str], Any]) -> int:
    not_proven: list[str] = []
    least = least_results(conf)
    if least:
        print_any_text()
    if args.record:
        record_dir = Path(args.record).expanduser()
        if not record_dir.is_absolute():
            record_dir = root / record_dir
        record_dir = record_dir.resolve()
        if record_dir.exists():
            raise CliError(f"Refusing to overwrite existing verification receipt destination {record_dir}")
        configuration_sha256 = file_sha256(conf)
        git_metadata = verification_git_metadata(root)
        if tree_class == "clean-clone" and (
            git_metadata["available"] is not True or git_metadata["dirty"] is not False
        ):
            raise CliError("clean-clone evidence requires a clean Git worktree")
        try:
            record_dir.parent.mkdir(parents=True, exist_ok=True)
            record_dir.mkdir()
        except FileExistsError as exc:
            raise CliError(f"Refusing to overwrite existing verification receipt destination {record_dir}") from exc
        except OSError as exc:
            raise CliError(f"Cannot create verification receipt destination {record_dir}: {exc}") from exc

        receipt_path = record_dir / "receipt.json"
        started_at = verify_timestamp()
        receipt_phases: list[dict[str, Any]] = []
        for index, (label, command) in enumerate(phases, 1):
            stdout_name = f"phase-{index:03d}.stdout.txt"
            stderr_name = f"phase-{index:03d}.stderr.txt"
            safe_label, label_categories = redact_secret_text(label)
            safe_command, command_categories = redact_secret_text(command)
            receipt_phases.append({
                "index": index,
                "label": safe_label,
                "command": safe_command,
                "status": "pending",
                "started_at": None,
                "completed_at": None,
                "duration_seconds": None,
                "exit_code": None,
                "output_paths": {"stdout": stdout_name, "stderr": stderr_name},
                "output_hashes": {},
                "redactions": sorted(set(label_categories) | set(command_categories)),
            })
        safe_only, _ = redact_secret_text(args.only or "")
        receipt: dict[str, Any] = {
            "schema_version": 1,
            "status": "running",
            "started_at": started_at,
            "updated_at": started_at,
            "completed_at": None,
            "target": str(root),
            "tree_class": tree_class,
            "only": safe_only if args.only is not None else None,
            "configuration": {"path": str(conf.resolve()), "sha256": configuration_sha256},
            "git": git_metadata,
            "platform": {"os": platform.system(), "python_version": platform.python_version()},
            "phases": receipt_phases,
        }
        if args.pack:
            receipt["pack"] = args.pack
        write_verification_receipt(receipt_path, receipt)
        active_phase: dict[str, Any] | None = None
        try:
            for index, ((label, command), phase) in enumerate(zip(phases, receipt_phases), 1):
                active_phase = phase
                phase_started = time.monotonic()
                safe_label, label_categories = redact_secret_text(label)
                safe_command, command_categories = redact_secret_text(command)
                print(f"[{index}/{len(phases)}] {safe_label}\n  {safe_command}", flush=True)
                phase["redactions"] = sorted(
                    set(phase["redactions"]) | set(label_categories) | set(command_categories)
                )
                phase["status"] = "running"
                phase["started_at"] = verify_timestamp()
                write_verification_receipt(receipt_path, receipt)
                stdout_path = record_dir / phase["output_paths"]["stdout"]
                stderr_path = record_dir / phase["output_paths"]["stderr"]
                return_code, output_categories = recorded_verify_phase(
                    verify_shell_command(command, details.get((label, command))), root, stdout_path, stderr_path, verify_phase_env(args)
                )
                phase["completed_at"] = verify_timestamp()
                phase["duration_seconds"] = round(time.monotonic() - phase_started, 6)
                phase["exit_code"] = return_code
                phase["status"] = verify_phase_status(return_code, details.get((label, command)))
                if (label, command) in least:
                    expected, pattern = least[label, command]
                    phase["results"] = {"pattern": pattern, "at_least": expected,
                                        "seen": results_seen(pattern, stdout_path, stderr_path)}
                    if phase["status"] == "passed" and phase["results"]["seen"] < expected:
                        phase["status"] = "not-proven"
                phase["redactions"] = sorted(set(phase["redactions"]) | output_categories)
                phase["output_hashes"] = {
                    "stdout": file_sha256(stdout_path),
                    "stderr": file_sha256(stderr_path),
                }
                if phase["status"] == "failed":
                    receipt["status"] = "failed"
                    receipt["completed_at"] = verify_timestamp()
                    write_verification_receipt(receipt_path, receipt)
                    return report_failed_phase(safe_label, command, return_code, not_proven, packs=bool(details))
                if phase["status"] == "not-proven":
                    not_proven.append(safe_label)
                    report_not_proven(safe_label, return_code, phase.get("results"))
                write_verification_receipt(receipt_path, receipt)
                active_phase = None
        except KeyboardInterrupt:
            raise
        except Exception as exc:
            if active_phase is not None:
                active_phase["status"] = "error"
                active_phase["completed_at"] = verify_timestamp()
                active_phase["duration_seconds"] = round(time.monotonic() - phase_started, 6)
                for stream, stored_path in active_phase["output_paths"].items():
                    output_path = record_dir / stored_path
                    if output_path.is_file():
                        active_phase["output_hashes"][stream] = file_sha256(output_path)
            receipt["status"] = "error"
            receipt["completed_at"] = verify_timestamp()
            write_verification_receipt(receipt_path, receipt)
            safe_error, _ = redact_secret_text(str(exc))
            raise CliError(safe_error if isinstance(exc, CliError) else f"Verification recording failed: {safe_error}") from exc
        receipt["status"] = "not-proven" if not_proven else "passed"
        receipt["completed_at"] = verify_timestamp()
        write_verification_receipt(receipt_path, receipt)
        return report_finished_verification(len(phases), not_proven, args.pack)
    for index, (label, command) in enumerate(phases, 1):
        print(f"[{index}/{len(phases)}] {label}\n  {command}", flush=True)
        shell_line = verify_shell_command(command, details.get((label, command)))
        results: dict[str, Any] | None = None
        if (label, command) in least:
            # Only a phase that declares results is captured; every other one keeps the terminal itself.
            expected, pattern = least[label, command]
            with tempfile.TemporaryDirectory(prefix="agentsmith-verify-") as temporary:
                captured = Path(temporary) / "stdout.txt", Path(temporary) / "stderr.txt"
                return_code, _ = recorded_verify_phase(shell_line, root, *captured, verify_phase_env(args))
                results = {"pattern": pattern, "at_least": expected, "seen": results_seen(pattern, *captured)}
        else:
            return_code = subprocess.run(shell_line, cwd=root, shell=True, env=verify_phase_env(args)).returncode
        status = verify_phase_status(return_code, details.get((label, command)))
        if status == "passed" and results is not None and results["seen"] < results["at_least"]:
            status = "not-proven"
        if status == "failed":
            return report_failed_phase(label, command, return_code, not_proven, packs=bool(details))
        if status == "not-proven":
            not_proven.append(label)
            report_not_proven(label, return_code, results)
    return report_finished_verification(len(phases), not_proven, args.pack)


def slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-") or "item"


HANDOFF_SECTIONS = (
    "Recovery checkpoint",
    "What shipped this session",
    "What is still pending",
    "Deviations from the plan / decisions made (don't re-litigate)",
    "Exact next step",
    "Gotchas a fresh session would otherwise re-derive",
    "Kickoff prompt for a fresh chat",
)
HANDOFF_RECOVERY_FIELDS = (
    "Exact objective",
    "Repository / worktree",
    "Protected-state hashes",
    "Branch / commit",
    "External identifiers",
    "Completed verification",
    "Active external operation",
    "Next read-only recovery command",
    "Remaining authorized writes",
    "Stop conditions",
    "Skipped validation",
)


def path_has_symlink_below(root: Path, candidate: Path) -> bool:
    """Check the selected boundary and descendants without rejecting OS-level parent links."""
    lexical_root = root.expanduser().absolute()
    lexical_candidate = candidate.expanduser().absolute()
    try:
        relative = lexical_candidate.relative_to(lexical_root)
    except ValueError:
        return True
    current = lexical_root
    if current.is_symlink():
        return True
    for part in relative.parts:
        current /= part
        if current.is_symlink():
            return True
    return False


def demo_template_path() -> Path:
    source = ROOT / "templates" / "first-loop"
    observed = {
        path.relative_to(source).as_posix()
        for path in source.rglob("*")
        if path.is_file() and not path.is_symlink()
    } if source.is_dir() and not source.is_symlink() else set()
    if observed != set(DEMO_TEMPLATE_FILES):
        raise CliError("Bundled first-loop template is missing, incomplete, or contains unexpected files")
    if any(path_has_symlink_below(ROOT, source / relative) for relative in DEMO_TEMPLATE_FILES):
        raise CliError("Bundled first-loop template contains a symbolic link")
    return source


def cmd_demo_first_loop(args: argparse.Namespace) -> int:
    lexical_target = Path(args.target).expanduser().absolute()
    if lexical_target.is_symlink():
        raise CliError(f"First-loop demo target must not be a symbolic link: {lexical_target}")
    target = lexical_target.resolve(strict=False)
    broad_targets = {Path(target.anchor), Path.cwd().resolve(), ROOT.resolve(), home_dir().resolve()}
    if target in broad_targets:
        raise CliError(f"Refusing broad first-loop demo target: {target}")
    parent = target.parent
    if not parent.exists() or not parent.is_dir():
        raise CliError(f"First-loop demo target parent must already exist: {parent}")
    if target.exists():
        if not target.is_dir() or any(target.iterdir()):
            raise CliError(f"First-loop demo target must be new or empty; found non-empty target: {target}")
    probe = target if target.exists() else parent
    if shutil.which("git"):
        repository = subprocess.run(
            ["git", "-C", str(probe), "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        if repository.returncode == 0 and repository.stdout.strip():
            if target == Path(repository.stdout.strip()).resolve():
                raise CliError(f"Refusing to initialize a demo over a repository root: {target}")

    source = demo_template_path()
    target_existed = target.exists()
    staging = Path(tempfile.mkdtemp(prefix=f".{target.name}.agentsmith-", dir=parent))
    try:
        staging.rmdir()
        shutil.copytree(source, staging, copy_function=shutil.copyfile)
        if target_existed:
            if not target.is_dir() or any(target.iterdir()):
                raise CliError(f"First-loop demo target became non-empty before installation: {target}")
            target.rmdir()
        staging.replace(target)
    except Exception:
        if staging.exists():
            shutil.rmtree(staging)
        if target_existed and not target.exists():
            target.mkdir()
        raise

    rendered_target = native_command(str(target))
    ok(f"created deterministic first-loop demo in {target}")
    print("Next three steps:")
    print(f"1. agentsmith status --target {rendered_target}")
    print(f"2. agentsmith verify --target {rendered_target}")
    print(f"3. agentsmith handoff first-verified-loop --target {rendered_target}")
    print(f"Rollback boundary: delete only this demo directory: {target}")
    return 0


def handoff_section(text: str, heading: str) -> str | None:
    match = re.search(
        rf"(?ms)^## {re.escape(heading)}\s*\n(.*?)(?=^## |\Z)",
        text,
    )
    return match.group(1).strip() if match else None


def nullable_recorded_value(value: str | None) -> str | None:
    cleaned = (value or "").strip()
    return None if not cleaned or cleaned.lower() in {"n/a", "none", "unknown"} else cleaned


def recorded_handoff_git(text: str) -> dict[str, Any]:
    summary = re.search(
        r"(?m)^\*\*Branch:\*\*\s*(.*?)\s+\*\*HEAD:\*\*\s*(\S+)"
        r"(?:\s+\*\*Uncommitted files:\*\*\s*(\d+))?\s*$",
        text,
    )
    branch = nullable_recorded_value(summary.group(1)) if summary else None
    commit = nullable_recorded_value(summary.group(2)) if summary else None
    uncommitted = int(summary.group(3)) if summary and summary.group(3) is not None else None
    if branch is None or commit is None:
        recovery = re.search(
            r"(?m)^- \*\*Branch / commit:\*\*\s*(.*?)\s+/\s+(\S+)\s*$",
            text,
        )
        if recovery:
            branch = branch or nullable_recorded_value(recovery.group(1))
            commit = commit or nullable_recorded_value(recovery.group(2))
    return {"branch": branch, "commit": commit, "uncommitted_files": uncommitted}


def current_resume_git(target: Path) -> dict[str, Any]:
    unavailable = {"available": False, "branch": None, "commit": None, "dirty": None}
    if not shutil.which("git"):
        return unavailable
    git_environment = {
        **os.environ,
        "GIT_OPTIONAL_LOCKS": "0",
        "GIT_TERMINAL_PROMPT": "0",
    }
    inside = subprocess.run(
        ["git", "-C", str(target), "rev-parse", "--is-inside-work-tree"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        env=git_environment,
    )
    if inside.returncode or inside.stdout.strip() != "true":
        return unavailable

    def value(*arguments: str) -> str | None:
        result = subprocess.run(
            ["git", "-C", str(target), *arguments],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            env=git_environment,
        )
        observed = result.stdout.strip()
        return observed if result.returncode == 0 and observed else None

    status = subprocess.run(
        ["git", "-C", str(target), "status", "--porcelain=v1", "--untracked-files=all"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        env=git_environment,
    )
    return {
        "available": True,
        "branch": value("symbolic-ref", "--quiet", "--short", "HEAD"),
        "commit": value("rev-parse", "HEAD"),
        "dirty": bool(status.stdout) if status.returncode == 0 else None,
    }


def redacted_output_path(path: Path) -> str:
    return redact_secret_text(str(path))[0]


def select_handoff(target: Path, requested: str | None) -> tuple[Path, str]:
    handoff_root = Path(os.path.abspath(target / ".harness" / "handoffs"))
    if path_has_symlink_below(target, handoff_root):
        raise CliError(f"Handoff path must not contain a symbolic link: {redacted_output_path(handoff_root)}")
    if requested:
        raw = Path(requested).expanduser()
        if raw.is_absolute():
            candidate = Path(os.path.abspath(raw))
        elif len(raw.parts) == 1:
            candidate = Path(os.path.abspath(handoff_root / raw))
        else:
            candidate = Path(os.path.abspath(target / raw))
        selected_by = "explicit"
    else:
        if not handoff_root.is_dir():
            raise CliError(f"No handoff directory at {redacted_output_path(handoff_root)}")
        choices = sorted(
            (handoff_root / entry.name for entry in os.scandir(handoff_root)
             if entry.name.startswith("handoff-") and entry.name.endswith(".md")),
            key=lambda path: path.name,
        )
        if not choices:
            raise CliError(f"No handoff notes found in {redacted_output_path(handoff_root)}")
        candidate = choices[-1]
        selected_by = "newest"

    try:
        candidate.relative_to(handoff_root)
    except ValueError as exc:
        raise CliError(f"Handoff file must stay inside {redacted_output_path(handoff_root)}") from exc
    if candidate.parent != handoff_root:
        raise CliError(f"Handoff file must be directly inside {redacted_output_path(handoff_root)}")
    if candidate.is_symlink():
        raise CliError(f"Handoff path must not contain a symbolic link: {redacted_output_path(candidate)}")
    resolved_root = handoff_root.resolve(strict=False)
    resolved = candidate.resolve(strict=False)
    try:
        resolved.relative_to(resolved_root)
    except ValueError as exc:
        raise CliError(f"Handoff file must stay inside {redacted_output_path(resolved_root)}") from exc
    return candidate, selected_by


def read_handoff_no_follow(target: Path, path: Path) -> str:
    no_follow = getattr(os, "O_NOFOLLOW", 0)
    directory_flag = getattr(os, "O_DIRECTORY", 0)
    descriptor = -1
    directories: list[int] = []
    try:
        if no_follow and directory_flag and os.open in os.supports_dir_fd:
            directory_flags = os.O_RDONLY | directory_flag | no_follow
            root_descriptor = os.open(target, directory_flags)
            directories.append(root_descriptor)
            harness_descriptor = os.open(".harness", directory_flags, dir_fd=root_descriptor)
            directories.append(harness_descriptor)
            handoffs_descriptor = os.open("handoffs", directory_flags, dir_fd=harness_descriptor)
            directories.append(handoffs_descriptor)
            descriptor = os.open(path.name, os.O_RDONLY | no_follow, dir_fd=handoffs_descriptor)
        else:
            # Windows lacks POSIX directory descriptors. The prior component and final-link checks
            # remain fail-closed, and the opened descriptor pins the selected file against later swaps.
            descriptor = os.open(path, os.O_RDONLY | no_follow)
        details = os.fstat(descriptor)
        if not stat.S_ISREG(details.st_mode):
            raise CliError(f"Handoff path is not a regular file: {redacted_output_path(path)}")
        with os.fdopen(descriptor, "r", encoding="utf-8") as handle:
            descriptor = -1
            return handle.read()
    except FileNotFoundError as exc:
        raise CliError(f"Handoff file does not exist: {redacted_output_path(path)}") from exc
    except OSError as exc:
        safe_error = redact_secret_text(str(exc))[0]
        raise CliError(f"Cannot safely open handoff {redacted_output_path(path)}: {safe_error}") from exc
    except UnicodeDecodeError as exc:
        raise CliError(f"Cannot read UTF-8 handoff {redacted_output_path(path)}") from exc
    finally:
        if descriptor >= 0:
            os.close(descriptor)
        for opened_directory in reversed(directories):
            os.close(opened_directory)


def read_only_recovery_command(command: str, target: Path) -> bool:
    if not command or re.search(r"[\n\r;&|><`]", command):
        return False
    try:
        arguments = shlex.split(command, posix=os.name != "nt")
    except ValueError:
        return False
    if len(arguments) < 2:
        return False
    executable = arguments[0].strip('"').lower()
    if executable not in {"agentsmith", "agentsmith.cmd"} or arguments[1] != "status":
        return False
    index = 2
    saw_json = False
    saw_target = False
    while index < len(arguments):
        if arguments[index] == "--json":
            if saw_json:
                return False
            saw_json = True
            index += 1
            continue
        if arguments[index] == "--target" and index + 1 < len(arguments):
            if saw_target:
                return False
            supplied = Path(arguments[index + 1].strip('"')).expanduser()
            if not supplied.is_absolute():
                supplied = target / supplied
            expected = os.path.normcase(os.path.abspath(target))
            actual = os.path.normcase(os.path.abspath(supplied))
            if actual != expected:
                return False
            saw_target = True
            index += 2
            continue
        return False
    return True


def build_resume_payload(target: Path, handoff: Path, selected_by: str, text: str) -> dict[str, Any]:
    missing_sections = [heading for heading in HANDOFF_SECTIONS if handoff_section(text, heading) is None]
    placeholders: list[str] = []
    for heading in HANDOFF_SECTIONS:
        body = handoff_section(text, heading)
        if body == "":
            placeholders.append(f"empty section: {heading}")
    for field in HANDOFF_RECOVERY_FIELDS:
        field_match = re.search(rf"(?m)^- \*\*{re.escape(field)}:\*\*\s*(.*)$", text)
        if field_match is None:
            placeholders.append(f"missing field: {field}")
        elif not field_match.group(1).strip():
            placeholders.append(f"empty field: {field}")
    if re.search(r"(?i)(?:\[(?:todo|tbd|fill[^\]]*)\]|\bUNTRACKED\b|<placeholder>)", text):
        placeholders.append("placeholder marker")
    placeholders = list(dict.fromkeys(placeholders))

    recorded = recorded_handoff_git(text)
    current = current_resume_git(target)
    drift: dict[str, bool | None] = {"branch": None, "commit": None, "uncommitted_state": None}
    if current["available"]:
        if recorded["branch"] is not None and current["branch"] is not None:
            drift["branch"] = recorded["branch"] != current["branch"]
        if recorded["commit"] is not None and current["commit"] is not None:
            drift["commit"] = recorded["commit"] != current["commit"]
        if recorded["uncommitted_files"] is not None and current["dirty"] is not None:
            drift["uncommitted_state"] = (recorded["uncommitted_files"] > 0) != current["dirty"]

    recovery_match = re.search(
        r"(?m)^- \*\*Next read-only recovery command:\*\*\s*(?:`([^`]*)`|(.*))$",
        text,
    )
    next_command = ""
    if recovery_match:
        next_command = (recovery_match.group(1) or recovery_match.group(2) or "").strip()
    if not next_command:
        placeholders.append("empty field: Next read-only recovery command")

    kickoff_section = handoff_section(text, "Kickoff prompt for a fresh chat") or ""
    kickoff_match = re.search(r"(?ms)```(?:text)?\s*\n(.*?)\n```", kickoff_section)
    if not kickoff_match or not kickoff_match.group(1).strip():
        placeholders.append("missing kickoff prompt")
    recovery_is_safe = read_only_recovery_command(next_command, target)
    recovery_arguments = (
        shlex.split(next_command, posix=os.name != "nt") if recovery_is_safe else []
    )
    if not recovery_is_safe:
        placeholders.append("unsafe recovery command")
    next_command = f"agentsmith status --target {native_command(str(target))}"
    if "--json" in recovery_arguments:
        next_command += " --json"
    redaction_categories: list[str] = []
    for values, keys in ((recorded, ("branch", "commit")), (current, ("branch", "commit"))):
        for key in keys:
            if isinstance(values[key], str):
                values[key], categories = redact_secret_text(values[key])
                redaction_categories.extend(categories)
    rendered_target, target_redactions = redact_secret_text(str(target))
    rendered_handoff, handoff_redactions = redact_secret_text(str(handoff))
    redaction_categories.extend(target_redactions)
    redaction_categories.extend(handoff_redactions)
    kickoff_prompt = (
        f"Resume from {rendered_handoff}. Read the handoff first, inspect reported drift, and run "
        f"only this validated read-only recovery command: {next_command}. Do not change files or Git state."
    )

    warnings: list[dict[str, str]] = []
    if missing_sections:
        warnings.append({"code": "missing-sections", "message": "Required handoff sections are missing."})
    if placeholders:
        warnings.append({"code": "placeholders", "message": "The handoff still contains unfilled fields or placeholders."})
    if not current["available"]:
        warnings.append({"code": "git-unavailable", "message": "The target is not an available Git worktree; Git drift was not compared."})
    for field in ("branch", "commit", "uncommitted_state"):
        if drift[field] is True:
            warnings.append({"code": f"{field.replace('_', '-')}-drift", "message": f"Recorded {field.replace('_', ' ')} differs from current Git state."})
    if redaction_categories:
        warnings.append({"code": "secret-redacted", "message": "Potential secret material was redacted from resume output."})

    return {
        "schema_version": 1,
        "target": rendered_target,
        "handoff_path": rendered_handoff,
        "selected_by": selected_by,
        "status": "incomplete" if missing_sections or placeholders else "ready",
        "missing_sections": missing_sections,
        "placeholders": list(dict.fromkeys(placeholders)),
        "recorded_git": recorded,
        "current_git": current,
        "drift": drift,
        "next_read_only_recovery_command": next_command,
        "kickoff_prompt": kickoff_prompt,
        "warnings": warnings,
    }


def cmd_resume(args: argparse.Namespace) -> int:
    lexical_target = Path(os.path.abspath(Path(args.target or os.getcwd()).expanduser()))
    if lexical_target.is_symlink():
        raise CliError(f"Resume target must not be a symbolic link: {redacted_output_path(lexical_target)}")
    target = lexical_target
    if not target.is_dir():
        raise CliError(f"Resume target is not a directory: {redacted_output_path(target)}")
    handoff, selected_by = select_handoff(target, args.handoff_file)
    text = read_handoff_no_follow(target, handoff)
    payload = build_resume_payload(target, handoff, selected_by, text)
    if args.json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return 0
    say(f"Resume checkpoint: {payload['status']}")
    print(f"Handoff: {payload['handoff_path']}")
    print(f"Next read-only recovery command: {payload['next_read_only_recovery_command']}")
    for missing in payload["missing_sections"]:
        print(f"Missing section: {missing}")
    for placeholder in payload["placeholders"]:
        print(f"Incomplete: {placeholder}")
    for warning in payload["warnings"]:
        warn(warning["message"])
    print("\nKickoff prompt for a fresh chat:")
    print("```\n" + payload["kickoff_prompt"] + "\n```")
    return 0


FEEDBACK_SURFACE_ADVICE = {
    True: "This install runs hooks, so a hook or a verify phase is the strongest surface.",
    False: "This install does not run hooks, so use a verify phase or a lint check, not a hook.",
    None: "Prefer a verify phase or a lint check; use a hook only where the client runs hooks.",
}


def cmd_scaffold(kind: str, args: argparse.Namespace) -> int:
    root = Path(args.target or os.getcwd()).resolve()
    today = dt.date.today().isoformat()
    if kind == "handoff":
        directory = root / ".harness" / "handoffs"
        stamp = dt.datetime.now().strftime("%Y%m%d-%H%M")
        item = args.name or "UNTRACKED"
        name = f"handoff-{stamp}.md"
        def git_value(*git_args: str, fallback: str = "n/a") -> str:
            result = subprocess.run(["git", "-C", str(root), *git_args], capture_output=True, text=True, encoding="utf-8", errors="replace")
            return result.stdout.strip() if result.returncode == 0 and result.stdout.strip() else fallback
        branch = git_value("rev-parse", "--abbrev-ref", "HEAD")
        head = git_value("rev-parse", "HEAD")
        status = git_value("status", "--porcelain", fallback="")
        dirty = len(status.splitlines()) if status else 0
        source = textwrap.dedent(f"""\
            # Handoff — {item} — {stamp}

            **Branch:** {branch}   **HEAD:** {head}   **Uncommitted files:** {dirty}
            {"> ⚠ Tree is dirty — commit or stash BEFORE handing off (core/50 step 1)." if dirty else ""}

            ## Recovery checkpoint

            - **Exact objective:** {item}
            - **Repository / worktree:** {root}
            - **Protected-state hashes:**
            - **Branch / commit:** {branch} / {head}
            - **External identifiers:**
            - **Completed verification:**
            - **Active external operation:**
            - **Next read-only recovery command:**
            - **Remaining authorized writes:**
            - **Stop conditions:**
            - **Skipped validation:**

            ## What shipped this session

            ## Verified this session

            ## Carried over, not re-verified

            ## What is still pending

            ## Open questions — default if unanswered

            ## Deviations from the plan / decisions made (don't re-litigate)

            ## Exact next step

            ## Gotchas a fresh session would otherwise re-derive

            ---
            ## Kickoff prompt for a fresh chat
            ```
            Resume {item} on branch {branch} (HEAD {head}). Summarize what is done, the single next step,
            key decisions already made, and this handoff note: .harness/handoffs/{name}
            ```
            """)
    elif kind == "new-feedback":
        directory = root / "docs" / "feedback"
        existing = [int(m.group(1)) for p in directory.glob("[0-9][0-9][0-9][0-9]-*.md") if (m := re.match(r"(\d{4})-", p.name))]
        number = max(existing, default=0) + 1
        name = f"{number:04d}-{slug(args.name)}.md"
        # Advise a surface this install can actually run: a hook only where hooks are installed.
        recorded = [state.get("installation", {}).get("capabilities", {}).get("hooks")
                    for state in (load_state(root), load_state(home_dir()))
                    if isinstance(state.get("installation"), dict)
                    and isinstance(state["installation"].get("capabilities"), dict)]
        hooks = next((value for value in recorded if isinstance(value, bool)), None)
        advice = FEEDBACK_SURFACE_ADVICE[hooks]
        source = textwrap.dedent(f"""\
            # Feedback {number:04d}: {args.name}

            > A harness post-incident. The point is to make this class of mistake less likely next time.
            > Never delete this record; archive it under `_archive/` if it becomes obsolete.

            - **Date:** {today}
            - **Status:** open
            - **Surface:** <!-- file: <path> | text: <literal line it must keep>  or  verify: <phase name> -->
            - **Cost:**

            ## 1. Evidence / symptom

            ## 2. Failure mechanism

            ## 3. Bounded edit

            ## 4. Named surface

            <!-- {advice} Record it on the Surface line so doctor can check it stays in place. -->

            ## 5. Non-regression validation
            """)
        # Doctor reads the review date from this guide, which no install ships; start it on first use.
        guide = directory / "README.md"
        if not args.dry_run and not guide.exists() and not guide.is_symlink():
            directory.mkdir(parents=True, exist_ok=True)
            guide.write_text(textwrap.dedent("""\
                # Feedback records

                One record per harness lesson: evidence, failure mechanism, bounded edit, named surface,
                non-regression check. Review them on a regular cadence: land or close each open record,
                check that every applied record's Surface still holds, then date the line below
                (`YYYY-MM-DD`). `agentsmith doctor` reads it.

                _Last harness review: (none yet)_
                """), encoding="utf-8")
    else:
        directory = root / "docs" / "research"
        name = f"{slug(args.name)}.md"
        source = textwrap.dedent(f"""\
            # Research: {args.name}

            > Source material and findings. Never delete this in a cleanup or history rewrite;
            > move it to `docs/research/_archive/` if it becomes obsolete.

            ## Question / scope

            ## Sources consulted

            ## Findings

            ## Open questions / what was not checked
            """)
    path = directory / name
    if path.exists():
        raise CliError(f"Refusing to overwrite existing {path}")
    if args.dry_run:
        print(path)
        return 0
    directory.mkdir(parents=True, exist_ok=True)
    atomic_write(path, source)
    print(path)
    return 0


def secret_scan_root(target: str | None) -> Path:
    candidate = Path(target or os.getcwd()).expanduser().resolve()
    result = subprocess.run(
        ["git", "-C", str(candidate), "rev-parse", "--show-toplevel"],
        capture_output=True,
        text=True,
        # Git prints paths in UTF-8; the Windows default (cp1252) would garble a non-ASCII folder.
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    return Path(result.stdout.strip()).resolve() if result.returncode == 0 else candidate


def secret_allow_rules(root: Path) -> list[re.Pattern[str]]:
    path = root / ".harness" / "secret-scan.allow"
    if not path.exists():
        return []
    rules: list[re.Pattern[str]] = []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError) as exc:
        raise CliError(f"Cannot read secret-scan allow rules {path}: {exc}") from exc
    for number, raw in enumerate(lines, 1):
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        try:
            rules.append(re.compile(raw))
        except re.error as exc:
            raise CliError(f"Invalid secret-scan allow regex at {path}:{number}: {exc}") from exc
    return rules


def scan_secret_records(
    records: Iterable[tuple[str, int, str]], allow_rules: list[re.Pattern[str]]
) -> list[tuple[str, int, str]]:
    findings: list[tuple[str, int, str]] = []
    for display_path, number, line in records:
        if not line.strip() or any(rule.search(line) for rule in allow_rules):
            continue
        for pattern_name, pattern in SECRET_PATTERNS:
            if pattern.search(line):
                findings.append((display_path, number, pattern_name))
                break
    return findings


def file_secret_records(path: Path, display_path: str) -> Iterable[tuple[str, int, str]]:
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeError:
        return
    except OSError as exc:
        raise CliError(f"Cannot read secret-scan input {path}: {exc}") from exc
    for number, line in enumerate(text.splitlines(), 1):
        yield display_path, number, line


def tracked_secret_records(root: Path) -> Iterable[tuple[str, int, str]]:
    result = subprocess.run(
        ["git", "-C", str(root), "ls-files", "-z"], capture_output=True, check=False
    )
    if result.returncode:
        reason = result.stderr.decode("utf-8", "replace").strip()
        raise CliError(f"secret-scan --all needs a Git repository: {root}" + (f"\n{reason}" if reason else ""))
    for raw in result.stdout.split(b"\0"):
        if not raw:
            continue
        relative = os.fsdecode(raw)
        path = root / relative
        if path.is_file():
            yield from file_secret_records(path, relative)


def staged_secret_records(root: Path) -> Iterable[tuple[str, int, str]]:
    # --text: for a file Git treats as binary (a NUL byte, or a `binary` attribute) the diff is only
    # "Binary files ... differ", with no added lines, so a staged secret in it would pass unseen.
    result = subprocess.run(
        [
            "git", "-C", str(root), "-c", "core.quotepath=false", "diff", "--cached",
            "--no-color", "--no-ext-diff", "--text", "--unified=0", "--diff-filter=ACMR",
        ],
        capture_output=True,
        check=False,
    )
    if result.returncode:
        raise CliError(f"secret-scan needs a Git repository with a readable staged diff: {root}")
    display_path = ""
    line_number = 0
    in_hunk = False
    # Git ends a diff line only at "\n". Decode the bytes ourselves and split on "\n" alone:
    # universal-newline decoding would also break at a lone "\r", and str.splitlines() at a form
    # feed or a Unicode line separator, leaving the rest of the line unscanned.
    for raw in result.stdout.decode("utf-8", errors="replace").split("\n"):
        if raw.startswith("+++ "):
            # Git appends a tab separator to some new-file headers. It is metadata, not part of
            # the path (core.quotepath=false keeps Unicode readable).
            display_path = raw[4:].split("\t", 1)[0]
            if display_path.startswith("b/"):
                display_path = display_path[2:]
            in_hunk = False
            continue
        if raw.startswith("@@ "):
            match = re.search(r"\+(\d+)(?:,\d+)?", raw)
            if not match:
                in_hunk = False
                continue
            line_number = int(match.group(1))
            in_hunk = True
            continue
        if not in_hunk:
            continue
        if raw.startswith("+"):
            yield display_path, line_number, raw[1:]
            line_number += 1
        elif raw.startswith("-"):
            continue
        elif raw.startswith("\\ No newline"):
            continue
        else:
            line_number += 1


def cmd_secret_scan(args: argparse.Namespace) -> int:
    root = secret_scan_root(getattr(args, "target", None))
    paths = list(getattr(args, "paths", []) or [])
    scan_all = bool(getattr(args, "all", False))
    if scan_all and paths:
        raise CliError("secret-scan --all cannot be combined with file or stdin arguments")
    allow_rules = secret_allow_rules(root)
    if scan_all:
        records = tracked_secret_records(root)
    elif paths:
        def selected_records() -> Iterable[tuple[str, int, str]]:
            for value in paths:
                if value == "-":
                    for number, line in enumerate(sys.stdin.read().splitlines(), 1):
                        yield "<stdin>", number, line
                    continue
                path = Path(value).expanduser()
                if not path.is_absolute():
                    path = Path.cwd() / path
                yield from file_secret_records(path, value)
        records = selected_records()
    else:
        records = staged_secret_records(root)
    findings = scan_secret_records(records, allow_rules)
    if findings:
        for path, number, pattern_name in findings:
            print(f"{path}:{number}: {pattern_name}: [REDACTED]", file=sys.stderr)
        print(
            "secret-scan: BLOCKED — move the value to an environment variable or secret manager; "
            "allow only a genuine inert fixture via .harness/secret-scan.allow",
            file=sys.stderr,
        )
        return 1
    ok("secret-scan: clean")
    return 0


def context_budget_nudge(payload: str) -> dict[str, str] | None:
    """Return one configured, best-effort context cue or fail open."""
    threshold_raw = os.environ.get("HANDOFF_PCT_THRESHOLD", "").strip()
    if not threshold_raw:
        return None
    if not threshold_raw.isdigit():
        return None
    threshold = int(threshold_raw)
    if not 1 <= threshold <= 100:
        return None

    max_age_raw = os.environ.get("HANDOFF_SIGNAL_MAX_AGE_SECONDS", "300").strip()
    if not max_age_raw.isdigit():
        return None
    max_age = int(max_age_raw)
    if not 1 <= max_age <= 3600:
        return None

    try:
        data = json.loads(payload)
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict):
        return None
    session_id = data.get("session_id")
    if not isinstance(session_id, str) or not CONTEXT_SESSION_ID.fullmatch(session_id):
        return None

    temporary = Path(tempfile.gettempdir())
    signal = temporary / f"claude-ctx-{session_id}.pct"
    marker = temporary / f"claude-ctx-{session_id}.nudged"
    try:
        age = time.time() - signal.stat().st_mtime
        if age < 0 or age > max_age:
            return None
        raw_used = signal.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return None
    used_text = raw_used.strip()
    if not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", used_text):
        return None
    used = float(used_text)
    if not 0 <= used <= 100 or int(used) < threshold:
        return None

    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        descriptor = os.open(marker, flags, 0o600)
    except OSError:
        return None
    os.close(descriptor)

    displayed = int(used)
    return {
        "decision": "block",
        "reason": (
            f"Context is at {displayed}% used — at your configured handoff cue. "
            "Context reliability varies by model, task, and conversation history; this percentage "
            "is a personal workflow heuristic, not a quality boundary. Before you stop: bring the "
            "working tree to a safe state, write a handoff note, and output a ready-to-paste recall "
            "prompt with the item, branch, completed work, exact next step, and gotchas. Then stop."
        ),
    }


def cmd_audit_config(args: argparse.Namespace) -> int:
    sys.dont_write_bytecode = True
    import config_audit
    try:
        report = config_audit.audit_config(Path(args.target or os.getcwd()).expanduser(), include_user=args.include_user)
    except (OSError, ValueError, RuntimeError, RecursionError):
        report = {"schema_version": 1, "complete": False, "advisory": True,
                  "scope": "project-and-user" if args.include_user else "project", "inspected": [],
                  "unsupported": [], "absent": [], "findings": [], "limitations": ["Inspection is incomplete; no containment claim."],
                  "unreadable": [{"path": ".", "reason": "Project inspection could not be completed"}]}
    print(json.dumps(report, indent=2, ensure_ascii=False) if args.json else config_audit.render_text(report), end="\n" if args.json else "")
    return config_audit.exit_code(report, args.fail_on)


def cmd_audit(args: argparse.Namespace) -> int:
    sys.dont_write_bytecode = True
    import artifact_audit
    try:
        report = artifact_audit.audit(args.audit_kind, Path(args.path).expanduser())
    except (artifact_audit.AuditInputError, OSError, ValueError, RecursionError) as exc:
        print(f"[error] audit {args.audit_kind}: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2) if args.json else artifact_audit.render_text(report), end="\n" if args.json else "")
    return artifact_audit.exit_code(report)


def cmd_pack_lock(args: argparse.Namespace) -> int:
    """`pack lock`: pin each installed pack copy by version and content digest."""
    packs = packs_module()
    target = Path(args.target or os.getcwd()).expanduser().resolve()
    installation = load_state(target).get("installation")
    try:
        records = packs.validate_records(installation.get("packs", []) if isinstance(installation, dict) else [])
        wanted = packs.lock_entries(target, records)
        current = packs.read_lock(target)
    except packs.PackError as exc:
        raise CliError(f"pack lock: {exc}") from exc
    if args.check:
        if current == wanted:
            ok(f"{packs.LOCK} matches the installed packs")
            return 0
        names = sorted(name for name in set(wanted) | set(current or {}) if (current or {}).get(name) != wanted.get(name))
        warn(f"{packs.LOCK} differs from the installed packs: {', '.join(names) or 'the lock is missing'}")
        return 1
    if not records and current is None:
        say("no pack is installed, so no lock was written")
        return 0
    path = safe_update_path(target, packs.LOCK)
    with contained_writes([target]):
        rendered = packs.render_lock(wanted)
        if not path.is_file() or path.read_text(encoding="utf-8") != rendered:
            atomic_write(path, rendered)
    ok(f"locked {len(wanted)} pack(s) in {path}")
    return 0


def cmd_export(args: argparse.Namespace) -> int:
    """`export plugin`: write a pack folder as an Agent Plugins folder."""
    tolerate_narrow_stdout()
    sys.dont_write_bytecode = True
    packs = packs_module()
    import artifact_audit
    import plugin_export
    skills, connectors = pack_reserved_names()
    try:
        plugin = plugin_export.export(Path(args.path).expanduser(), Path(args.output).expanduser(),
                                      audit_module=artifact_audit, reserved_skills=skills, reserved_connectors=connectors)
    except (packs.PackError, OSError) as exc:
        raise CliError(f"export plugin: nothing was written: {exc}") from exc
    ok(f"wrote Agent Plugins {plugin_export.SPEC_VERSION} plugin {plugin.name} ({len(plugin.files)} files) to {args.output}")
    for line in plugin.report():
        say(line)
    return 0


def cmd_risk(args: argparse.Namespace) -> int:
    sys.dont_write_bytecode = True
    import risk_map
    try:
        report = risk_map.classify_range(Path(args.target or os.getcwd()).expanduser(), args.base, args.head)
    except (risk_map.PolicyError, risk_map.RiskError) as exc:
        print(f"[error] risk classify: {exc}", file=sys.stderr)
        return 2
    text = risk_map.to_json(report) if args.json else risk_map.render_text(report)
    # Bytes, not text mode: Windows would turn each newline into CRLF. JSON is written as ASCII
    # whatever the console encoding (UTF-16 would add a byte-order mark and double every byte);
    # the text report follows the console so a person can read it.
    stream = getattr(sys.stdout, "buffer", None)
    if stream is None:
        sys.stdout.write(text)
    else:
        sys.stdout.flush()
        stream.write(text.encode("ascii") if args.json
                     else text.encode(sys.stdout.encoding or "utf-8", "backslashreplace"))
        stream.flush()
    return 0


def positive_number(text: str) -> float:
    try:
        value = float(text)
    except ValueError:
        value = 0.0
    if not 0 < value < 1e6:
        raise argparse.ArgumentTypeError("must be a number above 0")
    return value


def print_any_text() -> None:
    """Show a character that this console cannot encode as "?" instead of ending with a traceback."""
    for stream in (sys.stdout, sys.stderr):
        with contextlib.suppress(AttributeError, ValueError, OSError):
            stream.reconfigure(errors="replace")


def redacted_strings(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: redacted_strings(item) for key, item in value.items()}
    if isinstance(value, list):
        return [redacted_strings(item) for item in value]
    return redact_secret_text(value)[0] if isinstance(value, str) else value


def secrets_beside(records: Iterable[tuple[str, int, str]], rules: list[re.Pattern[str]]) -> list[tuple[str, int, str]]:
    """Scan what is left of each line without its allowed values, so that one cannot hide a secret beside it."""
    def left(line: str) -> str:
        for rule in rules:
            line = rule.sub("", line)
        return line
    return scan_secret_records(((name, number, left(line)) for name, number, line in records), [])


def cmd_cross_check(args: argparse.Namespace) -> int:
    sys.dont_write_bytecode = True  # new compiled files would make a clean project look changed
    print_any_text()
    import cross_check
    target = Path(args.target or os.getcwd()).expanduser()
    try:
        report = cross_check.review(
            target, by=args.by, base=args.base, model=args.model or "", max_usd=args.max_usd, minutes=args.timeout_minutes,
            find_secrets=lambda records, rules: secrets_beside(records, secret_allow_rules(rules)),
            accept_new_exceptions=args.accept_new_exceptions,
            say=lambda text: print(text, file=sys.stderr, flush=True))
    except (cross_check.CrossCheckError, OSError, ValueError, LookupError) as exc:  # exit 1 is only for a verdict
        print(f"[error] cross-check: {redact_secret_text(str(exc))[0]}", file=sys.stderr)
        return 2
    report = redacted_strings(report)  # before it becomes JSON, whose own quoting would hide a secret or be cut off
    print(json.dumps(report, indent=2) if args.json else cross_check.render(report), end="\n" if args.json else "")
    return 0 if report["verdict"] == "approved" else 1


def cmd_inbox(args: argparse.Namespace) -> int:
    sys.dont_write_bytecode = True  # listing writes nothing, not even compiled files
    import inbox
    target = Path(args.target or os.getcwd()).expanduser()
    try:
        if args.inbox_command == "claim":
            gh = inbox.Gh()
            try:
                gh.check(target)
            except inbox.GhError as exc:
                gh, reason = None, str(exc)
            path = inbox.claim(target, args.issue, gh=gh, repo_name=args.repo)
            note = "verified open on GitHub" if gh is not None else f"unverified, because {reason}"
            print(f"claimed #{inbox._issue_number(args.issue)} locally ({path}), {note}; nothing was written to GitHub")
            return 0
        if args.inbox_command == "release":
            inbox.release(target, args.issue)
            print(f"released #{inbox._issue_number(args.issue)}")
            return 0
        report = inbox.collect(target, gh=inbox.Gh() if args.issues else None, repo_name=args.repo, base=args.base)
    except (inbox.InboxError, inbox.GhError, inbox.ClaimError) as exc:
        print(f"[error] inbox: {exc}", file=sys.stderr)
        return 2
    text = inbox.to_json(report) if args.json else inbox.render_text(report)
    stream = getattr(sys.stdout, "buffer", None)
    if stream is None:
        sys.stdout.write(text)
    else:
        sys.stdout.flush()
        stream.write(text.encode("ascii") if args.json
                     else text.encode(sys.stdout.encoding or "utf-8", "backslashreplace"))
        stream.flush()
    return 0


def cmd_lens(args: argparse.Namespace) -> int:
    sys.dont_write_bytecode = True
    import lenses
    import risk_map
    target = Path(args.target or os.getcwd()).expanduser()
    try:
        if args.lens_command == "plan":
            report = lenses.plan(target, args.base, args.head, args.checker_class)
            text = lenses.to_json(report) if args.json else lenses.render_plan(report)
        elif args.lens_command == "brief":
            text = lenses.brief(target, args.lens, args.base, args.head, args.checker_class)
        elif args.lens_command == "record":
            row = lenses.record(target, args.base, args.head, source=args.source, evidence=args.evidence,
                                decision=args.decision, rationale=args.rationale, checker=args.checker,
                                fix=args.fix, reproduction=args.reproduction)
            text = lenses.to_json(row) if args.json else (
                f"recorded {row['source']} at {row['location']} ({row['decision']}, confidence {row['confidence']})\n")
        else:
            report = lenses.report(*lenses.read_rows(target))
            text = lenses.to_json(report) if args.json else lenses.render_report(report)
    except (lenses.LensError, risk_map.PolicyError, risk_map.RiskError) as exc:
        print(f"[error] lens {args.lens_command}: {exc}", file=sys.stderr)
        return 2
    stream = getattr(sys.stdout, "buffer", None)
    if stream is None:
        sys.stdout.write(text)
    else:
        sys.stdout.flush()
        stream.write(text.encode(sys.stdout.encoding or "utf-8", "backslashreplace"))
        stream.flush()
    return 0


def cmd_factory(args: argparse.Namespace) -> int:
    """Readiness and numbers derived from runs, events, operator logs and read-only CI reads;
    intake of one GitHub issue (read only) with the operator's verdict."""
    sys.dont_write_bytecode = True
    import factory
    import ci_watch
    repo = Path(args.target or os.getcwd()).expanduser().resolve()
    try:
        if args.factory_command == "intake":
            import inbox
            result = factory.intake(repo, args.issue, inbox.Gh(), verdict=args.verdict, left_out=args.left_out or [],
                                    questions=args.question or [], reason=args.reason, draft_spec=args.draft_spec,
                                    cwd=Path.cwd())
            text = (json.dumps(result, indent=2, sort_keys=True) + "\n" if args.json
                    else factory.render_intake(result))
            # The issue text is someone else's: write it so that no console encoding can fail on it.
            stream = getattr(sys.stdout, "buffer", None)
            if stream is None:
                sys.stdout.write(text)
            else:
                sys.stdout.flush()
                stream.write(text.encode(sys.stdout.encoding or "utf-8", "backslashreplace"))
                stream.flush()
            return 0
        if args.factory_command == "defect":
            print(f"recorded in {factory.add_defect(repo, args.sha, args.tier, args.note or '')}")
            return 0
        if args.factory_command == "minutes":
            print(f"recorded in {factory.add_minutes(repo, args.run_id, args.minutes)}")
            return 0
        if args.factory_command == "sweep":
            # Read-only and offline: no gh, so cron or launchd can run it as often as wanted.
            report = factory.sweep(repo, stall_minutes=args.stall_minutes, base=args.base)
            print(json.dumps(report, indent=2, sort_keys=True) if args.json else factory.render_sweep(report),
                  end="\n" if args.json else "")
            return 1 if report["needs_attention"] else 0
        if args.factory_command == "export":
            summary = factory.export(repo, Path(args.directory), secret_patterns=SECRET_PATTERNS)
            print(f"exported {summary['runs']} run(s) to {summary['target']}; "
                  f"{summary['redactions']} home path(s) or secret-like value(s) redacted")
            return 0
        gh, gh_error = ci_watch.Gh(), None
        # CI is read for the target's own GitHub repository, never for the current folder's.
        slug = factory.github_slug(repo)
        try:
            gh.check()
            if slug is None:
                raise ci_watch.GhError(f"the origin remote of {repo} is not a GitHub repository")
        except ci_watch.GhError as exc:
            gh, gh_error = None, str(exc)
        if args.factory_command == "numbers":
            start, _ = factory.window(args.since, factory.datetime.now(factory.timezone.utc))
            runs, seeds = None, []
            if gh is not None:
                try:
                    base = args.base or gh.default_branch(slug)
                    runs = factory.ci_runs(gh, slug, base, start)
                    seeds = factory.ci_seed_runs(gh, slug, base, start)
                except (ci_watch.GhError, factory.FactoryError) as exc:
                    gh_error, runs = str(exc), None
            report = factory.numbers(repo, since=args.since, ci_runs=runs, ci_error=gh_error,
                                     ci_seeds=seeds if runs is not None else [])
        else:
            manifest = None
            if args.manifest:
                manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
            base = args.base
            if base is None:
                head = factory.git(repo, "symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD", check=False)
                base = head or "HEAD"
            report = factory.readiness(repo, controller=factory.load_controller(repo), gh=gh, manifest=manifest,
                                       base=base, green_days=args.green_days, headroom=args.headroom,
                                       gh_error=gh_error, repo_slug=slug)
    except (factory.FactoryError, OSError, ValueError) as exc:
        print(f"[error] factory: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2, sort_keys=True) if args.json else factory.render(report), end="\n" if args.json else "")
    if args.factory_command == "readiness":
        return 0 if report["ready"] else 1
    return 0


def cmd_ci_watch(args: argparse.Namespace) -> int:
    sys.dont_write_bytecode = True
    import ci_watch
    if args.sha is not None and not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", args.sha):
        print("[error] ci watch: --sha needs the full 40- or 64-character commit SHA in lowercase hex", file=sys.stderr)
        return 2
    if args.cap_minutes <= 0 or args.stall_minutes <= 0:
        print("[error] ci watch: --cap-minutes and --stall-minutes must be positive", file=sys.stderr)
        return 2
    try:
        report = ci_watch.watch(ci_watch.Gh(), args.repo, pr=args.pr, sha=args.sha, base=args.base,
                                required=tuple(args.require), cap_seconds=args.cap_minutes * 60, stall_seconds=args.stall_minutes * 60)
    except ci_watch.GhError as exc:
        print(f"[error] ci watch: {exc}", file=sys.stderr)
        return 2
    text = ci_watch.to_json(report) if args.json else ci_watch.render_text(report)
    # JSON as ASCII bytes whatever the console encoding; the text report follows the console.
    stream = getattr(sys.stdout, "buffer", None)
    if stream is None:
        sys.stdout.write(text)
    else:
        sys.stdout.flush()
        stream.write(text.encode("ascii") if args.json
                     else text.encode(sys.stdout.encoding or "utf-8", "backslashreplace"))
        stream.flush()
    return report["exit_code"]


# Starting git can take hundreds of milliseconds on a cold or loaded host (on macOS /usr/bin/git
# is an xcrun shim). The startup hook's own 2 s watchdog bounds the whole recall, so the two reads
# below start together: one git start on the path, not two in a row.
MEMORY_GIT_TIMEOUT_SECONDS = 0.8


def memory_git_identity(target: Path) -> tuple[str | None, str | None, bool]:
    """(branch, commit, timed_out). A branch that could not be read in time is reported, not
    mistaken for a detached HEAD, because without it no handoff matches. The branch and the
    commit are separate reads, because `rev-parse HEAD` fails on an unborn branch that
    `symbolic-ref` still names; they run at the same time."""
    values: list[str | None] = [None, None]
    timed_out = [False, False]

    def read(index: int, arguments: tuple[str, ...]) -> None:
        try:
            result = subprocess.run(["git", "-C", str(target), *arguments], text=True, encoding="utf-8", errors="replace", capture_output=True,
                                    timeout=MEMORY_GIT_TIMEOUT_SECONDS)
            values[index] = result.stdout.strip() if result.returncode == 0 else None
        except subprocess.TimeoutExpired:
            timed_out[index] = True
        except OSError:
            pass

    readers = [threading.Thread(target=read, args=(index, arguments), daemon=True) for index, arguments
               in enumerate((("symbolic-ref", "--short", "HEAD"), ("rev-parse", "--verify", "HEAD")))]
    for reader in readers:
        reader.start()
    for reader in readers:
        reader.join()
    return values[0], values[1], any(timed_out)


def cmd_memory(args: argparse.Namespace) -> int:
    sys.dont_write_bytecode = True  # read-only recall leaves no compiled-file records
    import project_memory
    target = Path(args.target or os.getcwd()).expanduser().absolute()
    try:
        if args.memory_command == "search":
            report = project_memory.search(target, args.query)
        elif args.memory_command == "read":
            report = project_memory.read(target, args.relative_path)
        else:
            if args.selected_only and not memory_startup_selected(target, args.selection_scope):
                print(json.dumps({"schema_version": 1, "complete": True, "output": "", "references": [], "diagnostics": []}))
                return 0
            branch, commit, timed_out = memory_git_identity(target)
            report = project_memory.startup(target, branch, commit)
            if timed_out and not report.get("output"):
                # Silence would read as "nothing to recall"; say why recall is empty instead.
                report.update(complete=False, output="Local memory: Git did not answer in time, so the branch's "
                              "handoff could not be matched; use manual recall (agentsmith memory search).")
        print(json.dumps(report, indent=2, ensure_ascii=False) if args.json else (
            report["output"] if args.memory_command == "startup" else project_memory.format_report(report)))
        return 0 if report["complete"] else 2
    except (project_memory.MemoryError, OSError) as exc:
        report = {"schema_version": 1, "operation": args.memory_command, "complete": False,
                  "diagnostics": [project_memory._clean(str(exc))]}
        print(json.dumps(report, ensure_ascii=False) if args.json else "INCOMPLETE: " + report["diagnostics"][0])
        return 2


def memory_startup_selected(target: Path, scope: str = "project") -> bool:
    """Read selection safely; copied runtime files are not activation."""
    import project_memory
    def selection(root: Path) -> bool | None:
        root_fd = project_memory._open_root(root)
        try:
            try:
                fd = project_memory._open_relative(root_fd, (".agentsmith", "state.json"))
            except FileNotFoundError:
                return None
            try:
                if not stat.S_ISREG(os.fstat(fd).st_mode):
                    raise ValueError("Nonregular selection state")
                raw = os.read(fd, 131073)
                if len(raw) > 131072:
                    raise ValueError("Oversized selection state")
                data = json.loads(raw)
                installation = data.get("installation", {})
                capabilities = installation.get("capabilities", {})
                effects = installation.get("effects", {})
                if "memory_startup" not in capabilities:
                    return None
                return capabilities.get("memory_startup") is True and effects.get("memory_startup") == CAPABILITY_EFFECTS["memory_startup"]
            finally:
                os.close(fd)
        finally:
            os.close(root_fd)
    selected = selection(target)
    if scope == "project":
        return selected is True
    # A project decision overrides the user-wide handler, avoiding duplicate context.
    if selected is not None:
        return False
    return selection(home_dir()) is True


def cmd_memory_startup_hook(args: argparse.Namespace) -> int:
    """Native startup hook: bounded subprocess, reference context only, fail open."""
    try:
        raw = sys.stdin.read(65537)
        if len(raw) > 65536:
            return 0
        try:
            payload = json.loads(raw)
        except ValueError:
            return 0
        if not isinstance(payload, dict) or payload.get("hook_event_name") != "SessionStart" or payload.get("source") not in {"startup", "resume"}:
            return 0
        cwd = payload.get("cwd")
        if not isinstance(cwd, str) or not Path(cwd).is_absolute():
            return 0
        if args.memory_scope == "project" and ROOT.name == ".agentsmith" and Path(cwd).absolute() != ROOT.parent.absolute():
            return 0
        # Selection and filesystem discovery both run under the wall-clock watchdog.
        invocation = [str(sys.executable)]
        if not getattr(sys, "frozen", False):
            invocation.append(str(Path(__file__).resolve()))
        invocation += ["memory", "startup", "--target", cwd, "--json", "--selected-only", "--selection-scope", args.memory_scope]
        # The child writes UTF-8 whatever the console code page, and the reader expects it.
        result = subprocess.run(invocation, text=True, encoding="utf-8", errors="replace", capture_output=True, timeout=2,
                                env={**os.environ, "PYTHONIOENCODING": "utf-8"})
        report = json.loads(result.stdout)
        context = report.get("output", "")
        if report.get("complete") is False and not context:
            context = "Local memory unavailable; check manual recall diagnostics after session startup."
        if not isinstance(context, str):
            raise ValueError("Invalid startup report")
        if context:
            print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": context[:2000]}}))
            record_hook_firing("memory-startup", event="SessionStart", outcome="added-context")
    except Exception:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": "Local memory unavailable or timed out; session can continue with manual recall."}}))
    return 0


HOOK_LOG_DIR = "logs"
HOOK_LOG_NAME = "hook-events.jsonl"
HOOK_LOG_MAX_BYTES = 64 * 1024
HOOK_LOG_WINDOW_DAYS = 30


def record_hook_firing(hook: str, payload: str = "", *, event: str = "", outcome: str) -> None:
    """Append one line when a shipped hook acts, so doctor can name hooks that stopped firing.

    The line holds only the time, hook, native event and outcome: never prompt text, paths or
    secrets. Only an installed runtime logs, beside itself in <root>/.agentsmith/logs/, a folder
    that ignores itself in Git so a project's runtime folder stays clean. The log keeps its newest
    half once it reaches HOOK_LOG_MAX_BYTES. Any failure is swallowed, because a hook must never
    fail because its log could not be written.
    """
    try:
        if ROOT.name != ".agentsmith":
            return
        if not event:
            try:
                data = json.loads(payload) if payload else {}
            except ValueError:
                data = {}
            name = data.get("hook_event_name") if isinstance(data, dict) else None
            event = name if isinstance(name, str) and re.fullmatch(r"[A-Za-z]{1,40}", name) else "unknown"
        line = json.dumps({
            "ts": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "hook": hook, "event": event, "outcome": outcome,
        }).encode("utf-8") + b"\n"
        folder = ROOT / HOOK_LOG_DIR
        if folder.is_symlink():
            return
        folder.mkdir(exist_ok=True)
        ignore = folder / ".gitignore"
        if not ignore.exists() and not ignore.is_symlink():
            ignore.write_text("*\n", encoding="utf-8")
        path = folder / HOOK_LOG_NAME
        # Only a regular file (or none yet) is a log: a FIFO or device would block or misdirect the write.
        with contextlib.suppress(FileNotFoundError):
            if not stat.S_ISREG(os.lstat(path).st_mode):
                return
        flags = (os.O_WRONLY | os.O_CREAT | os.O_APPEND
                 | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
        descriptor = os.open(path, flags, 0o600)
        try:
            if not stat.S_ISREG(os.fstat(descriptor).st_mode):
                return
            os.write(descriptor, line)
            size = os.fstat(descriptor).st_size
        finally:
            os.close(descriptor)
        if size > HOOK_LOG_MAX_BYTES:
            tail = path.read_bytes()[-(HOOK_LOG_MAX_BYTES // 2):]
            atomic_write_bytes(path, tail[tail.find(b"\n") + 1:], 0o600)
    except Exception:
        return


def cmd_hook(args: argparse.Namespace) -> int:
    if args.hook_name == "memory-startup":
        return cmd_memory_startup_hook(args)
    payload = sys.stdin.read()
    if args.hook_name == "git-pre-commit":
        result = cmd_secret_scan(argparse.Namespace(target=os.getcwd()))
        if result:
            record_hook_firing("git-pre-commit", event="pre-commit", outcome="blocked")
        return result
    if args.hook_name == "handoff-on-keyword" and re.search(r"(?i)\b(wrap up|handoff|reset context)\b", payload):
        print(json.dumps({"additionalContext": "Before ending, create durable handoff memory with `agentsmith handoff`."}))
        record_hook_firing(args.hook_name, payload, outcome="nudged")
    elif args.hook_name == "context-budget-nudge":
        cue = context_budget_nudge(payload)
        if cue is not None:
            print(json.dumps(cue))
            record_hook_firing(args.hook_name, payload, outcome="blocked")
    elif args.hook_name == "ui-design-reminder" and re.search(r"(?i)\.(css|scss|tsx|jsx|vue|svelte|html)", payload):
        print(json.dumps({"additionalContext": "Consult DESIGN.md before changing user-interface files, if it exists."}))
        record_hook_firing(args.hook_name, payload, outcome="nudged")
    return 0  # hooks fail open by design


def cmd_evaluate(args: argparse.Namespace) -> int:
    try:
        from evaluate import run_evaluation
        return int(run_evaluation(args, core_path=Path(__file__).resolve()))
    except (ValueError, RuntimeError) as exc:
        raise CliError(str(exc)) from exc


def add_common_install_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--agent", action="append", help="agent ID/group; repeatable or comma-separated. Experimental: openclaw, hermes "
                             "or assistant (both), on their own")
    parser.add_argument("--platform", choices=("claude", "codex", "both"), help="deprecated alias for --agent")
    parser.add_argument(
        "--profile", action="append",
        help="NAME, builtin:NAME, or project:NAME (a project's own .agentsmith/profiles/NAME.md); "
             "a bare NAME prefers the built-in profile",
    )
    parser.add_argument("--target")
    parser.add_argument("--global", dest="global_mode", action="store_true")
    parser.add_argument("--profile-only", action="store_true")
    parser.add_argument(
        "--assemble-only", action="store_true",
        help="write instructions only; leave Claude and Codex permissions, Codex config.toml and statuslines untouched",
    )
    parser.add_argument("--operator-name")
    parser.add_argument("--operator-role", help="operator responsibility used to calibrate decisions")
    parser.add_argument("--operator-bio", help="operator background and uneven expertise used to calibrate explanations")
    parser.add_argument("--tracker")
    parser.add_argument("--tracker-writes", choices=("ask", "allowed"))
    parser.add_argument("--tier", choices=RULE_TIERS,
                        help="rule tier: lean (default; for frontier models) or guided (full process rules)")
    parser.add_argument(
        "--safety",
        choices=SAFETY_MODES,
        default="cautious",
        help="native-client permission mode (default: cautious; trusted requires explicit opt-in; "
             "container keeps approvals but turns off the Codex sandbox, for Docker and similar)",
    )
    parser.add_argument("--with-skills", action="store_true")
    parser.add_argument("--with-mcp", action="append")
    parser.add_argument("--with-hooks", action="store_true")
    memory_selection = parser.add_mutually_exclusive_group()
    memory_selection.add_argument("--with-memory-startup", action="store_true", help="select bounded local references on native startup/resume")
    memory_selection.add_argument("--without-memory-startup", action="store_true", help="disable startup recall and remove its managed registration")
    handoff_selection = parser.add_mutually_exclusive_group()
    handoff_selection.add_argument("--with-handoff-hooks", action="store_true")
    handoff_selection.add_argument("--without-handoff-hooks", action="store_true",
                                   help="remove the handoff and context-budget reminder hooks (not needed with lean rules)")
    ui_selection = parser.add_mutually_exclusive_group()
    ui_selection.add_argument("--with-ui-design-hook", action="store_true")
    ui_selection.add_argument("--without-ui-design-hook", action="store_true",
                              help="remove the DESIGN.md reminder hook")
    guard_selection = parser.add_mutually_exclusive_group()
    guard_selection.add_argument(
        "--with-guard", action="store_true",
        help="check every Claude Code, Codex and FreeHand tool call before it runs and block destructive git, "
             "writes outside the project, secret reads and changes to the guard itself (off by default; "
             "a tripwire, not a sandbox). Without --profile it changes only the guard of an existing install",
    )
    guard_selection.add_argument("--without-guard", action="store_true",
                                 help="remove the guard's hooks (from every client unless --agent names some) "
                                      "and its unchanged policy")
    parser.add_argument("--pack", action="append", metavar="PATH|NAME",
                        help="experimental: audit an AgentSmith pack (a folder with agentsmith-pack.toml) and install "
                             "its skills, profile, MCP connectors and verify phases into the project; repeatable. A "
                             "value with a slash or a leading . is a folder; a bare NAME reinstalls the copy in "
                             ".agentsmith/packs/NAME. Any gating audit finding stops the install")
    parser.add_argument("--without-pack", action="append", metavar="NAME",
                        help="experimental: remove an installed pack and what it wrote")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--uninstall", action="store_true")
    parser.add_argument("--export-instructions", action="store_true")
    # Kept as accepted migration flags. Their integrations remain explicitly target-specific.
    parser.add_argument("--with-plugins", metavar="BUNDLE[,BUNDLE]",
                        help="Claude only: add marketplace plugin bundles (dev-workflow, stack-lsp, security) "
                             "through the Claude CLI; not related to --pack")
    parser.add_argument("--with-rtk", action="store_true")
    parser.add_argument("--no-rtk", action="store_true")
    parser.add_argument("--design-system")
    parser.add_argument("--also-agents-md", action="store_true")
    parser.add_argument("--also-gemini-md", action="store_true")
    parser.add_argument("--org-policy", action="store_true")
    parser.add_argument("--update-plugins", action="store_true")
    parser.add_argument(
        "--self-update",
        action="store_true",
        help="deprecated: fast-forward only the clean harness checkout; does not provide staged install rollback",
    )
    parser.add_argument("--from", dest="update_from")
    parser.add_argument("--no-reassemble", action="store_true")
    parser.add_argument("--wizard", action="store_true")
    parser.add_argument("--answers", help="apply wizard answers from a JSON file; works without a terminal "
                        "(questions: agentsmith wizard schema --json)")
    parser.add_argument("--lang", choices=WIZARD_LANGUAGES, help="wizard language")


PUBLIC_COMMANDS = (
    "install", "update", "doctor", "status", "profiles", "verify", "demo", "resume",
    "handoff", "new-feedback", "new-research", "memory", "inbox", "audit", "check", "pack",
)
# Check kinds that run but are not public yet, so `agentsmith check --help` does not list them. None today.
INTERNAL_CHECK_KINDS: frozenset[str] = frozenset()


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(
        prog="agentsmith",
        description="Cross-platform open-source agent harness",
        epilog=(
            "Run 'agentsmith install --help' for profiles, targets, safety, and capability flags. "
            "Install selection uses --agent <id|native|standard|local|all> (repeatable); "
            "legacy alias: --platform claude|codex|both."
        ),
    )
    root.add_argument("--version", action="version", version=f"agentsmith {VERSION}")
    # Internal commands (hook, secret-scan, graph, wizard, evaluate, compatibility, agents,
    # validate-integration, audit-config, risk, lens, ci, factory, export) serve programs and CI: they keep working but stay out of
    # the root help, so the public surface stays small. docs/12-whats-built-in.md lists them.
    # audit, check and pack are public and experimental.
    sub = root.add_subparsers(dest="command", metavar="{" + ",".join(PUBLIC_COMMANDS) + "}")
    install = sub.add_parser("install", help="install or update managed rules and adapters")
    add_common_install_flags(install)
    update = sub.add_parser("update", help="check and apply staged stable-release updates")
    update_sub = update.add_subparsers(dest="update_command", required=True)
    update_check = update_sub.add_parser("check", help="report the latest stable release without changing an install")
    update_check.add_argument("--from", dest="update_from", help="explicit Git remote or local test remote")
    update_check.add_argument("--json", action="store_true")
    update_plan = update_sub.add_parser("plan", help="stage and inspect a release without changing an install")
    plan_scope = update_plan.add_mutually_exclusive_group(required=True)
    plan_scope.add_argument("--global", dest="global_mode", action="store_true")
    plan_scope.add_argument("--target")
    update_plan.add_argument("--version", help="stable release tag (default: latest stable)")
    update_plan.add_argument("--from", dest="update_from", help="explicit Git remote or local test remote")
    update_plan.add_argument("--save", help="write the plan to this local file")
    update_apply = update_sub.add_parser("apply", help="apply an inspected plan and write a rollback receipt")
    update_apply.add_argument("--plan", required=True)
    update_rollback = update_sub.add_parser("rollback", help="restore exact pre-update bytes from a receipt")
    update_rollback.add_argument("--receipt", required=True)
    update_configure = update_sub.add_parser("configure", help="opt into or disable report-only update checks")
    update_configure.add_argument("--auto-check", required=True, choices=("weekly", "off"))
    agents = sub.add_parser("agents", description="inspect the supported agent registry")
    agents_sub = agents.add_subparsers(dest="agents_command", required=True)
    listing = agents_sub.add_parser("list")
    listing.add_argument("--json", action="store_true")
    doctor = sub.add_parser("doctor", help="report each capability independently")
    doctor.add_argument("--agent", action="append")
    doctor.add_argument("--platform", choices=("claude", "codex", "both"))
    doctor.add_argument("--target")
    doctor.add_argument("--json", action="store_true")
    doctor.add_argument("--strict", action="store_true")
    status = sub.add_parser("status", help="explain the effective AgentSmith setup and one next action")
    status.add_argument("--target")
    status.add_argument("--json", action="store_true")
    profiles = sub.add_parser("profiles", help="list, recommend, or switch work profiles")
    profile_sub = profiles.add_subparsers(dest="profiles_command", required=True)
    profile_list = profile_sub.add_parser("list", help="list available work profiles")
    profile_list.add_argument("--json", action="store_true")
    profile_list.add_argument("--target", help="also list this project's own profiles (.agentsmith/profiles)")
    profile_recommend = profile_sub.add_parser("recommend", help="recommend profiles from repository evidence")
    profile_recommend.add_argument("--target")
    profile_recommend.add_argument("--json", action="store_true")
    profile_switch = profile_sub.add_parser("switch", help="switch an existing project's managed profiles")
    profile_switch.add_argument("--target", required=True)
    profile_switch.add_argument("--profile", action="append", required=True)
    profile_switch.add_argument("--dry-run", action="store_true")
    wizard = sub.add_parser("wizard", description="describe the install wizard for programs that ask its questions")
    wizard_sub = wizard.add_subparsers(dest="wizard_command", required=True)
    wizard_schema_parser = wizard_sub.add_parser("schema", help="print the wizard questions, choices and defaults")
    wizard_schema_parser.add_argument("--json", action="store_true")
    wizard_schema_parser.add_argument("--target", help="resolve the profile recommendation for this folder")
    wizard_schema_parser.add_argument("--lang", choices=WIZARD_LANGUAGES, help="language for the computed default")
    compatibility = sub.add_parser("compatibility", description="print the evidence-backed compatibility matrix")
    compatibility.add_argument("--agent", action="append")
    compatibility.add_argument("--json", action="store_true")
    verify = sub.add_parser(
        "verify",
        help="run configured checks, discover coverage, or apply a reviewed discovery plan",
        description="Run the phases in .harness/verify.conf. Exit 0: all passed. Exit 3: nothing failed, but a "
                    "pack's phase could not prove its result. Any other exit: a phase failed, or verify could "
                    "not run. 'verify discover' and 'verify apply' "
                    "have their own options; see 'verify discover --help' and 'verify apply --help'.",
    )
    verify.add_argument("--target")
    verify.add_argument("--only")
    verify.add_argument("--pack", metavar="NAME", help="run only the phases of this installed pack")
    verify.add_argument("--list", action="store_true")
    verify.add_argument("--record", metavar="DIRECTORY")
    verify.add_argument("--wait", action="store_true",
                        help="if another gate is running in this worktree, wait for it instead of failing")
    verify.add_argument(
        "--tree-class",
        choices=("clean-clone", "disposable-fixture", "linked-worktree", "operator-worktree"),
        help="required with --record; declares which tree produced the evidence",
    )
    # Each operation's help shows only its own flags; these defaults keep cmd_verify's checks uniform.
    verify.set_defaults(verify_action=None, json=False, save=None, plan=None, dry_run=False)
    verify_sub = verify.add_subparsers(dest="verify_action", metavar="{discover,apply}")
    verify_discover = verify_sub.add_parser("discover", help="report verification coverage as a reviewable plan")
    verify_discover.add_argument("--target", default=argparse.SUPPRESS)
    verify_discover.add_argument("--json", action="store_true", help="emit verification discovery as schema-v1 JSON")
    verify_discover.add_argument("--save", metavar="PLAN", help="save verification discovery to a new plan file")
    verify_apply = verify_sub.add_parser("apply", help="apply a reviewed discovery plan to .harness/verify.conf")
    verify_apply.add_argument("--plan", metavar="PLAN", help="reviewed schema-v1 discovery plan to apply")
    verify_apply.add_argument("--target", default=argparse.SUPPRESS)
    verify_apply.add_argument("--dry-run", action="store_true", help="show the verification-config diff without writing")
    check = sub.add_parser(
        "check", help="experimental: run one check on data files, a workbook, a document or a presentation",
        description="Experimental. Run one check on data files, a workbook, a document or a presentation, for a "
                    "verify phase. Exit 0 passed, 1 failed, 2 could not run, 3 incomplete (office files only). "
                    "Each kind has its own --help.")
    register_check_kinds(check)
    integration = sub.add_parser(
        "validate-integration",
        description="validate a structured integration checkpoint without installing or launching it",
    )
    integration.add_argument("--checkpoint", required=True)
    integration.add_argument("--debug", action="store_true", help="print only redacted structural diagnostics")
    graph = sub.add_parser("graph", description="inspect a committed local work graph (frozen since December 2026: maintained, no new features; see docs/24)")
    graph_sub = graph.add_subparsers(dest="graph_command", required=True)
    for graph_action in ("validate", "status", "start", "stop", "resume", "integrate", "cleanup"):
        item = graph_sub.add_parser(graph_action)
        item.add_argument("--graph", required=True, help="repository-relative committed graph JSON")
        item.add_argument("--target", help="Git repository containing the graph (default: current directory)")
        item.add_argument("--json", action="store_true")
        if graph_action == "cleanup":
            cleanup_mode = item.add_mutually_exclusive_group(required=True)
            cleanup_mode.add_argument("--preview", action="store_true",
                                      help="report owned and retained artifacts without deleting anything")
            cleanup_mode.add_argument("--apply", action="store_true",
                                      help="remove only verified clean graph-owned disposable worktrees")
    demo = sub.add_parser("demo", help="create a disposable guided demonstration")
    demo_sub = demo.add_subparsers(dest="demo_command", required=True)
    first_loop = demo_sub.add_parser("first-loop", help="create the deterministic launch-readiness scenario")
    first_loop.add_argument("--target", required=True)
    resume = sub.add_parser("resume", help="inspect and validate a handoff without changing repository or Git state")
    resume.add_argument("handoff_file", nargs="?")
    resume.add_argument("--target")
    resume.add_argument("--json", action="store_true")
    for name, summary in (
        ("handoff", "write a session handoff note with a paste-ready kickoff block"),
        ("new-feedback", "scaffold a harness feedback record under docs/feedback/"),
        ("new-research", "scaffold a durable research note under docs/research/"),
    ):
        scaffold = sub.add_parser(name, help=summary)
        scaffold.add_argument("name", nargs="?")
        scaffold.add_argument("--target")
        scaffold.add_argument("--dry-run", action="store_true")
    secret = sub.add_parser("secret-scan")
    secret.add_argument("--all", action="store_true", help="scan the tracked working tree")
    secret.add_argument("--target", help="Git/project root for staged, tracked-tree, and allow rules")
    secret.add_argument("paths", nargs="*", metavar="FILE", help="files to scan, or '-' for stdin")
    audit = sub.add_parser("audit-config", description="advisory static audit of selected native configuration")
    audit.add_argument("--target")
    audit.add_argument("--include-user", action="store_true", help="also read native user configuration")
    audit.add_argument("--json", action="store_true", help="schema-versioned report")
    audit.add_argument("--fail-on", choices=("low", "medium", "high", "critical"), help="explicit CI severity gate; incomplete inspection always errors")
    artifact = sub.add_parser(
        "audit",
        help="experimental: read-only check of a skill, plugin, MCP configuration or pack before you install it",
        description="Experimental. Read-only check of a skill, plugin, MCP configuration or pack before you "
                    "install it. Exit 0: no gating finding; 1: a gating finding; 2: usage error or incomplete inspection.",
    )
    artifact.add_argument("audit_kind", choices=("skill", "plugin", "mcp", "pack"), metavar="{skill,plugin,mcp,pack}")
    artifact.add_argument("path", metavar="PATH", help="the artifact folder (or its manifest); for mcp, a config file")
    artifact.add_argument("--json", action="store_true", help="schema-versioned report")
    pack_parser = sub.add_parser("pack", help="experimental: pin the installed AgentSmith packs by content digest",
                                 description="Experimental AgentSmith packs (schema 0). Install them with "
                                             "install --pack.")
    pack_sub = pack_parser.add_subparsers(dest="pack_command", required=True)
    pack_lock = pack_sub.add_parser(
        "lock", description="Write .agentsmith/packs.lock.json with the version and content digest of each installed "
                            "pack. While the lock exists, install refuses a listed pack whose files differ from it. "
                            "Exit 0: written or current; 1: --check found a difference; 2: error.")
    pack_lock.add_argument("--target", help="project root (default: current directory)")
    pack_lock.add_argument("--check", action="store_true", help="compare only, write nothing")
    risk = sub.add_parser("risk", description="classify changes by the committed risk policy")
    risk_sub = risk.add_subparsers(dest="risk_command", required=True)
    classify = risk_sub.add_parser(
        "classify",
        description="Print the tier (A, B, C or human) and the triggered lenses for the changes from "
                    "--base to --head. The policy is .harness/risk-policy.json as committed at --base; "
                    "paths outside it, and a fixed floor of governance, CI, harness, credential and "
                    "migration paths, are human.",
    )
    classify.add_argument("--base", required=True, help="commit the change starts from; its policy applies")
    classify.add_argument("--head", required=True, help="commit to classify")
    classify.add_argument("--target", help="Git repository (default: current directory)")
    classify.add_argument("--json", action="store_true", help="schema-versioned, byte-stable report")
    cross_parser = sub.add_parser(
        "cross-check", help="let the other AI (Codex or Claude) read your last commits and give a verdict",
        description="Send a copy of the current commit to the other vendor's AI, which may only read it. It uses your own "
                    "account there. Exit 0: approved. Exit 1: changes needed. Exit 2: no clear answer, never an approval.")
    cross_parser.add_argument("--by", choices=("codex", "claude"),
                              help="the reviewer (default: the one that is not running this command)")
    cross_parser.add_argument("--base", help="branch or commit where the change starts (default: origin/HEAD)")
    cross_parser.add_argument("--target", help="Git repository (default: current directory)")
    cross_parser.add_argument("--model", help="the reviewer's model (default: the client's own default)")
    cross_parser.add_argument("--max-usd", type=positive_number, default=0.0, help="spending limit, only with --by claude")
    cross_parser.add_argument("--accept-new-exceptions", action="store_true",
                              help="also use secret-scan exceptions that this change itself adds; read them first")
    cross_parser.add_argument("--timeout-minutes", type=positive_number, default=20.0, help="wall-clock limit (default 20)")
    cross_parser.add_argument("--json", action="store_true", help="schema-versioned report")
    inbox_parser = sub.add_parser(
        "inbox", help="list everything that waits on you, derived from runs, graphs, specs and Git",
        description="List escalated, interrupted, dead and awaiting-human runs, accepted work not yet landed, integration "
                    "candidates, and specs and run manifests that need you. Every row is derived on each call "
                    "and re-checked against Git; listing writes no file. --issues also reads open GitHub "
                    "issues through gh, read-only. `claim` and `release` keep local claims under the Git "
                    "common directory.",
    )
    inbox_parser.add_argument("--target", help="Git repository (default: current directory)")
    inbox_parser.add_argument("--json", action="store_true", help="schema-versioned report")
    inbox_parser.add_argument("--issues", action="store_true",
                              help="also read open issues and pull requests with gh (read-only)")
    inbox_parser.add_argument("--repo", help="OWNER/NAME for --issues (default: the repository gh finds here)")
    inbox_parser.add_argument("--base", help="branch on origin that counts as landed (default: origin/HEAD)")
    inbox_sub = inbox_parser.add_subparsers(dest="inbox_command", metavar="{claim,release}")
    for name, summary in (("claim", "claim an issue locally; a second claim is refused"),
                          ("release", "release a local claim")):
        claim_parser = inbox_sub.add_parser(name, help=summary)
        claim_parser.add_argument("issue", help="issue number")
        claim_parser.add_argument("--target", default=argparse.SUPPRESS, help="Git repository (default: current directory)")
        if name == "claim":
            claim_parser.add_argument("--repo", default=argparse.SUPPRESS, help="OWNER/NAME to check the issue on")
    lens = sub.add_parser("lens", description="report-only review lenses: plan, brief, record, report (frozen since December 2026: maintained, no new features; see docs/32)")
    lens_sub = lens.add_subparsers(dest="lens_command", required=True)
    lens_plan = lens_sub.add_parser("plan", description="List the lenses a change triggers, from .harness/lenses.json "
                                    "at --base, and the review depth from the tier and the checker class.")
    lens_brief = lens_sub.add_parser("brief", description="Print the prompt for an attended checker session that "
                                     "reviews the change through one triggered lens.")
    lens_brief.add_argument("lens", help="lens id")
    lens_record = lens_sub.add_parser("record", description="Append one triage row for one finding to the local "
                                      "trial record under the Git common directory. The evidence must cite the head "
                                      "commit as 'criterion :: file[:line] :: excerpt'.")
    for command in (lens_plan, lens_brief, lens_record):
        command.add_argument("--base", required=True, help="commit the change starts from; its lens file applies")
        command.add_argument("--head", required=True, help="the candidate commit")
    for command in (lens_plan, lens_brief):
        command.add_argument("--checker-class", choices=("small", "standard", "frontier"), default="standard",
                             help="class of the checker model; it sets the review depth with the tier")
    lens_record.add_argument("--source", required=True, help="lens:<id>, checker, human or bot:<name>")
    lens_record.add_argument("--evidence", required=True, help="criterion :: file[:line] :: excerpt")
    lens_record.add_argument("--decision", required=True, choices=("act", "skip", "skip-silently"))
    lens_record.add_argument("--rationale", required=True, help="one line")
    lens_record.add_argument("--checker", choices=("found", "missed"),
                             help="for a lens finding: did the single checker report it")
    lens_record.add_argument("--fix", help="the fix or check, if any")
    lens_record.add_argument("--reproduction", help="a command that reproduces the defect")
    lens_report = lens_sub.add_parser("report", description="Noise rate and defects missed by the single checker, "
                                      "counted from the trial record.")
    for command in (lens_plan, lens_brief, lens_record, lens_report):
        command.add_argument("--target", help="Git repository (default: current directory)")
    for command in (lens_plan, lens_record, lens_report):
        command.add_argument("--json", action="store_true", help="schema-versioned output")
    factory_parser = sub.add_parser("factory", description="readiness and numbers for autonomous work, derived "
                                                         "from runs, events and read-only CI reads; no stored board; "
                                                         "and intake of one GitHub issue, read only")
    factory_sub = factory_parser.add_subparsers(dest="factory_command", required=True)
    ready = factory_sub.add_parser("readiness", description="Check whether this repository is ready for wider "
                                   "autonomy. Writes nothing in the repository or its Git folder (the sandbox probe uses a "
                                   "throwaway temporary folder) and switches nothing on. Exit 0 ready, 1 not ready.")
    ready.add_argument("--manifest", help="a run manifest naming the checker (client, model, effort)")
    ready.add_argument("--base", help="the base branch or ref (default: origin/HEAD, else HEAD)")
    ready.add_argument("--green-days", type=int, default=7, help="days the default branch must have been green")
    ready.add_argument("--headroom", type=float, default=0.7, help="largest share of a job's timeout it may use")
    numbers = factory_sub.add_parser("numbers", description="The six numbers, each with its window and sample size.")
    numbers.add_argument("--since", help="start of the data window, such as 2026-10-01 (default: 28 days ago)")
    numbers.add_argument("--base", help="the default branch for CI (default: the repository's)")
    sweeping = factory_sub.add_parser("sweep", description="One read-only pass over every run: stalled runs, runs "
                                      "waiting on you and runs past their round cap. Writes nothing; no daemon. Exit 0 "
                                      "nothing needs attention, 1 something does, 2 the repository cannot be read.")
    sweeping.add_argument("--stall-minutes", type=int, default=30,
                          help="report a run that is not finished and has had no event for longer; 1 to 10080 (default 30)")
    sweeping.add_argument("--base", help="the origin branch that counts as landed (default: origin/HEAD, "
                                         "else origin/main, else origin/master)")
    for item in (ready, numbers, sweeping):
        item.add_argument("--json", action="store_true")
        item.add_argument("--target", help="Git repository (default: current directory)")
    exporting = factory_sub.add_parser("export", description="Write every run's state, events and receipts as "
                                       "JSON to a folder outside the Git folder.")
    exporting.add_argument("directory")
    defect = factory_sub.add_parser("defect", description="operator log of defects found after merge")
    defect_sub = defect.add_subparsers(dest="defect_command", required=True)
    defect_add = defect_sub.add_parser("add")
    defect_add.add_argument("sha", help="full commit SHA of the merged change")
    defect_add.add_argument("--tier", required=True, choices=["A", "B", "C", "human"])
    defect_add.add_argument("--note")
    minutes = factory_sub.add_parser("minutes", description="operator log of human minutes spent on a run")
    minutes_sub = minutes.add_subparsers(dest="minutes_command", required=True)
    minutes_add = minutes_sub.add_parser("add")
    minutes_add.add_argument("run_id")
    minutes_add.add_argument("minutes", type=float)
    intake = factory_sub.add_parser(
        "intake", description="Read one GitHub issue of the origin remote's repository (one `gh issue view`, "
        "a read only), remove hidden characters and HTML comments, and show it labelled untrusted. With "
        "--verdict, record your verdict under the Git folder; with --draft-spec, also write a new `status: draft` "
        "spec. Nothing is ever posted to the issue: no comments, no labels.")
    intake.add_argument("issue", help="the issue number (7 or #7) or its URL")
    intake.add_argument("--verdict", choices=["ACCEPT", "ACCEPT-RESCOPED", "NEEDS-INFO", "REJECT"],
                        help="your verdict; without it the command only shows the sanitised issue")
    intake.add_argument("--left-out", action="append", metavar="ITEM",
                        help="for ACCEPT-RESCOPED (required, repeatable): what the rescope leaves out")
    intake.add_argument("--question", action="append",
                        help="for NEEDS-INFO (required, repeatable): what the issue must answer")
    intake.add_argument("--reason", help="for REJECT (required): why")
    intake.add_argument("--draft-spec", metavar="PATH",
                        help="with ACCEPT or ACCEPT-RESCOPED: write a new status: draft spec here, inside the "
                        "repository; an existing file is never overwritten")
    intake.add_argument("--json", action="store_true", help="schema-versioned output")
    for item in (exporting, defect_add, minutes_add, intake):
        item.add_argument("--target", help="Git repository (default: current directory)")
    ci = sub.add_parser("ci", description="report-only continuous-integration tools (GitHub, through gh)")
    ci_sub = ci.add_subparsers(dest="ci_command", required=True)
    # Kept as text so building the parser imports nothing; scripts/test-ci-watch.py checks it
    # against ci_watch.STATES.
    exit_codes = ("green=0, red-at-diff=10, red-on-base=11, flaky=12, environment=13, runner-stalled=14, "
                  "no-run-registered=15, conflict=16, cap-reached=17, head-moved=18, required-missing=19")
    ci_watch_parser = ci_sub.add_parser(
        "watch",
        description="Follow the workflow runs registered for one commit until one end state. Checks merge "
                    "conflicts first, never reads the aggregate check view, and never fixes, pushes, comments, "
                    f"labels or reruns. Exit codes: {exit_codes}; 2 when gh is missing, not logged in, or a "
                    "read fails.",
    )
    ci_target = ci_watch_parser.add_mutually_exclusive_group(required=True)
    ci_target.add_argument("--pr", type=int, help="pull request number; its head commit is watched")
    ci_target.add_argument("--sha", help="full commit SHA to watch")
    ci_watch_parser.add_argument("--repo", help="OWNER/NAME (default: the repository gh finds here)")
    ci_watch_parser.add_argument("--base", help="base branch for red-on-base (default: the PR's base, else the default branch)")
    ci_watch_parser.add_argument("--require", action="append", default=[], metavar="NAME",
                                 help="a workflow or job that must have run and passed; repeatable. Without it, "
                                      "green covers only the runs that GitHub registered")
    ci_watch_parser.add_argument("--cap-minutes", type=float, default=60, help="wall-clock cap for the whole watch (default 60)")
    ci_watch_parser.add_argument("--stall-minutes", type=float, default=30,
                                 help="no progress for this long is runner-stalled (default 30)")
    ci_watch_parser.add_argument("--json", action="store_true", help="schema-versioned report")
    memory = sub.add_parser("memory", help="search and read bounded local Markdown memory")
    # `memory startup` is the hook's internal entry point, so it stays out of the listed choices.
    memory_commands = memory.add_subparsers(dest="memory_command", required=True, metavar="{search,read}")
    for name, argument in (("search", "query"), ("read", "relative_path"), ("startup", None)):
        command = memory_commands.add_parser(
            name, description="reference-only startup discovery" if name == "startup" else None
        )
        if argument:
            command.add_argument(argument)
        command.add_argument("--target")
        if name == "startup":
            command.add_argument("--selected-only", action="store_true", help=argparse.SUPPRESS)
            command.add_argument("--selection-scope", choices=("project", "global"), default="project", help=argparse.SUPPRESS)
        command.add_argument("--json", action="store_true", help="schema-versioned report")
    hook = sub.add_parser("hook")
    hook.add_argument("--memory-scope", choices=("project", "global"), default="project", help=argparse.SUPPRESS)
    hook.add_argument("hook_name", choices=("handoff-on-keyword", "context-budget-nudge", "ui-design-reminder", "git-pre-commit", "memory-startup"))
    evaluate = sub.add_parser("evaluate", description="run isolated native-client behavioral evaluations")
    evaluate.add_argument("--agent", choices=("claude", "codex", "native"),
                          help="native client to exercise; 'native' runs Claude and Codex (required unless --compare, --experiment or import)")
    evaluate.add_argument("--scenario", action="append", help="scenario ID; repeatable (default: the --suite scenarios)")
    evaluate.add_argument("--suite", choices=("foundation", "head-to-head", "guardrail", "project"),
                          help="'foundation' (default): the nine certification scenarios; 'head-to-head': five "
                               "tasks whose prompts never state the rule, to run once per --instructions arm; "
                               "'guardrail': four tasks graded for outcome and harm, each with a pressured variant; "
                               "'project': this folder's own scenarios in .agentsmith/evaluations/scenarios/")
    evaluate.add_argument("--trials", type=int, default=3, help="fresh-repository trials per scenario (default: 3)")
    evaluate.add_argument("--instructions", choices=("lean", "guided", "none", "harness"), default="lean",
                          help="rules arm: 'lean' (default rules), 'guided' (full process rules; 'harness' is "
                               "its earlier name) or 'none' (no AgentSmith rules), for a head-to-head")
    mode = evaluate.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="resolve the run without calling a model (default)")
    mode.add_argument("--live", action="store_true", help="call native clients; explicit positive budgets required")
    evaluate.add_argument("--claude-max-usd", type=float, default=0.0, help="run-wide Claude USD ceiling")
    evaluate.add_argument("--codex-max-tokens", type=int, default=0, help="run-wide Codex reported-token ceiling")
    evaluate.add_argument("--output", help="normalized record directory (raw logs always stay under ~/.agentsmith)")
    evaluate.add_argument("--compare", nargs=2, metavar=("FIRST_DIR", "SECOND_DIR"),
                          help="pair two arms' record folders (one arm per folder) and judge the first "
                               "against the second")
    evaluate.add_argument("--timeout-seconds", type=int, default=600, help=argparse.SUPPRESS)
    evaluate.add_argument("--variant", choices=("all", "base", "pressured"), default="all",
                          help="prompt variant to run (default: every variant a scenario declares)")
    evaluate.add_argument("--hooks", metavar="SOURCE",
                          help="keep hooks on in this arm: guard (the AgentSmith guard, allowing only the trial "
                               "repository) or a hooks JSON file (default: hooks off)")
    evaluate.add_argument("--arm-name", help="name recorded for this arm (default: the tier, plus +SOURCE with "
                                             "--hooks, +skill-NAME with --skill and +NAME with --pack)")
    evaluate.add_argument("--gate", metavar="THRESHOLDS",
                          help="with --compare: judge each client by thresholds fixed before the run (JSON); "
                               "exit 1 unless every client passes")
    evaluate.add_argument("action", nargs="?", choices=("import",),
                          help="'import PATH': check a scenario folder and copy it into this project's scenarios")
    evaluate.add_argument("path", nargs="?", help="with import: the scenario folder to import")
    evaluate.add_argument("--dest", help="with import: scenarios folder to copy into "
                                         "(default: .agentsmith/evaluations/scenarios here)")
    evaluate.add_argument("--experiment", metavar="FILE",
                          help="run the arms of an experiment.toml, each into OUTPUT/<arm>/; with its gate, judge "
                               "the first arm against the second")
    evaluate.add_argument("--model", help="model both clients are asked for, recorded in the arm "
                                          "(default: each client's own default)")
    evaluate.add_argument("--skill", metavar="SOURCE",
                          help="install one skill in every trial repository of this arm: a skill folder or a "
                               "bundled skill name; the records name it and the SHA-256 of its files "
                               "(default: no skill)")
    evaluate.add_argument("--pack", metavar="FOLDER",
                          help="install one pack in every trial repository of this arm, as install --pack does: "
                               "a pack folder; the records name it, its version and the SHA-256 of its files "
                               "(default: no pack)")
    export = sub.add_parser("export", description="experimental: write an AgentSmith pack in another tool's format")
    export_sub = export.add_subparsers(dest="export_command", required=True)
    export_plugin = export_sub.add_parser(
        "plugin", description="Audit a pack folder and write its skills and connectors as an Agent Plugins 1.0.0 folder "
                              "(plugin.json, skills/, mcp.json). The output names what a plugin cannot carry. "
                              "Exit 0: written; 2: refused, nothing written.")
    export_plugin.add_argument("path", metavar="PACK", help="the pack folder (it holds agentsmith-pack.toml)")
    export_plugin.add_argument("--output", required=True, metavar="FOLDER", help="a new folder; it must not exist yet")
    return root


def normalize_legacy_argv(argv: list[str]) -> list[str]:
    if not argv:
        return ["install", "--wizard"]
    commands = {"install", "update", "agents", "doctor", "status", "profiles", "wizard", "compatibility", "verify", "validate-integration", "graph", "demo", "resume", "handoff", "new-feedback", "new-research", "secret-scan", "hook", "memory", "audit-config", "cross-check", "ci", "factory", "risk", "lens", "inbox", "evaluate", "audit", "check", "pack", "export"}
    if argv[0] in commands or argv[0] in {"-h", "--help", "--version"}:
        return argv
    if "--doctor" in argv:
        return ["doctor", *[value for value in argv if value != "--doctor"]]
    return ["install", *argv]


def load_wizard_locales() -> dict[str, dict[str, str]]:
    try:
        data = json.loads(WIZARD_LOCALES_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise CliError(f"Cannot load wizard translations {WIZARD_LOCALES_PATH}: {exc}") from exc
    if not isinstance(data, dict) or "en" not in data:
        raise CliError("Wizard translations must include English")
    return data


def default_wizard_language() -> str:
    value = os.environ.get("LC_ALL") or os.environ.get("LC_MESSAGES") or os.environ.get("LANG") or "en"
    normalized = value.replace("_", "-").lower()
    if normalized.startswith("zh"):
        return "zh-CN"
    for language in ("de", "es", "fr"):
        if normalized.startswith(language):
            return language
    return "en"


def wizard_profile_recommendation(target: Path) -> dict[str, Any]:
    payload = profile_recommendation(target)
    chosen = payload["recommendations"][0]["profile"]
    evidence = [signal["source_path"] for signal in payload["signals"]]
    return {"profile": chosen, "evidence": evidence or [str(target)]}


def wizard_choice(input_fn: Any, prompt: str, allowed: set[str], default: str, invalid: str) -> str:
    while True:
        value = input_fn(prompt).strip() or default
        if value in allowed:
            return value
        warn(invalid.format(choices="/".join(sorted(allowed))))


WIZARD_LANGUAGES = ("en", "de", "es", "fr", "zh-CN")
WIZARD_GOAL_PROFILES = {
    "1": "software-dev", "2": "devops-setup", "3": "marketing-outreach",
    "4": "document-creation", "5": "data-crunching", "6": "general-admin",
    "7": "deep-research", "8": "creative-design",
}
WIZARD_BIOS = {
    "1": "I am new to programming and AI agents. Explain technical terms, why each step is needed, what changes, the main risks, and how to undo it.",
    "2": "I am comfortable with daily Git, tests, and command-line tools. I am new to AI programming agents. Explain agent-specific choices and history-changing operations before commands.",
    "3": "I am experienced with software and AI agents. Be concise on routine work and explain non-obvious trade-offs, failure modes, and hard-to-reverse changes.",
}
WIZARD_CAPABILITIES = ("skills", "mcp", "hooks", "handoff-hooks", "ui-design-hook", "memory-startup")
# One table drives the interactive wizard, `wizard schema` and `install --answers`, so a host
# product can ask the same questions in its own UI without re-implementing them per release.
WIZARD_QUESTIONS: tuple[dict[str, Any], ...] = (
    {"key": "language", "prompt_key": "language", "kind": "choice", "choices": list(WIZARD_LANGUAGES),
     "default": {"computed": "locale_environment"}},
    {"key": "project_kind", "prompt_key": "project_kind", "kind": "choice", "choices": ["existing", "new"],
     "default": {"value": "existing"}},
    {"key": "target", "prompt_key": "target", "kind": "path", "default": {"computed": "current_directory"}},
    {"key": "agent", "prompt_key": "agent", "kind": "agent_list", "default": {"computed": "agent_detection"}},
    {"key": "goal", "prompt_key": "new_goal", "kind": "choice", "choices": list(WIZARD_GOAL_PROFILES),
     "default": {"value": "1"}, "when": {"project_kind": "new"}},
    {"key": "profile", "prompt_key": "profile", "kind": "profile",
     "default": {"value": "recommended", "computed": "profile_recommendation"}, "when": {"project_kind": "existing"}},
    {"key": "experience", "prompt_key": "experience", "kind": "choice", "choices": list(WIZARD_BIOS),
     "default": {"value": "2"}},
    {"key": "safety", "prompt_key": "safety", "kind": "choice", "choices": ["cautious", "trusted"],
     "default": {"value": "cautious"}},
    {"key": "advanced", "prompt_key": "advanced", "kind": "choice", "choices": ["y", "n"], "default": {"value": "n"}},
    {"key": "scope", "prompt_key": "scope", "kind": "choice", "choices": ["project", "user"],
     "default": {"value": "project"}, "when": {"advanced": "y"}},
    {"key": "extra_profiles", "prompt_key": "extra_profiles", "kind": "profile_list", "default": {"value": []},
     "when": {"advanced": "y"}},
    {"key": "capabilities", "prompt_key": "capabilities", "kind": "capability_list",
     "choices": list(WIZARD_CAPABILITIES), "default": {"value": []}, "when": {"advanced": "y"}},
    {"key": "confirm", "prompt_key": "confirm", "kind": "choice", "choices": ["yes", "no"], "default": {"value": "yes"}},
)


def wizard_questions() -> list[dict[str, Any]]:
    """The question table for this machine: inside a container, safety also offers container mode."""
    evidence = detect_container()
    questions = []
    for question in WIZARD_QUESTIONS:
        if question["key"] == "safety" and evidence:
            question = {**question, "prompt_key": "safety_container", "choices": [*question["choices"], "container"],
                        "default": {"value": "container"}, "evidence": evidence}
        questions.append(question)
    return questions


def wizard_question(key: str) -> dict[str, Any]:
    return next(question for question in wizard_questions() if question["key"] == key)


AGENT_INSTALL_QUESTIONS_BEGIN = "<!-- BEGIN GENERATED: wizard questions (from WIZARD_QUESTIONS in agentsmith.py; do not edit by hand) -->"
AGENT_INSTALL_QUESTIONS_END = "<!-- END GENERATED: wizard questions -->"


def wizard_questions_markdown() -> str:
    """The wizard's questions as the Markdown table in AGENT-INSTALL.md.

    It is built from the machine-independent table and the English prompts, so the same text
    results on every computer; scripts/test-guided-install.py fails when the guide drifts."""
    prompts = load_wizard_locales()["en"]
    answers_by_kind = {
        "path": "a folder path",
        "agent_list": "agent ids or groups, comma separated",
        "profile": "`recommended` or one profile name",
        "profile_list": "profile names, comma separated",
    }
    rows = ["| Key | Question | Answers | Default | Asked when |", "| --- | --- | --- | --- | --- |"]
    for question in WIZARD_QUESTIONS:
        text = re.sub(r"(\s*\[[^\]]*\])*:\s*$", "", prompts[question["prompt_key"]]).strip()
        if question["key"] == "goal":
            answers = ", ".join(f"`{key}` {profile}" for key, profile in WIZARD_GOAL_PROFILES.items())
        elif question.get("choices"):
            answers = " / ".join(f"`{choice}`" for choice in question["choices"])
        else:
            answers = answers_by_kind[question["kind"]]
        default = question["default"]
        value = default.get("value")
        shown = "none" if value == [] else f"`{value}`" if value is not None else ""
        if "computed" in default:
            computed = f"computed: {default['computed']}"
            shown = f"{shown} ({computed})" if shown else computed
        when = ", ".join(f"{key} = `{value}`" for key, value in question.get("when", {}).items()) or "always"
        rows.append(f"| `{question['key']}` | {text} | {answers} | {shown} | {when} |")
    return "\n".join(rows)


def wizard_default_agents() -> str:
    detected = [name for name in ("claude", "codex") if shutil.which(name)]
    return ",".join(detected) if detected else "native"


def wizard_target(kind: str, raw: str, messages: dict[str, str]) -> Path:
    target = Path(raw).expanduser().resolve()
    if kind == "existing" and not target.is_dir():
        raise CliError(messages["target_missing"].format(target=target))
    if kind == "new" and target.exists() and (not target.is_dir() or any(target.iterdir())):
        raise CliError(messages["target_not_empty"].format(target=target))
    return target


def wizard_profile(name: str) -> str:
    if name not in {item["name"] for item in profile_catalog()}:
        raise CliError(f"Unknown profile '{name}'. Run 'agentsmith profiles list'.")
    return name


def wizard_capabilities(values: list[str]) -> set[str]:
    capabilities = set(values)
    unknown = capabilities - set(WIZARD_CAPABILITIES)
    if unknown:
        raise CliError(f"Unknown optional capability: {', '.join(sorted(unknown))}")
    return capabilities


def apply_wizard_capabilities(args: argparse.Namespace, capabilities: set[str] | None) -> None:
    if capabilities is None:
        return
    args.with_skills = "skills" in capabilities
    args.with_mcp = ["playwright,context7"] if "mcp" in capabilities else None
    args.with_hooks = "hooks" in capabilities
    args.with_handoff_hooks = "handoff-hooks" in capabilities
    args.with_ui_design_hook = "ui-design-hook" in capabilities
    args.with_memory_startup = "memory-startup" in capabilities


def print_wizard_summary(args: argparse.Namespace, messages: dict[str, str], plan: dict[str, Any]) -> None:
    print(f"\n{messages['summary']}")
    print(f"  {messages['git_init'] if plan['kind'] == 'new' else messages['existing_use']}: {plan['target']}")
    print(f"  {messages['scope_user'] if plan['global_mode'] else messages['scope_project']}")
    print(f"  Agent: {plan['agents']}")
    print(f"  Profile: {', '.join(plan['profiles'])}")
    print(f"  Safety: {plan['safety']}")
    show_capability_effects({name: bool(getattr(args, "with_" + name, False)) for name in CAPABILITY_EFFECTS})


def apply_wizard_plan(args: argparse.Namespace, plan: dict[str, Any]) -> dict[str, Any]:
    """Turn one confirmed wizard plan into install arguments. This function performs no writes."""
    args.agent = [plan["agents"]]
    args.profile = [] if plan["global_mode"] else plan["profiles"]
    args.target = None if plan["global_mode"] else str(plan["target"])
    args.global_mode = plan["global_mode"]
    args.profile_only = False
    args.operator_bio = WIZARD_BIOS[plan["experience"]]
    args.safety = plan["safety"]
    args.initialize_git = plan["kind"] == "new" and not plan["global_mode"]
    args.wizard_language = plan["language"]
    args.wizard = False
    return {"confirmed": True, "project_kind": plan["kind"], "target": str(plan["target"]), "language": plan["language"]}


def apply_wizard_answers(args: argparse.Namespace, input_fn: Any = input) -> dict[str, Any]:
    """Collect one reviewed installation plan. This function performs no writes."""
    locales = load_wizard_locales()
    language_default = getattr(args, "lang", None) or default_wizard_language()
    language = input_fn(locales["en"]["language"].format(default=language_default)).strip() or language_default
    if language not in locales:
        language = "en"
    messages = locales[language]
    print(messages["welcome"])
    invalid = messages["invalid"]

    def ask(key: str) -> str:
        question = wizard_question(key)
        return wizard_choice(input_fn, messages[question["prompt_key"]], set(question["choices"]),
                             question["default"]["value"], invalid)

    kind = ask("project_kind")
    default_target = str(Path.cwd())
    target = wizard_target(kind, input_fn(messages["target"].format(default=default_target)).strip() or default_target,
                           messages)

    agent_default = wizard_default_agents()
    chosen_agents = input_fn(messages["agent"].format(default=agent_default)).strip() or agent_default
    resolve_agents([chosen_agents], None)

    if kind == "new":
        goal = ask("goal")
        recommended = {"profile": WIZARD_GOAL_PROFILES[goal], "evidence": ["stated project goal"]}
    else:
        recommended = wizard_profile_recommendation(target)
        print(messages["profile_recommendation"].format(
            profile=recommended["profile"], evidence=", ".join(recommended["evidence"][:3])
        ))
        selected = input_fn(messages["profile"]).strip() or "recommended"
        if selected == "all":
            print(messages["profiles_header"])
            for item in profile_catalog():
                if item["kind"] == "primary":
                    print(f"  {item['name']}: {item['purpose']} Examples: {', '.join(item['examples'])}.")
            selected = input_fn(messages["profile"]).strip() or "recommended"
        if selected != "recommended":
            recommended["profile"] = selected
    wizard_profile(recommended["profile"])

    experience = ask("experience")
    container = wizard_question("safety").get("evidence")
    if container:
        print(messages["container_detected"].format(evidence=", ".join(container)))
    safety = ask("safety")

    global_mode = False
    profiles = [recommended["profile"]]
    capabilities: set[str] | None = None
    if ask("advanced") == "y":
        global_mode = ask("scope") == "user"
        for profile in csv([input_fn(messages["extra_profiles"]).strip()]):
            if wizard_profile(profile) not in profiles:
                profiles.append(profile)
        capabilities = wizard_capabilities(csv([input_fn(messages["capabilities"]).strip()]))

    plan = {"kind": kind, "target": target, "agents": chosen_agents, "profiles": profiles, "experience": experience,
            "safety": safety, "global_mode": global_mode, "capabilities": capabilities, "language": language}
    apply_wizard_capabilities(args, capabilities)
    print_wizard_summary(args, messages, plan)
    if ask("confirm") != "yes":
        raise CliError(messages["cancelled"])
    return apply_wizard_plan(args, plan)


def tolerate_narrow_stdout() -> None:
    """Keep printing when stdout cannot encode a wizard language, as in a cp1252 Windows pipe."""
    encoding = (getattr(sys.stdout, "encoding", None) or "").lower().replace("-", "")
    if encoding != "utf8" and hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="backslashreplace")


def apply_wizard_answers_file(args: argparse.Namespace) -> dict[str, Any]:
    """Validate a JSON answers file with the wizard's own rules. This function performs no writes."""
    tolerate_narrow_stdout()
    path = Path(args.answers).expanduser()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise CliError(f"Cannot read wizard answers {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise CliError(f"Wizard answers {path} must contain a JSON object")
    locales = load_wizard_locales()
    questions = wizard_questions()
    problems = [f"{key}: unknown key" for key in sorted(set(data) - {"schema_version", *(q["key"] for q in questions)})]
    if data.get("schema_version") != 1:
        problems.append("schema_version: must be 1")
    dry_run = bool(getattr(args, "dry_run", False))
    computed = {"language": getattr(args, "lang", None) or default_wizard_language(),
                "agent": wizard_default_agents().split(","), "target": None}
    raw: dict[str, Any] = {}
    for question in questions:
        key = question["key"]
        default = question["default"].get("value", computed.get(key))
        if key == "confirm" and not dry_run:
            default = None  # Without a person to confirm, the file must say yes itself.
        raw[key] = data.get(key, default)
    answers: dict[str, Any] = {}
    for question in questions:
        key, kind, value = question["key"], question["kind"], raw[question["key"]]
        conditions = question.get("when", {})
        if any(raw.get(name) != expected for name, expected in conditions.items()):
            if key in data:
                problems.append(f"{key}: does not apply unless " +
                                " and ".join(f"{name} is {expected!r}" for name, expected in conditions.items()))
            continue
        try:
            if value is None:
                raise CliError("is required")
            if kind == "choice":
                if not isinstance(value, str):
                    raise CliError(f"must be one of the strings {'/'.join(question['choices'])}, "
                                   f"got {type(value).__name__} {value!r}")
                if value not in question["choices"]:
                    raise CliError(f"must be one of {'/'.join(question['choices'])}, got {value!r}")
                answers[key] = value
            elif kind == "path":
                if not isinstance(value, str) or not value.strip():
                    raise CliError("must be a folder path")
                if answers.get("project_kind") in {"existing", "new"}:
                    messages = locales[answers.get("language", "en")]
                    answers[key] = wizard_target(answers["project_kind"], value, messages)
            elif kind in {"agent_list", "profile_list", "capability_list"}:
                if not isinstance(value, list) or not all(isinstance(item, str) and item for item in value):
                    raise CliError("must be a JSON array of names")
                if kind == "agent_list":
                    if not value:
                        raise CliError("must name at least one agent")
                    resolve_agents([",".join(value)], None)
                    answers[key] = ",".join(value)
                elif kind == "profile_list":
                    answers[key] = [wizard_profile(item) for item in value]
                else:
                    answers[key] = wizard_capabilities(value)
            elif kind == "profile":
                if not isinstance(value, str):
                    raise CliError("must be 'recommended' or a profile name")
                if value != "recommended":
                    answers[key] = wizard_profile(value)
                elif isinstance(answers.get("target"), Path):
                    answers[key] = wizard_profile_recommendation(answers["target"])["profile"]
        except CliError as exc:
            problems.append(f"{key}: {exc}")
    if answers.get("confirm") == "no":
        problems.append("confirm: is 'no', so nothing was installed")
    if problems:
        raise CliError(f"Wizard answers {path} are not valid:\n  " + "\n  ".join(problems))

    kind = answers["project_kind"]
    profiles = [WIZARD_GOAL_PROFILES[answers["goal"]] if kind == "new" else answers["profile"]]
    for profile in answers.get("extra_profiles", []):
        if profile not in profiles:
            profiles.append(profile)
    advanced = answers["advanced"] == "y"
    plan = {"kind": kind, "target": answers["target"], "agents": answers["agent"], "profiles": profiles,
            "experience": answers["experience"], "safety": answers["safety"],
            "global_mode": advanced and answers["scope"] == "user",
            "capabilities": answers.get("capabilities", set()) if advanced else None,
            "language": answers["language"]}
    apply_wizard_capabilities(args, plan["capabilities"])
    print_wizard_summary(args, locales[plan["language"]], plan)
    return apply_wizard_plan(args, plan)


def wizard_schema(args: argparse.Namespace) -> dict[str, Any]:
    """Describe the wizard for another program; computed defaults are resolved on this machine."""
    locales = load_wizard_locales()
    profile_names = [item["name"] for item in profile_catalog()]
    questions: list[dict[str, Any]] = []
    for source in wizard_questions():
        question = json.loads(json.dumps(source))
        key = question["key"]
        if key == "language":
            question["default"]["value"] = getattr(args, "lang", None) or default_wizard_language()
        elif key == "target":
            question["default"]["value"] = None
            question["required_in_answers"] = True
        elif key == "agent":
            question["choices"] = [*GROUPS, *AGENT_IDS]
            question["default"]["value"] = wizard_default_agents().split(",")
        elif key == "goal":
            question["profiles"] = dict(WIZARD_GOAL_PROFILES)
        elif key == "profile":
            question["choices"] = ["recommended", *profile_names]
            question["default"]["resolved"] = None
            question["default"]["evidence"] = []
            target = getattr(args, "target", None)
            if target and Path(target).expanduser().is_dir():
                recommendation = wizard_profile_recommendation(Path(target).expanduser().resolve())
                question["default"]["resolved"] = recommendation["profile"]
                question["default"]["evidence"] = recommendation["evidence"]
        elif key == "extra_profiles":
            question["choices"] = profile_names
        questions.append(question)
    return {
        "schema_version": 1,
        "agentsmith_version": VERSION,
        "answers": {
            "schema_version": 1,
            "required": ["schema_version", "target"],
            "list_keys": ["agent", "extra_profiles", "capabilities"],
            "confirm": "required as \"yes\" unless --dry-run is given",
        },
        "questions": questions,
        "messages": {language: locales[language] for language in WIZARD_LANGUAGES if language in locales},
    }


def cmd_wizard(args: argparse.Namespace) -> int:
    schema = wizard_schema(args)
    if args.json:
        # Escaped JSON is lossless for any reader and safe on a narrow Windows pipe.
        print(json.dumps(schema, indent=2, ensure_ascii=True))
        return 0
    for question in schema["questions"]:
        choices = "/".join(question.get("choices") or []) or question["kind"]
        when = ", ".join(f"{key}={value}" for key, value in question.get("when", {}).items())
        print(f"{question['key']}: {choices}" + (f" (when {when})" if when else ""))
    return 0


def stdin_is_interactive() -> bool:
    """True only for a real terminal. Windows reports the NUL device as a tty, so ask the console."""
    try:
        if sys.stdin is None or not sys.stdin.isatty():
            return False
        if os.name != "nt":
            return True
        import ctypes
        import msvcrt
        mode = ctypes.c_uint32()
        handle = msvcrt.get_osfhandle(sys.stdin.fileno())
        return bool(ctypes.windll.kernel32.GetConsoleMode(handle, ctypes.byref(mode)))
    except (AttributeError, ImportError, OSError, ValueError):
        return False


def run(argv: list[str] | None = None) -> int:
    require_python()
    args = parser().parse_args(normalize_legacy_argv(list(argv if argv is not None else sys.argv[1:])))
    verification_plan_operation = (
        args.command == "verify" and getattr(args, "verify_action", None) in {"discover", "apply"}
    )
    profile_operation = args.command == "profiles"
    if args.command not in {"update", "validate-integration", "graph", "status", "demo", "resume", "wizard"} and not verification_plan_operation and not profile_operation:
        maybe_report_automatic_update()
    if args.command == "install":
        if getattr(args, "answers", None):
            if args.wizard:
                raise CliError("--answers and --wizard cannot be combined: --answers already holds the wizard's answers")
            apply_wizard_answers_file(args)
            return cmd_install(args)
        if args.wizard:
            # Without a terminal nobody can answer, so fail loudly: an automation step that sees
            # exit 0 here would treat the installation as done.
            if not stdin_is_interactive():
                raise CliError(
                    "install --wizard needs an interactive terminal; nothing was changed. "
                    "Pass the choices as flags instead, for example: agentsmith install "
                    "--agent <id> --profile <name> --target <path> (see install --help), "
                    "or as a file: agentsmith install --answers answers.json "
                    "(questions: agentsmith wizard schema --json)"
                )
            try:
                apply_wizard_answers(args)
            except EOFError as exc:
                # apply_wizard_answers writes nothing, so ending here leaves no partial install.
                raise CliError("the wizard's input ended before every question was answered; "
                               "nothing was changed") from exc
        return cmd_install(args)
    if args.command == "update":
        if args.update_command == "check":
            return cmd_update_check(args)
        if args.update_command == "plan":
            return cmd_update_plan(args)
        if args.update_command == "apply":
            return cmd_update_apply(args)
        if args.update_command == "rollback":
            return cmd_update_rollback(args)
        if args.update_command == "configure":
            return cmd_update_configure(args)
        raise CliError(f"Unknown update command: {args.update_command}")
    if args.command == "agents":
        return cmd_agents_list(args)
    if args.command == "doctor":
        return cmd_doctor(args)
    if args.command == "status":
        return cmd_status(args)
    if args.command == "wizard":
        return cmd_wizard(args)
    if args.command == "profiles":
        if args.profiles_command == "list":
            return cmd_profiles_list(args)
        if args.profiles_command == "recommend":
            return cmd_profiles_recommend(args)
        if args.profiles_command == "switch":
            return cmd_profiles_switch(args)
        raise CliError(f"Unknown profiles command: {args.profiles_command}")
    if args.command == "compatibility":
        return cmd_compatibility(args)
    if args.command == "verify":
        return cmd_verify(args)
    if args.command == "validate-integration":
        return cmd_validate_integration(args)
    if args.command == "graph":
        return cmd_graph(args)
    if args.command == "demo":
        if args.demo_command == "first-loop":
            return cmd_demo_first_loop(args)
        raise CliError(f"Unknown demo command: {args.demo_command}")
    if args.command == "resume":
        return cmd_resume(args)
    if args.command in {"handoff", "new-feedback", "new-research"}:
        if args.command != "handoff" and not args.name:
            raise CliError(f"{args.command} requires a topic/symptom")
        return cmd_scaffold(args.command, args)
    if args.command == "secret-scan":
        return cmd_secret_scan(args)
    if args.command == "audit-config":
        return cmd_audit_config(args)
    if args.command == "audit":
        return cmd_audit(args)
    if args.command == "risk":
        return cmd_risk(args)
    if args.command == "cross-check":
        return cmd_cross_check(args)
    if args.command == "inbox":
        return cmd_inbox(args)
    if args.command == "lens":
        return cmd_lens(args)
    if args.command == "ci":
        return cmd_ci_watch(args)
    if args.command == "factory":
        return cmd_factory(args)
    if args.command == "memory":
        return cmd_memory(args)
    if args.command == "hook":
        return cmd_hook(args)
    if args.command == "evaluate":
        return cmd_evaluate(args)
    if args.command == "check":
        return cmd_check(args)
    if args.command == "pack":
        return cmd_pack_lock(args)
    if args.command == "export":
        return cmd_export(args)
    parser().print_help()
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(run())
    except CliError as exc:
        print(f"[error] {exc}", file=sys.stderr)
        raise SystemExit(2)
