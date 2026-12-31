"""Follow a person: whoever stands in front when it starts, wherever they go (docs/follow.md).

Every sensor the robot has takes part, each for what it does best:
- The cameras say who is a person: the robot's own person detector on the front camera, or the cockpit's
  (people.py) on the front frames of a robot without one, and on the back frames while searching. Who of several
  is the one it follows is told by the colours they wear (`same_person`): used when someone else is near them and
  to find them again, not to drop them while they are alone (a camera 7.5 cm up sees only legs a metre away).
- The lidar keeps hold of where they are, about ten times a second and to a few centimetres: the cluster their legs
  make near where they were heading, between camera sightings and beside the robot, where no camera looks. It also
  says how far a person the camera sees stands. Clusters on the map's walls are not people.
- The depth (ToF) camera keeps hold of them up close: on a Kachaka it looks ahead and up, at their body.
- Odometry carries it all from one moment to the next: they are tracked in the odometry frame, which does not jump
  when the robot's localisation corrects itself.

The drive loop (teleop.start_steer) asks how fast to go and turn twenty times a second and applies the same safety
checks as driving by keys: the robot slows for anything in the way and waits behind it, keep-out zones included.
It finds its way to them on the map: from the robot's place on the map and theirs, the cockpit's route planner (the
one navigation uses, clear of walls and keep-out zones) gives a way twice a second, and the robot heads for the
farthest point of it it can drive straight to without passing anything. Steering straight at them, or along where
they walked, kept it stopping against walls on 2026-11-12: hugging a wall a Kachaka cannot turn (its blind rear is
filled in from the map's walls). Without a map or a way, it goes the way they went: of the places they walked
through, the farthest one it can drive straight to. It keeps `distance_m` from them (along that way, and never closer in a straight line), turns to face
them, and never reverses after them.

Out of sight (round a corner, say), it first drives to where they were last seen. Lost (seen by nothing for
`lost_after_s` once there, or kept by the lidar alone for `lidar_only_s` where the camera should see them well),
it stops. With `search` it turns round, toward where they were last, looking with every camera, and
goes on when it finds them; it gives up after a full turn.
"""
from __future__ import annotations

import math
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import numpy as np

from . import safety
from .adapters.base import Camera, CommandResult, DepthCamera, Intrinsics, RobotAdapter
from .geometry import to_robot, to_world, wrap
from .protocol import FollowEnd, FollowLive, FollowSettings, FollowTarget, GuideSettings

TICK_S = 0.1  # how often the sensors are looked at
FRESH_S = 0.5  # a reading older than this is not used
# Lidar clusters: points split where neighbours are this far apart; a person (one leg, two legs, or a body) is a
# cluster no wider than CLUSTER_MAX_M; legs this close together are one person.
CLUSTER_GAP_M, CLUSTER_MAX_M, CLUSTER_MIN_PTS, LEGS_M = 0.12, 0.7, 2, 0.45
WALL_NEAR_M = 0.12  # a cluster this close to a map wall is the wall
LIDAR_RANGE_M = 6.0
# Telling where the person went: within this of where they should be by now, plus this much per m/s they move.
GATE_CAMERA_M, GATE_LIDAR_M, GATE_PER_MPS = 0.8, 0.45, 0.4
GATE_BEARING = math.radians(8)  # a camera sighting without a distance: this close in bearing
CAMERA_ON_LIDAR_M = 0.6  # a lidar cluster this close to a camera sighting is where that person really is
BEARING_MATCH = math.radians(6)  # the lidar cluster this close in bearing says how far a camera sighting is
ALPHA, BETA, MAX_SPEED = 0.6, 0.3, 2.0  # how far a measurement moves the estimate and its speed; a person's top speed
# Colours: hue x saturation of what the camera sees of them; the same person scores at least SAME (Bhattacharyya).
H_BINS, S_BINS, SAME, LOOK_LEARN = 18, 6, 0.55, 0.1
CAMERA_SEES_M = 1.5  # farther than this the front camera sees enough of a person to be expected to find them
# The depth camera: points between these heights (m) are a person's body; this many near where they should be.
TOF_Z, TOF_NEAR_M, TOF_MIN_PTS, TOF_MAX_M = (0.25, 2.0), 0.35, 12, 3.0
# Driving: turn rate per rad off, speed per m beyond the distance, turn on the spot first beyond TURN_FIRST,
# and within DEADBAND_M of the distance stand still.
K_W, K_V, TURN_FIRST, DEADBAND_M, STILL_MPS = 1.6, 0.8, math.radians(60), 0.08, 0.15
ACQUIRE_S, ACQUIRE_TICKS = 10.0, 2  # someone in front for this many ticks running; nobody for ACQUIRE_S: it gives up
# Their way: a point every TRAIL_STEP_M they walk; a straight drive to one is clear when nothing (lidar, map walls)
# is within CLEAR_M of it, up to the last NEAR_END_M (where they, or the corner, stand). Points within PASSED_M
# of the robot are behind it. Out of sight, it drives on to where they were last for up to CHASE_S.
TRAIL_STEP_M, CLEAR_M, NEAR_END_M, PASSED_M, TRAIL_MAX, CHASE_S = 0.15, 0.2, 0.35, 0.3, 200, 10.0
ROUTE_S = 0.5  # a way to them on the map, this often
LOST_WAIT_S = 1.0  # lost: stand still this long before searching
SEARCH_W = 0.5  # rad/s
FOUND_AGAIN_M = 1.5  # found again: at most this much farther than start_range_m
DOCK_S = 15.0  # leaving the dock: given up after this long
# Off the dock the robot stands so close to it that a turn on the spot would sweep over it, and the safety checks
# hold any turn up (on 2026-11-12 it stood there unable to turn to someone beside it): it first goes on straight, at
# CLEAR_V, until a turn either way is free, for CLEAR_S at most.
CLEAR_V, CLEAR_S = 0.1, 6.0
STALE_S = 3.0  # no lidar or odometry for this long: it stops
END_SHOWN_S = 15.0  # how long the page is told how the last one ended
SAY = {
    "start": {"en": "Please stand in front of me.", "zh-TW": "請站到我的前方。", "ja": "前に立ってください。"},
    "found": {"en": "OK, I'll follow you.", "zh-TW": "好的，我會跟著您。", "ja": "ついていきます。"},
    "lost": {"en": "I can't see you.", "zh-TW": "看不到您了。", "ja": "見失いました。"},
    "again": {"en": "There you are.", "zh-TW": "找到您了。", "ja": "見つけました。"},
    "nobody": {"en": "There is nobody in front of me.", "zh-TW": "前方沒有人。", "ja": "前に誰もいません。"},
    "end": {"en": "I'll stop following.", "zh-TW": "跟隨結束。", "ja": "追従を終わります。"},
}
ENDED = {"steer_taken_over": "taken_over", "steer_robot_error": "robot_error", "steer_busy": "busy", "steer_estop": "estop"}


