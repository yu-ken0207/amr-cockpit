# Scheduled patrols

The first version's spec, now built. The README has the user-facing summary. The second version is designed in [patrol-v2.md](patrol-v2.md).

A patrol is a route of stops the robot visits in order, taking photos at each one and recording what it saw on the way. Patrols run on a schedule or on demand, with nobody at the keyboard. Each run leaves a record you can review afterwards.

## Routes and stops

- A stop is either a location saved on the robot (the cockpit keeps these in sync with the robot, so moving a location on the robot moves the stop) or a point on the cockpit map with a heading.
- Per stop: which cameras to photograph, how long to dwell (default 2 s), and an optional note, **what to check here**. The note is shown next to the stop's photos in the records, and handed to any external agent that reviews the run (see Agent API).
- Stops are reordered by dragging. Every route ends by returning to the dock.
- Per route, four on-the-way options (below), each on or off.
- Routes are plain JSON files and can be exported. The route file is the single source of truth for stops and notes; anything else that needs them (a simulator, an agent) reads the export rather than keeping its own copy.

## Trial run and validation

A route must complete **one full trial run** before its schedule can be turned on. Full means every stop was reached and the robot returned to the dock. A trial run with a skipped stop does not count.

The validation is lost, and the schedule switches off with a warning badge, when the route's geometry changes:

- a stop is added, removed or moved; stops are reordered; a stop's heading changes
- a keep-out zone changes on this map
- a robot-side location used by the route moves or disappears (a missing location also marks that stop as unreachable)

Changing cameras, dwell times, on-the-way options or schedule times does not require a new trial run.

## Schedules

