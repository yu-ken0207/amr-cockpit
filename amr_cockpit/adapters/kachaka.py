"""Kachaka (Preferred Robotics) adapter, over the public gRPC API on port 26400.

Every data stream runs in its own thread using the API's cursor to wait for new data and keeps only
the latest value. All calls have timeouts: some SDK calls have none and hang when the robot drops off.

With rest_on_dock, the lidar, the front camera and object detection are not read while the robot is left alone on
its charger: running no command, and nothing in the cockpit watching (no front camera stream or patrol; a page that is
only open is not). Anything that starts watching wakes them within 0.2 s. On 2026-11-10 the lidar kept spinning on the charger day and night while the
cockpit read it, and stopped when the cockpit was stopped. The same day, with rest_on_dock on, it went quiet within
seconds of the last page closing and spun up again when a page opened (heard on the robot).
Resting only the lidar's own stream is not enough: on 2026-11-11, on the charger, reading only the front camera for
20 s spun the lidar up, and so did reading only object detection; each time it stopped a while after the reading
did. Reading the pose and odometry did not (heard on the robot). A docked lidar's latest scan can look fresh while
it is not turning, so whether it turns is told by ear, not by the scans.
Off the charger they rest too, once the robot has stood for a minute with nobody driving and nothing running
(left_alone): the maker warns that turning the lidar more than needed shortens its life a great deal. A drive key then
waits for the first scan, as it does for any late one.
"""
from __future__ import annotations

import io
import json
import math
import threading
import time
import wave
from pathlib import Path
from typing import Callable

import grpc
import kachaka_api
import numpy as np
from kachaka_api.generated import kachaka_api_pb2 as pb2
from PIL import Image

from ..foreign import ForeignWatch
from ..safety import Body, DockSpec, LidarSpec, scan_to_points
from . import kachaka_find
from .base import TAB, Camera, CommandResult, DepthCamera, Intrinsics, MapData, NotSupported, Place, RobotAdapter, ShelfInfo
from .tf import mount_camera, pose_in_base

# What SetRobotVelocity's ±1 means. Measured in an open corridor (2026-11-08): with the old 0.3 and 1.57,
# 0.05-0.25 m/s came out 1.40 times faster and 0.3-0.9 rad/s about 1.10 times; with 0.42 and 1.73, 0.1 and
# 0.2 m/s were still 5 % fast. Next to obstacles the robot slows down on its own.
MAX_LINEAR, MAX_ANGULAR = 0.44, 1.73
LABELS = {1: "person", 2: "shelf", 3: "charger", 4: "door"}
# How a waiting read ends when nothing new came: the robot ends it with CANCELLED after about 2.7 s (seen on
# 2026-11-08 for pose and lidar while docked), or our own timeout runs out. Neither is a link problem.
NOTHING_NEW = {grpc.StatusCode.CANCELLED, grpc.StatusCode.DEADLINE_EXCEEDED}
POWER = {"CHARGING": "charging", "FULL": "full", "DISCHARGING": "discharging"}
ON_DOCK = {"charging", "full"}
RESTING = {"front", "scan", "detection"}  # the streams rest_on_dock stops reading
QUIET = {"back"}  # watched alone, these leave the others resting (heard beside the robot, 2026-12-24)
# Map image colours: free, occupied, unknown
PALETTE = np.array([[253, 253, 253], [191, 170, 155], [244, 232, 219]], dtype=np.int32)
LOST_S = 30.0  # silent this long, the robot is looked for at other addresses (kachaka_find.py)...
SEARCH_EVERY_S = 120.0  # ...and again this often while it stays silent (a reboot takes about 3 minutes)
# The body hides the scan between these angles of the lidar's own frame (behind the robot; measured).
LASER_BLIND = (math.radians(37), math.radians(156))


def _lidar(x: float, yaw: float) -> LidarSpec:
    return LidarSpec(x=x, yaw=yaw, see_left=LASER_BLIND[0] + yaw, see_right=math.tau - LASER_BLIND[1] - yaw)


