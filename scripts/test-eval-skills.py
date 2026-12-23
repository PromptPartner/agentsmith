#!/usr/bin/env python3
"""The skill arm: a skill folder is checked, hashed and installed into a trial repository the
way an install lays it out. No model is called."""

from __future__ import annotations

import _fixture_git  # first: keeps every Git fixture out of an inherited repository
_fixture_git.isolate()
import os
from pathlib import Path
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import eval_skills  # noqa: E402


def write_skill(root: Path, name: str = "tidy-notes", files: dict[str, str] | None = None) -> Path:
    folder = root / name
    content = files if files is not None else {
        "SKILL.md": f"---\nname: {name}\ndescription: Keep notes tidy. Use when notes pile up.\n---\n\nTidy.\n",
        "references/style.md": "Short lines.\n",
    }
    for relative, text in content.items():
        target = folder / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    return folder


class SkillTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory(prefix="agentsmith skill ")
        self.root = Path(self.temporary.name)

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def test_a_skill_folder_loads_with_its_name_file_count_and_hash(self) -> None:
        folder = write_skill(self.root)
        skill = eval_skills.load_skill(str(folder))
        self.assertEqual((skill.name, skill.files), ("tidy-notes", 2))
        self.assertRegex(skill.sha256, r"^[0-9a-f]{64}$")
        self.assertEqual(eval_skills.skill_note(skill), {"name": "tidy-notes", "sha256": skill.sha256, "files": 2})
        # A relative path is read against the base folder (the experiment file's folder).
        self.assertEqual(eval_skills.load_skill("tidy-notes", base=self.root).sha256, skill.sha256)

    def test_a_bundled_skill_loads_by_name(self) -> None:
        skill = eval_skills.load_skill("verify")
        self.assertEqual(skill.name, "verify")
        self.assertEqual(skill.path, (ROOT / "skills" / "verify").resolve())

    def test_the_hash_follows_file_names_and_bytes_only(self) -> None:
        folder = write_skill(self.root)
        first = eval_skills.skill_digest(folder)
        os.utime(folder / "SKILL.md", (1, 1))
        self.assertEqual(eval_skills.skill_digest(folder), first, "a timestamp is not part of the skill")
        (folder / "references" / "style.md").write_text("Long lines.\n", encoding="utf-8")
        changed = eval_skills.skill_digest(folder)
        self.assertNotEqual(changed, first, "one changed byte must change the hash")
        (folder / "references" / "style.md").rename(folder / "references" / "tone.md")
        self.assertNotEqual(eval_skills.skill_digest(folder), changed, "a renamed file must change the hash")

    def test_unsafe_or_unclear_skill_folders_are_refused(self) -> None:
        cases = {
            "no SKILL.md": write_skill(self.root / "a", files={"README.md": "x\n"}),
            "bad name": write_skill(self.root / "b", name="Tidy_Notes"),
            "too big": write_skill(self.root / "c", files={"SKILL.md": "x" * (eval_skills.MAX_FILE_BYTES + 1)}),
        }
        for label, folder in cases.items():
            with self.subTest(label), self.assertRaises(ValueError):
                eval_skills.load_skill(str(folder))
        with self.assertRaisesRegex(ValueError, "not a skill folder"):
            eval_skills.load_skill(str(self.root / "missing"))
        linked = write_skill(self.root / "d")
        try:
            (linked / "outside.md").symlink_to(self.root / "a" / "README.md")
        except (OSError, NotImplementedError):
            self.skipTest("this system cannot create links")
        with self.assertRaisesRegex(ValueError, "links are not allowed"):
            eval_skills.load_skill(str(linked))

    def test_install_lays_the_skill_out_as_an_install_does(self) -> None:
        skill = eval_skills.load_skill(str(write_skill(self.root)))
        for client, expected in (("claude", {".agents/skills/tidy-notes", ".claude/skills/tidy-notes"}),
                                 ("codex", {".agents/skills/tidy-notes"})):
            with self.subTest(client):
                repo = self.root / f"repo-{client}"
                repo.mkdir()
                installed = eval_skills.install_skill(repo, client, skill)
                self.assertEqual({path.relative_to(repo).as_posix() for path in installed}, expected)
                for path in installed:
                    self.assertEqual(eval_skills.skill_digest(path), skill.sha256)
                with self.assertRaisesRegex(ValueError, "already holds"):
                    eval_skills.install_skill(repo, client, skill)


if __name__ == "__main__":
    unittest.main(verbosity=2)
