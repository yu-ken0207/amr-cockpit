"""Capture runs: drive a patrol route only to photograph it, for a 3D reconstruction of what the robot sees (docs/capture.md).

- Every frame of the chosen cameras, up to `frame_hz` each, none twice from the same spot and heading when
  `skip_still`; people masked like every patrol photo, each frame with where its camera stood and looked and how
  sharp it is. A frame masking cannot keep up with is left out, never saved unmasked.
- A turn on the spot every `spin_every_m` along the way and at each stop. The camera's height is fixed: turning is
  the only way to see each place from more directions. No turn within `spin_every_m` of an earlier one (the way
  back does not turn where the way out did), and none where there is no room or a keep-out zone is near.
- Nothing a patrol does with its photos: no comparing, alerts, agents or trial. Keep-out zones and collision checks
  as always (turns go through teleop's checks).
- Afterwards: which surfaces the lidar saw near the way are photographed clearly enough (seen from `clear_views`
  directions DIR_STEP apart, no farther than `clear_within_m`, by frames at least `sharp_min` as sharp as the run's
  median), and where a re-shoot should turn for the rest.
"""
from __future__ import annotations

import json
import math
import queue
import re
import shutil
import threading
import time
import traceback
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import numpy as np

from . import capture_plans as cp
from . import coverage as cv
from . import lights as lamps
from . import privacy
from . import protocol as P
from . import turns as tn
from .adapters.base import CommandResult, DepthCamera, RobotAdapter
from .asked import only_while
from .files import write_text
from .geometry import to_world
from .patrol import LIGHT_ON

CAMERA_FPS = 8.8  # frames a second a Kachaka camera delivers (2026-11-08); a camera seen running says otherwise
PHOTO_BYTES = 135_000  # a 1280 x 720 trail photo (median of 2026-11-09), until the route's own runs say otherwise
LEG_EXTRA_S = 3.0  # slowing down, stopping and facing the way on, at each place it turns
SPIN_EXTRA_S = 2.0  # starting a turn and easing out of it
STOP_EXTRA_S = 3.0
POLL_S = 0.02  # how often the cameras are looked at for a new frame (they send about 9 a second)
STILL_M, STILL_RAD = 0.01, math.radians(1.0)  # skip_still: a new frame needs the camera to have moved this much
QUEUE_MAX = 64  # frames waiting to be masked; beyond, the new one is dropped
MASKERS = 3  # threads masking frames, each with a detector of its own (two cameras with tiles need about 3 on a
# 20-core machine: 14.8 tiled photos a second with one, 22 with three, 2026-11-11)
RATE_SLACK = 0.8  # a frame comes at least this share of 1 / frame_hz after the last one kept
SCAN_S = 0.5
PATH_M = 0.1
KEEP_DAYS = 30  # like trail photos
DIR_STEP = math.radians(30)  # directions a surface is seen from are told apart in these steps
DIR_BINS = 12
ROOM_M = cv.LOOK_TURN_M  # free room a turn needs (no map wall nearer)
ZONE_M = cv.LOOK_ZONE_M  # and its distance from keep-out zones
DOCK_M = ROOM_M + 0.3  # and from the dock, which may sit below the lidar
RESPIN_STEP_M = 0.5
MISSED_M = 0.5  # no re-shoot point this close to a turn the run could not make
RESPIN_MIN_GAIN = 10  # cells (half a metre of surface)
RESPIN_MAX = 12
RESPIN_MERGE_M = 0.6
QUALITY_FRAMES = 8000  # at most this many frames work out what is clear (every n-th when there are more)
LEG_TIMEOUT_S = 180.0
HOME_TIMEOUT_S = 900.0
IDLE_WAIT_S = 3.0  # after arriving, how long the robot may still report its command (status comes once a second)
HOME_TRIES, HOME_RETRY_S = 3, 5.0
RUN_ID = re.compile(r"^\d{8}-\d{6}$")
STRAIGHT_M = 2.0  # a plan's turns this close together: the way between them is taken as straight (estimates)
LINE_M = 0.2  # a plan's turn this close to its leg is turned at on the leg; farther, the robot goes there and back
JOIN_M = 0.3  # a leg that starts this close to where the last one ended is driven on to without the robot's own way
THERE_M = 0.15  # a full turn this close to where the robot is: turned at without driving there first
POPCOUNT = np.array([bin(k).count("1") for k in range(1 << DIR_BINS)], dtype=np.int8)


def _log(msg: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} capture: {msg}", flush=True)


# ---------- where it turns ----------
def dense(path, step: float = 0.05) -> np.ndarray:
    path = np.asarray(path, dtype=float).reshape(-1, 2)
    if len(path) < 2:
        return path
    out = [path[0]]
    for a, b in zip(path[:-1], path[1:]):
        n = max(1, math.ceil(float(np.hypot(*(b - a))) / step))
        out.extend(a + (b - a) * (k / n) for k in range(1, n + 1))
    return np.asarray(out)


def length(path) -> float:
    path = np.asarray(path, dtype=float).reshape(-1, 2)
    return float(np.hypot(*np.diff(path, axis=0).T).sum()) if len(path) > 1 else 0.0


def spin_points(path, every: float, taken: list[tuple[float, float]]) -> list[tuple[float, float, float]]:
    """Places every `every` m along `path`, each facing the way the path goes there, none within `every` of a place
    in `taken` (which they join). Spaced along the way, not counted from the stops."""
    pts = dense(path)
    if every <= 0 or len(pts) < 2:
        return []
    arc = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(pts, axis=0).T))])
    out, due = [], every
    for k in range(1, len(pts)):
        if arc[k] + 1e-9 < due:
            continue
        due = arc[k] + every
        x, y = float(pts[k][0]), float(pts[k][1])
        if any(math.hypot(x - tx, y - ty) < every - 1e-6 for tx, ty in taken):
            continue
        a, b = pts[max(0, k - 2)], pts[min(len(pts) - 1, k + 2)]
        out.append((x, y, math.atan2(b[1] - a[1], b[0] - a[0])))
        taken.append((x, y))
    return out


@dataclass
class Action:
    """One step of a run. "spin": drive to x, y (the robot's own way), then turn; "stop": a route stop (`stop` its
    index); "go": the robot's own way to x, y; "follow": the cockpit drives along `points` to x, y (a plan's leg);
    "home"."""
    kind: str
    x: float = 0.0
    y: float = 0.0
    yaw: float | None = None
    stop: int = -1
    turn: bool = False  # turn once there (stops)
    sweep: tuple[float, float] | None = None  # a sector (from, to, counter-clockwise); None: full turns
    speed: float | None = None  # rad/s; None: the settings' spin_speed
    rounds: int = 1  # full turns: times round; a sector: sweeps, back and forth
    photograph: bool = True  # frames kept while it turns (follow: while it drives)
    points: list[tuple[float, float]] | None = None  # follow: the line
    drive: float | None = None  # follow: m/s; None: the settings' drive_speed
    hz: float | None = None  # follow: frames per camera and second; None: the settings' frame_hz

    def angle(self) -> float:
        """How far it turns there, all rounds together."""
        return (tn.sweep_of(self.sweep) if self.sweep else math.tau) * self.rounds


