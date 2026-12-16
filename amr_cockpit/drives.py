"""Recording manual drives, to replay them afterwards (docs/drive-records.md).

A drive is recorded on its own: it starts when whoever holds control presses a drive key, and ends when they let
control go or have not touched a key for IDLE_S (the quiet end is cut to TAIL_S after the last key). On one timeline:

- Five times a second (SAMPLE_S): where the robot was, the keys held and how far a stick was pushed, the top speed
  set, what the robot was sent after the safety limits and why it was held back, and the emergency stop.
- Every camera twice a second (FRAME_S), people masked like every stored photo (privacy.py).
- What anyone did meanwhile: commands sent from any page, the emergency stop, taking and letting go of control.

Kept KEEP_DAYS days, and the oldest go first once they take more than MAX_BYTES; a drive marked to keep stays.
data/drives/<id>/: drive.json (all of it), summary.json (the list's line) and the frames.
"""
from __future__ import annotations

import math
import queue
import re
import shutil
import threading
import time
from pathlib import Path
from typing import Callable

from . import protocol as P

SAMPLE_S = 0.2
FRAME_S = 0.5
FRESH_S = 1.0  # a camera frame older than this is not taken
KEY_TIMEOUT = 0.3  # as teleop.py: keys not re-sent this long count as released
IDLE_S = 120.0
TAIL_S = 10.0
SAVE_S = 5.0  # drive.json written this often while recording, so a restart loses little
KEEP_DAYS = 30
MAX_BYTES = 5 * 1024 ** 3
QUEUE_MAX = 40  # frames waiting to be masked and written; more are dropped
NOT_EVENTS = {"keys", "speed", "ping", "tof"}  # sent many times a second, or only about the page: in the samples
SAFE = re.compile(r"^\d{8}-\d{6}(-\d{1,2})?$")
NAME = re.compile(r"^[A-Za-z0-9_]{1,40}-\d{1,6}\.jpg$")
KEYS = (("up", "u"), ("down", "d"), ("left", "l"), ("right", "r"))


def _log(msg: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} drives: {msg}", flush=True)


def _folder_size(folder: Path) -> int:
    return sum(f.stat().st_size for f in folder.iterdir() if f.is_file()) if folder.is_dir() else 0


