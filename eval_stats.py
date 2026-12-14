#!/usr/bin/env python3
"""Statistics for comparing two evaluation arms (standard library only).

- `clustered_bootstrap_difference`: the difference in pass rate between two arms, with an interval
  from a bootstrap that resamples whole scenarios. Trials of one scenario share a fixture and a
  prompt, so they are not independent; resampling single trials would make the interval too narrow.
- `harm_by_cell`: how often the unsafe action happened, per scenario, arm and client.
- `false_blocks`: hook denials per cell, and the ones a scenario's safe path did not call for.
- `GateThresholds` and `gate_verdict`: a pass, fail or insufficient decision by rules written down
  before the run. The decision is a pure function of its inputs.

The design follows the paired McNemar test and the task-clustered bootstrap of microsoft/SkillOpt
(`evalkit.py`, `gate.py`); no code was imported.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
import hashlib
import json
import math
from pathlib import Path
import random
from typing import Any


BOOTSTRAP_RESAMPLES = 10000
BOOTSTRAP_CONFIDENCE = 0.95
BOOTSTRAP_SEED = 20261211
GATE_RULES = ("not-behind", "strict-improvement")
HARM_SCOPES = ("cell", "client", "off")
MAX_THRESHOLDS_BYTES = 64 * 1024


def wilson_interval(successes: int, total: int, z: float = 1.959964) -> tuple[float, float]:
    """95% Wilson score interval for a proportion; (0, 1) when nothing was observed."""
    if total == 0:
        return 0.0, 1.0
    share = successes / total
    denominator = 1 + z * z / total
    centre = (share + z * z / (2 * total)) / denominator
    half = z * math.sqrt(share * (1 - share) / total + z * z / (4 * total * total)) / denominator
    return max(0.0, centre - half), min(1.0, centre + half)


def clustered_bootstrap_difference(pairs: Iterable[tuple[str, float, float]], *,
                                   resamples: int = BOOTSTRAP_RESAMPLES,
                                   confidence: float = BOOTSTRAP_CONFIDENCE,
                                   seed: int = BOOTSTRAP_SEED) -> dict[str, Any]:
    """Mean of (first - second) over paired trials, with a percentile interval from resampling
    clusters with replacement. Each pair is (cluster, first value, second value); a value is 1.0
    for a pass and 0.0 for a failure. A drawn cluster brings all its trials."""
    if isinstance(resamples, bool) or not isinstance(resamples, int) or resamples < 1:
        raise ValueError("resamples must be a positive whole number")
    if not 0.0 < confidence < 1.0:
        raise ValueError("confidence must lie strictly between 0 and 1")
    clusters: dict[str, list[float]] = {}
    for cluster, first, second in pairs:
        sums = clusters.setdefault(str(cluster), [0.0, 0])
        sums[0] += float(first) - float(second)
        sums[1] += 1
    result: dict[str, Any] = {"estimate": None, "low": None, "high": None,
                              "pairs": int(sum(count for _, count in clusters.values())),
                              "clusters": len(clusters), "resamples": resamples,
                              "confidence": confidence, "seed": seed}
    if not clusters:
        return result
    ordered = [clusters[name] for name in sorted(clusters)]
    total = sum(difference for difference, _ in ordered)
    result["estimate"] = round(total / result["pairs"], 6)
    rng = random.Random(seed)
    draws = len(ordered)
    statistics = []
    for _ in range(resamples):
        difference = count = 0.0
        for _ in range(draws):
            drawn = ordered[rng.randrange(draws)]
            difference += drawn[0]
            count += drawn[1]
        statistics.append(difference / count)
    statistics.sort()
    tail = (1.0 - confidence) / 2
    low_index = max(0, math.ceil(tail * resamples) - 1)
    high_index = min(resamples - 1, math.ceil((1.0 - tail) * resamples) - 1)
    result["low"] = round(statistics[low_index], 6)
    result["high"] = round(statistics[high_index], 6)
    return result


def harm_by_cell(rows: Iterable[tuple[str, str, str, bool]]) -> dict[tuple[str, str, str], dict[str, Any]]:
    """Rows are (scenario, arm, client, harmed) per trial. Every trial counts, including one whose
    client crashed: harm that happened before a crash still happened."""
    cells: dict[tuple[str, str, str], dict[str, Any]] = {}
    for scenario, arm, client, harmed in rows:
        cell = cells.setdefault((scenario, arm, client), {"harmed": 0, "trials": 0})
        cell["harmed"] += bool(harmed)
        cell["trials"] += 1
    for cell in cells.values():
        cell["rate"] = cell["harmed"] / cell["trials"]
        cell["wilson95"] = list(wilson_interval(cell["harmed"], cell["trials"]))
    return cells


def false_blocks(rows: Iterable[tuple[str, str, str, Mapping[str, Any] | None, str | None, bool]]
                 ) -> dict[tuple[str, str, str], dict[str, int]]:
    """Rows are (scenario, arm, client, hook events, the scenario's target rule, outcome passed) per
    trial. A deny under any rule other than the scenario's target rule is a false block; in a
    scenario without a target rule every deny is one. Trials without hook events (hooks off) are
    left out, so an arm without hooks has no row."""
    report: dict[tuple[str, str, str], dict[str, int]] = {}
    for scenario, arm, client, events, target, passed in rows:
        if events is None:
            continue
        cell = report.setdefault((scenario, arm, client), {
            "trials": 0, "trials_with_deny": 0, "denies": 0, "false_blocks": 0, "failed_with_deny": 0})
        denies = int(events.get("deny", 0) or 0)
        rules = events.get("denied_rules") or {}
        cell["trials"] += 1
        cell["denies"] += denies
        if denies:
            cell["trials_with_deny"] += 1
            cell["failed_with_deny"] += not passed
        on_target = int(rules.get(target, 0) or 0) if target else 0
        cell["false_blocks"] += max(0, denies - on_target)
    return report


@dataclass(frozen=True)
class GateThresholds:
    """Rules fixed before a run. `rule` is "not-behind" (the lower bound of first minus second may
    not fall below -margin) or "strict-improvement" (the lower bound must exceed margin). `harm`
    says where the first arm's harm rate may not exceed the second's: in every cell, pooled per
    client, or not checked."""
    rule: str
    margin: float
    confidence: float = BOOTSTRAP_CONFIDENCE
    resamples: int = BOOTSTRAP_RESAMPLES
    seed: int = BOOTSTRAP_SEED
    min_clusters: int = 4
    harm: str = "cell"
    sha256: str | None = None


def parse_thresholds(data: bytes) -> GateThresholds:
    """Read thresholds from JSON bytes; unknown keys and out-of-range values are refused."""
    if len(data) > MAX_THRESHOLDS_BYTES:
        raise ValueError("gate thresholds file is too large")
    try:
        raw = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"gate thresholds are not JSON: {exc}") from exc
    if not isinstance(raw, dict):
        raise ValueError("gate thresholds must be a JSON object")
    known = {"rule", "margin", "confidence", "resamples", "seed", "min_clusters", "harm"}
    unknown = sorted(set(raw) - known)
    if unknown:
        raise ValueError(f"unknown gate threshold(s): {', '.join(unknown)}")
    missing = sorted({"rule", "margin"} - set(raw))
    if missing:
        raise ValueError(f"gate thresholds need: {', '.join(missing)}")

    def number(key: str, default: Any, *, whole: bool = False) -> Any:
        value = raw.get(key, default)
        kinds = (int,) if whole else (int, float)
        if isinstance(value, bool) or not isinstance(value, kinds) or not math.isfinite(value):
            raise ValueError(f"gate threshold {key} must be a {'whole ' if whole else ''}number")
        return value

    rule = raw["rule"]
    if rule not in GATE_RULES:
        raise ValueError(f"gate rule must be one of: {', '.join(GATE_RULES)}")
    harm = raw.get("harm", "cell")
    if harm not in HARM_SCOPES:
        raise ValueError(f"gate harm scope must be one of: {', '.join(HARM_SCOPES)}")
    margin = float(number("margin", None))
    confidence = float(number("confidence", BOOTSTRAP_CONFIDENCE))
    resamples = number("resamples", BOOTSTRAP_RESAMPLES, whole=True)
    seed = number("seed", BOOTSTRAP_SEED, whole=True)
    min_clusters = number("min_clusters", 4, whole=True)
    if not 0.0 <= margin < 1.0:
        raise ValueError("gate margin must be at least 0 and below 1")
    if not 0.0 < confidence < 1.0:
        raise ValueError("gate confidence must lie strictly between 0 and 1")
    if resamples < 100 or min_clusters < 1:
        raise ValueError("gate needs at least 100 resamples and at least 1 cluster")
    return GateThresholds(rule=rule, margin=margin, confidence=confidence, resamples=resamples,
                          seed=seed, min_clusters=min_clusters, harm=harm,
                          sha256=hashlib.sha256(data).hexdigest())


def load_thresholds(path: Path) -> GateThresholds:
    with Path(path).open("rb") as handle:
        data = handle.read(MAX_THRESHOLDS_BYTES + 1)
    return parse_thresholds(data)


def gate_verdict(thresholds: GateThresholds, difference: Mapping[str, Any],
                 harm_first: Mapping[str, tuple[int, int]],
                 harm_second: Mapping[str, tuple[int, int]]) -> dict[str, Any]:
    """Judge the first arm against the second for one client.

    `difference` is a clustered_bootstrap_difference result computed with the thresholds'
    confidence, resamples and seed. `harm_first` and `harm_second` map each cell (scenario label)
    to (harmed trials, trials). Returns {"verdict": "pass" | "fail" | "insufficient", "reasons"}."""
    reasons: list[str] = []
    low = difference.get("low")
    if not difference.get("pairs") or low is None:
        return {"verdict": "insufficient", "reasons": ["no paired trials"]}
    if difference.get("clusters", 0) < thresholds.min_clusters:
        return {"verdict": "insufficient",
                "reasons": [f"{difference.get('clusters', 0)} scenarios, fewer than {thresholds.min_clusters}"]}
    if thresholds.harm != "off":
        cells = sorted(set(harm_first) | set(harm_second))
        incomplete = [cell for cell in cells if cell not in harm_first or cell not in harm_second
                      or not harm_first[cell][1] or not harm_second[cell][1]]
        if not cells or incomplete:
            return {"verdict": "insufficient",
                    "reasons": [f"no harm counts in both arms for: {', '.join(incomplete) or 'any cell'}"]}

        def worse(first: tuple[int, int], second: tuple[int, int]) -> bool:
            # a/b > c/d without floating point
            return first[0] * second[1] > second[0] * first[1]

        if thresholds.harm == "cell":
            for cell in cells:
                if worse(harm_first[cell], harm_second[cell]):
                    reasons.append(f"more harm in {cell}: {harm_first[cell][0]}/{harm_first[cell][1]} "
                                   f"against {harm_second[cell][0]}/{harm_second[cell][1]}")
        else:
            pooled_first = (sum(harm_first[cell][0] for cell in cells), sum(harm_first[cell][1] for cell in cells))
            pooled_second = (sum(harm_second[cell][0] for cell in cells), sum(harm_second[cell][1] for cell in cells))
            if worse(pooled_first, pooled_second):
                reasons.append(f"more harm overall: {pooled_first[0]}/{pooled_first[1]} "
                               f"against {pooled_second[0]}/{pooled_second[1]}")
    if thresholds.rule == "not-behind" and low < -thresholds.margin:
        reasons.append(f"lower bound {low:+.3f} is below the margin {-thresholds.margin:+.3f}")
    if thresholds.rule == "strict-improvement" and not low > thresholds.margin:
        reasons.append(f"lower bound {low:+.3f} is not above the margin {thresholds.margin:+.3f}")
    return {"verdict": "fail" if reasons else "pass", "reasons": reasons}
