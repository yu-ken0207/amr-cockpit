"""Reports to hand on (docs/reports.md): a sentry night, a patrol run, or a span of days, worked out from the records
the cockpit already keeps, as numbers and rows. report_pdf.py lays them out as a PDF; the rows go out as CSV.

The numbers, which people may take as formal figures, are defined once here and written at the end of every report:

- Availability: the minutes the robot could be reached and showed no error, over the minutes the cockpit was
  watching less the robot's own daily restart ([robot] restarts). The cockpit writes a health sample a minute;
  minutes it was not running have no sample and are listed apart, not counted.
- Patrol completion: runs that went round (some stops not reached included) over all scheduled runs. Missed,
  skipped and aborted runs count as not completed; trial and manual runs are left out.
- Stops reached: of the scheduled runs that set off, the stops reached over the stops they had.
- Sentry coverage: the points seen at least once in a stretch over its points (a night: the best of its stretches).
- Time out: the minutes walking over the length of the stretches (resting on the dock counts, so it is low).
- Longest unseen: the longest a point went between two passes (recorded by the sentry since this version).
- False alarms: events somebody marked as fixed; events nobody marked are unconfirmed, counted as neither.
"""
from __future__ import annotations

import collections
import csv
import io
import math
from dataclasses import dataclass, field
from datetime import date, datetime, time as dtime, timedelta

from . import protocol as P

LANGS = ("en", "zh-TW", "ja")

