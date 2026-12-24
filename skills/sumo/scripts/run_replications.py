#!/usr/bin/env python3
"""Run one SUMO scenario over several random seeds and write one CSV row per seed.

Vehicles are measured by the time they WANTED to depart, and vehicles that never
finished or never entered the network are kept and counted. Standard library only;
needs a `sumo` executable (PATH, SUMO_HOME, or next to the Python interpreter).
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

MAX_SEEDS = 200
FIELDS = [
    "label",
    "seed",
    "vehicles",
    "completed",
    "unfinished",
    "never_inserted",
    "mean_travel_time_s",
    "mean_time_loss_s",
    "mean_depart_delay_s",
    "mean_total_delay_s",
    "mean_waiting_time_s",
    "mean_total_queue_m",
    "max_lane_queue_m",
    "teleports",
    "collisions",
]


class CliError(Exception):
    """A problem the user can fix."""


def parse_seeds(text: str) -> list[int]:
    """Parse '1-5,8' into [1, 2, 3, 4, 5, 8]."""
    seeds: list[int] = []
    for part in text.split(","):
        low, dash, high = part.strip().partition("-")
        try:
            first = int(low)
            last = int(high) if dash else first
        except ValueError as error:
            raise CliError(f"invalid seed list: {text!r}") from error
        if last < first or last - first >= MAX_SEEDS:
            raise CliError(f"invalid seed range: {part.strip()!r}")
        seeds.extend(range(first, last + 1))
    if len(set(seeds)) != len(seeds):
        raise CliError("seeds must be unique")
    if len(seeds) > MAX_SEEDS:
        raise CliError(f"at most {MAX_SEEDS} seeds")
    return seeds


def find_sumo(explicit: str | None) -> str:
    """Locate the sumo executable."""
    if explicit:
        found = shutil.which(explicit)
        if found:
            return found
        raise CliError(f"sumo executable not found: {explicit}")
    folders = [Path(sys.executable).parent]
    if os.environ.get("SUMO_HOME"):
        folders.append(Path(os.environ["SUMO_HOME"]) / "bin")
    found = shutil.which("sumo")
    for folder in folders:
        found = found or shutil.which("sumo", path=str(folder))
    if not found:
        raise CliError("sumo not found; try: uv pip install eclipse-sumo")
    return found


def read_statistics(path: Path) -> dict[str, float]:
    """Read end time, teleports and collisions from --statistic-output."""
    root = ET.parse(path).getroot()
    return {
        "end": float(root.find("performance").get("end")),
        "teleports": int(root.find("teleports").get("total")),
        "collisions": int(root.find("safety").get("collisions")),
    }


def read_trips(path: Path, end: float, warmup: float, until: float) -> dict[str, float]:
    """Summarize vehicles whose intended departure is in [warmup, until)."""
    rows = []
    completed = unfinished = never = 0
    for _, trip in ET.iterparse(path, events=("end",)):
        if trip.tag != "tripinfo":
            continue
        depart = float(trip.get("depart"))
        delay = float(trip.get("departDelay"))
        intended = (depart if depart >= 0 else end) - delay
        if warmup <= intended < until:
            if depart < 0:
                never += 1
            elif float(trip.get("arrival")) < 0 or trip.get("vaporized"):
                unfinished += 1
            else:
                completed += 1
            rows.append(
                (
                    float(trip.get("duration")),
                    float(trip.get("timeLoss")),
                    delay,
                    float(trip.get("waitingTime")),
                )
            )
        trip.clear()
    if not rows:
        raise CliError("no vehicles wanted to depart in the measurement window")
    duration, loss, delay, waiting = (statistics.fmean(c) for c in zip(*rows))
    return {
        "vehicles": len(rows),
        "completed": completed,
        "unfinished": unfinished,
        "never_inserted": never,
        "mean_travel_time_s": duration,
        "mean_time_loss_s": loss,
        "mean_depart_delay_s": delay,
        "mean_total_delay_s": loss + delay,
        "mean_waiting_time_s": waiting,
    }


def read_queues(path: Path, warmup: float, until: float) -> dict[str, float]:
    """Time-average the summed lane queues, and find the longest lane queue."""
    totals: list[float] = []
    longest = 0.0
    for _, step in ET.iterparse(path, events=("end",)):
        if step.tag != "data":
            continue
        if warmup <= float(step.get("timestep")) < until:
            lengths = [float(x.get("queueing_length")) for x in step.iter("lane")]
            totals.append(sum(lengths))
            longest = max([longest, *lengths])
        step.clear()
    if not totals:
        raise CliError("no queue data in the measurement window")
    return {
        "mean_total_queue_m": statistics.fmean(totals),
        "max_lane_queue_m": longest,
    }


def run_seed(args: argparse.Namespace, sumo: str, seed: int, folder: Path) -> dict:
    """Run SUMO once and summarize its outputs."""
    trips, stats, queues = (folder / f"{seed}.{n}.xml" for n in ("trip", "stat", "queue"))
    command = [
        sumo,
        "--net-file", str(args.net),
        "--route-files", ",".join(str(p) for p in args.routes),
        "--seed", str(seed),
        "--scale", str(args.scale),
        "--end", str(args.end),
        "--tripinfo-output", str(trips),
        "--tripinfo-output.write-unfinished", "true",
        "--tripinfo-output.write-undeparted", "true",
        "--statistic-output", str(stats),
        "--queue-output", str(queues),
        "--no-step-log", "true",
    ]  # fmt: skip
    if args.additional:
        command += ["--additional-files", ",".join(str(p) for p in args.additional)]
    result = subprocess.run(
        command, capture_output=True, text=True, timeout=args.timeout, check=False
    )
    if result.returncode != 0:
        lines = result.stderr.strip().splitlines() or ["no error message"]
        raise CliError(f"sumo failed for seed {seed}: " + " | ".join(lines[-5:]))
    info = read_statistics(stats)
    until = args.measure_until
    row = {"label": args.label, "seed": seed}
    row |= read_trips(trips, info["end"], args.warmup, until)
    row |= read_queues(queues, args.warmup, until)
    row |= {"teleports": info["teleports"], "collisions": info["collisions"]}
    return row


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--net", type=Path, required=True, help="SUMO .net.xml file")
    parser.add_argument("--routes", type=Path, nargs="+", required=True)
    parser.add_argument("--additional", type=Path, nargs="*", default=[])
    parser.add_argument("--label", required=True, help="scenario name, e.g. baseline")
    parser.add_argument("--seeds", default="1-10", help="e.g. 1-10 or 1,4,9")
    parser.add_argument("--warmup", type=float, default=600.0, help="seconds to ignore")
    parser.add_argument(
        "--measure-until", type=float, required=True,
        help="measure vehicles that want to depart before this time (s)",
    )  # fmt: skip
    parser.add_argument(
        "--end", type=float, required=True,
        help="stop time (s); leave time after demand ends so trips can finish",
    )  # fmt: skip
    parser.add_argument("--scale", type=float, default=1.0, help="demand multiplier")
    parser.add_argument("--timeout", type=float, default=600.0, help="seconds per run")
    parser.add_argument("--sumo", help="sumo executable, if not on PATH")
    parser.add_argument("--out", type=Path, required=True, help="CSV file to write")
    return parser


def run(args: argparse.Namespace) -> list[dict]:
    if not 0 <= args.warmup < args.measure_until <= args.end:
        raise CliError("need 0 <= warmup < measure-until <= end")
    if args.scale <= 0:
        raise CliError("scale must be positive")
    inputs = [args.net, *args.routes, *args.additional]
    for path in inputs:
        if not path.is_file():
            raise CliError(f"file not found: {path}")
    seeds = parse_seeds(args.seeds)
    sumo = find_sumo(args.sumo)
    version = subprocess.run(
        [sumo, "--version"], capture_output=True, text=True, timeout=60, check=False
    ).stdout.splitlines()[0]
    rows = []
    with tempfile.TemporaryDirectory() as folder:
        for seed in seeds:
            rows.append(run_seed(args, sumo, seed, Path(folder)))
            print(f"[OK] {args.label} seed {seed}", file=sys.stderr)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, FIELDS)
        writer.writeheader()
        for row in rows:
            writer.writerow(
                {k: round(v, 4) if isinstance(v, float) else v for k, v in row.items()}
            )
    manifest = {
        "sumo": version,
        "label": args.label,
        "seeds": seeds,
        "warmup": args.warmup,
        "measure_until": args.measure_until,
        "end": args.end,
        "scale": args.scale,
        "inputs": {p.name: digest(p) for p in inputs},
    }
    args.out.with_suffix(".manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )
    return rows


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        rows = run(args)
    except (CliError, ET.ParseError, subprocess.TimeoutExpired, OSError) as error:
        print(f"[FAIL] {error}", file=sys.stderr)
        return 1
    stuck = sum(r["unfinished"] + r["never_inserted"] for r in rows)
    if stuck:
        print(
            f"[WARN] {stuck} vehicles did not finish; their delays are cut off at "
            "--end, so means are too low. Raise --end or report the overload.",
            file=sys.stderr,
        )
    if any(r["teleports"] for r in rows):
        print("[WARN] SUMO teleported vehicles; look for gridlock.", file=sys.stderr)
    print(f"[OK] wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
