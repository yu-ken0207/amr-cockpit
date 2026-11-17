"""Dry runs: a movement tried on the office twin first, from where the real robot stands (docs/sim2real.md).

The twin (Isaac, started on demand: twin_sync.py) is put where the real robot stands, then its own cockpit is sent
the same way the real one would be (a point, a saved place, home, a patrol route) and drives it with Nav2 through
its planner and the same keep-out zones. The page is told how it went: there or not, why not, how far and how long,
the twin's way on the map, each stop of a patrol. It only tells: nothing is started on the real robot afterwards,
and nothing is held back.

The twin is built from an older drawing of the map: everything sent there and read back goes through the twin's
frame (TwinSync.frame). Its walls are the old ones too, voted from earlier patrols, and it drives with Nav2 where
the real robot drives with its own navigation: a dry run catches what the plan runs into (keep-out zones, no way
through, a place gone stale), not every way the real drive could differ.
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
from .maps import Move, moved_zone
from .twin_sync import TwinSync

START_S = 900.0  # the twin must be up within this (Isaac takes 2 to 3 minutes, more the first time)
PLACE_S = 15.0  # and stand where it was put within this
PLACED_M = 0.3
DRIVE_S = {"point": 1200.0, "place": 1200.0, "home": 1200.0, "patrol": 5400.0}
BEGIN_S = 15.0  # a drive must begin within this, or be over (already there)
THERE_M = 0.5  # a drive that ended this close to its goal got there
TRAIL_M = 0.25  # the twin's way, a point every this far
KEEP_S = 600.0  # an ended dry run stays on the page this long


def _log(msg: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} dry run: {msg}", flush=True)


class Ended(Exception):
    def __init__(self, ok: bool, note: P.Note | None = None):
        super().__init__(note.code if note else "ok")
        self.ok, self.note = ok, note


def _note(code: str, **params) -> P.Note:
    return P.Note(code=code, params=params)


class DryRun:
    def __init__(self, twin: TwinSync, pose: Callable[[], tuple[float, float, float] | None],
                 zones: Callable[[], list[P.Zone]], route: Callable[[str], P.PatrolRoute | None],
                 place: Callable[[str], P.Location | None], on_dock: Callable[[], bool] = lambda: False):
        self.twin, self.pose, self.zones, self.route, self.place = twin, pose, zones, route, place
        self.on_dock = on_dock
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
        name = req.name
        if req.kind == "point" and (req.x is None or req.y is None):
            return "nothing_to_drive"
        if req.kind == "place":
            p = self.place(req.place or "")
            if p is None:
                return "unknown_place"
            name = name or p.name
        if req.kind == "patrol":
            r = self.route(req.route or "")
            if r is None:
                return "unknown_route"
            name = name or r.name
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
        req, back = live.request, frame.inverse()
        twin = self.twin
        goal = None  # the twin's frame
        if req.kind == "point":
            goal = (*frame.point(req.x, req.y), None if req.yaw is None else frame.yaw(req.yaw))
        elif req.kind == "place":
            p = self.place(req.place or "")
            if p is None:
                raise Ended(False, _note("unknown_place"))
            goal = (*frame.point(p.x, p.y), frame.yaw(p.theta))
        if goal is not None and not twin.free_at(goal[0], goal[1]):
            raise Ended(False, _note("dry_run_outside"))
        twin.call("PUT", "/api/zones", {"zones": [moved_zone(frame, z).model_dump() for z in self.zones()]})
        if req.kind == "patrol":
            route = self.route(req.route or "")
            if route is None:
                raise Ended(False, _note("unknown_route"))
            stops = [s.model_copy(update={"place": None, "x": round(frame.point(s.x, s.y)[0], 3),
                                          "y": round(frame.point(s.x, s.y)[1], 3),
                                          "yaw": None if s.yaw is None else round(frame.yaw(s.yaw), 4)})
                     for s in route.stops]
            live.stops = [P.DryRunStop(name=s.name, state="pending") for s in route.stops]
            copy = route.model_copy(update={"map_id": twin.twin_map_id(), "stops": stops, "trial": None,
                                            "validated": False, "look": None,
                                            "schedule": route.schedule.model_copy(update={"enabled": False})})
            twin.call("PUT", f"/api/patrol/routes/{route.id}", copy.model_dump())
        home = next((p for p in twin.call("GET", "/api/locations") if p["id"] == "home"), None)
        if req.kind == "home":
            goal = (home["x"], home["y"], home["theta"]) if home else None
        before = {r["id"] for r in twin.call("GET", "/api/patrol/runs")} if req.kind == "patrol" else set()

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
            if req.kind == "patrol":
                cmd = {"t": "patrol_start", "route": req.route}
            elif req.kind == "home":
                cmd = {"t": "home"}
            else:
                cmd = {"t": "goto_pose", "x": goal[0], "y": goal[1], "yaw": goal[2], "name": live.name}
            ws.send(json.dumps(cmd))
            try:
                self._watch(ws, live, cmd["t"], goal, back, drive0)
            finally:
                live.seconds = round(time.time() - drive0, 1)
                if self.cancelled.is_set():
                    ws.send(json.dumps({"t": "patrol_end" if req.kind == "patrol" else "cancel"}))
        if req.kind == "patrol":
            self._patrol_outcome(live, before)

    def _watch(self, ws, live: P.DryRunLive, what: str, goal, back: Move, drive0: float) -> None:
        began, last = False, None
        while True:
            self._check()
            if time.time() - drive0 > DRIVE_S[live.kind]:
                raise Ended(False, _note("dry_run_timeout"))
            try:
                m = json.loads(ws.recv(timeout=2.0))
            except TimeoutError:
                continue
            if m.get("t") == "result" and m.get("what") == what and not m.get("ok"):
                err = m.get("error") or {}
                note = err.get("note")
                raise Ended(False, P.Note(**note) if note else _note("dry_run_failed", error=err.get("detail", "")[:200]))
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
            if live.kind == "patrol":
                p = m.get("patrol")
                if p is not None:
                    began = True
                    live.stops = [P.DryRunStop(name=s["name"], state="reached" if s["state"] == "reached" else
                                               "skipped" if s["state"] == "skipped" else "pending",
                                               note=P.Note(**s["note"]) if s.get("note") else None)
                                  for s in p.get("stops", [])]
                elif began:
                    return
                elif time.time() - drive0 > BEGIN_S * 2:
                    raise Ended(False, _note("dry_run_not_started"))
                continue
            if m.get("route") is not None:
                began = True
                continue
            alert = m.get("route_alert")
            if began and alert:
                raise Ended(False, P.Note(**alert))
            off = math.hypot(pose[0] - goal[0], pose[1] - goal[1]) if pose is not None and goal is not None else None
            near = off is not None and off <= THERE_M
            if began or (near and time.time() - drive0 > 3.0):
                raise Ended(True) if near else Ended(False, _note("dry_run_short", m=round(off, 1) if off else 0))
            if time.time() - drive0 > BEGIN_S:
                raise Ended(False, _note("dry_run_not_started"))

    def _patrol_outcome(self, live: P.DryRunLive, before: set[str]) -> None:
        new = [r for r in self.twin.call("GET", "/api/patrol/runs") if r["id"] not in before]
        if not new:
            raise Ended(False, _note("dry_run_not_started"))
        run = new[0]
        live.stops = [P.DryRunStop(name=s["name"], state="reached" if s["state"] == "reached" else "skipped",
                                   note=P.Note(**s["reason"]) if s.get("reason") else None) for s in run["stops"]]
        missed = [s.name for s in live.stops if s.state != "reached"]
        if run["outcome"] == "completed" and not missed:
            raise Ended(True)
        raise Ended(False, _note("dry_run_stops", stops=", ".join(missed)) if missed
                    else _note("dry_run_patrol", outcome=run["outcome"]))


def _state_pose(ws) -> tuple[float, float, float] | None:
    try:
        m = json.loads(ws.recv(timeout=2.0))
    except TimeoutError:
        return None
    return tuple(m["pose"]) if m.get("t") == "state" and m.get("pose") else None
