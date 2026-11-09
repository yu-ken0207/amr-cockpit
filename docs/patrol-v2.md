# Patrols, second version: no blind spots, compared night to night

Design, agreed. Step 1 of the build order (events and reactions, Discord) is built; the rest is not yet. It extends [patrol.md](patrol.md), which stays the spec for routes, schedules and records.

The first version drives to stops and photographs them. The second one photographs everything the lidar sees near the route, so the record of a run is a complete picture of the place, and compares that picture with last night and the nights before to say what appeared, what is gone and what changed. Some events cannot wait for the end of the run (somebody lying on the floor, smoke), so the comparison runs in two layers: a fast one while the robot drives and a full one when the run ends. Alerts go to Discord.

## Events and reactions

A settings page lists the events the patrol watches for. Each event has:

- **live**: checked, it is looked for while the robot drives (fast layer); unchecked, it is reported when the run ends (full layer)
- **severity**: low, medium or high
- **reaction**: *notify and drive on*, or *stop and take a closer look* (below)
- **Discord**: whether it is posted

| Event | Live by default | Severity | Reaction |
|---|---|---|---|
| Someone lying on the floor | yes | high | stop and take a closer look |
| Smoke or flames | yes | high | stop and take a closer look |
| Something new in the way | no | medium | notify |
| Something gone | no | low | notify |
| Door left open | no | medium | notify |
| Somebody there after hours | no | low | notify |

Any event can be switched to live or back, and new events can be added: a name and a line saying what to look for ("water leak: is there water on the floor"), which is handed to the agent that judges the photos. Settings are stored on the server (`data/patrol/settings.json`; the Discord webhook URL in a file of its own that only the server's user can read).

**Stop and take a closer look**: the patrol pauses, turns toward the spot when its position is known (from the lidar, or given by the agent with its verdict), drives up to about 1.5 m from it when a route there exists, takes three photos with each camera, then drives on. The pause is recorded in the run. Talking to people on site is not part of this: the robot's microphones are not open to the API.

## Discord

- A webhook URL entered on the settings page, stored on the server and never shown again in full; a button sends a test message.
- A message per event: what, severity, where (stop or map position), time, the masked photo, and a link to the run's record.
- Live events are posted when they are confirmed; the others in one summary when the run ends, which lists the live ones too. One message per event per run, so a person standing in view for a minute is one message.
- When an agent judges a run, the summary waits for its verdicts on the stops that took photos, up to a minute after the run ends; a verdict that comes in later still is posted on its own.

## Recording everything on the way

- While a run drives, both cameras keep a frame about every second or every 0.5 m, whichever comes first, together with the pose at the moment the frame was taken, a lidar scan, and a depth frame when the robot has a depth camera.
- At night the front and back lights are both on for the whole run.
- Frames are masked before they are stored, like every patrol photo; unmasked frames exist only in memory for the fast layer. Frames are kept as long as trail photos (30 days).

## Coverage: no blind spots within 3 m

- **Target**: every surface the lidar sees within 3 m of the route (the distance is a route setting, to be widened later).
- **Covered**: a camera frame has the spot in view, within light range (3 m at night), not hidden behind something on the map or in the scan.
- **Look points**: after the trial run the cockpit works out where the robot must stop and turn to photograph what the cameras miss: candidate poses along the route, a few headings each, chosen until coverage is complete or nothing more can be gained. They are stored with the route and driven on every run (stop, turn, photograph, drive on, about 10 to 20 seconds each). Like stops, they are recomputed when the route's geometry changes.
- **Report**: every run records its coverage and the remaining blind spots (places the robot cannot see into, such as under a desk).

Estimated from the map for the first real route (37.7 m, an office), taking 3 m as the light range at night: photos every metre with the front camera cover 59% of what the lidar sees within 3 m; a front frame every second 77%; both cameras every second 86%. The look points are meant to close the rest.

## Comparing nights

The reference for a route is last night and the seven nights before, kept per map cell:

- **shape**: how often the lidar found the cell occupied (for example 5 of 7 nights)
- **look**: a small image descriptor of the cell from the best frame of each night

A change is

- **new**: occupied tonight, free on most of the reference nights
- **gone**: free tonight, occupied on most of them
- **changed look**: same shape, the descriptor far from every reference night

Cells that change often (chairs at desks) are marked *usually varies* and not reported unless the change is large. "This is normal" on a change adds it to the reference; "use as reference" makes tonight's view the reference for that spot.

Night runs help: with only the robot's lights, lighting is the same every night.

### Fast layer, while driving

Each frame and scan is checked against the reference at the spot the robot is passing, with cheap tests only: the lidar against the shape counts, the cockpit's person detector, and the frame against last night's frame from the nearest pose (descriptor distance over a grid of patches). Suspicious spots go to the agent with tonight's and last night's frames; the agent's verdict names the event it matched, and live events get their reaction and their Discord message straight away.

An agent takes about 6 seconds per photo, so only candidates go to it, at most about ten a minute.

### Full layer, when the run ends

Candidates are checked again against every frame that saw the spot, coverage is worked out, the reference is updated, and the run gets its report: the changes since last night and since the last seven nights, each with a before and after view, blind spots, and the live events that happened.

## Agent API additions

- `started` lists the events (id, name, what to look for, live, severity).
- A new `change` event: kind (new, gone, changed look), map position, tonight's frame and the reference frame (both fetchable unmasked from agent hosts while the run is live and shortly after, like stop photos).
- A verdict may name the event it matched and a map position; the cockpit then applies that event's reaction and Discord setting.

## UI

Three views in the patrol tab: **live** (the map filling in as it is covered, alerts with the reaction under way, the fast layer's log), **report** (changes against last night or the last seven, coverage and blind spots on the map, a before and after slider), and **events and reactions** (the table above, Discord, coverage settings).

## Build order

1. Discord and the events and reactions settings, including *stop and take a closer look*. Useful with the current patrols, whose stop verdicts can already name an event.
2. Recording everything on the way, coverage and look points.
3. Comparing nights: the full layer and its report first, then the fast layer.
4. Later: a 3D reconstruction from the same frames (also wanted for a visual twin in simulation).

## Open points

- Descriptor model for the look comparison (a small vision model on the GPU, optional install like the person detector; aligned crops with a structural similarity measure as the fallback).
- How far a closer look may drive off the route.
- Storage: two cameras about every second is a few hundred photos a run; to be measured.
