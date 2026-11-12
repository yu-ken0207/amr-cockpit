# Delivering on a shelf

In **Shelves**, pick the shelf and the place, turn on **Wait there for someone to take it** and press **Deliver**. The robot fetches the shelf, carries it to the place and stays there with it on board, saying that the delivery is here. Whoever it is for presses **Received** on the page, on their own phone if they like: anyone looking at the page may, not only whoever drives. Then the shelf goes home and the robot to its dock. If nobody presses it within the time set, it goes back all the same and the record says nobody took it.

It is a shelf move ([shelf_mover.py](../amr_cockpit/shelf_mover.py)) with something to do at the end: keep-out zones are kept clear of the whole way, the shelf's width included, and both ways are planned before anything moves. Instead of the robot's own command setting the shelf down at the place, the cockpit drives onto the place itself, where the shelf would have been set down, and keeps it on board. It needs a map, and a shelf standing at a saved place (or already on board): one set down halfway can only be picked up by the robot's own command, so return it home first.

## Settings

| Setting | Default | What it does |
|---|---|---|
| Waits at most | 5 min | Nobody pressed Received this long: back it goes |
| Says it again every | 60 s | While it waits (0: only on arrival) |
| What it says there | "Your delivery is here. Please take it, then press Received on the page." | In the page's language; your own words instead, if you write them |

## While it runs

The banner says what it is doing (fetching the shelf, taking it there, waiting, taking it home) and, while it waits, how long it still waits, with **Received** and **Stop**. Stop, Space, a drive key or the emergency stop ends it where the robot is, shelf and all: nothing goes back on its own. Patrols, captures, following, finding and going anywhere are refused until it ends (`delivery_running`).

## Records

`data/delivery/<id>.json`, the latest 100: the request, when it set off, arrived and was received and by whom (the page's connection), how it ended (`received`, `not_received`, `stopped`, `failed` with why). `GET /api/delivery/runs` lists the last 30.
