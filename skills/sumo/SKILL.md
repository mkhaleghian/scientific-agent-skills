---
name: sumo
description: Builds, runs, and compares road traffic simulations with Eclipse SUMO. Use for microscopic traffic simulation, road diets and other street redesigns, signal timing, corridor or intersection studies, converting OpenStreetMap to a network, creating demand from counts, TraCI control, and reporting delay, queue length, and travel time over several random seeds.
license: MIT
compatibility: Tested with Eclipse SUMO 1.29.0 (eclipse-sumo, traci, and sumolib from PyPI) on Linux with Python 3.12. Bundled scripts need only the Python standard library and the sumo executable, and make no network calls. Downloading OpenStreetMap data needs network access.
allowed-tools: Read Write Edit Bash Glob
metadata:
  version: "1.0"
  last-reviewed: "2026-12-23"
  skill-author: Mehdi Khaleghian
---

# SUMO traffic simulation

## When to use

Use this skill to model individual vehicles on a street network: compare a street
redesign with today's layout, test signal timing, study a corridor or intersection,
or control a running simulation from Python.

Do not use it to predict crashes, or to forecast how many people will change route or
travel mode. SUMO moves the demand you give it; it does not know whether that demand
is right.

## Install

```bash
uv venv --python 3.12
source .venv/bin/activate
uv pip install "eclipse-sumo==1.29.0.1" "traci==1.29.0" "sumolib==1.29.0"
sumo --version
```

SUMO's helper tools (`randomTrips.py`, `routeSampler.py`) are inside the package:

```bash
export SUMO_HOME="$(python -c 'import sumo; print(sumo.SUMO_HOME)')"
```

## Workflow

1. **Write down the question.** Name the designs, the time period, and the measures
   that decide it.
2. **Build the network** for each design. See `references/networks-and-demand.md`.
3. **Check the signals.** `netconvert` writes new signal plans when the lanes change.
   See [Signals can hide the answer](#signals-can-hide-the-answer).
4. **Create demand** once, and use the same file for every design.
5. **Compare the baseline with field data** (counts, travel times, queues) before
   testing a change. If there is no field data, say so in the results.
6. **Run several seeds** of each design with `scripts/run_replications.py`.
7. **Compare the designs seed by seed** with `scripts/compare_scenarios.py`.
8. **Report** the settings, vehicles that did not finish, teleports, and limits.

## Worked example: a road diet

`assets/road-diet/` holds a made-up corridor with three signals. The baseline has two
lanes in each direction. The road diet has one lane in each direction plus a left-turn
lane at each signal. It is not a real street, and the demand is invented.

Run these commands from the skill directory:

```bash
A=assets/road-diet
mkdir -p out

for design in baseline road-diet; do
  netconvert --node-files $A/corridor.nod.xml --edge-files $A/$design.edg.xml \
    --no-turnarounds true --output-file out/$design.net.xml
  python scripts/run_replications.py --net out/$design.net.xml \
    --routes $A/demand.rou.xml --label $design --seeds 1-10 \
    --warmup 600 --measure-until 4200 --end 7200 --out out/$design.csv
done

python scripts/compare_scenarios.py out/baseline.csv out/road-diet.csv
```

Result with SUMO 1.29.0, in seconds and meters:

| metric | baseline | road-diet | difference | 95% interval |
|---|---:|---:|---:|---|
| mean_total_delay_s | 56.5 | 86.9 | +30.4 | +28.1 to +32.7 |
| mean_total_queue_m | 164.5 | 268.3 | +103.8 | +94.8 to +112.7 |

Do not stop here. The next section shows why this result is incomplete.

## Signals can hide the answer

The two networks above do not differ only in lanes. `netconvert` gave each one its own
signal plan, and added a left-turn phase to the road diet. Neither plan was tuned for
the traffic.

Rebuilding both networks with `--tls.default-type actuated` gives:

| mean_total_delay_s | baseline | road-diet |
|---|---:|---:|
| default fixed-time signals | 56.5 | 86.9 |
| actuated signals | 19.3 | 39.3 |

In this example, changing the signals moves delay more than removing the lanes does. The
road diet with actuated signals even beats the baseline with default signals. So:

- Decide on a signal policy first: field timing in the baseline, and timing tuned to
  the same standard in every design.
- State the policy next to the results.
- Never compare a tuned design with an untuned one.

Print the plans before you compare:

```python
import sumolib

net = sumolib.net.readNet("out/road-diet.net.xml", withPrograms=True)
for signal in net.getTrafficLights():
    for name, program in signal.getPrograms().items():
        print(signal.getID(), name, [(p.duration, p.state) for p in program.getPhases()])
```

## Read the results correctly

**Vehicles can go missing.** By default, `--tripinfo-output` lists only vehicles that
arrived. When the example's road diet ran with 2.5 times the demand and stopped at 4200 s,
the default file left out 2,519 of 5,964 vehicles, and 2,297 of those had never entered the
network. An average over the rest hides the worst delays. The bundled script keeps these
vehicles and counts them.

**Waiting to enter is delay too.** `timeLoss` starts when a vehicle enters the network.
A queue that reaches the edge of the network shows up in `departDelay` instead. Use
`mean_total_delay_s`, which adds the two.

**Teleports are a warning.** SUMO moves a vehicle that has been stuck for 300 s
(`--time-to-teleport`). Any teleports mean the result needs a closer look.

**One run is not a result.** Use at least 10 seeds, and more if the interval is too wide
to decide. The same seed gives both designs the same vehicles, departure times, and
driver speeds, as long as the demand file is identical. That is why seeds are compared in
pairs.

**Let the queues clear.** Set `--end` well after the demand stops. If vehicles still do not
finish, report that instead of the average.

See `references/measures.md` for definitions and for what SUMO delay is not.

## Scripts

| Script | What it does |
|---|---|
| `scripts/run_replications.py` | Runs one design over many seeds; writes one CSV row per seed and a manifest with the SUMO version, settings, and input hashes |
| `scripts/compare_scenarios.py` | Compares two CSV files seed by seed; prints a table with Student-t intervals and warnings |

Both print `[WARN]` when vehicles did not finish or teleported. Pass those warnings on to
the user. Use `--additional` for detector or signal files, `--scale` to multiply demand,
and `--json` for machine-readable comparisons.

## Control a running simulation

Use TraCI when the simulation must react while it runs, such as a custom signal
controller. Always bound the loop and close the connection:

```python
import traci

HORIZON = 600  # seconds

traci.start(["sumo", "-n", "out/baseline.net.xml", "-r", "assets/road-diet/demand.rou.xml",
             "--seed", "1", "--no-step-log", "true"])
halted = []
try:
    while traci.simulation.getTime() < HORIZON:
        traci.simulationStep()
        halted.append(traci.edge.getLastStepHaltingNumber("W_J1"))
finally:
    traci.close()

print("most stopped vehicles on W_J1:", max(halted))
```

## Before you report

- [ ] The network was checked by eye in `sumo-gui` or `netedit`, including turn lanes.
- [ ] Signal plans were printed, and the signal policy is stated.
- [ ] The baseline was compared with field data, or the lack of it is stated.
- [ ] Demand is identical across designs, or the change is explained.
- [ ] Results cover at least 10 seeds and give intervals.
- [ ] Unfinished vehicles, never-inserted vehicles, and teleports are reported.
- [ ] The interval is described as simulation noise only. It does not cover errors in
      demand, driver behavior, or signal timing.

## References

- `references/networks-and-demand.md`: OpenStreetMap, hand-written networks, changing
  lanes, demand from counts
- `references/measures.md`: definitions, detectors, calibration, limits, and sources
