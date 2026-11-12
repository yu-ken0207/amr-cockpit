"""Moving a shelf around keep-out zones the robot does not know about.

The robot's own shelf commands drive from wherever it is to the shelf and on to the destination by its own
route, which can cross a zone. So the cockpit splits a move into three steps and plans the long parts itself:

1. approach: a cockpit route to stand beside the shelf, where the robot stood when it set the shelf down;
2. pick up: the robot's own docking at the saved place the shelf stands at, backing under it as its own moves do;
3. carry: a cockpit route planned for the wider footprint, with the robot's own shelf command for the last
   bit, so the shelf is set down where the robot's app expects it (at the place, or at the shelf's home).

A shelf already on board skips the first two steps. A shelf that stands at no saved place (set down halfway)
can only be picked up by the robot's own shelf command, so the server leaves that move to the robot.
A delivery (delivery.py) keeps the shelf on board at the place: the carry ends with the cockpit's own drive onto
the place, where the robot would have set it down, and no set down. Runs on the server, like routes.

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

SPACING_M = 0.4  # shelf to robot after the robot set it down and got out from under it
AT_PLACE_M = 0.25  # how close to its spot a shelf must be to count as standing at the place
THERE_M = 0.3  # a robot this close to the place needs no drive there (it just set the shelf down, say)
PICK_UP_START_S = 5.0  # the robot must start docking within this time
PICK_UP_S = 90.0  # and have the shelf on board within this time
SETTLE_S = 3.0  # after docking ends, the robot's status may take a moment to show the shelf on board
ALERT_SEC = 8.0


def _log(msg: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} {msg}", flush=True)


def standing_at(shelf: ShelfInfo, places: list[Place]) -> tuple[Place, tuple[float, float]] | None:
    """The saved place a shelf stands at, and where the robot stood after setting it down there. Seen on a
    Kachaka on 2026-11-09: at its home the shelf stands SPACING_M behind the place, which faces away from it,
    and the robot drives out forwards onto the place; at any other place the shelf stands on the place and the
    robot backs out to SPACING_M behind it, still facing the place's way."""
    best = None
    for p in places:
        behind = (p.x - SPACING_M * math.cos(p.theta), p.y - SPACING_M * math.sin(p.theta))
        for shelf_at, robot_at in ((behind, (p.x, p.y)), ((p.x, p.y), behind)):
            off = math.hypot(shelf_at[0] - shelf.x, shelf_at[1] - shelf.y)
            if off < AT_PLACE_M and (best is None or off < best[0]):
                best = (off, p, robot_at)
    return None if best is None else (best[1], best[2])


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
        self.outcomes: dict[int, tuple[bool, Note | None]] = {}  # job -> (done, why not)
        self.done = threading.Condition(self.lock)

    @property
    def alert(self) -> Note | None:
        """Why the last move stopped early, for a few seconds."""
        a = self._alert
        return a[0] if a and time.time() - a[1] < ALERT_SEC else None

    def start(self, shelf: ShelfInfo, to: Place, home: bool,
              at: tuple[Place, tuple[float, float]] | None, keep: bool = False) -> CommandResult:
        """Carry `shelf` to `to` (its home when `home`: the robot's own return then sets it down). `at` is the
        place it stands at and where to stand beside it (see standing_at); None only when it is on board. `keep`:
        it stays on board at the place. The move's number is `job` once it has started (see wait)."""
        _, status = self.robot.get("status")
        aboard = status["shelf"] if status else None
        if aboard and aboard != shelf.id:
            return CommandResult(ok=False, detail="shelf_other")
        with self.lock:
            self.job += 1
            job = self.job
            self.shelf = shelf
        self._alert = None
        finish = Finish(kind="point", yaw=to.theta) if keep else Finish(kind="shelf", place=None if home else to.id,
                                                                         shelf=shelf.id)
        threading.Thread(target=self._run, args=(job, shelf, to, finish, None if aboard == shelf.id else at),
                         daemon=True, name="shelf").start()
        return CommandResult(ok=True)

    def cancel(self) -> None:
        with self.lock:
            self._end(self.job, False, None)
            self.job += 1
            self.shelf = None

    def wait(self, job: int, timeout: float | None = None) -> tuple[bool, Note | None] | None:
        """How move `job` ended: (done, why not; None when someone cancelled it), or None while it runs."""
        with self.done:
            self.done.wait_for(lambda: job in self.outcomes, timeout)
            return self.outcomes.get(job)

    def _end(self, job: int, ok: bool, why: Note | None) -> None:
        """Holds self.lock. The first word counts."""
        if job and job not in self.outcomes:
            self.outcomes[job] = (ok, why)
            for old in [k for k in self.outcomes if k < job - 50]:
                del self.outcomes[old]
            self.done.notify_all()

    def _current(self, job: int) -> bool:
        with self.lock:
            return job == self.job

    def _run(self, job: int, shelf: ShelfInfo, to: Place, finish: Finish,
             at: tuple[Place, tuple[float, float]] | None) -> None:
        steps = []
        if at is not None:
            place, (bx, by) = at
            _, pose = self.robot.get("pose")
            if pose is None or math.hypot(pose[0] - bx, pose[1] - by) > THERE_M:
                beside = Finish(kind="point", yaw=place.theta)
                steps.append(lambda: self._drive(job, self.go(bx, by, beside, shelf.name, reach=True)))
            steps.append(lambda: self._pick_up(job, shelf, place))
        if finish.kind == "point":  # kept on board: onto the place, where the robot would set it down
            steps.append(lambda: self._drive(job, self.go(to.x, to.y, finish, to.name, self.carried(shelf), reach=True)))
        else:
            steps.append(lambda: self._drive(job, self.go(to.x, to.y, finish, to.name, self.carried(shelf))))
            steps.append(lambda: self._set_down(job))
        ok, why = False, None
        for step in steps:
            ok, why = step()
            if not ok or not self._current(job):
                break
        with self.lock:
            current = job == self.job
            if current:
                self.shelf = None
            self._end(job, ok and current, why)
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

    def _set_down(self, job: int) -> tuple[bool, Note | None]:
        """The robot's own command at the end must have left the shelf behind."""
        t0 = time.time()
        while self._current(job):
            _, status = self.robot.get("status")
            if status and not status["shelf"]:
                return True, None
            if time.time() - t0 > SETTLE_S:
                return False, Note(code="shelf_not_set_down")
            time.sleep(0.2)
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
