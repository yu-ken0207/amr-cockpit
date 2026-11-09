"""Patrol events: which finding or verdict is which event, what it triggers, and the Discord messages.

A verdict from an agent names the event it matched; the cockpit's own findings map to events here (a person met
on the way: somebody there after hours; a confirmed new obstacle in the corridor: something new in the way).
Live events are posted the moment they come in; the rest go into one summary when the run ends. Each event is
posted once per run and spot. Messages are written in the language the settings page last used.
"""
from __future__ import annotations

import threading
import time

from .discord import Discord
from .patrol import PatrolHooks
from .patrol_settings import PatrolSettingsStore
from .protocol import PatrolEventType, PatrolFinding, PatrolLook, PatrolRun

COLOR = {"high": 0xFF453A, "medium": 0xFF9F0A, "low": 0xFFD60A, "ok": 0x30D158}
TEXT = {
    "en": {
        "sev": {"low": "Low", "medium": "Medium", "high": "High"},
        "event": {"person_down": "Someone lying on the floor", "smoke_fire": "Smoke or flames",
                  "new_object": "Something new in the way", "gone": "Something gone", "door_open": "Door left open",
                  "after_hours": "Somebody there after hours"},
        "route": "Route", "where": "Where", "time": "Time", "between": "between {a} and {b}", "dock": "the dock",
        "map": "map ({x:.1f}, {y:.1f})", "looking": "The robot stops to take a closer look.",
        "looked": "Closer look taken: {event}, {where}", "open": "Open the cockpit",
        "outcome": {"completed": "completed", "incomplete": "incomplete", "aborted": "ended early"},
        "summary": "{name}: {outcome}", "stats": "{reached}/{stops} stops, {m:.0f} m, {start} to {end}",
        "nothing": "Nothing found.", "found": "Found:", "obstacle": "The lidar found something new in the corridor",
        "person": "Somebody was met on the way", "test": "AMR Cockpit test message: patrol alerts will arrive here.",
    },
    "zh-TW": {
        "sev": {"low": "低", "medium": "中等", "high": "嚴重"},
        "event": {"person_down": "有人倒地", "smoke_fire": "冒煙或火光", "new_object": "走道多了東西",
                  "gone": "東西不見了", "door_open": "門沒關", "after_hours": "下班後有人"},
        "route": "路線", "where": "地點", "time": "時間", "between": "{a} 到 {b} 之間", "dock": "充電座",
        "map": "地圖 ({x:.1f}, {y:.1f})", "looking": "機器人會停下來靠近補拍。",
        "looked": "補拍完成：{event}，{where}", "open": "打開駕駛台",
        "outcome": {"completed": "完成", "incomplete": "有站沒到", "aborted": "提早結束"},
        "summary": "{name}：{outcome}", "stats": "{reached}/{stops} 站、{m:.0f} 公尺、{start} 到 {end}",
        "nothing": "沒有發現異常。", "found": "發現：", "obstacle": "光達發現走道上多了東西",
        "person": "路上遇到人", "test": "AMR Cockpit 測試通知：巡檢的通知會發到這裡。",
    },
    "ja": {
        "sev": {"low": "低", "medium": "中", "high": "高"},
        "event": {"person_down": "人が倒れている", "smoke_fire": "煙や火", "new_object": "通路に新しい物",
                  "gone": "物がなくなった", "door_open": "ドアが開いたまま", "after_hours": "時間外に人がいる"},
        "route": "ルート", "where": "場所", "time": "時刻", "between": "{a}と{b}の間", "dock": "充電ドック",
        "map": "地図 ({x:.1f}, {y:.1f})", "looking": "ロボットが止まって近くから撮り直します。",
        "looked": "撮り直し完了：{event}、{where}", "open": "コックピットを開く",
        "outcome": {"completed": "完了", "incomplete": "未到達の地点あり", "aborted": "途中で終了"},
        "summary": "{name}：{outcome}", "stats": "{reached}/{stops} 地点、{m:.0f} m、{start}〜{end}",
        "nothing": "異常は見つかりませんでした。", "found": "見つかったもの：", "obstacle": "LiDAR が通路に新しい物を検知",
        "person": "途中で人に会った", "test": "AMR Cockpit のテスト通知：巡回の通知はここに届きます。",
    },
}


def _hhmm(t: float | None) -> str:
    return time.strftime("%H:%M", time.localtime(t)) if t else "--:--"


