"""HTTP and WebSocket server: the page, camera streams, live state and robot commands."""
from __future__ import annotations

import asyncio
import base64
import collections
import math
import re
import subprocess
import typing
import gzip
import hmac
import json
import zipfile
import threading
import time
import traceback
import uuid
from datetime import date, datetime, timedelta
from dataclasses import replace
from pathlib import Path
from urllib.parse import urlparse

import numpy as np
import segno
from fastapi import FastAPI, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response, StreamingResponse
from pydantic import ValidationError
from starlette.requests import HTTPConnection
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from . import coverage as cv
from . import access, addressed, audit, commands, connect, doable, incidents, look, pacing, people, photos, privacy, reports, safety, service, tunnel, upcoming
from . import protocol as P
from . import webrtc as rtc
from . import zones as zone_ops
from .adapters.base import TAB, CommandResult, MapData, NotSupported, RobotAdapter, ShelfInfo
from .alerts import TEXT as ALERT_TEXT
from .alerts import Alerts
from . import actions as actions_mod
from . import ways as ways_mod
from . import orders as orders_mod
from .own_places import OwnPlaces, is_own
from . import hearing
from .asks import Asks, WithLooker
from .judge import Judge
from .patrol_judge import PatrolJudge
from .actions import DOCK, Doer, reason_of
from .assistant import Assistant, PlaceNotes, checked, vetted
from .models import Model as ModelSpec
from .models import Models
from .auth import (COOKIE, COOKIE_MAX_AGE, QR_S, AccountError, Accounts, Auth, Networks, Who, host_name,
                   private_name)
from .autohome import AutoHomeWatch
from . import capture_plans as cplans
from .capture import FAR_DARK, PHOTO_BYTES, CaptureRunner, CaptureStore, far_brightness
from .config import Config
from .corridor import BaselineStore
from .health import HEALTH_DAYS, STALE_S, HealthLog, summarize
from .lights import ReversingLight
from .geometry import to_world
from .cute import CuteMode, CuteSettingsStore
from .delivery import Delivery, DeliveryStore
from .files import write_text
from .finder import Finder, FindStore
from .follow_me import FollowMe, FollowSettingsStore
from .forecast import forecast as capture_forecast
from .guide import Guide, GuideSettingsStore
from . import maps as map_ops
from .maps import MapArchive, Move
from .onboard.gate import Gated
from .onboard.link import RECORD_UPLOAD_MAX, OnboardLink
from .files import own_dir
from .notify import Channels, ChannelError, ChannelStore, telegram_chats
from .people_log import PeopleLog
from .patrol import LOOK_MAX_PER_RUN, PatrolRunner, PatrolStore, geometry
from .recording import look_plan
from .reshoot import AutoReshoot, SeriesStore
from .patrol_settings import PatrolSettingsStore, SettingsError
from .planner import Planner
from .recording import Recorder
from .route_runner import Finish, RouteRunner
from .scheduler import BATTERY_MIN, QUIET_S, Jobs, Scheduler, patrol_jobs, slots_between
from . import drives as drives_mod
from .digest import Digest
from .drives import DriveRecorder, DriveStore
from .guard import Guard, GuardStore
from .lookout import Lookout, where_told
from .sentry import Sentry, SentryStore, in_hours
from .shelf_mover import SPACING_M, ShelfMover, place_of
from .sim2real import Sim2Real
from .dry_run import DryRun
from .twin_sync import TwinSync
from .teleop import Teleop
from .zones import ZoneStore

TASK_ID = re.compile(r"\d{8}-\d{6}")  # an assistant task (its photos)
PHOTO = re.compile(r"\d{8}-\d{6}/\d{2,3}\.jpg")
UPLOAD_MAX = 12_000_000  # bytes of a photo sent to the assistant
BODY_MAX = 2_000_000  # the most an ordinary request body may be before it is refused, read or not (LimitBody)
# The few endpoints that take a big upload read it in bounded pieces themselves (body_of); they get a higher cap.
BIG_BODY = re.compile(r"/api/(assistant/(chats/photo|hear|overhear)|onboard/(lease|records))$")
BIG_BODY_MAX = RECORD_UPLOAD_MAX + 1_000_000
LEASE_MAX = 5_000_000  # bytes of what an onboard agent asks: a line for each file it keeps a copy of
MOTION = {"depart", "home", "goto", "goto_pose", "move_shelf", "return_shelf", "patrol_start", "patrol_resume", "assistant_start",
          "capture_start", "capture_auto_start", "follow_start", "find_start", "delivery_start", "guide_start"}
# what else waits while the guard stands (docs/guard.md): it has the robot and its light
GUARD_HOLDS = {"cancel", "lights", "sentry_start", "cute_try"}
# A turn may be blocked by something the lidar saw in the latest run, again and again (15 scans at least), within
# 0.2 m and not on the map. Against the 2026-11-11 night run's own lidar this flagged 13 of its 90 turns, among them
# 7 of the 15 it could not make (wider or with fewer scans, far more turns that it did make). Coarse: a warning.
BLOCK_HITS, BLOCK_M = 15, 0.2
CAPTURE_NOTES = {"capture_running", "capture_nothing", "carrying_shelf", "unknown_route", "other_map", "patrol_running",
                 "unknown_plan", "follow_me_running", "find_running", "delivery_running", "guide_running"}
FOLLOW_NOTES = {"follow_me_running", "follow_me_unavailable", "patrol_running", "capture_running", "carrying_shelf",
                "estop_active", "robot_error"}
NEAR_SHELF_M = 1.0  # how near a shelf the cockpit drives before the robot's own command picks it up
OUT_M, OUT_V, OUT_S = 0.45, 0.12, 20.0  # out from under a shelf: how far, how fast, for how long at most
DELIVERY_NOTES = {"shelf_place", "delivery_running", "no_map", "no_route", "goal_in_zone", "place_missing", "shelf_other"}
GUIDE_NOTES = {"guide_running", "guide_unavailable"}
PATROL_CONTROL = {"patrol_pause", "patrol_resume", "patrol_skip", "patrol_end"}
AGENT = "agent:"  # how an agent's plan holds the controls: "agent:<its name>"
OWN_HOME_SHOWS_S = 3.0  # the robot's own return home, just started, shows as its running command within this
PERSIST_M = 0.5  # a change counts as still there when the last compared run had one of its kind this close
SAME_FRAME = 0.8  # a map drawn again with this share of its old walls still in place kept its frame
MAP_VERSION_S = 30.0  # how often the server asks whether the map was drawn again under the same id
STATE_HZ = 10


TRUSTED_PROXIES = ("127.0.0.1", "::1")  # whose X-Forwarded-For and X-Forwarded-Proto are believed


# The sentry's points keep this far from keep-out zones. From 2026-11-21 to 11-28 its two points 0.5 and 0.6 m from
# a zone were out of reach on most nights, and 19 of the 21 drives cancelled at a zone's edge were at that zone.
ZONE_ROOM_M = 0.8
STAND_DOWN_S = 15.0  # stood down for the way home, the modes get this long to have ended


def _log(msg: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} {msg}", flush=True)


class Events:
    """The latest patrol events and questions (asks.py), numbered, for every open connection to pick up (agents
    watch runs and answer questions this way)."""

    def __init__(self, keep: int = 200):
        self.lock = threading.Lock()
        self.items: collections.deque = collections.deque(maxlen=keep)
        self.follow: Callable[[P.PatrolEventMsg], None] | None = None  # the cockpit's own judge (patrol_judge.py)
        self.seq = 0

    def add(self, **fields) -> None:
        with self.lock:
            self.seq += 1
            msg = P.PatrolEventMsg(seq=self.seq, **fields)
            self.items.append(msg)
        if self.follow is not None:
            self.follow(msg)

    def add_ask(self, msg: P.AskMsg) -> None:
        with self.lock:
            self.seq += 1
            self.items.append(msg.model_copy(update={"seq": self.seq}))

    def since(self, seq: int) -> list:
        with self.lock:
            return [e for e in self.items if e.seq > seq]


class Shared:
    """What the robots of one cockpit share when it runs several (fleet.py): who may sign in, the models that mask
    people and compare looks, where notifications go, the tunnel and the ears. One robot makes its own."""

    def __init__(self, cfg: Config):
        own_dir(cfg.data_dir)
        self.accounts = Accounts(cfg.data_dir, token=bool(cfg.token))
        self.auth = Auth(cfg.token, cfg.allow_networks, self.accounts, cfg.names)
        self.people, self.masking = people.load(cfg.data_dir)
        self.look_model, self.looks_line = look.load(cfg.data_dir)
        self.channels = ChannelStore(cfg.data_dir)
        self.tunnel = tunnel.Tunnel(cfg.port, cfg.tunnel_token, cfg.tunnel_url) if cfg.tunnel else None
        self.ears = hearing.Ears(cfg.data_dir, cfg.whisper_model) if cfg.voice and hearing.available() else None


