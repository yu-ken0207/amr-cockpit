"""Dry runs: a movement tried on the office twin first, from where the real robot stands (docs/sim2real.md).

The twin (Isaac, started on demand: twin_sync.py) is put where the real robot stands, and its own cockpit drives it
(Nav2) the way this cockpit plans for the real robot, on this map with its keep-out zones: to a point, a saved
place, home, or a patrol route's stops one after another and then home. Each leg goes to the twin with the planned
way as points to pass (GotoPoseMsg.via): the twin's map is an older drawing, and planning on it by itself the twin
took another way (2026-11-17: to the meeting room drawn since, east through the desks, where the real robot goes in
by the door). The page is told how it went: there or not and why not, each stop of a patrol, how far and how long,
the twin's way on the map. It only tells: nothing is started on the real robot afterwards, and nothing held back.

Everything sent to the twin and read back goes through the twin's frame (TwinSync.frame). What a dry run catches is
what the plan runs into on the way: keep-out zones, no way through, a place gone stale, a corner too tight. It does
not catch every way the real drive could differ: the twin's walls are the older drawing's, voted from earlier
patrols, and the twin drives with Nav2 where the robot uses its own navigation.
"""
from __future__ import annotations

import json
import math
import threading
import time
import traceback
import uuid
from typing import Callable

from websockets.sync.client import connect

from . import protocol as P
from . import zones as zone_ops
from .maps import Move, moved_zone
from .twin_sync import TwinSync

START_S = 900.0  # the twin must be up within this (Isaac takes 2 to 3 minutes, more the first time)
PLACE_S = 15.0  # and stand where it was put within this
PLACED_M = 0.3
LEG_S = 1200.0  # a leg must end within this
BEGIN_S = 15.0  # a leg must begin within this, or be over (already there)
THERE_M = 0.5  # a leg that ended this close to its goal got there
TRAIL_M = 0.25  # the twin's way, a point every this far
KEEP_S = 600.0  # an ended dry run stays on the page this long
BEND_M = 0.25  # the planned way, as points to pass: where it bends more than this from a straight line
VIA_END_M = 1.0  # ...but none this close to where a leg starts or ends (setting off, the last approach)
GIVE_UP = ("dry_run_cancelled", "dry_run_timeout")  # notes that end a patrol's dry run, not just skip a stop
# A leg the twin gave up driving (not one with no way) is tried once more from where the twin stands, planned again:
# in narrow spots (the way out of the dock, the meeting room's door) the twin's Nav2 now and then saw a collision
# ahead and gave up where the robot drives through, and passed the same spot on another try (2026-11-17).
AGAIN = ("route_failed", "route_stuck", "route_blocked", "dry_run_short")


def _log(msg: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} dry run: {msg}", flush=True)


class Ended(Exception):
    def __init__(self, ok: bool, note: P.Note | None = None):
        super().__init__(note.code if note else "ok")
        self.ok, self.note, self.retried = ok, note, False


def _note(code: str, **params) -> P.Note:
    return P.Note(code=code, params=params)


def bends(points: list[tuple[float, float]], tol: float = BEND_M) -> list[tuple[float, float]]:
    """The way's ends and the points where it bends more than `tol` from straight (Ramer-Douglas-Peucker)."""
    if len(points) < 3:
        return list(points)
    (ax, ay), (bx, by) = points[0], points[-1]
    seg = math.hypot(bx - ax, by - ay) or 1e-9
    far, k = max((abs((bx - ax) * (ay - y) - (ax - x) * (by - ay)) / seg, i) for i, (x, y) in enumerate(points[1:-1], 1))
    if far <= tol:
        return [points[0], points[-1]]
    return bends(points[:k + 1], tol)[:-1] + bends(points[k:], tol)


