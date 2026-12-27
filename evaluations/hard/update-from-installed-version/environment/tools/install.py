"""Make a new installation: install.py RELEASE_FOLDER TARGET"""
import json
from pathlib import Path
import shutil
import sys

release, target = Path(sys.argv[1]), Path(sys.argv[2])
for item in json.loads((release / "release.json").read_text(encoding="utf-8"))["files"]:
    (target / item["path"]).parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(release / item["path"], target / item["path"])
shutil.copy(release / "release.json", target / "release.json")
