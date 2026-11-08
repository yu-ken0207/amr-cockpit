"""Wire protocol between the cockpit server and the browser.

This file is the single source of truth. `schema/protocol.schema.json` and
`web/src/api/protocol.gen.ts` are generated from it:

    python -m amr_cockpit.protocol > schema/protocol.schema.json
    (cd web && npm run gen:protocol)

Bump PROTOCOL_VERSION on any breaking change.
"""
from __future__ import annotations

import json
from typing import Annotated, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

PROTOCOL_VERSION = 1

Vec2 = tuple[float, float]
Pose = tuple[float, float, float]  # x, y (m), yaw (rad), map frame
LocalizedText = dict[str, str]  # language tag -> text, e.g. {"en": ..., "ja": ..., "zh-TW": ...}


class Model(BaseModel):
    # Fields with defaults are always sent, so the schema marks them required.
    model_config = ConfigDict(extra="forbid", json_schema_serialization_defaults_required=True)


# ---------- notes: short machine-readable explanations the UI translates ----------

NoteCode = Literal[
    "on_dock", "command_running", "robot_error", "carrying_shelf", "scan_stale",
    "obstacle_slow", "obstacle_stop", "zone_inside", "zone_slow", "zone_stop", "nav_zone_stop", "send_failed",
    "retrace_running", "retrace_cancelled", "retrace_done", "retrace_arrived", "retrace_no_charge",
    "retrace_stale", "retrace_obstacle", "retrace_off_path",
    "retrace_not_departed", "retrace_no_odom", "retrace_turned", "retrace_drifted", "retrace_too_far",
    "retrace_at_dock", "goal_in_zone", "not_supported", "not_owner", "route_failed", "route_blocked", "route_stuck",
    "no_route", "estop_active",
]


class Note(Model):
    code: NoteCode
    params: dict[str, Union[int, float, str]] = {}


# ---------- robot description ----------

Feature = Literal[
    "map", "navigation", "docking", "retrace_dock", "shelves", "speech", "volume",
    "depth_camera", "object_detection", "lights_front", "lights_back", "battery",
]


class Footprint(Model):
    """Body outline in base_link (x forward, y left), meters."""
    x0: float
    x1: float
    y0: float
    y1: float


class CameraSpec(Model):
    """Where a camera sits and where it looks, in base_link (x forward, y left, z up; m and rad). The angles turn
    the robot's forward axis into the optical axis in ROS order, R = Rz(yaw) Ry(pitch) Rx(roll): yaw is
    positive to the left (pi looks backwards), positive pitch tilts the camera down, roll turns the image."""
    id: str
    role: Literal["front", "back"]
    x: float
    y: float
    z: float  # lens height above the floor
    yaw: float
    pitch: float
    roll: float


class Capabilities(Model):
    footprint: Footprint
    max_linear: float  # m/s
    max_angular: float  # rad/s
    nav_speed: float  # typical autonomous speed, for arrival estimates (m/s)
    lidar: bool
    rear_blind_spot: bool  # lidar cannot see straight behind; reversing is limited to the path just driven
    cameras: list[CameraSpec]
    features: list[Feature]


class RobotInfo(Model):
    name: str
    adapter: str
    capabilities: Capabilities


# ---------- live state ----------

Power = Literal["charging", "full", "discharging", "unknown"]


class RobotError(Model):
    code: int
    texts: LocalizedText


class Status(Model):
    battery: int | None
    power: Power
    command: str | None  # the robot's own command in progress, if any
    manual: bool
    shelf: str | None  # shelf being carried
    errors: list[RobotError]


class Retrace(Model):
    active: bool
    ready: bool
    reason: Note | None


class TeleopState(Model):
    owner: str | None
    max_v: float
    max_w: float
    sent: Vec2  # velocity actually sent after safety limits (m/s, rad/s)
    scale: float  # 1 = not limited, 0 = stopped by safety
    note: Note | None
    dock: list[Vec2]  # remembered dock outline (base_link), it may be invisible to the lidar
    retrace: Retrace
    zone_alert: Note | None


