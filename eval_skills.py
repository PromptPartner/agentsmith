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
BUNDLED_SKILLS = Path(__file__).resolve().parent / "skills"


@dataclasses.dataclass(frozen=True)
class SkillArm:
    name: str
    sha256: str
    files: int
    path: Path


def skill_files(folder: Path) -> list[Path]:
    """Every file in a skill folder, refusing links (a link could pull in anything) and anything
    over the size caps."""
    if folder.is_symlink() or not folder.is_dir():
        raise ValueError(f"{folder}: not a skill folder")
    files: list[Path] = []
    total = 0
    for current, directories, names in os.walk(folder, followlinks=False):
        for name in [*directories, *names]:
            if (Path(current) / name).is_symlink():
                raise ValueError(f"{Path(current) / name}: links are not allowed in a skill folder")
        for name in names:
            entry = Path(current) / name
            if not entry.is_file():
                raise ValueError(f"{entry}: only regular files are allowed in a skill folder")
            size = entry.stat().st_size
            if size > MAX_FILE_BYTES:
                raise ValueError(f"{entry}: larger than {MAX_FILE_BYTES} bytes")
            total += size
            files.append(entry)
    if len(files) > MAX_FILES:
        raise ValueError(f"{folder}: more than {MAX_FILES} files")
    if total > MAX_TOTAL_BYTES:
        raise ValueError(f"{folder}: more than {MAX_TOTAL_BYTES} bytes in all")
    return sorted(files, key=lambda path: path.relative_to(folder).as_posix())


def skill_digest(folder: Path) -> str:
    """SHA-256 over `<relative POSIX path>\\0<file SHA-256>\\n` per file, sorted by path. File names
    and bytes count; timestamps and modes do not."""
    digest = hashlib.sha256()
    for path in skill_files(folder):
        relative = path.relative_to(folder).as_posix()
        digest.update(relative.encode("utf-8") + b"\0" + hashlib.sha256(path.read_bytes()).hexdigest().encode() + b"\n")
    return digest.hexdigest()


def load_skill(source: str, base: Path | None = None) -> SkillArm:
    """A skill folder (relative paths are read against `base`), or the name of a bundled skill.
    A folder that exists wins over a bundled name."""
    path = Path(source).expanduser()
    if not path.is_absolute() and base is not None:
        path = base / path
    if not path.exists() and SKILL_NAME.fullmatch(source) and (BUNDLED_SKILLS / source).is_dir():
        path = BUNDLED_SKILLS / source
    path = path.resolve() if not path.is_symlink() else path
    files = skill_files(path)
    name = path.name
    if len(name) > MAX_NAME or not SKILL_NAME.fullmatch(name):
        raise ValueError(f"{path}: a skill folder name must be lower-case letters, digits and single "
                         f"hyphens, at most {MAX_NAME} characters")
    manifest = path / "SKILL.md"
    if manifest.is_symlink() or not manifest.is_file():
        raise ValueError(f"{path}: a skill folder needs a SKILL.md file at its top")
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
