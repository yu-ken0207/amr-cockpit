# Cute mode

Crouch in front of the robot and clap your hands in front of you, toward it, the way you would call a dog: the robot notices, turns to you, tilts its head, comes over, bows, wags and lifts a paw. A round robot has no head, front legs or tail, so it plays the dog with what it has: turning, a little slow driving, its front light as eyes, its back light as a tail, and its voice. Every motion eases in and out and goes through the same safety checks as driving by keys. The server does it (`amr_cockpit/cute.py`): turn it on in the Cute panel and it watches whenever the robot is idle, with or without a page open.

It needs the lidar, a front camera and a person detector, as following does.

## The call

| What | How it is seen |
|---|---|
| Someone in front | A person in the front camera (the robot's own detector, or the cockpit's), within the set distance and angle; how far away they are from the lidar cluster their legs or knees make in that direction |
| Crouching | Their head lower than the crouch height. From about 1.5 m off, where the top of their box sits in the picture says how high their head is. Nearer, a camera 7.5 cm above the floor cannot see the top of a crouching person's head, and the depth (ToF) camera, which looks ahead and up, measures the highest point of them instead. With neither, a box cut off at the top does not count as crouching |
| Clapping | The middle third of their box (where hands in front of a crouching body are) changes in beats, a fifth of a second to a second apart, while the top and bottom thirds keep still and the lidar sees them stand still. Someone walking moves all over, and so does not clap |
| Toward the robot | They are in front of it and their hands move in front of their body as the camera sees them. The camera cannot tell which way a face looks; this is as near as it gets |

All of it for the set time (1 s) and it answers. The page shows what it sees as it watches: how far, how high their head is, crouching or not, and the claps it counts; the person is framed in pink on the front camera.

## The answer

1. **Notice**: it stops and its eyes open (the front light comes up).
2. **Turn**: it turns to face them, smoothly.
3. **Head tilt**: a small turn to one side, a pause, and back.
4. **Come over**: slowly, to the set distance from them, its tail glowing. It follows them with the lidar if they shuffle.
5. **Play bow**: it stands, its eyes dim and come up again: the bow of a body that cannot lower its front.
6. **Wag**: it sways side to side, the tail light on with each swing one way.
7. **Paw**: it faces them again, takes a little step toward them, blinks twice and says its bark.
8. **Linger**: it waits facing them, its eyes breathing, then puts its lights back as they were.

After a greeting it rests for the set time before it answers again. On the dock it answers with its eyes, tail and voice only, unless *leave the dock for it* is on. *Try it now* plays the greeting at once, to whoever is in front, or to nobody.

Anything else asked of the robot ends a greeting at once: a drive key, Stop or Space, a command (go somewhere, patrol, capture, follow), the emergency stop, a command of the robot's own or a robot error. While it plays, scheduled patrols and captures wait as for someone driving, and auto home leaves it alone. It watches only while the robot is idle: nobody driving for the last three seconds, no patrol, capture, following, route, shelf move or command of the robot's own.

On the dock with nothing open, a Kachaka rests its front camera (`rest_on_dock`), and then cute mode sees nothing: press **Show live** on the front camera, or call it while it is off the dock.

## Settings

Kept on the server (`data/cute/settings.json`), set in the Cute panel.

| Setting | Default | What it does |
|---|---|---|
| `enabled` | off | watch for the call whenever the robot is idle |
| `max_range_m`, `cone_deg` | 3 m, 35° | where the caller may be |
| `crouch_height_m` | 1.2 m | their head lower than this: crouching |
| `claps`, `window_s` | 4 within 3 s | hand movements in rhythm |
| `hold_s` | 1 s | crouched and clapping this long before it answers |
| `approach`, `approach_m`, `speed` | on, 0.7 m, 0.15 m/s | coming over |
| `tilt_deg` | 12° | the head tilt |
| `wag_deg`, `wags`, `wag_period_s` | 10°, 3, 1.6 s | the wag |
| `linger_s` | 3 s | waiting at the end |
| `lights` | on | eyes and tail |
| `speak`, `bark` | on, 汪汪！ | the bark |
| `cooldown_s` | 20 s | rest after a greeting |
| `from_dock` | off | leave the dock to answer a call |

## Trying it without a robot

Set `caller = [3.2, 1.4]` under `[robot.mock]`: someone crouches there (1 m tall) and claps twice a second. Leave the dock (or turn on *leave the dock for it*) and turn cute mode on.

## Limits

- No pose model: crouching is told by how high the head is, and clapping by beats of change in front of the body. A person crouching to pick something up and moving their hands in rhythm can call it too; someone clapping while standing does not.
- The wag sways by turning; with the robot's gentle speeding up a quick wag comes out smaller than set.
