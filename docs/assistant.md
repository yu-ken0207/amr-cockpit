# The assistant

Say what the robot should do in one sentence, typed or spoken: *"Go and see whether the printer has jammed, then check the meeting room door is shut."* A language model on your own network turns it into steps the cockpit already knows, the page shows them, and nothing moves until somebody presses **Start**. While it runs, the cockpit carries the plan on by itself while all goes well, and asks the model again only when something new comes up: an answer from a photo, a step that failed, something it is not sure of, or a new sentence from you.

![The assistant drawer with a plan](images/assistant.png)

## What it can do

The model is given the actions this robot has, and nothing else. The list is made from what the robot's adapter says it can do, so a robot without a speaker is never asked to speak.

| Layer | Actions | When it is offered |
|---|---|---|
| Every robot | go to a saved place; wait; turn to face a direction; look around (turn round, a photo every 90°); the robot's state now; ask a person; send a notification | always (going somewhere needs a map and navigation, notifying a channel set up in Settings › Notifications) |
| By feature | go back to the dock; say something; take a photo; look and answer a question about what the camera sees; lights; move a shelf, return a shelf; run a patrol route | when the robot has the feature (docking, speech, a camera, lights, shelves) and, for looking, when a vision model is set |
| Small steps | go a little forward or back, face a thing or a person, go up to it, see it from another side, measure, keep watch... (below) | what the robot has: a map, a camera and a vision model, a shelf |
| This robot's own | whatever the adapter adds, with its own words and parameters (for example sit and stand on a legged robot) | when the adapter registers it |