class DriveStore:
    def __init__(self, data_dir: Path):
        self.dir = Path(data_dir) / "drives"

    def new_id(self, started: float) -> str:
        base = time.strftime("%Y%m%d-%H%M%S", time.localtime(started))
        sid, n = base, 1
        while (self.dir / sid).exists():
            n += 1
            sid = f"{base}-{n}"
        return sid

    def save(self, rec: P.DriveRecord) -> None:
        folder = self.dir / rec.id
        folder.mkdir(parents=True, exist_ok=True)
        for name, text in (("drive.json", rec.model_dump_json()),
                           ("summary.json", P.DriveSummary(**rec.model_dump(include=set(P.DriveSummary.model_fields)))
                            .model_dump_json())):
            tmp = folder / f"{name}.tmp"
            tmp.write_text(text, encoding="utf-8")
            tmp.replace(folder / name)

    def record(self, rid: str) -> P.DriveRecord | None:
        if not SAFE.fullmatch(rid):
            return None
        try:
            return P.DriveRecord.model_validate_json((self.dir / rid / "drive.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def summary(self, rid: str) -> P.DriveSummary | None:
        try:
            return P.DriveSummary.model_validate_json((self.dir / rid / "summary.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def summaries(self) -> list[P.DriveSummary]:
        """The latest first."""
        out = []
        for folder in sorted(self.dir.iterdir(), reverse=True) if self.dir.is_dir() else []:
            if SAFE.fullmatch(folder.name) and (s := self.summary(folder.name)) is not None:
                out.append(s)
        return out

    def save_photo(self, rid: str, name: str, jpg: bytes) -> None:
        folder = self.dir / rid
        folder.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(jpg)

    def photo(self, rid: str, name: str) -> Path | None:
        if not SAFE.fullmatch(rid) or not NAME.fullmatch(name):
            return None
        path = self.dir / rid / name
        return path if path.is_file() else None

    def set_keep(self, rid: str, keep: bool) -> P.DriveSummary | None:
        rec = self.record(rid)
        if rec is None:
            return None
        rec.keep = keep
        self.save(rec)
        return self.summary(rid)

    def delete(self, rid: str) -> bool:
        if not SAFE.fullmatch(rid) or not (self.dir / rid).is_dir():
            return False
        shutil.rmtree(self.dir / rid, ignore_errors=True)
        return True

    def used(self) -> int:
        return sum(s.size for s in self.summaries())

    def close_unfinished(self) -> None:
        """Drives the server stopped in the middle of (a restart): ended at their last sample."""
        for s in self.summaries():
            if s.ended is None and (rec := self.record(s.id)) is not None:
                rec.ended = rec.samples[-1].t if rec.samples else rec.started
                rec.frame_list = [f for f in rec.frame_list if (self.dir / rec.id / f.photo).is_file()]
                _sum_up(rec, _folder_size(self.dir / rec.id))
                self.save(rec)

    def prune(self, now: float | None = None, live: str | None = None) -> None:
        """Past KEEP_DAYS, and the oldest while all of them take more than MAX_BYTES; never a kept or the live one."""
        now = time.time() if now is None else now
        left = []
        for s in self.summaries():
            if s.keep or s.id == live:
                left.append(s)
            elif now - s.started > KEEP_DAYS * 86400:
                self.delete(s.id)
            else:
                left.append(s)
        used = sum(s.size for s in left)
        for s in reversed(left):  # oldest first
            if used <= MAX_BYTES:
                break
            if not s.keep and s.id != live:
                self.delete(s.id)
                used -= s.size


def _sum_up(rec: P.DriveRecord, size: int) -> None:
    """The summary's counts, from the record itself."""
    dist, last = 0.0, None
    for s in rec.samples:
        if s.pose is not None:
            if last is not None:
                dist += math.hypot(s.pose[0] - last[0], s.pose[1] - last[1])
            last = s.pose
    held, was = 0, False
    for s in rec.samples:
        now = not s.estop and (s.note is not None or s.scale < 1.0)  # the emergency stop is counted apart
        held += now and not was
        was = now
    rec.distance = round(dist, 2)
    rec.frames = len(rec.frame_list)
    rec.events = len(rec.event_list)
    rec.estops = sum(1 for e in rec.event_list if e.kind == "estop")
    rec.held = held
    rec.size = size


class DriveRecorder:
    """Watches manual driving (teleop.py) and records each drive. `names` gives a page's account name, `mask` masks
    the people in a camera's frame, `map_id` the map the robot is on."""

    def __init__(self, robot, teleop, store: DriveStore, names: Callable[[str], str],
                 map_id: Callable[[], str | None], mask: Callable[[str, bytes], bytes]):
        self.robot, self.teleop, self.store = robot, teleop, store
        self.names, self.map_id, self.mask = names, map_id, mask
        self.lock = threading.Lock()
        self.frame_lock = threading.Lock()  # the frames' writer adds to the list under this one alone
        self.rec: P.DriveRecord | None = None
        self.owner: str | None = None
        self.last_input = self.saved_at = 0.0
        self.last_frame: dict[str, tuple[float, float]] = {}  # camera -> (next one due, last frame time)
        self.n = 0
        self.frames: queue.Queue = queue.Queue(maxsize=QUEUE_MAX)
        self.writer: threading.Thread | None = None
        self.closed = threading.Event()

    def start(self) -> None:
        self.store.close_unfinished()
        self.store.prune()
        self.writer = threading.Thread(target=self._write_loop, daemon=True, name="drive-frames")
        self.writer.start()
        threading.Thread(target=self._loop, daemon=True, name="drives").start()

    def close(self) -> None:
        self.closed.set()
        with self.lock:
            if self.rec is not None:  # the server stops: the drive ends where it was last seen
                self._end(self.rec.samples[-1].t if self.rec.samples else time.time())

    def live(self) -> P.DriveLive | None:
        rec = self.rec
        return P.DriveLive(id=rec.id, started=rec.started, frames=len(rec.frame_list)) if rec is not None else None

    def event(self, client: str, kind: str, reply=None) -> None:
        """A message from a page: kept on the drive's timeline, if one is recorded and it is more than keys."""
        if kind in NOT_EVENTS or self.rec is None:
            return
        ok = getattr(reply, "ok", True)
        err = getattr(reply, "error", None)
        note = err.note.code if err is not None and err.note is not None else None
        with self.lock:
            if self.rec is not None:
                self.rec.event_list.append(P.DriveEvent(t=round(time.time(), 2), kind=kind, by=self.names(client),
                                                        driver=client == self.owner, ok=bool(ok), note=note))

    # ---------- the loop ----------
    def _loop(self) -> None:
        while not self.closed.wait(SAMPLE_S):
            try:
                self.tick(time.time())
            except Exception as e:  # noqa: BLE001  a bad reading must not end the recording for good
                _log(f"tick failed: {type(e).__name__}: {e}")

    def tick(self, now: float) -> None:
        t = self.teleop
        owner = t.owner
        keys = t.keys if now - t.keys_at < KEY_TIMEOUT else {}
        held = "".join(c for k, c in KEYS if keys.get(k))
        with self.lock:
            if self.rec is not None and (owner != self.owner or now - self.last_input > IDLE_S):
                self._end(now)
            if self.rec is None:
                if owner is None or not held:
                    return
                self._begin(owner, now)
            if held:
                self.last_input = now
            self._sample(now, held)
            self._grab(now)
            if now - self.saved_at >= SAVE_S:
                self.saved_at = now
                with self.frame_lock:
                    snap = self.rec.model_copy(update={"frame_list": list(self.rec.frame_list)})
                self.store.save(snap)

    def _begin(self, owner: str, now: float) -> None:
        cams = [c.id for c in self.robot.cameras]
        rid = self.store.new_id(now)
        self.rec = P.DriveRecord(id=rid, started=round(now, 2), by=self.names(owner), map_id=self.map_id(),
                                 cameras=cams)
        self.owner, self.last_input, self.saved_at, self.n = owner, now, now, 0
        self.last_frame = {}
        self.store.save(self.rec)
        _log(f"recording {rid} ({self.rec.by or owner})")

    def _sample(self, now: float, held: str) -> None:
        t = self.teleop
        st = t.state()
        _, pose = self.robot.get("pose")
        _, odom = self.robot.get("odom")
        push = (1.0, 1.0) if not held else tuple(round(a, 2) for a in t.amount)
        self.rec.samples.append(P.DriveSample(
            t=round(now, 2), pose=tuple(round(float(v), 3) for v in pose) if pose is not None else None,
            keys=held, push=push, top=(round(st.max_v, 3), round(st.max_w, 3)), sent=st.sent,
            odom=(round(odom["v"], 3), round(odom["w"], 3)) if odom else None, scale=round(st.scale, 2),
            note=st.note.code if st.note else None, estop=t.estop is not None))

    def _grab(self, now: float) -> None:
        for cam in self.rec.cameras:
            taken, jpg = self.robot.get(cam)
            if jpg is None or now - taken > FRESH_S:
                continue
            last = self.last_frame.get(cam)  # (when the next one is due, the last one's frame time)
            if last is not None and (now < last[0] - 1e-6 or taken == last[1]):
                continue
            # due FRAME_S after the last was due, not after it came: ticks every SAMPLE_S still make two a second
            due = now + FRAME_S if last is None else max(last[0] + FRAME_S, now)
            self.last_frame[cam] = (due, taken)
            self.n += 1
            frame = P.DriveFrame(t=round(taken, 2), camera=cam, photo=f"{cam}-{self.n}.jpg")
            if self.writer is None:  # not started (tests): written here
                self._write(self.rec, frame, jpg)
                continue
            try:
                self.frames.put_nowait((self.rec, frame, jpg))
            except queue.Full:
                pass  # masking falls behind: this frame is left out

    def _write_loop(self) -> None:
        while True:
            rec, frame, jpg = self.frames.get()
            try:
                self._write(rec, frame, jpg)
            except Exception as e:  # noqa: BLE001
                _log(f"frame not written: {type(e).__name__}: {e}")
            finally:
                self.frames.task_done()

    def _write(self, rec: P.DriveRecord, frame: P.DriveFrame, jpg: bytes) -> None:
        self.store.save_photo(rec.id, frame.photo, self.mask(frame.camera, jpg))
        with self.frame_lock:
            rec.frame_list.append(frame)

    def _end(self, now: float) -> None:
        rec, self.rec, self.owner = self.rec, None, None
        if self.writer is not None:
            self.frames.join()  # the frames still waiting, before the end is cut
        cut = min(now, self.last_input + TAIL_S)
        rec.ended = round(cut, 2)
        rec.samples = [s for s in rec.samples if s.t <= cut]
        rec.event_list = [e for e in rec.event_list if e.t <= cut]
        with self.frame_lock:
            gone = [f for f in rec.frame_list if f.t > cut]
        with self.frame_lock:
            rec.frame_list = sorted((f for f in rec.frame_list if f.t <= cut), key=lambda f: f.t)
        for f in gone:
            (self.store.dir / rec.id / f.photo).unlink(missing_ok=True)
        _sum_up(rec, _folder_size(self.store.dir / rec.id))
        self.store.save(rec)
        _log(f"recorded {rec.id}: {rec.ended - rec.started:.0f} s, {rec.frames} frames, {rec.distance} m")
        self.store.prune()

