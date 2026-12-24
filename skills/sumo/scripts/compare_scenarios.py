#!/usr/bin/env python3
"""Compare two scenarios seed by seed with paired Student-t intervals.

Reads two CSV files from run_replications.py. Standard library only.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import statistics
import sys
from pathlib import Path

METRICS = [
    "mean_travel_time_s",
    "mean_time_loss_s",
    "mean_depart_delay_s",
    "mean_total_delay_s",
    "mean_waiting_time_s",
    "mean_total_queue_m",
    "max_lane_queue_m",
]


class CliError(Exception):
    """A problem the user can fix."""


def t_cdf(x: float, df: int, steps: int = 2000) -> float:
    """Student-t CDF for x >= 0, by Simpson's rule after x = sqrt(df) tan(a)."""
    top = math.atan(x / math.sqrt(df))
    log_c = math.lgamma((df + 1) / 2) - math.lgamma(df / 2) - 0.5 * math.log(math.pi)
    width = top / steps
    total = 0.0
    for i in range(steps + 1):
        weight = 1 if i in (0, steps) else 4 if i % 2 else 2
        total += weight * math.cos(i * width) ** (df - 1)
    return 0.5 + math.exp(log_c) * total * width / 3


def t_quantile(probability: float, df: int) -> float:
    """Upper Student-t quantile by bisection (0.5 < probability < 1)."""
    low, high = 0.0, 1.0
    while t_cdf(high, df) < probability:
        high *= 2
    for _ in range(60):
        middle = (low + high) / 2
        if t_cdf(middle, df) < probability:
            low = middle
        else:
            high = middle
    return (low + high) / 2


def read_rows(path: Path) -> dict[int, dict[str, str]]:
    if not path.is_file():
        raise CliError(f"file not found: {path}")
    with path.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    needed = {"label", "seed", "vehicles", "unfinished", "never_inserted", "teleports"}
    if not rows or not needed | set(METRICS) <= set(rows[0]):
        raise CliError(f"not a run_replications.py CSV: {path}")
    by_seed = {int(row["seed"]): row for row in rows}
    if len(by_seed) != len(rows):
        raise CliError(f"repeated seed in {path}")
    return by_seed


def check_manifests(first: Path, second: Path) -> list[str]:
    """Warn when the two runs did not use the same settings."""
    paths = [p.with_suffix(".manifest.json") for p in (first, second)]
    if not all(p.is_file() for p in paths):
        return ["manifest missing; cannot confirm both runs used the same settings"]
    a, b = (json.loads(p.read_text(encoding="utf-8")) for p in paths)
    keys = ("sumo", "warmup", "measure_until", "end", "scale")
    return [f"{k} differs: {a[k]} vs {b[k]}" for k in keys if a[k] != b[k]]


def compare(first: Path, second: Path, confidence: float) -> dict:
    if not 0.5 <= confidence < 1:
        raise CliError("confidence must be at least 0.5 and below 1")
    a, b = read_rows(first), read_rows(second)
    if set(a) != set(b):
        raise CliError("both files must contain the same seeds")
    seeds = sorted(a)
    if len(seeds) < 2:
        raise CliError("need at least 2 seeds for an interval")
    warnings = check_manifests(first, second)
    if any(a[s]["vehicles"] != b[s]["vehicles"] for s in seeds):
        warnings.append("vehicle counts differ within a seed; demand is not matched")
    for name, rows in ((first.name, a), (second.name, b)):
        stuck = sum(int(r["unfinished"]) + int(r["never_inserted"]) for r in rows.values())
        moved = sum(int(r["teleports"]) for r in rows.values())
        if stuck:
            warnings.append(f"{name}: {stuck} vehicles did not finish; delays are cut off")
        if moved:
            warnings.append(f"{name}: {moved} teleports")
    n = len(seeds)
    critical = t_quantile(0.5 + confidence / 2, n - 1)
    results = {}
    for metric in METRICS:
        left = [float(a[s][metric]) for s in seeds]
        right = [float(b[s][metric]) for s in seeds]
        gaps = [y - x for x, y in zip(left, right)]
        half = critical * statistics.stdev(gaps) / math.sqrt(n)
        middle = statistics.fmean(gaps)
        results[metric] = {
            "first": statistics.fmean(left),
            "second": statistics.fmean(right),
            "difference": middle,
            "low": middle - half,
            "high": middle + half,
        }
    return {
        "first": a[seeds[0]]["label"],
        "second": b[seeds[0]]["label"],
        "seeds": n,
        "confidence": confidence,
        "warnings": warnings,
        "metrics": results,
    }


def as_table(result: dict) -> str:
    first, second = result["first"], result["second"]
    level = f"{result['confidence']:.0%}"
    lines = [
        f"{result['seeds']} paired seeds; difference = {second} - {first}",
        "",
        f"| metric | {first} | {second} | difference | {level} interval |",
        "|---|---:|---:|---:|---|",
    ]
    for name, m in result["metrics"].items():
        lines.append(
            f"| {name} | {m['first']:.1f} | {m['second']:.1f} "
            f"| {m['difference']:+.1f} | {m['low']:+.1f} to {m['high']:+.1f} |"
        )
    lines += [f"[WARN] {text}" for text in result["warnings"]]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("first", type=Path, help="CSV for the baseline")
    parser.add_argument("second", type=Path, help="CSV for the alternative")
    parser.add_argument("--confidence", type=float, default=0.95)
    parser.add_argument("--json", action="store_true", help="print JSON, not a table")
    args = parser.parse_args(argv)
    try:
        result = compare(args.first, args.second, args.confidence)
    except (CliError, ValueError, OSError) as error:
        print(f"[FAIL] {error}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2) if args.json else as_table(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
