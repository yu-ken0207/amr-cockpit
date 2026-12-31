"""Bring something to someone on a shelf (docs/delivery.md): the robot fetches the shelf, carries it to a saved place
and stays there with it on board, says that the delivery is here and waits for someone to press Received on the page
(anyone looking at it may) or to rock the shelf from side to side (shake.py). Then, or once `wait_s` is over without either, the shelf goes home and the
robot to its dock.

Built on the cockpit's shelf moves (shelf_mover.py), so keep-out zones are kept clear of the whole way, the shelf's
width included. Without a map nothing can be planned, and it does not start.
"""
from __future__ import annotations

import re
import threading
import time
from pathlib import Path
from typing import Callable

from . import modes, shake
from . import protocol as P
from .adapters.base import CommandResult, RobotAdapter
from .asked import only_while
from .files import write_text

TICK_S = 0.2
SETTLE_S = 2.0  # just arrived: the shelf still sways by itself
HANDS_OFF_S = 3.0  # rocked: whoever did it still has a hand on the shelf
HOME_S = 300.0  # the way home: given up after this long
RUN_ID = re.compile(r"^\d{8}-\d{6}$")
KEEP = 100  # deliveries kept on record
SAY = {
    "here": {"en": "Your delivery is here. Please take it, then press Received on the page.",
             "zh-TW": "您的物品已送達，取件後請在網頁上按「收到」。",
             "ja": "お届け物です。受け取ったら画面の「受け取りました」を押してください。"},
    "here_shake": {"en": "Your delivery is here. Please take it, then rock the shelf gently from side to side, or press Received on the page.",
                   "zh-TW": "您的物品已送達，取件後請左右輕晃家具，或在網頁上按「收到」。",
                   "ja": "お届け物です。受け取ったら棚を左右に軽く揺らすか、画面の「受け取りました」を押してください。"},
    "thanks": {"en": "Thank you. I'll take the shelf back.", "zh-TW": "謝謝，家具將送回原位。",
               "ja": "ありがとうございます。棚を戻します。"},
    "unclaimed": {"en": "Nobody took it, so I'll take it back.", "zh-TW": "無人取件，家具將送回原位。",
                  "ja": "受け取りがなかったので、持ち帰ります。"},
}


def _log(msg: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} delivery: {msg}", flush=True)


