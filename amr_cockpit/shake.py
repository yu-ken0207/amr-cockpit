"""Somebody rocking the robot from side to side by what it carries: "I have taken it, off you go" (docs/delivery.md).

Told from how fast the body turns, left and right in turn: several swings close after one another, none much weaker than the
rest, that end up facing about where they began. A knock swings once and dies away, a push goes one way, and taking
something off the shelf jolts it without any rhythm. Any robot will do that says how fast it turns: by its gyroscope
("imu"), or else by its odometry, which feels it only if the wheels give.
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Callable

from .adapters.base import RobotAdapter

SWINGS = 4  # left, right, left, right: twice there and back
SWING_W = 0.2  # rad/s: a swing turns at least this fast at its peak...
SWING_S = (0.08, 0.9)  # ...and lasts this long
WITHIN_S = 3.5  # all of them: a hand pauses up to a second between one there-and-back and the next
EVEN = 0.2  # the weakest of them is at least this share of the strongest: a hand is uneven, a knock dies away faster
NET = 0.7  # rad: further round than this at the end, and it was turned, not rocked
OLD_S = 1.0  # no reading this long: a gap, start again
POLL_S = 0.01


@dataclass
class Swing:
    side: int  # 1 left, -1 right
    since: float
    peak: float = 0.0
    angle: float = 0.0


class Swings:
    """Fed the turn rate, says when it has been rocked."""

    def __init__(self) -> None:
        self.done: list[Swing] = []
        self.now: Swing | None = None
        self.last: tuple[float, float] | None = None

    def add(self, t: float, w: float) -> bool:
        if self.last is not None and not 0 <= t - self.last[0] <= OLD_S:
            self.__init__()
        dt, before = (t - self.last[0], self.last[1]) if self.last else (0.0, w)
        self.last = (t, w)
        side = 1 if w > SWING_W / 3 else -1 if w < -SWING_W / 3 else 0  # 0: about still
        ended = self.now is not None and side != self.now.side
        if ended:
            self._close(t)
        if side and self.now is None:
            self.now = Swing(side, t)
        if self.now is not None:
            self.now.peak = max(self.now.peak, abs(w))
            self.now.angle += (w + before) / 2 * dt
        return ended and self._rocked(t)

    def _close(self, t: float) -> None:
        swing, self.now = self.now, None
        if swing.peak < SWING_W:
            return
        if not SWING_S[0] <= t - swing.since <= SWING_S[1]:  # too short or too long for a hand rocking it
            self.done = []
        elif self.done and self.done[-1].side == swing.side:  # the same way again after a pause: it goes on from there
            self.done[-1].peak = max(self.done[-1].peak, swing.peak)
        else:
            self.done = [*self.done, swing][-SWINGS:]

    def _rocked(self, t: float) -> bool:
        if len(self.done) < SWINGS or t - self.done[0].since > WITHIN_S:
            return False
        peaks = [s.peak for s in self.done]
        return min(peaks) >= EVEN * max(peaks) and abs(sum(s.angle for s in self.done)) <= NET


def rocked(robot: RobotAdapter, stop: Callable[[], bool], settle_s: float = 0.0) -> bool:
    """Watch until somebody rocks the robot (True) or `stop()` (False); what happens in the first `settle_s` (it has
    only just come to a stand) does not count."""
    swings, begin, seen = Swings(), time.time() + settle_s, 0.0
    robot.store.viewers["imu"] += 1
    try:
        while not stop():
            at, w = robot.get("imu")
            if w is None or time.time() - at > OLD_S:
                at, odom = robot.get("odom")
                w = odom["w"] if odom else None
            if w is not None and at > max(seen, begin):
                seen = at
                if swings.add(at, float(w)):
                    return True
            time.sleep(POLL_S)
        return False
    finally:
        robot.store.viewers["imu"] -= 1


def watch(robot: RobotAdapter, stop: Callable[[], bool], then: Callable[[], object], settle_s: float) -> None:
    """In a thread of its own: `then()` once it is rocked."""
    def run() -> None:
        if rocked(robot, stop, settle_s):
            then()
    threading.Thread(target=run, daemon=True, name="shake").start()
