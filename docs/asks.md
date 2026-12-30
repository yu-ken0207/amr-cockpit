# Questions about a photo

A mode that needs to know whether there is smoke, somebody lies on the floor, a door is shut or a box is in view asks a question about a photo, answerable yes or no. Two can answer: a model of your own set in the cockpit, or an agent, a program of yours beside it.

## A model set in the cockpit

**Settings › Models › Sentry and patrols** (or `[assistant.judge]` in the config) takes the address of an OpenAI-compatible server, such as Ollama, and a model that takes images. With one set, the cockpit judges by itself (`judge.py`, `patrol_judge.py`): the sentry's and the guard's questions, a patrol's checks, finding things, and the photos of a patrol (each stop, what was met on the way, the changes since earlier runs). No agent is asked then. Agents may still follow runs and write verdicts of their own ([patrol.md](patrol.md#agent-api)).

- **Which model**: a small and quick one. The sentry asks about every two seconds while it walks. gemma4:12b runs on a graphics card with 12 GB.
- **Keep the model server up to date**: on 2026-12-30 the same gemma4:12b, asked the same about the same photos, took an indicator light for flames under Ollama 0.31.1 on Windows (4 of 32 pictures: four photos, cropped and lit in eight ways each) and never under 0.40.0 on Linux, while both found real flames equally (20 of 20). Which of the two made the difference was not told apart.
- **When it does not answer** three times running it is left alone and tried every 30 seconds. The modes go on meanwhile as with nobody to ask: the sentry watches for people only, and says so after two minutes and again when the model is back. A patrol stop none of whose photos were judged says so in the record, and is not called normal.
- It is no smoke detector: a small flame far off or thin smoke is easily missed. Keep the building's own.

## An agent

With no model set, questions go to agents: for a judgment of your own making, a detector trained for the place, say.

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

- The sentry ([sentry.md](sentry.md)) and the guard ([guard.md](guard.md)).
- Patrol checks ([patrol.md](patrol.md#checks)): door, window, lights, nobody, or any question, at a stop.
- Find ([find.md](find.md)): whether what it looks for is in view, at each step of a turn round.
