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
import traceback
from dataclasses import dataclass
from typing import Literal

from . import zones as zone_ops
from .adapters.base import CommandResult, RobotAdapter
from .asked import wanted
from .protocol import Note, RouteProgress, Zone

ONWARD_M = 1.0  # this far along the way is looked at when it is shut
ARRIVE_M = 0.4  # close enough to a corner to start the next leg
MERGE_M = 0.3  # corners closer than this are merged
ROOM_M = 0.15  # beyond the body's half width, how far straight lines between corners stay from zones
START_WAIT_S = 5.0  # the robot must start a leg within this time
FRESH_WAIT_S = 30.0  # no state read since the leg's command went out for this long: the robot does not answer
ERROR_GRACE_S = 3.0  # a robot error lasting this long during a leg ends the route
STUCK_S, PROGRESS_M = 30.0, 0.2  # not this much closer to the leg's end in this long ends the route
# ...except within this distance of a dock or saved place: the robot's own final approach (turning, backing onto
# the dock) gains little distance for a while. On 2026-11-08 the rule cut a docking short 27 cm from the dock.
FINAL_APPROACH_M = 1.0
DOCK_WAIT_S = 8.0  # after going home, charging must start within this; the dock is tried again if not
DOCK_TRIES = 3  # the robot's own docking is asked for this many times before the route fails
LATE_CANCEL_S = 4.0  # a stop may reach the robot after the next command and end that one (2026-12-24: "no way there" 2 s after it set off)
# A corner it cannot get to this near the dock is left for the robot's own way home. On 2026-11-21 a Kachaka could
# not reach the corner 0.35 m before its dock ("the way is too narrow"), the route ended there and it stood beside
# the dock without charging; its own docking, asked for by hand, took it in.
HOME_OWN_M = 2.0
# A planned corner this close to a zone (beyond the room kept from it) is always driven to. Between two corners
# the robot picks its own way, and near a zone it must not: on 2026-11-09 a robot carrying a shelf, sent to a
# corner beyond a zone, took its own way along the open corridor and into the zone.
CORNER_KEEP_M = 1.0
# Routes that end with the robot's own command (docking, a saved place, setting a shelf down) get a corner this far
# before the goal on the planned way; near a zone it is kept like any corner, so the robot's own command covers
# only the last metre there.
OWN_LEG_M = 1.0
ALERT_SEC = 8.0
# A command the robot does not answer is asked again. On 2026-11-25 one "go to pose" timed out after 3 s between two
# stops of a patrol, the exception ended the route's thread without the route ending, the patrol waited for it all
# night, and the robot stood where it was until its battery ran flat.
ASK_TRIES, ASK_WAIT_S = 3, 2.0


@dataclass(frozen=True)
class Finish:
    """How the last leg ends: stopping at a point, the robot's own drive to a saved place, docking, or the
    robot's own command setting down the shelf it carries (at a saved place, or at the shelf's home)."""
    kind: Literal["point", "place", "home", "shelf"]
    yaw: float | None = None  # point only; None faces the way it came
    place: str | None = None  # place; shelf: where it goes, None for the shelf's home
    shelf: str | None = None  # shelf only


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


def _from_zones(p: tuple[float, float], zones: list[Zone]) -> float:
    """Distance from a point to the nearest zone (0 inside one)."""
    best = math.inf
    for z in zones:
        z = zone_ops.normalized(z)
        best = min(best, math.hypot(max(z.x1 - p[0], 0.0, p[0] - z.x2), max(z.y1 - p[1], 0.0, p[1] - z.y2)))
    return best


def before_goal(points: list[tuple[float, float]], d: float) -> list[tuple[float, float]]:
    """The route with an extra point `d` before its goal along the way (unchanged if it is shorter than that)."""
    left = d
    for i in range(len(points) - 1, 0, -1):
        (ax, ay), (bx, by) = points[i - 1], points[i]
        seg = math.hypot(bx - ax, by - ay)
        if seg > left:
            f = left / seg
            return [*points[:i], (bx + (ax - bx) * f, by + (ay - by) * f), *points[i:]]
        left -= seg
    return list(points)


