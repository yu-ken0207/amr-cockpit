# Delivering on a shelf

In **Shelves**, pick the shelf and the place, turn on **Wait there for someone to take it** and press **Deliver**. The robot fetches the shelf, carries it to the place and stays there with it on board, saying that the delivery is here. Whoever it is for takes it and rocks the shelf gently from side to side, or presses **Received** on the page, on their own phone if they like: anyone looking at the page may, not only whoever drives. Then the shelf goes home and the robot to its dock. If nobody does either within the time set, it goes back all the same and the record says nobody took it.

It is a shelf move ([shelf_mover.py](../amr_cockpit/shelf_mover.py)) with something to do at the end: keep-out zones are kept clear of the whole way, the shelf's width included, and both ways are planned before anything moves. Instead of the robot's own command setting the shelf down at the place, the cockpit drives onto the place itself, where the shelf would have been set down, and keeps it on board. It needs a map, and a shelf standing at a saved place (or already on board): one set down halfway can only be picked up by the robot's own command, so return it home first.

## Settings

| Setting | Default | What it does |
|---|---|---|
| Waits at most | 5 min | Nobody pressed Received this long: back it goes |
| Says it again every | 60 s | While it waits (0: only on arrival) |
| Rocking the shelf counts as Received | on | See below |
| What it says there | "Your delivery is here. Please take it, then rock the shelf gently from side to side, or press Received on the page." | In the page's language; your own words instead, if you write them |

## Rocking the shelf

While it waits, the cockpit watches how fast the robot's body turns ([shake.py](../amr_cockpit/shake.py)): four swings, left and right in turn (twice there and back), none much weaker than the rest, ending up facing about where they began. A knock (one swing that dies away), a push (one way) and taking something off the shelf do not count, nor do the first 2 seconds after arriving. Then it thanks and stands still for 3 more seconds before it sets off, so nobody still has a hand on the shelf. Turn it off where a shelf must not be rocked (open cups).

It goes by the robot's gyroscope (an adapter's `imu`: a Kachaka has one), or by its odometry where there is none, which feels it only if the wheels give. How strongly a loaded shelf passes a rocking hand on differs from one robot and shelf to another; the thresholds are at the top of the file.

## While it runs

The banner says what it is doing (fetching the shelf, taking it there, waiting, taking it home) and, while it waits, how long it still waits, with **Received** and **Stop**. Stop, Space, a drive key or the emergency stop ends it where the robot is, shelf and all: nothing goes back on its own. Patrols, captures, following, finding and going anywhere are refused until it ends (`delivery_running`).

## Records

`data/delivery/<id>.json`, the latest 100: the request, when it set off, arrived and was received and by whom (the page's connection; none: by rocking the shelf), how it ended (`received`, `not_received`, `stopped`, `failed` with why). `GET /api/delivery/runs` lists the last 30.
