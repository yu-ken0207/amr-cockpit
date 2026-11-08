"""Drive along a route the cockpit planned (it avoids keep-out zones), one leg at a time.

Each leg is a normal "go to pose" for the robot, so its own obstacle avoidance stays in charge. The cockpit
only adds corners where the robot has to be steered around a keep-out zone it does not know about: the map
can be out of date, and forcing the robot through every corner of the cockpit's plan once sent a Kachaka
into a gap a cabinet now blocks. Runs on the server, so it keeps going if the page is closed.
"""
from __future__ import annotations

import math
import threading
import time
from dataclasses import dataclass
from typing import Literal

from . import zones as zone_ops
from .adapters.base import CommandResult, RobotAdapter
from .protocol import Note, RouteProgress, Zone

ARRIVE_M = 0.4  # close enough to a corner to start the next leg
MERGE_M = 0.3  # corners closer than this are merged
ROOM_M = 0.15  # beyond the body's half width, how far straight lines between corners stay from zones
START_WAIT_S = 5.0  # the robot must start a leg within this time
ERROR_GRACE_S = 3.0  # a robot error lasting this long during a leg ends the route
STUCK_S, PROGRESS_M = 30.0, 0.2  # not this much closer to the leg's end in this long ends the route
ALERT_SEC = 8.0


@dataclass(frozen=True)
class Finish:
    """How the last leg ends: stopping at a point, the robot's own drive to a saved place, or docking."""
    kind: Literal["point", "place", "home"]
    yaw: float | None = None  # point only; None faces the way it came
    place: str | None = None  # place only


def _log(msg: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} {msg}", flush=True)


def _hits(a: tuple[float, float], b: tuple[float, float], zones: list[Zone], room: float) -> bool:
    """Does the segment a-b come within `room` of a zone? (Liang-Barsky clipping against each grown box.)"""
    for z in zones:
        z = zone_ops.normalized(z)
        lo, hi = 0.0, 1.0
        dx, dy = b[0] - a[0], b[1] - a[1]
        for p, q in ((-dx, a[0] - (z.x1 - room)), (dx, (z.x2 + room) - a[0]),
                     (-dy, a[1] - (z.y1 - room)), (dy, (z.y2 + room) - a[1])):
            if abs(p) < 1e-12:
                if q < 0:
                    break
            elif p < 0:
                lo = max(lo, q / p)
            else:
                hi = min(hi, q / p)
            if lo > hi:
                break
        else:
            return True
    return False


def legs(points: list[tuple[float, float]], final_yaw: float | None, zones: list[Zone] = (),
         room: float = 0.0) -> list[tuple[float, float, float]]:
    """Corners to visit after the start, each facing the next one; the last uses final_yaw if given.
    A corner stays only if going straight past it would come within `room` of a keep-out zone."""
    merged = [points[0]]
    for p in points[1:]:
        if math.hypot(p[0] - merged[-1][0], p[1] - merged[-1][1]) >= MERGE_M or p is points[-1]:
            merged.append(p)
    if len(merged) > 2 and math.hypot(merged[-1][0] - merged[-2][0], merged[-1][1] - merged[-2][1]) < MERGE_M:
        del merged[-2]
    pts, i = [merged[0]], 0
    while i < len(merged) - 1:
        j = len(merged) - 1
        while j > i + 1 and _hits(pts[-1], merged[j], zones, room):
            j -= 1
        pts.append(merged[j])
        i = j
    out = []
    for i in range(1, len(pts)):
        x, y = pts[i]
        if i + 1 < len(pts):
            yaw = math.atan2(pts[i + 1][1] - y, pts[i + 1][0] - x)
        elif final_yaw is not None:
            yaw = final_yaw
        else:
            yaw = math.atan2(y - pts[i - 1][1], x - pts[i - 1][0])
        out.append((x, y, yaw))
    return out


