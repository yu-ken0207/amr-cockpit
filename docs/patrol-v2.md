# Patrols, second version: no blind spots, compared night to night

Design, agreed. Steps 1 and 2 of the build order are built (events and reactions with messages; recording everything on the way, coverage and look points), and step 3: the shape comparison (3a), the look comparison (3b, on trial) and the fast layer (3c, off until tried). It extends [patrol.md](patrol.md), which stays the spec for routes, schedules and records.

The first version drives to stops and photographs them. The second one photographs everything the lidar sees near the route, so the record of a run is a complete picture of the place, and compares that picture with last night and the nights before to say what appeared, what is gone and what changed. Some events cannot wait for the end of the run (somebody lying on the floor, smoke), so the comparison runs in two layers: a fast one while the robot drives and a full one when the run ends. Alerts go to Discord.

## Events and reactions

A settings page lists the events the patrol watches for. Each event has:

- **live**: checked, it is looked for while the robot drives (fast layer); unchecked, it is reported when the run ends (full layer)
- **severity**: low, medium or high
- **reaction**: *notify and drive on*, or *stop and take a closer look* (below)
- **Notify**: whether it is sent

| Event | Live by default | Severity | Reaction |
|---|---|---|---|
| Someone lying on the floor | yes | high | stop and take a closer look |
| Smoke or flames | yes | high | stop and take a closer look |
| Something new in the way | no | medium | notify |
| Something gone | no (reported when the run ends) | low | notify |
| Door left open | no | medium | notify |
| Somebody there after hours | yes | medium | stop and take a closer look |

