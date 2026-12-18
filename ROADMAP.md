# Roadmap

What comes next, roughly in order. Each item is something people operating robots remotely ask for, and each fits what AMR Cockpit is for: driving and running robots from the browser, including when nobody is on site.

Next, in this order unless an issue asks louder:

1. **Several floors, lifts and doors.** One robot covers a building: a map for each floor, the cockpit switches between them, and the robot takes the lift and passes doors through an adapter for the building's own systems (a lift's dispatch API, a door's access control). Patrols, the sentry and tasks plan across floors. Today a robot stays on one map.
2. **Reports to hand on.** A patrol, a sentry night or a time range as a PDF and a CSV: the stops and their photos, what was abnormal or changed, what was skipped and why. Sent with the summary message, or fetched by date. Findings can open a work order in a maintenance system through a webhook made for it. Today the records are read on the page.
3. **Gauges and heat.** Readings at a stop, not only photos: an analogue gauge or a display read from the photo, kept over time with limits that alert, and a thermal camera where the robot carries one, with hot and cold spots flagged. For plant rooms and factory floors rather than offices.
4. **Standard interfaces.** Speak the robot fleet standards an operator's other systems use (VDA 5050, and ISO 21423 when it is published), so the cockpit can take orders from a fleet manager or hand its robots to one, alongside robots of other makes.
5. **Incidents from first alert to closed.** Each alert becomes an incident with who took it, what was done and when it was closed, with reminders while nobody has, handing on to an on-call service, and the time to close over a month.
6. **Audit log.** Who signed in, drove, started or stopped what, and changed which setting, when and from where, kept and searchable by an admin, for a security review.
7. **On its own when the link drops.** When the robot cannot reach the cockpit's machine (the network down, that machine off), it does not just stand there: it ends what it was doing safely, goes back to its dock, and keeps the night's work that it can do by itself, such as the sentry's walks and alerts sent from the robot's side, keeping records to hand back when the link returns. How much is possible depends on what runs on the robot: a Kachaka keeps only what its own app can do, a ROS 2 robot can run part of the cockpit beside Nav2.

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
