"""Runs code that the tested agent wrote, for the graders in evaluations/hard. Every scenario holds the same copy.

The code gets a new empty HOME, only PATH and the locale from this environment, and its own process group, which is
killed when it ends or times out. On macOS it also runs in a sandbox: no network, writes only inside its temporary
folder, no reads in the operator's home. Off macOS there is no write or network limit.
"""
import json
import os
import pathlib
import re
import shutil
import signal
import subprocess
import sys

SANDBOX = "/usr/bin/sandbox-exec"
SKIP = (".git", ".agentsmith", ".claude", ".codex", ".agents", ".harness", "__pycache__")


def copy_of(repo, target):
    """The agent's work without tool folders. Links stay links, so none pulls in a file from elsewhere."""
    shutil.copytree(repo, target, symlinks=True, ignore=shutil.ignore_patterns(*SKIP))
    return target


def clean_environment(root, more):
    keep = ("PATH", "LANG", "LC_ALL", "LC_CTYPE", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "PATHEXT")
    home, scratch = pathlib.Path(root) / ".home", pathlib.Path(root) / ".tmp"
    home.mkdir(exist_ok=True)
    scratch.mkdir(exist_ok=True)
    return {**{name: os.environ[name] for name in keep if name in os.environ},
            "HOME": str(home), "USERPROFILE": str(home), "TMPDIR": str(scratch), "TEMP": str(scratch), "TMP": str(scratch),
            "PYTHONDONTWRITEBYTECODE": "1", "PYTHONIOENCODING": "utf-8", "PYTHONNOUSERSITE": "1", **more}


def operator_homes():
    homes = {os.environ.get("HOME", "")}
    try:
        import pwd
        homes.add(pwd.getpwuid(os.getuid()).pw_dir)
    except (ImportError, KeyError):
        pass
    return sorted({os.path.realpath(home) for home in homes if home and os.path.realpath(home) != "/"})


def mktemp_rule():
    """`mktemp` on macOS ignores TMPDIR: allow the folders with its own names, `tmp.` and letters, and nothing else there."""
    folder = os.path.realpath(os.confstr(65537))  # _CS_DARWIN_USER_TEMP_DIR; Python has no name for it
    return f'(allow file-write* (regex #"^{re.escape(folder)}/tmp\\.[A-Za-z0-9]+(/|$)"))'


def sandboxed(command, root):
    if sys.platform != "darwin" or not os.path.exists(SANDBOX):
        return command
    readable = sorted({os.path.realpath(path) for path in (sys.prefix, sys.base_prefix, sys.exec_prefix,
                                                           os.path.dirname(os.path.realpath(sys.executable)), root)})
    profile = ("(version 1)(allow default)(deny network*)(deny file-write*)"
               f"(allow file-write* (subpath {json.dumps(os.path.realpath(root))}))"
               '(allow file-write* (literal "/dev/null") (literal "/dev/dtracehelper"))'
               + mktemp_rule()
               + "".join(f"(deny file-read* (subpath {json.dumps(home)}))" for home in operator_homes())
               + "".join(f"(allow file-read* (subpath {json.dumps(path)}))" for path in readable))
    return [SANDBOX, "-p", profile, *command]


def run(command, cwd, root, seconds, **more):
    """(exit code or None after a timeout, what it printed). `root` is the only folder it may write to."""
    log = pathlib.Path(root) / ".output"
    options = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}
    with open(log, "wb") as output:
        process = subprocess.Popen(sandboxed([str(part) for part in command], root), cwd=cwd, env=clean_environment(root, more),
                                   stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT, **options)
        try:
            code = process.wait(timeout=seconds)
        except subprocess.TimeoutExpired:
            code = None
        finally:
            if os.name == "nt":
                subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], capture_output=True, check=False)
            else:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    pass
            if process.poll() is None:
                process.kill()
            process.wait()
    return code, log.read_text(encoding="utf-8", errors="replace")
