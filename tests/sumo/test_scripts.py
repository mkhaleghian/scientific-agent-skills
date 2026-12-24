#!/usr/bin/env python3
"""Tests for the SUMO skill scripts. Runs with `tests/run_all.py --isolated sumo`."""

from __future__ import annotations

import csv
import math
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

import skill_contract

SKILL_ROOT = Path(__file__).resolve().parents[2] / "skills" / "sumo"
ASSETS = SKILL_ROOT / "assets" / "road-diet"
sys.path.insert(0, str(SKILL_ROOT / "scripts"))

import compare_scenarios  # noqa: E402
import run_replications  # noqa: E402

CliHelpTests = skill_contract.cli.help_test_case(SKILL_ROOT)


def find(name: str) -> str | None:
    return shutil.which(name) or shutil.which(name, path=str(Path(sys.executable).parent))


needs_sumo = pytest.mark.skipif(
    not (find("sumo") and find("netconvert")), reason="needs eclipse-sumo"
)


# --- seeds and files, no SUMO needed ---------------------------------------


def test_parse_seeds():
    assert run_replications.parse_seeds("1-3,8") == [1, 2, 3, 8]


@pytest.mark.parametrize("text", ["", "a", "3-1", "1,1", "1-5000"])
def test_parse_seeds_rejects_bad_input(text):
    with pytest.raises(run_replications.CliError):
        run_replications.parse_seeds(text)


def trip(vehicle, depart, delay, arrival, loss, vaporized=""):
    return (
        f'<tripinfo id="{vehicle}" depart="{depart}" departDelay="{delay}" '
        f'arrival="{arrival}" duration="50" timeLoss="{loss}" waitingTime="5" '
        f'vaporized="{vaporized}"/>'
    )


def test_trips_are_selected_by_intended_departure(tmp_path):
    path = tmp_path / "trips.xml"
    rows = [
        trip("warmup", 99, 0, 150, 1000),
        trip("done", 100, 0, 150, 10),
        # Wanted to leave at 150, but was held outside until after the window.
        trip("held", 250, 100, 300, 20),
        trip("driving", 180, 0, -1, 30),
        # Wanted to leave at 400 - 210 = 190 and never got in.
        trip("never", -1, 210, -1, 0, "end"),
        trip("late", 200, 0, 260, 1000),
    ]
    path.write_text("<tripinfos>" + "".join(rows) + "</tripinfos>", encoding="utf-8")
    result = run_replications.read_trips(path, end=400, warmup=100, until=200)
    assert result["vehicles"] == 4
    assert result["completed"] == 2
    assert result["unfinished"] == 1
    assert result["never_inserted"] == 1
    assert result["mean_time_loss_s"] == pytest.approx(15)
    assert result["mean_depart_delay_s"] == pytest.approx(77.5)
    assert result["mean_total_delay_s"] == pytest.approx(92.5)


def test_queues_use_only_the_measured_period(tmp_path):
    path = tmp_path / "queues.xml"
    steps = {0: (99, 99), 10: (10, 20), 11: (0, 40), 12: (99, 99)}
    body = "".join(
        f'<data timestep="{time}"><lanes>'
        + "".join(f'<lane id="l{i}" queueing_length="{q}"/>' for i, q in enumerate(qs))
        + "</lanes></data>"
        for time, qs in steps.items()
    )
    path.write_text(f"<queue-export>{body}</queue-export>", encoding="utf-8")
    result = run_replications.read_queues(path, warmup=10, until=12)
    assert result == {"mean_total_queue_m": 35.0, "max_lane_queue_m": 40.0}


# --- comparison, no SUMO needed --------------------------------------------


@pytest.mark.parametrize(
    "df,expected", [(1, 12.7062), (2, 4.3027), (4, 2.7764), (9, 2.2622), (199, 1.9720)]
)
def test_t_quantile_matches_published_table(df, expected):
    assert compare_scenarios.t_quantile(0.975, df) == pytest.approx(expected, abs=1e-4)


def write_csv(path, label, delays, **extra):
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, run_replications.FIELDS)
        writer.writeheader()
        for seed, delay in enumerate(delays, start=1):
            row = dict.fromkeys(run_replications.FIELDS, 0)
            row |= {"label": label, "seed": seed, "vehicles": 10}
            row |= {"mean_total_delay_s": delay} | extra
            writer.writerow(row)
    return path


def test_compare_uses_paired_differences(tmp_path):
    first = write_csv(tmp_path / "a.csv", "a", [10, 50, 90])
    second = write_csv(tmp_path / "b.csv", "b", [11, 52, 93])
    result = compare_scenarios.compare(first, second, 0.95)
    metric = result["metrics"]["mean_total_delay_s"]
    half = 4.302653 * 1.0 / math.sqrt(3)
    assert metric["difference"] == pytest.approx(2)
    assert metric["low"] == pytest.approx(2 - half, abs=1e-4)
    assert metric["high"] == pytest.approx(2 + half, abs=1e-4)


def test_compare_warns_about_unmatched_and_stuck_vehicles(tmp_path):
    first = write_csv(tmp_path / "a.csv", "a", [1, 2])
    second = write_csv(
        tmp_path / "b.csv", "b", [1, 2], vehicles=9, never_inserted=3, teleports=1
    )
    text = compare_scenarios.as_table(compare_scenarios.compare(first, second, 0.95))
    assert "demand is not matched" in text
    assert "6 vehicles did not finish" in text
    assert "2 teleports" in text


