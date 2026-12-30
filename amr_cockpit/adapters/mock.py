"""Simulated robot: try the cockpit without hardware, and test it.

A Kachaka-sized robot in a small office (see mock_world.py) with a dock, lidar, front and back
cameras, lights, battery and simple navigation along the shortest path. With `walker`, someone walks round the
office for the robot to follow (follow_me.py): the lidar and the cameras see them, and the robot's own person
detector reports them in the front camera, as a Kachaka's does. With `trailer`, someone follows the robot about,
as a guest it shows the way does (guide.py), while `trailing` is on.
"""
from __future__ import annotations

import json
import math
import socket
import threading
import time
from collections import deque

import numpy as np

from ..geometry import rect_perimeter, to_world, wrap
from ..safety import Body, DockSpec, LidarSpec
from .base import Camera, CommandResult, DepthCamera, Intrinsics, MapData, NotSupported, Place, RobotAdapter, ShelfInfo
from .mock_world import ORIGIN, PERSON_R, RES, WALL_H, Person, World, map_png

HZ = 50
CAM_W, CAM_H, CAM_FOV = 480, 270, 100.0
DOCK_POSE = (1.0, 1.2, 0.0)
PUT_QUIET_S = 1.0  # put somewhere over UDP (follow_udp): it stands there, and drives again once poses stop this long
PLACES = [("desk", "Desk area", 3.3, 5.6, math.pi / 2), ("meeting", "Meeting room", 12.0, 9.4, 0.0),
          ("printer", "Printer", 13.5, 2.0, 0.0), ("cart_home", "Cart's home", 6.5, 0.9, math.pi / 2)]
# A shelf against the bottom wall, picked up from above; its home place stands 0.4 m out from it, as on a Kachaka.
SHELF = ShelfInfo(id="cart", name="Cart", x=6.5, y=0.5, home="cart_home", size=(0.37, 0.32, 1.0), theta=math.pi / 2)
SHELF_OUT = 0.4  # how far the robot drives out from under a shelf it set down
# Someone walking round the office: (x, y, seconds to stand there). They set off once the robot has come out to
# them, stand and wait when it falls more than WALK_WAIT_M behind, and walk on when it is near again.
WALK = [(2.4, 1.2, 3.0), (4.5, 1.2, 0), (6.5, 2.0, 0), (7.4, 3.6, 0), (9.5, 3.6, 0), (12.8, 2.0, 4.0),
        (12.8, 5.0, 0), (10.0, 5.5, 0), (8.6, 3.6, 0), (7.4, 3.6, 0), (6.5, 2.0, 0), (4.5, 1.6, 0), (2.4, 1.2, 6.0)]
WALK_SPEED, WALK_START_M, WALK_WAIT_M = 0.3, 2.0, 3.5  # as fast as the robot may follow
CORNER_M = 0.12  # it turns for the next corner of its way this near one: sooner, it cuts the corner into the wall
DETECT_M = 6.0  # the robot's own person detector sees people this far
# Someone following the robot: along the way it went, keeping TRAIL_GAP_M from it, at most TRAIL_SPEED.
TRAIL_GAP_M, TRAIL_SPEED, TRAIL_STEP_M = 1.1, 0.45, 0.1
# A depth (ToF) camera as a Kachaka Pro's (2026-11-11): 160 x 120, at the front 4 cm up, looking ahead and 45° up.
TOF_W, TOF_H, TOF_K = 160, 120, [89.34, 0.0, 77.55, 0.0, 89.18, 58.33, 0.0, 0.0, 1.0]
TOF_X, TOF_Z = 0.221, 0.042
TOF_R = np.array([[0.0, 0.7071, 0.7071], [-1.0, 0.0, 0.0], [0.0, -0.7071, 0.7071]])  # base_link from camera


