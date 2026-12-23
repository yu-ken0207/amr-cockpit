# Showing someone the way

Open **Follow** in the top bar and choose **Take me there**. Pick where to (a saved place, or the spot picked on the map), press **Start** and stand in front of the robot. Once it knows you it says "Please follow me" and drives ahead of you; when you fall behind it stops and waits, saying "This way"; there, it says "Here we are" and goes back. Stop, Space, any drive key or the emergency stop ends it, and so does anyone's stop button. On the dock it leaves the dock by itself first. The server does it (`amr_cockpit/guide.py`), so it goes on with the page closed.

It needs what following needs (the lidar, a front camera and a person detector) and something that sees behind the robot: a lidar that sees all round, or a back camera with the cockpit's person detector (`amr-cockpit --get-people-model`). A Kachaka's lidar does not see straight back, so on a Kachaka the back camera does. The tab shows only on a robot that has them.

## How it sees you

As follow mode does ([follow.md](follow.md)): the front camera picks who to guide at the start (the nearest person within the start distance and angle, seen twice running) and learns the colours they wear; from then on the lidar keeps hold of where they are, the back camera looks behind all the time, and everything is tracked in the odometry frame. Kept by the lidar alone for 6 s where a camera should see them (1 to 4 m away), it is taken to be holding on to something else, a chair say, and lets go.

## How it drives

With the cockpit's own routes, as patrols do: round keep-out zones, with the robot's own obstacle avoidance in charge. It does not slow down for you; it stops and waits.

| Setting | Default | What it does |
|---|---|---|
| Far enough to wait | 3.0 m | You fall this far behind: it stops and waits |
| Close enough to go on | 1.5 m | While it waits, it goes on once you are this close |
| Out of sight for | 4 s | Seen by nothing this long: it stops and waits too |
| Turn round to look | on | Waiting for someone it cannot see, it turns round once looking for you, then waits on |
| Waits at most | 60 s | Waited this long in vain: it ends |
| Farthest, Angle | 2.5 m, 30° | Where you stand at the start |
| Only the same person | on | Tells you by your colours, so nobody nearby is taken for you |
| Once there | back where it set off | Or back to its dock, or it stays. Set off from the dock, back where it set off is the dock |
| Speak | on | "Please follow me", "This way", "Here we are" |

With nobody in front at the start it ends after 10 s, and goes back onto the dock if it set off from there.

## How it ends

The page says how: here we are, stopped, you did not come (it waited the longest time set), nobody in front, no way there, could not get through (the route was given up), emergency stop, a robot error, battery low, no lidar or odometry, could not leave the dock, or someone took over the driving. Only after "Here we are" does it drive anywhere on its own: back, as set, on an ordinary route that the navigation banner shows and Stop ends.
