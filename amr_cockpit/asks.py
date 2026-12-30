"""Questions about what a camera sees, for an agent to answer (docs/asks.md).

A mode that needs to know whether a door is shut or a box is in view asks. With a model set for it in Settings › Models the
cockpit answers by itself (judge.py) and no agent is asked. With none, an agent watching the events (a WebSocket on /ws?listen=events from an agent host) answers. Each question
goes out as an `ask` message with its photo; the agent fetches the photo (GET /api/asks/{id}/photo, unmasked, agent
hosts only) and posts an answer (POST /api/asks/{id}/answer). The one asking waits up to its timeout; without an
agent listening, or with no answer in time, it gets None and carries on as it can. examples/vlm_agent.py is a
minimal agent that hands the questions to a vision language model.
"""
from __future__ import annotations

import json
import threading
import time
import uuid
from collections import OrderedDict
from typing import Callable

from . import protocol as P
from .judge import Judge

KEEP = 200  # questions kept (and their photos), for agents to fetch and answer
DEFAULT_TIMEOUT_S = 30.0


class Asks:
    def __init__(self, emit: Callable[[P.AskMsg], None], judge: Judge | None = None):
        self.emit, self.judge = emit, judge
        self.lock = threading.Lock()
        self.items: OrderedDict[str, dict] = OrderedDict()  # id -> {"msg", "jpg", "answer", "done"}
        self.listening = 0  # agents watching the events now

    def agents(self, n: int) -> None:
        with self.lock:
            self.listening = max(0, self.listening + n)

    @property
    def own(self) -> bool:
        """The cockpit's model answers, not an agent."""
        return self.judge is not None and self.judge.set

    @property
    def answerable(self) -> bool:
        if self.own:
            return self.judge.ready
        with self.lock:
            return self.listening > 0

    def ask(self, kind: str, question: str, jpg: bytes, camera: str, pose: tuple[float, float, float] | None = None,
            context: dict | None = None, timeout: float = DEFAULT_TIMEOUT_S) -> P.AskAnswer | None:
        """Ask and wait for the answer (None: nobody to answer, or none in time)."""
        if not self.answerable:
            return None
        if self.own:
            return self.judge.yes_no(question, jpg, timeout)
        qid = uuid.uuid4().hex[:12]
        msg = P.AskMsg(id=qid, at=time.time(), kind=kind, question=question, camera=camera,
                       x=None if pose is None else round(pose[0], 3), y=None if pose is None else round(pose[1], 3),
                       yaw=None if pose is None else round(pose[2], 4), context=context or {}, timeout_s=timeout)
        done = threading.Event()
        with self.lock:
            self.items[qid] = {"msg": msg, "jpg": jpg, "answer": None, "done": done}
            while len(self.items) > KEEP:
                self.items.popitem(last=False)
        self.emit(msg)
        done.wait(timeout)
        with self.lock:
            return self.items.get(qid, {}).get("answer")

    def photo(self, qid: str) -> bytes | None:
        with self.lock:
            item = self.items.get(qid)
            return item["jpg"] if item else None

    def answer(self, qid: str, a: P.AskAnswer) -> bool:
        with self.lock:
            item = self.items.get(qid)
            if item is None:
                return False
            item["answer"] = a
            item["done"].set()
            return True


YES_NO = """You look at a photo from a robot's camera and answer whether something is in it. Lamps, shadows, pictures and
screens showing the thing do not count. Answer with JSON only: {{"answer": "yes", "no" or "unsure", "note": "<a few words in {language} on
what you see and where in the photo>"}}. "unsure" when the photo does not show enough to tell."""


class WithLooker:
    """Finding's questions, and the lookout's (lookout.py): for the agents listening, or with none, for the assistant's
    looking model (models.py), so that neither needs an agent beside it. `models()`: they are made after the finder.
    `job`: which of their jobs is asked."""

    def __init__(self, asks: Asks, models: Callable[[], object], lang: Callable[[], str] = lambda: "en", job: str = "look"):
        self.asks, self.models, self.lang, self.job = asks, models, lang, job

    @property
    def answerable(self) -> bool:
        return self.asks.answerable or self.models().can_look()

    def ask(self, kind: str, question: str, jpg: bytes, camera: str, pose=None, context: dict | None = None,
            timeout: float = DEFAULT_TIMEOUT_S) -> P.AskAnswer | None:
        if self.asks.answerable:
            return self.asks.ask(kind, question, jpg, camera, pose, context, timeout)
        if not self.models().can_look():
            return None
        from .assistant import LANGUAGES  # noqa: PLC0415
        try:
            system = YES_NO.format(language=LANGUAGES.get(self.lang(), "English"))
            doc = json.loads(self.models().ask(self.job, system, question, [jpg]))
            return P.AskAnswer(answer=doc.get("answer", "unsure"), note=str(doc.get("note", ""))[:200], by="look model")
        except Exception:  # noqa: BLE001  no answer: this picture says nothing
            return None
