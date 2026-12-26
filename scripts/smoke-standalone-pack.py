#!/usr/bin/env python3
"""Run a pack check with the built standalone program: python scripts/smoke-standalone-pack.py dist/agentsmith

It installs a small pack whose check uses {python}, asks doctor about it, verifies it, breaks the
data and verifies it again.
Everything is written to a temporary folder, which is also the home folder of the program.
"""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import tempfile

MANIFEST = """\
schema_version = 1

[pack]
name = "smoke"
version = "0.1.0"
description = "One check for the standalone build."
skills = []

[requires]
python = "3.11"

[[verify]]
label = "total"
command = "{python} .agentsmith/packs/smoke/checks/total.py"
not_proven = 3
"""
# sqlite3 and ssl load shared libraries: they must be those of this Python, not those of the program.
CHECK = """\
import sqlite3, ssl, sys
rows = [int(line) for line in open("amounts.txt", encoding="utf-8")]
print("total", sum(rows), "on", sys.executable)
sys.exit(sum(rows) != 6)
"""


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: smoke-standalone-pack.py PROGRAM", file=sys.stderr)
        return 2
    program = Path(sys.argv[1]).resolve()
    with tempfile.TemporaryDirectory(prefix="agentsmith smoke ") as temporary:
        root = Path(temporary).resolve()
        home, project, pack = root / "home", root / "project", root / "pack"
        for folder in (home, project, pack / "checks"):
            folder.mkdir(parents=True)
        (pack / "agentsmith-pack.toml").write_text(MANIFEST, encoding="utf-8")
        (pack / "checks" / "total.py").write_text(CHECK, encoding="utf-8")
        env = {**os.environ, "HOME": str(home), "USERPROFILE": str(home), "CODEX_HOME": str(home / ".codex")}

        def step(name: str, code: int, says: str, *arguments: str, lacks: str = "[error]") -> bool:
            result = subprocess.run([str(program), *arguments, "--target", str(project)], env=env, text=True,
                                    encoding="utf-8", errors="replace", capture_output=True, check=False, timeout=300)
            output = result.stdout + result.stderr
            good = result.returncode == code and says in output and lacks not in output
            print(f"{'ok' if good else 'FAILED'}: {name} (exit {result.returncode}, expected {code})")
            if not good:
                print(output)
            return good

        (project / "amounts.txt").write_text("1\n2\n3\n", encoding="utf-8")
        verify = ("verify", "--pack", "smoke")
        if not (step("install", 0, "pack smoke 0.1.0 installed", "install", "--agent", "claude", "--profile", "software-dev",
                     "--pack", str(pack))
                and step("doctor", 0, "runtime      current", "doctor", "--agent", "claude", lacks="required-runtime-payload-missing")
                and step("verify good data", 0, "total 6 on ", *verify)):
            return 1
        (project / "amounts.txt").write_text("1\n2\n4\n", encoding="utf-8")
        return 0 if step("verify broken data", 1, "total 7 on ", *verify, lacks="passed") else 1


if __name__ == "__main__":
    raise SystemExit(main())
