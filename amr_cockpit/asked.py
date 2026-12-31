"""Motion asked for only as long as it is still wanted.

A mode's thread asks for a drive: the way is planned, then the drive starts. A stop in between (a pause, an end, a
person taking over) finds nothing to stop yet, and the robot would set off after it. So a mode asks inside
`only_while(wanted)`, and whatever starts motion (route_runner.py, shelf_mover.py, teleop.py) checks `wanted()` as it
starts it, under the lock its own stop needs too: a stop that came first is seen there, one that comes later finds
the drive and ends it. For that the mode notes the stop before it halts the robot.
"""
from __future__ import annotations

import threading
from contextlib import contextmanager
from typing import Callable

_here = threading.local()


@contextmanager
def only_while(wanted: Callable[[], bool]):
    """What this thread asks for in here starts only while `wanted()` holds, and what an outer one wants too.
    `wanted` is asked with locks held: it only looks at flags."""
    outer = getattr(_here, "wanted", None)
    _here.wanted = wanted if outer is None else lambda: outer() and wanted()
    try:
        yield
    finally:
        _here.wanted = outer


def wanted() -> bool:
    """Whether what this thread asks for now is still wanted; always outside `only_while`."""
    f = getattr(_here, "wanted", None)
    return f is None or f()
