"""Find something or someone (docs/find.md): the robot goes from place to place, turns round at each in steps,
and asks an agent about each front camera picture whether what is sought is in view (asks.py).

Where it looks: a capture plan's turns, a patrol route's stops, or the turns laid out over an area, in order.
Looking for people, a picture without a person in it (by the robot's own detector, or the cockpit's) is not even
asked about, and with no agent listening the detector alone says. Something else needs an agent.

When it finds it: it notes the picture, where it was looking from and, with the lidar's distance along the bearing it
is seen at (the box's centre: the agent's, or the person detector's; else straight ahead), about where the thing is on
the map, and says so. With `first_only` it stops there (or goes home, `stay`: off);
otherwise it looks everywhere and lists what it found, then goes home.
"""
from __future__ import annotations

import io
import math
import re
import threading
import time
import traceback
from pathlib import Path
from typing import Callable

import numpy as np
from PIL import Image

from . import privacy
from . import protocol as P
from .adapters.base import CommandResult, RobotAdapter

TURN_W = 0.6  # rad/s, turning from heading to heading
SETTLE_S = 0.8  # standing still before a picture (the camera's frames lag)
ASK_TIMEOUT_S = 30.0
LEG_TIMEOUT_S = 180.0
AHEAD_DEG = 6.0  # the lidar's nearest return within this of the bearing it is seen at
FOV_DEFAULT = math.radians(100)  # the front camera's field of view without intrinsics
RUN_ID = re.compile(r"^\d{8}-\d{6}$")
SAY = {"found": {"en": "Found it.", "zh-TW": "找到了。", "ja": "見つけました。"},
       "none": {"en": "I could not find it.", "zh-TW": "沒有找到。", "ja": "見つかりませんでした。"}}


def _log(msg: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} find: {msg}", flush=True)


class FindStore:
    """data/find/<run id>/: run.json and the photos (people masked)."""

    def __init__(self, data_dir: Path):
        self.root = data_dir / "find"

    def dir(self, run_id: str) -> Path:
        if not RUN_ID.match(run_id):
            raise ValueError("bad run id")
        return self.root / run_id

    def save(self, run: P.FindRun) -> None:
        d = self.dir(run.id)
        d.mkdir(parents=True, exist_ok=True)
        tmp = d / "run.json.tmp"
        tmp.write_text(run.model_dump_json(indent=1), encoding="utf-8")
        tmp.replace(d / "run.json")

    def runs(self, limit: int = 30) -> list[P.FindRun]:
        if not self.root.exists():
            return []
        out = []
        for d in sorted(self.root.iterdir(), reverse=True)[:limit]:
            try:
                out.append(P.FindRun.model_validate_json((d / "run.json").read_text(encoding="utf-8")))
            except (OSError, ValueError):
                continue
        return out

    def photo(self, run_id: str, name: str) -> Path | None:
        if "/" in name or ".." in name:
            return None
        p = self.dir(run_id) / name
        return p if p.exists() else None


