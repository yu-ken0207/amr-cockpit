"""Moving a shelf around keep-out zones the robot does not know about.

The robot's own shelf commands drive from wherever it is to the shelf and on to the destination by its own
route, which can cross a zone. So the cockpit splits a move into three steps and plans the long parts itself:

1. approach: a cockpit route to the saved place the shelf stands at (its home, or where it was last set down);
2. pick up: the robot's own docking at that place, backing under the shelf as its own moves do;
3. carry: a cockpit route planned for the wider footprint, with the robot's own shelf command for the last
   bit, so the shelf is set down where the robot's app expects it (at the place, or at the shelf's home).

A shelf already on board skips the first two steps. A shelf that stands at no saved place (set down halfway)
can only be picked up by the robot's own shelf command, so the server leaves that move to the robot.
Runs on the server, like routes.

Picking up the shelf in front of the robot (driving in forwards) failed on a Kachaka on 2026-11-09: three
tries under the shelf and no hold. The robot's own moves back under it from its place.
"""
from __future__ import annotations

import math
import threading
import time
from typing import Callable

from .adapters.base import CommandResult, Place, RobotAdapter, ShelfInfo
from .protocol import Note
from .route_runner import Finish, RouteRunner

SHELF_BEHIND_M = 0.4  # a shelf set down at a place stands this far behind it (the robot drives out forwards)
AT_PLACE_M = 0.25  # how close to that spot a shelf must be to count as standing at the place
THERE_M = 0.3  # a robot this close to the place needs no drive there (it just set the shelf down, say)
PICK_UP_START_S = 5.0  # the robot must start docking within this time
PICK_UP_S = 90.0  # and have the shelf on board within this time
SETTLE_S = 3.0  # after docking ends, the robot's status may take a moment to show the shelf on board
ALERT_SEC = 8.0


def _log(msg: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} {msg}", flush=True)


def standing_at(shelf: ShelfInfo, places: list[Place]) -> Place | None:
    """The saved place a shelf stands at, if any: the shelf is SHELF_BEHIND_M behind it (seen on 2026-11-09:
    the office shelf 0.40 m behind its home place, which faces away from it)."""
    def off(p: Place) -> float:
        return math.hypot(p.x - SHELF_BEHIND_M * math.cos(p.theta) - shelf.x,
                          p.y - SHELF_BEHIND_M * math.sin(p.theta) - shelf.y)
    near = [p for p in places if off(p) < AT_PLACE_M]
    return min(near, key=off) if near else None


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

    def start(self, shelf: ShelfInfo, to: Place, home: bool, at: Place | None) -> CommandResult:
        """Carry `shelf` to `to` (its home when `home`: the robot's own return then sets it down). `at` is the
        place it stands at (see standing_at); None only when it is already on board."""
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
        threading.Thread(target=self._run, args=(job, shelf, to, finish, None if aboard == shelf.id else at),
                         daemon=True, name="shelf").start()
        return CommandResult(ok=True)

    def cancel(self) -> None:
        with self.lock:
            self.job += 1
            self.shelf = None

    def _current(self, job: int) -> bool:
        with self.lock:
            return job == self.job

    def _run(self, job: int, shelf: ShelfInfo, to: Place, finish: Finish, at: Place | None) -> None:
        steps = []
        if at is not None:
            _, pose = self.robot.get("pose")
            if pose is None or math.hypot(pose[0] - at.x, pose[1] - at.y) > THERE_M:
                steps.append(lambda: self._drive(job, self.go(at.x, at.y, Finish(kind="place", place=at.id),
                                                              shelf.name)))
            steps.append(lambda: self._pick_up(job, shelf, at))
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

    def _pick_up(self, job: int, shelf: ShelfInfo, at: Place) -> tuple[bool, Note | None]:
        """The robot's own docking takes the shelf at the place; then the right shelf must be on board."""
        result = self.robot.dock_shelf_at(at.id)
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
