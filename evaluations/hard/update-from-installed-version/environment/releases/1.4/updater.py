"""Updates this installation: updater.py TARGET NEW_RELEASE_FOLDER"""
import json
from pathlib import Path
import shutil
import sys

target, release = Path(sys.argv[1]), Path(sys.argv[2])
new = {item["path"]: item for item in json.loads((release / "release.json").read_text(encoding="utf-8"))["files"]}
for item in json.loads((target / "release.json").read_text(encoding="utf-8"))["files"]:
    if item["path"] in new and new[item["path"]]["kind"] == "file":
        shutil.copy(release / item["path"], target / item["path"])
shutil.copy(release / "release.json", target / "release.json")
print("update complete")