class RouteRunner:
    def __init__(self, robot: RobotAdapter, zones):
        self.robot = robot
        self.zones = zones  # callable returning the current zones
        self.lock = threading.Lock()
        self.progress: RouteProgress | None = None
        self.leg_target: tuple[float, float] | None = None  # where the current leg ends, while following
        self.run_id = 0
        self._alert: tuple[Note, float] | None = None

    @property
    def alert(self) -> Note | None:
        """Why the last route stopped early, for a few seconds."""
        a = self._alert
        return a[0] if a and time.time() - a[1] < ALERT_SEC else None

    def start(self, points: list[tuple[float, float]], finish: Finish, name: str) -> CommandResult:
        self._alert = None
        zones: list[Zone] = self.zones()
        body = self.robot.body
        steps = legs(points, finish.yaw, zones, max(abs(body.y0), abs(body.y1)) + ROOM_M)
        if not steps:
            return CommandResult(ok=True)
        if any(zone_ops.containing(zones, x, y) for x, y, _ in steps):
            return CommandResult(ok=False, detail="goal_in_zone")
        with self.lock:
            self.run_id += 1
            run = self.run_id
            gx, gy, _ = steps[-1]
            self.progress = RouteProgress(name=name, kind=finish.kind, leg=1, legs=len(steps), goal=(gx, gy),
                                          corners=[(x, y) for x, y, _ in steps])
        threading.Thread(target=self._run, args=(run, steps, finish), daemon=True, name="route").start()
        return CommandResult(ok=True)

    def cancel(self) -> None:
        with self.lock:
            self.run_id += 1
            self.progress = None
            self.leg_target = None

    def _current(self, run: int) -> bool:
        with self.lock:
            return run == self.run_id

    def _run(self, run: int, steps, finish: Finish) -> None:
        for i, (x, y, yaw) in enumerate(steps):
            if not self._current(run):
                return
            with self.lock:
                if self.progress:
                    self.progress = self.progress.model_copy(update={"leg": i + 1})
                self.leg_target = (x, y)
            last = i == len(steps) - 1
            if last and finish.kind == "home":
                result = self.robot.return_home()
            elif last and finish.kind == "place":
                result = self.robot.move_to_location(finish.place)
            else:
                result = self.robot.move_to_pose(x, y, yaw)
            if not result.ok:
                _log(f"route leg {i + 1}/{len(steps)} refused: code={result.code} {result.detail}")
                self._stopped(run, i + 1, len(steps))
                break
            done, why = self._wait_leg(run, (x, y))
            if why is not None:
                _log(f"route given up on leg {i + 1}/{len(steps)}: {why.code} {why.params}")
                try:
                    self.robot.cancel()
                except Exception as e:  # noqa: BLE001  the alert still tells the user
                    _log(f"cancel failed: {type(e).__name__}")
                self._stopped(run, i + 1, len(steps), why)
                break
            if not done or not self._near(x, y, ARRIVE_M if not last else ARRIVE_M * 2):
                _log(f"route stopped on leg {i + 1}/{len(steps)}")
                self._stopped(run, i + 1, len(steps))
                break
        with self.lock:
            if run == self.run_id:
                self.progress = None
                self.leg_target = None

    def _stopped(self, run: int, leg: int, total: int, why: Note | None = None) -> None:
        if self._current(run):  # not when the user cancelled
            note = why or Note(code="route_failed")
            self._alert = (note.model_copy(update={"params": {**note.params, "leg": leg, "legs": total}}), time.time())

    def _wait_leg(self, run: int, goal: tuple[float, float]) -> tuple[bool, Note | None]:
        """Wait for the robot to start and finish its command: (finished, why it was given up). Gives up when the
        robot keeps reporting an error, or stops getting closer: a Kachaka that cannot pass a gap keeps trying."""
        started, t0 = False, time.time()
        error_since: float | None = None
        best, best_at = math.inf, time.time()
        while self._current(run):
            _, status = self.robot.get("status")
            now = time.time()
            if status and status["command"]:
                started = True
                errors = status["errors"]
                error_since = (error_since or now) if errors else None
                if error_since is not None and now - error_since >= ERROR_GRACE_S:
                    return False, Note(code="route_blocked", params={"codes": ", ".join(str(e["code"]) for e in errors)})
                dist = self._distance(goal)
                if dist is not None and dist < best - PROGRESS_M:
                    best, best_at = dist, now
                elif now - best_at >= STUCK_S:
                    return False, Note(code="route_stuck")
            elif started or now - t0 > START_WAIT_S:
                return started, None
            time.sleep(0.2)
        return False, None

    def _distance(self, goal: tuple[float, float]) -> float | None:
        _, pose = self.robot.get("pose")
        return None if pose is None else math.hypot(pose[0] - goal[0], pose[1] - goal[1])

    def _near(self, x: float, y: float, tol: float) -> bool:
        _, pose = self.robot.get("pose")
        return pose is not None and math.hypot(pose[0] - x, pose[1] - y) <= tol
