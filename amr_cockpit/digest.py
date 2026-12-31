"""The morning message: one a day, at the time set, that says how the sentry and the patrols went (docs/notifications.md).

What needs somebody was told at once (alerts.py). This says what came of it and, as much, what was not looked at: stops
not reached, patrols and a sentry that did not set off, hours without a model to look at the pictures. "Nothing found"
over a night nobody watched would read as all well. Changes only written down are counted, not listed.

It covers from the last one to now. What it cannot read in the records later (what was told, when the model was out) is
kept in data_dir/patrol/digest.json until it has been said.
"""
from __future__ import annotations

import json
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Callable

from . import protocol as P
from .files import write_text
from .sentry import in_hours

TICK_S = 20.0
WAIT_S = 45 * 60.0  # the longest it waits for a patrol still out, or for its photos to be judged
LATE_S = 3 * 3600.0  # the cockpit was not running at the time: still sent this long after it
SPAN_S = 3 * 86400.0  # never says more than this back
LISTED = 5  # things listed one by one

TEXT = {
    "en": {
        "last_night": "Last night", "last_day": "The last day",
        "quiet": "{span}: nothing found", "todo": "{span}: {n} to look at", "seen_to": "{span}: {n} found, all seen to",
        "gaps": "{span}: nothing found, but not everything was looked at",
        "item": "{at} {where}: {what}, {state}", "more": "and {n} more",
        "open": "nobody has confirmed it", "taken": "{who} is on it", "someone": "somebody",
        "closed": {"real": "confirmed", "false_alarm": "a false alarm", "fixed_thing": "a thing that belongs there"},
        "walks": "The sentry went out {n} times.", "missed_points": "It did not get to: {list}.",
        "no_sentry": "The sentry did not go out.", "failed": "The sentry stopped with an error.",
        "home_failed": "The robot did not get onto its dock {n} times and tried again.",
        "all": "{at} {name}: all {n} stops normal.", "reached": "{at} {name}: {a} of {n} stops reached.",
        "unreached": "Not reached: {list}.", "unclear": "Photos too poor to tell: {list}.", "unjudged": "Photos nobody judged: {list}.",
        "cut": "It ended early{why}.", "not_out": "{at} {name} did not set off{why}.",
        "blind": "{a} to {b}: the model did not answer, so nobody looked at the pictures.",
        "because": ": {why}", "noted": "{n} changes written down, not told.", "sep": ", ",
    },
    "zh-TW": {
        "last_night": "昨晚", "last_day": "過去一天",
        "quiet": "{span}沒有異常", "todo": "{span}有 {n} 件事要看", "seen_to": "{span}有 {n} 件異常，都處理好了",
        "gaps": "{span}沒有發現異常，但有些地方沒看到",
        "item": "{at} {where}：{what}，{state}", "more": "另外還有 {n} 件",
        "open": "還沒有人確認", "taken": "{who}處理中", "someone": "有人",
        "closed": {"real": "已確認", "false_alarm": "是誤報", "fixed_thing": "是固定物品"},
        "walks": "哨兵走了 {n} 趟。", "missed_points": "沒走到的位置：{list}。",
        "no_sentry": "哨兵沒有出動。", "failed": "哨兵發生錯誤而停止。",
        "home_failed": "回充電座失敗 {n} 次，之後有再試。",
        "all": "{at} {name}：{n} 個點都正常。", "reached": "{at} {name}：{n} 個點到了 {a} 個。",
        "unreached": "沒到的點：{list}。", "unclear": "照片看不清楚的點：{list}。", "unjudged": "照片沒有判讀的點：{list}。",
        "cut": "提早結束{why}。", "not_out": "{at} {name}沒有出發{why}。",
        "blind": "{a} 到 {b} 模型沒有回應，這段時間的照片沒有人看。",
        "because": "：{why}", "noted": "另外記下 {n} 處變化，沒有通知。", "sep": "、",
    },
    "ja": {
        "last_night": "昨夜", "last_day": "この 1 日",
        "quiet": "{span}は異常なし", "todo": "{span}、確認が必要なこと {n} 件", "seen_to": "{span}の異常 {n} 件はすべて対応済み",
        "gaps": "{span}は異常なし。ただし見ていない所があります",
        "item": "{at} {where}：{what}、{state}", "more": "ほかに {n} 件",
        "open": "まだ誰も確認していません", "taken": "{who}が対応中", "someone": "誰か",
        "closed": {"real": "確認済み", "false_alarm": "誤報", "fixed_thing": "固定物"},
        "walks": "見回りは {n} 回。", "missed_points": "行けなかった所：{list}。",
        "no_sentry": "見回りに出ませんでした。", "failed": "見回りはエラーで止まりました。",
        "home_failed": "充電ドックに {n} 回戻れず、再試行しました。",
        "all": "{at} {name}：{n} か所すべて正常。", "reached": "{at} {name}：{n} か所のうち {a} か所に到着。",
        "unreached": "行けなかった地点：{list}。", "unclear": "写真で判断できない地点：{list}。", "unjudged": "写真を判定していない地点：{list}。",
        "cut": "途中で終了{why}。", "not_out": "{at} {name}は出発しませんでした{why}。",
        "blind": "{a}〜{b} はモデルが応答せず、写真を誰も見ていません。",
        "because": "：{why}", "noted": "ほかに変化を {n} か所記録しました（通知なし）。", "sep": "、",
    },
}