class Finder:
    """`places(request)`: where to look (map frame points) for a request, or a note code; `go(x, y)` drives there
    (the cockpit's own route, round zones) and `wait()` waits for it ("arrived", or how it failed); `ask` is
    asks.Asks.ask; `say(text)` speaks; `people(jpg)` the cockpit's person detector or None."""

    def __init__(self, robot: RobotAdapter, teleop, store: FindStore, places: Callable[[P.FindRequest], list | str],
                 go: Callable[[float, float], CommandResult], wait: Callable[[], str], go_home: Callable[[], CommandResult],
                 asks, people=None, say: Callable[[str], object] | None = None, halt: Callable[[], None] | None = None):
        """`halt()` stops what the robot drives now (a route, the robot's own command)."""
        self.robot, self.teleop, self.store, self.places = robot, teleop, store, places
        self.go, self.wait, self.go_home, self.asks, self.say, self.halt = go, wait, go_home, asks, say, halt
        self.people = people.twin() if people is not None and hasattr(people, "twin") else people
        self.lock = threading.Lock()
        self.live: P.FindLive | None = None
        self.run: P.FindRun | None = None
        self.stop_flag = False

    def start(self, req: P.FindRequest) -> CommandResult:
        with self.lock:
            if self.live is not None:
                return CommandResult(ok=False, detail="find_running")
        if req.kind == "thing" and not self.asks.answerable:
            return CommandResult(ok=False, detail="no_agent")
        where = self.places(req)
        if isinstance(where, str):
            return CommandResult(ok=False, detail=where)
        if not where:
            return CommandResult(ok=False, detail="find_nowhere")
        now = time.time()
        run = P.FindRun(id=time.strftime("%Y%m%d-%H%M%S", time.localtime(now)), request=req, started=now,
                        outcome="running", places=len(where))
        with self.lock:
            self.stop_flag, self.run = False, run
            self.live = P.FindLive(run=run.id, what=req.what, phase="going", place=0, places=len(where), found=[])
        self.store.save(run)
        threading.Thread(target=self._go, args=(run, where), daemon=True, name="find").start()
        _log(f"looking for {req.what!r} ({req.kind}) at {len(where)} places")
        return CommandResult(ok=True)

    def stop(self) -> None:
        """Ends it where the robot is: the drive to the next place stops too."""
        if self.live is not None:
            self.stop_flag = True
            self.teleop.stop_spin()
            if self.halt is not None:
                self.halt()

    def state(self) -> P.FindLive | None:
        with self.lock:
            return self.live

    # ---------- the run ----------
    def _go(self, run: P.FindRun, where: list[tuple[float, float]]) -> None:
        req, outcome, stay = run.request, "done", False
        try:
            for i, (x, y) in enumerate(where):
                if self.stop_flag:
                    outcome = "stopped"
                    break
                self._phase("going", i)
                r = self.go(x, y)
                how = self.wait() if r.ok else "failed"
                if self.stop_flag:
                    outcome = "stopped"
                    break
                if how != "arrived":
                    _log(f"could not get to place {i + 1} ({x:.2f}, {y:.2f}): {r.detail or how}")
                    continue
                self._phase("looking", i)
                hit = self._look_round(run, i, req)
                if hit == "stopped":
                    outcome = "stopped"
                    break
                if hit and req.first_only:
                    outcome, stay = "found", req.stay
                    break
            if outcome == "done" and self.run.found:
                outcome = "found"
        except Exception:  # noqa: BLE001  a bug must not leave the run marked running
            _log("failed:\n" + traceback.format_exc())
            outcome = "failed"
        finally:
            self.teleop.stop_spin()
        if self.say is not None:
            self._say("found" if self.run.found else "none", req.lang)
        if outcome != "stopped" and not stay:
            self._phase("returning", run.places)
            if self.go_home().ok:
                self.wait()
        with self.lock:
            self.run = self.run.model_copy(update={"ended": time.time(), "outcome": outcome})
            done = self.run
            self.live = None
        self.store.save(done)
        _log(f"ended: {outcome}, {len(done.found)} found")

    def _look_round(self, run: P.FindRun, i: int, req: P.FindRequest) -> bool | str:
        """Turn round in `headings` steps, asking at each. True when something was found here."""
        step = math.tau / req.headings
        found = False
        for k in range(req.headings):
            if self.stop_flag:
                return "stopped"
            if k:
                if not self.teleop.start_spin(TURN_W, step):
                    return "stopped"
                while self.teleop.spin_status()[0]:
                    time.sleep(0.05)
                if self.teleop.spin_status()[2] in ("spin_cancelled", "spin_estop"):
                    return "stopped"
            time.sleep(SETTLE_S)
            hit = self._picture(run, i, k, req)
            if hit:
                found = True
                if req.first_only:
                    return True
        return found

    def _picture(self, run: P.FindRun, i: int, k: int, req: P.FindRequest) -> bool:
        t, jpg = self.robot.get("front")
        _, pose = self.robot.get("pose")
        if jpg is None or time.time() - t > 1.5 or pose is None:
            return False
        boxes = self._people_in(jpg)
        if req.kind == "person" and not boxes:
            return False  # nobody in this picture: not worth a question
        ans = None
        if self.asks.answerable:
            ans = self.asks.ask("find", req.question or f"Is there {req.what} in this picture?", jpg, "front",
                                tuple(pose), {"find": run.id, "place": i, "heading": k}, ASK_TIMEOUT_S)
            if ans is None or ans.answer != "yes":
                return False
        elif req.kind != "person":
            return False
        name = f"{i + 1:02d}-{k + 1:02d}-front.jpg"
        d = self.store.dir(run.id)
        d.mkdir(parents=True, exist_ok=True)
        (d / name).write_bytes(privacy.mask(jpg, boxes) if boxes else jpg)
        box = ans.box if ans is not None and ans.box else (max(boxes, key=lambda b: b[2] * b[3]) if boxes else None)
        at = self._seen_at(pose, jpg, box)
        hit = P.FindHit(at=time.time(), photo=name, x=at[0] if at else None, y=at[1] if at else None,
                        from_x=round(pose[0], 2), from_y=round(pose[1], 2), heading=round(pose[2], 3),
                        note=ans.note if ans else "person detected", by=ans.by if ans else "detector")
        with self.lock:
            self.run = self.run.model_copy(update={"found": [*self.run.found, hit]})
            self.live = self.live.model_copy(update={"found": [*self.live.found, hit]}) if self.live else None
            snapshot = self.run
        self.store.save(snapshot)
        _log(f"found at place {i + 1}, heading {k + 1}: {hit.note}")
        return True

    def _people_in(self, jpg: bytes) -> list:
        _, det = self.robot.get("detection")
        boxes = [(d["x"], d["y"], d["w"], d["h"]) for d in det or [] if d["label"] == "person" and d["camera"] == "front"]
        if not boxes and self.people is not None:
            try:
                boxes = list(self.people(jpg))
            except Exception:  # noqa: BLE001
                boxes = []
        return boxes

    def _bearing(self, jpg: bytes, box) -> float:
        """Where in the picture `box` is, as a bearing from the robot's heading (left positive); 0 without one."""
        if not box:
            return 0.0
        info = None
        try:
            info = self.robot.camera_info("front")
        except Exception:  # noqa: BLE001
            pass
        width = info.width if info and info.width else Image.open(io.BytesIO(jpg)).width
        fx = info.K[0] if info and info.K and info.K[0] > 0 else width / (2 * math.tan(FOV_DEFAULT / 2))
        yaw = next((c.yaw for c in self.robot.cameras if c.id == "front"), 0.0)
        return yaw - math.atan((box[0] + box[2] / 2 - width / 2) / fx)

    def _seen_at(self, pose, jpg: bytes, box) -> tuple[float, float] | None:
        """About where what was seen stands: the lidar's nearest return within AHEAD_DEG of its bearing."""
        _, pts = self.robot.get("scan")
        if pts is None or not len(pts):
            return None
        bearing = self._bearing(jpg, box)
        pts = np.asarray(pts, dtype=float)
        off = np.degrees(np.angle(np.exp(1j * (np.arctan2(pts[:, 1], pts[:, 0]) - bearing))))
        near = pts[(np.abs(off) <= AHEAD_DEG) & (np.hypot(pts[:, 0], pts[:, 1]) > 0.2)]
        if not len(near):
            return None
        d = float(np.min(np.hypot(near[:, 0], near[:, 1])))
        x, y, yaw = pose
        return round(x + d * math.cos(yaw + bearing), 2), round(y + d * math.sin(yaw + bearing), 2)

    def _phase(self, phase: str, i: int) -> None:
        with self.lock:
            if self.live is not None:
                self.live = self.live.model_copy(update={"phase": phase, "place": i})

    def _say(self, what: str, lang: str) -> None:
        text = SAY[what].get(lang, SAY[what]["en"])
        threading.Thread(target=lambda: self.say(text), daemon=True).start()

