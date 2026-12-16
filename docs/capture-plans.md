# Capture plans

Steps 1 and 2 are built (2026-11-11); step 3 is built (2026-11-12). It extends [capture.md](capture.md), which describes capture runs that drive a patrol route and turn on the spot along it; those still work as before.

A reconstruction ties photos together only where the same surface is seen from different places. A turn on the spot gives none of that: its photos all stand within centimetres of each other. Two turns half a metre apart that look at the same wall do. The first office captures (2026-11-10) showed it: once photos taken from nearby that looked at the same place were matched, the reconstruction went from smeared to sharp at middle distance, from the same photos. They also showed that quality follows where the robot was: the area by the dock, where no turn is allowed, came out worst. So a capture should be planned by where it turns and which ways it drives, and that is what a plan is.

## Plans

- A plan is stored on its own, per map, not under a patrol route: `data/capture/plans/<id>/<version>.json`. It has a name and versions (every save is a new one, the old ones stay); it can be copied (the copy's start times are off), renamed, deleted and run. Every capture run records which plan and which version it ran, and whether it was started by hand or by a start time.
- Plans are plain JSON files, like routes, and can be copied off the server as they are.
- Without a plan, a capture run drives a patrol route as it does now.
- A plan's path is a list of legs, driven in order. The cockpit drives each leg itself, along its line; between legs, and to and from the dock, the robot finds its own way. Photos are kept along legs that photograph and at turns that photograph, none on the robot's own way.

## The default path: an area

A plan starts from a rectangle drawn on the map. The path is laid out inside it only:

- The free space inside the rectangle, less keep-out zones and their margins, gives the centrelines of the corridors and of the branches off them.
- A corridor wider than 1 m (adjustable) gets two lanes, each a quarter of the width from its wall: the robot drives out along one and back along the other, so each wall is seen from two places. Lanes keep the safety distance from the walls; where that would bring them closer than 20 cm to each other, the corridor gets one lane. In a wide room the two lanes are far apart and look like a loop. On the inside of a sharp bend a lane is cut short where it would fold over itself.
- Dead ends, such as the aisles between desks, are left out by default (people sit there and chairs move). A plan can include them: the robot drives to the end and turns there.
- The path is one tour from the dock through the whole area and back, each line driven once each way (Tarry's walk, keeping right): one leg per part of the area, parts the rectangle leaves unjoined toured one after another, nearest first. Where two lanes meet at a junction and one overshoots the next, the short back-and-forth between them is taken out, since the robot drives the path as it is. The rectangle cuts a corridor's middle line; its lanes, a quarter of its width to either side, may reach a little beyond it.
- What the robot cannot get to from the dock is left out altogether: no path, no turns, no dead-end lines. "Get to" is decided as the planner routes (the same room from walls and keep-out zones), so a part of the area closed off by keep-out zones or walls is simply not there, rather than shown and then missed on the run.
- Changing the area or its options lays the tour out again, which replaces legs drawn or changed and turns moved or added by hand (the page asks first).

## Turns

- Placed automatically: on two-lane stretches, every 1 m on each lane, staggered by 0.5 m between the lanes; on one-lane stretches, every 0.5 m; at every junction; at the end of each dead end that is included.
- Edited on the map: dragged, added, deleted. Per turn: a full turn or a sector (from and to angles), the turning speed, how many times round, and whether it photographs.
- Junction and end turns are put where the path passes nearest the junction's middle (with two lanes the middle is not on the path).
- Whether a turn fits is checked heading by heading, every 5°, with the robot's footprint: the rules for a full turn (35 cm free from the map's walls, 50 cm from keep-out zones, the dock as a 30 cm disc) less the footprint's own reach. Where a full turn does not fit, the turn becomes the widest safe sector of at least 30° (the one the path's direction lies in, when it is wide enough), and the map shows it as a fan. It is dropped only where no such sector fits. A sector chosen by hand is kept within itself. The dock's corner thus gets photographed too.
- A sector is driven by facing its start, sweeping counter-clockwise to its end, and back again for each further round.
- A run's suggested re-shoot points (see capture.md) can be added to its plan as turns from the run's record, and edited like the others.
- **Auto re-shoot** drives the plan, then re-shoots what is still unclear until a target share is clear, every run's photos taken together as one set (see capture.md, Auto re-shoot).

## The estimate

Photos, their size, the time, the turns and the metres driven, worked out again on every change to the plan, and with people in tiles, how busy masking will be and the share of frames likely to be left out. Which surfaces were photographed clearly is shown after a run, as for route captures; a forecast before the run comes with step 3.

## Start times

- A plan can be set to start once (a date and a time) or regularly (weekdays and times, except dates it skips), for instance before anybody is in. The list shows when it starts next.
- It shares the patrol scheduler. Setting a start time warns when the plan's estimated time would run into a scheduled patrol. When they overlap after all, the capture waits for the patrol to end.
- Before setting off, the robot must be on the dock (charging or full), with battery for the estimated time and the way back: 30 % plus the estimated minutes times the battery used per minute while driving, measured from the health log (1 %/min until there is enough of it); nobody may have driven it in the last minute, and the plan's map must be the current one. While charging or while a patrol is still out it waits up to 30 minutes, otherwise 5; then the start is skipped. A start skipped, or missed while the server was down, leaves a capture record saying why, and a message says so too.

## People in tiles