class DeliveryStore:
    """data/delivery/<run id>.json, the latest KEEP."""

    def __init__(self, data_dir: Path):
        self.root = data_dir / "delivery"

    def save(self, run: P.DeliveryRun) -> None:
        if not RUN_ID.match(run.id):
            raise ValueError("bad run id")
        self.root.mkdir(parents=True, exist_ok=True)
        write_text(self.root / f"{run.id}.json", run.model_dump_json(indent=1))
        for old in sorted(self.root.glob("*.json"))[:-KEEP]:
            old.unlink(missing_ok=True)

    def runs(self, limit: int = 30) -> list[P.DeliveryRun]:
        if not self.root.exists():
            return []
        out = []
        for f in sorted(self.root.glob("*.json"), reverse=True)[:limit]:
            try:
                out.append(P.DeliveryRun.model_validate_json(f.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                continue
        return out


class Delivery:
    """For the server. `move_shelf(shelf, place or None for its home, keep)` starts a cockpit shelf move (see
    Cockpit.move_shelf) and `mover` is the ShelfMover it runs on; `go_home()` starts the way to the dock and
    `route_done(timeout)` waits for it ("arrived", or how it ended); `halt()` stops whatever the robot drives now."""

    def __init__(self, robot: RobotAdapter, store: DeliveryStore, move_shelf: Callable[[str, str | None, bool], CommandResult],
                 mover, go_home: Callable[[], CommandResult], route_done: Callable[[float], str],
                 halt: Callable[[], None], say: Callable[[str], object] | None = None):
        self.robot, self.store, self.move_shelf, self.mover = robot, store, move_shelf, mover
        self.go_home, self.route_done, self.halt, self.say = go_home, route_done, halt, say
        self.lock = threading.Lock()
        self.live: P.DeliveryLive | None = None
        self.run: P.DeliveryRun | None = None
        self.stop_flag = False
        self.received_by: str | None = None
        self.taken: str | None = None  # "page" | "shake"

    def start(self, req: P.DeliveryRequest, shelf_name: str, to_name: str) -> CommandResult:
        """The shelf and place are known to be there (the server checks); the first shelf move is started here, so
        a move that cannot be planned is refused before anything happens."""
        with self.lock:
            if self.live is not None:
                return CommandResult(ok=False, detail="delivery_running")
        r = self.move_shelf(req.shelf, req.to, True)
        if not r.ok:
            return r
        job = self.mover.job
        now = time.time()
        run = P.DeliveryRun(id=time.strftime("%Y%m%d-%H%M%S", time.localtime(now)), request=req, shelf_name=shelf_name,
                            to_name=to_name, started=now, outcome="running")
        usual = P.DeliveryRequest(shelf=req.shelf, to=req.to, lang=req.lang)
        changed = modes.changed(usual, P.DeliveryChange(message=req.message, wait_s=req.wait_s, remind_s=req.remind_s))
        _, status = self.robot.get("status")
        aboard = bool(status) and status["shelf"] == req.shelf
        with self.lock:
            self.stop_flag, self.received_by, self.taken, self.run = False, None, None, run
            self.live = P.DeliveryLive(run=run.id, shelf_name=shelf_name, to_name=to_name,
                                       phase="carrying" if aboard else "fetching", since=now,
                                       changed=changed)
        self.store.save(run)
        threading.Thread(target=self._go, args=(job,), daemon=True, name="delivery").start()
        _log(f"{shelf_name} to {to_name}")
        return CommandResult(ok=True)

    def received(self, run_id: str, by: str | None) -> CommandResult:
        """`by`: the page's connection, None when the shelf was rocked."""
        with self.lock:
            if self.live is None or self.live.run != run_id or self.live.phase != "waiting":
                return CommandResult(ok=False, detail="not_waiting")
            if self.taken is None:
                self.received_by, self.taken = by, "shake" if by is None else "page"
        _log(f"received ({by or 'the shelf was rocked'})")
        return CommandResult(ok=True)

    def stop(self) -> None:
        """Ends it where the robot is, shelf and all (nothing goes back on its own)."""
        if self.live is not None:
            self.stop_flag = True
            self.halt()

    def state(self) -> P.DeliveryLive | None:
        with self.lock:
            return self.live

    # ---------- the run ----------
    def _go(self, job: int) -> None:
        req = self.run.request
        outcome, why = "stopped", None
        try:
            done = self._moved(job, watch_pickup=True)
            if done is None or self.stop_flag:
                return
            if not done[0]:
                outcome, why = "failed", done[1]
                return
            got = self._wait(req)
            if got is None:
                return
            outcome = "received" if got else "not_received"
            self._phase("returning")
            self._say("thanks" if got else "unclaimed", req.lang)
            if self.taken == "shake" and not self._hands_off():
                outcome = "stopped"
                return
            with only_while(lambda: not self.stop_flag):
                back = self.move_shelf(req.shelf, None, False)
            if self.stop_flag:
                outcome = "stopped"
                return
            if not back.ok:
                outcome, why = "failed", P.Note(code=back.detail if back.detail in ("no_route", "goal_in_zone",
                                                                                     "place_missing") else "route_failed")
                return
            done = self._moved(self.mover.job, watch_pickup=False)
            if done is None or self.stop_flag:
                outcome = "stopped"
                return
            if not done[0]:
                outcome, why = "failed", done[1]
                return
            with only_while(lambda: not self.stop_flag):
                home = self.go_home()
            if self.stop_flag:
                return  # the shelf is back already: how it came out stands
            if home.ok:
                ended = self.route_done(HOME_S)
                if ended == "failed":
                    why = P.Note(code="home_failed")
            else:
                why = P.Note(code="home_failed")
        except Exception as e:  # noqa: BLE001  a bug must not leave the delivery marked running
            _log(f"failed: {type(e).__name__}: {e}")
            outcome, why = "failed", None
        finally:
            with self.lock:
                self.run = self.run.model_copy(update={"ended": time.time(), "outcome": outcome, "why": why})
                done_run = self.run
            self.store.save(done_run)  # kept before it shows as over, so whoever sees it over finds how it ended
            with self.lock:
                self.live = None
            _log(f"ended: {outcome}" + (f" ({why.code})" if why else ""))

    def _moved(self, job: int, watch_pickup: bool) -> tuple[bool, P.Note | None] | None:
        """Wait for a shelf move: (done, why not), or None when it was cancelled."""
        while True:
            ended = self.mover.wait(job, TICK_S)
            if ended is not None:
                ok, why = ended
                return None if not ok and why is None else (ok, why)
            if watch_pickup and self.live is not None and self.live.phase == "fetching":
                _, status = self.robot.get("status")
                if status and status["shelf"] == self.run.request.shelf:
                    self._phase("carrying")

    def _wait(self, req: P.DeliveryRequest) -> bool | None:
        """There: say so and wait for Received. True when pressed, False when the time ran out, None when stopped."""
        now = time.time()
        with self.lock:
            self.run = self.run.model_copy(update={"arrived": now})
            self.live = self.live.model_copy(update={"phase": "waiting", "since": now, "until": now + req.wait_s, "shake": req.shake})
            snapshot = self.run
        self.store.save(snapshot)
        _log(f"at {self.run.to_name}, waiting up to {req.wait_s:.0f} s")
        said, words = now, "here_shake" if req.shake else "here"
        if req.shake:
            run = self.run.id
            shake.watch(self.robot, lambda: (d := self.live) is None or d.run != run or d.phase != "waiting",
                        lambda: self.received(run, None), SETTLE_S)
        self._say(words, req.lang, req.message)
        while not self.stop_flag:
            now = time.time()
            if self.taken is not None:
                with self.lock:
                    self.run = self.run.model_copy(update={"received": now, "received_by": self.received_by})
                return True
            if now >= self.live.until:
                return False
            if req.remind_s > 0 and now - said >= req.remind_s:
                said = now
                self._say(words, req.lang, req.message)
            time.sleep(TICK_S)
        return None

    def _hands_off(self) -> bool:
        """Stand still until whoever rocked the shelf has let go; False when stopped meanwhile."""
        until = time.time() + HANDS_OFF_S
        while time.time() < until and not self.stop_flag:
            time.sleep(TICK_S)
        return not self.stop_flag

    def _phase(self, phase: str) -> None:
        with self.lock:
            if self.live is not None:
                self.live = self.live.model_copy(update={"phase": phase, "since": time.time(), "until": None})

    def _say(self, what: str, lang: str, text: str = "") -> None:
        if self.say is None:
            return
        words = text.strip() or SAY[what].get(lang, SAY[what]["en"])
        threading.Thread(target=_quiet, args=(self.say, words), daemon=True, name="delivery-say").start()


def _quiet(fn, *a) -> None:
    try:
        fn(*a)
    except Exception:  # noqa: BLE001  saying it is a courtesy
        pass
