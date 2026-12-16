# Questions for an agent

The cockpit does not judge pictures itself. A mode that needs to know whether a door is shut, a window open, the lights off or a cardboard box in view asks an agent, which answers from the photo. This keeps the cockpit the robot's body and its safety layer, and the judging with whatever brain is plugged in (the small example here, or an agent of your own).

## How it goes

1. An agent connects to `/ws?listen=events` from an agent host (the `[agent] allow_networks` in the config). While at least one does, questions are asked; with none, a mode that needs answers carries on without them and says so (a check comes out unknown).
2. The cockpit sends an `ask` message (`AskMsg`): its `id`, `kind` (`check`, `find`, `sentry` or `other`), the `question` in plain words, answerable yes or no, the `camera`, where it stood and looked (`x`, `y`, `yaw`, map frame), a `context` (the run, the stop, the check) and `timeout_s`.
3. The agent fetches the photo, unmasked, with `GET /api/asks/{id}/photo` (agent hosts only), and posts its answer with `POST /api/asks/{id}/answer` (`AskAnswer`): `answer` (`yes`, `no` or `unsure`), `confidence` (0 to 1, optional), a one-line `note` of what it saw, a `box` (x, y, w, h in pixels) for a find, and `by`.
4. The one asking waits up to the timeout. No answer in time counts as none.

A question is worded so that "yes" means all is as it should be for a check ("Is the door shut?"), and "yes, in view" for a find. Questions and their photos are kept in memory, the last 200.

## The example agent

`examples/vlm_agent.py` hands each question and its photo to a vision language model on an Ollama server and posts the answer:

```bash
.venv/bin/python examples/vlm_agent.py --cockpit http://127.0.0.1:8960 --ollama http://<host>:11434 --model gemma4:12b
```

The model's thinking is turned off; with gemma4:12b on an RTX 5070 an answer took about 2.5 s (2026-11-12).

## Used by

- Patrol checks ([patrol.md](patrol.md#checks)): door, window, lights, nobody, or any question, at a stop.
- Find ([find.md](find.md)): whether what it looks for is in view, at each step of a turn round.
