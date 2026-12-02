# AMR Cockpit

Drive an autonomous mobile robot from your browser as if you were sitting in it: the front camera is the windshield, the rear camera is the mirror, and a map, keep-out zones and route navigation sit on top. Works with [Kachaka](https://kachaka.life/), ROS 2 robots that navigate with Nav2, a built-in simulated robot, and any robot you write an adapter for.

**English** | [繁體中文](README.zh-TW.md) | [日本語](README.ja.md)

## What it does

- **Windshield view.** Full-screen front camera with the predicted path of the robot's body drawn on the floor, distance marks at 0.3 / 0.6 / 1 m, and detected people boxed (red within 1 m). Keep-out zones are painted on the floor like road markings, and so is the planned route, like augmented-reality navigation; both stop at whatever stands in front of them (behind a robot whose lidar cannot see there, the map's walls count). Click a spot on the floor to drop a pin there. Reversing swaps in the rear camera and turns the back light on, like a car's reversing light, until a few seconds after; set the light yourself and it stays as you set it. Each frame is drawn the moment it arrives, and while the robot turns, the page turns the picture on by as much as the odometry says the robot has turned since the camera took it, so the view keeps up with the steering instead of trailing it by the video delay.
- **Keyboard driving with safety limits.** W/A/S/D or arrow keys, or hold the keys on the screen with the mouse. The server predicts where the body will sweep in the next second, starting from how the robot is actually moving, and slows down or stops before it gets within 5 cm of anything. Let go, switch windows or lose the connection and the cockpit commands a stop within 0.3 s (a Kachaka stood still 0.5 to 0.9 s later in tests). Top speed and steering are adjustable.
- **Map like car navigation.** The mini map follows the robot heading-up and zooms in while you drive. The full map zooms and pans. Drop a pin or pick a place to get a route with distance and arrival time. The server plans it around walls and keep-out zones, and takes a wide way round rather than a gap beside a zone. The robot drives each leg with its own navigation, which sees live obstacles; the cockpit adds corners only where it has to be steered around a zone, and stops the trip with a message if the robot cannot get through. Going home, with the Home button or on low battery, takes the same kind of route, and the robot docks by itself at the end. So does moving a shelf: the way to the shelf and the way with it on board (planned for its width) both go around zones, and the robot picks it up and sets it down by itself.
- **Keep-out zones that hold.** Zones drawn in the cockpit are stored on the server; click one on the full map to resize it by a corner or an edge, to delete it, or to have it hold **after hours only** (the sentry's hours: weeknights and days off), for a room whose glass door is left half shut at night, which a lidar does not see: a patrol stop inside one is skipped then ("in a zone kept out of after hours"), and the sentry lays no point in it. Changing zones means patrol routes on that map need a new trial run before their schedules run again, and the map says so while you edit; zones held after hours only do not count there, as a daytime trial proves nothing about them. Manual driving treats their edges as walls. The robot's own navigation is cancelled when it is about to reach one: the cockpit looks one second ahead at the speed the robot is actually doing, because a robot cancelled on contact rolls on well inside. A robot stopped beside a zone may graze it while turning to leave.
- **Scheduled patrols.** Put stops on the map (saved places or any point, with a heading) and note for each what to check there. After one complete trial run, a route may run on a schedule with nobody at the controls: it waits for enough battery and for nobody driving, turns the lights on, photographs each stop, skips a stop it cannot reach (with a photo of what blocked it) and docks at the end. Any drive key takes over and pauses the patrol.
- **Patrol records.** Every run keeps its path, the stop photos and what it met on the way: people, places where it got stuck or detoured, and things in the corridor that the trial run did not see. Replay a run along the map, front and back camera side by side. People in stored photos are masked. An external agent, such as a vision model looking for anything wrong, gets each stop's photos while the run drives and can write its verdicts into the record. Details in [docs/patrol.md](docs/patrol.md).
- **Coverage.** Both cameras record about once a second on the way, and each run works out how much of what the lidar saw within 3 m of its path the photos show, with the places they missed in red on the map. After a complete run the route gets look points: places on the way where the robot stops and turns so the cameras catch what driving past misses. Later runs stop at them, and the map fills in live while a run drives.
- **Capture runs.** For a 3D reconstruction of what the robot sees: drive a patrol route keeping every camera frame (people masked), turning on the spot every metre and at each stop. Every setting is on the page with its default, and the page estimates the photos, their size and the time before it starts. Afterwards a map shows which surfaces the lidar saw are photographed clearly (from three directions, close and sharp enough) and suggests where to re-shoot the rest. A capture plan lays a run out over a box drawn on the map instead of a route (two lanes in wide corridors, turns every metre, only the sector that fits where a full turn does not), can be edited turn by turn and leg by leg (drawn lines, zigzags, each leg's speed and whether it photographs; the cockpit drives the legs itself), and can set off on its own at set times. Auto re-shoot drives a plan and then re-shoots what is still unclear until a target share is clear (charging between runs only when the battery is low), all the runs' photos together as one set for the reconstruction. Details in [docs/capture.md](docs/capture.md) and [docs/capture-plans.md](docs/capture-plans.md).
- **Follow me.** The robot follows the person standing in front of it, wherever they go: the camera says who is a person and which one, the lidar keeps hold of where they are, the depth camera holds on up close, and it goes the way they went, round corners and through doors, keeping its distance with the same safety checks as driving by keys. Lost, it turns round looking for them. Every setting is in the Follow panel. Details in [docs/follow.md](docs/follow.md).
- **Cute mode.** Crouch in front of the robot and clap toward it, as you would call a dog: it turns to you, tilts its head, comes over, bows, wags and lifts a paw, with turning, slow driving, its lights as eyes and tail, and its voice. The camera, lidar and depth camera tell crouching and clapping; every setting is in the Cute panel. Details in [docs/cute.md](docs/cute.md).
- **Find a thing or a person.** Name what to look for and where (a capture plan's turns or a patrol route's stops): the robot goes place to place, turns round at each and asks an agent of every front camera picture whether it is in view; looking for a person, its person detector is enough. It notes the picture and about where it is on the map, and stays there or goes home. Details in [docs/find.md](docs/find.md).
- **Show someone the way.** In the Follow panel, Take me there: the robot asks the person in front to follow, drives ahead of them to a saved place or the pin, watching with the back camera and the lidar that they keep up, and stops to wait when they fall behind. There, it says so and goes back. Details in [docs/guide.md](docs/guide.md).
- **Deliver on a shelf.** A shelf move that waits at the place with the shelf on board until someone presses Received on the page (anyone may, on their own phone), then takes the shelf home and docks; it goes back all the same when nobody does in time. Details in [docs/delivery.md](docs/delivery.md).
- **Sentry.** After hours the robot walks the place by itself, in turns of walking and resting on its dock, going where it has not looked for longest within a range drawn on the map (and to priority areas as often as they ask), and watches for three things: somebody there, smoke or flames, somebody lying on the floor. It tells at once on Discord with the photo and a link that opens its live camera; it speaks to people it meets, and stays facing somebody lying down or smoke until someone says go on. Scheduled patrols and anyone using the robot come first. Details in [docs/sentry.md](docs/sentry.md).
- **Guard.** The robot stands at one place, on its dock or at a spot chosen on the map (beside the door, say), and watches with the lidar for somebody moving where the room was clear. It takes a picture with the lights off, has an agent say whether a real person is there (too dark to tell: somebody perhaps), tells on Discord, and only then turns its light on. On a spot it goes home to charge and back by itself. While it guards nobody else has the robot. More tasks › Guard; every number in Settings › Guard. Details in [docs/guard.md](docs/guard.md).
- **The office twin against the real robot.** When the simulated office (novacarter-agent-sim) and the real robot have run the same patrol route, Patrol › Twin sets the runs side by side: the lidar, the looks along the way and at the stops, and how each stop was reached, each against how far two real runs are apart, with a map of where the twin differs most. Patrol › Twin sync shows the twin standing where the robot stands, both front cameras side by side. **Try on the twin first** drives a move or a patrol route on the twin before the robot, from where the robot stands and along the way the cockpit plans for the robot: it tells whether the twin got there and why not, and draws the twin's way; it never starts or holds back the robot. The twin is built from an older drawing of the map, so everything sent there goes through the moves confirmed since. Details in [docs/sim2real.md](docs/sim2real.md).
- **A map made again.** The cockpit keeps every map it loads. After the map is made again on the robot, the routes page offers to line the old map up with the new one: the old walls are drawn over the new map to check, and then routes, keep-out zones and accepted changes come over (routes need a new trial run). Earlier records keep counting in comparisons. A map updated on the robot under the same id is noticed too: drawn further in the same frame it is just kept; in a frame of its own its routes and zones wait to be brought over the same way, and Discord says so. The robot's own saved places do not move with the map (a Kachaka keeps their old coordinates, and no API moves them): the cockpit tells which ones stayed behind and draws where each belongs, for someone to drag them in the robot's app.
- **What changed since earlier runs.** Each run is compared with the earlier runs of its route at the same time of day: things that appeared and things that are gone, from 15 cm across (adjustable), each with a before and after photo to wipe between. An agent looks at the largest few and says what they are and whether they matter; something new in the way alerts at once. Places that usually vary, like chairs at desks, are learned and left out, and "this is normal" teaches the rest. With the optional look model (DINOv2 small, `amr-cockpit --get-look-model`), photos are compared too, for changes the lidar cannot see, such as a cabinet door left open; that part starts on trial, listed in the record only.
- **Alerts.** Choose what patrols watch for (someone lying on the floor, smoke, something new in the way, events of your own), whether the robot then stops to take a closer look, and which go to a Discord channel: at once, or in a summary after the run.
- **Settings.** The Settings button at the top right (in the Menu on a phone), in sections the way a phone has them: notifications, work hours and holidays, the sentry, patrol events, comparing patrols, video and language. A change is saved as it is made, and what is removed (an event, a holiday, all keep-out zones on the map) can be undone for a few seconds.
- **Video over WebRTC.** Optional (`pip install -e ".[webrtc]"`): choose Data saver (WebRTC) in Settings › Video and language and the cameras come as video, with far less bandwidth than MJPEG, which matters on a slow link. It works where the browser reaches the cockpit directly, on the same network or through a VPN; elsewhere the page goes back to MJPEG by itself.
- **The rest of the dashboard.** Battery, lights, robot errors in the robot's own words, video delay and frame rate, the return to the dock by itself (at low battery whatever is running, and when it has stood off the dock for ten minutes with nothing driving it; the page says so and has a button to keep it there until the morning), evidence photos (all cameras plus position, to look at again under Photos, beside the photo button), talking through the robot's speaker, moving shelves, and a depth camera view, each shown only when the robot has it.
- **History.** The patrol dialog's History tab shows each stop of a route over its runs, newest first, by night, by day or all: a stop that was skipped, judged abnormal by the agent, or changed since earlier runs says so, and a photo opens beside the run before.
- **Health.** The cockpit writes down once a minute how the robot is: battery, whether it can be reached, errors, charging and patrols. The Health page (the status at the top left) shows the last day, week or month: how much of the time the robot could be reached, the battery over time, and the errors that keep coming back, in the robot's own words.
- **Phones and tablets.** A layout for small screens, and a touch stick to drive with: the further you push, the faster.
- **Three languages.** English, 日本語, 繁體中文.
- **Sign-in.** Trusted networks (for example a VPN) need no sign-in; everyone else signs in with an access token.

## Try it without a robot

The simulated robot drives around a small office with walls, desks, a dock, lidar and two rendered cameras. To see how the page makes up for video delay, set `camera_delay = 0.25` under `[robot.mock]` in the config file: its cameras then lag as a real robot's do. With `walker = true` there, someone walks round the office for it to follow. With `caller = [3.2, 1.4]`, someone crouches there and claps, for cute mode.

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
(cd web && npm ci && npm run build)        # Node.js 20 or newer
.venv/bin/python -m amr_cockpit --adapter mock
```

Open http://localhost:8960, press **Leave the dock**, and drive with W/A/S/D.

## Drive a Kachaka

1. Turn on the API in the Kachaka app's settings.
2. Install with the Kachaka extra and write a config:

   ```bash
   .venv/bin/pip install -e ".[kachaka]"
   cp cockpit.example.toml cockpit.toml     # set adapter = "kachaka" and the robot's address
   .venv/bin/python -m amr_cockpit --config cockpit.toml
   ```

The Kachaka API has no password. Anyone on the same network can drive the robot, so turn the API off in the app when you are not using it.

While the cockpit reads the lidar, it keeps spinning, even on the charger. With `rest_on_dock = true` under `[robot.kachaka]`, the cockpit stops reading the lidar, the front camera and object detection while the robot sits on its charger with nothing to do and nothing open: no page, camera stream or patrol. Opening a page or starting a patrol wakes them within 0.2 s. It is off by default.

If the router gives the robot another address (after a power cut, for example), the cockpit finds it again by itself: when the robot has been silent for 30 s it looks for it on the same /24 network, by the API port, and takes only the robot with the serial number it remembers (in `data/kachaka.json`), so another Kachaka on the network is never used instead. It then sends a Discord message with the new address. Reserving an address for the robot on the router keeps this from happening.

### Start at boot

Scheduled patrols and the low-battery return home only work while the server runs. To have it start when the machine does, install it as a systemd user service: [deploy/amr-cockpit.service](deploy/amr-cockpit.service) has the unit and the four steps.

## Drive a ROS 2 robot with Nav2

The ROS 2 adapter is an ordinary ROS 2 node: it reads a laser scan, odometry, tf, the map and cameras, and drives with `cmd_vel` and Nav2's `navigate_to_pose`. It uses rclpy from your ROS 2 install (tested with Jazzy, on NVIDIA Isaac Sim's Nova Carter).

```bash
.venv/bin/pip install -e ".[ros2]"            # what rclpy needs that a virtualenv lacks
source /opt/ros/jazzy/setup.bash              # and ROS_DOMAIN_ID and RMW as the robot uses them
.venv/bin/python -m amr_cockpit --config cockpit.toml     # adapter = "ros2", topics under [robot.ros2]
```

Set the topics, the body's footprint, how far round the lidar sees and the cameras under `[robot.ros2]` (see [`cockpit.example.toml`](cockpit.example.toml)). A camera's mounting comes from tf, or from `mount` when tf has no frame for it. Saved places are in the config file too; the one with the id `home` is where Home and the end of a patrol go. A lidar that sends part of a turn at a time, as simulated ones often do, is pieced together over 0.4 s. With a simulator, set `use_sim_time = true`.

## Keys

| Key | Action |
|---|---|
| W / ↑ | Forward |
| A, D / ←, → | Turn; with forward, steer |
| S / ↓ | Reverse (rear camera becomes the main view); A and D steer like a car while reversing |
| Shift (hold) | Slow |
| Space | Stop and cancel what the robot is doing; if you are only watching, emergency stop |
| Click the floor | Drop a pin there |
| Enter / Esc | Drive to the pin / clear the pin |
| P / T / M / L | Photo / depth camera / full map / lights |

One person drives at a time. Opening the page only watches; when nobody has control, a drive key or any command takes it. Any drive key takes over from navigation.

On a phone or tablet there is a stick instead of keys: push it the way to go, further for faster, and let go to stop. Pulling it back reverses and steers like the keys do. On a phone the other buttons, and the top speed and turning speed, are in the Menu.

## Configuration

See [`cockpit.example.toml`](cockpit.example.toml). The important part is who may connect:

```toml
[auth]
allow_networks = ["127.0.0.0/8", "::1/128"]   # no sign-in needed from here
token = ""                                     # everyone else signs in with this; empty turns sign-in off
```

The token can also be set with the `AMR_COCKPIT_TOKEN` environment variable. Keep-out zones, photos and patrol records are stored under `data_dir`.

An agent that reviews patrols needs one more setting: the addresses that may fetch patrol photos before people are masked and write verdicts.

```toml
[agent]
allow_networks = ["127.0.0.0/8", "::1/128"]   # this machine only; add the machine that runs your agent
```

For HTTPS, put a proxy on the same machine in front of the cockpit, for example `tailscale serve --bg 8960` (use `serve`, not `funnel`, which would put the cockpit on the internet). Requests through a proxy on this machine are judged by the address it forwards them for (`X-Forwarded-For`), so someone coming through it is not taken for this machine: the networks above and the agent calls still apply to them.

### Masking people in patrol photos

Patrol photos are stored with every person masked by a coarse mosaic: who it is cannot be read, but posture can, so a person lying on the floor still shows as lying. The robot's own person detection is always used. For a second check on the very frame being saved, install the optional detector (YOLOX-nano, Apache-2.0, about 4 MB):

```bash
.venv/bin/pip install -e ".[people]"
.venv/bin/python -m amr_cockpit --config cockpit.toml --get-people-model
```

The server says at start which detectors it uses. Masking can still miss someone, for example a person mostly hidden or in a very dark frame, so tell the people who work there before patrols run.

## Safety: what it does and does not do

- **Emergency stop for everyone.** The red STOP button works for anyone watching, not only the driver (viewers can also press Space). It stops manual driving, routes and the robot's own command, and stays latched: nothing moves, not even the low-battery return home, until someone presses Release twice.
- Collision checks use the 2D lidar only. Things below or above the lidar plane (cables, table edges) are not seen.
- If the lidar cannot see behind the robot (Kachaka), reversing is capped at 0.1 m/s and avoids the walls on the map and what the lidar saw in the last 10 seconds. Anything new behind the robot shows only in the rear camera.
- No manual driving while the robot is docked, runs its own command, reports an error, or carries a shelf (the safety box covers only the robot body).
- Keep-out zones are enforced by the cockpit, not the robot. To have the robot's own planner avoid an area as well, set the same zone in the robot's software. Picking a shelf up and setting it down are left to the robot; the cockpit stops them before they reach a zone.
- A patrol drives the same planned routes, with the same keep-out zone checks. The emergency stop ends it where it is, and a drive key takes control and pauses it.
- This is a remote driving tool, not a safety-rated system. Keep someone responsible for the robot's surroundings.

## How it is built

```
amr_cockpit/           Python server (FastAPI)
  adapters/            one module per robot type: base.py (the interface), kachaka.py, mock.py
  teleop.py, safety.py manual driving loop and collision checks; turns on the spot and lines driven for capture plans
  planner.py           routes on the map, around walls and keep-out zones
  route_runner.py      follows a planned route one leg at a time
  shelf_mover.py       moving a shelf: drive to it, the robot picks it up, carry it around zones
  zones.py             keep-out zones: storage, edges as obstacles, how close the body is
  patrol.py            patrol routes, runs and records
  scheduler.py         starts patrols and capture plans on time, deletes old records
  onway.py             what a patrol records between stops
  recording.py         both cameras on the way, with where each frame was taken
  coverage.py          what the photos show of what the lidar saw; blind spots and look points
  capture.py           capture runs: drive, turn on the spot, keep every frame (people masked)
  capture_plans.py     capture plans: stored with versions, turns put in tour order and checked for room
  area.py              a capture plan's default tour over a rectangle: lanes, turns, dead ends
  turns.py             which headings the body can take at a place, and the widest sector it can sweep
  compare.py           what changed since earlier runs at the same time of day
  maps.py              maps kept, and lining a new map up with an old one
  look.py              the optional look model (DINOv2 small in numpy)
  corridor.py          new things in the corridor, compared with the trial run
  privacy.py           masking people in stored photos
  people.py            the optional second person detector
  protocol.py          every message, versioned; the source of the JSON schema and TypeScript types
web/                   React + TypeScript + Vite
  src/api/             WebSocket link, REST, generated protocol types
  src/features/        cameras, drive, gauges, map, status, talk, tof, shelf, patrol, auth
schema/                generated JSON schema of the protocol
```

The browser and server talk JSON over one WebSocket (state ten times a second, commands back) plus a few REST endpoints and MJPEG camera streams (or, with the webrtc extra, WebRTC video); each MJPEG frame says its length and when it was taken (`X-Taken`, on the clock of the state messages' `at`), so the page reads them one by one and knows how old each is. `protocol.py` is the single definition; `python -m amr_cockpit.protocol > schema/protocol.schema.json` and `npm run gen:protocol` regenerate the schema and the TypeScript types, and a test fails if they drift.

### Adding a robot

Subclass `RobotAdapter` in `amr_cockpit/adapters/base.py`:

- describe the robot: `body` (footprint), `lidar`, `cameras` (where each one sits and how it is tilted, used to draw the path and to find the floor spot you click; if your robot publishes a static TF, read them from it as the Kachaka adapter does), `max_linear`, `max_angular`, and `features` (what the UI should offer: `map`, `navigation`, `docking`, `speech`, `lights_front`, ...);
- fill the data store from your own threads: `status`, `scan`, `odom`, `pose`, camera JPEGs;
- implement `set_velocity` and `release`, plus whichever commands your features promise.

Register it in `adapters/__init__.py`. The UI hides everything the robot does not list in `features`. `adapters/ros2.py` shows one for any ROS 2 robot with Nav2.

## Development

```bash
.venv/bin/python -m pytest              # server tests (the mock robot drives in some; the detector's run when it is installed)
(cd web && npm test && npm run typecheck)
(cd web && npm run dev)                 # http://localhost:5173, forwards to a server on 8960
```

## License

[Apache License 2.0](LICENSE). Kachaka is a trademark of Preferred Robotics, Inc. AMR Cockpit is an independent project.
