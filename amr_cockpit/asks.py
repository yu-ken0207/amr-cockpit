"""Questions about what a camera sees, for an agent to answer (docs/asks.md).

The cockpit does not judge pictures itself: a mode that needs to know whether a door is shut or a box is in view
asks, and an agent watching the events (a WebSocket on /ws?listen=events from an agent host) answers. Each question
goes out as an `ask` message with its photo; the agent fetches the photo (GET /api/asks/{id}/photo, unmasked, agent
hosts only) and posts an answer (POST /api/asks/{id}/answer). The one asking waits up to its timeout; without an
agent listening, or with no answer in time, it gets None and carries on as it can. examples/vlm_agent.py is a
minimal agent that hands the questions to a vision language model.
"""
from __future__ import annotations

import threading
import time
import uuid
from collections import OrderedDict
from typing import Callable

from . import protocol as P

KEEP = 200  # questions kept (and their photos), for agents to fetch and answer
DEFAULT_TIMEOUT_S = 30.0


class Asks:
    def __init__(self, emit: Callable[[P.AskMsg], None]):
        self.emit = emit
        self.lock = threading.Lock()
        self.items: OrderedDict[str, dict] = OrderedDict()  # id -> {"msg", "jpg", "answer", "done"}
        self.listening = 0  # agents watching the events now

    def agents(self, n: int) -> None:
        with self.lock:
            self.listening = max(0, self.listening + n)

    @property
    def answerable(self) -> bool:
        with self.lock:
            return self.listening > 0

    def ask(self, kind: str, question: str, jpg: bytes, camera: str, pose: tuple[float, float, float] | None = None,
            context: dict | None = None, timeout: float = DEFAULT_TIMEOUT_S) -> P.AskAnswer | None:
        """Ask and wait for the answer (None: no agent, or none in time)."""
        if not self.answerable:
            return None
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
