# Setting the office twin against the real robot

The office twin (novacarter-agent-sim `scripts/office_twin/`) is the office in Isaac Sim with a simulated Kachaka Pro, driven by a second cockpit through the ros2 adapter. When both have run the same patrol route, **Patrol › Twin** sets the twin's run against the real robot's (code: `amr_cockpit/sim2real.py`), as NovaCarterAgent `docs/SIM2REAL_PLAN.md` 4.2 measures the gap between them.

Every measure has a ruler: how far another real run of the route is from the same real run. The ratio, twin over ruler, says how close the twin comes: near 1, the twin is as close to the real run as another real run is. 1.5 or less is the plan's target and shows green.

## Setting it up

In `cockpit.toml`, the twin's cockpit's data folder (relative to the file):

```toml
[sim2real]
twin_data = "../../forward-looking/novacarter-agent-sim/assets/office/cockpit/data"
```

The page then lists the twin's finished runs of routes this cockpit has. Pick the real run, the twin's, and another real run as the ruler (by default the latest real run, the one before it, and the twin's latest), and **Compare**. It takes about half a minute; reports are kept in `data/sim2real/`.

Everything is set side by side in the frame of the map the real run ran on. The ruler, if it ran on an older drawing of the map, is moved over by the moves someone confirmed between them (`maps.py`); the twin's run by the kept map whose grid the twin's map has (the drawing it was built from: on 2026-11-16 the map was drawn again 1.4 m over, and the twin is in the old frame), then those moves, as twin sync does. Its lidar, way, track and stops are moved (`Run.moved`), where shelves stand is moved into that frame too, and the report's map is the real run's. Runs on maps never lined up are refused (`maps_apart`), as is a twin built from a map this cockpit never had.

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

- **Start the twin** runs `twin_up` from `[sim2real]` (novacarter-agent-sim's `twin.sh up`): the Isaac container if it is down, the scene taking poses on `FOLLOW_UDP`, Nav2, its camera relays and its own cockpit (`twin_url`). Isaac takes 2 to 3 minutes. **Stop the twin** runs `twin_down`. Without the two commands the tab only shows the robot.
- While this tab is open and no dry run has the twin, this server sends the robot's map pose to the scene (`twin_follow`, UDP, 15 times a second); the twin stands where it is put and nothing drives it until the poses stop (`twin_sync.py`). Only while the tab is open: otherwise the twin is free for a patrol run of its own (novacarter-agent-sim's `twin.sh patrol`, for Patrol > Twin).
- **The twin's frame.** The twin is built from the map as it was drawn then; on 2026-11-16 the map was drawn again 1.4 m and 1.8 degrees over. Its own cockpit's map has the cells, origin and size of the drawing it was built from; the server finds that drawing among the maps it kept and follows the moves confirmed since (`maps.py`), so poses, goals, zones and the twin's way all go through that move (`GET /api/twin/frame`; novacarter-agent-sim's `twin_patrol.py` uses it too). A twin built from a map this server never had is refused rather than guessed at.
- The twin's camera comes through this server (`/api/twin/stream/<camera>`, from `twin_url`, after a login like the rest), so the page needs nothing else.
- Only the daytime scene looks alike (the 3DGRUT scene was photographed by day). Isaac uses the graphics card: stop the twin when done.

## Dry runs

**Try on the twin first** (the map card) turns Go, Go here and Home into dry runs; **Try on the twin** on a patrol route does the same for the route. A dry run (`dry_run.py`):

1. starts the twin if it is down (`twin_up`; it then goes down by itself after 10 minutes unused, unless someone started it from Patrol > Twin sync or has that tab open);
2. puts the twin where the real robot stands (a robot on its dock: at the twin's place "home", where the twin sets off from just ahead of where its dock would be; put at the real dock in the twin's frame, Nav2 saw a collision ahead and would not drive) and gives the twin's cockpit the keep-out zones, moved into its frame;
3. drives the twin leg by leg the way this cockpit plans for the real robot: to the point, the place or home, or to a patrol route's stops one after another (at saved places: where the robot keeps them now) and then home. Each leg is planned here, on this map with its zones, and goes to the twin's cockpit as `goto_pose` with the way's bends as points to pass (`via`, more than 25 cm off straight and at least a metre from either end); between them the twin's cockpit plans on its own map and Nav2 drives. Each point sent (a bend, a goal) is moved to the nearest spot at least 25 cm from the walls on the twin's map, by 60 cm at most (`TwinSync.clear_near`): by the dock, where the two maps place things 0.24 m apart, a bend of the robot's way sat in a wall on the twin's map and the twin found no way to it. A bend with no room near it is passed by; a goal with none is "no floor on the twin's map". A leg the twin gives up driving (stuck, refused, stopped short; not one with no way) is planned again from where the twin stands and tried once more, and the page says which legs took a second try: in narrow spots (the way out of the dock, the meeting room's door) the twin's Nav2 now and then saw a collision ahead and gave up where the robot drives through, and passed on another try. Planning on its older map by itself, the twin went to the meeting room drawn on 2026-11-16 east through the desks, where the real robot goes in by the door, and stuck. A goal in a zone or with no way on this map is said at once, as the real cockpit would; a goal where the twin's map has no floor too;
4. shows how it goes: the twin in purple on the maps with its way, its front camera in the banner, then whether it got there (a patrol: each stop and the way home, a stop not reached skipped as a patrol would, and why), why not (a goal in a zone, no way, no floor on the twin's map there, the twin's map with no way along the robot's, stopped short or stuck), how far and how long.

It only tells. Nothing starts on the real robot afterwards, and nothing is held back: **Go like this** (or **Go anyway**) sends the real robot the same way when someone presses it. The banner stays until closed or for 10 minutes. `POST /api/dry-run` starts one (`DryRunRequest`), `DELETE /api/dry-run` stops it or puts it away; the state message carries it (`dry_run`).

What a dry run catches is what the way runs into: keep-out zones, no way through, a saved place gone stale, a corner too tight, a stop that cannot be reached. It does not catch everything the real drive could meet: the twin's walls are the older drawing's, voted from earlier patrols, and the twin drives with Nav2 where the robot uses its own navigation. It needs the machine to itself: with other Isaac work running flat out (load 32, the twin at 0.55 of real time) the twin turned on the spot in the narrow way out of the dock and was given up as stuck; with the machine idle the same leg passed three times out of three.
