"""Recording everything on a run's way (docs/patrol-v2.md, step 2).

- Every camera about once a second (FRAME_S) while the robot moves or turns, never twice from the same spot and
  heading; each frame with where its camera stood and looked when it was taken (the pose then, from a short pose
  history and how late the camera's frames arrive).
- The lidar's returns and the free space its rays crossed, counted per cell (coverage.Scans), away from people
  the robot recognises.
- Stop photos and closer looks count too (`add_photo`); look points are photographed with `capture`.
- What the frames cover, worked out as they come in (for the live view) and again from scratch at the end.

Frames go through `save_photo(name, jpg, boxes, keep_raw)` (people masked first, like every patrol photo) as trail
photos, trail-<camera>-<n>.jpg, kept as long as the trail.
"""
from __future__ import annotations

import math
import queue
import threading
import time
from collections import deque
from typing import Callable

import numpy as np

from . import coverage as cv
from .adapters.base import RobotAdapter
from .geometry import to_world
from .protocol import PatrolBlindSpot, PatrolCoverage, PatrolCoverageCells, PatrolFrame, PatrolLookPoint, Zone

FRAME_S = 1.0
MOVED_M = 0.1  # a new frame needs the robot to have moved this far...
TURNED = math.radians(15)  # ...or turned this much since the last one from that camera
FRESH_S = 1.0
SCAN_S = 0.5  # lidar scans counted this often
PATH_M = 0.1  # path points this far apart
PERSON_ROOM = 0.6  # lidar returns this close to a recognised person are the person
DEFAULT_FOV = math.radians(100)
POSES = 80  # pose history (about 16 s at the patrol's five polls a second)
LOOK_WAIT_S = 90.0  # at the end of a run, how long to wait for the last frames' look features