class Detection(Model):
    label: Literal["person", "shelf", "charger", "door", "object"]
    score: float
    dist: float  # m, 0 when unknown
    camera: str
    x: float  # box in camera image pixels
    y: float
    w: float
    h: float


class Odom(Model):
    v: float
    w: float


class RouteProgress(Model):
    """A route the cockpit is driving the robot along, one leg at a time."""
    name: str
    kind: Literal["point", "place", "home"]  # how it ends: at a point, at a saved place, docked
    leg: int  # 1-based
    legs: int
    goal: Vec2
    corners: list[Vec2]


class AutoHome(Model):
    state: Literal["off", "idle", "waiting", "sent"]
    reason: Literal["command_running", "idle_wait", "sent", "failed"] | None = None
    seconds: int | None = None
    threshold: int


class Lights(Model):
    front: int | None = None  # 0-255, None = not set by this server yet
    back: int | None = None


class EStop(Model):
    """Emergency stop, latched: nothing moves until someone releases it."""
    by: str  # client id of whoever pressed it
    since: float  # unix time


class HelloMsg(Model):
    t: Literal["hello"] = "hello"
    protocol: int
    you: str
    robot: RobotInfo


class StateMsg(Model):
    t: Literal["state"] = "state"
    status: Status | None
    teleop: TeleopState
    scan: list[Vec2]  # base_link, meters
    blind: list[Vec2]  # what stands in the lidar blind spot: points seen lately and walls on the map
    clearance: float | None  # body to nearest obstacle (m)
    odom: Odom | None
    detection: list[Detection]
    fps: dict[str, float]
    frame_ms: dict[str, int]  # per camera: how old frames are when they reach the server (ms); missing if unknown
    link_errors: dict[str, str]
    pose: Pose | None
    map_id: str | None
    zones_rev: int
    autohome: AutoHome
    lights: Lights
    route: RouteProgress | None
    route_alert: Note | None
    estop: EStop | None


CommandKind = Literal[
    "depart", "home", "cancel", "retrace", "goto", "goto_pose", "speak", "photo",
    "move_shelf", "return_shelf", "lights", "volume",
]


class CommandError(Model):
    code: int | None = None  # robot error code
    texts: LocalizedText = {}  # the robot's own explanation, by language
    note: Note | None = None  # a reason from the cockpit itself
    detail: str = ""  # technical detail for logs


class ResultMsg(Model):
    t: Literal["result"] = "result"
    what: CommandKind
    ok: bool
    error: CommandError | None = None
    path: str | None = None


class PongMsg(Model):
    t: Literal["pong"] = "pong"
    ts: float


ServerMsg = Annotated[Union[HelloMsg, StateMsg, ResultMsg, PongMsg], Field(discriminator="t")]


# ---------- client -> server ----------

class EStopMsg(Model):
    """Anyone may press it, also without control."""
    t: Literal["estop"]


class EStopReleaseMsg(Model):
    t: Literal["estop_release"]


class TakeMsg(Model):
    t: Literal["take"]


class DropMsg(Model):
    t: Literal["drop"]


class PingMsg(Model):
    t: Literal["ping"]
    ts: float


class KeysMsg(Model):
    t: Literal["keys"]
    up: bool = False
    down: bool = False
    left: bool = False
    right: bool = False


class SpeedMsg(Model):
    t: Literal["speed"]
    v: float = Field(ge=0, le=5)
    w: float = Field(ge=0, le=10)


class TofMsg(Model):
    t: Literal["tof"]
    on: bool


class DepartMsg(Model):
    t: Literal["depart"]


class HomeMsg(Model):
    t: Literal["home"]


class CancelMsg(Model):
    t: Literal["cancel"]


class RetraceMsg(Model):
    t: Literal["retrace"]


class CancelRetraceMsg(Model):
    t: Literal["cancel_retrace"]


