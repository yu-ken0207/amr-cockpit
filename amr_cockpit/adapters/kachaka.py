"""Kachaka (Preferred Robotics) adapter, over the public gRPC API on port 26400.

Every data stream runs in its own thread using the API's cursor to wait for new data and keeps only
the latest value. All calls have timeouts: some SDK calls have none and hang when the robot drops off.
"""
from __future__ import annotations

import io
import json
import math
import threading
import time

import grpc
import kachaka_api
import numpy as np
from kachaka_api.generated import kachaka_api_pb2 as pb2
from PIL import Image

from ..safety import Body, DockSpec, LidarSpec, scan_to_points
from .base import Camera, CommandResult, Intrinsics, MapData, Place, RobotAdapter, ShelfInfo

MAX_LINEAR, MAX_ANGULAR = 0.3, 1.57  # what SetRobotVelocity's ±1 means
LABELS = {1: "person", 2: "shelf", 3: "charger", 4: "door"}
POWER = {"CHARGING": "charging", "FULL": "full", "DISCHARGING": "discharging"}
# Map image colours: free, occupied, unknown
PALETTE = np.array([[253, 253, 253], [191, 170, 155], [244, 232, 219]], dtype=np.int32)


class KachakaAdapter(RobotAdapter):
    kind = "kachaka"
    name = "Kachaka"
    body = Body(x0=-0.150, x1=0.237, y0=-0.120, y1=0.120)  # collision box from the official URDF
    # Lidar 15.6 cm ahead of center, rotated +90°; the body hides about 117° straight behind (measured).
    lidar = LidarSpec(x=0.156, yaw=math.pi / 2, see_left=math.radians(127), see_right=math.radians(114))
    dock = DockSpec(width=0.215, depth=0.105)
    # Mounting estimated from the images; adjust if the predicted path does not match the floor.
    cameras = (Camera("front", "front", mount_x=0.22, height=0.09),
               Camera("back", "back", mount_x=-0.14, height=0.09, on_demand=True))
    max_linear, max_angular, nav_speed = 0.3, 1.2, 0.3
    features = frozenset({"map", "navigation", "docking", "retrace_dock", "shelves", "speech", "volume",
                          "depth_camera", "object_detection", "lights_front", "lights_back", "battery"})

    def __init__(self, host: str, port: int = 26400):
        super().__init__()
        self.stub = kachaka_api.KachakaApiClient(f"{host}:{port}").stub
        self.error_catalog: dict[int, dict[str, str]] = {}

    # ---------- reading ----------
    def start(self) -> None:
        try:
            for e in json.loads(self.stub.GetRobotErrorCodeJson(pb2.EmptyRequest(), timeout=5).json):
                self.error_catalog[e["code"]] = {
                    "ja": _join(e.get("title"), e.get("description")),
                    "en": _join(e.get("title_en"), e.get("description_en")),
                    "zh-TW": _join(e.get("title_zh_hant"), e.get("description_zh_hant")),
                }
        except (grpc.RpcError, ValueError, KeyError):
            pass  # codes only
        s = self.stub
        streams = [
            ("front", s.GetFrontCameraRosCompressedImage, lambda r: r.image.data, None),
            ("back", s.GetBackCameraRosCompressedImage, lambda r: r.image.data, "back"),
            ("scan", s.GetRosLaserScan, self._on_scan, None),
            ("odom", s.GetRosOdometry, self._on_odom, None),
            ("detection", s.GetObjectDetection, self._on_detection, None),
            ("tof", s.GetTofCameraRosImage, self._on_tof, "tof"),
            ("pose", s.GetRobotPose, lambda r: (r.pose.x, r.pose.y, r.pose.theta), None),
        ]
        for name, rpc, pick, gate in streams:
            threading.Thread(target=self._stream, args=(name, rpc, pick, gate), daemon=True, name=name).start()
        threading.Thread(target=self._poll_status, daemon=True, name="status").start()
        threading.Thread(target=self._keep_laser_on, daemon=True, name="laser").start()

    def _stream(self, name, rpc, pick, gate) -> None:
        cursor = 0
        while True:
            if gate and self.store.viewers[gate] <= 0:
                time.sleep(0.2)
                continue
            try:
                resp = rpc(pb2.GetRequest(metadata=pb2.Metadata(cursor=cursor)), timeout=3)
            except grpc.RpcError as e:
                if e.code() != grpc.StatusCode.DEADLINE_EXCEEDED:
                    self.store.set_error(name, e.code().name)
                    time.sleep(1)
                continue
            cursor = resp.metadata.cursor
            value = pick(resp)
            if value is not None:
                self.store.put(name, value)

    def _on_scan(self, r):
        s = r.scan
        return scan_to_points(s.angle_min, s.angle_increment, s.range_min, s.range_max, s.ranges, self.lidar)

    def _on_odom(self, r):
        p, q, tw = r.odometry.pose.pose.position, r.odometry.pose.pose.orientation, r.odometry.twist.twist
        yaw = math.atan2(2 * (q.w * q.z + q.x * q.y), 1 - 2 * (q.y * q.y + q.z * q.z))
        return {"pose": (p.x, p.y, yaw), "v": tw.linear.x, "w": tw.angular.z}

    def _on_detection(self, r):
        return [{"label": LABELS.get(o.label, "object"), "score": round(o.score, 2), "dist": round(o.distance_median, 2),
                 "camera": "front", "x": o.roi.x_offset, "y": o.roi.y_offset, "w": o.roi.width, "h": o.roi.height}
                for o in r.objects]

    def _on_tof(self, r):
        if not r.is_available:
            return None
        return {"w": r.image.width, "h": r.image.height, "data": r.image.data}

    def _poll_status(self) -> None:
        last_codes = last_power = None
        while True:
            try:
                g = pb2.GetRequest()
                b = self.stub.GetBatteryInfo(g, timeout=2)
                cmd = self.stub.GetCommandState(g, timeout=2)
                manual = self.stub.GetManualControlEnabled(g, timeout=2)
                codes = list(self.stub.GetError(g, timeout=2).error_codes)
                shelf = self.stub.GetMovingShelfId(g, timeout=2).shelf_id
                power = POWER.get(pb2.PowerSupplyStatus.Name(b.power_supply_status).replace("POWER_SUPPLY_STATUS_", ""),
                                  "unknown")
                if codes != last_codes:
                    print(f"{time.strftime('%H:%M:%S')} error codes {last_codes} -> {codes} "
                          f"(power {power}, pages open {self.store.viewers['page']})", flush=True)
                    last_codes = codes
                if power != last_power:
                    print(f"{time.strftime('%H:%M:%S')} power {last_power} -> {power}", flush=True)
                    last_power = power
                self.store.put("status", {
                    "battery": round(b.remaining_percentage),
                    "power": power,
                    "command": cmd.command.WhichOneof("command") if cmd.state == pb2.COMMAND_STATE_RUNNING else None,
                    "manual": manual.enabled,
                    "shelf": shelf or None,
                    "errors": [{"code": c, "texts": self.error_texts(c)} for c in codes],
                })
            except grpc.RpcError as e:
                self.store.set_error("status", e.code().name)
            time.sleep(1)

    def _keep_laser_on(self) -> None:
        # The lidar stops on the dock by design. Off the dock, while a page is open, keep it on.
        # Never force it on the dock: on 2026-11-06 doing so for ~15 min ended in error 21004 (lidar fault).
        last = 0.0
        while True:
            _, status = self.get("status")
            on_dock = status is None or status["power"] == "charging"
            scan_t, _ = self.get("scan")
            now = time.time()
            if self.store.viewers["page"] > 0 and not on_dock and (now - last > 4 or now - scan_t > 1):
                try:
                    self.stub.ActivateLaserScan(pb2.ActivateLaserScanRequest(duration_sec=10), timeout=2)
                    last = now
                except grpc.RpcError:
                    pass
            time.sleep(0.5)

    # ---------- manual control ----------
    def set_velocity(self, v: float, w: float) -> None:
        req = pb2.SetRobotVelocityRequest(linear=v / MAX_LINEAR, angular=w / MAX_ANGULAR)
        if not self.stub.SetRobotVelocity(req, timeout=1).result.success:
            self.stub.SetManualControlEnabled(pb2.SetManualControlEnabledRequest(enable=True), timeout=1)
            self.stub.SetRobotVelocity(req, timeout=1)

    def release(self) -> None:
        self.stub.SetRobotVelocity(pb2.SetRobotVelocityRequest(linear=0, angular=0), timeout=1)
        self.stub.SetManualControlEnabled(pb2.SetManualControlEnabledRequest(enable=False), timeout=1)

    # ---------- commands ----------
    def _start(self, command) -> CommandResult:
        r = self.stub.StartCommand(pb2.StartCommandRequest(command=command, cancel_all=True), timeout=3).result
        code = r.error_code
        if not r.success and code == 0:
            # StartCommand often reports 0; the real reason is in the last command result
            # (2026-11-06: "return home" without a map gave 0 here and 10259 "please make a map" there).
            code = self.stub.GetLastCommandResult(pb2.GetRequest(), timeout=2).result.error_code
        return CommandResult(ok=r.success, code=code)

    def depart_dock(self) -> CommandResult:
        # Turning manual mode on while docked makes the robot drive off the dock by itself (official docs);
        # it needs no map. The call returns only after it has left (about 4-5 s measured), hence the long timeout.
        # Firmware 3.18 has DepartFromChargerCommand but the PyPI SDK 3.17.5 does not.
        r = self.stub.SetManualControlEnabled(pb2.SetManualControlEnabledRequest(enable=True), timeout=15).result
        return CommandResult(ok=r.success, code=r.error_code)

    def return_home(self) -> CommandResult:
        return self._start(pb2.Command(return_home_command=pb2.ReturnHomeCommand()))

    def cancel(self) -> CommandResult:
        r = self.stub.CancelCommand(pb2.EmptyRequest(), timeout=2).result
        return CommandResult(ok=r.success, code=r.error_code)

    def move_to_location(self, location_id: str) -> CommandResult:
        return self._start(pb2.Command(move_to_location_command=pb2.MoveToLocationCommand(target_location_id=location_id)))

    def move_to_pose(self, x: float, y: float, yaw: float) -> CommandResult:
        return self._start(pb2.Command(move_to_pose_command=pb2.MoveToPoseCommand(x=x, y=y, yaw=yaw)))

    def speak(self, text: str) -> CommandResult:
        return self._start(pb2.Command(speak_command=pb2.SpeakCommand(text=text)))

    def move_shelf(self, shelf_id: str, location_id: str) -> CommandResult:
        return self._start(pb2.Command(move_shelf_command=pb2.MoveShelfCommand(
            target_shelf_id=shelf_id, destination_location_id=location_id)))

    def return_shelf(self, shelf_id: str) -> CommandResult:
        return self._start(pb2.Command(return_shelf_command=pb2.ReturnShelfCommand(target_shelf_id=shelf_id)))

    def volume(self) -> int:
        return self.stub.GetSpeakerVolume(pb2.GetRequest(), timeout=2).volume

    def set_volume(self, volume: int) -> None:
        self.stub.SetSpeakerVolume(pb2.SetSpeakerVolumeRequest(volume=volume), timeout=2)

    def set_light(self, which: str, intensity: int) -> None:
        if which == "front":
            self.stub.SetFrontTorchIntensity(pb2.SetFrontTorchIntensityRequest(intensity=intensity), timeout=2)
        else:
            self.stub.SetBackTorchIntensity(pb2.SetBackTorchIntensityRequest(intensity=intensity), timeout=2)

    # ---------- static data ----------
    def map_id(self) -> str | None:
        return self.stub.GetCurrentMapId(pb2.GetRequest(), timeout=3).id or None

    def map(self) -> MapData | None:
        m = self.stub.GetPngMap(pb2.GetRequest(), timeout=5).map
        rgb = np.asarray(Image.open(io.BytesIO(m.data)).convert("RGB"), dtype=np.int32)
        nearest = np.argmin(((rgb[:, :, None, :] - PALETTE[None, None]) ** 2).sum(-1), axis=2)
        return MapData(map_id=self.map_id() or m.name, png=m.data, occupancy=nearest.astype(np.uint8),
                       resolution=m.resolution, origin_x=m.origin.x, origin_y=m.origin.y)

    def locations(self) -> list[Place]:
        return [Place(id=l.id, name=l.name, x=l.pose.x, y=l.pose.y, theta=l.pose.theta)
                for l in self.stub.GetLocations(pb2.GetRequest(), timeout=3).locations]

    def shelves(self) -> list[ShelfInfo]:
        return [ShelfInfo(id=s.id, name=s.name, x=s.pose.x, y=s.pose.y, home=s.home_location_id,
                          size=(s.size.width, s.size.depth, s.size.height))
                for s in self.stub.GetShelves(pb2.GetRequest(), timeout=3).shelves]

    def camera_info(self, camera_id: str) -> Intrinsics | None:
        rpc = {"front": self.stub.GetFrontCameraRosCameraInfo, "back": self.stub.GetBackCameraRosCameraInfo}.get(camera_id)
        if rpc is None:
            return None
        ci = rpc(pb2.GetRequest(), timeout=3).camera_info
        return Intrinsics(width=ci.width, height=ci.height, K=list(ci.K), D=list(ci.D))

    def error_texts(self, code: int) -> dict[str, str]:
        return self.error_catalog.get(code, {})


def _join(title: str | None, description: str | None) -> str:
    """Official texts carry placeholders such as {action_name}; drop them and join title + description."""
    text = " ".join(t.strip() for t in (title, description) if t and t.strip())
    while "{" in text and "}" in text[text.index("{"):]:
        a = text.index("{")
        text = text[:a] + text[text.index("}", a) + 1:]
    return " ".join(text.split())
