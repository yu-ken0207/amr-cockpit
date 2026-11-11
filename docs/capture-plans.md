# Capture plans

Design, agreed. Not built yet. It extends [capture.md](capture.md), which stays the description of capture runs as they are today: a capture run drives a patrol route and turns on the spot along it.

A reconstruction ties photos together only where the same surface is seen from different places. A turn on the spot gives none of that: its photos all stand within centimetres of each other. Two turns half a metre apart that look at the same wall do. The first office captures (2026-11-10) showed it: once photos taken from nearby that looked at the same place were matched, the reconstruction went from smeared to sharp at middle distance, from the same photos. They also showed that quality follows where the robot was: the area by the dock, where no turn is allowed, came out worst. So a capture should be planned by where it turns and which ways it drives, and that is what a plan is.

## Plans

- A plan is stored on its own, per map, not under a patrol route. It has a name and versions; it can be copied, renamed, deleted and run. Every capture run records which plan and which version it ran.
- Plans are plain JSON files and can be exported, like routes.
- Without a plan, a capture run drives a patrol route as it does now.

## The default path: an area

A plan starts from a rectangle drawn on the map. The path is laid out inside it only:

- The free space inside the rectangle, less keep-out zones and their margins, gives the centrelines of the corridors and of the branches off them.
- A corridor wider than 1 m gets two lanes, one along each side: the robot drives out along one and back along the other, so each wall is seen from two places. Lanes keep the safety distance from the walls; where that would bring them closer than 20 cm, the corridor gets one lane.
- Dead ends, such as the aisles between desks, are left out by default (people sit there and chairs move). A plan can include them: the robot drives to the end and turns there.
- The path is one tour from the dock through the whole area and back, repeating as few legs as it can. Legs outside the rectangle, to get there and back, are not photographed unless set otherwise.

## Turns

- Placed automatically: on two-lane stretches, every 1 m on each lane, staggered by 0.5 m between the lanes; on one-lane stretches, every 0.5 m; at every junction; at the end of each dead end that is included.
- Edited on the map: dragged, added, deleted. Per turn: a full turn or a sector (from and to angles), the turning speed, how many times round, and whether it photographs.
- A turn too close to the map's obstacles (35 cm), a keep-out zone (50 cm) or the dock (65 cm) becomes the widest sector that is safe there, and the map shows that sector. It is dropped only where no sector is safe. The dock's corner thus gets photographed too.
- Re-shoot points (see capture.md) join the plan as turns and can be edited like the others.

## The estimate

Photos, their size, the time, and which surfaces will be photographed clearly, as on the capture page today, worked out again on every change to the plan.

## Start times

- A plan can be set to start once (a date and a time) or regularly (weekdays and a time), for instance before anybody is in.
- It shares the patrol schedule. Setting a start time warns when the plan's estimated time would run into a scheduled patrol. When they overlap after all, the capture waits for the patrol to end.
- Before setting off, the robot must be on the dock, with enough battery for the estimated time and the way back; nobody may be driving it, and the plan's map must be the current one. Otherwise the start waits (see open points) and is then skipped, and Discord says why.

## People in tiles

- A capture setting, on by default: besides the whole frame, each frame is cut into 6 overlapping tiles (3 by 2, overlapping by a quarter) and each tile goes through the same person detector. A person a few dozen pixels tall, seated, half hidden or behind glass is found in a tile when the whole frame misses them. On the photos of the first office captures, tiles found boxes the whole frame had missed in about half the photos; in a sample of those boxes about a third were people (one in thirteen with a face showing), the rest bottles, umbrellas, figurines and chairs, which cost only a masked patch.
- The whole frame is always checked; the setting only adds the tiles. As now, a frame that masking cannot keep up with is left out, never saved unmasked.
- The estimate shows the extra processor time and how many frames are likely to be left out, from the detector's speed measured on the machine.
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

1. Plans, the area and its default path, automatic and edited turns, safe sectors, re-shoot points in the plan, the estimate, start times, people in tiles.
2. Editing the path.
3. Planning for the reconstruction.

## Not now

- Sending a capture run to a reconstruction with one click.
- Tiles for patrol photos.

## Open points

- How long a scheduled start waits for its conditions (charging, a patrol still out) before it is skipped.
- The safety distances for robots other than the one they were measured on.
