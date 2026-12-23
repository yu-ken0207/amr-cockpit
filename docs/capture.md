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
| `tof`, `tof_hz` | off, 5 | depth (ToF) frames too, where photos are kept, at most this many a second, each with where the robot was; after the run a point cloud of them on the map. On a Kachaka the depth camera (160 x 120, 4 cm up at the front) looks ahead and 45° up, so it sees furniture, desk edges and undersides, not the floor; it sends nothing on the charger; its calibration is read when a run first needs it; reading it lights the front light, which goes out about 2.4 s after the last frame. A depth value is the range along its pixel's direction, not the distance along the optical axis |
| `clear_views` | 3 | a surface counts as photographed clearly once seen from this many directions, 30° apart... |
| `clear_within_m` | 2.5 m | ...no farther than this... |
| `sharp_min` | 0.5 | ...by frames at least this sharp, as a share of the run's median sharpness |

The last three only decide what the run's map calls clear. They can be changed afterwards, and the run is worked out again (**Work out the selected capture again**).

## The estimate

The way is planned as the run will drive it, and so are the turns. Driving takes the way's length at the robot's navigation speed, plus 3 s at each place it turns. A turn takes 2π divided by the turning speed, plus 2 s. Photos are the cameras times the frame rate (the camera's live rate when it runs) times the time spent moving and turning. Size uses the median photo of the route's last full patrol (135 kB otherwise). On a 33 m office route with four stops, the defaults come to 12 turns, about 8 minutes and 7 thousand photos, 29 times a patrol's: the route drives up and back the same aisles, and no place gets a second turn. A turn every 0.5 m: 29 turns, 15 minutes, 13 thousand photos (54 times); every 0.3 m: 50 turns, 24 minutes, 21 thousand (86 times). The first capture there (2026-11-10, 4:17 pm) kept 4,706: the frame ceiling then dropped frames that came a little early (fixed since), and two turns by the desks were cut short by chairs.

## What counts as photographed clearly

The run's lidar marks the surfaces near the way (cells hit in at least 3 scans, within 3 m of the path driven). Every frame sharp enough looks along its field of view up to `clear_within_m`. The first surface each ray meets is seen from that frame's direction, counted in 30° steps, and a surface seen from `clear_views` directions is clear. On the page, green is clear and red is not.

Re-shoot points are places along the way where a turn would show unclear surfaces from directions not seen yet. They are picked greedily while one adds at least half a metre of surface, at most 12, with the same room rules as turns. **Re-shoot these places** drives a capture that only turns there and goes home. It is stored as its own run, marked as a re-shoot of the first.

## Auto re-shoot

From a capture plan, **Auto re-shoot** drives the whole plan, then re-shoots what is still not photographed clearly, again and again, until enough is (code: `amr_cockpit/reshoot.py`):

1. The plan's run, as any. Done, the robot stays where it ends instead of going home.
2. The runs so far are put together as one set, a run of its own marked as theirs together: their photos and depth frames hard linked (no second copy), their way, frames, lidar and turns put together, and worked out as one. That set's share of surfaces photographed clearly is what counts.
3. Enough (the target, 80 % by default), or the re-shoots used up (3 by default), or nowhere left to turn that would show anything new: it goes home and that is it.
4. Otherwise it re-shoots: it turns only at the set's re-shoot points, nearest first, never within 0.5 m of a turn a run could not make (something in the way, or no way there). Every run's own re-shoot points keep clear of its missed turns that way too.
5. Between runs it goes straight on from where it is, unless the battery is under 40 % (by default): then it charges on its dock up to 80 % first.

The banner says which round it is on and how much is clear so far, between runs too (putting the set together, charging). Stop (or Space) ends it where the robot is; **End capture** ends it and drives home; a drive key or the emergency stop ends it and the robot stays. Patrols, captures and the other modes wait until it is over. The target, the re-shoots and the two battery levels are set beside the button; the page remembers them for whoever looks. Each series is kept in `data/capture/series/<id>.json`: its runs in order, the share clear after each, the set and how it ended (enough, re-shoots used up, nothing left to re-shoot, stopped, failed). `GET /api/capture/series` lists them.

For a reconstruction, the set is the run to use: `photos/` holds every run's photos under names with the run's id in front, and `track.json` all their frames with where each camera stood.

## On disk

`data/capture/runs/<id>/`, kept 30 days like trail photos:

- `run.json`: settings, outcome, counts, the clearness summary
- `track.json`: `points` (the way, every 10 cm) and `frames`, each with `t`, `camera`, `x`, `y`, `yaw` (where the camera stood and looked, map frame), `photo`, `masked`, `sharp` and `bright` (mean grey, 0-255); the same fields as a patrol's trail frames; with depth frames, `tof` (each `t`, the robot's `x`, `y`, `yaw` on the map and its `file`) and `tof_camera` (intrinsics `width`, `height`, `K`, `D`, and where it sits: `R`, `t`, base_link from camera, optical axes)
- `tof/`: depth frames, 16-bit PNG in mm (0: no return); `tof_points.ply`: them as one point cloud on the map (binary, x y z in m, a point every 2 cm)
- `photos/<camera>-<n>.jpg`: masked frames
- `cells.json`: the surfaces and which are clear, for the map
- `scans.npz`: the lidar counts, to work the clearness out again

## Making a scene

**Make a scene** on a capture record sends the run off to be made into a 3D scene (to build a [twin](sim2real.md) from, say), when `[capture] build` is set in the config: a command of your own, given the run's folder as its last argument, started on its own so that it outlives the server; what it prints goes to `reconstruct.log` in that folder. What it does is up to it. One that copies the run to a GPU machine and trains a 3D Gaussian scene there (3DGRUT, say) takes hours and tens of gigabytes there; the run's `photos/`, `track.json` and depth points (`tof_points.ply`, with the `tof` setting on) are what it needs.

The command keeps its progress in `reconstruct.json` in the run's folder, which the record shows: `{"state": "running" | "done" | "failed", "stage": "the step it is on", "detail": "why it failed, or the result's numbers", "usdz": "where the scene landed", "started": unix time, "updated": unix time}`.

The page looks again every half minute while one runs. One build at a time per run; one that has not updated `reconstruct.json` for 10 minutes counts as gone.
