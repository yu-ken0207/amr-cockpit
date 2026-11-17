"""Comparing the office twin's run of a patrol route with the real robot's (docs/sim2real.md; NovaCarterAgent
docs/SIM2REAL_PLAN.md 4.2). Both drive the same route, each on its own; what they saw is measured the way the
patrol measures change, and set against a ruler: how far another real run of the route is from the same real run.
A ratio near 1: the twin is as close to the real run as another real run is.

- Lidar: the cells one run found occupied where the other saw the floor clear, nothing occupied within 10 cm (the
  patrol's "new", both ways round, every cell), as a share of the cells either found occupied within reach of its
  path. Cells near where a shelf stands or goes home are left out: the robot moves its shelves about.
- Looks: along the way, each twin frame against the real frame taken from about the same pose (as the patrol pairs
  frames: 25 cm, 10 degrees), the share of its patches unlike every patch near them (DINOv2, compare.LOOK_SIM); the
  stops' photos likewise. Needs the look model.
- Motion: when each stop was reached after setting off, where the robot stood then and which way it faced.
- Sharpness: each stop photo's, twin over real and ruler over real (variance of the Laplacian, at 320 pixels wide,
  smoothed a little).

Where they differ most: the lidar's differing cells in groups, as the patrol groups a change, the biggest first, and
the frames along the way that look least alike.
"""
from __future__ import annotations

import io
import math
import re
import threading
import time
import traceback
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import numpy as np

from . import compare
from . import coverage as cv
from . import protocol as P
from .maps import MapArchive, Move
from .patrol import PatrolStore

LOOK_PAIRS = 80  # frames along the way compared, at most (picked evenly along it)
SHELF_M = 0.5  # cells this close to where a shelf stands or goes home are left out
PLACES = 12  # places listed where the twin differs most
SHARP_W, SHARP_BLUR = 320, 1.0  # sharpness at 320 pixels wide, smoothed a little: a real camera's noise in the
# dark is not detail (2026-11-12: at 640 wide and unsmoothed, the night twin came to 0.02-0.05 of the real photos)
RULER_MIN = 0.002  # a ruler under this (the real runs alike) gives no ratio
CROP_M = 1.5  # the map drawn round the way, this much beyond it
REPORT_ID = re.compile(r"^\d{8}-\d{6}$")


def _log(msg: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} sim2real: {msg}", flush=True)


@dataclass
class Run:
    """A patrol run as kept on disk, by this cockpit or the twin's."""
    store: PatrolStore
    record: P.PatrolRun
    track: P.PatrolTrack
    rows: dict
    path: np.ndarray
    reach: float

    @staticmethod
    def load(store: PatrolStore, run_id: str) -> Run | None:
        record, track, rows, cov = store.run(run_id), store.track(run_id), store.scans(run_id), store.coverage(run_id)
        if record is None or track is None or rows is None or cov is None:
            return None
        data = cov[1]
        path = np.array([(p[0], p[1]) for p in data.get("path", [])], dtype=float).reshape(-1, 2)
        if not len(path):
            path = np.array([(p.x, p.y) for p in track.points], dtype=float).reshape(-1, 2)
        return Run(store, record, track, rows, path, float(data.get("reach", 1.5)))

    @property
    def id(self) -> str:
        return self.record.id

    def photo(self, name: str) -> bytes | None:
        p = self.store.photo(self.id, name)
        return p.read_bytes() if p is not None else None

    def moved(self, move: Move) -> Run:
        """This run's records in another map's frame: its lidar, way, track and stops. A run on an older drawing of
        the map, or the twin's (built from an older drawing), set against one on the current map: on 2026-11-16 the
        map was drawn again 1.4 m over, and set side by side as they were, every wall would differ."""
        if move.x == move.y == move.theta == 0.0:
            return self

        def at(o) -> dict:
            x, y = move.point(o.x, o.y)
            return {"x": round(x, 3), "y": round(y, 3)}
        track = self.track.model_copy(update={
            "points": [p.model_copy(update={**at(p), "yaw": round(move.yaw(p.yaw), 4)}) for p in self.track.points],
            "frames": [f.model_copy(update={**at(f), "yaw": round(move.yaw(f.yaw), 4)}) for f in self.track.frames]})
        record = self.record.model_copy(update={"stops": [s.model_copy(update=at(s)) for s in self.record.stops]})
        return Run(self.store, record, track, compare.moved_rows(self.rows, move),
                   move.points(self.path) if len(self.path) else self.path, self.reach)


