"""Lights: setting one that may not answer, and the back light as a reversing light, as on a car: the rear camera
sees nothing in the dark.

It comes on when someone reverses and the light is off, and goes off again HOLD_S after the last reversing, so
backing and filling does not flash it. Whoever sets the back light themselves (the light button, a patrol) takes
it over: it is not turned off under them, and not turned on again until reversing has stopped for HOLD_S.
"""
from __future__ import annotations

import threading
import time
from typing import Callable

HOLD_S = 5.0
LEVEL = 255
TRIES, WAIT_S = 3, 2.0  # a light the robot did not take is set again, this often, this far apart


def set_lamp(light: Callable[[str, int], int], which: str, level: int, log: Callable[[str], None],
             closed: Callable[[], bool] = lambda: False) -> int | None:
    """Sets a light with `light` and returns what it was; None when the robot did not take it in TRIES tries. A light
    is not what a night's watch or a patrol ends over: on 2026-11-28 one unanswered call putting a light back as a
    walk ended closed the sentry as failed, and the robot stood where it was."""
    for k in range(TRIES):
        try:
            return light(which, level)
        except Exception as e:  # noqa: BLE001  the robot's link drops an answer now and then
            log(f"{which} light to {level}: {type(e).__name__}, {k + 1}/{TRIES}")
            if closed():
                break
            if k + 1 < TRIES:
                time.sleep(WAIT_S)
    return None


class ReversingLight:
    def __init__(self, set_light: Callable[[str, int], None], level: Callable[[], int | None]):
        self.set_light, self.level = set_light, level
        self.lock = threading.Lock()
        self.mine = False  # on because of reversing, and nobody has set it since
        self.hands_off = False  # someone set it while reversing went on
        self.last = float("-inf")  # last time someone reversed

    def tick(self, reversing: bool, now: float) -> None:
        with self.lock:
            if reversing:
                self.last = now
                if not self.mine and not self.hands_off and not self.level():
                    self.set_light("back", LEVEL)
                    self.mine = True
            elif now - self.last > HOLD_S:
                self.hands_off = False
                if self.mine:
                    self.mine = False
                    self.set_light("back", 0)

    def taken(self) -> bool:
        """Someone else sets the back light now. True if it was on only for reversing (off is what it was)."""
        with self.lock:
            was, self.mine, self.hands_off = self.mine, False, True
            return was
