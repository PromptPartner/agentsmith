#!/usr/bin/env python3
"""templates/refuse-on-host.sh: a dangerous test does not start on a protected machine, and every doubt is a refusal."""

from __future__ import annotations

import _fixture_git  # first: keeps every Git fixture out of an inherited repository
_fixture_git.isolate()
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "templates" / "refuse-on-host.sh"
GUIDE = ROOT / "docs" / "40-several-agents-one-machine.md"


@unittest.skipIf(os.name == "nt", "the template is a POSIX shell script")
class RefuseOnHostTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory(prefix="agentsmith refuse ")
        self.root = Path(self.temporary.name)
        for folder in ("scripts", ".harness", "bin"):
            (self.root / folder).mkdir()
        shutil.copy(SCRIPT, self.root / "scripts" / "refuse-on-host.sh")

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def run_on(self, host: str, protected: str | None, *arguments: str) -> tuple[bool, subprocess.CompletedProcess[str]]:
        """Whether a dangerous command behind the script ran on a machine with this name."""
        uname = self.root / "bin" / "uname"
        uname.write_text(f"#!/bin/sh\n[ \"$1\" = -n ] && printf '%s\\n' '{host}'\n", encoding="utf-8")
        uname.chmod(0o755)
        listing = self.root / ".harness" / "protected-hosts"
        listing.unlink(missing_ok=True)
        if protected is not None:
            listing.write_bytes(protected.encode())
        marker = self.root / "ran"
        marker.unlink(missing_ok=True)
        quoted = " ".join(f"'{item}'" for item in arguments)
        result = subprocess.run(["bash", "-c", f"bash scripts/refuse-on-host.sh {quoted} || exit $?; touch ran"], cwd=self.root,
                                env={**os.environ, "PATH": f"{self.root / 'bin'}{os.pathsep}{os.environ['PATH']}"},
                                text=True, capture_output=True, timeout=30)
        return marker.exists(), result

    def test_a_protected_machine_is_refused_in_every_spelling(self) -> None:
        for host, protected in (("dev-box", "dev-box\n"), ("dev-box", "other\ndev-box"), ("DEV-Box", "dev-box\n"),
                                ("dev-box.example.org", "dev-box\n"), ("dev-box", "dev-box.example.org\n"),
                                ("dev-box", "dev-box\r\n"), ("dev-box", "\ufeffdev-box\n"), ("dev-box", "\ufeff# ours\ndev-box\n"), ("dev-box", "  dev-box  # the machine we work on\n")):
            with self.subTest(host=host, protected=protected):
                ran, result = self.run_on(host, protected, "installer test")
                self.assertFalse(ran)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("installer test must not run on", result.stderr)

    def test_another_machine_may_run_it(self) -> None:
        for host in ("throwaway-7", "dev-box-2", "devxbox"):
            with self.subTest(host=host):
                ran, result = self.run_on(host, "# machines we work on\n\ndev-box\ndev.box\n", "installer test")
                self.assertTrue(ran, result.stderr)

    def test_a_broken_tool_is_a_refusal(self) -> None:
        for tool in ("grep", "sed", "tr"):
            with self.subTest(tool=tool):
                fake = self.root / "bin" / tool
                fake.write_text("#!/bin/sh\nexit 2\n", encoding="utf-8")
                fake.chmod(0o755)
                ran, result = self.run_on("dev-box", "dev-box\n")
                fake.unlink()
                self.assertFalse(ran, result.stderr)

    def test_doubt_is_a_refusal(self) -> None:
        for name, host, protected in (("no list", "throwaway", None), ("empty list", "throwaway", ""),
                                      ("only comments", "throwaway", "# none yet\n"), ("no host name", "", "dev-box\n")):
            with self.subTest(name=name):
                ran, result = self.run_on(host, protected)
                self.assertFalse(ran)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn("REFUSED", result.stderr)


class GuideTests(unittest.TestCase):
    def test_the_guide_shows_the_same_script_and_rules(self) -> None:
        guide = GUIDE.read_text(encoding="utf-8")
        self.assertIn(SCRIPT.read_text(encoding="utf-8").strip(), guide)
        brief = (ROOT / "templates" / "parallel-agents-brief.md").read_text(encoding="utf-8")
        rules = brief[brief.index("1. "):].strip()
        self.assertIn(rules, guide)


if __name__ == "__main__":
    unittest.main()