def gap(twin: float, ruler: float) -> P.Sim2RealGap:
    return P.Sim2RealGap(twin=round(twin, 4), ruler=round(ruler, 4),
                         ratio=round(twin / ruler, 2) if ruler >= RULER_MIN else None)


# ---------- lidar ----------
def _near(box, path: np.ndarray, reach: float) -> np.ndarray:
    i0, j0, i1, j1 = box
    ii, jj = np.meshgrid(np.arange(i0, i1 + 1), np.arange(j0, j1 + 1), indexing="ij")
    cells = np.column_stack((ii.ravel(), jj.ravel()))
    return (cv.path_distance(cells, path[::3]) <= reach).reshape(ii.shape)


def _new(now: compare.Snapshot, ref: compare.Snapshot, near: np.ndarray) -> np.ndarray:
    """The patrol's "new" against one reference run, every cell: occupied now where the reference saw the floor
    clear with nothing it found occupied within compare.TOL."""
    return now.occ & near & ref.free & ~compare.dilate(ref.occ, compare.TOL)


def _apart(a: compare.Snapshot, b: compare.Snapshot, near_a: np.ndarray, near_b: np.ndarray):
    """(share of cells apart, cells only a found, cells only b found)."""
    a_only, b_only = _new(a, b, near_a), _new(b, a, near_b)
    occupied = int((a.occ & near_a).sum() + (b.occ & near_b).sum())
    return (int(a_only.sum()) + int(b_only.sum())) / max(occupied, 1), a_only, b_only


def lidar(real: Run, twin: Run, ruler: Run, leave_out: list[tuple[float, float]]):
    """(gap, [twin-only cells, real-only cells], places)."""
    reach = real.reach
    box = cv.Grid.around(np.vstack([real.path, twin.path, ruler.path]), reach + 0.5)
    snaps = {k: compare.Snapshot.of(r.id, r.rows, box) for k, r in (("real", real), ("twin", twin), ("ruler", ruler))}
    near = {k: _near(box, r.path, reach) for k, r in (("real", real), ("twin", twin), ("ruler", ruler))}
    if leave_out:
        i0, j0, i1, j1 = box
        cx = (np.arange(i0, i1 + 1)[:, None] + 0.5) * cv.CELL
        cy = (np.arange(j0, j1 + 1)[None, :] + 0.5) * cv.CELL
        out = np.zeros(near["real"].shape, dtype=bool)
        for x, y in leave_out:
            out |= (cx - x) ** 2 + (cy - y) ** 2 <= SHELF_M ** 2
        near = {k: v & ~out for k, v in near.items()}
    # both against the real run, within reach of the real run's way (as lidar_gap.py report does)
    twin_share, twin_only, real_only = _apart(snaps["twin"], snaps["real"], near["real"], near["real"])
    ruler_share, _, _ = _apart(snaps["ruler"], snaps["real"], near["real"], near["real"])
    places = []
    for kind, mask in (("lidar_twin", twin_only), ("lidar_real", real_only)):
        for group in compare._groups(mask, box):
            xs = [(c[0] + 0.5) * cv.CELL for c in group]
            ys = [(c[1] + 0.5) * cv.CELL for c in group]
            size = max(max(xs) - min(xs), max(ys) - min(ys)) + cv.CELL
            places.append(P.Sim2RealPlace(kind=kind, x=round(float(np.mean(xs)), 2), y=round(float(np.mean(ys)), 2),
                                          size=round(size, 2)))
    places.sort(key=lambda p: -p.size)
    return gap(twin_share, ruler_share), [int(twin_only.sum()), int(real_only.sum())], places


