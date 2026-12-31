"""Several robots in one cockpit (docs/fleet.md).

Each robot keeps the whole cockpit of its own, its page at /r/<id>/, as when it is the only one; they share who may
sign in, the models, the notifications and the tunnel (server.Shared). The fleet page at / shows them together on
one map, the reference robot's, the others' maps set onto it by hand. A task is a place to go and what to do
there: given to a robot by name, or to the nearest idle one, and queued while none can take it. It runs as a plan
(assistant.py) on that robot, so its own page shows it and the same stops end it. There is no traffic control: each
robot avoids the others as it avoids anything, and two that stand stuck next to each other are told.
"""
from __future__ import annotations

import dataclasses
import asyncio
import json
import math
import threading
import time
import uuid
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse
from starlette.routing import Mount

from . import protocol as P
from .config import Config, RobotEntry
from .files import write_text
from .server import Cockpit, FromProxy, Shared, asking, create_app, page_and_sign_in

TICK_S = 1.0
CLOSE_M = 1.2  # two robots nearer than this, centre to centre...
STUCK_S = 30.0  # ...that have not moved in this long, though both have somewhere to go, are told
STOP_WAIT_S = 3.0  # stopping them all: one not stopped by then is told as failed (its thread goes on trying)
MOVED_M = 0.05
KEEP_ENDED = 20  # tasks that ended, kept to show
ONLINE_S = 15.0  # a robot that has said nothing of its state in this long is offline


def robot_config(cfg: Config, entry: RobotEntry) -> Config:
    """One robot's settings: the cockpit's, with its own adapter and its own data folder."""
    return dataclasses.replace(cfg, data_dir=cfg.data_dir / "robots" / entry.id, adapter=entry.adapter,
                               adapter_options=dict(entry.options), robot_name=entry.name,
                               robot_restarts=entry.restarts, robots=[])


def to_ref(a: P.FleetAlign, x: float, y: float, yaw: float = 0.0) -> tuple[float, float, float]:
    """A pose on a robot's own map, on the reference map."""
    c, s = math.cos(a.theta), math.sin(a.theta)
    return a.x + c * x - s * y, a.y + s * x + c * y, _wrap(yaw + a.theta)


def from_ref(a: P.FleetAlign, x: float, y: float, yaw: float = 0.0) -> tuple[float, float, float]:
    """A pose on the reference map, on a robot's own map."""
    c, s = math.cos(a.theta), math.sin(a.theta)
    dx, dy = x - a.x, y - a.y
    return c * dx + s * dy, -s * dx + c * dy, _wrap(yaw - a.theta)


def _wrap(a: float) -> float:
    return math.atan2(math.sin(a), math.cos(a))


class AlignStore:
    """Where each robot's map sits on the reference map (fleet.json in the cockpit's data folder)."""

    def __init__(self, data_dir: Path):
        self.path = data_dir / "fleet.json"
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8")).get("align", {})
            self.align = {k: P.FleetAlign.model_validate(v) for k, v in raw.items()}
        except (OSError, ValueError):
            self.align = {}

    def get(self, rid: str) -> P.FleetAlign:
        return self.align.get(rid) or P.FleetAlign()

    def set(self, rid: str, a: P.FleetAlign) -> None:
        self.align[rid] = a
        write_text(self.path, json.dumps({"align": {k: v.model_dump() for k, v in self.align.items()}}, indent=1))


