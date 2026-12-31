# Changelog

All notable changes are listed here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow [Semantic Versioning](https://semver.org/). Until 1.0, minor versions may change the configuration file or the protocol; the notes will say how to update.

## [Unreleased]

## [0.5.1] - 2026-12-31

### Security

- **Update if somebody opens the cockpit from a network it trusts.** Up to 0.5.0, a website open in the same browser could reach the cockpit as that person: by having its own name answer with an address of your network, or by sending it a request that changes something. A network lets nobody in under a name that is not the cockpit's now, and requests from another site's page are refused.
- The file with the model servers' keys can be read only by the user the cockpit runs as.
- Text in CSV exports is never taken for a formula: the name in a failed sign-in is one anybody can write.
- An upload is not read past its size limit.

### Updating from 0.5.0

- If the page asks you to sign in where it did not before, you open it at a name of your own (`cockpit.example.com`). Add it to `[server] names`, or open it by IP address. IP addresses, single words, `.local`, `.internal`, `.home.arpa` and `.ts.net` need nothing. See docs/setup.md, Configuration.

### Fixed

- A model server's API key is no longer handed to a different server: changing a model's address in **Settings › Models** clears the saved key, so it cannot be redirected to a server somebody else chose.
- A request body past a size limit is refused before it is read, so a huge or endless one (even the sign-in, which needs no account) cannot use up the machine's memory.
- A ceiling on how many connections are served at once, and on open files for the service, so a flood of slow connections cannot shut the cockpit out.
- The data folder is kept to the user the cockpit runs as, so another account on the same machine cannot read its records, photos and logs.
- The interactive API documentation (`/docs`, `/openapi.json`) is no longer served.
- **The emergency stop** holds over a restart of the cockpit, and the onboard agent keeps to it: the robot stays where it is.
- **Stop, a pause or taking the controls while a way is being planned** counts: the robot no longer sets off afterwards. This goes for patrols, the sentry, the guard, captures, deliveries, finding people, guiding, shelves, the assistant and a fleet's tasks. Space, **Stop** and `/stop` also end a command of the robot's own and what happens between two legs.
- With a shelf on board, the robot no longer turns on the spot, follows, or steers itself: what it carries reaches further than what it checks for.
- ROS 2: a goal Nav2 accepts late is cancelled instead of being driven to with nobody watching.
- What the sentry's model says after a walk is over no longer stops a patrol or the way home. It is recorded and told.
- A light that does not answer no longer ends a patrol, a capture, a guard or a greeting. A patrol that fails in the middle goes home.
- A capture whose disk is full ends, instead of keeping every other mode from the robot until a restart.
- The assistant no longer stays at "planning" when planning fails, and can be stopped there.
- Notifications are tried again when a channel's server is in trouble or has had too many.
- Incidents: a reminder no longer undoes that somebody has just taken or closed it. They are kept without a notification channel too.
- The morning message no longer leaves out what was told while it was being made.
- A model server that breaks off or answers something else than text leaves it to the fallback model.
- Files are written whole: a power cut or a full disk leaves the old one.
- Kachaka: one answer that cannot be read no longer ends the status or a camera for good.
- The page:
  - It connects again when the server never answers, and says when the emergency stop or a command was not sent.
  - Number boxes take what is typed when it is finished, so `0.3` can be typed.
  - Edits of a patrol route are sent when you go to another route or page, and one that was refused is not shown as saved.
  - An answer about a record chosen before no longer shows on the one chosen now, nor does "a thing standing there" of another night.
  - Leaving the page while speaking sends nothing.

## [0.5.0] - 2026-12-31

### Security

- **Update if your cockpit can be reached by a network you do not fully trust.** In 0.2.0 to 0.4.0, somebody who could reach the page could get past signing in, as an admin, wherever `allow_networks` lets this machine or any network in without it (the example configuration does). Afterwards, look through **Settings › Accounts** for accounts you did not make.
- With several robots in one cockpit, whoever came to the fleet page by a proxy on the same machine was taken for that machine. They are judged by their own address now.

### Updating from 0.4.0

The configuration file only gained fields. Look at these:

- For photos to be judged (smoke, somebody lying down, what changed) and for the assistant, set a model in **Settings › Models**. `gemma4:12b` runs on a graphics card with 12 GB. With none, the assistant stays off and photos are judged only by an agent of your own, if one is connected.
- One message each morning replaces the summary after every patrol and every sentry night (**Settings › Notifications**).
- A webhook of your own: `text` is empty in messages about something found; the sentence is in `title`, its parts in `fields`.
- A client of your own: the `assistant_run` message and `/api/assistant/plan` are gone, use `assistant_say`, `assistant_start` and `assistant_answer`.

### Added

- Every stop's photo is compared with the one an earlier patrol took there, without the lidar: what is new on the floor or gone, with a box round it. What only the photos show is written down in the record (**Photos compared**), not sent. Needs the model for the sentry and patrols. See docs/patrol.md, Judging the photos.
- Records and incidents show the earlier photo and this one side by side, the thing in a box with its name, under each other on a phone. The two can still be wiped over each other.
- A message each morning (07:00, **Settings › Notifications**) says how the night went: the sentry's walks, the patrols, what came of each thing told, and what was not looked at (stops not reached, hours without a model). See docs/notifications.md.
- The cockpit judges the photos of the sentry, the guard and patrols by itself with a model set in **Settings › Models › Sentry and patrols** (`[assistant.judge]`), in English, Traditional Chinese or Japanese; no agent has to run beside it. With none set, agents are asked as before. When the model does not answer, the sentry goes on, watches for people, and says so, and again when it is back. See docs/asks.md.
- Smoke told of and closed as a false alarm or a fixed thing is known from there: seen again and the same as in its photo, it is told once a night without the mention, and the robot does not stay. See docs/sentry.md.
- While the assistant runs a task, the cockpit watches for somebody lying on the floor and for smoke or flames. It stops, looks again, notifies at once with the photo and the place (an incident), and the task waits until somebody has it go on or sends the robot to its dock; after 15 minutes without an answer it goes back. When it cannot tell whether somebody lies there, it waits 2 minutes and then goes on. **Settings › Models › Limits** switches it off. See docs/assistant.md, What it keeps an eye on.
- The assistant keeps a list for a task with two or more things: what came of each, when, and the photo that shows it. The task does not end while one has no result, and one that cannot be done does not end the others. See docs/assistant.md, The list.
- Something said to the assistant while a step runs no longer stops the robot when that step stays as it is; "stop", "wait", "never mind", "cancel the task" and the like stop it at once. After "wait" it stands still until somebody says "go on" or presses it.
- Looking around, the assistant shows all four photos, told as ahead, to the left, behind and to the right. A question about what it has seen in the conversation is answered from its photos, while the robot goes on.
- When the robot cannot get to a place, the conversation shows a photo of what is ahead. A place heard or typed wrong is asked back by its sound ("Do you mean ...?").
- The assistant says before it sets off when the robot has often not got to a place lately (3 drives in 7 days), found from the drives themselves and listed in **Settings › Remembered**. See docs/assistant.md, What it finds out by itself.
- The assistant looks from where the robot stands without **Start** when it is light enough, also while someone else drives, and says what it saw once. It knows since when and until when a mode runs and what came of it so far, takes a guard without a place or a time to be on the dock until somebody stops it, and asks before it goes to a place nobody named.
- Somebody seems to lie at the same spot twice in one task, each time a no on a second look: told as perhaps, and the task waits 2 minutes.
- The assistant's conversations are kept: a page for them (`#chat`), new ones, a list with search, renaming, pinning, export and deleting with undo; 90 days unless pinned. The models get the whole conversation, the older part summed up; the last sentence can be edited or tried again; a photo can be sent; `@` picks a place. A task's result goes to the conversation it was asked in, and to the notification channels when nobody looks. `/api/assistant/chats`. See docs/assistant.md, Conversations.
- **Keep listening**: with it on, an open page hears what is said to the robot, called by its name, without pressing anything; people talking to each other are told apart and left alone, and a stop word stops the robot at once. `/api/assistant/overhear`, a listening model and the robot's name in **Settings › Models**, `tools/addressed_exam.py`. See docs/assistant.md, Listening all the time.
- The assistant's plans can start by themselves (**Automatic**), without notifications, for the conversation it is chosen in; otherwise saying "go" or "OK" does as Start. Standing orders, the sentry and a guard always wait for Start.
- The assistant answers sooner on slow model servers: what changes from minute to minute comes last in its instructions. It can tell how long charging to full takes, from the last days.
- The assistant remembers what it is asked to (**Settings › Remembered**), and people can make slash commands of their own (**Settings › Own commands**).
- The assistant does small steps, for what nobody saved a place for: a little forward or back, back to where it was, how far things are and whether it could get by, which way and how far a thing in the picture is, facing it, going up to it, seeing it from another side, the back camera, passing places on the way, keeping watch, keeping the spot as a place, writing an incident down, checking itself, remembering where it saw things, looking everywhere for one, following, the volume, setting a shelf down where it stands. What it adds by itself keeps within 2 m of where it was sent. See docs/assistant.md, Small steps.
- `[assistant.limits] rethink` (off by default): a task to find something out is thought over after every step, is not given up while a way is untried, and reads something small once more from close by. See docs/assistant.md, Finding something out.
- The robot as MCP tools for Claude Code and other clients: `python -m amr_cockpit.mcp_server` (`pip install 'amr-cockpit[mcp]'`), over `/api/agent/actions` and `/api/agent/step`. Photos are handed over only with `--photos`. See docs/mcp.md.
- Deliveries: rocking the shelf from side to side, once what it brought is taken, sends the robot back as pressing **Received** does; it waits 3 seconds more before it leaves. Can be turned off. Adapters may give a gyroscope's turn rate as `imu`. See docs/delivery.md.
- Incidents: an alert of the kinds set in **Settings › Incidents** (by default somebody lying on the floor and smoke) links to its incident, which anyone signed in, viewers too, takes (**I'm on it**, the channels told who) and closes as real (with what was done), a false alarm or a fixed thing (not told again there). While nobody has taken it, it is told again every 5 minutes, at most 3 times, then once to another channel, also one switched off for other messages. Closing it can send the sentry guarding it on or home. **Records**, a line on the home screen while any are open, `/api/incidents`. The span report counts them: the time until taken and closed, those nobody took in time, and the false alarm rate now over the incidents closed. See docs/incidents.md.
- Audit log: sign-ins (and wrong passwords), every request that changes something, the commands sent from the page and each drive (from when to when, how far) are kept with the account, role, address and device, and whether it was refused, for a year in `audit/` in the data folder. Admins read it in **Settings › Audit log** by day, person and kind and save it as CSV; `/api/audit`, `/api/audit/csv`. Nothing typed into a request is kept. See docs/audit.md.

- The assistant (was the command panel): a sentence becomes a plan from the actions this robot has, by its features and the adapter's own `actions()`: going to a place, waiting, turning, the state now, asking a person (2 minutes, then the default), notifying, and with the features taking a photo, looking and answering a question about what the camera sees, looking around, speaking, lights, shelves, routes. The plan is carried on without a model while all goes well; an answer from a photo, a failure, an unsure answer or a new sentence goes to a decision model; a bigger change (a new place, a route or shelf, much more time) waits for Start; saying something stops the robot where it is first; a person taking over ends it. Each step reports in one form with a reason. Limits on steps, model calls and time. Planning, decisions and looking each have a model with a fallback, set in the config or in the new **Settings › Models**; planning can be the `claude` CLI. **Settings › Places** gives each place a line for the models. On the page it is a status bar and a drawer. `tools/assistant_scenarios.py` runs whole tasks on the mock robot. See docs/assistant.md.
- The assistant runs the cockpit's modes, a step each: finding something, a delivery, showing someone the way, the sentry, standing guard. A mode can be changed for one run only (places the sentry sees more often, how long a delivery waits...), shown on the page with what it is otherwise; the kept settings are never written, and the top speed, keep-out zones, masking, alerts and the go-home battery cannot be changed so. The sentry can be set once for a time tonight, kept over a restart and cancelled in its panel. Finding a thing works with the assistant's looking model when no agent is connected. See docs/assistant.md, Running a mode.
- The assistant answers from the cockpit's records: what the sentry saw last night, which stop the patrols missed most, errors and battery, incidents, finds and deliveries. The cockpit does the counting; reading needs neither Start nor the controls. See docs/assistant.md, Asking the records.
- Standing orders: told *"every day at 9, see whether the printer has paper"*, *"if you see somebody after work hours, send me a photo"* or *"go home at 30% this time"*, the assistant keeps it and carries it out by itself when due, without a model deciding; what came of a timed one is sent to the notification channels. **Settings › Standing orders** and `/api/orders` list them, switch them off and delete them. See docs/assistant.md, Standing orders.
- Places kept by the cockpit, for a robot whose own can only be saved in its app: tap the map and choose **Save as a place**, or **Settings › Places › Save where the robot stands** (`/api/places/own`). See docs/assistant.md.
- Any saved place can be renamed, moved and removed in the cockpit, and which way the robot faces there set, by tapping it on the map, those saved on the robot too (what the robot has stays as it was), and places come along when a map is made again. See docs/assistant.md.
- People log (off by default, `[server] people_log = true`): by the quarter hour, how long the robot looked from each square metre and for how long people were seen in each, without pictures, so what is usual can be told later. See docs/people-log.md.

- Asked only how something is at a place, the assistant answers from the latest photo of it (patrols' and its own, 24 hours at most, `[assistant.limits] photo_hours`), says when it was taken, and asks whether to go and look now. Photos in the conversation show their time. See docs/assistant.md, A photo from earlier first.

- Slash commands in the assistant's drawer: `/` lists what this robot can do (`/go`, `/home`, `/stop`, `/patrol`, `/sentry`, `/photo`, `/look`, `/say`, `/status`, `/clear`, `/model`, and the adapter's own actions), done at once without a model or Start. `/api/assistant/commands`, the `assistant_command` message. See docs/assistant.md, Slash commands.

- A home screen on computers: the map, both cameras, what comes next (`/api/upcoming`: patrols, capture plans, timed standing orders and the sentry's next stretch) and the assistant as a column. Driving by hand is its own view (`#drive`), one button away; no key drives from the home screen.
- A page for the tasks (`#tasks`): what is going on, what can be started, and everything that starts by itself (patrol times, the sentry's hours, standing orders, capture plans) with a switch each.
- A page for the records (`#records`): incidents, patrols, the sentry and the guard, evidence photos, drives, finds, deliveries and captures in one list by day, by kind and span; a row opens the record itself.
- Records: photos and incidents as a grid of pictures; what was looked at is hidden until asked for (kept in the browser), an incident still open never is.
- Phones and narrow windows open on the conversation with the assistant over the whole screen; ☰ or a swipe to the right opens a sidebar with the map, the camera, tasks, records, driving by hand and settings. Without an assistant that is the first page.
- Several robots: a card for each with its front camera, and **Stop all**, the emergency stop of every robot at once (`POST /api/fleet/estop`).
- A guard keeps the photos from before people were masked for 30 days on the cockpit's machine. Only an admin can open one (**Show the original** in the record), the audit log keeps who did, and they are never sent. See docs/guard.md.

### Changed

- Messages about something found are one sentence, with the photo and the link, and say where by the nearest stop or saved place, no longer by map coordinates. For a webhook of your own, `text` is empty in them; `fields` has the parts.
- The summaries after every patrol run and every night of the sentry are gone: the morning message takes their place. Whoever had them switched off has it off too. What a run found and did not tell while it drove still goes out when it ends.
- Leaving the dock no longer moves the buttons under the map: the button itself says it is leaving, one dock button shows at a time, and messages appear over the map, not over the buttons.
- With `rest_on_dock`, an open page no longer wakes a robot at rest on its charger, so its lidar stays quiet: the page shows each camera's last picture and when it was taken, and **Show live** streams it for a minute. A camera that wakes nothing (`quiet`, the Kachaka's back one) streams all the time. A robot standing off its charger rests them too, after a minute with nobody driving and nothing running; a drive key then waits a moment for the lidar.
- The assistant's look round ends facing the way that answered, else the way it stood before.
- "Go to the shelf" goes up to the shelf where it stands and faces it: its place, with the shelf on it, had no way to it.
- A photo that does not show what was asked about says what it shows instead, and what hides the rest. A decision that cannot be used, or that did not come, is asked for once more.
- Where something in a picture stands takes the lens's distortion into account: up to 10° at the edge of a wide camera's picture.
- Kachaka: a chime the assistant can play. The front light stays on after the depth camera was read, which used to put it out about 2.4 s later, so that photos taken in the dark just after came out black.
- The look: light, dark or as the system has it (**Settings › Appearance and language**), orange, larger text, and icons. On computers the pages are in a menu on the left; at the top of the home screen are the battery, open incidents and the sentry, and on every page the emergency stop in the same place. The driving view stays dark and keeps only what is used while driving. Saved places are pins on the map and the way ahead is dotted. A task's panel opens in the middle of the page, has a close button and never covers the emergency stop.
- Fewer words on the page: one short line where there was a paragraph, the rest behind **?**; settings seldom changed are folded under **Advanced**, and the settings most people come for are listed first, the rest under **More**; the assistant starts with examples to press. The Traditional Chinese, also of notifications and reports, uses one word for one thing.
- States are said in words: the coloured status dots, the glow and the page gradients are gone.

- The protocol's `assistant_run` message and `/api/assistant/plan` are replaced by `assistant_say`, `assistant_start` and `assistant_answer`; the assistant's state in `AssistantLive` gained the conversation, a question and what it is doing; an agent's plan may have 30 steps.

### Fixed

- The emergency stop latches before anything else, and every mode is stopped even when one of them fails to. Before, one that failed kept the robot from being latched, and a slow link delayed it.
- No speed is sent to the robot after an emergency stop, or after somebody lets go of the controls. One already worked out could still go out.
- A stop pressed just as a route or a shelf move sent the robot its next command could be overtaken by that command, and the robot drove on. No command is sent for a drive that was stopped, and one already on its way is stopped as well.
- A robot that puts itself back on its dock after its charging contact dropped is not taken for somebody else at the controls: the sentry no longer stands aside for it, and nobody is told.
- A patrol that needs more than one try at its dock no longer tells of being stuck there with a photo of what stands nearby.
- The simulated robot no longer cuts the end of a wall and stands there: it turns for the next corner once it is at this one, and keeps room to turn.
- The assistant's list says that a photo was taken in the page's language, and an incident somebody has taken is readable on a light page.
- An English notification starts with a capital letter.
- With no looking model set, the assistant no longer says what is in a photo it took: it says that nobody has looked at it.
- Asked to clear the conversation or delete a photo or a record, the assistant says that it cannot; it used to say it was done.
- Asked how much of the floor a patrol saw or how many changes it found, the assistant gives the numbers of the page instead of working some out.
- Asked what was wrong in a patrol, the assistant now knows what the AI judged abnormal: that part of the record was always empty.
- A patrol stop the robot could not get to is no longer marked normal by the AI from a photo taken outside it.
- Asked whether a door is open, the assistant checks what it sees against the lidar: a closed glass door was told as open.
- Stopped at a closed door, a glass one too, the assistant says so instead of trying to get in again and again; a move that was blocked comes with a photo.
- The photo of a way that was blocked looks the way the robot was to go; after trying again and again it could show anything else.
- Asked whether it is on, the assistant no longer says that no guard or sentry runs while one does.
- Once a guard is ended, the pages say it is over and the robot is going back, not that it is still on guard.
- Asked about somewhere it cannot go, the assistant no longer says it will go and look when nothing would happen.
- After four photos that did not answer the same question, the assistant goes on and says it could not be seen, instead of moving about for more.
- A standing order that only reads something, such as the battery every morning, now sends the answer and not just that it was done.
- A number out of its range in Settings now says what may be entered, instead of being changed without a word.
- What is written to the assistant and not sent yet is still there after leaving the page or loading it again.
- Asked what it did today, the assistant also tells the tasks from the conversations, and what was not done and why.
- Deleting a standing order by a sentence no longer shows half of its schedule after its name.
- The hint beside Manual is no longer squeezed under the button on phones in English; records show the day when a sentry ended on another one.
- Asked about past patrols, the assistant gives the reason in words, not as a code.
- Told to forget something it was asked to remember, the assistant really deletes it; it used to say so and keep it.
- Told to go home while it is on its dock, the assistant says so instead of starting a task.
- When the robot cannot get through in a dark room, the photo of what is ahead is taken with its light on.
- In a dark room the second look at somebody who may be lying on the floor turns the front light on; a picture too dark to tell from no longer sends a notification and holds the task up.
- A task ended with a stop no longer says on its step that a new instruction came.
- Ending a guard while the robot is on its way to its place no longer waits for that drive, and a robot off its dock goes back to it.
- Told to guard where it is, the assistant sets the guard there instead of at the dock.
- A drive the cockpit cancelled at the corner of a keep-out zone, where the robot cut the corner, was told as no way there: the assistant now sets off once more from where it stands.
- Asked whether somebody left the lights on, the assistant lit the place itself and then could not tell: it now looks without its own light, and says so when the place is dark.
- The table of past patrols says that a stop was closed after hours, and shows no judgement of one that was not reached.
- Looking around in the dark, only the photo ahead was lit: the robot puts its light out while it turns, so the other three were black, and the assistant looked round the same spot again and again. Each direction now gets the light, and the same spot is looked round once in a task.
- A phone that left the Wi-Fi went on showing the last state for minutes, and the space bar said the emergency stop was pressed when nothing had been sent: the page now takes a connection silent for 6 s for lost, and says that the stop was not sent.
- The emergency stop waited behind whatever the same page had sent before it: up to 10 s behind a photo while the camera gave none. It now passes ahead, and nothing waits for a photo.
- Speaking to the assistant without a model set answered with an error of the program: it now says that none is set, and where.
- A stop the robot never got to was judged from the photo of what was ahead ("nobody in the meeting room", from the corridor): that photo no longer carries the stop's question, and a stop closed after hours gets none.
- The audit log showed some changes as the request itself (POST /api/asks/...): they now have names.
- On a phone, names in **Settings** and **Records** were squeezed to one character a line or cut.
- Some messages showed "{codes}" where a detail was missing.
- The report over a span ended yesterday, so last night was not in it.
- Opening a record from **Records** could show another one until it had loaded, and on a phone stayed at the list; a day's patrols, sentries and guards are now listed by time.
- A patrol that left out only a stop closed after hours was told as incomplete every night, without saying which stop: such a run is complete, and otherwise the stops not reached are named. A sentry stopped before it had looked at any point no longer reads as "nothing found".
- The card on the way to the dock read "Go to Send the robot to its dock".
- What the assistant tells from the records says which days it counts: "this week" is since Monday, the page shows the last 7 days.
- On its dock, a plan only to look no longer ends with going back to the dock.
- The assistant blamed the dark when the thing was simply not in a photo that is bright enough.
- Asked "how much longer?" on the way, the assistant had no time to give: it now knows the distance left and about how long, as the map shows them.
- Asked how many there are while looking around, the assistant gave a total that was not the sum of what it saw in each direction.
- Told to end the guard or the sentry, the assistant said so and nothing ended: there was no step for it. It now ends whatever mode is on, at once and without **Start**, and says so only once it is over. It also no longer says that no sentry runs while one walks.
- Told to wait, or interrupted by something said, the assistant ended the cockpit's route but not the robot's own command: it said it had stopped and the robot drove on to where it was last sent. The same went for shelves being carried, for leaving the dock, and for **Stop** during a capture. The robot now stands.
- "Stop" and the like typed to the assistant is now the stop button, as when it is spoken: a model asked about it had the robot set off again.
- A stop that reached the robot after the next drive had been sent ended that drive as well, told as "no way there": it is sent once more.
- A stop pressed in the very moment a cute-mode greeting began was not heard.
- A shelf could not be taken home when its home stands right against a wall: the cockpit now drives to in front of it, and the robot's own return does the rest.
- Shelves are picked up by the robot's own shelf command. The cockpit used to choose the side of the shelf itself, and could choose the one against a wall: the robot got stuck there and pushed the shelf askew. It now drives to near the shelf, and carries it around keep-out zones once it is on board. A shelf pushed off its place is found too, also for a delivery.
- Near a shelf is near enough: a robot turning to and fro at the spot next to it was given up as stuck.
- A robot that ends under the shelf it has just set down is driven straight out, slowly.
- A shelf move that failed was tried up to five times, pushing the shelf about: now once more, then people are told, with where the shelf and the robot are and a photo.
- The assistant said a shelf was moved when the move had failed: it now reports how it ended, and looks whether the shelf stands there.
- The assistant said it would do what it then could not (a shelf to a place that takes none), and tried again. Each step is now checked by the cockpit's own rules before anything is promised; what cannot be done is said, with what can. It also knows how far each place is, and hears a short answer together with what was said before.
- Asked what it sees while on its dock, the assistant tried to look all round, which it cannot do there, went "home" to leave the dock and tried again, round and round. It now answers from the photo of what is ahead, and a step that keeps failing for the same reason ends the plan.
- A sentry stretch is kept before it is told as over: read at once, its record could still say it was running.
- The assistant looking in the dark turns the robot's front light on for the photo, waits until the camera has settled and puts it back; still too dark, it says so and does not guess (`[assistant] dark`). A photo without what was asked about in it is no answer either.
- The assistant asks its question at once instead of waiting for Start first, and a plan that waits for Start on the way ends after 2 minutes with the robot sent home, instead of standing there.
- Starting a plan that only keeps an order, asks or sends a message no longer takes the controls or pauses the sentry.
- The assistant and the notifications call the dock, a standing order and Start what the page calls them, in the page's language, not the robot's own name for its dock.
- A scheduled patrol no longer sets off, nor the sentry walks on, while the assistant looks, waits or asks in the middle of a plan.
- `npm run gen:protocol` no longer drops a field called `title` from the page's types.

## [0.4.0] - 2026-12-22

### Updating from 0.3.0

Nothing has to change: the configuration file and the protocol only gained fields. For PDF reports install the `report` extra (`pip install "amr-cockpit[report]"`; the Docker image has it); CSV reports need nothing more.

### Added

- Reports: a sentry night, a patrol run or a span of days as a PDF (with the `report` extra) and a CSV, from Patrol › Records, from a link in the summary message, or over `/api/reports/…`. The first page has the numbers (availability, patrols completed, stops reached, coverage, events), then the map with the paths walked, charts a day, the places not reached with a piece of the map each, and the photos; how each number is worked out ends every report. See docs/reports.md. The sentry now records the longest a point went unseen, and places in its summary are told by the nearest patrol stop or saved place instead of coordinates.
- `tools/update_live.py` moves a cockpit run from a git clone as a service to a newer commit: it waits until the robot rests on its dock with nothing running, builds the page, restarts the service and goes back when it does not come up, and installs the agent on the robot again when its code changed. `tools/idle_check.py --sentry-rest S` lets a sentry resting on its dock count as idle.
- The full map has **Dock** too: on a phone the map card has no room for it, so there was no way to send the robot home.
- `tools/send.py` sends a running cockpit one message from the command line and prints its answer, taking the controls for it when asked: send the robot home or pause the sentry without a page (README, Start at boot).

### Changed

- The Traditional Chinese wording of the page, the notifications and what the robot says follows one style: no "you", written rather than spoken words, one name for each thing (**回充電座**, **停止**, **離線自主**, **標記**, **實體機器人**), and settings read as names rather than questions. The renamed things have the same names in English and Japanese: **Dock**, **Running offline**, **Marker**, **Baseline**, **Mark as fixed**.

### Fixed

- A route corner next to a keep-out zone no longer cancels the robot now and then: turning onto the next leg, the look-ahead went on turning past the leg's heading and took the body for swinging into the zone. Seen on shelf moves.

## [0.3.0] - 2026-12-19

### Updating from 0.2.0

Nothing has to change: the configuration file and the protocol only gained fields. To let a Kachaka robot carry on by itself when it cannot reach the cockpit, add `[onboard] token` and run `amr-cockpit --install-onboard` ([docs/onboard.md](docs/onboard.md)).

### Added

- Agents can ask a patrol driving now for a closer look at a stop, from a spot, facing a heading, after a wait, and can send the robot steps to run through the cockpit's planner. A person always comes first: taking the controls stops the agent and says why ([docs/patrol.md](docs/patrol.md#agent-api)).
- The records show each closer look under its stop or finding: who asked for it, whether the robot drove up or turned, why, and its photos.
- `tools/slow_link/`: a slow link on this machine and readers that print how old the frames and the state are when they arrive, to check the cockpit on a slow link ([docs/remote.md](docs/remote.md#measuring-it)).
- The simulated robot's cameras show the office in 3D: desks, chairs, shelves, plants and a wood floor under baked light, and people with a body instead of columns. It is drawn with OpenGL, on the CPU where there is no GPU, and the flat office comes back where OpenGL cannot start. `moderngl` is now installed with the cockpit on x86 (on ARM, `pip install moderngl`: it is built there, with g++), and the container image has both. The furniture is from Poly Haven (CC0); `tools/office/` builds the office again ([README](tools/office/README.md)).
- The robot carries on by itself when it cannot reach the cockpit (Kachaka). An agent in the robot's Playground asks the cockpit for a lease every 5 seconds; after 2 minutes without one it takes over: it carries on with the patrol from the stop it was at or with the sentry, or sends the robot home, and keeps the schedule. Meanwhile the cockpit sends the robot nothing and says so on the page, with **Take back** for when the agent has stopped. When the link returns the agent hands the robot back and sends its runs and sentry stretches, marked as the robot's own. The notification channels are kept on the robot sealed (AES-256-GCM), their key only in the agent's memory. `[onboard] token`, `amr-cockpit --install-onboard` and the `onboard` extra ([docs/onboard.md](docs/onboard.md)).
- `tools/idle_check.py` says whether the robot rests on its dock with nothing running, to restart the cockpit or swap its web page without cutting anything off (README, Start at boot).
- Two example agents: `examples/patrol_reviewer.py` judges a patrol's stops with a vision language model and asks for a closer look when it cannot tell, `examples/agent_plan.py` sends the robot steps from the command line.

### Changed

- The simulated office has furniture along its walls where the map now has it too, and one pillar instead of two.

### Fixed

- A route no longer takes a state the Kachaka robot reported before its leg went out as that leg's answer: a busy robot answered late, and the way home after **Stop** was taken as over where it began, so the robot stood there until it was sent home ten minutes later. The sentry now says in its log when the way home was refused or ended short.
- The sentry no longer starts a stretch before the map is in, which had no points to walk.
- The robot's agent gives the robot back within a second of the cockpit answering again, instead of after what it ran had wound down (about 20 s).

- On a link too slow for ten state messages a second, the page gets the newest state instead of falling behind by more every second (8 kB/s: under 1 s instead of 17 s after half a minute).
- The example agents wait for the cockpit and connect again when it restarts, instead of stopping.
- The sentry no longer waits three minutes, standing still, when it was halted just as it set off to look closer at somebody: a route cancelled as it starts counts as ended at once for whoever waits for it.
- A command to where the robot already is (a closer look facing the way it already faced, a stop driven to again after a look) no longer counts as failed and skips the stop.

## [0.2.0] - 2026-12-18

The first release on PyPI and as a Docker image.

### Updating from 0.1.0

- Without `data_dir` under `[server]`, data now goes to `~/.local/share/amr-cockpit`, not the folder the code is in. To keep using the old one, add `data_dir = "data"` (relative to the config file), or move the folder.
- A script that signs in with `POST /api/login` sends `password` instead of `token`.
- A service set up from `deploy/amr-cockpit.service` keeps working; `amr-cockpit --install-service` now writes one and leaves a hand-made one alone.

### Added

- Install with `pipx install amr-cockpit`: the page is built into the package, so no Node.js is needed.
- A Docker image, `ghcr.io/yu-ken0207/amr-cockpit`, for amd64 and arm64.
- `--allow NETWORK` on the command line, for the networks that need no sign-in.
- Connect a robot from the page: Settings › Robot searches the network for a Kachaka, or reads a ROS 2 robot's topics, saves the choice to `~/.config/amr-cockpit/cockpit.toml` and starts again with it. Run without a config file, the cockpit drives the simulated robot and offers this at the top.
- Notifications on Slack, Telegram, LINE and any webhook of your own, beside Discord, as many at once as you like (Settings › Notifications, [docs/notifications.md](docs/notifications.md)). A Discord webhook already set up is carried over.
- Accounts with roles (Settings › Accounts, [docs/accounts.md](docs/accounts.md)): viewers watch and can press the emergency stop, operators also drive and run patrols, admins also change the settings. Trusted networks can be set to watching only. Without accounts nothing changes.
- While somebody signed in with an account drives, the others see their name.
- Drive records ([docs/drive-records.md](docs/drive-records.md)): every drive by hand is recorded on its own, cameras twice a second with people masked, the path, the keys, what the robot was sent and why it was held back, and what anyone did, to replay on one timeline under **Drives**. Kept 30 days and at most 5 GB, unless marked to keep.
- Gamepad driving: hold LB, left stick forward and back, right stick steers, RB slow, B stop.
- The simulated robot can be another cockpit's twin (`follow_udp` under `[robot.mock]`), and `examples/mock_twin/` sets one up, to try twin sync and dry runs without a simulator.
- First-drive tips: a three-step tour the first time a browser opens the cockpit, then one tip at a time beside the control until it has been done. Settings › Video and language shows them again.
- Open on a phone: Settings › Open on a phone shows a QR code that opens the cockpit on a phone signed in as you, once, within ten minutes ([docs/accounts.md](docs/accounts.md#open-on-a-phone)). The new dependency `segno` draws it.
- `amr-cockpit --install-service` starts the cockpit at boot with the same options (a systemd user service), and `--remove-service` stops that. Settings › Robot shows whether it is on.
- From outside without a VPN ([docs/remote.md](docs/remote.md)): `--tunnel` (or `[tunnel]`) runs a Cloudflare Tunnel, quick or with a fixed address, and Settings › Open on a phone offers its address. Requests carrying Cloudflare's headers always have to sign in. `[webrtc] ice_servers` gives WebRTC video STUN and TURN servers.
- One-sentence commands ([docs/assistant.md](docs/assistant.md)): with `[assistant]` set to a language model on your own network (Ollama or any OpenAI-compatible server), **Command** turns a typed or spoken sentence into steps (go to a place, home, photo, speak, wait, run a route), shows them, and runs them after one press of Start. Anybody can stop it. Speaking needs `amr-cockpit[voice]` (faster-whisper, on the cockpit's own machine). `amr-cockpit --check-commands` tries the model on the robot's own places and routes and says which sentences came out wrong.
- Several robots in one cockpit ([docs/fleet.md](docs/fleet.md)): `[[robots]]` lists them; each keeps its own page at `/r/<id>/`, and the cockpit's address shows them on one map, gives tasks to the nearest free robot (or the one named), queues what none can take, lines up each robot's map with the first one's by hand, and warns when two stand stuck together. They share accounts, notifications, the tunnel and the models. The simulated robot takes `dock = [x, y, yaw]` to run several in one office.

### Changed

- The page asks for everything relative to its own address (`api/...`, not `/api/...`), so it also works under `/r/<id>/`. A proxy that served it under a path of its own needs nothing more.
- `deploy/amr-cockpit.service` is gone: `--install-service` writes the unit. A service installed from it keeps working, and the command leaves it alone.
- The twin features are described for any simulator a cockpit can drive, with what a twin must do ([docs/sim2real.md](docs/sim2real.md)), and marked experimental.
- `POST /api/login` takes `password` (the access token, or with `name` an account's password) instead of `token`.
- Ten wrong passwords from one address in ten minutes make it wait.
- Without `data_dir` in the config file, data goes to `~/.local/share/amr-cockpit` (or `AMR_COCKPIT_DATA`) instead of the folder the code is in.

### Fixed

- On a slow link the camera picture no longer falls further and further behind (ten seconds and more on a phone over mobile data): the cockpit sends a frame only while two at most are on the way, sends them at half the size while frames take over 0.6 s, and the top bar says how old the picture on the page is, in red past a second ([docs/remote.md](docs/remote.md#on-a-slow-link)).
- Stopped with SIGTERM or Ctrl+C, the cockpit now ends its background loops and the cloudflared it started; before, uvicorn ended the process first and cloudflared kept running.
- The server starts without the optional `people` extra (OpenCV); before, a plain install stopped on start.

## [0.1.0] - 2026-12-15

The first release: a browser console for driving and running mobile robots.

### Robots

- Kachaka, through its official API.
- Any ROS 2 robot with Nav2 (tested on Isaac Sim's Nova Carter).
- A built-in simulated robot, to try everything without hardware.
- One adapter class to add your own robot; the UI shows only what the robot supports.

### Driving

- Windshield view: front camera with the predicted path drawn on the floor, distance marks, and people boxed.
- Keyboard, on-screen keys and a touch stick, with collision checks that predict where the body will sweep in the next second.
- Reversing with a rear camera view, capped in speed when the lidar cannot see behind.
- Map like car navigation: heading-up mini map, routes with distance and arrival time, click a spot on the floor in the camera to drive there.
- Keep-out zones drawn on the map, held by the cockpit's planner and drawn on the camera view; zones can hold after hours only.
- Emergency stop that anyone watching can press, latched until released twice.
- One driver at a time, with others watching.

### Running the robot without anyone at the controls

- Scheduled patrols: stops with what to check at each, a trial run, schedules, and records with photos, what was met on the way and a map replay.
- Coverage, history and what changed since earlier runs at the same time of day.
- Sentry after hours and guard at one place, with alerts to Discord for people, smoke and someone lying on the floor.
- Capture runs and capture plans for 3D reconstruction.
- Follow me, show someone the way, deliveries on a shelf, find a thing or a person.
- Return to the dock by itself at low battery.
- An agent API to review patrol runs.

### Around it

- Health history over a day, a week or a month.
- People masked in stored photos.
- Video over MJPEG, or WebRTC with the optional `webrtc` extra.
- Phone and tablet layout.
- English, Japanese and Traditional Chinese.
- Sign-in with a token, with trusted networks that need none.

[Unreleased]: https://github.com/yu-ken0207/amr-cockpit/compare/v0.5.1...HEAD
[0.5.1]: https://github.com/yu-ken0207/amr-cockpit/compare/v0.5.0...v0.5.1
[0.5.0]: https://github.com/yu-ken0207/amr-cockpit/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/yu-ken0207/amr-cockpit/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/yu-ken0207/amr-cockpit/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/yu-ken0207/amr-cockpit/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/yu-ken0207/amr-cockpit/releases/tag/v0.1.0