# ---------- looks ----------
class Looks:
    """Look features of a run's photos: the run's own (looks.npz) where it kept them, else worked out here with the
    look model and kept in `cache`."""

    def __init__(self, model, cache: Path):
        self.model, self.cache = model, cache
        self.runs: dict[str, dict[str, np.ndarray]] = {}

    def of(self, run: Run, tag: str, name: str) -> np.ndarray | None:
        key = f"{tag}-{run.id}"
        if key not in self.runs:
            kept = run.store.looks(run.id)
            if kept is None:
                kept = self._load(key)
            self.runs[key] = dict(zip([str(n) for n in kept["names"]], kept["features"])) if kept else {}
        feats = self.runs[key]
        if name not in feats:
            if self.model is None:
                return None
            jpg = run.photo(name)
            if jpg is None:
                return None
            feats[name] = self.model.features(jpg).astype(np.float16)
        return feats[name]

    def _load(self, key: str):
        try:
            with np.load(self.cache / f"{key}.npz") as z:
                return {"names": z["names"], "features": z["features"]}
        except (OSError, ValueError, KeyError):
            return None

    def keep(self) -> None:
        """What was worked out here, for next time (runs that keep no features of their own)."""
        self.cache.mkdir(parents=True, exist_ok=True)
        for key, feats in self.runs.items():
            if feats and not (self.cache / f"{key}.npz").exists():
                names = sorted(feats)
                np.savez(self.cache / f"{key}.npz", names=np.array(names), features=np.stack([feats[n] for n in names]))


def _size(jpg: bytes) -> tuple[int, int]:
    from PIL import Image
    with Image.open(io.BytesIO(jpg)) as im:
        return im.size


def unlike(a: np.ndarray, b: np.ndarray, a_masked=(), b_masked=(), a_size=None, b_size=None) -> float:
    """The share of a's patches unlike every patch near them in b, masked areas left out."""
    a, b = a.astype(np.float32), b.astype(np.float32)
    changed = compare.near_best(a, b) < compare.LOOK_SIM
    keep = np.ones(changed.shape, dtype=bool)
    if a_masked and a_size:
        keep &= ~compare.masked_patches(a_masked, a_size, changed.shape)
    if b_masked and b_size:
        keep &= ~compare.masked_patches(b_masked, b_size, changed.shape)
    return float(changed[keep].mean()) if keep.any() else 0.0


def pairs(frames: list[P.PatrolFrame], ref: list[P.PatrolFrame]) -> list[tuple[P.PatrolFrame, P.PatrolFrame]]:
    """Each frame with the reference frame of the same camera taken from about the same pose, as the patrol pairs
    them (compare.look_changes)."""
    pool: dict[str, list[P.PatrolFrame]] = {}
    for g in ref:
        if g.photo:
            pool.setdefault(g.camera, []).append(g)
    out = []
    for f in frames:
        if not f.photo:
            continue
        g = min(pool.get(f.camera, []), default=None,
                key=lambda g: math.hypot(g.x - f.x, g.y - f.y) + 0.6 * abs(math.remainder(g.yaw - f.yaw, math.tau)))
        if g is not None and math.hypot(g.x - f.x, g.y - f.y) <= compare.LOOK_POSE_M \
                and abs(math.remainder(g.yaw - f.yaw, math.tau)) <= compare.LOOK_TURN:
            out.append((f, g))
    return out


def _evenly(items: list, n: int) -> list:
    if len(items) <= n:
        return items
    return [items[round(k * (len(items) - 1) / (n - 1))] for k in range(n)]


def looks(real: Run, twin: Run, ruler: Run, feats: Looks):
    """(gap, pairs compared, places): frames along the way."""
    def shares(run: Run, tag: str, ps):
        out = []
        for f, g in ps:
            a, b = feats.of(run, tag, f.photo), feats.of(real, "real", g.photo)
            if a is None or b is None:
                continue
            fa, fb = run.photo(f.photo), real.photo(g.photo)
            out.append((unlike(a, b, f.masked, g.masked, _size(fa) if fa and f.masked else None,
                               _size(fb) if fb and g.masked else None), f, g))
        return out
    twin_pairs = _evenly(pairs(twin.track.frames, real.track.frames), LOOK_PAIRS)
    ruler_pairs = _evenly(pairs(ruler.track.frames, real.track.frames), LOOK_PAIRS)
    t, r = shares(twin, "twin", twin_pairs), shares(ruler, "ruler", ruler_pairs)
    if not t or not r:
        return None, len(t), []
    places = [P.Sim2RealPlace(kind="look", x=round(f.x, 2), y=round(f.y, 2), size=round(s, 3), photos=[g.photo, f.photo])
              for s, f, g in sorted(t, key=lambda o: -o[0])]
    return gap(float(np.mean([s for s, _, _ in t])), float(np.mean([s for s, _, _ in r]))), len(t), places


