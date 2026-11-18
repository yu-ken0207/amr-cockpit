# The sentry

After hours the robot walks the place by itself and watches for three things: somebody there, smoke or flames, and somebody lying on the floor. It tells at once, on Discord with the photo and a link, and for the last two it stays facing what it saw until someone says what to do. Code: `amr_cockpit/sentry.py`.

## When it runs

- **Its hours**: on work days from its start to its end (22:00 to 06:00 by default; the next morning when the end is at or before the start), and all day on days off. Which days are work days is the patrol settings' work hours (Patrol › Settings): the week's work days, less the dates listed as holidays (public holidays, a day in lieu, a typhoon day). A Friday night runs on through the weekend to Monday morning as one stretch. The holidays count for "somebody there after hours" too.
- With **On by itself in its hours** it starts in its hours by itself. It is off until that is switched on: a new cockpit never sets off on its own.
- **Start** (the Sentry chip on the main page) runs a stretch from now until Stop, or until the end of the hours it is in or comes to. **Stop** ends it (home), and it does not start by itself again before its hours come round again.

## How it walks

- In turns: **walks for** (15 minutes), then **rests for** (15 minutes) on the dock. The rest starts once it is docked. It sets off with 40 % battery at least, and heads home below 30 %.
- No fixed route. Its points are laid out over its **range** (map page › Sentry range: one rectangle; without one, the whole map) as a capture plan lays out an area: along the middle of the free space, round walls and keep-out zones, one turn every **points apart** (3 m), wherever it can get to from the dock and has room to turn right round (on 2026-11-18 the office twin, sent to a spot with room for only part of a turn, wedged itself against a desk). A robot's map often reaches further than the place to watch (a whole floor): draw the range round the place. Keep-out zones are the cockpit's (drawn on the map page): zones set in the robot's own app are not known to the cockpit, so the sentry may pick a point in one and find it cannot get there.
- It goes to the point unseen the longest, less 30 seconds for every metre away, and looks all round there: with the front and back cameras (about 100° each), from the way it got there and a quarter turn on; with a front camera only, from four headings a quarter turn apart (the fewest headings, equal turns apart, from which its cameras see all round). A stretch starts resting a minute (a patrol due at the same time goes first); its first walk sees to the priority areas first, and only after it does an area falling due take it out while it rests. A point counts as seen once the robot passes within 1.5 m of it. A point it cannot get to is left out for 30 minutes and listed in the summary. Three points in a row it cannot get to, the robot not moving meanwhile: it heads home to rest (the points round it may only be out of reach, a door shut). If it cannot get home either, it is stuck: it says so on Discord (once a place, a stretch) and waits until somebody moves it, or tries again every 15 minutes.
- **Priority areas** (map page › Draw priority area): each says how often its points are seen at least (every 10 minutes unless set). Their points come first once one is due (a minute early); resting, an area falling due takes it out to that area only and back to finish its rest. An area with no point inside gets one in its middle. While a priority area or the range is drawn or open, the map shows the sentry's points.

## What it watches for

