"""What a patrol notices while it drives between stops.

- The track: the pose about once a second. With the trail option, a Recorder (recording.py) keeps every camera's
  frames, the lidar's returns and what they cover.
- People the robot recognises, once per person and place, with where they were.
- Stuck: the robot stood still for STUCK_S while it should have been driving (not while it tries to dock: that it did
  not get onto its dock is told by the route).
- Detour: it went more than DETOUR_M from the route the cockpit planned.
- New things in the corridor (with the obstacles option): see corridor.py. Each gets the best recent photo that
  shows it.
Photos go to `save_photo(name, jpg, people boxes, keep_raw)`, which masks people before anything is written;
`keep_raw` asks for the unmasked frame to be held in memory for agents (finding photos, not the trail).
Findings other than corridor obstacles are passed to `on_find` as they happen; obstacles are judged at the end.
"""
from __future__ import annotations

import math
import time
from collections import deque
from typing import Callable

import numpy as np

from .adapters.base import RobotAdapter
from .corridor import CELL, MATCH, Corridor, distance_to_path
from .geometry import to_world
from .protocol import PatrolFinding, PatrolOptions, TrailPoint
from .recording import Recorder

TRACK_S = 1.0  # a track point this often
FRAME_S = 0.5  # recent frames kept for evidence photos...
FRAMES = 40  # ...this many (20 s)
FRESH_S = 1.0  # camera frames and scans older than this are not used
PERSON_SCORE = 0.5
PERSON_AGAIN_M, PERSON_AGAIN_S = 2.0, 60.0  # a person this close, this soon after the last one, is the same one
STUCK_S = 15.0
STILL_V, STILL_W = 0.03, 0.05
DETOUR_M = 1.0
DOCKING_M = 0.8  # going home and this near the dock it is docking, and stands between tries: not stuck
VIEW_HALF = math.radians(40)  # a thing counts as in the photo within this of straight ahead...
VIEW_M = 4.0  # ...and this close


