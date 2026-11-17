"""The office twin in Isaac, run from this cockpit (docs/sim2real.md): Patrol > Twin sync shows it following this
robot, its camera next to the real one, and dry runs (dry_run.py) put it where the robot stands and let it drive.

The cockpit starts and stops the twin with the commands set under [sim2real] (twin_up, twin_down: novacarter-agent-
sim's twin.sh up and down), and passes the twin cockpit's camera stream through, so the page needs nothing but this
server. Isaac starts in 2 to 3 minutes; it runs only while someone wants it: one a dry run started goes down when no
dry run has used it and no page has looked at it for LINGER_S.

While the twin is up and no dry run has it, the real robot's pose goes to the twin's scene 15 times a second (UDP to
twin_follow, office_twin.py FOLLOW_UDP): it stands where the robot stands. The twin is built from an older drawing of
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

from .adapters.base import MapData
from .maps import MapArchive, Move

LOG_LINES = 20
FOLLOW_HZ = 15.0
CHECK_S = 2.0  # how often the loop asks whether the twin is up, and works out its frame again
LINGER_S = 600.0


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
        self.taken = False  # a dry run drives it: the real robot's poses are not sent
        self.is_up = False  # as last checked
        self._info: dict | None = None  # the twin cockpit's map (MapInfo), while it is up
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
        """A page shows the twin (Patrol > Twin sync): one a dry run started stays up a while longer."""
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

    def free_at(self, x: float, y: float) -> bool:
        """Whether the twin's map has floor at (x, y), in the twin's frame."""
        info = self._map_info()
        if info is None:
            return False
        col = math.floor((x - info["origin_x"]) / info["resolution"])
        row = info["height"] - 1 - math.floor((y - info["origin_y"]) / info["resolution"])
        if not (0 <= col < info["width"] and 0 <= row < info["height"]):
            return False
        return base64.b64decode(info["occupancy"])[row * info["width"] + col] == 0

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
        for map_id in self.archive.ids():
            m = self.archive.load(map_id)
            if m is None or m.occupancy.shape != (info["height"], info["width"]) \
                    or abs(m.resolution - info["resolution"]) > 1e-6 \
                    or abs(m.origin_x - info["origin_x"]) > 1e-3 or abs(m.origin_y - info["origin_y"]) > 1e-3:
                continue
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
                        self._info, frame = None, None
                    else:
                        frame = self.frame()
                    if self.down_at is not None and now >= self.down_at and not self.taken and not self.busy:
                        self.down()
                if not self.is_up or self.taken or self.follow is None or frame is None:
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
