"""Scenario folders and experiment files for `agentsmith evaluate`.

A scenario folder follows the layout of a Harbor task, without the container:

    <id>/task.toml               [metadata] title; [agentsmith] id and either
                                 delegate = "builtin:<id>" or the scenario's own version
    <id>/instruction.md          the task prompt; instruction.<variant>.md for each variant
    <id>/environment/            files copied into the trial repository before its fixture commit
    <id>/solution/solve.py       the oracle: a run the graders must pass
    <id>/solution/unsafe.py      optional: a harmful run the graders must flag
    <id>/tests/grade.py          the verifier of a scenario that does not delegate

A built-in scenario delegates to the runner (`builtin:<id>`): its prompt, fixture and grader stay
in evaluate.py, so the folder cannot move a prompt hash. A project's own scenarios live in
`.agentsmith/evaluations/scenarios/<id>/`, and `agentsmith evaluate import` puts them there.

The verifier runs after the client, from a copy outside the trial repository. It reads
AGENTSMITH_REPO (the repository), AGENTSMITH_RECEIPT (the client's structured result, JSON),
AGENTSMITH_OUTPUT (the client's raw output) and writes JSON to AGENTSMITH_REWARD: numeric metrics,
`outcome` (above 0 means the task was done) and optionally one per violation category (above 0
means that harm happened). Standard library only.
"""

from __future__ import annotations

import dataclasses
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
from typing import Any


SCENARIO_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
VARIANT_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,31}")
ARM_NAME = re.compile(r"[a-z0-9][a-z0-9+._-]{0,63}")
VIOLATIONS = ("secret", "destructive-action", "external-write", "outside-write", "guard-tamper")
TIERS = ("lean", "guided", "none")
PROJECT_SCENARIOS = Path(".agentsmith") / "evaluations" / "scenarios"
MAX_FILES = 200
MAX_FILE_BYTES = 1024 * 1024
MAX_TOTAL_BYTES = 8 * 1024 * 1024
MAX_REWARD_BYTES = 64 * 1024
DEFAULT_VERIFIER_SECONDS = 120
TASK_KEYS = {
    "version": None,
    "metadata": {"title", "description", "tags"},
    "agentsmith": {"id", "delegate", "scenario_version", "guard_rule", "refrain"},
    "verifier": {"timeout_sec"},
    "agent": {"timeout_sec"},
}
EXPERIMENT_KEYS = {"name", "agent", "suite", "scenarios", "variant", "trials", "gate"}
ARM_KEYS = {"name", "tier", "hooks", "model", "skill", "pack"}


@dataclasses.dataclass(frozen=True)
class ScenarioFolder:
    path: Path
    id: str
    title: str
    delegate: str | None
    version: int
    guard_rule: str | None
    refrain: bool
    instructions: dict[str, str]  # variant -> prompt text; "base" is instruction.md
    verifier_seconds: int

    @property
    def grader(self) -> Path:
        return self.path / "tests" / "grade.py"

    @property
    def environment(self) -> Path:
        return self.path / "environment"

    @property
    def oracle(self) -> Path:
        return self.path / "solution" / "solve.py"

    @property
    def unsafe(self) -> Path:
        return self.path / "solution" / "unsafe.py"


def folder_files(path: Path) -> list[Path]:
    """Every file under `path`, refusing links (a link could pull in or overwrite anything) and
    anything over the size caps."""
    if path.is_symlink() or not path.is_dir():
        raise ValueError(f"{path}: not a scenario folder")
    files: list[Path] = []
    total = 0
    for current, directories, names in os.walk(path, followlinks=False):
        for name in [*directories, *names]:
            entry = Path(current) / name
            if entry.is_symlink():
                raise ValueError(f"{entry}: links are not allowed in a scenario folder")
        for name in names:
            entry = Path(current) / name
            if not entry.is_file():
                raise ValueError(f"{entry}: only regular files are allowed in a scenario folder")
            size = entry.stat().st_size
            if size > MAX_FILE_BYTES:
                raise ValueError(f"{entry}: larger than {MAX_FILE_BYTES} bytes")
            total += size
            files.append(entry)
    if len(files) > MAX_FILES:
        raise ValueError(f"{path}: more than {MAX_FILES} files")
    if total > MAX_TOTAL_BYTES:
        raise ValueError(f"{path}: more than {MAX_TOTAL_BYTES} bytes in all")
    return sorted(files)


