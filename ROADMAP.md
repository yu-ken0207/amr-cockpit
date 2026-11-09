# Roadmap

What comes next, roughly in order. Each item is something people operating robots remotely ask for, and each fits what AMR Cockpit is for: driving and running robots from the browser, including when nobody is on site.

| | Feature | Why |
|---|---|---|
| 1 | **Inspection history.** Photos of the same spot over time, side by side, with changes flagged. | Turns evidence photos into something you can compare. |
| 2 | **Video across the internet without a VPN** (WebRTC through STUN and TURN). | Reaching a robot from anywhere without setting up a VPN. |
| 3 | **Several robots on one map.** | One site often has more than one robot. |
| 4 | **Record and replay a drive.** Cameras, map position and commands on one timeline. | Reviewing incidents afterwards. |
| 5 | **Gamepad driving.** | Finer speed and steering than keys (the protocol already takes how far a stick is pushed). |
| 6 | **Accounts, roles and notifications** (for example webhooks to chat tools). | Needed once teams and companies use it. |

Also planned:

- **Agents that do more than review a patrol**: ask for a closer look at the current stop, then drive through the cockpit's planner (stages B and C in [docs/patrol.md](docs/patrol.md#agent-api)).

Done since the first version:

- Scheduled patrols: routes of stops with what to check at each, a trial run, schedules, records with what was met on the way and a map replay, people masked in stored photos, and an agent API to review runs. See [docs/patrol.md](docs/patrol.md).
- Click a spot on the floor in the camera view to drive there along a route that avoids keep-out zones.
- Kachaka manual driving moves at the speed you ask for (measured within 5%).
- A ROS 2 / Nav2 adapter, the second robot type after Kachaka (tested on Isaac Sim's Nova Carter).
- A phone and tablet layout, with a touch stick: the further it is pushed, the faster the robot goes.
- Health history: availability, battery, errors that come back, charging and patrols, over a day, a week or a month.
- WebRTC video (optional, `amr-cockpit[webrtc]`): far less bandwidth than MJPEG, on the same network or through a VPN.

Not planned: a web terminal, parameter editing and topic inspection. Those are developer tools, and dedicated visualization tools already do them well.
