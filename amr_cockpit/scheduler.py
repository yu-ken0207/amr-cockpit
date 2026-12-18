"""Scheduled patrols and capture plans: each starts at its times, on its days, except the dates it skips; a capture
plan also at the single date-times it lists (docs/capture-plans.md, Start times).

Every scheduled time ("slot") is handled once and leaves a record: the run itself, or why it did not run.
- To leave, the robot needs what its kind asks for (`blocker`): for a patrol no other patrol or capture running,
  nobody driving (a minute of quiet), no emergency stop, nothing docked to it, no robot error, and at least 30 %
  battery; a capture plan also wants the robot on the dock, enough battery for its estimated time and the way back,
  and its map the current one. Charging, and for a capture plan a patrol still out, wait up to 30 minutes; the rest
  wait up to 5 minutes. After that the slot is recorded as skipped, with the reason.
- A slot that passed while the server was down is recorded as missed, never run late.
- A patrol route whose trial run no longer matches (its stops, the keep-out zones or the robot's saved places
  changed) has its schedule switched off, with a record saying a new trial run is needed.

Times are the server's local time.
"""
from __future__ import annotations

import json
import threading
import time
import traceback
from dataclasses import dataclass, field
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
class Jobs:
    """One kind of thing that runs on a schedule. `items()`: the things with a schedule switched on and able to
    run (each with id, name and schedule); `blocker(id)`: why one may not leave now, as (note code, waits long), or
    None; `record(item, slot, outcome, code)`: a slot missed or skipped; `check()`: each tick, first."""
    name: str  # in the log; and the state file's keys: a patrol's as it always was (its route id), else name:id
    items: Callable[[], list]
    start: Callable[[str], CommandResult]
    blocker: Callable[[str], tuple[str, bool] | None]
    record: Callable[[object, datetime, str, str], None]
    check: Callable[[], None] = field(default=lambda: None)

    def key(self, item_id: str) -> str:
        return item_id if self.name == "patrol" else f"{self.name}:{item_id}"


@dataclass
class Pending:
    jobs: Jobs
    item: str
    slot: datetime
    since: float  # when it came due
    reason: str | None = None  # what it is waiting for


def slots_between(schedule, after: datetime, until: datetime) -> list[datetime]:
    """A schedule's times in (after, until], on its days and not on dates it skips, and its single date-times."""
    out = []
    day = after.date()
    while day <= until.date():
        if day.weekday() in schedule.days and day.isoformat() not in schedule.skip:
            for hm in schedule.times:
                h, m = (int(x) for x in hm.split(":"))
                at = datetime(day.year, day.month, day.day, h, m)
                if after < at <= until:
                    out.append(at)
        day += timedelta(days=1)
    for once in getattr(schedule, "once", []):
        at = datetime.fromisoformat(once)
        if after < at <= until:
            out.append(at)
    return sorted(set(out))