class MockAdapter(RobotAdapter):
    kind = "mock"
    name = "Simulated robot"
    body = Body(x0=-0.150, x1=0.237, y0=-0.120, y1=0.120)
    lidar = LidarSpec()  # sees all around
    dock = DockSpec(width=0.215, depth=0.105)
    # The renderer draws level cameras, so these have no pitch or roll.
    cameras = (Camera("front", "front", x=0.20, z=0.09),
               Camera("back", "back", x=-0.14, z=0.09, yaw=math.pi, on_demand=True))
    max_linear, max_angular, nav_speed = 0.3, 1.2, 0.3
    features = frozenset({"map", "navigation", "docking", "retrace_dock", "shelves", "speech", "volume",
                          "lights_front", "lights_back", "battery", "depth_camera", "put_down", "relocalize"})

    def __init__(self, battery: float = 80.0, camera_delay: float = 0.0, walker: bool | list = False,
                 caller: list | None = None, trailer: list | None = None, back_detection: bool = False,
                 follow_udp: str | None = None, dock: list | None = None):
        """`camera_delay` (s): frames show the office as it was this long ago, as a real robot's camera does once
        its frames are encoded and sent; the page makes up for it while turning. `walker`: someone walks round
        the office (True: along WALK; or a list of (x, y, seconds to stand there)); `caller`: (x, y) where someone
        crouches and claps, calling the robot as one calls a dog (cute.py); `trailer`: (x, y) where someone stands
        who follows the robot about while `trailing` (guide.py); `people` are who is there. `back_detection`: the
        robot's own person detector looks at the back camera too, standing in for the cockpit's (people.py), which
        looks at any camera but has no model in the tests. `follow_udp` ("host:port"): it takes poses there, as
        a twin does (docs/sim2real.md, The twin's side): each {"x", "y", "yaw"} puts it there, in its map's frame.
        `dock` (x, y, yaw): where its dock is and it starts, to run several in one office (fleet.py)."""
        super().__init__()
        self.camera_delay = max(0.0, float(camera_delay))
        self.walk = [tuple(map(float, (list(w) + [0])[:3])) for w in (WALK if walker is True else walker or [])]
        self.people: list[Person] = [Person(*self.walk[0][:2])] if self.walk else []
        if caller is not None:
            self.people.append(Person(float(caller[0]), float(caller[1]), shirt=(0.25, 0.55, 0.85), height=1.0,
                                      clap_hz=2.0))
        self.trailer = Person(float(trailer[0]), float(trailer[1]), shirt=(0.30, 0.65, 0.35)) if trailer else None
        self.trailing = True
        if self.trailer is not None:
            self.people.append(self.trailer)
        self.back_detection = back_detection
        if self.people or back_detection:
            self.features = MockAdapter.features | {"object_detection"}
        self.poses: deque = deque(maxlen=HZ * 3)  # (time, x, y, yaw)
        self.world = World()
        self.dock_pose = tuple(float(v) for v in dock) if dock else DOCK_POSE
        self.pose = list(self.dock_pose)
        self.v = self.w = 0.0
        self.cmd = (0.0, 0.0, 0.0)  # v, w, time
        self.manual = False
        self.battery = battery
        self.goal = None  # {"path": [...], "yaw": float|None, "kind": str}
        self.light = {"front": 0, "back": 0}
        self.shelf = [SHELF.x, SHELF.y, SHELF.theta]  # where the one shelf stands (or rides)
        self.aboard: str | None = None
        self._volume = 3
        self.lock = threading.Lock()
        self.png = map_png(self.world.grid)
        self.follow_udp = _address(follow_udp) if follow_udp else None
        self.put_at = 0.0
        self.rocked_until = 0.0  # somebody rocks it from side to side until then (shake.py)

    # ---------- simulation ----------
    def start(self) -> None:
        threading.Thread(target=self._physics, daemon=True, name="mock-physics").start()
        threading.Thread(target=self._sensors, daemon=True, name="mock-sensors").start()
        threading.Thread(target=self._cameras, daemon=True, name="mock-cameras").start()
        if self.walk:
            threading.Thread(target=self._walker, daemon=True, name="mock-walker").start()
        if self.trailer is not None:
            threading.Thread(target=self._trail, daemon=True, name="mock-trailer").start()
        if self.follow_udp is not None:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.bind(self.follow_udp)
            threading.Thread(target=self._follow, args=(sock,), daemon=True, name="mock-follow").start()

    def _follow(self, sock: socket.socket) -> None:
        """Poses over UDP: each puts the robot there, standing still and with whatever it was doing dropped."""
        sock.settimeout(0.5)
        with sock:
            while not self.closed.is_set():
                try:
                    data = sock.recv(1024)
                    p = json.loads(data)
                    x, y, yaw = float(p["x"]), float(p["y"]), float(p["yaw"])
                except (TimeoutError, socket.timeout):
                    continue
                except (ValueError, KeyError, TypeError, OSError):
                    continue  # not a pose: left alone
                if not all(map(math.isfinite, (x, y, yaw))):
                    continue
                with self.lock:
                    self.pose, self.v, self.w, self.goal = [x, y, wrap(yaw)], 0.0, 0.0, None
                    self.put_at = time.time()
                    self.poses.append((self.put_at, *self.pose))

    def _docked(self) -> bool:
        x, y, yaw = self.pose
        return math.hypot(x - self.dock_pose[0], y - self.dock_pose[1]) < 0.05 and abs(wrap(yaw - self.dock_pose[2])) < 0.1

    def _physics(self) -> None:
        dt = 1 / HZ
        while not self.closed.is_set():
            t0 = time.time()
            with self.lock:
                tv, tw = self._target(t0)
                self.v += float(np.clip(tv - self.v, -0.5 * dt * 2, 0.5 * dt * 2))
                self.w += float(np.clip(tw - self.w, -2.0 * dt * 2, 2.0 * dt * 2))
                x, y, yaw = self.pose
                nyaw = yaw + self.w * dt
                nx, ny = x + self.v * math.cos(nyaw) * dt, y + self.v * math.sin(nyaw) * dt
                outline = to_world(rect_perimeter(self.body.x0, self.body.x1, self.body.y0, self.body.y1, 0.04), nx, ny, nyaw)
                if self.world.blocked(outline[:, 0], outline[:, 1]).any() and not self._docked():
                    self.v = self.w = 0.0  # bumped into something
                else:
                    self.pose = [nx, ny, wrap(nyaw)]
                self.poses.append((t0, *self.pose))
                charging = self._docked() and abs(self.v) < 1e-3
                self.battery = min(100.0, self.battery + dt * 2 / 60) if charging else max(0.0, self.battery - dt * 0.5 / 60)
            self.closed.wait(max(0.0, dt - (time.time() - t0)))

    def _target(self, now: float) -> tuple[float, float]:
        if now - self.put_at < PUT_QUIET_S:
            return 0.0, 0.0  # being put somewhere: it stands where it is put
        if self.goal is None:
            v, w, t = self.cmd
            return (v, w) if now - t < 0.5 else (0.0, 0.0)  # the robot's own watchdog
        x, y, yaw = self.pose
        goal = self.goal
        if goal.get("phase") == "back":  # straight back onto the dock
            dx, dy, dyaw = self.dock_pose[0] - x, self.dock_pose[1] - y, self.dock_pose[2]
            behind = dx * math.cos(dyaw) + dy * math.sin(dyaw)  # negative while still in front of the dock
            if behind > -0.005:
                self.goal = None
                return 0.0, 0.0
            return -min(0.1, -behind + 0.02), float(np.clip(2.0 * wrap(dyaw - yaw), -0.5, 0.5))
        path = goal["path"]
        while len(path) > 1 and math.hypot(path[0][0] - x, path[0][1] - y) < CORNER_M:
            path.pop(0)
        gx, gy = path[0]
        dist = math.hypot(gx - x, gy - y)
        if len(path) == 1 and dist < 0.04:
            if goal["yaw"] is None or abs(wrap(goal["yaw"] - yaw)) < 0.03:
                if goal["kind"] == "dock":
                    goal["phase"] = "back"
                else:
                    self.goal = goal["then"]() if "then" in goal else None
                return 0.0, 0.0
            return 0.0, float(np.clip(2.0 * wrap(goal["yaw"] - yaw), -0.8, 0.8))
        err = 0.0 if goal["kind"] == "depart" else wrap(math.atan2(gy - y, gx - x) - yaw)
        w = float(np.clip(2.5 * err, -0.9, 0.9))
        v = 0.0 if abs(err) > 0.8 else min(self.nav_speed, 0.8 * dist + 0.05) * math.cos(err)
        return v, w

    def _sensors(self) -> None:
        angles = np.radians(np.arange(0, 360, 1.0))
        while not self.closed.is_set():
            with self.lock:
                x, y, yaw = self.pose
                v, w, docked = self.v, self.w, self._docked()
                command = self.goal["kind"] if self.goal else None
                manual, battery, aboard = self.manual, self.battery, self.aboard
                if aboard:
                    self.shelf = [x, y, yaw]
            d = self.world.raycast(x, y, yaw + angles, people=list(self.people))
            ok = np.isfinite(d)
            pts = np.column_stack((d[ok] * np.cos(angles[ok]), d[ok] * np.sin(angles[ok])))
            self.store.put("scan", pts)
            self.store.put("odom", {"pose": (x, y, yaw), "v": v, "w": w})
            self.store.put("pose", (x, y, yaw))
            rocking = time.time() < self.rocked_until  # by hand: the wheels stay where they are
            self.store.put("imu", w + (0.5 * math.sin(2 * math.pi * 1.5 * time.time()) if rocking else 0.0))
            power = ("full" if battery >= 99.5 else "charging") if docked and abs(v) < 1e-3 else "discharging"
            self.store.put("status", {"battery": int(round(battery)), "power": power, "command": command,
                                      "manual": manual, "shelf": aboard, "errors": []})
            self.closed.wait(0.1)

    def _pose_at(self, t: float) -> tuple[float, float, float]:
        """Where the robot was at time t (the latest pose recorded by then); call with the lock held."""
        for at, x, y, yaw in reversed(self.poses):
            if at <= t:
                return x, y, yaw
        return tuple(self.pose)

    def _cameras(self) -> None:
        while not self.closed.is_set():
            t0 = time.time()
            taken = t0 - self.camera_delay
            with self.lock:
                x, y, yaw = self._pose_at(taken) if self.camera_delay else self.pose
                light = dict(self.light)
            seen = None  # what the robot's person detector found, when it looked
            for cam in self.cameras:
                if cam.on_demand and self.store.viewers[cam.id] <= 0 and cam.id != "front":
                    continue
                c, s = math.cos(yaw), math.sin(yaw)
                cx, cy = x + c * cam.x - s * cam.y, y + s * cam.x + c * cam.y
                people = list(self.people)
                jpg = self.world.render(cx, cy, yaw + cam.yaw, cam.z, light[cam.role], CAM_W, CAM_H, CAM_FOV,
                                        people=people)
                self.store.put(cam.id, jpg, taken=taken)
                if cam.role == "front" and self.store.viewers["tof"] > 0:
                    self.store.put("tof", self._depth(x, y, yaw, people))
                if "object_detection" in self.features and (cam.role == "front" or self.back_detection):
                    seen = (seen or []) + self._detect(cx, cy, yaw + cam.yaw, cam, people)
            if seen is not None:
                self.store.put("detection", seen, taken=taken)
            self.closed.wait(max(0.02, 0.125 - (time.time() - t0)))

    def depth_camera(self) -> DepthCamera:
        return DepthCamera(Intrinsics(width=TOF_W, height=TOF_H, K=list(TOF_K), D=[0.0] * 5), TOF_R.copy(),
                           np.array([TOF_X, 0.0, TOF_Z]))

    def _depth(self, x: float, y: float, yaw: float, people: list[Person]) -> dict:
        """What the depth camera sees from the robot at (x, y, yaw): the walls up to their height, and people
        (16-bit mm along its view, 0 where nothing comes back)."""
        if not hasattr(self, "_tof_dirs"):
            u, v = np.meshgrid(np.arange(TOF_W) + 0.5, np.arange(TOF_H) + 0.5)
            ray = np.stack([(u - TOF_K[2]) / TOF_K[0], (v - TOF_K[5]) / TOF_K[4], np.ones_like(u)], -1)
            self._tof_dirs = ray @ TOF_R.T  # base_link, per pixel, for a depth of 1
        d = self._tof_dirs
        flat = np.hypot(d[..., 0], d[..., 1])
        c, s = math.cos(yaw), math.sin(yaw)
        ox, oy = x + c * TOF_X, y + s * TOF_X
        az = np.round(np.degrees(np.arctan2(d[..., 1], d[..., 0]) + yaw)).astype(int) % 360
        reach = self.world.raycast(ox, oy, np.radians(np.arange(360.0)), max_range=4.0, people=people)[az]
        depth = reach / np.maximum(flat, 1e-6)  # along the view: the ray meets the wall's plane there
        z = TOF_Z + depth * d[..., 2]
        top = max([WALL_H] + [p.height for p in people])
        mm = np.where(np.isfinite(depth) & (z <= top) & (depth < 4.0), depth * 1000.0, 0.0)
        return {"w": TOF_W, "h": TOF_H, "data": mm.astype(np.uint16).tobytes()}

    def _detect(self, x: float, y: float, yaw: float, cam: Camera, people: list[Person]) -> list[dict]:
        """People the robot's own detector finds in a camera: boxes in its pixels and how far they are."""
        f, cx, cy = World.intrinsics(CAM_W, CAM_H, CAM_FOV)
        out = []
        for p in people:
            d = math.hypot(p.x - x, p.y - y)
            b = wrap(math.atan2(p.y - y, p.x - x) - yaw)
            if d > DETECT_M or abs(b) > math.radians(CAM_FOV / 2) - 0.05 or d < PERSON_R + 0.05:
                continue
            if self.world.raycast(x, y, np.array([yaw + b]), max_range=d)[0] < d - PERSON_R:
                continue  # behind a wall
            zp = d * math.cos(b)
            half = math.atan(PERSON_R / d)
            u0, u1 = cx - f * math.tan(b + half), cx - f * math.tan(b - half)
            v0, v1 = cy - f * (p.height - cam.z) / zp, cy + f * cam.z / zp
            u0, u1, v0, v1 = max(0.0, u0), min(float(CAM_W), u1), max(0.0, v0), min(float(CAM_H), v1)
            if u1 - u0 > 2 and v1 - v0 > 2:
                out.append({"label": "person", "score": 0.9, "dist": round(d - PERSON_R, 2), "camera": cam.id,
                            "x": round(u0, 1), "y": round(v0, 1), "w": round(u1 - u0, 1), "h": round(v1 - v0, 1)})
        return out

    def _walker(self) -> None:
        dt, i, wait_until, out = 0.05, 0, None, False
        while not self.closed.is_set():
            self.closed.wait(dt)
            if not self.people:
                continue
            p = self.people[0]
            with self.lock:
                rx, ry, _ = self.pose
                docked = self._docked()
            near = math.hypot(rx - p.x, ry - p.y)
            if not out:  # waiting for the robot to come out to them
                out = not docked and near < WALK_START_M
                wait_until = time.time() + self.walk[0][2] if out else None
                continue
            if wait_until is not None and time.time() < wait_until or near > WALK_WAIT_M:
                continue
            wait_until = None
            nx, ny, pause = self.walk[(i + 1) % len(self.walk)]
            step = math.hypot(nx - p.x, ny - p.y)
            if step <= WALK_SPEED * dt:
                p.x, p.y, i = nx, ny, (i + 1) % len(self.walk)
                wait_until = time.time() + pause if pause else None
            else:
                p.x += (nx - p.x) / step * WALK_SPEED * dt
                p.y += (ny - p.y) / step * WALK_SPEED * dt

    def _trail(self) -> None:
        """Walk after the robot: toward the latest place it passed that can be seen from here (so not through a
        wall), stopping TRAIL_GAP_M from it."""
        dt, way = 0.05, deque(maxlen=400)
        p = self.trailer
        while not self.closed.is_set():
            self.closed.wait(dt)
            with self.lock:
                rx, ry, _ = self.pose
            if not way or math.hypot(way[-1][0] - rx, way[-1][1] - ry) >= TRAIL_STEP_M:
                way.append((rx, ry))
            if not self.trailing or p not in self.people or math.hypot(rx - p.x, ry - p.y) <= TRAIL_GAP_M:
                continue
            pts = np.array(way)[::-1]  # the latest first
            d = np.hypot(pts[:, 0] - p.x, pts[:, 1] - p.y)
            reach = self.world.raycast(p.x, p.y, np.arctan2(pts[:, 1] - p.y, pts[:, 0] - p.x), max_range=10.0)
            seen = np.nonzero(reach >= d - 0.05)[0]
            if not len(seen):
                continue
            tx, ty = pts[seen[0]]
            step = math.hypot(tx - p.x, ty - p.y)
            if step > 1e-6:
                k = min(1.0, TRAIL_SPEED * dt / step)
                p.x, p.y = p.x + (tx - p.x) * k, p.y + (ty - p.y) * k

    # ---------- manual control ----------
    def set_velocity(self, v: float, w: float) -> None:
        with self.lock:
            self.goal = None
            self.manual = True
            self.cmd = (v, w, time.time())

    def release(self) -> None:
        with self.lock:
            self.cmd = (0.0, 0.0, time.time())
            self.manual = False

    # ---------- commands ----------
    def _navigate(self, x: float, y: float, yaw: float | None, kind: str) -> CommandResult:
        with self.lock:
            start = (self.pose[0], self.pose[1])
        path = self.world.plan(start, (x, y))
        if path is None:
            return CommandResult(ok=False, detail="no path")
        with self.lock:
            self.goal = {"path": path, "yaw": yaw, "kind": kind}
            self.manual = False
        return CommandResult(ok=True)

    def depart_dock(self) -> CommandResult:
        with self.lock:
            if not self._docked():
                return CommandResult(ok=True)
            x, y, yaw = self.pose
            self.goal = {"path": [(x + 0.4 * math.cos(yaw), y + 0.4 * math.sin(yaw))], "yaw": yaw, "kind": "depart"}
            self.manual = True
        return CommandResult(ok=True)

    def return_home(self) -> CommandResult:
        with self.lock:
            if self._docked():
                return CommandResult(ok=True)
        x, y, yaw = self.dock_pose
        return self._navigate(x + 0.45 * math.cos(yaw), y + 0.45 * math.sin(yaw), yaw, "dock")

    def cancel(self) -> CommandResult:
        with self.lock:
            self.goal = None
        return CommandResult(ok=True)

    def move_to_location(self, location_id: str) -> CommandResult:
        place = next((p for p in self.locations() if p.id == location_id), None)
        if place is None:
            return CommandResult(ok=False, detail="unknown location")
        return self._navigate(place.x, place.y, place.theta, "move_to_location")

    def move_to_pose(self, x: float, y: float, yaw: float) -> CommandResult:
        return self._navigate(x, y, yaw, "move_to_pose")

    @staticmethod
    def _spots(place: Place) -> tuple[tuple[float, float], tuple[float, float]]:
        """Where a shelf set down at a place stands, and where the robot ends up beside it, as on a Kachaka: at the
        shelf's home the shelf stands 0.4 m behind the place and the robot drives out onto it; at any other place
        the shelf stands on it and the robot backs out to 0.4 m behind it."""
        behind = (place.x - SHELF_OUT * math.cos(place.theta), place.y - SHELF_OUT * math.sin(place.theta))
        return (behind, (place.x, place.y)) if place.id == SHELF.home else ((place.x, place.y), behind)

    def _carry(self, shelf_id: str, place_id: str, kind: str) -> CommandResult:
        """Fetch the shelf where it stands (from any free side) unless it is on board, carry it to its spot at the place,
        set it down and get out (see _spots)."""
        place = next((p for p in self.locations() if p.id == place_id), None)
        if place is None or shelf_id != SHELF.id:
            return CommandResult(ok=False, detail="unknown location or shelf")
        (shx, shy), (rx, ry) = self._spots(place)

        def set_down():
            self.aboard = None
            return {"path": [(rx, ry)], "yaw": place.theta, "kind": kind}

        def carry():  # the lock is held
            self.aboard = SHELF.id
            path = self.world.plan((self.pose[0], self.pose[1]), (shx, shy))
            return {"path": path, "yaw": place.theta, "kind": kind, "then": set_down} if path else None
        if self.aboard:
            with self.lock:
                goal = carry()
                self.goal = goal or self.goal
            return CommandResult(ok=goal is not None, detail="" if goal else "no path")
        with self.lock:
            sx, sy, sth = self.shelf
        for a in (sth + math.pi, sth, sth + math.pi / 2, sth - math.pi / 2):
            if self._navigate(sx + SHELF_OUT * math.cos(a), sy + SHELF_OUT * math.sin(a), a, kind).ok:
                with self.lock:
                    self.goal["then"] = lambda: {"path": [(sx, sy)], "yaw": a, "kind": kind, "then": carry}
                return CommandResult(ok=True)
        return CommandResult(ok=False, detail="no path")

    def move_shelf(self, shelf_id: str, location_id: str) -> CommandResult:
        return self._carry(shelf_id, location_id, "move_shelf")

    def return_shelf(self, shelf_id: str) -> CommandResult:
        return self._carry(shelf_id, SHELF.home, "return_shelf")

    def shelves(self) -> list[ShelfInfo]:
        with self.lock:
            x, y, th = self.shelf
        return [ShelfInfo(id=SHELF.id, name=SHELF.name, x=x, y=y, home=SHELF.home, size=SHELF.size, theta=th)]

    def put_down_shelf(self, shelf_id: str) -> CommandResult:
        with self.lock:
            if self.aboard != shelf_id:
                return CommandResult(ok=False, detail="no shelf on board")
            self.aboard = None
        return CommandResult(ok=True)

    def relocalize(self) -> CommandResult:
        return CommandResult(ok=True)  # it never loses itself

    def speak(self, text: str) -> CommandResult:
        print(f"{time.strftime('%H:%M:%S')} [mock] says: {text}", flush=True)
        return CommandResult(ok=True)

    def actions(self) -> list[dict]:
        return [{"name": "chime", "line": "play a chime n times (1 to 3), to be noticed",
                 "params": {"n": {"type": "integer", "minimum": 1, "maximum": 3}}}]

    def do_action(self, name: str, args: dict) -> CommandResult:
        if name != "chime":
            raise NotSupported(name)
        n = max(1, min(3, int(args.get("n", 1))))
        print(f"{time.strftime('%H:%M:%S')} [mock] chimes {n} times", flush=True)
        time.sleep(0.3 * n)
        return CommandResult(ok=True)

    def volume(self) -> int:
        return self._volume

    def set_volume(self, volume: int) -> None:
        self._volume = volume

    def set_light(self, which: str, intensity: int) -> None:
        with self.lock:
            self.light[which] = intensity

    # ---------- static data ----------
    def map_id(self) -> str | None:
        return "mock-office"

    def map(self) -> MapData:
        return MapData(map_id="mock-office", png=self.png, occupancy=self.world.grid, resolution=RES,
                       origin_x=ORIGIN[0], origin_y=ORIGIN[1])

    def locations(self) -> list[Place]:
        return [Place("home", "Dock", *self.dock_pose)] + [Place(*p) for p in PLACES]

    def camera_info(self, camera_id: str) -> Intrinsics | None:
        if camera_id not in {c.id for c in self.cameras}:
            return None
        f, cx, cy = World.intrinsics(CAM_W, CAM_H, CAM_FOV)
        return Intrinsics(width=CAM_W, height=CAM_H, K=[f, 0, cx, 0, f, cy, 0, 0, 1], D=[0, 0, 0, 0, 0])


def _address(text: str) -> tuple[str, int]:
    host, _, port = str(text).rpartition(":")
    return host or "127.0.0.1", int(port)
