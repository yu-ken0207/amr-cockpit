"""What a robot adapter provides. Implement this to drive a new kind of robot.

Data comes in through `put()` from the adapter's own threads and is read with `get(name)`:

    "status"     dict: battery (int|None), power ("charging"|"full"|"discharging"|"unknown"),
                 command (str|None), manual (bool), shelf (str|None),
                 errors ([{"code": int, "texts": {lang: text}}]),
                 optionally remaining (float, m): how far the robot's own navigation still has to drive
    "scan"       np.ndarray Nx2, lidar points in base_link (x forward, y left), meters
    "odom"       {"pose": (x, y, yaw) in the odometry frame, "v": m/s, "w": rad/s}
    "imu"        float, rad/s: how fast the body turns (left positive) by a gyroscope, if it has one; only while
                 watched (viewers["imu"] > 0)
    "pose"       (x, y, yaw) in the map frame
    <camera id>  JPEG bytes
    "detection"  [{"label", "score", "dist", "camera", "x", "y", "w", "h"}]
    "tof"        {"w": int, "h": int, "data": bytes of uint16 little-endian depth in mm}

Commands that the robot cannot do raise NotSupported; list what it can do in `features`.
"""
from __future__ import annotations

import threading
import time
from abc import ABC, abstractmethod
from collections import Counter, deque
from dataclasses import dataclass, field

import numpy as np

from ..protocol import Feature
from ..safety import Body, DockSpec, LidarSpec


class NotSupported(Exception):
    pass


@dataclass(frozen=True)
class Camera:
    """A camera and where it sits, in base_link (x forward, y left, z up; m and rad), as in protocol.CameraSpec.
    The page uses the mounting to draw the predicted path and to find the floor point under a click."""
    id: str
    role: str  # "front" | "back": where the page shows it
    x: float
    z: float  # lens height above the floor
    y: float = 0.0
    yaw: float = 0.0  # math.pi for a camera looking backwards
    pitch: float = 0.0  # positive tilts it down
    roll: float = 0.0
    on_demand: bool = False  # only stream while someone is watching (viewers[id] > 0)
    quiet: bool = False  # streaming it leaves a robot at rest on its charger at rest (nothing starts turning)


@dataclass
class CommandResult:
    ok: bool
    code: int = 0  # robot-specific error code, 0 when unknown
    detail: str = ""


@dataclass
class MapData:
    map_id: str
    png: bytes  # for display
    occupancy: np.ndarray  # uint8 [rows, cols], row 0 = top of the image; 0 free, 1 occupied, 2 unknown
    resolution: float
    origin_x: float  # map coordinates of the bottom-left corner
    origin_y: float
    version: str | None = None  # changes when the map is drawn again under the same id (None: the robot cannot say)


@dataclass
class Place:
    id: str
    name: str
    x: float
    y: float
    theta: float


@dataclass
class ShelfInfo:
    id: str
    name: str
    x: float
    y: float
    home: str  # the saved place it returns to
    size: tuple[float, float, float]  # width (across the robot carrying it), depth, height
    theta: float = 0.0


@dataclass
class Intrinsics:
    width: int
    height: int
    K: list[float]
    D: list[float]


@dataclass
class DepthCamera:
    """A depth (ToF) camera: its intrinsics, and where it sits: base_link from camera, rotation R (3 x 3, its
    optical frame: z along the view, x right, y down) and translation t (m)."""
    intrinsics: Intrinsics
    R: np.ndarray
    t: np.ndarray


TAB = "tab"  # the watcher an open page is
WAKE_S = 6.0  # resting sensors send again within this


