# A twin of the robot (experimental)

A twin is a simulated copy of the robot in a simulated copy of its place, run by a second AMR Cockpit. With one set up, the cockpit can:

- **Twin sync**: show the robot's camera and the twin's side by side, the twin standing wherever the robot stands.
- **Try on the twin first**: drive a move or a patrol route on the twin before the robot, the way the cockpit would send the robot, and say whether it got there.
- **Patrol › Twin**: set the twin's run of a patrol route against the real robot's, measure by measure.

What the twin runs in is up to you: Isaac Sim, Gazebo or any ROS 2 simulator driven through the `ros2` adapter, or the cockpit's own simulated robot (below). The cockpit only talks to the twin's cockpit, so any simulator works that a cockpit can drive.

## Try it with the simulated robot

`examples/mock_twin/` runs a second cockpit with a second simulated robot as the twin, with no simulator to install. In `cockpit.toml`:

```toml
[sim2real]
twin_url = "http://127.0.0.1:8974"
twin_up = ["examples/mock_twin/up.sh"]      # relative to this file: give the full path if it is elsewhere
twin_down = ["examples/mock_twin/down.sh"]
twin_follow = "127.0.0.1:8975"
```

From a source checkout, run the cockpit with `AMR_COCKPIT="python -m amr_cockpit"` set, so `up.sh` starts the twin the same way. Then open **Patrol › Twin sync** and **Start the twin**: drive the robot and the twin follows; turn on **Try on the twin first** on the map card and Go drives the twin instead.

Both simulated robots are in the same office, so the twin looks exactly like the robot: it shows how the parts fit together, not how close a simulation comes to a real place.

## The twin's side

A twin is anything that does these four things:

| | What the cockpit expects |
|---|---|
| A cockpit of its own | An AMR Cockpit driving the simulated robot, at `twin_url`, open to this cockpit without signing in (its `allow_networks` includes this machine). Its map has the same cells, origin and size as a map this cockpit has had (see The twin's frame), and it has a saved place `home` where the twin sets off |
| Starting and stopping | `twin_up` starts the simulator and the twin's cockpit and returns once that cockpit answers; `twin_down` stops them. Both are any command, run with this cockpit's working folder; a command that exits with an error shows its last lines on the page |
| Taking poses | A UDP port (`twin_follow`) where each datagram `{"x": 1.0, "y": 2.0, "yaw": 0.5}` (metres and radians, in the twin's map frame) puts the robot there, standing still. Once poses stop coming for about a second, it drives again as it is told. The simulated robot does this with `follow_udp` under `[robot.mock]` |
| Its records | For Patrol › Twin only: the twin's cockpit's data folder (`twin_data`), where its patrol runs are kept as any cockpit keeps them |

To drive a patrol route on the twin for Patrol › Twin, start it on the twin's cockpit as on any cockpit (`patrol_start` over its WebSocket), with the route's stops moved into the twin's frame (`GET /api/twin/frame` on this cockpit gives the move).

## Twin sync

**Patrol › Twin sync** shows the robot's front camera and the twin's side by side while the twin stands wherever the robot stands: drive the robot (or let it patrol) and both views move together. It is for seeing at a glance where the twin looks like the place and where it does not, from the robot's own point of view.

- **Start the twin** runs `twin_up`; **Stop the twin** runs `twin_down`. Without the two commands the tab only shows the robot.
- While this tab is open and no dry run has the twin, this server sends the robot's map pose to `twin_follow` 15 times a second (`twin_sync.py`). Only while the tab is open: otherwise the twin is free to drive a patrol run of its own.
- **The twin's frame.** A twin is often built from an older drawing of the map, and the map drawn again later sits a little over. The twin's cockpit's map has the cells, origin and size of the drawing it was built from; this server finds that drawing among the maps it kept and follows the moves confirmed since (`maps.py`), so poses, goals, zones and the twin's way all go through that move (`GET /api/twin/frame`). A twin built from a map this server never had is refused rather than guessed at.
- The twin's camera comes through this server (`/api/twin/stream/<camera>`, from `twin_url`, after a login like the rest), so the page needs nothing else.
- A simulator that renders with the graphics card keeps it busy while the twin is up: stop the twin when done.

## Dry runs

**Try on the twin first** (the map card) turns Go, Go here and Home into dry runs; **Try on the twin** on a patrol route does the same for the route. A dry run (`dry_run.py`):

1. starts the twin if it is down (`twin_up`; it then goes down by itself after 10 minutes unused, unless someone started it from Patrol › Twin sync or has that tab open);
2. puts the twin where the real robot stands (a robot on its dock: at the twin's place `home`, as a simulated dock can stop the twin's navigation from driving off it) and gives the twin's cockpit the keep-out zones, moved into its frame;
3. drives the twin leg by leg the way this cockpit plans for the real robot: to the point, the place or home, or to a patrol route's stops one after another (at saved places: where the robot keeps them now) and then home. Each leg is planned here, on this map with its zones, and goes to the twin's cockpit as `goto_pose` with the way's bends as points to pass (`via`, more than 25 cm off straight and at least a metre from either end). Each point sent is moved to the nearest spot at least 25 cm from the walls on the twin's map, by 60 cm at most (`TwinSync.clear_near`), since two drawings of a map place walls a little apart. A bend with no room near it is passed by; a goal with none is "no floor on the twin's map". A leg the twin gives up driving (stuck, refused, stopped short; not one with no way) is planned again from where the twin stands and tried once more, and the page says which legs took a second try. A goal in a zone or with no way on this map is said at once, as the real cockpit would; a goal where the twin's map has no floor too;
4. shows how it goes: the twin in purple on the maps with its way, its front camera in the banner, then whether it got there (a patrol: each stop and the way home, a stop not reached skipped as a patrol would, and why), why not, how far and how long.

It only tells. Nothing starts on the real robot afterwards, and nothing is held back: **Go like this** (or **Go anyway**) sends the real robot the same way when someone presses it. The banner stays until closed or for 10 minutes. `POST /api/dry-run` starts one (`DryRunRequest`), `DELETE /api/dry-run` stops it or puts it away; the state message carries it (`dry_run`).

What a dry run catches is what the way runs into: keep-out zones, no way through, a saved place gone stale, a corner too tight, a stop that cannot be reached. It does not catch everything the real drive could meet: the twin's walls are only as recent as its map, and its navigation may not be the robot's. A simulator running slower than real time (on a busy machine) can make the twin's navigation give up where the robot drives through.

## Setting the twin's runs against the real robot's

When both have run the same patrol route, **Patrol › Twin** sets the twin's run against the real robot's (`amr_cockpit/sim2real.py`). Set where the twin's cockpit keeps its records:

```toml
[sim2real]
twin_data = "path/to/the/twin/cockpit/data"   # relative to this file
```

The page then lists the twin's finished runs of routes this cockpit has. Pick the real run, the twin's, and another real run as the ruler (by default the latest real run, the one before it, and the twin's latest), and **Compare**. It takes about half a minute; reports are kept in `data/sim2real/`.

Every measure has a ruler: how far another real run of the route is from the same real run. The ratio, twin over ruler, says how close the twin comes: near 1, the twin is as close to the real run as another real run is. 1.5 or less shows green.

Everything is set side by side in the frame of the map the real run ran on. The ruler, if it ran on an older drawing of the map, is moved over by the moves someone confirmed between them (`maps.py`); the twin's run by the kept map whose grid the twin's map has, then those moves, as twin sync does. Its lidar, way, track and stops are moved (`Run.moved`), where shelves stand is moved into that frame too, and the report's map is the real run's. Runs on maps never lined up are refused (`maps_apart`), as is a twin built from a map this cockpit never had.

### What it measures

| Measure | How |
|---|---|
| Lidar gap ratio | The cells one run found occupied where the other saw the floor clear, with nothing occupied within 10 cm (the patrol's "new", both ways round, every cell), as a share of the cells either found occupied within reach of the real run's way. Cells within 0.5 m of where a shelf stands or goes home are left out: the robot moves its shelves about |
| Look gap ratio | Along the way, each twin frame against the real frame of the same camera taken from about the same pose (25 cm, 10°, as the patrol pairs frames), at most 80 pairs: the share of patches unlike every patch near them (the optional look model, DINOv2 small, similarity under 0.4) |
| Each stop | When it was reached after setting off (real, twin, ruler); how far from where the real robot stood and which way it faced; its photo's look gap and sharpness (variance of the Laplacian, twin over real) |
| Where they differ most | The lidar's differing cells in groups, the biggest first (only the twin found something, or only the real robot), and the views along the way that look least alike, with both photos |

The map shows both ways, the differing places and the stops.

### Reading it

- The runs' stop photos' brightness is compared: far apart, it says so, since day set against night does not say how good the twin's looks are. Pair like with like: a night run of the robot against a twin lit for night, with another night run as the ruler.
- The ruler's age matters: a place changes from day to day (chairs, boxes), so a ruler from days before is lenient and one from the same night strict. Take a ruler as far from the real run as the runs the twin's walls were made from.
- Two real runs that see about the same are a ruler of about 0 (under 0.2 %): no ratio is worked out, and the page says so.
- Sharpness says how much fine detail the twin's look has: a floor or walls made from photos show less grain than a real camera sees, whatever the resolution.
- The twin drives its own way with its own navigation, so the lidar sees a little of different places.