def legs(points: list[tuple[float, float]], final_yaw: float | None, zones: list[Zone] = (),
         room: float = 0.0, keep: list[tuple[float, float]] = ()) -> list[tuple[float, float, float]]:
    """Corners to visit after the start, each facing the next one; the last uses final_yaw if given.
    A corner stays if going straight past it would come within `room` of a keep-out zone, or if it lies within
    CORNER_KEEP_M of that room, or if it is one of `keep` (points to pass on the way)."""
    kept = lambda p: any(math.hypot(p[0] - k[0], p[1] - k[1]) < 0.05 for k in keep)  # noqa: E731
    merged = [points[0]]
    for p in points[1:]:
        if math.hypot(p[0] - merged[-1][0], p[1] - merged[-1][1]) >= MERGE_M or p is points[-1]:
            merged.append(p)
    if len(merged) > 2 and math.hypot(merged[-1][0] - merged[-2][0], merged[-1][1] - merged[-2][1]) < MERGE_M:
        del merged[-2]
    pts, i, last = [merged[0]], 0, len(merged) - 1
    while i < last:
        j = next((k for k in range(i + 1, last) if _from_zones(merged[k], zones) < room + CORNER_KEEP_M
                  or kept(merged[k])), last)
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


def onward(points: list[tuple[float, float]], pose, m: float = ONWARD_M) -> float | None:
    """The heading, from where the robot stands, of the planned way `m` farther along it than the point nearest to the
    robot: where to look for what shut the way."""
    if pose is None or len(points) < 2:
        return None
    best, at, k = math.inf, points[0], 0
    for i, ((ax, ay), (bx, by)) in enumerate(zip(points, points[1:])):
        n = (bx - ax) ** 2 + (by - ay) ** 2
        t = max(0.0, min(1.0, ((pose[0] - ax) * (bx - ax) + (pose[1] - ay) * (by - ay)) / n)) if n else 0.0
        q = (ax + t * (bx - ax), ay + t * (by - ay))
        if (d := math.dist(q, pose[:2])) < best:
            best, at, k = d, q, i
    for p in points[k + 1:]:
        if (d := math.dist(at, p)) >= m:
            at = (at[0] + (p[0] - at[0]) * m / d, at[1] + (p[1] - at[1]) * m / d)
            break
        m, at = m - d, p
    return math.atan2(at[1] - pose[1], at[0] - pose[0]) if math.dist(at, pose[:2]) > 0.1 else None


