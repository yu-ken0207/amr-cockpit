# Connecting and setting up

**English** | [繁體中文](setup.zh-TW.md) | [日本語](setup.ja.md)

[Back to the README](../README.md)

## Drive a Kachaka

1. Turn on the API in the Kachaka app's settings.
2. Install with the Kachaka extra and start it on a machine on the robot's network:

   ```bash
   pipx install "amr-cockpit[kachaka]"
   amr-cockpit
   ```

3. Open http://localhost:8960 and press **Connect your robot** (later: Settings › Robot). **Search the network** lists the Kachakas it finds; pick yours, check its camera picture, and press **Save and restart**.

The choice is saved in `~/.config/amr-cockpit/cockpit.toml`, which the cockpit reads each time it starts. Everything else is set in that file too: start from [`cockpit.example.toml`](../cockpit.example.toml), or give another file with `--config`.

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

In Settings › Robot, choose **ROS 2 with Nav2** and press **Read topics**: the lidar, odometry, map, Nav2 and camera topics are filled in from what the robot publishes, and `use_sim_time` is turned on when there is a `/clock`. Pick a body (Nova Carter, TurtleBot 4, or its measures) and press **Save and restart**. The same settings live under `[robot.ros2]` in the config file (see [`cockpit.example.toml`](../cockpit.example.toml)). A camera's mounting comes from tf, or from `mount` when tf has no frame for it. Saved places are in the config file too; the one with the id `home` is where Home and the end of a patrol go. A lidar that sends part of a turn at a time, as simulated ones often do, is pieced together over 0.4 s. With a simulator, set `use_sim_time = true`.

## Configuration

See [`cockpit.example.toml`](../cockpit.example.toml). The important part is who may connect:

```toml
[auth]
allow_networks = ["127.0.0.0/8", "::1/128"]   # no sign-in needed from here
token = ""                                     # everyone else signs in with this; empty: no token
```

A network lets people in without signing in only when they open the cockpit at an IP address or at a name no website can have: a single word (`robot-pc`), `localhost`, or one ending in `.local`, `.internal`, `.home.arpa` or `.ts.net`. Otherwise a website could point its own name at this machine and use the cockpit from a browser on your network. If you open it at another name, say so, or everyone there has to sign in:

```toml
[server]
names = ["cockpit.example.com"]
```

A page of another website cannot change anything here either, whoever has it open: such a request is refused (403, `other_site`). Programs that call the API are not affected. A proxy in front of the cockpit has to pass on the `Host` header or send `X-Forwarded-Host`.

To give each person an account and choose who can only watch, who can drive and who can change settings, see [Accounts and roles](accounts.md). To reach the cockpit from outside without a VPN (a Cloudflare Tunnel, and STUN/TURN for the video), see [From outside](remote.md). To give the robot a task in one sentence, typed or spoken, carried out by an assistant that asks a language model on your own network only when something comes up, see [The assistant](assistant.md). To run several robots from one cockpit, with tasks for the nearest free one, see [Several robots](fleet.md). For a Kachaka that carries on by itself when it cannot reach the cockpit, see [On its own when the link drops](onboard.md).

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

## More about the simulated robot

The simulated robot drives around a small office with walls, desks, a dock, lidar and two rendered cameras. To see how the page makes up for video delay, set `camera_delay = 0.25` under `[robot.mock]` in the config file: its cameras then lag as a real robot's do. With `walker = true` there, someone walks round the office for it to follow. With `caller = [3.2, 1.4]`, someone crouches there and claps, for cute mode.

Its cameras show the office in 3D: furniture and a wood floor under baked light, people with a body, drawn with OpenGL on the GPU, or on the CPU with Mesa where there is none (about 40 ms a frame). On ARM, `pip install moderngl` first (it is built there, with g++). Where OpenGL cannot start, the log says why and the cameras draw a flat office instead; `AMR_COCKPIT_FLAT_OFFICE=1` asks for the flat one. How the office is made, and how to change it: [tools/office/](../tools/office/README.md).
