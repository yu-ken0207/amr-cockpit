"""ROS 2 robots that navigate with Nav2: drive one from the cockpit.

The adapter is a plain ROS 2 node. It uses rclpy from your ROS install: source its setup script before starting
the cockpit, and `pip install 'amr-cockpit[ros2]'` for what rclpy needs that a virtualenv lacks. It reads

- a lidar scan (sensor_msgs/LaserScan, `scan`), put into the robot's frame with tf;
- odometry (nav_msgs/Odometry, `odom`) for speed and turn rate;
- tf from `map_frame` to `base_frame` for where the robot is on the map;
- the map (nav_msgs/OccupancyGrid, `map`, as Nav2's map server publishes it);
- cameras: sensor_msgs/Image or CompressedImage with their CameraInfo, mounted where tf says;

and drives with geometry_msgs/Twist on `cmd_vel` and Nav2's NavigateToPose action (`navigate`). Saved places come
from the config file; one with the id "home" is where the Home command and the end of a patrol go. Docking, lights
and shelves are not there.

    [robot.ros2]
    odom = "/chassis/odom"
    use_sim_time = true                       # Isaac Sim and other simulators
    body = [-0.607, 0.14, -0.25, 0.25]        # x0, x1, y0, y1 of the body in base_link (m)
    cameras = [{ id = "front", role = "front", image = "/front_stereo_camera/left/image_raw",
                 info = "/front_stereo_camera/left/camera_info" }]
    places = [{ id = "lobby", name = "Lobby", x = 1.0, y = 2.0, theta = 0.0 }]
"""
from __future__ import annotations

import hashlib
import io
import json
import math
import threading
import time

import numpy as np
from PIL import Image as PILImage

from ..safety import Body, LidarSpec
from .base import Camera, CommandResult, Intrinsics, MapData, Place, RobotAdapter

PALETTE = np.array([[253, 253, 253], [191, 170, 155], [244, 232, 219]], dtype=np.uint8)  # free, occupied, unknown
OCCUPIED = 65  # map_server's occupied threshold, in percent
MAX_WIDTH = 960  # camera frames are sent at most this wide
TF_WAIT_S = 10.0  # how long to wait at start for where the cameras sit
SWEEP_KEEP_S = 0.4  # a beam's last hit counts this long: lidars that send part of a turn at a time
HOME = "home"  # the saved place Home goes to, as the cockpit calls the dock


# ---------- conversions (no ROS needed: tested on their own) ----------

def yaw_of(x: float, y: float, z: float, w: float) -> float:
    """Heading of a quaternion (rotation about z)."""
    return math.atan2(2.0 * (w * z + x * y), 1.0 - 2.0 * (y * y + z * z))


