"""Scheduled patrols: each route starts at its times, on its days, except the dates it skips.

Every scheduled time ("slot") is handled once and leaves a record: the run itself, or why it did not run.
- To leave, the robot needs: no other patrol running, nobody driving (a minute of quiet), no emergency stop,
  nothing docked to it, no robot error, and at least 30 % battery. Battery waits up to 30 minutes for
  charging; the rest wait up to 5 minutes. After that the slot is recorded as skipped, with the reason.
- A slot that passed while the server was down is recorded as missed, never run late.
- A route whose trial run no longer matches (its stops, the keep-out zones or the robot's saved places changed)
  has its schedule switched off, with a record saying a new trial run is needed.

Times are the server's local time.
"""
from __future__ import annotations

import json
import threading
import time
import traceback
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable

from .adapters.base import CommandResult
from .patrol import PatrolStore
from .protocol import Note, PatrolRoute, PatrolRun, PatrolRunStop

BATTERY_MIN = 30
BATTERY_WAIT_S = 30 * 60
OTHER_WAIT_S = 5 * 60
QUIET_S = 60  # nobody has driven for this long
GRACE_S = 120  # a slot this late (server just started) still runs
LOOKBACK = timedelta(days=7)  # how far back missed slots are recorded
TICK_S = 10
PRUNE_S = 3600
KEEP_DONE = 100


def _log(msg: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} {msg}", flush=True)


@dataclass
class Pending:
    route: str
    slot: datetime
    since: float  # when it came due
    reason: str | None = None  # what it is waiting for


def slots_between(route: PatrolRoute, after: datetime, until: datetime) -> list[datetime]:
    """The route's scheduled times in (after, until], on its days and not on dates it skips."""
    out = []
    day = after.date()
    while day <= until.date():
        if day.weekday() in route.schedule.days and day.isoformat() not in route.schedule.skip:
            for hm in route.schedule.times:
                h, m = (int(x) for x in hm.split(":"))
                at = datetime(day.year, day.month, day.day, h, m)
                if after < at <= until:
                    out.append(at)
        day += timedelta(days=1)
    return sorted(out)


class Scheduler:
    """`routes()` gives the routes as the page sees them (with `validated`); `start(route_id)` starts a run;
    `blocker()` says why the robot may not leave now: (note code, waits long) or None."""

    def __init__(self, store: PatrolStore, routes: Callable[[], list[PatrolRoute]],
                 start: Callable[[str], CommandResult], blocker: Callable[[], tuple[str, bool] | None],
                 state_path: Path, now: Callable[[], datetime] = datetime.now):
        self.store, self.routes, self.start_run, self.blocker, self.now = store, routes, start, blocker, now
        self.path = Path(state_path)
        self.pending: list[Pending] = []
        self.lock = threading.Lock()
        saved = self._load()
        self.done: dict[str, list[str]] = saved.get("done", {})
        alive = saved.get("alive")
        self.last: datetime | None = datetime.fromtimestamp(alive) if alive else None

    # ---------- persistence ----------
    def _load(self) -> dict:
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _save(self, now: datetime) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"alive": now.timestamp(), "done": self.done}), encoding="utf-8")
        tmp.replace(self.path)

    def _handled(self, route: str, slot: datetime) -> bool:
        return slot.isoformat(timespec="minutes") in self.done.get(route, [])

    def _mark(self, route: str, slot: datetime) -> None:
        keys = self.done.setdefault(route, [])
        keys.append(slot.isoformat(timespec="minutes"))
        del keys[:-KEEP_DONE]

    # ---------- the clock ----------
    def start(self) -> None:
        threading.Thread(target=self._loop, daemon=True, name="scheduler").start()

    def _loop(self) -> None:
        pruned = 0.0
        while True:
            try:
                self.tick()
                if time.time() - pruned >= PRUNE_S:  # old photos and records go, once an hour
                    pruned = time.time()
                    self.store.prune()
            except Exception:  # noqa: BLE001  a bad tick must not stop the schedule
                _log("scheduler tick failed:\n" + traceback.format_exc())
            time.sleep(TICK_S)

    def tick(self) -> None:
        now = self.now()
        with self.lock:
            routes = self.routes()
            self._check_trials(routes)
            enabled = {r.id: r for r in routes if r.schedule.enabled and r.validated}
            since = self.last or now - timedelta(seconds=GRACE_S)  # first start: a time just passed still runs
            for r in enabled.values():
                for slot in slots_between(r, max(since, now - LOOKBACK), now):
                    if self._handled(r.id, slot) or any(p.route == r.id and p.slot == slot for p in self.pending):
                        continue
                    if (now - slot).total_seconds() > GRACE_S:  # passed while the server was down
                        self._record(r, slot, "missed", "server_down")
                        self._mark(r.id, slot)
                    else:
                        _log(f"patrol {r.name}: {slot:%H:%M} is due")
                        self.pending.append(Pending(r.id, slot, now.timestamp()))
            self._try_pending(enabled, now)
            self.last = now
            self._save(now)

    def _try_pending(self, enabled: dict[str, PatrolRoute], now: datetime) -> None:
        for p in list(self.pending):
            route = enabled.get(p.route)
            if route is None:  # switched off or deleted meanwhile
                self.pending.remove(p)
                self._mark(p.route, p.slot)
                continue
            why = self.blocker()
            if why is None:
                result = self.start_run(route.id)
                if result.ok:
                    self.pending.remove(p)
                    self._mark(route.id, p.slot)
                    continue
                why = (result.detail if result.detail in ("patrol_running", "carrying_shelf") else "wrong_map", False)
            code, long_wait = why
            if code != p.reason:
                _log(f"patrol {route.name} ({p.slot:%H:%M}) waits: {code}")
                p.reason = code
            if now.timestamp() - p.since >= (BATTERY_WAIT_S if long_wait else OTHER_WAIT_S):
                self.pending.remove(p)
                self._mark(route.id, p.slot)
                self._record(route, p.slot, "skipped", code)

    def _check_trials(self, routes: list[PatrolRoute]) -> None:
        """A schedule stays on only while the trial run matches: switch it off and say so."""
        for r in routes:
            if r.schedule.enabled and not r.validated:
                _log(f"patrol {r.name}: changed since its trial run; schedule switched off")
                self.store.save_route(r.model_copy(update={"schedule": r.schedule.model_copy(update={"enabled": False})}))
                self._record(r, self.now(), "skipped", "trial_needed")

    def _record(self, route: PatrolRoute, slot: datetime, outcome: str, code: str) -> None:
        if outcome != "skipped" or code != "trial_needed":
            _log(f"patrol {route.name} ({slot:%Y-%m-%d %H:%M}) {outcome}: {code}")
        run = PatrolRun(id=self.store.new_run_id(at=slot.timestamp()), route=route.id, name=route.name, trial=False,
                        trigger="schedule", started=slot.timestamp(), ended=time.time(), outcome=outcome,
                        reason=Note(code=code),
                        stops=[PatrolRunStop(id=s.id, name=s.name, x=s.x, y=s.y, note=s.note, state="not_started")
                               for s in route.stops])
        self.store.save_run(run)

    def waiting(self) -> list[Pending]:
        with self.lock:
            return list(self.pending)
