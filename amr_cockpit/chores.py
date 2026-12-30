"""What else the assistant may do where the robot stands (docs/assistant.md, Small steps): watch for something that
moves, keep the spot as a place, write an incident down, check itself, find itself on the map again, follow somebody, its
volume, set down the shelf it carries.
"""
from __future__ import annotations

import math
import time
from typing import TYPE_CHECKING

import numpy as np

from . import protocol as P

if TYPE_CHECKING:
    from .server import Cockpit

WATCH_S, WATCH_MAX_S = 10.0, 120.0
FIRST_S = 1.5  # what stands there, and how its edges come and go in the lidar: seen for this long
BIN = math.radians(2.0)
MOVED_M = 0.25  # nearer or further by more than this in a direction: something moved there
MOVED_BINS, MOVED_SCANS = 2, 3  # in so many directions side by side, in so many scans one after another
PICTURE = 12.0  # grey levels a part of the picture changes by, over what the whole picture did
COMMAND_S = 60.0  # one of the robot's own commands
FRESH_S = 5.0

SAY = {
    "en": {"still": "nothing moved in {s} s", "moved": "something moved: {where}", "seen": "something changed in the picture",
           "kept": "kept this spot as “{name}”", "photo": "took a photo", "sent": "message sent", "docked": "already on its dock",
           "filed": "wrote it down as an incident", "good": "all in order", "bad": "to see to: {what}",
           "battery": "battery {n}%", "no_scan": "the lidar", "no_front": "the front camera", "no_back": "the back camera", "no_pose": "where it is on the map",
           "no_status": "the robot does not answer", "no_channel": "no notification channel", "errors": "{n} errors in the last 24 hours, the last: {last}",
           "found": "found itself on the map again", "vol": "volume {n}", "down": "the shelf is set down", "followed": "stopped following", "none": "it carries no shelf"},
    "zh-TW": {"still": "{s} 秒內沒有東西移動", "moved": "有東西移動：{where}", "seen": "畫面有變化",
              "kept": "已將這裡存成「{name}」", "photo": "拍了照片", "sent": "已發送通知", "docked": "已經在充電座上",
              "filed": "已記成一筆事件", "good": "一切正常", "bad": "需要處理：{what}",
              "battery": "電量 {n}%", "no_scan": "光達沒有資料", "no_front": "前鏡頭無畫面", "no_back": "後鏡頭無畫面", "no_pose": "不知道自己在地圖上的位置",
              "no_status": "機器人沒有回應", "no_channel": "尚未設定通知管道", "errors": "24 小時內有 {n} 次錯誤，最近一次：{last}",
              "found": "已重新定位", "vol": "音量 {n}", "down": "架子已放下", "followed": "已停止跟隨", "none": "目前沒有載架子"},
    "ja": {"still": "{s} 秒間、動くものはありませんでした", "moved": "何かが動きました：{where}", "seen": "映像に変化がありました",
           "kept": "この場所を「{name}」として保存しました", "photo": "写真を撮りました", "sent": "通知を送りました", "docked": "すでに充電ドックにいます",
           "filed": "対応が必要な件として記録しました", "good": "すべて正常です", "bad": "確認が必要：{what}",
           "battery": "バッテリー {n}%", "no_scan": "LiDAR のデータがありません", "no_front": "前カメラの映像がありません", "no_back": "後ろカメラの映像がありません", "no_pose": "地図上の位置が分かりません",
           "no_status": "ロボットの応答がありません", "no_channel": "通知先が未設定です", "errors": "24 時間以内にエラー {n} 件、最新：{last}",
           "found": "現在地を合わせ直しました", "vol": "音量 {n}", "down": "棚を置きました", "followed": "追従を終えました", "none": "棚を運んでいません"},
}