- **Somebody there**: the robot's person detector and the cockpit's (YOLOX), in the front and back cameras, twice a second, walking and looking round (a Kachaka's own detector sees with the front camera only: the back camera has the cockpit's). Somebody the back camera sees, it turns round to look at with the front camera, and goes by what that sees.
- **Smoke or flames**: an agent is asked about the front camera picture walking (in turn with the two questions about somebody down below, a question a second at most, so each about every 3 seconds), and about each camera's picture at each heading looking round (`asks.py`, kind `sentry`). It counts when the agent says yes twice running, the next picture asked at once.
- **Is it somebody**: the detectors' least score is low (it is the one that masks people), so they take blur, coats and posters for people now and then (ten times in fourteen minutes in the office twin, from pictures taken on the move). With an agent, the picture somebody was seen in is asked about first (is there a real person in it); no: it walks on, and does not stop within 3 m of there for 5 minutes. Without an agent, or with no answer in time, the detectors' word goes.
- **Somebody lying on the floor**: of a person seen, the agent is asked whether they lie on the floor.
- **Somebody lying on the floor the detectors miss**: the cameras sit low, so somebody lying a few metres off is a thin strip across the picture, which neither the detectors nor an agent make out at full size (in the office twin a figure lying 2 m from the robot's way went unseen by both). Walking, the agent is also asked about the band of the front picture where they show (20 % to 70 % of its height), its left and right parts (56 % of the width each) at twice the size: is anybody on the floor, fallen or slumped. A yes stops the robot, and the same part of a still picture is asked about again (pictures taken on the move are blurred; in the twin the next one moving was too blurred to tell). Yes again counts as somebody lying down there, where the lidar finds something along that part's bearing.
- Smoke and somebody lying down need an agent (NovaCarterAgent's cockpit bridge, or `examples/vlm_agent.py`). Without one it watches for people only, and says so on Discord once a stretch.

## What it does

- **Somebody there**: it goes to 2 m from them, photographs them, says its words (**said to somebody it meets**; a greeting in the messages' language by default; nothing with **speak to somebody it meets** off) and walks on. It tells about somebody once per 3 m and 30 minutes. **No more people tonight** stops telling about people for the rest of the stretch; somebody lying down is still told.
- **Somebody lying down**: it goes to 3 m from them, photographs them and stays facing them. **Smoke or flames**: it stays where it saw it from (the distance to smoke cannot be measured) and turns toward it. Either way it stays until **Continue sentry** (walking on) or **Back to the dock** (resting). Either button tells it somebody has seen to it: for 30 minutes it does not tell again of somebody lying within 3 m of where they lay, nor of smoke seen from within 3 m of where it saw it from, looking within 45° of the way it saw it. Smoke seen from elsewhere or another way in those 30 minutes may be the same (the distance to smoke cannot be measured, so it cannot be told apart from other smoke): it is told briefly (**Sentry: smoke or flames again**, with its photo, without the mention), the robot walks on, and nothing more about smoke is told for 5 minutes. Low battery takes it home; the end of its hours does not take it away from what it guards, Stop does.
- Each is told at once on Discord: with the mention of the patrol settings, the photo (people masked unless **mask people in the photos sent too** is off) and a link, `<link>/?sentry=<stretch>&event=<id>`. The link opens the cockpit with the sentry panel over the robot's live camera (the small map shows where it is): the photo, when and where, and the buttons (Continue sentry, Back to the dock, No more people tonight, Take the controls).
- While it has the robot out the main page shows its banner (how many points it has seen, when it heads home to rest, Stop), and while it guards something, what it guards and the two ways on.
- A message says when a stretch starts, and a summary when it ends (and at its end time each day of a stretch over days off): how long it walked, the points seen, each priority area's lateness, what it saw, points it could not get to, pauses.

## Giving way

- **A scheduled patrol or capture plan** wants to leave: the sentry pauses, goes home if it is out (the patrol waits for it: "the sentry is making way"), and goes on resting once no patrol runs or waits for a minute. A scheduled patrol that finds the sentry guarding something waits the usual 5 minutes, then is skipped ("the sentry is staying at a scene").
- **Anyone driving or commanding the robot** here (a drive key, Go, Stop, another mode), **somebody controlling it round the cockpit** (the robot's own app), or **an emergency stop**: it pauses at once, and goes on walking once the robot has been left alone for 5 minutes. Both are told on Discord.

## Records

- Each stretch is kept in `data/sentry/<id>/`: `session.json` (its walks with their ways, what it saw, its pauses, the priority areas' lateness, the points it could not get to) and `photos/`: every camera about once a second while walking (people masked; `w<walk>-trail-<camera>-<n>.jpg`) and what it saw, as it was sent (`e<n>-front.jpg`). Stretches are kept 30 days.
- Patrol › Records lists the stretches with the patrol runs, as Sentry: the ways walked and what it saw on the map, the summary and the photos.

## Interfaces

- REST: `GET/PUT /api/sentry/areas` (`SentryAreasDoc`, `SentryAreasUpdate`), `GET/PUT /api/sentry/range` (`ZonesDoc`, `ZonesUpdate`: the last rectangle sent; none for the whole map), `GET /api/sentry/points`, `GET /api/sentry/sessions`, `GET /api/sentry/sessions/{id}`, `GET /api/sentry/sessions/{id}/photos/{name}`. The settings are `SentrySettings` in the patrol settings, the holidays `WorkHours.holidays`.
- The state message carries `sentry` (`SentryLive`) while a stretch is on. `SentryMsg` starts it (the one driving), stops it, goes on from guarding, sends it home from guarding, and tells no more people (anyone, like a stop button).

## Trying it

- Without the robot: `tests/test_sentry.py` walks the simulated office (the mock adapter): walking and resting, looking round from two headings with two cameras, somebody there, somebody behind seen by the back camera, smoke guarded until Continue, somebody lying down guarded from 3 m, pausing for a command and going on, making way for a patrol.
- On the office twin (novacarter-agent-sim `scripts/office_twin`): Start on the twin's cockpit, with short walks and rests.
