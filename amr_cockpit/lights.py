"""The back light as a reversing light, as on a car: the rear camera sees nothing in the dark.

It comes on when someone reverses and the light is off, and goes off again HOLD_S after the last reversing, so
backing and filling does not flash it. Whoever sets the back light themselves (the light button, a patrol) takes
it over: it is not turned off under them, and not turned on again until reversing has stopped for HOLD_S.
"""
from __future__ import annotations

import threading
from typing import Callable

HOLD_S = 5.0
LEVEL = 255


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