class Recorder:
    def __init__(self, robot: RobotAdapter, save_photo: Callable[[str, bytes, list, bool], list], walls: np.ndarray,
                 reach: float = cv.COVER_M, look=None, stored: Callable[[str], bytes | None] | None = None):
        self.robot, self.save_photo, self.reach = robot, save_photo, reach
        # look features (look.py) of every frame as stored (masked), worked out on a thread of their own
        self.look, self.stored = look, stored
        self.looks: dict[str, np.ndarray] = {}
        self.look_queue: queue.Queue = queue.Queue()
        self.looking = False  # the thread runs: from a frame on until none is left, so it ends with the run
        self.mounts: dict[str, cv.Mount] = {}
        self.cams: dict[str, tuple] = {}  # camera id -> (Camera, Intrinsics or None): to find a spot in its photos
        for c in robot.cameras:
            try:
                info = robot.camera_info(c.id)
            except Exception:  # noqa: BLE001  without intrinsics, a typical field of view
                info = None
            fov = 2 * math.atan(info.width / (2 * info.K[0])) if info and info.K and info.K[0] > 0 else DEFAULT_FOV
            self.mounts[c.id] = cv.Mount(c.x, c.y, c.yaw, fov)
            self.cams[c.id] = (c, info)
        self.wall_cells = {cv.cell_of(x, y) for x, y in walls} if len(walls) else set()
        box = cv.Grid.around(walls, 3.0) if len(walls) else None
        self.grid = cv.Grid(box, self.wall_cells) if box else None
        self.scans = cv.Scans(box) if box else None
        lidar = getattr(robot, "lidar", None)
        self.lidar_x = float(getattr(lidar, "x", 0.0) or 0.0)  # where the lidar sits along the robot, for its rays
        self.frames: list[PatrolFrame] = []
        self.seen: set[cv.Cell] = set()  # live: first hits of the frames so far
        self.path: list[tuple[float, float, float]] = []  # x, y, t
        self.poses: deque = deque(maxlen=POSES)
        self.last: dict[str, tuple[float, float, float, float]] = {}  # camera -> frame time and robot pose
        self.last_scan = self.scan_at = 0.0
        self.n = 0
        self.lock = threading.Lock()  # the page reads the live coverage from another thread

    # ---------- while driving (the patrol's thread) ----------
    def observe(self, people: list[tuple[float, float]] = ()) -> None:
        now = time.time()
        _, pose = self.robot.get("pose")
        if pose is None:
            return
        self.poses.append((now, *pose))
        self._ensure_grid(pose)
        if not self.path or math.hypot(pose[0] - self.path[-1][0], pose[1] - self.path[-1][1]) >= PATH_M:
            with self.lock:
                self.path.append((round(pose[0], 3), round(pose[1], 3), round(now, 2)))
        self._scan(now, pose, people)
        for cam in self.mounts:
            t, jpg = self.robot.get(cam)
            if jpg is None or now - t > FRESH_S:
                continue
            last = self.last.get(cam)
            if last is not None and t - last[0] < FRAME_S:
                continue
            at = self._pose_at(t - (self.robot.store.age(cam) or 0.0))
            if last is not None and math.hypot(at[0] - last[1], at[1] - last[2]) < MOVED_M \
                    and abs(math.remainder(at[2] - last[3], math.tau)) < TURNED:
                continue
            self._save(cam, t, jpg, at)

    def capture(self, look: int) -> list[str]:
        """Every camera's latest frame now (the robot stands at a look point), whatever the last one was."""
        self._here()
        now, names = time.time(), []
        for cam in self.mounts:
            t, jpg = self.robot.get(cam)
            if jpg is None or now - t > FRESH_S:
                continue
            names.append(self._save(cam, t, jpg, self._pose_at(t - (self.robot.store.age(cam) or 0.0)), look))
        return names

    def add_photo(self, cam: str, name: str, masked: list = ()) -> None:
        """A photo the run saved itself (a stop, a closer look): it covers what it shows too."""
        t, _ = self.robot.get(cam)
        if cam not in self.mounts or not t:
            return
        self._here()
        self._frame(cam, t, name, self._pose_at(t - (self.robot.store.age(cam) or 0.0)), masked=masked)

    def _here(self) -> None:
        """Standing still, observe() has not been called for a while: note where the robot is now."""
        _, pose = self.robot.get("pose")
        if pose is not None:
            self.poses.append((time.time(), *pose))
            self._ensure_grid(pose)

    def _save(self, cam: str, t: float, jpg: bytes, at: tuple[float, float, float], look: int | None = None) -> str:
        self.n += 1
        name = f"trail-{cam}-{self.n:04d}.jpg"
        _, det = self.robot.get("detection")
        boxes = [(d["x"], d["y"], d["w"], d["h"]) for d in det or [] if d["label"] == "person" and d["camera"] == cam]
        masked = self.save_photo(name, jpg, boxes, False) or []
        self._frame(cam, t, name, at, look, masked)
        self.last[cam] = (t, *at)
        return name

    def _frame(self, cam: str, t: float, name: str, at, look: int | None = None, masked=()) -> None:
        m = self.mounts[cam]
        v = cv.camera_view(*at, m.x, m.y, m.yaw, m.fov)
        hits = self.grid.first_hits(v).tolist() if self.grid is not None else []
        with self.lock:
            self.frames.append(PatrolFrame(t=round(t, 2), camera=cam, x=round(v.x, 3), y=round(v.y, 3),
                                           yaw=round(math.remainder(v.yaw, math.tau), 3), photo=name, look=look,
                                           masked=[list(r) for r in masked]))
            self.seen.update(map(tuple, hits))
            if self.look is not None and self.stored is not None:
                self.look_queue.put(name)
                if not self.looking:
                    self.looking = True
                    threading.Thread(target=self._look_loop, daemon=True, name="looks").start()

    def _look_loop(self) -> None:
        while True:
            with self.lock:  # frames are put in under it too: none is left lying as the thread ends
                if self.look_queue.empty():
                    self.looking = False
                    return
                name = self.look_queue.get()
            try:
                jpg = self.stored(name)
                if jpg is not None:
                    f = self.look.features(jpg).astype(np.float16)
                    with self.lock:
                        self.looks[name] = f
            except Exception:  # noqa: BLE001  a frame without look features is only left out of comparisons
                pass
            finally:
                self.look_queue.task_done()

    def look_arrays(self, wait_s: float = LOOK_WAIT_S) -> dict[str, np.ndarray]:
        """Every frame's look features, once the thread has caught up (or `wait_s` has passed)."""
        if self.look is None:
            return {}
        deadline = time.time() + wait_s
        while self.look_queue.unfinished_tasks and time.time() < deadline:
            time.sleep(0.2)
        with self.lock:
            names = sorted(self.looks)
            if not names:
                return {}
            return {"names": np.array(names), "features": np.stack([self.looks[n] for n in names])}

    def _scan(self, now: float, pose, people) -> None:
        scan_t, pts = self.robot.get("scan")
        if pts is None or scan_t == self.last_scan or now - scan_t > FRESH_S or now - self.scan_at < SCAN_S:
            return
        self.last_scan, self.scan_at = scan_t, now
        world = to_world(np.asarray(pts, dtype=float).reshape(-1, 2), *pose)
        if len(people) and len(world):
            pp = np.asarray(people, dtype=float)
            world = world[np.linalg.norm(world[:, None, :] - pp[None], axis=2).min(axis=1) > PERSON_ROOM]
        origin = to_world(np.array([[self.lidar_x, 0.0]]), *pose)[0]
        with self.lock:
            new = self.scans.add(world, (float(origin[0]), float(origin[1])))
        if new and self.grid is not None:
            self.grid.add(new)

    def _pose_at(self, t: float) -> tuple[float, float, float]:
        """Where the robot was at time t: between the two poses around it, or the nearest one."""
        poses = self.poses
        if not poses:
            _, pose = self.robot.get("pose")
            return tuple(pose)
        if t <= poses[0][0]:
            return poses[0][1:]
        for (t0, x0, y0, a0), (t1, x1, y1, a1) in zip(poses, list(poses)[1:]):
            if t0 <= t <= t1:
                k = (t - t0) / (t1 - t0) if t1 > t0 else 0.0
                return x0 + k * (x1 - x0), y0 + k * (y1 - y0), a0 + k * math.remainder(a1 - a0, math.tau)
        return poses[-1][1:]

    def _ensure_grid(self, pose) -> None:
        if self.grid is None:  # no map: a box around where the run started
            box = cv.Grid.around(np.array([[pose[0], pose[1]]]), 40.0)
            self.grid, self.scans = cv.Grid(box), cv.Scans(box)

    # ---------- results ----------
    def views(self, looks: bool = True) -> list[cv.View]:
        with self.lock:
            frames = list(self.frames)
        return [cv.View(f.x, f.y, f.yaw, self.mounts[f.camera].fov) for f in frames
                if f.camera in self.mounts and (looks or f.look is None)]

    def cells(self, final: bool) -> tuple[set[cv.Cell], set[cv.Cell]]:
        """Target and covered cells: as they stand while the run drives, or worked out again from every frame."""
        with self.lock:
            path = np.array([(x, y) for x, y, _ in self.path]) if self.path else np.empty((0, 2))
            solid, seen = (self.scans.solid() if self.scans else set()), set(self.seen)
        target = cv.targets(solid, path, self.reach)
        if self.grid is None:
            return target, set()
        if final:
            seen = cv.seen_by(self.grid, self.views())
        return target, cv.covered(target, seen)

    def summary(self, target: set[cv.Cell], got: set[cv.Cell], looks: int = 0, looks_missed: int = 0) -> PatrolCoverage:
        return PatrolCoverage(reach=self.reach, light=cv.LIGHT_M, target=len(target), covered=len(got),
                              frames=len(self.frames), blind=[PatrolBlindSpot(**b) for b in cv.blind_spots(target - got)],
                              looks=looks, looks_missed=looks_missed)

    def cells_doc(self, target: set[cv.Cell], got: set[cv.Cell]) -> PatrolCoverageCells:
        return PatrolCoverageCells(cell=cv.CELL, target=sorted(target), covered=sorted(got))

    def data(self) -> dict:
        """What working out look points later needs, besides the frames (kept in the track) and the map."""
        with self.lock:
            return {"cell": cv.CELL, "reach": self.reach, "path": list(self.path),
                    "solid": sorted(self.scans.solid()) if self.scans else [],
                    "mounts": {cam: [m.x, m.y, m.yaw, round(m.fov, 4)] for cam, m in self.mounts.items()}}

    def scan_arrays(self) -> dict[str, np.ndarray]:
        with self.lock:
            return self.scans.sparse() if self.scans else {}


