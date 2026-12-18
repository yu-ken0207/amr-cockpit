"""Commands in a sentence (docs/assistant.md): "go to the meeting room, take a photo and come back".

A local model behind an OpenAI-compatible address ([assistant] url and model: Ollama, vLLM, llama.cpp) turns the
sentence into steps from what the cockpit can already do: go to a saved place, go home, take a photo, say something,
wait, run a patrol route. It is told the robot's places, routes and state, and answers questions about them in a
line. Nothing moves until someone presses Start on the plan; the steps then run here one after another, as if that
page had sent each, so its role, keep-out zones and the safety stop all hold, and a closed page does not stop it.
Stop, the emergency stop, or a drive key from whoever drives ends it.

Said instead of typed: hearing.py turns the voice into text on this machine first.
"""
from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Callable

from pydantic import ValidationError

from . import protocol as P

ASK_S = 90.0  # a model that takes longer than this has failed
GO_S = 900.0  # a move that has not ended in this long has failed
PATROL_S = 4 * 3600.0
POLL_S = 0.5
LANGUAGES = {"en": "English", "zh-TW": "Traditional Chinese (Taiwan)", "ja": "Japanese"}

INSTRUCTIONS = """You turn what a user asks a mobile robot into steps, or answer their question about it.
The steps the robot can do, and nothing else:
- {{"do": "goto", "place": "<place id>"}}: drive to a saved place (it leaves its dock by itself first)
- {{"do": "home"}}: go back to the dock and charge
- {{"do": "photo"}}: take a photo with the front camera
- {{"do": "speak", "text": "<what to say>"}}: say something out loud
- {{"do": "wait", "seconds": <1 to 600>}}: wait where it is
- {{"do": "patrol", "route": "<route id>"}}: run a saved patrol route from start to end
Saved places (id: name): {places}
Patrol routes (id: name): {routes}
The robot now: {now}
Answer with JSON only: {{"reply": "<one or two short sentences to the user>", "steps": [...]}}.
Use only the places and routes above, and only one whose name means what they said: never put another in for a place
or route they named that is not there (it would drive somewhere else); say in "reply" that it is not saved and which
are, with no steps. If they ask something that is not a task, answer it in "reply" with no steps.
If the task cannot be done with these steps, say why in "reply" with no steps. At most 12 steps.
"reply" says what the steps do and no more: with no steps, it never says the robot is going anywhere.
Write "reply" and any "text" to speak in {language}."""


@dataclass
class Setup:
    url: str  # OpenAI-compatible, up to /v1
    model: str
    api_key: str = ""
    extra: dict = field(default_factory=dict)  # added to each request, e.g. {"reasoning_effort": "none"}


class Assistant:
    """Plans made of sentences, and the one running now."""

    def __init__(self, setup: Setup | None, run_step: Callable[[str, P.AssistantStep, Callable[[], bool]], str],
                 context: Callable[[], tuple[list, list, str]], ended: Callable[[str], None] = lambda page: None):
        """`run_step(page, step, stopped)`: does a step as page `page`, waiting until it is over; "" when it went
        well, else why not. `context()`: the places and routes as (id, name) pairs, and a line on the robot now.
        `ended(page)`: the plan is over, however it ended (to let go of the controls if that page has gone)."""
        self.setup, self.run_step, self.context, self.ended = setup, run_step, context, ended
        self.live: P.AssistantLive | None = None
        self._stop = threading.Event()
        self._stop_why = ""
        self._lock = threading.Lock()

    # ---------- making a plan ----------
    def plan(self, text: str, lang: str) -> P.AssistantPlan:
        if self.setup is None:
            return P.AssistantPlan(reply="", steps=[], problem="no_model")
        places, routes, now = self.context()
        system = INSTRUCTIONS.format(
            places=", ".join(f"{i}: {n}" for i, n in places) or "none", now=now,
            routes=", ".join(f"{i}: {n}" for i, n in routes) or "none", language=LANGUAGES.get(lang, "English"))
        try:
            answer = self._ask(system, text)
        except (OSError, ValueError, KeyError, IndexError) as e:
            return P.AssistantPlan(reply="", steps=[], problem="model_failed", detail=f"{type(e).__name__}: {e}")
        return checked(answer, places, routes)

    def _ask(self, system: str, text: str) -> str:
        s = self.setup
        assert s is not None
        body = {"model": s.model, "messages": [{"role": "system", "content": system}, {"role": "user", "content": text}],
                "response_format": {"type": "json_object"}, "temperature": 0, **s.extra}
        req = urllib.request.Request(s.url.rstrip("/") + "/chat/completions", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json",
                                              **({"Authorization": f"Bearer {s.api_key}"} if s.api_key else {})})
        with urllib.request.urlopen(req, timeout=ASK_S) as resp:  # noqa: S310  the address is the operator's own
            return json.loads(resp.read())["choices"][0]["message"]["content"]

    # ---------- running one ----------
    def run(self, page: str, steps: list[P.AssistantStep], by: str) -> bool:
        """Start running `steps` as page `page`. False while another plan runs."""
        with self._lock:
            if self.live is not None and self.live.state == "running":
                return False
            self._stop.clear()
            self._stop_why = ""
            self.live = P.AssistantLive(steps=steps, at=0, state="running", by=by)
        threading.Thread(target=self._run, args=(page, steps), daemon=True, name="assistant").start()
        return True

    def stop(self, why: str = "cancelled") -> None:
        """End the plan running, if any, after the step it is on lets go."""
        if self.live is not None and self.live.state == "running" and not self._stop.is_set():
            self._stop_why = why
            self._stop.set()

    def _run(self, page: str, steps: list[P.AssistantStep]) -> None:
        try:
            self._steps(page, steps)
        finally:
            self.ended(page)

    def _steps(self, page: str, steps: list[P.AssistantStep]) -> None:
        for i, step in enumerate(steps):
            self._set(at=i)
            why = "" if self._stop.is_set() else self.run_step(page, step, self._stop.is_set)
            if self._stop.is_set():
                self._set(state="stopped", why=self._stop_why)
                return
            if why:
                self._set(state="failed", why=why)
                return
        self._set(at=len(steps), state="done")

    def _set(self, **change) -> None:
        with self._lock:
            if self.live is not None:
                self.live = self.live.model_copy(update=change)