class Chores:
    """These steps of actions.Doer."""
    ck: Cockpit

    def _c(self, key: str, **kw) -> str:
        return SAY.get(self.lang(), SAY["en"])[key].format(**kw)

    def _watch(self, page, step, stopped, task):
        """Stand and look out: directions in which the lidar's distance changes, and parts of the picture that do."""
        from .actions import report  # noqa: PLC0415
        length = min(step.seconds or WATCH_S, WATCH_MAX_S)
        begun, first, base, run, hit = time.monotonic(), [], None, 0, None
        last_t, frames, seen = 0.0, [], False
        pose = self._pose()
        while time.monotonic() - begun < length and hit is None:
            if stopped():
                return report("stopped", "interrupted")
            t, pts = self.ck.robot.get("scan")
            if pts is not None and t != last_t:
                last_t, now = t, by_direction(np.asarray(pts, dtype=float).reshape(-1, 2))
                if time.monotonic() - begun < FIRST_S:
                    first.append(now)
                elif first:
                    base = spread(first) if base is None else base
                    at = moved(base, now)
                    run = run + 1 if at is not None else 0
                    hit = at if run >= MOVED_SCANS else None
            if (got := self._frame()) is not None:
                grey = _grey(got[0])
                if frames and changed(frames[0], grey) and changed(frames[-1], grey, PICTURE / 2):
                    seen = True
                    if last_t == 0.0:
                        break
                if not frames or time.monotonic() - begun < FIRST_S:
                    frames = [grey]
                frames = [frames[0], grey]
            time.sleep(0.1)
        name = self._keep(task, *f) if (hit is not None or seen) and (f := self._frame()) else None
        if hit is None and last_t == 0.0 and not frames:
            return report("failed", "no_camera", "neither the lidar nor the camera gives anything now")
        if hit is not None and pose is not None:
            what = {"zh-TW": "有東西", "ja": "何か"}.get(self.lang(), "it")
            said = self._c("moved", where=self._where_is(what, *hit).split("：")[-1].split("it: ")[-1])
        else:
            said = self._c("seen") if seen else self._c("still", s=round(length))
        return report("ok", note=said, found=said, photo=name, new=True)

    def _save_place(self, page, step, stopped, task):
        from .actions import report  # noqa: PLC0415
        pose = self._pose()
        if pose is None:
            return report("failed", "robot_error", "it does not know where it is")
        if page not in self.ck.admins:  # as on the page (access.py)
            return report("failed", "not_allowed", "saving a place is for an admin")
        if self.ck._on_dock():
            return report("failed", "on_dock", "this is the dock, which is saved already")
        if why := self.ck.keep_place(step.text or "", *pose, stands=True):
            return report("failed", why if why == "name_taken" else "unreachable", why.replace("_", " "))
        return report("ok", note=self._c("kept", name=step.text))

    def _incident(self, page, step, stopped, task):
        from .actions import report  # noqa: PLC0415
        jpg, pose = self.picture(), self._pose()
        name = self._save(task, jpg) if jpg else None
        near = self.nearest(pose[0], pose[1]) if pose else ""
        inc = self.ck.incidents.open("reported", "assistant", task, f"{time.time():.0f}", step.text or "", where=near,
                                     photo=f"/api/assistant/photos/{task}/{name}" if name else None, asked=True)
        return report("ok", note=self._c("filed"), photo=name) if inc else report("failed", "robot_error")

    def _check_self(self, page, step, stopped, task):
        from .actions import report  # noqa: PLC0415
        ck, now, bad = self.ck, time.time(), []
        t, status = ck.robot.get("status")
        if status is None or now - t > 2 * FRESH_S:
            return report("ok", note=self._c("no_status"), found=self._c("no_status"), new=True)
        docked = ck._on_dock()
        if not docked:  # on the dock the lidar may rest
            t, pts = ck.robot.get("scan")
            if pts is None or now - t > FRESH_S:
                bad.append(self._c("no_scan"))
        for cam in ck.robot.cameras:
            resting = docked and getattr(ck.robot, "rest_on_dock", False)
            if not resting and self._frame(cam.id) is None:
                bad.append(self._c(f"no_{cam.role}"))
        if self._pose() is None:
            bad.append(self._c("no_pose"))
        if not ck.alerts.channels.ready():
            bad.append(self._c("no_channel"))
        errors = ck.health.window(24).errors
        if errors:
            last = max(errors, key=lambda e: e.last)
            text = last.texts.get(self.lang()) or last.texts.get("en") or str(last.code)
            bad.append(self._c("errors", n=sum(e.times for e in errors), last=text))
        sep = {"zh-TW": "；", "ja": "；"}.get(self.lang(), "; ")
        said = (self._c("battery", n=status.get("battery")) + sep if status.get("battery") is not None else "") + (
            self._c("bad", what=sep.join(bad)) if bad else self._c("good"))
        return report("ok", note=said, found=said, new=True)

    def _done(self, stopped) -> str:
        """Wait for a command of the robot's own to begin and end: "" when it did, else why not."""
        t0, begun = time.monotonic(), False
        while time.monotonic() - t0 < COMMAND_S:
            if stopped():
                self.ck.robot.cancel()
                return "interrupted"
            _, status = self.ck.robot.get("status")
            running = bool(status and status["command"])
            begun = begun or running
            if not running and (begun or time.monotonic() - t0 > 3.0):
                return ""
            time.sleep(0.1)
        self.ck.robot.cancel()
        return "timeout"

    def _relocalize(self, page, step, stopped, task):
        from .actions import report  # noqa: PLC0415
        if self.ck._on_dock():
            return report("failed", "on_dock", "on its dock it knows where it is")
        res = self.ck.robot.relocalize()
        if not res.ok:
            return report("failed", "robot_error", f"refused (code {res.code})")
        if why := self._done(stopped):
            return report("stopped" if why == "interrupted" else "failed", why)
        pose = self._pose()
        near = self.nearest(pose[0], pose[1]) if pose else ""
        return report("ok", note=self._c("found"), found=f"{self._c('found')} ({near})", new=True)

    def _follow(self, page, step, stopped, task):
        """Follow whoever stands in front, until somebody says or presses stop, or it loses them."""
        from .actions import report  # noqa: PLC0415
        ck = self.ck
        res = ck.follow.start(self.lang(), lambda: ck.teleop.depart(None))
        if not res.ok:
            return report("failed", "not_supported" if res.detail == "follow_unavailable" else "busy", (res.detail or "refused").replace("_", " "))
        end = time.monotonic() + step.seconds if step.seconds else math.inf
        while ck.follow.state()[0] is not None:
            if stopped() or time.monotonic() > end:
                ck.follow.stop()
                wait = time.monotonic() + 5.0
                while ck.follow.state()[0] is not None and time.monotonic() < wait:
                    time.sleep(0.05)
                return report("stopped", "interrupted") if stopped() else report("ok", note=self._c("followed"))
            time.sleep(0.2)
        ended = ck.follow.state()[1]
        why = ended.reason if ended else "stopped"
        if why == "stopped":
            return report("ok", note=self._c("followed"))
        code = {"no_sensors": "robot_error", "dock": "on_dock"}.get(why, why)
        return report("stopped" if code in ("taken_over",) else "failed", code, why.replace("_", " "))

    def _volume(self, page, step, stopped, task):
        from .actions import report  # noqa: PLC0415
        self.ck.robot.set_volume(step.level if step.level is not None else 5)
        return report("ok", note=self._c("vol", n=self.ck.robot.volume()))

    def _put_down(self, page, step, stopped, task):
        """The shelf it carries set down where it stands, then out from under it."""
        from .actions import report  # noqa: PLC0415
        ck = self.ck
        _, status = ck.robot.get("status")
        shelf = ck.shelves.get((status or {}).get("shelf") or "")
        if shelf is None:
            return report("failed", "not_supported", self._c("none"))
        res = ck.robot.put_down_shelf(shelf.id)
        if not res.ok:
            return report("failed", "shelf_not_set_down", f"refused (code {res.code})")
        if why := self._done(stopped):
            return report("stopped" if why == "interrupted" else "failed", why)
        _, status = ck.robot.get("status")
        if status and status.get("shelf"):
            return report("failed", "shelf_not_set_down")
        if not ck._out_from_under(shelf, lambda: not stopped()):
            return report("failed", "shelf_under")
        return report("ok", note=self._c("down"))