class OnTheWay:
    def __init__(self, robot: RobotAdapter, save_photo: Callable[[str, bytes, list, bool], None], options: PatrolOptions,
                 corridor: Corridor | None, on_find: Callable[[PatrolFinding], None] = lambda f: None,
                 recorder: Recorder | None = None):
        self.robot, self.save_photo, self.options, self.corridor = robot, save_photo, options, corridor
        self.on_find, self.recorder = on_find, recorder
        self.points: list[TrailPoint] = []
        self.findings: list[PatrolFinding] = []
        self.frames: deque = deque(maxlen=FRAMES)
        self.cell_photo: dict[tuple[int, int], str] = {}
        self.legs: list[tuple[float, str, str]] = []  # (since, after, before)
        self.path: np.ndarray | None = None
        self.last_point = self.last_frame = 0.0
        self.last_scan = 0.0
        self.still_since: float | None = None
        self.leg_flags: set[str] = set()
        self.n_find = 0
        info = robot.camera_info("front") if any(c.id == "front" for c in robot.cameras) else None
        self.fx, self.cx = (info.K[0], info.K[2]) if info else (None, None)

    # ---------- the run tells us where we are ----------
    def leg(self, after: str, before: str, path: list[tuple[float, float]] | None) -> None:
        self.legs.append((time.time(), after, before))
        self.path = np.asarray(path, dtype=float) if path and len(path) >= 2 else None
        self.leg_flags = set()
        self.still_since = None

    def reroute(self, path: list[tuple[float, float]] | None) -> None:
        """Same leg, another route (to a look point or a closer look)."""
        self.path = np.asarray(path, dtype=float) if path and len(path) >= 2 else None
        self.leg_flags.discard("detour")
        self.still_since = None

    def _where(self, t: float) -> tuple[str, str]:
        after, before = "", ""
        for since, a, b in self.legs:
            if since <= t:
                after, before = a, b
        return after, before

    # ---------- called about five times a second while driving ----------
    def observe(self) -> None:
        now = time.time()
        _, pose = self.robot.get("pose")
        if pose is None:
            return
        x, y, yaw = pose
        frame_t, jpg = self.robot.get("front")
        fresh = jpg is not None and now - frame_t < FRESH_S
        _, det = self.robot.get("detection")
        boxes = [(d["x"], d["y"], d["w"], d["h"]) for d in det or [] if d["label"] == "person" and d["camera"] == "front"]
        if now - self.last_point >= TRACK_S:
            self.points.append(TrailPoint(t=now, x=round(x, 3), y=round(y, 3), yaw=round(yaw, 3)))
            self.last_point = now
        if fresh and now - self.last_frame >= FRAME_S:
            self.frames.append((now, pose, jpg, boxes))
            self.last_frame = now
        people = self._people(now, pose, det, jpg if fresh else None, boxes)
        if self.recorder is not None:
            self.recorder.observe(people)
        self._stuck_or_detour(now, pose, jpg if fresh else None, boxes)
        self._corridor(now, pose, people)

    def _people(self, now, pose, det, jpg, boxes) -> list[tuple[float, float]]:
        where = []
        for d in det or []:
            if d["label"] != "person" or d["score"] < PERSON_SCORE or d["camera"] != "front" or not d["dist"]:
                continue
            bearing = math.atan2(-((d["x"] + d["w"] / 2) - self.cx), self.fx) if self.fx else 0.0
            px, py = pose[0] + d["dist"] * math.cos(pose[2] + bearing), pose[1] + d["dist"] * math.sin(pose[2] + bearing)
            where.append((px, py))
            if not self.options.people:
                continue
            again = any(f.kind == "person" and now - f.at < PERSON_AGAIN_S and math.hypot(f.x - px, f.y - py) < PERSON_AGAIN_M
                        for f in self.findings)
            if not again:
                self._find("person", now, px, py, jpg, boxes)
        return where

    def _stuck_or_detour(self, now, pose, jpg, boxes) -> None:
        _, odom = self.robot.get("odom")
        still = odom is not None and abs(odom["v"]) < STILL_V and abs(odom["w"]) < STILL_W
        self.still_since = (self.still_since or now) if still else None
        if self.still_since and now - self.still_since >= STUCK_S and "stuck" not in self.leg_flags and not self._docking(pose):
            self.leg_flags.add("stuck")
            self._find("stuck", now, pose[0], pose[1], jpg, boxes)
        if self.path is not None and "detour" not in self.leg_flags:
            if distance_to_path(np.array([[pose[0], pose[1]]]), self.path)[0] > DETOUR_M:
                self.leg_flags.add("detour")
                self._find("detour", now, pose[0], pose[1], jpg, boxes)

    def _docking(self, pose) -> bool:
        going_home = bool(self.legs) and not self.legs[-1][2]
        return going_home and self.path is not None and math.dist(pose[:2], self.path[-1]) < DOCKING_M

    def _corridor(self, now, pose, people) -> None:
        if self.corridor is None or self.path is None:
            return
        scan_t, pts = self.robot.get("scan")
        if pts is None or scan_t == self.last_scan or now - scan_t > FRESH_S:
            return
        self.last_scan = scan_t
        new = self.corridor.add(to_world(np.asarray(pts, dtype=float), *pose), self.path, now, people)
        for c in new:
            photo = self._evidence((c[0] + 0.5) * CELL, (c[1] + 0.5) * CELL)
            if photo:
                self.cell_photo[c] = photo

    def _evidence(self, x: float, y: float) -> str | None:
        """The latest recent frame that shows the point (x, y), saved; None if none does."""
        for t, pose, jpg, boxes in reversed(self.frames):
            dx, dy = x - pose[0], y - pose[1]
            ang = math.atan2(dy, dx) - pose[2]
            if math.hypot(dx, dy) <= VIEW_M and abs(math.atan2(math.sin(ang), math.cos(ang))) <= VIEW_HALF:
                self.n_find += 1
                name = f"finding-{self.n_find:02d}.jpg"
                self.save_photo(name, jpg, boxes, True)
                return name
        return None

    def _find(self, kind: str, at: float, x: float, y: float, jpg, boxes, **extra) -> None:
        photo = None
        if jpg is not None:
            self.n_find += 1
            photo = f"finding-{self.n_find:02d}.jpg"
            self.save_photo(photo, jpg, boxes, True)
        after, before = self._where(at)
        f = PatrolFinding(id=f"f{len(self.findings) + 1}", kind=kind, at=at, x=round(x, 2), y=round(y, 2),
                          after=after, before=before, photo=photo, **extra)
        self.findings.append(f)
        self.on_find(f)

    # ---------- the end of the run ----------
    def finish(self, before: list[PatrolFinding]) -> list[PatrolFinding]:
        """All findings, obstacles included. An obstacle is a candidate unless the run before saw it too."""
        if self.corridor is not None and not self.corridor.recording:
            seen_before = [f for f in before if f.kind == "obstacle" and not f.normal]
            for b in self.corridor.blobs():
                again = any(math.hypot(f.x - b["x"], f.y - b["y"]) < MATCH + (f.size or 0) / 2 for f in seen_before)
                photo = next((self.cell_photo[c] for c in sorted(b["cells"], key=lambda c: self.corridor.first[c])
                              if c in self.cell_photo), None)
                after, place = self._where(b["first"])
                self.findings.append(PatrolFinding(
                    id=f"f{len(self.findings) + 1}", kind="obstacle", at=b["first"], x=round(b["x"], 2), y=round(b["y"], 2),
                    after=after, before=place, photo=photo, size=b["size"], stage="finding" if again else "candidate"))
        return sorted(self.findings, key=lambda f: f.at)
