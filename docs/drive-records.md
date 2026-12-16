# Drive records

Every drive by hand is recorded on its own, so that afterwards you can see what happened: what the cameras saw, where the robot was, which keys were held, what the robot was actually sent and why it was held back, and what anyone did meanwhile. Open them with **Drives** at the top (in the Menu on a phone). While a drive is being recorded the button has a red dot.

## When a drive is recorded

- It starts when whoever holds control presses a drive key (or pushes the touch stick or a gamepad stick).
- It ends when they let control go, or when nothing has been pressed for 2 minutes. The quiet end is cut to 10 seconds after the last key.
- Patrols, the sentry, the guard and the robot's own navigation are not recorded here: patrols keep records of their own.

## What is kept

| | How often |
|---|---|
| Where the robot was on the map | 5 times a second |
| The keys held, how far a stick was pushed, the top speed set | 5 times a second |
| What the robot was sent after the safety limits, what it said it did, and why it was slowed or stopped | 5 times a second |
| Each camera | twice a second, people masked like every stored photo |
| Commands from any page, the emergency stop and its release, taking and letting go of control | as they happen, with who did it if they signed in with an account |

Two cameras take about 300 to 500 MB an hour.

## Replaying

Pick a drive on the left. The big picture is the first camera; click a small one to swap. The map shows the path and where the robot was. On the timeline, orange bars are where the safety limits held the robot back, red dots the emergency stop, orange dots commands that did not work and blue dots everything else; click one to jump there.

| Key | |
|---|---|
| Space | Play / pause |
| ← / → | One second back / on (with Shift: ten) |
| Esc | Close |

Playback runs at 1×, 2×, 4× or 8×.

## How long drives are kept

30 days. When all of them take more than 5 GB, the oldest go first. **Keep** (operators and admins) keeps a drive past both. Admins can delete a drive. Everyone who can open the page can watch them.

Drives are stored under `data_dir`, in `drives/<id>/`: `drive.json` holds the samples, events and frame list, and the frames sit beside it.

## API

| | |
|---|---|
| `GET /api/drives` | The list, newest first, with the space used |
| `GET /api/drives/{id}` | One drive with its samples, events and frames |
| `GET /api/drives/{id}/frames/{name}` | A frame (JPEG) |
| `PUT /api/drives/{id}/keep` | `{"keep": true}` keeps it (operator) |
| `DELETE /api/drives/{id}` | Deletes it (admin) |

The models are `DriveList`, `DriveRecord` and `DriveKeep` in [`schema/protocol.schema.json`](../schema/protocol.schema.json).
