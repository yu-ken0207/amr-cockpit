# Find a thing or a person

The robot goes from place to place, turns round at each in steps, and at every step asks whether what it is looking for is in the front camera's picture. When it is, it notes the picture and about where the thing stands on the map, and says "Found it."

Open it with the **Find** chip in the top bar (shown when the robot has a map and can navigate).

## What it needs

- **A thing**: an agent must be listening to judge the pictures ([asks.md](asks.md)), such as `examples/vlm_agent.py`. With none, the assistant's looking model is asked instead ([assistant.md](assistant.md#models)); with neither, it does not start (`no_agent`).
- **A person**: a picture with nobody in it, by the robot's own person detector or the cockpit's, is not asked about. With no agent listening and no looking model, the detector alone decides, so any person counts.

## Where it looks

- **A capture plan's turns** ([capture-plans.md](capture-plans.md)): the places its automatic layout spread over an area.
- **A patrol route's stops** ([patrol.md](patrol.md)).

It visits them in order, on the cockpit's own routes round keep-out zones. A place it cannot reach is skipped.

## Settings

| Setting | Default | What it does |
|---|---|---|
| Stop when found | on | Off: look everywhere and list every place it was seen, then go home |
| Stay where it is found | on | Off: go back to the dock after finding it |
| Directions at each place | 8 | How many steps a turn round is split into (4 to 12) |

The question asked of each picture is "Is there *what* in this picture?" in the page's language.

## While it looks

A banner shows the place it is at and how many it found; **Stop**, a cancel or the emergency stop ends it where it is. Driving by keys, patrols, captures and follow mode are refused until it ends (`find_running`). Found places are drawn on the map as green dots.

## Where it is on the map

From where it stood, the bearing it is seen at in the picture (the centre of the agent's box, or of the person detector's; straight ahead without either) and the lidar's nearest return within 6° of that bearing. Something lower than the lidar or behind glass comes out as what is behind it, and with nothing in range the place is left unknown.

## Records

`data/find/<run id>/`: `run.json` (the request, outcome, and every find with its picture, where it looked from and where the thing is) and the pictures, with people masked. `GET /api/find/runs` lists the last 30; `GET /api/find/runs/{id}/photos/{name}` serves a picture.
