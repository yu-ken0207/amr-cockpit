# Roadmap

What comes next, roughly in order. Each item is something people operating robots remotely ask for, and each fits what AMR Cockpit is for: driving and running robots from the browser, including when nobody is on site.

Next, in this order unless an issue asks louder:

1. **Several floors, lifts and doors.** One robot covers a building: a map for each floor, the cockpit switches between them, and the robot takes the lift and passes doors through an adapter for the building's own systems (a lift's dispatch API, a door's access control). Patrols, the sentry and tasks plan across floors. Today a robot stays on one map.
2. **Gauges and heat.** Readings at a stop, not only photos: an analogue gauge or a display read from the photo, kept over time with limits that alert, and a thermal camera where the robot carries one, with hot and cold spots flagged. For plant rooms and factory floors rather than offices.
3. **Standard interfaces.** Speak the robot fleet standards an operator's other systems use (VDA 5050, and ISO 21423 when it is published), so the cockpit can take orders from a fleet manager or hand its robots to one, alongside robots of other makes.
4. **On its own when the link drops, on ROS 2 robots too.** A Kachaka carries on by itself when it cannot reach the cockpit (see below); a ROS 2 robot could run the same agent beside Nav2.

Done since the first version:

- Audit log: who signed in, drove, started or stopped what and changed which setting, when and from which address and device, kept for a year, read and saved as CSV by an admin. See [docs/audit.md](docs/audit.md).
- Incidents from first alert to closed: taken and closed with what it was, told again while nobody has and then to another channel, counted in the reports. See [docs/incidents.md](docs/incidents.md). Handing on to an on-call service goes through the webhook channel.
- Reports to hand on: a sentry night, a patrol run or a span of days as PDF and CSV, with the map, charts and photos, linked from the summary message, and the numbers defined. See [docs/reports.md](docs/reports.md). A webhook that opens a work order is not done.
- On its own when the link drops (Kachaka): an agent on the robot carries on with the patrol or sentry, or goes home, keeps the schedule, and hands the robot and its records back when the link returns; the channels are kept on the robot sealed. See [docs/onboard.md](docs/onboard.md).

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