def _log(msg: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} follow: {msg}", flush=True)


def _angle(a: np.ndarray) -> np.ndarray:
    return (a + math.pi) % math.tau - math.pi


# ---------- settings ----------

class FollowSettingsStore:
    """data/follow/settings.json; missing or unreadable means the defaults."""

    def __init__(self, data_dir: Path):
        self.path = data_dir / "follow" / "settings.json"
        self.lock = threading.Lock()

    def get(self) -> FollowSettings:
        try:
            return FollowSettings.model_validate_json(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return FollowSettings()

    def put(self, s: FollowSettings) -> FollowSettings:
        with self.lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(s.model_dump_json(indent=1), encoding="utf-8")
            tmp.replace(self.path)
        return s


# ---------- what the sensors see ----------

@dataclass
class Sighting:
    """A person a camera sees: their bearing (base_link, left positive, when seen), and where they stand on the
    floor (odometry frame) when it is known how far."""
    bearing: float
    xy: tuple[float, float] | None
    camera: str  # "camera" (the front one) or "back_camera"
    box: tuple[float, float, float, float] | None = None  # front camera pixels
    look: np.ndarray | None = None


def lidar_people(pts: np.ndarray, walls_base: np.ndarray) -> np.ndarray:
    """Where people could stand in a scan (base_link): clusters narrow enough for a leg, two legs or a body, not on
    the map's walls (`walls_base`: wall cells in base_link), two legs taken as one person. Returns (n, 2)."""
    if pts is None or len(pts) < CLUSTER_MIN_PTS:
        return np.empty((0, 2))
    pts = np.asarray(pts, dtype=float)
    r = np.hypot(pts[:, 0], pts[:, 1])
    pts = pts[(r > 0.25) & (r < LIDAR_RANGE_M)]
    if len(pts) < CLUSTER_MIN_PTS:
        return np.empty((0, 2))
    pts = pts[np.argsort(np.arctan2(pts[:, 1], pts[:, 0]))]
    cut = np.nonzero(np.hypot(*np.diff(pts, axis=0).T) > CLUSTER_GAP_M)[0] + 1
    groups = np.split(pts, cut)
    if len(groups) > 1 and np.hypot(*(pts[0] - pts[-1])) <= CLUSTER_GAP_M:  # one cluster across straight back
        groups = [np.vstack([groups[-1], groups[0]])] + groups[1:-1]
    centres = np.array([g.mean(axis=0) for g in groups
                        if len(g) >= CLUSTER_MIN_PTS and np.hypot(*(g.max(axis=0) - g.min(axis=0))) <= CLUSTER_MAX_M])
    if not len(centres):
        return np.empty((0, 2))
    if len(walls_base):
        d = np.min(np.hypot(centres[:, None, 0] - walls_base[None, :, 0], centres[:, None, 1] - walls_base[None, :, 1]),
                   axis=1)
        centres = centres[d > WALL_NEAR_M]
    out, used = [], np.zeros(len(centres), dtype=bool)
    for i in range(len(centres)):  # legs: each with the nearest other one within LEGS_M
        if used[i]:
            continue
        used[i] = True
        d = np.hypot(*(centres - centres[i]).T)
        d[used] = np.inf
        j = int(np.argmin(d))
        if d[j] <= LEGS_M:
            out.append((centres[i] + centres[j]) / 2)
            used[j] = True
        else:
            out.append(centres[i])
    return np.array(out)


def box_ray(box, intr: Intrinsics, cam: Camera, undistort=None) -> tuple[float, float | None]:
    """A person's box in a camera image: their bearing seen from the camera (base_link angles, left positive) and,
    when their feet are in the picture, how far along the floor from the camera they stand. A camera this low
    puts the feet near the horizon, so that distance is rough: the lidar's is better when there is one."""
    x, y, w, h = box
    fx, cx, fy, cy = intr.K[0], intr.K[2], intr.K[4], intr.K[5]
    u, v = x + w / 2, y + h
    xn, yn = ((u - cx) / fx, (v - cy) / fy) if undistort is None else undistort(u, v)
    th = cam.pitch  # tilted down
    fwd, left, up = math.cos(th) - yn * math.sin(th), -xn, -math.sin(th) - yn * math.cos(th)
    bearing = wrap(cam.yaw + math.atan2(left, fwd))
    if y + h >= intr.height - 2 or up > -math.sin(math.radians(1.0)):  # feet cut off, or at the horizon
        return bearing, None
    s = cam.z / -up
    return bearing, s * math.hypot(fwd, left)


def look_of(img, box) -> np.ndarray | None:
    """The colours of what a camera sees of a person (BGR image, box in its pixels): a normalised hue x saturation
    histogram of the middle of the box, or None."""
    try:
        import cv2
    except ImportError:
        return None
    x, y, w, h = box
    x0, x1 = int(max(0, x + 0.25 * w)), int(min(img.shape[1], x + 0.75 * w))
    y0, y1 = int(max(0, y + 0.15 * h)), int(min(img.shape[0], y + 0.85 * h))
    if x1 - x0 < 4 or y1 - y0 < 4:
        return None
    hsv = cv2.cvtColor(img[y0:y1, x0:x1], cv2.COLOR_BGR2HSV)
    ok = hsv[..., 2] > 25  # too dark to say what colour it is
    if ok.sum() < 16:
        return None
    hist, _, _ = np.histogram2d(hsv[..., 0][ok], hsv[..., 1][ok], bins=(H_BINS, S_BINS), range=((0, 180), (0, 256)))
    return hist / hist.sum()


def same(a: np.ndarray | None, b: np.ndarray | None) -> float | None:
    """How alike two looks are (Bhattacharyya coefficient, 1 = the same), or None when either is unknown."""
    if a is None or b is None:
        return None
    return float(np.sum(np.sqrt(a * b)))


def depth_points(frame: dict, cam: DepthCamera) -> np.ndarray:
    """A depth frame ({"w", "h", "data": 16-bit mm}) as the points (base_link, x y) of what stands between TOF_Z."""
    w, h = frame["w"], frame["h"]
    d = np.frombuffer(frame["data"], dtype=np.uint16).reshape(h, w).astype(np.float32) / 1000.0
    key = (id(cam), w, h)
    if key not in _RAYS:
        _RAYS[key] = _rays(cam.intrinsics, w, h)
    ok = (d > 0.05) & (d < TOF_MAX_M)
    p = _RAYS[key][ok] * d[ok][:, None]  # camera frame: each pixel's range along its own direction
    base = p @ cam.R.T + cam.t
    keep = (base[:, 2] > TOF_Z[0]) & (base[:, 2] < TOF_Z[1])
    return base[keep, :2]


# Per depth camera and frame size: each pixel's undistorted direction, of length 1. A depth frame's value is the
# range along that direction, not the distance along the optical axis: on a Kachaka Pro, read as ranges 97% of the
# points 10-45 cm up fell on what its lidar has standing, read along the axis 60% (2026-11-20, a capture run).
_RAYS: dict = {}


def _rays(intr: Intrinsics, w: int, h: int) -> np.ndarray:
    fx, cx, fy, cy = intr.K[0], intr.K[2], intr.K[4], intr.K[5]
    u, v = np.meshgrid(np.arange(w) + 0.5, np.arange(h) + 0.5)
    try:
        import cv2
        k = np.array([[fx, 0, cx], [0, fy, cy], [0, 0, 1]], dtype=np.float64)
        n = cv2.undistortPoints(np.stack([u, v], -1).reshape(-1, 1, 2).astype(np.float64), k,
                                np.array(intr.D, dtype=np.float64)).reshape(h, w, 2)
    except ImportError:
        n = np.stack([(u - cx) / fx, (v - cy) / fy], -1)
    rays = np.concatenate([n, np.ones((h, w, 1))], -1)
    return (rays / np.linalg.norm(rays, axis=2, keepdims=True)).astype(np.float32)


# ---------- the person ----------

@dataclass
class Track:
    """The person, in the odometry frame."""
    x: float
    y: float
    t: float  # when the estimate is for
    vx: float = 0.0
    vy: float = 0.0
    look: np.ndarray | None = None
    seen: dict = field(default_factory=dict)  # source -> last time
    box: tuple[float, float, float, float] | None = None
    box_t: float = 0.0

    def at(self, now: float) -> tuple[float, float]:
        dt = min(max(0.0, now - self.t), 0.5)
        return self.x + self.vx * dt, self.y + self.vy * dt

    def last_seen(self) -> float:
        return max(self.seen.values()) if self.seen else self.t

    def update(self, now: float, z: tuple[float, float], sources: list[str]) -> None:
        px, py = self.at(now)
        dt = max(now - self.last_seen(), TICK_S)
        rx, ry = z[0] - px, z[1] - py
        self.x, self.y = px + ALPHA * rx, py + ALPHA * ry
        vx, vy = self.vx + BETA * rx / dt, self.vy + BETA * ry / dt
        k = min(1.0, MAX_SPEED / max(math.hypot(vx, vy), 1e-9))
        self.vx, self.vy, self.t = vx * k, vy * k, now
        for s in sources:
            self.seen[s] = now

    def coast(self, now: float) -> None:
        """Nothing seen: carry on as it was heading, slowing down."""
        self.x, self.y = self.at(now)
        k = 0.7 if now - self.last_seen() > 0.5 else 1.0
        self.vx, self.vy, self.t = self.vx * k, self.vy * k, now


def choose_start(sightings: list[Sighting], odom, s: FollowSettings | GuideSettings) -> Sighting | None:
    """Who to follow: the nearest person in front, within start_range_m and start_cone_deg of straight ahead."""
    best, best_d = None, math.inf
    for c in sightings:
        if c.camera != "camera" or c.xy is None or abs(c.bearing) > math.radians(s.start_cone_deg):
            continue
        d = float(math.hypot(*to_robot(np.array([c.xy]), *odom)[0]))
        if d <= s.start_range_m and d < best_d:
            best, best_d = c, d
    return best


def associate(track: Track, now: float, odom, sightings: list[Sighting], lidar: np.ndarray, tof: np.ndarray,
              s: FollowSettings | GuideSettings) -> tuple[tuple[float, float] | None, list[str], Sighting | None]:
    """Where the person is now, as the sensors see them: (position or None, which sensors, the camera's sighting)."""
    px, py = track.at(now)
    rel = to_robot(np.array([[px, py]]), *odom)[0]
    bearing = math.atan2(rel[1], rel[0])
    speed = math.hypot(track.vx, track.vy)
    near = []
    for c in sightings:
        if c.xy is not None:
            ok = math.hypot(c.xy[0] - px, c.xy[1] - py) <= GATE_CAMERA_M + GATE_PER_MPS * speed
        else:
            ok = abs(wrap(c.bearing - bearing)) <= GATE_BEARING
        if ok:
            near.append(c)
    cam = None
    if len(near) == 1:
        cam = near[0]
    elif near:  # someone else close by: the one that looks like them, if any does
        scored = [(same(track.look, c.look), c) for c in near]
        known = [(sim, c) for sim, c in scored if sim is not None]
        if known:
            sim, c = max(known, key=lambda o: o[0])
            cam = c if sim >= SAME or not s.same_person else None
        else:
            cam = min(near, key=lambda c: math.hypot(c.xy[0] - px, c.xy[1] - py) if c.xy else 9.0)
    sources = [cam.camera] if cam else []
    aim = cam.xy if cam is not None and cam.xy is not None else (px, py)
    z = cam.xy if cam is not None else None
    if len(lidar):
        d = np.hypot(lidar[:, 0] - aim[0], lidar[:, 1] - aim[1])
        i = int(np.argmin(d))
        if d[i] <= (CAMERA_ON_LIDAR_M if z is not None else GATE_LIDAR_M + GATE_PER_MPS * speed):
            z = (float(lidar[i, 0]), float(lidar[i, 1]))
            sources.append("lidar")
    if len(tof):
        body = tof[np.hypot(tof[:, 0] - px, tof[:, 1] - py) < TOF_NEAR_M]
        if len(body) >= TOF_MIN_PTS:
            sources.append("tof")
            if z is None:
                z = (float(np.median(body[:, 0])), float(np.median(body[:, 1])))
    return z, sources, cam


def clear(a: tuple[float, float], b: tuple[float, float], blockers: np.ndarray) -> bool:
    """Whether the robot can drive straight from a to b: nothing within CLEAR_M of the way, short of its end."""
    if not len(blockers):
        return True
    ab = np.array(b) - np.array(a)
    n2 = float(ab @ ab)
    if n2 < 1e-9:
        return True
    rel = blockers - np.array(a)
    u = np.clip(rel @ ab / n2, 0.0, 1.0)
    off = np.hypot(*(rel - np.outer(u, ab)).T)
    short = (1.0 - u) * math.sqrt(n2) > NEAR_END_M
    return not np.any(short & (off < CLEAR_M))


def plan_way(robot: tuple[float, float], person: tuple[float, float], trail: list, blockers: np.ndarray
             ) -> tuple[tuple[float, float], float, list]:
    """Where to head for along the way they went: (the aim, how far to them that way, the trail left ahead)."""
    trail = list(trail)
    while trail and (math.dist(robot, trail[0]) < PASSED_M
                     or len(trail) > 1 and math.dist(robot, trail[1]) < math.dist(trail[0], trail[1])):
        trail.pop(0)  # behind the robot
    way = trail + [person]
    for k in range(len(way) - 1, -1, -1):
        if k == 0 or clear(robot, way[k], blockers):
            rest = sum(math.dist(way[i], way[i + 1]) for i in range(k, len(way) - 1))
            return way[k], math.dist(robot, way[k]) + rest, trail
    return person, math.dist(robot, person), trail


def clear_of_dock(robot: RobotAdapter, teleop, stopped: Callable[[], bool] = lambda: False) -> None:
    """Just off the dock: straight on, slowly and with the safety checks, until a turn on the spot misses the dock."""
    def free() -> bool:
        pts = teleop.dock_pts
        return not len(pts) or all(safety.limit(0.0, w, pts, robot.body, None)[2] > 0 for w in (0.5, -0.5))
    if free() or not teleop.start_steer(lambda now, odom: (CLEAR_V, 0.0)):
        return
    t0 = time.time()
    try:
        while time.time() - t0 < CLEAR_S and not free() and not stopped() and teleop.steer_status()[0]:
            time.sleep(TICK_S)
    finally:
        teleop.stop_steer()


def drive(aim: tuple[float, float], way_m: float, straight_m: float, away: float, s: FollowSettings, max_v: float,
          max_w: float) -> tuple[float, float, bool]:
    """How fast to go and turn: toward `aim` (base_link), with the person `way_m` away along their way and
    `straight_m` in a straight line, moving away from the robot at `away` m/s. (v, w, close enough to stand)."""
    b = math.atan2(aim[1], aim[0])
    top_w = min(s.max_turn, max_w)
    w = max(-top_w, min(top_w, K_W * b))
    gap = way_m - s.distance_m
    if straight_m - s.distance_m <= DEADBAND_M or gap <= DEADBAND_M:
        return 0.0, (w if abs(b) > math.radians(8) else 0.0), True
    if abs(b) > TURN_FIRST:
        return 0.0, w, False
    v = min(s.max_speed, max_v, K_V * gap + max(0.0, away)) * math.cos(b)
    return max(0.0, v), w, False


# ---------- what the sensors see of people ----------

class Senses:
    """People as every sensor sees them, for following and guiding: the cameras' sightings, the lidar's clusters and
    the depth camera's points, in the odometry frame. `people`: the cockpit's person detector (one of its own) or
    None; `walls`: the map's wall cells (map frame). Streams read only while someone watches are kept coming with
    `watch`."""

    def __init__(self, robot: RobotAdapter, people, walls: Callable[[], np.ndarray]):
        self.robot, self.people, self.walls = robot, people, walls
        self.depth: DepthCamera | None = None
        self.depth_tried = 0.0
        self.intrinsics: dict[str, Intrinsics | None] = {}  # per camera, read once a run
        self.watching: list[str] = []

    def reset(self) -> None:
        """A new run: the cameras' intrinsics are read again."""
        self.intrinsics = {}

    def look(self, now: float, tof: bool, colours: bool, back: bool):
        """(odometry pose, camera sightings, lidar people, depth camera points, what stands in the way), the last
        four in the odometry frame, or None when the lidar or odometry is stale. `tof`: with the depth camera;
        `colours`: the colours people wear are worked out (to tell them apart); `back`: the back camera looks too."""
        odom_t, odom = self.robot.get("odom")
        scan_t, pts = self.robot.get("scan")
        if odom is None or now - odom_t > FRESH_S or (self.robot.lidar is not None and (pts is None or now - scan_t > FRESH_S)):
            return None
        o = tuple(odom["pose"])
        _, pose = self.robot.get("pose")
        walls = self.walls()
        walls_base = np.empty((0, 2))
        if pose is not None and len(walls):
            near = walls[np.hypot(walls[:, 0] - pose[0], walls[:, 1] - pose[1]) < LIDAR_RANGE_M]
            walls_base = to_robot(near, *pose) if len(near) else walls_base
        people_base = lidar_people(pts, walls_base)
        lidar = to_world(people_base, *o) if len(people_base) else np.empty((0, 2))
        sightings = self._sightings(now, o, people_base, colours, back)
        depth = np.empty((0, 2))
        if tof and "depth_camera" in self.robot.features:
            if self.depth is None and now - self.depth_tried > 2.0:
                self.depth_tried, self.depth = now, self._depth_camera()
            tof_t, frame = self.robot.get("tof")
            if self.depth is not None and frame is not None and now - tof_t < FRESH_S:
                body = depth_points(frame, self.depth)
                depth = to_world(body, *o) if len(body) else depth
        blockers = to_world(np.vstack([np.asarray(pts, dtype=float).reshape(-1, 2), walls_base]), *o) \
            if pts is not None else to_world(walls_base, *o)
        return o, sightings, lidar, depth, blockers

    def _sightings(self, now: float, odom, people_base: np.ndarray, colours: bool, back: bool) -> list[Sighting]:
        out: list[Sighting] = []
        lidar_b = np.arctan2(people_base[:, 1], people_base[:, 0]) if len(people_base) else np.empty(0)
        for cam in self.robot.cameras:
            if cam.role == "back" and not back:
                continue
            intr = self.intrinsics_of(cam.id)
            if intr is None:
                continue
            found, img = self._boxes(now, cam, colours)
            for box, dist in found:
                bearing, feet = box_ray(box, intr, cam, _undistorter(intr))
                xy = None
                if len(lidar_b):  # how far: the lidar's person in that direction
                    k = int(np.argmin(np.abs(_angle(lidar_b - bearing))))
                    if abs(wrap(float(lidar_b[k]) - bearing)) < BEARING_MATCH:
                        xy = (float(people_base[k, 0]), float(people_base[k, 1]))
                rng = dist if dist else feet
                if xy is None and rng is not None:
                    xy = (cam.x + rng * math.cos(bearing), cam.y + rng * math.sin(bearing))
                if xy is not None:
                    wx, wy = to_world(np.array([xy]), *odom)[0]
                    xy = (float(wx), float(wy))
                look = look_of(img, box) if img is not None else None
                out.append(Sighting(bearing=bearing, xy=xy, camera="camera" if cam.role == "front" else "back_camera",
                                    box=box if cam.role == "front" else None, look=look))
        return out

    def _boxes(self, now: float, cam: Camera, colours: bool):
        """People in a camera's latest frame: [(box in its pixels, distance in m or 0)], and the frame (BGR) when
        colours tell people apart."""
        jpg_t, jpg = self.robot.get(cam.id)
        img = _decode(jpg) if jpg is not None and colours and now - jpg_t < FRESH_S else None
        if cam.role == "front" and "object_detection" in self.robot.features:
            det_t, det = self.robot.get("detection")
            if det is None or now - det_t > FRESH_S:
                return [], img
            return [((d["x"], d["y"], d["w"], d["h"]), d["dist"]) for d in det
                    if d["label"] == "person" and d["camera"] == cam.id], img
        if self.people is None or jpg is None or now - jpg_t > FRESH_S:
            return [], img
        return [(tuple(b), 0.0) for b in self.people(jpg)], img

    def intrinsics_of(self, cam_id: str) -> Intrinsics | None:
        if cam_id not in self.intrinsics:
            try:
                self.intrinsics[cam_id] = self.robot.camera_info(cam_id)
            except Exception:  # noqa: BLE001  asked again next time
                return None
        return self.intrinsics[cam_id]

    def _depth_camera(self) -> DepthCamera | None:
        info = getattr(self.robot, "depth_camera", None)
        try:
            return info() if info is not None else None
        except Exception:  # noqa: BLE001  not ready yet (a Kachaka's is off on the dock): tried again later
            return None

    def watch(self, what: str, on: bool) -> None:
        """Keep a stream coming that is read only while someone watches: "tof", or "back" (the back camera)."""
        name = what
        if what == "back":
            back = next((c for c in self.robot.cameras if c.role == "back" and c.on_demand), None)
            if back is None:
                return
            name = back.id
        if (name in self.watching) == on:
            return
        if on:
            self.watching.append(name)
        else:
            self.watching.remove(name)
        self.robot.store.watch(name, +1 if on else -1)

    def unwatch(self) -> None:
        """Every stream it kept coming is left to whoever else watches."""
        for name in list(self.watching):
            self.watching.remove(name)
            self.robot.store.watch(name, -1)


# ---------- the runner ----------

class FollowMe:
    """Follows a person for the server. `people`: the cockpit's person detector (people.py) or None; `walls`: the
    map's wall cells (map frame); `battery_floor`: below this it stops and leaves it to the way home."""

    def __init__(self, robot: RobotAdapter, teleop, store: FollowSettingsStore, people=None,
                 walls: Callable[[], np.ndarray] = lambda: np.empty((0, 2)), battery_floor: int = 15,
                 route: Callable[[tuple[float, float], tuple[float, float]], list | None] | None = None):
        """`route(start, goal)`: a way on the map (map frame points) round walls and zones, or None."""
        self.robot, self.teleop, self.store = robot, teleop, store
        self.route = route
        self.way: list[tuple[float, float]] = []  # the route to them, odometry frame
        self.way_t = 0.0
        self.walls, self.battery_floor = walls, battery_floor
        self.senses = Senses(robot, people.twin() if people is not None and hasattr(people, "twin") else people, walls)
        self.lock = threading.Lock()
        self.live: FollowLive | None = None
        self.end: FollowEnd | None = None
        self.track: Track | None = None
        self.last_look: np.ndarray | None = None  # theirs, for finding them again
        self.last_bearing = 0.0
        self.settings = FollowSettings()
        self.lang = "en"
        self.stop_reason: str | None = None
        self.mode = "hold"  # what the drive loop is told: "hold", "follow", "search"
        self.trail: list[tuple[float, float]] = []  # the way they went (odometry frame), oldest first
        self.seen_at: tuple[float, float] | None = None  # where they were last seen
        self.aim: tuple[float, float] | None = None  # where the robot heads for (odometry frame)
        self.aim_rest = 0.0  # how much farther they are from there, along their way
        self.search_dir = 1.0
        self.still = False

    @property
    def available(self) -> bool:
        """Following needs the lidar and a front camera with a person detector (the robot's or the cockpit's)."""
        front = next((c for c in self.robot.cameras if c.role == "front"), None)
        return (self.robot.lidar is not None and front is not None
                and ("object_detection" in self.robot.features or self.senses.people is not None))

    # ---------- called by the server ----------
    def start(self, lang: str, depart: Callable[[], CommandResult]) -> CommandResult:
        if not self.available:
            return CommandResult(ok=False, detail="follow_unavailable")
        _, status = self.robot.get("status")
        on_dock = bool(status) and status["power"] in ("charging", "full")
        with self.lock:
            if self.live is not None:
                return CommandResult(ok=False, detail="follow_running")
            self.settings, self.lang, self.stop_reason = self.store.get(), lang, None
            self.track, self.last_look, self.mode, self.still = None, None, "hold", False
            self.senses.reset()
            self.live = FollowLive(phase="leaving_dock" if on_dock else "looking", since=time.time(), target=None)
        if on_dock:
            r = depart()
            if not r.ok:
                with self.lock:
                    self.live = None
                return r
        self.senses.watch("tof", self.settings.tof and "depth_camera" in self.robot.features)
        threading.Thread(target=self._run, args=(on_dock,), daemon=True, name="follow").start()
        _log("started" + (", leaving the dock" if on_dock else ""))
        return CommandResult(ok=True)

    def stop(self, reason: str = "stopped") -> None:
        with self.lock:
            if self.live is not None and self.stop_reason is None:
                self.stop_reason = reason
        self.teleop.stop_steer()

    def state(self) -> tuple[FollowLive | None, FollowEnd | None]:
        with self.lock:
            live, end = self.live, self.end
        if live is not None and live.phase not in ("leaving_dock",):
            live = live.model_copy(update={"note": self.teleop.note})
        return live, (end if end is not None and time.time() - end.at < END_SHOWN_S else None)

    # ---------- the loop ----------
    def _run(self, on_dock: bool) -> None:
        reason = "stopped"
        try:
            if on_dock:
                if not self._leave_dock():
                    reason = "dock"
                    return
                clear_of_dock(self.robot, self.teleop, lambda: self.stop_reason is not None)
            self._phase("looking", time.time())
            self._say("start")
            reason = self._follow()
        except Exception as e:  # noqa: BLE001  a bug must not leave the robot driving
            _log(f"failed: {type(e).__name__}: {e}")
            reason = "no_sensors"
        finally:
            self.teleop.stop_steer()
            self.senses.unwatch()
            with self.lock:
                reason = self.stop_reason or reason
                self.live, self.track, self.mode = None, None, "hold"
                self.end = FollowEnd(reason=reason, at=time.time())
            if reason in ("stopped", "lost", "nobody"):
                self._say("nobody" if reason == "nobody" else "end")
            _log(f"ended: {reason}")

    def _leave_dock(self) -> bool:
        deadline = time.time() + DOCK_S
        while time.time() < deadline and self.stop_reason is None:
            _, status = self.robot.get("status")
            if status and status["power"] not in ("charging", "full") and not status["command"]:
                time.sleep(0.5)  # settled off it
                return True
            time.sleep(TICK_S)
        return False

    def _follow(self) -> str:
        s = self.settings
        if not self.teleop.start_steer(self._steer):
            return "busy"
        started, stale_since, streak = time.time(), None, []
        lost_at, heading, turned = 0.0, None, 0.0
        while self.stop_reason is None:
            t0 = time.time()
            active, result = self.teleop.steer_status()
            if not active:
                return ENDED.get(result or "", "stopped")
            if self.teleop.estop is not None:
                return "estop"
            _, status = self.robot.get("status")
            if status and status["battery"] is not None and status["battery"] < self.battery_floor:
                return "battery_low"
            searching = self.live is not None and self.live.phase == "searching"
            seen = self.senses.look(t0, tof=s.tof, colours=s.same_person, back=searching and s.back_camera)
            if seen is None:
                stale_since = stale_since or t0
                if t0 - stale_since > STALE_S:
                    return "no_sensors"
                self._pause(t0)
                continue
            stale_since = None
            odom, sightings, lidar, tof, blockers = seen
            phase = self.live.phase if self.live else "looking"
            if self.track is None:  # looking for who to follow, or for them again
                pick = self._pick(sightings, odom, again=phase != "looking")
                if pick is not None and phase == "looking":  # the same someone, two looks running
                    streak = [p for p in streak if math.dist(p.xy, pick.xy) < 0.5] + [pick]
                    pick = pick if len(streak) >= ACQUIRE_TICKS else None
                if pick is not None:
                    self._begin(t0, pick, lidar, again=phase != "looking")
                elif phase == "looking" and t0 - started > ACQUIRE_S:
                    return "nobody"
                elif phase == "lost" and t0 - lost_at > LOST_WAIT_S:
                    if not s.search:
                        return "lost"
                    heading, turned = odom[2], 0.0
                    self.search_dir = 1.0 if self.last_bearing >= 0 else -1.0
                    self.mode = "search"
                    self.senses.watch("back", s.back_camera)
                    self._phase("searching", t0)
                elif phase == "searching":
                    turned += abs(wrap(odom[2] - heading))
                    heading = odom[2]
                    if turned >= math.tau:
                        return "lost"
                self._pause(t0)
                continue
            z, sources, cam = associate(self.track, t0, odom, sightings, lidar, tof, s)
            with self.lock:
                if z is not None:
                    self.track.update(t0, z, sources)
                    self.seen_at = (self.track.x, self.track.y)
                    if not self.trail or math.dist(self.trail[-1], self.seen_at) >= TRAIL_STEP_M:
                        self.trail = (self.trail + [self.seen_at])[-TRAIL_MAX:]
                    if cam is not None:
                        self._learn(cam, alone=len([c for c in sightings if c.camera == cam.camera]) == 1)
                else:
                    self.track.coast(t0)
            self._plan(t0, odom, blockers)
            if self._lost(t0, odom):
                _log("lost them")
                self._say("lost")
                with self.lock:
                    self.track = None
                self.mode, lost_at = "hold", t0
                self._phase("lost", t0)
            else:
                self._publish(t0, odom)
            self._pause(t0)
        return self.stop_reason or "stopped"

    @staticmethod
    def _pause(t0: float) -> None:
        time.sleep(max(0.0, TICK_S - (time.time() - t0)))

    # ---------- deciding ----------
    def _pick(self, sightings: list[Sighting], odom, again: bool) -> Sighting | None:
        if not again:
            return choose_start(sightings, odom, self.settings)
        best, best_d = None, math.inf
        for c in sightings:  # them again: the same look; without colours to go by, the nearest person
            if c.xy is None:
                continue
            sim = same(self.last_look, c.look)
            if self.settings.same_person and self.last_look is not None and (sim is None or sim < SAME):
                continue
            d = float(math.hypot(*to_robot(np.array([c.xy]), *odom)[0]))
            if d < best_d and d < self.settings.start_range_m + FOUND_AGAIN_M:
                best, best_d = c, d
        return best

    def _begin(self, now: float, pick: Sighting, lidar: np.ndarray, again: bool) -> None:
        x, y = pick.xy
        if len(lidar):
            d = np.hypot(lidar[:, 0] - x, lidar[:, 1] - y)
            i = int(np.argmin(d))
            if d[i] < CAMERA_ON_LIDAR_M:
                x, y = float(lidar[i, 0]), float(lidar[i, 1])
        with self.lock:
            look = pick.look if pick.look is not None else self.last_look
            self.track = Track(x=x, y=y, t=now, look=look, seen={pick.camera: now})
            self.trail, self.seen_at, self.aim = [(x, y)], (x, y), None
            if pick.box is not None:
                self.track.box, self.track.box_t = pick.box, now
        self.mode = "follow"
        self.senses.watch("back", False)
        self._say("again" if again else "found")
        _log(("found them again" if again else "following someone") + f" at ({x:.2f}, {y:.2f}) in odometry")
        self._phase("following", now)

    def _learn(self, cam: Sighting, alone: bool) -> None:
        t = self.track
        if cam.box is not None:
            t.box, t.box_t = cam.box, t.t
        if cam.look is not None and alone:  # only when nobody else is in view to be mistaken for them
            t.look = cam.look if t.look is None else (1 - LOOK_LEARN) * t.look + LOOK_LEARN * cam.look

    def _plan(self, now: float, odom, blockers: np.ndarray) -> None:
        """The way to go: after them along where they walked, or, out of sight, to where they were last."""
        t = self.track
        person = t.at(now) if now - t.last_seen() < FRESH_S else self.seen_at
        body = np.hypot(blockers[:, 0] - person[0], blockers[:, 1] - person[1]) > NEAR_END_M if len(blockers) else None
        here = (odom[0], odom[1])
        if self.route is not None and now - self.way_t >= ROUTE_S:
            self.way_t, self.way = now, self._route(here, person, odom)
        aim, way_m, trail = plan_way(here, person, self.way or self.trail,
                                     blockers[body] if body is not None else blockers)
        if self.way:
            trail = self.trail  # the route is planned again each time; their own trail is kept for when there is none
        with self.lock:
            self.aim, self.aim_rest, self.trail = aim, max(0.0, way_m - math.dist(here, aim)), trail

    def _route(self, here, person, odom) -> list[tuple[float, float]]:
        """The planner's way from the robot to them, in the odometry frame, without its ends; [] without one."""
        _, pose = self.robot.get("pose")
        if pose is None:
            return []

        def on_map(p):
            return tuple(float(v) for v in to_world(to_robot(np.array([p]), *odom), *pose)[0])
        try:
            pts = self.route(on_map(here), on_map(person))
        except Exception:  # noqa: BLE001  no way this time
            return []
        if not pts or len(pts) < 2:
            return []
        odo = to_world(to_robot(np.asarray(pts, dtype=float), *pose), *odom)
        return [(float(x), float(y)) for x, y in odo[1:-1]]

    def _lost(self, now: float, odom) -> bool:
        t, s = self.track, self.settings
        unseen = now - t.last_seen()
        there = self.seen_at is None or math.dist((odom[0], odom[1]), self.seen_at) < s.distance_m + 0.3
        if unseen > (s.lost_after_s if there else s.lost_after_s + CHASE_S):
            return True
        rel = to_robot(np.array([t.at(now)]), *odom)[0]
        front = next((c for c in self.robot.cameras if c.role == "front"), None)
        intr = self.senses.intrinsics_of(front.id) if front else None
        half = math.atan(intr.width / (2 * intr.K[0])) if intr else math.radians(45)
        d = float(math.hypot(*rel))
        in_view = abs(math.atan2(rel[1], rel[0])) < half - math.radians(5) and CAMERA_SEES_M < d < 4.0
        camera_t = max(t.seen.get("camera", 0.0), t.seen.get("back_camera", 0.0), t.seen.get("tof", 0.0))
        return in_view and now - camera_t > s.lidar_only_s

    def _phase(self, phase: str, now: float) -> None:
        with self.lock:
            if self.live is not None and self.live.phase != phase:
                keep = self.live.target if phase in ("lost", "searching") else None
                self.live = FollowLive(phase=phase, since=now, target=keep)

    def _publish(self, now: float, odom) -> None:
        _, pose = self.robot.get("pose")
        with self.lock:
            t = self.track
            if t is None or self.live is None:
                return
            self.last_look = t.look
            rel = to_robot(np.array([t.at(now)]), *odom)[0]
            mx, my = to_world(np.array([rel]), *pose)[0] if pose is not None else t.at(now)
            self.last_bearing = float(math.atan2(rel[1], rel[0]))
            target = FollowTarget(x=round(float(mx), 2), y=round(float(my), 2),
                                  distance=round(float(math.hypot(*rel)), 2), bearing=round(self.last_bearing, 3),
                                  speed=round(math.hypot(t.vx, t.vy), 2),
                                  seen_by=sorted(k for k, v in t.seen.items() if now - v < FRESH_S))
            phase = "waiting" if self.still else "following"
            since = self.live.since if phase == self.live.phase else now
            self.live = FollowLive(phase=phase, since=since, target=target,
                                   box=t.box if now - t.box_t < FRESH_S else None)

    # ---------- driving (called by the drive loop, twenty times a second) ----------
    def _steer(self, now: float, odom: dict) -> tuple[float, float] | None:
        if self.mode == "search":
            return 0.0, self.search_dir * min(SEARCH_W, self.settings.max_turn)
        with self.lock:
            t = self.track
            if self.mode != "follow" or t is None:
                return None
            seen = now - t.last_seen() < FRESH_S
            p = t.at(now) if seen or self.seen_at is None else self.seen_at  # out of sight: where they were
            vx, vy = (t.vx, t.vy) if seen else (0.0, 0.0)
            aim, rest = self.aim or p, self.aim_rest
        rel = to_robot(np.array([p, aim]), *odom["pose"])
        straight = float(math.hypot(*rel[0]))
        yaw = odom["pose"][2]
        mvx, mvy = vx * math.cos(yaw) + vy * math.sin(yaw), -vx * math.sin(yaw) + vy * math.cos(yaw)  # base_link
        away = (mvx * rel[0, 0] + mvy * rel[0, 1]) / straight if straight > 1e-6 else 0.0
        v, w, close = drive((float(rel[1, 0]), float(rel[1, 1])), float(math.hypot(*rel[1])) + rest,
                            straight if seen else math.inf, away, self.settings, self.robot.max_linear,
                            self.robot.max_angular)
        self.still = close and math.hypot(vx, vy) < STILL_MPS
        return v, w

    # ---------- the rest ----------
    def _say(self, what: str) -> None:
        if not self.settings.speak or "speech" not in self.robot.features:
            return
        text = SAY[what].get(self.lang, SAY[what]["en"])
        threading.Thread(target=_quiet, args=(self.robot.speak, text), daemon=True, name="follow-say").start()


def _quiet(fn, *a) -> None:
    try:
        fn(*a)
    except Exception:  # noqa: BLE001  saying it is a courtesy
        pass


def _decode(jpg: bytes):
    try:
        import cv2
    except ImportError:
        return None
    return cv2.imdecode(np.frombuffer(jpg, np.uint8), cv2.IMREAD_COLOR)


_UNDISTORT: dict = {}


def _undistorter(intr: Intrinsics):
    """Pixel to normalised image coordinates, undistorted (None: no distortion, or no OpenCV)."""
    key = (intr.width, intr.height, tuple(intr.K), tuple(intr.D))
    if key not in _UNDISTORT:
        fn = None
        if any(intr.D):
            try:
                import cv2
                k = np.array(intr.K, dtype=np.float64).reshape(3, 3)
                d = np.array(intr.D, dtype=np.float64)

                def fn(u, v, k=k, d=d):
                    n = cv2.undistortPoints(np.array([[[u, v]]], dtype=np.float64), k, d).reshape(2)
                    return float(n[0]), float(n[1])
            except ImportError:
                fn = None
        _UNDISTORT[key] = fn
    return _UNDISTORT[key]