class Fleet:
    def __init__(self, cfg: Config, cockpits: dict[str, Cockpit], shared: Shared):
        """`cockpits`: each robot's, in the order of the config file; the first one's map is the reference."""
        self.cfg, self.cockpits, self.shared = cfg, cockpits, shared
        self.reference = next(iter(cockpits))
        self.aligns = AlignStore(cfg.data_dir)
        self.tasks: list[P.FleetTask] = []
        self.lock = threading.Lock()
        self.dispatching = threading.RLock()  # one dispatch at a time: a task given twice would run on two robots
        self.moved: dict[str, tuple[float, float, float]] = {}  # robot -> (when it last moved, x, y), reference map
        self.warnings: dict[tuple[str, str], P.FleetWarning] = {}
        self.told: set[tuple[str, str]] = set()
        self.closed = threading.Event()
        for rid, ck in cockpits.items():  # a task ends with its plan, however that ends
            ck.assistant.ended = (lambda rid, own: lambda page: (own(page), self._ended(rid, page)))(rid, ck.assistant.ended)

    def start(self) -> None:
        for ck in self.cockpits.values():
            ck.start()
        if self.shared.tunnel is not None:
            self.shared.tunnel.start()
        threading.Thread(target=self._loop, daemon=True, name="fleet").start()

    def close(self) -> None:
        self.closed.set()
        for ck in self.cockpits.values():
            ck.close()
        if self.shared.tunnel is not None:
            self.shared.tunnel.close()

    # ---------- what the page shows ----------
    def align(self, rid: str) -> P.FleetAlign:
        return P.FleetAlign() if rid == self.reference else self.aligns.get(rid)

    def pose(self, rid: str) -> tuple[float, float, float] | None:
        """Where the robot stands, on the reference map; None when it does not say."""
        p = self.cockpits[rid]._pose()
        return to_ref(self.align(rid), *p) if p is not None else None

    def robot(self, rid: str) -> P.FleetRobot:
        ck = self.cockpits[rid]
        t, status = ck.robot.get("status")
        online = status is not None and time.time() - t < ONLINE_S
        battery = status["battery"] if status else None
        pose = self.pose(rid)
        task = next((k.id for k in self.tasks if k.state == "running" and k.robot == rid), "")
        state, busy = self._state(ck, online, battery, task)
        return P.FleetRobot(id=rid, name=ck.cfg.robot_name or rid, online=online, battery=battery, state=state, busy=busy,
                            pose=tuple(round(v, 3) for v in pose) if pose else None, task=task,
                            reference=rid == self.reference,
                            camera=next((c.id for c in ck.robot.cameras if c.role == "front"), ""), at_rest=ck.robot.at_rest())

    def _state(self, ck: Cockpit, online: bool, battery: int | None, task: str) -> tuple[str, str]:
        if not online:
            return "offline", ""
        if ck.teleop.estop is not None:
            return "estop", ""
        if task:
            return "task", ""
        live = ck.assistant.live
        if live is not None and live.state == "running":
            return "busy", "assistant_running"
        if code := ck.busy_with():
            return "busy", code
        if ck.route.progress is not None or ck.shelf_mover.shelf is not None or ck.cute.playing \
                or (ck.sentry.live is not None and ck.sentry.live.phase != "paused"):
            return "busy", "command_running"
        owner = ck.teleop.state().owner
        if owner:
            return "driven", ck.names.get(owner, "")
        if battery is not None and battery <= ck.cfg.autohome_battery:
            return "low_battery", ""
        return "idle", ""

    def state(self) -> P.FleetState:
        with self.lock:
            live = [k for k in self.tasks if k.state in ("queued", "running")]
            ended = [k for k in self.tasks if k.state not in ("queued", "running")][-KEEP_ENDED:][::-1]
            warnings = list(self.warnings.values())
        ref = self.cockpits[self.reference]
        return P.FleetState(reference=self.reference, robots=[self.robot(r) for r in self.cockpits],
                            tasks=live + ended, warnings=warnings,
                            align={r: self.align(r) for r in self.cockpits if r != self.reference},
                            places=[P.FleetPlace(name=p.name, x=p.x, y=p.y, theta=p.theta) for p in ref.places
                                    if p.id != "home"])

    # ---------- tasks ----------
    def add(self, new: P.FleetTaskNew, by: str) -> P.FleetTask:
        if new.robot is not None and new.robot not in self.cockpits:
            raise KeyError(new.robot)
        task = P.FleetTask(id=uuid.uuid4().hex[:8], goal=new.goal, asked=new.robot, robot=None, then=new.then,
                           state="queued", by=by, at=round(time.time(), 3))
        with self.lock:
            self.tasks.append(task)
        self._dispatch()
        return self.find(task.id) or task

    def find(self, tid: str) -> P.FleetTask | None:
        with self.lock:
            return next((k for k in self.tasks if k.id == tid), None)

    def cancel(self, tid: str) -> bool:
        """A queued task is taken off the queue; a running one is stopped where the robot is."""
        task = self.find(tid)
        if task is None or task.state not in ("queued", "running"):
            return False
        with self.lock:
            if task.state == "queued" and (now := next(k for k in self.tasks if k.id == tid)).state == "queued":
                self.tasks = [now.model_copy(update={"state": "cancelled", "why": "cancelled"}) if k.id == tid else k for k in self.tasks]
                return True
            task = next(k for k in self.tasks if k.id == tid)  # it set off meanwhile
        if task.state != "running":  # over meanwhile: what its robot does now is somebody else's
            return False
        if task.robot is not None:
            ck = self.cockpits[task.robot]
            ck.assistant.stop("cancelled")
            ck.route.cancel()
            ck.robot.cancel()
        return True

    def stop_all(self, by: str) -> list[str]:
        """The emergency stop of every robot at once, one that hangs not holding up the rest; those that failed. Each
        is released on its own page: somebody looks at each before it moves again."""
        failed = []

        def stop(rid: str, ck: Cockpit) -> None:
            try:
                ck.handle(f"fleet:{by}", P.EStopMsg(t="estop"))
            except Exception as e:  # noqa: BLE001  the others are stopped whatever happens to this one
                failed.append(rid)
                print(f"fleet: {rid} was not stopped: {type(e).__name__}: {e}", flush=True)

        threads = {rid: threading.Thread(target=stop, args=(rid, ck), daemon=True) for rid, ck in self.cockpits.items()}
        for t in threads.values():
            t.start()
        end = time.monotonic() + STOP_WAIT_S
        for t in threads.values():
            t.join(max(0.0, end - time.monotonic()))
        return [rid for rid, t in threads.items() if rid in failed or t.is_alive()]

    def _set(self, tid: str, **change) -> None:
        with self.lock:
            self.tasks = [k.model_copy(update=change) if k.id == tid else k for k in self.tasks]
            ended = [k for k in self.tasks if k.state not in ("queued", "running")]
            if len(ended) > KEEP_ENDED:
                drop = {k.id for k in ended[:-KEEP_ENDED]}
                self.tasks = [k for k in self.tasks if k.id not in drop]

    def _ended(self, rid: str, page: str) -> None:
        """A plan on robot `rid` is over: if it was a task's, the task is too."""
        if not page.startswith("fleet:"):
            return
        live = self.cockpits[rid].assistant.live
        if live is None:
            return
        if live.state == "done":
            self._set(page[6:], state="done")
        elif live.state == "stopped" and live.why == "cancelled":
            self._set(page[6:], state="cancelled", why="cancelled")
        else:
            self._set(page[6:], state="failed", why=live.why or live.state)
        self._dispatch()

    def _dispatch(self) -> None:
        """Start what is queued, oldest first, on the robot it asks for or the nearest idle one."""
        with self.dispatching:
            with self.lock:
                queued = [k for k in self.tasks if k.state == "queued"]
            for task in queued:
                idle = [r for r in self.cockpits if self.robot(r).state == "idle"]
                if task.asked is not None:
                    rid = task.asked if task.asked in idle else None
                else:
                    rid = self.nearest(idle, task.goal)
                if rid is not None:
                    self._start(task, rid)

    def nearest(self, robots: list[str], goal: P.FleetGoal) -> str | None:
        """Of `robots`, the one with the shortest way to `goal`, along its own map; one with no way there is left out."""
        best, best_m = None, math.inf
        for rid in robots:
            ck = self.cockpits[rid]
            x, y, _ = from_ref(self.align(rid), goal.x, goal.y)
            m = self._way_m(ck, x, y)
            if m is not None and m < best_m:
                best, best_m = rid, m
        return best

    def _way_m(self, ck: Cockpit, x: float, y: float) -> float | None:
        p = ck._pose()
        if p is None:
            return None
        if ck.map is None:
            return math.hypot(x - p[0], y - p[1])  # no map to plan on: as the crow flies
        route = ck.plan(x, y, True)
        if route is None:
            return None
        pts = [(p[0], p[1]), *[tuple(q) for q in route.points]]
        return sum(math.dist(a, b) for a, b in zip(pts, pts[1:]))

    def _start(self, task: P.FleetTask, rid: str) -> None:
        ck = self.cockpits[rid]
        page = f"fleet:{task.id}"
        if not ck.teleop.take(page):
            return
        x, y, yaw = from_ref(self.align(rid), task.goal.x, task.goal.y, task.goal.yaw or 0.0)
        steps = [P.AssistantStep(do="point", x=round(x, 3), y=round(y, 3),
                                 yaw=round(yaw, 3) if task.goal.yaw is not None else None, name=task.goal.name)]
        if task.then != "stay":
            steps.append(P.AssistantStep(do=task.then))
        with self.lock:  # taken off the queue while the way was planned: it stays off
            if not any(k.id == task.id and k.state == "queued" for k in self.tasks):
                ck.teleop.drop(page)
                return
            self.tasks = [k.model_copy(update={"state": "running", "robot": rid}) if k.id == task.id else k for k in self.tasks]
        if not ck.assistant.run(page, steps, task.by):
            ck.teleop.drop(page)
            self._set(task.id, state="queued", robot=None)

    # ---------- the watch ----------
    def _loop(self) -> None:
        while not self.closed.wait(TICK_S):
            try:
                self._watch()
                self._dispatch()
            except Exception as e:  # noqa: BLE001  the watch must go on
                print(f"fleet: {type(e).__name__}: {e}", flush=True)

    def _watch(self, now: float | None = None) -> None:
        """Two robots close together, neither moving, both with somewhere to go: told once, until they part."""
        now = time.time() if now is None else now
        where = {}
        for rid in self.cockpits:
            p = self.pose(rid)
            if p is None:
                continue
            last = self.moved.get(rid)
            if last is None or math.hypot(p[0] - last[1], p[1] - last[2]) > MOVED_M:
                self.moved[rid] = last = (now, p[0], p[1])
            where[rid] = p
        going = {r for r in where if self._going(r)}
        found = {}
        rids = sorted(where)
        for i, a in enumerate(rids):
            for b in rids[i + 1:]:
                m = math.dist(where[a][:2], where[b][:2])
                if m >= CLOSE_M or not {a, b} <= going:
                    continue
                since = max(self.moved[a][0], self.moved[b][0])
                if now - since >= STUCK_S:
                    found[(a, b)] = P.FleetWarning(robots=(a, b), distance=round(m, 2), since=round(since, 3))
        for pair, w in found.items():
            if pair not in self.told:
                self.told.add(pair)
                names = [self.cockpits[r].cfg.robot_name or r for r in pair]
                self.cockpits[self.reference].alerts.stuck_together(names[0], names[1], w.distance, int(now - w.since))
        self.told &= set(found)
        with self.lock:
            self.warnings = found

    def _going(self, rid: str) -> bool:
        """It has somewhere to go: a route, a task or a mode that drives it."""
        ck = self.cockpits[rid]
        live = ck.assistant.live
        return ck.route.progress is not None or (live is not None and live.state == "running") or ck.busy_with() is not None


