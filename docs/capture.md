# Capture runs

A capture run drives a patrol route only to photograph it, for a 3D reconstruction of what the robot sees (for example the visual layer of a simulated copy of the place). Code: `amr_cockpit/capture.py`; the page: Patrol › Capture. Capture plans, which lay out where a run turns and which ways it drives, and when it sets off, are described in [capture-plans.md](capture-plans.md).

## Driving one

- Pick a route, adjust the settings and check the estimate, then **Start capture**. Only whoever drives can start one, and not during a patrol. A scheduled patrol waits until it is over.
- **End capture** stops recording and drives home. Stop (or Space) stops it where it is. A drive key or the emergency stop ends it, and the robot stays where it is. Going home is tried three times, 5 s apart, before the robot is left where it is.
- It drives to every stop and back to the dock along the cockpit's routes (around keep-out zones), and turns on the spot on the way and at each stop. Turns go through the same checks as driving by keys: the robot slows or waits for anything in the way, and a turn held up for 2 s is given up and counted as missed. There is no turn where the map leaves no room (35 cm) or near a keep-out zone (50 cm) or the dock (65 cm).
- Nothing a patrol does with its photos happens here: no comparing, no alerts, no agents, and it is not a trial run. People are masked in every frame, as in every patrol photo. A frame that masking cannot keep up with is left out, never saved unmasked.

## Settings

| Setting | Default | What |
|---|---|---|
| `spin_every_m` | 1.0 m | a turn on the spot this often along the way; none within this distance of an earlier one, so the way back does not turn where the way out did |
| `spin_at_stops` | on | and one at each stop |
| `spin_speed` | 0.3 rad/s | about 21 s a turn; faster turns blur |
| `frame_hz` | 9 | at most this many frames per camera and second (a Kachaka's cameras send about 8.8, with some jitter: a frame counts once 0.8 / `frame_hz` has passed) |
| `cameras` | front, back | |
| `skip_still` | on | standing still and not turning: no new frames (1 cm, 1°) |
| `lights` | off | the robot's own lights on while it records, for the dark: the front one, and the back one when the back camera records, as a patrol has them. Off, they are off while it records, so the lamp does not light each frame differently. Either way they are set back as they were afterwards |
| `tof`, `tof_hz` | off, 5 | depth (ToF) frames too, where photos are kept, at most this many a second, each with where the robot was; after the run a point cloud of them on the map. On a Kachaka the depth camera (160 x 120, 4 cm up at the front) looks ahead and 45° up, so it sees furniture, desk edges and undersides, not the floor; it sends nothing on the charger, so its calibration is read once the robot is off it |
| `clear_views` | 3 | a surface counts as photographed clearly once seen from this many directions, 30° apart... |
| `clear_within_m` | 2.5 m | ...no farther than this... |
| `sharp_min` | 0.5 | ...by frames at least this sharp, as a share of the run's median sharpness |

The last three only decide what the run's map calls clear. They can be changed afterwards, and the run is worked out again (**Work out the selected capture again**).

## The estimate

The way is planned as the run will drive it, and so are the turns. Driving takes the way's length at the robot's navigation speed, plus 3 s at each place it turns. A turn takes 2π divided by the turning speed, plus 2 s. Photos are the cameras times the frame rate (the camera's live rate when it runs) times the time spent moving and turning. Size uses the median photo of the route's last full patrol (135 kB otherwise). On a 33 m office route with four stops, the defaults come to 12 turns, about 8 minutes and 7 thousand photos, 29 times a patrol's: the route drives up and back the same aisles, and no place gets a second turn. A turn every 0.5 m: 29 turns, 15 minutes, 13 thousand photos (54 times); every 0.3 m: 50 turns, 24 minutes, 21 thousand (86 times). The first capture there (2026-11-10, 4:17 pm) kept 4,706: the frame ceiling then dropped frames that came a little early (fixed since), and two turns by the desks were cut short by chairs.

## What counts as photographed clearly

The run's lidar marks the surfaces near the way (cells hit in at least 3 scans, within 3 m of the path driven). Every frame sharp enough looks along its field of view up to `clear_within_m`. The first surface each ray meets is seen from that frame's direction, counted in 30° steps, and a surface seen from `clear_views` directions is clear. On the page, green is clear and red is not.

Re-shoot points are places along the way where a turn would show unclear surfaces from directions not seen yet. They are picked greedily while one adds at least half a metre of surface, at most 12, with the same room rules as turns. **Re-shoot these places** drives a capture that only turns there and goes home. It is stored as its own run, marked as a re-shoot of the first.

## On disk

`data/capture/runs/<id>/`, kept 30 days like trail photos:

- `run.json`: settings, outcome, counts, the clearness summary
- `track.json`: `points` (the way, every 10 cm) and `frames`, each with `t`, `camera`, `x`, `y`, `yaw` (where the camera stood and looked, map frame), `photo`, `masked`, `sharp` and `bright` (mean grey, 0-255); the same fields as a patrol's trail frames; with depth frames, `tof` (each `t`, the robot's `x`, `y`, `yaw` on the map and its `file`) and `tof_camera` (intrinsics `width`, `height`, `K`, `D`, and where it sits: `R`, `t`, base_link from camera, optical axes)
- `tof/`: depth frames, 16-bit PNG in mm (0: no return); `tof_points.ply`: them as one point cloud on the map (binary, x y z in m, a point every 2 cm)
- `photos/<camera>-<n>.jpg`: masked frames
- `cells.json`: the surfaces and which are clear, for the map
- `scans.npz`: the lidar counts, to work the clearness out again
