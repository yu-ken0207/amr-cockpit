# Following a person

Press **Follow** in the top bar, stand in front of the robot and press **Start**: the robot follows you wherever you go, keeps its distance, turns to face you and waits when you stop. Stop, Space, any drive key or the emergency stop ends it, and so does anyone's stop button. On the dock it leaves the dock by itself first. The server does the following (`amr_cockpit/follow_me.py`), so it goes on with the page closed and the same way for an agent.

It needs the lidar, a front camera and a person detector: the robot's own (a Kachaka's) or the cockpit's (`amr-cockpit --get-people-model`). The top bar shows Follow only on a robot that has them. The same panel's other tab, Take me there, has the robot lead instead ([guide.md](guide.md)).

## What each sensor does

| Sensor | What it is used for |
|---|---|
| Front camera, with the robot's person detector (or the cockpit's) | Who is a person. At the start, the person to follow: the nearest one within the start distance and angle, seen twice running. Later, which of several people near the one it follows is them, by the colours they wear |
| Lidar | Where they are, about ten times a second and to a few centimetres: the cluster their legs make near where they should be by now. It keeps hold of them between camera sightings and beside the robot, where no camera looks, and says how far away a person the camera sees stands. Clusters on the map's walls are not people |
| Depth (ToF) camera | Holds on to them up close. On a Kachaka it looks ahead and 45° up, so it sees their body where the front camera, 7.5 cm above the floor, sees only legs |
| Back camera, with the cockpit's detector | Looks for them behind the robot while it searches |
| Odometry | Carries everything from one moment to the next: they are tracked in the odometry frame, which does not jump when localisation corrects itself |
| Speech | Says when it starts, finds them, loses them, finds them again and stops, in the language of the page that started it |

A camera this low sees a person's whole body only from about 2.5 m; at a metre it sees their legs. So the colours tell people apart only when someone else is near the person it follows, and when it finds them again after losing them; while they are alone it does not drop them for looking different.

## How it drives

It goes the way the person went. It keeps the places they walked through, a point every 15 cm, and heads for the farthest one it can drive straight to with nothing (lidar, map walls) within 20 cm of the way. Round a corner or through a door it therefore follows their turn instead of cutting it. It keeps the set distance from them along that way, and never comes closer in a straight line. It turns on the spot first when they are more than 60° off, and never reverses after them.

The drive loop applies the same checks as driving by keys (`teleop.start_steer`): it slows for anything in the way and waits behind it, keep-out zones included. The note on the page says what holds it up.

## Losing them

Out of sight, round a corner say, it first drives on to where it saw them last, for up to 10 seconds. Once there, seen by no sensor for the time set, they are lost. They are lost as well when the lidar alone has kept hold of them for the time set while they stand where the front camera should see them well (1.5 to 4 m in front): the lidar alone may have moved on to a chair.

Lost, it stands for a second and, with search on, turns round toward the side it last saw them on, looking with the front camera and, if set, the back one. It goes on when it finds them (the same colours, if set) and gives up after a full turn.

It stops as well when the battery falls below the auto-home level (and auto home takes it back), the robot reports an error or starts a command of its own, or the lidar or odometry stops coming. While it follows, no patrol or capture starts (a scheduled one waits up to five minutes, as for someone driving, and is then recorded as skipped), and auto home leaves it alone.

## Settings

Kept on the server (`data/follow/settings.json`), set in the Follow panel.

| Setting | Default | What it does |
|---|---|---|
| `distance_m` | 1.0 m | how far from them it keeps |
| `max_speed` | 0.3 m/s | at most the robot's own top speed for driving (0.3 m/s on a Kachaka) |
| `max_turn` | 0.8 rad/s | how fast it may turn to face them |
| `start_range_m` | 2.5 m | at the start they stand no farther than this in front |
| `start_cone_deg` | 30° | and no farther than this off straight ahead |
| `same_person` | on | tell them apart from others by their colours |
| `lost_after_s` | 1.5 s | seen by no sensor this long: lost |
| `lidar_only_s` | 4 s | kept by the lidar alone this long where the camera should see them: lost |
| `search` | on | turn round looking for them before giving up |
| `back_camera` | on | look with the back camera too while searching |
| `tof` | on | the depth camera holds on to them up close |
| `speak` | on | say what it is doing |

## Trying it without a robot

The simulated robot can have someone walk round its office: set `walker = true` under `[robot.mock]`. They wait in front of the dock until the robot comes out, walk a loop through the door into the other half of the office at 0.3 m/s, stand now and then, and wait when the robot falls more than 3.5 m behind. The lidar and the cameras see them, and the simulated robot's own detector reports them, as a Kachaka's does.

## Not done

- Following someone with a shelf on board: refused, as every turn or line the cockpit steers itself is.
- Walking faster than the robot may drive: it falls behind, and once they are out of sight for long it loses them.
- A person close beside the robot (within 25 cm of the lidar) is not told from the robot itself.
