"""A fake robot for testing the driving rules without hardware."""
import os
import time

import numpy as np
import pytest

from amr_cockpit.adapters.base import CommandResult, RobotAdapter
from amr_cockpit.adapters.kachaka import KachakaAdapter
from amr_cockpit.adapters.mock import MockAdapter
from amr_cockpit.server import Cockpit

# The simulated cameras draw the flat office in tests: the same pictures on every machine, with an OpenGL device or
# not. test_office3d.py tries the 3D office.
os.environ.setdefault("AMR_COCKPIT_FLAT_OFFICE", "1")


def pytest_collection_modifyitems(items):
    """The slow ones spread evenly among the rest: side by side (-n) each worker is given a stretch of the list, and
    none gets several of them."""
    slow = [i for i in items if i.get_closest_marker("slow")]
    rest = [i for i in items if not i.get_closest_marker("slow")]
    if not slow:
        return
    step = len(rest) / len(slow)
    items[:] = [i for k, one in enumerate(slow) for i in (one, *rest[round(k * step):round((k + 1) * step)])]


class FakeRobot(RobotAdapter):
    kind = "fake"
    body, lidar, dock = KachakaAdapter.body, KachakaAdapter.lidar, KachakaAdapter.dock
    max_linear, max_angular = 0.3, 1.2
    features = frozenset({"docking", "retrace_dock", "battery", "navigation", "map"})

    def __init__(self, power="discharging", command=None, scan_age=0.0, pts=None, pose=None):
        super().__init__()
        self.data = {
            "status": {"battery": 80, "power": power, "command": command, "manual": False, "shelf": None, "errors": []},
            "odom": {"pose": (0.0, 0.0, 0.0), "v": 0.0, "w": 0.0},
            "scan": np.empty((0, 2)) if pts is None else pts,
            "pose": pose,
        }
        self.scan_age = scan_age
        self.sent, self.released, self.cancelled = [], 0, 0

    def get(self, name):
        t = time.time() - (self.scan_age if name == "scan" else 0.0)
        return t, self.data.get(name)

    def start(self):
        pass

    def set_velocity(self, v, w):
        self.sent.append((v, w))

    def release(self):
        self.released += 1

    def depart_dock(self):
        return CommandResult(ok=True)

    def cancel(self):
        self.cancelled += 1
        return CommandResult(ok=True)

    def return_home(self):
        return CommandResult(ok=True)


@pytest.fixture
def fake():
    return FakeRobot


@pytest.fixture(autouse=True)
def _close_what_was_started(monkeypatch):
    """Close each cockpit and simulated robot a test started. Their loops never end on their own: left running
    they pile up over the session (each simulated robot draws camera frames and casts lidar rays), slowing the
    later tests down, and some are still inside native code when the interpreter ends."""
    started = []
    for cls in (Cockpit, MockAdapter):
        def start(self, *a, _start=cls.start, **k):
            started.append(self)
            return _start(self, *a, **k)
        monkeypatch.setattr(cls, "start", start)
    yield
    for thing in reversed(started):
        thing.close()
