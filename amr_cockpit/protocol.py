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


HHMM = r"^([01]\d|2[0-3]):[0-5]\d$"


# ---------- notes: short machine-readable explanations the UI translates ----------

NoteCode = Literal[
    "on_dock", "command_running", "robot_error", "carrying_shelf", "scan_stale", "waking",
    "obstacle_slow", "obstacle_stop", "zone_inside", "zone_slow", "zone_stop", "nav_zone_stop", "send_failed",
    "retrace_running", "retrace_cancelled", "retrace_done", "retrace_arrived", "retrace_no_charge",
    "retrace_stale", "retrace_obstacle", "retrace_off_path",
    "retrace_not_departed", "retrace_no_odom", "retrace_turned", "retrace_drifted", "retrace_too_far",
    "retrace_at_dock", "goal_in_zone", "goal_after_hours", "not_supported", "not_owner", "not_allowed", "route_failed", "route_blocked", "route_stuck",
    "dock_failed",
    "no_route", "estop_active", "shelf_other", "shelf_place", "shelf_not_docked", "shelf_not_set_down", "shelf_under",
    # patrols
    "place_missing", "patrol_skipped", "patrol_ended", "patrol_driver", "patrol_running", "battery_low",
    "server_restart", "home_failed", "no_frame", "trial_needed", "someone_driving", "server_down", "robot_unreachable", "wrong_map",
    "robot_on_its_own",  # the robot's onboard agent has it: the cockpit sends it nothing (docs/onboard.md)
    "cockpit_back",  # the robot's agent handed it back to the cockpit
    "spin_running", "spin_done", "spin_blocked", "spin_cancelled", "spin_estop", "spin_busy", "spin_robot_error",
    "spin_stale", "follow_running", "follow_done", "follow_blocked", "follow_cancelled", "follow_estop", "follow_busy",
    "follow_robot_error", "follow_stale", "follow_off", "capture_running", "capture_stopped", "capture_taken_over", "capture_failed", "capture_nothing",
    "unknown_route", "other_map", "unknown_plan", "no_map", "not_docked", "no_model",
    "follow_me_running", "follow_me_unavailable",  # following a person (follow_me.py)
    "find_running", "no_agent", "find_nowhere",  # looking for something (finder.py)
    "delivery_running", "not_waiting",  # bringing something to someone (delivery.py)
    "guide_running", "guide_unavailable",  # showing someone the way (guide.py)
    "no_twin", "runs_missing", "routes_differ", "comparing", "maps_apart",  # comparing the twin's runs (sim2real.py)
    "twin_not_set", "twin_start_failed", "twin_other_map", "twin_no_pose", "twin_not_placed",  # dry runs (dry_run.py)
    "dry_run_running", "dry_run_cancelled", "dry_run_timeout", "dry_run_outside", "dry_run_failed",
    "dry_run_not_started", "dry_run_short", "dry_run_stops", "dry_run_twin_no_route", "unknown_place",
    "nothing_to_drive",
    "sentry_running", "sentry_making_way", "sentry_guarding", "sentry_off", "sentry_nowhere", "sentry_bad_until",  # the sentry (sentry.py)
    "guard_running", "guard_off", "guard_no_map", "guard_unreachable", "guard_bad_spot", "guard_bad_until",  # guard.py
]


class Note(Model):
    code: NoteCode
    params: dict[str, Union[int, float, str]] = {}


# ---------- robot description ----------