class Scheduler:
    """Runs every kind of job in `jobs` on its schedule; `prune` is done once an hour (old photos and records)."""

    def __init__(self, state_path: Path, jobs: list[Jobs], prune: list[Callable[[], None]] = (),
                 now: Callable[[], datetime] = datetime.now, held: Callable[[], bool] = lambda: False):
        """`held()`: the robot is not this cockpit's now (on its own, docs/onboard.md): no slot is handled meanwhile,
        and those it did not run itself are recorded as missed for that reason when it comes back."""
        self.closed = threading.Event()  # set by close(): the loops start() began end
        self.jobs, self.prune, self.now, self.held = list(jobs), list(prune), now, held
        self.held_since: datetime | None = None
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

    def _handled(self, key: str, slot: datetime) -> bool:
        return slot.isoformat(timespec="minutes") in self.done.get(key, [])

    def _mark(self, key: str, slot: datetime) -> None:
        keys = self.done.setdefault(key, [])
        keys.append(slot.isoformat(timespec="minutes"))
        del keys[:-KEEP_DONE]

    # ---------- the clock ----------
    def close(self) -> None:
        """End the loops start() began, within a round (the server's shutdown, and tests)."""
        self.closed.set()

    def start(self) -> None:
        threading.Thread(target=self._loop, daemon=True, name="scheduler").start()

    def _loop(self) -> None:
        pruned = 0.0
        while not self.closed.is_set():
            try:
                self.tick()
                if time.time() - pruned >= PRUNE_S:  # old photos and records go, once an hour
                    pruned = time.time()
                    for prune in self.prune:
                        prune()
            except Exception:  # noqa: BLE001  a bad tick must not stop the schedule
                _log("scheduler tick failed:\n" + traceback.format_exc())
            self.closed.wait(TICK_S)

    def merge_done(self, done: dict[str, list[str]]) -> None:
        """Slots handled elsewhere (the robot on its own) count as handled here too."""
        with self.lock:
            for key, slots in done.items():
                mine = self.done.setdefault(key, [])
                mine.extend(s for s in slots if s not in mine)
                mine.sort()
                del mine[:-KEEP_DONE]

    def tick(self) -> None:
        now = self.now()
        with self.lock:
            if self.held():
                self.held_since = self.held_since or self.last or now
                return
            gone_since, self.held_since = self.held_since, None
            since = self.last or now - timedelta(seconds=GRACE_S)  # first start: a time just passed still runs
            enabled: dict[tuple[str, str], object] = {}
            for jobs in self.jobs:
                jobs.check()
                for it in jobs.items():
                    enabled[(jobs.name, it.id)] = it
                    for slot in slots_between(it.schedule, max(since, now - LOOKBACK), now):
                        if self._handled(jobs.key(it.id), slot) or any(
                                p.jobs is jobs and p.item == it.id and p.slot == slot for p in self.pending):
                            continue
                        if (now - slot).total_seconds() > GRACE_S:  # passed while the server was down
                            self._skip(jobs, it, slot, "missed", "robot_on_its_own"
                                       if gone_since is not None and slot >= gone_since else "server_down")
                        else:
                            _log(f"{jobs.name} {it.name}: {slot:%H:%M} is due")
                            self.pending.append(Pending(jobs, it.id, slot, now.timestamp()))
            self._try_pending(enabled, now)
            self.last = now
            self._save(now)

    def _skip(self, jobs: Jobs, item, slot: datetime, outcome: str, code: str) -> None:
        jobs.record(item, slot, outcome, code)
        self._mark(jobs.key(item.id), slot)

    def _try_pending(self, enabled: dict, now: datetime) -> None:
        for p in list(self.pending):
            if self._handled(p.jobs.key(p.item), p.slot):  # handled elsewhere meanwhile (the robot on its own)
                self.pending.remove(p)
                continue
            item = enabled.get((p.jobs.name, p.item))
            if item is None:  # switched off or deleted meanwhile
                self.pending.remove(p)
                self._mark(p.jobs.key(p.item), p.slot)
                continue
            why = p.jobs.blocker(p.item)
            if why is None:
                result = p.jobs.start(p.item)
                if result.ok:
                    self.pending.remove(p)
                    self._mark(p.jobs.key(p.item), p.slot)
                    continue
                why = (result.detail if result.detail in ("patrol_running", "capture_running", "carrying_shelf")
                       else "wrong_map", False)
            code, long_wait = why
            if code != p.reason:
                _log(f"{p.jobs.name} {item.name} ({p.slot:%H:%M}) waits: {code}")
                p.reason = code
            if now.timestamp() - p.since >= (BATTERY_WAIT_S if long_wait else OTHER_WAIT_S):
                self.pending.remove(p)
                self._skip(p.jobs, item, p.slot, "skipped", code)

    def waiting(self) -> list[Pending]:
        with self.lock:
            return list(self.pending)


# ---------- patrols ----------
def patrol_jobs(store: PatrolStore, routes: Callable[[], list[PatrolRoute]], start: Callable[[str], CommandResult],
                blocker: Callable[[], tuple[str, bool] | None], now: Callable[[], datetime] = datetime.now,
                told: Callable[[PatrolRoute, datetime, str], None] = lambda route, slot, code: None) -> Jobs:
    """Patrol routes as scheduled jobs: `routes()` as the page sees them (with `validated`), `start(route_id)`.
    A schedule stays on only while the route's trial run matches; one that no longer does is switched off.
    `told(route, slot, code)`: a time that came and went without its patrol (not a schedule switched off)."""

    def record(route: PatrolRoute, slot: datetime, outcome: str, code: str) -> None:
        if outcome != "skipped" or code != "trial_needed":
            _log(f"patrol {route.name} ({slot:%Y-%m-%d %H:%M}) {outcome}: {code}")
            told(route, slot, code)
        run = PatrolRun(id=store.new_run_id(at=slot.timestamp()), route=route.id, name=route.name, trial=False,
                        trigger="schedule", started=slot.timestamp(), ended=time.time(), outcome=outcome,
                        reason=Note(code=code),
                        stops=[PatrolRunStop(id=s.id, name=s.name, x=s.x, y=s.y, note=s.note, state="not_started")
                               for s in route.stops])
        store.save_run(run)

    def check() -> None:
        for r in routes():
            if r.schedule.enabled and not r.validated:
                _log(f"patrol {r.name}: changed since its trial run; schedule switched off")
                store.save_route(r.model_copy(update={"schedule": r.schedule.model_copy(update={"enabled": False})}))
                record(r, now(), "skipped", "trial_needed")

    return Jobs("patrol", items=lambda: [r for r in routes() if r.schedule.enabled and r.validated], start=start,
                blocker=lambda _: blocker(), record=record, check=check)
