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

- The runs' stop photos' brightness is compared: far apart, it says so, since day set against night does not say how good the twin's looks are. Night runs of the robot want the twin's night lighting (`LIGHTING=night VISUAL=shell`: the only visual layer that takes light).
- Pair like with like. In November the office is light by 06:00 (dawn through the windows); a 22:00 run is night. Set the night twin (`LIGHTING=night VISUAL=shell`) against a 22:00 run with another 22:00 run as the ruler: against 06:00, on 2026-11-12, its stop photos came to 0.12-0.43 of the real sharpness, against 22:00 0.32-0.50.
- The ruler's age matters: the office changes from day to day (chairs, boxes), so a ruler from days before is lenient and one from the same night strict. The same twin run came to a lidar ratio of 3.66 with a ruler 8 hours from the real run, 0.92 with one 2 days from it. Take a ruler as far from the real run as the runs the twin's walls were made from.
- Two real runs that see about the same are a ruler of about 0 (under 0.2 %): no ratio is worked out, and the page says so.
- Sharpness says how much fine detail the twin's look has. On 2026-11-12 the twin's was a third of the real robot's whatever the resolution (the real photos brought down to the twin's 640 x 360 first), the contrast (evened out) or the real camera's noise (removed): its floor is a photo projected at 1 cm a pixel, where the real camera sees the wood's grain, and its walls are photos on the map's cells, with no furniture of its own.
- The twin drives its own way with its own navigation, so the lidar sees a little of different places. For the lidar on exactly the real run's way, office_twin's `lidar_gap.py` replays a real run's track in the twin.

## Twin sync

**Patrol > Twin sync** shows the robot's front camera and the twin's side by side while the twin stands wherever the robot stands: drive the robot (or let it patrol) and both views move together. It is for seeing at a glance where the twin looks like the office and where it does not, from the robot's own point of view.

- **Start the twin** runs `twin_up` from `[sim2real]` (novacarter-agent-sim's `twin.sh sync`): the Isaac container if it is down, the scene with `FOLLOW_UDP` (the robot is put at each pose it is sent, standing still; nothing drives it), its camera relays and cockpit, and `twin_mirror.py`, which reads this cockpit's state messages and sends the robot's map pose to the twin, up to 15 times a second. Isaac takes 2 to 3 minutes. **Stop the twin** runs `twin_down`. Without the two commands the tab only shows the robot.
- The twin's camera comes through this server (`/api/twin/stream/<camera>`, from `twin_url`, after a login like the rest), so the page needs nothing else.
- Only the daytime scene looks alike (the 3DGRUT scene was photographed by day). Isaac uses the graphics card: stop the twin when done.
- Next (not built yet): before a move, run it in the twin first and say whether it got there (it only tells, it never holds the robot back).
