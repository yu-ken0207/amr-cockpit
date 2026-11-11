# Capture plans

Step 1 is built (2026-11-11); steps 2 and 3 are designed, not built. It extends [capture.md](capture.md), which describes capture runs that drive a patrol route and turn on the spot along it; those still work as before.

A reconstruction ties photos together only where the same surface is seen from different places. A turn on the spot gives none of that: its photos all stand within centimetres of each other. Two turns half a metre apart that look at the same wall do. The first office captures (2026-11-10) showed it: once photos taken from nearby that looked at the same place were matched, the reconstruction went from smeared to sharp at middle distance, from the same photos. They also showed that quality follows where the robot was: the area by the dock, where no turn is allowed, came out worst. So a capture should be planned by where it turns and which ways it drives, and that is what a plan is.

## Plans

- A plan is stored on its own, per map, not under a patrol route: `data/capture/plans/<id>/<version>.json`. It has a name and versions (every save is a new one, the old ones stay); it can be copied (the copy's start times are off), renamed, deleted and run. Every capture run records which plan and which version it ran, and whether it was started by hand or by a start time.
- Plans are plain JSON files, like routes, and can be copied off the server as they are.
- Without a plan, a capture run drives a patrol route as it does now.

## The default path: an area

A plan starts from a rectangle drawn on the map. The path is laid out inside it only:

- The free space inside the rectangle, less keep-out zones and their margins, gives the centrelines of the corridors and of the branches off them.
- A corridor wider than 1 m (adjustable) gets two lanes, each a quarter of the width from its wall: the robot drives out along one and back along the other, so each wall is seen from two places. Lanes keep the safety distance from the walls; where that would bring them closer than 20 cm to each other, the corridor gets one lane. In a wide room the two lanes are far apart and look like a loop. On the inside of a sharp bend a lane is cut short where it would fold over itself.
- Dead ends, such as the aisles between desks, are left out by default (people sit there and chairs move). A plan can include them: the robot drives to the end and turns there.
- The path is one tour from the dock through the whole area and back, each line driven once each way (Tarry's walk, keeping right). Parts of the area not joined inside the rectangle are toured one after another, nearest first. Legs outside the rectangle, to get there and back, are left to the robot's own navigation; photos taken more than 30 cm outside the rectangle are not kept.
- Changing the area or its options lays the tour out again, which replaces turns moved or added by hand (the page asks first).

## Turns

- Placed automatically: on two-lane stretches, every 1 m on each lane, staggered by 0.5 m between the lanes; on one-lane stretches, every 0.5 m; at every junction; at the end of each dead end that is included.
- Edited on the map: dragged, added, deleted. Per turn: a full turn or a sector (from and to angles), the turning speed, how many times round, and whether it photographs.
- Junction and end turns are put where the path passes nearest the junction's middle (with two lanes the middle is not on the path).
- Whether a turn fits is checked heading by heading, every 5°, with the robot's footprint: the rules for a full turn (35 cm free from the map's walls, 50 cm from keep-out zones, the dock as a 30 cm disc) less the footprint's own reach. Where a full turn does not fit, the turn becomes the widest safe sector of at least 30° (the one the path's direction lies in, when it is wide enough), and the map shows it as a fan. It is dropped only where no such sector fits. A sector chosen by hand is kept within itself. The dock's corner thus gets photographed too.
- A sector is driven by facing its start, sweeping counter-clockwise to its end, and back again for each further round.
- A run's suggested re-shoot points (see capture.md) can be added to its plan as turns from the run's record, and edited like the others.

## The estimate

Photos, their size, the time, the turns and the metres driven, worked out again on every change to the plan, and with people in tiles, how busy masking will be and the share of frames likely to be left out. Which surfaces were photographed clearly is shown after a run, as for route captures; a forecast before the run comes with step 3.

## Start times

- A plan can be set to start once (a date and a time) or regularly (weekdays and times, except dates it skips), for instance before anybody is in. The list shows when it starts next.
- It shares the patrol scheduler. Setting a start time warns when the plan's estimated time would run into a scheduled patrol. When they overlap after all, the capture waits for the patrol to end.
- Before setting off, the robot must be on the dock (charging or full), with battery for the estimated time and the way back: 30 % plus the estimated minutes times the battery used per minute while driving, measured from the health log (1 %/min until there is enough of it); nobody may have driven it in the last minute, and the plan's map must be the current one. While charging or while a patrol is still out it waits up to 30 minutes, otherwise 5; then the start is skipped. A start skipped, or missed while the server was down, leaves a capture record saying why, and Discord says so too.

## People in tiles

- A capture setting, on by default: besides the whole frame, each frame is cut into 6 overlapping tiles (3 by 2, overlapping by a quarter) and each tile goes through the same person detector. A person a few dozen pixels tall, seated, half hidden or behind glass is found in a tile when the whole frame misses them. On the photos of the first office captures, tiles found boxes the whole frame had missed in about half the photos; in a sample of those boxes about a third were people (one in thirteen with a face showing), the rest bottles, umbrellas, figurines and chairs, which cost only a masked patch.
- The whole frame is always checked; the setting only adds the tiles. As now, a frame that masking cannot keep up with is left out, never saved unmasked.
- Masking runs on 3 threads, each with its own detector. The estimate shows how busy masking will be and how many frames are likely to be left out, from the detector's speed measured once on the machine (on the DGX Spark: 15 photos a second on one thread with tiles, 22 on three).
- Patrol photos are not changed for now.

## Editing the path (step 2)

- The default path's points can be dragged, added and deleted.
- A path can be drawn as a polyline.
- An area can be drawn to be filled with a zigzag, its spacing adjustable.
- Per leg: speed, whether it photographs, frames per second.
- The way back can take another way than the way out.

## Planning for the reconstruction (step 3)

- Besides from how many directions each surface is seen, the map shows from how many places it is seen. Before a run, a warning where two neighbouring turns see nothing in common, since their photos will not tie together.
- After a run, a summary: photos kept, the share blurred, the share masked, and the coverage map.

## Any robot

A plan holds map coordinates, a path, turns, settings and start times, nothing particular to one robot. What the robot can do comes from its adapter: whether it turns on the spot and how fast, its cameras and which way they look, its footprint for the safety distances.

## Build order

1. Plans, the area and its default path, automatic and edited turns, safe sectors, re-shoot points in the plan, the estimate, start times, people in tiles. Built.
2. Editing the path.
3. Planning for the reconstruction.

## Not now

- Sending a capture run to a reconstruction with one click.
- Tiles for patrol photos.

## Open points

- The safety distances for robots other than the one they were measured on.
- In an open room the default tour follows the room's middle line and can wander; editing the path (step 2) is the way round it for now.
- Nothing yet on a real robot: step 1 has run on the simulated robot only.