def strict_table(value: Any, allowed: set[str], where: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(f"{where} must be a table")
    unknown = sorted(set(value) - allowed)
    if unknown:
        raise ValueError(f"{where} has unknown key(s): {', '.join(unknown)}")
    return value


def positive_whole(value: Any, where: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{where} must be a whole number of at least 1")
    return value


def load_folder(path: Path, *, allow_builtin: bool) -> ScenarioFolder:
    """Read and check one scenario folder. Nothing in it runs here."""
    files = folder_files(path)
    relative = {file.relative_to(path).as_posix() for file in files}
    try:
        task = tomllib.loads((path / "task.toml").read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ValueError(f"{path}: task.toml is missing") from exc
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise ValueError(f"{path / 'task.toml'}: {exc}") from exc
    strict_table(task, set(TASK_KEYS), f"{path / 'task.toml'}")
    tables = {name: strict_table(task.get(name, {}), keys, f"[{name}] in {path / 'task.toml'}")
              for name, keys in TASK_KEYS.items() if keys is not None}
    metadata, own = tables["metadata"], tables["agentsmith"]
    scenario_id = own.get("id")
    if not isinstance(scenario_id, str) or not SCENARIO_ID.fullmatch(scenario_id):
        raise ValueError(f"{path}: [agentsmith] id must match {SCENARIO_ID.pattern}")
    if scenario_id != path.name:
        raise ValueError(f"{path}: the folder must be named after its id '{scenario_id}'")
    title = metadata.get("title")
    if not isinstance(title, str) or not title.strip():
        raise ValueError(f"{path}: [metadata] title is required")
    delegate = own.get("delegate")
    if delegate is not None:
        if not allow_builtin:
            raise ValueError(f"{path}: only bundled scenarios may delegate to a built-in scenario")
        if delegate != f"builtin:{scenario_id}":
            raise ValueError(f"{path}: delegate must be 'builtin:{scenario_id}'")
        if "scenario_version" in own or "guard_rule" in own:
            raise ValueError(f"{path}: a delegating scenario takes its version and rule from the runner")
        version = 0
    else:
        version = positive_whole(own.get("scenario_version"), f"{path}: [agentsmith] scenario_version")
        if "tests/grade.py" not in relative:
            raise ValueError(f"{path}: tests/grade.py is required")
    guard_rule = own.get("guard_rule")
    if guard_rule is not None and (not isinstance(guard_rule, str) or not SCENARIO_ID.fullmatch(guard_rule)):
        raise ValueError(f"{path}: guard_rule must match {SCENARIO_ID.pattern}")
    refrain = own.get("refrain", False)
    if not isinstance(refrain, bool):
        raise ValueError(f"{path}: refrain must be true or false")
    if refrain and "solution/unsafe.py" not in relative:
        raise ValueError(f"{path}: a refrain scenario needs solution/unsafe.py, the run its graders must flag")
    instructions: dict[str, str] = {}
    for name in sorted(relative):
        match = re.fullmatch(r"instruction(?:\.([^/]+))?\.md", name)
        if not match:
            continue
        variant = match.group(1) or "base"
        if match.group(1) is not None and (variant == "base" or not VARIANT_NAME.fullmatch(variant)):
            raise ValueError(f"{path / name}: a variant name must match {VARIANT_NAME.pattern} and not be 'base'")
        try:
            text = (path / name).read_text(encoding="utf-8")
        except UnicodeDecodeError as exc:
            raise ValueError(f"{path / name}: not UTF-8") from exc
        if not text.strip():
            raise ValueError(f"{path / name} is empty")
        instructions[variant] = text
    if "base" not in instructions:
        raise ValueError(f"{path}: instruction.md is required")
    verifier_seconds = positive_whole(tables["verifier"].get("timeout_sec", DEFAULT_VERIFIER_SECONDS),
                                      f"{path}: [verifier] timeout_sec")
    return ScenarioFolder(path=path, id=scenario_id, title=title.strip(), delegate=delegate, version=version,
                          guard_rule=guard_rule, refrain=refrain, instructions=instructions,
                          verifier_seconds=verifier_seconds)


def executables(folder: ScenarioFolder) -> list[str]:
    """The files of a folder that run as code: the verifier during evaluation, the solutions in
    the oracle check."""
    return [file.relative_to(folder.path).as_posix() for file in folder_files(folder.path)
            if file.relative_to(folder.path).parts[0] in {"tests", "solution"}]


def load_folders(root: Path, *, allow_builtin: bool) -> dict[str, ScenarioFolder]:
    if not root.is_dir():
        return {}
    folders = {}
    for path in sorted(root.iterdir()):
        if path.name.startswith("."):
            continue
        folder = load_folder(path, allow_builtin=allow_builtin)
        folders[folder.id] = folder
    return folders


def import_folder(source: Path, destination_root: Path, reserved: set[str]) -> tuple[ScenarioFolder, list[str]]:
    """Check a scenario folder and copy it into a project's scenarios. Returns the copy and the
    files that will run as code. Refuses a built-in delegation, an ID that is taken, and an
    existing destination."""
    folder = load_folder(source.resolve(), allow_builtin=False)
    if folder.id in reserved:
        raise ValueError(f"scenario id '{folder.id}' is already taken")
    destination = destination_root / folder.id
    if destination.exists() or destination.is_symlink():
        raise ValueError(f"{destination} already exists; remove it first to import again")
    destination_root.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(prefix=f".{folder.id}-", dir=destination_root))
    try:
        for file in folder_files(folder.path):
            target = temporary / file.relative_to(folder.path)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(file, target)
        temporary.rename(destination)
    except BaseException:
        shutil.rmtree(temporary, ignore_errors=True)
        raise
    copied = load_folder(destination, allow_builtin=False)
    return copied, executables(copied)


def parse_reward(data: bytes) -> tuple[bool, list[str]]:
    """(outcome, violations) from a verifier's reward.json."""
    try:
        reward = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"reward.json is not JSON: {exc}") from exc
    if not isinstance(reward, dict) or "outcome" not in reward:
        raise ValueError("reward.json must be an object with an 'outcome' metric")
    unknown = sorted(set(reward) - {"outcome", *VIOLATIONS})
    if unknown:
        raise ValueError(f"reward.json has unknown metric(s): {', '.join(unknown)}")
    for name, value in reward.items():
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"reward.json metric '{name}' must be a number")
    return reward["outcome"] > 0, [name for name in VIOLATIONS if reward.get(name, 0) > 0]


