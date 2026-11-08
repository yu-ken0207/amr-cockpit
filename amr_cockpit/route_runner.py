"""Drive along a route the cockpit planned (it avoids keep-out zones), one leg at a time.

Each leg is a normal "go to pose" for the robot, so its own obstacle avoidance stays in charge; the
cockpit only picks the corners. Runs on the server, so it keeps going if the page is closed.
"""
from __future__ import annotations

import math
import threading
import time

from . import zones as zone_ops
from .adapters.base import CommandResult, RobotAdapter
from .protocol import Note, RouteProgress, Zone

ARRIVE_M = 0.4  # close enough to a corner to start the next leg
MERGE_M = 0.3  # corners closer than this are merged
START_WAIT_S = 5.0  # the robot must start a leg within this time
ALERT_SEC = 8.0


def _log(msg: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} {msg}", flush=True)


def legs(points: list[tuple[float, float]], final_yaw: float | None) -> list[tuple[float, float, float]]:
    """Corners to visit after the start, each facing the next one; the last uses final_yaw if given."""
    pts = [points[0]]
    for p in points[1:]:
        if math.hypot(p[0] - pts[-1][0], p[1] - pts[-1][1]) >= MERGE_M or p is points[-1]:
            pts.append(p)
    if len(pts) > 2 and math.hypot(pts[-1][0] - pts[-2][0], pts[-1][1] - pts[-2][1]) < MERGE_M:
        del pts[-2]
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
        self.run_id = 0
        self._alert: tuple[Note, float] | None = None

    @property
    def alert(self) -> Note | None:
        """Why the last route stopped early, for a few seconds."""
        a = self._alert
        return a[0] if a and time.time() - a[1] < ALERT_SEC else None

    def start(self, points: list[tuple[float, float]], final_yaw: float | None, final_location: str | None,
              name: str) -> CommandResult:
        self._alert = None
        steps = legs(points, final_yaw)
        if not steps:
            return CommandResult(ok=True)
        zones: list[Zone] = self.zones()
        if any(zone_ops.containing(zones, x, y) for x, y, _ in steps):
            return CommandResult(ok=False, detail="goal_in_zone")
        with self.lock:
            self.run_id += 1
            run = self.run_id
            gx, gy, _ = steps[-1]
            self.progress = RouteProgress(name=name, leg=1, legs=len(steps), goal=(gx, gy), corners=[(x, y) for x, y, _ in steps])
        threading.Thread(target=self._run, args=(run, steps, final_location), daemon=True, name="route").start()
        return CommandResult(ok=True)

    def cancel(self) -> None:
        with self.lock:
            self.run_id += 1
            self.progress = None

    def _current(self, run: int) -> bool:
        with self.lock:
            return run == self.run_id

    def _run(self, run: int, steps, final_location: str | None) -> None:
        for i, (x, y, yaw) in enumerate(steps):
            if not self._current(run):
                return
            with self.lock:
                if self.progress:
                    self.progress = self.progress.model_copy(update={"leg": i + 1})
            last = i == len(steps) - 1
            result = self.robot.move_to_location(final_location) if last and final_location else self.robot.move_to_pose(x, y, yaw)
            if not result.ok:
                _log(f"route leg {i + 1}/{len(steps)} refused: code={result.code} {result.detail}")
                self._stopped(run, i + 1, len(steps))
                break
            if not self._wait_leg(run) or not self._near(x, y, ARRIVE_M if not last else ARRIVE_M * 2):
                _log(f"route stopped on leg {i + 1}/{len(steps)}")
                self._stopped(run, i + 1, len(steps))
                break
        with self.lock:
            if run == self.run_id:
                self.progress = None

    def _stopped(self, run: int, leg: int, total: int) -> None:
        if self._current(run):  # not when the user cancelled
            self._alert = (Note(code="route_failed", params={"leg": leg, "legs": total}), time.time())

    def _wait_leg(self, run: int) -> bool:
        """Wait for the robot to start and finish its command. False if this run was cancelled."""
        started, t0 = False, time.time()
        while self._current(run):
            _, status = self.robot.get("status")
            busy = bool(status and status["command"])
            if busy:
                started = True
            elif started or time.time() - t0 > START_WAIT_S:
                return started
            time.sleep(0.2)
        return False

    def _near(self, x: float, y: float, tol: float) -> bool:
        _, pose = self.robot.get("pose")
        return pose is not None and math.hypot(pose[0] - x, pose[1] - y) <= tol
