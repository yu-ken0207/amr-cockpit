# AMR Cockpit

**Drive your robot like a car, from any browser. After hours, it keeps watch for you.**

[![Tests](https://github.com/yu-ken0207/amr-cockpit/actions/workflows/tests.yml/badge.svg)](https://github.com/yu-ken0207/amr-cockpit/actions/workflows/tests.yml) [![PyPI](https://img.shields.io/pypi/v/amr-cockpit)](https://pypi.org/project/amr-cockpit/) [![Docker](https://img.shields.io/badge/docker-ghcr.io-2496ED)](https://github.com/yu-ken0207/amr-cockpit/pkgs/container/amr-cockpit) [![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-blue)](LICENSE)

**English** | [繁體中文](README.zh-TW.md) | [日本語](README.ja.md)

![The robot drives along a route painted on the camera view, then walks the office at night, finds somebody on the floor and tells a phone, compares patrol photos, and carries out a sentence](docs/images/demo.gif)

AMR Cockpit is the page people open to use a mobile robot day to day: drive it, send it somewhere, let it patrol and stand watch, and see what it found. It runs on your own machine, and photos are judged by a model on your own network.

**Works with** [Kachaka](https://kachaka.life/), any ROS 2 robot with Nav2 (tested on Jazzy with Isaac Sim's Nova Carter), and [your own robot](docs/development.md#adding-a-robot) through one adapter class.

## Try it in a minute

No robot needed: a simulated one drives round a small office.

```bash
pipx install amr-cockpit
amr-cockpit
```

Or with Docker: `docker run --rm -p 127.0.0.1:8960:8960 ghcr.io/yu-ken0207/amr-cockpit`

Open http://localhost:8960, press **Leave the dock**, then **Drive**, and use W/A/S/D.

## What it does

<table>
<tr>
<td width="50%"><img src="docs/images/en/sentry.jpg" alt="The sentry has found somebody lying on the floor and stays with them"><br><b>Watches after hours.</b> It walks the place by itself, looks for people, smoke and somebody lying on the floor, and stays with what it found.</td>
<td width="50%"><img src="docs/images/en/phone.jpg" alt="The alert open on a phone, with its photo and a button to take it"><br><b>Tells you in one sentence.</b> With a photo and a link, on Discord, Slack, Telegram, LINE or your own webhook. Somebody takes it and closes it; until then it is told again.</td>
</tr>
<tr>
<td width="50%"><img src="docs/images/en/changes.jpg" alt="Two photos of the same place, a new box marked in the second"><br><b>Sees what changed.</b> Patrols photograph every stop on a schedule and set each photo beside the last one. People are masked.</td>
<td width="50%"><img src="docs/images/en/assistant.jpg" alt="A sentence typed to the assistant and the steps it made of it"><br><b>Does what you say.</b> Type or speak a job. It shows the steps, and nothing moves until you press Start.</td>
</tr>
<tr>
<td width="50%"><img src="docs/images/en/drive.jpg" alt="Driving view with the planned route on the floor and a keep-out zone as a red wall"><br><b>Drives like a car.</b> The route is on the road ahead, keep-out zones are walls you can see, and it slows down before it touches anything.</td>
<td width="50%"><img src="docs/images/en/home.jpg" alt="The home page: map, cameras, what comes next and the assistant"><br><b>Everything on one page.</b> Map, cameras, what it does next, and an emergency stop anyone watching can press. On a phone too.</td>
</tr>
</table>

It also follows you, shows visitors the way, delivers on a shelf, stands guard at a door, runs several robots at once, writes PDF reports, and keeps accounts and an audit log. **[All features](docs/features.md)**

It is not a developer tool: there is no topic browser or parameter editor.

## Connect your robot

| Robot | Install | Then |
|---|---|---|
| Kachaka | `pipx install "amr-cockpit[kachaka]"` | Press **Connect your robot**: it finds the robot on your network. [Steps](docs/setup.md#drive-a-kachaka) |
| ROS 2 with Nav2 | `pip install "amr-cockpit[ros2]"` with your ROS 2's Python | **Read topics** fills in the lidar, map and cameras. [Steps](docs/setup.md#drive-a-ros-2-robot-with-nav2) |
| Your own | One Python class | [Adding a robot](docs/development.md#adding-a-robot) |

Driving, maps, zones, scheduled patrols and seeing people need no model. Judging photos (smoke, somebody lying down, what changed) and the assistant need one behind an OpenAI-compatible server such as Ollama: `gemma4:12b` fits a 12 GB graphics card, and nothing has to go to a cloud. Set it in **Settings › Models**.

## How well it sees

Measured with `gemma4:12b`. These are small tests of our own, not a guarantee.

| Test | Result |
|---|---|
| A box drawn into 80 real patrol photos: found | 67 of 80 |
| The same 80 photos with nothing new: something reported | 2 of 80 |
| Flames in frames from public fire videos: seen | 37 of 38 |
| Smoke in frames from public smoke videos: seen | 40 of 50 |
| Small flames or thin smoke drawn into office photos: seen | 28 of 60 |
| A figure lying on the floor of the simulated office: found within two minutes of the sentry's start | 4 of 11 |
| Photos and frames without fire or smoke: something reported | 0 of 177 |
| Office talk that was not for the robot: acted on | 1 of 210 |

Small fires and thin smoke are missed about half the time, and somebody lying down more often than that in the simulator. Keep your smoke alarms: this does not replace them. How each was measured: [docs/results.md](docs/results.md).

## Safety: what it does and does not do

- **Emergency stop for everyone.** The red STOP button works for anyone watching, not only the driver (viewers can also press Space). It stops manual driving, routes and the robot's own command, and stays latched: nothing moves, not even the low-battery return home, until someone presses Release twice.
- Collision checks use the 2D lidar only. Things below or above the lidar plane (cables, table edges) are not seen.
- If the lidar cannot see behind the robot (Kachaka), reversing is capped at 0.1 m/s and avoids the walls on the map and what the lidar saw in the last 10 seconds. Anything new behind the robot shows only in the rear camera.
- No manual driving while the robot is docked, runs its own command, reports an error, or carries a shelf (the safety box covers only the robot body).
- Keep-out zones are enforced by the cockpit, not the robot. To have the robot's own planner avoid an area as well, set the same zone in the robot's software. Picking a shelf up and setting it down are left to the robot; the cockpit stops them before they reach a zone.
- A patrol drives the same planned routes, with the same keep-out zone checks. The emergency stop ends it where it is, and a drive key takes control and pauses it.
- This is a remote driving tool, not a safety-rated system. Keep someone responsible for the robot's surroundings.

## Documentation

- **Set up**: [robots and configuration](docs/setup.md), [accounts](docs/accounts.md), [from outside](docs/remote.md), [several robots](docs/fleet.md)
- **Use**: [driving](docs/driving.md), [patrols](docs/patrol.md), [sentry](docs/sentry.md), [guard](docs/guard.md), [assistant](docs/assistant.md), [notifications](docs/notifications.md), [incidents](docs/incidents.md), [reports](docs/reports.md)
- **Build on it**: [development](docs/development.md), [MCP tools](docs/mcp.md), [agent API](docs/patrol.md#agent-api)
- **Project**: [roadmap](ROADMAP.md), [changelog](CHANGELOG.md), [contributing](CONTRIBUTING.md), [security](SECURITY.md)

Something does not work, or your robot is not on the list? [Open an issue](https://github.com/yu-ken0207/amr-cockpit/issues/new/choose).

## License

[Apache License 2.0](LICENSE). Kachaka is a trademark of Preferred Robotics, Inc. AMR Cockpit is an independent project.
