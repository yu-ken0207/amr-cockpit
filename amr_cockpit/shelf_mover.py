"""Moving a shelf around keep-out zones the robot does not know about.

Only the robot knows how to get under a shelf: which side is open, and where the shelf stands when it was pushed. So the
robot's own shelf command picks it up and sets it down, and the cockpit does what the robot cannot:

1. near: with keep-out zones on the map, a cockpit route to near the shelf;
2. fetch: the robot's own move. Without zones it does all of it. With zones it is let go of once the shelf is on board;
3. carry: then a cockpit route planned for the wider footprint, with the robot's own shelf command for the last bit;
4. out: a robot that ended its command still under the shelf it set down is driven straight out, slowly.

A shelf already on board skips the first two. A delivery (delivery.py) keeps the shelf on board at the place: the carry
ends with the cockpit's own drive onto the place, and no set down. Runs on the server, like routes.

Until 2026-12-23 the cockpit chose the side of the shelf from where the robot had stood on 2026-11-09. That day the robot
left a shelf by the other side; the cockpit drove to the wall behind it and pushed it askew, trying four times. The robot's
own command then found that shelf, 40 cm off its spot, and took it home.
"""
from __future__ import annotations

import math
import threading
import time
import traceback
from typing import Callable

from .adapters.base import CommandResult, Place, RobotAdapter, ShelfInfo
from .asked import wanted
from .protocol import Note
from .route_runner import ARRIVE_M, Finish, RouteRunner

SPACING_M = 0.4  # shelf to robot once the robot is out from under it
AT_PLACE_M = 0.25  # how close to a place a shelf must be to count as standing at it
AT_HOME_M = 0.7  # at its home it may stand behind the place (0.4 m on 2026-11-09)
UNDER_M = 0.25  # a robot this close to the middle of a shelf it has set down is still under it
START_S = 5.0  # the robot must start its command within this time
STILL_S = 60.0  # its own command is given up when the robot has not got anywhere for this long
MOVED_M = 0.15  # ...by less than this
ABOARD_S = 1.0  # the shelf is on board this long before the cockpit takes over
SETTLE_S = 3.0  # after a command ends, the robot's status may take a moment to show the shelf
ALERT_SEC = 8.0


def _log(msg: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} {msg}", flush=True)


def place_of(shelf: ShelfInfo, places: list[Place]) -> Place | None:
    """The saved place a shelf stands at, or None."""
    near = [(math.hypot(p.x - shelf.x, p.y - shelf.y), p) for p in places]
    near = [(d, p) for d, p in near if d < (AT_HOME_M if p.id == shelf.home else AT_PLACE_M)]
    return min(near, key=lambda o: o[0])[1] if near else None