@dataclass
class StreamStore:
    """Thread-safe 'latest value' store with frame-rate tracking, and how old frames are when they arrive."""
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    _latest: dict = field(default_factory=dict, repr=False)
    _kept: dict = field(default_factory=dict, repr=False)  # the last value of those dropped
    _times: dict = field(default_factory=dict, repr=False)
    _ages: dict = field(default_factory=dict, repr=False)
    errors: dict = field(default_factory=dict)
    viewers: Counter = field(default_factory=Counter)
    _waiting: dict = field(default_factory=dict, repr=False)  # name -> [(event loop, asyncio.Event)]

    def put(self, name: str, value, taken: float | None = None) -> None:
        """`taken`: when the source captured it (unix seconds), if known."""
        now = time.time()
        with self._lock:
            self._latest[name] = (now, value)
            self._times.setdefault(name, deque(maxlen=20)).append(now)
            if taken is not None:
                self._ages.setdefault(name, deque(maxlen=20)).append(now - taken)
            self.errors.pop(name, None)
            waiting = list(self._waiting.get(name, ()))
        for loop, event in waiting:  # a camera stream sends the frame the moment it arrives
            try:
                loop.call_soon_threadsafe(event.set)
            except RuntimeError:  # its loop is closed (a stream that never got to say goodbye): forget it
                self.unwait(name, event)

    def waiter(self, name: str, loop, event) -> None:
        """Have `event` set (on `loop`) whenever a new value for `name` arrives; `unwait` stops it."""
        with self._lock:
            self._waiting.setdefault(name, []).append((loop, event))

    def unwait(self, name: str, event) -> None:
        with self._lock:
            self._waiting[name] = [w for w in self._waiting.get(name, []) if w[1] is not event]

    def get(self, name: str) -> tuple[float, object]:
        with self._lock:
            return self._latest.get(name, (0.0, None))

    def last(self, name: str) -> tuple[float, object]:
        """The latest value, or the last one there was before it was dropped."""
        with self._lock:
            return self._latest.get(name) or self._kept.get(name, (0.0, None))

    def fps(self, name: str) -> float:
        with self._lock:
            ts = self._times.get(name)
            if not ts or len(ts) < 2 or time.time() - ts[-1] > 2:
                return 0.0
            return (len(ts) - 1) / (ts[-1] - ts[0])

    def age(self, name: str) -> float | None:
        """How old recent frames were when they arrived (s, median), or None when unknown. Clocks that disagree
        show up as negative or very large ages: those count as unknown rather than as a wrong number."""
        with self._lock:
            ts, ages = self._times.get(name), self._ages.get(name)
            if not ts or not ages or time.time() - ts[-1] > 2:
                return None
            mid = sorted(ages)[len(ages) // 2]
        return mid if 0 <= mid <= 5 else None

    def set_error(self, name: str, text: str) -> None:
        with self._lock:
            self.errors[name] = text

    def watch(self, name: str, delta: int) -> None:
        with self._lock:
            self.viewers[name] += delta

    def watched(self, but: frozenset[str] | set[str] = frozenset()) -> bool:
        """Whether anything is watching, other than those in `but`: a camera stream, a patrol. An open page alone is not
        (TAB): it asks for the streams it shows."""
        with self._lock:
            return any(n > 0 for k, n in self.viewers.items() if k != TAB and k not in but)

    def drop(self, name: str) -> None:
        """Forget the latest value of `name`, as if none had come: for a source that stops sending on purpose."""
        with self._lock:
            if (last := self._latest.pop(name, None)) is not None:
                self._kept[name] = last
            self._times.pop(name, None)
            self._ages.pop(name, None)


class RobotAdapter(ABC):
    kind: str = "robot"  # adapter id, e.g. "kachaka"
    name: str = "Robot"  # shown in the UI
    body: Body
    lidar: LidarSpec | None = None
    dock: DockSpec | None = None
    cameras: tuple[Camera, ...] = ()
    max_linear: float = 0.3
    max_angular: float = 1.0
    nav_speed: float = 0.3
    features: frozenset[Feature] = frozenset()
    # Notices commands and manual control that are not this cockpit's (foreign.py), on robots that others can
    # command too; None where nobody else can.
    foreign = None
    rest_on_dock = False  # stop reading the sensors while nothing needs them, on the charger or standing (adapters/kachaka.py)
    rested_at = 0.0  # when the sensors were last resting (time.time())

    def __init__(self) -> None:
        self.store = StreamStore()
        self.closed = threading.Event()  # set by close(): the threads start() began end

    # data
    def get(self, name: str):
        return self.store.get(name)

    def fps(self, name: str) -> float:
        return self.store.fps(name)

    def frame_age(self, name: str) -> float | None:
        return self.store.age(name)

    @abstractmethod
    def start(self) -> None:
        """Start background threads that fill the store."""

    def at_rest(self) -> bool:
        """Nothing to do, so that its sensors may rest (`rest_on_dock`), whoever looks at a camera."""
        return self.may_rest(but={c.id for c in self.cameras} | {"tof"})

    def left_alone(self) -> bool:
        """Off its charger: whether it has stood a while with nobody and nothing about to use it. The cockpit, which
        knows, puts its own here (server.py); without one the sensors only rest on the charger."""
        return False

    def may_rest(self, but: set[str]) -> bool:
        """Whether the sensors may rest, whatever watches the streams in `but`."""
        if not self.rest_on_dock or self.store.watched(but=but):
            return False
        _, status = self.get("status")
        if status is None or status["command"] is not None:
            return False
        if status["power"] not in ("charging", "full") and not (status["power"] == "discharging" and self.left_alone()):
            return False
        self.rested_at = time.time()
        return True

    def waking(self) -> bool:
        """The sensors rested a moment ago: their first values are still on the way."""
        return time.time() - self.rested_at < WAKE_S

    def fresh(self, camera: str, max_age: float = 2.0, wait: float = 5.0) -> tuple[float, bytes | None]:
        """A camera's picture (when, JPEG) no older than `max_age`: one that rests, or sends only while watched, is watched
        until it has sent one."""
        t0 = time.time()
        t, jpg = self.get(camera)
        if jpg is None or t0 - t > max_age:
            self.store.watch(camera, +1)
            try:
                while self.get(camera)[0] <= t0 and time.time() - t0 < wait and not self.closed.is_set():
                    time.sleep(0.05)
            finally:
                self.store.watch(camera, -1)
            t, jpg = self.get(camera)
        return (t, jpg) if jpg is not None and time.time() - t <= max_age else (t, None)

    def close(self) -> None:
        """End the threads start() began, within a round of theirs (the server's shutdown, and tests)."""
        self.closed.set()

    # manual control
    @abstractmethod
    def set_velocity(self, v: float, w: float) -> None:
        """Drive at v (m/s) and w (rad/s). Called about 20 times a second while driving."""

    @abstractmethod
    def release(self) -> None:
        """Stop and hand control back to the robot's own software."""

    # robot commands (return when the command was accepted, not when it finished)
    def depart_dock(self) -> CommandResult:
        raise NotSupported

    def return_home(self) -> CommandResult:
        raise NotSupported

    def cancel(self) -> CommandResult:
        raise NotSupported

    def move_to_location(self, location_id: str) -> CommandResult:
        raise NotSupported

    def move_to_pose(self, x: float, y: float, yaw: float) -> CommandResult:
        raise NotSupported

    def speak(self, text: str) -> CommandResult:
        raise NotSupported

    def move_shelf(self, shelf_id: str, location_id: str) -> CommandResult:
        """Carry a shelf to a saved place and set it down there; picks it up first if it is not on board."""
        raise NotSupported

    def return_shelf(self, shelf_id: str) -> CommandResult:
        """Carry a shelf to its home and set it down; picks it up first if it is not on board."""
        raise NotSupported

    def put_down_shelf(self, shelf_id: str) -> CommandResult:
        """Set the shelf on board down where the robot stands (feature "put_down")."""
        raise NotSupported

    def relocalize(self) -> CommandResult:
        """Find itself on the map again from what it sees around it (feature "relocalize")."""
        raise NotSupported

    def volume(self) -> int:
        raise NotSupported

    def set_volume(self, volume: int) -> None:
        raise NotSupported

    def set_light(self, which: str, intensity: int) -> None:
        raise NotSupported

    # static-ish data
    def map_id(self) -> str | None:
        """Cheap check whether the map changed; the server polls it every few seconds."""
        return None

    def map(self) -> MapData | None:
        return None

    def map_version(self) -> str | None:
        """What changes when the map is drawn again under the same id (a Kachaka keeps the id when its map is
        updated in the app); None if the robot cannot say. The server checks it now and then."""
        return None

    def places_version(self) -> str | None:
        """Something that changes whenever the saved places change, for keeping in step; None if unknown."""
        return None

    def locations(self) -> list[Place]:
        return []

    def shelves(self) -> list[ShelfInfo]:
        return []

    def depth_camera(self) -> DepthCamera | None:
        """The depth camera, when the robot has one ("depth_camera") and says how it is calibrated; raises while it
        cannot say yet."""
        return None

    def camera_info(self, camera_id: str) -> Intrinsics | None:
        return None

    def error_texts(self, code: int) -> dict[str, str]:
        """Human-readable text for a robot error code, by language."""
        return {}

    def actions(self) -> list[dict]:
        """This robot's own actions for the assistant (docs/assistant.md, What it can do), beyond what every robot
        and its features give: each {"name": "sit", "line": "sit down where it is", "params": {<JSON Schema
        properties>}}. Done with `do_action`."""
        return []

    def do_action(self, name: str, args: dict) -> CommandResult:
        """Do one of `actions()`, waiting until it is over."""
        raise NotSupported(name)
