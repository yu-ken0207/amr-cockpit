"""Moving a shelf around keep-out zones the robot does not know about.

The robot's own shelf commands drive from wherever it is to the shelf and on to the destination by its own
route, which can cross a zone. So the cockpit splits a move into three steps and plans the long parts itself:

1. approach: a cockpit route to stand in front of the shelf, facing it;
2. pick up: the robot's own docking takes the shelf in front of it;
3. carry: a cockpit route planned for the wider footprint, with the robot's own shelf command for the last
   bit, so the shelf is set down where the robot's app expects it (at the place, or at the shelf's home).

A shelf already on board skips the first two steps. Runs on the server, like routes.
"""
from __future__ import annotations

import math
import threading
import time
from typing import Callable

from .adapters.base import CommandResult, Place, RobotAdapter, ShelfInfo
from .protocol import Note
from .route_runner import Finish, RouteRunner

APPROACH_M = 0.7  # shelf centre to robot, facing it, before the robot's own docking takes over
PICK_UP_START_S = 5.0  # the robot must start docking within this time
PICK_UP_S = 90.0  # and have the shelf on board within this time
SETTLE_S = 3.0  # after docking ends, the robot's status may take a moment to show the shelf on board
ALERT_SEC = 8.0


def _log(msg: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} {msg}", flush=True)


def approach(shelf: ShelfInfo) -> tuple[float, float, float]:
    """Where to stand to pick a shelf up: out along its heading, the side it is picked up from, facing it."""
    return (shelf.x + APPROACH_M * math.cos(shelf.theta), shelf.y + APPROACH_M * math.sin(shelf.theta),
            math.atan2(-math.sin(shelf.theta), -math.cos(shelf.theta)))


class ShelfMover:
    """`go(x, y, finish, name, half_width)` starts a cockpit route (see Cockpit.go); `carried(shelf)` is the
    half width of the robot with that shelf on board."""

    def __init__(self, robot: RobotAdapter, route: RouteRunner, go: Callable[..., CommandResult],
                 carried: Callable[[ShelfInfo], float]):
        self.robot, self.route, self.go, self.carried = robot, route, go, carried
        self.lock = threading.Lock()
        self.job = 0
        self.shelf: ShelfInfo | None = None  # the shelf being moved, while a move runs
        self._alert: tuple[Note, float] | None = None

    @property
    def alert(self) -> Note | None:
        """Why the last move stopped early, for a few seconds."""
        a = self._alert
        return a[0] if a and time.time() - a[1] < ALERT_SEC else None

    def start(self, shelf: ShelfInfo, to: Place, home: bool) -> CommandResult:
        """Carry `shelf` to `to` (its home when `home`: the robot's own return then sets it down)."""
        _, status = self.robot.get("status")
        aboard = status["shelf"] if status else None
        if aboard and aboard != shelf.id:
            return CommandResult(ok=False, detail="shelf_other")
        with self.lock:
            self.job += 1
            job = self.job
            self.shelf = shelf
        self._alert = None
        finish = Finish(kind="shelf", place=None if home else to.id, shelf=shelf.id)
        threading.Thread(target=self._run, args=(job, shelf, to, finish, aboard == shelf.id), daemon=True,
                         name="shelf").start()
        return CommandResult(ok=True)

    def cancel(self) -> None:
        with self.lock:
            self.job += 1
            self.shelf = None

    def _current(self, job: int) -> bool:
        with self.lock:
            return job == self.job

    def _run(self, job: int, shelf: ShelfInfo, to: Place, finish: Finish, aboard: bool) -> None:
        x, y, yaw = approach(shelf)
        steps = [] if aboard else [
            lambda: self._drive(job, self.go(x, y, Finish(kind="point", yaw=yaw), shelf.name)),
            lambda: self._pick_up(job, shelf),
        ]
        steps.append(lambda: self._drive(job, self.go(to.x, to.y, finish, to.name, self.carried(shelf))))
        why: Note | None = None
        for step in steps:
            ok, why = step()
            if not ok or not self._current(job):
                break
        with self.lock:
            current = job == self.job
            if current:
                self.shelf = None
        if current and why is not None:  # not when someone cancelled it
            _log(f"shelf move stopped: {why.code} {why.params}")
            self._alert = (why, time.time())

    def _drive(self, job: int, started: CommandResult) -> tuple[bool, Note | None]:
        """Follow a route the cockpit started: (arrived, why not)."""
        if not started.ok:
            code = started.detail if started.detail in ("goal_in_zone", "no_route") else "route_failed"
            return False, Note(code=code)
        run = self.route.run_id
        while self._current(job):
            outcome, why = self.route.wait(run, 0.5)
            if outcome == "arrived":
                return True, None
            if outcome != "running":
                return False, why  # failed says why; cancelled: whoever cancelled it says why
        return False, None

    def _pick_up(self, job: int, shelf: ShelfInfo) -> tuple[bool, Note | None]:
        """The robot's own docking takes the shelf in front of it; then the right shelf must be on board."""
        result = self.robot.dock_shelf()
        if not result.ok:
            _log(f"picking up the shelf refused: code={result.code} {result.detail}")
            return False, Note(code="shelf_not_docked")
        started, ended, t0 = False, None, time.time()
        while self._current(job):
            _, status = self.robot.get("status")
            now = time.time()
            running = bool(status and status["command"])
            if running:
                started, ended = True, None
            elif status and status["shelf"] == shelf.id:
                return True, None
            elif started and ended is None:
                ended = now
            late = now - t0 > PICK_UP_S or (not started and now - t0 > PICK_UP_START_S)
            if late or (ended and now - ended > SETTLE_S):
                if running:
                    self.robot.cancel()
                return False, Note(code="shelf_not_docked")
            time.sleep(0.2)
        return False, None