def brightness(run: Run) -> float | None:
    """The stop photos' mean grey (0-255)."""
    from PIL import Image
    vals = []
    for st in run.record.stops:
        for name in st.photos:
            jpg = run.photo(name)
            if jpg:
                with Image.open(io.BytesIO(jpg)) as im:
                    vals.append(float(np.asarray(im.convert("L").resize((160, 90))).mean()))
    return round(float(np.mean(vals)), 1) if vals else None


def sharpness(jpg: bytes) -> float | None:
    if not jpg:
        return None
    try:
        import cv2
    except ImportError:
        return None
    img = cv2.imdecode(np.frombuffer(jpg, np.uint8), cv2.IMREAD_GRAYSCALE)
    if img is None:
        return None
    img = cv2.resize(img, (SHARP_W, round(img.shape[0] * SHARP_W / img.shape[1])), interpolation=cv2.INTER_AREA)
    img = cv2.GaussianBlur(img, (0, 0), SHARP_BLUR)
    return float(cv2.Laplacian(img, cv2.CV_64F).var())


# ---------- stops ----------
def _pose_at(run: Run, t: float | None):
    if t is None or not run.track.points:
        return None
    p = min(run.track.points, key=lambda p: abs(p.t - t))
    return p.x, p.y, p.yaw


def _front(photos: list[str]) -> str | None:
    return next((n for n in photos if "front" in n), photos[0] if photos else None)


def stops(real: Run, twin: Run, ruler: Run, feats: Looks | None) -> list[P.Sim2RealStop]:
    out = []
    by_id = {k: {s.id: s for s in r.record.stops} for k, r in (("twin", twin), ("ruler", ruler))}
    for s in real.record.stops:
        others = [by_id["twin"].get(s.id), by_id["ruler"].get(s.id)]
        runs = (real, twin, ruler)
        found = [s, *others]
        arrived = [round(x.at - r.record.started, 1) if x is not None and x.state == "reached" and x.at else None
                   for x, r in zip(found, runs)]
        here = _pose_at(real, s.at if s.state == "reached" else None)
        pose_m, heading = [], []
        for x, r in zip(others, runs[1:]):
            there = _pose_at(r, x.at if x is not None and x.state == "reached" else None)
            if here is None or there is None:
                pose_m.append(None)
                heading.append(None)
            else:
                pose_m.append(round(math.hypot(there[0] - here[0], there[1] - here[1]), 3))
                heading.append(round(abs(math.degrees(math.remainder(there[2] - here[2], math.tau))), 1))
        photos = [_front(x.photos) if x is not None else None for x in found]
        look, sharp = None, []
        if photos[0] and photos[1]:
            if feats is not None and photos[2]:
                a, b, c = (feats.of(r, tag, n) for r, tag, n in ((real, "real", photos[0]), (twin, "twin", photos[1]),
                                                                  (ruler, "ruler", photos[2])))
                if a is not None and b is not None and c is not None:
                    look = gap(unlike(b, a), unlike(c, a))
            base = sharpness(real.photo(photos[0]) or b"")
            if base:
                for r, name in ((twin, photos[1]), (ruler, photos[2])):
                    v = sharpness(r.photo(name) or b"") if name else None
                    sharp.append(round(v / base, 2) if v is not None else None)
        out.append(P.Sim2RealStop(id=s.id, name=s.name, arrived_s=arrived, pose_m=pose_m, heading_deg=heading,
                                  look=look, sharp=sharp, photos=photos))
    return out


