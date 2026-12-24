# Measures, calibration, and limits

## What the bundled script reports

A vehicle is measured if the time it *wanted* to depart is at or after `--warmup` and before
`--measure-until`. This keeps vehicles that were held outside the network.

| Column | Meaning |
|---|---|
| `mean_travel_time_s` | Time inside the network (`duration`) |
| `mean_time_loss_s` | Time lost by driving below the desired speed (`timeLoss`) |
| `mean_depart_delay_s` | Time held outside the network before entering (`departDelay`) |
| `mean_total_delay_s` | `mean_time_loss_s` + `mean_depart_delay_s` |
| `mean_waiting_time_s` | Time spent almost stopped, at 0.1 m/s or less (`waitingTime`) |
| `mean_total_queue_m` | Queue length summed over all lanes, averaged over time |
| `max_lane_queue_m` | Longest queue on any single lane at any step |
| `unfinished` | Entered, but had not arrived at `--end` |
| `never_inserted` | Never entered the network |
| `teleports`, `collisions` | Totals for the whole run, not only the measured period |

For unfinished and never-inserted vehicles, delay is counted up to `--end`. The true delay is
larger, so averages that include them are too low.

Queues come from `--queue-output`, which measures from the junction to the last vehicle that
is queued. A queue cannot be longer than its lane: if `max_lane_queue_m` is close to a lane's
length, the queue has spilled back and the number is too small.

## What SUMO delay is not

- `timeLoss` includes slowing for curves, turns, and other cars. It is not Highway Capacity
  Manual control delay, so do not look up a level of service from it without saying how you
  converted it.
- These columns average over the whole network. A side street can get much worse while the
  average barely moves. For a street redesign, also report results by movement: group the
  `tripinfo` rows by flow, which is the part of the vehicle `id` before the last dot.

## Detectors

Use a lane-area detector for the queue on one approach:

```xml
<additional>
    <laneAreaDetector id="q_W_J1" lane="W_J1_0" pos="0" endPos="-0.1"
                      period="300" file="q_W_J1.xml"/>
</additional>
```

Pass the file to `run_replications.py --additional`. SUMO writes `q_W_J1.xml` next to the
additional file, and each seed overwrites the last one. Look for `maxJamLengthInMeters`.

## Calibration

1. Match the counts first, then travel times, then queues.
2. Change only a few driver settings, such as `tau`, `minGap`, `speedFactor`, and `sigma`, and
   write down each change.
3. Keep some field data back, and check the model against it.
4. Freeze the settings before testing any redesign.

For hourly volumes, the GEH statistic compares a modeled flow M with a count C:

```python
from math import sqrt

def geh(modeled, counted):
    return sqrt(2 * (modeled - counted) ** 2 / (modeled + counted))
```

Many agencies ask for a GEH below 5 on most links. Check the rule for the agency you are
working with.

## Limits to state in a report

- The interval covers random variation between seeds only. It does not cover wrong demand,
  driver settings, or signal timing.
- Demand is fixed. Drivers do not change their trip, time, or mode because of the redesign.
- SUMO vehicles avoid collisions by design, so a run without collisions is not evidence of
  safety. Surrogate measures from the SSM device can compare designs, but they do not count
  crashes.
- Walking, cycling, parking, and bus stops are missing unless you add them. They are often the
  reason for a road diet.

## Sources

- [SUMO user documentation](https://sumo.dlr.de/docs/index.html)
- [TripInfo output](https://sumo.dlr.de/docs/Simulation/Output/TripInfo.html)
- [Queue output](https://sumo.dlr.de/docs/Simulation/Output/QueueOutput.html)
- [netconvert](https://sumo.dlr.de/docs/netconvert.html)
- [TraCI](https://sumo.dlr.de/docs/TraCI.html)
- Lopez, P. A., et al. (2018). Microscopic Traffic Simulation using SUMO. *IEEE Intelligent
  Transportation Systems Conference (ITSC)*, 2575-2582.
  [doi:10.1109/ITSC.2018.8569938](https://doi.org/10.1109/ITSC.2018.8569938)

SUMO is licensed under EPL-2.0. This skill contains no SUMO code.
