# Reports

Reports to hand on, worked out from the records the cockpit already keeps: a sentry night, a patrol run, or a span of days. Each comes as a PDF to read or print, and as a CSV to open in a spreadsheet. The first page is an overview a manager can read in a minute; the pages after it are the detail.

## Getting one

- **Patrol › Records**: a patrol run and a sentry stretch each have **PDF** and **CSV** buttons (a stretch gives the report of its night). **Report for a span** at the top of the list takes a first and a last day, both included, up to 90 days.
- **From the summary message**: with Settings › Messages › link set, the summary at the end of a sentry night and of a patrol run ends with a link to its report. It opens the cockpit, which asks for signing in if needed, and saves the PDF. The photos stay on the cockpit: nothing more goes to the channel than before.
- **Over HTTP**, as a page signed in with a role that can watch:

  ```
  GET /api/reports/night/2026-12-21.pdf      # or .csv
  GET /api/reports/run/<run id>.pdf          # or .csv
  GET /api/reports/period.pdf?from=2026-11-22&to=2026-12-21
  ```

CSV needs nothing more. PDF needs the `report` extra: `pip install "amr-cockpit[report]"` (the Docker image has it). Without it the PDF buttons say so and the CSV buttons still work. The reports are in the messages' language (Settings › Messages).

The font is Noto Sans TC, shipped with the package under the SIL Open Font License (`amr_cockpit/fonts/OFL.txt`). The first PDF cuts it into a regular and a bold weight in `data/cache/fonts`, which takes a few seconds once.

## What is in them

**A sentry night**, from the sentry's start to its end the next morning:

- The numbers: coverage, time out, the longest a point went unseen, events, places not reached.
- The map, cropped to where it walked, with its paths coloured by the time (blue early, orange late), the patrol stops by name, the dock, places not reached (×) and events (numbered dots).
- What to look at: each event with its photo and what the agent said, the places not reached and the dock missed, then the night line by line.
- Hour by hour: when it walked, rested on its dock, made way for a patrol, was paused or was on its own, and the battery under it.
- Every walk, and the priority areas.

**A patrol run**: its outcome, the stops reached, each stop with its time and why it was not reached, what was found on the way, the comparison with earlier runs, and a photo of each stop.

**A span of days**:

- The numbers: availability, patrols completed, stops reached, sentry nights and their coverage, events and false alarms.
- The map with the sentry's paths of the span over it, redder where it walked more often, and the places not reached most often, sized by how often and numbered.
- A chart a day of patrol outcomes, availability, the night's events and the night's walking.
- The places not reached, most often first, each with a piece of the map round it.
- The patrol outcomes and why runs did not complete, the sentry's stretches and their ends, events by kind, the robot's health and its errors, the latest events with their photos, and every stretch.

A place is told by the nearest patrol stop or saved place, and the way from it as on the map ("3 m up and left of the meeting room"), not by coordinates. Saved places with names where people would look for them make these easier to read.

## How the numbers are worked out

The reports end with these, so that a number taken into a plan or a review means the same each time.

- **Availability**: the minutes the robot could be reached and showed no error, over the minutes the cockpit was watching less the robot's own daily restart (`[robot] restarts`). The cockpit writes a health sample a minute; minutes it was not running have no sample, are not counted, and are listed apart.
- **Patrols completed**: runs that went round, some stops not reached included, over all scheduled runs. Missed, skipped and aborted runs count as not completed, with their reasons listed. Trial and manual runs are left out.
- **Stops reached**: in the scheduled runs that set off, the stops reached over the stops they had.
- **Coverage**: the sentry's points seen at least once (passed within 1.5 m) over all its points. A night of several stretches takes the best of them; a span takes the average of the stretches that walked.
- **Time out**: the time walking over the length of the stretches. Resting on the dock and making way for patrols count too, so it is low by design.
- **Longest unseen**: the longest a point went between two passes, recorded by the sentry from this version on (older stretches show a dash).
- **A night**: the sentry's hours, from its start to its end the next morning. When the robot restarts or cannot reach the cockpit, its agent carries on (docs/onboard.md) and a new stretch starts afterwards; a night counts its stretches together. In the span's charts a night runs noon to noon and is dated by its first day.
- **False alarms**: incidents closed as a false alarm or a fixed thing over the incidents closed ([docs/incidents.md](incidents.md)); open ones, and alerts of kinds that are not incidents, are left out. Before incidents there was only **Mark as fixed**: an event marked so counts as a false alarm, one nobody marked as unconfirmed.
- **Incidents**: the time on average from the message until somebody took it (closing it counts too), and until it was closed; and how many nobody took within the reminder time, so a reminder went out.
