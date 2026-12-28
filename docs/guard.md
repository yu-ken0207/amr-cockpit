# Guard

The robot stands at one place and watches: on its dock, or at a spot chosen on the map, such as beside the door. When somebody turns up it says so in a message, and only then turns its lights on. The sentry (`docs/sentry.md`) walks the place; the guard stands still. The idea is a car's sentry mode: watch while parked, wake for what moves. Code: `amr_cockpit/guard.py`.

## Starting and stopping

- **Tasks › Guard**: where (the dock, or a spot: a click on the map and a drag for the way it faces), and until when (30 minutes, an hour, 06:00 the next morning, or until Stop). Start.
- **Stop guard** (the banner, the panel) ends it: off a spot it goes home. Anyone may stop it, as anyone may stop the sentry.
- The first version starts by hand only; guarding in set hours comes later.

## What comes first

While it guards, the guard has the robot: a scheduled patrol does not set off (it waits, then is skipped, and its record says why: `guard_running`), the sentry stands down (paused, and goes on a minute after the guard has ended, in its hours), and nobody drives the robot or sends it anywhere. The emergency stop works as ever; after one is released the guard goes on.

## How it watches

1. **Learning**: at its place (on a spot, facing the way chosen), it records the lidar for a while (60 s) as how the place looks: what it saw then is the room, not somebody in it. Nothing else runs: no camera, no agent, no lights.
2. **Something moving**: lidar points where the room was clear are gathered into clumps. A clump the size of a person (0.2 to 0.8 m across) that keeps moving (1 s, by 0.15 m at least) is somebody perhaps. Smaller clumps, and clumps that stand still (something put down), are not.
3. **Looking**: on a spot, when it is out of the front camera's view, the robot turns to it on the spot. On the dock it does not turn (turning would take it off the dock): what the front camera cannot see is recorded from the lidar only.
4. **Lights off, a picture**: the agent is asked whether a real person is in it (the sentry's question). Without an agent, the robot's own person detector says. A picture too dark to tell (mean grey below 20) is not lit up to make sure: it counts as **somebody perhaps**.
5. **Telling**: a message, with the picture, a map of where the lidar saw them, and a link to the live camera. Somebody the agent saw: 🚨, with the mention. Somebody perhaps: ⚠️, without it. Not a person: recorded only.
6. **Lights last**: then the front light goes on, and a second picture is taken and sent after the first. It says nothing by default and follows nobody: on a spot it turns to keep them in view; on the dock it stays as it is.
7. **Gone**: once the lidar has not seen them for a while (30 s), the lights go off and it faces the way it was set again. The same place (within 1.5 m) is not told again for 10 minutes.

## Its battery

On a spot the robot loses about 27 % an hour standing (as much as driving: health records, November 2026), and charges about 46 % an hour. At 30 % it goes home and guards from the dock while it charges (learning the room again there); at 90 % it goes back to its spot and its heading.

## Settings (Settings › Guard)

Everything above that is a number or a choice: learning time, a person's size, how long they keep moving, how long gone, the quiet time and distance, turning to them on a spot, lights last, saying the sentry's line when the lights go on, telling somebody perhaps, the mention for each, and the battery to go home at and back at.

## Records

Each guard is kept in `data/guard/<id>/` (`session.json` and its photos) and shows in Patrol › Records beside the sentry's stretches: when and where, and each sighting with the time, what the agent said, the pictures before and after the lights, and where the lidar saw them.

People are masked in the photos kept and sent. The one before that is kept beside it in `originals/`, on the cockpit's machine only: it is never sent, only an admin can open it (**Show the original** in the record), and the [audit log](audit.md) keeps who did. Records, originals with them, are deleted after 30 days. With **Masks people in its photos** off nothing is masked, neither kept nor sent.

## Protocol

- WebSocket: `{"t": "guard_start", "where": "dock" | "spot", "x", "y", "yaw", "until"}` (x, y, yaw for a spot; `until` a Unix time, or null until Stop), `{"t": "guard_stop"}`. The state has `guard` (`GuardLive`) while one runs.
- REST: `GET /api/guard/sessions`, `GET /api/guard/sessions/{id}`, `GET /api/guard/sessions/{id}/photos/{name}`, for admins `GET /api/guard/sessions/{id}/originals/{name}` (the names in a sighting's `originals`). The settings are `GuardSettings` in the patrol settings.