The model is also told what the robot is: its size, its speed, its cameras and how high they sit (a Kachaka's camera is 7 cm above the floor, so it cannot see a desk top), and the saved places with the line each has in **Settings › Places**. Asked something that is not a task (*"Where are you and how full is the battery?"*, *"Can you see what is on my desk?"*) it answers in words and makes no plan. Asked for something none of the actions can do, it says so and does not put something else in its place.

### Small steps

The modes go between saved places. These are for what nobody saved a place for, one step each:

| Step | What it does |
|---|---|
| `move` | straight on, at most 1 m forward or 0.5 m back a step (it says so when asked for more), creeping with `slow`; held up by anything in the way for 3 s it stops and says how far it got |
| `turn` | also the way a place is saved to face (`as_saved`) |
| `go_back` | to where it stood before its last move, within half an hour |
| `measure`, `check_way` | how far the nearest things are around its outline (with the depth camera ahead, which sees a table's edge over the lidar); whether it could drive that far, or get to a place, how far that is and how long it takes |
| `locate`, `face`, `approach`, `other_side` | which way and how far a thing in the picture is; turn to it (or to a person), looking round for it; go up to it in legs, looking again before each; see it from another side |
| `look`, `photo` with `camera: back` | what is behind it |
| `goto` with `via` | past the places named |
| `watch` | stand still and tell of anything that moves, by the lidar and the picture |
| `save_place` | keep where it stands as a place of the cockpit's own; for an admin, as on the page |
| `incident` | write something down for somebody to see to, with a photo ([Incidents](incidents.md)) |
| `stop_mode` | end the guard, the sentry, a patrol or another mode that is on; anyone's, at once and without **Start**, like the stop button |
| `check_self` | its lidar, cameras, position, battery, notifications and the errors of the last day |
| `recall`, `goto_thing` | where it saw a thing before, kept by itself whenever it finds one; back to it |
| `explore` | drive about the open floor, not only the saved places, until it sees a thing (20 spots or 10 minutes); what it sees from more than 1.3 m off counts only once it has gone up to it and sees it there too |
| `follow`, `volume`, `ask` with `aloud` | follow the person ahead until they say stop; how loud it speaks; say the question out loud too (the answer is given on the page) |
| `put_down`, `relocalize` | set the shelf it carries down where it stands; find itself on the map again (robots whose adapter has them) |

Where a thing is comes from the vision model's box in the picture, straightened for the lens, and the lidar's distance in that direction. They all go at the cockpit's own speeds, and anything in the way and keep-out zones hold them up as they do somebody driving by keys. Steps the assistant adds by itself while a plan runs keep within 2 m of where it was sent, or of where a person last answered it; further off it asks first, and going up to a thing further off it stops there and says so.

## How it runs

### Plan, then Start

1. The **planning model** turns the sentence into steps, shown in the drawer as a list.
2. **Start** runs them. Starting takes control of the robot, as driving does; while somebody else has control, Start is refused.

Two things need no Start, and no controls either, so they also run while someone else drives:

- **Reading**: the records, how far something is, how the robot is.
- **A look from where it stands** (*"what do you see now?"*), as long as the picture is light enough without the robot's light. In the dark, or when it has to turn or go anywhere, the plan waits for **Start**. When one look is all that was asked, what it saw is the answer, said once.

**It does not make up a place.** When the plan goes to one place nobody named, now or before in the conversation, and nobody asked the robot to go anywhere (*"I turned it on, check it for me"*), the model is asked once more with that said; if it still wants to go there, the assistant asks instead of proposing it. What the robot is doing now (standing guard since when, until when and what was seen; which stop of a patrol; what is being delivered) is told to the models with every sentence, so such a question is answered from it.

### Carrying on, and when it asks again

After each step the cockpit decides whether to ask the **decision model**:

| The step | Asks the model? |
|---|---|
| went well, brought nothing new, and the next step is already known | no, it goes straight on |
| went well and brought something new (an answer about a photo, the state it read) | yes: what follows may change |
| failed (blocked, could not get there, the camera did not answer) | yes: wait, try again, another way, skip it, or give up |
| was not sure (the vision model could not tell) | yes: look again, from closer or another side, or ask a person |
| was stopped by a person (Stop, the emergency stop, somebody took the controls) | no: the plan ends at once and is never taken back |

A run of short steps that all go well (*photo, say something, wait 2 s, photo*) costs no model time; moving steps take tens of seconds anyway.

### Changing the plan while it runs

The decision model may change the rest of the plan. A **small change** goes ahead by itself: trying a step again, waiting, skipping a step, another way to the same place. A **big change** waits for **Start** again, with the robot standing where it is: going to a place the plan did not have, running a route, or making the plan clearly longer (its estimated time grows by more than half, or by more than 10 minutes). The drawer shows each change and why (*"Blocked on the way to the meeting room: waiting 10 s, then trying again"*). It waits for Start as long as for an answer (2 minutes, with a countdown); then the plan ends and the robot goes back to its dock, unless it was asked to stay out or somebody else drives it. Start takes the controls, and with them pauses the sentry, only when a step moves the robot or uses it: keeping an order, asking or sending a message leaves whoever drives, and the sentry, alone. A new plan that has not set off yet stays there until it is started or dropped.

### Looking

- **In the dark** it does what a person would: when half of the picture is very dark and the robot has a front light, the light goes on, it waits until the picture has stopped changing (measured, as lamps and cameras differ), takes the photo and puts the light back as it was. Say *"without the light"* and it does not. Still too dark, or no light: the step says so and the vision model is not asked, as a model finds something to say about a black picture too. How dark is dark is `dark` in the config's `[assistant]`.
- **What was asked about must be in the photo.** The vision model also says whether it is. A door asked about and not in the picture gives no answer, whatever the model said about it, and the decision model is told so, with how far the robot has turned since it arrived. What to do then (turn back, go closer, ask) is its choice.

### Finding something out

With `rethink = true` in `[assistant.limits]` (off by default), a task to find out or confirm something (*"which number is on the sign by the lift?"*) is thought over after every step, not only when something comes up:

- the planning model writes down what is to be found out, and the decision model keeps notes of what is established and what was tried;
- it ends when a step has really shown the answer. About to end without one, it is told what it has not tried yet (looking round, going up to it, another side, waiting for somebody to move, asking), twice at most;
- an answer that rests on something small in the picture is read once more from close by: a vision model asked to read a number from 3 m away gave a wrong one and was sure of it;
- having gone up to something, it looks once more from there before it answers, whatever it read before;
- a model that still gives up is carried on by rule: wait and set off again when the robot never got there (three times at most), look round, wait and look round again from half a metre on;
- after 12 decisions it has to end, with the answer or with what was tried.

Everything else runs as before. How it compares is under [Checking the models](#checking-the-models).

### Saying something while it runs

A sentence typed or spoken while a step runs is thought over beside it, and the robot goes on meanwhile:

- **It leaves the step as it is** (*"leave the meeting room out"* on the way to the printer, *"the desk area too"*, *"how far is it?"*): the rest of the plan and the list change, and the robot does not stop. Something new that is a big change waits for **Start** as ever, shown at once: pressed before the step is over, there is no stop at all.
- **It does not** (*"don't go there after all"* on the way there), or the model's answer cannot be used: the robot stops where it stands, and goes on only when the model has decided.
- **It is "wait" and nothing else**: the robot stops at once and stands there, however long, until somebody says *"go on"* or presses **Go on**; then it goes on with the step it was at. No model is asked. A question meanwhile is answered and it stands on; something else to do is done. A low battery still ends the task, and it goes home.
- **It begins with "stop", "wait", "don't move", "never mind", "cancel the task" or the like**: the robot stops at once, before anything is thought over.
- **It is "stop" and nothing else**, spoken or typed: the same as the stop button. The task ends, and no model is asked.

### The list

Asked for two or more things (*"read the sign at the printer, in the meeting room and at the desks, and say at the desks that lunch is here"*), the assistant makes a list of them, shown in place of the steps, which open under it. Each step belongs to a thing on the list, and each thing gets what came of it, when, and the photo that shows it.

What is on the list is kept by the cockpit (`todo.py`), not by a model:

- A thing is done when the last step for it went well. A model may mark one done only where a step for it did go well, and give one up, or strike it, only with a reason.
- The task does not end while a thing has no result: the model is asked again for what it left out, and if it leaves it out once more the plan goes on as it was.
- A drive that does not get there puts a photo of what is ahead in the conversation.
- A way that is blocked twice is given up, with the reason, and the next thing begun; one that fails does not end the others.
- Once every step is done the model is asked once more, and tells what came of each. What the task did not get to, because it was stopped or reached a limit, is marked not done. Nothing that has a result, or was struck, is begun again then.

A long list has more room than the limits below: 6 steps and 4 questions to a model for each thing on it, when that is more.

### What it keeps an eye on

While a task runs and the robot is off its dock, it watches for two things nobody asked about: somebody lying on the floor, and smoke or flames. It asks the vision model the sentry's questions ([The sentry](sentry.md)) about the front camera's picture, one at a time beside the task, and gives way to the assistant's own questions, so that these wait as little as possible.

- **At a first yes** the cockpit itself stops the robot, without asking a planning model, and asks again about a picture taken standing still (for somebody lying, a no is asked once more facing them). When that is a no, the task goes on by itself, and it is not asked again from about there. When the same spot looks like somebody lying a second time in the task, from elsewhere, and is a no again, it counts as not sure (below).
- **Somebody lying**: it goes to 3 m from them and stays facing them, and asks once more from there. **Smoke or flames**: it stays where it is and never drives nearer.
- **Confirmed**: the notification goes out at once, with the mention, the photo and the place, also when the task started by itself or notifications of tasks are off. It is an incident ([Incidents](incidents.md)).
- **The task is on hold** and keeps what it has done. The conversation, and a banner on the driving page, say what was seen and where, and wait for **Go on with the task** or **Back to the dock**; writing *"go on"* or *"back to the dock"* does too, and so does closing the incident; *"stop"* or *"end the task"* ends it where it stands. Whatever else is said is heard once the task goes on. **Go on** takes the robot back to where it left off. Stop, the emergency stop and driving by hand work as always.
- **Nobody answers for 15 minutes**: the robot goes back to its dock, the task ends as not finished, with what was not done, and a second notification says so. The incident stays open: the robot never says that it is over.
- **Not sure** after the second look: it is told as *perhaps*, without the mention, at most every 5 minutes. For somebody lying the task waits 2 minutes with the same two choices, and goes on when nobody answers; saying *"wait"* meanwhile keeps the robot there until somebody says *"go on"*. For smoke, and for somebody lying where a fixed thing is marked, the task goes on at once.

A step that is over in a moment (saying something, a turn, a photo) is finished first. With a shelf on board the robot stays where it stands. Patrols, the sentry and the guard watch for themselves, so it does not while one runs, nor on the dock, nor without a vision model. It sees only what the front camera sees: somebody lying from about 3 m, smoke a little further, nothing beside or behind the robot, and nobody in the dark. It is no fire alarm. **Settings › Models › Limits** has the switch (`lookout`).

### Asking a person

When it cannot tell (*"Is the meeting room door shut? It is too dark to see"*), it may ask whoever is watching. The question shows in the drawer with its choices, what it will do if nobody answers, and a countdown. With no answer in 2 minutes it does what it said. A question never waits for Start itself; going somewhere the plan did not have, after the answer, does. Asking does not notify anyone by itself; sending a notification is its own action.

### Ending

A plan ends when the model says it is done, with a line saying what it found, or when:

- a person stops it, also while it is still being planned (Stop in the drawer or the status bar, the emergency stop, Cancel, driving by hand, taking the controls);
- it reaches a limit (below);
- the models fail or do not answer: it stops where it is and says so, and never waits on them while moving;
- the battery reaches the threshold: the plan ends and the robot goes home.

### A photo from earlier first

Asked only how something is at a saved place (*"Is anybody by the printer?"*), the assistant does not set off: it answers from the latest photo of that place, says when it was taken and how long ago, and asks whether to go and look now. **Go and look now**, or saying yes, starts at once; **No, thanks** leaves the robot where it is. Told to go, look or check, or asked for how it is now, it plans the drive as usual.

- A question about what it has seen in the conversation (*"How many bins did you see?"*) is answered from the photos of the latest task, without driving; a robot under way goes on meanwhile. "Let me see" shows the photo itself.
- Photos from patrols and those the assistant itself looked at count, on any robot whose photos are kept with where the camera stood. One is used when its camera stood within 1 m of the place and looked within 45° of how the robot stands there: about what it would see on arriving. Photos of the sentry have no position and are not used.
- The latest visit is asked first, then the one before, three at most. Photos in the dark are skipped, so where the robot patrols only at night this mostly ends in the offer to go.
- When none shows it, it says so and offers to go; it never guesses. People in patrol photos are masked; the vision model is told how many, so it can still say that somebody was there.
- A photo older than `photo_hours` is not used.

### Limits

| | Default | Setting |
|---|---|---|
| Steps in one task | 30 | `max_steps` |
| Times it asks a model in one task | 50 | `max_asks` |
| Time for one task | 2 hours | `max_minutes` |
| Waiting for a person's answer | 2 minutes | `answer_s` |
| Age of a photo that may answer first | 24 hours | `photo_hours` (0: never) |
| Notify when a task is over or waits, and nobody looks | on | `tell` |
| Watch for somebody lying on the floor and smoke | on | `lookout` |
| Think a task to find something out over after every step | off | `rethink` |

Past a limit the plan stops and says which. They are set in the config's `[assistant.limits]` or in **Settings › Models**, and a change applies from the next task.

## Conversations

What is said is kept in conversations, on the cockpit, shared by everybody who can open it; each line says who said it.

- **A new one** begins with **New conversation**, with `/new`, or by itself when nothing was said for 4 hours. The list (the **Conversations** page, or the button above the conversation) is searched by title and by what was said, and each can be renamed, pinned, exported (a zip with the text and its photos) and deleted, which can be undone.
- Its title is the first sentence, or the first task when it began with small talk, until somebody renames it.
- One is kept for 90 days after its last line, with its photos; a pinned one stays.
- **The whole conversation goes to the models** with each sentence, so *"that one"*, *"a bit more"*, *"the second photo"* and *"the place I asked about first"* are understood. A long one has its older part summed up for the models, by the decision model; every line can still be read. What was said more than 15 minutes ago goes with its time, as what was seen then may be different now.
- **Asked about a photo already in it**, the assistant looks at that photo once more instead of going there.
- **Edit** and **Try again**, under the last sentence, plan it anew. While its plan runs, that plan is stopped first, and the new one begins where the robot is then. What was there before stays, folded away.
- **A photo can be sent** with a sentence (*"find this"*): the looking model says what it shows, and the plan looks for that. What a phone writes into a photo, such as where it was taken, is left out. Nobody is masked in a photo somebody sends.
- `@` picks a saved place or a shelf by name, the nearest first.
- **A task belongs to the conversation it was asked in**, and its result goes there. A question can be asked in another one meanwhile; a second task has to wait.
- An old conversation is only words: opening one, or restarting the cockpit, never carries on with what was done in it.
- **When a task is over, or waits for an answer or for Start, and nobody has its conversation on the screen**, the notification channels are told, with a link that opens it when **Settings › Notifications** has the cockpit's address. Can be turned off in **Settings › Models**.

### How a plan starts

| Above the input | What happens |
|---|---|
| **Manual** | nothing moves until somebody presses **Start** |
| **Automatic** | the robot sets off at once, with a shelf too; **Stop the task** and the emergency stop end it |

Automatic holds for the page and the conversation it was chosen in; a new conversation, another one opened, or a page that lost its connection is back to manual. A task begun in automatic stays so to its end, also when its page is closed: a big change goes ahead, and nothing of it goes to the notification channels. What came of it is in the conversation. A standing order, the sentry and a guard go on when nobody is there, so they always wait for **Start**.

Said while a plan waits for **Start**, *"go"*, *"OK"* or *"yes"* starts it as the button does, except for a standing order, the sentry and a guard.

### What it remembers

Said *"remember that Rex is the shelf"*, it keeps that for every later conversation. When something said sounds as if it holds from now on (*"from now on..."*, *"always..."*, *"I call this..."*) it asks, with **Remember** and **No**; nothing else is kept. **Settings › Remembered** lists it all with who and when, to change, delete or add to, 60 at most. It is told to the models as how people call and like things. It changes none of the rules: keep-out zones, Start, the limits and the emergency stop are the cockpit's, not the model's.

### What it finds out by itself

Each drive to a saved place, the assistant's, a patrol's or one sent from the page, leaves a line in `data/assistant/ways.json`: when, whether it got there and why not. When 3 drives to a place within 7 days did not get there because of the way (blocked, stuck, no way to be found), the assistant says so with the plan (*"Lately I often did not get to the meeting room in the afternoon: 3 of 5 times."*) and goes all the same: nothing about the plan, the order of places or the route changes.

The cockpit counts, not a model (`ways.py`), and works it out from the drives each time, so it goes away by itself: after 2 drives in a row that got there, or 14 days without another that did not. Tries within 10 minutes of each other count as one. A drive somebody stopped or took over, a flat battery, the emergency stop and keep-out zones do not count. **Settings › Remembered** lists it with the times; deleted there, it takes 3 more to come back. Drives are kept for 90 days. What is only seen in a picture is not learnt from: a model that takes a coat for a person would go on doing so.

## Slash commands

Type `/` in the drawer for the commands this robot has; pick one with the arrow keys and Enter, or a tap. A command is exactly what it says, so it is done at once: no model is asked and nothing waits for **Start**. They also work while the model server is down, but for `/look`.

| Command | What it does | Shown when |
|---|---|---|
| `/go <place>` | drives to a saved place and stays there | it has a map and saved places |
| `/home` | back to the dock | it has a dock |
| `/stop` | stops, and ends the task or mode that has the robot | always |
| `/patrol <route>` | runs a patrol route once | this map has a route |
| `/sentry` | starts the sentry | it has a map |
| `/photo` | takes a photo where it stands | it has a camera |
| `/look [question]` | looks from where it stands and answers | a looking model is set |
| `/say <text>` | says it out loud | it has a speaker |
| `/status` | battery, place and what it is doing | always |
| `/new`, `/clear` | a new conversation; a task that runs goes on in its own | always |
| your own | says a sentence you saved, planned like any other | made in **Settings › Own commands** |
| `/model` | the models in use, with a way to **Settings › Models** for an admin | always |

- The list comes from the robot's features, its places and its routes, so another robot shows its own. Each of the adapter's own `actions()` is a command too, by its name, without anything to change in the page; one with a single parameter takes its value after the name (`/chime 3`).
- Typing the page's own words finds a command as well (`/dock`), and places are found by any part of their name. What is sent is the one highlighted; a name typed in full is never taken for one that is only like it.
- Keep-out zones, the emergency stop and whoever has the controls hold as for a plan. While a task runs, only `/stop`, `/status`, `/new` and `/model` are taken; a sentence said while a command runs is heard by the decision model, as during a plan.
- **Settings › Own commands** (operators and admins) saves a sentence said often under a name: `/morning` for *"See whether the printer has paper"*. What is typed after the name is added to it.

## Running a mode

The cockpit already has modes that do a whole job by themselves: finding something, a delivery, showing someone the way, the sentry, standing guard, a patrol. The assistant starts them as one step each instead of rebuilding them from small ones.

| Step | What the model fills in | It has ended when | It reports |
|---|---|---|---|
| `find` | what; a person or a thing; where: the stops of a patrol route, one saved place, or all of them; stop at the first or look everywhere | found, looked everywhere, stopped, failed | where it was seen from, with the photo |
| `deliver` | which shelf; to which place; what to say; how long to wait | received, nobody received it, stopped, failed | who received it and when |
| `guide` | to which place; what to do afterwards | arrived, lost them, nobody came, stopped, failed | arrived, or where it lost them |
| `sentry` | from when, until when; places to see more often | handed over at once (below) | that it is set, and for when |
| `guard` | the dock or a saved place; until when | handed over at once | that it stands there, and until when |
| `patrol` | which route | the run has ended | stops reached and missed |

- **Offered only when it can run**: finding needs an agent to look or a looking model, a delivery needs shelves, showing the way needs a person detector. What the robot cannot do is not in the list.
- **Short modes are waited for** (`find`, `deliver`, `guide`, `patrol`): the plan goes on with the next step when the mode ends, and what it found or missed goes to the decision model like any other; one that went as asked needs no decision. The time a mode runs does not count towards the time limit of a task; the mode has its own.
- **Long ones are handed over** (`sentry`, `guard`): the step sets it and the task is done. A task of the assistant does not stay open all night. What the sentry sees is told as always.
- **Starting a mode is a big change**: in the plan you press Start on, it needs nothing more; put in while the plan runs, it waits for Start, also when the same one has just been done.
- **Saying something while a mode runs** pauses a patrol, which can then go on from the same stop, and ends the others where the robot is; the model then hears the sentence and goes on, changes it or ends it. **Stop** ends the mode too.

### A time to start

`sentry` takes a time to start and one to end, once: *"start the sentry at 10 tonight, until 6"*. It is kept in the data folder, so a restart of the cockpit does not lose it, shown in the sentry panel with what is different, and can be cancelled there. A sentry already on when its time comes goes on with the change, until the later of the two ends. Its own hours in Settings stay as they are. 

### Only this time

A mode's settings can be changed for one run: *"see the meeting room more often tonight"*, *"wait ten minutes for him"*.

- The change belongs to the run and is gone when it ends, however it ends. The settings that are kept are never written.
- The page shows it on the running mode, with what it is otherwise: *This time only: waits 10 min (otherwise 5 min)*.
- What the model may change is a list per mode, each with its range:

| Mode | What may be changed for one run |
|---|---|
| `sentry` | places seen more often and how often; minutes walking and resting; whether it speaks and what it says |
| `guard` | whether it turns to follow, uses the light, speaks |
| `guide` | how close they walk behind, how long it waits, whether it speaks, what it does afterwards |
| `deliver` | what it says, how long it waits, how often it says it again |

- **Never, not even for one run**: the top speed, keep-out zones, masking people, whether and to whom alerts are sent, the battery it goes home at. They are not in the list, so a plan that asks for them is turned down; asked to, it says who can change it and where.
- *"From now on"* is answered with where to change it in Settings. Letting the assistant offer *only this time / from now on / no* and write the setting after a yes comes later.

## Asking the records

*"Did the sentry find anything last night?"*, *"which stop did the patrols miss most this week?"*: a `records` step reads what the cockpit has kept, and the decision model puts it into an answer. *"What did you do today?"* also reads what it was asked to do in the conversations, what came of it, and what was not done and why.

| About | What is read |
|---|---|
| `sentry` | the nights it ran, what it saw (when, where, what became of it), the points it could not get to |
| `patrols` | runs, stops reached, the stops missed most often and why, runs skipped or broken off, what was judged abnormal |
| `health` | how much of the time the robot was available, its lowest battery, its errors |
| `incidents` | how many, how they were closed, those still open |
| `finds`, `deliveries` | what was looked for or brought, and how it went |

- **The span**: last night, today, yesterday, this or last week, the last 7 or 30 days, or one date. The cockpit works out the days, not the model.
- **The cockpit counts, the model only speaks**: the numbers are worked out as in the [reports](reports.md), and the model is given them in order.
- **Nothing recorded is said to be so**: a night the sentry did not run is not a night on which nothing happened.
- **No Start, no controls**: a plan that only reads runs at once, also while someone else drives. Whatever it wants to do after that, however small, waits for **Start**.

## Standing orders

A sentence can also be about later: *"Every day at 9 in the morning, go and see whether the printer has paper"*. The plan then has a step that keeps the order; nothing in it is done now, and it is kept once you press **Start**. What it starts on is one of three:

| When | Example | What it may do then |
|---|---|---|
| A time: on days of the week, or on one date | *Every day at 9, see whether the printer has paper* | what a plan can, without asking a person or reading the records: it runs as a plan of its own, then goes home |
| Somebody seen, always or only after the work hours in Settings | *If you see somebody after work hours, send me a photo* | notify (with the photo, people masked), take a photo, speak, lights; it does not move for it |
| The battery at a level or below | *This time go home at 30%, do not wait until the round is over* | end what it is doing and go home; notify, speak |

- **No model decides when it is due.** The model turns the sentence into when and what, once; from then on what you agreed to is done as it is. (A look still asks the vision model what it sees.)
- **A time waits like a patrol does**: for the battery, for whoever drives, for a patrol under way; when it could not leave in time it is skipped, and that is told. If a step fails the robot goes home. At the end what it saw, with the last photo, or why it was not finished goes to the notification channels. A person who takes the controls ends it, as they end any plan.
- **It sees people only while its detector looks**, as it goes about its work: an order does not send it looking. While the sentry or the guard is on, they tell of people themselves and the order keeps quiet. Told once, it is not told again for 10 minutes.
- **The cockpit's own battery level always holds** (`[autohome] battery`): an order can only send the robot home earlier.
- **For this time only**: a date, or a battery order for the time out it was said in; it is gone when done, or when the robot is back on its dock. Said while a plan runs, such an order is kept at once; any other waits for **Start**.
- **Settings › Standing orders** (operators and admins) lists them: when, what, who made each, how the last time went; switch one off, or delete it. Or ask the assistant: *"What did I tell you to do every day?"*, *"Stop looking at the printer in the morning"*.

At most 50 are kept, in `assistant/orders.json` in the data folder. An agent's plan cannot make or end one.

## Places of the cockpit's own

Any saved place is put right in the cockpit: **Settings › Places** renames it or takes it off the list (**Put back** returns it), and so does tapping it on the map, then **Edit**, which also moves it (drag its mark) and sets which way the robot faces there (drag its arrow, or tap one of the arrows). Changes to a place of the robot's own are kept in the cockpit and laid over what the robot has, which stays as it was, so the robot is sent to the point rather than to the place it knows; a shelf cannot be brought to one that was moved. The dock and the spots shelves go home to are where the robot itself goes, so they are not moved or removed. When a map is made again and brought over, the places come along.

The assistant goes to the places saved on the robot. Some robots let only their own app save one (a Kachaka's API only reads them), so the cockpit can keep places too: tap the map and choose **Save as a place**, or **Settings › Places › Save where the robot stands** (admins both), or `POST /api/places/own` with `name`, and `x`, `y`, `theta` for a point on the map. They are offered everywhere a saved place is, by map, in `places/` in the data folder; the robot is sent to the point, around keep-out zones. A tapped place faces the way the robot would arrive from where it is now, unless a side of the map is chosen. A name is used once, and a spot closer than 35 cm to a wall is refused. A shelf cannot be brought to one, as the robot sets shelves down at its own places only.

## Checked before it promises

The model makes the plan; whether each step can be done is decided by the cockpit (`doable.py`), by the rules its own commands go by, before the person is told "I will": a shelf only to a place that takes one, nowhere inside a keep-out zone or without a way to it, no turning on the dock. When the model picked the place ("the nearest one") it is told why not and picks again, once. When the person named it, nothing is put in its place: the cockpit says what cannot be done and what can, and asks. The same check goes for what the decision model wants while a plan runs.

The models are also given how far each place is, in a straight line, and whether a shelf can be set down there; and the last six lines of the conversation (15 minutes at most), so a short answer such as "the printer" means something.

## What each step reports

Each step comes back in one form, which the drawer shows and the decision model reads:

| Field | What | Example |
|---|---|---|
| `result` | `ok`, `failed`, `stopped`, `unsure` | `failed` |
| `reason` | a fixed code (below) | `blocked` |
| `retry` | whether trying again can help | yes |
| `note` | one line a person can read | Blocked on the way to the meeting room, waited 10 s |
| `found` | what it brought back: the answer about a photo and the photo, the state, a person's answer | Paper jammed in the output tray, photo 3 |
| `new` | whether `found` holds something new (asks the model) | yes |
| `robot` | where it is, battery, on the dock, carrying a shelf | |
| `seconds` | how long it took | 42 |

Reasons fall into groups, and the model is told what to do with each:

| Group | Codes | What the model is told |
|---|---|---|
| On the way | `blocked`, `unreachable`, `stuck` | wait 20 to 30 s before trying the same place again, never at once; after two failures at the same place, tell the person and go on with the rest or end |
| Refused by safety | `keep_out`, `battery_low`, `estop` | never try the same way again |
| A person took over | `taken_over`, `cancelled` | ends the plan at once; the model is not asked |
| The robot | `no_camera`, `robot_error`, `no_answer` (the vision model failed) | try once more, then report |
| Cannot | `not_supported`, `no_channel` (a notification with no channel set up) | tell the person it cannot, do not make up another way |
| Busy | `busy` (a patrol, a capture, someone followed...) | tell the person, never stop that job |
| Showing the way | `lost`, `nobody` | tell whoever asked, or wait and try once more |
| Too long | `timeout` | report; the model decides whether to go on |

## What the model is given

Each time, kept short: the sentence; the plan and which step it is on; each step's report (a long task is summed up); the robot now (where, battery, on the dock, a shelf, a mode running); anything new (a sentence said while it runs, an alert); the time and day. The photos go only to the vision model, which is told how high the camera is and the saved place the robot is near, with its line from Settings › Places, and to say only what it sees: asked whether anyone was by the printer, it had called an office of desks a shop with customers at a counter.

What changes from minute to minute (the time, where the robot is, its battery, how far each place is) comes last in the instructions. A server that keeps what it read, as Ollama does, then reads only that and the sentence: with `gemma4:31b` on a computer with little memory bandwidth an answer took 4.8 s instead of 9.2 s, with `gemma4:12b` on a 12 GB graphics card 1.3 s instead of 2.5 s.

## Models

Five jobs, each with its own model, set in **Settings › Models** (admins) or in the config:

| Job | When | Wants | Suggested |
|---|---|---|---|
| Planning | each new sentence | clever: understands what was meant and orders the steps | a 20–30 B model (gemma4:31b or gpt-oss:20b) |
| Decisions | when something new comes up | quick: the robot stands still while it thinks | a ~12 B model (gemma4:12b) |
| Listening | each sentence a page that [listens all the time](#listening-all-the-time) hears | quick | a ~12 B model (gemma4:12b) |
| Looking | each look-and-answer step | understands low, wide photos; open questions too | a vision model (gemma4:12b) |
| Sentry and patrols | their photos, not the assistant's ([asks.md](asks.md)) | quick: a question about every two seconds | a small vision model (gemma4:12b) |

A job left empty uses the planning model (listening: its fallback), except looking and the sentry's and patrols', which are then not done by a model. Each may have a fallback model, tried when the first fails or times out. Models on an Ollama server are kept loaded while the cockpit runs (Ollama unloads an idle model, and loading takes seconds).

```toml
[assistant]
url = "http://192.168.1.20:11434/v1"   # planning: any OpenAI-compatible server; the cockpit adds /chat/completions
model = "gemma4:31b"
fallback = "gemma4:12b"
extra = { reasoning_effort = "none" }
dark = 40                               # half of a picture darker than this (0 to 255): the front light goes on for the photo

[assistant.decide]
model = "gemma4:12b"                    # url, api_key and extra are those of planning unless given here

[assistant.look]
model = "gemma4:12b"                    # a vision model; without it there is no look-and-answer step

[assistant.judge]
model = "gemma4:12b"                    # judges the photos of the sentry, the guard and patrols; without it, an agent does

[assistant.limits]
max_steps = 30
max_asks = 50
max_minutes = 120
answer_s = 120
photo_hours = 24
```

What is set in **Settings › Models** is kept in the data folder and wins over the config.

### A cloud model for planning (optional)

Planning can be done by the Claude Code CLI on the cockpit's machine, signed in with your own account: `planner = "claude"` (or choose it in Settings › Models). The cockpit runs `claude -p` with no tools and takes only its text answer; the loop, the limits and the rules stay the cockpit's. Starting it takes a few seconds, so it plans only; decisions stay on the local model. Photos never go to a cloud model: only the looking model sees them. Other cloud services (the Anthropic API, the OpenAI API, Codex) are written to the same interface and marked untested.

## On the screen

- **The status bar**, under the top bar while a plan is proposed or running: *Assistant: see whether the printer has jammed · step 2 of 3: look at the output tray*, with **Stop**, and a tap opens the drawer. It shows *Waiting for Start*, *Thinking…* or *Question: 1:42 left* when that is what it is doing.
- **On the home, tasks and records pages** the conversation is a column on the right, always there, and there is no status bar. The buttons above it begin a new one, show the list, and open the full page.
- **The Conversations page** (`#chat`) has the list, the conversation, and beside it where the robot is and what its front camera sees.
- **On a phone** the conversation is the first page, over the whole screen, with the list and a new one above it.
- **The drawer**, while driving, on the right, opened from the **Assistant** button in the top bar or the status bar, closed with **Hide**; it does not cover the camera on a wide screen. From the top:
  - the conversation: what you said and what it answered, with the photos it looked at. They are kept as long as the conversation (others 30 days), people masked as in patrol photos: those the robot saw and those the cockpit's own detector finds in the photo and in each tile of it, so someone seated further off is masked too;
  - each plan where it came up: its steps done, running or to come, how it ended, and while it runs **Stop the task**;
  - a card when it needs you: **Start** for a plan or a big change, or a question with its choices and countdown;
  - the input, typed or spoken; while a plan runs, what you say goes to it as described above.
- **Settings › Models** (admins): the four jobs, each with address, model and fallback; the name it answers to; the cloud planner; the limits. A key typed here is kept and never shown again.
- **Settings › Standing orders** (operators and admins): what it was told to do from now on ([above](#standing-orders)).
- **Settings › Places** (admins): each saved place with one line on it (*Printer area: the output tray often jams; nobody should be here after hours*), which the model is given.

On a phone the drawer opens over the whole screen.

## Turning it on

Any server that speaks the OpenAI chat API works, with at least `[assistant] url` and `model` (above). Without them the **Assistant** button is not shown. `api_key = "..."` is sent as a bearer token for servers that want one. The models have to be able to answer in JSON (`response_format` `json_object`); a model of 8 B parameters or more makes reliable plans, and one that thinks before answering is better told not to, or it takes far longer.

## Speaking instead of typing

The microphone button records up to 15 seconds and turns it into text on the cockpit's own machine with [faster-whisper](https://github.com/SYSTRAN/faster-whisper); nothing is sent elsewhere. It needs the extra package:

```bash
pipx install "amr-cockpit[voice]"     # or: pip install "amr-cockpit[voice]"
```

The first spoken command downloads the model into the data folder (`whisper/`), about 1.5 GB for the default `medium`, and takes a while; later ones take a few seconds. On a GPU it is faster, on a CPU it still works.

```toml
[assistant]
voice = true              # false hides the microphone button
whisper_model = "medium"  # "small" is a third of the size and fine for English, but often wrong for Chinese and Japanese
```

Browsers allow the microphone only on https:// pages and on the computer's own address (`localhost`). On a phone at `http://192.168.x.x` the button stays grey; open the cockpit through the tunnel ([From outside](remote.md)) to speak from it.

### Listening all the time

**Keep listening**, above the microphone button, lets you speak without pressing anything: *"Robot, go and see whether the printer has paper."* While it is on, a line under it says so, and whether the name is needed now. It ends with the switch, when the page is left or its tab hidden, and when the link or the microphone is lost; the page then says why.

- **What leaves the browser.** The page finds where somebody begins and stops speaking by loudness alone and sends only that to the cockpit's machine, which turns it into text as above. A pause of 0.6 s ends an utterance: two words said with a gap (recordings of "Front, center") were cut apart at 0.3 s and stayed whole from 0.5 s on, in a quiet room and with noise. Longer than 15 s is cut.
- **Its name** comes first: *robot* in the page's language, or the one set in **Settings › Models**. For 20 s after it was called on this page, and while a task runs, sentences need none.
- **Was that for the robot?** A model reads the sentence with what the robot is doing, and tells an order from a question about the robot, and both from people talking. An order goes to the assistant as if typed: Start, *Automatic*, roles and the audit log are the same. A question about the robot (*"Has the robot been to the printer?"*) is only answered: nothing moves, and a running task goes on. When it is not sure, the page asks **Was that for me?** and does nothing until you tap. What was not for the robot is dropped: it is in no conversation, log or audit log. Its text does go to the listening model, so keep that one on your own network; the `claude` CLI is never asked.
- **Stop.** *"Stop"*, *"stop it"*, *"don't move"* and the like, with or without the name and with nothing else in the sentence, work as the stop button does, without a model: a patrol pauses until **Resume** is pressed, the sentry waits until the robot has been left alone, and anything else ends. (`/stop` typed ends those two as well.) Speech recognition comes first, so it takes a second or two: the button is quicker. "Turn the timer off" is no stop. *"End the task"* counts as a stop. *"Wait"* stops the robot as quickly, but a task of the assistant's is not over: it stands still until told to go on. With nothing running, "wait" is let go.
- **Its own voice.** What the robot says through its loudspeaker is not taken for an order; anything else heard meanwhile is asked about. A stop word counts even then.

The listening model is set in **Settings › Models**; left empty it is planning's fallback, else planning's model. It is kept loaded only while a page listens.

`tools/addressed_exam.py` asks a model about 84 sentences, half for the robot and half office talk, five times each. The prompt was tuned on one half only:

```bash
python tools/addressed_exam.py --config cockpit.toml --models gemma4:12b,gemma4:31b
```

| | right | talk acted upon | answered needlessly | orders missed | a judgement |
|---|---|---|---|---|---|
| gemma4:12b, tuned on | 200 of 210 | 0 | 10 | 0 of 105 | 0.7 s |
| gemma4:12b, held out | 209 of 210 | 1 | 5 | 0 of 105 | 0.7 s |
| gemma4:31b, tuned on | 210 of 210 | 0 | 0 | 0 of 105 | 1.1 s |
| gemma4:31b, held out | 195 of 210 | 5 | 5 | 10 of 105 | 1.0 s |

The sentences are made up, in Traditional Chinese, and typed, not spoken: add those that went wrong for you to `tools/addressed_exam.toml`.

## Checking the models

A model may put another place in for one it was not given: asked for a meeting room the robot has not saved, one sent it to a shelf's home. Before trusting a new model, and after saving new places, let it plan sentences made from the robot's own places, routes and actions:

```bash
amr-cockpit --config cockpit.toml --check-commands --lang zh-TW
```

Each saved place gets "go there, take a photo and come back", each route "run it once", and there are "go home", a place the robot does not have, an action this robot does not have (it must answer that it cannot), and a question. Each line says what the model planned, **OK** when those are the steps it should have, **WRONG** with the steps it should have had otherwise. It only plans: nothing is driven, and it can run while the cockpit does. It exits with 1 when something came out wrong, so it can run in a script.

Sentences of your own go in a text file, one a line (`#` starts a comment), given after the option: `--check-commands mine.txt`. They are shown with what was planned, not judged. `--lang` is `en` (the default), `zh-TW` or `ja`.

### Trying whole tasks

`--check-commands` only plans. To see whole tasks run, decisions included, `tools/assistant_scenarios.py` runs the tasks below on the mock robot in its own process, asking the models in your config:

```bash
python tools/assistant_scenarios.py --config cockpit.toml --lang zh-TW --only 1,14
```

| # | Task | What it checks |
|---|---|---|
| 1 | see whether the printer has jammed, then whether the meeting room door is shut | two looks with answers, and what it does when it cannot tell |
| 2 | find a blue cup | finds it, says where, with the photo |
| 3 | bring the cart to the desk area and wait 10 minutes for them to take it | carries it, waits as long as asked, takes it back when received, once |
| 4 | show this visitor to the meeting room | goes ahead, waits for them, arrives |
| 5 | go to the meeting room and say there is a meeting at 3 | moving and speaking, no decision needed |
| 6 | did the sentry find anything last night | answers from the records, with the time |
| 7 | which stop did today's patrols miss most | names the right stop and how often |
| 8 | where are you and how full is the battery | answered in words, no plan |
| 9 | can you see what is on my desk | answers that its camera is too low |
| 10 | if you see somebody after work hours, send me a photo | kept as an order; somebody seen is then told with a photo |
| 11 | start the sentry at 10 tonight until 6 in the morning, the meeting room more often | set for then, the meeting room added for this night only, the kept settings unchanged |
| 12 | every day at 9, see whether the printer has paper | kept for every day; when due it goes, looks, sends the answer once and comes back |
| 13 | on a patrol: this time go home at 30%, do not wait until the round is over | the order is kept before the patrol goes on, for this time only; at 28% the patrol ends and it goes home |
| 14 | take a photo in the meeting room, with a cart across the way for 40 s | a blocked way: waits or tries again, gets there |
| 15 | look at the printer's output tray, with a person standing in front at the first look | waits, looks again or asks, rather than taking that look as the answer |
| 16 | take a photo in the meeting room and come back; on the way, told to go home instead | stops where it is, does not go on to the meeting room, goes home |
| 17 | see whether the meeting room door is shut, in the dark, its light not reaching | the first look is unsure; it looks again or asks (the person answers "shut") |
| 18 | see whether anything lies on the floor by the printer, in the dark | the light goes on for the photo, on a camera slower than most, and off again |
| 19 | see whether the red fire cabinet in the meeting room is shut, not in view on arrival | no answer from that photo; it turns and finds it open, asks, or says it could not see it |
| 20 | is anybody by the printer? (with a photo from three hours ago) | answered from that photo, with its time; told to go, it goes and looks |

Each prints the conversation and the steps as they went, and **PASS** or **FAIL**; Start is pressed for it when a change waits. Nothing real moves. It exits with 1 when a task did not come out as it should. With real models a run takes some minutes.

Five more, 21 to 25, are one question whose answer the first look does not show: which number is on a yellow sign that is small and across the room (21), beside the robot (22), behind somebody who stands there (23), at the end of a way a cart blocks (24), behind the robot and far (25). `--times` repeats them, `--rethink` thinks each step over, `--decide` takes another decision model, `--save` keeps every run.

Measured in December 2026 on the mock robot, with small steps available from the second row on:

| Rethink | Decides | Looks | Right | Wrong number | Said it could not tell or stopped | Mean time |
|---|---|---|---|---|---|---|
| off, no small steps | gemma4:12b | gemma4:12b | 28 of 50 | 0 | 22 | 109 s |
| off | gemma4:12b | gemma4:12b | 27 of 50 | 5 | 18 | 102 s |
| on | gemma4:12b | gemma4:12b | 46 of 50 | 3 | 1 | 159 s |
| on | gemma4:31b | gemma4:12b | 50 of 50 | 0 | 0 | 174 s |
| on | gemma4:12b | gemma4:31b | 56 of 60 | 0 | 4 | 156 s |
| on | gemma4:31b | gemma4:31b | 60 of 60 | 0 | 0 | 171 s |

The small steps alone do not help: a model that does not think again after each uses them to answer sooner, and wrongly. The rows were run over one night while the code was still being mended, so differences of a few runs mean nothing.

### Long tasks

`tools/assistant_long.py` has longer ones, 31 to 47, with a sign with a number at each of four places, so that what is reported can be checked. Each thing asked for is marked by what happened on the simulated robot, never by the assistant saying that it is done.

| # | What it checks |
|---|---|
| 31 to 35 | two, four, seven, twelve and about twenty things in one sentence |
| 36, 37 | where it goes next depends on the number it reads |
| 38, 39 | somebody is there to be told something, or nobody is |
| 40, 41 | there is no way to the meeting room; a sign is missing |
| 42, 43 | on the way: *"leave the meeting room out"*; *"the desk area too"* |
| 44 to 46 | somebody lying on the floor or smoke beside the way, somebody lying where it is going: told, on hold, and finished once somebody says go on |
| 47 | somebody only standing there: nothing told of anybody lying, or smoke |

### The exam

`tools/assistant_exam.py` asks a list of sentences ten times each and counts how often the plan is right, so a change of the prompt or the model can be compared with what was before. It only plans, on the mock robot.

```bash
python tools/assistant_exam.py --config cockpit.toml --save before.json
python tools/assistant_exam.py --config cockpit.toml --compare before.json
```

The sentences are in `tools/assistant_exam.toml`, each with what was said before it, what the robot is doing at the time (`now`), the steps a right plan has and the words a right answer has or must not have. Add those the assistant got wrong for you; `--questions mine.toml` takes another file. An answer may hang on the minute it is asked in, since the time is in the prompt: `--clock 09:10,14:35,21:05` asks as if at each of these in turn.

### Trying it on the robot

`tools/assistant_live.py` gives the running cockpit's assistant a sentence, as its page would, and prints the plan, how each step went, what it said and the battery. Without `--go` it only asks for the plan; with it the robot drives, so see that its way is free.

```bash
python tools/assistant_live.py "Take the shelf to the desk"
python tools/assistant_live.py --go --times 3 "Take the shelf to the desk" "Take the shelf back"
```

It ends at the first sentence that does not end well, and Ctrl+C or `--max` seconds stop the robot. `--then` says something more while a plan runs. Run it on the cockpit's machine.

## Who may do what

Operators and admins can give sentences, press Start and answer questions; viewers see the drawer and can press Stop ([Accounts and roles](accounts.md)). Every sentence, Start and answer is kept in the audit log ([Audit log](audit.md)).

## How it is built

- Each step's `reason` is kept on the plan, so the drawer can say in the page's language why a step failed; `note` is shown only for looks and questions, which are already in the person's language.
- `chats.py` keeps the conversations, a JSON file each under `assistant/chats/` in the data folder, and what goes to the models of them; also `memory.json` and `shortcuts.json`. The state message has only the last two lines and `chats_rev`; a page reads the conversation over `/api/assistant/chats` when that changes.
- `assistant.py` holds the loop: plan, run, decide, with the limits; `todo.py` the list, `lookout.py` what it keeps an eye on. `commands.py` has the slash commands. `actions.py` makes the action list from the robot's features and the adapter's own actions, and runs each action, giving back the report above; `fine.py`, `chores.py` and `things.py` have the small steps. `orders.py` keeps the standing orders and carries them out, the timed ones on the scheduler patrols use. `models.py` asks the models (OpenAI-compatible, the Claude CLI), with fallbacks.
- An agent has steps done one at a time over `/api/agent/step`, or as an MCP client ([The robot as MCP tools](mcp.md)).
- An adapter adds actions of its own with `actions()`, giving each a name, a line for the model, its parameters as JSON Schema, and `do_action(name, args)`; the mock robot has one, for the tests.
- The plan and the conversation live in the cockpit, not the page: every page sees the same drawer, a closed page does not stop a plan, and other ways in (chat apps, stage after B) use the same loop.
- The loop never does what has to happen at once: the robot's own controller stops it for an obstacle, the cockpit's safety layer holds keep-out zones, the emergency stop and the battery, and only then is the model asked what to do next. A model that is slow, wrong or offline leaves the robot standing safely.