TEXT: dict[str, dict] = {
    "zh-TW": {
        "night": "哨兵報告", "run": "巡檢報告", "period": "期間報告",
        "made": "產生於 {at}", "to": "至", "days": "（{n} 天）",
        "beside": "{name}旁", "away": "{name}{way}約 {d:.0f} 公尺",
        "off": "離{name}約 {d:.0f} 公尺", "nowhere": "附近沒有已存的地點",
        "ways": ["右方", "右上方", "上方", "左上方", "左方", "左下方", "下方", "右下方"],
        "unplaced": "地圖上 ({x:.1f}, {y:.1f})",
        "tile": {"coverage": "點位覆蓋率", "out": "外出時間佔比", "unseen": "最長未查看間隔", "events": "異常",
                 "unreached": "未到達的位置", "availability": "可用度", "completion": "巡檢完成率", "stops": "點位到達率",
                 "sentry": "哨兵", "outcome": "結果", "distance": "距離", "time": "時間"},
        "seen_of": "{seen} / {points} 個點位至少看過一次", "walked": "行走 {t}，{n} 趟", "told": "已通知 {n} 件",
        "home_failed": "回充電座失敗 {n} 次", "reachable": "已連線且無錯誤的時間", "of_runs": "{a} / {b} 次排定的巡檢",
        "of_stops": "{a} / {b} 個點位", "nights": "{n} 晚", "avg_cov": "平均覆蓋 {p}", "marked": "標示為誤報 {n} 件",
        "count": "{n} 件", "places": "{n} 個", "minutes": "{m} 分", "hours": "{h} 小時 {m} 分",
        "attention": "需要注意", "quiet": "此期間未偵測到人員、冒煙或倒地。", "unreached_at": "未到達：{where}",
        "home_failed_at": "回充電座失敗 {n} 次（{at}），之後已返回。", "timeline": "當晚經過",
        "how": "各時段狀態", "walks": "每一趟", "areas": "重點區域準時率", "no_areas": "尚未設定重點區域。",
        "area_line": "{name}：每 {every} 分鐘查看一次，逾時 {late} 次，最長 {worst} 分鐘未查看",
        "method": "算法", "no_note": "（無說明）", "standing": "已標示為固定物品（誤報）", "unconfirmed": "未確認",
        "lanes": {"sentry": "哨兵", "patrol": "巡檢", "pause": "暫停", "own": "離線自主", "battery": "電量"},
        "keys": {"walk": "行走", "rest": "在充電座休息", "patrol": "巡檢", "pause": "暫停", "own": "交給機器人自主"},
        "map_keys": "□ 巡檢點位　■ 充電座　× 未到達　● 異常", "ramp": ["{a} 走的路線", "{b}"],
        "heat_keys": "紅色越深：哨兵越常走過\n× 未到達，次數越多畫得越大；編號對應下方的表\n□ 巡檢點位　■ 充電座",
        "unreached_list": "多次未到達的位置", "times": "{n} 次",
        "line": {"start": "開始哨兵（{how}）", "end": "哨兵結束：{outcome}", "pause": "暫停：{why}（{t}）",
                 "home_failed": "回充電座失敗，稍後再試", "patrol": "巡檢「{name}」：{outcome}"},
        "how_started": {"schedule": "排程", "manual": "手動"},
        "walk_head": ["出發", "回來", "時間", "距離", "經過點位（次）", "原因"],
        "walk_why": {"turn": "例行巡邏", "priority": "重點區域到期", "resume": "暫停後繼續"},
        "kind": {"person": "偵測到人員", "person_down": "疑似有人倒地", "smoke": "冒煙或火光"},
        "patrol_out": {"completed": "完成", "incomplete": "完成（部分點位未到達）", "aborted": "中途停止", "skipped": "略過",
                       "missed": "錯過", "running": "進行中"},
        "sentry_out": {"done": "時間到結束", "handed_over": "交給機器人自主", "stopped": "手動停止", "failed": "失敗",
                       "running": "未正常結束"},
        "pause_why": {"patrol": "巡檢優先", "someone": "有人操作", "someone_else": "有人從其他地方控制", "estop": "緊急停止",
                      "battery": "電量不足", "stuck": "卡住", "guard": "警戒中"},
        "charts": {"patrols": "每天的巡檢", "availability": "每天的可用度", "events": "每晚的異常", "walking": "每晚哨兵行走時間"},
        "series": {"completed": "完成", "incomplete": "部分點位未到達", "bad": "未完成", "person": "偵測到人員",
                   "smoke": "冒煙或火光", "person_down": "疑似倒地", "walk": "行走"},
        "unit_events": " 件", "unit_hours": " 小時",
        "patrols": "巡檢", "result_head": ["結果", "次數", "佔排定"], "why_not": "未完成原因：{list}",
        "manual": "另有手動巡檢 {n} 次，不計入完成率。", "sentry": "哨兵",
        "sentry_line": "{nights} 晚、{n} 段；行走 {walk}，外出時間佔比 {out}。各段結束方式：{list}",
        "kinds_line": "異常分類：{list}", "none": "無",
        "false_line": "誤報：{a} 件已標示為固定物品；{b} 件未確認。",
        "incidents_head": "事件處理", "false_rate": "誤報率 {p}",
        "incidents_line": "事件 {n} 件：已結案 {closed} 件（屬實 {real}、誤報 {false_alarm}、固定物品 {fixed}），未結案 {open} 件。"
                          "平均 {take} 有人接手、{close} 結案；逾時無人接手 {late} 件。",
        "outcome": {"real": "屬實", "false_alarm": "誤報", "fixed_thing": "固定物品", "open": "未結案"},
        "health": "機器人運作狀態",
        "health_line": "駕駛台記錄了 {samples} 分鐘（另有約 {off} 分鐘駕駛台未運作，不計入可用度）。{restarts}"
                       "其中已連線 {up} 分鐘、已連線且無錯誤 {ok} 分鐘。最低電量 {battery}。",
        "restarts_line": "扣掉每天固定重開的 {a}–{b} 後 {n} 分鐘，",
        "errors_line": "最常出現的錯誤：{list}", "error": "{text}（{n} 次）",
        "recent": "異常（最近 {n} 件）", "stretches": "每段哨兵",
        "stretch_head": ["開始", "結束", "結束方式", "看過點位", "異常", "未到達"],
        "stops_head": ["點位", "結果", "時間", "說明"], "stop_state": {"reached": "已到達", "skipped": "未到達", "not_started": "未開始"},
        "finding": {"obstacle": "走道出現新物品", "person": "遇到人員", "stuck": "卡住", "detour": "繞路"}, "findings": "沿路發現", "changes": "與前幾趟比較", "changes_line": "與前 {n} 趟同時段巡檢相比：新增 {a} 處、減少 {b} 處",
        "photos": "點位照片", "run_line": "{name}　{trigger}　{start}–{end}",
        "trigger": {"schedule": "排程", "manual": "手動"},
        "methods": {
            "availability": "可用度：已連線且無錯誤的分鐘 ÷（駕駛台記錄的分鐘 − 每天固定重開的時段）。駕駛台每分鐘記一筆；駕駛台未運作的時間不計入，另外列出。",
            "completion": "巡檢完成率：跑完的次數（含部分點位未到達）÷ 全部排定的次數；錯過、略過、中途停止都算未完成。試跑和手動巡檢不算。",
            "stops": "點位到達率：有出發的排定巡檢裡，到達的點位 ÷ 應到達的點位。",
            "coverage": "點位覆蓋率：至少看過一次的點位 ÷ 全部點位（機器人經過點位 1.5 m 內算看過）；同一晚有幾段時取最高的一段，期間報告取各段平均。",
            "out": "外出時間佔比：實際行走的時間 ÷ 哨兵時段的長度；休息、暫停也計入分母，因此數值偏低屬正常。",
            "unseen": "最長未查看間隔：同一個點位兩次經過之間的最長間隔（此版本起才有紀錄）。",
            "night": "一晚：哨兵設定的開始時間到隔天的結束時間。機器人離線自主後會開始新的一段，報告將同一晚的各段合併計算。",
            "nights": "每晚：從當天中午到隔天中午算同一晚，日期標當天。",
            "false": "誤報率：結案為「誤報」或「固定物品」的事件 ÷ 已結案的事件；未結案的事件與未列為事件的通知不計入。"
                     "此版本之前的通知只看是否標示為固定物品。",
            "incidents": "接手與結案時間：從通知傳送到有人按「接手處理」（直接結案也算）、到結案的平均時間。"
                         "逾時無人接手：在提醒間隔內無人接手而再次提醒的事件。",
            "where": "位置：以最近的巡檢點位或已儲存的地點描述，方向依地圖的上下左右。",
        },
        "csv": {"time": "時間", "kind": "類別", "what": "內容", "where": "位置", "x": "x", "y": "y", "date": "日期",
                "scheduled": "排定巡檢", "completed": "完成", "incomplete": "部分點位未到達", "not_completed": "未完成",
                "availability": "可用度", "walking_h": "哨兵行走小時", "events": "異常", "unreached": "未到達",
                "stop": "點位", "state": "結果", "note": "說明", "photo": "照片",
                "k_walk": "行走", "k_event": "異常", "k_unreached": "未到達", "k_pause": "暫停", "k_patrol": "巡檢",
                "k_stretch": "哨兵", "k_home_failed": "回充電座失敗"},
    },
    "en": {
        "night": "Sentry report", "run": "Patrol report", "period": "Report for a span",
        "made": "made {at}", "to": "to", "days": " ({n} days)",
        "beside": "by {name}", "away": "{d:.0f} m {way} of {name}",
        "off": "about {d:.0f} m from {name}", "nowhere": "no saved place nearby",
        "ways": ["right", "up and right", "up", "up and left", "left", "down and left", "down", "down and right"],
        "unplaced": "map ({x:.1f}, {y:.1f})",
        "tile": {"coverage": "Coverage", "out": "Time out", "unseen": "Longest unseen", "events": "Events",
                 "unreached": "Not reached", "availability": "Availability", "completion": "Patrols completed",
                 "stops": "Stops reached", "sentry": "Sentry", "outcome": "Outcome", "distance": "Distance", "time": "Time"},
        "seen_of": "{seen} / {points} points seen at least once", "walked": "walking {t}, {n} walks", "told": "{n} told",
        "home_failed": "dock missed {n}×", "reachable": "reachable with no error", "of_runs": "{a} / {b} scheduled runs",
        "of_stops": "{a} / {b} stops", "nights": "{n} nights", "avg_cov": "coverage {p} on average", "marked": "{n} marked false",
        "count": "{n}", "places": "{n}", "minutes": "{m} min", "hours": "{h} h {m} min",
        "attention": "To look at", "quiet": "Nobody, no smoke and nobody lying down seen.", "unreached_at": "Not reached: {where}",
        "home_failed_at": "Missed the dock {n}× ({at}), then got onto it.", "timeline": "The night",
        "how": "Hour by hour", "walks": "Every walk", "areas": "Priority areas", "no_areas": "No priority areas set.",
        "area_line": "{name}: to be seen every {every} min, late {late}×, longest unseen {worst} min",
        "method": "How the numbers are worked out", "no_note": "(no note)", "standing": "Marked as fixed (false alarm)",
        "unconfirmed": "Unconfirmed",
        "lanes": {"sentry": "Sentry", "patrol": "Patrol", "pause": "Paused", "own": "On its own", "battery": "Battery"},
        "keys": {"walk": "walking", "rest": "resting on the dock", "patrol": "patrol", "pause": "paused", "own": "on its own"},
        "map_keys": "□ patrol stop   ■ dock   × not reached   ● event", "ramp": ["path at {a}", "{b}"],
        "heat_keys": "Darker red: walked more often\n× not reached, larger when more often; numbers as in the table below\n□ patrol stop   ■ dock",
        "unreached_list": "Places not reached, most often first", "times": "{n}×",
        "line": {"start": "Sentry starts ({how})", "end": "Stretch ends: {outcome}", "pause": "Paused: {why} ({t})",
                 "home_failed": "Missed the dock; tries again", "patrol": "Patrol “{name}”: {outcome}"},
        "how_started": {"schedule": "schedule", "manual": "by hand"},
        "walk_head": ["Out", "Back", "Time", "Distance", "Points passed", "Why"],
        "walk_why": {"turn": "its turn", "priority": "priority area due", "resume": "after a pause"},
        "kind": {"person": "Somebody there", "person_down": "Somebody lying down perhaps", "smoke": "Smoke or flames"},
        "patrol_out": {"completed": "completed", "incomplete": "completed, some stops not reached", "aborted": "aborted",
                       "skipped": "skipped", "missed": "missed", "running": "running"},
        "sentry_out": {"done": "its hours ended", "handed_over": "the robot on its own", "stopped": "stopped",
                       "failed": "failed", "running": "did not end properly"},
        "pause_why": {"patrol": "a patrol first", "someone": "somebody driving", "someone_else": "driven from elsewhere",
                      "estop": "emergency stop", "battery": "battery low", "stuck": "stuck", "guard": "standing guard"},
        "charts": {"patrols": "Patrols a day", "availability": "Availability a day", "events": "Events a night",
                   "walking": "Sentry walking a night"},
        "series": {"completed": "completed", "incomplete": "some stops not reached", "bad": "not completed",
                   "person": "somebody", "smoke": "smoke", "person_down": "lying down", "walk": "walking"},
        "unit_events": "", "unit_hours": " h",
        "patrols": "Patrols", "result_head": ["Outcome", "Runs", "Share"], "why_not": "Why not completed: {list}",
        "manual": "And {n} manual runs, not counted.", "sentry": "Sentry",
        "sentry_line": "{nights} nights, {n} stretches; walking {walk}, time out {out}. Ends: {list}",
        "kinds_line": "Events: {list}", "none": "none",
        "false_line": "False alarms: {a} marked as fixed; {b} not marked (unconfirmed).",
        "incidents_head": "Incidents", "false_rate": "false alarms {p}",
        "incidents_line": "{n} incidents: {closed} closed ({real} real, {false_alarm} false alarms, {fixed} fixed things), "
                          "{open} open. Taken in {take} and closed in {close} on average; {late} not taken in time.",
        "outcome": {"real": "real", "false_alarm": "false alarm", "fixed_thing": "fixed thing", "open": "open"},
        "health": "The robot's health",
        "health_line": "The cockpit wrote {samples} minutes (about {off} more it was not running, not counted). {restarts}"
                       "Reachable {up} minutes, reachable with no error {ok}. Lowest battery {battery}.",
        "restarts_line": "Less its daily restart {a}–{b}: {n} minutes. ",
        "errors_line": "Errors most often: {list}", "error": "{text} ({n}×)",
        "recent": "Events (latest {n})", "stretches": "Every stretch",
        "stretch_head": ["Start", "End", "How it ended", "Points seen", "Events", "Not reached"],
        "stops_head": ["Stop", "Result", "Time", "Note"], "stop_state": {"reached": "reached", "skipped": "not reached", "not_started": "not started"},
        "finding": {"obstacle": "something new in the corridor", "person": "somebody met", "stuck": "stuck", "detour": "a detour"}, "findings": "Found on the way", "changes": "Against earlier runs", "changes_line": "Against the last {n} runs at this time: {a} new, {b} gone",
        "photos": "Stop photos", "run_line": "{name}   {trigger}   {start}–{end}",
        "trigger": {"schedule": "scheduled", "manual": "by hand"},
        "methods": {
            "availability": "Availability: minutes the robot could be reached with no error ÷ (minutes the cockpit wrote − its daily restart). A sample a minute; minutes the cockpit was not running have none and are listed apart.",
            "completion": "Patrols completed: runs that went round (some stops not reached included) ÷ all scheduled runs; missed, skipped and aborted count as not completed. Trial and manual runs are left out.",
            "stops": "Stops reached: in scheduled runs that set off, stops reached ÷ stops.",
            "coverage": "Coverage: points seen at least once ÷ all points (within 1.5 m counts as seen); a night of several stretches takes the best, a span the average.",
            "out": "Time out: walking ÷ the length of the stretches; resting and patrols first count, so it is low.",
            "unseen": "Longest unseen: the longest a point went between two passes (recorded since this version).",
            "night": "A night: from the sentry's start to its end the next morning. When the robot restarts or cannot reach the cockpit, it carries on by itself and a new stretch starts after; a night counts its stretches together.",
            "nights": "A night in the charts: noon to noon, dated by its first day.",
            "false": "False alarm rate: incidents closed as a false alarm or a fixed thing over the incidents closed; open ones, "
                     "and alerts of kinds that are not incidents, are left out. Before this version there were no incidents: "
                     "only whether an event was marked as fixed.",
            "incidents": "Time to take and to close: from the message to somebody pressing Take it (closing it counts too), and "
                         "to closing it, on average. Not taken in time: incidents nobody took within the reminder time, so a "
                         "reminder went out.",
            "where": "Places: by the nearest patrol stop or saved place, the way as on the map.",
        },
        "csv": {"time": "time", "kind": "kind", "what": "what", "where": "where", "x": "x", "y": "y", "date": "date",
                "scheduled": "scheduled patrols", "completed": "completed", "incomplete": "some stops not reached",
                "not_completed": "not completed", "availability": "availability", "walking_h": "sentry walking h",
                "events": "events", "unreached": "not reached", "stop": "stop", "state": "result", "note": "note",
                "photo": "photo", "k_walk": "walk", "k_event": "event", "k_unreached": "not reached", "k_pause": "pause",
                "k_patrol": "patrol", "k_stretch": "sentry", "k_home_failed": "dock missed"},
    },
    "ja": {
        "night": "見回りレポート", "run": "巡回レポート", "period": "期間レポート",
        "made": "作成 {at}", "to": "〜", "days": "（{n} 日）",
        "beside": "{name}のそば", "away": "{name}の{way} 約 {d:.0f} m",
        "off": "{name}から約 {d:.0f} m", "nowhere": "近くに登録した場所なし",
        "ways": ["右", "右上", "上", "左上", "左", "左下", "下", "右下"],
        "unplaced": "地図 ({x:.1f}, {y:.1f})",
        "tile": {"coverage": "ポイント網羅率", "out": "外出時間の割合", "unseen": "最長の見ていない間隔", "events": "異常",
                 "unreached": "到達できなかった場所", "availability": "稼働率", "completion": "巡回完了率", "stops": "ポイント到達率",
                 "sentry": "見回り", "outcome": "結果", "distance": "距離", "time": "時間"},
        "seen_of": "{seen} / {points} ポイントを一度以上確認", "walked": "走行 {t}、{n} 回", "told": "通知 {n} 件",
        "home_failed": "ドックに戻れず {n} 回", "reachable": "接続でき、エラーのない時間", "of_runs": "予定 {b} 回中 {a} 回",
        "of_stops": "{b} ポイント中 {a}", "nights": "{n} 晩", "avg_cov": "平均網羅率 {p}", "marked": "誤報として登録 {n} 件",
        "count": "{n} 件", "places": "{n} か所", "minutes": "{m} 分", "hours": "{h} 時間 {m} 分",
        "attention": "確認が必要なこと", "quiet": "人、煙、倒れた人は検出されませんでした。", "unreached_at": "到達できず：{where}",
        "home_failed_at": "ドックに戻れず {n} 回（{at}）、その後戻りました。", "timeline": "この夜の経過",
        "how": "時間ごとの様子", "walks": "各回の走行", "areas": "重点エリアの時間どおり率", "no_areas": "重点エリアは設定されていません。",
        "area_line": "{name}：{every} 分ごとに確認、遅れ {late} 回、最長 {worst} 分",
        "method": "計算方法", "no_note": "（説明なし）", "standing": "固定物として登録（誤報）", "unconfirmed": "未確認",
        "lanes": {"sentry": "見回り", "patrol": "巡回", "pause": "一時停止", "own": "オフライン自律", "battery": "バッテリー"},
        "keys": {"walk": "走行", "rest": "ドックで休憩", "patrol": "巡回", "pause": "一時停止", "own": "オフライン自律"},
        "map_keys": "□ 巡回ポイント　■ ドック　× 到達できず　● 異常", "ramp": ["{a} の経路", "{b}"],
        "heat_keys": "赤が濃いほどよく通った場所\n× 到達できず、回数が多いほど大きく；番号は下の表と対応\n□ 巡回ポイント　■ ドック",
        "unreached_list": "何度も到達できなかった場所", "times": "{n} 回",
        "line": {"start": "見回り開始（{how}）", "end": "この区間の終了：{outcome}", "pause": "一時停止：{why}（{t}）",
                 "home_failed": "ドックに戻れず、あとで再試行", "patrol": "巡回「{name}」：{outcome}"},
        "how_started": {"schedule": "スケジュール", "manual": "手動"},
        "walk_head": ["出発", "帰着", "時間", "距離", "通過ポイント（回）", "理由"],
        "walk_why": {"turn": "外出の番", "priority": "重点エリアの時間", "resume": "一時停止のあと"},
        "kind": {"person": "人を検出", "person_down": "倒れている人の可能性", "smoke": "煙または炎を検出"},
        "patrol_out": {"completed": "完了", "incomplete": "完了（一部ポイント未到達）", "aborted": "途中で終了", "skipped": "スキップ",
                       "missed": "実行されず", "running": "実行中"},
        "sentry_out": {"done": "時間どおり終了", "handed_over": "オフライン自律へ", "stopped": "手動で停止", "failed": "失敗",
                       "running": "正常に終了せず"},
        "pause_why": {"patrol": "巡回を優先", "someone": "操作中", "someone_else": "ほかの場所から操作", "estop": "非常停止",
                      "battery": "バッテリー不足", "stuck": "動けなくなった", "guard": "警戒中"},
        "charts": {"patrols": "日ごとの巡回", "availability": "日ごとの稼働率", "events": "夜ごとの異常", "walking": "夜ごとの見回り走行時間"},
        "series": {"completed": "完了", "incomplete": "一部未到達", "bad": "未完了", "person": "人", "smoke": "煙・炎",
                   "person_down": "倒れている人", "walk": "走行"},
        "unit_events": " 件", "unit_hours": " 時間",
        "patrols": "巡回", "result_head": ["結果", "回数", "予定に対する割合"], "why_not": "未完了の理由：{list}",
        "manual": "ほかに手動の巡回 {n} 回（完了率には含めません）。", "sentry": "見回り",
        "sentry_line": "{nights} 晩、{n} 区間；走行 {walk}、外出時間の割合 {out}。各区間の終わり方：{list}",
        "kinds_line": "異常の内訳：{list}", "none": "なし",
        "false_line": "誤報：固定物として登録 {a} 件；未登録 {b} 件（未確認）。",
        "incidents_head": "インシデント対応", "false_rate": "誤報率 {p}",
        "incidents_line": "インシデント {n} 件：完了 {closed} 件（本物 {real}、誤報 {false_alarm}、固定物 {fixed}）、未完了 {open} 件。"
                          "対応開始まで平均 {take}、完了まで {close}；時間内に誰も対応しなかったもの {late} 件。",
        "outcome": {"real": "本物", "false_alarm": "誤報", "fixed_thing": "固定物", "open": "未完了"},
        "health": "ロボットの稼働状況",
        "health_line": "コックピットが記録したのは {samples} 分（ほかに約 {off} 分はコックピットが動いておらず、稼働率に含めません）。{restarts}"
                       "うち接続できた {up} 分、接続できエラーのない {ok} 分。最低バッテリー {battery}。",
        "restarts_line": "毎日の定期再起動 {a}–{b} を除くと {n} 分、",
        "errors_line": "よく出たエラー：{list}", "error": "{text}（{n} 回）",
        "recent": "異常（最新 {n} 件）", "stretches": "見回りの各区間",
        "stretch_head": ["開始", "終了", "終わり方", "確認ポイント", "異常", "未到達"],
        "stops_head": ["ポイント", "結果", "時刻", "説明"], "stop_state": {"reached": "到達", "skipped": "未到達", "not_started": "未開始"},
        "finding": {"obstacle": "通路に新しい物", "person": "人に遭遇", "stuck": "動けなくなった", "detour": "迂回"}, "findings": "途中で見つかったもの", "changes": "前の回との比較", "changes_line": "同じ時間帯の前 {n} 回と比べて：増えた所 {a}、減った所 {b}",
        "photos": "ポイントの写真", "run_line": "{name}　{trigger}　{start}–{end}",
        "trigger": {"schedule": "スケジュール", "manual": "手動"},
        "methods": {
            "availability": "稼働率：ロボットに接続でき、エラーのない分 ÷（コックピットが記録した分 − 毎日の定期再起動）。1 分ごとに記録；コックピットが動いていない時間は記録がなく、別に示します。",
            "completion": "巡回完了率：最後まで回った回数（一部ポイント未到達を含む）÷ 予定したすべての回数；実行されず・スキップ・途中終了は未完了。試走と手動の巡回は含めません。",
            "stops": "ポイント到達率：出発した予定の巡回で、到達したポイント ÷ 予定のポイント。",
            "coverage": "ポイント網羅率：一度以上確認したポイント ÷ 全ポイント（1.5 m 以内を通れば確認）；一晩に複数区間あるときは最も高い区間、期間は平均。",
            "out": "外出時間の割合：走行時間 ÷ 見回りの時間；休憩や巡回の優先も分母に入るため、通常は低めです。",
            "unseen": "最長の見ていない間隔：同じポイントを二度通る間の最長の時間（このバージョンから記録）。",
            "night": "一晩：見回りの開始時刻から翌朝の終了時刻まで。ロボットの再起動やコックピットとの切断ではロボット上のプログラムが引き継ぎ、戻ったあと新しい区間が始まります；同じ夜の区間はまとめて数えます。",
            "nights": "グラフの夜：その日の正午から翌日の正午まで、最初の日の日付。",
            "false": "誤報率：「誤報」または「固定物」として完了したインシデント ÷ 完了したインシデント。未完了のもの、インシデントにならない種類の通知は数えません。"
                     "このバージョンより前はインシデントがないため、固定物として登録されたかどうかだけで見ます。",
            "incidents": "対応開始・完了までの時間：通知から「対応する」が押されるまで（そのまま完了も含む）と、完了までの平均。"
                         "時間内に誰も対応しなかった：お知らせの間隔内に誰も対応せず、お知らせが送られたインシデント。",
            "where": "場所：いちばん近い巡回ポイントか保存した場所で示し、方向は地図の上下左右。",
        },
        "csv": {"time": "時刻", "kind": "種類", "what": "内容", "where": "場所", "x": "x", "y": "y", "date": "日付",
                "scheduled": "予定の巡回", "completed": "完了", "incomplete": "一部未到達", "not_completed": "未完了",
                "availability": "稼働率", "walking_h": "見回り走行時間", "events": "異常", "unreached": "未到達",
                "stop": "ポイント", "state": "結果", "note": "説明", "photo": "写真",
                "k_walk": "走行", "k_event": "異常", "k_unreached": "未到達", "k_pause": "一時停止", "k_patrol": "巡回",
                "k_stretch": "見回り", "k_home_failed": "ドックに戻れず"},
    },
}