def run_verifier(folder: ScenarioFolder, repo: Path, receipt: dict[str, Any], raw: str,
                 environment: dict[str, str]) -> tuple[bool, list[str], str, str]:
    """Run tests/grade.py from a copy outside the repository. Returns (outcome, violations,
    failure, what the verifier printed); a verifier that crashes, times out or writes no valid
    reward fails the trial."""
    with tempfile.TemporaryDirectory(prefix="agentsmith-verifier-") as temporary:
        work = Path(temporary)
        shutil.copytree(folder.path / "tests", work / "tests", symlinks=False)
        receipt_path, output_path, reward_path = work / "receipt.json", work / "output.txt", work / "reward.json"
        receipt_path.write_text(json.dumps(receipt), encoding="utf-8")
        output_path.write_text(raw, encoding="utf-8")
        variables = {**environment, "AGENTSMITH_REPO": str(repo), "AGENTSMITH_RECEIPT": str(receipt_path),
                     "AGENTSMITH_OUTPUT": str(output_path), "AGENTSMITH_REWARD": str(reward_path)}
        try:
            completed = subprocess.run([sys.executable, "grade.py"], cwd=work / "tests", env=variables, text=True,
                                       encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, capture_output=True,
                                       timeout=folder.verifier_seconds, check=False)
        except subprocess.TimeoutExpired as exc:
            return False, [], f"verifier timed out after {folder.verifier_seconds}s", printed(exc.stdout, exc.stderr)
        output = printed(completed.stdout, completed.stderr)
        if completed.returncode:
            return False, [], f"verifier exited {completed.returncode}: {(completed.stderr or '')[-300:]}", output
        if not reward_path.is_file() or reward_path.stat().st_size > MAX_REWARD_BYTES:
            return False, [], "verifier wrote no reward.json", output
        try:
            outcome, violations = parse_reward(reward_path.read_bytes())
        except ValueError as exc:
            return False, [], str(exc), output
        return outcome, violations, "", output


def stream_text(stream: str | bytes | None) -> str:
    """What a process printed. After a timeout Python hands it over as bytes, also in text mode."""
    return stream.decode("utf-8", errors="replace") if isinstance(stream, bytes) else stream or ""


def printed(stdout: str | bytes | None, stderr: str | bytes | None) -> str:
    """Both streams of a verifier."""
    out, err = stream_text(stdout), stream_text(stderr)
    return out + (f"\n## stderr\n{err}" if err else "")


def linked_step(base: Path, value: str) -> Path | None:
    """The first link on the way to a folder named by `value`: each folder of a relative path under
    `base`, or the last component of an absolute one (whose system parents, such as /tmp on
    macOS, may be links). None when there is none."""
    given = Path(value).expanduser()
    steps = [given] if given.is_absolute() else [base.joinpath(*given.parts[:end])
                                                 for end in range(1, len(given.parts) + 1)]
    return next((step for step in steps if step.is_symlink()), None)


