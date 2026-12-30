# How well it sees and understands

[Back to the README](../README.md)

What we measured, how, and what it does not show. All with models on a local Ollama server; `gemma4:12b` fits a 12 GB graphics card. The sets are small and our own, so read them as "about this good", not as a guarantee for your place: try your own photos.

## Photos

`gemma4:12b`, December 2026.

| Test | Result | How |
|---|---|---|
| Something new on the floor: found | 67 of 80 | 80 photos from real office patrols at floor height, a box drawn into each, set beside the earlier round's photo of the same stop |
| Nothing new: something reported | 2 of 80 | The same 80 pairs without the box |
| The box round what was found | about 80 % overlap | Intersection over union, for the boxes found |
| Flames: seen | 37 of 38 | Frames from 11 public videos of fires (FIRESENSE) |
| Smoke: seen | 40 of 50 | Frames from 13 public videos of smoke (FIRESENSE) |
| Small flames, far off: seen | 20 of 36 | Flames 30, 60 and 120 pixels high drawn into 12 office photos of 1280 x 720 |
| Thin smoke: seen | 8 of 24 | Faint smoke, two sizes, drawn into the same 12 photos |
| Somebody lying on the floor: found within two minutes | 4 of 11 | The sentry started on the simulated robot, a drawn figure in a blue shirt on the floor near its dock, a new start each time |
| No smoke or flames: reported | 0 of 177 | 77 frames from 25 public videos that look like it, and 100 ordinary photos from office patrols |
| A lit indicator lamp taken for flames | 0 of 32 | Four photos a robot had raised a false alarm on, cropped and lit in eight ways each. An older Ollama got 4 of the 32 wrong: see [asks.md](asks.md) |

A photo takes about 3 seconds to compare on a workstation graphics card.

Not measured: a real box rather than a drawn one, liquid on the floor, things on desks, and a real person lying down: the figure is a drawing and the simulated camera is 9 cm above the floor, so the 4 of 11 says little about people. Most of what the comparison missed was in dark photos.

Smoke and flames were asked about exactly as the sentry does it, one photo at a time. Walking, it gets several looks at the same place, which this does not count.

**A small fire or thin smoke is missed about half the time or more, and so was somebody lying down in the simulator. The sentry does not replace smoke alarms, nor a call button.**

## Sentences

Which sentences are meant for the robot while it listens, and how the assistant does on tasks where the first look does not answer the question, are measured with tools in this repository, so you can run them on your own model:

| Test | `gemma4:12b` | `gemma4:31b` |
|---|---|---|
| Office talk acted on as an order | 1 of 210 | 5 of 210 |
| Orders missed | 0 of 210 | 10 of 210 |
| Finds the answer when the first look does not show it (thinking again after each step) | 46 of 50 | 60 of 60 |

In the last row each model does all the work: planning, deciding and looking. The full tables, and the commands to repeat them, are in [assistant.md](assistant.md#checking-the-models). The sentences are made up, typed and in Traditional Chinese; the tasks run on the simulated robot.
