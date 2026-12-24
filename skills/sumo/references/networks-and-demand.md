# Networks and demand

Commands were run with SUMO 1.29.0 unless marked otherwise.

## Network from OpenStreetMap

Download an `.osm` file for the study area first (not tested here, because it needs network
access; `$SUMO_HOME/tools/osmGet.py` is one way). Then convert it:

```bash
netconvert --osm-files area.osm --output-file area.net.xml \
  --geometry.remove --ramps.guess --junctions.join \
  --tls.guess-signals --tls.discard-simple --tls.join \
  --keep-edges.by-vclass passenger --remove-edges.isolated
```

`--keep-edges.by-vclass passenger` drops paths, rail, and anything else cars cannot use.
Leave it out if you model walking or cycling.

OpenStreetMap is often wrong about lane counts, turn lanes, and signals. Check these against
aerial images or field notes. In OSM, `lanes` on a two-way street counts both directions, so
`lanes=4` becomes two lanes each way. Credit OpenStreetMap contributors when you publish.

## Network by hand

Small corridors are easier to write directly. See `assets/road-diet/`:

- `corridor.nod.xml` holds the junctions
- `baseline.edg.xml` and `road-diet.edg.xml` hold the streets

This edge has one through lane, and a second lane for the last 60 m before the signal:

```xml
<edge id="W_J1" from="W" to="J1" numLanes="1" speed="13.41" priority="3">
    <split pos="-60" lanes="0 1"/>
</edge>
```

Speeds are in meters per second: 30 mph is 13.41. Lane 0 is the rightmost lane. A split
creates a new edge named `W_J1.-60`, so detectors in the turn lane must use that name.

## Change lanes in an existing network

Do not edit a `.net.xml` file by hand. Export it, edit the plain files, and rebuild:

```bash
netconvert --sumo-net-file baseline.net.xml --plain-output-prefix plain
# edit numLanes in a copy of plain.edg.xml, saved as diet.edg.xml
netconvert --node-files plain.nod.xml --edge-files diet.edg.xml --output-file diet.net.xml
```

The export also writes `plain.con.xml` (lane connections) and `plain.tll.xml` (signals).
Both point to lane numbers. If you remove lanes and pass the old files, `netconvert` stops
with `Invalid lane index`. If you leave them out, it guesses new connections and **new signal
plans**. Check both, and put your real timing back.

A two-way left-turn lane in the middle of a street has no direct equivalent. Turn lanes
at the junctions are a common stand-in; say so when you use it, because mid-block left turns
into driveways are then missing.

## Demand

**From known flows.** Write one `flow` per movement and let SUMO find the route:

```xml
<flow id="eastbound" type="car" from="W_J1" to="J3_E" begin="0" end="4200"
      period="exp(0.15278)"/>
```

`exp(rate)` gives random arrivals at `rate` vehicles per second. 550 vehicles per hour is
550 / 3600 = 0.15278. With `vehsPerHour="550"`, arrivals are evenly spaced instead.

**From traffic counts.** Make many possible routes, then choose a mix that matches the
counts. `routeSampler.py` needs NumPy, and `--optimize` needs SciPy:

```bash
python "$SUMO_HOME/tools/randomTrips.py" -n baseline.net.xml -o trips.xml -r routes.rou.xml \
  -b 0 -e 3600 -p 2 --fringe-factor 10 --seed 1 --validate
python "$SUMO_HOME/tools/routeSampler.py" -r routes.rou.xml --edgedata-files counts.xml \
  --edgedata-attribute entered -o demand.rou.xml --optimize full --seed 1 \
  --mismatch-output mismatch.xml
```

```xml
<data>
    <interval id="am" begin="0" end="3600">
        <edge id="W_J1" entered="600"/>
        <edge id="E_J3" entered="580"/>
    </interval>
</data>
```

Read `mismatch.xml` afterwards. Many different route mixes can match the same counts, so a
good match does not prove that the turning movements are right.

**`randomTrips.py` alone is not demand.** It is fine for testing that a network works. Do not
draw conclusions about a real street from it.

## Same demand for every design

Compare designs with the same demand file. Edge names must then exist in every network, so
keep the names when you change lanes. If you expect drivers to avoid the new design, model it
as a separate, clearly labeled scenario with its own source.
