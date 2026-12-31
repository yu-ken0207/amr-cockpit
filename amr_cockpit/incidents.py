"""Incidents: an alert somebody has to see to, from its message until somebody closes it (docs/incidents.md).

Which alerts are incidents is set by kind (IncidentSettings.kinds). The message says to open its link, which opens the
cockpit on it: **Take it** says somebody is on it (and tells the others), **Close** says what it was: real (with what
was done), a false alarm, or a fixed thing (not told again there). While nobody has taken one it is told again every
few minutes, with the mention, and then once to another channel. One file an incident, under data/incidents/.
"""
from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Callable

from .files import write_text
from .notify import Channels
from .patrol_settings import PatrolSettingsStore
from .protocol import Incident, IncidentOutcome, IncidentsLive, IncidentStep

KEEP_DAYS = 400  # a year of them, for the reports, and a month over
TICK_S = 15.0
SENTRY_KIND = {"person": "after_hours", "person_down": "person_down", "smoke": "smoke_fire"}
COLOR = {"waiting": 0xE67E22, "taken": 0x3498DB, "closed": 0x2ECC71}

TEXT = {
    "en": {"someone": "Someone",
           "reminded": "{what}: nobody has taken it for {minutes} minutes (reminder {n} of {of})",
           "escalated": "{what}: told {n} times since {at} and nobody has taken it",
           "at": "{title}, {where}", "taken": "{what}: {who} is on it", "closed": "{what}: closed by {who}, {outcome}",
           "outcome": {"real": "real", "false_alarm": "false alarm", "fixed_thing": "a fixed thing"}},
    "zh-TW": {"someone": "有人",
              "reminded": "{what}：已 {minutes} 分鐘無人接手（第 {n} 次提醒，共 {of} 次）",
              "escalated": "{what}：{at} 起已通知 {n} 次，仍無人接手",
              "at": "{title}，{where}", "taken": "{what}：{who}已接手處理", "closed": "{what}：{who}已結案，{outcome}",
              "outcome": {"real": "屬實", "false_alarm": "誤報", "fixed_thing": "固定物品"}},
    "ja": {"someone": "誰か",
           "reminded": "{what}：{minutes} 分間、誰も対応していません（{of} 回中 {n} 回目のお知らせ）",
           "escalated": "{what}：{at} から {n} 回知らせましたが、誰も対応していません",
           "at": "{title}、{where}", "taken": "{what}：{who}が対応しています", "closed": "{what}：{who}が完了しました、{outcome}",
           "outcome": {"real": "本物", "false_alarm": "誤報", "fixed_thing": "固定物"}},
}


def _log(msg: str) -> None:
    print(time.strftime("%H:%M:%S"), msg, flush=True)


class IncidentStore:
    """The incidents, one JSON file each, all of them in memory (a year of alerts is a few hundred)."""

    def __init__(self, data_dir: Path):
        self.dir = Path(data_dir) / "incidents"
        self.lock = threading.Lock()
        self.items: dict[str, Incident] = {}
        if self.dir.is_dir():
            old = time.time() - KEEP_DAYS * 86400
            for f in sorted(self.dir.glob("*.json")):
                try:
                    inc = Incident.model_validate_json(f.read_text(encoding="utf-8"))
                except ValueError:
                    continue
                if inc.at < old and inc.state == "closed":
                    f.unlink(missing_ok=True)
                else:
                    self.items[inc.id] = inc

    def save(self, inc: Incident) -> None:
        with self.lock:
            self.items[inc.id] = inc
            self.dir.mkdir(parents=True, exist_ok=True)
            write_text(self.dir / f"{inc.id}.json", inc.model_dump_json())

    def get(self, iid: str) -> Incident | None:
        with self.lock:
            inc = self.items.get(iid)
            return inc.model_copy(deep=True) if inc is not None else None

    def all(self) -> list[Incident]:
        """Newest first."""
        with self.lock:
            return sorted((i.model_copy(deep=True) for i in self.items.values()), key=lambda i: i.at, reverse=True)

    def since(self, t: float) -> list[Incident]:
        """Oldest first, for the reports."""
        return sorted((i for i in self.all() if i.at >= t), key=lambda i: i.at)