class RouteRunner:
    def __init__(self, robot: RobotAdapter, zones):
        self.robot = robot
        self.zones = zones  # callable returning the current zones
        self.lock = threading.Lock()
        self.progress: RouteProgress | None = None
        self.leg_target: tuple[float, float] | None = None  # where the current leg ends, while following
        self.planned: list[tuple[float, float]] = []  # the whole planned route of the latest run
        self.run_id = 0
        self._alert: tuple[Note, float] | None = None
        self._cut_at = 0.0  # when a route was cancelled last (time.monotonic())
        self.outcomes: dict[int, tuple[str, Note | None]] = {}  # run id -> ("arrived" | "failed" | "cancelled", why)
        self.done = threading.Condition(self.lock)
        self.sending = threading.Lock()  # held while a command is on its way to the robot (_ask)

    @property
    def alert(self) -> Note | None:
        """Why the last route stopped early, for a few seconds."""
        a = self._alert
        return a[0] if a and time.time() - a[1] < ALERT_SEC else None

    def start(self, points: list[tuple[float, float]], finish: Finish, name: str,
              half_width: float | None = None, keep: list[tuple[float, float]] = ()) -> CommandResult:
        """`half_width`: of what drives, when wider than the robot (a shelf on board). `keep`: points on the way
        that stay corners of their own (see legs)."""
        self._alert = None
        self.planned = [tuple(p) for p in points]
        zones: list[Zone] = self.zones()
        body = self.robot.body
        half = max(abs(body.y0), abs(body.y1)) if half_width is None else half_width
        if finish.kind != "point":
            points = before_goal(points, OWN_LEG_M)
        steps = legs(points, finish.yaw, zones, half + ROOM_M, keep)
        if any(zone_ops.containing(zones, x, y) for x, y, _ in steps):
            return CommandResult(ok=False, detail="goal_in_zone")
        with self.lock:
            if not wanted():  # stopped while the way was planned (asked.py)
                return CommandResult(ok=False, detail="cancelled")
            self._end(self.run_id, "cancelled")
            self.run_id += 1
            run = self.run_id
            if not steps:  # already there
                self._end(run, "arrived")
                return CommandResult(ok=True)
            gx, gy, _ = steps[-1]
            self.progress = RouteProgress(name=name, kind=finish.kind, leg=1, legs=len(steps), goal=(gx, gy),
                                          corners=[(x, y) for x, y, _ in steps])
        threading.Thread(target=self._run, args=(run, steps, finish), daemon=True, name="route").start()
        return CommandResult(ok=True)

    def cancel(self) -> None:
        """Stop the route. The run number it moves on to is no route, and is told as cancelled too: whoever reads
        run_id just after a route they started was cancelled waits for that number (2026-12-18, the sentry halted
        as it set off to look closer at somebody, then waited out LEG_TIMEOUT_S for a route nobody started)."""
        with self.lock:
            self._cut_at = time.monotonic()
            self._end(self.run_id, "cancelled")
            self.run_id += 1
            self._end(self.run_id, "cancelled")
            self.progress = None
            self.leg_target = None

    def direct(self, call) -> CommandResult:
        """A command of the robot's own that is no route, for as long as it is wanted (asked.py)."""
        with self.sending:
            if not wanted():
                return CommandResult(ok=False, detail="cancelled")
            result = call()
            if not wanted():  # stopped while it was sent: it may have come after the stop
                self._cancel()
                return CommandResult(ok=False, detail="cancelled")
        return result

    def _end(self, run: int, outcome: str, why: Note | None = None) -> None:
        """Record how a run ended (the first word counts) and wake whoever waits for it. Holds self.lock."""
        if run and run not in self.outcomes:
            self.outcomes[run] = (outcome, why)
            for old in [k for k in self.outcomes if k < run - 50]:
                del self.outcomes[old]
            self.done.notify_all()

    def wait(self, run: int, timeout: float | None = None) -> tuple[str, Note | None]:
        """How run `run` ended: ("arrived" | "failed" | "cancelled", why), or ("running", None) after `timeout`."""
        with self.done:
            self.done.wait_for(lambda: run in self.outcomes, timeout)
            return self.outcomes.get(run, ("running", None))

    def _current(self, run: int) -> bool:
        with self.lock:
            return run == self.run_id

    def _ask(self, run: int, what: str, call) -> CommandResult:
        """A command to the robot; one it does not answer (a timeout, the link down) is asked again, and after
        ASK_TRIES is a command that failed. Never for a run that was cancelled: one command at a time, and one that
        was on its way while its run was cancelled is stopped before the next run may send its own. On 2026-12-31 a
        simulated robot told to stop and go home got the cancelled route's command after both, and drove on."""
        for k in range(ASK_TRIES):
            with self.sending:  # cancel() does not wait for this: a stop is never held up by a slow link
                if not self._current(run):
                    return CommandResult(ok=False, detail="cancelled")
                try:
                    result = call()
                except Exception as e:  # noqa: BLE001  whatever the link threw: the route ends, it does not hang
                    result = None  # it may drive all the same
                    _log(f"{what}: the robot did not answer ({type(e).__name__}), {k + 1}/{ASK_TRIES}")
                if not self._current(run):
                    _log(f"{what}: cancelled while it was sent; stopping the robot")
                    self._cancel()
                    return CommandResult(ok=False, detail="cancelled")
            if result is not None:
                return result
            if k + 1 < ASK_TRIES:
                time.sleep(ASK_WAIT_S)
        return CommandResult(ok=False, detail="robot_unreachable")

    def _run(self, run: int, steps, finish: Finish) -> None:
        try:
            self._legs(run, steps, finish)
        except Exception:  # noqa: BLE001  a bug must not leave whoever waits for the route waiting for ever
            _log("route failed:\n" + traceback.format_exc())
            with self.lock:
                if run == self.run_id:
                    self.progress = None
                    self.leg_target = None
                self._end(run, "failed", Note(code="route_failed"))

    def _legs(self, run: int, steps, finish: Finish) -> None:
        failed: Note | None = None
        n, i = len(steps), 0
        after_cut = time.monotonic() - self._cut_at < LATE_CANCEL_S
        while i < n:
            x, y, yaw = steps[i]
            if not self._current(run):
                return
            with self.lock:
                if self.progress:
                    self.progress = self.progress.model_copy(update={"leg": i + 1})
                self.leg_target = (x, y)
            last = i == n - 1
            began = time.monotonic()
            if last and finish.kind == "home":
                failed = self._home(run, (x, y), n)
                break
            if last and finish.kind == "place":
                result = self._ask(run, "go to a place", lambda: self.robot.move_to_location(finish.place))
            elif last and finish.kind == "shelf" and finish.place:
                result = self._ask(run, "move a shelf", lambda: self.robot.move_shelf(finish.shelf, finish.place))
            elif last and finish.kind == "shelf":
                result = self._ask(run, "return a shelf", lambda: self.robot.return_shelf(finish.shelf))
            else:
                result = self._ask(run, "go to a pose", lambda: self.robot.move_to_pose(x, y, yaw))  # noqa: B023
            if result.detail == "cancelled":
                return
            why: Note | None = None
            if not result.ok:
                _log(f"route leg {i + 1}/{n} refused: code={result.code} {result.detail}")
                ok = False
                if result.detail == "robot_unreachable":
                    why = Note(code="robot_unreachable")
            else:
                own_finish = last and finish.kind in ("place", "shelf")
                done, why = self._wait_leg(run, (x, y), None if last else ARRIVE_M, FINAL_APPROACH_M if own_finish else 0.0)
                if why is not None:
                    _log(f"route given up on leg {i + 1}/{n}: {why.code} {why.params}")
                    self._cancel()
                ok = why is None and done and self._near(x, y, ARRIVE_M if not last else ARRIVE_M * 2)
                if why is None and not ok:
                    _log(f"route stopped on leg {i + 1}/{n}")
            if not ok:
                if not self._current(run):
                    return
                if after_cut and result.ok and why is None and time.monotonic() - began < LATE_CANCEL_S:
                    after_cut = False
                    _log(f"route: leg {i + 1}/{n} ended as it began, by the stop just before it; sent once more")
                    continue
                if finish.kind == "home" and self._near(*steps[-1][:2], HOME_OWN_M):
                    _log(f"route: leg {i + 1}/{n} left for the robot's own way home")
                    i = n - 1
                    continue
                failed = self._stopped(run, i + 1, n, why)
                break
            i += 1
        with self.lock:
            if run == self.run_id:
                self.progress = None
                self.leg_target = None
            self._end(run, "failed" if failed else "arrived", failed)

    def _cancel(self) -> None:
        try:
            self.robot.cancel()
        except Exception as e:  # noqa: BLE001  the alert still tells the user
            _log(f"cancel failed: {type(e).__name__}")

    def _home(self, run: int, dock: tuple[float, float], legs: int) -> Note | None:
        """The last leg home, the robot's own docking: why it failed, or None. Back on the dock means charging. A
        Kachaka sometimes ends its own docking beside the dock (11802, "failed to charge", 2026-11-09 after a patrol;
        on 2026-11-21 once, and the next try took it in): it is asked DOCK_TRIES times before the route fails."""
        docks = "docking" in self.robot.features
        why: Note | None = None
        for k in range(DOCK_TRIES if docks else 1):
            if not self._current(run):
                return None
            if k:
                _log(f"route: home, but not charging; trying the dock again ({k + 1}/{DOCK_TRIES})")
            result = self._ask(run, "return home", self.robot.return_home)
            if result.detail == "cancelled":
                return None
            if not result.ok:
                _log(f"route leg {legs}/{legs} refused: code={result.code} {result.detail}")
                why = Note(code="robot_unreachable") if result.detail == "robot_unreachable" else None
                time.sleep(1.0)
                continue
            done, why = self._wait_leg(run, dock, None, FINAL_APPROACH_M)
            if why is not None:
                _log(f"route given up on leg {legs}/{legs}: {why.code} {why.params}")
                self._cancel()
            elif not done or not self._near(*dock, ARRIVE_M * 2):
                _log(f"route stopped on leg {legs}/{legs}")
            elif not docks or self._charging(run, DOCK_WAIT_S):
                return None
            else:
                why = Note(code="dock_failed")
        return self._stopped(run, legs, legs, why) if self._current(run) else None

    def _charging(self, run: int, wait: float) -> bool:
        deadline = time.time() + wait
        while self._current(run):
            _, status = self.robot.get("status")
            if status and status.get("power") in ("charging", "full"):
                return True
            if time.time() >= deadline:
                return False
            time.sleep(0.2)
        return False

    def _stopped(self, run: int, leg: int, total: int, why: Note | None = None) -> Note:
        note = (why or Note(code="route_failed"))
        note = note.model_copy(update={"params": {**note.params, "leg": leg, "legs": total}})
        if self._current(run):  # not when the user cancelled
            self._alert = (note, time.time())
        return note

    def _wait_leg(self, run: int, goal: tuple[float, float], near: float | None = None,
                  patient: float = 0.0) -> tuple[bool, Note | None]:
        """Wait for the robot to start and finish its command: (finished, why it was given up). Gives up when the
        robot keeps reporting an error, or stops getting closer: a Kachaka that cannot pass a gap keeps trying.
        With `near`, being that close counts as done: a corner is only a waypoint. On 2026-11-08 a corner 15 cm
        from a wall left a Kachaka fine-tuning 14 cm short of it until the route was given up. Within `patient`
        of the goal it is never "stuck": that is the robot's own final approach."""
        started, t0 = False, time.time()
        error_since: float | None = None
        seen: set[str] = set()  # the robot's error codes during the leg, told with being stuck (22002: too narrow)
        best, best_left, best_at = math.inf, math.inf, time.time()
        while self._current(run):
            t, status = self.robot.get("status")
            now = time.time()
            if status and status.get("command_at", t) < t0:  # read before this leg's command went out
                if now - t0 > FRESH_WAIT_S:
                    return False, Note(code="robot_unreachable")
                time.sleep(0.2)
                continue
            if status and status["command"]:
                started = True
                errors = status["errors"]
                seen.update(str(e["code"]) for e in errors)
                error_since = (error_since or now) if errors else None
                if error_since is not None and now - error_since >= ERROR_GRACE_S:
                    return False, Note(code="route_blocked", params={"codes": ", ".join(str(e["code"]) for e in errors)})
                dist = self._distance(goal)
                left = status.get("remaining")  # the robot's own path still to drive, when it says
                if near is not None and dist is not None and dist < near:
                    return True, None
                if dist is not None and dist < patient:
                    best_at = now
                # Getting closer, or along a detour that takes it further away for a while (Nav2 tells how far it
                # still has to go; on 2026-11-09 a simulated Nova Carter was given up on such a detour).
                if dist is not None and dist < best - PROGRESS_M:
                    best, best_at = dist, now
                elif left is not None and left < best_left - PROGRESS_M:
                    best_left, best_at = left, now
                elif now - best_at >= STUCK_S:
                    return False, Note(code="route_stuck", params={"codes": ", ".join(sorted(seen))} if seen else {})
            elif started or now - t0 > START_WAIT_S:
                # Never seen driving: a command to where it already is can end before a poll sees it (a closer look
                # turning to the way it already faces, a stop driven to again after one).
                return started or (near is None and self._near(*goal, ARRIVE_M)), None
            time.sleep(0.2)
        return False, None

    def _distance(self, goal: tuple[float, float]) -> float | None:
        _, pose = self.robot.get("pose")
        return None if pose is None else math.hypot(pose[0] - goal[0], pose[1] - goal[1])

    def _near(self, x: float, y: float, tol: float) -> bool:
        _, pose = self.robot.get("pose")
        return pose is not None and math.hypot(pose[0] - x, pose[1] - y) <= tol
