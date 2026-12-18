# Roadmap

What comes next, roughly in order. Each item is something people operating robots remotely ask for, and each fits what AMR Cockpit is for: driving and running robots from the browser, including when nobody is on site.

Nothing is scheduled next. Ask for what you need in an issue.

Done since the first version:

- Scheduled patrols: routes of stops with what to check at each, a trial run, schedules, records with what was met on the way and a map replay, people masked in stored photos, and an agent API to review runs. See [docs/patrol.md](docs/patrol.md).
- Click a spot on the floor in the camera view to drive there along a route that avoids keep-out zones.
- Kachaka manual driving moves at the speed you ask for (measured within 5%).
- A ROS 2 / Nav2 adapter, the second robot type after Kachaka (tested on Isaac Sim's Nova Carter).
- A phone and tablet layout, with a touch stick: the further it is pushed, the faster the robot goes.
- Health history: availability, battery, errors that come back, charging and patrols, over a day, a week or a month.
- WebRTC video (optional, `amr-cockpit[webrtc]`): far less bandwidth than MJPEG, on the same network or through a VPN.
- Inspection history: each stop over the runs, side by side, with skipped, abnormal and changed stops flagged.
- Notifications on Discord, Slack, Telegram, LINE and webhooks of your own. See [docs/notifications.md](docs/notifications.md).
- Accounts with roles: watch, drive, or administer. See [docs/accounts.md](docs/accounts.md).
- Drive records: cameras, map position, keys and commands on one timeline, to replay. See [docs/drive-records.md](docs/drive-records.md).
- Gamepad driving.
- From outside without a VPN: a Cloudflare Tunnel, and WebRTC video through STUN and TURN. See [docs/remote.md](docs/remote.md).
- Several robots in one cockpit, on one map, with tasks for the nearest free one. See [docs/fleet.md](docs/fleet.md).
- One-sentence commands, typed or spoken, planned by a language model on your own network. See [docs/assistant.md](docs/assistant.md).
- Agents that do more than review a patrol: they ask for a closer look while it drives, and send the robot steps to run, a person always first. See [docs/patrol.md](docs/patrol.md#agent-api).

Not planned: a web terminal, parameter editing and topic inspection. Those are developer tools, and dedicated visualization tools already do them well.
