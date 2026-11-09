# Patrols, second version: no blind spots, compared night to night

Design, agreed. Steps 1 and 2 of the build order are built (events and reactions with Discord; recording everything on the way, coverage and look points); comparing nights is not yet. It extends [patrol.md](patrol.md), which stays the spec for routes, schedules and records.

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

- While a run drives, both cameras keep a frame about every second (`recording.py`), but only once the robot has moved 10 cm or turned 15° since that camera's last frame, so standing still adds nothing. Each frame is stored with where its camera stood and looked when it was taken: the pose then, from a short pose history and how late that camera's frames arrive. Stop photos and closer looks count as frames too.
- The lidar's returns are counted per 5 cm cell, twice a second, leaving out returns near a person the robot recognises; a cell hit in three scans is solid. A depth camera is not used yet.
- With the route's light option, the front and back lights are both on for the whole run.
- Frames are masked before they are stored, like every patrol photo, and kept as long as trail photos (30 days). About 150 KB a frame, a few hundred a run.

## Coverage: no blind spots within 3 m

- **Target**: every solid lidar cell within 3 m of the path the run drove (`coverage.py`; the distance will become a route setting when it is widened).
- **Covered**: a camera frame looks at the cell: along a ray from the camera, inside the field of view (from the camera's intrinsics) and within light range (3 m, the robot's own lights at night), it is the first solid cell or lies in the 20 cm behind it. The lidar spreads one surface over a band about that deep (localisation wobbles, the angle changes), and counting only the band's first cell made a third of a real office's surfaces unseeable from anywhere. Walls on the map and the run's solid cells block the view. A cell within 10 cm of a seen one counts as covered too. Coverage is geometry only: whether a photo is bright and sharp enough is not judged.
- **Look points**: when a run completes and its route has none for the way it is now, the cockpit works them out from that run: candidate places every 0.5 m along the path driven, where the robot has 0.35 m of free room to turn and stands at least 0.5 m from keep-out zones; at each, a heading every 30°, with every camera at once. They are picked greedily by how many missed cells each sees, until none adds half a metre of surface, at most 6 places and 3 headings each. Each look point belongs to a leg (on the way to a stop, or home), and later runs drive to the look points of each leg before its stop: stop, turn, photograph, drive on, a few seconds a heading. Look points are tied to the route's fingerprint like the trial run: when stops, zones or saved places change they are dropped and worked out again after the next completed run, and the routes page can work them out again from the latest run. They lie on a path the robot drove, so they do not need a trial run of their own; one it cannot reach is counted and left out.
- **Report**: every run records its coverage, its blind spots (missed cells grouped into places, largest first) and the look points it photographed. The records page draws covered cells green and missed ones red, live while the run drives; the run's Discord summary gives the percentage.

Estimated from the map for the first real route (37.7 m, an office), taking 3 m as the light range at night: photos every metre with the front camera cover 59% of what the lidar sees within 3 m; a front frame every second 77%; both cameras every second 86%. The look points are meant to close the rest. On the simulated office (two stops, 28.6 m), the way alone covered 79% with 224 frames; four look points brought it to 100% for 22 seconds more. On the real office (four stops, 37.7 m, daytime), the way alone covered 91% with 256 frames (37 MB). Three look points added 39 seconds and photographed 671 more cells, but the lidar saw more as well while the robot turned, so the share rose only to 92%. What is left is mostly beside the dock, where there is no room to turn, and between desks.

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

1. Discord and the events and reactions settings, including *stop and take a closer look*. Useful with the current patrols, whose stop verdicts can already name an event. (Built.)
2. Recording everything on the way, coverage and look points. (Built.)
3. Comparing nights: the full layer and its report first, then the fast layer.
4. Later: a 3D reconstruction from the same frames (also wanted for a visual twin in simulation).

## Open points

- Descriptor model for the look comparison (a small vision model on the GPU, optional install like the person detector; aligned crops with a structural similarity measure as the fallback).
- How far a closer look may drive off the route.
- Storage: two cameras about every second is a few hundred photos a run, about 150 KB each; to be measured on real runs.
- Light range by day: frames count only to 3 m, as at night; daytime runs could count farther.