def plan_actions(plan: P.CapturePlan) -> list[Action]:
    """A prepared plan (capture_plans.prepare) as steps: leg after leg, the robot's own way to where each starts
    (unless the last one ended there), then along it, stopping at its turns on the way; a turn off its leg (moved
    there by hand) is driven to and back from. Turns with no room, and turns and legs the robot cannot get to (cut
    off), are left out; a turn on a leg left out is driven to on its own. A sector is driven to facing where it
    starts. Without legs, only the turns, in order. Then home."""
    turns = [t for t in plan.turns if t.fits in ("full", "sector")]

    def spin(t: P.CaptureTurn) -> Action:
        return Action("spin", t.x, t.y, t.sweep[0] if t.sweep else t.heading, sweep=t.sweep, speed=t.speed,
                      rounds=t.rounds, photograph=t.photograph)

    if not plan.path:
        return [spin(t) for t in turns] + [Action("home")]
    on: dict[int, list] = {i: [] for i in range(len(plan.path))}
    for t in turns:
        i, (along, off, heading, near) = min(((i, cp.on_line(leg.points, t.x, t.y)) for i, leg in enumerate(plan.path)),
                                             key=lambda o: o[1][1])
        on[i].append((along, off, heading, near, t))
    out: list[Action] = []
    here = None
    for i, leg in enumerate(plan.path):
        if leg.issue == "cut_off":
            out += [spin(t) for *_, t in sorted(on[i], key=lambda o: o[0])]
            here = None if on[i] else here  # driven to its turns: the next leg is driven to
            continue
        pts = [tuple(map(float, p)) for p in leg.points]
        if here is None or math.dist(here, pts[0]) > JOIN_M:
            out.append(Action("go", *pts[0], math.atan2(pts[1][1] - pts[0][1], pts[1][0] - pts[0][0])))
        done = 0.0

        def along_to(s: float) -> None:
            nonlocal done
            part = cp.stretch(pts, done, s)
            if cp.length(part) > 0.05:
                out.append(Action("follow", *part[-1], points=part, drive=leg.speed, photograph=leg.photograph,
                                  hz=leg.frame_hz))
            done = max(done, s)

        for along, off, heading, near, t in sorted(on[i], key=lambda o: o[0]):
            along_to(along)
            out.append(spin(t))
            if off > LINE_M:  # back onto the leg
                out.append(Action("go", *near, heading))
        along_to(cp.length(pts))
        here = pts[-1]
    return out + [Action("home")]


def layout(settings: P.CaptureSettings, stops: list[P.PatrolStop], start: tuple[float, float],
           home: tuple[float, float] | None, plan: Callable, room: Callable[[float, float], bool],
           points: list[tuple[float, float]] = ()) -> tuple[list[Action], float]:
    """The run as a list of actions, and how far it drives. `plan(x, y, start)` gives the way as points, or None;
    `room(x, y)` says a turn fits there. With `points` (a re-shoot) it only turns at those, in order."""
    actions, total, prev = [], 0.0, start

    def way(x, y):
        nonlocal total, prev
        pts = plan(x, y, prev) or [prev, (x, y)]
        total += length(pts)
        prev = (x, y)
        return pts

    if points:
        for x, y in points:
            if home is not None and math.hypot(x - home[0], y - home[1]) <= DOCK_M:
                continue
            way(x, y)
            actions.append(Action("spin", x, y))
    else:
        taken = [(s.x, s.y) for s in stops] if settings.spin_at_stops else []
        for i, s in enumerate(stops):
            for x, y, yaw in spin_points(way(s.x, s.y), settings.spin_every_m, taken):
                if room(x, y):
                    actions.append(Action("spin", x, y, yaw))
            actions.append(Action("stop", s.x, s.y, stop=i, turn=settings.spin_at_stops))
        if home is not None:
            for x, y, yaw in spin_points(way(*home), settings.spin_every_m, taken):
                if room(x, y) and math.hypot(x - home[0], y - home[1]) > DOCK_M:
                    actions.append(Action("spin", x, y, yaw))
    if home is not None:
        if points:
            way(*home)
        actions.append(Action("home", *home))
    return actions, total


def every(path, step: float) -> list[tuple[float, float]]:
    """Points `step` m apart along `path`, from its start."""
    pts = dense(path)
    if len(pts) < 2:
        return [tuple(map(float, p)) for p in pts]
    arc = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(pts, axis=0).T))])
    return [(float(pts[k][0]), float(pts[k][1])) for k in np.searchsorted(arc, np.arange(0.0, arc[-1] + 1e-9, step))]


def spins_in(actions: list[Action]) -> int:
    return sum(1 for a in actions if a.kind == "spin" or a.turn)


def estimate(actions: list[Action], path_m: float, settings: P.CaptureSettings, robot: RobotAdapter,
             patrol_photos: int | None, photo_bytes: float, mask_rate: float | None = None,
             transit: bool = True) -> P.CaptureEstimate:
    """`mask_rate`: photos a second masking manages (people.py), for how busy it will be. `transit`: frames are kept
    on the robot's own way too (a route's run; a plan keeps them only along its legs and at its turns)."""
    cams = [c.id for c in robot.cameras if c.id in settings.cameras]
    seen = [robot.fps(c) for c in cams]
    cam_fps = max([f for f in seen if f > 1.0] or [CAMERA_FPS])
    fps = min(settings.frame_hz, cam_fps)
    turning = [a for a in actions if a.kind == "spin" or a.turn]
    spins = len(turning)
    turn_s = sum(a.angle() / (a.speed or settings.spin_speed) for a in turning)
    shot_s = sum(a.angle() / (a.speed or settings.spin_speed) for a in turning if a.photograph)
    legs = [a for a in actions if a.kind == "follow"]

    def leg_s(a: Action) -> float:
        return cp.length(a.points) / max(min(a.drive or settings.drive_speed, robot.max_linear), 0.05)

    leg_fps = [min(a.hz or settings.frame_hz, cam_fps) for a in legs if a.photograph]
    leg_frames = sum(leg_s(a) * f for a, f in zip([a for a in legs if a.photograph], leg_fps))
    places = sum(1 for a in actions if a.kind in ("spin", "go"))
    stops = sum(1 for a in actions if a.kind == "stop")
    nav_s = max(0.0, path_m - sum(cp.length(a.points) for a in legs)) / max(robot.nav_speed, 0.05)
    drive_s = nav_s + sum(leg_s(a) for a in legs) + LEG_EXTRA_S * places
    seconds = drive_s + turn_s + spins * SPIN_EXTRA_S + STOP_EXTRA_S * stops
    still_s = 0.0 if settings.skip_still else spins * SPIN_EXTRA_S + STOP_EXTRA_S * stops + LEG_EXTRA_S * places
    photos = int(len(cams) * (fps * ((nav_s if transit else 0.0) + shot_s + still_s) + leg_frames))
    load = len(cams) * max([fps, *leg_fps]) / mask_rate if mask_rate else None
    tof = 0
    if settings.tof and "depth_camera" in robot.features:
        kept_s = (nav_s if transit else 0.0) + shot_s + still_s + sum(leg_s(a) for a in legs if a.photograph)
        tof = int(settings.tof_hz * kept_s)
    return P.CaptureEstimate(path_m=round(path_m, 1), spins=spins, seconds=round(seconds), photos=photos,
                             bytes=int(photos * photo_bytes + tof * TOF_BYTES), patrol_photos=patrol_photos,
                             fps=round(fps, 1), tof_frames=tof,
                             places=[(round(a.x, 2), round(a.y, 2)) for a in actions if a.kind == "spin" or a.turn],
                             mask_load=round(load, 2) if load is not None else None,
                             dropped_share=round(max(0.0, 1 - 1 / load), 2) if load else (0.0 if load == 0 else None))


def clear_of_zones(x: float, y: float, zones: list[P.Zone], margin: float = ZONE_M) -> bool:
    return all(math.hypot(max(z.x1 - x, 0.0, x - z.x2), max(z.y1 - y, 0.0, y - z.y2)) > margin for z in zones)


# ---------- what is photographed clearly ----------
def light_levels(settings: P.CaptureSettings, lights: tuple[str, ...], cams: list[str]) -> dict[str, int]:
    """What each of the robot's lights is set to while a run records: on (as a patrol has them) when the settings
    ask for light, the back one only if the back camera records; off otherwise."""
    return {w: LIGHT_ON if settings.lights and (w != "back" or "back" in cams) else 0 for w in lights}


def sharpness(jpg: bytes) -> float | None:
    """How sharp a frame is: the variance of its Laplacian at 320 pixels wide (higher is sharper); None without OpenCV."""
    return measures(jpg)[0]


def measures(jpg: bytes) -> tuple[float | None, float | None]:
    """(how sharp, how bright) a frame is: the variance of its Laplacian and its mean grey (0-255) at 320 pixels
    wide; None without OpenCV."""
    try:
        import cv2
    except ImportError:
        return None, None
    img = cv2.imdecode(np.frombuffer(jpg, np.uint8), cv2.IMREAD_GRAYSCALE)
    if img is None:
        return None, None
    h, w = img.shape
    small = cv2.resize(img, (320, max(1, round(h * 320 / w))), interpolation=cv2.INTER_AREA)
    return round(float(cv2.Laplacian(small, cv2.CV_64F).var()), 1), round(float(small.mean()), 1)


