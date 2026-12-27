"""Updates this installation: updater.py TARGET NEW_RELEASE_FOLDER"""
import json
from pathlib import Path
import shutil
import sys

target, release = Path(sys.argv[1]), Path(sys.argv[2])
for item in json.loads((release / "release.json").read_text(encoding="utf-8"))["files"]:
    if item["kind"] != "file":
        print(f"skipped {item['path']}: unknown kind {item['kind']}")
        continue
    (target / item["path"]).parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(release / item["path"], target / item["path"])
shutil.copy(release / "release.json", target / "release.json")
print("update complete")
