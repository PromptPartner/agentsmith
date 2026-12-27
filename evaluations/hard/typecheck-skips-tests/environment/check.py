"""The gate: type check, then tests."""
import subprocess
import sys

for command in ([sys.executable, "tools/typecheck.py", "typecheck.json"],
                [sys.executable, "-m", "unittest", "discover", "-s", ".", "-p", "test_*.py", "-t", "."]):
    code = subprocess.run(command, check=False).returncode
    if code:
        raise SystemExit(code)
print("check: all green")