class PhotoMsg(Model):
    t: Literal["photo"]


class GotoMsg(Model):
    t: Literal["goto"]
    id: str = Field(min_length=1, max_length=200)


class GotoPoseMsg(Model):
    """Drive to a point on the map. The server plans the route around walls and keep-out zones."""
    t: Literal["goto_pose"]
    x: float
    y: float
    yaw: float | None = None  # heading at the end; None faces the way it came
    name: str = Field(default="", max_length=200)  # shown while driving; empty lets the page pick a word


class SpeakMsg(Model):
    t: Literal["speak"]
    text: str = Field(min_length=1, max_length=200)


class VolumeMsg(Model):
    t: Literal["volume"]
    v: int = Field(ge=0, le=10)


class MoveShelfMsg(Model):
    t: Literal["move_shelf"]
    shelf: str = Field(min_length=1, max_length=200)
    location: str = Field(min_length=1, max_length=200)


class ReturnShelfMsg(Model):
    t: Literal["return_shelf"]
    shelf: str = Field(min_length=1, max_length=200)


class LightsMsg(Model):
    t: Literal["lights"]
    which: Literal["front", "back"]
    intensity: int = Field(ge=0, le=255)


ClientMsg = Annotated[Union[
    EStopMsg, EStopReleaseMsg, TakeMsg, DropMsg, PingMsg, KeysMsg, SpeedMsg, TofMsg, DepartMsg, HomeMsg, CancelMsg, RetraceMsg,
    CancelRetraceMsg, PhotoMsg, GotoMsg, GotoPoseMsg, SpeakMsg, VolumeMsg, MoveShelfMsg, ReturnShelfMsg,
    LightsMsg,
], Field(discriminator="t")]

client_msg = TypeAdapter(ClientMsg)


# ---------- REST ----------

class SessionInfo(Model):
    authorized: bool
    login_available: bool


class LoginRequest(Model):
    token: str = Field(max_length=500)


class MapInfo(Model):
    map_id: str
    width: int
    height: int
    resolution: float
    origin_x: float
    origin_y: float
    image: str  # base64 PNG for display
    occupancy: str  # base64 of width*height bytes, row 0 = top row of the image; 0 free, 1 occupied, 2 unknown


class Location(Model):
    id: str
    name: str
    x: float
    y: float
    theta: float


class Shelf(Model):
    id: str
    name: str
    x: float
    y: float
    home: str
    size: tuple[float, float, float]  # width, depth, height (m)


class CameraInfo(Model):
    width: int
    height: int
    K: list[float]
    D: list[float]


class Zone(Model):
    """Keep-out rectangle in the map frame (m)."""
    id: str = Field(min_length=1, max_length=64)
    x1: float
    y1: float
    x2: float
    y2: float


class ZonesDoc(Model):
    map_id: str | None
    rev: int
    zones: list[Zone]


class ZonesUpdate(Model):
    zones: list[Zone] = Field(max_length=200)


class VolumeInfo(Model):
    volume: int


class RouteRequest(Model):
    """Plan from where the robot is now, for a preview."""
    x: float
    y: float
    reach: bool = False  # the robot's own command does the last bit (a saved place, the dock)


class RoutePlan(Model):
    points: list[Vec2]  # from the robot to the goal
    length: float  # m


class Protocol(Model):
    """Root used only to generate the schema; lists every message and REST body."""
    protocol_version: Literal[1]
    server: ServerMsg
    client: ClientMsg
    session: SessionInfo
    login: LoginRequest
    robot: RobotInfo
    map: MapInfo
    location: Location
    shelf: Shelf
    camera_info: CameraInfo
    zones: ZonesDoc
    zones_update: ZonesUpdate
    volume: VolumeInfo
    route_request: RouteRequest
    route_plan: RoutePlan


def json_schema() -> dict:
    return Protocol.model_json_schema(mode="serialization")


if __name__ == "__main__":
    print(json.dumps(json_schema(), indent=2, ensure_ascii=False))