def create_fleet_app(fleet: Fleet) -> FastAPI:
    """The fleet page and its data at /, and each robot's own app at /r/<id>/."""
    app = FastAPI(title="AMR Cockpit", docs_url=None, redoc_url=None, openapi_url=None)
    auth = fleet.shared.auth
    page_and_sign_in(app, auth, fleet.cfg.web_dir, fleet_page=True)

    def by(request: Request) -> str:
        w = asking(auth, request)
        return w.name if w else ""

    @app.get("/api/fleet")
    async def fleet_state() -> P.FleetState:
        return await asyncio.to_thread(fleet.state)

    @app.post("/api/fleet/estop")
    async def stop_all(request: Request):
        failed = await asyncio.to_thread(fleet.stop_all, by(request))
        return {"failed": [fleet.cockpits[r].cfg.robot_name or r for r in failed]}

    @app.post("/api/fleet/tasks")
    async def add_task(body: P.FleetTaskNew, request: Request) -> P.FleetTask:
        try:
            return await asyncio.to_thread(fleet.add, body, by(request))  # it plans ways: the others' messages do not wait for that
        except KeyError:
            return JSONResponse({"detail": "no such robot"}, status_code=404)

    @app.delete("/api/fleet/tasks/{tid}")
    async def cancel_task(tid: str):
        if not await asyncio.to_thread(fleet.cancel, tid):
            return JSONResponse({"detail": "not queued or running"}, status_code=404)
        return {"ok": True}

    @app.put("/api/fleet/align/{rid}")
    async def set_align(rid: str, body: P.FleetAlign):
        if rid not in fleet.cockpits or rid == fleet.reference:
            return JSONResponse({"detail": "not a robot that is aligned"}, status_code=404)
        fleet.aligns.set(rid, body)
        return body

    for rid, ck in fleet.cockpits.items():
        app.get(f"/r/{rid}", include_in_schema=False)(  # its page's addresses are relative: it needs the slash
            lambda rid=rid: RedirectResponse(f"/r/{rid}/", status_code=307))
        app.router.routes.append(Mount(f"/r/{rid}", app=create_app(ck)))
    from .server import LimitBody
    app.add_middleware(LimitBody)
    app.add_middleware(FromProxy)  # this app's own pages and data go by who asks too
    return app