def by_direction(pts: np.ndarray) -> np.ndarray:
    """The nearest point in each direction, BIN wide (inf where there is none)."""
    out = np.full(round(2 * math.pi / BIN), np.inf)
    if len(pts):
        k = ((np.arctan2(pts[:, 1], pts[:, 0]) + math.pi) / BIN).astype(int) % len(out)
        np.minimum.at(out, k, np.hypot(pts[:, 0], pts[:, 1]))
    return out


def spread(scans: list[np.ndarray]) -> tuple[np.ndarray, np.ndarray]:
    """The nearest and the furthest each direction and the ones beside it read in `scans`: at an edge, and on glass, a lidar
    that stands still reads now one thing and now the other (2026-12-24, an empty office: something "moved" in 6 scans of 10)."""
    a = np.stack(scans)
    near, far = a.min(axis=0), np.where(np.isfinite(a), a, 0.0).max(axis=0)
    return np.minimum(near, np.minimum(np.roll(near, 1), np.roll(near, -1))), np.maximum(far, np.maximum(np.roll(far, 1), np.roll(far, -1)))


def moved(base: tuple[np.ndarray, np.ndarray], now: np.ndarray) -> tuple[float, float] | None:
    """(bearing, distance) of what is not where it was (`spread`): nearer, or gone, in MOVED_BINS directions side by side."""
    near, far = base
    read = np.isfinite(now)
    came = read & (now < 8.0) & (np.minimum(near, 12.0) - np.where(read, now, 0.0) > MOVED_M)
    went = read & (far > 0) & (far < 8.0) & (np.where(read, now, 0.0) - far > MOVED_M)
    for hit, at in ((came, now), (went, far)):
        side = hit.copy()
        for k in range(1, MOVED_BINS):
            side &= np.roll(hit, -k)
        if side.any():
            i = int(np.argmin(np.where(side, at, np.inf)))
            return (i + MOVED_BINS / 2) * BIN - math.pi, float(at[i])
    return None


def _grey(jpg: bytes) -> np.ndarray:
    from .actions import _grey as grey  # noqa: PLC0415
    return grey(jpg)


def changed(a: np.ndarray, b: np.ndarray, by: float = PICTURE) -> bool:
    """Whether a part of the picture (3 of its 64 x 36 blocks or more) changed by more than the whole of it did."""
    d = b - a
    return int((np.abs(d - np.median(d)) > by).sum()) >= 3