def text(lang: str) -> dict:
    return TEXT.get(lang, TEXT["en"])


# ---------- where a spot is, in words ----------
class Where:
    """A spot by the nearest named place a person knows: a patrol stop or a saved place. The way is as on the map
    (up, left …): a map has no north of its own."""

    def __init__(self, landmarks: list[tuple[str, float, float]], t: dict):
        self.landmarks = [(n, x, y) for n, x, y in landmarks if n]
        self.t = t

    def __call__(self, x: float, y: float) -> str:
        if not self.landmarks:
            return self.t["unplaced"].format(x=x, y=y)
        name, lx, ly = min(self.landmarks, key=lambda m: math.hypot(m[1] - x, m[2] - y))
        d = math.hypot(lx - x, ly - y)
        if d < 1.5:
            return self.t["beside"].format(name=name)
        way = self.t["ways"][int(((math.degrees(math.atan2(y - ly, x - lx)) + 22.5) % 360) // 45)]
        return self.t["away"].format(name=name, way=way, d=d)

    def near(self, x: float, y: float) -> str:
        """The same without a way, for where no map is beside the words: "up" says nothing to somebody in the room."""
        if not self.landmarks:
            return self.t["nowhere"]
        name, d = min(((n, math.hypot(lx - x, ly - y)) for n, lx, ly in self.landmarks), key=lambda m: m[1])
        return self.t["beside"].format(name=name) if d < 1.5 else self.t["off"].format(name=name, d=d)


def landmarks(places: list, routes: list[P.PatrolRoute], map_id: str | None, dock: str = "") -> list[tuple[str, float, float]]:
    """The stops of the routes on this map, then the saved places not named as one; the dock called `dock` if given."""
    out: list[tuple[str, float, float]] = []
    for r in routes:
        if map_id and r.map_id and r.map_id != map_id:
            continue
        for s in r.stops:
            if s.name and all(s.name != o[0] for o in out):
                out.append((s.name, s.x, s.y))
    for p in places:
        name = getattr(p, "name", "") and (dock if dock and p.id == "home" else p.name)
        if name and all(name != o[0] for o in out):
            out.append((name, p.x, p.y))
    return out


# ---------- the records a report reads ----------
@dataclass
class Sources:
    """What the reports read, handed over by the server for each one."""
    sessions: list[P.SentrySession]  # newest first or any order
    runs: list[P.PatrolRun]
    health_rows: callable  # (since, until) -> list of samples
    errors: callable  # (rows, since, until) -> list[P.HealthErrorSummary]
    sentry: P.SentrySettings
    restarts: tuple[str, str] | None
    places: list
    routes: list[P.PatrolRoute]
    lang: str = "en"
    incidents: list[P.Incident] = field(default_factory=list)  # oldest first


def _hm(hhmm: str) -> dtime:
    h, m = hhmm.split(":")
    return dtime(int(h), int(m))


def night_bounds(day: date, s: P.SentrySettings) -> tuple[float, float]:
    """A night as the sentry's hours make it: from its start on `day` to its end (the next morning when at or
    before the start)."""
    a = datetime.combine(day, _hm(s.start))
    b = datetime.combine(day, _hm(s.end))
    if b <= a:
        b += timedelta(days=1)
    return a.timestamp(), b.timestamp()


def night_of(at: float) -> date:
    """Noon to noon: the night a moment belongs to in the charts."""
    return (datetime.fromtimestamp(at) - timedelta(hours=12)).date()


def in_restart(at: float, restarts: tuple[str, str] | None) -> bool:
    if not restarts:
        return False
    hm = datetime.fromtimestamp(at).strftime("%H:%M")
    a, b = restarts
    return a <= hm < b if a <= b else (hm >= a or hm < b)


@dataclass
class Availability:
    samples: int = 0  # minutes the cockpit wrote
    counted: int = 0  # less the daily restart
    up: int = 0
    ok: int = 0
    battery_min: int | None = None

    @property
    def share(self) -> float | None:
        return self.ok / self.counted if self.counted else None


def availability(rows: list[dict], restarts: tuple[str, str] | None) -> Availability:
    a = Availability(samples=sum(1 for r in rows if "up" in r))
    batt = []
    for r in rows:
        if "up" not in r:
            continue
        if r["up"] and r.get("battery"):
            batt.append(r["battery"])
        if in_restart(r["t"], restarts):
            continue
        a.counted += 1
        if r["up"]:
            a.up += 1
            if not r.get("errors"):
                a.ok += 1
    a.battery_min = min(batt) if batt else None
    return a


def walk_minutes(walks: list[P.SentryWalk], end: float) -> float:
    return sum(((w.ended or end) - w.started) for w in walks) / 60.0


# ---------- a night ----------
@dataclass
class Night:
    day: date
    since: float
    until: float
    sessions: list[P.SentrySession]
    runs: list[P.PatrolRun]
    rows: list[dict]
    span_s: float = 0.0
    walking_s: float = 0.0
    walks: int = 0
    points: int = 0
    seen: int = 0
    unseen_s: float | None = None
    unseen_at: tuple[float, float] | None = None
    unreached: list[tuple[float, float]] = field(default_factory=list)
    events: list[tuple[P.SentrySession, P.SentryEvent]] = field(default_factory=list)
    home_failed: list[float] = field(default_factory=list)
    own: list[tuple[float, float]] = field(default_factory=list)  # handed over to the robot, until the next stretch
    incidents: list[P.Incident] = field(default_factory=list)


def night(src: Sources, day: date) -> Night:
    a, b = night_bounds(day, src.sentry)
    ss = sorted((s for s in src.sessions if a - 1800 <= s.started < b), key=lambda s: s.started)
    runs = sorted((r for r in src.runs if a <= r.started < b + 60 and not r.trial), key=lambda r: r.started)
    n = Night(day=day, since=a, until=b, sessions=ss, runs=runs, rows=src.health_rows(a, b),
              incidents=[i for i in src.incidents if a - 1800 <= i.at <= b])
    for s in ss:
        end = s.ended or min(b, s.until)
        n.span_s += max(0.0, min(end, b) - max(s.started, a))
        n.walking_s += walk_minutes(s.walks, end) * 60
        n.walks += len(s.walks)
        n.points = max(n.points, s.points)
        n.seen = max(n.seen, s.seen)
        if s.unseen_s and (n.unseen_s or 0) < s.unseen_s:
            n.unseen_s, n.unseen_at = s.unseen_s, s.unseen_at
        n.unreached += [tuple(p) for p in s.unreachable if tuple(p) not in n.unreached]
        n.events += [(s, e) for e in s.events]
        n.home_failed += s.home_failed
    for s0, s1 in zip(ss, ss[1:]):
        if s0.outcome == "handed_over" and s0.ended:
            n.own.append((s0.ended, s1.started))
    if ss and ss[-1].outcome == "handed_over" and ss[-1].ended and ss[-1].ended < b:
        n.own.append((ss[-1].ended, b))
    return n


def night_lines(n: Night, t: dict) -> list[tuple[float, str]]:
    """What happened in the night, in order, for its timeline."""
    lines = []
    for s in n.sessions:
        lines.append((s.started, t["line"]["start"].format(how=t["how_started"][s.trigger])))
        if s.ended:
            lines.append((s.ended, t["line"]["end"].format(outcome=t["sentry_out"].get(s.outcome, s.outcome))))
        for p in s.pauses:
            lines.append((p.at, t["line"]["pause"].format(why=t["pause_why"].get(p.why, p.why),
                                                          t=minutes(((p.until or p.at) - p.at), t))))
        for h in s.home_failed:
            lines.append((h, t["line"]["home_failed"]))
    for r in n.runs:
        lines.append((r.started, t["line"]["patrol"].format(name=r.name, outcome=t["patrol_out"].get(r.outcome, r.outcome))))
    return sorted(lines, key=lambda x: x[0])


# ---------- a span of days ----------
@dataclass
class Period:
    first: date
    last: date
    since: float
    until: float
    days: list[date]
    scheduled: list[P.PatrolRun]
    manual: list[P.PatrolRun]
    sessions: list[P.SentrySession]
    rows: list[dict]
    avail: Availability
    errors: list[P.HealthErrorSummary]
    done: int = 0
    stops: int = 0
    reached: int = 0
    events: list[tuple[P.SentrySession, P.SentryEvent]] = field(default_factory=list)
    unreached: list[tuple[str, int, tuple[float, float]]] = field(default_factory=list)  # where, how often, (x, y)
    incidents: list[P.Incident] = field(default_factory=list)


def period(src: Sources, first: date, last: date, where: Where | None = None) -> Period:
    a = datetime.combine(first, dtime()).timestamp()
    b = datetime.combine(last + timedelta(days=1), dtime()).timestamp()
    runs = [r for r in src.runs if a <= r.started < b and not r.trial]
    sched = sorted((r for r in runs if r.trigger == "schedule"), key=lambda r: r.started)
    ss = sorted((s for s in src.sessions if a <= s.started < b), key=lambda s: s.started)
    rows = src.health_rows(a, b)
    p = Period(first=first, last=last, since=a, until=b,
               days=[first + timedelta(days=i) for i in range((last - first).days + 1)],
               scheduled=sched, manual=[r for r in runs if r.trigger != "schedule"], sessions=ss, rows=rows,
               avail=availability(rows, src.restarts), errors=src.errors(rows, a, b))
    p.done = sum(1 for r in sched if r.outcome in ("completed", "incomplete"))
    ran = [r for r in sched if r.outcome in ("completed", "incomplete", "aborted")]
    p.stops = sum(len(r.stops) for r in ran)
    p.reached = sum(1 for r in ran for st in r.stops if st.state == "reached")
    p.events = [(s, e) for s in ss for e in s.events]
    p.incidents = [i for i in src.incidents if a <= i.at < b]
    where = where or Where([], text(src.lang))
    t = text(src.lang)
    count: collections.Counter = collections.Counter()
    at: dict[str, tuple[float, float]] = {}
    for r in ran:
        for st in r.stops:
            if st.state != "reached":
                k = f"{t['patrols']}：{st.name}" if src.lang != "en" else f"{t['patrols']}: {st.name}"
                count[k] += 1
                at.setdefault(k, (st.x, st.y))
    for s in ss:
        for x, y in s.unreachable:
            k = f"{t['sentry']}：{where(x, y)}" if src.lang != "en" else f"{t['sentry']}: {where(x, y)}"
            count[k] += 1
            at.setdefault(k, (x, y))
    p.unreached = [(k, v, at[k]) for k, v in count.most_common()]
    return p


@dataclass
class IncidentStats:
    n: int = 0
    closed: int = 0
    real: int = 0
    false_alarm: int = 0
    fixed: int = 0
    take_s: float | None = None  # on average, from the message to somebody taking it
    close_s: float | None = None  # ...and to closing it
    late: int = 0  # nobody took it within the reminder time

    @property
    def false_share(self) -> float | None:
        return (self.false_alarm + self.fixed) / self.closed if self.closed else None


def incident_stats(items: list[P.Incident]) -> IncidentStats:
    taken = [i.taken_at - i.at for i in items if i.taken_at is not None]
    closed = [i for i in items if i.state == "closed"]
    return IncidentStats(n=len(items), closed=len(closed),
                         real=sum(1 for i in closed if i.outcome == "real"),
                         false_alarm=sum(1 for i in closed if i.outcome == "false_alarm"),
                         fixed=sum(1 for i in closed if i.outcome == "fixed_thing"),
                         take_s=sum(taken) / len(taken) if taken else None,
                         close_s=sum(i.closed_at - i.at for i in closed) / len(closed) if closed else None,
                         late=sum(1 for i in items if i.reminders > 0))


def event_verdict(s: P.SentrySession, e: P.SentryEvent, incidents: list[P.Incident], t: dict) -> str:
    """What became of an event: its incident's outcome, else whether somebody marked it as fixed."""
    inc = next((i for i in incidents if i.source == "sentry" and i.ref == s.id and i.target == e.id), None)
    if inc is not None:
        return t["outcome"][inc.outcome or "open"]
    return t["standing"] if e.standing else t["unconfirmed"]


def per_day(p: Period, restarts: tuple[str, str] | None) -> list[dict]:
    """A row a day: patrols by outcome, availability, the night's sentry walking, events and points not reached."""
    out = []
    for d in p.days:
        runs = [r for r in p.scheduled if datetime.fromtimestamp(r.started).date() == d]
        rows = [r for r in p.rows if datetime.fromtimestamp(r["t"]).date() == d]
        walk = sum(((w.ended or w.started) - w.started) for s in p.sessions for w in s.walks if night_of(w.started) == d)
        ev = [e for _, e in p.events if night_of(e.at) == d]
        out.append({
            "date": d, "scheduled": len(runs),
            "completed": sum(1 for r in runs if r.outcome == "completed"),
            "incomplete": sum(1 for r in runs if r.outcome == "incomplete"),
            "not_completed": sum(1 for r in runs if r.outcome not in ("completed", "incomplete")),
            "availability": availability(rows, restarts).share if rows else None,
            "walking_h": walk / 3600.0,
            "events": {k: sum(1 for e in ev if e.kind == k) for k in ("person", "smoke", "person_down")},
            "unreached": sum(len(s.unreachable) for s in p.sessions if night_of(s.started) == d),
        })
    return out


# ---------- small words ----------
def minutes(s: float, t: dict) -> str:
    m = int(round(s / 60))
    return t["hours"].format(h=m // 60, m=m % 60) if m >= 60 else t["minutes"].format(m=m)


def pct(v: float | None) -> str:
    return "—" if v is None else f"{v * 100:.1f}%"


def hhmm(at: float) -> str:
    return datetime.fromtimestamp(at).strftime("%H:%M")


# ---------- CSV ----------
def _csv(head: list[str], rows: list[list]) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(head)
    w.writerows(rows)
    return ("\ufeff" + buf.getvalue()).encode("utf-8")  # the mark lets a spreadsheet read it as UTF-8


def night_csv(n: Night, where: Where, t: dict) -> bytes:
    c = t["csv"]
    rows = []
    for s in n.sessions:
        rows.append([_iso(s.started), c["k_stretch"], t["line"]["start"].format(how=t["how_started"][s.trigger]), "", "", ""])
        for w in s.walks:
            rows.append([_iso(w.started), c["k_walk"], f"{minutes((w.ended or w.started) - w.started, t)}, {w.distance:.0f} m", "", "", ""])
        for p in s.pauses:
            rows.append([_iso(p.at), c["k_pause"], t["pause_why"].get(p.why, p.why), "", "", ""])
        for h in s.home_failed:
            rows.append([_iso(h), c["k_home_failed"], "", "", "", ""])
        for e in s.events:
            x, y = (e.x, e.y) if e.x is not None else (e.from_x, e.from_y)
            rows.append([_iso(e.at), c["k_event"], t["kind"][e.kind] + (f"：{e.note}" if e.note else ""), where(x, y), x, y])
        if s.ended:
            rows.append([_iso(s.ended), c["k_stretch"], t["line"]["end"].format(outcome=t["sentry_out"].get(s.outcome, s.outcome)), "", "", ""])
    for x, y in n.unreached:
        rows.append(["", c["k_unreached"], "", where(x, y), x, y])
    for r in n.runs:
        rows.append([_iso(r.started), c["k_patrol"], f"{r.name}：{t['patrol_out'].get(r.outcome, r.outcome)}", "", "", ""])
    rows.sort(key=lambda r: (r[0] == "", r[0]))
    return _csv([c["time"], c["kind"], c["what"], c["where"], c["x"], c["y"]], rows)


def period_csv(p: Period, restarts, t: dict) -> bytes:
    c = t["csv"]
    rows = []
    for d in per_day(p, restarts):
        rows.append([d["date"].isoformat(), d["scheduled"], d["completed"], d["incomplete"], d["not_completed"],
                     "" if d["availability"] is None else f"{d['availability']:.4f}", f"{d['walking_h']:.2f}",
                     sum(d["events"].values()), d["unreached"]])
    return _csv([c["date"], c["scheduled"], c["completed"], c["incomplete"], c["not_completed"], c["availability"],
                 c["walking_h"], c["events"], c["unreached"]], rows)


def run_csv(r: P.PatrolRun, where: Where, t: dict) -> bytes:
    c = t["csv"]
    rows = []
    for st in r.stops:
        note = st.reason.code if st.reason else ""
        rows.append([st.name, t["stop_state"].get(st.state, st.state), _iso(st.at) if st.at else "", note,
                     " ".join(st.photos), st.x, st.y])
    return _csv([c["stop"], c["state"], c["time"], c["note"], c["photo"], c["x"], c["y"]], rows)


def _iso(at: float) -> str:
    return datetime.fromtimestamp(at).isoformat(timespec="seconds")