class Cockpit:
    """Everything the server needs at runtime, kept apart from the HTTP layer."""

    def __init__(self, cfg: Config, robot: RobotAdapter, shared: Shared | None = None):
        """`shared`: one of several robots (fleet.py), with what they share; None: the only one."""
        # The robot's onboard agent (docs/onboard.md): while the robot is on its own, the cockpit commands it not.
        # One robot only: robots of a fleet would share the token.
        self.onboard = (OnboardLink(cfg.data_dir, cfg.onboard_token, robot_host=lambda: cfg.adapter_options.get("host"),
                                    doing=self._doing, channels=lambda: self.channels.all(), lease_s=cfg.onboard_lease_s)
                        if cfg.onboard_token and not cfg.onboard and shared is None else None)
        if self.onboard is not None:
            robot = Gated(robot, self.onboard.on_own)
        self.handing_back = False  # the robot's agent: the cockpit is back, what runs here lets go
        self.cfg, self.robot = cfg, robot
        self.in_fleet = shared is not None
        shared = shared or Shared(cfg)
        self.closed = threading.Event()  # set by close(): the loops start() began end
        self.accounts = shared.accounts
        self.auth = shared.auth
        self.agents = Networks(cfg.agent_networks)  # network only: no token or account opens the agent calls
        self.names: dict[str, str] = {}  # open pages -> the account each is signed in with
        self.open_pages: set[str] = set()
        self.admins: set[str] = set()  # of those, and of the agents: signed in as an admin, who may save a place
        self.zone_store = ZoneStore(cfg.data_dir, model=P.KeepOut)
        # record-only areas: what patrols find changed in them is written down, never alerted (desks, a meeting room)
        self.record_only = ZoneStore(cfg.data_dir / "patrol", folder="record_only")
        self.map_archive = MapArchive(cfg.data_dir)
        self.map: MapData | None = None
        self.walls = np.empty((0, 2))  # occupied map cells (map frame), for what the lidar cannot see
        self.map_lock = threading.Lock()
        self.route = RouteRunner(robot, self.current_zones)
        self.shelves: dict[str, ShelfInfo] = {}  # as last read from the robot
        self.teleop = Teleop(robot, zones=self.current_zones, walls=lambda: self.walls,
                             nav_goal=lambda: self.route.leg_target,
                             shelf_body=lambda sid: self._carrying(self.shelves[sid]) if sid in self.shelves else None,
                             kept=cfg.data_dir / "estop.json")
        self.planner = Planner(safety.half_width(robot.body))
        self.people_log = PeopleLog(cfg.data_dir, robot, lambda: self.map_id) if cfg.people_log else None
        self.audit = audit.AuditLog(cfg.data_dir, pose=lambda: robot.get("pose")[1], owner=lambda: self.teleop.owner)
        self.shelf_mover = ShelfMover(robot, self.route, self.go,
                                      carried=lambda shelf: safety.half_width(self._carrying(shelf)),
                                      out=self._out_from_under, failed=self._shelf_failed)
        self.lights = P.Lights()
        self.reversing_light = ReversingLight(self._set_light, lambda: self.lights.back)
        self.places: list = []
        self.robot_places: list = []  # as the robot has them, without the changes made here (own_places.py)
        # the way home is the robot's own command (go_home found no route): the route run it came after
        self.own_home: int | None = None
        self.patrol_store = PatrolStore(cfg.data_dir)
        self.patrol_store.close_unfinished()
        self.baselines = BaselineStore(cfg.data_dir)
        self.events = Events()
        self.judge = Judge(lambda: self.models, lambda: self.patrol_settings.get().messages.language)
        self.asks = Asks(self.events.add_ask, self.judge)
        self.patrol_judge = PatrolJudge(self.judge, raw=lambda run, name: self.patrol.raw_photo(run, name), stored=self._stored_photo,
                                        annotate=lambda run, req: self.annotate(run, req), saw=self._saw)
        self.events.follow = self.patrol_judge.event
        self.records_rev = 0
        self.people, self.masking = shared.people, shared.masking  # how patrol photos are masked, said at start
        self.look_model, self.looks_line = shared.look_model, shared.looks_line  # comparing looks, if installed
        self.channels = shared.channels  # before the settings: it brings the old Discord ones over
        self.patrol_settings = PatrolSettingsStore(cfg.data_dir)
        self.alerts = Alerts(self.patrol_settings, Channels(self.channels), self._stored_photo,
                             settled=self._verdicts_in, verdicts=self._latest_verdicts, held=self._held,
                             near=self._place_near, jumped=lambda: self.health.jumped)
        if robot.foreign is not None:
            robot.foreign.notify = self._someone_else
        if hasattr(robot, "moved"):
            robot.moved = self.alerts.robot_moved
        self.patrol = PatrolRunner(robot, self.patrol_store, self.route, self.go_stop, self.go_home, self.fingerprint,
                                   set_light=self._light, battery_floor=cfg.autohome_battery,
                                   lights=tuple(w for w in ("front", "back") if f"lights_{w}" in robot.features),
                                   baselines=self.baselines, walls=lambda: self.walls, emit=self.events.add,
                                   people=self.people, hooks=self.alerts, zones=self.current_zones,
                                   compare_settings=self.patrol_settings.compare,
                                   map_move=lambda old, new: self.map_archive.move_between(old, new),
                                   look_model=self.look_model, ask=lambda *a: self.asks.ask(*a),
                                   go_look=lambda x, y, yaw: self.go(x, y, Finish(kind="point", yaw=yaw), "", reach=True))
        self.capture_store = CaptureStore(cfg.data_dir)
        self.capture_store.close_unfinished()
        self.capture_plans = cplans.PlanStore(cfg.data_dir)
        self.capture = CaptureRunner(robot, self.capture_store, self.route, self.teleop,
                                     go_point=lambda x, y, yaw: self.go(x, y, Finish(kind="point", yaw=yaw), "",
                                                                        reach=True),
                                     go_stop=self.go_stop, go_home=self.go_home, plan=self.plan,
                                     walls=lambda: self.walls, zones=self.current_zones, people=self.people,
                                     set_light=self._light,
                                     lights=tuple(w for w in ("front", "back") if f"lights_{w}" in robot.features),
                                     battery_floor=cfg.autohome_battery, home=self._dock_xy,
                                     plan_area=lambda run: (cplans.extent(p) if (p := self.capture_plans.plan(
                                         run.plan or "", run.plan_version)) else None),
                                     forecast=lambda run: (f.share if run.plan and (f := self.stored_forecast(
                                         run.plan, run.plan_version)) else None))
        self.twin = TwinSync(cfg.twin_url, cfg.twin_up, cfg.twin_down, cfg.data_dir, follow=cfg.twin_follow,
                             pose=self._pose, archive=self.map_archive, real_map=lambda: self.map)
        self.dry_run = DryRun(self.twin, pose=self._pose, zones=self.current_zones, route=self._route_here,
                              place=self._place, plan=self._way, on_dock=self._on_dock)
        self.sim2real = Sim2Real(cfg.data_dir, self.patrol_store, cfg.twin_data, look_model=self.look_model,
                                 leave_out=self._shelf_spots, archive=self.map_archive, now_map=lambda: self.map_id)
        self.series_store = SeriesStore(cfg.data_dir)
        self.series_store.close_unfinished()
        self.reshoot = AutoReshoot(robot, self.capture, self.series_store, start_capture=self.start_capture,
                                   go_home=self.go_home, route_done=self._route_done)
        self.follow_store = FollowSettingsStore(cfg.data_dir)
        self.follow = FollowMe(robot, self.teleop, self.follow_store, people=self.people, walls=lambda: self.walls,
                               battery_floor=cfg.autohome_battery, route=self._follow_route)
        self.cute_store = CuteSettingsStore(cfg.data_dir)
        self.cute = CuteMode(robot, self.teleop, self.cute_store, people=self.people, walls=lambda: self.walls,
                             light=self._light, depart=lambda: self.teleop.depart(None),
                             busy=lambda: self.busy_with() is not None or self.route.progress is not None
                             or self.shelf_mover.shelf is not None)
        speak = (lambda text: robot.speak(text)) if "speech" in robot.features else None
        self.find_store = FindStore(cfg.data_dir)
        self.finder = Finder(robot, self.teleop, self.find_store, self._find_places,
                             go=lambda x, y: self.go(x, y, Finish(kind="point", yaw=None), "", reach=True),
                             wait=self._route_done, go_home=self.go_home, asks=WithLooker(self.asks, lambda: self.models,
                                                                          lambda: self.assistant.lang),
                             people=self.people, say=speak, halt=self._halt)
        self.delivery_store = DeliveryStore(cfg.data_dir)
        self.delivery = Delivery(robot, self.delivery_store, move_shelf=self.move_shelf, mover=self.shelf_mover,
                                 go_home=self.go_home, route_done=self._route_done, halt=self._halt, say=speak)
        self.guide_store = GuideSettingsStore(cfg.data_dir)
        self.guide = Guide(robot, self.teleop, self.guide_store, self.route, go=self.go, halt=self._halt,
                           go_back=lambda p: self.go(p[0], p[1], Finish(kind="point", yaw=p[2]), "", reach=True),
                           go_home=self.go_home, people=self.people, walls=lambda: self.walls,
                           battery_floor=cfg.autohome_battery)
        self.health = HealthLog(cfg.data_dir, robot, lambda: self.patrol.live is not None,
                                offline=lambda back, since: self.alerts.offline(back, since))
        self.webrtc = rtc.WebRTC(robot, cfg.ice_servers) if rtc.available() else None  # optional: aiortc
        self.tunnel = shared.tunnel
        self.guard_store = GuardStore(cfg.data_dir)  # before the scheduler, which prunes it
        self.scheduler = Scheduler(cfg.data_dir / "patrol" / "schedule.json", [
            patrol_jobs(self.patrol_store, self._schedulable, lambda rid: self.start_patrol(rid, "schedule"),
                        self.departure_blocker,
                        told=lambda route, slot, code: self.alerts.patrol_skipped(route.name, slot.timestamp(), code)),
            Jobs("capture", items=lambda: [p for p in self.capture_plans.plans(self.map_id or self.map_archive.current())
                                           if p.schedule.enabled],
                 start=lambda pid: self.start_capture(None, plan_id=pid, trigger="schedule"),
                 blocker=self.capture_blocker, record=self._capture_not_started),
            Jobs("order", items=lambda: self.orders.timed(), start=lambda oid: self.orders.run(oid),
                 blocker=lambda oid: self.departure_blocker(), record=lambda *a: self.orders.skipped(*a)),
        ], prune=[self.patrol_store.prune, self.capture_store.prune, self.guard_store.prune], held=self.on_own)
        self.sentry_areas = ZoneStore(cfg.data_dir / "patrol", folder="sentry_areas", model=P.SentryArea)
        self.sentry_range = ZoneStore(cfg.data_dir / "patrol", folder="sentry_range")  # at most one per map
        self.sentry_store = SentryStore(cfg.data_dir)
        self.alerts.where = lambda x, y: self.report_where(self.map_id)(x, y)
        self.incidents = incidents.Desk(incidents.IncidentStore(cfg.data_dir), self.patrol_settings,
                                        self.alerts.channels, photo=self._incident_photo)
        self.alerts.room = lambda x, y: self.report_where(self.map_id).near(x, y)
        self.alerts.desk = self.incidents
        self.digest = Digest(cfg.data_dir, self.patrol_settings, sessions=self.sentry_store.sessions_since, runs=self.patrol_store.runs_since,
                             incidents=self.incidents.store.since, near=lambda map_id, x, y: self.report_where(map_id).near(x, y),
                             why=lambda code: self.alerts.why(code), busy=lambda: self.patrol.live is not None or self.patrol_judge.busy,
                             judged=lambda: self.judge.set, post=lambda m: self.alerts.channels.post(False, m))
        self.alerts.log, self.alerts.blind = self.digest.told, self.digest.blind
        self.sentry_layout: tuple | None = None  # (map, zones revision, spacing) -> the turning points
        self.sentry = Sentry(robot, self.teleop, self.sentry_store,
                             settings=lambda: (self.patrol_settings.sentry(), self.patrol_settings.hours()),
                             points=self._sentry_points, areas=lambda: self.sentry_areas.get(self.map_id),
                             go=lambda x, y, yaw: self.go(x, y, Finish(kind="point", yaw=yaw), "", reach=True),
                             wait=self._route_end, go_home=self.go_home, halt=self._halt, on_dock=self._on_dock,
                             idle=self._left_alone, patrol_wanted=self._patrol_wanted, asks=self.asks,
                             map_id=lambda: self.map_id, people=self.people, say=speak, alerts=self.alerts,
                             recorder=lambda save: Recorder(self.robot, save, self.walls), light=self._light,
                             lang=lambda: self.patrol_settings.get().messages.language,
                             restarts=cfg.robot_restarts, guard_on=lambda: self.guard.live is not None,
                             held=self.on_own, place=self._place)
        self.guard = Guard(robot, self.teleop, self.guard_store,
                           settings=lambda: (self.patrol_settings.guard(), self.patrol_settings.sentry()),
                           go=lambda x, y, yaw: self.go(x, y, Finish(kind="point", yaw=yaw), "", reach=True),
                           wait=self._route_end, go_home=self.go_home, halt=self._halt, on_dock=self._on_dock,
                           reachable=lambda x, y: self.plan(x, y, True) is not None, asks=self.asks,
                           map_id=lambda: self.map_id, people=self.people, say=speak, alerts=self.alerts,
                           light=self._light, lang=lambda: self.patrol_settings.get().messages.language,
                           estop=lambda: self.teleop.estop is not None)
        self.drive_store = DriveStore(cfg.data_dir)
        self.drives = DriveRecorder(robot, self.teleop, self.drive_store, names=lambda c: self.names.get(c, ""),
                                    map_id=lambda: self.map_id, mask=self._mask_frame)
        self.models = Models(cfg.data_dir, ModelSpec(cfg.assistant_url, cfg.assistant_model, cfg.assistant_key,
                                                     cfg.assistant_extra, cfg.assistant_fallback)
                             if cfg.assistant_url and cfg.assistant_model else None,
                             decide=cfg.assistant_decide, look=cfg.assistant_look, judge=cfg.assistant_judge, planner=cfg.assistant_planner,
                             limits=cfg.assistant_limits)
        self.place_notes = PlaceNotes(cfg.data_dir)
        self.own_places = OwnPlaces(cfg.data_dir)
        doer = Doer(self, cfg.data_dir / "assistant" / "photos", lambda: self.assistant.lang)
        self.ways = ways_mod.Ways(cfg.data_dir)
        self.assistant = Assistant(self.models, doer,
                                   self._assistant_context, cfg.data_dir, self.models.limits(),
                                   ended=self._assistant_ended, earlier=doer.from_earlier, go=self._assistant_go,
                                   cannot=lambda steps: doable.cannot(self, steps), shelf_left=self.tell_shelf, tell=self._assistant_tell,
                                   ways=self._ways_ahead, still=doer.still, docked=self._on_dock, pose=lambda: self.robot.get("pose")[1])
        self.lookout = self.assistant.lookout = Lookout(self, doer)
        self.orders = orders_mod.Orders(self, cfg.data_dir)
        self._idle_owner, self._used_at = None, time.time()
        robot.left_alone = self._idle
        self.ears = shared.ears
        self.overhearing = addressed.Overhearing(self.models, lambda: self.assistant.live, lambda: [p.name for p in self.places])
        robot.speak = self.overhearing.speaking(robot.speak)  # its own voice is no command
        self.paces = pacing.Paces()  # camera streams no faster than they get through
        self._small: dict[str, tuple[float, bytes]] = {}  # each camera's latest frame made small, shared by streams
        self.places_version: str | None = None
        self.places_rev = 0
        self.places_left: list[P.PlaceLeftBehind] = []
        self.autohome = AutoHomeWatch(robot, self.teleop, self._autohome_go,
                                      busy=lambda: self.route.progress is not None or self.busy_with() is not None
                                      or self.shelf_mover.shelf is not None or self.cute.playing
                                      or (self.assistant.live is not None and self.assistant.live.state == "running"),
                                      driving=lambda: self.route.progress is not None or self.shelf_mover.shelf is not None
                                      or self.cute.playing,
                                      homing=lambda: (p := self.route.progress) is not None and p.kind == "home",
                                      stand_down=self.stand_down, kept=self._kept_out, tell=self.alerts.autohome,
                                      threshold=cfg.autohome_battery, idle_sec=cfg.autohome_idle_sec,
                                      away_sec=cfg.autohome_away_sec, retry_sec=cfg.autohome_retry_sec,
                                      flat=cfg.autohome_flat, kept_in=cfg.data_dir / "autohome.json")
        if self.onboard is not None:
            self.onboard.changed = self._onboard_changed
        if cfg.onboard:  # the robot's own agent: what it runs says so
            self.patrol.onboard = self.sentry.onboard = True

    def start(self) -> None:
        self.capture_store.prune()
        self.robot.start()
        self.teleop.start()
        self.autohome.start()
        self.cute.start()
        self.health.start()
        self.drives.start()
        if "map" in self.robot.features:
            threading.Thread(target=self._watch_map, daemon=True, name="map").start()
        if {"map", "navigation"} <= set(self.robot.features):
            self.scheduler.start()
            self.sentry.start()
        if "lights_back" in self.robot.features:
            threading.Thread(target=self._reversing_light_loop, daemon=True, name="reversing-light").start()
        self.twin.start()
        self.incidents.start()
        self.digest.start()
        self.models.start()
        self.audit.start()
        if {"map", "navigation"} <= set(self.robot.features):
            self.orders.start()
        if self.people_log is not None:
            self.people_log.start()
        if self.tunnel is not None and not self.in_fleet:  # the fleet starts the one they share
            self.tunnel.start()
        if self.onboard is not None:
            threading.Thread(target=self._onboard_loop, daemon=True, name="onboard").start()

    def close(self) -> None:
        """End the loops start() began, the robot adapter's too, each within a round of its own (the server's
        shutdown, and tests: a cockpit left running keeps a simulated robot drawing camera frames)."""
        self.closed.set()
        for part in (self.scheduler, self.orders, self.sentry, self.guard, self.drives, self.health, self.cute, self.autohome, self.incidents, self.digest, self.audit, self.models, self.judge, self.patrol_judge,
                     *([self.people_log] if self.people_log else []), self.teleop, self.twin, self.robot, *([self.tunnel] if self.tunnel and not self.in_fleet else [])):
            part.close()

    async def small_frame(self, cam: str, t: float, jpg: bytes) -> bytes:
        """A camera's frame at half the size, for a slow link (pacing.py); made once for every stream that wants it."""
        got = self._small.get(cam)
        if got is None or got[0] != t:
            got = self._small[cam] = (t, await asyncio.to_thread(pacing.shrink, jpg))
        return got[1]

    def _mask_frame(self, cam: str, jpg: bytes) -> bytes:
        """A recorded drive's frame as it is stored: people masked, by the robot's detector or else the cockpit's."""
        t, seen = self.robot.get("detection")
        boxes = [(d["x"], d["y"], d["w"], d["h"]) for d in seen or []
                 if d.get("label") == "person" and d.get("camera") == cam and time.time() - t <= 1.0]
        if not boxes and self.people is not None:
            try:
                boxes = list(self.people(jpg))
            except Exception:  # noqa: BLE001  without the detector, what the robot's own saw
                boxes = []
        return privacy.mask(jpg, boxes) if boxes else jpg

    def _pose(self) -> tuple[float, float, float] | None:
        _, pose = self.robot.get("pose")
        return tuple(float(v) for v in pose) if pose is not None else None

    def _way(self, x: float, y: float, reach: bool, start: tuple[float, float] | None) -> list[tuple[float, float]] | None:
        """The way the cockpit would drive the robot there (a dry run passes it to the twin)."""
        route = self.plan(x, y, reach, start)
        return [tuple(p) for p in route.points] if route is not None else None

    def _on_dock(self) -> bool:
        _, status = self.robot.get("status")
        return status is not None and status["power"] in ("charging", "full")

    def _place(self, place_id: str) -> P.Location | None:
        p = next((p for p in self.places if p.id == place_id), None)
        return P.Location(id=p.id, name=p.name, x=p.x, y=p.y, theta=p.theta) if p else None

    def _route_here(self, route_id: str) -> P.PatrolRoute | None:
        """A route on the map the robot is on, its stops at saved places where the robot keeps them now."""
        route = self.patrol_store.route(route_id)
        if route is None or route.map_id != self.map_id:
            return None
        where = {p.id: p for p in self.places}
        return route.model_copy(update={"stops": [s.model_copy(update={"x": where[s.place].x, "y": where[s.place].y})
                                                  if s.place in where else s for s in route.stops]})

    # ---------- map and zones ----------
    @property
    def map_id(self) -> str | None:
        return self.map.map_id if self.map else None

    def current_zones(self) -> list[P.KeepOut]:
        """The keep-out zones in force now: those kept out of only after hours, only in the sentry's hours."""
        night = self._after_hours()
        return [z for z in self.zone_store.get(self.map_id) if night or not z.after_hours]

    def _after_hours(self) -> bool:
        return in_hours(time.time(), self.patrol_settings.sentry(), self.patrol_settings.hours())

    def refresh_map(self) -> None:
        m = self.robot.map()
        walls = np.empty((0, 2))
        if m is not None:
            rows, cols = np.nonzero(m.occupancy == 1)
            h = m.occupancy.shape[0]
            walls = np.column_stack((m.origin_x + (cols + 0.5) * m.resolution, m.origin_y + (h - rows - 0.5) * m.resolution))
        if m is not None:
            kept = self.map_archive.load(m.map_id)
            if kept is not None and kept.version != m.version:
                self._map_redrawn(kept, m)
            self.map_archive.keep(m)  # for lining it up with the next map made on the robot
            self.map_archive.mark_current(m.map_id)  # for the schedule while the robot cannot be asked
        self.planner.set_map(m)
        self.places = self.read_places(m.map_id if m is not None else None) if "navigation" in self.robot.features else []
        if m is not None:
            self.places_loaded(m.map_id)
        if "shelves" in self.robot.features:  # their sizes, for the footprint while one is on board
            self.shelves = {s.id: s for s in self.robot.shelves()}
        # The map last: whoever sees it may plan a way and look up a place at once (on a slow machine a guide
        # asked for right after the map came got no route, the planner and the places not yet set).
        with self.map_lock:
            self.map, self.walls = m, walls

    def _map_redrawn(self, old: MapData, new: MapData) -> None:
        """The robot's map was drawn again under the same id (a Kachaka updated in its app keeps the id). Drawn
        further in the same frame: the new one is just kept. In a frame of its own (2026-11-16: 1.4 m and 1.8 degrees
        over), what stands on the map is moved aside to the old drawing, kept as `<id>.v<version>`: routes, keep-out
        zones, record-only areas, capture plans and the runs. The page then offers to bring them over through an
        alignment someone looks at (map_moving, move_maps), as for a new map; until then nothing is driven by stale
        coordinates (on that day keep-out zones a metre off cancelled the robot's way home again and again)."""
        ow, nw = map_ops.surfaces(old), map_ops.surfaces(new)
        same = map_ops.share_near(Move(0.0, 0.0, 0.0), ow, nw)
        self.map_archive.keep(new, again=True)
        if same >= SAME_FRAME:
            _log(f"map {new.map_id} drawn again in the same frame ({same:.0%} of its walls in place)")
            return
        key = f"{old.map_id}.v{old.version or int(time.time())}"
        self.map_archive.keep(old, as_id=key, again=True)
        self.map_archive.keep_places(key, self.map_archive.places(old.map_id) or self.robot_places)
        for r in self.patrol_store.routes():
            if r.map_id == old.map_id:
                self.patrol_store.save_route(r.model_copy(update={"map_id": key}))
        for store in (self.zone_store, self.record_only, self.sentry_areas, self.sentry_range):
            if store.get(old.map_id):
                store.save(key, store.get(old.map_id))
                store.save(old.map_id, [])
        for p in self.capture_plans.plans(old.map_id):
            self.capture_plans.save(p.model_copy(update={"map_id": key}))
        self.own_places.move(old.map_id, key, lambda p: p)
        for run in self.patrol_store.runs(limit=10000):
            if run.map_id == old.map_id:
                self.patrol_store.save_run(run.model_copy(update={"map_id": key, "annotations": []}))
        self.records_rev += 1
        _log(f"map {new.map_id} drawn again in a frame of its own ({same:.0%} of its walls in place): routes, zones "
             f"and plans set aside on {key} until they are brought over")
        self.alerts.map_redrawn([r.name for r in self.patrol_store.routes() if r.map_id == key])

    def _watch_map(self) -> None:
        asked = 0.0
        while not self.closed.is_set():
            try:
                again = False
                if self.map is not None and time.time() - asked >= MAP_VERSION_S:
                    asked = time.time()
                    v = self.robot.map_version()
                    again = v is not None and v != self.map.version
                if again or self.map is None or self.robot.map_id() != self.map_id:
                    self.refresh_map()
                    _log(f"map loaded: {self.map_id}")
                self._sync_places()
            except Exception as e:  # noqa: BLE001  robot offline: try again
                _log(f"map refresh failed: {type(e).__name__}: {e}")
            self.closed.wait(5)

    def _sync_places(self) -> None:
        """Places saved on the robot (added, moved or removed there): reload them and tell the pages."""
        if "navigation" not in self.robot.features:
            return
        version = self.robot.places_version()
        if version is not None and version != self.places_version:
            if self.places_version is not None:
                self.places = self.read_places(self.map_id)
                self.places_loaded(self.map_id)
                self.places_rev += 1
                _log("the robot's saved places changed; reloaded")
            self.places_version = version

    def read_places(self, map_id: str | None) -> list:
        """The places saved on the robot as changed here, and the cockpit's own on this map (own_places.py)."""
        self.robot_places = list(self.robot.locations())
        return self.own_places.over(map_id, self.robot_places)

    def name_taken(self, name: str, but: str = "") -> bool:
        return any(p.name.casefold() == name.casefold() and p.id != but for p in self.places)

    def keep_place(self, name: str, x: float | None, y: float | None, theta: float | None, stands: bool = False) -> str:
        """A place of the cockpit's own at a point of this map; "" when kept, else why not. `stands`: the robot
        stands there now, so there is room for it however near the wall."""
        name = name.strip()[:40]
        if why := ("no_map" if self.map_id is None or x is None else "name_taken" if not name or self.name_taken(name)
                   else "in_wall" if not stands and not self.clear_at(x, y) else ""):
            return why
        self.own_places.add(self.map_id, name, x, y, theta or 0.0)
        self.places = self.read_places(self.map_id)
        self.places_rev += 1  # the pages read them again
        return ""

    def clear_at(self, x: float, y: float, room: float = 0.35) -> bool:
        """Whether the map is free floor for `room` m round a point: somewhere the robot can stand."""
        m = self.map
        row, col = m.occupancy.shape[0] - 1 - int((y - m.origin_y) / m.resolution), int((x - m.origin_x) / m.resolution)
        n = math.ceil(room / m.resolution)
        if row - n < 0 or col - n < 0 or row + n >= m.occupancy.shape[0] or col + n >= m.occupancy.shape[1]:
            return False
        rows, cols = np.ogrid[-n:n + 1, -n:n + 1]
        near = m.occupancy[row - n:row + n + 1, col - n:col + n + 1][rows ** 2 + cols ** 2 <= n * n]
        return bool((near == 0).all())

    def places_loaded(self, map_id: str | None) -> None:
        """The robot's saved places, just read: kept with the map they stand on, and checked against the map last
        brought over onto it (places_left: the ones still where they stood, and not put right here)."""
        if map_id is None:
            return
        robots, changed = self.robot_places, self.own_places.changes(map_id)
        self.map_archive.keep_places(map_id, robots)
        last = self.map_archive.last_move_to(map_id)
        old = self.map_archive.places(last[0]) if last else None
        self.places_left = [
            P.PlaceLeftBehind(id=p.id, name=p.name, at=(round(p.x, 3), round(p.y, 3)), to=(round(x, 3), round(y, 3)),
                              theta=round(t, 4))
            for p, (x, y, t) in (map_ops.left_behind(old, robots, last[1]) if last and old else [])
            if not changed.get(p.id, {}).keys() & {"x", "gone"}]

    def fixed_place(self, place_id: str) -> bool:
        """The dock, or a shelf's home: where the robot itself goes, whatever the cockpit has."""
        return place_id == DOCK or any(s.home == place_id for s in self.shelves.values())

    # ---------- descriptions ----------
    def robot_info(self) -> P.RobotInfo:
        r = self.robot
        return P.RobotInfo(
            name=self.cfg.robot_name or r.name, adapter=r.kind,
            capabilities=P.Capabilities(
                footprint=P.Footprint(x0=r.body.x0, x1=r.body.x1, y0=r.body.y0, y1=r.body.y1),
                max_linear=r.max_linear, max_angular=r.max_angular, nav_speed=r.nav_speed,
                lidar=r.lidar is not None, rear_blind_spot=bool(r.lidar and r.lidar.rear_blind),
                cameras=[P.CameraSpec(id=c.id, role=c.role, x=c.x, y=c.y, z=c.z, yaw=c.yaw, pitch=c.pitch, roll=c.roll, quiet=c.quiet)
                         for c in r.cameras],
                features=sorted(set(r.features) | ({"follow"} if self.follow.available else set())
                                | ({"cute"} if self.cute.available else set())
                                | ({"guide"} if self.guide.available else set())),
            ),
        )

    def state(self) -> P.StateMsg:
        r, now = self.robot, time.time()
        scan_t, pts = r.get("scan")
        _, odom = r.get("odom")
        _, status = r.get("status")
        _, det = r.get("detection")
        _, pose = r.get("pose")
        near = pts if pts is not None and now - scan_t <= 1.0 else np.empty((0, 2))  # lidar stops on some docks
        blind = self.teleop.blind_points()
        streams = [c.id for c in r.cameras] + ["scan", "odom", "tof"]
        follow, follow_end = self.follow.state()
        guide, guide_end = self.guide.state()
        teleop = self.teleop.state()
        return P.StateMsg(
            at=round(now, 3),
            status=P.Status(**{k: v for k, v in status.items() if k != "command_at"}) if status else None,  # when it was read: for the route only
            teleop=teleop.model_copy(update={"owner_name": self.names.get(teleop.owner or "", "")}),
            scan=np.round(near, 3).tolist(),
            at_rest=r.at_rest(),
            blind=np.round(blind, 3).tolist(),
            clearance=safety.clearance(np.vstack([near, blind]), r.body),
            odom=P.Odom(v=round(odom["v"], 3), w=round(odom["w"], 3)) if odom else None,
            detection=[P.Detection(**d) for d in det or []],
            fps={k: round(r.fps(k), 1) for k in streams},
            frame_ms={c.id: round(a * 1000) for c in r.cameras if (a := r.frame_age(c.id)) is not None},
            link_errors=dict(r.store.errors),
            pose=tuple(round(float(v), 3) for v in pose) if pose is not None else None,
            map_id=self.map_id,
            zones_rev=self.zone_store.rev,
            places_rev=self.places_rev,
            places_left=self.places_left,
            records_rev=self.records_rev,
            incidents=self.incidents.live(),
            onboard=self.onboard_view(),
            autohome=self.autohome.view(),
            lights=self.lights,
            route=self.route.progress,
            route_alert=self.route.alert or self.shelf_mover.alert,
            estop=P.EStop(**self.teleop.estop) if self.teleop.estop else None,
            patrol=self.patrol.live,
            capture=self.capture.live, capture_series=self.reshoot.state(),
            follow=follow, follow_end=follow_end, cute=self.cute.state(), find=self.finder.state(),
            delivery=self.delivery.state(), guide=guide, guide_end=guide_end, dry_run=self.dry_run.state(),
            shelf_move=moving.id if (moving := self.shelf_mover.shelf) else None, sentry=self.sentry.state(), guard=self.guard.state(),
            sentry_once=self.sentry.planned_view(),
            drive=self.drives.live(), assistant=self._assistant_live(), chat=self.assistant.chats.now(), chats_rev=self.assistant.chats.rev,
        )

    # ---------- routes ----------
    def plan(self, x: float, y: float, reach: bool, start: tuple[float, float] | None = None,
             half_width: float | None = None):
        """Route from `start` (or where the robot is now), around walls and keep-out zones; None if there is none.
        `half_width` when something wider than the robot drives (a shelf on board)."""
        if start is None:
            _, pose = self.robot.get("pose")
            if pose is None:
                return None
            start = (pose[0], pose[1])
        return self.planner.plan(start, (x, y), self.current_zones(), reach, half_width)

    def capture_forecast(self, plan: P.CapturePlan) -> P.CaptureForecast:
        """How well a plan (as edited) should photograph the place; kept beside it when it is its saved version."""
        prepared = self.prepare_plan(plan)
        f = capture_forecast(prepared, self.walls, self.capture.mounts(), prepared.settings)
        try:
            saved = self.capture_plans.plan(plan.id)
        except ValueError:
            saved = None
        if saved is not None and saved.version == plan.version and saved.model_dump(exclude={"saved"}) == \
                plan.model_dump(exclude={"saved"}):
            path = self.cfg.data_dir / "capture" / "plans" / plan.id / f"forecast-{plan.version}.json"
            write_text(path, f.model_dump_json())
        return f

    def capture_checks(self, plan: P.CapturePlan) -> P.CaptureChecks:
        """Before a plan's run: whether it is dark, and which turns something seen lately stands in the way of
        (the lidar now, and the latest run on this map with lidar), not counting the map's own walls."""
        front = next((c for c in self.robot.cameras if c.role == "front"), None)
        far = None
        if front is not None:
            t, jpg = self.robot.get(front.id)
            if jpg is not None and time.time() - t < 3.0:
                far = far_brightness(jpg)
        things, seen_in = [], None
        run = next((r for r in self.capture_store.runs() if r.map_id == self.map_id and r.ended), None)
        scans = self.capture_store.scans(run.id) if run is not None else None
        if scans is not None:  # seen again and again, not a passer-by or a stray return
            things += [cv.centre(c) for c in scans.solid() if scans.hits[c[0] - scans.i0, c[1] - scans.j0] >= BLOCK_HITS]
            seen_in = run.id
        scan_t, pts = self.robot.get("scan")
        _, pose = self.robot.get("pose")
        if pts is not None and pose is not None and time.time() - scan_t < 1.0:
            things += [tuple(p) for p in to_world(np.asarray(pts, dtype=float).reshape(-1, 2), *pose)]
        blocked = []
        if things:
            th = np.asarray(things, dtype=float)
            if len(self.walls):  # what the map has is the map's, and the turns were checked against it
                walls = {cv.cell_of(x, y) for x, y in self.walls}
                ring = [(di, dj) for di in (-2, -1, 0, 1, 2) for dj in (-2, -1, 0, 1, 2)]
                own = np.array([any((c[0] + di, c[1] + dj) in walls for di, dj in ring)
                                for c in (cv.cell_of(x, y) for x, y in th)], dtype=bool)
                th = th[~own]
            for t_ in plan.turns:
                if t_.fits in ("full", "sector") and len(th) and \
                        np.min(np.hypot(th[:, 0] - t_.x, th[:, 1] - t_.y)) < BLOCK_M:
                    blocked.append((round(t_.x, 2), round(t_.y, 2)))
        return P.CaptureChecks(far=far, dark=far is not None and far < FAR_DARK, lights=plan.settings.lights,
                               blocked=blocked, seen_in=seen_in)

    def stored_forecast(self, plan_id: str, version: int | None) -> P.CaptureForecast | None:
        path = self.cfg.data_dir / "capture" / "plans" / plan_id / f"forecast-{version}.json"
        try:
            return P.CaptureForecast.model_validate_json(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def _find_places(self, req: P.FindRequest) -> list | str:
        """Where to look: a capture plan's turns (checked for room now), a patrol route's stops, an area's turns."""
        if self.map is None:
            return "no_map"
        if req.source == "plan":
            try:
                plan = self.capture_plans.plan(req.plan or "")
            except ValueError:
                plan = None
            if plan is None:
                return "unknown_plan"
            if plan.map_id != self.map_id:
                return "other_map"
            return [(t.x, t.y) for t in self.prepare_plan(plan).turns if t.fits in ("full", "sector")]
        if req.source == "route":
            route = self.patrol_store.route(req.route or "")
            if route is None:
                return "unknown_route"
            return [(s.x, s.y) for s in route.stops]
        if req.source == "places":
            return self._places_in_order(req.places)
        if req.area is None:
            return "find_nowhere"
        lay = self.capture_layout(req.area)
        return [(t.x, t.y) for t in lay.turns if t.fits in ("full", "sector")] if isinstance(lay, P.CaptureLayout) else lay.code

    def _places_in_order(self, ids: list[str]) -> list | str:
        """Saved places to look from: those named, or every one but the dock, each the nearest from the one before."""
        left = [p for p in self.places if (p.id in ids if ids else p.id != DOCK and not self._goal_in_zone(p.x, p.y))]
        if ids and not left:
            return "place_missing"
        at, out = self._pose() or (0.0, 0.0), []
        while left:
            p = min(left, key=lambda q: math.hypot(q.x - at[0], q.y - at[1]))
            left.remove(p)
            at = (p.x, p.y)
            out.append(at)
        return out

    def _route_done(self, timeout: float = 180.0) -> str:
        return self._route_end(timeout)[0]

    def _route_end(self, timeout: float = 180.0, stopped: Callable[[], bool] = lambda: False) -> tuple[str, P.Note | None]:
        """How the route ended ("arrived", "failed", ...) and why, waiting at most `timeout`; `stopped` ends the wait for the
        robot's own return home."""
        if self.own_home == self.route.run_id:  # no route since: the robot's own return home (go_home), left to run
            self.own_home = None
            end = time.time() + timeout
            time.sleep(OWN_HOME_SHOWS_S)
            while time.time() < end and not self._on_dock() and not stopped():
                _, status = self.robot.get("status")
                if status is None or not status["command"]:
                    break
                time.sleep(1.0)
            return ("arrived", None) if self._on_dock() else ("failed", None)
        outcome, why = self.route.wait(self.route.run_id, timeout)
        if outcome == "running":
            self.route.cancel()
            return "failed", None
        return outcome, why

    def _shelf_spots(self) -> list[tuple[float, float]]:
        """Where shelves stand now and go home: the robot moves them about, so they are not the room."""
        out = [(s.x, s.y) for s in self.shelves.values()]
        for s in self.shelves.values():
            home = next((p for p in self.places if p.id == s.home), None)
            if home is not None:
                out.append((home.x, home.y))
        return out

    # ---------- the sentry (sentry.py) ----------
    def _sentry_points(self, spacing: float, wall_m: float) -> tuple[tuple, list[tuple[float, float]]] | str:
        """Where the sentry turns round: its range (the whole map without one) laid out as a capture plan's area
        (one lane, a turn every `spacing` m, round the keep-out zones), the places it can reach from the dock with
        room to turn right round (on 2026-11-18 the twin, sent to one with room for part of a turn, wedged itself
        against a desk). Kept until the map, its zones, the range or the spacing change."""
        if self.map is None:
            return "no_map"
        rng = self.sentry_range.get(self.map_id)
        zones = self.current_zones()
        key = (self.map_id, self.map.version, self.zone_store.rev, spacing, wall_m,
               tuple((z.x1, z.y1, z.x2, z.y2) for z in rng), tuple(z.id for z in zones))
        if self.sentry_layout is not None and self.sentry_layout[0] == key:
            return key, self.sentry_layout[1]
        m = self.map
        rows, cols = m.occupancy.shape
        x1, y1, x2, y2 = ((rng[0].x1, rng[0].y1, rng[0].x2, rng[0].y2) if rng else
                          (m.origin_x, m.origin_y, m.origin_x + cols * m.resolution, m.origin_y + rows * m.resolution))
        area = P.CaptureArea(x1=x1, y1=y1, x2=x2, y2=y2, two_lane_m=5.0, lane_every_m=spacing, single_every_m=spacing)
        lay = self.capture_layout(area)
        if not isinstance(lay, P.CaptureLayout):
            return lay.code
        # inside the range: a turn snapped onto the middle of a corridor may lie just past its edge
        # and clear of the keep-out zones by ZONE_ROOM_M: on its way to a point nearer one, the robot's own drive
        # swings towards the zone and is cancelled there (teleop._watch_navigation), and so is its next drive away;
        # and `wall_m` from the walls (the sentry's settings). The zones kept out of after hours count in the sentry's hours only, so
        # the points are laid out again when those come and go (the key above).
        walls = self.walls
        pts = [(t.x, t.y) for t in lay.turns if t.fits == "full" and x1 <= t.x <= x2 and y1 <= t.y <= y2
               and all(math.hypot(max(min(z.x1, z.x2) - t.x, 0.0, t.x - max(z.x1, z.x2)),
                                  max(min(z.y1, z.y2) - t.y, 0.0, t.y - max(z.y1, z.y2))) >= ZONE_ROOM_M
                       for z in zones)
               and (len(walls) == 0 or float(np.hypot(walls[:, 0] - t.x, walls[:, 1] - t.y).min()) >= wall_m)]
        if not pts:
            return "sentry_nowhere"
        self.sentry_layout = (key, pts)
        return key, pts

    def _left_alone(self, quiet: float | None = None) -> bool:
        """Nobody drives or commands the robot, nor did for `quiet` seconds (QUIET_S), and no mode has it (the sentry, paused, waits for this)."""
        t = self.teleop
        _, status = self.robot.get("status")
        plan = self.assistant.live
        return (self.busy_with() is None and not (plan is not None and plan.state == "running")
                and not self.cute.playing and t.estop is None and self.route.progress is None
                and self.shelf_mover.shelf is None and time.time() - t.drove_at >= (QUIET_S if quiet is None else quiet) and t.sent == (0.0, 0.0)
                and not (status and status["command"]))

    def _idle(self) -> bool:
        """Off its dock, the robot has stood for a minute with nobody and nothing using it or about to: its sensors
        may rest (RobotAdapter.left_alone). Taking the controls counts as using it; so does what waits for somebody to
        be seen, cute mode and an order."""
        t, now = self.teleop, time.time()
        if t.owner != self._idle_owner:
            self._idle_owner, self._used_at = t.owner, now
        if (not self._left_alone(0) or t.moves_it() or self.cute.settings.enabled
                or any(o.on and o.when.kind == "person" for o in self.orders.store.all())):
            self._used_at = now
        return now - max(self._used_at, t.drove_at) >= QUIET_S

    def _patrol_wanted(self) -> bool:
        """A patrol or a capture plan runs, or waits to set off."""
        return (self.patrol.live is not None or self.capture.live is not None or self.reshoot.live is not None
                or bool(self.scheduler.waiting()))

    def _place_near(self, x: float, y: float) -> str | None:
        """The saved place within 3 m of a spot, the nearest, by name."""
        near = [(math.hypot(p.x - x, p.y - y), actions_mod.place_name(p, self.report_lang())) for p in self.places if p.name]
        d, name = min(near, default=(math.inf, None))
        return name if d <= 3.0 else None

    # ---------- reports (reports.py, report_pdf.py, docs/reports.md) ----------
    def report_lang(self) -> str:
        return self.patrol_settings.get().messages.language

    def report_sources(self, since: float) -> reports.Sources:
        return reports.Sources(
            sessions=self.sentry_store.sessions_since(since - 86400), runs=self.patrol_store.runs_since(since - 86400),
            health_rows=self.health.rows, errors=lambda rows, a, b: summarize(rows, a, b).errors,
            sentry=self.patrol_settings.sentry(), restarts=self.cfg.robot_restarts, places=self.places,
            routes=self.patrol_store.routes(), lang=self.report_lang(),
            incidents=self.incidents.store.since(since - 86400))

    def _report_places(self, map_id: str | None) -> list:
        if map_id is None or map_id == self.map_id:
            return self.places
        return self.map_archive.places(map_id) or []

    def report_where(self, map_id: str | None) -> reports.Where:
        lang = self.report_lang()
        return reports.Where(reports.landmarks(self._report_places(map_id), self.patrol_store.routes(), map_id,
                                               ALERT_TEXT.get(lang, ALERT_TEXT["en"])["dock"]), reports.text(lang))

    def report_context(self):
        from . import report_pdf

        def map_of(map_id):
            return self.map if self.map is not None and map_id == self.map_id else self.map_archive.load(map_id)

        def stops_of(map_id):
            return [(s.name, s.x, s.y) for r in self.patrol_store.routes() if not r.map_id or r.map_id == map_id
                    for s in r.stops if s.name]

        def dock_of(map_id):
            home = next((p for p in self._report_places(map_id) if p.id == "home"), None)
            return (home.x, home.y) if home is not None else None

        why = ALERT_TEXT.get(self.report_lang(), ALERT_TEXT["en"])["why"]
        return report_pdf.Context(map_of, stops_of, dock_of, self.sentry_store.photo, self.patrol_store.photo,
                                  self.cfg.data_dir / "cache" / "fonts", self.report_where, lambda c: why.get(c, c))

    def _sentry_control(self, kind: str) -> P.ResultMsg | None:
        if kind == "sentry_stop":
            self.sentry.stop()
        elif kind == "sentry_once_cancel":
            if not self.sentry.cancel_once():
                return self._fail(kind, note="sentry_off")
        elif kind == "sentry_quiet":
            if not self.sentry.quiet_people():
                return self._fail(kind, note="sentry_off")
        else:
            live = self.sentry.live
            how = "continue" if kind == "sentry_continue" else "home"
            if not self.sentry.go_on(how):
                return self._fail(kind, note="sentry_off")
            if live is not None and live.event is not None:  # whoever pressed it is on what it guarded
                self.incidents.robot_told("sentry", live.session, live.event.id, "", how)
        return None

    def _halt(self) -> None:
        """Stop what the robot drives for the cockpit now: a shelf move, a route, the robot's own command."""
        self.shelf_mover.cancel()
        self.route.cancel()
        try:
            self.robot.cancel()
        except Exception as e:  # noqa: BLE001  whoever halts it carries on; the robot reports what it does
            _log(f"cancel failed: {type(e).__name__}")

    def stand_down(self, why: str) -> None:
        """Every mode lets go of the robot, which is to go home (autohome.py): its battery is low ("battery"), or
        it stood off its dock with nothing driving it ("idle"). Waits for them to have ended: one that halts the
        robot as it ends must not halt the drive home that follows."""
        note = "battery_low" if why == "battery" else "route_stuck"
        _log(f"standing down for the way home ({why}): {self.busy_with() or 'no mode'}"
             f"{', the sentry out' if self.sentry.out() else ''}")
        if self.patrol.live is not None:
            self.patrol.abort(note)
        self.reshoot.stop(False)  # first: it starts capture runs
        self.capture.stop(home=False)
        for mode in (self.follow, self.finder, self.delivery, self.guide):
            mode.stop()
        self.guard.stop()
        if self.sentry.out():
            self.sentry.pause("stuck")
        deadline = time.time() + STAND_DOWN_S
        while self.busy_with() not in (None, "robot_on_its_own") and time.time() < deadline:
            time.sleep(0.2)
        self._halt()

    def _kept_out(self) -> str | None:
        """Why the robot may stand off its dock with nothing driving it, or None (autohome.py): the sentry stays by
        somebody lying down or by smoke until someone has seen to it; with a shelf on board it cannot dock."""
        _, status = self.robot.get("status")
        if self.sentry.guarding():
            return "guarding"
        return "shelf" if status and status.get("shelf") else None

    # ---------- commands in a sentence (assistant.py) ----------
    def _assistant_context(self) -> dict:
        """What the assistant's models are told (assistant.py): the robot, its actions, places, routes, shelves."""
        return {"facts": doable.facts(self), "far": doable.far(self), "shelf_at": {s.id: p.id for s in self.shelves.values() if (p := place_of(s, self.robot_places))}, "shelf_spots": [p.name for p in doable.shelf_places(self)]} | actions_mod.context(self.robot, self.cfg.robot_name, self.models.can_look(), self.places,
                                   self.patrol_store.routes(), list(self.shelves.values()), self.place_notes.all(),
                                   (self.assistant.do.robot_now() or "unknown") + self._charge_left(), self.alerts.channels.ready(),
                                   self.assistant_modes(), [(o.id, orders_mod.in_words(o)) for o in self.orders.store.all()])

    def _charge_left(self) -> str:
        _, status = self.robot.get("status")
        level = status.get("battery") if status else None
        left = self.health.minutes_to_full(level) if level is not None and level < 100 else None
        if left is None:
            return ""
        return f"; charging it from there to full takes about {max(5 * round(left / 5), 5)} min, going by the last days"

    def assistant_modes(self) -> set[str]:
        """The modes the assistant may start: those that could run here now."""
        if self.map is None:
            return set()
        return ({"sentry", "guard"} | ({"find"} if self.finder.asks.answerable else set())
                | ({"deliver"} if "shelves" in self.robot.features else set()) | ({"follow"} if self.follow.available else set())
                | ({"guide"} if self.guide.available else set()))

    def _assistant_live(self) -> P.AssistantLive | None:
        """For the state messages, several a second: the page reads the conversation itself when it has changed."""
        live = self.assistant.live
        return live and live.model_copy(update={"turns": live.turns[-2:]})

    def _assistant_tell(self, what: str, chat: str, goal: str, text: str, photo: str | None) -> None:
        """A task nobody has open is over, or waits for somebody (assistant.py)."""
        f = self.assistant.photos / photo if photo else None
        self.alerts.assistant(what, goal, text, chat, f.read_bytes() if f is not None and f.is_file() else None)

    def _assistant_ended(self, page: str) -> None:
        self.assistant.do.let_go()
        if page.startswith(orders_mod.PAGE):
            self.orders.ended(page, self.assistant.live)
        elif (self.assistant.left_waiting and "docking" in self.robot.features and not self._on_dock()
              and self.autohome.stay_until is None and self.teleop.take(page)):  # not if somebody else drives
            res = self.handle(page, P.HomeMsg(t="home"))
            _log("assistant: nobody pressed Start, going home" + ("" if res is None or res.ok else f" failed: {res.error}"))
        if page not in self.open_pages:
            self.teleop.drop(page)

    def busy_with(self) -> str | None:
        """The note code of the mode that has the robot now, holding off the others, or None."""
        for live, code in ((self.guard.live, "guard_running"), (self.patrol.live, "patrol_running"),
                           (self.capture.live, "capture_running"),
                           (self.reshoot.live, "capture_running"),
                           (self.follow.live, "follow_me_running"), (self.finder.live, "find_running"),
                           (self.delivery.live, "delivery_running"), (self.guide.live, "guide_running")):
            if live is not None:
                return code
        if self.on_own():  # the robot's onboard agent has it
            return "robot_on_its_own"
        return None

    def on_own(self) -> bool:
        """The robot is not this cockpit's now (docs/onboard.md): its onboard agent drives it; or, this being the
        agent, it is handing the robot back."""
        if self.cfg.onboard:
            return self.handing_back
        return self.onboard is not None and self.onboard.on_own()

    def _doing(self) -> dict:
        """What the cockpit is doing, for the robot's agent to carry on with if it is left on its own."""
        p, s = self.patrol.live, self.sentry.state()
        return {"map": self.map_id,
                "patrol": {"route": p.route, "index": min(p.index, len(p.stops)), "trigger": p.trigger,
                           "run": p.run} if p is not None and not p.trial else None,
                "sentry": {"trigger": s.trigger, "until": s.until} if s is not None else None,
                "estop": self.teleop.estop is not None,
                "busy": self.busy_with()}

    def onboard_view(self) -> P.OnboardLive | None:
        k = self.onboard
        if k is None or not k.seen():
            return None
        return P.OnboardLive(on_own=k.on_own(), since=k.on_own_since, asked=k.polled_at, lease_s=k.lease_s,
                             in_control=bool(k.agent.get("in_control")), records=int(k.agent.get("records") or 0))

    def _onboard_changed(self, own: bool) -> None:
        if own:  # the cockpit's modes let go: the agent carries on with what they did (its last lease said so)
            threading.Thread(target=self._let_go, daemon=True, name="let-go").start()
            self.alerts.on_own(True, self.onboard.on_own_since or time.time())
        else:
            self.alerts.on_own(False, time.time())

    def _let_go(self, why: str = "robot_on_its_own") -> None:
        """Every mode lets go of the robot: it went on its own; or, the robot's agent, the cockpit is back."""
        if self.patrol.live is not None:
            self.patrol.abort(why)
        self.reshoot.stop(False)  # first: it starts capture runs
        self.capture.stop(home=False)
        for mode in (self.follow, self.finder, self.delivery, self.guide):
            mode.stop()
        self.guard.stop()
        if self.cute.playing:
            self.cute.stop()
        self.route.cancel()

    def _onboard_loop(self) -> None:
        while not self.closed.is_set():
            try:
                self.onboard.check()
            except Exception:  # noqa: BLE001  a bad round must not end the loop
                _log("onboard check failed:\n" + traceback.format_exc())
            self.closed.wait(1.0)

    def take_records(self, data: bytes) -> list[str]:
        """The robot's agent sends what it did while on its own: its runs and sessions, and the scheduled times it
        handled, which are then not recorded as missed here."""
        folders, done = self.onboard.take_records(data)
        self.scheduler.merge_done(done)
        if folders:
            self.records_rev += 1
            self.alerts.onboard_records(folders)
        return folders

    def _follow_route(self, start: tuple[float, float], goal: tuple[float, float]) -> list | None:
        """A way on the map for following someone (map frame), or None."""
        if self.map is None:
            return None
        r = self.plan(goal[0], goal[1], True, start)
        return [tuple(p) for p in r.points] if r is not None else None

    def _carrying(self, shelf: ShelfInfo) -> safety.Body:
        return safety.carrying(self.robot.body, shelf.size[0], shelf.size[1])

    def _place(self, place_id: str):
        place = next((p for p in self.places if p.id == place_id), None)
        if place is None and "navigation" in self.robot.features:
            self.places = self.read_places(self.map_id)  # added on the robot since the map was loaded
            place = next((p for p in self.places if p.id == place_id), None)
        return place

    def go(self, x: float, y: float, finish: Finish, name: str, half_width: float | None = None,
           reach: bool | None = None, via: list[tuple[float, float]] = ()) -> CommandResult:
        """`_drive`, and for a saved place what came of it is noted (ways.py)."""
        result = self._drive(x, y, finish, name, half_width, reach, via)
        if finish.kind == "place" and finish.place and self.map is not None:
            if result.ok:
                threading.Thread(target=self._note_way, args=(self.route.run_id, self.map_id, finish.place), daemon=True, name="note-way").start()
            elif actions_mod.is_way(result.detail) and not any(  # under a shelf there is no way to, and nothing wrong with it
                    (p := place_of(s, self.robot_places)) is not None and p.id == finish.place for s in self.shelves.values()):
                self.ways.went(self.map_id, finish.place, actions_mod.reason_of(result.detail))
        return result

    def _note_way(self, run: int, map_id: str, place: str) -> None:
        outcome, why = self.route.wait(run, actions_mod.GO_S)
        if outcome == "arrived":
            self.ways.went(map_id, place)
        elif outcome == "failed" and actions_mod.is_way(code := why.code if why else "route_failed"):
            self.ways.went(map_id, place, actions_mod.reason_of(code))

    def ways_often(self) -> list[P.WayOften]:
        return self.ways.often(self.map_id, {p.id: p.name for p in self.places})

    def _ways_ahead(self, steps: list[P.AssistantStep], lang: str) -> str:
        to = {s.place for s in steps if s.do == "goto"}
        return ways_mod.said([w for w in self.ways_often() if w.place in to], lang)

    def _drive(self, x: float, y: float, finish: Finish, name: str, half_width: float | None = None,
               reach: bool | None = None, via: list[tuple[float, float]] = ()) -> CommandResult:
        """Drive to a goal along a route the cockpit planned, so keep-out zones the robot does not know about are
        avoided. Without a map there is nothing to plan on and the robot's own command goes straight there.
        `reach`: the goal may sit close to walls (default: unless it is a point, such as a pin). `via`: points to
        pass on the way, in order, each a corner the robot drives to (a dry run passes the way the real robot's
        cockpit planned on its own map, dry_run.py)."""
        if finish.kind == "place" and self.own_places.by_point(self.map_id, finish.place):  # not where the robot has it
            finish = Finish(kind="point", yaw=next((p.theta for p in self.places if p.id == finish.place), None))
        if self.map is None:
            if finish.kind == "home":
                return self.route.direct(self.robot.return_home)
            if finish.kind == "place":
                return self.route.direct(lambda: self.robot.move_to_location(finish.place))
            _, pose = self.robot.get("pose")
            yaw = finish.yaw if finish.yaw is not None else (
                math.atan2(y - pose[1], x - pose[0]) if pose is not None else 0.0)
            return self.route.direct(lambda: self.robot.move_to_pose(x, y, yaw))
        inside = zone_ops.containing(self.current_zones(), x, y)
        if inside:
            night = {z.id for z in self.current_zones() if z.after_hours}
            return CommandResult(ok=False, detail="goal_after_hours" if inside <= night else "goal_in_zone")
        reach = finish.kind != "point" if reach is None else reach
        points, start = [], None
        for i, (gx, gy) in enumerate([*via, (x, y)]):
            last = i == len(via)
            route = self.plan(gx, gy, reach=reach if last else False, start=start, half_width=half_width)
            if route is None:
                return CommandResult(ok=False, detail="no_route")
            points += route.points if not points else route.points[1:]
            start = (gx, gy)
        return self.route.start(points, finish, name, half_width, keep=list(via))

    def move_shelf(self, shelf_id: str, place_id: str | None, keep: bool = False) -> CommandResult:
        """Carry a shelf to a saved place, or home when `place_id` is None, around keep-out zones (see
        shelf_mover.py). Without a map the robot's own command does it all. `keep`: it stays on board at the place
        (a delivery), which needs the map."""
        if place_id is not None and self.own_places.by_point(self.map_id, place_id):
            return CommandResult(ok=False, detail="shelf_place")  # the robot sets shelves down at its own places only
        self.shelves = {s.id: s for s in self.robot.shelves()}  # shelves move: where they are now
        shelf = self.shelves.get(shelf_id)
        if shelf is None:
            return CommandResult(ok=False, detail=f"unknown shelf {shelf_id}")
        if self.map is None:
            if keep:
                return CommandResult(ok=False, detail="no_map")
            return self.route.direct(lambda: self.robot.move_shelf(shelf_id, place_id) if place_id
                                     else self.robot.return_shelf(shelf_id))
        to = self._place(place_id or shelf.home)
        if to is None:
            return CommandResult(ok=False, detail="place_missing")
        _, status = self.robot.get("status")
        aboard = status["shelf"] if status else None
        if self._goal_in_zone(to.x, to.y):
            return CommandResult(ok=False, detail="goal_in_zone")
        whole = not keep and not self.current_zones()  # nothing to keep clear of: the robot's own command does it all
        near = None
        if not whole or aboard == shelf_id:
            # the way with it is planned before anything moves: not a shelf picked up and then no way on with it
            carry_from = None if aboard == shelf_id else (shelf.x, shelf.y)
            def carried_to(p) -> bool:
                return self.plan(p.x, p.y, reach=True, start=carry_from, half_width=safety.half_width(self._carrying(shelf))) is not None
            if not carried_to(to):
                # A home right against a wall may be wall on the map (2026-12-23): to in front of it, and the robot's own
                # return does the rest, as it does the end of every return.
                front = replace(to, x=to.x + SPACING_M * math.cos(to.theta), y=to.y + SPACING_M * math.sin(to.theta))
                if place_id is not None or self._goal_in_zone(front.x, front.y) or not carried_to(front):
                    return CommandResult(ok=False, detail="no_route")
                to = front
        if not whole and aboard != shelf_id:
            _, pose = self.robot.get("pose")
            if pose is None or math.dist(pose[:2], (shelf.x, shelf.y)) > NEAR_SHELF_M * 1.3 or \
                    self._wall_between(pose[:2], (shelf.x, shelf.y), max(shelf.size[:2]) / 2):
                near = self._near_shelf(shelf)
                if near is None:
                    return CommandResult(ok=False, detail="no_route")
        return self.shelf_mover.start(shelf, to, place_id, near, whole, keep)

    def _near_shelf(self, shelf: ShelfInfo) -> tuple[float, float, float] | None:
        """Where to leave the rest to the robot's own command: the spot around a shelf with the shortest way to it and
        nothing between the two, facing it. None when there is no such spot."""
        best = None
        for k in range(16):
            a = k * math.pi / 8
            x, y = shelf.x + NEAR_SHELF_M * math.cos(a), shelf.y + NEAR_SHELF_M * math.sin(a)
            if self._goal_in_zone(x, y) or self._wall_between((x, y), (shelf.x, shelf.y), max(shelf.size[:2]) / 2):
                continue
            r = self.plan(x, y, reach=False)
            if r is not None:
                if best is None or r.length < best[0]:
                    best = (r.length, (x, y, a + math.pi if a < math.pi else a - math.pi))
        return best[1] if best else None

    def _out_from_under(self, shelf: ShelfInfo, going: Callable[[], bool]) -> bool:
        """Straight out from under a shelf that was set down, by the side without a wall, forwards if both are free.
        Checked like driving by keys: anything in the way holds it up."""
        _, pose = self.robot.get("pose")
        if pose is None:
            return False
        def free(way: int) -> bool:
            m = way * (OUT_M + self.robot.body.x1)
            return self.map is None or not self._wall_between(
                pose[:2], (pose[0] + m * math.cos(pose[2]), pose[1] + m * math.sin(pose[2])), 0.0)
        way = next((w for w in (1, -1) if free(w)), None)
        if way is None:
            return False
        begun: list[tuple[float, float]] = []
        def far() -> float:
            _, odom = self.robot.get("odom")
            return math.dist(begun[0], odom["pose"][:2]) if begun and odom else 0.0
        def steer(now: float, odom: dict) -> tuple[float, float]:
            if not begun:
                begun.append(tuple(odom["pose"][:2]))
            return (way * OUT_V if far() < OUT_M else 0.0), 0.0
        if not self.teleop.start_steer(steer):
            return False
        t0 = time.time()
        while going() and far() < OUT_M and time.time() - t0 < OUT_S and self.teleop.steer_status()[0]:
            time.sleep(0.1)
        self.teleop.stop_steer()
        return far() >= OUT_M

    def _shelf_failed(self, shelf: ShelfInfo, why: P.Note) -> None:
        """Nobody may be looking at the page: tell them. The assistant tells it once it stops trying."""
        if self.assistant.live is None or self.assistant.live.state != "running":
            self.tell_shelf(shelf.id, reason_of(why.code), None)

    def tell_shelf(self, shelf_id: str, reason: str, task: str | None) -> tuple[str, str | None]:
        """A shelf move that is given up: a notification with where the shelf and the robot are and what it sees.
        Returns the same for the assistant's conversation, the photo kept with `task`."""
        shelf = next((s for s in self.robot.shelves() if s.id == shelf_id), None)
        if shelf is None:
            return "", None
        _, pose = self.robot.get("pose")
        jpg = self.assistant.do.picture()
        text = self.alerts.shelf_failed(shelf.name, reason, (shelf.x, shelf.y), pose[:2] if pose else None, jpg)
        return text, self.assistant.do._save(task, jpg) if jpg and task else None

    def _wall_between(self, a: tuple[float, float], b: tuple[float, float], room: float) -> bool:
        """Whether the map has a wall on the straight line from `a` to `room` m short of `b` (what stands at `b` may be
        in the map itself)."""
        m, far = self.map, math.dist(a, b)
        n = max(2, math.ceil(max(0.0, far - room) / (m.resolution / 2)))
        for k in range(n + 1):
            f = k / n * max(0.0, far - room) / far if far else 0.0
            col = int((a[0] + (b[0] - a[0]) * f - m.origin_x) / m.resolution)
            row = m.occupancy.shape[0] - 1 - int((a[1] + (b[1] - a[1]) * f - m.origin_y) / m.resolution)
            if 0 <= row < m.occupancy.shape[0] and 0 <= col < m.occupancy.shape[1] and m.occupancy[row, col] == 1:
                return True
        return False

    def go_stop(self, stop: P.PatrolStop) -> CommandResult:
        """A patrol stop: a saved place where the robot keeps it now, or a point with its heading."""
        if stop.place:
            place = self._place(stop.place)
            if place is None:
                return CommandResult(ok=False, detail="place_missing")
            return self.go(place.x, place.y, Finish(kind="place", place=place.id), stop.name)
        return self.go(stop.x, stop.y, Finish(kind="point", yaw=stop.yaw), stop.name)

    # ---------- patrol routes ----------
    def fingerprint(self, route: P.PatrolRoute) -> str:
        return geometry(route, self.zone_store.get(route.map_id), self.places)

    def route_view(self, route: P.PatrolRoute) -> P.PatrolRoute:
        """A route as the page sees it: whether its trial run still holds, and its look points while they match."""
        fp = self.fingerprint(route)
        ok = route.trial is not None and route.trial.geometry == fp
        look = route.look if route.look is not None and route.look.geometry == fp else None
        return route.model_copy(update={"validated": ok, "look": look})

    def save_patrol_route(self, route: P.PatrolRoute) -> P.PatrolRoute:
        """The page edits stops, options and schedule; the trial record and the look points are the server's."""
        old = self.patrol_store.route(route.id)
        route = route.model_copy(update={"trial": old.trial if old else None, "validated": False,
                                         "look": old.look if old else None})
        view = self.route_view(route)
        if route.schedule.enabled and not view.validated:
            route = route.model_copy(update={"schedule": route.schedule.model_copy(update={"enabled": False})})
        self.patrol_store.save_route(route)
        return self.route_view(route)

    # ---------- a map made again: bring routes and zones over ----------
    def map_moving(self) -> P.MapMoving:
        """Routes and keep-out zones on another map the cockpit kept: the map with the most of them."""
        current = self.map_id
        if current is None:
            return P.MapMoving()
        found: dict[str, tuple[list[str], int]] = {}
        for r in self.patrol_store.routes():
            if r.map_id != current:
                names, n = found.get(r.map_id, ([], 0))
                found[r.map_id] = (names + [r.name], n)
        for map_id in self.zone_store.maps():
            zones = self.zone_store.get(map_id)
            if map_id != current and zones:
                names, _ = found.get(map_id, ([], 0))
                found[map_id] = (names, len(zones))
        kept = [m for m in found if self.map_archive.load(m) is not None]
        if not kept:
            return P.MapMoving()
        best = max(kept, key=lambda m: (len(found[m][0]), found[m][1]))
        return P.MapMoving(from_map=best, routes=found[best][0], zones=found[best][1])

    def align_maps(self, from_map: str):
        old = self.map_archive.load(from_map)
        if old is None or self.map is None:
            return JSONResponse({"detail": "that map was not kept"}, status_code=404)
        ow, nw = map_ops.surfaces(old), map_ops.surfaces(self.map)
        move, share = map_ops.align(ow, nw)
        shown = move.points(ow[::max(1, len(ow) // 3000)])
        return P.MapAlignment(from_map=from_map, x=round(move.x, 4), y=round(move.y, 4), theta=round(move.theta, 5),
                              share=round(share, 3), walls=[(round(float(x), 2), round(float(y), 2)) for x, y in shown])

    def move_maps(self, req: P.MapMoveRequest):
        """Bring routes, keep-out zones and accepted changes from an old map onto the current one, through a move
        someone has looked at. Routes need a trial run again; their look points are worked out again after it."""
        new_id, old_id = self.map_id, req.from_map
        if new_id is None or old_id == new_id:
            return JSONResponse({"detail": "nothing to move"}, status_code=409)
        if self.patrol.live is not None:
            return JSONResponse({"detail": "a patrol is running"}, status_code=409)
        move = Move(req.x, req.y, req.theta)

        zones = []
        for store in (self.zone_store, self.record_only, self.sentry_areas, self.sentry_range):  # all rectangles
            moved_here = [map_ops.moved_zone(move, z) for z in store.get(old_id)]
            if moved_here:
                here = store.get(new_id)
                store.save(new_id, here + [z for z in moved_here if z.id not in {h.id for h in here}])
                store.save(old_id, [])
            if store is self.zone_store:
                zones = moved_here
        for p in self.capture_plans.plans(old_id):  # capture plans: their area, legs and turns
            pt = lambda xy: tuple(round(v, 3) for v in move.point(*xy))  # noqa: E731
            self.capture_plans.save(p.model_copy(update={
                "map_id": new_id, "area": map_ops.moved_zone(move, p.area),
                "path": [leg.model_copy(update={"points": [pt(q) for q in leg.points]}) for leg in p.path],
                "turns": [t.model_copy(update={"x": pt((t.x, t.y))[0], "y": pt((t.x, t.y))[1],
                                               "sweep": None if t.sweep is None else tuple(move.yaw(a) for a in t.sweep)})
                          for t in p.turns],
                "left_out": [[pt(q) for q in line] for line in p.left_out]}))

        def brought(p):
            x, y = move.point(p.x, p.y)
            return replace(p, x=round(x, 3), y=round(y, 3), theta=round(move.yaw(p.theta), 4))
        self.own_places.move(old_id, new_id, brought)
        stayed = set()
        for p, (x, y, theta) in map_ops.left_behind(self.map_archive.places(old_id) or [], self.robot_places, move):
            if self.fixed_place(p.id):
                stayed.add(p.id)
            elif "x" not in self.own_places.changes(new_id).get(p.id, {}):  # the robot has it where it stood: put right here
                self.own_places.change(new_id, p.id, x=round(x, 3), y=round(y, 3), theta=round(theta, 4))
        self.places = self.own_places.over(new_id, self.robot_places)
        self.places_rev += 1
        places = {p.name: p for p in self.places if p.id not in stayed}  # a place left behind is no place to go
        moved = 0
        for r in self.patrol_store.routes():
            if r.map_id != old_id:
                continue
            headings = self._stop_headings(r)
            stops = []
            for s in r.stops:
                x, y = move.point(s.x, s.y)
                if s.place and s.name in places:  # the place of that name on the new map, not one left behind
                    p = places[s.name]
                    stops.append(s.model_copy(update={"place": p.id, "x": p.x, "y": p.y}))
                elif s.place:  # not saved there (yet): a point where it stood, facing the way it faced
                    yaw = headings.get(s.id)
                    stops.append(s.model_copy(update={"place": None, "x": round(x, 3), "y": round(y, 3),
                                                      "yaw": None if yaw is None else round(move.yaw(yaw), 4)}))
                else:
                    stops.append(s.model_copy(update={"x": round(x, 3), "y": round(y, 3),
                                                      "yaw": None if s.yaw is None else round(move.yaw(s.yaw), 4)}))
            self.patrol_store.save_route(r.model_copy(update={"map_id": new_id, "stops": stops, "trial": None,
                                                              "validated": False, "look": None}))
            entries = self.patrol_store.accepted_entries(r.id)
            for e in entries:
                pts = move.points((np.asarray(e["cells"], dtype=float).reshape(-1, 2) + 0.5) * cv.CELL)
                e["cells"] = sorted({(int(i), int(j)) for i, j in np.floor(pts / cv.CELL).astype(int)})
            if entries:
                self.patrol_store.save_accepted(r.id, entries)
            for run in self.patrol_store.runs(limit=10000):  # older runs did not say which map they ran on
                if run.route == r.id and run.map_id is None:
                    self.patrol_store.save_run(run.model_copy(update={"map_id": old_id}))
            moved += 1
        old = self.map_archive.load(old_id)
        share = map_ops.share_near(move, map_ops.surfaces(old), map_ops.surfaces(self.map)) if old is not None else 0.0
        self.map_archive.add_move(old_id, new_id, move, share)
        self.places_loaded(new_id)
        self.records_rev += 1
        _log(f"moved {moved} routes and {len(zones)} keep-out zones from map {old_id} to {new_id}")
        return {"routes": moved, "zones": len(zones)}

    def _stop_headings(self, route: P.PatrolRoute) -> dict[str, float]:
        """Which way the robot faced at each stop on the route's latest run that photographed it (from the stop
        photos' frames): for a saved place that does not exist on the new map."""
        out: dict[str, float] = {}
        for run in self.patrol_store.runs(limit=50):
            if run.route != route.id:
                continue
            track = self.patrol_store.track(run.id)
            by_photo = {f.photo: f.yaw for f in (track.frames if track else []) if f.camera == "front" and f.photo}
            for s in run.stops:
                for p in s.photos:
                    if s.id not in out and p in by_photo:
                        out[s.id] = by_photo[p]
            if len(out) == len(route.stops):
                break
        return out

    def replan_looks(self, route_id: str):
        """Work a route's look points out again, from its latest completed run that has coverage data."""
        route = self.patrol_store.route(route_id)
        if route is None:
            return JSONResponse({"detail": "unknown route"}, status_code=404)
        fp = self.fingerprint(route)
        for run in self.patrol_store.runs():
            if run.route != route_id or run.outcome != "completed" or run.coverage is None:
                continue
            stored, track = self.patrol_store.coverage(run.id), self.patrol_store.track(run.id)
            if stored is None or track is None:
                continue
            got = look_plan(track.frames, stored[1], self.walls, self.current_zones(), [s.at for s in run.stops])
            if got is None:
                continue
            points, before, after = got
            plan = P.PatrolLookPlan(points=points, run=run.id, geometry=fp, at=time.time(), before=round(before, 3),
                                    expected=round(after, 3))
            route = route.model_copy(update={"look": plan})
            self.patrol_store.save_route(route)
            return self.route_view(route)
        return JSONResponse({"detail": "no completed run with coverage yet"}, status_code=409)

    def coverage_cells(self, run_id: str):
        live = self.patrol.live_coverage(run_id)
        if live is not None:
            return live
        stored = self.patrol_store.coverage(run_id)
        return stored[0] if stored is not None else JSONResponse({"detail": "no coverage"}, status_code=404)

    def change_normal(self, run_id: str, change_id: str):
        """Someone says a change belongs: mark it, and leave those cells in that state out of later comparisons."""
        run = self.patrol_store.run(run_id)
        c = next((c for c in run.changes if c.id == change_id), None) if run else None
        if c is None:
            return JSONResponse({"detail": "unknown change"}, status_code=404)
        run = run.model_copy(update={"changes": [x.model_copy(update={"normal": True}) if x.id == change_id else x
                                                 for x in run.changes]})
        self.patrol_store.save_run(run)
        cells = self.patrol_store.change_cells(run_id).get(change_id, [])
        if c.kind == "look":  # no cells of its own: the place around it, as the photos placed it
            i, j = cv.cell_of(c.x, c.y)
            cells = [[i + di, j + dj] for di in range(-6, 7) for dj in range(-6, 7)]
        if cells:
            self.patrol_store.accept(run.route, c.kind, cells, run_id)
        self.records_rev += 1
        return run

    def _saw(self, run_id: str, seen: P.PatrolSeen) -> None:
        self.patrol_store.saw(run_id, seen)
        self.records_rev += 1

    def seen_said(self, run_id: str, seen_id: str, said: str | None):
        """Somebody looked at what the photos showed and says what it is: real, or as it should be."""
        run = self.patrol_store.run(run_id)
        one = next((x for x in run.seen if x.id == seen_id), None) if run else None
        if one is None:
            return JSONResponse({"detail": "unknown photo"}, status_code=404)
        self._saw(run_id, one.model_copy(update={"said": said}))
        return self.patrol_store.run(run_id)

    def mark_normal(self, run_id: str, finding_id: str):
        """Someone looked at a finding and says it belongs there: mark it, and teach the route's baseline."""
        run = self.patrol_store.run(run_id)
        f = next((f for f in run.findings if f.id == finding_id), None) if run else None
        if f is None:
            return JSONResponse({"detail": "unknown finding"}, status_code=404)
        findings = [x.model_copy(update={"normal": True}) if x.id == finding_id else x for x in run.findings]
        run = run.model_copy(update={"findings": findings})
        self.patrol_store.save_run(run)
        route = self.patrol_store.route(run.route)
        if f.kind == "obstacle" and route is not None:
            self.baselines.add_around(route.id, route.map_id, f.x, f.y, (f.size or 0.2) / 2 + 0.15)
        self.records_rev += 1
        return run

    def annotate(self, run_id: str, req: P.AnnotationRequest):
        """An agent's verdict on a stop or a finding of a run; the run may still be driving."""
        run = self.patrol_store.run(run_id)
        if run is None:
            return JSONResponse({"detail": "unknown run"}, status_code=404)
        kinds = {s.id: "stop" for s in run.stops}
        kinds |= {f.id: "finding" for f in run.findings + self.patrol.live_findings(run_id)}
        kinds |= {c.id: "change" for c in run.changes + self.patrol.live_changes_of(run_id)}
        if req.target not in kinds:
            return JSONResponse({"detail": "unknown target"}, status_code=404)
        a = P.PatrolAnnotation(**(req.model_dump() | {"severity": req.severity if req.verdict == "abnormal" else None}),
                               kind=kinds[req.target], at=time.time())
        if a.verdict == "normal" and any(s.id == a.target and s.state == "skipped" for s in run.stops):
            # Its photo shows what was ahead when the robot could not get there: "nothing on the floor, nobody there" of a
            # room behind a closed door (2026-12-29) is not to be read as all well, nor to clear anything.
            a = a.model_copy(update={"verdict": "unclear", "note": ""})
        self.patrol_store.annotate(run_id, a)
        self.records_rev += 1
        self.events.add(event="annotated", at=a.at, run=run_id, route=run.route, annotation=a)
        if a.verdict == "abnormal":
            self._react(run, a)
        elif a.verdict == "normal":
            self.alerts.cleared(run, a.target, a.note)
        return a

    def agent_look(self, run_id: str, req: P.PatrolLookAsk):
        """An agent asks the run driving now for a closer look (stage B): taken at the next point the run can stop."""
        run = self.patrol.run
        if self.patrol.live is None or run is None or run.id != run_id:
            return JSONResponse({"detail": "the run is not driving"}, status_code=409)
        targets = {s.id for s in run.stops} | {f.id for f in self.patrol.live_findings(run_id)}
        if req.target not in targets:
            return JSONResponse({"detail": "unknown target"}, status_code=404)
        if not self.patrol.look(AGENT + req.by, req.target, req.x, req.y, req.yaw, req.wait_s, req.note):
            return JSONResponse({"detail": "already asked for this target, or the run has taken its "
                                           f"{LOOK_MAX_PER_RUN} looks"}, status_code=409)
        return {"ok": True}

    def agent_run(self, plan: P.AgentPlan, keep: bool = False):
        """An agent's steps, run as a sentence's plan runs (stage C). Only while nobody else has the robot: a person
        driving, a patrol or another plan comes first, and whoever takes the controls stops it."""
        if self.teleop.estop is not None:
            return JSONResponse({"detail": "emergency stop"}, status_code=409)
        if self.teleop.owner not in (None, AGENT + plan.by):
            return JSONResponse({"detail": "someone has the controls"}, status_code=409)
        if (busy := self.busy_with()) is not None:
            return JSONResponse({"detail": busy}, status_code=409)
        steps = plan.steps if keep else vetted(plan.steps, self._assistant_context())  # keep: checked already
        if isinstance(steps, str):
            return JSONResponse({"detail": steps}, status_code=422)
        page = AGENT + plan.by
        if not self.teleop.take(page):
            return JSONResponse({"detail": "someone has the controls"}, status_code=409)
        if not self.assistant.run(page, steps, plan.by):
            self.teleop.drop(page)
            return JSONResponse({"detail": "another plan is running"}, status_code=409)
        _log(f"agent {plan.by}: {len(steps)} steps")
        return self.assistant.live

    def agent_actions(self) -> dict:
        """What an agent can have done here, each with its arguments, and what it may name in them."""
        ctx = self._assistant_context()
        acts = [a for a in actions_mod.catalog(self.robot, self.models.can_look(), self.alerts.channels.ready(), self.assistant_modes())
                if a.do not in ("order", "order_delete")]
        one = {a.do: a for a in acts}  # the adapter's own share "robot"
        return {"robot": ctx["robot"], "now": ctx["now"], "places": [{"id": i, "name": n, "note": "; ".join(x for x in (note, ctx["facts"].get(i), f"{ctx['far'][i]:.1f} m from the robot" if i in ctx["far"] else "") if x)} for i, n, note in ctx["places"]],
                "routes": [{"id": i, "name": n} for i, n in ctx["routes"]], "shelves": [{"id": i, "name": n} for i, n in ctx["shelves"]],
                "shelf_spots": ctx["shelf_spots"],
                "actions": [{"do": do, "line": "\n".join(x.line for x in acts if x.do == do) if do == "robot" else a.line,
                             "schema": actions_mod.schema(do), "reads": do in actions_mod.READS} for do, a in one.items()]}

    def agent_step(self, req: P.AgentStep):
        """One step for an agent, done when this returns: its report as the assistant's models get it, with the advice that goes with its
        reason. It keeps near where the last long drive took it, as a step the assistant adds by itself does."""
        step = req.step.model_copy(update={"own": True})
        if step.do == "point":
            if step.x is None or step.y is None:
                return JSONResponse({"detail": "point without x and y"}, status_code=422)
        else:
            plan = checked(json.dumps({"reply": "", "steps": [step.model_dump(exclude_defaults=True, exclude={"own"})]}), self._assistant_context(), 1)
            if plan.problem or step.do in ("order", "order_delete"):
                return JSONResponse({"detail": plan.detail or "standing orders are a person's to make and end"}, status_code=422)
            step = plan.steps[0].model_copy(update={"own": True})
        if (bad := doable.cannot(self, [step])) is not None:
            return JSONResponse({"detail": bad.said("en")}, status_code=409)
        res = self.agent_run(P.AgentPlan(steps=[step], by=req.by), keep=True)
        if isinstance(res, JSONResponse):
            return res
        self.assistant.wait()
        rep = self.assistant.last
        if rep is None:
            return JSONResponse({"detail": self.assistant.live.why or "it did not start"}, status_code=409)
        return rep.model_dump(exclude_defaults=True) | {"result": rep.result, "photo": f"{self.assistant.live.task}/{rep.photo}" if rep.photo else None,
                                                        "advice": actions_mod.ADVICE.get(actions_mod.REASONS.get(rep.reason, ""), "")}

    def agent_stop(self) -> P.AssistantLive | None:
        """Stop an agent's plan, and the move it set going."""
        live = self.assistant.live
        if live is not None and live.state == "running" and (self.teleop.owner or "").startswith(AGENT):
            self.assistant.stop("cancelled")
            if self.patrol.live is not None:
                self.patrol.end()
            self.route.cancel()
            self.robot.cancel()
        return self.assistant.live

    def _react(self, run: P.PatrolRun, a: P.PatrolAnnotation) -> None:
        """An abnormal verdict naming an event: alert as that event says (once per event and spot), and take a
        closer look when the event is live and asks for one. The look does not wait for the alert to be a new one:
        a change in the way alerts as soon as the fast layer hands it out, before its verdict (alerts.change), and
        in the simulator (2026-11-09) that kept a pallet in the way from ever getting its look."""
        live = self.patrol.live is not None and self.patrol.run is not None and self.patrol.run.id == run.id
        findings = run.findings or self.patrol.live_findings(run.id)
        changes = run.changes or self.patrol.live_changes_of(run.id)
        view = run.model_copy(update={"findings": findings, "changes": changes})
        self.alerts.verdict(view, a.target, a.event, a.note, live)
        ev = self.patrol_settings.event(a.event, run.started)
        if ev is None or not (live and ev.live and ev.reaction == "look_closer"):
            return
        x, y = a.x, a.y
        f = next((f for f in findings if f.id == a.target), None) or next((c for c in changes if c.id == a.target), None)
        if (x is None or y is None) and f is not None:
            x, y = f.x, f.y
        self.patrol.look(ev.id, a.target, x, y)

    def _held(self, run: P.PatrolRun, c: P.PatrolChange) -> str | None:
        """Why a change is only recorded, not alerted: "quiet" in a record-only area, "first" when the route's last
        compared run did not have it (with `persist` on), or None."""
        if any(min(z.x1, z.x2) <= c.x <= max(z.x1, z.x2) and min(z.y1, z.y2) <= c.y <= max(z.y1, z.y2)
               for z in self.record_only.get(run.map_id)):
            return "quiet"
        if not self.patrol_settings.compare().persist:
            return None
        before = next((r for r in self.patrol_store.runs() if r.route == run.route and r.started < run.started
                       and not r.trial and r.compared), None)
        if before is None:  # nothing compared before it: nothing to wait for
            return None
        again = any(b.kind == c.kind and math.hypot(b.x - c.x, b.y - c.y) <= max(PERSIST_M, (b.size + c.size) / 2)
                    for b in before.changes)
        return None if again else "first"

    def _latest_verdicts(self, run_id: str) -> dict[str, str]:
        """The agents' latest verdict on each target of a run."""
        return {a.target: a.verdict for a in sorted(self.patrol_store.annotations(run_id), key=lambda a: a.at)}

    def _verdicts_in(self, run_id: str) -> bool:
        """Whether an ended run still waits for agents' verdicts: not when none came for it at all (no agent judges
        this run), nor once every stop that took photos and every change handed to agents has one."""
        run = self.patrol_store.run(run_id)
        notes = self.patrol_store.annotations(run_id)
        if run is None or not notes:
            return True
        judged = {a.target for a in notes}
        return all(s.id in judged for s in run.stops if s.photos) and all(c.id in judged for c in run.changes if c.judged)

    def _someone_else(self, kind: str, command: str | None) -> None:
        """Somebody other than this cockpit started a command on the robot or took manual control (foreign.py)."""
        print(f"{time.strftime('%H:%M:%S')} someone else at the controls: {kind} {command or ''}".rstrip(), flush=True)
        self.sentry.pause("someone_else", halt=False)  # their command runs: left to them
        if self.patrol_settings.get().messages.foreign:
            _, pose = self.robot.get("pose")
            self.alerts.someone_else(kind, command, pose)

    def _incident_photo(self, inc: P.Incident) -> bytes | None:
        """An incident's photo, from its run, sentry stretch or guard session."""
        if not inc.photo:
            return None
        name = inc.photo.rsplit("/", 1)[-1]
        if inc.source == "assistant":
            path = self.assistant.photos / Path(inc.ref).name / name
            return path.read_bytes() if path.is_file() else None
        store = {"patrol": self.patrol_store, "sentry": self.sentry_store, "guard": self.guard_store}[inc.source]
        path = store.photo(inc.ref, name)
        return path.read_bytes() if path is not None else None

    def take_incident(self, iid: str, by: str) -> P.Incident | None:
        return self.incidents.take(iid, by)

    def close_incident(self, iid: str, by: str, req: P.IncidentClose, may_drive: bool):
        """Close an incident; a fixed thing is marked where it was told (not told again there), and the sentry
        guarding it, or the assistant's task on hold for it, goes on or home when asked (operators). A string says why not."""
        inc = self.incidents.store.get(iid)
        if inc is None:
            return "unknown"
        if inc.state == "closed":
            return "closed"
        guarding = self.sentry.live if inc.source == "sentry" else None
        guards_it = guarding is not None and guarding.phase == "guarding" and guarding.session == inc.ref \
            and guarding.event is not None and guarding.event.id == inc.target
        if req.then is not None and not may_drive:
            return "not_allowed"
        if inc.source == "sentry" and inc.kind == "smoke_fire":
            self._smoke_was(inc.ref, inc.target, req.outcome == "real")
        if req.outcome == "fixed_thing":
            if inc.source == "sentry":
                self.mark_sentry_standing(inc.ref, inc.target, True)
            elif inc.source == "assistant" and (at := where_told(inc.target)) is not None and self.map_id:
                self.sentry_store.mark_standing(self.map_id, at, time.time())
            elif inc.source == "patrol":
                run = self.patrol_store.run(inc.ref)
                if run is not None and any(c.id == inc.target for c in run.changes):
                    self.change_normal(inc.ref, inc.target)
                elif run is not None and any(f.id == inc.target for f in run.findings):
                    self.mark_normal(inc.ref, inc.target)
        task = self.assistant.live if inc.source == "assistant" else None
        waits_for_it = task is not None and task.hold is not None and (task.task, task.hold.target) == (inc.ref, inc.target)
        done = self.incidents.resolve(iid, by, req.outcome, req.note)
        if req.then is not None and guards_it:
            self.sentry.go_on(req.then)
        if req.then is not None and waits_for_it:
            self.lookout.decide(req.then, by)
        return done if done is not None else "closed"

    def _smoke_was(self, sid: str, eid: str, real: bool) -> None:
        """Somebody said what the smoke the sentry told of was: none is kept with its photo, for the next time it is seen from there."""
        s = self.sentry_store.session(sid)
        ev = next((e for e in s.events if e.id == eid), None) if s is not None else None
        photo = self.sentry_store.photo(sid, ev.photo) if ev is not None and ev.photo else None
        if ev is None or ev.kind != "smoke" or (photo is None and not real):
            return
        self.sentry_store.mark_lamp(s.map_id, (ev.from_x, ev.from_y, ev.heading), None if real else photo.read_bytes(), time.time())

    def mark_sentry_standing(self, sid: str, eid: str, on: bool) -> P.SentryEvent | None:
        """Somebody says what the sentry told about is a thing standing there (on), or takes that back (docs/sentry.md):
        somebody there or lying down only, at a place the sentry could tell; None otherwise."""
        s = self.sentry_store.session(sid)
        ev = next((e for e in s.events if e.id == eid), None) if s is not None else None
        if s is None or ev is None or ev.kind not in ("person", "person_down") or ev.x is None or ev.y is None or s.map_id is None:
            return None
        self.sentry_store.mark_standing(s.map_id, (ev.x, ev.y), time.time(), on)
        with self.sentry.lock:  # the stretch running now keeps its own copy: the same event there too
            live = self.sentry.session if self.sentry.session is not None and self.sentry.session.id == sid else None
            for e in (live.events if live is not None else []):
                if e.id == eid:
                    e.standing = on
        ev.standing = on
        self.sentry_store.save(live if live is not None else s)
        return ev

    def _stored_photo(self, run_id: str, name: str) -> bytes | None:
        path = self.patrol_store.photo(run_id, name)
        return path.read_bytes() if path is not None else None

    def _set_light(self, which: str, intensity: int) -> None:
        self.robot.set_light(which, intensity)
        setattr(self.lights, which, intensity)

    def _light(self, which: str, intensity: int) -> int:
        """Set a light for a patrol; returns what it was (0 when this server never set it, or it was on only
        for reversing)."""
        before = getattr(self.lights, which) or 0
        if which == "back" and self.reversing_light.taken():
            before = 0
        self._set_light(which, intensity)
        return before

    def _reversing_light_loop(self) -> None:
        while not self.closed.is_set():
            try:
                backing = self.teleop.sent[0] < -0.005 and self.patrol.live is None  # a patrol sets its own lights
                self.reversing_light.tick(backing, time.time())
            except Exception as e:  # noqa: BLE001  the robot did not answer: try again on the next round
                _log(f"reversing light: {type(e).__name__}")
            self.closed.wait(0.2)

    def start_patrol(self, route_id: str, trigger: str = "manual", from_stop: int = 0) -> CommandResult:
        """`from_stop`: the stops before it were done already (the robot's agent carrying on with a patrol)."""
        why = self.busy_with()
        if why is not None and why != "patrol_running":  # the patrol runner says so itself
            return CommandResult(ok=False, detail=why)
        route = self.patrol_store.route(route_id)
        if route is None:
            return CommandResult(ok=False, detail=f"unknown patrol route {route_id}")
        if self.map is None or route.map_id != self.map_id:
            return CommandResult(ok=False, detail="the route belongs to another map")
        _, status = self.robot.get("status")
        if status and status["shelf"]:
            return CommandResult(ok=False, detail="carrying_shelf")
        if any(s.place for s in route.stops) and "navigation" in self.robot.features:
            self.places = self.read_places(self.map_id)  # saved places as the robot keeps them now
        where = {p.id: p for p in self.places}
        stops = [s.model_copy(update={"x": where[s.place].x, "y": where[s.place].y}) if s.place in where else s
                 for s in route.stops]
        view = self.route_view(route.model_copy(update={"stops": stops}))  # the whole route: its trial still counts
        if from_stop:
            view = view.model_copy(update={"stops": view.stops[from_stop:], "look": None})
        return self.patrol.start(view, trigger)

    def _schedulable(self) -> list[P.PatrolRoute]:
        if self.map is not None:
            return [self.route_view(r) for r in self.patrol_store.routes() if r.map_id == self.map_id]
        # The robot has not answered since the cockpit started: the routes of the map it was on, as last checked,
        # so that their times are still due, wait for it and are recorded when it does not come back (2026-11-14:
        # four patrols went by unrecorded while the office Wi-Fi was down). Nothing is switched off unchecked.
        last = self.map_archive.current()
        return [r.model_copy(update={"validated": r.trial is not None}) for r in self.patrol_store.routes()
                if r.map_id == last]

    def robot_up(self) -> bool:
        """Whether the robot answered lately (as the health log tells it)."""
        t, status = self.robot.get("status")
        return status is not None and time.time() - t <= STALE_S

    def departure_blocker(self) -> tuple[str, bool] | None:
        """Why a scheduled patrol may not leave now: (note code, waits for charging) or None."""
        if self.on_own():
            return "robot_on_its_own", False
        if not self.robot_up():
            return "robot_unreachable", False
        t = self.teleop
        _, status = self.robot.get("status")
        why = self.busy_with()
        if why is not None:
            return why, False
        plan = self.assistant.live
        if plan is not None and plan.state in ("running", "planning"):  # a plan's looks and waits drive nothing
            return "someone_driving", False
        if self.sentry.guarding():
            return "sentry_guarding", False
        if self.sentry.make_way():
            return "sentry_making_way", False
        if self.cute.playing:
            return "someone_driving", False
        if t.estop is not None:
            return "estop_active", False
        if self.route.progress is not None or self.shelf_mover.shelf is not None or time.time() - t.drove_at < QUIET_S \
                or t.sent != (0.0, 0.0):
            return "someone_driving", False
        if status and status["shelf"]:
            return "carrying_shelf", False
        if status and status["errors"]:
            return "robot_error", False
        if status and status["battery"] is not None and status["battery"] < BATTERY_MIN:
            return "battery_low", True
        return None

    # ---------- capture runs (capture.py) ----------
    def _dock_xy(self) -> tuple[float, float] | None:
        dock = self._place(DOCK) if self.map is not None else None
        return (dock.x, dock.y) if dock is not None else None

    def _capture_plan(self, settings: P.CaptureSettings, points=()):
        """The route's stops where the robot keeps them now, and the dock: (route, stops, home, error note)."""
        route = self.patrol_store.route(settings.route) if settings.route else None
        if route is None and not points:
            return None, [], None, "unknown_route"
        if route is not None and (self.map is None or route.map_id != self.map_id):
            return None, [], None, "other_map"
        stops = []
        if route is not None and not points:
            if any(s.place for s in route.stops) and "navigation" in self.robot.features:
                self.places = self.read_places(self.map_id)
            where = {p.id: p for p in self.places}
            stops = [s.model_copy(update={"x": where[s.place].x, "y": where[s.place].y}) if s.place in where else s
                     for s in route.stops]
        dock = self._place(DOCK) if self.map is not None else None
        return route, stops, ((dock.x, dock.y) if dock is not None else None), None

    def _patrol_photos(self, route_id: str) -> tuple[int | None, float]:
        """Photos the route's last full patrol kept, and how big they were (median)."""
        for r in self.patrol_store.runs(limit=50):
            if r.route != route_id or r.outcome != "completed" or r.trial:
                continue
            track = self.patrol_store.track(r.id)
            if not track or not track.frames:
                continue
            sizes = [p.stat().st_size for f in track.frames[:60] if f.photo
                     and (p := self.patrol_store.photo(r.id, f.photo)) is not None]
            return len(track.frames), (float(np.median(sizes)) if sizes else PHOTO_BYTES)
        return None, PHOTO_BYTES

    def capture_estimate(self, settings: P.CaptureSettings | None, points=(), plan: P.CapturePlan | None = None
                         ) -> P.CaptureEstimate | P.Note:
        """A plan as edited (not saved), or a route's run."""
        if plan is not None:
            if self.map is None or plan.map_id != self.map_id:
                return P.Note(code="other_map")
            return self.capture.estimate(plan.settings, [], self._dock_xy(), plan=self.prepare_plan(plan))
        if settings is None:
            return P.Note(code="unknown_route")
        route, stops, home, err = self._capture_plan(settings, points)
        if err:
            return P.Note(code=err)
        photos, size = self._patrol_photos(route.id) if route is not None else (None, PHOTO_BYTES)
        return self.capture.estimate(settings, stops, home, points, photos, size)

    def start_capture(self, settings: P.CaptureSettings | None, points=(), parent: str | None = None,
                      plan_id: str | None = None, trigger: str = "manual", stay: bool = False) -> CommandResult:
        """A plan's latest version (checked for room against the zones as they are now), or a route's run.
        `stay`: it stays where the run ends (an auto re-shoot goes on from there)."""
        why = self.busy_with()
        if why is not None and why not in ("patrol_running", "capture_running"):  # those two: as before, below
            return CommandResult(ok=False, detail=why)
        _, status = self.robot.get("status")
        if status and status["shelf"]:
            return CommandResult(ok=False, detail="carrying_shelf")
        if plan_id is not None:
            try:
                plan = self.capture_plans.plan(plan_id)
            except ValueError:
                plan = None
            if plan is None:
                return CommandResult(ok=False, detail="unknown_plan")
            if self.map is None or plan.map_id != self.map_id:
                return CommandResult(ok=False, detail="other_map")
            plan = self.prepare_plan(plan)
            est = self.capture.estimate(plan.settings, [], self._dock_xy(), plan=plan)
            checks = self.capture_checks(plan)
            if checks.dark or checks.blocked:
                _log(f"capture {plan.name}: setting off although " + "; ".join(
                    (["it is dark"] if checks.dark else []) + ([f"{len(checks.blocked)} turns may be blocked"]
                                                              if checks.blocked else [])))
            return self.capture.start(plan.settings, plan.name, self.map_id, [], self._dock_xy(), eta_s=est.seconds,
                                      plan=plan, trigger=trigger, checks=checks, stay=stay)
        if settings is None:
            return CommandResult(ok=False, detail="unknown_route")
        route, stops, home, err = self._capture_plan(settings, points)
        if err:
            return CommandResult(ok=False, detail=err)
        est = self.capture_estimate(settings, points)
        name = route.name if route is not None else (self.capture_store.run(parent).name if parent
                                                     and self.capture_store.run(parent) else "")
        return self.capture.start(settings, name, self.map_id, stops, home, points, parent,
                                  eta_s=est.seconds if isinstance(est, P.CaptureEstimate) else None, stay=stay)

    # ---------- capture plans (capture_plans.py) ----------
    def _reach(self):
        """What the robot can get to from the dock (or from where it is), round walls and keep-out zones: a check
        per place (planner.Planner.reachable), or None without a map."""
        start = self._dock_xy()
        if start is None:
            _, pose = self.robot.get("pose")
            start = (pose[0], pose[1]) if pose is not None else None
        return self.planner.reachable(start, self.current_zones()) if self.map is not None and start else None

    def capture_plans_now(self) -> list[P.CapturePlan]:
        """This map's plans, checked against the map, zones and walls as they are now: a zone added since a plan was
        saved shows on it at once (a run checks again as it starts)."""
        plans = self.capture_plans.plans(self.map_id)
        return [self.prepare_plan(p) for p in plans] if self.map is not None else plans

    def prepare_plan(self, plan: P.CapturePlan) -> P.CapturePlan:
        """Turns in the order the tour reaches them, each checked for room against walls, zones and the dock; legs
        checked against zones and walls; what the robot cannot get to marked."""
        return cplans.prepare(plan, self.walls, self.current_zones(), self._dock_xy(), self.robot.body, self.map,
                              self._reach())

    def capture_zigzag(self, z: P.CaptureZigzag) -> P.CaptureLeg | P.Note:
        """A rectangle swept back and forth, from the corner nearest the dock (or the robot)."""
        if self.map is None:
            return P.Note(code="no_map")
        _, pose = self.robot.get("pose")
        start = self._dock_xy() or ((pose[0], pose[1]) if pose is not None else (z.x1, z.y1))
        zones = self.current_zones()
        leg = cplans.zigzag_leg(self.map, zones, z, self.robot.body, start,
                                lambda a, b: (r.points if (r := self.planner.plan(a, b, zones)) else None),
                                self._reach())
        return leg if leg is not None else P.Note(code="no_route")

    def capture_layout(self, area: P.CaptureArea) -> P.CaptureLayout | P.Note:
        """An area's default tour, from the piece nearest the dock (or the robot)."""
        if self.map is None:
            return P.Note(code="no_map")
        _, pose = self.robot.get("pose")
        start = self._dock_xy() or ((pose[0], pose[1]) if pose is not None else
                                    ((area.x1 + area.x2) / 2, (area.y1 + area.y2) / 2))
        return cplans.lay_out(self.map, self.current_zones(), area, self.robot.body, start, self.walls,
                              self._dock_xy(), self._reach())

    def capture_blocker(self, plan_id: str) -> tuple[str, bool] | None:
        """Why a plan's start time may not set off now: (note code, waits long) or None. Besides what a patrol needs,
        the robot on its dock, battery for the plan's estimated time and the way back, and the plan's map; a patrol
        still out is waited for as long as charging."""
        why = self.departure_blocker()
        if why is not None:
            return why[0], why[1] or why[0] == "patrol_running"
        try:
            plan = self.capture_plans.plan(plan_id)
        except ValueError:
            plan = None
        if plan is None:
            return "unknown_plan", False
        if self.map is None or plan.map_id != self.map_id:
            return "wrong_map", False
        _, status = self.robot.get("status")
        if "docking" in self.robot.features and status and status["power"] not in ("charging", "full"):
            return "not_docked", False
        est = self.capture.estimate(plan.settings, [], self._dock_xy(), plan=self.prepare_plan(plan))
        need = BATTERY_MIN + est.seconds / 60 * self.health.drain_per_min()
        if status and status["battery"] is not None and status["battery"] < need:
            return "battery_low", True
        return None

    def _capture_not_started(self, plan: P.CapturePlan, slot, outcome: str, code: str) -> None:
        """A plan's start time missed or skipped: a record of it, and a message says why."""
        at = slot.timestamp()
        self.capture_store.save_run(P.CaptureRun(
            id=self.capture_store.new_id(), route="", name=plan.name, map_id=plan.map_id, plan=plan.id,
            plan_version=plan.version, trigger="schedule", settings=plan.settings, started=at, ended=time.time(),
            outcome=outcome, note=P.Note(code=code)))
        self.alerts.capture_skipped(plan.name, at, code)

    def capture_clashes(self, plan: P.CapturePlan, days: int = 7) -> list[P.CaptureClash]:
        """Start times of a plan in the coming days whose run would still be going when a patrol is due, or that
        fall while one is out (a patrol taken to last as long as its last full run)."""
        est = self.capture_estimate(None, plan=plan)
        if not isinstance(est, P.CaptureEstimate):
            return []
        now = datetime.now()
        lasts: dict[str, float] = {}
        for r in self.patrol_store.runs(limit=100):
            if r.outcome == "completed" and r.ended and r.route not in lasts:
                lasts[r.route] = r.ended - r.started
        out = []
        routes = [r for r in self.patrol_store.routes() if r.map_id == plan.map_id and r.schedule.enabled]
        for at in slots_between(plan.schedule, now, now + timedelta(days=days)):
            end = at + timedelta(seconds=est.seconds)
            for r in routes:
                long = timedelta(seconds=lasts.get(r.id, 0.0))
                for pat in slots_between(r.schedule, at - long - timedelta(minutes=1), end):
                    out.append(P.CaptureClash(at=at.isoformat(timespec="minutes"), route=r.name,
                                              patrol_at=pat.isoformat(timespec="minutes")))
        return out

    def save_capture_plan(self, plan: P.CapturePlan) -> P.CapturePlan | P.Note:
        if self.map is None or plan.map_id != self.map_id:
            return P.Note(code="other_map")
        return self.capture_plans.save(self.prepare_plan(plan))

    def capture_requality(self, run_id: str, settings: P.CaptureSettings) -> P.CaptureRun | None:
        """Work out again what a run photographed clearly, with other thresholds (the drive's own settings stay)."""
        run = self.capture_store.run(run_id)
        if run is None or run.outcome == "running":
            return run
        keep = {"clear_views", "clear_within_m", "sharp_min"}
        run = run.model_copy(update={"settings": run.settings.model_copy(update={k: getattr(settings, k) for k in keep})})
        run = self.capture.work_out(run)
        self.capture_store.save_run(run)
        return run

    def _autohome_go(self) -> CommandResult:
        """Home on low battery or after standing idle: a plan from a sentence ends first, so its next step does not
        send the robot away again."""
        self.assistant.stop("low_battery")
        return self.go_home()

    def go_home(self) -> CommandResult:
        """Back to the dock around keep-out zones; the robot's own docking does the last bit. With no way there
        on the map from where the robot says it stands (in a zone, against a wall, or not where it thinks it is),
        the robot's own return home, which knows no zones: better than standing there until it is flat, as on
        2026-12-02, three hours with nothing asked of it."""
        dock = self._place(DOCK) if self.map is not None else None
        if dock is None:
            return self.route.direct(self.robot.return_home)
        r = self.go(dock.x, dock.y, Finish(kind="home"), "")
        if r.detail != "no_route":
            return r
        _log("no way home on the map from here: the robot's own return home")
        r = self.route.direct(self.robot.return_home)
        self.own_home = self.route.run_id if r.ok else None
        return r

    # ---------- commands ----------
    def _fail(self, what: str, note: str | None = None, detail: str = "", code: int | None = None) -> P.ResultMsg:
        texts = self.robot.error_texts(code) if code else {}
        return P.ResultMsg(what=what, ok=False, error=P.CommandError(
            code=code, texts=texts, note=P.Note(code=note) if note else None, detail=detail))

    def _result(self, what: str, result: CommandResult) -> P.ResultMsg | None:
        if result.ok:
            return P.ResultMsg(what=what, ok=True)
        _log(f"{what} failed: code={result.code} {result.detail}")
        return self._fail(what, code=result.code or None, detail=result.detail)

    def _goal_in_zone(self, x: float, y: float) -> bool:
        return bool(zone_ops.containing(self.current_zones(), x, y))

    def handle(self, me: str, msg) -> P.ResultMsg | None:
        """Run one client message. Returns a result to send back, if any. Runs in a worker thread."""
        r, t = self.robot, self.teleop
        kind = msg.t
        if kind == "estop":
            self.emergency_stop(me)
        elif kind == "estop_release":
            if t.estop is not None:
                _log(f"emergency stop released by {me}")
            t.release_estop()
        elif kind == "assistant_stop":  # anyone's, like the stop button: the plan and what it set going
            running = self.assistant.live is not None and self.assistant.live.state == "running"
            self.assistant.stop("cancelled")
            if running:
                if self.patrol.live is not None:
                    self.patrol.end()
                self.route.cancel()
                r.cancel()
        elif kind == "assistant_say":  # a new task, or heard by the one running: needs no controls
            if msg.photo and not PHOTO.fullmatch(msg.photo):
                return self._fail(kind, detail="bad photo")
            chat = self.assistant.chats.pick(msg.chat, msg.opened)
            if not msg.photo and addressed.is_stop(msg.text, self.models.limits().call_name.strip() or addressed.NAMES[msg.lang], typed=True) \
                    and commands.stop_said(self, me, msg.lang, msg.text):
                return P.ResultMsg(what=kind, ok=True, chat=chat)
            if why := self.assistant.say(me, self.names.get(me, ""), msg.text, msg.lang, chat, msg.photo, msg.replaces, msg.about):
                return self._fail(kind, note=why)
            return P.ResultMsg(what=kind, ok=True, chat=chat)
        elif kind == "assistant_view":
            self.assistant.view(me, msg.chat)
        elif kind == "assistant_mode":
            if self.assistant.chats.get(msg.chat) is None:
                return self._fail(kind, note="unknown_plan")
            self.assistant.auto(me, msg.chat, msg.auto)
            return P.ResultMsg(what=kind, ok=True)
        elif kind == "assistant_command":  # one that needs the robot takes the controls itself, if they are free
            return commands.run(self, me, msg)
        elif kind == "assistant_start" and (live := self.assistant.live) is not None and live.hands_off:
            return self._start_assistant(me)  # keeping an order, a message: whoever drives, the sentry too, goes on
        elif kind == "assistant_answer":
            if why := self.assistant.answer(msg.id, msg.choice, self.names.get(me, "")):
                return self._fail(kind, note=why)
            return P.ResultMsg(what=kind, ok=True)
        elif kind == "assistant_hold":
            return None if self.lookout.decide(msg.then, self.names.get(me, "")) else self._fail(kind, note="unknown_plan")
        elif kind == "stay":  # anyone's, like the stop button
            self.autohome.stay(msg.on)
        elif kind == "take":
            owner = t.owner
            if owner is not None and owner.startswith(AGENT) and owner != me:  # a person comes first: the agent stops
                _log(f"{me} took the controls from {owner}")
                self.assistant.stop("taken_over")
                self.route.cancel()
                r.cancel()
                t.drop(owner)
            t.take(me)
        elif kind == "drop":
            t.drop(me)
        elif kind == "follow_stop":  # anyone's, like the stop button
            self.follow.stop("stopped")
        elif kind == "cute_stop":
            self.cute.stop()
        elif kind == "find_stop":  # anyone's, like the stop button
            self.finder.stop()
        elif kind in ("sentry_stop", "sentry_continue", "sentry_home", "sentry_quiet",
                      "sentry_once_cancel"):  # anyone's, like stop
            return self._sentry_control(kind)
        elif kind == "guard_stop":  # anyone's, like stop
            return None if self.guard.stop() else self._fail(kind, note="guard_off")
        elif kind == "guide_stop":
            self.guide.stop("stopped")
        elif kind == "delivery_stop":
            self.delivery.stop()
        elif kind == "delivery_received":  # anyone's: whoever took it, not only whoever drives
            done = self.delivery.received(msg.run, me)
            return P.ResultMsg(what=kind, ok=True) if done.ok else self._fail(kind, note=done.detail)
        elif kind == "keys":
            if self.guard.live is not None:
                return None  # standing guard, nobody drives (the page grays its keys)
            t.set_keys(me, msg.model_dump())
            if t.is_owner(me) and (msg.up or msg.down or msg.left or msg.right):
                self.assistant.stop("taken_over")  # a drive key takes over from a plan too
                self.sentry.pause("someone")  # it waits until the robot has been left alone
                if self.capture.live is not None or self.reshoot.live is not None:
                    self.reshoot.stop(home=False)  # a drive key takes over: the capture ends, an auto re-shoot too
                    self.capture.stop("capture_taken_over", home=False)
                elif self.patrol.live is not None:
                    self.patrol.pause("patrol_driver")  # a drive key takes over: the patrol waits
                elif self.guide.live is not None:
                    self.guide.stop("taken_over")  # and the others end where the robot is
                elif self.delivery.live is not None:
                    self.delivery.stop()
                elif self.finder.live is not None:
                    self.finder.stop()
                elif self.route.progress or self.shelf_mover.shelf is not None:
                    self.shelf_mover.cancel()  # a drive key takes over from route following and shelf moves
                    self.route.cancel()
                    r.cancel()
        elif kind == "speed":
            t.set_speed(me, msg.v, msg.w)
        elif kind == "photo":
            path, saved = photos.take(r, self.cfg.data_dir, self.map_id)
            return P.ResultMsg(what="photo", ok=True, path=path) if saved else self._fail("photo", detail="no camera frame")
        elif not t.is_owner(me):
            return self._fail(_what(kind), note="not_owner")
        elif kind == "cancel_retrace":
            t.cancel_retrace(me)
        elif kind == "retrace":
            if t.estop is not None:
                return self._fail("retrace", note="estop_active")
            if self.follow.live is not None:
                return self._fail("retrace", note="follow_me_running")
            if self.guard.live is not None:
                return self._fail("retrace", note="guard_running")
            ok, reason = t.start_retrace(me)
            return P.ResultMsg(what="retrace", ok=ok, error=None if ok else P.CommandError(note=reason))
        else:
            try:
                return self._robot_command(me, msg)
            except NotSupported:
                return self._fail(_what(kind), note="not_supported")
        return None

    def emergency_stop(self, me: str) -> None:
        """Anyone's stop button: latch first, so nothing below can keep the robot from being stopped; then stop the
        route, manual driving and the robot's own command; then have every mode let go. One that fails or waits for
        the robot holds up none of the others."""
        self.teleop.latch(me)
        _log(f"EMERGENCY STOP by {me}")

        def cancel() -> None:
            try:
                self.robot.cancel()
            except NotSupported:
                pass  # and while latched the control loop keeps cancelling
        for what, stop in (("shelf move", self.shelf_mover.cancel), ("route", self.route.cancel),
                           ("driving", lambda: self.teleop.emergency_stop(me)), ("robot's command", cancel),
                           ("assistant", lambda: self.assistant.stop("estop")),
                           ("patrol", lambda: self.patrol.abort("estop_active")),
                           ("re-shoot", lambda: self.reshoot.stop(home=False)),
                           ("capture", lambda: self.capture.stop("estop_active", home=False)),
                           ("following", lambda: self.follow.stop("estop")), ("greeting", self.cute.stop),
                           ("search", self.finder.stop), ("delivery", self.delivery.stop),
                           ("guide", lambda: self.guide.stop("estop")),
                           # last: it may wait for a drive of the sentry's being sent
                           ("sentry", lambda: self.sentry.pause("estop", halt=False))):
            try:
                stop()
            except Exception as e:  # noqa: BLE001  the latch holds, and the rest is stopped too
                _log(f"emergency stop: the {what} did not stop cleanly: {type(e).__name__}: {e}")

    def _start_delivery(self, me: str, req: P.DeliveryRequest) -> P.ResultMsg:
        kind = "delivery_start"
        if (why := self.busy_with()) is not None:
            return self._fail(kind, note=why)
        if self.map is None:
            return self._fail(kind, note="no_map")
        self.shelves = {s.id: s for s in self.robot.shelves()}
        shelf, to = self.shelves.get(req.shelf), self._place(req.to)
        if shelf is None:
            return self._fail(kind, detail=f"unknown shelf {req.shelf}")
        if to is None:
            return self._fail(kind, note="place_missing")
        self.shelf_mover.cancel()
        self.route.cancel()
        self.teleop.hand_over(me)
        result = self.delivery.start(req, shelf.name, to.name)
        if result.detail in DELIVERY_NOTES:
            return self._fail(kind, note=result.detail)
        return self._result(kind, result)

    def _start_guide(self, me: str, msg: P.GuideStartMsg) -> P.ResultMsg:
        kind, t = "guide_start", self.teleop
        if (why := self.busy_with()) is not None:
            return self._fail(kind, note=why)
        _, status = self.robot.get("status")
        if status and status["shelf"]:
            return self._fail(kind, note="carrying_shelf")
        if status and status["errors"]:
            return self._fail(kind, note="robot_error")
        if msg.place:
            place = self._place(msg.place)
            if place is None:
                return self._fail(kind, note="place_missing")
            goal, finish, name = (place.x, place.y), Finish(kind="place", place=place.id), place.name
        elif msg.x is not None and msg.y is not None:
            goal, finish, name = (msg.x, msg.y), Finish(kind="point", yaw=None), msg.name
        else:
            return self._fail(kind, detail="a place or a point")
        if self.map is not None:  # the way there, before anyone is asked to follow
            if self._goal_in_zone(*goal):
                return self._fail(kind, note="goal_in_zone")
            if self.plan(goal[0], goal[1], reach=finish.kind != "point") is None:
                return self._fail(kind, note="no_route")
        self.shelf_mover.cancel()
        self.route.cancel()
        t.hand_over(me)
        result = self.guide.start(goal, finish, name, msg.lang, depart=lambda: t.depart(me), change=msg.change)
        if result.detail in GUIDE_NOTES:
            return self._fail(kind, note=result.detail)
        return self._result(kind, result)

    def _assistant_go(self, me: str) -> bool:
        """Start for page `me`, who said yes instead of pressing it: as its button does, taking the controls if free."""
        if not (self.assistant.live is not None and self.assistant.live.hands_off) and not self.teleop.take(me):
            return False
        res = self.handle(me, P.AssistantStartMsg(t="assistant_start"))
        return res is None or res.ok

    def _start_assistant(self, me: str) -> P.ResultMsg:
        if why := self.assistant.start(me, self.names.get(me, "")):
            return self._fail("assistant_start", note=why)
        return P.ResultMsg(what="assistant_start", ok=True)

    def _robot_command(self, me: str, msg) -> P.ResultMsg | None:
        r, t, kind = self.robot, self.teleop, msg.t
        if kind == "cancel":
            self.assistant.stop("cancelled")  # Stop (or Space) ends a plan made of a sentence, whatever else it does
        if self.cute.playing and (kind in MOTION or kind == "cancel"):
            self.cute.stop()  # a greeting gives way to anything else asked of the robot
            if kind == "cancel":
                return None
        if self.guard.live is not None and (kind in MOTION or kind in GUARD_HOLDS):
            return self._fail(kind, note="guard_running")  # the guard has the robot (docs/guard.md)
        if kind == "guard_start":
            if (why := self.busy_with()) is not None:
                return self._fail(kind, note=why)
            if t.estop is not None:
                return self._fail(kind, note="estop_active")
            result = self.guard.begin(msg)
            if not result.ok:
                return self._fail(kind, note=result.detail)
            self.sentry.pause("guard")  # it stands down, and goes on a minute after the guard ends
            return P.ResultMsg(what=kind, ok=True)
        if kind == "sentry_start":
            result = self.sentry.begin()
            return P.ResultMsg(what=kind, ok=True) if result.ok else self._fail(kind, note=result.detail)
        if kind == "sentry_once":
            result = self.sentry.plan_once(msg.once)
            return P.ResultMsg(what=kind, ok=True) if result.ok else self._fail(kind, note=result.detail)
        if kind in MOTION or kind == "cancel":
            self.sentry.pause("someone")  # whoever commands the robot has it; the sentry waits till it is left alone
        if t.estop is not None and kind in MOTION:
            return self._fail(kind, note="estop_active")
        if kind == "volume":
            r.set_volume(msg.v)
            return None
        if kind == "lights":
            if msg.which == "back":
                self.reversing_light.taken()  # the driver's choice from now on
            self._set_light(msg.which, msg.intensity)
            return None
        if self.capture.live is not None or self.reshoot.live is not None:
            if kind in ("cancel", "capture_stop"):  # Stop (or Space) stops it where it is; the page's end goes home
                self.reshoot.stop(home=kind == "capture_stop")
                self.capture.stop("capture_stopped", home=kind == "capture_stop")
                return None
            if kind in MOTION:
                return self._fail(kind, note="capture_running")
        if self.follow.live is not None:
            if kind == "cancel":  # Stop (or Space) ends it where it is
                self.follow.stop("stopped")
                return None
            if kind in MOTION:
                return self._fail(kind, note="follow_me_running")
        for live, stop, code in ((self.finder.live, self.finder.stop, "find_running"),
                                 (self.delivery.live, self.delivery.stop, "delivery_running"),
                                 (self.guide.live, lambda: self.guide.stop("stopped"), "guide_running")):
            if live is not None:
                if kind == "cancel":  # Stop (or Space) ends it where it is
                    stop()
                    return None
                if kind in MOTION:
                    return self._fail(kind, note=code)
        if kind == "delivery_start":
            return self._start_delivery(me, msg.request)
        if kind == "guide_start":
            return self._start_guide(me, msg)
        if kind == "find_start":
            if (why := self.busy_with()) is not None:
                return self._fail(kind, note=why)
            self.shelf_mover.cancel()
            self.route.cancel()
            t.hand_over(me)
            result = self.finder.start(msg.request)
            if result.detail in ("find_running", "no_agent", "find_nowhere", "unknown_plan", "unknown_route", "other_map",
                                 "no_map"):
                return self._fail(kind, note=result.detail)
            return self._result(kind, result)
        if kind == "capture_stop":
            return None
        if kind == "cute_try":
            if self.busy_with() is not None:
                return self._fail(kind, note="someone_driving")
            return P.ResultMsg(what=kind, ok=True) if self.cute.try_now() else self._fail(kind, note="someone_driving")
        if kind == "follow_start":
            _, status = r.get("status")
            why = ("patrol_running" if self.patrol.live is not None else "capture_running" if self.capture.live
                   is not None else "carrying_shelf" if status and status["shelf"] else "estop_active" if t.estop
                   is not None else "robot_error" if status and status["errors"] else None)
            if why is not None:
                return self._fail(kind, note=why)
            self.shelf_mover.cancel()
            self.route.cancel()
            t.hand_over(me)
            result = self.follow.start(msg.lang, depart=lambda: t.depart(me))
            if result.detail in FOLLOW_NOTES:
                return self._fail(kind, note=result.detail)
            return self._result(kind, result)
        if kind == "capture_auto_start":
            if (why := self.busy_with()) is not None:
                return self._fail(kind, note=why)
            self.shelf_mover.cancel()
            self.route.cancel()
            t.hand_over(me)
            result = self.reshoot.start(msg.plan, msg.auto)
            if result.detail in CAPTURE_NOTES:
                return self._fail(kind, note=result.detail)
            return self._result(kind, result)
        if kind == "capture_start":
            if self.patrol.live is not None:
                return self._fail(kind, note="patrol_running")
            self.shelf_mover.cancel()
            self.route.cancel()
            t.hand_over(me)
            result = self.start_capture(msg.settings, msg.points, msg.parent, msg.plan)
            if result.detail in CAPTURE_NOTES:
                return self._fail(kind, note=result.detail)
            return self._result(kind, result)
        if self.patrol.live is not None:
            if kind == "cancel":  # Stop (or Space) during a patrol pauses it
                self.patrol.pause("patrol_driver")
                return None
            if kind in MOTION and kind not in PATROL_CONTROL:
                return self._fail(kind, note="patrol_running")
        if kind in PATROL_CONTROL:
            if kind == "patrol_pause":
                self.patrol.pause("patrol_driver")
            elif kind == "patrol_resume":
                t.hand_over(me)
                self.patrol.resume()
            elif kind == "patrol_skip":
                self.patrol.skip()
            else:
                self.patrol.end()
            return None
        if kind == "assistant_start":
            return self._start_assistant(me)
        if kind == "patrol_start":
            self.shelf_mover.cancel()
            self.route.cancel()
            t.hand_over(me)
            result = self.start_patrol(msg.route)
            if result.detail in ("patrol_running", "carrying_shelf", "capture_running"):
                return self._fail(kind, note=result.detail)
            return self._result(kind, result)
        if kind in ("depart", "home", "cancel", "goto", "goto_pose", "move_shelf", "return_shelf"):
            self.shelf_mover.cancel()
            self.route.cancel()
        if kind in ("home", "goto", "goto_pose", "move_shelf", "return_shelf"):
            t.hand_over(me)
        if kind in ("move_shelf", "return_shelf"):
            result = self.move_shelf(msg.shelf, msg.location if kind == "move_shelf" else None)
            if result.detail in ("goal_in_zone", "no_route", "place_missing", "shelf_other", "shelf_place"):
                return self._fail(kind, note=result.detail)
            return self._result(kind, result)
        if kind in ("home", "goto", "goto_pose"):
            if kind == "home":
                result = self.go_home()
            elif kind == "goto_pose":
                result = self.go(msg.x, msg.y, Finish(kind="point", yaw=msg.yaw), msg.name, via=msg.via)
            else:
                place = self._place(msg.id)
                if place is None:
                    return self._fail("goto", detail=f"unknown place {msg.id}")
                result = self.go(place.x, place.y, Finish(kind="place", place=place.id), place.name)
            if result.detail in ("goal_in_zone", "no_route"):
                return self._fail(kind, note=result.detail)
            return self._result(kind, result)
        if kind == "depart":
            result = t.depart(me)
        elif kind == "cancel":
            _, status = r.get("status")
            result = r.cancel()
            if not result.ok and not (status and status["command"]):  # there was nothing to stop
                return P.ResultMsg(what=kind, ok=True)
        elif kind == "speak":
            result = r.speak(msg.text)
        else:
            return None
        return self._result(kind, result)


def _what(kind: str) -> str:
    return "retrace" if kind == "cancel_retrace" else kind


class _BodyTooBig(Exception):
    pass


async def _refuse_big(send) -> None:
    body = b'{"detail":"too large"}'
    await send({"type": "http.response.start", "status": 413,
                "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]})
    await send({"type": "http.response.body", "body": body})


class LimitBody:
    """Refuse a request body past a cap before the app reads it into memory, so a huge or endless body (even without
    signing in: /api/login) cannot exhaust the machine that drives the robot. Checks the stated length first, then
    counts what arrives, for a body sent in pieces with none stated."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        cap = BIG_BODY_MAX if BIG_BODY.search(scope.get("path", "")) else BODY_MAX
        stated = dict(scope["headers"]).get(b"content-length")
        if stated is not None and stated.isdigit() and int(stated) > cap:
            return await _refuse_big(send)
        total = 0
        started = False

        async def counted():
            nonlocal total
            msg = await receive()
            if msg["type"] == "http.request":
                total += len(msg.get("body", b""))
                if total > cap:
                    raise _BodyTooBig
            return msg

        async def watched(msg):
            nonlocal started
            started = True
            await send(msg)

        try:
            await self.app(scope, counted, watched)
        except _BodyTooBig:
            if not started:
                await _refuse_big(send)


class FromProxy(ProxyHeadersMiddleware):
    """Takes the address a proxy on this machine says it asks for, and keeps who really connected (`address`).
    Every app that is served needs it, added last so that it runs first: behind such a proxy everybody comes from
    this machine, which needs no sign-in."""

    def __init__(self, app):
        super().__init__(app, trusted_hosts=list(TRUSTED_PROXIES))

    async def __call__(self, scope, receive, send):
        if scope["type"] != "lifespan":  # under several robots this runs twice: the first one sees the connection
            scope.setdefault("cockpit_peer", scope["client"][0] if scope.get("client") else None)
        return await super().__call__(scope, receive, send)


def address(conn: HTTPConnection) -> str | None:
    """Where a request came from; by a Cloudflare tunnel, from outside, even though cloudflared asks from here. The
    tunnel's headers count only from this machine, and not when another proxy here says it was somebody else."""
    client = conn.client.host if conn.client else None
    if conn.scope.get("cockpit_peer") in TRUSTED_PROXIES and (far := tunnel.through_tunnel(conn.headers)) is not None:
        return far if client in (far, *TRUSTED_PROXIES) else "outside"
    return client


async def body_of(request: Request, most: int) -> bytes | None:
    """What was sent, or None when it is more than `most` bytes: no more than that is taken into memory."""
    got = bytearray()
    async for part in request.stream():
        got += part
        if len(got) > most:
            return None
    return bytes(got)


def asked_names(conn: HTTPConnection) -> tuple[str | None, ...]:
    """The names the cockpit was asked by: the Host header, and what a proxy says it was asked by. The page of a
    website that got here by DNS rebinding can write the second but not the first, so both count."""
    far = conn.headers.get("x-forwarded-host")
    return (conn.headers.get("host"), *([n.strip() for n in far.split(",")] if far else []))


def asking(auth: Auth, conn: HTTPConnection) -> Who | None:
    """Who sent this request, or None when they have to sign in first."""
    return auth.who(address(conn), conn.cookies.get(COOKIE), asked_names(conn))


def from_other_site(conn: HTTPConnection) -> bool:
    """A page of another site had the browser send this. Browsers say so (Origin) with everything that may change
    something and with a WebSocket; programs send none. Through a proxy (tailscale serve, say) the page's own host may
    come as X-Forwarded-Host, which a page of another site cannot have sent."""
    origin = conn.headers.get("origin")
    return origin is not None and urlparse(origin).netloc not in asked_names(conn)


def user(w: Who) -> P.User:
    return P.User(name=w.name, role=w.role, signed_in=w.signed_in)


def route_path(conn: HTTPConnection) -> str:
    """The path inside this app: under several robots (fleet.py) each one's app is mounted at /r/<id>."""
    path, root = conn.scope["path"], conn.scope.get("root_path", "")
    return path[len(root):] or "/" if root and path.startswith(root) else path


def page_and_sign_in(app: FastAPI, auth: Auth, web: Path, fleet_page: bool = False,
                     log: audit.AuditLog | None = None) -> None:
    """What every app of the cockpit has: the page, the role each request needs, and signing in (one robot's app,
    and with several the fleet's, which share one sign-in). With `log`, sign-ins and changes are kept (audit.py)."""

    def who(conn: HTTPConnection) -> Who | None:
        return asking(auth, conn)

    def kept(conn: HTTPConnection, w: Who | None, action: str, what: str = "", ok: bool = True, name: str | None = None):
        if log is not None:
            log.record(w.name if w else (name or ""), w.role if w else "", address(conn),
                       audit.device(conn.headers.get("user-agent", "")), action, what, ok=ok)

    @app.middleware("http")
    async def check_access(request: Request, call_next):
        path = route_path(request)
        if "\0" in path:  # no file or record has such a name, and looking for one fails
            return JSONResponse({"detail": "not found"}, status_code=404)
        if request.method not in ("GET", "HEAD", "OPTIONS") and from_other_site(request):
            return JSONResponse({"detail": "other_site"}, status_code=403)
        role = access.needed(request.method, path)
        asks = who(request) if role is not None or path == "/api/logout" else None
        if role is not None:
            if asks is None:
                return JSONResponse({"detail": "login required"}, status_code=401)
            if not asks.may(role):
                kept(request, asks, "request", f"{request.method} {path}", ok=False)
                return JSONResponse({"detail": "not_allowed"}, status_code=403)
        resp = await call_next(request)
        if log is not None and request.method not in ("GET", "HEAD", "OPTIONS") and path.startswith("/api/") \
                and not audit.QUIET_PATHS.fullmatch(path):
            if path == "/api/logout":
                kept(request, asks, "logout")
            elif path not in access.PUBLIC:
                kept(request, asks, "request", f"{request.method} {path}", ok=resp.status_code < 400)
        return resp

    @app.get("/")
    async def index():
        if not (web / "index.html").exists():
            return PlainTextResponse("The web app is not built yet: cd web && npm ci && npm run build", status_code=503)
        return FileResponse(web / "index.html", headers={"Cache-Control": "no-cache"})  # a new build shows on reload

    @app.get("/assets/{name}")
    async def assets(name: str):
        base = (web / "assets").resolve()
        path = (base / name).resolve()
        if path.parent != base or not path.is_file():
            return PlainTextResponse("not found", status_code=404)
        return FileResponse(path, headers={"Cache-Control": "public, max-age=31536000, immutable"})

    @app.get("/api/session")
    async def session(request: Request) -> P.SessionInfo:
        w = who(request)
        strange = [host_name(n) for n in asked_names(request) if not private_name(n, auth.names)]
        return P.SessionInfo(user=user(w) if w else None, accounts=bool(auth.accounts.all), token=auth.token is not None,
                             fleet_page=fleet_page,
                             name=strange[0] if w is None and strange and address(request) in auth.networks else None)

    def signed_in(cookie: str, request: Request) -> JSONResponse:
        resp = JSONResponse({"ok": True})
        resp.set_cookie(COOKIE, cookie, max_age=COOKIE_MAX_AGE, httponly=True, samesite="strict",
                        secure=request.url.scheme == "https")  # path /: every robot's page shares it
        return resp

    @app.post("/api/login")
    async def login(body: P.LoginRequest, request: Request):
        host = address(request)
        if auth.must_wait(host):
            return JSONResponse({"detail": "too_many"}, status_code=429)
        cookie = await asyncio.to_thread(auth.login, body.name.strip(), body.password)
        if cookie is None:
            auth.got_wrong(host)
            kept(request, None, "login_failed", "password", ok=False, name=body.name.strip()[:40])
            await asyncio.sleep(1.0)  # slow down guessing
            return JSONResponse({"detail": "wrong"}, status_code=401)
        kept(request, auth.who(host, cookie), "login", "password")
        return signed_in(cookie, request)

    @app.post("/api/login/phone")
    async def login_phone(body: P.PhoneScan, request: Request):
        host = address(request)
        if auth.must_wait(host):
            return JSONResponse({"detail": "too_many"}, status_code=429)
        cookie = await asyncio.to_thread(auth.scan, body.code)
        if cookie is None:
            auth.got_wrong(host)
            kept(request, None, "login_failed", "phone", ok=False)
            return JSONResponse({"detail": "wrong"}, status_code=401)
        kept(request, auth.who(host, cookie), "login", "phone")
        return signed_in(cookie, request)


def audit_span(first: str | None, last: str | None) -> tuple[float, float] | None:
    """The days asked for as times, `to` included; the last 7 days by default. None when a date is not one."""
    try:
        b = date.fromisoformat(last) if last else date.today()
        a = date.fromisoformat(first) if first else b - timedelta(days=6)
    except ValueError:
        return None
    if a > b:
        return None
    return (datetime.combine(a, datetime.min.time()).timestamp(),
            datetime.combine(b + timedelta(days=1), datetime.min.time()).timestamp())


def create_app(cockpit: Cockpit) -> FastAPI:
    app = FastAPI(title="AMR Cockpit", docs_url=None, redoc_url=None, openapi_url=None)
    ck, robot, auth = cockpit, cockpit.robot, cockpit.auth
    web: Path = ck.cfg.web_dir

    def who(conn: HTTPConnection) -> Who | None:
        return asking(auth, conn)

    def name_of(conn: HTTPConnection) -> str:
        w = who(conn)
        return w.name if w is not None else ""

    page_and_sign_in(app, auth, web, log=ck.audit)

    @app.get("/api/audit")
    async def audit_list(request: Request, who_: str | None = Query(None, alias="who"), action: str | None = None,
                         first: str | None = Query(None, alias="from"), last: str | None = Query(None, alias="to")):
        """Newest first, at most 5000 (docs/audit.md); admins only. `from` and `to` are days, both included."""
        span = audit_span(first, last)
        if span is None:
            return JSONResponse({"detail": "bad dates"}, status_code=400)
        return await asyncio.to_thread(ck.audit.entries, span[0], span[1], who_, action)

    @app.get("/api/audit/csv")
    async def audit_csv(who_: str | None = Query(None, alias="who"), action: str | None = None,
                        first: str | None = Query(None, alias="from"), last: str | None = Query(None, alias="to")):
        span = audit_span(first, last)
        if span is None:
            return JSONResponse({"detail": "bad dates"}, status_code=400)
        rows = await asyncio.to_thread(ck.audit.entries, span[0], span[1], who_, action, 1_000_000)
        name = f"audit-{first or 'week'}-{last or 'today'}.csv"
        return Response(audit.to_csv(rows), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="{name}"'})

    @app.get("/api/incidents")
    async def incidents_list() -> list[P.Incident]:
        """Newest first (docs/incidents.md)."""
        return await asyncio.to_thread(ck.incidents.store.all)

    @app.get("/api/incidents/{iid}")
    async def incident_one(iid: str):
        inc = await asyncio.to_thread(ck.incidents.store.get, iid)
        return inc if inc is not None else JSONResponse({"detail": "unknown incident"}, status_code=404)

    @app.post("/api/incidents/{iid}/take")
    async def incident_take(iid: str, request: Request):
        """Somebody is on it: anyone signed in, viewers too."""
        inc = await asyncio.to_thread(ck.take_incident, iid, name_of(request))
        return inc if inc is not None else JSONResponse({"detail": "unknown or closed"}, status_code=404)

    @app.post("/api/incidents/{iid}/close")
    async def incident_close(iid: str, body: P.IncidentClose, request: Request):
        """What it was. Anyone signed in; sending the sentry on or home with it takes an operator."""
        w = who(request)
        out = await asyncio.to_thread(ck.close_incident, iid, w.name if w else "", body,
                                      w is not None and w.may("operator"))
        if isinstance(out, str):
            return JSONResponse({"detail": out}, status_code={"unknown": 404, "not_allowed": 403}.get(out, 409))
        return out

    @app.post("/api/phone")
    async def phone_links(request: Request) -> P.PhoneLinks:
        """A link and its QR code that sign a phone in as whoever asks (Settings › Open on a phone)."""
        w = who(request)
        assert w is not None  # the middleware let them in
        code = auth.phone_code(w)
        local_only = ck.cfg.host in ("127.0.0.1", "localhost", "::1")
        bases = [] if local_only else [f"http://{h}:{ck.cfg.port}" for h in await asyncio.to_thread(connect.phone_addresses)]
        if (request.url.hostname or "") not in ("127.0.0.1", "localhost", "::1", "") and not tunnel.through_tunnel(request.headers):
            bases.insert(0, f"{request.url.scheme}://{request.url.netloc}")  # how this page came works from elsewhere too
        t = ck.tunnel
        outside = t.url if t is not None else None
        links = []
        for base, far in [*((b, False) for b in dict.fromkeys(bases)), *([(outside, True)] if outside else [])]:
            url = f"{base}/?phone={code}"
            links.append(P.PhoneLink(url=url, qr=segno.make(url, error="m").svg_data_uri(scale=6, border=2), outside=far))
        state = "off" if t is None else "up" if t.url else (t.problem or "starting")
        return P.PhoneLinks(links=links, valid_s=int(QR_S), local_only=local_only and not outside, tunnel=state)

    @app.get("/api/assistant/photos/{task}/{name}")
    async def assistant_photo(task: str, name: str):
        """A photo the assistant looked at (people masked), as the drawer shows it."""
        if not TASK_ID.fullmatch(task) or not actions_mod.PHOTO_NAME.fullmatch(name):
            return JSONResponse({"detail": "bad name"}, status_code=400)
        f = ck.assistant.photos / task / name
        return FileResponse(f, media_type="image/jpeg") if f.exists() else JSONResponse({"detail": "gone"}, status_code=404)

    @app.get("/api/assistant/models")
    async def assistant_models() -> P.AssistantModels:
        """Settings › Models (admins): the three jobs; keys are never sent back."""
        return ck.models.settings()

    @app.put("/api/assistant/models")
    async def assistant_models_save(body: P.AssistantModels) -> P.AssistantModels:
        saved = await asyncio.to_thread(ck.models.save, body)
        ck.assistant.limits = saved.limits  # from the next task on
        return saved

    @app.get("/api/places/notes")
    async def place_notes() -> P.PlaceNotes:
        """Settings › Places: a line on each saved place, which the assistant's models are given."""
        notes = ck.place_notes.all()
        changed = ck.own_places.changes(ck.map_id)
        note = lambda p: P.PlaceNote(id=p.id, name=p.name, note=notes.get(p.id, ""), fixed=ck.fixed_place(p.id))  # noqa: E731
        return P.PlaceNotes(places=[note(p) for p in ck.places if p.id != DOCK],
                            removed=[note(replace(p, name=changed[p.id].get("name", p.name))) for p in ck.robot_places
                                     if changed.get(p.id, {}).get("gone")])

    @app.put("/api/places/notes")
    async def place_notes_save(body: P.PlaceNotes) -> P.PlaceNotes:
        known = {p.id for p in ck.places}
        await asyncio.to_thread(ck.place_notes.save, {n.id: n.note for n in body.places if n.id in known})
        return await place_notes()

    @app.post("/api/places/own")
    async def own_place_add(body: P.OwnPlaceNew):
        """A place of the cockpit's own (own_places.py): a point on the map, or where the robot stands."""
        _, pose = ck.robot.get("pose")
        x, y, theta = (body.x, body.y, body.theta) if body.x is not None and body.y is not None else pose or (None, None, None)
        if why := await asyncio.to_thread(ck.keep_place, body.name, x, y, theta):
            return JSONResponse({"detail": why}, status_code=409)
        return await place_notes()

    @app.put("/api/places/own/{pid}")
    async def place_edit(pid: str, body: P.PlaceEdit):
        """Another name or spot for a saved place; one of the robot's stays as it is on the robot (own_places.py)."""
        if ck.map_id is None or all(p.id != pid for p in ck.places):
            return JSONResponse({"detail": "gone"}, status_code=404)
        what = {}
        if body.name is not None:
            what["name"] = body.name.strip()
        if body.x is not None and body.y is not None:
            what |= {"x": body.x, "y": body.y, "theta": body.theta or 0.0}
        why = ("fixed" if pid == DOCK or ("x" in what and ck.fixed_place(pid)) else "name_taken" if "name" in what and (
            not what["name"] or name_taken(what["name"], pid)) else
            "in_wall" if "x" in what and not ck.clear_at(body.x, body.y) else None)
        if why:
            return JSONResponse({"detail": why}, status_code=409)
        robots = next((p for p in ck.robot_places if p.id == pid), None)
        if robots is not None:  # back as the robot has it: nothing to keep here, and shelves can go there again
            if what.get("name") == robots.name:
                what["name"] = False
            if "x" in what and math.dist((what["x"], what["y"], what["theta"]), (robots.x, robots.y, robots.theta)) < 0.01:
                what |= {"x": False, "y": False, "theta": False}
        await asyncio.to_thread(lambda: ck.own_places.change(ck.map_id, pid, **what))
        return await own_places_changed()

    @app.delete("/api/places/own/{pid}")
    async def own_place_remove(pid: str):
        if ck.map_id is None or all(p.id != pid for p in ck.places):
            return JSONResponse({"detail": "gone"}, status_code=404)
        if ck.fixed_place(pid):
            return JSONResponse({"detail": "fixed"}, status_code=409)
        if is_own(pid):
            await asyncio.to_thread(ck.own_places.remove, ck.map_id, pid)
        else:
            await asyncio.to_thread(lambda: ck.own_places.change(ck.map_id, pid, gone=True))
        return await own_places_changed()

    @app.post("/api/places/own/{pid}/restore")
    async def place_restore(pid: str):
        """One of the robot's places, taken off the list here, put back."""
        c = ck.own_places.changes(ck.map_id).get(pid, {})
        p = next((p for p in ck.robot_places if p.id == pid), None)
        if p is None or not c.get("gone"):
            return JSONResponse({"detail": "gone"}, status_code=404)
        if name_taken(c.get("name", p.name), pid):
            return JSONResponse({"detail": "name_taken"}, status_code=409)
        await asyncio.to_thread(lambda: ck.own_places.change(ck.map_id, pid, gone=False))
        return await own_places_changed()

    name_taken = ck.name_taken

    async def own_places_changed() -> P.PlaceNotes:
        ck.places = await asyncio.to_thread(ck.read_places, ck.map_id)
        ck.places_rev += 1  # the pages read them again
        return await place_notes()

    @app.get("/api/assistant/commands")
    async def assistant_commands() -> P.SlashCommands:
        """What can be typed after a "/" in the assistant's drawer, for this robot now (commands.py)."""
        return P.SlashCommands(commands=await asyncio.to_thread(commands.listing, ck))

    # ---------- the assistant's conversations, and what it remembers (chats.py) ----------
    gone = lambda: JSONResponse({"detail": "gone"}, status_code=404)  # noqa: E731

    @app.get("/api/assistant/chats")
    async def assistant_chats(q: str = "") -> P.AssistantChats:
        return P.AssistantChats(chats=await asyncio.to_thread(ck.assistant.chats.listing, q[:100], ck.assistant.live))

    @app.post("/api/assistant/chats/photo")
    async def assistant_photo_sent(request: Request):
        """A photo to send with a sentence, kept as those the robot takes are; it goes to the look model only."""
        raw = await body_of(request, UPLOAD_MAX)
        if not raw:
            return JSONResponse({"detail": "no photo, or too large"}, status_code=413)
        try:
            jpg = await asyncio.to_thread(photos.made_small, raw)
        except Exception:  # noqa: BLE001  whatever it was, no picture that can be read
            return JSONResponse({"detail": "not a photo"}, status_code=422)
        task = time.strftime("%Y%m%d-%H%M%S")
        name = await asyncio.to_thread(ck.assistant.do._save, task, jpg)
        return P.AssistantUploaded(photo=f"{task}/{name}")

    @app.get("/api/assistant/chats/{cid}")
    async def assistant_chat(cid: str):
        return ck.assistant.chats.get(cid) or gone()

    @app.put("/api/assistant/chats/{cid}")
    async def assistant_chat_edit(cid: str, body: P.AssistantChatEdit):
        what = body.model_dump(exclude_none=True)
        if ck.assistant.chats.get(cid) is None:
            return gone()
        await asyncio.to_thread(lambda: ck.assistant.chats.update(cid, **what))
        return {"ok": True}

    @app.delete("/api/assistant/chats/{cid}")
    async def assistant_chat_delete(cid: str):
        live = ck.assistant.live
        if ck.assistant.chats.get(cid) is None:
            return gone()
        if live is not None and live.chat == cid and live.state in ("running", "planning"):
            return JSONResponse({"detail": "running"}, status_code=409)
        if live is not None and live.chat == cid:
            await asyncio.to_thread(ck.assistant.stop)
        await asyncio.to_thread(lambda: ck.assistant.chats.update(cid, deleted=time.time()))
        return {"ok": True}

    @app.post("/api/assistant/chats/{cid}/restore")
    async def assistant_chat_restore(cid: str):
        return {"ok": True} if await asyncio.to_thread(lambda: ck.assistant.chats.update(cid, deleted=0.0)) else gone()

    @app.get("/api/assistant/chats/{cid}/export")
    async def assistant_chat_export(cid: str):
        """The conversation as Markdown with its photos, in a zip."""
        got = await asyncio.to_thread(ck.assistant.chats.export, cid, ck.assistant.photos)
        return gone() if got is None else Response(got, media_type="application/zip", headers={
            "Content-Disposition": f'attachment; filename="conversation-{cid}.zip"'})

    @app.post("/api/assistant/chats/{cid}/remember/{line}")
    async def assistant_remember(cid: str, line: int, body: P.AssistantOffer, request: Request):
        """The answer to "shall I remember that?"."""
        why = await asyncio.to_thread(ck.assistant.offered_memory, cid, line, body.keep, name_of(request))
        return JSONResponse({"detail": why}, status_code=409) if why else {"ok": True}

    @app.get("/api/assistant/memory")
    async def assistant_memory() -> P.AssistantMemories:
        """Settings > Remembered: what the assistant was asked to remember, and what it found out by itself."""
        return P.AssistantMemories(items=ck.assistant.memory.all(), ways=await asyncio.to_thread(ck.ways_often))

    @app.delete("/api/assistant/ways/{place}")
    async def assistant_way_forget(place: str):
        await asyncio.to_thread(ck.ways.forget, ck.map_id, place, time.time())
        return {"ok": True}

    @app.put("/api/assistant/ways/{place}")
    async def assistant_way_put_back(place: str):
        """Takes the deletion back."""
        await asyncio.to_thread(ck.ways.forget, ck.map_id, place, None)
        return {"ok": True}

    @app.post("/api/assistant/memory")
    async def assistant_memory_add(body: P.AssistantMemoryEdit, request: Request):
        got = await asyncio.to_thread(ck.assistant.memory.put, body.text, name_of(request))
        return got or JSONResponse({"detail": "full"}, status_code=409)

    @app.put("/api/assistant/memory/{iid}")
    async def assistant_memory_change(iid: str, body: P.AssistantMemoryEdit, request: Request):
        return await asyncio.to_thread(ck.assistant.memory.put, body.text, name_of(request), iid) or gone()

    @app.delete("/api/assistant/memory/{iid}")
    async def assistant_memory_delete(iid: str):
        return {"ok": True} if await asyncio.to_thread(ck.assistant.memory.remove, iid) else gone()

    @app.get("/api/assistant/shortcuts")
    async def assistant_shortcuts() -> P.AssistantShortcuts:
        """Settings > Shortcuts: slash commands people made."""
        return P.AssistantShortcuts(items=ck.assistant.shortcuts.all())

    async def keep_shortcut(body: P.AssistantShortcutEdit, request: Request, iid: str = ""):
        got = await asyncio.to_thread(lambda: ck.assistant.shortcuts.put(body.name, body.text, name_of(request), commands.taken(ck), iid))
        return JSONResponse({"detail": got}, status_code=409) if isinstance(got, str) else got

    @app.post("/api/assistant/shortcuts")
    async def assistant_shortcut_add(body: P.AssistantShortcutEdit, request: Request):
        return await keep_shortcut(body, request)

    @app.put("/api/assistant/shortcuts/{iid}")
    async def assistant_shortcut_change(iid: str, body: P.AssistantShortcutEdit, request: Request):
        return await keep_shortcut(body, request, iid)

    @app.delete("/api/assistant/shortcuts/{iid}")
    async def assistant_shortcut_delete(iid: str):
        return {"ok": True} if await asyncio.to_thread(ck.assistant.shortcuts.remove, iid) else gone()

    @app.get("/api/upcoming")
    async def what_is_next() -> P.Upcoming:
        """What the robot does next by itself: the home screen's list (upcoming.py)."""
        return P.Upcoming(items=await asyncio.to_thread(upcoming.upcoming, ck))

    @app.get("/api/orders")
    async def standing_orders() -> P.StandingOrders:
        """Settings › Standing orders (docs/assistant.md); they are made by telling the assistant."""
        return P.StandingOrders(orders=ck.orders.store.all())

    @app.put("/api/orders/{oid}")
    async def standing_order_switch(oid: str, body: P.StandingOrderSwitch):
        got = await asyncio.to_thread(lambda: ck.orders.store.change(oid, on=body.on))
        return got or JSONResponse({"detail": "gone"}, status_code=404)

    @app.delete("/api/orders/{oid}")
    async def standing_order_delete(oid: str):
        gone = await asyncio.to_thread(ck.orders.store.remove, oid)
        return {"ok": True} if gone else JSONResponse({"detail": "gone"}, status_code=404)

    @app.post("/api/assistant/hear")
    async def assistant_hear(request: Request, lang: str = "en"):
        """A spoken command as text, turned on this machine (hearing.py)."""
        if ck.ears is None:
            return JSONResponse({"detail": "voice needs faster-whisper: pip install 'amr-cockpit[voice]'"}, status_code=501)
        audio = await body_of(request, hearing.MAX_BYTES)
        if not audio:
            return JSONResponse({"detail": "no audio, or too long"}, status_code=413)
        try:
            text = await asyncio.to_thread(ck.ears.hear, audio, lang, " ".join(p.name for p in ck.places[:40]))
        except Exception as e:  # noqa: BLE001  audio it cannot read, or a model that would not load
            _log(f"assistant: could not hear: {type(e).__name__}: {e}")
            return JSONResponse({"detail": "could_not_hear"}, status_code=422)
        return P.AssistantHeard(text=text)

    @app.post("/api/assistant/overhear")
    async def assistant_overhear(request: Request, page: str, lang: str = "en"):
        """What a page that listens all the time heard (addressed.py); no audio: it has begun to."""
        came = time.monotonic()
        audio = await body_of(request, hearing.MAX_BYTES)
        if ck.ears is None or audio is None or page not in ck.open_pages or ck.names.get(page, "") != name_of(request):
            return JSONResponse({"detail": "cannot_listen"}, status_code=409)
        try:
            got = await asyncio.to_thread(ck.overhearing.hear, ck.ears, page, audio, lang, came)
        except Exception as e:  # noqa: BLE001  audio it cannot read, or a model that would not load
            _log(f"assistant: could not listen: {type(e).__name__}")
            return JSONResponse({"detail": "could_not_hear"}, status_code=422)
        if got.outcome == "stop":
            if not got.text:
                await asyncio.to_thread(commands.stop_said, ck, page, lang)
            elif not await asyncio.to_thread(commands.wait_said, ck, page, lang, got.text):
                return P.AssistantOverheard(outcome="nothing")
        return got

    @app.post("/api/logout")
    async def logout():
        resp = JSONResponse({"ok": True})
        resp.delete_cookie(COOKIE)
        return resp

    # ---------- accounts (Settings > Accounts; auth.py) ----------
    async def change_accounts(f, *args):
        try:
            await asyncio.to_thread(f, *args)
        except AccountError as e:
            return JSONResponse({"detail": str(e)}, status_code=422)
        return ck.accounts.doc()

    @app.get("/api/accounts")
    async def accounts() -> P.AccountsDoc:
        return ck.accounts.doc()

    @app.post("/api/accounts")
    async def add_account(body: P.AccountNew):
        return await change_accounts(ck.accounts.add, body.name, body.role, body.password)

    @app.put("/api/accounts")
    async def put_network_role(body: P.NetworkRole):
        return await change_accounts(ck.accounts.set_network_role, body.role)

    @app.put("/api/accounts/{name}")
    async def change_account(name: str, body: P.AccountChange):
        return await change_accounts(ck.accounts.change, name, body.role, body.password)

    @app.post("/api/accounts/phones/sign-out")
    async def sign_out_phones():
        return await change_accounts(ck.accounts.sign_out_phones)

    @app.delete("/api/accounts/{name}")
    async def remove_account(name: str):
        return await change_accounts(ck.accounts.remove, name)

    @app.post("/api/account/password")
    async def change_password(body: P.PasswordChange, request: Request):
        w = who(request)
        if w is None or not w.name:
            return JSONResponse({"detail": "no_account"}, status_code=422)
        if not await asyncio.to_thread(ck.accounts.check, w.name, body.old):
            await asyncio.sleep(1.0)
            return JSONResponse({"detail": "wrong"}, status_code=422)
        changed = await change_accounts(ck.accounts.change, w.name, None, body.new)
        if isinstance(changed, JSONResponse):
            return changed
        resp = JSONResponse({"ok": True})  # the old cookie ended with the old password: stay signed in here
        resp.set_cookie(COOKIE, auth.login(w.name, body.new), max_age=COOKIE_MAX_AGE, httponly=True, samesite="strict",
                        secure=request.url.scheme == "https")
        return resp

    # ---------- robot data ----------
    @app.get("/api/robot")
    async def robot_info() -> P.RobotInfo:
        return ck.robot_info()

    # ---------- connecting a robot (Settings > Robot; connect.py) ----------
    @app.get("/api/setup")
    async def setup_info() -> P.SetupInfo:
        return P.SetupInfo(configured=ck.cfg.source is not None, config_path=str(connect.config_path(ck.cfg.source)),
                           adapter=ck.cfg.adapter, kachaka_ready=connect.kachaka_ready(),
                           ros2_ready=connect.ros2_ready(), networks=connect.local_addresses(),
                           autostart=service.info(), fleet=ck.in_fleet)

    @app.post("/api/setup/kachaka/find")
    async def setup_find_kachaka() -> list[P.KachakaFound]:
        if not connect.kachaka_ready():
            return JSONResponse({"detail": "kachaka_missing"}, status_code=409)
        return [P.KachakaFound(**k) for k in await asyncio.to_thread(connect.find_kachakas)]

    @app.post("/api/setup/kachaka/try")
    async def setup_try_kachaka(body: P.KachakaTryRequest) -> P.KachakaTry:
        if not connect.kachaka_ready():
            return JSONResponse({"detail": "kachaka_missing"}, status_code=409)
        return P.KachakaTry(**await asyncio.to_thread(connect.try_kachaka, body.host.strip()))

    @app.get("/api/setup/ros2/topics")
    async def setup_ros2_topics() -> list[P.Ros2Topic]:
        if not connect.ros2_ready():
            return JSONResponse({"detail": "ros2_missing"}, status_code=409)
        return [P.Ros2Topic(**t) for t in await asyncio.to_thread(connect.ros2_topics)]

    @app.post("/api/setup/save")
    async def setup_save(body: P.RobotSetup) -> P.SetupSaved:
        if ck.in_fleet:  # a [robot] beside [[robots]] would not start again
            return JSONResponse({"detail": "one of several robots: change it under [[robots]] in the config file"},
                                status_code=409)
        try:
            options = connect.options_for(body)
        except ValueError as e:
            return JSONResponse({"detail": str(e)}, status_code=422)
        path = connect.config_path(ck.cfg.source)
        try:
            await asyncio.to_thread(connect.save_robot, path, body.adapter, options, body.name)
        except OSError as e:
            return JSONResponse({"detail": f"cannot write {path}: {e.strerror}"}, status_code=500)
        argv = connect.restart_argv(ck.cfg.argv, path)

        def start_again() -> None:  # after the answer has gone: stop the robot, then become the new server
            done = threading.Thread(target=ck.close, daemon=True)
            done.start()
            done.join(3.0)
            connect.restart(argv)
        asyncio.get_running_loop().call_later(0.5, lambda: threading.Thread(target=start_again, daemon=True).start())
        return P.SetupSaved(path=str(path), restarting=True)

    @app.get("/api/map")
    async def get_map(request: Request):
        m = ck.map
        if m is None:
            if "map" not in robot.features:
                return JSONResponse({"detail": "no map"}, status_code=404)
            await asyncio.to_thread(ck.refresh_map)
            m = ck.map
        if m is None:
            return JSONResponse({"detail": "no map"}, status_code=404)
        body = P.MapInfo(
            map_id=m.map_id, width=m.occupancy.shape[1], height=m.occupancy.shape[0], resolution=m.resolution,
            origin_x=m.origin_x, origin_y=m.origin_y, image=base64.b64encode(m.png).decode(),
            occupancy=base64.b64encode(np.ascontiguousarray(m.occupancy, dtype=np.uint8).tobytes()).decode(),
        ).model_dump_json().encode()
        if "gzip" in request.headers.get("accept-encoding", ""):
            return Response(gzip.compress(body, 5), media_type="application/json", headers={"Content-Encoding": "gzip"})
        return Response(body, media_type="application/json")

    @app.get("/api/locations")
    async def locations() -> list[P.Location]:
        places = await asyncio.to_thread(ck.read_places, ck.map_id)
        ck.places = places
        await asyncio.to_thread(ck.places_loaded, ck.map_id)
        return [P.Location(id=p.id, name=p.name, x=p.x, y=p.y, theta=p.theta) for p in places]

    @app.post("/api/route")
    async def route(body: P.RouteRequest):
        if ck.map is None:
            return JSONResponse({"detail": "no map"}, status_code=404)
        plan = await asyncio.to_thread(ck.plan, body.x, body.y, body.reach, body.start)
        if plan is None:
            return JSONResponse({"detail": "no route"}, status_code=404)
        return P.RoutePlan(points=[(round(x, 3), round(y, 3)) for x, y in plan.points], length=round(plan.length, 2))

    # ---------- patrols ----------
    @app.get("/api/patrol/routes")
    async def patrol_routes() -> list[P.PatrolRoute]:
        return [ck.route_view(r) for r in await asyncio.to_thread(ck.patrol_store.routes)]

    @app.put("/api/patrol/routes/{route_id}")
    async def put_patrol_route(route_id: str, body: P.PatrolRoute):
        if body.id != route_id:
            return JSONResponse({"detail": "id does not match"}, status_code=422)
        return await asyncio.to_thread(ck.save_patrol_route, body)

    @app.delete("/api/patrol/routes/{route_id}")
    async def delete_patrol_route(route_id: str):
        if ck.patrol.live is not None and ck.patrol.live.route == route_id:
            return JSONResponse({"detail": "the route is running"}, status_code=409)
        if not await asyncio.to_thread(ck.patrol_store.delete_route, route_id):
            return JSONResponse({"detail": "unknown route"}, status_code=404)
        return {"ok": True}

    @app.get("/api/patrol/runs")
    async def patrol_runs(limit: int = 100) -> list[P.PatrolRun]:
        return await asyncio.to_thread(ck.patrol_store.runs, max(1, min(limit, 500)))

    @app.get("/api/patrol/runs/{run_id}")
    async def patrol_run(run_id: str):
        run = await asyncio.to_thread(ck.patrol_store.run, run_id)
        return run if run is not None else JSONResponse({"detail": "unknown run"}, status_code=404)

    @app.get("/api/patrol/runs/{run_id}/track")
    async def patrol_track(run_id: str):
        track = await asyncio.to_thread(ck.patrol_store.track, run_id)
        return track if track is not None else P.PatrolTrack()

    @app.get("/api/capture")
    async def capture_info() -> P.CaptureInfo:
        routes = await asyncio.to_thread(ck.patrol_store.routes)
        here = [r for r in routes if r.map_id == ck.map_id] or routes
        runs = await asyncio.to_thread(ck.capture_store.runs)
        plans = await asyncio.to_thread(ck.capture_plans_now)
        return P.CaptureInfo(defaults=P.CaptureSettings(route=here[0].id if here else ""), runs=runs, plans=plans,
                             can_build=bool(ck.cfg.scene_build))

    @app.post("/api/capture/estimate")
    async def capture_estimate(body: P.CaptureEstimateRequest):
        est = await asyncio.to_thread(ck.capture_estimate, body.settings, body.points, body.plan)
        return est if isinstance(est, P.CaptureEstimate) else JSONResponse({"detail": est.code}, status_code=409)

    @app.post("/api/capture/layout")
    async def capture_layout(body: P.CaptureArea):
        out = await asyncio.to_thread(ck.capture_layout, body)
        return out if isinstance(out, P.CaptureLayout) else JSONResponse({"detail": out.code}, status_code=409)

    @app.post("/api/capture/zigzag")
    async def capture_zigzag(body: P.CaptureZigzag):
        out = await asyncio.to_thread(ck.capture_zigzag, body)
        return out if isinstance(out, P.CaptureLeg) else JSONResponse({"detail": out.code}, status_code=409)

    @app.put("/api/capture/plans/{plan_id}")
    async def put_capture_plan(plan_id: str, body: P.CapturePlan):
        if body.id != plan_id:
            return JSONResponse({"detail": "id does not match"}, status_code=422)
        out = await asyncio.to_thread(ck.save_capture_plan, body)
        return out if isinstance(out, P.CapturePlan) else JSONResponse({"detail": out.code}, status_code=409)

    @app.post("/api/capture/forecast")
    async def capture_forecast_(body: P.CapturePlan) -> P.CaptureForecast:
        """A plan as edited: how well it should photograph the place for a reconstruction (takes seconds)."""
        return await asyncio.to_thread(ck.capture_forecast, body)

    @app.post("/api/capture/checks")
    async def capture_checks_(body: P.CapturePlan) -> P.CaptureChecks:
        """Before a plan's run: what may spoil it (warnings only)."""
        return await asyncio.to_thread(lambda: ck.capture_checks(ck.prepare_plan(body)))

    @app.post("/api/capture/prepare")
    async def capture_prepare(body: P.CapturePlan) -> P.CapturePlan:
        """A plan as edited, not saved: its turns in tour order, each checked for room."""
        return await asyncio.to_thread(ck.prepare_plan, body)

    @app.post("/api/capture/clashes")
    async def capture_clashes(body: P.CapturePlan) -> list[P.CaptureClash]:
        return await asyncio.to_thread(ck.capture_clashes, body)

    @app.get("/api/capture/plans/{plan_id}")
    async def get_capture_plan(plan_id: str, version: int | None = None):
        try:
            plan = await asyncio.to_thread(ck.capture_plans.plan, plan_id, version)
        except ValueError:
            plan = None
        if plan is not None and ck.map is not None and plan.map_id == ck.map_id:  # as it is checked now
            plan = await asyncio.to_thread(ck.prepare_plan, plan)
        return plan if plan is not None else JSONResponse({"detail": "unknown plan"}, status_code=404)

    @app.delete("/api/capture/plans/{plan_id}")
    async def delete_capture_plan(plan_id: str):
        live = ck.capture.live
        if live is not None and (run := ck.capture_store.run(live.run)) is not None and run.plan == plan_id:
            return JSONResponse({"detail": "the plan is running"}, status_code=409)
        try:
            gone = await asyncio.to_thread(ck.capture_plans.delete, plan_id)
        except ValueError:
            gone = False
        return {"ok": True} if gone else JSONResponse({"detail": "unknown plan"}, status_code=404)

    def twin_state() -> P.TwinSyncState:
        tw = ck.twin
        state = tw.busy or ("on" if tw.running() else "off")
        return P.TwinSyncState(configured=tw.configured, state=state, failed=tw.failed)

    @app.get("/api/twin/sync")
    async def twin_sync(watch: bool = False) -> P.TwinSyncState:
        if watch:  # Patrol > Twin sync shows it: a twin a dry run started stays up while it does
            ck.twin.watched()
        return await asyncio.to_thread(twin_state)

    @app.get("/api/twin/frame")
    async def twin_frame():
        """From this map to the twin's, for whatever sends this robot's routes to the twin to drive."""
        f = await asyncio.to_thread(ck.twin.frame)
        if f is None:
            return JSONResponse({"detail": "the twin is not up, or built from a map this cockpit never had"},
                                status_code=409)
        return P.TwinFrame(x=round(f.x, 5), y=round(f.y, 5), theta=round(f.theta, 6))

    @app.post("/api/dry-run")
    async def dry_run_start(body: P.DryRunRequest):
        r = await asyncio.to_thread(ck.dry_run.start, body)
        return JSONResponse({"detail": r}, status_code=409) if isinstance(r, str) else r

    @app.delete("/api/dry-run")
    async def dry_run_end():
        ck.dry_run.cancel()
        return {"ok": True}

    @app.post("/api/twin/sync/{action}")
    async def twin_sync_action(action: str):
        if action not in ("up", "down"):
            return JSONResponse({"detail": "up or down"}, status_code=404)
        if not ck.twin.configured:
            return JSONResponse({"detail": "set twin_up and twin_down under [sim2real]"}, status_code=409)
        (ck.twin.up if action == "up" else ck.twin.down)()
        return await asyncio.to_thread(twin_state)

    @app.get("/api/twin/stream/{camera_id}")
    async def twin_stream(camera_id: str):
        """The twin cockpit's MJPEG stream of a camera, passed through (Patrol > Twin sync)."""
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", camera_id):
            return PlainTextResponse("unknown camera", status_code=404)
        try:
            up = await asyncio.to_thread(ck.twin.camera, camera_id)
        except OSError:
            return PlainTextResponse("the twin is not running", status_code=503)

        async def parts():
            try:
                while True:
                    chunk = await asyncio.to_thread(up.read1, 65536)
                    if not chunk:
                        break
                    yield chunk
            finally:
                up.close()
        return StreamingResponse(parts(), media_type=up.headers.get("Content-Type", "multipart/x-mixed-replace; boundary=frame"),
                                 headers={"Cache-Control": "no-store"})

    @app.get("/api/sim2real")
    async def sim2real_info() -> P.Sim2RealInfo:
        s = ck.sim2real
        return P.Sim2RealInfo(twin=str(s.twin_data) if s.twin is not None else None,
                              twin_runs=await asyncio.to_thread(s.twin_runs), reports=await asyncio.to_thread(s.reports))

    @app.post("/api/sim2real")
    async def sim2real_start(body: P.Sim2RealRequest):
        r = await asyncio.to_thread(ck.sim2real.start, body)
        if isinstance(r, str):
            return JSONResponse({"detail": r}, status_code=409)
        return r

    @app.get("/api/sim2real/reports/{report_id}")
    async def sim2real_report(report_id: str):
        r = await asyncio.to_thread(ck.sim2real.report, report_id)
        return r if r is not None else JSONResponse({"detail": "unknown report"}, status_code=404)

    @app.get("/api/sim2real/reports/{report_id}/map.png")
    async def sim2real_map(report_id: str):
        r = await asyncio.to_thread(ck.sim2real.report, report_id)
        png = await asyncio.to_thread(ck.sim2real.map_png, r, ck.map) if r is not None else None
        return Response(png, media_type="image/png") if png else JSONResponse({"detail": "no map"}, status_code=404)

    @app.get("/api/sim2real/twin/{run_id}/photos/{name}")
    async def sim2real_twin_photo(run_id: str, name: str):
        try:
            path = await asyncio.to_thread(ck.sim2real.twin_photo, run_id, name)
        except ValueError:
            path = None
        return FileResponse(path, media_type="image/jpeg") if path else JSONResponse({"detail": "no photo"}, status_code=404)

    @app.get("/api/capture/series")
    async def capture_series() -> list[P.CaptureSeries]:
        return await asyncio.to_thread(ck.series_store.all)

    @app.get("/api/capture/runs/{run_id}")
    async def capture_run(run_id: str):
        try:
            run = await asyncio.to_thread(ck.capture_store.run, run_id)
        except ValueError:
            run = None
        return run if run is not None else JSONResponse({"detail": "unknown run"}, status_code=404)

    @app.post("/api/capture/runs/{run_id}/build")
    async def capture_build(run_id: str):
        """Send a capture run off to be made into a scene: the [capture] build command, given the run's folder, runs
        on its own (hours) and keeps its progress in the folder's reconstruct.json, which the run then shows."""
        if not ck.cfg.scene_build:
            return JSONResponse({"detail": "set build under [capture] in the config"}, status_code=409)
        try:
            run = await asyncio.to_thread(ck.capture_store.run, run_id)
        except ValueError:
            run = None
        if run is None:
            return JSONResponse({"detail": "unknown run"}, status_code=404)
        if run.outcome == "running" or (run.build and run.build.state == "running" and time.time() - run.build.updated < 600):
            return JSONResponse({"detail": "running"}, status_code=409)
        folder = ck.capture_store.dir(run_id)
        with open(folder / "reconstruct.log", "a", encoding="utf-8") as log:
            subprocess.Popen([*ck.cfg.scene_build, str(folder)], stdout=log, stderr=subprocess.STDOUT,
                             stdin=subprocess.DEVNULL, start_new_session=True)  # it outlives this server
        return {"ok": True}

    @app.get("/api/capture/runs/{run_id}/track")
    async def capture_track(run_id: str) -> P.PatrolTrack:
        """The way a run drove (its frames stay on disk: tens of thousands)."""
        try:
            track = await asyncio.to_thread(ck.capture_store.load_json, run_id, "track.json")
        except ValueError:
            track = None
        return P.PatrolTrack(points=[P.TrailPoint(**p) for p in (track or {}).get("points", [])])

    @app.get("/api/capture/runs/{run_id}/cells")
    async def capture_cells(run_id: str):
        try:
            cells = await asyncio.to_thread(ck.capture_store.load_json, run_id, "cells.json")
        except ValueError:
            cells = None
        return cells if cells is not None else P.PatrolCoverageCells(cell=0.05)

    @app.post("/api/capture/runs/{run_id}/quality")
    async def capture_quality(run_id: str, body: P.CaptureSettings):
        try:
            run = await asyncio.to_thread(ck.capture_requality, run_id, body)
        except ValueError:
            run = None
        return run if run is not None else JSONResponse({"detail": "unknown run"}, status_code=404)

    @app.post("/api/patrol/runs/{run_id}/changes/{change_id}/normal")
    async def patrol_change_normal(run_id: str, change_id: str, request: Request):
        out = await asyncio.to_thread(ck.change_normal, run_id, change_id)
        if not isinstance(out, JSONResponse):
            ck.incidents.marked_fixed("patrol", run_id, change_id, name_of(request))
        return out

    @app.post("/api/patrol/runs/{run_id}/seen/{seen_id}")
    async def patrol_seen_said(run_id: str, seen_id: str, body: P.PatrolSeenSaid):
        return await asyncio.to_thread(ck.seen_said, run_id, seen_id, body.said)

    @app.get("/api/maps/moving")
    async def maps_moving() -> P.MapMoving:
        return await asyncio.to_thread(ck.map_moving)

    @app.post("/api/maps/align")
    async def maps_align(body: P.MapMoving):
        if not body.from_map:
            return JSONResponse({"detail": "which map?"}, status_code=422)
        return await asyncio.to_thread(ck.align_maps, body.from_map)

    @app.post("/api/maps/move")
    async def maps_move(body: P.MapMoveRequest):
        return await asyncio.to_thread(ck.move_maps, body)

    @app.get("/api/patrol/runs/{run_id}/coverage")
    async def patrol_coverage(run_id: str):
        return await asyncio.to_thread(ck.coverage_cells, run_id)

    @app.post("/api/patrol/routes/{route_id}/look")
    async def patrol_replan_looks(route_id: str):
        return await asyncio.to_thread(ck.replan_looks, route_id)

    @app.post("/api/patrol/runs/{run_id}/findings/{finding_id}/normal")
    async def finding_is_normal(run_id: str, finding_id: str, request: Request):
        out = await asyncio.to_thread(ck.mark_normal, run_id, finding_id)
        if not isinstance(out, JSONResponse):
            ck.incidents.marked_fixed("patrol", run_id, finding_id, name_of(request))
        return out

    @app.delete("/api/patrol/routes/{route_id}/baseline")
    async def reset_baseline(route_id: str):
        ck.baselines.reset(route_id)
        return {"ok": True}

    def not_an_agent(request: Request) -> JSONResponse | None:
        if address(request) in ck.agents:
            return None
        return JSONResponse({"detail": "only agent hosts ([agent] allow_networks in the config)"}, status_code=403)

    @app.get("/api/patrol/settings")
    async def patrol_settings() -> P.PatrolSettings:
        return await asyncio.to_thread(ck.patrol_settings.get)

    @app.put("/api/patrol/settings")
    async def put_patrol_settings(body: P.PatrolSettingsUpdate):
        try:
            return await asyncio.to_thread(ck.patrol_settings.update, body)
        except SettingsError as e:
            return JSONResponse({"detail": str(e)}, status_code=422)

    @app.get("/api/follow/settings")
    async def follow_settings() -> P.FollowSettings:
        return await asyncio.to_thread(ck.follow_store.get)

    @app.put("/api/follow/settings")
    async def put_follow_settings(body: P.FollowSettings) -> P.FollowSettings:
        return await asyncio.to_thread(ck.follow_store.put, body)

    @app.get("/api/guide/settings")
    async def guide_settings() -> P.GuideSettings:
        return await asyncio.to_thread(ck.guide_store.get)

    @app.put("/api/guide/settings")
    async def put_guide_settings(body: P.GuideSettings) -> P.GuideSettings:
        return await asyncio.to_thread(ck.guide_store.put, body)

    @app.get("/api/delivery/runs")
    async def delivery_runs() -> list[P.DeliveryRun]:
        return await asyncio.to_thread(ck.delivery_store.runs)

    @app.get("/api/cute/settings")
    async def cute_settings() -> P.CuteSettings:
        return await asyncio.to_thread(ck.cute_store.get)

    @app.put("/api/cute/settings")
    async def put_cute_settings(body: P.CuteSettings) -> P.CuteSettings:
        saved = await asyncio.to_thread(ck.cute_store.put, body)
        ck.cute.settings_changed(saved)
        return saved

    # ---------- where messages go (Settings > Notifications; notify.py) ----------
    @app.get("/api/channels")
    async def channels() -> list[P.ChannelInfo]:
        return await asyncio.to_thread(ck.channels.info)

    @app.put("/api/channels/{kind}")
    async def put_channel(kind: P.ChannelKind, body: P.ChannelUpdate) -> list[P.ChannelInfo]:
        try:
            await asyncio.to_thread(ck.channels.put, kind, body)
        except ChannelError as e:
            return JSONResponse({"detail": str(e)}, status_code=422)
        return ck.channels.info()

    @app.delete("/api/channels/{kind}")
    async def remove_channel(kind: P.ChannelKind) -> list[P.ChannelInfo]:
        await asyncio.to_thread(ck.channels.remove, kind)
        return ck.channels.info()

    @app.post("/api/channels/{kind}/test")
    async def test_channel(kind: P.ChannelKind) -> P.ChannelTest:
        ok, detail = await asyncio.to_thread(ck.alerts.test, kind)
        return P.ChannelTest(ok=ok, detail=detail)

    @app.post("/api/channels/telegram/chats")
    async def find_telegram_chats(body: P.TelegramChatsRequest) -> list[P.TelegramChat]:
        token = (body.secret or (ck.channels.get("telegram") or {}).get("secret") or "").strip()
        try:
            return await asyncio.to_thread(telegram_chats, token)
        except ChannelError as e:
            return JSONResponse({"detail": str(e)}, status_code=422)

    @app.post("/api/patrol/runs/{run_id}/looks")
    async def patrol_look(run_id: str, body: P.PatrolLookAsk, request: Request):
        if denied := not_an_agent(request):
            return denied
        return await asyncio.to_thread(ck.agent_look, run_id, body)

    def agent_is(by: str, request: Request) -> None:
        """Whether this agent may do what is an admin's: as whoever it signed in as may."""
        (ck.admins.add if who(request).may("admin") else ck.admins.discard)(AGENT + by)

    @app.get("/api/agent/actions")
    async def agent_actions(request: Request):
        """What an agent can have done here (docs/mcp.md)."""
        return not_an_agent(request) or await asyncio.to_thread(ck.agent_actions)

    @app.post("/api/agent/step")
    async def agent_step(body: P.AgentStep, request: Request):
        """One step, answered once it is over."""
        if denied := not_an_agent(request):
            return denied
        agent_is(body.by, request)
        return await asyncio.to_thread(ck.agent_step, body)

    @app.post("/api/agent/plan")
    async def agent_plan(body: P.AgentPlan, request: Request):
        if denied := not_an_agent(request):
            return denied
        agent_is(body.by, request)
        return await asyncio.to_thread(ck.agent_run, body)

    @app.get("/api/agent/plan")
    async def agent_plan_state(request: Request) -> P.AssistantLive | None:
        """The plan running or last run, an agent's or a person's: its steps, the one it is on, how it ended."""
        if denied := not_an_agent(request):
            return denied
        return ck.assistant.live

    @app.delete("/api/agent/plan")
    async def agent_plan_stop(request: Request) -> P.AssistantLive | None:
        if denied := not_an_agent(request):
            return denied
        return await asyncio.to_thread(ck.agent_stop)

    # ---------- the robot's onboard agent (docs/onboard.md) ----------
    def not_the_agent(request: Request) -> JSONResponse | None:
        """The agent asks with [onboard] token, and nothing else opens these."""
        host = address(request)
        if ck.onboard is None:
            return JSONResponse({"detail": "no onboard agent is set up here"}, status_code=404)
        if ck.auth.must_wait(host):
            return JSONResponse({"detail": "too_many"}, status_code=429)
        given = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
        if not hmac.compare_digest(given.encode(), ck.onboard.token.encode()):
            ck.auth.got_wrong(host)
            return JSONResponse({"detail": "login required"}, status_code=401)
        return None

    @app.post("/api/onboard/lease")
    async def onboard_lease(request: Request):
        if denied := not_the_agent(request):
            return denied
        if (body := await body_of(request, LEASE_MAX)) is None:
            return JSONResponse({"detail": "too large"}, status_code=413)
        try:
            ask = json.loads(body or b"{}")
        except ValueError:
            return JSONResponse({"detail": "not json"}, status_code=422)
        if not isinstance(ask, dict):
            return JSONResponse({"detail": "not an object"}, status_code=422)
        return await asyncio.to_thread(ck.onboard.lease, address(request) or "", ask)

    @app.post("/api/onboard/records")
    async def onboard_records(request: Request):
        """One zip of the agent's records at a time (link.RECORD_UPLOAD_MAX at most)."""
        if denied := not_the_agent(request):
            return denied
        data = await body_of(request, RECORD_UPLOAD_MAX)
        if data is None:
            return JSONResponse({"detail": "too large"}, status_code=413)
        try:
            return {"taken": await asyncio.to_thread(ck.take_records, data)}
        except (zipfile.BadZipFile, ValueError) as e:
            return JSONResponse({"detail": str(e)}, status_code=422)

    @app.post("/api/onboard/take-back")
    async def onboard_take_back() -> P.OnboardLive | None:
        """The robot is the cockpit's again although its agent has not asked: the agent stopped or cannot ask."""
        if ck.onboard is not None:
            await asyncio.to_thread(ck.onboard.take_back)
        return ck.onboard_view()

    @app.post("/api/patrol/runs/{run_id}/annotations")
    async def annotate(run_id: str, body: P.AnnotationRequest, request: Request):
        if denied := not_an_agent(request):
            return denied
        return await asyncio.to_thread(ck.annotate, run_id, body)

    @app.get("/api/find/runs")
    async def find_runs() -> list[P.FindRun]:
        return await asyncio.to_thread(ck.find_store.runs)

    @app.get("/api/find/runs/{run_id}/photos/{name}")
    async def find_photo(run_id: str, name: str):
        try:
            path = ck.find_store.photo(run_id, name)
        except ValueError:
            path = None
        if path is None:
            return JSONResponse({"detail": "unknown photo"}, status_code=404)
        return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})

    @app.get("/api/asks/{qid}/photo")
    async def ask_photo(qid: str, request: Request):
        if denied := not_an_agent(request):
            return denied
        jpg = ck.asks.photo(qid)
        if jpg is None:
            return JSONResponse({"detail": "unknown question"}, status_code=404)
        return Response(jpg, media_type="image/jpeg", headers={"Cache-Control": "no-store"})

    @app.post("/api/asks/{qid}/answer")
    async def ask_answer(qid: str, body: P.AskAnswer, request: Request):
        if denied := not_an_agent(request):
            return denied
        if not ck.asks.answer(qid, body):
            return JSONResponse({"detail": "unknown question"}, status_code=404)
        return {"ok": True}

    @app.get("/api/patrol/runs/{run_id}/photos/{name}")
    async def patrol_photo(run_id: str, name: str, request: Request, raw: bool = False):
        if raw:  # the frame before people were masked: from memory, while the run is live or just ended
            if denied := not_an_agent(request):
                return denied
            jpg = ck.patrol.raw_photo(run_id, name)
            if jpg is None:
                return JSONResponse({"detail": "no unmasked frame (only stop and finding photos, while the run is "
                                               "live and shortly after)"}, status_code=404)
            return Response(jpg, media_type="image/jpeg", headers={"Cache-Control": "no-store"})
        path = ck.patrol_store.photo(run_id, name)
        if path is None:
            return JSONResponse({"detail": "unknown photo"}, status_code=404)
        return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})

    @app.get("/api/shelves")
    async def shelves() -> list[P.Shelf]:
        items = await asyncio.to_thread(robot.shelves)
        ck.shelves = {s.id: s for s in items}
        return [P.Shelf(id=s.id, name=s.name, x=s.x, y=s.y, home=s.home, size=s.size) for s in items]

    @app.get("/api/photos")
    async def evidence_photos() -> P.EvidencePhotos:
        return P.EvidencePhotos(photos=await asyncio.to_thread(photos.listing, ck.cfg.data_dir))

    @app.get("/api/photos/{photo}/{name}")
    async def evidence_picture(photo: str, name: str):
        path = photos.picture(ck.cfg.data_dir, photo, name.removesuffix(".jpg")) if name.endswith(".jpg") else None
        if path is None:
            return JSONResponse({"detail": "unknown photo"}, status_code=404)
        return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})

    @app.get("/api/health")
    async def health(hours: float = 24) -> P.HealthDoc:
        return await asyncio.to_thread(ck.health.window, min(max(hours, 1.0), 24.0 * HEALTH_DAYS))

    @app.get("/api/camera_info/{camera_id}")
    async def camera_info(camera_id: str):
        info = await asyncio.to_thread(robot.camera_info, camera_id)
        if info is None:
            return JSONResponse({"detail": "unknown camera"}, status_code=404)
        return P.CameraInfo(width=info.width, height=info.height, K=info.K, D=info.D)

    @app.get("/api/volume")
    async def volume():
        try:
            return P.VolumeInfo(volume=await asyncio.to_thread(robot.volume))
        except NotSupported:
            return JSONResponse({"detail": "not supported"}, status_code=404)

    @app.get("/api/zones")
    async def get_zones() -> P.KeepOutDoc:
        return P.KeepOutDoc(map_id=ck.map_id, rev=ck.zone_store.rev, zones=ck.zone_store.get(ck.map_id))

    @app.put("/api/zones")
    async def put_zones(body: P.KeepOutUpdate):
        if ck.map_id is None:
            return JSONResponse({"detail": "no map"}, status_code=409)
        rev = ck.zone_store.save(ck.map_id, body.zones)
        return P.KeepOutDoc(map_id=ck.map_id, rev=rev, zones=ck.zone_store.get(ck.map_id))

    @app.get("/api/patrol/record-only")
    async def get_record_only() -> P.ZonesDoc:
        return P.ZonesDoc(map_id=ck.map_id, rev=ck.record_only.rev, zones=ck.record_only.get(ck.map_id))

    @app.put("/api/patrol/record-only")
    async def put_record_only(body: P.ZonesUpdate):
        if ck.map_id is None:
            return JSONResponse({"detail": "no map"}, status_code=409)
        rev = ck.record_only.save(ck.map_id, body.zones)
        return P.ZonesDoc(map_id=ck.map_id, rev=rev, zones=ck.record_only.get(ck.map_id))

    # ---------- the sentry (sentry.py) ----------
    @app.get("/api/sentry/areas")
    async def get_sentry_areas() -> P.SentryAreasDoc:
        return P.SentryAreasDoc(map_id=ck.map_id, rev=ck.sentry_areas.rev, areas=ck.sentry_areas.get(ck.map_id))

    @app.put("/api/sentry/areas")
    async def put_sentry_areas(body: P.SentryAreasUpdate):
        if ck.map_id is None:
            return JSONResponse({"detail": "no map"}, status_code=409)
        rev = ck.sentry_areas.save(ck.map_id, body.areas)
        return P.SentryAreasDoc(map_id=ck.map_id, rev=rev, areas=ck.sentry_areas.get(ck.map_id))

    @app.get("/api/sentry/range")
    async def get_sentry_range() -> P.ZonesDoc:
        return P.ZonesDoc(map_id=ck.map_id, rev=ck.sentry_range.rev, zones=ck.sentry_range.get(ck.map_id))

    @app.put("/api/sentry/range")
    async def put_sentry_range(body: P.ZonesUpdate):
        """The sentry's range on this map: one rectangle (the last one sent), or none for the whole map."""
        if ck.map_id is None:
            return JSONResponse({"detail": "no map"}, status_code=409)
        rev = ck.sentry_range.save(ck.map_id, body.zones[-1:])
        return P.ZonesDoc(map_id=ck.map_id, rev=rev, zones=ck.sentry_range.get(ck.map_id))

    @app.get("/api/sentry/points")
    async def sentry_points() -> P.SentryPoints:
        s = ck.patrol_settings.sentry()
        got = await asyncio.to_thread(ck._sentry_points, s.spacing_m, s.wall_m)
        if isinstance(got, str):
            return P.SentryPoints(points=[], code=got)
        return P.SentryPoints(points=[(round(x, 2), round(y, 2)) for x, y in got[1]])

    # ---------- the guard (guard.py) ----------
    @app.get("/api/guard/sessions")
    async def guard_sessions() -> list[P.GuardSession]:
        return await asyncio.to_thread(ck.guard_store.sessions)

    @app.get("/api/guard/sessions/{sid}")
    async def guard_session(sid: str):
        found = await asyncio.to_thread(ck.guard_store.session, sid)
        return found if found is not None else JSONResponse({"detail": "unknown guard"}, status_code=404)

    @app.get("/api/guard/sessions/{sid}/photos/{name}")
    async def guard_photo(sid: str, name: str):
        path = ck.guard_store.photo(sid, name)
        if path is None:
            return JSONResponse({"detail": "unknown photo"}, status_code=404)
        return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})

    @app.get("/api/guard/sessions/{sid}/originals/{name}")
    async def guard_original(sid: str, name: str, request: Request):
        """A photo before people were masked: admins only (access.py), and who looked is kept in the audit log."""
        path = ck.guard_store.photo(sid, name, original=True)
        if path is None:
            return JSONResponse({"detail": "unknown photo"}, status_code=404)
        w = who(request)
        await asyncio.to_thread(ck.audit.record, w.name if w else "", w.role if w else "", address(request),
                                audit.device(request.headers.get("user-agent", "")), "request", f"GET /api/guard/sessions/{sid}/originals/{name}")
        return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "no-store"})

    # ---------- manual drives, recorded (drives.py) ----------
    @app.get("/api/drives")
    async def drives_list() -> P.DriveList:
        found = await asyncio.to_thread(ck.drive_store.summaries)
        return P.DriveList(drives=found, keep_days=drives_mod.KEEP_DAYS, max_bytes=drives_mod.MAX_BYTES,
                           used=sum(d.size for d in found))

    @app.get("/api/drives/{rid}")
    async def drive_record(rid: str):
        found = await asyncio.to_thread(ck.drive_store.record, rid)
        return found if found is not None else JSONResponse({"detail": "unknown drive"}, status_code=404)

    @app.get("/api/drives/{rid}/frames/{name}")
    async def drive_frame(rid: str, name: str):
        path = ck.drive_store.photo(rid, name)
        if path is None:
            return JSONResponse({"detail": "unknown frame"}, status_code=404)
        return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})

    @app.put("/api/drives/{rid}/keep")
    async def drive_keep(rid: str, body: P.DriveKeep):
        found = await asyncio.to_thread(ck.drive_store.set_keep, rid, body.keep)
        return found if found is not None else JSONResponse({"detail": "unknown drive"}, status_code=404)

    @app.delete("/api/drives/{rid}")
    async def drive_delete(rid: str):
        live = ck.drives.live()
        if live is not None and live.id == rid:
            return JSONResponse({"detail": "still recording"}, status_code=409)
        if not await asyncio.to_thread(ck.drive_store.delete, rid):
            return JSONResponse({"detail": "unknown drive"}, status_code=404)
        return {"ok": True}

    @app.get("/api/sentry/sessions")
    async def sentry_sessions() -> list[P.SentrySession]:
        return await asyncio.to_thread(ck.sentry_store.sessions)

    @app.get("/api/sentry/sessions/{sid}")
    async def sentry_session(sid: str):
        found = await asyncio.to_thread(ck.sentry_store.session, sid)
        return found if found is not None else JSONResponse({"detail": "unknown session"}, status_code=404)

    @app.put("/api/sentry/sessions/{sid}/events/{eid}/standing")
    async def sentry_standing(sid: str, eid: str, request: Request, on: bool = True):
        """Somebody says what the sentry told about is a thing standing there (on), or takes that back: the place is
        not told again, and somebody lying down there is told without the mention and not guarded (docs/sentry.md).
        Somebody there or lying down only, at a place the sentry could tell."""
        def mark():
            ev = ck.mark_sentry_standing(sid, eid, on)
            if ev is not None and on:
                ck.incidents.marked_fixed("sentry", sid, eid, name_of(request))
            return ev
        ev = await asyncio.to_thread(mark)
        return ev if ev is not None else JSONResponse({"detail": "not somebody told about at a known place"}, status_code=404)

    @app.get("/api/sentry/sessions/{sid}/photos/{name}")
    async def sentry_photo(sid: str, name: str):
        path = ck.sentry_store.photo(sid, name)
        if path is None:
            return JSONResponse({"detail": "no photo"}, status_code=404)
        return FileResponse(path, media_type="image/jpeg")

    def _report_response(name: str, kind: str, make):
        """A report as a download: `make` returns its bytes; the PDF needs the [report] extra."""
        from . import report_pdf
        try:
            body = make()
        except report_pdf.Unavailable:
            return JSONResponse({"detail": "report_extra", "install": "pip install 'amr-cockpit[report]'"}, status_code=501)
        media = "application/pdf" if kind == "pdf" else "text/csv; charset=utf-8"
        return Response(body, media_type=media, headers={"Content-Disposition": f'attachment; filename="{name}.{kind}"'})

    @app.get("/api/reports/night/{day}.{kind}")
    async def report_night(day: str, kind: typing.Literal["pdf", "csv"]):
        """One sentry night (docs/reports.md): from the sentry's start on `day` (YYYY-MM-DD) to its end."""
        try:
            d = date.fromisoformat(day)
        except ValueError:
            return JSONResponse({"detail": "bad date"}, status_code=400)

        def make():
            from . import report_pdf
            a, _ = reports.night_bounds(d, ck.patrol_settings.sentry())
            n = reports.night(ck.report_sources(a), d)
            lang = ck.report_lang()
            map_id = next((s.map_id for s in n.sessions if s.map_id), None)
            if kind == "csv":
                return reports.night_csv(n, ck.report_where(map_id), reports.text(lang))
            return report_pdf.night_pdf(n, ck.report_context(), lang)
        return await asyncio.to_thread(_report_response, f"sentry-{day}", kind, make)

    @app.get("/api/reports/period.{kind}")
    async def report_period(kind: typing.Literal["pdf", "csv"], since: str = Query(alias="from"), until: str = Query(alias="to")):
        """A span of days, both included (docs/reports.md); at most HEALTH_DAYS, as far back as health is kept."""
        try:
            first, last = date.fromisoformat(since), date.fromisoformat(until)
        except ValueError:
            return JSONResponse({"detail": "bad date"}, status_code=400)
        if last < first or (last - first).days >= HEALTH_DAYS:
            return JSONResponse({"detail": f"from 1 to {HEALTH_DAYS} days"}, status_code=400)

        def make():
            from . import report_pdf
            a = datetime.combine(first, datetime.min.time()).timestamp()
            src = ck.report_sources(a)
            lang = ck.report_lang()
            map_id = next((s.map_id for s in reversed(src.sessions) if s.map_id), None)
            p = reports.period(src, first, last, ck.report_where(map_id))
            if kind == "csv":
                return reports.period_csv(p, ck.cfg.robot_restarts, reports.text(lang))
            return report_pdf.period_pdf(p, ck.report_context(), lang, ck.cfg.robot_restarts)
        return await asyncio.to_thread(_report_response, f"report-{first}-{last}", kind, make)

    @app.get("/api/reports/run/{rid}.{kind}")
    async def report_run(rid: str, kind: typing.Literal["pdf", "csv"]):
        """One patrol run (docs/reports.md)."""
        run = await asyncio.to_thread(ck.patrol_store.run, rid)
        if run is None:
            return JSONResponse({"detail": "unknown run"}, status_code=404)

        def make():
            from . import report_pdf
            lang = ck.report_lang()
            if kind == "csv":
                return reports.run_csv(run, ck.report_where(run.map_id), reports.text(lang))
            return report_pdf.run_pdf(run, ck.report_context(), lang)
        return await asyncio.to_thread(_report_response, f"patrol-{rid}", kind, make)

    @app.post("/api/webrtc/{camera_id}")
    async def webrtc_offer(camera_id: str, body: P.WebRTCOffer):
        if ck.webrtc is None:
            return JSONResponse({"detail": "WebRTC needs aiortc: pip install 'amr-cockpit[webrtc]'"}, status_code=501)
        if not any(c.id == camera_id for c in robot.cameras):
            return PlainTextResponse("unknown camera", status_code=404)
        try:
            sdp, kind = await ck.webrtc.answer(camera_id, body.sdp, body.type)
        except ValueError as e:
            return JSONResponse({"detail": str(e)}, status_code=400)  # the page falls back to MJPEG
        return P.WebRTCAnswer(sdp=sdp, type=kind)

    def camera_frames(cam, request: Request):
        """Each new JPEG of a camera the moment it arrives, as a multipart part. The length lets a page read frame
        by frame; X-Taken (when the camera took it, on the clock of the state messages' `at`) lets it make up for
        the robot turning since."""
        sid = request.query_params.get("pace", "")[:64]  # the page says on its WebSocket which frames it has

        async def frames():
            robot.store.watch(cam.id, +1)
            fresh = asyncio.Event()
            robot.store.waiter(cam.id, asyncio.get_running_loop(), fresh)
            pace = ck.paces.open(sid) if sid else None
            last = 0.0
            try:
                while who(request) is not None:  # a page signed out stops getting pictures too
                    if pace is not None:
                        await pace.room()  # no faster than they get through (pacing.py)
                    fresh.clear()  # before reading: a frame that arrives meanwhile sets it again
                    t, jpg = robot.get(cam.id)
                    if jpg is not None and t != last:
                        last = t
                        taken = t - (robot.frame_age(cam.id) or 0.0)
                        data = await ck.small_frame(cam.id, t, jpg) if pace is not None and pace.small else jpg
                        n = b"\r\nX-Frame: " + str(pace.went(len(data), len(jpg))).encode() if pace is not None else b""
                        yield (b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: " + str(len(data)).encode()
                               + b"\r\nX-Taken: " + f"{taken:.3f}".encode() + n + b"\r\n\r\n" + data + b"\r\n")
                        continue  # a newer frame may be there already
                    try:
                        await asyncio.wait_for(fresh.wait(), timeout=1.0)  # the next frame, the moment it arrives
                    except asyncio.TimeoutError:
                        pass
            finally:
                if pace is not None:
                    ck.paces.close(sid, pace)
                robot.store.unwait(cam.id, fresh)
                robot.store.watch(cam.id, -1)
        return frames()

    @app.get("/stream/{camera_id}")
    async def stream(camera_id: str, request: Request):
        """MJPEG, for an <img> or a video player."""
        cam = next((c for c in robot.cameras if c.id == camera_id), None)
        if cam is None:
            return PlainTextResponse("unknown camera", status_code=404)
        return StreamingResponse(camera_frames(cam, request), media_type="multipart/x-mixed-replace; boundary=frame",
                                 headers={"Cache-Control": "no-store"})

    @app.get("/stream/{camera_id}/frames")
    async def stream_frames(camera_id: str, request: Request):
        """The same parts as plain bytes, for the page to read with fetch: WebKit (every browser on an iPhone)
        cancels a multipart/x-mixed-replace response that is not loaded as an image."""
        cam = next((c for c in robot.cameras if c.id == camera_id), None)
        if cam is None:
            return PlainTextResponse("unknown camera", status_code=404)
        return StreamingResponse(camera_frames(cam, request), media_type="application/octet-stream",
                                 headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})

    @app.get("/stream/{camera_id}/still")
    async def stream_still(camera_id: str):
        """The camera's last picture, however old (X-Taken says): what a page shows while the robot rests on its dock."""
        t, jpg = robot.store.last(camera_id) if any(c.id == camera_id for c in robot.cameras) else (0.0, None)
        if jpg is None:
            return PlainTextResponse("no picture yet", status_code=404)
        return Response(jpg, media_type="image/jpeg", headers={"Cache-Control": "no-store", "X-Taken": f"{t:.3f}"})

    # ---------- live connection ----------
    @app.websocket("/ws")
    async def ws(sock: WebSocket):
        # Accept before refusing: a close before accept reaches the browser only as a generic failure (1006),
        # and the page needs the code to know it should show the sign-in screen.
        await sock.accept()
        if from_other_site(sock):
            await sock.close(code=4403)
            return
        asks = who(sock)
        if asks is None:
            await sock.close(code=4401)
            return
        me = uuid.uuid4().hex[:8]
        tof = {"on": False}
        # ?listen=events (an agent taking patrol events): no state messages, and it is not a page watching the robot
        page = sock.query_params.get("listen") != "events"
        if page:
            robot.store.watch(TAB, +1)
        ck.open_pages.add(me)
        if asks.may("admin"):
            ck.admins.add(me)
        if asks.name:
            ck.names[me] = asks.name
            _log(f"{me} is {asks.name} ({asks.role})")  # what they do is logged under the first
        ck.audit.page(me, asks.name, asks.role, address(sock), audit.device(sock.headers.get("user-agent", "")))
        agent = not page and address(sock) in ck.agents
        if agent:
            ck.asks.agents(+1)  # it may answer questions (asks.py)
        await sock.send_text(P.HelloMsg(protocol=P.PROTOCOL_VERSION, you=me, user=user(asks), robot=ck.robot_info(),
                                        webrtc=ck.webrtc is not None,
                                        ice_servers=[P.IceServer(**i) for i in ck.cfg.ice_servers],
                                        assistant=ck.models.ready, voice=ck.ears is not None and ck.models.ready,
                                        configured=ck.cfg.source is not None, fleet=ck.in_fleet).model_dump_json())

        states = pacing.StatePace()  # a slow link gets the newest state, not a queue of old ones (pacing.py)

        async def push():
            last_tof, last_event, failing = 0.0, ck.events.seq, False
            while True:
                if who(sock) != asks:  # signed out, removed, or another role: the page connects again as what it is now
                    await sock.close(code=4408)
                    return
                try:
                    state = ck.state() if page and states.due() else None
                except Exception:  # noqa: BLE001  a reading that does not fit must not stop the page's feed for good
                    if not failing:
                        _log("state for the page failed (logged once until it works again):\n" + traceback.format_exc())
                    failing = True
                else:
                    failing = False
                    if state is not None:
                        states.went()
                        await sock.send_text(state.model_dump_json())
                for e in ck.events.since(last_event):
                    await sock.send_text(e.model_dump_json())
                    last_event = e.seq
                t, frame = robot.get("tof")
                if tof["on"] and frame is not None and t != last_tof:
                    last_tof = t
                    await sock.send_bytes(frame["w"].to_bytes(2, "little") + frame["h"].to_bytes(2, "little") + frame["data"])
                await asyncio.sleep(1 / STATE_HZ)

        async def carry_out(msg) -> None:
            if msg.t == "drop":  # before: letting control go ends the drive being recorded
                ck.drives.event(me, msg.t)
            try:
                reply = await asyncio.to_thread(ck.handle, me, msg)
            except Exception as e:  # noqa: BLE001  one failed command must not drop the connection
                _log(f"{msg.t} failed: {type(e).__name__}: {e}")
                reply = ck._fail(_what(msg.t), detail=f"{type(e).__name__}: {str(e)[:150]}") \
                    if _what(msg.t) in typing.get_args(P.CommandKind) else None
            if msg.t != "drop":
                ck.drives.event(me, msg.t, reply)
            ck.audit.message(me, msg.t, msg.model_dump(exclude={"t"}), getattr(reply, "ok", True))
            if reply is not None:
                try:
                    await sock.send_text(reply.model_dump_json())
                except (WebSocketDisconnect, RuntimeError):  # the page went meanwhile
                    pass

        async def one_by_one() -> None:
            while (msg := await line.get()) is not None:
                try:
                    if isinstance(msg, asyncio.Task):
                        await msg
                    elif msg.t == "ping":
                        await sock.send_text(P.PongMsg(ts=msg.ts).model_dump_json())
                    else:
                        await carry_out(msg)
                except Exception as e:  # noqa: BLE001  those behind it are still carried out
                    _log(f"a message was not carried out: {type(e).__name__}: {e}")

        line: asyncio.Queue = asyncio.Queue(500)
        aside: set[asyncio.Task] = set()
        worker = asyncio.create_task(one_by_one())
        pusher = asyncio.create_task(push())
        try:
            while True:
                text = await sock.receive_text()
                try:
                    msg = P.client_msg.validate_json(text)
                except ValidationError as e:
                    _log(f"ignored a bad message: {e.errors()[:1]}")
                    continue
                if msg.t == "ping":
                    await line.put(msg)
                    continue
                if msg.t == "frames_seen":  # a camera stream's frames got through (pacing.py)
                    ck.paces.seen(msg.stream, msg.n)
                    continue
                if msg.t == "state_seen":  # state messages got through (pacing.py)
                    states.got(msg.n)
                    continue
                now = who(sock)
                if now is None or not now.may(access.message_needs(msg.t)):
                    if _what(msg.t) in typing.get_args(P.CommandKind):  # not for keys, sent many times a second
                        await sock.send_text(ck._fail(_what(msg.t), note="not_allowed").model_dump_json())
                    continue
                if msg.t == "tof":
                    if msg.on != tof["on"]:
                        tof["on"] = msg.on
                        robot.store.watch("tof", 1 if msg.on else -1)
                    continue
                # One after the other, as they were sent: each may wait for the robot. The emergency stop does not wait
                # behind them (what was sent after it waits for it), and nothing waits for a photo (seconds, while the
                # camera gives none).
                if msg.t in ("estop", "photo"):
                    task = asyncio.create_task(carry_out(msg))
                    aside.add(task)
                    task.add_done_callback(aside.discard)
                    if msg.t == "estop":
                        await line.put(task)
                else:
                    await line.put(msg)
        except WebSocketDisconnect:
            await line.put(None)  # what was sent before the page went is still done
            await worker
        finally:
            worker.cancel()
            pusher.cancel()
            ck.names.pop(me, None)
            ck.open_pages.discard(me)
            ck.assistant.gone(me)
            ck.overhearing.gone(me)
            ck.admins.discard(me)
            if page:
                robot.store.watch(TAB, -1)
            if agent:
                ck.asks.agents(-1)
            if tof["on"]:
                robot.store.watch("tof", -1)
            # a plan this page started keeps the controls until it is over (_assistant_ended), or its next drive would find them gone
            if ck.assistant.runs_for(me):
                ck.teleop.set_keys(me, {})
            else:
                await asyncio.to_thread(ck.teleop.drop, me)
            await asyncio.to_thread(ck.audit.page_gone, me)

    # Behind a proxy on this machine (tailscale serve, for HTTPS), who is asking is the address it forwards for, not
    # the proxy's own: trusted networks, signing in and the agent calls all go by that. Added last, so it runs first.
    app.add_middleware(LimitBody)
    app.add_middleware(FromProxy)
    return app