Feature = Literal[
    "map", "navigation", "docking", "retrace_dock", "shelves", "speech", "volume",
    "depth_camera", "object_detection", "lights_front", "lights_back", "battery", "put_down", "relocalize",
    "follow",  # the cockpit's: it can follow a person (lidar, a front camera and a person detector)
    "cute",  # the cockpit's: cute mode (likewise)
    "guide",  # the cockpit's: it can show someone the way (likewise, and something that sees behind it)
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
    quiet: bool = False  # it can be streamed from a robot at rest (StateMsg.at_rest) without waking it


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
    remaining: float | None = None  # m the robot's own navigation still has to drive, when it says (Nav2 does)


class Retrace(Model):
    active: bool
    ready: bool
    reason: Note | None


class TeleopState(Model):
    owner: str | None
    owner_name: str = ""  # their account's name, if they signed in with one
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
    kind: Literal["point", "place", "home", "shelf"]  # how it ends: at a point, at a saved place, docked, shelf set down
    leg: int  # 1-based
    legs: int
    goal: Vec2
    corners: list[Vec2]


class PatrolStopState(Model):
    id: str
    name: str
    x: float  # where it is (a saved place: where the robot keeps it)
    y: float
    state: Literal["pending", "driving", "here", "reached", "skipped"]
    note: Note | None = None  # why it was skipped


class PatrolLive(Model):
    """The patrol being driven right now."""
    run: str
    route: str
    name: str
    trial: bool  # the route has not had a full trial run yet: this run is one
    trigger: Literal["manual", "schedule"]
    # looking: a closer look; covering: at a look point (patrol-v2.md)
    phase: Literal["driving", "at_stop", "paused", "going_home", "looking", "covering"]
    index: int  # current stop (0-based); equals the number of stops while going home
    stops: list[PatrolStopState]
    started: float
    paused: Note | None = None  # why it is paused
    findings: int = 0  # people, stuck and detours noticed so far (corridor obstacles are judged at the end)


class AutoHome(Model):
    state: Literal["off", "idle", "waiting", "sent"]
    reason: Literal["command_running", "idle_wait", "sent", "failed"] | None = None
    seconds: int | None = None
    threshold: int
    away_in: int | None = None  # off its dock with nothing driving it: in this many seconds it goes home by itself
    stay_until: float | None = None  # asked to stay where it stands: until then it does not (low battery still does)


class Lights(Model):
    front: int | None = None  # 0-255, None = not set by this server yet
    back: int | None = None


class EStop(Model):
    """Emergency stop, latched: nothing moves until someone releases it."""
    by: str  # client id of whoever pressed it
    since: float  # unix time


Role = Literal["viewer", "operator", "admin"]  # watches; runs the robot too; sets it up too (access.py)


class User(Model):
    name: str  # of the account; empty: signed in with the token, or on a network that needs no login
    role: Role
    signed_in: bool  # so they can sign out


class IceServer(Model):
    """A STUN or TURN server, for WebRTC video across routers ([webrtc] ice_servers)."""
    urls: list[str]
    username: str | None = None
    credential: str | None = None


class HelloMsg(Model):
    t: Literal["hello"] = "hello"
    protocol: int
    you: str
    user: User
    robot: RobotInfo
    webrtc: bool = False  # cameras can also come over WebRTC (POST /api/webrtc/{camera})
    ice_servers: list[IceServer] = []  # for the page's side of WebRTC, the same as the server's
    assistant: bool = False  # the assistant: a model can plan ([assistant] or Settings › Models)
    voice: bool = False  # ...and they can be said: faster-whisper is installed
    fleet: bool = False  # one of several robots in this cockpit: the page links back to all of them (fleet.py)
    configured: bool = True  # started from a config file; without one the page offers to connect a robot


class PlaceLeftBehind(Model):
    """A place saved on the robot that kept its old coordinates when the map was moved under it: someone drags it to
    `to` in the robot's own app (the dock comes right when the robot next docks)."""
    id: str
    name: str
    at: Vec2  # where it stands now
    to: Vec2  # where it belongs on the moved map
    theta: float  # the heading it belongs with


# ---------- connecting a robot from the page (connect.py) ----------

class AutostartInfo(Model):
    state: Literal["on", "off", "no_linger", "unsupported"]  # no_linger: only once this user logs in
    by_hand: bool  # a service file not written by --install-service is there: the command leaves it alone
    command: str  # run on the server to install it, with the options this cockpit runs with


class SetupInfo(Model):
    configured: bool  # started from a config file
    config_path: str  # where Save writes
    adapter: str  # the robot it runs now
    kachaka_ready: bool  # the kachaka extra is installed
    ros2_ready: bool  # rclpy can be imported (the server runs in a sourced ROS 2 environment)
    networks: list[str]  # this machine's addresses whose /24 a search covers
    autostart: AutostartInfo
    fleet: bool = False  # one of several robots: which robot it is, is set in the config file's [[robots]]


class KachakaFound(Model):
    host: str
    serial: str


class KachakaTryRequest(Model):
    host: str = Field(min_length=1, max_length=253)


class KachakaTry(Model):
    ok: bool
    detail: str | None = None  # bad_address | no_answer
    serial: str | None = None
    version: str | None = None
    picture: str | None = None  # a front camera JPEG, base64


class Ros2Topic(Model):
    name: str
    type: str


class Ros2Camera(Model):
    image: str = Field(min_length=1, max_length=256)
    info: str | None = Field(default=None, max_length=256)  # CameraInfo, for where the floor is in the picture


class Ros2Setup(Model):
    scan: str = Field(min_length=1, max_length=256)
    odom: str = Field(min_length=1, max_length=256)
    cmd_vel: str = Field(default="/cmd_vel", min_length=1, max_length=256)
    map: str = Field(default="/map", min_length=1, max_length=256)
    navigate: str = Field(default="/navigate_to_pose", min_length=1, max_length=256)
    use_sim_time: bool = False
    body: tuple[float, float, float, float] = (-0.3, 0.3, -0.25, 0.25)  # x0, x1, y0, y1 in base_link (m)
    lidar_fov: float = Field(default=360.0, ge=10, le=360)
    front: Ros2Camera | None = None
    back: Ros2Camera | None = None  # the rear camera


class RobotSetup(Model):
    """What Save writes to [robot] and the robot's own table; the server then starts again with it."""
    adapter: Literal["mock", "kachaka", "ros2"]
    name: str | None = Field(default=None, max_length=80)
    kachaka_host: str | None = Field(default=None, max_length=253)
    ros2: Ros2Setup | None = None


class SetupSaved(Model):
    path: str
    restarting: bool


DryRunKind = Literal["point", "place", "home", "patrol"]


class DryRunRequest(Model):
    """Try a movement on the robot's twin first (dry_run.py), from where the real robot stands, the way the real robot
    would be sent. It only tells: nothing is started on the real robot afterwards."""
    kind: DryRunKind
    x: float | None = None  # point: on this map
    y: float | None = None
    yaw: float | None = None
    place: str | None = Field(default=None, max_length=200)  # place: a saved place's id
    route: str | None = Field(default=None, max_length=64)  # patrol: a route's id
    name: str = Field(default="", max_length=200)  # shown while it runs


class DryRunStop(Model):
    name: str
    state: Literal["pending", "reached", "skipped"]
    note: Note | None = None  # why it was skipped
    home: bool = False  # the way home at the end of a patrol
    retried: bool = False  # the twin gave up once on the way and was sent again (dry_run.AGAIN)


class DryRunLive(Model):
    """A dry run, from starting the twin until a while after it ended (or someone put it away)."""
    id: str
    kind: DryRunKind
    name: str
    request: DryRunRequest  # to send the real robot the same way afterwards, if someone wants
    phase: Literal["starting", "placing", "driving", "done"]
    started: float
    ended: float | None = None
    ok: bool | None = None  # got there (a patrol: every stop reached)
    note: Note | None = None  # why not
    seconds: float | None = None  # how long the twin drove
    distance: float = 0.0  # m the twin drove
    retries: int = 0  # legs the twin gave up once and drove on a second try (narrow spots)
    pose: Pose | None = None  # where the twin is, on this map
    trail: list[Vec2] = []  # its way, on this map
    stops: list[DryRunStop] = []  # a patrol's stops on the twin


class TwinFrame(Model):
    """From this robot's map to the twin's (twin_sync.py): the twin is built from an older drawing."""
    x: float
    y: float
    theta: float


# ---------- drive records (drives.py) ----------

class DriveSample(Model):
    """The drive five times a second: where the robot was, what the driver asked for, what the robot was sent."""
    t: float
    pose: tuple[float, float, float] | None  # map frame
    keys: str = ""  # the drive keys held: some of "udlr" (up, down, left, right)
    push: Vec2 = (1.0, 1.0)  # how far a stick was pushed, as shares of top speed and steering (keys: 1)
    top: Vec2  # top speed (m/s) and steering (rad/s) the driver had set
    sent: Vec2  # what the robot was actually sent after the safety limits (m/s, rad/s)
    odom: Vec2 | None = None  # what the robot said it did (m/s, rad/s)
    scale: float = 1.0  # 1: not limited by safety, 0: stopped
    note: str | None = None  # why it was held back, a NoteCode
    estop: bool = False


class DriveEvent(Model):
    """Something someone did while the drive was recorded: a command, the emergency stop, taking control."""
    t: float
    kind: str  # the message's t: "estop", "goto", "photo", "home", ...
    by: str = ""  # the account's name, if they signed in with one
    driver: bool = True  # sent from the page that was driving
    ok: bool = True
    note: str | None = None  # why it failed, a NoteCode


class DriveFrame(Model):
    t: float
    camera: str
    photo: str  # <camera>-<n>.jpg in the drive's folder, people masked


class DriveSummary(Model):
    id: str  # YYYYMMDD-HHMMSS
    started: float
    ended: float | None = None  # None while it is recorded
    by: str = ""  # who drove, if they signed in with an account
    map_id: str | None = None
    distance: float = 0.0  # m
    frames: int = 0
    events: int = 0
    estops: int = 0
    held: int = 0  # times the safety limits held the robot back
    size: int = 0  # bytes on disk
    keep: bool = False  # kept past the usual time


class DriveRecord(DriveSummary):
    cameras: list[str] = []
    samples: list[DriveSample] = []
    event_list: list[DriveEvent] = []
    frame_list: list[DriveFrame] = []


class DriveList(Model):
    drives: list[DriveSummary]
    keep_days: int
    max_bytes: int
    used: int  # bytes all of them take


class DriveKeep(Model):
    keep: bool


class DriveLive(Model):
    id: str
    started: float
    frames: int


class OnboardLive(Model):
    """The robot's onboard agent (docs/onboard.md), as the cockpit sees it."""
    on_own: bool  # the agent drives the robot: the cockpit sends it nothing
    since: float | None = None  # on its own since then
    asked: float | None = None  # the agent's last ask for a lease
    lease_s: float  # on its own after this long without one
    in_control: bool = False  # the agent says it drives the robot (it lets go on the answer)
    records: int = 0  # records it has waiting to send


class IncidentsLive(Model):
    open: int = 0  # not closed
    waiting: int = 0  # of those, nobody has taken
    rev: int = 0  # changes whenever an incident does (the page reloads the list)


class StateMsg(Model):
    t: Literal["state"] = "state"
    at: float  # when the server made it (unix s); camera frames' X-Taken is on this clock
    status: Status | None
    teleop: TeleopState
    scan: list[Vec2]  # base_link, meters
    blind: list[Vec2]  # what stands in the lidar blind spot: points seen lately and walls on the map
    clearance: float | None  # body to nearest obstacle (m)
    at_rest: bool = False  # nothing to do, its lidar and front camera resting: a page asks before it streams
    odom: Odom | None
    detection: list[Detection]
    fps: dict[str, float]
    frame_ms: dict[str, int]  # per camera: how old frames are when they reach the server (ms); missing if unknown
    link_errors: dict[str, str]
    pose: Pose | None
    map_id: str | None
    zones_rev: int
    places_rev: int  # changes when the robot's saved places change (the page reloads them)
    places_left: list[PlaceLeftBehind] = []  # saved places that stayed put when their map was moved (maps.left_behind)
    records_rev: int  # changes when a patrol record changes after the run (annotations, "this is normal")
    onboard: OnboardLive | None = None  # the robot's onboard agent, when one is set up (docs/onboard.md)
    autohome: AutoHome
    lights: Lights
    route: RouteProgress | None
    route_alert: Note | None
    estop: EStop | None
    patrol: PatrolLive | None
    shelf_move: str | None  # the shelf the cockpit is moving, from going for it until it is set down
    capture: CaptureLive | None = None  # a capture run being driven
    capture_series: CaptureSeriesLive | None = None  # an auto re-shoot, between its runs too (reshoot.py)
    follow: FollowLive | None = None  # following a person (follow_me.py)
    follow_end: FollowEnd | None = None  # how the last one ended, for a while after
    cute: CuteLive | None = None  # cute mode (cute.py), while it watches or plays
    find: FindLive | None = None  # looking for something or someone (finder.py)
    delivery: DeliveryLive | None = None  # bringing a shelf to someone (delivery.py)
    guide: GuideLive | None = None  # showing someone the way (guide.py)
    guide_end: GuideEnd | None = None  # how the last one ended, for a while after
    dry_run: DryRunLive | None = None  # a movement tried on the twin first (dry_run.py), until put away
    sentry: SentryLive | None = None  # the sentry (sentry.py), while a stretch of it is on
    sentry_once: SentryPlanned | None = None  # a stretch planned once, until it begins
    incidents: IncidentsLive = IncidentsLive()  # alerts somebody has to see to (incidents.py)
    guard: GuardLive | None = None  # the guard (guard.py), while it stands guard
    drive: DriveLive | None = None  # a manual drive being recorded (drives.py)
    assistant: AssistantLive | None = None  # a plan made of a sentence, running or just ended (assistant.py)
    chat: str = ""  # the conversation going on; empty: the next sentence starts one (chats.py)
    chats_rev: int = 0  # changes when a conversation, or the list of them, does


CommandKind = Literal[
    "depart", "home", "cancel", "retrace", "goto", "goto_pose", "speak", "photo",
    "move_shelf", "return_shelf", "lights", "volume",
    "patrol_start", "patrol_pause", "patrol_resume", "patrol_skip", "patrol_end",
    "capture_start", "capture_stop", "capture_auto_start", "follow_start", "follow_stop", "cute_try", "cute_stop", "find_start", "find_stop",
    "delivery_start", "delivery_received", "delivery_stop", "guide_start", "guide_stop",
    "sentry_start", "sentry_stop", "sentry_continue", "sentry_home", "sentry_quiet", "sentry_once", "sentry_once_cancel",
    "guard_start", "guard_stop", "assistant_say", "assistant_start", "assistant_answer", "assistant_hold", "assistant_stop",
    "assistant_command", "assistant_mode",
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
    chat: str | None = None  # assistant_say, assistant_command: the conversation it went into


class PongMsg(Model):
    t: Literal["pong"] = "pong"
    ts: float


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
    # How far a touch stick is pushed: the share of top speed (and of steering) to drive at. Keys go all the way.
    v: float = Field(default=1.0, ge=0, le=1)
    w: float = Field(default=1.0, ge=0, le=1)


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


class StayMsg(Model):
    """Off its dock the robot goes home by itself after a while with nothing driving it: `on` keeps it where it
    stands until the next morning or until it is back on the dock, whichever comes first. Anyone's, like stop."""
    t: Literal["stay"]
    on: bool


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
    via: list[Vec2] = Field(default=[], max_length=200)  # points to pass on the way, in order (dry runs, dry_run.py)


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


class PatrolStartMsg(Model):
    t: Literal["patrol_start"]
    route: str = Field(min_length=1, max_length=64)


class PatrolControlMsg(Model):
    """Pause, go on, skip the stop it is heading for, or end the run and go home."""
    t: Literal["patrol_pause", "patrol_resume", "patrol_skip", "patrol_end"]


class LightsMsg(Model):
    t: Literal["lights"]
    which: Literal["front", "back"]
    intensity: int = Field(ge=0, le=255)


class CaptureSettings(Model):
    """How a capture run drives and what it keeps (capture.py); the defaults are what the page starts from."""
    route: str = Field(default="", max_length=64)
    spin_every_m: float = Field(default=1.0, ge=0.3, le=10.0)  # a turn on the spot this often along the way
    spin_at_stops: bool = True  # and one at each stop
    spin_speed: float = Field(default=0.3, ge=0.1, le=0.8)  # rad/s
    frame_hz: float = Field(default=9.0, ge=0.5, le=15.0)  # at most this many frames per camera and second
    cameras: list[str] = Field(default=["front", "back"], min_length=1, max_length=8)
    skip_still: bool = True  # standing still and not turning: no new frames
    lights: bool = False  # the robot's own lights on while it records, for the dark (the back one only when the back
    # camera records); otherwise off, so the lamp does not light each frame differently
    clear_views: int = Field(default=3, ge=1, le=12)  # a surface is clear once seen from this many directions...
    clear_within_m: float = Field(default=2.5, ge=0.5, le=3.0)  # ...no farther than this...
    sharp_min: float = Field(default=0.5, ge=0.0, le=1.0)  # ...by frames this sharp at least (share of the median)
    people_tiles: bool = True  # people looked for in tiles of each frame too, not only the whole (people.py)
    drive_speed: float = Field(default=0.2, ge=0.05, le=1.0)  # m/s along a plan's legs (at most the robot's own top)
    tof: bool = False  # depth (ToF) frames too, where photos are kept, with where the robot was; a point cloud after
    tof_hz: float = Field(default=5.0, ge=1.0, le=10.0)  # at most this many depth frames a second


class CaptureStartMsg(Model):
    """Drive a capture run: a plan (its latest version, with its own settings), the route in `settings`, or only
    turn at `points` (a re-shoot of an earlier run)."""
    t: Literal["capture_start"]
    plan: str | None = Field(default=None, max_length=64)
    settings: CaptureSettings | None = None
    points: list[tuple[float, float]] = Field(default=[], max_length=50)
    parent: str | None = Field(default=None, max_length=64)


class CaptureStopMsg(Model):
    t: Literal["capture_stop"]


class CaptureAuto(Model):
    """Auto re-shoot (reshoot.py, docs/capture.md): a plan's run, then re-shoots of what is still not photographed
    clearly, all their photos together, until enough is or the rounds are used up."""
    target: float = Field(0.8, ge=0.3, le=1.0)  # share of surfaces photographed clearly, every run together
    rounds: int = Field(3, ge=1, le=6)  # re-shoots after the plan's run, at most
    charge_below: int = Field(40, ge=10, le=90)  # between runs: under this battery (%) it charges first...
    charge_to: int = Field(80, ge=20, le=100)  # ...up to this, then goes on


class CaptureAutoStartMsg(Model):
    t: Literal["capture_auto_start"]
    plan: str = Field(max_length=64)
    auto: CaptureAuto = CaptureAuto()


class FollowStartMsg(Model):
    """Follow the person standing in front (FollowSettings say how); `lang` is what the robot says things in."""
    t: Literal["follow_start"]
    lang: Literal["en", "zh-TW", "ja"] = "en"


class FollowStopMsg(Model):
    t: Literal["follow_stop"]


class FindRequest(Model):
    """What to look for and where (finder.py, docs/find.md)."""
    what: str = Field(min_length=1, max_length=100)  # "a cardboard box", "someone in a red shirt"
    kind: Literal["thing", "person"] = "thing"  # a person: only pictures with someone in them are asked about
    question: str = Field("", max_length=300)  # what the agent is asked of each picture; empty: from `what`
    source: Literal["plan", "route", "area", "places"]  # where: a capture plan's turns, a route's stops, an area's, places
    places: list[Annotated[str, Field(max_length=200)]] = Field([], max_length=50)  # saved places; none: every one, nearest first
    plan: str | None = Field(None, max_length=64)
    route: str | None = Field(None, max_length=64)
    area: CaptureArea | None = None
    first_only: bool = True  # stop at the first find (otherwise look everywhere and list them)
    stay: bool = True  # found it: stay there, facing it (otherwise home)
    headings: int = Field(8, ge=4, le=12)  # pictures a turn round at each place
    lang: Literal["en", "zh-TW", "ja"] = "en"


class FindHit(Model):
    at: float
    photo: str  # GET /api/find/runs/{run}/photos/{photo} (people masked)
    x: float | None  # about where it is (map frame): the lidar's distance straight ahead, when it has one
    y: float | None
    from_x: float  # where the robot looked from, and which way
    from_y: float
    heading: float
    note: str  # what the agent saw
    by: str


class FindRun(Model):
    id: str
    request: FindRequest
    started: float
    ended: float | None = None
    outcome: Literal["running", "found", "done", "stopped", "failed"]
    places: int
    found: list[FindHit] = []


class FindLive(Model):
    run: str
    what: str
    phase: Literal["going", "looking", "returning"]
    place: int
    places: int
    found: list[FindHit]


class FindStartMsg(Model):
    t: Literal["find_start"]
    request: FindRequest


class FindStopMsg(Model):
    t: Literal["find_stop"]


class ChangedSetting(Model):
    """A setting changed for one run of a mode, with what it is otherwise (modes.py)."""
    key: str
    now: Union[bool, float, str]
    was: Union[bool, float, str, None] = None


class SentryAreaOnce(Model):
    place: str = Field(max_length=200)  # a saved place: its points within SPOT_M are seen at least this often
    every_min: int = Field(10, ge=2, le=240)
    name: str = Field("", max_length=200)


class SentryChange(Model):
    """What may be different for one stretch of the sentry (modes.py): anything not here cannot be changed for one."""
    areas: list[SentryAreaOnce] = Field([], max_length=10)
    walk_min: int | None = Field(None, ge=1, le=120)
    rest_min: int | None = Field(None, ge=1, le=240)
    speak: bool | None = None
    say: str | None = Field(None, max_length=200)


class SentryOnce(Model):
    """The sentry once, from a time to a time (docs/assistant.md, A time to start)."""
    at: float
    until: float
    change: SentryChange = SentryChange()
    by: str = Field("", max_length=100)


class SentryPlanned(Model):
    """The stretch planned once, for the page: what is different, with what it is otherwise."""
    at: float
    until: float
    by: str = ""
    changed: list[ChangedSetting] = []
    areas: list[SentryAreaOnce] = []


class SentryOnceMsg(Model):
    t: Literal["sentry_once"]
    once: SentryOnce


class GuardChange(Model):
    """What may be different for one guard."""
    follow: bool | None = None
    lights: bool | None = None
    speak: bool | None = None


class GuideChange(Model):
    """What may be different for showing the way once."""
    lead_m: float | None = Field(None, ge=0.8, le=3.0)
    give_up_s: float | None = Field(None, ge=10.0, le=600.0)
    after: Literal["start", "home", "stay"] | None = None
    speak: bool | None = None


class DeliveryChange(Model):
    """What may be different for one delivery (fields of DeliveryRequest)."""
    message: str | None = Field(None, max_length=200)
    wait_s: float | None = Field(None, ge=10.0, le=3600.0)
    remind_s: float | None = Field(None, ge=0.0, le=600.0)


class SentryMsg(Model):
    """Start the sentry now (until Stop, or the end of its hours), stop it (until its hours come round again), go
    on from guarding something, go home from it, tell no more people for the rest of the stretch,
    or drop the stretch planned once."""
    t: Literal["sentry_start", "sentry_stop", "sentry_continue", "sentry_home", "sentry_quiet", "sentry_once_cancel"]


class GuardStartMsg(Model):
    """Stand guard on the dock, or at a spot (x, y, facing yaw; map frame), until a time (Unix s; None: until Stop)."""
    t: Literal["guard_start"]
    where: Literal["dock", "spot"]
    x: float | None = None
    y: float | None = None
    yaw: float | None = None
    until: float | None = None
    change: GuardChange | None = None  # for this guard only


class GuardStopMsg(Model):
    t: Literal["guard_stop"]


class DeliveryRequest(Model):
    """Bring a shelf to a saved place and wait there, shelf on board, for someone to take what is on it; then the
    shelf goes home and the robot to its dock (delivery.py, docs/delivery.md)."""
    shelf: str = Field(min_length=1, max_length=64)
    to: str = Field(min_length=1, max_length=64)  # a saved place
    message: str = Field("", max_length=200)  # said on arrival; empty: "Your delivery is here."
    wait_s: float = Field(300.0, ge=10.0, le=3600.0)  # nobody pressed Received this long: back it goes all the same
    remind_s: float = Field(60.0, ge=0.0, le=600.0)  # said again this often while it waits (0: only on arrival)
    shake: bool = True  # rocking the shelf from side to side is as good as pressing Received (shake.py)
    lang: Literal["en", "zh-TW", "ja"] = "en"


class DeliveryRun(Model):
    """A delivery, as kept in data/delivery/<id>.json."""
    id: str
    request: DeliveryRequest
    shelf_name: str
    to_name: str
    started: float
    arrived: float | None = None
    received: float | None = None
    received_by: str | None = None  # the page's connection; None: by rocking the shelf
    ended: float | None = None
    outcome: Literal["running", "received", "not_received", "stopped", "failed"]
    why: Note | None = None  # failed: what went wrong


class DeliveryLive(Model):
    run: str
    shelf_name: str
    to_name: str
    phase: Literal["fetching", "carrying", "waiting", "returning"]  # fetching: going for the shelf
    since: float  # when this phase began
    until: float | None = None  # waiting: when it goes back without anyone pressing Received
    shake: bool = False  # waiting: rocking the shelf counts too
    changed: list[ChangedSetting] = []  # different this time (not what a delivery does by itself)


class DeliveryStartMsg(Model):
    t: Literal["delivery_start"]
    request: DeliveryRequest


class DeliveryReceivedMsg(Model):
    """Someone took what was delivered: anyone looking at the page may say so, not only the driver."""
    t: Literal["delivery_received"]
    run: str = Field(max_length=32)


class DeliveryStopMsg(Model):
    t: Literal["delivery_stop"]


class GuideSettings(Model):
    """How the robot shows someone the way (guide.py, docs/guide.md); kept on the server, set on the page."""
    lead_m: float = Field(default=1.5, ge=0.8, le=3.0)  # they are this close behind: it goes on (after a wait)
    wait_m: float = Field(default=3.0, ge=1.5, le=6.0)  # they fall this far behind: it stops and waits for them
    lost_after_s: float = Field(default=4.0, ge=1.0, le=20.0)  # seen by nothing this long: it stops and waits too
    give_up_s: float = Field(default=60.0, ge=10.0, le=600.0)  # waited this long for them in vain: it ends
    search: bool = True  # while it waits for someone it cannot see, it turns round once looking for them
    start_range_m: float = Field(default=2.5, ge=0.8, le=6.0)  # who it guides stands this close in front at the start
    start_cone_deg: float = Field(default=30.0, ge=5.0, le=60.0)  # and at most this far off straight ahead
    same_person: bool = True  # only the person it started with (told by the colours they wear)
    after: Literal["start", "home", "stay"] = "start"  # there: back to where it set off, to its dock, or it stays
    speak: bool = True  # "Please follow me", "This way", "Here we are"


class GuideStartMsg(Model):
    """Show the person standing in front the way to a saved place (`place`) or a point on the map (`x`, `y`)."""
    t: Literal["guide_start"]
    place: str | None = Field(None, max_length=64)
    x: float | None = None
    y: float | None = None
    name: str = Field("", max_length=100)  # a point's name, for what it says and shows
    lang: Literal["en", "zh-TW", "ja"] = "en"
    change: GuideChange | None = None  # for this time only


class GuideStopMsg(Model):
    t: Literal["guide_stop"]


class CuteTryMsg(Model):
    """Play cute mode's greeting now, to the person in front (or to nobody), as if they had called."""
    t: Literal["cute_try"]


class CuteStopMsg(Model):
    t: Literal["cute_stop"]


# ---------- commands in a sentence (assistant.py) ----------

# what a plan is made of (actions.py: which a robot is offered); point is sent by the fleet and agents, never planned
AssistantDo = Literal["goto", "point", "home", "wait", "turn", "look_around", "status", "ask", "notify", "photo", "look",
                      "speak", "lights", "move_shelf", "return_shelf", "patrol", "robot", "records",
                      "find", "deliver", "guide", "sentry", "guard", "order", "order_delete",
                      "move", "go_back", "measure", "check_way", "locate", "face", "approach", "other_side",  # fine.py
                      "watch", "save_place", "incident", "check_self", "relocalize", "follow", "volume", "put_down",  # chores.py
                      "recall", "goto_thing", "explore",  # things.py
                      "see_photo",  # a photo of the conversation once more
                      "stop_mode"]  # end the guard, the sentry, a patrol... that is on
StepStatus = Literal["todo", "running", "ok", "failed", "stopped", "unsure", "skipped"]


class OrderWhen(Model):
    """When a standing order is carried out (orders.py)."""
    kind: Literal["time", "person", "battery"]
    times: list[Annotated[str, Field(pattern=HHMM)]] = Field([], max_length=24)  # time: server local time
    days: list[Annotated[int, Field(ge=0, le=6)]] = Field([0, 1, 2, 3, 4, 5, 6], max_length=7)  # time: 0 Monday ... 6 Sunday
    date: str | None = Field(None, pattern=r"^\d{4}-\d{2}-\d{2}$")  # time: on this day only, instead of `days`
    hours: Literal["any", "after_hours"] = "any"  # person: always, or only outside the work hours (Settings)
    below: int | None = Field(None, ge=1, le=90)  # battery: at this many percent or fewer


class AssistantStep(Model):
    """One step of a plan (docs/assistant.md), and once run, how it went."""
    do: AssistantDo
    place: str | None = Field(None, max_length=200)  # goto, turn (to face it), move_shelf (where to)
    route: str | None = Field(None, max_length=200)  # patrol: a route's id
    text: str | None = Field(None, max_length=300)  # speak: what the robot says; notify: the message
    seconds: float | None = Field(None, ge=1, le=600)  # wait
    question: str | None = Field(None, max_length=300)  # look, look_around: about the photo; ask: to a person
    lamp: bool | None = None  # look, look_around, photo: false for no light in the dark
    degrees: float | None = Field(None, ge=-360, le=360)  # turn: this far, positive to the left; other_side: this far round it
    as_saved: bool | None = None  # turn: the way the place is saved to face, not towards it
    meters: float | None = Field(None, ge=-20, le=20)  # move, check_way: straight on, back when negative
    slow: bool | None = None  # move, approach
    distance: float | None = Field(None, ge=0.05, le=3)  # approach: how far from it to stop
    camera: Literal["front", "back"] | None = None  # look, photo, locate: the front one unless given
    via: list[str] = Field([], max_length=5)  # goto: ids of places to pass on the way
    via_names: list[str] = []
    level: int | None = Field(None, ge=0, le=10)  # volume
    aloud: bool | None = None  # ask: the robot says the question too
    own: bool = False  # the assistant added it while the plan ran, without Start: it stays near where it was sent
    options: list[str] = Field(default_factory=list, max_length=4)  # ask: the answers to choose from
    default: str = Field("", max_length=200)  # ask: what it does when nobody answers
    shelf: str | None = Field(None, max_length=200)  # move_shelf, return_shelf
    light: Literal["front", "back"] | None = None  # lights
    on: bool | None = None  # lights
    action: str | None = Field(None, max_length=60)  # robot: one of the adapter's own actions
    args: dict = Field(default_factory=dict)  # robot: its parameters
    about: Literal["sentry", "patrols", "health", "incidents", "finds", "deliveries", "tasks"] | None = None  # records: which
    span: Literal["last_night", "today", "yesterday", "this_week", "last_week", "last_7_days", "last_30_days"] | None = None
    date: str | None = Field(None, pattern=r"^\d{4}-\d{2}-\d{2}$")  # records: one day (or the night it began), not a span
    what: str | None = Field(None, max_length=100)  # find, locate, face, approach, other_side: what is sought
    person: bool | None = None  # find, locate, face, approach: it is somebody
    photo: int | None = Field(None, ge=1, le=2000)  # see_photo: which of the conversation's photos, counted from 1
    shot: str = ""  # see_photo: that photo, <task>/<name>
    everywhere: bool | None = None  # find: look everywhere, not only until the first is found
    start: str | None = Field(None, pattern=HHMM)  # sentry: from then, once; none: now
    until: str | None = Field(None, pattern=HHMM)  # sentry, guard
    when: OrderWhen | None = None  # order: when it is carried out
    then: list[AssistantStep] = Field(default_factory=list, max_length=10)  # order: what is done then
    once: bool | None = None  # order: this time only
    order: str | None = Field(None, max_length=20)  # order_delete: its id
    change: dict = Field(default_factory=dict)  # sentry, guard, guide, deliver: different this time only (modes.py)
    name: str = Field("", max_length=200)  # the place's, route's or action's name, to show
    shelf_name: str = Field("", max_length=200)
    x: float | None = None  # point: where on this robot's map
    y: float | None = None
    yaw: float | None = None
    item: int | None = Field(None, ge=1, le=99)  # the thing on the task's list it is for, counted from 1
    status: StepStatus = "todo"
    reason: str = Field("", max_length=40)  # failed, stopped: the report's reason code, shown in words
    note: str = Field("", max_length=300)  # what it found, in the person's language (a look's answer, a person's)


class AssistantItem(Model):
    """A thing on the list of a task with two or more (todo.py)."""
    what: str = Field(max_length=200)
    state: Literal["todo", "ok", "failed", "dropped", "undone"] = "todo"  # dropped: no longer wanted; undone: the task ended before it
    result: str = Field("", max_length=300)  # what was found or done, or why not
    reason: str = Field("", max_length=40)  # failed: the last step's reason code
    photo: str | None = None  # what shows it: its name in the task's folder
    at: float | None = None  # when (time.time())


class StepReport(Model):
    """What a step gives back, in one form for every action (docs/assistant.md, What each step reports)."""
    result: Literal["ok", "failed", "stopped", "unsure"]
    reason: str = ""  # a fixed code: blocked, unreachable, stuck, keep_out, battery_low, estop, taken_over, cancelled,
    #                   interrupted, no_camera, robot_error, no_answer, not_supported, timeout
    retry: bool = False
    note: str = ""  # a line a person can read
    found: str = ""  # what it brought back, in words
    photo: str | None = None  # a photo it kept (its name in the task's folder)
    photos: list[str] = Field(default_factory=list)  # all of them, when it kept more than one (look_around)
    new: bool = False  # found holds something new: the decision model is asked
    robot: str = ""  # where it is, battery...
    seconds: float = 0.0


class StandingOrder(Model):
    """Something to do each time it is due, kept until it is deleted (orders.py)."""
    id: str
    text: str = Field(max_length=200)  # the sentence it was made from
    when: OrderWhen
    steps: list[AssistantStep]
    on: bool = True
    once: bool = False  # gone once done (a battery order: once the robot is back on its dock)
    by: str = ""  # the account that made it
    lang: Literal["en", "zh-TW", "ja"] = "en"  # of its messages
    made: float
    last: float | None = None  # when it was last due...
    last_why: str = ""  # ...and why it was not done then (a reason or a note code); empty: done
    last_said: str = ""  # what came of it, in words
    done: int = 0  # times carried out


class StandingOrders(Model):
    orders: list[StandingOrder]


class UpcomingItem(Model):
    """Something the robot does by itself, and when next (upcoming.py)."""
    kind: Literal["patrol", "capture", "order", "sentry"]
    id: str = ""  # the route, capture plan or standing order
    name: str = ""  # the sentry has none
    at: float
    until: float | None = None  # the sentry: when that stretch ends


class Upcoming(Model):
    items: list[UpcomingItem]


class StandingOrderSwitch(Model):
    on: bool


class AssistantPlan(Model):
    """What the planning model made of a sentence."""
    reply: str  # the model's answer to a question, or a line on what it will do
    steps: list[AssistantStep]  # nothing runs until someone presses Start
    problem: Literal["no_model", "model_failed", "bad_answer", "unknown_place", "not_changeable", "bad_order"] | None = None
    # unknown_place: one the robot has not saved; not_changeable: a setting that cannot be changed for one run;
    # bad_order: what a standing order cannot do
    detail: str = ""  # for the log
    recent: bool = False  # only asks how something is at a place: a photo from earlier may answer
    go: bool = False  # agrees to go and look now, as was offered
    find_out: str = ""  # what the task is to find out by looking or measuring; empty for any other
    remember: str = ""  # what they want kept for every later conversation
    forget: list[str] = Field(default_factory=list)  # the ids of what was remembered and is to be forgotten
    items: list[AssistantItem] = Field(default_factory=list)  # the things asked for, when there are two or more


class AssistantHeard(Model):
    text: str  # what was said, as text; empty: nothing was heard


class AssistantOverheard(Model):
    """What a page that listens all the time heard (addressed.py). What was not for the robot comes back as nothing."""
    outcome: Literal["nothing", "called", "stop", "said", "ask"]  # stop: done already; ask: not sure it was for the robot
    text: str = ""  # said, ask: the sentence for the assistant
    about: bool = False  # it only asks about the robot: to be answered, never acted upon
    name: str = ""  # to a page that begins to listen: what the robot answers to


class SlashChoice(Model):
    id: str
    name: str


class SlashCommand(Model):
    """A command typed in the assistant's drawer after a "/" (commands.py)."""
    name: str  # without the "/"; the page has words for the cockpit's own
    line: str = ""  # what one of the adapter's own actions does
    arg: Literal["none", "choice", "text"] = "none"  # what follows it
    optional: bool = False  # text: may be left out
    choices: list[SlashChoice] = Field(default_factory=list)
    own: bool = False  # somebody made it: it says the sentence `line`


class SlashCommands(Model):
    commands: list[SlashCommand]


class AssistantCard(Model):
    """A plan in the conversation it came of."""
    task: str
    steps: list[AssistantStep]
    state: Literal["proposed", "running", "done", "stopped", "failed"]
    why: str = ""
    by: str = ""
    items: list[AssistantItem] = Field(default_factory=list)


class AssistantTurn(Model):
    """A line of the conversation in the drawer."""
    at: float
    who: Literal["person", "assistant"]
    by: str = ""  # the person's account
    text: str
    photo: str | None = None  # a photo the assistant looked at: /api/assistant/photos/<task>/<name>
    photos: list[str] = Field(default_factory=list)  # several at once (look_around), `photo` among them
    taken: float | None = None  # when that photo was taken (time.time())
    opens: Literal["models"] | None = None  # the settings it is about, for an admin to go to
    id: int = 0  # counts up in its conversation
    plan: AssistantCard | None = None  # the plan made of it, as it ended (as it goes: AssistantLive)
    why: str = ""  # a sentence nothing came of: the reason
    uploaded: bool = False  # the photo is one they sent
    about: str = ""  # what a photo they sent shows, for the models
    remember: str = ""  # what it offers to remember, or was told to
    remember_state: Literal["", "asked", "kept", "no"] = ""
    replaced: bool = False  # said another way later


class AssistantChat(Model):
    """A conversation (chats.py), as it is kept."""
    id: str
    title: str = ""
    pinned: bool = False
    made: float
    at: float  # its last line
    turns: list[AssistantTurn] = Field(default_factory=list)
    summary: str = ""  # of its lines up to number `summed`, for the models
    summed: int = 0
    unread: bool = False  # something came of it while nobody had it open
    deleted: float = 0.0  # when; it can be put back for a day


class AssistantChatInfo(Model):
    """A line of the list of conversations."""
    id: str
    title: str
    at: float
    pinned: bool
    by: list[str]  # who spoke in it
    tag: Literal["", "running", "waiting", "new"]  # its task runs, it waits for an answer or Start, something new to read
    found: str = ""  # searching: the words around what was found


class AssistantChats(Model):
    chats: list[AssistantChatInfo]


class AssistantChatEdit(Model):
    title: str | None = Field(None, min_length=1, max_length=60)
    pinned: bool | None = None


class AssistantMemory(Model):
    """Something it was asked to remember."""
    id: str
    text: str
    by: str = ""
    at: float


class WayDrive(Model):
    """A drive to a saved place (ways.py)."""
    at: float
    map: str
    place: str
    reason: str = ""  # why it did not get there; empty: it did


class WayLog(Model):
    """The drives to saved places, as they are kept."""
    drives: list[WayDrive] = Field(default_factory=list)
    forgotten: dict[str, float] = Field(default_factory=dict)  # "map/place": what was found was deleted then


class WayOften(Model):
    """A place the robot has often not got to lately."""
    place: str = ""
    name: str = ""
    went: int  # times it set off for it, since the first of `missed`
    missed: list[float]  # when it did not get there
    reason: str  # why, mostly
    part: Literal["", "night", "morning", "afternoon", "evening"] = ""  # when all of them were then


class WayDrive(Model):
    """A drive to a saved place (ways.py)."""
    at: float
    map: str
    place: str
    reason: str = ""  # why it did not get there; empty: it did


class WayLog(Model):
    """The drives to saved places, as they are kept."""
    drives: list[WayDrive] = Field(default_factory=list)
    forgotten: dict[str, float] = Field(default_factory=dict)  # "map/place": what was found was deleted then


class WayOften(Model):
    """A place the robot has often not got to lately."""
    place: str = ""
    name: str = ""
    went: int  # times it set off for it, since the first of `missed`
    missed: list[float]  # when it did not get there
    reason: str  # why, mostly
    part: Literal["", "night", "morning", "afternoon", "evening"] = ""  # when all of them were then


class AssistantMemories(Model):
    items: list[AssistantMemory]
    ways: list[WayOften] = Field(default_factory=list)  # what it found out by itself
    ways: list[WayOften] = Field(default_factory=list)  # what it found out by itself


class AssistantMemoryEdit(Model):
    text: str = Field(min_length=1, max_length=200)


class AssistantOffer(Model):
    """An answer to "shall I remember that?"."""
    keep: bool


class AssistantShortcut(Model):
    """A command somebody made: /name says the sentence."""
    id: str
    name: str
    text: str
    by: str = ""


class AssistantShortcuts(Model):
    items: list[AssistantShortcut]


class AssistantShortcutEdit(Model):
    name: str = Field(min_length=1, max_length=20)
    text: str = Field(min_length=1, max_length=500)


class AssistantUploaded(Model):
    photo: str  # <task>/<name>, to send with a sentence


class AssistantQuestion(Model):
    id: str
    text: str
    options: list[str]
    default: str  # what it does when nobody answers
    until: float  # when it stops waiting


class AssistantHold(Model):
    """The task waits: somebody lies on the floor, or there is smoke, and a person has to say how it goes on (lookout.py)."""
    kind: Literal["person_down", "smoke"]
    where: str  # in words
    since: float
    until: float  # nobody answered by then: back to the dock, and the task is over (not sure: the task goes on)
    target: str = ""  # of its incident, whose ref is the task
    sure: bool = True  # false: it could not tell from nearer


class AssistantLive(Model):
    """The assistant now: the conversation, and the plan proposed or running."""
    goal: str = ""  # the sentence the plan is for
    steps: list[AssistantStep]
    at: int  # the step running (0-based); len(steps) once done
    state: Literal["idle", "planning", "proposed", "running", "done", "stopped", "failed"]
    phase: Literal["step", "thinking", "asking", "waiting_start", "held"] = "step"  # while running
    why: str = ""  # stopped or failed: "taken_over", "estop", "cancelled", a limit, or the reason of what failed
    by: str = ""  # who started it (an account's name; empty for none)
    chat: str = ""  # the conversation it belongs to; empty: none (an order, an agent)
    turns: list[AssistantTurn] = Field(default_factory=list)  # in a state message only the last two
    question: AssistantQuestion | None = None
    change: str = ""  # the big change that waits for Start: now (waiting_start), or once the step running is over
    offer: bool = False  # proposed: to go and look now, after an answer from a photo taken earlier (or none to answer from)
    hands_off: bool = False  # proposed, waiting_start: Start needs no controls, no step waiting for it moves the robot
    until: float | None = None  # waiting_start: it ends then without Start (time.time())
    hold: AssistantHold | None = None  # running, but it waits for somebody to see to this first
    asides: list[str] = Field(default_factory=list)  # other conversations a sentence is being answered in meanwhile
    task: str = ""  # the task's id (its photos)
    asks: int = 0  # times a model was asked in this task
    find_out: str = ""  # what it is to find out (AssistantLimits.rethink)
    known: str = ""  # its notes on that so far
    items: list[AssistantItem] = Field(default_factory=list)  # the task's list, when it has two or more things to do


class AssistantModel(Model):
    """One job's model in Settings › Models. The key is never sent back: key_set says there is one."""
    url: str = Field("", max_length=300)
    model: str = Field("", max_length=200)
    api_key: str = Field("", max_length=300)
    key_set: bool = False
    extra: dict = Field(default_factory=dict)
    fallback: str = Field("", max_length=200)


class AssistantLimits(Model):
    """Where a task stops (docs/assistant.md, Limits)."""
    max_steps: int = Field(30, ge=1, le=200)
    max_asks: int = Field(50, ge=1, le=500)
    max_minutes: float = Field(120, ge=1, le=1440)
    answer_s: float = Field(120, ge=10, le=3600)  # how long a question to a person waits
    photo_hours: float = Field(24, ge=0, le=720)  # a question is answered first from a photo no older; 0: never
    tell: bool = True  # notify when a task is over or waits, and nobody has its conversation open
    lookout: bool = True  # while a task runs: notice somebody lying on the floor, and smoke or flames (lookout.py)
    call_name: str = Field("", max_length=20)  # what it answers to when a page listens all the time; empty: the language's word for robot
    rethink: bool = False  # a task to find something out is thought over after every step, and not given up while a way is untried


class AssistantModels(Model):
    planner: Literal["model", "claude"] = "model"  # claude: the Claude Code CLI on the cockpit's machine plans
    claude_here: bool = False  # the claude command is installed here (shown, not saved)
    plan: AssistantModel = AssistantModel()
    decide: AssistantModel = AssistantModel()
    look: AssistantModel = AssistantModel()
    listen: AssistantModel = AssistantModel()  # whether what a listening page heard was said to the robot
    judge: AssistantModel = AssistantModel()  # what the sentry, the guard and patrols photograph (judge.py)
    limits: AssistantLimits = AssistantLimits()


class PlaceNote(Model):
    id: str
    name: str
    note: str = Field("", max_length=200)  # one line on the place, given to the model
    fixed: bool = False  # a shelf's home: the robot takes the shelf there, so it can be renamed but not moved or removed


class OwnPlaceNew(Model):
    """A place to keep in the cockpit; without x and y, where the robot stands."""
    name: str = Field(min_length=1, max_length=40)
    x: float | None = None
    y: float | None = None
    theta: float | None = None


class PlaceEdit(Model):
    """Another name, or another spot (x, y and theta), for a saved place, the robot's or the cockpit's own."""
    name: str | None = Field(None, min_length=1, max_length=40)
    x: float | None = None
    y: float | None = None
    theta: float | None = None


class PlaceNotes(Model):
    places: list[PlaceNote]
    removed: list[PlaceNote] = []  # places the robot still has, taken off the list here


class FleetRobot(Model):
    """One robot of several, as the fleet page shows it (fleet.py)."""
    id: str
    name: str
    online: bool
    pose: tuple[float, float, float] | None  # on the reference map
    battery: int | None
    state: Literal["idle", "task", "busy", "driven", "low_battery", "estop", "offline"]
    busy: str = ""  # busy: the note code of the mode that has it; driven: who drives it
    task: str = ""  # the fleet task it is doing
    reference: bool = False  # its map is the one the others are aligned to
    camera: str = ""  # the id of its front camera, for its card
    at_rest: bool = False  # as StateMsg.at_rest: its card shows the last picture


class FleetGoal(Model):
    x: float  # on the reference map
    y: float
    yaw: float | None = None
    name: str = Field("", max_length=200)  # a place's name, to show


FleetThen = Literal["stay", "photo", "home"]


class FleetTaskNew(Model):
    goal: FleetGoal
    robot: str | None = None  # None: the nearest idle robot
    then: FleetThen = "stay"


class FleetTask(Model):
    id: str
    goal: FleetGoal
    asked: str | None  # the robot it was asked for; None: the nearest idle one
    robot: str | None  # the robot doing it, once it started
    then: FleetThen
    state: Literal["queued", "running", "done", "failed", "cancelled"]
    why: str = ""  # failed or cancelled: why
    by: str = ""  # who gave it
    at: float  # when it was given


class FleetWarning(Model):
    robots: tuple[str, str]
    distance: float  # m
    since: float


class FleetAlign(Model):
    """Where a robot's map sits on the reference map: turned by theta (rad) about its origin, then moved by x, y (m)."""
    x: float = 0.0
    y: float = 0.0
    theta: float = 0.0


class FleetPlace(Model):
    name: str
    x: float  # on the reference map
    y: float
    theta: float


class FleetState(Model):
    reference: str  # the robot whose map the others are aligned to
    robots: list[FleetRobot]
    tasks: list[FleetTask]  # queued and running first, then the last ones that ended
    warnings: list[FleetWarning]  # two robots close together and both stuck
    align: dict[str, FleetAlign]
    places: list[FleetPlace]  # the reference robot's saved places


class AssistantSayMsg(Model):
    """A sentence to the assistant: a new task, or while one runs, something it should hear (docs/assistant.md)."""
    t: Literal["assistant_say"]
    text: str = Field(min_length=1, max_length=500)
    lang: Literal["en", "zh-TW", "ja"] = "en"
    chat: str = Field("", max_length=20)  # the conversation on the page; "new": start one; empty: the one going on
    opened: bool = False  # they chose it from the list: it goes on, however old
    photo: str = Field("", max_length=40)  # one they sent with it (/api/assistant/chats/photo)
    replaces: int | None = None  # the number of the line it is said instead of
    about: bool = False  # it only asks about the robot (overheard): answered, never acted upon


class AssistantCommandMsg(Model):
    """A slash command: done at once as it says, no model asked (commands.py)."""
    t: Literal["assistant_command"]
    name: str = Field(min_length=1, max_length=60)
    arg: str = Field("", max_length=200)  # a choice's id or name, or the text
    lang: Literal["en", "zh-TW", "ja"] = "en"
    chat: str = Field("", max_length=20)
    opened: bool = False


class AssistantModeMsg(Model):
    """How plans of this page's sentences start in a conversation: by Start, or by themselves after 3 seconds."""
    t: Literal["assistant_mode"]
    chat: str = Field("", max_length=20)
    auto: bool


class AssistantViewMsg(Model):
    """The conversation this page shows now; empty: none."""
    t: Literal["assistant_view"]
    chat: str = Field("", max_length=20)


class AssistantStartMsg(Model):
    """Start the plan proposed, or the big change it waits for."""
    t: Literal["assistant_start"]


class AssistantAnswerMsg(Model):
    t: Literal["assistant_answer"]
    id: str = Field(max_length=40)
    choice: str = Field(min_length=1, max_length=200)


class AssistantHoldMsg(Model):
    """What is done about a task on hold (AssistantLive.hold): it goes on, or the robot goes to its dock and it is over."""
    t: Literal["assistant_hold"]
    then: Literal["continue", "home"]


class AssistantStopMsg(Model):
    t: Literal["assistant_stop"]


class FramesSeenMsg(Model):
    """The page has frame `n` of camera stream `stream` (the id it gave the stream): the next may go (pacing.py)."""
    t: Literal["frames_seen"]
    stream: str = Field(max_length=64)
    n: int = Field(ge=1)


class StateSeenMsg(Model):
    """The page has the `n`th state message since it connected: more may go (pacing.py). A client that never says
    gets every one."""
    t: Literal["state_seen"]
    n: int = Field(ge=1)


ClientMsg = Annotated[Union[
    EStopMsg, EStopReleaseMsg, TakeMsg, DropMsg, PingMsg, KeysMsg, SpeedMsg, TofMsg, DepartMsg, HomeMsg, CancelMsg, StayMsg, RetraceMsg,
    CancelRetraceMsg, PhotoMsg, GotoMsg, GotoPoseMsg, SpeakMsg, VolumeMsg, MoveShelfMsg, ReturnShelfMsg,
    LightsMsg, PatrolStartMsg, PatrolControlMsg, CaptureStartMsg, CaptureStopMsg, CaptureAutoStartMsg, FollowStartMsg,
    FollowStopMsg,
    CuteTryMsg, CuteStopMsg, FindStartMsg, FindStopMsg, DeliveryStartMsg, DeliveryReceivedMsg, DeliveryStopMsg,
    GuideStartMsg, GuideStopMsg, SentryMsg, SentryOnceMsg, GuardStartMsg, GuardStopMsg, AssistantSayMsg, AssistantCommandMsg, AssistantStartMsg, AssistantAnswerMsg, AssistantHoldMsg, AssistantStopMsg, AssistantModeMsg, AssistantViewMsg, FramesSeenMsg, StateSeenMsg,
], Field(discriminator="t")]

client_msg = TypeAdapter(ClientMsg)


# ---------- REST ----------

class SessionInfo(Model):
    user: User | None  # None: sign in first
    accounts: bool  # there are accounts to sign in with
    token: bool  # the access token of the config file works too
    fleet_page: bool = False  # this address is the page of several robots (fleet.py), not one robot's
    name: str | None = None  # it would need no sign-in, but was opened at this name, which is not one of its own


class LoginRequest(Model):
    name: str = Field("", max_length=40)  # an account's; empty: the password is the access token
    password: str = Field(max_length=500)


class PhoneLink(Model):
    url: str  # opens the cockpit on a phone, signed in as whoever asked: once, for a while
    qr: str  # the same as a QR code, a data: URL of an SVG image
    outside: bool = False  # through the tunnel: works away from this network too


class PhoneLinks(Model):
    links: list[PhoneLink]  # one for each address of this machine a phone may reach; the first is likeliest
    valid_s: int  # how long the code works
    local_only: bool  # the server listens on this machine only: a phone cannot reach it
    tunnel: Literal["off", "up", "starting", "no_cloudflared", "start_failed", "stopped"] = "off"  # tunnel.py


class PhoneScan(Model):
    code: str = Field(max_length=64)


class Account(Model):
    name: str
    role: Role


class AccountsDoc(Model):
    accounts: list[Account]
    network_role: Role  # of whoever comes from a network that needs no login and has not signed in


class AccountNew(Model):
    name: str = Field(max_length=40)
    role: Role
    password: str = Field(max_length=200)


class AccountChange(Model):
    role: Role | None = None  # None keeps it
    password: str | None = Field(None, max_length=200)  # None keeps it; a new one signs the account out everywhere


class NetworkRole(Model):
    role: Role


class PasswordChange(Model):
    """One's own."""
    old: str = Field(max_length=200)
    new: str = Field(max_length=200)


class WebRTCOffer(Model):
    sdp: str = Field(max_length=200_000)
    type: Literal["offer"]


class WebRTCAnswer(Model):
    sdp: str
    type: Literal["answer"]


class HealthPoint(Model):
    t: float  # start of the step (unix s)
    battery: int | None  # last reading in the step
    up: float  # share of the step the robot could be reached (0 to 1)
    charging: float
    patrol: float
    error: float  # share of the step with a robot error showing


class HealthEvent(Model):
    t: float
    kind: Literal["started", "unreachable", "reachable", "error", "error_cleared", "charging", "discharging"]
    codes: list[int] = []
    battery: int | None = None
    texts: dict[str, LocalizedText] = {}  # error code -> the robot's own explanation


class HealthErrorSummary(Model):
    code: int
    texts: LocalizedText = {}
    times: int  # how often it showed
    last: float


class EvidencePhoto(Model):
    """A photo taken with the photo button (data/photos/<id>/): each camera's picture and what the robot was doing."""
    id: str  # YYYYMMDD-HHMMSS, its folder
    time: str  # "YYYY-MM-DD HH:MM:SS", local time
    cameras: list[str]  # <camera>.jpg in the folder, the front first
    battery: int | None
    x: float | None  # where the robot was (m, map frame)
    y: float | None
    map_id: str | None  # on which map (photos taken before 2026-12-02 do not say)


class EvidencePhotos(Model):
    photos: list[EvidencePhoto]  # newest first


class HealthDoc(Model):
    """How the robot has been over a window, for finding recurring problems and measuring availability."""
    since: float
    until: float
    step: float  # seconds a point stands for
    points: list[HealthPoint]
    events: list[HealthEvent]  # newest first
    errors: list[HealthErrorSummary]  # most frequent first
    samples: int  # minutes the cockpit was watching (one sample a minute)
    up_share: float | None  # of those, the share the robot could be reached
    patrol_minutes: float
    battery_low: int | None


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
    """A rectangle in the map frame (m): a keep-out zone (KeepOut), a record-only or a sentry's area, its range."""
    id: str = Field(min_length=1, max_length=64)
    x1: float
    y1: float
    x2: float
    y2: float


class KeepOut(Zone):
    """A keep-out zone. `after_hours`: kept out of only in the sentry's hours (weeknights, days off): a room whose
    glass door is left half shut at night, which the lidar does not see (on 2026-11-24, 11-27 and 12-01 the 22:00
    patrol stood at the small meeting room's door for half a minute and gave the stop up)."""
    after_hours: bool = False


class KeepOutDoc(Model):
    """All the keep-out zones of the map, those in force now or not."""
    map_id: str | None
    rev: int
    zones: list[KeepOut]


class KeepOutUpdate(Model):
    zones: list[KeepOut] = Field(max_length=200)


class ZonesDoc(Model):
    map_id: str | None
    rev: int
    zones: list[Zone]


class ZonesUpdate(Model):
    zones: list[Zone] = Field(max_length=200)


# ---------- the sentry (sentry.py, docs/sentry.md) ----------

class SentryArea(Zone):
    """A priority area of the sentry: its points are seen at least this often."""
    every_min: int = Field(10, ge=2, le=240)
    name: str = Field("", max_length=40)


class SentryAreasDoc(Model):
    map_id: str | None
    rev: int
    areas: list[SentryArea]


class SentryAreasUpdate(Model):
    areas: list[SentryArea] = Field(max_length=50)


class SentryPoints(Model):
    """Where the sentry turns round on the current map (as it would lay them out now)."""
    points: list[Vec2]
    code: NoteCode | None = None  # why there are none


class SentryEvent(Model):
    """Something the sentry saw: somebody there, somebody lying on the floor, smoke or flames."""
    id: str
    kind: Literal["person", "person_down", "smoke"]
    at: float
    x: float | None = None  # about where it is on the map (the lidar along its bearing), when that could be told
    y: float | None = None
    from_x: float  # where the robot looked from...
    from_y: float
    heading: float  # ...and which way (rad, map frame)
    photo: str | None = None  # in the stretch's photos, as sent
    note: str = ""  # the agent's answer, or the detector's
    told: bool = False  # sent
    guarded_until: float | None = None  # it stayed facing it until then (somebody lying down, smoke)
    again: bool = False  # smoke seen again after somebody saw to smoke (maybe the same): told briefly, not guarded
    # somebody lying down perhaps: the agent could not tell from nearer (or the picture was too dark): told without
    # the mention, not guarded, and it walks on
    unsure: bool = False
    standing: bool = False  # somebody said it is a thing standing there: not told again; smoke: the same as a false alarm from there


class SentryWalk(Model):
    started: float
    ended: float | None = None
    why: Literal["turn", "priority", "resume"] = "turn"  # its turn of walking, a priority area due, after a pause
    distance: float = 0.0  # m
    points: int = 0  # points it turned round at
    path: list[Vec2] = []
    photos: int = 0  # trail photos, w<n>-trail-<camera>-<k>.jpg


class SentryPause(Model):
    at: float
    until: float | None = None
    why: Literal["patrol", "someone", "someone_else", "estop", "battery", "stuck", "guard"]


class SentryAreaReport(Model):
    id: str
    name: str
    every_min: int
    late: int = 0  # times one of its points went unseen longer than every_min (and a minute)
    worst_min: float = 0.0  # the longest one went unseen (min)


class SentrySession(Model):
    """A stretch of the sentry, from its start (its hours, or Start) to its end (the hours' end, or Stop)."""
    id: str
    trigger: Literal["schedule", "manual"]
    started: float
    until: float  # when its hours end
    ended: float | None = None
    outcome: Literal["running", "done", "stopped", "failed", "handed_over"] = "running"  # handed_over: to the robot
    map_id: str | None = None
    onboard: bool = False  # walked by the robot's own agent while it was on its own (docs/onboard.md)
    points: int = 0  # turning points laid out
    seen: int = 0  # of them seen at least once
    unreachable: list[Vec2] = []  # points it could not get to
    home_failed: list[float] = []  # when it did not get onto its dock (it tries again by itself)
    walks: list[SentryWalk] = []
    events: list[SentryEvent] = []
    pauses: list[SentryPause] = []
    areas: list[SentryAreaReport] = []
    summed_at: float | None = None  # in records up to 0.4: when its last summary went out
    unseen_s: float | None = None  # the longest a point went between two passes in this stretch (s)...
    unseen_at: Vec2 | None = None  # ...and that point


class SentryLive(Model):
    session: str
    trigger: Literal["schedule", "manual"]
    phase: Literal["resting", "walking", "looking", "guarding", "paused", "returning"]
    why: Literal["patrol", "someone", "someone_else", "estop", "battery", "stuck", "guard"] | None = None  # paused: why
    until: float  # the stretch ends
    next_walk: float | None = None  # resting: it sets off again
    walk_until: float | None = None  # walking: it heads home
    target: Vec2 | None = None  # the point it is heading for
    points: int
    seen: int
    event: SentryEvent | None = None  # looking at it closer, or guarding it
    events: int = 0
    quiet_people: bool = False  # nobody told about people for the rest of the stretch
    agent: bool = False  # an agent answers (smoke and somebody lying down need one)
    changed: list[ChangedSetting] = []  # different for this stretch
    areas: list[SentryAreaOnce] = []  # places seen more often this stretch


# ---------- the guard (guard.py, docs/guard.md) ----------

class GuardSighting(Model):
    """Somebody (perhaps) the lidar saw moving, and what came of it."""
    id: str
    at: float
    x: float  # where the lidar saw them (map frame, m)
    y: float
    # person: the agent (or the robot's detector) saw a person; unsure: too dark to tell; not_person: not one;
    # unseen: out of the front camera's view on the dock (the lidar's word only)
    verdict: Literal["person", "unsure", "not_person", "unseen"]
    by: Literal["agent", "detector", "dark", "lidar"]
    photo: str | None = None  # with the lights off
    lit_photo: str | None = None  # after the light went on
    originals: list[str] = []  # of these photos the one before people were masked is kept: GET .../originals/{photo}, admins only
    told: bool = False
    quiet: bool = False  # the same place told lately: kept, not told
    left: float | None = None  # when the lidar lost them


class GuardSession(Model):
    id: str
    started: float
    ended: float | None = None
    until: float | None = None  # when it was to end; None: until Stop
    where: Literal["dock", "spot"]
    spot: Pose | None = None
    map_id: str | None = None
    outcome: Literal["running", "stopped", "ended", "failed"] = "running"  # stopped: Stop; ended: its time came
    note: Note | None = None  # why it failed
    sightings: list[GuardSighting] = []
    charges: int = 0  # times it went home from its spot to charge


class GuardMark(Model):
    """Where somebody (perhaps) was seen, for the map: x, y (map frame) and what the picture said."""
    x: float
    y: float
    verdict: Literal["person", "unsure", "not_person", "unseen"]


class GuardLive(Model):
    session: str
    where: Literal["dock", "spot"]
    spot: Pose | None = None
    # going: to its place; learning: how the room looks; watching; looking: at somebody; charging: on the dock,
    # watching from there; returning: to the spot after charging
    # going_home: over, and only driving back to its dock
    phase: Literal["going", "learning", "watching", "looking", "charging", "returning", "going_home"]
    until: float | None = None
    sightings: int = 0
    told: int = 0
    target: Vec2 | None = None  # somebody being watched (map frame)
    lit: bool = False
    agent: bool = False  # an agent answers whether it is a person
    marks: list[GuardMark] = []  # this guard's sightings, for the map
    changed: list[ChangedSetting] = []  # different for this guard


class VolumeInfo(Model):
    volume: int


# ---------- patrols (REST) ----------

ID = r"^[A-Za-z0-9_-]{1,64}$"


class PatrolCheck(Model):
    """Something to check at a stop (a door shut, a window shut, the lights off, nobody there, or anything else),
    asked of an agent with a photo (asks.py). Worded positively ("Is anyone there?", not "Is nobody there?": a
    vision model answered that one "no" while saying it saw nobody, 2026-11-12), with the answer all is right at."""
    id: str = Field(pattern=ID)
    kind: Literal["door_closed", "window_closed", "lights_off", "nobody", "custom"]
    question: str = Field(min_length=1, max_length=300)
    expect: Literal["yes", "no"] = "yes"  # the answer when all is as it should be
    yaw: float | None = None  # face this way (map frame) for the photo; None: as the stop faces
    light: bool = True  # the front light on for this photo only (off for "lights_off": it would light the room)


class PatrolCheckResult(Model):
    id: str
    kind: str
    question: str
    photo: str | None  # the photo it was asked about (masked, as stored)
    answer: Literal["yes", "no", "unsure"] | None  # None: no agent answered
    note: str = ""
    by: str | None = None
    ok: bool | None  # yes: as it should be; no: not; None: unknown


class PatrolStop(Model):
    """A stop: a saved place on the robot (its position follows the robot's own copy) or a point with a heading."""
    id: str = Field(pattern=ID)
    name: str = Field(min_length=1, max_length=100)
    place: str | None = Field(default=None, max_length=200)  # saved place id; x, y are its last known position
    x: float
    y: float
    yaw: float | None = None  # heading at a point; None faces the way it came (a place uses its own)
    cameras: list[str] = Field(default=["front"], max_length=8)
    dwell: float = Field(default=2.0, ge=0, le=120)  # seconds to stand still before the photos
    note: str = Field(default="", max_length=500)  # what to check here
    checks: list[PatrolCheck] = Field(default=[], max_length=12)  # door, window, lights, nobody... (docs/patrol.md)


class PatrolOptions(Model):
    trail: bool = True  # the path driven, every camera about once a second, and what that covers (patrol-v2.md)
    people: bool = True  # note where people were met
    obstacles: bool = True  # things in the corridor the trial run did not see
    light: bool = True  # lights on during the run (the back one too while the back camera records)


class PatrolSchedule(Model):
    enabled: bool = False
    times: list[str] = Field(default=[], max_length=24)  # "HH:MM", server local time
    days: list[int] = Field(default=[0, 1, 2, 3, 4], max_length=7)  # 0 = Monday
    skip: list[str] = Field(default=[], max_length=366)  # "YYYY-MM-DD"


class PatrolTrial(Model):
    """The full trial run that validated a route, and what the route looked like then."""
    run: str
    at: float
    geometry: str  # fingerprint of stops, zones and saved places


class PatrolLookPoint(Model):
    """Where runs stop and turn to photograph what the cameras miss on the way (patrol-v2.md, coverage)."""
    x: float
    y: float
    yaws: list[float]  # headings to photograph from here, every camera at each
    leg: int  # stops reached before it: 0 on the way to the first stop, the number of stops on the way home
    gain: int  # cells of surface it adds


class PatrolLookPlan(Model):
    """A route's look points and the run they were worked out from. Stale once the route's fingerprint changes."""
    points: list[PatrolLookPoint] = []
    run: str
    geometry: str  # the route's fingerprint then
    at: float
    before: float  # that run's coverage (0 to 1) without look points
    expected: float  # with them


class PatrolRoute(Model):
    id: str = Field(pattern=ID)
    name: str = Field(min_length=1, max_length=100)
    map_id: str
    stops: list[PatrolStop] = Field(default=[], max_length=50)
    options: PatrolOptions = PatrolOptions()
    schedule: PatrolSchedule = PatrolSchedule()
    trial: PatrolTrial | None = None  # set by the server; None or out of date means a trial run is due
    validated: bool = False  # set by the server: the trial still matches stops, zones and places
    look: PatrolLookPlan | None = None  # set by the server; shown only while it matches the route


class PatrolRunStop(Model):
    id: str
    name: str
    x: float  # where it was during the run
    y: float
    note: str  # what to check here, as it was during the run
    state: Literal["reached", "skipped", "not_started"]
    at: float | None = None  # when it was reached or given up
    reason: Note | None = None  # why it was skipped
    photos: list[str] = []
    checks: list[PatrolCheckResult] = []


class PatrolFinding(Model):
    """Something noticed on the way: a thing in the corridor the trial run did not see, a person met, a place where
    the robot was stuck, or where it left the planned route by much."""
    id: str
    kind: Literal["obstacle", "person", "stuck", "detour"]
    at: float
    x: float
    y: float
    after: str  # the stop it had left ("" = the dock)...
    before: str  # ...and the one it was heading for ("" = the dock)
    photo: str | None = None
    size: float | None = None  # m across (obstacles)
    stage: Literal["candidate", "finding"] = "finding"  # an obstacle is a candidate until the next run sees it again
    normal: bool = False  # someone said this is normal; it joins the baseline


Severity = Literal["low", "medium", "high"]


class PatrolEventType(Model):
    """Something patrols watch for, and what happens when it is found (docs/patrol-v2.md)."""
    id: str = Field(min_length=1, max_length=40)
    name: str = Field("", max_length=40)  # a built-in event is named by the page in its own language
    look_for: str = Field("", max_length=200)  # what an agent should look for in the photos
    live: bool = False  # looked for while the robot drives; otherwise reported when the run ends
    severity: Severity = "medium"
    reaction: Literal["notify", "look_closer"] = "notify"
    tell: bool = False  # sent to the channels set up (notify.py)
    builtin: bool = False


ChannelKind = Literal["discord", "slack", "telegram", "line", "webhook"]


class ChannelInfo(Model):
    """Somewhere messages can go (notify.py), as the page sees it: what it needs to post never leaves the server."""
    kind: ChannelKind
    ready: bool  # set up
    on: bool = True
    hint: str = ""  # the last few characters of its webhook URL or token, to recognise it
    mention: str = ""  # Discord, Slack: put in front of messages somebody has to act on, e.g. @here, <!here>
    target: str = ""  # Telegram: the chat; LINE: a user, group or room (empty: everyone who added the account)


class ChannelUpdate(Model):
    secret: str | None = Field(None, max_length=500)  # its webhook URL or token; None keeps the stored one
    on: bool = True
    mention: str = Field("", max_length=100)
    target: str = Field("", max_length=100)


class TelegramChatsRequest(Model):
    secret: str | None = Field(None, max_length=500)  # the bot's token; None: the stored one


class TelegramChat(Model):
    id: str
    name: str


class ChannelTest(Model):
    ok: bool
    detail: str = ""  # why not


class MessageSettings(Model):
    """What messages say and which go out, whatever channel they go to."""
    link: str = Field("", max_length=200)  # this cockpit's address as people open it, for links in messages
    digest: str = Field("07:00", pattern=HHMM + "|^$")  # when the one message on how the night went goes out; "": none
    foreign: bool = True  # a message when somebody else starts a command on the robot or takes manual control
    offline: bool = True  # a message when the robot stops answering for a while, and when it is back
    language: Literal["en", "zh-TW", "ja"] = "en"  # of the messages: the page's language when last saved


class AuditEntry(Model):
    """Something somebody did (docs/audit.md)."""
    at: float
    who: str  # the account's name; "" for the token and for a network that needs no login
    role: str
    ip: str
    device: str = ""  # the kind of device and browser
    # login, login_failed, logout; request: a change over HTTP ("PUT /api/patrol/settings"); command: a message from the
    # page ("patrol_start"); drive: driving by hand, from taking the controls to letting go
    action: Literal["login", "login_failed", "logout", "request", "command", "drive"]
    what: str = ""
    detail: str = ""  # JSON: a command's fields, a drive's from, to and metres; never a request's body
    ok: bool = True


class IncidentSettings(Model):
    """Which alerts become incidents somebody takes and closes, and the reminders while nobody has (incidents.py)."""
    # event ids (PatrolEventType.id: person_down, smoke_fire, after_hours, new_object, check_failed, custom ones) and
    # "stuck" (the sentry stuck where it stands)
    kinds: list[Annotated[str, Field(min_length=1, max_length=40)]] = ["person_down", "smoke_fire"]
    remind_min: int = Field(5, ge=1, le=120)  # nobody has taken it this long: told again
    reminders: int = Field(3, ge=0, le=10)  # this many times
    escalate_to: ChannelKind | None = None  # then once to this channel, also when it is off for other messages


IncidentOutcome = Literal["real", "false_alarm", "fixed_thing"]


class IncidentStep(Model):
    """Something that happened to an incident."""
    at: float
    what: Literal["taken", "reminded", "escalated", "closed", "robot"]  # robot: somebody pressed Continue or Dock
    by: str = ""  # the account's name; "" when it has none (a token, a network that needs no login)
    note: str = ""


class Incident(Model):
    """An alert somebody has to see to (docs/incidents.md)."""
    id: str
    kind: str  # IncidentSettings.kinds; "reported": somebody had the assistant write it down
    source: Literal["patrol", "sentry", "guard", "assistant"]
    ref: str  # the run, sentry stretch, guard session or assistant's task
    target: str = ""  # in it: the stop, finding or change; the sentry event; the guard sighting
    title: str  # as told, in the messages' language
    where: str = ""
    photo: str | None = None  # the cockpit path of its photo
    at: float
    state: Literal["open", "taken", "closed"] = "open"
    taken_by: str | None = None
    taken_at: float | None = None
    closed_by: str | None = None
    closed_at: float | None = None
    outcome: IncidentOutcome | None = None
    note: str = ""  # what was done (closed as real)
    reminders: int = 0
    escalated: bool = False
    steps: list[IncidentStep] = []


class IncidentClose(Model):
    outcome: IncidentOutcome
    note: str = Field("", max_length=300)
    then: Literal["continue", "home"] | None = None  # the sentry guarding it, or a task on hold for it: go on or home (operators)


class CompareSettings(Model):
    """Comparing runs with earlier runs at the same time of day (patrol-v2.md)."""
    min_size: float = Field(0.15, ge=0.05, le=2.0)  # m: smaller changes are left out
    judged: int = Field(10, ge=0, le=50)  # changes a run hands to agents, largest first
    looks: bool = False  # compare photos too (with the look model); off: looks are only listed, on trial
    live: bool = False  # compare the lidar while driving too, handing changes to agents at once (the fast layer)
    persist: bool = True  # a change is told only when the route's last compared run had it too; the first time it is
    # only recorded (the summary lists it). Someone lying down, smoke and people after hours are told at once




class WorkHours(Model):
    """When people are expected. A run that starts outside these hours watches for "somebody there after hours";
    one that starts inside them does not, since people there are no news. Local time of the server."""
    days: list[Annotated[int, Field(ge=0, le=6)]] = [0, 1, 2, 3, 4]  # 0 Monday ... 6 Sunday
    start: str = Field("07:00", pattern=HHMM)
    end: str = Field("20:00", pattern=HHMM)  # not included; an end at or before the start ends the next day
    # days off besides the week's (public holidays, a typhoon day): nobody is expected all day
    holidays: list[Annotated[str, Field(pattern=r"^\d{4}-\d{2}-\d{2}$")]] = Field([], max_length=400)


class SentrySettings(Model):
    """The sentry (sentry.py, docs/sentry.md): after hours the robot walks about by itself and watches for somebody
    there, smoke or flames and somebody lying on the floor."""
    scheduled: bool = False  # on by itself in its hours; off: only from Start
    start: str = Field("22:00", pattern=HHMM)  # on work days, from...
    end: str = Field("06:00", pattern=HHMM)  # ...until (the next morning, when at or before the start); days off: all day
    walk_min: int = Field(15, ge=1, le=120)  # walking...
    rest_min: int = Field(15, ge=1, le=240)  # ...then this long on the dock, in turn
    spacing_m: float = Field(3.0, ge=1.0, le=5.0)  # between the points it turns round at
    # a point is this far from the map's walls at least: nearer, a Kachaka's own planner may find the way too narrow
    # (on 2026-12-02 one 0.35 m from a desk had been given up on 72 times, the robot saying 22002, road too narrow)
    wall_m: float = Field(0.45, ge=0.2, le=1.0)
    speak: bool = True  # it speaks to somebody it meets (off: it says nothing, as when people work there)
    say: str = Field("", max_length=200)  # said to somebody it meets; empty: a greeting in the messages' language
    mask_sent: bool = True  # people masked in the photos sent too (its records always mask the trail)


class GuardSettings(Model):
    """The guard (guard.py, docs/guard.md): the robot stands at one place and tells when somebody turns up."""
    learn_s: int = Field(60, ge=10, le=600)  # how long it records the room before it watches
    min_width: float = Field(0.2, ge=0.05, le=1.0)  # a clump of lidar points this wide...
    max_width: float = Field(0.8, ge=0.2, le=2.0)  # ...to this wide is somebody perhaps,
    moving_s: float = Field(1.0, ge=0.2, le=10.0)  # once it keeps moving this long
    gone_s: int = Field(30, ge=5, le=600)  # unseen this long: gone
    quiet_min: int = Field(10, ge=0, le=240)  # the same place is not told again for this long
    same_m: float = Field(1.5, ge=0.3, le=5.0)  # within this of a place told about is the same place
    follow: bool = True  # on a spot, it turns to keep them in view
    lights: bool = True  # the front light goes on last
    speak: bool = False  # and the sentry's line is said
    tell_unsure: bool = True  # somebody perhaps (too dark to tell) is told too
    mask_sent: bool = True  # people masked in the photos kept and sent (as the sentry's)
    mention_sure: bool = True  # the mention, somebody the agent saw
    mention_unsure: bool = False  # the mention, somebody perhaps
    home_at: int = Field(30, ge=15, le=80)  # on a spot, home to charge at this battery...
    back_at: int = Field(90, ge=40, le=100)  # ...and back to it at this


class PatrolSettings(Model):
    events: list[PatrolEventType]
    messages: MessageSettings
    compare: CompareSettings = CompareSettings()
    hours: WorkHours = WorkHours()
    sentry: SentrySettings = SentrySettings()
    guard: GuardSettings = GuardSettings()
    incidents: IncidentSettings = IncidentSettings()


class PatrolSettingsUpdate(Model):
    events: list[PatrolEventType]
    compare: CompareSettings | None = None  # None keeps the stored ones
    hours: WorkHours | None = None  # None keeps the stored ones
    sentry: SentrySettings | None = None  # None keeps the stored ones
    guard: GuardSettings | None = None  # None keeps the stored ones
    messages: MessageSettings | None = None  # None keeps the stored ones
    incidents: IncidentSettings | None = None  # None keeps the stored ones


class AnnotationRequest(Model):
    """An agent's verdict on one stop, finding or change of a run (experimental)."""
    target: str  # a stop, finding or change id of the run
    verdict: Literal["normal", "abnormal", "unclear"]  # unclear: the photos do not show it well enough to tell
    severity: Severity | None = None  # for abnormal
    note: str = Field("", max_length=200)  # one line
    by: str = Field("agent", min_length=1, max_length=40)  # who said it; a new verdict from the same one replaces the old
    event: str | None = Field(None, max_length=40)  # the patrol event it matched (PatrolEventType.id), if any
    x: float | None = None  # where it is on the map, when the agent can tell
    y: float | None = None


class PatrolLookAsk(Model):
    """An agent asks the run driving now for a closer look (stage B, docs/patrol.md#agent-api): at a stop or finding
    of the run, from a spot if it gives one, facing a heading if it gives one, after waiting a while if it asks."""
    target: str = Field(min_length=1, max_length=40)  # a stop or finding id of the run
    x: float | None = None  # the spot to look at, on the map; without it, where the stop's photos were taken
    y: float | None = None
    yaw: float | None = None  # then face this heading (rad, map frame) before the photos
    wait_s: float = Field(0.0, ge=0, le=60)  # stand this long before the photos (to let a door open, a light settle)
    note: str = Field("", max_length=200)  # why, one line: kept with the look
    by: str = Field("agent", min_length=1, max_length=40)


class PatrolLook(Model):
    """A closer look a run took: it stopped, turned to (and if it could, drove up to) a spot and photographed it."""
    at: float
    event: str  # the event it matched, or "agent:<name>" for one an agent asked for directly
    target: str  # the stop or finding that was judged
    x: float | None = None  # the spot, when known
    y: float | None = None
    outcome: Literal["approached", "turned", "here"]  # drove up to it, only turned toward it, or looked from where it was
    photos: list[str] = []
    yaw: float | None = None  # the heading it was asked to face
    wait_s: float = 0.0
    note: str = ""


class AgentPlan(Model):
    """Steps an agent sends for the cockpit to run (stage C, docs/patrol.md#agent-api), as a sentence's plan runs:
    go to a saved place or a point on the map, home, photo, speak, wait, a patrol route."""
    steps: list[AssistantStep] = Field(min_length=1, max_length=30)
    by: str = Field("agent", min_length=1, max_length=40)


class AgentStep(Model):
    """One step an agent has the cockpit do; the answer comes once it is over."""
    step: AssistantStep
    by: str = Field("agent", min_length=1, max_length=40)


class PatrolAnnotation(AnnotationRequest):
    kind: Literal["stop", "finding", "change"]
    at: float


class TrailPoint(Model):
    t: float
    x: float
    y: float
    yaw: float
    photo: str | None = None  # a photo was taken here


class PatrolFrame(Model):
    """A photo a run took, with where its camera stood and looked (map frame) when it was taken."""
    t: float
    camera: str
    x: float
    y: float
    yaw: float
    photo: str | None  # None once the trail's keeping time is over
    look: int | None = None  # taken at this look point (index in the route's plan)
    masked: list[tuple[int, int, int, int]] = []  # areas of the photo masked for privacy (x0, y0, x1, y1, pixels)


class PatrolTrack(Model):
    """The path a run drove, about once a second; the photos taken on the way (`frames`, both cameras; older runs
    have front-camera photos on the points instead)."""
    points: list[TrailPoint] = []
    frames: list[PatrolFrame] = []


class PatrolBlindSpot(Model):
    x: float
    y: float
    size: float  # m across
    cells: int


class PatrolCoverage(Model):
    """How much of what the lidar saw within `reach` of the path the cameras photographed (patrol-v2.md)."""
    reach: float  # m
    light: float  # how far a camera frame counts as seeing, m
    target: int  # cells of surface
    covered: int
    frames: int
    blind: list[PatrolBlindSpot] = []  # largest first
    looks: int = 0  # look points photographed
    looks_missed: int = 0  # look points it could not get to


class PatrolChange(Model):
    """Something that differs from earlier runs at the same time of day: occupied now where they saw free floor
    (new), or free now where they found something (gone). Photos: this run's best view of it, and the reference
    run's view from about the same spot."""
    id: str
    kind: Literal["new", "gone", "look"]  # look: the same shape, a different look in the photos
    x: float
    y: float
    size: float  # m across
    in_way: bool = False  # it reaches into the corridor band beside the route: something new in the way
    varies: bool = False  # cells that usually vary (chairs at desks); reported only when the change is large
    photo: str | None = None
    ref_run: str | None = None
    ref_photo: str | None = None
    box: tuple[int, int, int, int] | None = None  # where it is in the photo (x0, y0, x1, y1 pixels), when known
    ref_box: tuple[int, int, int, int] | None = None  # and in the reference photo
    judged: bool = False  # handed to agents (the largest few)
    trial: bool = False  # a look change while comparing looks is on trial: listed only, no alert, no agent
    live: bool = False  # noticed while driving (the fast layer) and handed to agents then
    normal: bool = False  # someone said this is normal: it is not reported again


class PatrolSeenThing(Model):
    """A thing one of two photos of a stop shows and the other does not."""
    name: str
    what: Literal["new", "gone"]
    box: tuple[float, float, float, float]  # (x0, y0, x1, y1), shares of the photo: this run's for new, the earlier one's for gone


class PatrolSeen(Model):
    """What differs between a stop's photo and an earlier run's of the same stop, found from the photos alone. Only
    recorded, not told."""
    id: str
    stop: str
    camera: str
    photo: str
    ref_run: str
    ref_photo: str
    at: float
    things: list[PatrolSeenThing]
    matters: bool = False  # not an everyday change (a chair moved)
    note: str = ""  # one sentence: what is different
    said: Literal["real", "normal"] | None = None  # what somebody who looked at it said


class PatrolSeenSaid(Model):
    said: Literal["real", "normal"] | None


class PatrolCoverageCells(Model):
    """The cells behind a run's coverage, for drawing: (i, j) holds x from i * cell to (i + 1) * cell."""
    cell: float
    target: list[tuple[int, int]] = []
    covered: list[tuple[int, int]] = []


class PatrolRun(Model):
    id: str
    route: str
    name: str
    map_id: str | None = None  # the map it ran on (older runs: the route's map then)
    trial: bool
    trigger: Literal["manual", "schedule"]
    started: float
    ended: float | None = None
    outcome: Literal["running", "completed", "incomplete", "aborted", "skipped", "missed"]
    onboard: bool = False  # driven by the robot's own agent while it was on its own (docs/onboard.md)
    reason: Note | None = None  # why it was aborted, skipped or missed
    stops: list[PatrolRunStop] = []
    docked: bool = False  # back on the dock at the end
    distance: float = 0.0  # m
    findings: list[PatrolFinding] = []
    baseline: bool = False  # this run recorded the corridor baseline instead of comparing with it
    trail_cleared: bool = False  # the trail photos were past their keeping time and are gone
    looks: list[PatrolLook] = []  # closer looks taken during the run
    coverage: PatrolCoverage | None = None  # with the trail option, once the run has ended
    compared: int = 0  # earlier runs at the same time of day this one was compared with
    changes: list[PatrolChange] = []  # what differs from them, largest first
    annotations: list[PatrolAnnotation] = []  # what agents said about stops and findings (kept in their own file)
    seen: list[PatrolSeen] = []  # what the stops' photos show against the earlier run's (kept in their own file)


class PatrolEventStop(Model):
    id: str
    name: str
    note: str = ""  # what to check here
    x: float
    y: float
    cameras: list[str] = []


class PatrolEventMsg(Model):
    """What a patrol run does, as it happens, for agents watching (experimental). Pages ignore these."""
    t: Literal["patrol_event"] = "patrol_event"
    seq: int  # counts up from 1 since the server started
    event: Literal["started", "arrived", "photo", "finding", "change", "looked", "ended", "annotated"]
    at: float
    run: str
    route: str
    stops: list[PatrolEventStop] = []  # started: the stops in order
    events: list[PatrolEventType] = []  # started: what to look for (a verdict may name one of them)
    stop: PatrolEventStop | None = None  # arrived, photo
    camera: str | None = None  # photo
    photo: str | None = None  # photo: GET /api/patrol/runs/{run}/photos/{photo}, add ?raw=1 for the unmasked frame
    purpose: Literal["stop", "ahead"] | None = None  # photo: at the stop, or what was ahead when it was unreachable
    ref_run: str | None = None  # photo at a stop: the latest earlier run at the same time of day that photographed it
    ref_photo: str | None = None  # ...and that photo, same camera (fetch it masked, without ?raw=1)
    finding: PatrolFinding | None = None  # finding
    change: PatrolChange | None = None  # change: before ended; photos are masked (GET without ?raw=1)
    outcome: Literal["completed", "incomplete", "aborted"] | None = None  # ended
    annotation: PatrolAnnotation | None = None  # annotated
    look: PatrolLook | None = None  # looked: a closer look taken, its photos fetched like a stop's


class AskMsg(Model):
    """A question about what a camera sees, for an agent to answer (asks.py). The photo: GET /api/asks/{id}/photo
    (unmasked, agent hosts only); the answer: POST /api/asks/{id}/answer, within timeout_s."""
    t: Literal["ask"] = "ask"
    seq: int = 0  # counts up with patrol events, for agents picking up where they were
    id: str
    at: float
    # a checkpoint's condition (yes: as it should be), something sought (yes: in view), what the sentry watches for
    # (yes: smoke or flames there, the person lying on the floor)
    kind: Literal["check", "find", "sentry", "other"]
    question: str  # in plain words, answerable yes or no from the photo
    camera: str
    x: float | None = None  # where the camera stood and looked (map frame)
    y: float | None = None
    yaw: float | None = None
    context: dict = {}  # what asked: a run, a point
    timeout_s: float


class AskAnswer(Model):
    """An agent's answer to an AskMsg."""
    answer: Literal["yes", "no", "unsure"]
    confidence: float | None = Field(None, ge=0.0, le=1.0)
    note: str = Field("", max_length=200)  # one line: what it saw
    box: tuple[float, float, float, float] | None = None  # where in the photo (x, y, w, h, pixels), for a find
    by: str = Field("agent", min_length=1, max_length=40)


ServerMsg = Annotated[Union[HelloMsg, StateMsg, ResultMsg, PongMsg, PatrolEventMsg, AskMsg], Field(discriminator="t")]


class CaptureEstimate(Model):
    """What a capture run with these settings should come to, before it starts."""
    path_m: float  # the way round, to every stop and home
    spins: int  # turns on the spot
    seconds: float
    photos: int
    bytes: int
    patrol_photos: int | None = None  # photos the route's last full patrol kept, to compare with
    fps: float  # frames per second a camera is taken to deliver
    places: list[tuple[float, float]] = []  # where it will turn (map frame)
    mask_load: float | None = None  # how busy masking will keep its thread (1: just keeping up); None: no detector
    dropped_share: float | None = None  # frames it will likely leave out, falling behind (never saved unmasked)
    tof_frames: int = 0  # depth frames, when kept (their bytes are in `bytes`)


class FollowSettings(Model):
    """How the robot follows a person (follow_me.py, docs/follow.md); kept on the server, set on the page."""
    distance_m: float = Field(default=1.0, ge=0.6, le=3.0)  # how far from them it keeps (robot centre to them)
    max_speed: float = Field(default=0.3, ge=0.05, le=1.5)  # m/s, at most the robot's own top speed
    max_turn: float = Field(default=0.8, ge=0.2, le=3.0)  # rad/s, likewise
    start_range_m: float = Field(default=2.5, ge=0.8, le=6.0)  # who it follows stands this close in front at the start
    start_cone_deg: float = Field(default=30.0, ge=5.0, le=60.0)  # and at most this far off straight ahead
    lost_after_s: float = Field(default=1.5, ge=0.3, le=10.0)  # seen by nothing this long: lost
    lidar_only_s: float = Field(default=4.0, ge=0.5, le=30.0)  # kept by the lidar alone this long, in view of the camera
    # but not seen by it: lost too (the lidar alone may have moved on to a chair)
    search: bool = True  # lost: turn round looking for them before giving up
    same_person: bool = True  # only the person it started with (told by the colours they wear), nobody else
    back_camera: bool = True  # look for them with the back camera as well while searching
    tof: bool = True  # the depth camera keeps hold of them up close, where the camera sees only legs
    speak: bool = True  # say when it starts, loses them, finds them again and stops


class CuteSettings(Model):
    """Cute mode (cute.py, docs/cute.md): someone crouches in front and claps toward the robot, as one calls a dog,
    and it comes over like a pleased dog. Kept on the server, set on the page."""
    enabled: bool = False  # watch for the call whenever the robot is idle
    max_range_m: float = Field(default=3.0, ge=0.8, le=5.0)  # the caller is this close at most...
    cone_deg: float = Field(default=35.0, ge=10.0, le=60.0)  # ...and this far off straight ahead at most
    crouch_height_m: float = Field(default=1.2, ge=0.6, le=1.6)  # their head lower than this: crouching
    claps: int = Field(default=4, ge=2, le=12)  # hand movements (together or apart) seen within window_s
    window_s: float = Field(default=3.0, ge=1.0, le=8.0)
    hold_s: float = Field(default=1.0, ge=0.0, le=5.0)  # crouched and clapping this long before it answers
    approach: bool = True  # come over to them (otherwise turn to them and play where it is)
    approach_m: float = Field(default=0.7, ge=0.4, le=2.0)  # how close it comes
    speed: float = Field(default=0.15, ge=0.05, le=0.4)  # m/s coming over: gently
    tilt_deg: float = Field(default=12.0, ge=0.0, le=30.0)  # the curious head tilt: a turn this far and back
    wag_deg: float = Field(default=10.0, ge=0.0, le=25.0)  # wagging: turns this far either way...
    wags: int = Field(default=3, ge=0, le=8)  # ...this many times...
    wag_period_s: float = Field(default=1.6, ge=0.8, le=4.0)  # ...each taking this long
    lights: bool = True  # eyes (front light) and tail (back light) take part
    speak: bool = True
    bark: str = Field(default="汪汪", max_length=40)  # what it says when it lifts its paw
    linger_s: float = Field(default=3.0, ge=0.0, le=20.0)  # it waits, facing them, this long at the end
    cooldown_s: float = Field(default=20.0, ge=3.0, le=600.0)  # after a greeting, no other for this long
    from_dock: bool = False  # called while on the dock: leave it to come over (otherwise eyes, tail and voice only)


class CutePerson(Model):
    distance: float  # m
    bearing: float  # rad, left positive
    height: float | None  # m, the top of their head, when the camera sees it
    crouched: bool
    claps: int  # hand movements in the last window_s
    box: tuple[float, float, float, float] | None = None  # front camera pixels


class CuteLive(Model):
    state: Literal["watching", "playing"]
    step: Literal["notice", "turn", "tilt", "come", "bow", "wag", "paw", "linger"] | None = None
    person: CutePerson | None = None
    note: Note | None = None
    last: float | None = None  # when it last greeted someone (unix s)


class FollowTarget(Model):
    x: float  # map frame
    y: float
    distance: float  # m, from the robot's centre
    bearing: float  # rad from straight ahead, left positive
    speed: float  # m/s, how fast they move
    seen_by: list[Literal["camera", "back_camera", "lidar", "tof"]]  # in the last half second


class FollowLive(Model):
    phase: Literal["leaving_dock", "looking", "following", "waiting", "lost", "searching"]
    since: float  # when this phase began (unix s)
    target: FollowTarget | None
    box: tuple[float, float, float, float] | None = None  # them in the front camera (pixels: x, y, w, h), when seen now
    note: Note | None = None  # what holds the robot up, from the drive loop


class FollowEnd(Model):
    reason: Literal["stopped", "lost", "nobody", "taken_over", "estop", "robot_error", "busy", "battery_low",
                    "no_sensors", "dock"]
    at: float


class GuideLive(Model):
    phase: Literal["leaving_dock", "looking", "leading", "waiting", "searching"]
    since: float  # when this phase began (unix s)
    to_name: str
    goal: tuple[float, float]  # map frame
    target: FollowTarget | None  # the person, when seen lately
    left_m: float | None = None  # how far the way still goes
    note: Note | None = None  # what holds the robot up
    changed: list[ChangedSetting] = []  # different this time


class GuideEnd(Model):
    reason: Literal["arrived", "stopped", "lost", "nobody", "no_route", "route_failed", "estop", "robot_error",
                    "battery_low", "no_sensors", "dock", "taken_over"]
    at: float


class CaptureLive(Model):
    run: str
    name: str
    phase: Literal["starting", "driving", "turning", "returning", "working_out"]
    started: float
    photos: int
    bytes: int
    dropped: int  # frames left out because masking fell behind (never saved unmasked)
    spins_done: int
    spins_planned: int
    eta: float | None = None  # when it should be done (unix s)


class CaptureQuality(Model):
    """Which surfaces the lidar saw near the way are photographed clearly enough, and where to turn for the rest."""
    targets: int
    clear: int
    blind: list[PatrolBlindSpot] = []  # unclear places, largest first
    respins: list[tuple[float, float]] = []  # where a re-shoot should turn (map frame)


class CaptureForecast(Model):
    """How well a plan should photograph the place for a reconstruction, before it runs (forecast.py): the surfaces
    near its way, by map cell, good (from enough directions and two places at least), weak (seen, not both) or
    missed; and the turns that share nothing with any place near them."""
    version: int | None  # of the plan it was worked out for
    cell: float  # m
    good: list[tuple[int, int]]
    weak: list[tuple[int, int]]
    missed: list[tuple[int, int]]
    share: float  # good, of all
    lonely: list[tuple[float, float]]  # turns (map frame)
    seconds: float  # how long it took


class CaptureMissedTurn(Model):
    x: float  # map frame
    y: float
    reason: str  # "spin_blocked" (something in the way), "no_way" (it could not get there), ...


class CaptureSummary(Model):
    """What a run's photos come to for a reconstruction (capture.summarize)."""
    usable: int  # photos a reconstruction would take: sharp enough, not masked much, not too dark, a step apart
    blurred: float  # shares of the photos: less sharp than half their camera's median...
    masked: float  # ...over a tenth masked for people...
    dark: float | None  # ...too dark to show anything (None: not measured, before 2026-11-12)
    forecast: float | None = None  # the share of surfaces the plan's forecast said would be good, if worked out


class CaptureChecks(Model):
    """Before a run sets off: what may spoil it (warnings, it sets off all the same)."""
    far: float | None  # how bright the upper half of the front camera's picture is (mean grey 0-255), when it sends
    dark: bool  # too dark for a reconstruction: the robot's own lamp moves with the camera (2026-11-11 night run)
    lights: bool  # the plan turns the robot's lights on
    blocked: list[tuple[float, float]]  # turns with something (seen by the lidar lately) where it turns
    seen_in: str | None = None  # the earlier run those things were seen in


class SceneBuild(Model):
    """A capture run sent off to be made into a scene ([capture] build: a command of your own writes this, docs/capture.md)."""
    state: Literal["running", "done", "failed"]
    stage: str = ""  # the step it is on, as "4 refine-first"
    detail: str = ""  # why it failed, or the result's numbers
    usdz: str | None = None  # where the scene landed
    started: float = 0.0
    updated: float = 0.0


class CaptureRun(Model):
    id: str
    route: str
    name: str
    plan: str | None = None  # the capture plan it drove...
    plan_version: int | None = None  # ...as it was then
    trigger: Literal["manual", "schedule"] = "manual"
    map_id: str | None = None
    settings: CaptureSettings
    points: list[tuple[float, float]] = []  # a re-shoot: only these places, no stops
    parent: str | None = None  # the run it re-shoots
    merged: list[str] = []  # an auto re-shoot's set: these runs' photos together (hard links), worked out as one
    started: float
    ended: float | None = None
    outcome: Literal["running", "completed", "stopped", "aborted", "skipped", "missed"]  # the last two: a start time
    note: Note | None = None  # why it stopped early, or did not set off
    photos: int = 0
    bytes: int = 0
    dropped: int = 0
    spins_done: int = 0
    spins_planned: int = 0
    spins_missed: int = 0  # places it could not turn at (something in the way, no route there)
    missed_turns: list[CaptureMissedTurn] = []  # which, and why
    tof_frames: int = 0  # depth frames kept (settings.tof), in tof/, with a point cloud of them (tof_points.ply)
    checks: CaptureChecks | None = None  # what was checked as it set off
    summary: CaptureSummary | None = None
    path_m: float = 0.0
    quality: CaptureQuality | None = None
    build: SceneBuild | None = None  # its photos made into a scene (reconstruct.json, written by the build command)


class CaptureSeries(Model):
    """An auto re-shoot, as kept in data/capture/series/<id>.json."""
    id: str
    plan: str
    name: str
    auto: CaptureAuto
    started: float
    ended: float | None = None
    runs: list[str] = []  # the plan's run, then the re-shoots, in order
    shares: list[float] = []  # photographed clearly, every run so far together, after each run
    merged: str | None = None  # the run holding all their photos together (the plan's run while there is one)
    outcome: Literal["running", "reached", "rounds_used", "no_more", "stopped", "failed"]
    note: Note | None = None  # stopped or failed: why


class CaptureSeriesLive(Model):
    id: str
    plan: str
    name: str
    round: int  # 0: the plan's run; 1 and on: the re-shoots
    rounds: int
    share: float | None  # photographed clearly so far, every run together
    target: float
    phase: Literal["capturing", "working_out", "charging", "returning"]
    since: float
    battery: int | None = None  # charging: now...
    charge_to: int | None = None  # ...and up to


class Sim2RealGap(Model):
    """How far the twin's run is from the real one, against how far another real run is (the ruler)."""
    twin: float  # twin against the real run
    ruler: float  # the other real run against it
    ratio: float | None  # twin / ruler: near 1, the twin is as close as another real run; None when the ruler is
    # about 0 (the real runs alike), when a ratio says nothing


class Sim2RealStop(Model):
    id: str
    name: str
    arrived_s: list[float | None]  # real, twin, ruler: seconds after setting off
    pose_m: list[float | None]  # twin, ruler: how far from where the real robot stood there
    heading_deg: list[float | None]  # twin, ruler: how far from the way it faced
    look: Sim2RealGap | None = None  # its photo: the share of patches unlike the real one's
    sharp: list[float | None] = []  # twin, ruler: its photo's sharpness over the real one's
    photos: list[str | None] = []  # real, twin, ruler


class Sim2RealPlace(Model):
    """Where the twin differs most from the real run."""
    kind: Literal["lidar_twin", "lidar_real", "look"]  # something only the twin's lidar found, only the real one's,
    # or a view that looks unlike
    x: float  # map frame
    y: float
    size: float  # lidar: m across; look: the share of patches unlike
    photos: list[str] = []  # look: the real frame, then the twin's


class Sim2RealReport(Model):
    """A twin run set against a real one of the same route (sim2real.py, docs/sim2real.md)."""
    id: str
    made: float
    status: Literal["working", "done", "failed"]
    note: str = ""  # failed: what went wrong
    route: str
    name: str
    real: str  # run ids: the real run, the twin's, and another real run as the ruler
    twin: str
    ruler: str
    started: list[float] = []  # real, twin, ruler
    brightness: list[float | None] = []  # real, twin, ruler: the stop photos' mean grey (0-255); far apart (day
    # against night), the looks are not comparable
    lidar: Sim2RealGap | None = None
    lidar_cells: list[int] = []  # occupied cells near the way, twin only, real only
    look: Sim2RealGap | None = None  # frames along the way, paired by pose
    look_pairs: int = 0
    duration_s: list[float | None] = []  # real, twin, ruler
    distance_m: list[float] = []
    stops: list[Sim2RealStop] = []
    places: list[Sim2RealPlace] = []  # worst first


class Sim2RealInfo(Model):
    twin: str | None  # the twin's cockpit's data folder, when set and there
    twin_runs: list[PatrolRun]
    reports: list[Sim2RealReport]


class TwinSyncState(Model):
    """Patrol > Twin sync (twin_sync.py): whether the twin can be started here, and how it is now."""
    configured: bool  # [sim2real] twin_up and twin_down are set
    state: Literal["off", "starting", "on", "stopping"]
    failed: str | None = None  # the last start or stop's error (the end of its log)


class Sim2RealRequest(Model):
    real: str = Field(max_length=32)
    twin: str = Field(max_length=32)
    ruler: str = Field(max_length=32)


class CaptureTurn(Model):
    """A place a capture plan turns at (docs/capture-plans.md, Turns)."""
    x: float
    y: float
    sweep: tuple[float, float] | None = None  # None: a full turn; else from and to (rad, map frame), counter-clockwise
    speed: float | None = Field(default=None, ge=0.1, le=0.8)  # rad/s; None: the plan's spin_speed
    rounds: int = Field(default=1, ge=1, le=5)  # full turns: times round; a sector: sweeps, back and forth
    photograph: bool = True
    auto: bool = True  # placed by the layout; moved or added by hand: False
    heading: float = 0.0  # set by the server: the way the tour goes there
    # set by the server: what the place allows. none: no room, passed by; cut_off: the robot cannot get there from
    # the dock (keep-out zones or walls in the way), left out
    fits: Literal["full", "sector", "none", "cut_off"] = "full"


class CaptureLeg(Model):
    """A stretch of a plan's path, driven along in order by the cockpit itself (docs/capture-plans.md, Editing the
    path); the way between two legs, and to and from the dock, is the robot's own navigation."""
    points: list[tuple[float, float]] = Field(min_length=2, max_length=5000)
    speed: float | None = Field(default=None, ge=0.05, le=1.0)  # m/s; None: the plan's drive_speed
    photograph: bool = True
    frame_hz: float | None = Field(default=None, ge=0.5, le=15.0)  # None: the plan's
    # set by the server: it runs through a keep-out zone or a wall; cut_off: the robot cannot get to where it starts
    # from the dock (left out)
    issue: Literal["zone", "wall", "cut_off"] | None = None


class CaptureArea(Model):
    """The rectangle a plan tours (map frame) and how its default path is laid out (area.py)."""
    x1: float
    y1: float
    x2: float
    y2: float
    dead_ends: bool = False  # into narrow dead ends (aisles between desks) too
    two_lane_m: float = Field(default=1.0, ge=0.5, le=5.0)  # wall to wall at least this: two lanes
    lane_every_m: float = Field(default=1.0, ge=0.3, le=5.0)  # a turn this often on each of two lanes (staggered)
    single_every_m: float = Field(default=0.5, ge=0.2, le=5.0)  # and on one lane


class CaptureSchedule(Model):
    """When a plan starts by itself (server local time)."""
    enabled: bool = False
    once: list[str] = Field(default=[], max_length=50)  # "YYYY-MM-DDTHH:MM"
    times: list[str] = Field(default=[], max_length=24)  # "HH:MM", on each of `days`
    days: list[int] = Field(default=[0, 1, 2, 3, 4, 5, 6], max_length=7)  # 0 = Monday
    skip: list[str] = Field(default=[], max_length=366)  # "YYYY-MM-DD"


class CapturePlan(Model):
    """A capture plan (docs/capture-plans.md): an area, the tour over it and where it turns, what it records, when.
    Saved on its own, per map; every save is a new version, and each run records the version it drove."""
    id: str = Field(pattern=ID)
    name: str = Field(min_length=1, max_length=100)
    map_id: str
    version: int = 0  # set by the server
    saved: float = 0.0  # set by the server
    area: CaptureArea
    path: list[CaptureLeg] = Field(default=[], max_length=200)  # the tour, leg after leg
    turns: list[CaptureTurn] = Field(default=[], max_length=2000)
    left_out: list[list[tuple[float, float]]] = Field(default=[], max_length=500)  # dead ends not toured
    settings: CaptureSettings = CaptureSettings()  # what it records (route, spin_every_m, spin_at_stops: unused)
    schedule: CaptureSchedule = CaptureSchedule()


class CaptureLayout(Model):
    """An area's default tour, laid out (area.py) and not saved: the page puts it in a plan."""
    path: list[CaptureLeg]
    turns: list[CaptureTurn]
    left_out: list[list[tuple[float, float]]]
    two_lane_m: float  # metres of corridor toured as two lanes...
    one_lane_m: float  # ...and as one


class CaptureZigzag(Model):
    """A rectangle to sweep back and forth in lines `spacing_m` apart, along its longer side."""
    x1: float
    y1: float
    x2: float
    y2: float
    spacing_m: float = Field(default=1.0, ge=0.3, le=5.0)


class CaptureClash(Model):
    """A start time of a plan whose run would still be going when a patrol is due (or start while one is out)."""
    at: str  # the plan's start, "YYYY-MM-DDTHH:MM"
    route: str  # the patrol route's name
    patrol_at: str  # its start


class CaptureEstimateRequest(Model):
    """What to estimate: a plan as edited, or a route's run (its settings, and for a re-shoot the places to turn at)."""
    plan: CapturePlan | None = None
    settings: CaptureSettings | None = None
    points: list[tuple[float, float]] = Field(default=[], max_length=50)


class CaptureInfo(Model):
    defaults: CaptureSettings
    runs: list[CaptureRun]
    plans: list[CapturePlan]  # every plan on the current map, as last saved
    can_build: bool = False  # [capture] build is set: a run can be sent off to be made into a scene


class RouteRequest(Model):
    """Plan a route for a preview: from `start`, or from where the robot is now."""
    x: float
    y: float
    reach: bool = False  # the robot's own command does the last bit (a saved place, the dock)
    start: Vec2 | None = None


class MapMoving(Model):
    """Patrol routes and keep-out zones left on another map the cockpit kept (a map made again on the robot)."""
    from_map: str | None = None
    routes: list[str] = []  # their names
    zones: int = 0


class MapAlignment(Model):
    """How an old map lines up with the current one: turn by theta about the origin, then shift by (x, y)."""
    from_map: str
    x: float
    y: float
    theta: float
    share: float  # of the old map's walls that land on a wall of the current one (0 to 1)
    walls: list[Vec2] = []  # some of the old walls where they land, to show


class MapMoveRequest(Model):
    from_map: str = Field(min_length=1, max_length=200)
    x: float
    y: float
    theta: float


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
    keep_out: KeepOutDoc
    keep_out_update: KeepOutUpdate
    volume: VolumeInfo
    route_request: RouteRequest
    route_plan: RoutePlan
    patrol_route: PatrolRoute
    patrol_run: PatrolRun
    patrol_track: PatrolTrack
    patrol_coverage_cells: PatrolCoverageCells
    capture_info: CaptureInfo
    capture_run: CaptureRun
    capture_estimate: CaptureEstimate
    capture_estimate_request: CaptureEstimateRequest
    capture_plan: CapturePlan
    capture_forecast: CaptureForecast
    capture_summary: CaptureSummary
    capture_checks: CaptureChecks
    ask_answer: AskAnswer
    find_run: FindRun
    sentry_session: SentrySession
    guard_session: GuardSession
    incident: Incident
    incident_close: IncidentClose
    audit_entry: AuditEntry
    evidence_photos: EvidencePhotos
    sentry_areas_doc: SentryAreasDoc
    sentry_areas_update: SentryAreasUpdate
    sentry_points: SentryPoints
    sim2real_report: Sim2RealReport
    sim2real_request: Sim2RealRequest
    sim2real_info: Sim2RealInfo
    twin_sync_state: TwinSyncState
    capture_series: CaptureSeries
    delivery_run: DeliveryRun
    guide_settings: GuideSettings
    capture_area: CaptureArea
    capture_layout: CaptureLayout
    capture_clash: CaptureClash
    capture_zigzag: CaptureZigzag
    map_moving: MapMoving
    map_alignment: MapAlignment
    map_move_request: MapMoveRequest
    annotation_request: AnnotationRequest
    patrol_settings: PatrolSettings
    patrol_settings_update: PatrolSettingsUpdate
    follow_settings: FollowSettings
    cute_settings: CuteSettings
    health: HealthDoc
    webrtc_offer: WebRTCOffer
    webrtc_answer: WebRTCAnswer
    accounts_doc: AccountsDoc
    phone_links: PhoneLinks
    phone_scan: PhoneScan
    assistant_plan: AssistantPlan
    assistant_heard: AssistantHeard
    assistant_overheard: AssistantOverheard
    slash_commands: SlashCommands
    step_report: StepReport
    assistant_models: AssistantModels
    assistant_chat: AssistantChat
    assistant_chat_edit: AssistantChatEdit
    assistant_chats: AssistantChats
    assistant_memories: AssistantMemories
    assistant_shortcuts: AssistantShortcuts
    assistant_uploaded: AssistantUploaded
    place_notes: PlaceNotes
    own_place_new: OwnPlaceNew
    place_edit: PlaceEdit
    standing_order_switch: StandingOrderSwitch
    standing_orders: StandingOrders
    upcoming: Upcoming
    fleet_state: FleetState
    fleet_task_new: FleetTaskNew
    fleet_align: FleetAlign
    account_new: AccountNew
    account_change: AccountChange
    network_role: NetworkRole
    password_change: PasswordChange
    channel_info: ChannelInfo
    channel_update: ChannelUpdate
    channel_test: ChannelTest
    telegram_chats_request: TelegramChatsRequest
    telegram_chat: TelegramChat
    setup_info: SetupInfo
    kachaka_found: KachakaFound
    kachaka_try_request: KachakaTryRequest
    kachaka_try: KachakaTry
    ros2_topic: Ros2Topic
    robot_setup: RobotSetup
    setup_saved: SetupSaved
    drive_list: DriveList
    drive_record: DriveRecord
    drive_keep: DriveKeep


def json_schema() -> dict:
    return Protocol.model_json_schema(mode="serialization")


if __name__ == "__main__":
    print(json.dumps(json_schema(), indent=2, ensure_ascii=False))