# Reading the depth camera lights the front light by itself, and about 2.4 s after the last read puts it out, whatever
# it was told meanwhile (2026-12-24: two photos in five taken just after a depth reading were dark).
TOF_LIGHT_S = 3.0
CHIME, CHIME_S = "cockpit chime", 0.9  # its name on the robot; seconds


def chime() -> bytes:
    """Two falling notes, as a WAV file."""
    rate = 44100
    t = np.arange(int(rate * CHIME_S)) / rate
    second = np.clip(t - 0.28, 0, None)
    tone = np.sin(2 * np.pi * 988 * t) * np.exp(-7 * t) + (t >= 0.28) * np.sin(2 * np.pi * 784 * second) * np.exp(-6 * second)
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes((tone / np.abs(tone).max() * 0.8 * 32767).astype("<i2").tobytes())
    return out.getvalue()


class KachakaAdapter(RobotAdapter):
    kind = "kachaka"
    name = "Kachaka"
    body = Body(x0=-0.150, x1=0.237, y0=-0.120, y1=0.120)  # collision box from the official URDF
    dock = DockSpec(width=0.215, depth=0.105)
    # Sensor mounting from a Kachaka Pro's static TF (firmware 3.18, 2026-11-08). Each robot carries its own
    # calibration, which __init__ reads and uses instead; these values apply only when that fails.
    # The scan comes in laser_frame, but laser_frame's 7.4 cm offset from laser_link does not hold: turning in
    # place, walls only stay still in the odometry frame with the lidar at laser_link (x 0.156, as in the official
    # URDF, whose wheels sit at x 0). laser_frame's extra 3° turn does match the camera. So the lidar sits at
    # laser_link and points the way laser_frame does.
    lidar = _lidar(x=0.156, yaw=math.radians(93.15))
    cameras = (Camera("front", "front", x=0.2016, y=-0.0005, z=0.0749,
                      yaw=math.radians(-0.48), pitch=math.radians(2.12), roll=math.radians(0.48)),
               Camera("back", "back", x=-0.14, z=0.07, yaw=math.pi, on_demand=True, quiet=True))
    # nav_speed: 9.2 m with two turns took 42 s (2026-11-08); straight stretches run up to 0.42 m/s.
    max_linear, max_angular, nav_speed = 0.3, 1.2, 0.22
    features = frozenset({"map", "navigation", "docking", "retrace_dock", "shelves", "speech", "volume",
                          "depth_camera", "object_detection", "lights_front", "lights_back", "battery", "put_down", "relocalize"})

    rest_on_dock = False
    foreign: ForeignWatch | None = None  # who else drives the robot (foreign.py); the server sets where it tells
    moved: Callable[[str, str], None] | None = None  # told (old, new address) when the robot turned up elsewhere

    def __init__(self, host: str, port: int = 26400, rest_on_dock: bool = False, remember: str | None = None):
        """`remember`: a file for the robot's serial number and last address, to find it again when its address
        changes (kachaka_find.py). Without it the robot is found again only while the cockpit keeps running."""
        super().__init__()
        self.rest_on_dock = rest_on_dock
        self.foreign = ForeignWatch()
        self.port = port
        self.memory = kachaka_find.Memory(Path(remember) if remember else None)
        self.serial = self.memory.serial
        self.host = self._pick([host, self.memory.host])
        self.stub = self._stub(self.host)
        self.error_catalog: dict[int, dict[str, str]] = {}
        self._tree: dict = {}
        self._depth: DepthCamera | None = None
        self._heard, self._searched = time.monotonic(), float("-inf")  # first look LOST_S after the last answer
        self._read_mounting()

    _tof_at = _torch_at = float("-inf")  # when the depth camera was last read, and the front light last set (monotonic)
    _torch = 0  # what the front light was set to

    # ---------- finding the robot ----------
    def _stub(self, host: str):
        return kachaka_api.KachakaApiClient(f"{host}:{self.port}").stub

    def _serial_at(self, host: str) -> str | None:
        try:
            return self._stub(host).GetRobotSerialNumber(pb2.GetRequest(), timeout=2).serial_number or None
        except grpc.RpcError:
            return None

    def _pick(self, hosts: list[str | None]) -> str:
        """The first of `hosts` where this robot answers (any Kachaka while its serial number is not known yet);
        otherwise one where no other robot answers, for the search to start from."""
        hosts = list(dict.fromkeys(h for h in hosts if h))
        other = set()
        for h in hosts:
            serial = self._serial_at(h)
            if serial and self.serial in (None, serial):
                self.serial = serial
                self.memory.keep(serial, h)
                return h
            if serial:
                print(f"The Kachaka at {h} is {serial}, not {self.serial}: not using it", flush=True)
                other.add(h)
        return next((h for h in hosts if h not in other), hosts[-1])

    def _heard_from(self) -> None:
        self._heard = time.monotonic()
        if self.serial is None:  # it did not answer when the cockpit started
            self.serial = self._serial_at(self.host)
        if self.serial:
            self.memory.keep(self.serial, self.host)

    def _look_elsewhere(self) -> None:
        """The robot has been silent: look for it at the other addresses around the ones it had."""
        now = time.monotonic()
        if now - self._heard < LOST_S or now - self._searched < SEARCH_EVERY_S:
            return
        self._searched = now
        if self.serial is None:
            print(f"{time.strftime('%H:%M:%S')} the robot at {self.host} is silent and its serial number is not "
                  "known: not looking for it elsewhere", flush=True)
            return
        found = kachaka_find.find(self.serial, [self.host, self.memory.host], self.port, self._serial_at)
        if found is None or found == self.host:
            return
        old, self.host = self.host, found
        self.stub = self._stub(found)
        self.memory.keep(self.serial, found)
        print(f"{time.strftime('%H:%M:%S')} the robot {self.serial} moved from {old} to {found}", flush=True)
        if not self._tree:
            self._read_mounting()
        if not self.error_catalog:
            self._read_errors()
        if self.moved is not None:
            self.moved(old, found)

    def _read_mounting(self) -> None:
        """Use this robot's own sensor calibration. Read once, before anything uses the cameras or the lidar."""
        try:
            tree = {t.child_frame_id: (t.header.frame_id, (t.translation.x, t.translation.y, t.translation.z),
                                       (t.rotation.x, t.rotation.y, t.rotation.z, t.rotation.w))
                    for t in self.stub.GetStaticTransform(pb2.GetRequest(), timeout=5).transforms}
            self._tree = tree
            cameras = tuple(mount_camera(c, tree, f"camera_{c.id}") for c in self.cameras)
            _, t = pose_in_base(tree, "laser_link")  # see the note on `lidar` above
            R, _ = pose_in_base(tree, "laser_frame")
        except (grpc.RpcError, KeyError) as e:
            print(f"Sensor calibration not read from the robot ({e!r}); using the built-in values", flush=True)
            return
        self.cameras, self.lidar = cameras, _lidar(float(t[0]), math.atan2(R[1, 0], R[0, 0]))
        print("Sensor calibration read from the robot: lidar x {:.3f} m, yaw {:.1f}°; ".format(
            self.lidar.x, math.degrees(self.lidar.yaw)) + "; ".join(
            f"{c.id} camera x {c.x:.3f} m, height {c.z:.3f} m, tilted down {round(math.degrees(c.pitch), 1) + 0.0}°"
            for c in cameras), flush=True)

    # ---------- reading ----------
    def _read_errors(self) -> None:
        try:
            for e in json.loads(self.stub.GetRobotErrorCodeJson(pb2.EmptyRequest(), timeout=5).json):
                self.error_catalog[e["code"]] = {
                    "ja": _join(e.get("title"), e.get("description")),
                    "en": _join(e.get("title_en"), e.get("description_en")),
                    "zh-TW": _join(e.get("title_zh_hant"), e.get("description_zh_hant")),
                }
        except (grpc.RpcError, ValueError, KeyError):
            pass  # codes only

    def start(self) -> None:
        self._read_errors()

        def call(method: str):  # on the stub of the moment: it is replaced when the robot turns up elsewhere
            return lambda req, timeout: getattr(self.stub, method)(req, timeout=timeout)

        image, taken = (lambda r: r.image.data), (lambda r: r.image.header.stamp_nsec / 1e9)
        streams = [  # name, call, what to keep, who must be watching, when the source took it
            ("front", call("GetFrontCameraRosCompressedImage"), image, None, taken),
            ("back", call("GetBackCameraRosCompressedImage"), image, "back", taken),
            ("scan", call("GetRosLaserScan"), self._on_scan, None, None),
            ("odom", call("GetRosOdometry"), self._on_odom, None, None),
            ("imu", call("GetRosImu"), lambda r: r.imu.angular_velocity.z, "imu", None),
            ("detection", call("GetObjectDetection"), self._on_detection, None, None),
            ("tof", call("GetTofCameraRosImage"), self._on_tof, "tof", None),
            ("pose", call("GetRobotPose"), lambda r: (r.pose.x, r.pose.y, r.pose.theta), None, None),
        ]
        for name, rpc, pick, gate, stamp in streams:
            threading.Thread(target=self._stream, args=(name, rpc, pick, gate, stamp), daemon=True, name=name).start()
        threading.Thread(target=self._poll_status, daemon=True, name="status").start()
        threading.Thread(target=self._keep_laser_on, daemon=True, name="laser").start()

    def _stream(self, name, rpc, pick, gate, stamp) -> None:
        cursor, resting = 0, False
        while not self.closed.is_set():
            if gate and self.store.viewers[gate] <= 0:
                self.closed.wait(0.2)
                continue
            if name in RESTING and self._resting():
                if not resting:  # what it showed last is no longer what is there
                    self.store.drop(name)
                    resting = True
                self.closed.wait(0.2)
                continue
            resting = False
            try:
                resp = rpc(pb2.GetRequest(metadata=pb2.Metadata(cursor=cursor)), timeout=3)
            except grpc.RpcError as e:
                if e.code() not in NOTHING_NEW:
                    self.store.set_error(name, e.code().name)
                    self.closed.wait(1)
                continue
            except Exception as e:  # noqa: BLE001  one bad answer must not end the stream for good
                self._odd(name, e)
                continue
            cursor = resp.metadata.cursor
            try:
                value = pick(resp)
            except Exception as e:  # noqa: BLE001
                self._odd(name, e)
                continue
            if value is not None:
                self.store.put(name, value, taken=stamp(resp) if stamp else None)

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
        self._tof_at = time.monotonic()
        if not r.is_available:
            return None
        return {"w": r.image.width, "h": r.image.height, "data": r.image.data}

    def _resting(self) -> bool:
        """rest_on_dock, and the robot is left alone (see the top of this module)."""
        return self.may_rest(but=QUIET)

    def _poll_status(self) -> None:
        last_codes = last_power = None
        last_rest = False
        last_place = ""  # the id of the last "go to a place" logged
        while not self.closed.is_set():
            try:
                g = pb2.GetRequest()
                b = self.stub.GetBatteryInfo(g, timeout=2)
                manual = self.stub.GetManualControlEnabled(g, timeout=2)
                codes = list(self.stub.GetError(g, timeout=2).error_codes)
                shelf = self.stub.GetMovingShelfId(g, timeout=2).shelf_id
                # The command last, and when it was asked: the five calls take seconds on a busy robot, and a
                # route must not take a command state read before it sent its own for the answer to it (2026-12-19:
                # the sentry's way home, judged over as it started, left the robot standing after Stop).
                command_at = time.time()
                cmd = self.stub.GetCommandState(g, timeout=2)
                power = POWER.get(pb2.PowerSupplyStatus.Name(b.power_supply_status).replace("POWER_SUPPLY_STATUS_", ""),
                                  "unknown")
                if codes != last_codes:
                    print(f"{time.strftime('%H:%M:%S')} error codes {last_codes} -> {codes} "
                          f"(power {power}, pages open {self.store.viewers[TAB]})", flush=True)
                    last_codes = codes
                if power != last_power:
                    print(f"{time.strftime('%H:%M:%S')} power {last_power} -> {power}", flush=True)
                    last_power = power
                # Speaking is a command to a Kachaka too, but it does not move the robot: not one that holds up
                # driving (on 2026-11-12 following someone ended each time the robot said something).
                running = (None if cmd.state != pb2.COMMAND_STATE_RUNNING
                           or (which := cmd.command.WhichOneof("command")) == "speak_command" else which)
                # Where a "go to a place" goes is logged: on 2026-11-28 one that was nobody's ran right after the
                # charging contact dropped ten times in a minute, the robot's history did not keep it, and whether
                # it was the robot putting itself back on its charger could not be told afterwards.
                if running == "move_to_location_command" and cmd.command_id != last_place:
                    last_place = cmd.command_id
                    print(f"{time.strftime('%H:%M:%S')} go to a place running: to "
                          f"{cmd.command.move_to_location_command.target_location_id or '?'}, power {power}", flush=True)
                if self.foreign:
                    self.foreign.look(cmd.command_id, running, manual.enabled, power in ON_DOCK)
                self.store.put("status", {
                    "battery": round(b.remaining_percentage),
                    "power": power,
                    "command": running,
                    "command_at": command_at,
                    "manual": manual.enabled,
                    "shelf": shelf or None,
                    "errors": [{"code": c, "texts": self.error_texts(c)} for c in codes],
                })
                if (rest := self._resting()) != last_rest:
                    print(f"{time.strftime('%H:%M:%S')} lidar and front camera "
                          f"{'rest' if rest else 'read again'}", flush=True)
                    last_rest = rest
                self._heard_from()
            except grpc.RpcError as e:
                self.store.set_error("status", e.code().name)
                self._look_elsewhere()
            except Exception as e:  # noqa: BLE001  without this thread the page would show the last status for good
                self._odd("status", e)
            self.closed.wait(1)

    def _odd(self, name: str, e: Exception) -> None:
        """An answer of the robot's that could not be read."""
        self.store.set_error(name, type(e).__name__)
        print(f"{time.strftime('%H:%M:%S')} {name}: {type(e).__name__}: {e}", flush=True)
        self.closed.wait(1)

    def _keep_laser_on(self) -> None:
        # The robot stops the lidar about 5 s after it last moved. Off the dock, while a page is open and it is in use,
        # keep it on: there is a call to turn it for some seconds, and none to stop it (the maker's API, 2026-12-24).
        # Never force it on the dock: on 2026-11-06 doing so for ~15 min ended in error 21004 (lidar fault).
        last = 0.0
        while not self.closed.is_set():
            if self._torch and self._torch_at < self._tof_at + TOF_LIGHT_S < time.monotonic():
                try:
                    self.set_light("front", self._torch)  # it went out after the depth camera was read
                except grpc.RpcError:
                    pass
            _, status = self.get("status")
            on_dock = status is None or status["power"] in ON_DOCK
            scan_t, _ = self.get("scan")
            now = time.time()
            if (self.store.viewers["page"] > 0 or self.store.viewers[TAB] > 0) and not on_dock \
                    and not self._resting() and (now - last > 4 or now - scan_t > 1):
                try:
                    self.stub.ActivateLaserScan(pb2.ActivateLaserScanRequest(duration_sec=10), timeout=2)
                    last = now
                except grpc.RpcError:
                    pass
            self.closed.wait(0.5)

    # ---------- manual control ----------
    def set_velocity(self, v: float, w: float) -> None:
        if self.foreign:
            self.foreign.driving()
        req = pb2.SetRobotVelocityRequest(linear=v / MAX_LINEAR, angular=w / MAX_ANGULAR)
        if not self.stub.SetRobotVelocity(req, timeout=1).result.success:
            self.stub.SetManualControlEnabled(pb2.SetManualControlEnabledRequest(enable=True), timeout=1)
            self.stub.SetRobotVelocity(req, timeout=1)

    def release(self) -> None:
        self.stub.SetRobotVelocity(pb2.SetRobotVelocityRequest(linear=0, angular=0), timeout=1)
        self.stub.SetManualControlEnabled(pb2.SetManualControlEnabledRequest(enable=False), timeout=1)

    # ---------- commands ----------
    def _start(self, command, cancel_all: bool = True) -> CommandResult:
        if self.foreign:
            self.foreign.starting()
        try:
            resp = self.stub.StartCommand(pb2.StartCommandRequest(command=command, cancel_all=cancel_all), timeout=3)
        except Exception:  # no answer: it may run all the same, and is ours if it does (foreign.py)
            if self.foreign:
                self.foreign.unanswered()
            raise
        if self.foreign:
            self.foreign.issued(resp.command_id)
        r = resp.result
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
        if self.foreign:
            self.foreign.driving()
        r = self.stub.SetManualControlEnabled(pb2.SetManualControlEnabledRequest(enable=True), timeout=15).result
        if self.foreign:  # the call returns only once the robot is off the dock
            self.foreign.driving()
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
        # Said alongside whatever the robot does: it neither cancels its command nor waits for it.
        return self._start(pb2.Command(speak_command=pb2.SpeakCommand(text=text)), cancel_all=False)

    def actions(self) -> list[dict]:
        return [{"name": "chime", "line": "play a chime n times (1 to 3), to be noticed",
                 "params": {"n": {"type": "integer", "minimum": 1, "maximum": 3}}}]

    def do_action(self, name: str, args: dict) -> CommandResult:
        if name != "chime":
            raise NotSupported(name)
        have = self.stub.GetSoundList(pb2.GetRequest(metadata=pb2.Metadata(cursor=0)), timeout=5).sounds
        sound = next((s.id for s in have if s.name == CHIME), None)
        if sound is None:  # kept on the robot from then on
            added = self.stub.AddSound(pb2.AddSoundRequest(name=CHIME, data=chime()), timeout=10)
            if not added.result.success:
                return CommandResult(ok=False, code=added.result.error_code)
            sound = added.sound_id
        for _ in range(max(1, min(3, int(args.get("n", 1))))):
            r = self.stub.PlaySound(pb2.PlaySoundRequest(sound_id=sound), timeout=5).result
            if not r.success:
                return CommandResult(ok=False, code=r.error_code)
            time.sleep(CHIME_S + 0.2)
        return CommandResult(ok=True)

    def move_shelf(self, shelf_id: str, location_id: str) -> CommandResult:
        # Without undock_on_destination the robot stops at the place with the shelf still on board (2026-11-09);
        # the SDK's move_shelf leaves it unset.
        return self._start(pb2.Command(move_shelf_command=pb2.MoveShelfCommand(
            target_shelf_id=shelf_id, destination_location_id=location_id, undock_on_destination=True)))

    def return_shelf(self, shelf_id: str) -> CommandResult:
        return self._start(pb2.Command(return_shelf_command=pb2.ReturnShelfCommand(target_shelf_id=shelf_id)))

    def put_down_shelf(self, shelf_id: str) -> CommandResult:
        return self._start(pb2.Command(undock_shelf_command=pb2.UndockShelfCommand(target_shelf_id=shelf_id)))

    def relocalize(self) -> CommandResult:
        return self._start(pb2.Command(localize_command=pb2.LocalizeCommand()))

    def volume(self) -> int:
        return self.stub.GetSpeakerVolume(pb2.GetRequest(), timeout=2).volume

    def set_volume(self, volume: int) -> None:
        self.stub.SetSpeakerVolume(pb2.SetSpeakerVolumeRequest(volume=volume), timeout=2)

    def set_light(self, which: str, intensity: int) -> None:
        if which == "front":
            if intensity:  # set sooner, it would go out again
                self.closed.wait(max(0.0, self._tof_at + TOF_LIGHT_S - time.monotonic()))
            self._torch, self._torch_at = intensity, time.monotonic()
            self.stub.SetFrontTorchIntensity(pb2.SetFrontTorchIntensityRequest(intensity=intensity), timeout=2)
        else:
            self.stub.SetBackTorchIntensity(pb2.SetBackTorchIntensityRequest(intensity=intensity), timeout=2)

    # ---------- static data ----------
    def map_id(self) -> str | None:
        return self.stub.GetCurrentMapId(pb2.GetRequest(), timeout=3).id or None

    def map(self) -> MapData | None:
        r = self.stub.GetPngMap(pb2.GetRequest(), timeout=5)
        m = r.map
        rgb = np.asarray(Image.open(io.BytesIO(m.data)).convert("RGB"), dtype=np.int32)
        nearest = np.argmin(((rgb[:, :, None, :] - PALETTE[None, None]) ** 2).sum(-1), axis=2)
        return MapData(map_id=self.map_id() or m.name, png=m.data, occupancy=nearest.astype(np.uint8),
                       resolution=m.resolution, origin_x=m.origin.x, origin_y=m.origin.y,
                       version=str(r.metadata.cursor))

    def map_version(self) -> str | None:
        # The map's cursor stays put until the map is drawn again (60 kB a call, checked every half minute).
        return str(self.stub.GetPngMap(pb2.GetRequest(), timeout=5).metadata.cursor)

    def places_version(self) -> str | None:
        # The digest call is the light one (no poses); its cursor moves whenever places are added, moved or removed.
        return str(self.stub.GetLocationsDigest(pb2.GetRequest(), timeout=3).metadata.cursor)

    def locations(self) -> list[Place]:
        return [Place(id=l.id, name=l.name, x=l.pose.x, y=l.pose.y, theta=l.pose.theta)
                for l in self.stub.GetLocations(pb2.GetRequest(), timeout=3).locations]

    def shelves(self) -> list[ShelfInfo]:
        return [ShelfInfo(id=s.id, name=s.name, x=s.pose.x, y=s.pose.y, home=s.home_location_id,
                          size=(s.size.width, s.size.depth, s.size.height), theta=s.pose.theta)
                for s in self.stub.GetShelves(pb2.GetRequest(), timeout=3).shelves]

    def depth_camera(self) -> DepthCamera | None:
        """The ToF camera: on a Kachaka Pro (2026-11-11) 160 x 120 at 10 a second, 4 cm up at the front and looking
        ahead and 45° up, at what stands in front rather than the floor. It sends nothing on the charger, and its
        calibration cannot be read there either: this raises until it can."""
        if self._depth is None:
            if not self._tree:  # the robot was out of reach when the cockpit started (2026-11-20: a run's depth
                self._read_mounting()  # frames were kept without their calibration, and no point cloud made)
            R, t = pose_in_base(self._tree, "tof_camera")
            ci = self.stub.GetTofCameraRosCameraInfo(pb2.GetRequest(), timeout=3).camera_info
            if not ci.width:
                raise RuntimeError("no ToF calibration yet")
            self._depth = DepthCamera(Intrinsics(width=ci.width, height=ci.height, K=list(ci.K), D=list(ci.D)),
                                      np.asarray(R, dtype=float), np.asarray(t, dtype=float))
        return self._depth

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
