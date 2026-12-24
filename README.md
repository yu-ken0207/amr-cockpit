# AMR Cockpit

**Drive your robot like a car, from any browser.**

[![Tests](https://github.com/yu-ken0207/amr-cockpit/actions/workflows/tests.yml/badge.svg)](https://github.com/yu-ken0207/amr-cockpit/actions/workflows/tests.yml) [![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-blue)](LICENSE) ![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue) ![ROS 2 + Nav2](https://img.shields.io/badge/ROS%202-Nav2-22314E) ![Kachaka](https://img.shields.io/badge/robot-Kachaka-ff7a00)

**English** | [繁體中文](README.zh-TW.md) | [日本語](README.ja.md)

![Drawing a keep-out zone, driving up to it, a route going around it, then a patrol and its record](docs/images/demo.gif)

The front camera is the windshield, the rear camera is the mirror, and the way ahead is painted on the floor. Draw where the robot may not go, take over with W/A/S/D at any moment, and leave it to patrol on a schedule when nobody is there.

**Works with** [Kachaka](https://kachaka.life/) · any ROS 2 robot with Nav2 (tested on Jazzy with Isaac Sim's Nova Carter) · the built-in simulated robot · your own robot, through [one adapter class](#adding-a-robot).

## Try it in a minute

No robot needed: the simulated one drives round a small office.

```bash
pipx install amr-cockpit
amr-cockpit
```

Or with Docker: `docker run --rm -p 127.0.0.1:8960:8960 ghcr.io/yu-ken0207/amr-cockpit`

Open http://localhost:8960, press **Leave the dock**, and drive with W/A/S/D. To work on the code, run it from a checkout instead: see [Development](#development).

## Highlights

<table>
<tr>
<td width="50%"><img src="docs/images/en/ar-route.jpg" alt="The planned route painted on the camera view"><br><b>Navigation on the camera.</b> Pick a place or click the floor: the route is drawn on the road ahead, like a car's AR navigation.</td>
<td width="50%"><img src="docs/images/en/keep-out.jpg" alt="A keep-out zone shown as a red wall on the camera view"><br><b>Keep-out zones you can see.</b> Drawn on the map, shown as red walls on the camera. Routes go round them; driving by hand stops at their edge.</td>
</tr>
<tr>
<td width="50%"><img src="docs/images/en/reverse.jpg" alt="Reversing with the rear camera as the main view"><br><b>Safe by default.</b> The server looks one second ahead and slows or stops before the body gets within 5 cm of anything. Reversing swaps in the rear camera. Anyone watching can hit STOP.</td>
<td width="50%"><img src="docs/images/en/patrol.jpg" alt="The patrol route editor"><br><b>Scheduled patrols.</b> Put stops on the map, note what to check at each, run it once, then let it go on a schedule. It docks by itself at the end.</td>
</tr>
<tr>
<td width="50%"><img src="docs/images/en/records.jpg" alt="A patrol record with the path and a photo from every stop"><br><b>Every run on record.</b> The path, a photo at every stop with people masked, what it met on the way, and a replay along the map.</td>
<td width="50%"><img src="docs/images/en/phone.jpg" alt="The cockpit on a phone with a touch stick"><br><b>On a phone too.</b> A layout for small screens with a touch stick: push further to go faster, let go to stop.</td>
</tr>
</table>

And more: a **sentry** that walks the place after hours and sends a message when it sees somebody, smoke, or somebody lying on the floor; a **guard** that stands at the door; **follow me** and **show someone the way**; deliveries on a shelf; **notifications** on Discord, Slack, Telegram, LINE or your own webhook; **reports** of a night, a run or a month as PDF and CSV; **incidents** taken and closed, told again while nobody has; **accounts** that can watch, drive or administer, and an **audit log** of who did what; capture runs for 3D reconstruction; what changed since earlier runs; health history; English, 日本語 and 繁體中文. **[All features](docs/features.md)**

### What it is not

Not a developer tool like RViz or Foxglove: there is no topic browser or parameter editor. AMR Cockpit is the console for the people who use the robot day to day.

## More about the simulated robot

The simulated robot drives around a small office with walls, desks, a dock, lidar and two rendered cameras. To see how the page makes up for video delay, set `camera_delay = 0.25` under `[robot.mock]` in the config file: its cameras then lag as a real robot's do. With `walker = true` there, someone walks round the office for it to follow. With `caller = [3.2, 1.4]`, someone crouches there and claps, for cute mode.

Its cameras show the office in 3D: furniture and a wood floor under baked light, people with a body, drawn with OpenGL on the GPU, or on the CPU with Mesa where there is none (about 40 ms a frame). On ARM, `pip install moderngl` first (it is built there, with g++). Where OpenGL cannot start, the log says why and the cameras draw a flat office instead; `AMR_COCKPIT_FLAT_OFFICE=1` asks for the flat one. How the office is made, and how to change it: [tools/office/](tools/office/README.md).

## Drive a Kachaka

1. Turn on the API in the Kachaka app's settings.
2. Install with the Kachaka extra and start it on a machine on the robot's network:

   ```bash
   pipx install "amr-cockpit[kachaka]"
   amr-cockpit
   ```

3. Open http://localhost:8960 and press **Connect your robot** (later: Settings › Robot). **Search the network** lists the Kachakas it finds; pick yours, check its camera picture, and press **Save and restart**.

The choice is saved in `~/.config/amr-cockpit/cockpit.toml`, which the cockpit reads each time it starts. Everything else is set in that file too: start from [`cockpit.example.toml`](cockpit.example.toml), or give another file with `--config`.

The Kachaka API has no password. Anyone on the same network can drive the robot, so turn the API off in the app when you are not using it.

While the cockpit reads the lidar, it keeps spinning, even on the charger. With `rest_on_dock = true` under `[robot.kachaka]`, the cockpit stops reading the lidar, the front camera and object detection while the robot sits on its charger with nothing to do, or has stood elsewhere for a minute with nobody driving. An open page does not wake them: it shows each camera's last picture with its time, and **Show live** streams it for a minute (on a Kachaka reading the front camera alone sets the lidar turning; the back camera does not, and streams all the time). Leaving the dock, driving, a patrol or a task wakes them; the map shows no obstacles the lidar sees until then. It is off by default.

If the router gives the robot another address (after a power cut, for example), the cockpit finds it again by itself: when the robot has been silent for 30 s it looks for it on the same /24 network, by the API port, and takes only the robot with the serial number it remembers (in `kachaka.json` in the data folder), so another Kachaka on the network is never used instead. It then sends a message with the new address. Reserving an address for the robot on the router keeps this from happening.

### Start at boot

Scheduled patrols and the low-battery return home only work while the server runs. To have it start when the machine does (Linux with systemd), add `--install-service` to the command you start it with:

```bash
amr-cockpit --config cockpit.toml --install-service
```

That installs a systemd user service running it with the same options, starts it, and lets it start before anyone logs in. If that last step needs root, it prints the one command to run. `--remove-service` takes it away, and Settings › Robot shows whether it is on. Its output: `journalctl --user -u amr-cockpit -f`. In Docker, run the container with `--restart unless-stopped` instead.

To restart it, or swap in a newer web page, without cutting off what the robot is doing, wait until it rests on its dock with nothing running: `until python tools/idle_check.py; do sleep 60; done && systemctl --user restart amr-cockpit`. To move a clone run this way to a newer commit, `python tools/update_live.py --to origin/main --wait 3600` does that wait, builds the page, restarts it and goes back if it does not come up. To send the robot home, or pause the sentry, from that machine without a page: `python tools/send.py home --take`, `python tools/send.py sentry_stop`.

## Drive a ROS 2 robot with Nav2

The ROS 2 adapter is an ordinary ROS 2 node: it reads a laser scan, odometry, tf, the map and cameras, and drives with `cmd_vel` and Nav2's `navigate_to_pose`. It uses rclpy from your ROS 2 install (tested with Jazzy, on NVIDIA Isaac Sim's Nova Carter).

```bash
source /opt/ros/jazzy/setup.bash              # and ROS_DOMAIN_ID and RMW as the robot uses them
python3 -m venv ~/amr-cockpit                 # with the Python your ROS 2 uses, so rclpy loads
~/amr-cockpit/bin/pip install "amr-cockpit[ros2]"
~/amr-cockpit/bin/amr-cockpit
```

In Settings › Robot, choose **ROS 2 with Nav2** and press **Read topics**: the lidar, odometry, map, Nav2 and camera topics are filled in from what the robot publishes, and `use_sim_time` is turned on when there is a `/clock`. Pick a body (Nova Carter, TurtleBot 4, or its measures) and press **Save and restart**. The same settings live under `[robot.ros2]` in the config file (see [`cockpit.example.toml`](cockpit.example.toml)). A camera's mounting comes from tf, or from `mount` when tf has no frame for it. Saved places are in the config file too; the one with the id `home` is where Home and the end of a patrol go. A lidar that sends part of a turn at a time, as simulated ones often do, is pieced together over 0.4 s. With a simulator, set `use_sim_time = true`.

## Keys

| Key | Action |
|---|---|
| W / ↑ | Forward |
| A, D / ←, → | Turn; with forward, steer |
| S / ↓ | Reverse (rear camera becomes the main view); A and D steer like a car while reversing |
| Shift (hold) | Slow |
| Space | Stop and cancel what the robot is doing; if you are only watching, emergency stop |
| Click the floor | Pick that spot |
| Enter / Esc | Go to the spot picked / clear it |
| P / T / M / L | Photo / depth camera / full map / lights |

One person drives at a time. Opening the page only watches; when nobody has control, a drive key or any command takes it. Any drive key takes over from navigation.

On a phone or tablet there is a stick instead of keys: push it the way to go, further for faster, and let go to stop. Pulling it back reverses and steers like the keys do. On a phone the other buttons, and the top speed and turning speed, are in the Menu.

A gamepad (Xbox layout) drives too: hold LB, then the left stick goes forward and back and the right stick steers; RB drives slowly and B stops. Let go of LB and the robot stops.

Every drive by hand is recorded, cameras included (people masked), to replay under **Drives**: see [Drive records](docs/drive-records.md).

## Configuration

See [`cockpit.example.toml`](cockpit.example.toml). The important part is who may connect:

```toml
[auth]
allow_networks = ["127.0.0.0/8", "::1/128"]   # no sign-in needed from here
token = ""                                     # everyone else signs in with this; empty: no token
```

To give each person an account and choose who can only watch, who can drive and who can change settings, see [Accounts and roles](docs/accounts.md). To reach the cockpit from outside without a VPN (a Cloudflare Tunnel, and STUN/TURN for the video), see [From outside](docs/remote.md). To give the robot a task in one sentence, typed or spoken, carried out by an assistant that asks a language model on your own network only when something comes up, see [The assistant](docs/assistant.md). To run several robots from one cockpit, with tasks for the nearest free one, see [Several robots](docs/fleet.md). For a Kachaka that carries on by itself when it cannot reach the cockpit, see [On its own when the link drops](docs/onboard.md).

The token can also be set with the `AMR_COCKPIT_TOKEN` environment variable. Keep-out zones, photos and patrol records are stored under `data_dir` (without one, in `~/.local/share/amr-cockpit`, or where `AMR_COCKPIT_DATA` says).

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
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
(cd web && npm ci && npm run build)        # Node.js 20 or newer
.venv/bin/python -m amr_cockpit --adapter mock
.venv/bin/python -m pytest              # server tests (the mock robot drives in some; the detector's run when it is installed)
(cd web && npm test && npm run typecheck)
(cd web && npm run dev)                 # http://localhost:5173, forwards to a server on 8960
```

To contribute, see [CONTRIBUTING.md](CONTRIBUTING.md). Report security problems privately as [SECURITY.md](SECURITY.md) explains. Changes between versions are in [CHANGELOG.md](CHANGELOG.md).

## License

[Apache License 2.0](LICENSE). Kachaka is a trademark of Preferred Robotics, Inc. AMR Cockpit is an independent project.