class Desk:
    """Opens incidents for the alerts that are incidents, keeps them, and reminds while nobody has taken them.

    `photo(inc)` reads the photo of an incident (bytes) or None. `changed()` is called whenever one changes (the page
    reloads the list)."""

    def __init__(self, store: IncidentStore, settings: PatrolSettingsStore, channels: Channels,
                 photo: Callable[[Incident], bytes | None] = lambda inc: None):
        self.store, self.settings, self.channels, self.photo = store, settings, channels, photo
        self.lock = threading.Lock()
        self.rev = 0
        self.closed = threading.Event()
        self.thread: threading.Thread | None = None

    def start(self) -> None:
        self.thread = threading.Thread(target=self._loop, daemon=True, name="incidents")
        self.thread.start()

    def close(self) -> None:
        self.closed.set()

    def _t(self) -> dict:
        return TEXT.get(self.settings.messages().language, TEXT["en"])

    def wanted(self, kind: str) -> bool:
        return kind in self.settings.incidents().kinds

    def url(self, inc: Incident | None) -> str:
        link = self.settings.messages().link
        return f"{link}/?incident={inc.id}" if inc is not None and link else ""

    def message(self, inc: Incident | None, message: dict) -> dict:
        """A message as it goes out for an incident: its link opens the incident, where somebody takes it."""
        url = self.url(inc)
        return {**message, "url": url} if url else message

    def _what(self, inc: Incident) -> str:
        return self._t()["at"].format(title=inc.title, where=inc.where) if inc.where else inc.title

    # ---------- opening, taking, closing ----------
    def open(self, kind: str, source: str, ref: str, target: str, title: str, where: str = "",
             photo: str | None = None, at: float | None = None, asked: bool = False) -> Incident | None:
        """An incident for an alert of `kind`, or None when that kind is not one; an alert already open for the same
        thing is the same incident. `asked`: a person had it written down, whatever the settings."""
        if not asked and not self.wanted(kind):
            return None
        with self.lock:
            same = next((i for i in self.store.all() if i.state != "closed" and (i.source, i.ref, i.target) ==
                         (source, ref, target) and i.kind == kind), None)
            if same is not None:
                return same
            at = time.time() if at is None else at
            base = time.strftime("%Y%m%d-%H%M%S", time.localtime(at))
            n = 1
            while self.store.get(f"{base}-{n}") is not None:
                n += 1
            inc = Incident(id=f"{base}-{n}", kind=kind, source=source, ref=ref, target=target, title=title[:200],
                           where=where[:200], photo=photo, at=at)  # type: ignore[arg-type]
            self.store.save(inc)
            self.rev += 1
        return inc

    def take(self, iid: str, by: str) -> Incident | None:
        """Somebody is on it: once, and the others are told. None when it is not there or is closed."""
        with self.lock:
            inc = self.store.get(iid)
            if inc is None or inc.state == "closed":
                return None
            if inc.state == "taken":
                return inc
            now = time.time()
            inc = inc.model_copy(update={"state": "taken", "taken_by": by, "taken_at": now,
                                         "steps": [*inc.steps, IncidentStep(at=now, what="taken", by=by)]})
            self.store.save(inc)
            self.rev += 1
        t = self._t()
        self.channels.post(False, self.message(inc, {"title": t["taken"].format(what=self._what(inc), who=by or t["someone"]), "color": COLOR["taken"]}))
        return inc

    def resolve(self, iid: str, by: str, outcome: IncidentOutcome, note: str = "") -> Incident | None:
        """What it was; taken by the one closing it if nobody had. None when it is not there or already closed."""
        with self.lock:
            inc = self.store.get(iid)
            if inc is None or inc.state == "closed":
                return None
            now = time.time()
            upd: dict = {"state": "closed", "closed_by": by, "closed_at": now, "outcome": outcome, "note": note.strip()}
            if inc.taken_at is None:
                upd.update(taken_by=by, taken_at=now)
            upd["steps"] = [*inc.steps, IncidentStep(at=now, what="closed", by=by, note=outcome)]
            inc = inc.model_copy(update=upd)
            self.store.save(inc)
            self.rev += 1
        t = self._t()
        self.channels.post(False, {"title": t["closed"].format(what=self._what(inc), who=by or t["someone"], outcome=t["outcome"][outcome]),
                                   "description": inc.note, "color": COLOR["closed"],
                                   **({"url": self.url(inc)} if self.url(inc) else {})})
        return inc

    def find(self, source: str, ref: str, target: str) -> Incident | None:
        """The incident not closed for this thing, if any."""
        return next((i for i in self.store.all() if i.state != "closed" and (i.source, i.ref, i.target) ==
                     (source, ref, target)), None)

    def robot_told(self, source: str, ref: str, target: str, by: str, what: str) -> None:
        """Somebody pressed Continue or Dock for what the sentry guards: they are on it (taken, not closed)."""
        inc = self.find(source, ref, target)
        if inc is None:
            return
        with self.lock:
            inc = self.store.get(inc.id)
            if inc is None:
                return
            inc.steps.append(IncidentStep(at=time.time(), what="robot", by=by, note=what))
            self.store.save(inc)
            self.rev += 1
        self.take(inc.id, by)

    def marked_fixed(self, source: str, ref: str, target: str, by: str = "") -> None:
        """Somebody marked what was told as a fixed thing (or a change or finding as normal) elsewhere: closed so."""
        inc = self.find(source, ref, target)
        if inc is not None:
            self.resolve(inc.id, by, "fixed_thing")

    # ---------- reminders ----------
    def live(self) -> IncidentsLive:
        items = [i for i in self.store.all() if i.state != "closed"]
        return IncidentsLive(open=len(items), waiting=sum(1 for i in items if i.state == "open"), rev=self.rev)

    def tick(self, now: float | None = None) -> None:
        """Remind about the incidents nobody has taken, and then tell the other channel once."""
        now = time.time() if now is None else now
        cfg = self.settings.incidents()
        for inc in self.store.all():
            if inc.state != "open":
                continue
            last = max([inc.at] + [s.at for s in inc.steps if s.what == "reminded"])
            if now - last < cfg.remind_min * 60:
                continue
            if inc.reminders < cfg.reminders:
                self._remind(inc, now, cfg.reminders)
            elif not inc.escalated and cfg.escalate_to:
                self._escalate(inc, now, cfg.escalate_to, cfg.reminders)

    def _remind(self, inc: Incident, now: float, of: int) -> None:
        if (inc := self._reminded(inc.id, now)) is None:
            return
        said = self._t()["reminded"].format(what=self._what(inc), minutes=round((now - inc.at) / 60), n=inc.reminders, of=of)
        self.channels.post(True, self.message(inc, {"title": said, "color": COLOR["waiting"]}), self._photo(inc))

    def count_reminder(self, source: str, ref: str, target: str) -> Incident | None:
        """Another message goes out about this thing now (the sentry gave up waiting): while nobody has taken its incident that message is
        the next reminder. The incident, if there is one."""
        inc = self.find(source, ref, target)
        if inc is None or inc.state != "open" or inc.reminders >= self.settings.incidents().reminders:
            return inc
        return self._reminded(inc.id, time.time()) or self.store.get(inc.id)

    def _still_open(self, iid: str) -> Incident | None:
        """(the lock held) As it is now, or None once somebody has taken or closed it: they may have while it was
        looked at, and what they did is not to be written over."""
        inc = self.store.get(iid)
        return inc if inc is not None and inc.state == "open" else None

    def _reminded(self, iid: str, now: float) -> Incident | None:
        """One more reminder counted; None when nobody has to be reminded any more."""
        with self.lock:
            if (inc := self._still_open(iid)) is None:
                return None
            inc = inc.model_copy(update={"reminders": inc.reminders + 1,
                                         "steps": [*inc.steps, IncidentStep(at=now, what="reminded")]})
            self.store.save(inc)
            self.rev += 1
        return inc

    def _escalate(self, inc: Incident, now: float, kind: str, told: int) -> None:
        t = self._t()
        with self.lock:
            if (inc := self._still_open(inc.id)) is None:
                return
            inc = inc.model_copy(update={"escalated": True,
                                         "steps": [*inc.steps, IncidentStep(at=now, what="escalated", note=kind)]})
            self.store.save(inc)
            self.rev += 1
        at = time.strftime("%H:%M", time.localtime(inc.at))
        said = t["escalated"].format(what=self._what(inc), n=told + 1, at=at)
        self.channels.post_to(kind, True, self.message(inc, {"title": said, "color": COLOR["waiting"]}), self._photo(inc))

    def _photo(self, inc: Incident) -> bytes | None:
        try:
            return self.photo(inc)
        except Exception:  # noqa: BLE001  a reminder goes out without it
            return None

    def _loop(self) -> None:
        while not self.closed.wait(TICK_S):
            try:
                self.tick()
            except Exception as e:  # noqa: BLE001  the next tick tries again
                _log(f"incident reminders failed: {type(e).__name__}: {e}")

