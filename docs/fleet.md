# Several robots

One cockpit can run several robots. Each keeps its whole page, with its cameras, map, patrols and settings, at `/r/<id>/`. The cockpit's own address shows them all on one map, gives tasks to the nearest free one, and keeps a queue of what none can take yet.

![All robots: three on one map, two tasks running and one waiting](images/fleet.png)

## Setting it up

List the robots under `[[robots]]` instead of `[robot]`. Each needs an `id` (lowercase letters, digits, `-` and `_`; it goes in its address), and takes the same settings as `[robot]`:

```toml
[[robots]]
id = "lobby"
name = "Lobby"
adapter = "kachaka"
kachaka = { host = "192.168.1.31" }

[[robots]]
id = "lab"
name = "Lab"
adapter = "kachaka"
kachaka = { host = "192.168.1.32" }
restarts = ["02:50", "03:20"]
```

The other sections (`[server]`, `[auth]`, `[autohome]`, `[assistant]`, `[tunnel]` and so on) are shared. So are accounts and sign-in, notification channels, the models that mask people and compare photos, and the tunnel. Each robot keeps its own data (places, keep-out zones, patrols, photos, drive records) in `robots/<id>/` under the data folder.

To try it without robots, run three simulated ones, each on its own dock:

```toml
[[robots]]
id = "a"

[[robots]]
id = "b"
mock = { dock = [3.3, 4.6, 1.57] }

[[robots]]
id = "c"
mock = { dock = [12.0, 8.0, 0.0] }
```

In a robot's own page, **‹ All robots** leads back. Settings › Robot does not change which robot it is; that is done in the config file.

## Stopping them all

**Stop all** at the top right is the emergency stop of every robot at once; anyone who can open the page may press it. A robot that could not be stopped is named. Each is released on its own page, so somebody looks at it before it moves again. Tasks still waiting go on once a robot is released: cancel those that should not.

Under the map, a card for each robot shows its front camera, what it is doing and its battery, with the way to its own page. A single robot is stopped there.

## Giving a task

A task is a place to go and what to do once there: stay, take a photo, or come back to the dock. Pick one of the reference robot's saved places, or click anywhere on the map.

- **The nearest robot that is free** goes, unless a robot is named. Nearest means the shortest way along its own map, not a straight line, so a robot behind a wall loses to one in the same room. A robot that has no way there is never chosen.
- A robot is **free** when it is online, not on a task or in another mode (patrol, sentry, guard, follow...), not driven by anybody, not stopped by the emergency stop, and has more battery than `[autohome] battery`.
- When no robot is free, or the one named is busy, the task **waits**. The queue is served oldest first as robots become free.
- A task runs on the robot as a plan ([The assistant](assistant.md)): its own page shows the steps, and the same things stop it. Somebody driving it by hand, the emergency stop, its own **Stop** or **Cancel**, and going home on low battery all end the task, and the page says why.
- **Cancel** on the fleet page takes a waiting task off the queue, or stops a running one where the robot stands.

Operators and admins give and cancel tasks; viewers watch ([Accounts and roles](accounts.md)).

## Lining up the maps

Each robot made its own map, with its own origin and heading. The first robot listed is the **reference**: its map is the one the fleet page shows, and the others are set onto it by hand.

Under **Line up the maps** (admins), pick a robot. Its map is drawn over the reference one, half see-through. Move it with the buttons (0.5 m or 5 cm, 5° or 0.5°) until the walls lie on top of each other, then **Save**. The robot's marker moves with it. Tasks are turned into each robot's own map with this, so a poor fit sends a robot to the wrong spot. Robots that share one map (made by one robot and copied to the others) need nothing.

## No traffic control

The cockpit does not plan the robots around each other. Each avoids the others the way it avoids people and chairs. When two stand within 1.2 m of each other, both with somewhere to go, and neither has moved for 30 seconds, the fleet page shows a red warning around them and a notification goes out once: they may be waiting for each other. Drive one out of the way, or cancel one of the tasks.

## What it does not do yet

- The twin features (`[sim2real]`) are for one robot.
- A robot is listed by hand: robots that come and go are not found on their own.
- Places are the reference robot's. A place saved on another robot is used from that robot's own page.
