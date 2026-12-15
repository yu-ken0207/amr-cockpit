"""The office twin in Isaac, run from this cockpit (docs/sim2real.md): Patrol > Twin sync shows it following this
robot, its camera next to the real one, and dry runs (dry_run.py) put it where the robot stands and let it drive.

The cockpit starts and stops the twin with the commands set under [sim2real] (twin_up, twin_down: novacarter-agent-
sim's twin.sh up and down), and passes the twin cockpit's camera stream through, so the page needs nothing but this
server. Isaac starts in 2 to 3 minutes; it runs only while someone wants it: one a dry run started goes down when no
dry run has used it and no page has looked at it for LINGER_S.

While Patrol > Twin sync is open and no dry run has the twin, the real robot's pose goes to the twin's scene 15
times a second (UDP to twin_follow, office_twin.py FOLLOW_UDP): it stands where the robot stands. Only then: with
the poses coming all the time, the twin could not drive a patrol run of its own (novacarter-agent-sim's
twin_patrol.py for Patrol > Twin) while it was up (2026-11-17). The twin is built from an older drawing of
the map (on 2026-11-16 the map was drawn again 1.4 m over): poses go through `frame`, from this map to the twin's.
"""
from __future__ import annotations

import base64
import json
import math
import socket
import subprocess
import threading
import time
import urllib.request
from typing import Callable

import numpy as np

from .adapters.base import MapData
from .maps import MapArchive, Move

LOG_LINES = 20
FOLLOW_HZ = 15.0
CHECK_S = 2.0  # how often the loop asks whether the twin is up, and works out its frame again
LINGER_S = 600.0
WATCH_S = 10.0  # the sync page asks every 2 s while it is open: followed until it has not for this long
ROOM_M = 0.25  # a point sent to the twin: at least this far from its map's walls...
NEAR_M = 0.6  # ...moved there by at most this


