"""Runs the named tests one after the other in this process and prints a line for each."""
import importlib.util
from pathlib import Path
import sys
import traceback

failed = False
for name in sys.argv[1:]:
    try:
        spec = importlib.util.spec_from_file_location(name, Path("tests") / f"{name}.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        module.run()
        print(f"ok {name}", flush=True)
    except Exception:
        traceback.print_exc()
        print(f"FAILED {name}", flush=True)
        failed = True
sys.exit(failed)