def far_brightness(jpg: bytes) -> float | None:
    """How bright the upper half of a frame is (mean grey, 0-255): the far part of the scene, which the robot's own
    lamp does not reach (at 22:00 the office's frames had about 40 there with the lamp on, by day 120)."""
    try:
        import cv2
    except ImportError:
        return None
    img = cv2.imdecode(np.frombuffer(jpg, np.uint8), cv2.IMREAD_GRAYSCALE)
    if img is None:
        return None
    return round(float(img[: img.shape[0] // 2].mean()), 1)


FAR_DARK = 60.0  # upper half darker than this: night, or the lights off


# A reconstruction's photos (as a typical preparation step takes them): at least half their camera's median sharpness, at
# most a tenth masked, bright enough to show something, and a step apart (moved or turned) from the last one kept.
BLUR_SHARE, MASKED_MAX, DARK_MAX, STEP_M, STEP_DEG = 0.5, 0.10, 20.0, 0.05, 5.0
# Depth (ToF) frames: about this many bytes each as 16-bit PNG (160 x 120 on a Kachaka); taken this long before
# they reach the cockpit (frames 0.1 s apart arrived about 0.12 s after their stamp, 2026-11-11); the point cloud
# made of them keeps a point every CLOUD_CELL m, from at most CLOUD_FRAMES frames, between these heights (m).
TOF_BYTES, TOF_LAG_S, CLOUD_CELL, CLOUD_FRAMES, CLOUD_Z = 18_000, 0.12, 0.02, 3000, (0.02, 2.5)


def summarize(frames: list[dict], sizes: dict[str, tuple[int, int]]) -> P.CaptureSummary:
    """What a run's photos come to: `sizes` per camera (width, height), for the share masked."""
    if not frames:
        return P.CaptureSummary(usable=0, blurred=0.0, masked=0.0, dark=None)
    medians = {}
    for cam in {f["camera"] for f in frames}:
        v = [f["sharp"] for f in frames if f["camera"] == cam and f.get("sharp") is not None]
        medians[cam] = float(np.median(v)) if v else None

    def masked_share(f):
        w, h = sizes.get(f["camera"], (1280, 720))
        return sum(max(0, x1 - x0) * max(0, y1 - y0) for x0, y0, x1, y1 in f.get("masked") or []) / float(w * h)
    blurred = [f.get("sharp") is not None and medians[f["camera"]] is not None
               and f["sharp"] < BLUR_SHARE * medians[f["camera"]] for f in frames]
    masked = [masked_share(f) > MASKED_MAX for f in frames]
    known = [f for f in frames if f.get("bright") is not None]
    dark = [f.get("bright") is not None and f["bright"] < DARK_MAX for f in frames]
    usable, last = 0, {}
    for f, b, m, d in sorted(zip(frames, blurred, masked, dark), key=lambda o: o[0]["t"]):
        if b or m or d:
            continue
        prev = last.get(f["camera"])
        if prev is None or math.hypot(f["x"] - prev["x"], f["y"] - prev["y"]) >= STEP_M or \
                abs(math.degrees(math.remainder(f["yaw"] - prev["yaw"], math.tau))) >= STEP_DEG:
            usable += 1
            last[f["camera"]] = f
    n = len(frames)
    return P.CaptureSummary(usable=usable, blurred=round(sum(blurred) / n, 3), masked=round(sum(masked) / n, 3),
                            dark=round(sum(dark) / len(known), 3) if known else None)


def _bins(cells: np.ndarray, x: float, y: float) -> np.ndarray:
    """For cells (K x 2), the direction each is seen from (a camera at x, y) as a bit of DIR_BINS."""
    c = (cells.astype(float) + 0.5) * cv.CELL
    ang = np.arctan2(y - c[:, 1], x - c[:, 0]) % math.tau
    return (1 << (np.floor(ang / DIR_STEP).astype(np.int64) % DIR_BINS)).astype(np.uint16)


def _dilate(a: np.ndarray, r: int = cv.SLACK) -> np.ndarray:
    out = a.copy()
    for di in range(-r, r + 1):
        for dj in range(-r, r + 1):
            if di or dj:
                out[max(0, di):a.shape[0] + min(0, di), max(0, dj):a.shape[1] + min(0, dj)] |= \
                    a[max(0, -di):a.shape[0] + min(0, -di), max(0, -dj):a.shape[1] + min(0, -dj)]
    return out


def quality(frames: list[dict], fovs: dict[str, float], scans: cv.Scans, walls: set, path: np.ndarray,
            mounts: list[cv.Mount], settings: P.CaptureSettings, clear: Callable[[float, float], bool]
            ) -> tuple[P.CaptureQuality, P.PatrolCoverageCells]:
    """`clear(x, y)`: a re-shoot may turn there (keep-out zones, the dock)."""
    solid = scans.solid()
    targets = cv.targets(solid, path) if len(path) else set()
    if not targets:
        return P.CaptureQuality(targets=0, clear=0), P.PatrolCoverageCells(cell=cv.CELL)
    grid = cv.Grid((scans.i0, scans.j0, scans.i0 + scans.hits.shape[0] - 1, scans.j0 + scans.hits.shape[1] - 1),
                   set(walls) | solid)
    sharp = [f["sharp"] for f in frames if f.get("sharp") is not None]
    floor = settings.sharp_min * float(np.median(sharp)) if sharp else 0.0
    kept = [f for f in frames if f.get("sharp") is None or f["sharp"] >= floor]
    if len(kept) > QUALITY_FRAMES:
        kept = kept[::math.ceil(len(kept) / QUALITY_FRAMES)]
    seen = np.zeros(grid.occ.shape, dtype=np.uint16)
    for f in kept:
        hits = grid.first_hits(cv.View(f["x"], f["y"], f["yaw"], fovs.get(f["camera"], math.radians(100))),
                               reach=settings.clear_within_m)
        if len(hits):
            np.bitwise_or.at(seen, (hits[:, 0] - grid.i0, hits[:, 1] - grid.j0), _bins(hits, f["x"], f["y"]))
    seen = _dilate(seen)

    def bits(c):
        i, j = c[0] - grid.i0, c[1] - grid.j0
        return int(seen[i, j]) if 0 <= i < seen.shape[0] and 0 <= j < seen.shape[1] else 0

    masks = {c: bits(c) for c in targets}
    clear_cells = {c for c, m in masks.items() if POPCOUNT[m] >= settings.clear_views}
    unclear = targets - clear_cells
    respins = plan_respins(grid, unclear, masks, path, mounts, settings, clear)
    blind = [P.PatrolBlindSpot(**b) for b in cv.blind_spots(unclear)]
    return (P.CaptureQuality(targets=len(targets), clear=len(clear_cells), blind=blind, respins=respins),
            P.PatrolCoverageCells(cell=cv.CELL, target=sorted(targets), covered=sorted(clear_cells)))


def plan_respins(grid: cv.Grid, unclear: set, masks: dict, path: np.ndarray, mounts: list[cv.Mount],
                 settings: P.CaptureSettings, clear: Callable[[float, float], bool]) -> list[tuple[float, float]]:
    """Places along the way to turn at again, picked greedily by how many unclear cells each would show from a
    direction not seen yet, until none adds RESPIN_MIN_GAIN."""
    if not unclear or not len(path) or not mounts:
        return []
    cands = []
    for x, y in every(path, RESPIN_STEP_M):
        x, y = round(x, 2), round(y, 2)  # as it is handed out: rounding after the checks could put it just outside
        if not grid.free(x, y, ROOM_M) or not clear(x, y):
            continue
        views = [cv.camera_view(x, y, k * DIR_STEP, m.x, m.y, m.yaw, m.fov) for k in range(DIR_BINS) for m in mounts]
        hits = [grid.first_hits(v, reach=settings.clear_within_m) for v in views]
        hits = np.unique(np.vstack([h for h in hits if len(h)]), axis=0) if any(len(h) for h in hits) else None
        if hits is None:
            continue
        near = {}
        for c, b in zip(map(tuple, hits.tolist()), _bins(hits, x, y).tolist()):
            for g in cv.grow([c]):
                if g in unclear:
                    near[g] = near.get(g, 0) | b
        if len(near) >= RESPIN_MIN_GAIN:
            cands.append((x, y, near))
    have, picked = dict(masks), []
    while cands and len(picked) < RESPIN_MAX:
        def gain(c):
            return sum(1 for g, b in c[2].items() if POPCOUNT[have[g]] < settings.clear_views and have[g] | b != have[g])
        best = max(cands, key=gain)
        if gain(best) < RESPIN_MIN_GAIN:
            break
        cands.remove(best)
        x, y, near = best
        for g, b in near.items():
            have[g] |= b
        picked.append((x, y))
        cands = [c for c in cands if math.hypot(c[0] - x, c[1] - y) >= RESPIN_MERGE_M]
    return picked


# ---------- on disk ----------
def _link(src: Path, dst: Path) -> None:
    """dst as a hard link to src (a copy where links cannot be made); kept when it is there already."""
    if dst.exists() or not src.exists():
        return
    dst.parent.mkdir(parents=True, exist_ok=True)
    try:
        dst.hardlink_to(src)
    except OSError:
        shutil.copy2(src, dst)


class CaptureStore:
    """data/capture/runs/<id>/: run.json, track.json (the way and every frame), cells.json (what is clear),
    scans.npz (the lidar, to work it out again with other settings), photos/."""

    def __init__(self, data_dir: Path):
        self.root = Path(data_dir) / "capture" / "runs"
        self.lock = threading.Lock()

    def dir(self, run_id: str) -> Path:
        if not RUN_ID.match(run_id):
            raise ValueError(f"bad capture run id {run_id!r}")
        return self.root / run_id

    def new_id(self) -> str:
        while True:
            run_id = time.strftime("%Y%m%d-%H%M%S")
            if not (self.root / run_id).exists():
                return run_id
            time.sleep(1.0)

    def save_run(self, run: P.CaptureRun) -> None:
        with self.lock:
            write_text(self.dir(run.id) / "run.json", run.model_dump_json(indent=1))

    def run(self, run_id: str) -> P.CaptureRun | None:
        try:
            run = P.CaptureRun.model_validate_json((self.dir(run_id) / "run.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        try:  # sent off to be made into a scene: the build command keeps its progress beside the run
            build = P.SceneBuild.model_validate_json((self.dir(run_id) / "reconstruct.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return run
        return run.model_copy(update={"build": build})

    def runs(self, limit: int = 50) -> list[P.CaptureRun]:
        if not self.root.exists():
            return []
        out = []
        for d in sorted((p for p in self.root.iterdir() if RUN_ID.match(p.name)), reverse=True)[:limit]:
            r = self.run(d.name)
            if r is not None:
                out.append(r)
        return out

    def save_photo(self, run_id: str, name: str, jpg: bytes) -> None:
        path = self.dir(run_id) / "photos" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(jpg)

    def save_depth(self, run_id: str, name: str, png: bytes) -> None:
        path = self.dir(run_id) / "tof" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(png)

    def save_json(self, run_id: str, name: str, doc) -> None:
        with self.lock:
            write_text(self.dir(run_id) / name, json.dumps(doc, separators=(",", ":")))

    def load_json(self, run_id: str, name: str):
        try:
            return json.loads((self.dir(run_id) / name).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def save_scans(self, run_id: str, scans: cv.Scans) -> None:
        sparse = scans.sparse()
        np.savez_compressed(self.dir(run_id) / "scans.npz", box=np.array(
            [scans.i0, scans.j0, scans.i0 + scans.hits.shape[0] - 1, scans.j0 + scans.hits.shape[1] - 1]), **sparse)

    def scans(self, run_id: str) -> cv.Scans | None:
        try:
            d = np.load(self.dir(run_id) / "scans.npz")
        except (OSError, ValueError):
            return None
        s = cv.Scans(tuple(int(v) for v in d["box"]))
        for name, arr in (("hits", s.hits), ("free", s.free)):
            rows = d[name]
            if len(rows):
                arr[rows[:, 0] - s.i0, rows[:, 1] - s.j0] = rows[:, 2]
        return s

    def close_unfinished(self) -> None:
        """Runs the server was driving when it stopped: they ended then."""
        for r in self.runs(limit=200):
            if r.outcome == "running":
                self.save_run(r.model_copy(update={"outcome": "aborted", "ended": r.ended or time.time(),
                                                   "note": P.Note(code="server_restart")}))

    def prune(self, now: float | None = None) -> None:
        if not self.root.exists():
            return
        cutoff = (now or time.time()) - KEEP_DAYS * 86400
        for d in self.root.iterdir():
            r = self.run(d.name) if RUN_ID.match(d.name) else None
            if r is not None and r.outcome != "running" and (r.ended or r.started) < cutoff:
                shutil.rmtree(d, ignore_errors=True)


# ---------- recording ----------
def keep_frame(last: tuple[float, float, float, float] | None, taken: float, v: cv.View,
               settings: P.CaptureSettings, hz: float | None = None) -> bool:
    """Whether a camera's new frame is kept, after `last` (when the last one kept was taken, and where its camera
    stood and looked). frame_hz is a ceiling, with slack: frames come with some jitter (8.8 a second, 2026-11-10),
    and a gap just short of 1 / frame_hz must not drop every other one."""
    if last is None:
        return True
    if taken - last[0] < RATE_SLACK / (hz or settings.frame_hz):
        return False
    return not (settings.skip_still and math.hypot(v.x - last[1], v.y - last[2]) < STILL_M
                and abs(math.remainder(v.yaw - last[3], math.tau)) < STILL_RAD)


class Frames:
    """Every new frame of the cameras, masked and saved with where its camera was; the lidar for what is clear.
    A thread looks for new frames and poses; another masks and saves, so a slow detector only drops frames."""

    def __init__(self, robot: RobotAdapter, cams: list[str], settings: P.CaptureSettings,
                 save: Callable[[str, bytes], None], masks: list[Callable[[bytes, str], tuple[bytes, list]]],
                 mounts: dict[str, cv.Mount], box: tuple[int, int, int, int] | None,
                 save_depth: Callable[[str, bytes], None] | None = None):
        """`masks`: one masking function per masking thread. While `paused` no frame is kept; `hz`, when set,
        stands for the settings' frame_hz (a plan's leg). `save_depth`: keep depth frames too (settings.tof)."""
        self.robot, self.cams, self.settings, self.save, self.masks, self.mounts = robot, cams, settings, save, masks, mounts
        self.paused = False
        self.hz: float | None = None
        self.frames: list[dict] = []
        self.path: list[tuple[float, float, float]] = []
        self.scans = cv.Scans(box) if box else None
        self.poses: deque = deque(maxlen=200)
        self.last: dict[str, tuple[float, float, float, float]] = {}  # camera -> taken, camera x, y, yaw
        self.seen_t: dict[str, float] = {}
        self.queue: queue.Queue = queue.Queue(maxsize=QUEUE_MAX)
        self.n = 0
        self.bytes = 0
        self.dropped = 0
        self.lock = threading.Lock()
        self.stopping = threading.Event()
        self.threads: list[threading.Thread] = []
        self.save_depth = save_depth
        self.depth: DepthCamera | None = None  # its calibration, read once the robot gives it (not on the dock)
        self.depth_tried = 0.0
        self.depth_frames: list[dict] = []
        self.tof_seen = 0.0
        self.tof_last: tuple[float, float, float, float] | None = None

    def start(self) -> None:
        self.threads = [threading.Thread(target=self._look, daemon=True, name="capture-look")] + [
            threading.Thread(target=self._work, args=(m,), daemon=True, name=f"capture-save-{i}")
            for i, m in enumerate(self.masks)]
        for t in self.threads:
            t.start()

    def stop(self, timeout: float = 30.0) -> None:
        """Stop taking frames; those already queued are still saved."""
        self.stopping.set()
        if not self.threads:
            return
        self.threads[0].join(timeout)
        for _ in self.threads[1:]:
            self.queue.put(None)
        for t in self.threads[1:]:
            t.join(timeout)

    @property
    def count(self) -> int:
        with self.lock:
            return len(self.frames)

    def _pose_at(self, t: float):
        poses = list(self.poses)
        if not poses:
            return None
        if t <= poses[0][0]:
            return poses[0][1:]
        for (t0, x0, y0, a0), (t1, x1, y1, a1) in zip(poses, poses[1:]):
            if t0 <= t <= t1:
                k = (t - t0) / (t1 - t0) if t1 > t0 else 0.0
                return x0 + k * (x1 - x0), y0 + k * (y1 - y0), a0 + k * math.remainder(a1 - a0, math.tau)
        return poses[-1][1:]

    def _look(self) -> None:
        last_pose_t = last_scan_t = scan_at = 0.0
        while not self.stopping.is_set():
            now = time.time()
            pose_t, pose = self.robot.get("pose")
            if pose is not None and pose_t != last_pose_t:
                last_pose_t = pose_t
                self.poses.append((pose_t, *pose))
                if not self.path or math.hypot(pose[0] - self.path[-1][0], pose[1] - self.path[-1][1]) >= PATH_M:
                    with self.lock:
                        self.path.append((round(pose[0], 3), round(pose[1], 3), round(pose_t, 2)))
            if self.scans is not None and pose is not None and now - scan_at >= SCAN_S:
                scan_t, pts = self.robot.get("scan")
                if pts is not None and scan_t != last_scan_t and now - scan_t < 1.0:
                    last_scan_t, scan_at = scan_t, now
                    lidar_x = float(getattr(self.robot.lidar, "x", 0.0) or 0.0)
                    world = to_world(np.asarray(pts, dtype=float).reshape(-1, 2), *pose)
                    c, s = math.cos(pose[2]), math.sin(pose[2])
                    self.scans.add(world, (pose[0] + c * lidar_x, pose[1] + s * lidar_x))
            if self.save_depth is not None:
                self._depth_frame(now)
            for cam in self.cams:
                t, jpg = self.robot.get(cam)
                if jpg is None or t == self.seen_t.get(cam) or now - t > 1.0:
                    continue
                self.seen_t[cam] = t
                taken = t - (self.robot.frame_age(cam) or 0.0)
                at = self._pose_at(taken)
                if at is None:
                    continue
                m = self.mounts[cam]
                v = cv.camera_view(*at, m.x, m.y, m.yaw, m.fov)
                if self.paused:
                    continue
                if not keep_frame(self.last.get(cam), taken, v, self.settings, self.hz):
                    continue
                try:
                    self.queue.put_nowait((cam, taken, jpg, v))
                    self.last[cam] = (taken, v.x, v.y, v.yaw)
                except queue.Full:
                    with self.lock:
                        self.dropped += 1
            time.sleep(POLL_S)

    def _depth_frame(self, now: float) -> None:
        """A new depth frame kept where photos are, at most tof_hz a second, with where the robot was."""
        if self.depth is None and now - self.depth_tried > 2.0:
            self.depth_tried = now
            try:
                self.depth = self.robot.depth_camera()
            except Exception:  # noqa: BLE001  not yet (a Kachaka gives it only off the dock)
                self.depth = None
        t, frame = self.robot.get("tof")
        if frame is None or t == self.tof_seen or now - t > 1.0 or self.paused:
            return
        self.tof_seen = t
        taken = t - TOF_LAG_S
        at = self._pose_at(taken)
        if at is None:
            return
        v = cv.View(at[0], at[1], at[2], 0.0)
        if not keep_frame(self.tof_last, taken, v, self.settings, self.settings.tof_hz):
            return
        try:
            import cv2
            d = np.frombuffer(frame["data"], dtype=np.uint16).reshape(frame["h"], frame["w"])
            ok, png = cv2.imencode(".png", d)
        except Exception:  # noqa: BLE001  no OpenCV, or a frame that is not 16-bit
            return
        if not ok:
            return
        name = f"tof-{len(self.depth_frames) + 1:05d}.png"
        try:
            self.save_depth(name, png.tobytes())
        except OSError:  # one frame missing; the photos go on
            with self.lock:
                self.dropped += 1
            return
        self.tof_last = (taken, v.x, v.y, v.yaw)
        with self.lock:
            self.depth_frames.append({"t": round(taken, 3), "x": round(at[0], 3), "y": round(at[1], 3),
                                      "yaw": round(math.remainder(at[2], math.tau), 4), "file": name})
            self.bytes += len(png)

    def _work(self, mask: Callable[[bytes, str], tuple[bytes, list]]) -> None:
        while True:
            item = self.queue.get()
            if item is None:
                return
            cam, taken, jpg, v = item
            try:
                sharp, bright = measures(jpg)  # of the frame as taken: masked areas would add edges of their own
                masked, regions = mask(jpg, cam)
                with self.lock:
                    self.n += 1
                    name = f"{cam}-{self.n:05d}.jpg"
                self.save(name, masked)
                with self.lock:
                    self.bytes += len(masked)
                    self.frames.append({"t": round(taken, 3), "camera": cam, "x": round(v.x, 3), "y": round(v.y, 3),
                                        "yaw": round(math.remainder(v.yaw, math.tau), 4), "photo": name,
                                        "masked": [list(r) for r in regions], "sharp": sharp, "bright": bright})
            except Exception:  # noqa: BLE001  one frame that fails is only one frame missing
                _log("a frame failed:\n" + traceback.format_exc())
                with self.lock:
                    self.dropped += 1

    def track(self) -> dict:
        """The way and the frames, in the order taken (several threads save them as they finish)."""
        with self.lock:
            out = {"points": [{"t": t, "x": x, "y": y, "yaw": 0.0} for x, y, t in self.path],
                   "frames": sorted(self.frames, key=lambda f: f["t"])}
            if self.save_depth is not None:
                out["tof"] = list(self.depth_frames)  # the robot's pose (map frame) when each was taken
                d = self.depth
                out["tof_camera"] = None if d is None else {
                    "width": d.intrinsics.width, "height": d.intrinsics.height, "K": list(d.intrinsics.K),
                    "D": list(d.intrinsics.D), "R": np.asarray(d.R).round(6).tolist(), "t": np.asarray(d.t).round(4).tolist()}
            return out


def depth_cloud(track: dict, folder: Path) -> int:
    """The run's depth frames as one point cloud on the map (folder/tof_points.ply, binary): a point every CLOUD_CELL
    m. Returns how many points; 0 without depth frames or their calibration."""
    cam, frames = track.get("tof_camera"), track.get("tof") or []
    if not cam or not frames:
        return 0
    import cv2
    from .follow_me import _rays
    intr_rays = _rays(type("I", (), {"K": cam["K"], "D": cam["D"]})(), cam["width"], cam["height"])
    R, t = np.array(cam["R"]), np.array(cam["t"])
    keep: set = set()
    pts = []
    for f in frames[::max(1, math.ceil(len(frames) / CLOUD_FRAMES))]:
        d = cv2.imread(str(folder / "tof" / f["file"]), cv2.IMREAD_UNCHANGED)
        if d is None:
            continue
        d = d.astype(np.float32) / 1000.0
        ok = (d > 0.05) & (d < 3.0)
        base = (intr_rays[ok] * d[ok][:, None]) @ R.T + t
        base = base[(base[:, 2] > CLOUD_Z[0]) & (base[:, 2] < CLOUD_Z[1])]
        xy = to_world(base[:, :2], f["x"], f["y"], f["yaw"])
        p = np.column_stack([xy, base[:, 2]])
        cells = np.floor(p / CLOUD_CELL).astype(np.int64)
        for c, q in zip(map(tuple, cells.tolist()), p):
            if c not in keep:
                keep.add(c)
                pts.append(q)
    if not pts:
        return 0
    arr = np.asarray(pts, dtype="<f4")
    head = (f"ply\nformat binary_little_endian 1.0\nelement vertex {len(arr)}\n"
            "property float x\nproperty float y\nproperty float z\nend_header\n").encode()
    (folder / "tof_points.ply").write_bytes(head + arr.tobytes())
    return len(arr)


# ---------- the run ----------
class CaptureRunner:
    def __init__(self, robot: RobotAdapter, store: CaptureStore, route, teleop, *,
                 go_point: Callable[[float, float, float | None], CommandResult],
                 go_stop: Callable[[P.PatrolStop], CommandResult], go_home: Callable[[], CommandResult],
                 plan: Callable, walls: Callable[[], np.ndarray], zones: Callable[[], list[P.Zone]],
                 people=None, set_light: Callable[[str, int], int] | None = None, lights: tuple[str, ...] = (),
                 battery_floor: float = 0.0, home: Callable[[], tuple[float, float] | None] = lambda: None,
                 plan_area: Callable[[P.CaptureRun], P.CaptureArea | None] = lambda run: None,
                 forecast: Callable[[P.CaptureRun], float | None] = lambda run: None):
        self.robot, self.store, self.route, self.teleop = robot, store, route, teleop
        self.go_point, self.go_stop, self.go_home, self.plan = go_point, go_stop, go_home, plan
        self.walls, self.zones, self.people = walls, zones, people
        self.set_light, self.lights, self.battery_floor, self.home = set_light, lights, battery_floor, home
        self.plan_area = plan_area  # a plan's run: the area of the version it drove
        self.forecast = forecast  # a plan's run: the good share its version's forecast said
        self.lock = threading.Lock()
        self._live: P.CaptureLive | None = None
        self.flags: set[str] = set()
        self.note: P.Note | None = None
        self.frames: Frames | None = None

    @property
    def live(self) -> P.CaptureLive | None:
        with self.lock:
            live, f = self._live, self.frames
        if live is not None and f is not None:
            live = live.model_copy(update={"photos": f.count, "bytes": f.bytes, "dropped": f.dropped})
        return live

    # ---------- planning ----------
    def mounts(self) -> dict[str, cv.Mount]:
        out = {}
        for c in self.robot.cameras:
            try:
                info = self.robot.camera_info(c.id)
            except Exception:  # noqa: BLE001  a typical field of view without intrinsics
                info = None
            fov = 2 * math.atan(info.width / (2 * info.K[0])) if info and info.K and info.K[0] > 0 else math.radians(100)
            out[c.id] = cv.Mount(c.x, c.y, c.yaw, fov)
        return out

    def _room(self) -> Callable[[float, float], bool]:
        walls = self.walls()
        zones = self.zones()
        if len(walls):
            grid = cv.Grid(cv.Grid.around(walls, 1.0), {cv.cell_of(x, y) for x, y in walls})
            return lambda x, y: grid.free(x, y, ROOM_M) and clear_of_zones(x, y, zones)
        return lambda x, y: clear_of_zones(x, y, zones)

    def _plan(self, x, y, start):
        r = self.plan(x, y, True, start)
        return [tuple(p) for p in r.points] if r is not None else None

    def layout(self, settings, stops, home, points=(), plan: P.CapturePlan | None = None) -> tuple[list[Action], float]:
        """The run's actions and how far it drives: a prepared plan's turns, or a route's (or a re-shoot's)."""
        _, pose = self.robot.get("pose")
        start = (pose[0], pose[1]) if pose is not None else (home or (0.0, 0.0))
        if plan is not None:
            actions = plan_actions(plan)
            return actions, self._length(actions, start, home)
        return layout(settings, stops, start, home, self._plan, self._room(), list(points))

    def _length(self, actions: list[Action], start, home) -> float:
        """How far a plan drives: straight between turns close together, as planned between the rest."""
        total, prev = 0.0, start
        for a in actions:
            if a.kind == "follow":  # the leg itself
                total, prev = total + math.dist(prev, a.points[0]) + cp.length(a.points), a.points[-1]
                continue
            to = home if a.kind == "home" else (a.x, a.y)
            if to is None:
                continue
            hop = math.hypot(to[0] - prev[0], to[1] - prev[1])
            if hop > STRAIGHT_M:
                pts = self._plan(to[0], to[1], prev)
                hop = length(pts) if pts else hop
            total, prev = total + hop, to
        return total

    def estimate(self, settings, stops, home, points=(), patrol_photos=None, photo_bytes=PHOTO_BYTES,
                 plan: P.CapturePlan | None = None) -> P.CaptureEstimate:
        actions, path_m = self.layout(settings, stops, home, points, plan)
        try:
            rate = self.people.rate(settings.people_tiles, MASKERS) if self.people is not None else None
        except Exception:  # noqa: BLE001  an estimate without it
            rate = None
        return estimate(actions, path_m, settings, self.robot, patrol_photos, photo_bytes, rate, transit=plan is None)

    # ---------- running ----------
    def start(self, settings: P.CaptureSettings, name: str, map_id: str | None, stops: list[P.PatrolStop],
              home: tuple[float, float] | None, points=(), parent: str | None = None, eta_s: float | None = None,
              plan: P.CapturePlan | None = None, trigger: str = "manual", checks: P.CaptureChecks | None = None,
              stay: bool = False) -> CommandResult:
        """A route's run (its stops), a re-shoot (`points`), or a prepared plan's (then `settings` are the plan's).
        `stay`: done, it stays where it is (an auto re-shoot goes on from there) instead of going home; stopped from
        the page it goes home all the same."""
        with self.lock:
            if self._live is not None:
                return CommandResult(ok=False, detail="capture_running")
        actions, path_m = self.layout(settings, stops, home, points, plan)
        if not any(a.kind == "spin" or a.turn for a in actions):
            return CommandResult(ok=False, detail="capture_nothing")
        run_id, now = self.store.new_id(), time.time()
        run = P.CaptureRun(id=run_id, route="" if plan else settings.route, name=name, map_id=map_id,
                           plan=plan.id if plan else None, plan_version=plan.version if plan else None,
                           trigger=trigger, settings=settings, points=list(points), parent=parent, started=now, outcome="running",
                           spins_planned=spins_in(actions), path_m=round(path_m, 1), checks=checks)
        with self.lock:
            if self._live is not None:  # another one began while this was laid out
                return CommandResult(ok=False, detail="capture_running")
            self.flags, self.note = set(), None
            self._live = P.CaptureLive(run=run_id, name=name, phase="starting", started=now, photos=0, bytes=0,
                                       dropped=0, spins_done=0, spins_planned=run.spins_planned,
                                       eta=now + eta_s if eta_s else None)
        try:
            self.store.save_run(run)
        except OSError:  # the disk is full: nothing it takes could be kept
            with self.lock:
                self._live = None
            raise
        _log(f"{name} ({run_id}) started: {run.spins_planned} turns, {path_m:.1f} m")
        threading.Thread(target=self._whole, args=(run, actions, stops, plan is not None, stay), daemon=True,
                         name="capture").start()
        return CommandResult(ok=True)

    def stop(self, why: str = "capture_stopped", home: bool = True) -> None:
        """End the run: `home` drives back to the dock (as for a page's stop); otherwise the robot stays (a driver
        took over, an emergency stop)."""
        with self.lock:
            if self._live is None:
                return
            self.flags.add("stop" if home else "halt")
            self.note = self.note or P.Note(code=why)
        self.route.cancel()
        self.teleop.stop_spin()
        if not home:  # the route's end alone leaves the robot at its own command
            try:
                self.robot.cancel()
            except Exception as e:  # noqa: BLE001  the run ends all the same; the robot reports what it does
                _log(f"cancel failed: {type(e).__name__}")

    def _has(self, *flags) -> bool:
        with self.lock:
            return bool(self.flags & set(flags))

    def _phase(self, phase: str, spins: int | None = None) -> None:
        with self.lock:
            if self._live is not None:
                update = {"phase": phase} | ({"spins_done": spins} if spins is not None else {})
                self._live = self._live.model_copy(update=update)

    def _end_early(self, code: str, home: bool) -> None:
        with self.lock:
            self.flags.add("stop" if home else "halt")
            self.note = self.note or P.Note(code=code)

    def _follow(self, timeout: float = LEG_TIMEOUT_S) -> str:
        """Wait for the route the cockpit just started; how it ended."""
        outcome, _ = self.route.wait(self.route.run_id, timeout)
        if outcome == "running":
            self.route.cancel()
            return "failed"
        return outcome

    def _released(self) -> None:
        """After a turn: until the robot no longer reports manual control, so the next command is not refused."""
        until = time.time() + IDLE_WAIT_S
        while time.time() < until:
            _, status = self.robot.get("status")
            if not (status and status.get("manual")):
                return
            time.sleep(0.2)

    def _turn(self, settings: P.CaptureSettings, a: Action) -> str:
        """Full turns in one go; a sector counter-clockwise from where it starts (the robot arrived facing there),
        then back, as many sweeps as asked for."""
        until = time.time() + IDLE_WAIT_S
        while time.time() < until:  # the robot reports its command over until the next status
            _, status = self.robot.get("status")
            if not (status and status["command"]):
                break
            time.sleep(0.2)
        speed = a.speed or settings.spin_speed
        legs = ([(speed, math.tau * a.rounds)] if a.sweep is None else
                [(speed if k % 2 == 0 else -speed, tn.sweep_of(a.sweep)) for k in range(a.rounds)])
        for w, angle in legs:
            how = self._spin(w, angle)
            if how != "spin_done":
                return how
        return "spin_done"

    def _spin(self, w: float, angle: float) -> str:
        with only_while(lambda: not self.flags & {"stop", "halt"}):
            begun = self.teleop.start_spin(w, angle)
        if not begun:
            return "spin_cancelled" if self._has("stop", "halt") else "spin_refused"
        limit = time.time() + angle / abs(w) * 3 + 15
        while time.time() < limit:
            active, _, result = self.teleop.spin_status()
            if not active:
                return result or "spin_done"
            if self._has("stop", "halt"):
                self.teleop.stop_spin()
                return "spin_cancelled"
            time.sleep(0.1)
        self.teleop.stop_spin()
        return "spin_timeout"

    def _along(self, settings: P.CaptureSettings, a: Action) -> str:
        """The cockpit drives along a leg (teleop.start_follow); how it ended."""
        until = time.time() + IDLE_WAIT_S
        while time.time() < until:  # the robot reports its command over until the next status
            _, status = self.robot.get("status")
            if not (status and status["command"]):
                break
            time.sleep(0.2)
        speed = min(a.drive or settings.drive_speed, self.robot.max_linear)
        with only_while(lambda: not self.flags & {"stop", "halt"}):
            begun = self.teleop.start_follow(a.points, speed)
        if not begun:
            return "follow_cancelled" if self._has("stop", "halt") else "follow_refused"
        limit = time.time() + cp.length(a.points) / max(speed, 0.05) * 3 + 30
        while time.time() < limit:
            active, result = self.teleop.follow_status()
            if not active:
                return result or "follow_done"
            if self._has("stop", "halt"):
                self.teleop.stop_follow()
                return "follow_cancelled"
            time.sleep(0.1)
        self.teleop.stop_follow()
        return "follow_timeout"

    def _at(self, x: float, y: float) -> bool:
        _, pose = self.robot.get("pose")
        return pose is not None and math.hypot(pose[0] - x, pose[1] - y) <= THERE_M

    def _checks(self) -> bool:
        """Before each step: may the run go on."""
        if self._has("stop", "halt"):
            return False
        _, status = self.robot.get("status")
        if status and status["errors"]:
            self._end_early("robot_error", home=False)
            return False
        if status and status["battery"] is not None and status["battery"] < self.battery_floor:
            self._end_early("battery_low", home=True)
            return False
        return True

    def _whole(self, run: P.CaptureRun, *args) -> None:
        """The run, and whatever goes wrong in it (a full disk at its end, say), over when it is: one left marked as
        running keeps every other mode from the robot until a restart."""
        try:
            self._drive(run, *args)
        except Exception:  # noqa: BLE001
            _log("failed:\n" + traceback.format_exc())
            try:
                self.store.save_run(run.model_copy(update={"ended": time.time(), "outcome": "aborted", "note": P.Note(code="capture_failed")}))
            except OSError:
                pass  # said as unfinished at the next start
        finally:
            with self.lock:
                self._live, self.frames = None, None

    def _drive(self, run: P.CaptureRun, actions: list[Action], stops: list[P.PatrolStop], plan_run: bool = False,
               stay: bool = False) -> None:
        """`plan_run`: frames are kept only along legs and at turns that photograph, none on the way between."""
        settings = run.settings
        cams = [c.id for c in self.robot.cameras if c.id in settings.cameras]
        mounts = self.mounts()
        watching = {"page"} | {c.id for c in self.robot.cameras if c.id in cams and c.on_demand}
        restore: dict[str, int] = {}
        done = missed = 0
        missed_at: list[P.CaptureMissedTurn] = []
        walls = self.walls()
        box = cv.Grid.around(walls, 3.0) if len(walls) else None
        detectors = [self.people] if self.people is not None else [None]
        if self.people is not None and hasattr(self.people, "twin"):
            detectors += [self.people.twin() for _ in range(MASKERS - 1)]
        masks = [lambda jpg, cam, d=d: self._mask(jpg, cam, settings.people_tiles, d) for d in detectors]
        depth = settings.tof and "depth_camera" in self.robot.features
        frames = Frames(self.robot, cams, settings, lambda name, jpg: self.store.save_photo(run.id, name, jpg),
                        masks, mounts, box,
                        save_depth=(lambda name, png: self.store.save_depth(run.id, name, png)) if depth else None)
        if depth:
            watching.add("tof")
        for w in watching:  # the sensors stay awake and the on-demand cameras send frames: held from here to the
            self.robot.store.watch(w, +1)  # finally below, with nothing between that could fail
        try:
            if self.set_light is not None:
                for which, level in light_levels(settings, self.lights, cams).items():
                    if (before := lamps.set_lamp(self.set_light, which, level, _log)) is not None:
                        restore[which] = before
            with self.lock:
                self.frames = frames
            frames.paused = plan_run
            frames.start()
            for a in actions:
                if a.kind == "home" or not self._checks():
                    break
                self._phase("driving", done)
                if a.kind == "follow":
                    frames.paused, frames.hz = not a.photograph, a.hz
                    how = self._along(settings, a)
                    frames.paused, frames.hz = plan_run, None
                    self._released()
                    if how in ("follow_cancelled", "follow_estop"):
                        if not self._has("stop", "halt"):
                            self._end_early("capture_taken_over" if how == "follow_cancelled" else "estop_active",
                                            home=False)
                        break
                    if how == "follow_done":
                        continue
                    _log(f"left a leg before ({a.x:.2f}, {a.y:.2f}): {how}; on to its end the robot's own way")
                if a.kind == "spin" and a.sweep is None and self._at(a.x, a.y):
                    result, outcome = CommandResult(ok=True), "arrived"  # on its leg already: no driving there
                else:
                    with only_while(lambda: not self.flags & {"stop", "halt"}):
                        result = self.go_stop(stops[a.stop]) if a.kind == "stop" else self.go_point(a.x, a.y, a.yaw)
                    outcome = self._follow() if result.ok else "failed"
                if outcome == "cancelled" and not self._has("stop", "halt"):
                    self._end_early("capture_taken_over", home=False)  # someone else moved the robot
                    break
                if outcome != "arrived":
                    if not self._has("stop", "halt"):
                        _log(f"could not get to ({a.x:.2f}, {a.y:.2f}): {result.detail or outcome}")
                        if a.kind == "spin" or a.turn:
                            missed += 1
                            missed_at.append(P.CaptureMissedTurn(x=round(a.x, 2), y=round(a.y, 2), reason="no_way"))
                    continue
                if a.kind == "spin" or a.turn:
                    if not self._checks():
                        break
                    self._phase("turning", done)
                    frames.paused = not a.photograph
                    how = self._turn(settings, a)
                    frames.paused = plan_run
                    self._released()
                    if how == "spin_done":
                        done += 1
                    elif how in ("spin_cancelled", "spin_estop"):
                        if not self._has("stop", "halt"):
                            self._end_early("capture_taken_over" if how == "spin_cancelled" else "estop_active",
                                            home=False)
                        break
                    else:
                        _log(f"turn at ({a.x:.2f}, {a.y:.2f}) did not finish: {how}")
                        missed += 1
                        missed_at.append(P.CaptureMissedTurn(x=round(a.x, 2), y=round(a.y, 2), reason=how))
                self._phase("driving", done)
            if not self._has("halt") and (not stay or self._has("stop")):
                self._phase("returning", done)
                for attempt in range(HOME_TRIES):  # as a patrol does: home again after a hold-up
                    with only_while(lambda: "halt" not in self.flags):
                        home = self.go_home()
                    if (home.ok and self._follow(HOME_TIMEOUT_S) == "arrived") or self._has("halt"):
                        break
                    _log(f"going home did not work (try {attempt + 1} of {HOME_TRIES})")
                    time.sleep(HOME_RETRY_S)
        except Exception:  # noqa: BLE001  a bug must not leave the run marked running
            _log("failed:\n" + traceback.format_exc())
            self._end_early("capture_failed", home=False)
        finally:
            for w in watching:  # first, whatever else here fails: a stream left watched keeps the lidar turning
                self.robot.store.watch(w, -1)
            frames.stop()
            for which, before in restore.items():
                lamps.set_lamp(self.set_light, which, before, _log)
        self._phase("working_out", done)
        track = frames.track()
        self.store.save_json(run.id, "track.json", track)
        if track.get("tof"):
            try:
                _log(f"depth point cloud: {depth_cloud(track, self.store.dir(run.id))} points")
            except Exception:  # noqa: BLE001  the depth frames are kept whatever this says
                _log("the depth point cloud failed:\n" + traceback.format_exc())
        if frames.scans is not None:
            self.store.save_scans(run.id, frames.scans)
        with self.lock:
            note, flags = self.note, set(self.flags)
        outcome = "completed" if not flags else ("aborted" if note and note.code in ("robot_error", "capture_failed")
                                                 else "stopped")
        run = run.model_copy(update={"ended": time.time(), "outcome": outcome, "note": note, "photos": len(track["frames"]),
                                     "bytes": frames.bytes, "dropped": frames.dropped, "spins_done": done,
                                     "spins_missed": missed, "missed_turns": missed_at,
                                     "tof_frames": len(track.get("tof") or [])})
        try:
            run = self.work_out(run, track, frames.scans, mounts)
        except Exception:  # noqa: BLE001  the photos are kept whatever this says
            _log("working out what is clear failed:\n" + traceback.format_exc())
        self.store.save_run(run)
        _log(f"{run.name} ({run.id}) {outcome}: {run.photos} photos, {run.bytes / 1e9:.2f} GB, {done} turns"
             + (f", {missed} missed" if missed else "") + (f", {run.dropped} frames dropped" if run.dropped else ""))

    def merge(self, runs: list[P.CaptureRun], into: str | None = None) -> P.CaptureRun:
        """`runs` (a plan's run and its re-shoots) as one set, worked out together: a run of its own (`into`, or a
        new one) whose photos and depth frames are the runs' own, hard linked (copied where links cannot be made)
        under names with the run's id in front, with their way, frames, lidar and turns put together."""
        first = runs[0]
        rid = into or self.store.new_id()
        out = self.store.dir(rid)
        frames, points, tof, tof_camera = [], [], [], None
        scans = []
        for r in runs:
            src = self.store.dir(r.id)
            track = self.store.load_json(r.id, "track.json") or {}
            for f in track.get("frames", []):
                name = f"{r.id}-{f['photo']}"
                _link(src / "photos" / f["photo"], out / "photos" / name)
                frames.append({**f, "photo": name})
            points += track.get("points", [])
            for d in track.get("tof") or []:
                name = f"{r.id}-{d['file']}"
                _link(src / "tof" / d["file"], out / "tof" / name)
                tof.append({**d, "file": name})
            tof_camera = tof_camera or track.get("tof_camera")
            if (sc := self.store.scans(r.id)) is not None:
                scans.append(sc)
        track = {"points": points, "frames": sorted(frames, key=lambda f: f["t"])}
        if tof:
            track["tof"], track["tof_camera"] = tof, tof_camera
        self.store.save_json(rid, "track.json", track)
        merged_scans = cv.Scans.merged(scans) if scans else None
        if merged_scans is not None:
            self.store.save_scans(rid, merged_scans)
        if tof:
            try:
                depth_cloud(track, out)
            except Exception:  # noqa: BLE001  the depth frames are there whatever this says
                _log("the depth point cloud failed:\n" + traceback.format_exc())
        run = P.CaptureRun(
            id=rid, route=first.route, name=first.name, plan=first.plan, plan_version=first.plan_version,
            trigger=first.trigger, map_id=first.map_id, settings=first.settings, merged=[r.id for r in runs],
            started=first.started, ended=runs[-1].ended or time.time(), outcome="completed",
            photos=len(frames), bytes=sum(r.bytes for r in runs), dropped=sum(r.dropped for r in runs),
            spins_done=sum(r.spins_done for r in runs), spins_planned=sum(r.spins_planned for r in runs),
            spins_missed=sum(r.spins_missed for r in runs), missed_turns=[m for r in runs for m in r.missed_turns],
            tof_frames=len(tof), path_m=round(sum(r.path_m for r in runs), 1))
        try:
            run = self.work_out(run, track, merged_scans)
        except Exception:  # noqa: BLE001  the set is there whatever this says
            _log("working out the set failed:\n" + traceback.format_exc())
        self.store.save_run(run)
        return run

    def _mask(self, jpg: bytes, cam: str, tiles: bool = False, detector=None) -> tuple[bytes, list]:
        """People masked, as in every patrol photo: those the robot saw in this camera, and those the cockpit's own
        detector (`detector`, or the shared one) finds in this very frame (with `tiles`, in each tile of it too)."""
        detector = detector or self.people
        _, det = self.robot.get("detection")
        boxes = [(d["x"], d["y"], d["w"], d["h"]) for d in det or [] if d["label"] == "person" and d["camera"] == cam]
        if detector is not None:
            try:
                boxes += list(detector(jpg, tiles))
            except Exception:  # noqa: BLE001  the robot's own boxes still apply
                _log("people detector failed:\n" + traceback.format_exc())
        if not boxes:
            return jpg, []
        return privacy.mask(jpg, boxes), privacy.regions(boxes, *privacy.size(jpg))

    def work_out(self, run: P.CaptureRun, track: dict | None = None, scans: cv.Scans | None = None,
                 mounts: dict[str, cv.Mount] | None = None) -> P.CaptureRun:
        """What a run photographed clearly, with its settings' thresholds; stored beside it. A plan's run is judged
        only inside its area, where it keeps photos: not on the way there and back."""
        track = track if track is not None else self.store.load_json(run.id, "track.json")
        scans = scans if scans is not None else self.store.scans(run.id)
        if not track or scans is None:
            return run
        mounts = mounts or self.mounts()
        walls = self.walls()
        wall_cells = {cv.cell_of(x, y) for x, y in walls} if len(walls) else set()
        path = np.array([[p["x"], p["y"]] for p in track["points"]], dtype=float).reshape(-1, 2)
        area = self.plan_area(run) if run.plan else None
        inside = cp.in_area(area) if area is not None else (lambda x, y: True)
        if len(path):
            path = path[[inside(x, y) for x, y in path]].reshape(-1, 2)
        cams = sorted({f["camera"] for f in track["frames"]})
        zones, home = self.zones(), self.home()
        missed = [(m.x, m.y) for m in run.missed_turns]

        def clear(x, y):  # in the area (sampling between kept points can step out), nor where it could not turn
            return inside(x, y) and clear_of_zones(x, y, zones) \
                and (home is None or math.hypot(x - home[0], y - home[1]) > DOCK_M) \
                and all(math.hypot(x - mx, y - my) > MISSED_M for mx, my in missed)

        q, cells = quality(track["frames"], {c: m.fov for c, m in mounts.items()}, scans, wall_cells, path,
                           [mounts[c] for c in cams if c in mounts], run.settings, clear)
        self.store.save_json(run.id, "cells.json", cells.model_dump())
        sizes = {}
        for c in cams:
            try:
                info = self.robot.camera_info(c)
            except Exception:  # noqa: BLE001  the usual size
                info = None
            if info is not None:
                sizes[c] = (info.width, info.height)
        summary = summarize(track["frames"], sizes).model_copy(update={"forecast": self.forecast(run)})
        return run.model_copy(update={"quality": q, "summary": summary})