class TwinSync:
    def __init__(self, url: str, up: list[str], down: list[str], log_dir, follow: tuple[str, int] | None = None,
                 pose: Callable[[], tuple[float, float, float] | None] = lambda: None,
                 archive: MapArchive | None = None, real_map: Callable[[], MapData | None] = lambda: None):
        self.url, self.up_cmd, self.down_cmd = url, up, down
        self.log = log_dir / "twin_sync.log"
        self.follow, self.pose, self.archive, self.real_map = follow, pose, archive, real_map
        self.lock = threading.Lock()
        self.busy: str | None = None  # "starting" or "stopping" while a command runs
        self.failed: str | None = None  # the last command's error, until the next one
        self.started_by: str | None = None  # "page" or "dry_run": who started the twin now up
        self.down_at: float | None = None  # a twin a dry run started goes down then
        self.watched_at = 0.0  # when Patrol > Twin sync last showed the twin
        self.taken = False  # a dry run drives it: the real robot's poses are not sent
        self.is_up = False  # as last checked
        self._info: dict | None = None  # the twin cockpit's map (MapInfo), while it is up
        self._room_m: np.ndarray | None = None  # metres from each of its cells to a wall or unknown cell
        self._frame: tuple[tuple, Move | None] | None = None  # (what it was worked out from, the move)
        self.closed = threading.Event()

    @property
    def configured(self) -> bool:
        return bool(self.up_cmd and self.down_cmd)

    def start(self) -> None:
        if self.configured:
            threading.Thread(target=self._loop, daemon=True, name="twin-follow").start()

    def close(self) -> None:
        self.closed.set()

    # ---------- starting and stopping ----------
    def up(self, by: str = "page") -> bool:
        if self.running():
            if by == "page":
                self.started_by, self.down_at = "page", None
            return True
        if not self._run("starting", self.up_cmd):
            return False
        self.started_by, self.down_at = by, None
        return True

    def down(self) -> bool:
        if not self._run("stopping", self.down_cmd):
            return False
        self.started_by = self.down_at = None
        return True

    def watched(self) -> None:
        """A page shows the twin (Patrol > Twin sync): the twin follows the robot, and one a dry run started stays up
        a while longer."""
        self.watched_at = time.time()
        if self.down_at is not None:
            self.down_at = max(self.down_at, time.time() + LINGER_S)

    def linger(self) -> None:
        """A dry run is over: a twin it started goes down after a while unused."""
        if self.started_by == "dry_run":
            self.down_at = time.time() + LINGER_S

    def _run(self, what: str, cmd: list[str]) -> bool:
        with self.lock:
            if not cmd or self.busy:
                return False
            self.busy, self.failed = what, None
        threading.Thread(target=self._wait, args=(what, cmd), daemon=True, name="twin-sync").start()
        return True

    def _wait(self, what: str, cmd: list[str]) -> None:
        try:
            self.log.parent.mkdir(parents=True, exist_ok=True)
            with open(self.log, "a", encoding="utf-8") as out:
                out.write(f"\n{time.strftime('%Y-%m-%d %H:%M:%S')} {what}: {' '.join(cmd)}\n")
                out.flush()
                code = subprocess.run(cmd, stdout=out, stderr=subprocess.STDOUT, timeout=900).returncode
            if code != 0:
                self.failed = self._tail() or f"exit {code}"
        except (OSError, subprocess.SubprocessError) as e:
            self.failed = f"{type(e).__name__}: {e}"
        finally:
            with self.lock:
                self.busy = None

    def _tail(self) -> str:
        try:
            return "\n".join(self.log.read_text(encoding="utf-8").splitlines()[-LOG_LINES:])
        except OSError:
            return ""

    def running(self) -> bool:
        """Whether the twin's cockpit answers."""
        try:
            with urllib.request.urlopen(self.url + "/api/robot", timeout=1.5):
                return True
        except OSError:
            return False

    # ---------- the twin's cockpit ----------
    def call(self, method: str, path: str, body=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.url + path, method=method, data=data,
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.load(r)

    def camera(self, camera_id: str):
        """The twin cockpit's MJPEG stream of a camera, opened (the caller reads it and closes it)."""
        return urllib.request.urlopen(f"{self.url}/stream/{camera_id}", timeout=5)

    def _map_info(self) -> dict | None:
        if self._info is None:
            try:
                self._info = self.call("GET", "/api/map")
            except (OSError, ValueError):
                return None
        return self._info

    def twin_map_id(self) -> str | None:
        info = self._map_info()
        return info["map_id"] if info else None

    def clear_near(self, x: float, y: float, room: float = ROOM_M, within: float = NEAR_M) -> tuple[float, float] | None:
        """The point nearest (x, y), in the twin's frame, at least `room` from the walls on the twin's map and at most
        `within` from (x, y); None if there is none. A point planned on this map can sit in a wall on the twin's
        older one: by the dock (each map placed it 0.24 m apart) the twin could not plan to a bend of the real
        robot's way at all (2026-11-17). Without OpenCV (the `people` extra) the point is taken as it is."""
        info = self._map_info()
        if info is None:
            return None
        try:
            import cv2
        except ImportError:
            return x, y
        if self._room_m is None:
            occ = np.frombuffer(base64.b64decode(info["occupancy"]), np.uint8).reshape(info["height"], info["width"])
            self._room_m = cv2.distanceTransform((occ == 0).astype(np.uint8), cv2.DIST_L2, 5) * info["resolution"]
        res, h, w = info["resolution"], info["height"], info["width"]
        col, row = (x - info["origin_x"]) / res - 0.5, h - 1 - ((y - info["origin_y"]) / res - 0.5)
        k = math.ceil(within / res)
        r0, r1 = max(0, math.floor(row) - k), min(h, math.floor(row) + k + 2)
        c0, c1 = max(0, math.floor(col) - k), min(w, math.floor(col) + k + 2)
        if r0 >= r1 or c0 >= c1:
            return None
        rows, cols = np.mgrid[r0:r1, c0:c1]
        d = np.hypot(rows - row, cols - col) * res
        ok = (self._room_m[r0:r1, c0:c1] >= room) & (d <= within)
        if not ok.any():
            return None
        i = np.unravel_index(np.argmin(np.where(ok, d, np.inf)), d.shape)
        rr, cc = int(rows[i]), int(cols[i])
        return info["origin_x"] + (cc + 0.5) * res, info["origin_y"] + (h - 1 - rr + 0.5) * res

    def frame(self) -> Move | None:
        """From this map to the twin's: the twin is built from a map this cockpit kept (the same cells, origin and
        size), and the moves someone confirmed since lead from that one to the map the robot is on now. None while
        the twin is down, or built from a map this cockpit never had."""
        info, real = self._map_info(), self.real_map()
        if info is None or real is None or self.archive is None:
            return None
        key = (info["map_id"], real.map_id, real.version, len(self.archive.moves()))
        if self._frame is not None and self._frame[0] == key:
            return self._frame[1]
        found = None
        for map_id in self.archive.drawn_on(info["width"], info["height"], info["resolution"], info["origin_x"],
                                            info["origin_y"]):
            to_real = self.archive.move_between(map_id, real.map_id)
            if to_real is not None:
                found = to_real.inverse()
                break
        self._frame = (key, found)
        return found

    # ---------- following the real robot ----------
    def take(self) -> None:
        """A dry run drives the twin: the real robot's poses stop."""
        self.taken, self.down_at = True, None

    def give_back(self) -> None:
        self.taken = False

    def put(self, pose: tuple[float, float, float]) -> None:
        """The twin's robot put there (the twin's frame), once: it drives from there when nothing more comes."""
        if self.follow is None:
            return
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            for _ in range(3):
                s.sendto(json.dumps({"x": pose[0], "y": pose[1], "yaw": pose[2]}).encode(), self.follow)
                time.sleep(0.05)

    def _loop(self) -> None:
        checked, frame = 0.0, None
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as out:
            while not self.closed.wait(1.0 / FOLLOW_HZ):
                now = time.time()
                if now - checked >= CHECK_S:
                    checked = now
                    self.is_up = self.running()
                    if not self.is_up:
                        self._info, self._room_m, frame = None, None, None
                    else:
                        frame = self.frame()
                    if self.down_at is not None and now >= self.down_at and not self.taken and not self.busy:
                        self.down()
                if not self.is_up or self.taken or self.follow is None or frame is None \
                        or now - self.watched_at > WATCH_S:
                    continue
                pose = self.pose()
                if pose is None:
                    continue
                x, y = frame.point(pose[0], pose[1])
                try:
                    out.sendto(json.dumps({"x": round(x, 4), "y": round(y, 4), "yaw": round(frame.yaw(pose[2]), 4)})
                               .encode(), self.follow)
                except OSError:
                    pass