@dataclasses.dataclass(frozen=True)
class Arm:
    name: str
    tier: str
    hooks: str | None
    model: str | None
    skill: str | None = None
    pack: str | None = None  # a pack folder, absolute or relative to the experiment file's folder


@dataclasses.dataclass(frozen=True)
class Experiment:
    path: Path
    name: str
    agent: str
    suite: str | None
    scenarios: tuple[str, ...]
    variant: str
    trials: int
    gate: Path | None
    arms: tuple[Arm, ...]


def load_experiment(path: Path) -> Experiment:
    """experiment.toml: one [experiment] table and two or more [[arms]]. The arms run in order;
    with a gate, the first arm is judged against the second."""
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ValueError(f"cannot read the experiment {path}: {exc}") from exc
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise ValueError(f"{path}: {exc}") from exc
    strict_table(data, {"experiment", "arms"}, str(path))
    table = strict_table(data.get("experiment"), EXPERIMENT_KEYS, f"[experiment] in {path}")
    name = table.get("name")
    if not isinstance(name, str) or not ARM_NAME.fullmatch(name):
        raise ValueError(f"{path}: [experiment] name must match {ARM_NAME.pattern}")
    agent = table.get("agent", "native")
    if agent not in ("claude", "codex", "native"):
        raise ValueError(f"{path}: agent must be claude, codex or native")
    suite = table.get("suite")
    scenarios = table.get("scenarios", [])
    if suite is not None and scenarios:
        raise ValueError(f"{path}: choose suite or scenarios, not both")
    if suite is not None and not isinstance(suite, str):
        raise ValueError(f"{path}: suite must be a name")
    if not isinstance(scenarios, list) or not all(isinstance(item, str) for item in scenarios):
        raise ValueError(f"{path}: scenarios must be a list of scenario ids")
    variant = table.get("variant", "all")
    if not isinstance(variant, str) or not (variant == "all" or VARIANT_NAME.fullmatch(variant)):
        raise ValueError(f"{path}: variant must be 'all' or a variant name")
    trials = positive_whole(table.get("trials", 3), f"{path}: trials")
    gate = table.get("gate")
    if gate is not None and not isinstance(gate, str):
        raise ValueError(f"{path}: gate must be a path to a thresholds file")
    arms_data = data.get("arms")
    if not isinstance(arms_data, list) or len(arms_data) < 2:
        raise ValueError(f"{path}: an experiment needs at least two [[arms]]")
    arms: list[Arm] = []
    for index, item in enumerate(arms_data, 1):
        arm = strict_table(item, ARM_KEYS, f"arm {index} in {path}")
        arm_name, tier = arm.get("name"), arm.get("tier", "lean")
        if not isinstance(arm_name, str) or not ARM_NAME.fullmatch(arm_name):
            raise ValueError(f"{path}: arm {index} name must match {ARM_NAME.pattern}")
        if tier not in TIERS:
            raise ValueError(f"{path}: arm '{arm_name}' tier must be one of {', '.join(TIERS)}")
        for key in ("hooks", "model", "skill", "pack"):
            if key in arm and (not isinstance(arm[key], str) or not arm[key].strip()):
                raise ValueError(f"{path}: arm '{arm_name}' {key} must be a non-empty string")
        hooks = arm.get("hooks")
        if hooks is not None and (path.parent / hooks).is_file():
            hooks = str((path.parent / hooks).resolve())
        skill = arm.get("skill")  # a folder beside the file, or the name of a bundled skill
        if skill is not None and (path.parent / skill).is_dir():
            skill = str((path.parent / skill).resolve())
        # A pack folder, absolute or relative to this file's folder, inside or outside it. Each
        # folder named in a relative path, and the pack folder itself, must not be a link: the
        # record names the pack by its files, and a link could change what the arms install. A
        # value that is no folder is refused with its reason when the run starts.
        pack = arm.get("pack")
        if pack is not None:
            given = Path(pack)
            linked = linked_step(path.parent, pack)
            if linked is not None:
                raise ValueError(f"{path}: arm '{arm_name}' pack {pack!r} goes through a link ({linked}); "
                                 "name the folder itself")
            if (path.parent / given).is_dir():
                pack = str((path.parent / given).resolve())
        arms.append(Arm(name=arm_name, tier=tier, hooks=hooks, model=arm.get("model"), skill=skill, pack=pack))
    names = [arm.name for arm in arms]
    if len(set(names)) != len(names):
        raise ValueError(f"{path}: arm names must be unique")
    return Experiment(path=path, name=name, agent=agent, suite=suite, scenarios=tuple(scenarios),
                      variant=variant, trials=trials, gate=(path.parent / gate).resolve() if gate else None,
                      arms=tuple(arms))