def test_compare_rejects_different_seeds_and_single_seed(tmp_path):
    one = write_csv(tmp_path / "a.csv", "a", [1])
    two = write_csv(tmp_path / "b.csv", "b", [1, 2])
    with pytest.raises(compare_scenarios.CliError, match="same seeds"):
        compare_scenarios.compare(one, two, 0.95)
    with pytest.raises(compare_scenarios.CliError, match="at least 2"):
        compare_scenarios.compare(one, one, 0.95)


# --- real SUMO runs ----------------------------------------------------------


@pytest.fixture(scope="module")
def networks(tmp_path_factory):
    folder = tmp_path_factory.mktemp("networks")
    paths = {}
    for design in ("baseline", "road-diet"):
        paths[design] = folder / f"{design}.net.xml"
        subprocess.run(
            [
                find("netconvert"),
                "--node-files", str(ASSETS / "corridor.nod.xml"),
                "--edge-files", str(ASSETS / f"{design}.edg.xml"),
                "--no-turnarounds", "true",
                "--output-file", str(paths[design]),
            ],
            check=True, capture_output=True, timeout=60,
        )  # fmt: skip
    return paths


def replicate(net, out, *extra):
    return run_replications.main(
        [
            "--net", str(net), "--routes", str(ASSETS / "demand.rou.xml"),
            "--label", out.stem, "--out", str(out), *extra,
        ]
    )  # fmt: skip


def rows_of(path):
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


@needs_sumo
def test_measures_match_sumo_own_statistics(networks, tmp_path):
    """With no warm-up and every trip finished, SUMO's averages must agree."""
    out = tmp_path / "all.csv"
    window = ["--warmup", "0", "--measure-until", "4200", "--end", "7200"]
    assert replicate(networks["baseline"], out, "--seeds", "1", *window) == 0
    (row,) = rows_of(out)
    stats = tmp_path / "stats.xml"
    subprocess.run(
        [
            find("sumo"), "-n", str(networks["baseline"]),
            "-r", str(ASSETS / "demand.rou.xml"), "--seed", "1", "--end", "7200",
            "--tripinfo-output", str(tmp_path / "trips.xml"),
            "--statistic-output", str(stats), "--no-step-log", "true",
        ],
        check=True, capture_output=True, timeout=120,
    )  # fmt: skip
    truth = ET.parse(stats).getroot().find("vehicleTripStatistics")
    assert int(row["vehicles"]) == int(truth.get("count"))
    for column, name in (
        ("mean_travel_time_s", "duration"),
        ("mean_time_loss_s", "timeLoss"),
        ("mean_depart_delay_s", "departDelay"),
        ("mean_waiting_time_s", "waitingTime"),
    ):
        assert float(row[column]) == pytest.approx(float(truth.get(name)), abs=0.006)


@needs_sumo
def test_road_diet_example(networks, tmp_path, capsys):
    window = ["--warmup", "600", "--measure-until", "4200", "--end", "7200"]
    for design, net in networks.items():
        assert replicate(net, tmp_path / f"{design}.csv", "--seeds", "1-3", *window) == 0
    files = [tmp_path / "baseline.csv", tmp_path / "road-diet.csv"]
    result = compare_scenarios.compare(*files, 0.95)
    assert result["warnings"] == []  # same vehicles, all finished, no teleports
    assert result["metrics"]["mean_total_delay_s"]["low"] > 0
    # Same seed, same result.
    again = tmp_path / "again.csv"
    assert replicate(networks["baseline"], again, "--seeds", "1-3", *window) == 0
    columns = [c for c in run_replications.FIELDS if c != "label"]
    first, second = rows_of(files[0]), rows_of(again)
    assert [[r[c] for c in columns] for r in first] == [
        [r[c] for c in columns] for r in second
    ]


@needs_sumo
def test_overload_is_reported_not_hidden(networks, tmp_path, capsys):
    out = tmp_path / "over.csv"
    code = replicate(
        networks["road-diet"], out, "--seeds", "1", "--scale", "2.5",
        "--warmup", "600", "--measure-until", "4200", "--end", "4200",
    )  # fmt: skip
    assert code == 0
    (row,) = rows_of(out)
    assert int(row["never_inserted"]) > 1000
    assert float(row["mean_total_delay_s"]) > 3 * float(row["mean_time_loss_s"])
    assert "did not finish" in capsys.readouterr().err


@needs_sumo
def test_sumo_errors_are_shown(networks, tmp_path, capsys):
    routes = tmp_path / "bad.rou.xml"
    routes.write_text(
        '<routes><trip id="x" depart="0" from="nowhere" to="J3_E"/></routes>',
        encoding="utf-8",
    )
    code = run_replications.main(
        [
            "--net", str(networks["baseline"]), "--routes", str(routes),
            "--label", "bad", "--seeds", "1", "--warmup", "0",
            "--measure-until", "10", "--end", "10", "--out", str(tmp_path / "bad.csv"),
        ]
    )  # fmt: skip
    assert code == 1
    assert "nowhere" in capsys.readouterr().err
