# Development

**English** | [繁體中文](development.zh-TW.md) | [日本語](development.ja.md)

[Back to the README](../README.md)

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
(cd web && npm ci && npm run build)        # Node.js 20 or newer
.venv/bin/python -m amr_cockpit --adapter mock
.venv/bin/python -m pytest              # server tests (the mock robot drives in some; the detector's run when it is installed)
(cd web && npm test && npm run typecheck)
(cd web && npm run dev)                 # http://localhost:5173, forwards to a server on 8960
```

To contribute, see [CONTRIBUTING.md](../CONTRIBUTING.md). Report security problems privately as [SECURITY.md](../SECURITY.md) explains. Changes between versions are in [CHANGELOG.md](../CHANGELOG.md).

## How it is built

Each file begins with a line that says what it is for.

```
amr_cockpit/                                                    Python server (FastAPI)
  adapters/                                                     one module per robot: base.py (the interface), kachaka.py, ros2.py, mock.py
  teleop.py, safety.py, zones.py                                driving by hand, collision checks, keep-out zones
  planner.py, route_runner.py, corridor.py                      routes round walls and zones, following them, new things in the way
  maps.py, own_places.py, things.py                             maps, saved places, where things were seen
  patrol.py, scheduler.py, onway.py, recording.py               patrols, their times, what is recorded on the way
  compare.py, coverage.py, patrol_judge.py                      what changed since earlier runs, what the photos show, and a model's judgement
  sentry.py, guard.py, lookout.py                               watching after hours, at one spot, and while a task runs
  judge.py, models.py, people.py, look.py                       the models behind it: judging photos, people, likeness
  alerts.py, notify.py, incidents.py, digest.py                 what is told, where to, who takes it, the morning message
  assistant.py, actions.py, commands.py, todo.py, orders.py     a sentence into steps, doing them, slash commands, the list, standing orders
  chats.py, hearing.py, addressed.py                            conversations, voice, whether it was said to the robot
  mcp_server.py, asks.py                                        tools and questions for an outside AI agent
  shelf_mover.py, delivery.py, finder.py, guide.py, follow_me.py  moving shelves, deliveries, finding, showing the way, following
  capture.py, capture_plans.py, reshoot.py, area.py             photo runs for a 3D reconstruction
  twin_sync.py, dry_run.py, sim2real.py                         a simulated twin beside the real robot
  access.py, auth.py, audit.py, privacy.py                      roles, sign-in, the audit log, masking people
  records.py, reports.py, report_pdf.py                         what the records say, in words, as PDF and as CSV
  server.py, protocol.py                                        pages and WebSocket; every message, versioned
web/                                                            React + TypeScript + Vite
  src/api/                                                      WebSocket link, REST, generated protocol types
  src/features/                                                 one folder for each part of the page
  src/i18n/                                                     texts in English, Traditional Chinese and Japanese
schema/                                                         generated JSON schema of the protocol
```

The browser and server talk JSON over one WebSocket (state ten times a second, commands back) plus a few REST endpoints and MJPEG camera streams (or, with the webrtc extra, WebRTC video); each MJPEG frame says its length and when it was taken (`X-Taken`, on the clock of the state messages' `at`), so the page reads them one by one and knows how old each is. `protocol.py` is the single definition; `python -m amr_cockpit.protocol > schema/protocol.schema.json` and `npm run gen:protocol` regenerate the schema and the TypeScript types, and a test fails if they drift.

### Adding a robot

Subclass `RobotAdapter` in `amr_cockpit/adapters/base.py`:

- describe the robot: `body` (footprint), `lidar`, `cameras` (where each one sits and how it is tilted, used to draw the path and to find the floor spot you click; if your robot publishes a static TF, read them from it as the Kachaka adapter does), `max_linear`, `max_angular`, and `features` (what the UI should offer: `map`, `navigation`, `docking`, `speech`, `lights_front`, ...);
- fill the data store from your own threads: `status`, `scan`, `odom`, `pose`, camera JPEGs;
- implement `set_velocity` and `release`, plus whichever commands your features promise.

Register it in `adapters/__init__.py`. The UI hides everything the robot does not list in `features`. `adapters/ros2.py` shows one for any ROS 2 robot with Nav2.