def _hm(at: float) -> str:
    return time.strftime("%H:%M", time.localtime(at))


def due(now: float, hhmm: str) -> float:
    """The latest time of day `hhmm` at or before `now`."""
    d = datetime.fromtimestamp(now).replace(hour=int(hhmm[:2]), minute=int(hhmm[3:]), second=0, microsecond=0)
    at = d.timestamp()
    return at if at <= now else at - 86400.0


class Digest:
    """`settings`: PatrolSettingsStore; `sessions(since)` and `runs(since)`: the records; `incidents(since)`: likewise;
    `near(map, x, y)`: a spot in words; `why(code)`: a reason in the messages' language; `busy()`: a patrol is out or its
    photos wait; `judged()`: a model is set to judge the photos; `post(message)`: sends it."""

    def __init__(self, data_dir: Path, settings, sessions: Callable, runs: Callable, incidents: Callable, near: Callable,
                 why: Callable[[str], str], busy: Callable[[], bool], judged: Callable[[], bool], post: Callable[[dict], None]):
        self.path = Path(data_dir) / "patrol" / "digest.json"
        self.settings, self.sessions, self.runs, self.incidents = settings, sessions, runs, incidents
        self.near, self.why, self.busy, self.judged, self.post = near, why, busy, judged, post
        self.lock = threading.Lock()
        self.closed = threading.Event()
        self.kept = self._load()

    # ---------- kept until said ----------
    def _load(self) -> dict:
        try:
            doc = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            doc = {}
        return {"until": doc.get("until"), "told": doc.get("told", []), "blind": doc.get("blind", [])}

    def _save(self) -> None:
        write_text(self.path, json.dumps(self.kept, ensure_ascii=False))

    def told(self, source: str, ref: str, target: str, where: str, what: str, at: float | None = None) -> None:
        """Something somebody was told about."""
        with self.lock:
            oldest = (at := at or time.time()) - SPAN_S  # with the morning message off, nothing else takes the old ones out
            self.kept["told"] = [e for e in self.kept["told"] if e["at"] >= oldest]
            self.kept["told"].append({"at": at, "source": source, "ref": ref, "target": target, "where": where, "what": what})
            self._save()

    def blind(self, on: bool) -> None:
        """From now on no model looks at the sentry's pictures, or one does again."""
        with self.lock:
            b = self.kept["blind"]
            is_on = bool(b) and b[-1][1] is None
            if on == is_on:
                return
            if on:
                b.append([time.time(), None])
            else:
                b[-1][1] = time.time()
            self._save()

    # ---------- when ----------
    def start(self) -> None:
        self.blind(False)  # open since before a restart: the sentry says so again if it is still so
        threading.Thread(target=self._loop, daemon=True, name="digest").start()

    def close(self) -> None:
        self.closed.set()

    def _loop(self) -> None:
        while not self.closed.wait(TICK_S):
            try:
                self.tick(time.time())
            except Exception as e:  # noqa: BLE001  the next tick tries again
                print(f"{time.strftime('%H:%M:%S')} morning message failed: {type(e).__name__}: {e}", flush=True)

    def tick(self, now: float) -> None:
        hhmm = self.settings.messages().digest
        if not hhmm:
            return
        at, last = due(now, hhmm), self.kept["until"]
        if last is None:  # the first: from a day before the next time on
            with self.lock:
                self.kept["until"] = at
                self._save()
            return
        if last >= at or (now - at < WAIT_S and self.busy()):
            return
        with self.lock:
            said = {id(e) for e in self.kept["told"]}  # what is told while this message is made goes into the next one
        message = self.message(max(last, now - SPAN_S), now) if now - at <= LATE_S else None
        with self.lock:
            if now - at <= LATE_S:  # else it goes into the next one
                self.kept = {"until": now, "told": [e for e in self.kept["told"] if id(e) not in said],
                             "blind": [[now, None]] if self.kept["blind"] and self.kept["blind"][-1][1] is None else []}
                self._save()
        if message is not None:
            self.post(message)

    # ---------- what it says ----------
    def message(self, since: float, now: float) -> dict | None:
        """None: neither the sentry nor a patrol was to go out, and nothing was told."""
        m = self.settings.messages()
        t = TEXT.get(m.language, TEXT["en"])
        sessions = [s for s in self.sessions(since - SPAN_S) if (s.ended or now) > since]
        runs = [r for r in self.runs(since) if not r.trial and r.outcome != "running"]
        with self.lock:
            told = [e for e in self.kept["told"] if e["at"] >= now - SPAN_S]  # none of them said yet, also one from just before the last
            blind = [(max(a, since), b or now) for a, b in self.kept["blind"] if (b or now) > since]
        out = not sessions and self._was_due(since, now)
        if not (sessions or runs or told or blind or out):
            return None
        things = [(e, *state) for e in told if (state := self._state(e, sessions, runs, since, t)) is not None]
        todo = [x for x in things if x[2]]
        lines = [t["item"].format(at=_hm(e["at"]), where=e["where"], what=e["what"], state=said) for e, said, _ in (todo + [x for x in things if not x[2]])[:LISTED]]
        if len(things) > LISTED:
            lines.append(t["more"].format(n=len(things) - LISTED))
        gaps = [t["blind"].format(a=_hm(a), b=_hm(b)) for a, b in blind]
        lines += self._sentry(sessions, since, t, gaps)
        if out:
            gaps.append(t["no_sentry"])
        for r in runs:
            lines += self._run(r, t, gaps, any(e["ref"] == r.id for e, *_ in things))
        noted = sum(self._noted(r, {e["target"] for e in told if e["ref"] == r.id}) for r in runs)
        last = [t["noted"].format(n=noted)] if noted else []
        span = t["last_night" if int(m.digest[:2] or 7) < 12 else "last_day"]
        key = "todo" if todo else "gaps" if gaps and not things else "seen_to" if things else "quiet"
        return {"title": t[key].format(span=span, n=len(todo) or len(things)), "description": "\n".join(lines + gaps + last)[:4000],
                "color": 0xFF9F0A if todo or gaps else 0x30D158, **({"url": f"{m.link}/?records=1"} if m.link else {})}

    def _was_due(self, since: float, now: float) -> bool:
        s, h = self.settings.sentry(), self.settings.hours()
        return s.scheduled and any(in_hours(since + k * 900.0, s, h) for k in range(int((now - since) // 900) + 1))

    def _state(self, e: dict, sessions: list, runs: list, since: float, t: dict) -> tuple[str, bool] | None:
        """What came of something told, and whether it still needs somebody; None: a model saw later that it was nothing."""
        key = (e["source"], e["ref"], e["target"])
        inc = next((i for i in reversed(self.incidents(since - 3600.0)) if (i.source, i.ref, i.target) == key), None)
        if inc is not None and inc.state == "closed":
            return t["closed"][inc.outcome or "real"], False
        if inc is not None and inc.state == "taken":
            return t["taken"].format(who=inc.taken_by or t["someone"]), False
        for s in sessions:
            if any(s.id == e["ref"] and ev.id == e["target"] and ev.standing and not ev.unsure for ev in s.events):
                return t["closed"]["fixed_thing"], False
        run = next((r for r in runs if r.id == e["ref"]), None)
        if run is not None:
            if any(x.id == e["target"] and x.normal for x in (*run.changes, *run.findings)):
                return t["closed"]["fixed_thing"], False
            if self._verdicts(run).get(e["target"]) == "normal":
                return None
        return t["open"], True

    def _sentry(self, sessions: list, since: float, t: dict, gaps: list[str]) -> list[str]:
        if not sessions:
            return []
        missed, home = [], 0
        for s in sessions:
            missed += [self.near(s.map_id, *p) for p in s.unreachable]
            home += sum(at >= since for at in s.home_failed)
            if s.outcome == "failed":
                gaps.append(t["failed"])
        missed = list(dict.fromkeys(missed))
        if missed:
            gaps.append(t["missed_points"].format(list=t["sep"].join(missed[:LISTED])))
        return [t["walks"].format(n=sum(w.started >= since for s in sessions for w in s.walks)),
                *([t["home_failed"].format(n=home)] if home else [])]

    def _run(self, r: P.PatrolRun, t: dict, gaps: list[str], found: bool) -> list[str]:
        why = self.why(r.reason.code) if r.reason else ""
        why = t["because"].format(why=why) if why else ""
        if r.outcome in ("skipped", "missed"):
            gaps.append(t["not_out"].format(at=_hm(r.started), name=r.name, why=why))
            return []
        said, names = self._verdicts(r), lambda ss: t["sep"].join(s.name for s in ss)
        here = [s for s in r.stops if s.state == "reached"]
        rest = {"unreached": [s for s in r.stops if s.state != "reached"],
                "unclear": [s for s in here if said.get(s.id) == "unclear"],
                "unjudged": [s for s in here if s.photos and s.id not in said] if self.judged() else []}
        if not found and r.outcome != "aborted" and not any(rest.values()):
            return [t["all"].format(at=_hm(r.started), name=r.name, n=len(here))]
        more = [t[k].format(list=names(ss)) for k, ss in rest.items() if ss]
        if r.outcome == "aborted":
            more.append(t["cut"].format(why=why))
        line = t["reached"].format(at=_hm(r.started), name=r.name, a=len(here), n=len(r.stops))
        if more:
            gaps.append(line + "".join(("" if t["sep"] == "、" else " ") + x for x in more))
            return []
        return [line]

    def _verdicts(self, r: P.PatrolRun) -> dict[str, str]:
        return {a.target: a.verdict for a in sorted(r.annotations, key=lambda a: a.at)}

    def _noted(self, r: P.PatrolRun, told: set[str]) -> int:
        """Changes in the record that nobody was told about, less those a model or somebody said were nothing."""
        said = self._verdicts(r)
        return (sum(not (c.normal or c.trial or c.id in told or said.get(c.id) == "normal") for c in r.changes)
                + sum(len(s.things) for s in r.seen if s.said != "normal"))