class ShelfMover:
    """`go(x, y, finish, name, half_width)` starts a cockpit route (see Cockpit.go); `carried(shelf)` is the half width of
    the robot with that shelf on board; `out(shelf, going)` drives the robot straight out from under a shelf while `going()`
    holds, and says whether it got out; `failed(shelf, why)` is told when a move stopped early, not when someone stopped it."""

    def __init__(self, robot: RobotAdapter, route: RouteRunner, go: Callable[..., CommandResult],
                 carried: Callable[[ShelfInfo], float], out: Callable[[ShelfInfo, Callable[[], bool]], bool],
                 failed: Callable[[ShelfInfo, Note], None] = lambda shelf, why: None):
        self.robot, self.route, self.go, self.carried, self.out, self.failed = robot, route, go, carried, out, failed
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

    def start(self, shelf: ShelfInfo, to: Place, place: str | None, near: tuple[float, float, float] | None,
              whole: bool, keep: bool = False) -> CommandResult:
        """Carry `shelf` to the saved place `place` (its home when None); `to` is where the cockpit's own route there
        ends. `near`: where to drive before the robot's own command, if anywhere. `whole`: the robot's own command does
        all of it. `keep`: it stays on board at the place. The move's number is `job` once it has started (see wait)."""
        _, status = self.robot.get("status")
        aboard = status["shelf"] if status else None
        if aboard and aboard != shelf.id:
            return CommandResult(ok=False, detail="shelf_other")
        with self.lock:
            if not wanted():  # stopped while the way was planned (asked.py)
                return CommandResult(ok=False, detail="cancelled")
            self.job += 1
            job = self.job
            self.shelf = shelf
        self._alert = None
        drive = lambda *a, near=None, **kw: lambda: self._drive(job, self.go(*a, **kw), near)  # noqa: E731
        steps = []
        if aboard != shelf.id:
            if near is not None:
                steps.append(drive(near[0], near[1], Finish(kind="point", yaw=near[2]), shelf.name, near=near[:2]))
            steps.append(lambda: self._fetch(job, shelf, place, whole))
        if keep:  # onto the place, where the robot would set it down
            steps.append(drive(to.x, to.y, Finish(kind="point", yaw=to.theta), to.name, self.carried(shelf), reach=True))
        else:
            if aboard == shelf.id or not whole:
                steps.append(drive(to.x, to.y, Finish(kind="shelf", place=place, shelf=shelf.id), to.name, self.carried(shelf)))
            steps += [lambda: self._set_down(job), lambda: self._out(job, shelf)]
        threading.Thread(target=self._run, args=(job, shelf, steps), daemon=True, name="shelf").start()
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

    def _run(self, job: int, shelf: ShelfInfo, steps: list[Callable[[], tuple[bool, Note | None]]]) -> None:
        ok, why = False, None
        try:
            for step in steps:
                ok, why = step()
                if not ok or not self._current(job):
                    break
        except Exception:  # noqa: BLE001  a bug or a robot out of reach must not leave the shelf marked as moving
            _log("shelf move failed:\n" + traceback.format_exc())
            ok, why = False, Note(code="route_failed")
        with self.lock:
            current = job == self.job
            if current:
                self.shelf = None
            self._end(job, ok and current, why)
        if current and why is not None:  # not when someone cancelled it
            _log(f"shelf move stopped: {why.code} {why.params}")
            self._alert = (why, time.time())
            self.failed(shelf, why)

    def _drive(self, job: int, started: CommandResult, near: tuple[float, float] | None = None) -> tuple[bool, Note | None]:
        """Follow a route the cockpit started: (arrived, why not). `near`: a spot only to be near of, where the robot's own
        command follows. On 2026-12-23 a Kachaka turned to and fro 0.1 m from such a spot until the route was given up."""
        if not started.ok:
            code = started.detail if started.detail in ("goal_in_zone", "no_route") else "route_failed"
            return False, Note(code=code)
        run = self.route.run_id
        if not self._current(job):  # cancelled while its way was planned: it set off after the stop
            self.route.cancel()
            self.robot.cancel()
            return False, None
        while self._current(job):
            outcome, why = self.route.wait(run, 0.5)
            _, pose = self.robot.get("pose")
            if near is not None and outcome != "cancelled" and pose is not None and math.dist(pose[:2], near) < ARRIVE_M:
                self.route.cancel()
                self.robot.cancel()
                return self._stands_still(job)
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

    def _out(self, job: int, shelf: ShelfInfo) -> tuple[bool, Note | None]:
        """The robot must not end under the shelf. A Kachaka did on 2026-12-23 (11003, "could not get away from the
        shelf") with a partition behind it, and drove straight out when told to."""
        stands = next((s for s in self.robot.shelves() if s.id == shelf.id), None)
        _, pose = self.robot.get("pose")
        if stands is None or pose is None or math.hypot(pose[0] - stands.x, pose[1] - stands.y) > UNDER_M:
            return True, None
        _log("still under the shelf it set down: straight out")
        if self.out(stands, lambda: self._current(job)):
            return True, None
        return False, Note(code="shelf_under") if self._current(job) else None

    def _fetch(self, job: int, shelf: ShelfInfo, place: str | None, whole: bool) -> tuple[bool, Note | None]:
        """The robot's own command, to its end (`whole`) or until the shelf is on board."""
        with self.route.sending:  # a route started after a stop waits until this one is stopped too
            if not self._current(job):
                return False, None
            try:
                result = self.robot.move_shelf(shelf.id, place) if place else self.robot.return_shelf(shelf.id)
            finally:
                if not self._current(job):  # cancelled while it was sent: it may have come after the stop
                    self.robot.cancel()
        if not result.ok:
            _log(f"fetching the shelf refused: code={result.code} {result.detail}")
            return False, Note(code="shelf_not_docked")
        t0 = time.time()
        started, had, aboard_at, ended = False, False, None, None
        still, still_at = None, t0
        while self._current(job):
            _, status = self.robot.get("status")
            _, pose = self.robot.get("pose")
            now = time.time()
            running = bool(status and status["command"])
            aboard = bool(status and status["shelf"] == shelf.id)
            started, had = started or running, had or aboard
            aboard_at = (aboard_at or now) if aboard else None
            ended = None if running else ended or now
            if not whole and aboard_at is not None and now - aboard_at >= ABOARD_S:
                self.robot.cancel()
                return self._stands_still(job)
            if whole and had and not aboard and not running:
                return True, None
            if pose is not None and (still is None or math.hypot(pose[0] - still[0], pose[1] - still[1]) > MOVED_M):
                still, still_at = pose, now
            if running and now - still_at > STILL_S:
                self.robot.cancel()
                return False, Note(code="route_stuck") if had else Note(code="shelf_not_docked")
            if ended is not None and now - ended > (SETTLE_S if started else START_S):
                return False, Note(code="shelf_not_set_down" if had else "shelf_not_docked")
            time.sleep(0.2)
        return False, None

    def _stands_still(self, job: int) -> tuple[bool, Note | None]:
        """The robot's command let go of is over before the cockpit's route starts."""
        t0 = time.time()
        while self._current(job) and time.time() - t0 < START_S:
            _, status = self.robot.get("status")
            if status and not status["command"]:
                return True, None
            time.sleep(0.1)
        return False, Note(code="route_failed") if self._current(job) else None
