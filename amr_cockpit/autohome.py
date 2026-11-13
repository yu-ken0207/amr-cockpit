"""Send the robot home when the battery runs low and nobody is driving.

A robot that runs flat away from its dock needs someone on site, so this runs even with no page open.
"""
from __future__ import annotations

import threading
import time
from typing import Callable

from .adapters.base import CommandResult, RobotAdapter
from .protocol import AutoHome
from .teleop import Teleop


class AutoHomeWatch:
    """`go_home` is the cockpit's way home (routed around keep-out zones); `busy` says a route is being driven."""

    def __init__(self, robot: RobotAdapter, teleop: Teleop, go_home: Callable[[], CommandResult],
                 busy: Callable[[], bool] = lambda: False, threshold: int = 15, idle_sec: float = 60):
        self.closed = threading.Event()  # set by close(): the loops start() began end
        self.robot, self.teleop, self.go_home, self.busy = robot, teleop, go_home, busy
        self.threshold, self.idle_sec = threshold, idle_sec
        self.enabled = {"battery", "docking"} <= set(robot.features) and threshold > 0
        self.state = AutoHome(state="idle" if self.enabled else "off", threshold=threshold)

    def close(self) -> None:
        """End the loops start() began, within a round (the server's shutdown, and tests)."""
        self.closed.set()

    def start(self) -> None:
        if self.enabled:
            threading.Thread(target=self._loop, daemon=True, name="autohome").start()

    def _loop(self) -> None:
        while not self.closed.is_set():
            self.closed.wait(5)
            self.check()

    def check(self) -> None:
        _, s = self.robot.get("status")
        if not s or s["battery"] is None:
            return
        idle = AutoHome(state="idle", threshold=self.threshold)
        if s["power"] in ("charging", "full") or s["battery"] > self.threshold + 5:
            self.state = idle
            return
        if s["battery"] > self.threshold or self.state.state == "sent":
            return
        if s["command"] or self.busy():
            self.state = AutoHome(state="waiting", reason="command_running", threshold=self.threshold)
            return
        quiet = time.time() - self.teleop.drove_at
        if quiet < self.idle_sec:
            self.state = AutoHome(state="waiting", reason="idle_wait", seconds=int(self.idle_sec - quiet),
                                  threshold=self.threshold)
            return
        if self.teleop.estop is not None:
            return  # someone stopped the robot on purpose
        try:
            self.teleop.hand_over()
            ok = self.go_home().ok
        except Exception:  # noqa: BLE001  network trouble: try again next round
            ok = False
        self.state = AutoHome(state="sent" if ok else "waiting", reason="sent" if ok else "failed", threshold=self.threshold)
        print(f"{time.strftime('%H:%M:%S')} battery {s['battery']}%: return home {'sent' if ok else 'failed'}", flush=True)