def rotation(x: float, y: float, z: float, w: float) -> np.ndarray:
    """3 x 3 rotation matrix of a quaternion."""
    return np.array([
        [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
        [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
        [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
    ])


def mount(t: tuple[float, float, float], r: np.ndarray, optical: bool = True) -> tuple[float, ...]:
    """Where a camera sits (x, y, z, yaw, pitch, roll as Camera has them) from its frame in base_link: translation
    and rotation. An optical frame (the ROS convention for images) looks along its z, right is x, down is y."""
    if optical:
        fwd, left, up = r[:, 2], -r[:, 0], -r[:, 1]
    else:
        fwd, left, up = r[:, 0], r[:, 1], r[:, 2]
    yaw = math.atan2(fwd[1], fwd[0])
    pitch = math.asin(max(-1.0, min(1.0, -fwd[2])))  # positive looks down
    roll = math.atan2(left[2], up[2])
    return float(t[0]), float(t[1]), float(t[2]), yaw, pitch, roll


class Sweep:
    """The newest hit of every beam over the last `keep` seconds, so a lidar whose messages each hold part of a
    turn (Isaac Sim's, flattened to a scan: a third of a second per turn, some messages empty) still gives all
    round. Hits are kept in the odometry frame, so the robot moving in between does not smear them."""

    def __init__(self, keep: float = SWEEP_KEEP_S):
        self.keep = keep
        self.pts: np.ndarray | None = None  # beam -> hit (odometry frame)
        self.t: np.ndarray | None = None  # beam -> when

    def add(self, now: float, ranges, angle_min: float, angle_inc: float, range_min: float, range_max: float,
            at: tuple[float, float, float], odom: tuple[float, float, float]) -> np.ndarray:
        """Take a scan (lidar at `at` in base_link, robot at `odom`); returns the hits in base_link now."""
        r = np.asarray(ranges, dtype=np.float64)
        if self.pts is None or len(self.pts) != len(r):
            self.pts, self.t = np.full((len(r), 2), np.nan), np.full(len(r), -np.inf)
        ok = np.isfinite(r) & (r >= max(range_min, 0.01)) & (r <= range_max)
        a = angle_min + angle_inc * np.arange(len(r))[ok] + at[2]
        bx, by = at[0] + r[ok] * np.cos(a), at[1] + r[ok] * np.sin(a)
        ox, oy, oth = odom
        c, s_ = math.cos(oth), math.sin(oth)
        self.pts[ok] = np.column_stack((ox + c * bx - s_ * by, oy + s_ * bx + c * by))
        self.t[ok] = now
        fresh = self.t > now - self.keep
        dx, dy = self.pts[fresh, 0] - ox, self.pts[fresh, 1] - oy
        return np.column_stack((c * dx + s_ * dy, -s_ * dx + c * dy))


def grid_to_map(map_id: str, width: int, height: int, resolution: float, origin: tuple[float, float],
                data) -> MapData:
    """A nav_msgs/OccupancyGrid (row 0 at the origin, values -1 or 0..100) as MapData (row 0 at the top)."""
    v = np.asarray(data, dtype=np.int16).reshape(height, width)[::-1]
    occ = np.where(v < 0, 2, np.where(v >= OCCUPIED, 1, 0)).astype(np.uint8)
    buf = io.BytesIO()
    PILImage.fromarray(PALETTE[occ]).save(buf, format="PNG", optimize=True)
    return MapData(map_id=map_id, png=buf.getvalue(), occupancy=occ, resolution=float(resolution),
                   origin_x=float(origin[0]), origin_y=float(origin[1]))


def image_to_jpeg(encoding: str, width: int, height: int, step: int, data, max_width: int = MAX_WIDTH,
                  quality: int = 80) -> bytes | None:
    """A raw sensor_msgs/Image as JPEG, scaled down to at most max_width; None for encodings it does not know."""
    channels = {"rgb8": 3, "bgr8": 3, "rgba8": 4, "bgra8": 4, "mono8": 1}.get(encoding)
    if channels is None:
        return None
    a = np.frombuffer(bytes(data), dtype=np.uint8).reshape(height, step)[:, :width * channels]
    a = a.reshape(height, width, channels) if channels > 1 else a.reshape(height, width)
    if encoding.startswith("bgr"):
        a = a[:, :, [2, 1, 0]]
    elif encoding == "rgba8":
        a = a[:, :, :3]
    img = PILImage.fromarray(np.ascontiguousarray(a))
    if width > max_width:
        img = img.resize((max_width, round(height * max_width / width)), PILImage.Resampling.BILINEAR)
    out = io.BytesIO()
    img.convert("RGB").save(out, "JPEG", quality=quality)
    return out.getvalue()


def scaled(info: Intrinsics, width: int) -> Intrinsics:
    """Intrinsics for the frame as sent (scaled down to `width`)."""
    if width >= info.width:
        return info
    k = width / info.width
    K = list(info.K)
    for i in (0, 2, 4, 5):  # fx, cx, fy, cy
        K[i] *= k
    return Intrinsics(width=width, height=round(info.height * k), K=K, D=list(info.D))


def resized(info: Intrinsics, width: int, height: int) -> Intrinsics:
    """Intrinsics for images published at another size than camera_info says (a simulator rendering smaller to keep
    up, say): the same field of view across, square pixels, the centre where it was."""
    if (width, height) == (info.width, info.height) or not info.width or not info.height:
        return info
    kx, ky = width / info.width, height / info.height
    K = list(info.K)
    K[0], K[2], K[4], K[5] = K[0] * kx, K[2] * kx, K[4] * kx, K[5] * ky
    return Intrinsics(width=width, height=height, K=K, D=list(info.D))


# ---------- the adapter ----------

class Ros2Adapter(RobotAdapter):
    kind = "ros2"
    name = "ROS 2 robot"
    features = frozenset({"map", "navigation"})

    def __init__(self, scan: str = "/scan", odom: str = "/odom", cmd_vel: str = "/cmd_vel", map: str = "/map",
                 navigate: str = "/navigate_to_pose", map_frame: str = "map", base_frame: str = "base_link",
                 use_sim_time: bool = False, body: list[float] | None = None, lidar_fov: float = 360.0,
                 max_linear: float = 0.5, max_angular: float = 1.0, nav_speed: float = 0.4,
                 cameras: list[dict] | None = None, places: list[dict] | None = None, fps: float = 10.0):
        super().__init__()
        import rclpy
        from rclpy.action import ActionClient
        from rclpy.executors import MultiThreadedExecutor
        from rclpy.node import Node
        from rclpy.parameter import Parameter
        from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy, qos_profile_sensor_data
        import tf2_ros
        from geometry_msgs.msg import Twist
        from nav2_msgs.action import NavigateToPose
        from nav_msgs.msg import OccupancyGrid, Odometry
        from sensor_msgs.msg import CameraInfo, CompressedImage, Image, LaserScan

        self._Twist, self._NavigateToPose = Twist, NavigateToPose
        self.map_frame, self.base_frame = map_frame, base_frame
        x0, x1, y0, y1 = body or (-0.3, 0.3, -0.25, 0.25)
        self.body = Body(x0=x0, x1=x1, y0=y0, y1=y1)
        half = math.radians(min(max(lidar_fov, 1.0), 360.0)) / 2
        self.lidar = LidarSpec(see_left=half, see_right=half)
        self.max_linear, self.max_angular, self.nav_speed = max_linear, max_angular, nav_speed
        self.places = [Place(id=str(p["id"]), name=str(p.get("name", p["id"])), x=float(p["x"]), y=float(p["y"]),
                             theta=float(p.get("theta", 0.0))) for p in places or []]
        self.period = 1.0 / max(fps, 0.5)
        self.lock = threading.Lock()
        self.command: str | None = None
        self.manual = False
        self.goal = None  # the navigate_to_pose goal handle being driven
        self.stops = 0  # how often it was told to stop: a goal sent before one is not driven to after it
        self.remaining: float | None = None  # Nav2's distance still to go along its path
        self.grid: MapData | None = None
        self.lidar_at: dict[str, tuple[float, float, float]] = {}
        self.sweeps: dict[str, Sweep] = {}
        self.cam_specs = list(cameras or [])
        self.infos: dict[str, Intrinsics] = {}  # as camera_info says
        self.sizes: dict[str, tuple[int, int]] = {}  # as the images come
        self.frames: dict[str, str] = {}  # camera id -> its frame in tf, from CameraInfo
        self.latest: dict[str, object] = {}  # camera id -> newest message, encoded by a worker

        self.ctx = rclpy.Context()
        rclpy.init(context=self.ctx)
        self.node = Node("amr_cockpit", context=self.ctx,
                         parameter_overrides=[Parameter("use_sim_time", value=bool(use_sim_time))])
        self.tf = tf2_ros.Buffer()
        self.tf_listener = tf2_ros.TransformListener(self.tf, self.node, spin_thread=False)
        n = self.node
        n.create_subscription(LaserScan, scan, self._on_scan, qos_profile_sensor_data)
        n.create_subscription(Odometry, odom, self._on_odom, qos_profile_sensor_data)
        latched = QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL, reliability=ReliabilityPolicy.RELIABLE)
        n.create_subscription(OccupancyGrid, map, self._on_map, latched)
        self.cmd_pub = n.create_publisher(Twist, cmd_vel, 10)
        self.nav = ActionClient(n, NavigateToPose, navigate)
        for spec in self.cam_specs:
            cid = str(spec["id"])
            compressed = spec.get("compressed", str(spec["image"]).endswith("/compressed"))
            n.create_subscription(CompressedImage if compressed else Image, spec["image"],
                                  lambda m, c=cid: self._on_image(c, m), qos_profile_sensor_data)
            if spec.get("info"):
                n.create_subscription(CameraInfo, spec["info"], lambda m, c=cid: self._on_info(c, m),
                                      qos_profile_sensor_data)
        self.executor = MultiThreadedExecutor(context=self.ctx)
        self.executor.add_node(n)
        threading.Thread(target=self.executor.spin, daemon=True, name="ros2").start()
        self.cameras = tuple(self._camera(spec) for spec in self.cam_specs)

    def _camera(self, spec: dict) -> Camera:
        """Where a camera sits: as the config says, or from tf (waiting a little for it at start)."""
        if "mount" in spec:  # x, y, z, yaw, pitch, roll
            x, y, z, yaw, pitch, roll = (float(v) for v in spec["mount"])
        else:
            cid, frame, deadline = str(spec["id"]), spec.get("frame"), time.time() + TF_WAIT_S
            x = y = yaw = pitch = roll = 0.0
            z = 0.3
            while time.time() < deadline:
                frame = frame or self.frames.get(cid)
                if frame and (cid in self.sizes or not spec.get("info")):  # an image too: its size sets the intrinsics
                    try:
                        t = self.tf.lookup_transform(self.base_frame, frame, _time_zero())
                        q, p = t.transform.rotation, t.transform.translation
                        x, y, z, yaw, pitch, roll = mount((p.x, p.y, p.z), rotation(q.x, q.y, q.z, q.w),
                                                          spec.get("optical", True))
                        break
                    except Exception:  # noqa: BLE001  not there yet
                        pass
                time.sleep(0.1)
            else:
                _log(f"camera {spec['id']}: no tf from {self.base_frame} to {frame}; drawn as if level at the front")
        return Camera(str(spec["id"]), str(spec.get("role", "front")), x=x, z=z, y=y, yaw=yaw, pitch=pitch, roll=roll,
                      on_demand=bool(spec.get("on_demand", spec.get("role") == "back")))

    # ---------- incoming ----------
    def _on_scan(self, msg) -> None:
        frame = msg.header.frame_id
        at = self.lidar_at.get(frame)
        if at is None:
            try:
                t = self.tf.lookup_transform(self.base_frame, frame, _time_zero())
            except Exception:  # noqa: BLE001  tf not there yet
                return
            q = t.transform.rotation
            at = self.lidar_at[frame] = (t.transform.translation.x, t.transform.translation.y,
                                         yaw_of(q.x, q.y, q.z, q.w))
        _, odom = self.store.get("odom")
        sweep = self.sweeps.setdefault(frame, Sweep())
        self.store.put("scan", sweep.add(time.time(), msg.ranges, msg.angle_min, msg.angle_increment, msg.range_min,
                                         msg.range_max, at, odom["pose"] if odom else (0.0, 0.0, 0.0)))

    def _on_odom(self, msg) -> None:
        p, q, tw = msg.pose.pose.position, msg.pose.pose.orientation, msg.twist.twist
        self.store.put("odom", {"pose": (p.x, p.y, yaw_of(q.x, q.y, q.z, q.w)), "v": tw.linear.x, "w": tw.angular.z})
        try:
            t = self.tf.lookup_transform(self.map_frame, self.base_frame, _time_zero())
            tq = t.transform.rotation
            self.store.put("pose", (t.transform.translation.x, t.transform.translation.y, yaw_of(tq.x, tq.y, tq.z, tq.w)))
        except Exception:  # noqa: BLE001  not localized (yet)
            pass

    def _on_map(self, msg) -> None:
        info = msg.info
        digest = hashlib.sha1(json.dumps([info.width, info.height, round(info.resolution, 6),
                                          round(info.origin.position.x, 4), round(info.origin.position.y, 4)]).encode()
                              + bytes(np.asarray(msg.data, dtype=np.int8).tobytes())).hexdigest()[:12]
        self.grid = grid_to_map(f"ros2-{digest}", info.width, info.height, info.resolution,
                                (info.origin.position.x, info.origin.position.y), msg.data)

    def _on_info(self, cid: str, msg) -> None:
        if cid not in self.infos:  # plumb_bob has 5 coefficients, rational_polynomial 8: the page knows both
            self.frames[cid] = msg.header.frame_id
            self.infos[cid] = Intrinsics(width=msg.width, height=msg.height, K=[float(v) for v in msg.k],
                                         D=[float(v) for v in msg.d][:8])

    def _on_image(self, cid: str, msg) -> None:
        self.latest[cid] = msg
        if cid not in self.sizes and hasattr(msg, "width"):  # a CompressedImage's size shows once it is decoded
            self.sizes[cid] = (msg.width, msg.height)

    # ---------- threads ----------
    def start(self) -> None:
        threading.Thread(target=self._status_loop, daemon=True, name="ros2-status").start()
        for cam in self.cameras:
            threading.Thread(target=self._camera_loop, args=(cam,), daemon=True, name=f"ros2-{cam.id}").start()

    def _status_loop(self) -> None:
        while not self.closed.is_set():
            with self.lock:
                command, manual, remaining = self.command, self.manual, self.remaining
            self.store.put("status", {"battery": None, "power": "unknown", "command": command, "manual": manual,
                                      "shelf": None, "errors": [], "remaining": remaining if command else None})
            self.closed.wait(0.2)

    def _camera_loop(self, cam: Camera) -> None:
        """Encode the newest frame, at most `fps` a second; a camera shown on demand only while someone watches."""
        seen = None
        while not self.closed.is_set():
            t0 = time.time()
            msg = self.latest.get(cam.id)
            if msg is not None and msg is not seen and (not cam.on_demand or self.store.viewers[cam.id] > 0):
                seen = msg
                try:
                    if hasattr(msg, "format"):  # CompressedImage
                        jpg = bytes(msg.data) if "jpeg" in msg.format or "jpg" in msg.format else None
                        if jpg is not None and cam.id not in self.sizes:
                            self.sizes[cam.id] = PILImage.open(io.BytesIO(jpg)).size
                    else:
                        jpg = image_to_jpeg(msg.encoding, msg.width, msg.height, msg.step, msg.data)
                    if jpg is not None:
                        self.store.put(cam.id, jpg)
                except Exception as e:  # noqa: BLE001  a bad frame: the next one comes
                    self.store.set_error(cam.id, f"{type(e).__name__}: {e}")
            self.closed.wait(max(0.005, self.period - (time.time() - t0)))

    # ---------- manual control ----------
    def _twist(self, v: float, w: float):
        t = self._Twist()
        t.linear.x, t.angular.z = float(v), float(w)
        return t

    def set_velocity(self, v: float, w: float) -> None:
        with self.lock:
            goal, self.goal = self.goal, None
            self.stops += bool(v or w)
            self.manual = True
            if goal is not None:
                self.command = None
        if goal is not None:  # Nav2 would keep sending its own speeds
            goal.cancel_goal_async()
        self.cmd_pub.publish(self._twist(v, w))

    def release(self) -> None:
        for _ in range(3):
            self.cmd_pub.publish(self._twist(0.0, 0.0))
        with self.lock:
            self.manual = False

    # ---------- commands ----------
    def move_to_pose(self, x: float, y: float, yaw: float, what: str = "move_to_pose") -> CommandResult:
        if not self.nav.wait_for_server(timeout_sec=3.0):
            return CommandResult(ok=False, detail="Nav2 navigate_to_pose is not running")
        goal = self._NavigateToPose.Goal()
        goal.pose.header.frame_id = self.map_frame
        goal.pose.header.stamp = self.node.get_clock().now().to_msg()
        goal.pose.pose.position.x, goal.pose.pose.position.y = float(x), float(y)
        goal.pose.pose.orientation.z, goal.pose.pose.orientation.w = math.sin(yaw / 2), math.cos(yaw / 2)
        accepted = threading.Event()
        handle: list = []
        with self.lock:
            stops, given_up, self.remaining = self.stops, False, None

        def on_response(future):
            h = future.result()
            if h is not None and h.accepted:
                with self.lock:
                    wanted = not given_up and self.stops == stops
                    if wanted:
                        handle.append(h)
                if wanted:
                    h.get_result_async().add_done_callback(lambda _f, h=h: self._finished(h))
                else:  # Nav2 took it only now: nobody follows it any more, and it would drive all the same
                    h.cancel_goal_async()
            accepted.set()

        self.nav.send_goal_async(goal, feedback_callback=self._on_feedback).add_done_callback(on_response)
        accepted.wait(5.0)
        with self.lock:
            stopped = self.stops != stops
            if not handle:
                given_up = True
            elif not stopped:
                old, self.goal = self.goal, handle[0]
                self.command = what
                self.manual = False
        if handle and stopped:
            handle[0].cancel_goal_async()
        if stopped:
            return CommandResult(ok=False, detail="cancelled")
        if not handle:
            return CommandResult(ok=False, detail="Nav2 did not accept the goal")
        if old is not None:
            old.cancel_goal_async()
        return CommandResult(ok=True)

    def _on_feedback(self, msg) -> None:
        with self.lock:
            self.remaining = float(msg.feedback.distance_remaining)

    def _finished(self, h) -> None:
        with self.lock:
            if self.goal is h:
                self.goal, self.command = None, None

    def move_to_location(self, location_id: str) -> CommandResult:
        place = next((p for p in self.places if p.id == location_id), None)
        if place is None:
            return CommandResult(ok=False, detail=f"no saved place {location_id}")
        return self.move_to_pose(place.x, place.y, place.theta, what="move_to_location")

    def return_home(self) -> CommandResult:
        place = next((p for p in self.places if p.id == HOME), None)
        if place is None:
            return CommandResult(ok=False, detail=f'no saved place with the id "{HOME}" in the config file')
        return self.move_to_pose(place.x, place.y, place.theta, what="return_home")

    def cancel(self) -> CommandResult:
        with self.lock:
            goal, self.goal, self.command = self.goal, None, None
            self.stops += 1
        if goal is not None:
            done = threading.Event()
            goal.cancel_goal_async().add_done_callback(lambda _f: done.set())
            done.wait(3.0)
        self.cmd_pub.publish(self._twist(0.0, 0.0))
        return CommandResult(ok=True)

    # ---------- static-ish data ----------
    def map_id(self) -> str | None:
        return self.grid.map_id if self.grid else None

    def map(self) -> MapData | None:
        return self.grid

    def places_version(self) -> str | None:
        return "config"

    def locations(self) -> list[Place]:
        return list(self.places)

    def camera_info(self, camera_id: str) -> Intrinsics | None:
        info, size = self.infos.get(camera_id), self.sizes.get(camera_id)
        if info is None:
            return None
        return scaled(resized(info, *size) if size else info, MAX_WIDTH)


def _time_zero():
    from rclpy.time import Time
    return Time()


def _log(msg: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} {msg}", flush=True)