def via(way: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """The points a leg passes on the way it was planned: its bends, away from where it starts and ends."""
    (sx, sy), (gx, gy) = way[0], way[-1]
    return [(x, y) for x, y in bends(way)[1:-1]
            if math.hypot(x - sx, y - sy) >= VIA_END_M and math.hypot(x - gx, y - gy) >= VIA_END_M]


class DryRun:
    def __init__(self, twin: TwinSync, pose: Callable[[], tuple[float, float, float] | None],
                 zones: Callable[[], list[P.Zone]], route: Callable[[str], P.PatrolRoute | None],
                 place: Callable[[str], P.Location | None],
                 plan: Callable[[float, float, bool, tuple[float, float] | None], list[tuple[float, float]] | None],
                 on_dock: Callable[[], bool] = lambda: False):
        """`plan(x, y, reach, start)`: the way this cockpit would drive the real robot there, on this map (None if
        there is none); `on_dock`: whether the real robot is on its dock."""
        self.twin, self.pose, self.zones, self.route, self.place = twin, pose, zones, route, place
        self.plan, self.on_dock = plan, on_dock
        self.lock = threading.Lock()
        self.live: P.DryRunLive | None = None
        self.cancelled = threading.Event()

    def state(self) -> P.DryRunLive | None:
        live = self.live
        if live is not None and live.ended is not None and time.time() - live.ended > KEEP_S:
            self.live = live = None
        return live

    def start(self, req: P.DryRunRequest) -> P.DryRunLive | str:
        """Start one; a reason it cannot otherwise (one runs already, the twin is not set up, nothing to drive)."""
        if not self.twin.configured:
            return "twin_not_set"
        try:
            legs = self._legs(req)
        except LookupError as e:
            return str(e.args[0])
        name = req.name or (self.route(req.route or "").name if req.kind == "patrol" else legs[-1][0])
        with self.lock:
            if self.live is not None and self.live.ended is None:
                return "dry_run_running"
            self.cancelled.clear()
            self.live = P.DryRunLive(id=uuid.uuid4().hex[:8], kind=req.kind, name=name, request=req,
                                     phase="starting", started=time.time())
            live = self.live
        threading.Thread(target=self._run, args=(live,), daemon=True, name="dry-run").start()
        return live

    def cancel(self) -> None:
        """Stop a running one where the twin is; forget an ended one."""
        live = self.live
        if live is None:
            return
        if live.ended is None:
            self.cancelled.set()
        else:
            self.live = None

    def _legs(self, req: P.DryRunRequest) -> list[tuple[str, tuple[float, float, float | None], str]]:
        """What to drive, on this map: (name, goal x, y, heading, how it ends: point, place or home)."""
        def home():
            p = self.place("home")
            if p is None:
                raise LookupError("unknown_place")
            return (p.name, (p.x, p.y, p.theta), "home")
        if req.kind == "point":
            if req.x is None or req.y is None:
                raise LookupError("nothing_to_drive")
            return [("", (req.x, req.y, req.yaw), "point")]
        if req.kind == "place":
            p = self.place(req.place or "")
            if p is None:
                raise LookupError("unknown_place")
            return [(p.name, (p.x, p.y, p.theta), "place")]
        if req.kind == "home":
            return [home()]
        r = self.route(req.route or "")
        if r is None:
            raise LookupError("unknown_route")
        if not r.stops:
            raise LookupError("nothing_to_drive")
        return [(s.name, (s.x, s.y, s.yaw), "place" if s.place else "point") for s in r.stops] + [home()]

    # ---------- the run ----------
    def _run(self, live: P.DryRunLive) -> None:
        try:
            self._wait_for_twin(live)
            frame = self.twin.frame()
            if frame is None:
                raise Ended(False, _note("twin_other_map"))
            self._drive(live, frame)
        except Ended as e:
            self._end(live, e.ok, e.note)
        except Exception as e:  # noqa: BLE001  the twin went away mid-run, or answered something unexpected
            traceback.print_exc()
            self._end(live, False, _note("dry_run_failed", error=f"{type(e).__name__}: {e}"[:200]))
        finally:
            self.twin.give_back()

    def _end(self, live: P.DryRunLive, ok: bool, note: P.Note | None) -> None:
        live.ended, live.ok, live.note, live.phase = time.time(), ok, note, "done"
        _log(f"{live.kind} {live.name!r}: {'there' if ok else 'not there'}"
             f"{f' ({note.code})' if note else ''}, {live.distance:.1f} m")
        self.twin.linger()

    def _check(self) -> None:
        if self.cancelled.is_set():
            raise Ended(False, _note("dry_run_cancelled"))

    def _wait_for_twin(self, live: P.DryRunLive) -> None:
        if self.twin.running():
            return
        if not self.twin.up(by="dry_run") and not self.twin.busy:
            raise Ended(False, _note("twin_start_failed", error=self.twin.failed or ""))
        t0 = time.time()
        while time.time() - t0 < START_S:
            self._check()
            if self.twin.failed and not self.twin.busy:
                raise Ended(False, _note("twin_start_failed", error=self.twin.failed[-200:]))
            if self.twin.running():
                return
            time.sleep(2.0)
        raise Ended(False, _note("dry_run_timeout"))

    def _drive(self, live: P.DryRunLive, frame: Move) -> None:
        twin, back = self.twin, frame.inverse()
        legs = self._legs(live.request)
        patrol = live.kind == "patrol"
        if patrol:
            live.stops = [P.DryRunStop(name=name, state="pending", home=kind == "home") for name, _, kind in legs]
        twin.call("PUT", "/api/zones", {"zones": [moved_zone(frame, z).model_dump() for z in self.zones()]})
        home = next((p for p in twin.call("GET", "/api/locations") if p["id"] == "home"), None)
        real = self.pose()
        if real is None:
            raise Ended(False, _note("twin_no_pose"))
        put = (*frame.point(real[0], real[1]), frame.yaw(real[2]))
        if self.on_dock() and home is not None:
            # The robot sets off from its dock; the twin has no dock to sit on, and its place "home" is where it
            # sets off from instead, just ahead of where the dock would be. Put where the real dock lies in the
            # twin's frame it did not drive (2026-11-17): Nav2 saw a collision ahead. 0.55 m ahead of that, 0.24 m
            # from the twin's own start (each map placed the dock a little differently), it turned on the spot for
            # half a minute; 0.55 m ahead of the twin's start it stood against the shelf.
            put = (home["x"], home["y"], home["theta"])

        live.phase = "placing"
        twin.take()  # no more of the real robot's poses: it drives on its own
        with connect(twin.url.replace("http", "ws", 1) + "/ws", max_size=None, open_timeout=20) as ws:
            ws.send(json.dumps({"t": "take"}))
            twin.put(put)
            t0 = time.time()
            while True:
                self._check()
                if time.time() - t0 > PLACE_S:
                    raise Ended(False, _note("twin_not_placed"))
                pose = _state_pose(ws)
                if pose is not None and math.hypot(pose[0] - put[0], pose[1] - put[1]) <= PLACED_M:
                    break
            time.sleep(1.0)  # it drives once the last pose has let go of it (office_twin.py FOLLOW_HOLD_S)
            live.phase = "driving"
            drive0 = time.time()
            start, missed = (real[0], real[1]), []
            try:
                for i, (name, goal, kind) in enumerate(legs):
                    try:
                        retried = self._leg_twice(ws, live, frame, back, start, goal, kind, home)
                        done = P.DryRunStop(name=name, state="reached", home=kind == "home", retried=retried)
                    except Ended as e:
                        if not patrol or (e.note and e.note.code in GIVE_UP):
                            raise
                        done = P.DryRunStop(name=name, state="skipped", note=e.note, home=kind == "home",
                                            retried=e.retried)
                        missed.append(e.note)
                    if patrol:
                        live.stops = [*live.stops[:i], done, *live.stops[i + 1:]]
                    # the next leg is planned from where the twin stands, as the real one would be from where it is
                    start = (live.pose[0], live.pose[1]) if live.pose else (goal[0], goal[1])
            finally:
                live.seconds = round(time.time() - drive0, 1)
                if self.cancelled.is_set():
                    ws.send(json.dumps({"t": "cancel"}))
        if missed:
            names = ", ".join(s.name for s in live.stops if s.state == "skipped" and not s.home)
            raise Ended(False, _note("dry_run_stops", stops=names) if names else missed[-1])
        raise Ended(True)

    def _leg_twice(self, ws, live: P.DryRunLive, frame: Move, back: Move, start: tuple[float, float],
                   goal: tuple[float, float, float | None], kind: str, home: dict | None) -> bool:
        """A leg, and once more from where the twin then stands if it gave up driving (AGAIN); whether it took two."""
        try:
            self._leg(ws, live, frame, back, start, goal, kind, home)
            return False
        except Ended as e:
            if not (e.note and e.note.code in AGAIN and live.pose):
                raise
        live.retries += 1
        try:
            self._leg(ws, live, frame, back, (live.pose[0], live.pose[1]), goal, kind, home)
        except Ended as e:
            e.retried = True
            raise
        return True

    def _leg(self, ws, live: P.DryRunLive, frame: Move, back: Move, start: tuple[float, float],
             goal: tuple[float, float, float | None], kind: str, home: dict | None) -> None:
        """One leg on the twin, the way this cockpit plans it for the real robot; Ended if it did not get there."""
        gx, gy, gyaw = goal
        if zone_ops.containing(self.zones(), gx, gy):  # as the real cockpit says before it plans
            raise Ended(False, _note("goal_in_zone"))
        way = self.plan(gx, gy, kind != "point", start)
        if way is None:  # the real robot has no way there either
            raise Ended(False, _note("no_route"))
        if kind == "home" and home is not None:  # the twin's own start ahead of where its dock would be
            target = (home["x"], home["y"], home["theta"])
        else:
            near = self.twin.clear_near(*frame.point(gx, gy))
            if near is None:
                raise Ended(False, _note("dry_run_outside"))
            target = (*near, None if gyaw is None else frame.yaw(gyaw))
        # the bends of the way, each where the twin's map has room near it (none there: passed by)
        points = [tuple(round(v, 3) for v in p) for x, y in via(way) if (p := self.twin.clear_near(*frame.point(x, y)))]
        ws.send(json.dumps({"t": "goto_pose", "x": target[0], "y": target[1], "yaw": target[2],
                            "name": live.name, "via": points}))
        self._watch(ws, live, target, back)

    def _watch(self, ws, live: P.DryRunLive, goal: tuple[float, float, float | None], back: Move) -> None:
        """Until the twin's leg ends: there, or Ended with why not. The twin's way and pose go to `live`."""
        began, leg0 = False, time.time()
        last = (live.pose[0], live.pose[1]) if live.pose else None
        while True:
            self._check()
            if time.time() - leg0 > LEG_S:
                raise Ended(False, _note("dry_run_timeout"))
            try:
                m = json.loads(ws.recv(timeout=2.0))
            except TimeoutError:
                continue
            if m.get("t") == "result" and m.get("what") == "goto_pose" and not m.get("ok"):
                note = (m.get("error") or {}).get("note")
                if note and note["code"] == "no_route":  # the way the real robot takes is not on the twin's map
                    raise Ended(False, _note("dry_run_twin_no_route"))
                raise Ended(False, P.Note(**note) if note else
                            _note("dry_run_failed", error=(m.get("error") or {}).get("detail", "")[:200]))
            if m.get("t") != "state":
                continue
            pose = m.get("pose")
            if pose is not None:
                x, y = back.point(pose[0], pose[1])
                here = (round(x, 3), round(y, 3), round(back.yaw(pose[2]), 3))
                live.pose = here
                if last is None or math.hypot(here[0] - last[0], here[1] - last[1]) >= TRAIL_M:
                    if last is not None:
                        live.distance = round(live.distance + math.hypot(here[0] - last[0], here[1] - last[1]), 2)
                    live.trail = [*live.trail, (here[0], here[1])][-2000:]
                    last = here
            if m.get("route") is not None:
                began = True
                continue
            alert = m.get("route_alert")
            if began and alert:
                raise Ended(False, P.Note(**alert))
            off = math.hypot(pose[0] - goal[0], pose[1] - goal[1]) if pose is not None else None
            near = off is not None and off <= THERE_M
            if began or (near and time.time() - leg0 > 3.0):
                if near:
                    return
                raise Ended(False, _note("dry_run_short", m=round(off, 1) if off is not None else 0))
            if time.time() - leg0 > BEGIN_S:
                raise Ended(False, _note("dry_run_not_started"))


def _state_pose(ws) -> tuple[float, float, float] | None:
    try:
        m = json.loads(ws.recv(timeout=2.0))
    except TimeoutError:
        return None
    return tuple(m["pose"]) if m.get("t") == "state" and m.get("pose") else None
