# Setting the office twin against the real robot

The office twin (novacarter-agent-sim `scripts/office_twin/`) is the office in Isaac Sim with a simulated Kachaka Pro, driven by a second cockpit through the ros2 adapter. When both have run the same patrol route, **Patrol › Twin** sets the twin's run against the real robot's (code: `amr_cockpit/sim2real.py`), as NovaCarterAgent `docs/SIM2REAL_PLAN.md` 4.2 measures the gap between them.

Every measure has a ruler: how far another real run of the route is from the same real run. The ratio, twin over ruler, says how close the twin comes: near 1, the twin is as close to the real run as another real run is. 1.5 or less is the plan's target and shows green.

## Setting it up

In `cockpit.toml`, the twin's cockpit's data folder (relative to the file):

```toml
[sim2real]
twin_data = "../novacarter-agent-sim/assets/office/cockpit/data"
```

The page then lists the twin's finished runs of routes this cockpit has. Pick the real run, the twin's, and another real run as the ruler (by default the latest real run, the one before it, and the twin's latest), and **Compare**. It takes about half a minute; reports are kept in `data/sim2real/`.

## What it measures

| Measure | How |
|---|---|
| Lidar gap ratio | The cells one run found occupied where the other saw the floor clear, with nothing occupied within 10 cm (the patrol's "new", both ways round, every cell), as a share of the cells either found occupied within reach of the real run's way. Cells within 0.5 m of where a shelf stands or goes home are left out: the robot moves its shelves about |
| Look gap ratio | Along the way, each twin frame against the real frame of the same camera taken from about the same pose (25 cm, 10°, as the patrol pairs frames), at most 80 pairs: the share of patches unlike every patch near them (DINOv2 small, similarity under 0.4) |
| Each stop | When it was reached after setting off (real, twin, ruler); how far from where the real robot stood and which way it faced; its photo's look gap and sharpness (variance of the Laplacian, twin over real) |
| Where they differ most | The lidar's differing cells in groups, the biggest first (only the twin found something, or only the real robot), and the views along the way that look least alike, with both photos |

The map shows both ways, the differing places and the stops.

## Reading it

- The runs' stop photos' brightness is compared: far apart, it says so, since day set against night does not say how good the twin's looks are. Night runs of the robot want the twin's night lighting (`LIGHTING=night`).
- Two real runs that see the same are a ruler of 0: no ratio can be worked out, and the page says so.
- The twin drives its own way with its own navigation, so the lidar sees a little of different places. For the lidar on exactly the real run's way, office_twin's `lidar_gap.py` replays a real run's track in the twin.