- One or more times of day, weekdays, and dates to skip.
- **Conflicts**: if another patrol is running, two routes share a time, or the previous run of the same route has not finished, the new run waits up to 5 minutes and is then recorded as skipped. No queue, no priorities.
- **Missed runs** (server was down at the time) are recorded as missed and never run late.
- Schedules only work while the server runs, so the server is meant to be installed as a service that starts at boot (`amr-cockpit --install-service`, see [Start at boot](setup.md#start-at-boot)). A run missed while the machine was off is still recorded as missed at the next start.

## Leaving the dock

A scheduled run starts only when all of these hold; otherwise it waits (up to the limit) and is then recorded as skipped with the reason, and a message is sent:

- the robot answers (waits up to 5 minutes). While it has not answered since the server started, the schedule goes by the map it was last on (`data/maps/current.json`), so its times still come and are recorded; a route's trial is taken as it was last checked, and nothing is switched off unchecked. On 2026-11-14 a power cut left the office Wi-Fi down for two days, and four patrols went by with no record and no message
- battery at least 30 % (waits up to 30 minutes for charging)
- nothing docked to the robot (no shelf or cart)
- nobody driving: a person who stopped driving gets one minute of quiet first; if someone is still driving after 5 minutes the run is skipped
- emergency stop not active

The front light is turned on for the run and restored afterwards.

## During a run

- The server drives as the controlling party. The page shows **patrol is driving**, and any direction key takes control and pauses the patrol. **Resume patrol** continues from the current stop.
- A banner shows the stops with their state, the current leg (remaining distance and time), and three actions: pause, skip this stop, end and go home.
- An unreachable stop (the robot's own error for more than 3 s, or no progress for 30 s) is recorded with the reason and a photo of what was ahead; the run skips to the next stop. The run is marked incomplete but finishes the route.
- Battery falling to the auto-home threshold ends the run (recorded as aborted) and the robot goes home.

## On the way

Each is a per-route option:

- **Trail**: the driven path at 1 Hz plus a front-camera photo every metre, so the record can be replayed along the map.
- **People**: the robot's own person detection marks where people were met (time, place, photo).
- **New obstacle in the corridor**: lidar returns compared with the route's trial-run baseline, only within the corridor band around the route; returns below a minimum size are ignored. Something the trial run did not see is recorded as a **candidate** with a photo and a map position; it becomes a **finding** when the next run sees it again, so a chair pushed out for an hour does not raise an alert. A finding can be marked **this is normal**, which adds it to the baseline, and a **reset baseline** action re-records the baseline on the next run. Band width and minimum size are tuned during trial runs.
- **Stuck or detoured**: places where the robot stopped for long or left the planned route by much. Trying its dock again is not being stuck.

Findings appear on the banner as they happen and in the record afterwards.

## Records

One folder per run:

```
data/patrol/routes/<route-id>.json      the route, with its trial run and its look points (both set by the server)
data/patrol/baselines/<route-id>.json   corridor baseline, tied to the map it was recorded on
data/patrol/accepted/<route-id>.json    changes someone marked normal: their cells, left out of later comparisons
data/maps/<map-id>/                     every map the cockpit loaded, for lining up a map made again
data/maps/moves.json                    confirmed moves from an old map to a new one
data/patrol/schedule.json               which scheduled times have been handled
data/patrol/runs/<timestamp>/
    run.json            outcome, per-stop results, findings, distance, coverage
    track.json          pose at 1 Hz; every frame on the way with where its camera stood and looked
    coverage.json       the covered and missed cells, and what working out look points needs
    scan.npz            the lidar per cell: returns and free space, for comparing later runs with this one
    looks.npz           look features of every frame (with the look model), kept as long as the trail
    changes.json        the cells of each change found against earlier runs
    annotations.json    agents' verdicts (written only through the API)
    photos/             stop photos, trail photos (trail-<camera>-<n>.jpg), finding photos
```

- Outcomes: completed, incomplete (a stop was skipped), skipped (with reason), missed, aborted.
- The records page lists runs by day; a run shows the driven path on the map with stop results and finding markers, a timeline for replay along the trail (front camera, with the back one in a corner), each stop's photos next to its note, and its coverage: covered cells green, missed ones red, look points with the ways the cameras faced. `GET /api/patrol/runs/{id}/coverage` gives the cells, live while the run drives. A run also lists its changes against earlier runs at the same time of day, each with a before and after photo to wipe between and a "this is normal" button (`POST /api/patrol/runs/{id}/changes/{change}/normal`). Coverage, look points and changes are described in [patrol-v2.md](patrol-v2.md); `POST /api/patrol/routes/{id}/look` works a route's look points out again from its latest completed run.
- **A map made again** on the robot gets a new id and frame. `GET /api/maps/moving` names the kept map that still has routes or keep-out zones; `POST /api/maps/align` lines it up with the current one (the best turn every 2 degrees by FFT cross-correlation of the walls' surfaces, then point matching on finer grids) and returns the move and the old walls where it puts them, for someone to check; `POST /api/maps/move` brings routes (stops moved; saved places matched by name on the new map, or turned into points facing the way the robot faced there), keep-out zones and accepted changes over, clears trials and look points, and keeps the move so that comparisons can still use runs made on the old map. Record-only areas and capture plans (area, legs, turns) come over the same way.
- **A map drawn again under the same id** (a Kachaka updated in its app keeps the id): the server asks for the map's version every half minute (`map_version`: the map's cursor). A new version with most of the old walls still in place is the same frame, drawn further, and is just kept. Otherwise its old drawing is kept as `<id>.v<version>`, and what stood on the map is set aside on it: routes, keep-out zones, record-only areas, capture plans and the runs. a message says so, scheduled patrols wait, and the routes page offers to bring them over as for a new map. On 2026-11-16 an update moved the frame 1.4 m and 1.8 degrees, and keep-out zones left in old coordinates cancelled the robot's way home again and again.
- **The robot's saved places after a move.** A Kachaka keeps its saved places' coordinates when its map is updated (that day the printer stood 1.4 m off on the new drawing), and its API cannot move them. The cockpit keeps each map's places as it loads them (`data/maps/<id>/places.json`); after a move, a place still within 2 cm of where it stood on the old map, where the move takes it 10 cm or more, is left behind (`maps.left_behind`). The state message lists them (`places_left`: where each stands and belongs); the page warns and draws a dashed circle where each belongs, until someone drags them in the robot's app. The dock comes right when the robot next docks. Route stops on a place left behind become points where it belongs.
- **Retention**: trail photos 30 days; stop photos and findings 365 days. Records are files, so a backup is a copy and retention is a delete.
- **Notifications**: in the first version, in-page only. **Records** in the top bar says *New* when a run ended incomplete or had findings, or an agent judged something abnormal.

### Privacy

- Before any photo is written to disk, every person in it is masked with a coarse mosaic over the detected box: who it is cannot be read, but posture still can, so a fallen person remains visible as fallen.
- Masking does not rely on the robot's detector alone (it runs a few times a second and may miss a frame). The cockpit runs its own person detector, YOLOX-nano with OpenCV, on the very frame being saved, and masks every box either one found. It is an optional install (`pip install 'amr-cockpit[people]'`, then `amr-cockpit --get-people-model`, which checks the download against a fixed checksum); without it the server says at start that photos are masked from the robot's detections only. Its threshold is low on purpose: masking a coat stand costs little, missing a person costs a lot.
- Agents reviewing a run, on hosts listed in `[agent] allow_networks`, get the frame before masking, in memory only. No unmasked photo is stored.

## Permissions

- Editing routes and schedules: anyone signed in, like keep-out zones.
- Starting a trial run: requires taking control, like driving.
- Scheduled runs: the server drives; anyone can take over with a direction key.

Accounts and roles are a later roadmap item.

## Prerequisites: robot-side commands and keep-out zones

Robots whose built-in navigation ignores cockpit keep-out zones (the cockpit cannot push zones to them) must not be sent straight across one. Two changes come before patrols:

1. **Go home**, auto-home on low battery, and shelf moves follow a cockpit-planned route around the zones, and hand over to the robot's own command only for the final approach. Done: a shelf move drives to near the shelf, leaves the pick-up to the robot's own shelf command, and carries it along a route planned for the shelf's width (`shelf_mover.py`).
2. The navigation watchdog cancels **predictively**: it projects the robot about one second ahead at its current speed and cancels before the body reaches a zone, instead of on contact.

## Judging the photos

With a model set in **Settings › Models › Sentry and patrols** ([asks.md](asks.md)) the cockpit judges each run by itself: every stop's photos against its note (**what to check here**), what was met on the way, and the changes since earlier runs, with the verdicts described below, by `cockpit`. A stop judged abnormal is compared with its photo of an earlier round first, which only ever takes back a false alarm. In the message language set.

**Photos compared.** Every stop's photo is also laid beside the one an earlier round took there, and the model says what is on the floor now that was not (or is gone), and where in the photo. This needs no lidar, so it also finds what the lidar passes over: something low, something flat. The robot never stops quite where it did before, which does not matter: the two need not line up. What is found is asked about once more, cut out and enlarged, and dropped when that shows no difference. It takes about three seconds a photo with a 12B model on a workstation card, after the verdicts, so nothing waits for it. Photos too dark are left out.

What only the photos show is **written down, not told**: in the record under *Photos compared*, with what matters first and everyday changes (a chair moved) after it, and counted in the morning message. Pressed, the two photos stand side by side with a box round the thing (gone: on the earlier photo). **It is real** and **This is normal** keep what somebody says of it, `POST /api/patrol/runs/{id}/seen/{seen}` with `{"said": "real" | "normal"}`; it is kept in the run's `seen`.

## Agent API

The cockpit exposes patrols to external agents so a reviewer or decision-maker can be plugged in without touching the cockpit itself. Three stages, all implemented.

| Stage | Agent can | Endpoints |
|---|---|---|
| **A** observe and annotate (implemented) | receive run events, fetch frames, write verdicts | see below |
| **B** request a closer look (implemented) | ask the run driving now for extra photos of a stop or finding, from a spot, facing a heading, after a wait | `POST /api/patrol/runs/{id}/looks` |
| **C** drive (implemented) | send steps the cockpit runs through its route planner (places, points, home, photo, speak, wait, a patrol), follow them, cancel | `/api/agent/plan` |

Stage A:

- **Events**: connect to `/ws?listen=events`. Such a connection gets no `state` messages and does not count as a page watching the robot, so a Kachaka left alone on its charger can rest its lidar (`rest_on_dock`). A plain `/ws` works too, as a page. Patrol events arrive as `{"t": "patrol_event", "seq", "event", "at", "run", "route", ...}` (`PatrolEventMsg` in `protocol.py`):
  - `started`: `stops`, each with `id`, `name`, `note` (what to check), `x`, `y`, `cameras`; and `events`, what the patrol watches for (see [patrol-v2.md](patrol-v2.md)): `id`, `name` (empty for a built-in one), `look_for`, `live`, `severity`, `reaction`, `discord`, `builtin`
  - `arrived`: `stop`
  - `photo`: `stop`, `camera`, `photo` (file name), `purpose` (`stop`, or `ahead` when the stop was unreachable and this is what blocked it; its `stop` then has no `note`, as the photo does not show the stop). A stop's photos follow its `arrived`, one per camera; the next `arrived` or `ended` closes the stop.
  - `finding`: `finding` (people, stuck and detours as they happen; corridor obstacles when the run ends, since they are judged against the whole run)
  - `ended`: `outcome`
  - `annotated`: `annotation`, whenever any agent writes a verdict
  - `looked`: `look`, a closer look the run took (one an event's reaction asked for, or an agent with stage B): `event` (`agent:<name>` for an agent's), `target`, `outcome` (`approached`, `turned`, or `here` when it could do neither), `photos`, and the agent's `yaw`, `wait_s`, `note`
  Events are live only; `seq` counts from 1 since the server started. To catch up after a disconnect, read `GET /api/patrol/runs`.
- **Frames**: `GET /api/patrol/runs/{id}/photos/{name}` is the stored (masked) photo; add `?raw=1` for the frame before masking. Unmasked frames exist only in memory, only for stop and finding photos (not the trail), and only for the latest run while it drives and for 10 minutes after; otherwise 404.
- **Changes**: just before `ended`, a `change` event for each of the largest changes against earlier runs at the same time of day (at most the number set on the settings page; with *compare while driving* on and *something new in the way* live, new ones also while the run drives, ids `l1`, `l2`...): kind (new or gone), map position, size, whether it is in the way, this run's photo, and the reference run and its photo. Both photos are fetched masked (without `?raw=1`).
- **Verdicts**: `POST /api/patrol/runs/{id}/annotations` with `{"target": stop, finding or change id, "verdict": "normal" | "abnormal" | "unclear" (the photos do not show it well enough to tell), "severity": "low" | "medium" | "high" (abnormal only), "note": one line, "by": agent name, "event": an event id (optional), "x", "y": where it is on the map (optional)}`. An abnormal verdict naming an event gets that event's reaction and message: a live event set to take a closer look makes the run stop, drive up to `x`, `y` (or, without them, go back to where the stop's photos were taken), photograph it with every camera and carry on; the closer looks are kept in the run's `looks`. A new verdict from the same `by` on the same target replaces the earlier one. Verdicts may arrive while the run drives, and should: send a stop's verdict as soon as its photos are judged (the started event lists each stop's `cameras`, one photo each), so a closer look happens while the robot is still near. What a run found and did not tell while it drove goes out in one message when it ends, which waits for verdicts on stops that took photos (150 seconds at most), once any verdict for the run has come in. What the lidar alone found and an agent judged normal is not told (an unclear verdict keeps it); one already told about gets a short follow-up. They are stored beside the run (`annotations.json`), returned in the run's `annotations`, and shown as an **AI** line under the stop or finding in the records. An abnormal verdict lights the dot on the patrol button.
- **Closer look** (stage B): `POST /api/patrol/runs/{id}/looks` with `{"target": a stop or finding id of the run, "x", "y": the spot (optional; without them, where the stop's photos were taken), "yaw": face this heading before the photos (optional, radians on the map), "wait_s": stand this long first (0–60), "note": why, one line, "by": agent name}`. The run takes it at the next point it can stop, then carries on with the stop it was on; it is kept in the run's `looks` and told as a `looked` event. No message is sent for it: the agent judges the photos and, if they show something wrong, writes a verdict naming an event, which sends that event's message. 409 when the run is not the one driving, the target was already asked for, or the run has taken its 3 looks; 404 for an unknown target.
- **Drive** (stage C): `POST /api/agent/plan` with `{"steps": [...], "by": agent name}`, 1 to 30 steps, each `{"do": "goto", "place": id}`, `{"do": "point", "x", "y", "yaw"}`, `{"do": "home"}`, `{"do": "photo"}`, `{"do": "speak", "text"}`, `{"do": "wait", "seconds"}` (default 5) or `{"do": "patrol", "route": id}`. They run as a sentence's plan runs ([assistant.md](assistant.md)), around keep-out zones, and the answer is the plan's state (`AssistantLive`: `steps`, `at`, `state`, `why`). `GET /api/agent/plan` follows it; `DELETE /api/agent/plan` stops it and the move it set going. **A person comes first**: the plan is refused (409, with why) while someone has the controls, a patrol or another mode has the robot, or the emergency stop is on; a person taking the controls, an emergency stop, or a low battery stops it, and its `why` says so (`taken_over`, `estop`, `low_battery`). An unknown place or route is refused with 422.
- Who may call: events need only what the page needs (trusted network or token). Unmasked frames, verdicts, closer looks and plans additionally need the caller's address in `[agent] allow_networks` (default: this machine only); pages elsewhere get 403. A plan also needs the operator role when accounts are on. No separate agent credentials.
- The API is marked experimental until a second robot adapter has used it.

Two examples show the API in use. Run them on an agent host:

```
# Judge each stop's photos with a vision language model on Ollama, post the verdicts, and ask for a closer look when
# the photos do not show enough (then judge that too). What to check is each stop's note; what is wrong, the
# patrol's events.
python examples/patrol_reviewer.py --cockpit http://127.0.0.1:8960 --ollama http://<host>:11434 --model gemma4:12b

# Send the robot steps and follow them; Ctrl+C stops them.
python examples/agent_plan.py goto:printer photo "speak:Back soon" home
```

## UI

A **Patrol** tab beside the driving view, with two pages: **Routes** (list, map editor with stops and planned route, stop list, on-the-way options, schedule, trial run button) and **Records** (runs by day, map with path and markers, replay timeline, per-stop photos and findings). The driving view is unchanged apart from the patrol banner while a run is active.

## Storage note

Everything is files under `data/`, which is not under version control. If trend views over many runs later need an index, it is built from these files; the files stay the record.


## Checks

A stop can carry checks, for an end-of-day round: the door shut, the windows shut, the lights off, nobody there, or any question, worded positively ("Is anyone there?": a vision model answered "Is nobody there?" with "no" while saying it saw nobody), with the answer all is right at (yes, or no for nobody). At the stop, after its photos, for each check the robot faces the check's way (if set; otherwise as the stop faces), turns the front light on for that photo only if the check wants it and the run's lights are off (not for "lights off", whose photo it would spoil), photographs it and asks an agent ([asks.md](asks.md)). The answer, its note and the photo go into the run's record beside the stop: ✓ as it should be, ✕ not, ? unknown (no agent, or unsure). A ✕ raises the built-in *check failed* event (told by default). For "nobody", a person the robot's or the cockpit's detector sees in that photo is a ✕ whatever the agent says. Checks do not change what a trial run proves: the route stays validated.