- A capture setting, on by default: besides the whole frame, each frame is cut into 6 overlapping tiles (3 by 2, overlapping by a quarter) and each tile goes through the same person detector. A person a few dozen pixels tall, seated, half hidden or behind glass is found in a tile when the whole frame misses them. On the photos of the first office captures, tiles found boxes the whole frame had missed in about half the photos; in a sample of those boxes about a third were people (one in thirteen with a face showing), the rest bottles, umbrellas, figurines and chairs, which cost only a masked patch.
- The whole frame is always checked; the setting only adds the tiles. As now, a frame that masking cannot keep up with is left out, never saved unmasked.
- Masking runs on 3 threads, each with its own detector. The estimate shows how busy masking will be and how many frames are likely to be left out, from the detector's speed measured once on the machine (on the DGX Spark: 15 photos a second on one thread with tiles, 22 on three).
- Patrol photos are not changed for now.

## Editing the path (step 2)

- A leg is picked by clicking its line. Its points show as squares: dragged to move them, dragging its line adds one there. While a leg is picked, its points and line come before the turns on it; to drag one of those turns, click an empty spot first.
- Per leg: whether it photographs, its speed and frames per second (empty: the plan's), earlier or later in the tour, the other way round, cut in two at a picked point, a point deleted (two at least stay), deleted.
- A leg can be drawn as a polyline: click point after point, then Done.
- A rectangle can be swept back and forth: lines its spacing apart (1 m unless set) along its longer side, each in the middle of its band, each the longest stretch of it the robot fits on (the room the planner keeps from walls and zones), joined end to end from the corner nearest the dock; where the straight way to the next line is blocked, the planner's way round.
- The way back is any leg drawn last, with photographing off if wanted; after the last leg the robot goes home its own way.
- A leg that would bring the body against a keep-out zone or a wall (or off the map) is shown red with the reason. It is still driven: the safety checks stop the robot there and it goes on to the leg's end its own way.
- A turn or a leg placed by hand where the robot cannot get to from the dock (a leg: where it starts) is shown red, "cannot be reached", and is not driven; a turn on such a leg that can be reached is driven to on its own. A plan is checked again whenever the page loads it and when a run starts, so a keep-out zone added after a plan was saved shows on it at once.
- A press let go in place, on a turn, a point or a picked leg's line, only picks it: nothing moves and no point is added until the pointer has moved 6 px.
- The plan's speed along legs is a capture setting (0.2 m/s unless set; at most the robot's own top speed, 0.3 m/s on a Kachaka).

How a leg is driven: the cockpit steers the robot along the line itself, aiming 35 cm ahead of where it is nearest the line, turning on the spot first where the line turns back more sharply than 45°, slowing over the last 40 cm, and never going back along the line (so where a line crosses itself it keeps its place). It goes through the same checks as driving by keys: the lidar, the blind spots behind, the dock, keep-out zones. It stops at each turn on the leg (a turn more than 20 cm off it, moved there by hand, is driven to and back from). It gives up, and the robot finds its own way to the leg's end, when it is 70 cm off the line, held up for 5 s, or without a pose; a drive key or an emergency stop ends the run as for a turn. The estimate takes each leg at its own speed and frame rate.

## Planning for the reconstruction (step 3)

A reconstruction ties photos together where the same surface is seen from different places, and is sharp where it is seen from several directions. On the office's captures (2026-11-10/11) the first came out smeared where turns half a metre apart saw nothing in common, and a night run failed for its light: the robot's own lamp, moving with the camera, was baked into the floor.

- **Forecast** (a button in the plan editor; `forecast.py`, `POST /api/capture/forecast`, a few seconds): for each surface near the way (the map's occupied cells within 3 m), from how many directions (as a run's "clear": 3 of 12 within 2.5 m unless set) and from how many places (a turn is a place, a leg one every 0.5 m) the plan's cameras will see it, turns looked at every 15°, legs every 10 cm. Green: enough directions and two places at least; orange: seen, not both; red: not seen. A turn that shares under 5% of what it sees with every other place within 2 m is lonely, marked with a yellow "!": its photos will not tie to the rest. The share of green is given, and kept beside the plan's saved version for its runs.
- **After a run, a summary**: about how many photos a reconstruction would take (as a typical preparation step takes them: sharper than half their camera's median, at most a tenth masked, mean grey 20 of 255 at least, and 5 cm or 5° from the last one kept), the shares blurred, masked and too dark (with a warning past a fifth dark), the turns it could not make and why (shown on the map as red ✕), and the forecast's share next to what was photographed clearly. Frames now record how bright they are.
- **Before it sets off** (`POST /api/capture/checks`, and kept in the run as `checks`): a warning, not a stop, when the upper half of the front camera's picture is darker than 60 of 255 (night: with the lights off the photos show little, and with them on the robot's own lamp moving with the camera spoils a reconstruction, as on the 2026-11-11 night run), and for each turn with something within 20 cm that the lidar saw in 15 scans at least of the latest run on the map, or sees now, and that is not on the map (against the night run's own lidar this flagged 13 of 90 turns, 7 of the 15 it could not make among them: coarse). The page asks whether to set off all the same; a scheduled run sets off and logs it.

## Any robot

A plan holds map coordinates, a path, turns, settings and start times, nothing particular to one robot. What the robot can do comes from its adapter: whether it turns on the spot and how fast, its cameras and which way they look, its footprint for the safety distances.

## Build order

1. Plans, the area and its default path, automatic and edited turns, safe sectors, re-shoot points in the plan, the estimate, start times, people in tiles. Built.
2. Editing the path. Built.
3. Planning for the reconstruction.

## Not now

- Sending a capture run to a reconstruction with one click.
- Tiles for patrol photos.

## Open points

- The safety distances for robots other than the one they were measured on.
- In an open room the default tour follows the room's middle line and can wander; a zigzag or a drawn leg is the way round it.
- On the real robot: a plan's turns ran on 2026-11-11 (17 turns along the corridor by the dock, nothing left out, the robot back on its dock). Driving along legs (step 2) has run on the simulated robot only so far.
- How closely a Kachaka follows a leg, and how its pose lags while it does, is still to be seen on the real robot.