def _zone_gap(z: Zone, x: float, y: float) -> float:
    x1, x2, y1, y2 = min(z.x1, z.x2), max(z.x1, z.x2), min(z.y1, z.y2), max(z.y1, z.y2)
    return math.hypot(max(x1 - x, 0.0, x - x2), max(y1 - y, 0.0, y - y2))


def look_plan(frames: list[PatrolFrame], data: dict, walls: np.ndarray, zones: list[Zone],
              stops_at: list[float | None]) -> tuple[list[PatrolLookPoint], float, float] | None:
    """Look points for a route, from one of its runs: what that run's frames saw on the way (not at earlier look
    points), its lidar returns, the map and today's keep-out zones. `stops_at`: when the run reached each stop,
    which says on which leg each look point lies. Returns the points and the coverage without and with them, or
    None when the run gives nothing to go on (no path, no lidar returns near it, no cameras)."""
    path_t = data.get("path") or []
    if not path_t:
        return None
    path = np.array([(x, y) for x, y, _ in path_t], dtype=float)
    times = np.array([t for *_, t in path_t], dtype=float)
    solid = {(int(i), int(j)) for i, j in data.get("solid", [])}
    wall_cells = {cv.cell_of(x, y) for x, y in walls} if len(walls) else set()
    grid = cv.Grid(cv.Grid.around(np.vstack([walls, path]) if len(walls) else path, 3.0), wall_cells | solid)
    mounts = {cam: cv.Mount(*m) for cam, m in (data.get("mounts") or {}).items()}
    target = cv.targets(solid, path, float(data.get("reach", cv.COVER_M)))
    if not target or not mounts:
        return None
    seen = cv.seen_by(grid, [cv.View(f.x, f.y, f.yaw, mounts[f.camera].fov) for f in frames
                             if f.camera in mounts and f.look is None])
    before = cv.covered(target, seen)
    points, added = cv.plan_looks(grid, target, seen, path, times, list(mounts.values()),
                                  lambda x, y: all(_zone_gap(z, x, y) >= cv.LOOK_ZONE_M for z in zones))
    reached = sorted(a for a in stops_at if a is not None)
    out = [PatrolLookPoint(x=round(p.x, 2), y=round(p.y, 2), yaws=[round(a, 3) for a in p.yaws],
                           leg=sum(1 for a in reached if a <= p.t), gain=p.gain) for p in points]
    return out, len(before) / len(target), (len(before) + len(added)) / len(target)