# ---------- the comparisons ----------
class Sim2Real:
    """Reports in data/sim2real/<id>.json; the twin's runs read from `twin_data` (its cockpit's data folder).
    `leave_out()`: where shelves stand and go home (map frame points), left out of the lidar's count."""

    def __init__(self, data_dir: Path, real: PatrolStore, twin_data: Path | None, look_model=None,
                 leave_out: Callable[[], list[tuple[float, float]]] = lambda: [], archive: MapArchive | None = None,
                 now_map: Callable[[], str | None] = lambda: None):
        """`archive`: this cockpit's kept maps and the moves between them; `leave_out` is in the frame of
        `now_map()`, the map the robot is on now."""
        self.root = Path(data_dir) / "sim2real"
        self.real, self.look_model, self.leave_out = real, look_model, leave_out
        self.archive, self.now_map = archive, now_map
        self.twin = PatrolStore(twin_data) if twin_data is not None and Path(twin_data).is_dir() else None
        self.twin_maps = MapArchive(Path(twin_data)) if self.twin is not None else None
        self.twin_data = twin_data
        self.lock = threading.Lock()
        self.busy = False

    def onto(self, real: Run, other: Run, twin: bool) -> Run | str:
        """Another run moved into the frame of the map the real run ran on; the note code saying why it cannot be.
        A real run by the moves someone confirmed between maps; the twin's by the kept map whose grid its map has
        (the drawing it was built from), then those moves (as twin_sync.py does)."""
        to = real.record.map_id
        if self.archive is None or to is None:
            return other  # older runs did not say which map they ran on: as they are
        if not twin:
            move = self.archive.move_between(other.record.map_id, to) if other.record.map_id else Move(0.0, 0.0, 0.0)
            return other.moved(move) if move is not None else "maps_apart"
        m = self.twin_maps.load(other.record.map_id) if self.twin_maps and other.record.map_id else None
        if m is None:
            return "twin_other_map"
        h, w = m.occupancy.shape
        for base in self.archive.drawn_on(w, h, m.resolution, m.origin_x, m.origin_y):
            move = self.archive.move_between(base, to)
            if move is not None:
                return other.moved(move)
        return "twin_other_map"

    def _leave_out(self, real: Run) -> list[tuple[float, float]]:
        """Where shelves stand and go home, in the frame of the real run's map."""
        spots, now, to = self.leave_out(), self.now_map(), real.record.map_id
        if not spots or self.archive is None or now is None or to is None or now == to:
            return spots
        back = self.archive.move_between(to, now)
        return [tuple(p) for p in back.inverse().points(np.asarray(spots, float))] if back is not None else []

    def twin_runs(self, limit: int = 100) -> list[P.PatrolRun]:
        return self.twin.runs(limit=limit) if self.twin is not None else []

    def twin_photo(self, run_id: str, name: str) -> Path | None:
        return self.twin.photo(run_id, name) if self.twin is not None else None

    def reports(self, limit: int = 30) -> list[P.Sim2RealReport]:
        if not self.root.exists():
            return []
        out = []
        for f in sorted(self.root.glob("*.json"), reverse=True)[:limit]:
            try:
                out.append(P.Sim2RealReport.model_validate_json(f.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                continue
        return out

    def report(self, report_id: str) -> P.Sim2RealReport | None:
        if not REPORT_ID.match(report_id):
            return None
        try:
            return P.Sim2RealReport.model_validate_json((self.root / f"{report_id}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def _save(self, r: P.Sim2RealReport) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        tmp = self.root / f"{r.id}.json.tmp"
        tmp.write_text(r.model_dump_json(indent=1), encoding="utf-8")
        tmp.replace(self.root / f"{r.id}.json")

    def start(self, req: P.Sim2RealRequest) -> P.Sim2RealReport | str:
        """A report being made (it is done in a while), or the note code saying why not."""
        if self.twin is None:
            return "no_twin"
        real, ruler = Run.load(self.real, req.real), Run.load(self.real, req.ruler)
        twin = Run.load(self.twin, req.twin)
        if real is None or ruler is None or twin is None or req.real == req.ruler:
            return "runs_missing"  # or without their lidar and way (an older run, a run cut short)
        if not (real.record.route == ruler.record.route == twin.record.route):
            return "routes_differ"
        ruler, twin = self.onto(real, ruler, twin=False), self.onto(real, twin, twin=True)
        for r in (ruler, twin):
            if isinstance(r, str):
                return r
        with self.lock:
            if self.busy:
                return "comparing"
            self.busy = True
        now = time.time()
        report = P.Sim2RealReport(id=time.strftime("%Y%m%d-%H%M%S", time.localtime(now)), made=now, status="working",
                                  route=real.record.route, name=real.record.name, real=real.id, twin=twin.id,
                                  ruler=ruler.id)
        self._save(report)
        threading.Thread(target=self._make, args=(report, real, twin, ruler), daemon=True, name="sim2real").start()
        return report

    def _make(self, report: P.Sim2RealReport, real: Run, twin: Run, ruler: Run) -> None:
        t0 = time.time()
        try:
            feats = Looks(self.look_model, self.root / "looks")
            lidar_gap, cells, lidar_places = lidar(real, twin, ruler, self._leave_out(real))
            look_gap, n, look_places = looks(real, twin, ruler, feats)
            report = report.model_copy(update={
                "status": "done", "lidar": lidar_gap, "lidar_cells": cells, "look": look_gap, "look_pairs": n,
                "started": [r.record.started for r in (real, twin, ruler)],
                "brightness": [brightness(r) for r in (real, twin, ruler)],
                "duration_s": [round(r.record.ended - r.record.started, 1) if r.record.ended else None
                               for r in (real, twin, ruler)],
                "distance_m": [round(r.record.distance, 1) for r in (real, twin, ruler)],
                "stops": stops(real, twin, ruler, feats),
                "places": (lidar_places[:PLACES // 2] + look_places[:PLACES // 2])})
            feats.keep()
            _log(f"{report.name}: twin {twin.id} against {real.id} (ruler {ruler.id}): lidar "
                 f"{lidar_gap.ratio}, looks {look_gap.ratio if look_gap else None}, {time.time() - t0:.0f} s")
        except Exception as e:  # noqa: BLE001  the report says so
            _log("failed:\n" + traceback.format_exc())
            report = report.model_copy(update={"status": "failed", "note": f"{type(e).__name__}: {e}"})
        finally:
            self._save(report)
            with self.lock:
                self.busy = False

    def map_png(self, report: P.Sim2RealReport, map_data) -> bytes | None:
        """The map with both ways and where they differ: lidar cells only the twin found red, only the real robot
        blue, views that look unlike purple (bigger: more unlike), stops numbered."""
        from PIL import Image, ImageDraw
        real, twin = Run.load(self.real, report.real), Run.load(self.twin, report.twin) if self.twin else None
        if real is None:
            return None
        if twin is not None:
            twin = self.onto(real, twin, twin=True)
            twin = twin if isinstance(twin, Run) else None
        if self.archive is not None and real.record.map_id:  # drawn on the map the real run ran on
            map_data = self.archive.load(real.record.map_id) or map_data
        if map_data is None:
            return None
        img = Image.open(io.BytesIO(map_data.png)).convert("RGB")
        h = img.height
        res, ox, oy = map_data.resolution, map_data.origin_x, map_data.origin_y
        scale = 3
        img = img.resize((img.width * scale, img.height * scale), Image.NEAREST)
        d = ImageDraw.Draw(img)

        def px(x, y):
            return ((x - ox) / res * scale, (h - (y - oy) / res) * scale)
        for run, colour in ((real, (40, 110, 230)), (twin, (240, 140, 30))):
            if run is not None and len(run.path) > 1:
                d.line([px(x, y) for x, y in run.path], fill=colour, width=3)
        for p in report.places:
            cx, cy = px(p.x, p.y)
            if p.kind == "look":
                r = 4 + 30 * p.size
                d.ellipse([cx - r, cy - r, cx + r, cy + r], outline=(150, 60, 200), width=3)
            else:
                r = max(4, p.size / res * scale / 2)
                d.rectangle([cx - r, cy - r, cx + r, cy + r], outline=(220, 40, 40) if p.kind == "lidar_twin"
                            else (40, 80, 230), width=3)
        for k, s in enumerate(real.record.stops):
            cx, cy = px(s.x, s.y)
            d.ellipse([cx - 9, cy - 9, cx + 9, cy + 9], fill=(30, 30, 30))
            d.text((cx - 4, cy - 7), str(k + 1), fill=(255, 255, 255))
        # only the part of the map round the way, CROP_M on every side: the office is much bigger than a route
        pts = [px(x, y) for run in (real, twin) if run is not None for x, y in run.path]
        pts += [px(p.x, p.y) for p in report.places] + [px(s.x, s.y) for s in real.record.stops]
        if pts:
            m = CROP_M / res * scale
            xs, ys = [p[0] for p in pts], [p[1] for p in pts]
            img = img.crop((max(0, int(min(xs) - m)), max(0, int(min(ys) - m)),
                            min(img.width, int(max(xs) + m)), min(img.height, int(max(ys) + m))))
        buf = io.BytesIO()
        img.save(buf, "PNG")
        return buf.getvalue()

