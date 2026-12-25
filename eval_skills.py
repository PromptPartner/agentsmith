#!/usr/bin/env python3
"""The skill arm of an evaluation: one skill installed in each trial repository.

An arm with a skill differs from the same arm without it only by that skill's files. The files are
copied before the fixture commit, as `install --with-skills` lays them out: `.agents/skills/<name>/`
for every client, plus `.claude/skills/<name>/` for Claude. The record names the skill and a
SHA-256 of its file names and bytes, so a result can be traced to the exact skill text.
"""

from __future__ import annotations

import dataclasses
import hashlib
import os
from pathlib import Path
import re
import shutil
from typing import Any


SKILL_NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
MAX_NAME = 64
MAX_FILES = 200
MAX_FILE_BYTES = 1024 * 1024
MAX_TOTAL_BYTES = 8 * 1024 * 1024
# An installed runtime keeps the bundled skills in bundled/, a checkout at its top.
_HERE = Path(__file__).resolve().parent
BUNDLED_SKILLS = (_HERE / "bundled" if (_HERE / "bundled").is_dir() else _HERE) / "skills"


@dataclasses.dataclass(frozen=True)
class SkillArm:
    name: str
    sha256: str
    files: int
    path: Path


# Git reads these names as a nested repository or as ignore rules, so the fixture commit would
# no longer hold the files the hash covers.
GIT_NAMES = {".git", ".gitignore"}


def skill_files(folder: Path) -> list[Path]:
    """Every file in a skill folder, refusing links (a link could pull in anything), `.git` and
    `.gitignore` entries, and anything over the size caps. The file cap stops the walk."""
    if folder.is_symlink() or not folder.is_dir():
        raise ValueError(f"{folder}: not a skill folder")
    files: list[Path] = []
    total = 0
    for current, directories, names in os.walk(folder, followlinks=False):
        for name in [*directories, *names]:
            if (Path(current) / name).is_symlink():
                raise ValueError(f"{Path(current) / name}: links are not allowed in a skill folder")
            if name in GIT_NAMES:
                raise ValueError(f"{Path(current) / name}: {name} is not allowed in a skill folder")
        for name in names:
            if len(files) >= MAX_FILES:
                raise ValueError(f"{folder}: more than {MAX_FILES} files")
            entry = Path(current) / name
            if not entry.is_file():
                raise ValueError(f"{entry}: only regular files are allowed in a skill folder")
            size = entry.stat().st_size
            if size > MAX_FILE_BYTES:
                raise ValueError(f"{entry}: larger than {MAX_FILE_BYTES} bytes")
            total += size
            files.append(entry)
    if total > MAX_TOTAL_BYTES:
        raise ValueError(f"{folder}: more than {MAX_TOTAL_BYTES} bytes in all")
    return sorted(files, key=lambda path: path.relative_to(folder).as_posix())


def skill_digest(folder: Path) -> str:
    """SHA-256 over `<relative POSIX path>\\0<file SHA-256>\\n` per file, sorted by path. File names
    and bytes count; timestamps, file modes and empty folders do not."""
    digest = hashlib.sha256()
    for path in skill_files(folder):
        relative = path.relative_to(folder).as_posix()
        digest.update(relative.encode("utf-8") + b"\0" + hashlib.sha256(path.read_bytes()).hexdigest().encode() + b"\n")
    return digest.hexdigest()


def frontmatter(text: str) -> dict[str, str]:
    """The `key: value` lines between a leading `---` line and the next one; quotes are dropped."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        raise ValueError("SKILL.md must start with a --- frontmatter block")
    fields: dict[str, str] = {}
    for line in lines[1:]:
        if line.strip() == "---":
            return fields
        key, colon, value = line.partition(":")
        if colon and key.strip() and not line[:1].isspace():
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
                value = value[1:-1]
            fields[key.strip()] = value
    raise ValueError("SKILL.md frontmatter has no closing --- line")


def load_skill(source: str, base: Path | None = None, *, bundled: Path = BUNDLED_SKILLS) -> SkillArm:
    """A skill folder, or the name of a bundled skill in `bundled`. Without `base` a relative
    path is read from the working folder; with `base` (an experiment file's folder) it is read
    from there only. A folder that exists wins over a bundled name."""
    path = Path(source).expanduser()
    if not path.is_absolute():
        path = (base if base is not None else Path.cwd()) / path
    if not path.exists() and not path.is_symlink():
        if not SKILL_NAME.fullmatch(source):
            raise ValueError(f"{path}: not a skill folder")
        if not (bundled / source).is_dir():
            reason = "" if bundled.is_dir() else (
                "; this runtime has no bundled skills folder, so pass the path of a skill folder")
            raise ValueError(f"no bundled skill named {source}{reason}")
        path = bundled / source
    path = path.resolve() if not path.is_symlink() else path
    files = skill_files(path)
    name = path.name
    if len(name) > MAX_NAME or not SKILL_NAME.fullmatch(name):
        raise ValueError(f"{path}: a skill folder name must be lower-case letters, digits and single "
                         f"hyphens, at most {MAX_NAME} characters")
    manifest = path / "SKILL.md"
    if manifest.is_symlink() or not manifest.is_file():
        raise ValueError(f"{path}: a skill folder needs a SKILL.md file at its top")
    # Codex loads a skill only when its SKILL.md names it and describes it.
    try:
        fields = frontmatter(manifest.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise ValueError(f"{manifest}: {exc}") from exc
    if fields.get("name") != name:
        raise ValueError(f"{manifest}: the frontmatter name must be the folder name, {name}")
    if not fields.get("description"):
        raise ValueError(f"{manifest}: the frontmatter needs a description")
    return SkillArm(name=name, sha256=skill_digest(path), files=len(files), path=path)


def skill_targets(repo: Path, client: str, name: str) -> list[Path]:
    targets = [repo / ".agents" / "skills" / name]
    if client == "claude":
        targets.append(repo / ".claude" / "skills" / name)
    return targets


def install_skill(repo: Path, client: str, skill: SkillArm) -> list[Path]:
    """Copy the skill into the trial repository for this client and return the folders written."""
    targets = skill_targets(repo, client, skill.name)
    for target in targets:
        if target.exists() or target.is_symlink():
            raise ValueError(f"the trial repository already holds {target.relative_to(repo).as_posix()}")
    for target in targets:
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(skill.path, target, symlinks=True)
        if skill_digest(target) != skill.sha256:
            raise ValueError(f"the skill {skill.name} changed while it was copied into the trial")
    return targets


def skill_note(skill: SkillArm | None) -> dict[str, Any] | None:
    """What a record says about the arm's skill: no path, which may name the operator's home."""
    if skill is None:
        return None
    return {"name": skill.name, "sha256": skill.sha256, "files": skill.files}
