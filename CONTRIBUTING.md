# Contributing to AMR Cockpit

Thanks for taking a look. Bug reports, fixes, new robot adapters and translations are all welcome.

## Before you start

- **Bugs**: open an issue with what you did, what you expected and what happened. Say which robot (Kachaka, ROS 2 + Nav2, or the simulated one), the browser, and paste the server log around the time it went wrong.
- **Features**: open an issue first, so we can agree on the idea before you spend time on it. [ROADMAP.md](ROADMAP.md) lists what is planned and what is not (web terminals, parameter editors and topic browsers stay out: AMR Cockpit is for the people who use the robot day to day, not a developer tool).
- **Security problems**: please do not open a public issue. See [SECURITY.md](SECURITY.md).

## Set up

You need Python 3.11+ and Node 22.

```bash
python -m venv .venv
.venv/bin/pip install -e ".[dev]"            # add kachaka, ros2, people or webrtc extras if you work on those
(cd web && npm ci)
```

Run against the simulated robot, no hardware needed:

```bash
.venv/bin/python -m amr_cockpit --adapter mock   # http://localhost:8960
(cd web && npm run dev)                      # http://localhost:5173, forwards to the server on 8960
```

## Tests

CI runs these on every pull request; please run them before you open one.

```bash
.venv/bin/python -m pytest -n 16 --dist worksteal  # all of them; fewer than 16 on a small machine
.venv/bin/python -m pytest -n 16 -m "not slow"       # without the longest drives
(cd web && npm test && npm run typecheck)
```

Many server tests drive the simulated robot in real time and mostly wait: side by side they take a few minutes, one after another over half an hour. Mark one that takes 40 s or more `@pytest.mark.slow`: those are spread over the workers. Add a test for each bug you fix and each behaviour you add.

## Changing the protocol

Every message between the browser and the server is defined once, in `amr_cockpit/protocol.py`. After changing it, regenerate the schema and the TypeScript types (a test fails if they drift):

```bash
.venv/bin/python -m amr_cockpit.protocol > schema/protocol.schema.json
(cd web && npm run gen:protocol)
```

## Adding a robot

Subclass `RobotAdapter` in `amr_cockpit/adapters/base.py` and register it in `adapters/__init__.py`. The section [Adding a robot](docs/development.md#adding-a-robot) lists what to fill in; `adapters/mock.py` is the smallest example and `adapters/ros2.py` the most general. The UI only shows what your adapter lists in `features`, so you can start with driving and add more later.

If your adapter talks to real hardware, describe in the pull request how you tested it on the robot.

## Safety

Changes to `teleop.py`, `safety.py`, `zones.py`, `planner.py` or the emergency stop need extra care. Say in the pull request what could make the robot move when it should not, and how the tests cover it. Never weaken a check just to make a test pass.

## Text in the interface

The UI is in English, Japanese and Traditional Chinese. Add new strings to all three (English is fine as a placeholder if you do not speak the others; say so in the pull request). Keep labels short and use the words the platform's own settings use.

## Pull requests

- One topic per pull request; small ones are reviewed faster.
- Commit messages: a short summary line in English, then what changed and why.
- Update the README or `docs/` when behaviour changes, and add a line to [CHANGELOG.md](CHANGELOG.md) under "Unreleased".

By contributing you agree that your work is licensed under the [Apache License 2.0](LICENSE), the same as the project.