def checked(answer: str, places: list, routes: list) -> P.AssistantPlan:
    """The model's answer as a plan: only steps the cockpit can do, with places and routes it has. Turned down, it
    keeps no reply: the reply told of the steps thrown away ("going to the meeting room")."""
    try:
        doc = json.loads(answer)
        reply = str(doc.get("reply", ""))[:500]
        raw = doc.get("steps") or []
        if not isinstance(raw, list):
            raise ValueError("steps is not a list")
    except (ValueError, AttributeError) as e:
        return P.AssistantPlan(reply="", steps=[], problem="bad_answer", detail=f"{e}: {answer[:200]}")
    names = {"place": dict(places), "route": dict(routes)}
    steps: list[P.AssistantStep] = []
    for item in raw[:12]:
        try:
            step = P.AssistantStep.model_validate({k: v for k, v in item.items() if k in P.AssistantStep.model_fields})
        except (ValidationError, AttributeError) as e:
            return P.AssistantPlan(reply="", steps=[], problem="bad_answer", detail=f"{e}: {item!r}"[:300])
        if step.do == "point":  # only the fleet sends the robot to a point
            return P.AssistantPlan(reply="", steps=[], problem="bad_answer", detail="point")
        key = "place" if step.do == "goto" else "route" if step.do == "patrol" else None
        if key is not None:
            given = getattr(step, key) or ""
            found = given if given in names[key] else next(  # a model may give the name for the id
                (i for i, n in names[key].items() if n.casefold() == given.casefold()), None)
            if found is None:
                return P.AssistantPlan(reply="", steps=[], problem="unknown_place", detail=f"no {key} {given!r}")
            step = step.model_copy(update={key: found, "name": names[key][found]})
        if step.do == "speak" and not step.text:
            return P.AssistantPlan(reply="", steps=[], problem="bad_answer", detail="speak without text")
        if step.do == "wait" and step.seconds is None:
            step = step.model_copy(update={"seconds": 5.0})
        steps.append(step)
    return P.AssistantPlan(reply=reply, steps=steps)


def vetted(steps: list[P.AssistantStep], places: list, routes: list) -> list[P.AssistantStep] | str:
    """Steps an agent sent (AgentPlan), with each place's and route's name, or why they cannot run. Unlike a model's
    plan, a point on the map is allowed: an agent can know where to go without a saved place."""
    names = {"place": dict(places), "route": dict(routes)}
    out = []
    for step in steps:
        key = "place" if step.do == "goto" else "route" if step.do == "patrol" else None
        if key is not None:
            given = getattr(step, key) or ""
            if given not in names[key]:
                return f"no {key} {given!r}"
            step = step.model_copy(update={"name": names[key][given]})
        if step.do == "point" and (step.x is None or step.y is None):
            return "point without x and y"
        if step.do == "speak" and not step.text:
            return "speak without text"
        if step.do == "wait" and step.seconds is None:
            step = step.model_copy(update={"seconds": 5.0})
        out.append(step)
    return out


def wait_while(cond: Callable[[], bool], stopped: Callable[[], bool], timeout: float) -> bool:
    """Wait while `cond()` holds; False when it still held after `timeout`, or someone stopped it."""
    end = time.monotonic() + timeout
    while cond():
        if stopped() or time.monotonic() > end:
            return False
        time.sleep(POLL_S)
    return True