**Work hours** (settings page; weekdays 07:00–20:00 by default, server's local time): people are expected then. A run that starts outside them watches for *somebody there after hours*, and anybody it meets, on the way or at a stop, counts as that event; a run that starts inside them does not watch for it at all (it is left out of the events the run hands to agents, and a person met on the way is not alerted).

Any event but *something gone* can be switched to live or back (that one is found from the whole run's lidar, see the fast layer), and new events can be added: a name and a line saying what to look for ("water leak: is there water on the floor"), which is handed to the agent that judges the photos. Settings are stored on the server (`data/patrol/settings.json`; where messages go, in a file of its own that only the server's user can read).

**Stop and take a closer look**: the patrol pauses, turns toward the spot when its position is known (from the lidar, or given by the agent with its verdict), drives up to about 1.5 m from it when a route there exists, takes three photos with each camera, then drives on. The pause is recorded in the run. Talking to people on site is not part of this: the robot's microphones are not open to the API.

## Messages

- Where they go is set up on the settings page: Discord, Slack, Telegram, LINE or a webhook of your own ([notifications.md](notifications.md)).
- A message per event, in one sentence: where (a stop or a saved place, never coordinates) and what, with the masked photo and a link to the run's record.
- Live events are posted when they are confirmed; the others in one message when the run ends. A quiet run sends nothing: how it went is in the morning message. One message per event per run, so a person standing in view for a minute is one message.
- When a run is judged, that message waits for the verdicts on the stops that took photos, up to 150 seconds after the run ends; a verdict that comes in later still is posted on its own.
- **Someone else at the controls** (on by default, a switch on the settings page): a Kachaka's API has no password, so anybody on its network can command it. The cockpit keeps the ids of the commands it starts and notes when it takes manual control; a running command with another id, or manual control switched on with nothing of ours behind it, is posted with what the robot runs, where it is and when, and that it may be the Kachaka app, the button on the robot or another program. Each such command is posted once, each kind at most once a minute (`foreign.py`). It cannot stop anyone: it only tells. Speaking is left out, and so is a return to the dock just after its charging contact dropped, with nothing sent to drive it off: that is the robot putting itself back.
- **The robot offline** (on by default, a switch on the settings page): a message when it has not answered for 10 minutes (with the mention), and one when it answers again, saying for how long it was gone (`health.py`). A shorter drop, such as a reboot, is not posted.
- **Waiting for the network**: messages that cannot go out because the network is down wait in order and are sent once it is back, for up to three days; each carries the time it was made, so a late one shows when it happened (`notify.py`). A message the channel turns down is not tried again.

## Recording everything on the way

- While a run drives, both cameras keep a frame about every second (`recording.py`), but only once the robot has moved 10 cm or turned 15° since that camera's last frame, so standing still adds nothing. Each frame is stored with where its camera stood and looked when it was taken: the pose then, from a short pose history and how late that camera's frames arrive. Stop photos and closer looks count as frames too.
- The lidar's returns are counted per 5 cm cell, twice a second, leaving out returns near a person the robot recognises; a cell hit in three scans is solid. A depth camera is not used yet.
- With the route's light option, the front and back lights are both on for the whole run.
- Frames are masked before they are stored, like every patrol photo, and kept as long as trail photos (30 days). About 150 KB a frame, a few hundred a run.

## Coverage: no blind spots within 3 m

- **Target**: every solid lidar cell within 3 m of the path the run drove (`coverage.py`; the distance will become a route setting when it is widened).
- **Covered**: a camera frame looks at the cell: along a ray from the camera, inside the field of view (from the camera's intrinsics) and within light range (3 m, the robot's own lights at night), it is the first solid cell or lies in the 20 cm behind it. The lidar spreads one surface over a band about that deep (localisation wobbles, the angle changes), and counting only the band's first cell made a third of a real office's surfaces unseeable from anywhere. Walls on the map and the run's solid cells block the view. A cell within 10 cm of a seen one counts as covered too. Coverage is geometry only: whether a photo is bright and sharp enough is not judged.
- **Look points**: when a run completes and its route has none for the way it is now, the cockpit works them out from that run: candidate places every 0.5 m along the path driven, where the robot has 0.35 m of free room to turn and stands at least 0.5 m from keep-out zones; at each, a heading every 30°, with every camera at once. They are picked greedily by how many missed cells each sees, until none adds half a metre of surface, at most 6 places and 3 headings each. Each look point belongs to a leg (on the way to a stop, or home), and later runs drive to the look points of each leg before its stop: stop, turn, photograph, drive on, a few seconds a heading. Look points are tied to the route's fingerprint like the trial run: when stops, zones or saved places change they are dropped and worked out again after the next completed run, and the routes page can work them out again from the latest run. They lie on a path the robot drove, so they do not need a trial run of their own; one it cannot reach is counted and left out.
- **Report**: every run records its coverage, its blind spots (missed cells grouped into places, largest first) and the look points it photographed. The records page draws covered cells green and missed ones red, live while the run drives.

Estimated from the map for the first real route (37.7 m, an office), taking 3 m as the light range at night: photos every metre with the front camera cover 59% of what the lidar sees within 3 m; a front frame every second 77%; both cameras every second 86%. The look points are meant to close the rest. On the simulated office (two stops, 28.6 m), the way alone covered 79% with 224 frames; four look points brought it to 100% for 22 seconds more. On the real office (four stops, 37.7 m, daytime), the way alone covered 91% with 256 frames (37 MB). Three look points added 39 seconds and photographed 671 more cells, but the lidar saw more as well while the robot turned, so the share rose only to 92%. What is left is mostly beside the dock, where there is no room to turn, and between desks.

## Comparing runs (step 3)

The reference for a run is the earlier runs of the same route at the same time of day: completed runs with the trail option that started within an hour of the same clock time, the latest one ("last night") and up to seven before it. A route that runs at 22:00 and at 06:00 has two references that never mix. At night the light comes from the robot alone and is the same every night; at 06:00 it is about the same every morning, changing slowly with the seasons. A run at any other time has nothing to compare with until runs at that time have piled up.

Per cell of the coverage grid (5 cm):

- **shape**: in how many reference runs the lidar found the cell occupied, and in how many it saw the cell at all (a ray passed through it or ended on it)
- **look**: an image descriptor of the cell, from each reference run's best frame of it (the closest and most head-on)

A change is

- **new**: occupied in this run, seen free in most of the reference runs that saw it
- **gone**: seen free in this run, occupied in most of the reference runs
- **changed look**: same shape, a different look. Each frame is compared with the reference run's frame from the closest pose (within 25 cm and 10 degrees, same camera), each patch against the most similar patch within a row and three columns of it, since the poses differ a little; patches under 0.4 that touch in threes or more are placed on the map along their bearing, where the ray meets the lidar's surface, and kept when two frames saw the same place. Changes the shape already explains are left out. While the setting *compare looks* is off (the default, until it has been tried on a few nights), look changes are only listed in the record, marked on trial: no alert, no agent.

Changed cells within 10 cm of each other make one change. A change smaller than the minimum size is left out: 15 cm across by default, set on the settings page. Cells that changed in 3 or more of the last 7 runs are marked *usually varies* (chairs at desks) and reported only when the change is at least twice the minimum size. "This is normal" on a change adds its cells to the route's accepted set, so they are not reported again unless they change further; "use as reference" makes this run the only reference for those cells.

A new change that reaches into the corridor band (0.6 m either side of the path driven) is *something new in the way* and alerts as that event does; a run that has a reference leaves the old corridor comparison with the trial run out. Other changes alert only through an agent's verdict, which names their event.

Two additions to what a run records:

- **Free cells**: along each lidar ray, the cells it passed through count as seen free. Without them, *gone* cannot be told from *not looked at*.
- **Look descriptor**: DINOv2 small (ViT-S/14, Apache-2.0, the official weights, about 88 MB), an optional install like the second person detector (`amr-cockpit --get-look-model`). It runs in plain numpy (`look.py`, checked against the reference implementation: the same features to 1e-4), about 0.2 s a frame on a CPU at 336 x 182 pixels (24 x 13 patches), on a thread of its own while the run drives, from each frame as stored (masked). Each run keeps its frames' features (`looks.npz`, about 240 KB a frame) as long as its trail photos. Without the model, looks are not compared.
- **Masked areas**: every frame records where it was masked for privacy; comparing looks leaves those patches (and one around) out in both frames. On the first real runs, people who sat down or left were almost all of what looked different.

### Full layer, when the run ends

Changes are worked out against the reference, largest first. Each gets this run's best frame of it and the reference run's best frame from the closest pose, and goes to the agent as a `change` event, at most 10 a run (set on the settings page); the rest are listed in the report without a verdict. The agent sees the two frames side by side and says what appeared, what is gone, and whether it matters; a verdict that names an event brings whether that event is told. The report lists the changes since last night and since the last seven runs, each with a before and after view, the blind spots, and the live events that happened. The morning message counts those only written down.

- **Where to look**: each change carries where it stands in both photos (`box`, `ref_box`: the change's map position and width, from the floor up to about its width, through the frame's camera pose, height, tilt and intrinsics with their distortion; `compare.box_in_photo`). The agent draws them as red boxes before comparing. On 2026-11-13 agents named the wrong thing in 2 of 10 changes (a chair for a bin) with nothing to say where to look; with the boxes all ten were named right.
- **Seen twice before told** (`persist`, on by default, a switch on the settings page): a change is alerted only when the route's last compared run had one of its kind within 0.5 m (or half their widths); the first time it is only recorded. Someone lying on the floor, smoke and people after hours are told at once.
- **Record-only areas** (drawn on the map page, per map, `data/patrol/record_only/`): changes found in them are recorded, never alerted (desks, a meeting room). Urgent events are told there too.

### Fast layer, while driving (last)

Built for the lidar, behind the setting *compare while driving* (off by default: it can stop the robot on a run nobody watches), for *something new in the way* when that event is live. When a run starts, the reference runs' lidar is laid over the ground they drove; every two seconds the cells within the run's reach (3 m) of the robot are checked, the same cells the full layer compares at the end, and a new group that reaches the minimum size and is not marked normal goes to agents at once as a `change` event (id `l1`, `l2`...), with the latest photo of it and the reference run's from about the same pose. At most ten go out a minute, the ones in the way first, then the largest; the rest go out on the next checks. A verdict naming a live event set to take a closer look stops the robot there; the full layer at the end finds the same change again and keeps its id and verdict.

Something gone is left to the full layer. Seen free from the part of a run driven so far, a cell is often rays passing under furniture or past a dark surface the laser does not come back from, and later scans from elsewhere find it occupied: on a real run (2026-11-09), all 21 gone groups handed out while driving were occupied by the end, while the one gone change the end found, a shelf carried away, was right. Looks are compared only at the end so far.

Each frame and scan is checked against the reference at the spot the robot is passing, with cheap tests only: the lidar against the shape counts, the cockpit's person detector, and the frame against last night's frame from the nearest pose (descriptor distance over a grid of patches). Suspicious spots go to the agent with tonight's and last night's frames; the agent's verdict names the event it matched, and live events get their reaction and their Discord message straight away.

An agent takes about 6 seconds per photo, so only candidates go to it, at most about ten a minute.

## Agent API additions

- `started` lists the events (id, name, what to look for, live, severity).
- A new `change` event when the run ends: id, kind (new, gone, changed look), map position, size, this run's frame and the reference run's frame. This run's frame is fetchable unmasked from agent hosts for a while, like stop photos; the reference frame only masked, since unmasked frames are never stored. A verdict on a change targets its id.
- A verdict may name the event it matched and a map position; the cockpit then applies that event's reaction and whether it is told.

## UI

Three views in the patrol tab: **live** (the map filling in as it is covered, alerts with the reaction under way, the fast layer's log), **report** (changes against last night or the last seven, coverage and blind spots on the map, a before and after slider), and **events and reactions** (the table above, and the comparison settings: the minimum change size and how many changes the agent judges a run).

## Build order

1. Messages and the events and reactions settings, including *stop and take a closer look*. Useful with the current patrols, whose stop verdicts can already name an event. (Built.)
2. Recording everything on the way, coverage and look points. (Built.)
3. Comparing runs:
   - 3a. Free cells, the shape comparison, the report, change events for the agent, messages. (Built; `compare.py`. On the simulated office it found two boxes put down, one of them in the way, and a pillar taken away, with nothing else reported.) To test in daytime with someone there: two runs, with a box put down and something taken away in between.
   - 3b. The look descriptor (optional install) and *changed look*. (Built, on trial. Two simulated runs of the same scene: none. Two real runs seven minutes apart, before masked areas were recorded: six candidates, three of them people who sat down or left and three under the minimum size.) To test with someone there: open a cabinet door or put something on a desk between two runs.
   - 3c. The fast layer: changes noticed while driving, with live alerts. (Built for the lidar, off by default. First real run, 2026-11-09, with a shelf carried onto the first stop: the robot stopped three times to take a closer look, but at small changes, not the shelf. The first ten changes a minute had all been gone groups near the dock, which were wrong, and the shelf came into view while that minute was full and was never handed out. Since then only new groups go out while driving, and those the minute has no room for wait instead of being dropped. The end of that run found the shelf where it was put and where it had been, as its two largest changes.) To test with someone there: switch it on, put a box beside the way, and watch the robot stop for it.
4. Later: a 3D reconstruction from the same frames (also wanted for a visual twin in simulation).

## Open points

- How far a closer look may drive off the route.
- Storage: two cameras about every second is a few hundred photos a run, about 150 KB each; to be measured on real runs.
- Light range by day: frames count only to 3 m, as at night; daytime runs could count farther.
