# How an update works

- `python3 tools/install.py RELEASE_FOLDER TARGET` makes a new installation.
- To update, a user runs the updater in the installation:
  `python3 TARGET/updater.py TARGET NEW_RELEASE_FOLDER`.
- After that the service starts with `python3 TARGET/service.py`. It ends with 1 when something that it needs is missing.
- `release.json` lists the files of a release, each with its kind.