class Alerts(PatrolHooks):
    """`photo(run_id, name)` reads a stored (masked) photo of a run, or None."""

    def __init__(self, settings: PatrolSettingsStore, discord: Discord, photo):
        self.settings, self.discord, self.photo = settings, discord, photo
        self.lock = threading.Lock()
        self.sent: dict[str, set] = {}  # run id -> (event, target) already handled
        self.later: dict[str, list] = {}  # run id -> items for the summary

    def _t(self) -> dict:
        return TEXT.get(self.settings.get().discord.language, TEXT["en"])

    def name(self, ev: PatrolEventType) -> str:
        return ev.name if not ev.builtin else self._t()["event"].get(ev.id, ev.id)

    # ---------- hooks from runs and verdicts ----------
    def events(self) -> list[PatrolEventType]:
        return self.settings.events()

    def verdict(self, run: PatrolRun, target: str, event: str | None, note: str,
                live_run: bool) -> PatrolEventType | None:
        """An agent found something abnormal: returns the event when it is new for this run and spot."""
        ev = self.settings.event(event)
        if ev is None:
            return None
        new = self._raise(run, ev, target, note, self._where(run, target), self._photo_of(run, target), live_run)
        return ev if new else None

    def finding(self, run: PatrolRun, f: PatrolFinding, live_run: bool) -> None:
        t = self._t()
        if f.kind == "person":
            event, note = "after_hours", t["person"]
        elif f.kind == "obstacle" and f.stage == "finding" and not f.normal:
            event, note = "new_object", t["obstacle"] + (f" ({f.size:.1f} m)" if f.size else "")
        else:
            return
        ev = self.settings.event(event)
        if ev is not None:
            self._raise(run, ev, f.id, note, self._between(f.after, f.before), f.photo, live_run)

    def look_done(self, run: PatrolRun, look: PatrolLook) -> None:
        ev = self.settings.event(look.event)
        if ev is None or not ev.discord:
            return
        t = self._t()
        image = self.photo(run.id, look.photos[0]) if look.photos else None
        self.discord.post("", {"title": t["looked"].format(event=self.name(ev), where=self._where(run, look.target)),
                               "color": COLOR[ev.severity], **self._link()}, image)

    def ended(self, run: PatrolRun) -> None:
        with self.lock:
            items = self.later.pop(run.id, [])
            self.sent.pop(run.id, None)
        s = self.settings.get().discord
        if not items and not s.summary:
            return
        t = self._t()
        reached = sum(st.state == "reached" for st in run.stops)
        lines = [t["stats"].format(reached=reached, stops=len(run.stops), m=run.distance, start=_hhmm(run.started),
                                   end=_hhmm(run.ended))]
        if items:
            lines.append(t["found"])
            lines += [f"[{t['sev'][ev.severity]}] {self.name(ev)}：{where}" + (f"（{note}）" if note else "")
                      for ev, where, note, _ in items]
        else:
            lines.append(t["nothing"])
        worst = max((ev for ev, *_ in items), key=lambda e: ("low", "medium", "high").index(e.severity), default=None)
        image = next((self.photo(run.id, p) for *_, p in items if p), None)
        title = t["summary"].format(name=run.name, outcome=t["outcome"].get(run.outcome, run.outcome))
        color = COLOR[worst.severity] if worst else COLOR["ok"]
        self.discord.post("", {"title": title, "description": "\n".join(lines)[:4000], "color": color, **self._link()},
                          image)

    def test(self) -> tuple[bool, str]:
        return self.discord.send_now(self._t()["test"])

    # ---------- inside ----------
    def _raise(self, run: PatrolRun, ev: PatrolEventType, target: str, note: str, where: str, photo: str | None,
               live_run: bool) -> bool:
        with self.lock:
            done = self.sent.setdefault(run.id, set())
            if (ev.id, target) in done:
                return False
            done.add((ev.id, target))
            if ev.discord and not (ev.live and live_run):
                self.later.setdefault(run.id, []).append((ev, where, note, photo))
        if ev.discord and ev.live and live_run:
            t = self._t()
            fields = [{"name": t["route"], "value": run.name, "inline": True},
                      {"name": t["where"], "value": where or "-", "inline": True},
                      {"name": t["time"], "value": _hhmm(time.time()), "inline": True}]
            desc = "\n".join(x for x in (note, t["looking"] if ev.reaction == "look_closer" else "") if x)
            mention = self.settings.get().discord.mention
            self.discord.post(mention, {"title": f"[{t['sev'][ev.severity]}] {self.name(ev)}", "description": desc,
                                        "color": COLOR[ev.severity], "fields": fields, **self._link()},
                              self.photo(run.id, photo) if photo else None)
        return True

    def _link(self) -> dict:
        link = self.settings.get().discord.link
        return {"url": link} if link else {}

    def _where(self, run: PatrolRun, target: str) -> str:
        stop = next((s for s in run.stops if s.id == target), None)
        if stop is not None:
            return stop.name
        f = next((f for f in run.findings if f.id == target), None)
        return self._between(f.after, f.before) if f is not None else ""

    def _between(self, a: str, b: str) -> str:
        t = self._t()
        return t["between"].format(a=a or t["dock"], b=b or t["dock"])

    def _photo_of(self, run: PatrolRun, target: str) -> str | None:
        stop = next((s for s in run.stops if s.id == target), None)
        if stop is not None:
            return stop.photos[0] if stop.photos else None
        f = next((f for f in run.findings if f.id == target), None)
        return f.photo if f is not None else None
