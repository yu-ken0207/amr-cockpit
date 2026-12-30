"""Patrol events: which finding or verdict is which event, what it triggers, and the messages.

A verdict from an agent names the event it matched; the cockpit's own findings map to events here (a person met
on the way: somebody there after hours; a confirmed new obstacle in the corridor: something new in the way).
Live events are posted the moment they come in; the rest go into one summary when the run ends, which also lists
the live ones. Each event is posted once per run and spot. When agents judge a run's photos, the summary waits for
their verdicts on the last stops (up to SUMMARY_WAIT_S); a verdict that comes in even later is posted on its own.
What the lidar alone found and an agent then judged normal from the photos leaves the summary's findings for a line
of its own; one already posted gets a short follow-up saying so. Messages are written in the language the settings
page last used.
"""
from __future__ import annotations

import collections
import threading
import time
from typing import Callable

from .incidents import SENTRY_KIND
from .notify import Channels
from .patrol import PatrolHooks
from .patrol_settings import PatrolSettingsStore
from .sentry import GUARD_S
from .protocol import (GuardSession, GuardSighting, PatrolChange, PatrolEventType, PatrolFinding, PatrolLook, PatrolRun,
                       SentryEvent, SentrySession)

SUMMARY_WAIT_S = 150.0  # the longest a summary waits for agents' verdicts on the last stops and the changes
SETTLE_POLL_S = 1.0
KEEP_RUNS = 20  # runs whose sent alerts are remembered (to post nothing twice)

COLOR = {"high": 0xFF453A, "medium": 0xFF9F0A, "low": 0xFFD60A, "ok": 0x30D158}
TEXT = {
    "en": {
        "sev": {"low": "Low", "medium": "Medium", "high": "High"},
        "event": {"person_down": "Someone lying on the floor", "smoke_fire": "Smoke or flames",
                  "new_object": "Something new in the way", "gone": "Something gone", "door_open": "Door left open",
                  "after_hours": "Somebody there after hours", "check_failed": "Check failed"},
        "route": "Route", "where": "Where", "time": "Time", "between": "between {a} and {b}", "dock": "the dock",
        "map": "map ({x:.1f}, {y:.1f})", "looking": "The robot stops to take a closer look.",
        "looked": "Closer look taken: {event}, {where}", "open": "Open the cockpit",
        "outcome": {"completed": "completed", "incomplete": "incomplete", "aborted": "ended early"},
        "summary": "{name}: {outcome}", "stats": "{reached}/{stops} stops, {m:.0f} m, {start} to {end}",
        "report": "Report (PDF): {url}", "nothing": "Nothing found.", "found": "Found:", "obstacle": "The lidar found something new in the corridor",
        "person": "Somebody was met on the way", "test": "AMR Cockpit test message: patrol alerts will arrive here.",
        "item": "[{sev}] {event}: {where}", "note": " ({note})", "notified": " (alerted at the time)",
        "held_first": "Seen for the first time, told if still there on the next run: {n} ({where})",
        "held_quiet": "In record-only areas, not told: {n} ({where})",
        "cleared": "The lidar also marked {n}, judged normal by the agent from the photos: {where}", "sep": ", ",
        "cleared_title": "Judged normal by the agent from the photos: {event}",
        "unclear": " (agent: the photos do not show it well enough)",
        "late": "Judged after the run ended.",
        "coverage": "Photos show {pct:.0f}% of what the lidar saw within {m:g} m of the way",
        "compared": "Against the last {n} runs at this time: {a} new, {b} gone", "near": "near {name}",
        "new_here": "Something new in the way since the last runs at this time",
        "looks": "Looks different in {n} places",
        "capture_skipped": "Capture plan {name} did not set off at {at}",
        "patrol_skipped": "Scheduled patrol {name} did not set off at {at}",
        "redrawn": {"title": "The robot's map was drawn again in a new frame",
                    "body": "Its routes ({names}), keep-out zones and plans are set aside: scheduled patrols wait until they are brought over (Patrol > Routes) and each route has had a trial run again."},
        "assistant": {"done": "Done: {title}", "failed": "Not finished: {title}", "waiting": "The assistant waits for an answer: {title}"},
        "shelf_failed": {"title": "{name} needs a hand", "shelf": "The shelf", "robot": "The robot"},
        "stuck_together": {"title": "{a} and {b} are stuck next to each other",
                           "body": "They stand {m} m apart and neither has moved for {s} seconds, though both have "
                                   "somewhere to go. Each avoids obstacles on its own and may be waiting for the other: "
                                   "drive one out of the way, or cancel a task."},
        "offline": {"down": "The robot has not answered since {since}",
                    "down_body": "Scheduled patrols cannot set off until it does. Check that it is switched on and on the network.",
                    "back": "The robot answers again", "back_body": "It did not answer for {minutes} minutes, from {since}."},
        "onboard": {"own": "The robot is running offline since {since}",
                    "own_body": "Its agent on board has not reached the cockpit in a while and drives it now: it goes on "
                                "with the patrol or the sentry it was on, or goes home. The cockpit sends it nothing "
                                "until the agent reaches it again.",
                    "back": "The cockpit has the robot again",
                    "back_body": "The robot ran offline for {minutes} minutes. What it did comes back with its records.",
                    "records": "The robot's records from while it ran offline are in",
                    "records_body": "{runs} patrol runs and {sessions} sentry stretches. Smoke and somebody lying down "
                                    "were not asked about meanwhile: look at its photos."},
        "lost": {
            "title": "The robot may not know where it is, and cannot get back to its dock",
            "body": "It was out of reach for {minutes} minutes (most likely a restart of its own) and came back saying "
                    "it stands {m} m from where it stood. It does not get back to the dock from there. Somebody should "
                    "carry it back to the dock. It keeps trying by itself; this is told once."},
        "autohome": {
            "idle": "The robot stood off its dock with nothing driving it: sent home",
            "idle_body": "No command ran and nobody drove it for {minutes} minutes. What had it was stopped. Battery {b}%.",
            "battery": "Battery {b}%: work stopped, the robot sent home",
            "battery_body": "At {floor}% or lower it goes home whatever is running.",
            "not_sent": "The command home did not go out; it is tried again in {minutes} minutes.",
            "failed": "The robot has not got back onto its dock (tried {n} times)",
            "failed_body": "It is still off the dock, battery {b}%. It is sent again now, and every few minutes until it is "
                           "there: that is not told each time, only when the battery is nearly flat. Somebody should look at it.",
            "flat": "Battery {b}% and the robot is off its dock",
            "flat_body": "Somebody should bring it back to the dock.",
            "flat_stopped": "The emergency stop is on, so the cockpit does not move it. Somebody should bring it back to the dock."},
        "why": {"patrol_running": "a patrol was still out", "capture_running": "another capture was running",
                "someone_driving": "someone was driving the robot", "guard_running": "the robot was standing guard", "estop_active": "the emergency stop was on",
                "carrying_shelf": "a shelf was docked to the robot", "robot_error": "the robot reported an error",
                "battery_low": "not enough battery for the plan and the way back",
                "not_docked": "the robot was not on its dock", "wrong_map": "the robot is on another map",
                "unknown_plan": "the plan was deleted", "server_down": "the cockpit was not running",
                "robot_on_its_own": "the robot was running offline", "cockpit_back": "the cockpit was back",
                "robot_unreachable": "the robot did not answer"},
        "moved": {"title": "The robot has a new network address",
                  "body": "It answers at {new} now, not at {old}: probably the router gave it another address. The cockpit found it by its serial number and uses the new address. To keep it from changing, reserve an address for the robot on the router."},
        "foreign": {
            "title": "Someone else is controlling the robot",
            "command": "The robot is running \u201c{what}\u201d, which this cockpit did not start.",
            "manual": "Manual control was switched on, and not by this cockpit.",
            "who": "It may be the Kachaka app, the button on the robot, or another program on the robot's API.",
            "home": "If the robot went back to its dock by itself, this can be ignored.",
            "cmd": {"move_to_location_command": "go to a place", "move_to_pose_command": "go to a point",
                    "return_home_command": "go back to the dock", "move_shelf_command": "carry a shelf",
                    "return_shelf_command": "put a shelf back", "dock_shelf_command": "pick up a shelf",
                    "undock_shelf_command": "set a shelf down", "dock_any_shelf_with_registration_command": "pick up a shelf",
                    "move_forward_command": "move forward", "rotate_in_place_command": "turn on the spot",
                    "lock_command": "lock", "localize_command": "find itself on the map",
                    "move_by_velocity_with_muted_sensors_command": "drive with its sensors muted"},
        },
        "guard": {
            "sure": "🚨 Guard: somebody there", "unsure": "⚠️ Guard: somebody there perhaps",
            "by": {"agent": "The agent saw a person in the picture.", "detector": "The robot's person detector saw a person.",
                   "dark": "Too dark to tell: the lidar saw something the size of a person moving. The light was not turned on to make sure.",
                   "lidar": "The lidar saw something the size of a person moving."},
            "at": "Guarding {where}.", "dock": "the dock",
            "lit": "Guard: with the light on", "lit_body": "The front light went on after the message above.",
            "open": "Open the title's link for the robot's camera now.",
            "failed": "Guard stopped", "failed_body": {"guard_unreachable": "It could not get to its spot.",
                                                      "dock_failed": "It could not get onto its dock.",
                                                      "": "It failed and stopped: see the server log."},
        },
        "lookout": {
            "during": "Seen by the robot during the task “{goal}”.",
            "waits": "The robot faces it and the task waits. After {minutes} minutes without an answer the robot goes back to its dock.",
            "maybe": {"person_down": "⚠️ Somebody lying on the floor perhaps", "smoke": "⚠️ Smoke or a fire perhaps"},
            "maybe_body": "Looking again did not settle it. The task goes on.",
            "maybe_waits": "Looking again did not settle it. The robot faces it and the task waits. After {minutes} minutes without an answer the task goes on.", "fixed": "Somebody marked a fixed thing here. The task goes on.",
            "again": "Smoke or a fire again", "again_body": "Perhaps what was told before. The task goes on.",
            "nobody": "Nobody answered: {what}", "nobody_body": "After {minutes} minutes the robot goes back to its dock. The task “{goal}” was not finished."},
        "sentry": {
            "unsure_down": "⚠️ Sentry: somebody lying on the floor perhaps",
            "unsure_body": "The agent could not tell from nearer whether somebody lies there. The robot did not stay: it walks on. Open the title's link for the photo and the camera now.",
            "standing_hint": "A thing standing there, not a person? Open the title's link and press “Mark as fixed”: it is not told again.",
            "standing_hint_down": "A thing standing there, not a person? Open the title's link and press “Mark as fixed”: from then on, somebody lying down seen here is told without the mention, and the robot does not stay.",
            "marked_body": "Somebody marked a thing standing here, so nobody is mentioned and the robot did not stay: it walks on. Open the title's link for the photo and the camera now.",
            "kind": {"person": "Sentry: somebody there", "person_down": "Sentry: somebody lying on the floor",
                     "smoke": "Sentry: smoke or flames"},
            "guarding": "The robot stays facing it until someone presses Continue or Home, {minutes} minutes at most.",
            "unanswered": "Sentry: nobody answered, back to the charger",
            "unanswered_body": "It stood facing what it reported ({what}) for {minutes} minutes and nobody pressed Continue or Home. It goes back to its charger and walks again after its rest; that spot is not told again for half an hour.",
            "again_title": "Sentry: smoke or flames again",
            "again": "Maybe what was seen to before (the distance to smoke cannot be measured). The robot did not stop: it walks on.",
            "open": "Open the title's link for the robot's camera now.",
            "started": "Sentry on", "until": "Until {at}.",
            "paused": "Sentry paused", "resumed": "Sentry going on",
            "why": {"someone": "Somebody is using the robot.",
                    "someone_else": "Somebody is controlling the robot, not through the cockpit.",
                    "estop": "The emergency stop was pressed.", "battery": "The battery is low.",
                    "patrol": "A patrol is running.", "guard": "The robot is standing guard.", "stuck": "The robot is stuck and cannot get back to its charger: somebody needs to look, or its battery runs down there. It tries again every 15 minutes."},
            "back": "It goes on by itself once the robot has been left alone for 5 minutes.",
            "no_agent": "Sentry: cannot look for smoke or somebody lying down",
            "no_agent_body": "No AI is set to look at the pictures (Settings › Models › Sentry and patrols). The sentry only watches for people.",
            "model_down_body": "The AI model that looks at the pictures does not answer. The sentry goes on and only watches for people. A message follows when it answers again.",
            "sees_again": "Sentry: looking for smoke and somebody lying down again",
            "same_title": "Sentry: the same as a false alarm before",
            "same_body": "It looks like smoke or flames, and the same as in the photo closed as a false alarm here. The robot walks on.",
            "summary": "Sentry: {start} to {end}", "daily": "Sentry so far (since {start})",
            "walked": "Walked {n} times, {minutes:.0f} min, {m:.0f} m", "points": "Points seen: {seen} of {points}",
            "area": "{name}: every {every} min, late {late} times, at most {worst:.0f} min unseen",
            "area_name": "Priority area {n}",
            "events": "Told: {list}", "nothing": "Nothing seen.",
            "count": {"person": "somebody there {n}", "person_down": "lying down {n}", "person_down_unsure": "lying down perhaps {n}", "smoke": "smoke {n}", "smoke_same": "a false alarm again {n}"},
            "unreachable": "Could not get to {n} points: {list}", "pauses": "Paused {n} times",
            "home_failed": "Did not get onto the dock {n} times (it tried again by itself)",
            "low": "Sentry: not on the dock, battery {b} %", "low_body": "It could not get back onto its dock and keeps trying. Please put it on the dock.",
            "outcome": {"done": "", "stopped": "Stopped by hand.", "failed": "It failed and stopped: see the server log.",
                        "running": ""},
        },
    },
    "zh-TW": {
        "sev": {"low": "低", "medium": "中等", "high": "嚴重"},
        "event": {"person_down": "有人倒地", "smoke_fire": "冒煙或火光", "new_object": "走道出現新物品",
                  "gone": "物品不見", "door_open": "門未關", "after_hours": "下班後有人", "check_failed": "檢查未通過"},
        "route": "路線", "where": "地點", "time": "時間", "between": "{a} 至 {b}", "dock": "充電座",
        "map": "地圖 ({x:.1f}, {y:.1f})", "looking": "機器人將停下並靠近補拍。",
        "looked": "補拍完成：{event}，{where}", "open": "開啟駕駛台",
        "outcome": {"completed": "完成", "incomplete": "有站點未到達", "aborted": "提早結束"},
        "summary": "{name}：{outcome}", "stats": "{reached}/{stops} 站、{m:.0f} 公尺、{start} 至 {end}",
        "report": "報告（PDF）：{url}", "nothing": "未發現異常。", "found": "發現：", "obstacle": "光達偵測到走道出現新物品",
        "person": "途中遇到人員", "test": "AMR Cockpit 測試通知：巡檢通知會傳送到此處。",
        "item": "[{sev}] {event}：{where}", "note": "（{note}）", "notified": "（已即時通知）",
        "held_first": "首次出現，下一趟仍在才通知：{n} 處（{where}）",
        "held_quiet": "位於只記錄區，不通知：{n} 處（{where}）",
        "cleared": "光達另外標示 {n} 處，AI 判讀照片為正常：{where}", "sep": "、",
        "cleared_title": "AI 判讀照片為正常：{event}",
        "unclear": "（AI：無法從照片判斷）",
        "late": "巡檢結束後才完成判讀。",
        "coverage": "光達在路線 {m:g} 公尺內偵測到的範圍，照片涵蓋 {pct:.0f}%",
        "compared": "與前 {n} 趟同時段巡檢相比：新增 {a} 處、減少 {b} 處", "near": "{name}附近",
        "new_here": "與前幾趟同時段相比，走道出現新物品",
        "looks": "外觀變化 {n} 處",
        "capture_skipped": "拍攝計畫「{name}」{at} 未出發",
        "patrol_skipped": "排程巡檢「{name}」{at} 未出發",
        "redrawn": {"title": "機器人的地圖已重新繪製，座標隨之變更",
                    "body": "巡檢路線（{names}）、禁行區和拍攝計畫仍在舊地圖上。請到「巡檢 > 路線」移到新地圖並重新試跑，排程才會出發。"},
        "assistant": {"done": "助理已完成：{title}", "failed": "助理未完成：{title}", "waiting": "助理等候回答：{title}"},
        "shelf_failed": {"title": "搬運{name}未完成，請協助", "shelf": "架子位置", "robot": "機器人位置"},
        "stuck_together": {"title": "{a} 與 {b} 互相卡住",
                           "body": "相距 {m} 公尺，{s} 秒未移動。請移開其中一台，或取消一項任務。"},
        "offline": {"down": "機器人自 {since} 起無法連線",
                    "down_body": "恢復連線前，排程巡檢無法出發。請確認機器人已開機並連上網路。",
                    "back": "機器人恢復連線", "back_body": "從 {since} 起斷線 {minutes} 分鐘。"},
        "onboard": {"own": "機器人自 {since} 起離線自主",
                    "own_body": "機器人已改為離線自主：原本在巡檢或哨兵則繼續，否則回充電座。",
                    "back": "駕駛台接回機器人",
                    "back_body": "離線自主 {minutes} 分鐘，期間的紀錄將一併傳回。",
                    "records": "離線自主期間的紀錄已傳回",
                    "records_body": "巡檢 {runs} 趟、哨兵 {sessions} 段。此期間的冒煙與倒地未經 AI 判讀，請查看照片確認。"},
        "lost": {
            "title": "機器人定位可能有誤，無法回充電座",
            "body": "斷線 {minutes} 分鐘後，回報的位置相差 {m} 公尺。請將機器人搬回充電座。此通知只傳送一次。"},
        "autohome": {
            "idle": "機器人閒置，正在回充電座",
            "idle_body": "已 {minutes} 分鐘沒有指令，也無人駕駛，原本進行中的工作已中止。電量 {b}%。",
            "battery": "電量 {b}%，已中止工作，正在回充電座",
            "battery_body": "電量低於 {floor}% 時，一律回充電座。",
            "not_sent": "回充電座指令無法傳送，{minutes} 分鐘後重試。",
            "failed": "機器人無法回充電座（已嘗試 {n} 次）",
            "failed_body": "電量 {b}%，將自動重試。請到現場查看。",
            "flat": "電量只剩 {b}%，機器人仍在充電座外",
            "flat_body": "請將機器人帶回充電座。",
            "flat_stopped": "緊急停止尚未解除，駕駛台無法操作機器人。請將機器人帶回充電座。"},
        "why": {"patrol_running": "巡檢進行中", "capture_running": "拍攝進行中", "someone_driving": "有人駕駛中", "guard_running": "機器人警戒中",
                "estop_active": "緊急停止尚未解除", "carrying_shelf": "正在載運家具", "robot_error": "機器人回報錯誤",
                "battery_low": "電量不足以跑完並返回", "not_docked": "機器人不在充電座上",
                "wrong_map": "機器人在其他地圖上", "unknown_plan": "計畫已刪除", "server_down": "當時駕駛台未運作", "robot_on_its_own": "當時為離線自主", "cockpit_back": "駕駛台已恢復連線",
                "robot_unreachable": "無法連線到機器人"},
        "moved": {"title": "機器人的網路位址已變更",
                  "body": "{old} 已變更為 {new}，駕駛台已改連新位址。若要避免再變更，請在路由器設定固定位址。"},
        "foreign": {
            "title": "有人透過駕駛台以外的方式控制機器人",
            "command": "機器人正在執行「{what}」，並非由駕駛台傳送。",
            "manual": "機器人已切換為手動操控，並非由駕駛台切換。",
            "who": "可能是 Kachaka App、機器人上的按鈕，或其他連接機器人 API 的程式。",
            "home": "若是機器人自行回充電座，可忽略此通知。",
            "cmd": {"move_to_location_command": "移動到地點", "move_to_pose_command": "移動到座標",
                    "return_home_command": "回充電座", "move_shelf_command": "搬運家具", "return_shelf_command": "將家具歸還原位",
                    "dock_shelf_command": "對接家具", "undock_shelf_command": "放下家具",
                    "dock_any_shelf_with_registration_command": "對接家具", "move_forward_command": "往前移動",
                    "rotate_in_place_command": "原地轉向", "lock_command": "鎖定", "localize_command": "在地圖上重新定位",
                    "move_by_velocity_with_muted_sensors_command": "關閉感測器直接移動"},
        },
        "guard": {
            "sure": "🚨 警戒：有人", "unsure": "⚠️ 警戒：疑似有人",
            "by": {"agent": "AI 判讀照片確認有人。", "detector": "機器人的人物偵測發現人員。",
                   "dark": "畫面過暗無法辨識：光達偵測到人形大小的物體移動，未開燈確認。",
                   "lidar": "光達偵測到人形大小的物體移動。"},
            "at": "警戒地點：{where}。", "dock": "充電座",
            "lit": "警戒：開燈後的照片", "lit_body": "上一則通知後，機器人已開啟前燈。",
            "open": "點選標題可查看機器人目前畫面。",
            "failed": "警戒中斷", "failed_body": {"guard_unreachable": "機器人無法到達警戒點。",
                                                  "dock_failed": "機器人無法回充電座。",
                                                  "": "發生錯誤而停止，請查看伺服器紀錄。"},
        },
        "lookout": {
            "during": "機器人執行「{goal}」時看到。", "waits": "機器人正面向該處，任務暫停中。{minutes} 分鐘內無人處理，會自動回充電座。",
            "maybe": {"person_down": "⚠️ 疑似有人倒地", "smoke": "⚠️ 疑似冒煙或火光"},
            "maybe_body": "再次查看後仍無法確定，任務繼續。",
            "maybe_waits": "再次查看後仍無法確定。機器人正面向該處，任務暫停中。{minutes} 分鐘內無人回應，會繼續任務。", "fixed": "此處已標示為固定物品，任務繼續。",
            "again": "再次看到煙霧或火光", "again_body": "可能是同一處，任務繼續。",
            "nobody": "無人處理：{what}", "nobody_body": "已等候 {minutes} 分鐘，機器人回充電座。「{goal}」未完成。"},
        "sentry": {
            "unsure_down": "⚠️ 哨兵：疑似有人倒地",
            "unsure_body": "AI 靠近查看後仍無法確定。機器人繼續巡邏，點選標題可查看照片。",
            "standing_hint": "若是固定物品，點選標題後按「標示為固定物品」，之後不再通報。",
            "standing_hint_down": "若是固定物品，點選標題後按「標示為固定物品」，之後此處不提及（@），也不停下看守。",
            "marked_body": "此處已標示為固定物品，機器人繼續巡邏。點選標題可查看照片。",
            "kind": {"person": "哨兵：有人", "person_down": "哨兵：有人倒地", "smoke": "哨兵：冒煙或火光"},
            "guarding": "機器人停在原地看守，等候按「繼續哨兵」或「回充電座」，最多 {minutes} 分鐘。",
            "unanswered": "哨兵：無人處理，已回充電座",
            "unanswered_body": "已看守「{what}」{minutes} 分鐘。充電後繼續巡邏，同一處 30 分鐘內不再通報。",
            "again_title": "哨兵：再次偵測到煙霧或火光",
            "again": "可能是同一處（距離過遠無法判斷煙霧）。機器人未停下，繼續巡邏。",
            "open": "點選標題可查看機器人目前畫面。",
            "started": "哨兵開始", "until": "到 {at}。",
            "paused": "哨兵暫停", "resumed": "哨兵繼續",
            "why": {"someone": "有人正在使用機器人。", "someone_else": "有人透過駕駛台以外的方式控制機器人。",
                    "estop": "有人按了緊急停止。", "battery": "電量不足。", "patrol": "排程巡檢進行中。", "guard": "機器人警戒中。", "stuck": "機器人卡住且無法回充電座，請到現場查看。每 15 分鐘自動重試。"},
            "back": "機器人閒置 5 分鐘後會自動繼續。",
            "no_agent": "哨兵：目前無法判斷冒煙與倒地",
            "no_agent_body": "尚未設定看照片的 AI 模型（設定 › 模型 › 哨兵和巡檢），哨兵只偵測人員。",
            "model_down_body": "看照片的 AI 模型沒有回應。哨兵繼續巡邏，只偵測人員。恢復後會再通知。",
            "sees_again": "哨兵：已恢復判斷冒煙與倒地",
            "same_title": "哨兵：和之前的誤報相同",
            "same_body": "看起來像冒煙或火光，但和此處之前標為誤報的照片相同。機器人繼續巡邏。",
            "summary": "哨兵結束：{start} 至 {end}", "daily": "哨兵目前進度（{start} 起）",
            "walked": "巡邏 {n} 趟，共 {minutes:.0f} 分鐘、{m:.0f} 公尺", "points": "已查看的點：{seen}/{points}",
            "area": "{name}：每 {every} 分鐘查看一次，逾時 {late} 次，最長 {worst:.0f} 分鐘未查看",
            "area_name": "重點區 {n}",
            "events": "已通知：{list}", "nothing": "未發現異常。",
            "count": {"person": "偵測到人員 {n} 次", "person_down": "有人倒地 {n} 次", "person_down_unsure": "疑似有人倒地 {n} 次", "smoke": "冒煙 {n} 次", "smoke_same": "和之前誤報相同 {n} 次"},
            "unreachable": "未到達的位置 {n} 個：{list}", "pauses": "暫停 {n} 次",
            "home_failed": "回充電座失敗 {n} 次（已自動重試）",
            "low": "哨兵：無法回充電座，電量剩 {b}%", "low_body": "機器人無法回充電座，正在自動重試。請將機器人放回充電座。",
            "outcome": {"done": "", "stopped": "已手動停止。", "failed": "發生錯誤而停止，請查看伺服器紀錄。", "running": ""},
        },
    },
    "ja": {
        "sev": {"low": "低", "medium": "中", "high": "高"},
        "event": {"person_down": "人が倒れている", "smoke_fire": "煙や火", "new_object": "通路に新しい物",
                  "gone": "物がなくなった", "door_open": "ドアが開いたまま", "after_hours": "時間外に人がいる", "check_failed": "点検で異常"},
        "route": "ルート", "where": "場所", "time": "時刻", "between": "{a}と{b}の間", "dock": "充電ドック",
        "map": "地図 ({x:.1f}, {y:.1f})", "looking": "ロボットが止まって近くから撮り直します。",
        "looked": "撮り直し完了：{event}、{where}", "open": "コックピットを開く",
        "outcome": {"completed": "完了", "incomplete": "未到達の地点あり", "aborted": "途中で終了"},
        "summary": "{name}：{outcome}", "stats": "{reached}/{stops} 地点、{m:.0f} m、{start}〜{end}",
        "report": "レポート（PDF）：{url}", "nothing": "異常は見つかりませんでした。", "found": "見つかったもの：", "obstacle": "LiDAR が通路に新しい物を検知",
        "person": "途中で人に会った", "test": "AMR Cockpit のテスト通知：巡回の通知はここに届きます。",
        "item": "[{sev}] {event}：{where}", "note": "（{note}）", "notified": "（その場で通知済み）",
        "held_first": "初めて見つかったもの、次の巡回でもあれば通知：{n} か所（{where}）",
        "held_quiet": "記録のみのエリア内、通知なし：{n} か所（{where}）",
        "cleared": "LiDAR がほかに {n} か所を検知、AI が写真を見て異常なしと判定：{where}", "sep": "、",
        "cleared_title": "AI が写真を見て異常なしと判定：{event}",
        "unclear": "（AI：写真では判断できません）",
        "late": "巡回の終了後に判定されました。",
        "coverage": "経路から {m:g} m 以内で LiDAR が捉えた所のうち、写真に写ったのは {pct:.0f}%",
        "compared": "同じ時間帯の前 {n} 回と比べて：増えた所 {a}、減った所 {b}", "near": "{name}付近",
        "new_here": "同じ時間帯の前回までと比べて、通路に物が増えています",
        "looks": "見た目が変わった所 {n}",
        "capture_skipped": "撮影計画「{name}」は {at} に出発しませんでした",
        "patrol_skipped": "予定の巡回「{name}」は {at} に出発しませんでした",
        "redrawn": {"title": "ロボットの地図が描き直され、座標が変わりました",
                    "body": "巡回ルート（{names}）、立入禁止エリア、撮影計画は古い地図に置いてあります。移して（巡回 › ルート）試走し直すまで、予定の巡回は出発しません。"},
        "assistant": {"done": "アシスタント完了：{title}", "failed": "アシスタント未完了：{title}", "waiting": "アシスタントが返事を待っています：{title}"},
        "shelf_failed": {"title": "{name}を運べませんでした。確認してください", "shelf": "棚の位置", "robot": "ロボットの位置"},
        "stuck_together": {"title": "{a} と {b} が並んで動けなくなっています",
                           "body": "{m} m の距離で、どちらも行き先があるのに {s} 秒動いていません。それぞれ自分で障害物を避けるので、"
                                   "互いに待っている可能性があります。どちらかを手動で動かすか、タスクを一つキャンセルしてください。"},
        "offline": {"down": "ロボットが {since} から応答しません",
                    "down_body": "応答が戻るまで、予定の巡回は出発できません。電源とネットワークを確認してください。",
                    "back": "ロボットの応答が戻りました", "back_body": "{since} から {minutes} 分間応答がありませんでした。"},
        "onboard": {"own": "ロボットが {since} からオフライン自律で動いています",
                    "own_body": "ロボットがしばらくコックピットに届かず、いまはロボットを動かしています。"
                                "巡回や見回りの途中ならそのまま続け、そうでなければ充電ドックに戻ります。"
                                "エージェントがまた届くまで、コックピットはロボットに指示を送りません。",
                    "back": "コックピットがロボットを取り戻しました",
                    "back_body": "ロボットは {minutes} 分間オフライン自律で動いていました。その間の記録も戻ってきます。",
                    "records": "オフライン自律の間の記録が戻りました",
                    "records_body": "巡回 {runs} 回、見回り {sessions} 回。その間、煙や倒れている人はエージェントに"
                                    "尋ねていません。写真を確認してください。"},
        "lost": {
            "title": "ロボットが自分の位置を見失った可能性があります。充電ドックに戻れません",
            "body": "{minutes} 分間応答がなく（おそらく自動再起動）、復帰後に報告した位置が元の位置から {m} m ずれています。"
                    "そこからは充電ドックへ戻れません。充電ドックまで運んでください。自動で再試行を続けます。この通知は一度だけです。"},
        "autohome": {
            "idle": "ロボットが充電ドックの外で止まっていたため、戻るよう指示しました",
            "idle_body": "{minutes} 分間、コマンドも手動操作もありませんでした。実行中だった作業は中止しました。電池 {b}%。",
            "battery": "電池 {b}%：作業を中止し、充電ドックへ戻るよう指示しました",
            "battery_body": "{floor}% 以下になると、何を実行していても充電ドックへ戻ります。",
            "not_sent": "戻るコマンドを送れませんでした。{minutes} 分後にもう一度試します。",
            "failed": "ロボットが充電ドックに戻れません（{n} 回試行）",
            "failed_body": "まだ充電ドックの外にいます。電池 {b}%。今もう一度指示します。その後も数分ごとに自動で再試行しますが、毎回は通知しません（電池が切れそうなときに通知します）。現場を確認してください。",
            "flat": "電池が {b}% で、ロボットは充電ドックの外にいます",
            "flat_body": "充電ドックまで運んでください。",
            "flat_stopped": "非常停止が解除されていないため、コックピットは動かしません。充電ドックまで運んでください。"},
        "why": {"patrol_running": "巡回がまだ終わっていなかった", "capture_running": "別の撮影が実行中だった",
                "someone_driving": "誰かがロボットを操作していた", "guard_running": "ロボットが警戒中だった", "estop_active": "非常停止が解除されていなかった",
                "carrying_shelf": "ロボットが棚を載せていた", "robot_error": "ロボットがエラーを報告した",
                "battery_low": "計画を終えて戻るだけの電池がなかった", "not_docked": "ロボットが充電ドックにいなかった",
                "wrong_map": "ロボットが別の地図にいる", "unknown_plan": "計画が削除された",
                "server_down": "コックピットが動いていなかった",
                "robot_on_its_own": "オフライン自律で動いていた", "cockpit_back": "コックピットが戻った",
                "robot_unreachable": "ロボットが応答しなかった"},
        "moved": {"title": "ロボットのネットワークアドレスが変わりました",
                  "body": "今は {new} で応答しています（以前は {old}）。ルーターが別のアドレスを割り当てたようです。コックピットはシリアル番号で見つけ、新しいアドレスにつなぎ直しました。変わらないようにするには、ルーターでロボットのアドレスを固定してください。"},
        "foreign": {
            "title": "コックピット以外からロボットが操作されています",
            "command": "ロボットが「{what}」を実行中です。このコックピットが出した指示ではありません。",
            "manual": "手動操作がオンになりました。このコックピットの操作ではありません。",
            "who": "Kachaka アプリ、ロボットのボタン、またはロボットの API につながる別のプログラムかもしれません。",
            "home": "ロボットが自分で充電ドックに戻った場合は、気にしなくて大丈夫です。",
            "cmd": {"move_to_location_command": "場所へ移動", "move_to_pose_command": "座標へ移動",
                    "return_home_command": "充電ドックへ戻る", "move_shelf_command": "棚を運ぶ", "return_shelf_command": "棚を戻す",
                    "dock_shelf_command": "棚とドッキング", "undock_shelf_command": "棚を降ろす",
                    "dock_any_shelf_with_registration_command": "棚とドッキング", "move_forward_command": "前進",
                    "rotate_in_place_command": "その場で回転", "lock_command": "ロック", "localize_command": "地図上で位置合わせ",
                    "move_by_velocity_with_muted_sensors_command": "センサーを止めて移動"},
        },
        "guard": {
            "sure": "🚨 警戒：人がいる", "unsure": "⚠️ 警戒：人がいるかもしれない",
            "by": {"agent": "AI が写真で人を確認しました。", "detector": "ロボットの人物検出が人を見つけました。",
                   "dark": "暗くて判別できません：人くらいの大きさの物が動くのを LiDAR が捉えました。気づかれないよう、確認のためのライトはつけていません。",
                   "lidar": "人くらいの大きさの物が動くのを LiDAR が捉えました。"},
            "at": "警戒場所：{where}。", "dock": "充電ドック",
            "lit": "警戒：ライト点灯後の写真", "lit_body": "上の通知のあと、前のライトをつけました。",
            "open": "タイトルのリンクから、ロボットの今の映像を見られます。",
            "failed": "警戒中断", "failed_body": {"guard_unreachable": "警戒する場所まで行けませんでした。",
                                                  "dock_failed": "充電ドックに戻れませんでした。",
                                                  "": "エラーで止まりました。サーバーのログを見てください。"},
        },
        "lookout": {
            "during": "作業「{goal}」の途中で見つけました。", "waits": "ロボットはそちらを向き、作業を中断しています。{minutes} 分間返事がなければ充電ドックに戻ります。",
            "maybe": {"person_down": "⚠️ 人が倒れているかもしれません", "smoke": "⚠️ 煙や火かもしれません"},
            "maybe_body": "もう一度見ても判断できませんでした。作業を続けます。",
            "maybe_waits": "もう一度見ても判断できませんでした。ロボットはそちらを向き、作業を中断しています。{minutes} 分間返事がなければ作業を続けます。", "fixed": "ここは固定物として登録されています。作業を続けます。",
            "again": "また煙や火が見えます", "again_body": "同じものかもしれません。作業を続けます。",
            "nobody": "返事がありません：{what}", "nobody_body": "{minutes} 分間待ちました。ロボットは充電ドックに戻ります。「{goal}」は終わっていません。"},
        "sentry": {
            "unsure_down": "⚠️ 見回り：人が倒れているかもしれない",
            "unsure_body": "近くから見ても AI は人が倒れているか判断できませんでした。ロボットはとどまらず見回りを続けます。タイトルのリンクから写真と今の映像を見られます。",
            "standing_hint": "人ではなく置いてある物なら、タイトルのリンクを開いて「固定物として登録」を押すと、以後は通知しません。",
            "standing_hint_down": "人ではなく置いてある物なら、タイトルのリンクを開いて「固定物として登録」を押すと、以後ここで倒れている人を見ても、メンションせず、ロボットもとどまりません。",
            "marked_body": "ここは固定物として登録されているため、メンションせず、ロボットもとどまらずに見回りを続けます。タイトルのリンクから写真と今の映像を見られます。",
            "kind": {"person": "見回り：人がいる", "person_down": "見回り：人が倒れている", "smoke": "見回り：煙や火"},
            "guarding": "ロボットはその場にとどまって向き続けます。「続ける」か「充電ドックへ」を押すまで、最長 {minutes} 分間動きません。",
            "unanswered": "見回り：対応がないため充電ドックへ戻ります",
            "unanswered_body": "通報した場所（{what}）を {minutes} 分間見張りましたが、「続ける」も「充電ドックへ」も押されませんでした。充電ドックに戻り、休憩後に見回りを続けます。同じ場所は 30 分間は通報しません。",
            "again_title": "見回り：また煙や炎",
            "again": "先ほどと同じ場所かもしれません（煙までの距離は測れません）。ロボットは止まらずに見回りを続けます。",
            "open": "タイトルのリンクから、ロボットの今の映像を見られます。",
            "started": "見回り開始", "until": "{at} まで。",
            "paused": "見回り一時停止", "resumed": "見回り再開",
            "why": {"someone": "誰かがロボットを使っています。", "someone_else": "コックピット以外からロボットが操作されています。",
                    "estop": "非常停止が押されました。", "battery": "バッテリーが少なくなっています。", "patrol": "巡回中です。", "guard": "ロボットが警戒中です。", "stuck": "ロボットが動けなくなり、充電ドックにも戻れません。誰かが見に行かないと、その場でバッテリーが切れます。15 分ごとに自分でもう一度試します。"},
            "back": "ロボットが 5 分間使われなければ、自動で再開します。",
            "no_agent": "見回り：煙と倒れている人を判定できません",
            "no_agent_body": "写真を見る AI モデルが設定されていません（設定 › モデル › 見回りと巡回）。人がいるかだけを見ます。",
            "model_down_body": "写真を見る AI モデルが応答しません。見回りを続け、人がいるかだけを見ます。戻ったらお知らせします。",
            "sees_again": "見回り：煙と倒れている人の判定を再開しました",
            "same_title": "見回り：以前の誤報と同じ",
            "same_body": "煙や炎のように見えますが、ここで誤報とされた写真と同じです。ロボットは見回りを続けます。",
            "summary": "見回り終了：{start}〜{end}", "daily": "見回りの途中経過（{start} から）",
            "walked": "{n} 回、計 {minutes:.0f} 分、{m:.0f} m 歩きました", "points": "見た地点：{seen}/{points}",
            "area": "{name}：{every} 分ごと、遅れ {late} 回、最長 {worst:.0f} 分見ていない",
            "area_name": "重点エリア {n}",
            "events": "通知：{list}", "nothing": "異常は見つかりませんでした。",
            "count": {"person": "人 {n} 回", "person_down": "倒れている人 {n} 回", "person_down_unsure": "倒れているかもしれない人 {n} 回", "smoke": "煙 {n} 回", "smoke_same": "以前の誤報と同じ {n} 回"},
            "unreachable": "行けなかった地点 {n} か所：{list}", "pauses": "一時停止 {n} 回",
            "home_failed": "充電ドックに戻れなかった {n} 回（自動で再試行）",
            "low": "見回り：充電ドックに戻れません、バッテリー残り {b}%", "low_body": "ロボットが充電ドックに戻れず、再試行を続けています。ドックに戻してください。",
            "outcome": {"done": "", "stopped": "手動で止めました。", "failed": "エラーで止まりました。サーバーのログを見てください。",
                        "running": ""},
        },
    },
}


def _hhmm(t: float | None) -> str:
    return time.strftime("%H:%M", time.localtime(t)) if t else "--:--"


def _when(t: float) -> str:
    return time.strftime("%m-%d %H:%M", time.localtime(t))


class Alerts(PatrolHooks):
    """`photo(run_id, name)` reads a stored (masked) photo of a run, or None. `settled(run_id)` says whether the
    verdicts still expected for an ended run are in; without it the summary goes out as soon as the run ends."""

    def __init__(self, settings: PatrolSettingsStore, channels: Channels, photo,
                 settled: Callable[[str], bool] | None = None, wait_s: float = SUMMARY_WAIT_S,
                 verdicts: Callable[[str], dict[str, str]] | None = None,
                 held: Callable[[PatrolRun, PatrolChange], str | None] | None = None,
                 near: Callable[[float, float], str | None] | None = None,
                 jumped: Callable[[], dict | None] = lambda: None):
        """`verdicts(run_id)`: the agents' latest verdict on each target of a run (normal, abnormal, unclear).
        `held(run, change)`: why a change is only recorded, not told: "quiet" (in a record-only area), "first" (the
        route's last compared run did not have it), or None. `near(x, y)`: the saved place near a spot, if any.
        `jumped()`: the robot came back from being out of reach somewhere else than it stood (health.py), or None."""
        self.where: Callable[[float, float], str] | None = None  # a spot in words (reports.Where), set by the server
        self.desk = None  # incidents.Desk, set by the server: alerts of the kinds that are incidents open one
        self.settings, self.channels, self.photo, self.near = settings, channels, photo, near
        self.settled, self.wait_s, self.verdicts, self.held = settled, wait_s, verdicts, held
        self.jumped, self.lost_told = jumped, None  # the jump that was told as the robot being lost
        self.own_since: float | None = None  # the robot is on its own since then (on_own)
        self.kept: dict[str, list] = {}  # run id -> (why, where) of the changes only recorded
        self.lock = threading.Lock()
        self.sent: collections.OrderedDict[str, set] = collections.OrderedDict()  # run id -> (event, target) handled
        self.later: dict[str, list] = {}  # run id -> items for the summary: event, where, note, photo, posted live
        self.summed: collections.OrderedDict[str, None] = collections.OrderedDict()  # runs whose summary went out
        # run id -> target -> (event, where) for what was told as a finding: live, late or in the summary
        self.told: collections.OrderedDict[str, dict] = collections.OrderedDict()

    def _t(self) -> dict:
        return TEXT.get(self.settings.get().messages.language, TEXT["en"])

    def name(self, ev: PatrolEventType) -> str:
        return ev.name if not ev.builtin else self._t()["event"].get(ev.id, ev.id)

    # ---------- hooks from runs and verdicts ----------
    def events(self, started: float) -> list[PatrolEventType]:
        return self.settings.events_for(started)

    def verdict(self, run: PatrolRun, target: str, event: str | None, note: str, live_run: bool) -> None:
        """An agent found something abnormal: alert as its event says, once per event and spot of a run."""
        ev = self.settings.event(event, run.started)
        if ev is not None and not self._keep(run, ev, target):
            self._raise(run, ev, target, note, self._where(run, target), self._photo_of(run, target), live_run)

    URGENT = frozenset({"person_down", "smoke_fire", "after_hours"})  # told at once, wherever and however often

    def _keep(self, run: PatrolRun, ev: PatrolEventType, target: str) -> bool:
        """A change that is only recorded (`held`): noted for the summary, not alerted."""
        c = next((c for c in run.changes if c.id == target), None)
        why = self.held(run, c) if c is not None and self.held is not None and ev.id not in self.URGENT else None
        if why is None:
            return False
        with self.lock:
            kept = self.kept.setdefault(run.id, [])
            if all(k[2] != target for k in kept):
                kept.append((why, self._where(run, target), target))
        return True

    def finding(self, run: PatrolRun, f: PatrolFinding, live_run: bool) -> None:
        t = self._t()
        if f.kind == "person":
            event, note = "after_hours", t["person"]
        elif f.kind == "obstacle" and f.stage == "finding" and not f.normal:
            event, note = "new_object", t["obstacle"] + (f" ({f.size:.1f} m)" if f.size else "")
        else:
            return
        ev = self.settings.event(event, run.started)  # somebody met in the work hours is no news
        if ev is not None:
            self._raise(run, ev, f.id, note, self._between(f.after, f.before), f.photo, live_run)

    def change(self, run: PatrolRun, c: PatrolChange, live_run: bool = False) -> None:
        """Something new in the way since earlier runs: like a confirmed obstacle (at once, when the fast layer
        saw it while driving and the event is live). Other changes wait for an agent's verdict, which names their
        event."""
        if c.kind != "new" or not c.in_way or c.normal or c.trial:
            return
        ev = self.settings.event("new_object")
        if ev is not None and self._keep(run.model_copy(update={"changes": [c, *run.changes]}), ev, c.id):
            return
        if ev is not None:
            t = self._t()
            self._raise(run, ev, c.id, f"{t['new_here']} ({c.size:.1f} m)", self._where(run, c.id), c.photo, live_run)

    def check_failed(self, run: PatrolRun, stop, result) -> None:
        """A stop's check came out "no" (a door left open, the lights on...): alerted as the check_failed event."""
        ev = self.settings.event("check_failed")
        if ev is not None:
            note = f"{result.question} {result.note}".strip()
            self._raise(run, ev, f"{stop.id}/{result.id}", note, stop.name, result.photo, True)

    def look_done(self, run: PatrolRun, look: PatrolLook) -> None:
        ev = self.settings.event(look.event)
        if ev is None or not ev.tell:
            return
        t = self._t()
        image = self.photo(run.id, look.photos[0]) if look.photos else None
        self.channels.post(False, {"title": t["looked"].format(event=self.name(ev), where=self._where(run, look.target)),
                               "color": COLOR[ev.severity], **self._link()}, image)

    def ended(self, run: PatrolRun) -> None:
        if self.settled is None:
            self._summary(run)
        else:  # the run's own thread must not wait for agents
            threading.Thread(target=self._summary_when_settled, args=(run,), daemon=True, name="summary").start()

    def _summary_when_settled(self, run: PatrolRun) -> None:
        deadline = time.monotonic() + self.wait_s
        while time.monotonic() < deadline:
            try:
                if self.settled(run.id):
                    break
            except Exception:  # noqa: BLE001  a check that fails must not keep the summary back
                break
            time.sleep(SETTLE_POLL_S)
        self._summary(run)

    def _summary(self, run: PatrolRun) -> None:
        with self.lock:
            items = self.later.pop(run.id, [])
            kept = self.kept.pop(run.id, [])
            self.summed[run.id] = None
            while len(self.summed) > KEEP_RUNS:
                self.summed.popitem(last=False)
        said = self.verdicts(run.id) if self.verdicts is not None else {}
        cleared = [i for i in items if said.get(i[5]) == "normal"]
        items = [i for i in items if said.get(i[5]) != "normal"]
        s = self.settings.get().messages
        if not items and not s.summary:
            return
        t = self._t()
        reached = sum(st.state == "reached" for st in run.stops)
        lines = [t["stats"].format(reached=reached, stops=len(run.stops), m=run.distance, start=_hhmm(run.started),
                                   end=_hhmm(run.ended))]
        if run.coverage is not None and run.coverage.target:
            lines.append(t["coverage"].format(pct=100 * run.coverage.covered / run.coverage.target, m=run.coverage.reach))
        if run.compared:
            lines.append(t["compared"].format(n=run.compared, a=sum(c.kind == "new" for c in run.changes),
                                              b=sum(c.kind == "gone" for c in run.changes)))
            looks = sum(c.kind == "look" and not c.trial for c in run.changes)
            if looks:
                lines.append(t["looks"].format(n=looks))
        if items:
            lines.append(t["found"])
            lines += [t["item"].format(sev=t["sev"][ev.severity], event=self.name(ev), where=where or "-")
                      + (t["note"].format(note=note) if note else "") + (t["notified"] if live else "")
                      + (t["unclear"] if said.get(target) == "unclear" else "")
                      for ev, where, note, _, live, target in items]
        else:
            lines.append(t["nothing"])
        if cleared:
            lines.append(t["cleared"].format(n=len(cleared), where=t["sep"].join(where or "-" for _, where, *_ in cleared)))
        for why in ("first", "quiet"):
            mine = [where or "-" for w, where, target in kept if w == why and said.get(target) != "normal"]
            if mine:
                lines.append(t[f"held_{why}"].format(n=len(mine), where=t["sep"].join(mine)))
        worst = max((ev for ev, *_ in items), key=lambda e: ("low", "medium", "high").index(e.severity), default=None)
        # a photo the channel has not seen yet: live alerts already came with theirs
        image = next((self.photo(run.id, p) for _, _, _, p, live, _ in items if p and not live), None)
        link = self.settings.get().messages.link
        if link:
            lines.append(t["report"].format(url=f"{link}/?report=run/{run.id}"))
        title = t["summary"].format(name=run.name, outcome=t["outcome"].get(run.outcome, run.outcome))
        color = COLOR[worst.severity] if worst else COLOR["ok"]
        self.channels.post(False, {"title": title, "description": "\n".join(lines)[:4000], "color": color, **self._link()},
                          image)
        with self.lock:
            told = self._told(run.id)
            for ev, where, *_, target in items:
                told[target] = (ev, where)

    def cleared(self, run: PatrolRun, target: str, note: str) -> None:
        """An agent judged a target normal: if it was already told as a finding, say it was not."""
        with self.lock:
            was = self.told.get(run.id, {}).pop(target, None)
        if was is None:
            return
        ev, where = was
        t = self._t()
        fields = [{"name": t["route"], "value": run.name},
                  {"name": t["where"], "value": where or "-"},
                  {"name": t["time"], "value": _hhmm(time.time())}]
        self.channels.post(False, {"title": t["cleared_title"].format(event=self.name(ev)), "description": note,
                               "color": COLOR["ok"], "fields": fields, **self._link()})

    def _told(self, run_id: str) -> dict:
        """What was told about a run (call with the lock held)."""
        told = self.told.setdefault(run_id, {})
        while len(self.told) > KEEP_RUNS:
            self.told.popitem(last=False)
        return told

    def assistant(self, what: str, title: str, text: str, chat: str, image: bytes | None) -> None:
        """A task of the assistant's that nobody has open is over, or waits; the link opens its conversation."""
        link = self.settings.get().messages.link
        self.channels.post(what != "done", {"title": self._t()["assistant"][what].format(title=title)[:200], "description": text[:1500],
                                            "color": COLOR["ok" if what == "done" else "medium"], **({"url": f"{link}/?chat={chat}"} if link else {})}, image)

    # ---------- what the assistant came across during a task (lookout.py) ----------
    def _chat_link(self, chat: str) -> dict:
        link = self.settings.get().messages.link
        return {"url": f"{link}/?chat={chat}" if chat else link} if link else {}

    def lookout(self, kind: str, note: str, where: str, goal: str, chat: str, task: str, target: str, photo: str | None,
                image: bytes | None, sure: bool = True, fixed: bool = False, again: bool = False, waits: int = 0) -> bool:
        """Somebody lying down, or smoke: at once, an incident, whatever the task's own messages are set to. `sure` False:
        perhaps, and `again`: seen to before; both without the mention. `waits`: minutes the task
        waits for somebody. Whether it went out."""
        t = self._t()
        lt, title = t["lookout"], t["event"][SENTRY_KIND[kind]]
        hold = sure and not again
        fields = [{"name": t["where"], "value": where}, {"name": t["time"], "value": _hhmm(time.time())}]
        after = (lt["waits"].format(minutes=round(GUARD_S / 60)) if hold else
                 lt["again_body"] if again else lt["fixed"] if fixed else lt["maybe_waits"].format(minutes=waits) if waits else lt["maybe_body"])
        message = {"title": f"[{t['sev']['high']}] {title}" if hold else lt["again"] if again else lt["maybe"][kind],
                   "description": "\n".join(line for line in (note, lt["during"].format(goal=goal[:200]) if goal else "", after) if line),
                   "color": COLOR["high" if hold else "medium"], "fields": fields, **self._chat_link(chat)}
        if hold:
            message = self._incident(message, SENTRY_KIND[kind], "assistant", task, target, title, where,
                                     f"/api/assistant/photos/{photo}" if photo else None)
        if not self.channels.ready():
            return False
        self.channels.post(hold, message, image)
        return True

    def lookout_unanswered(self, kind: str, where: str, goal: str, chat: str, minutes: int) -> None:
        """Nobody said how the task goes on: with the mention, as somebody may still lie there."""
        t = self._t()
        lt = t["lookout"]
        self.channels.post(True, {"title": lt["nobody"].format(what=t["event"][SENTRY_KIND[kind]]),
                                  "description": lt["nobody_body"].format(minutes=minutes, goal=goal[:200]), "color": COLOR["medium"],
                                  "fields": [{"name": t["where"], "value": where}], **self._chat_link(chat)})

    def patrol_skipped(self, name: str, at: float, code: str) -> None:
        """A scheduled patrol's time that came and went without it (scheduler.patrol_jobs)."""
        t = self._t()
        self.channels.post(False, {"title": t["patrol_skipped"].format(name=name, at=time.strftime("%m-%d %H:%M",
                                                                                              time.localtime(at))),
                               "description": t["why"].get(code, code), "color": COLOR["medium"], **self._link()})

    def map_redrawn(self, routes: list[str]) -> None:
        """The map was drawn again in a frame of its own; what stood on it waits to be brought over (server)."""
        t = self._t()
        r = t["redrawn"]
        self.channels.post(True, {"title": r["title"], "description": r["body"].format(
            names=t["sep"].join(routes) or "-"), "color": COLOR["medium"], **self._link()})

    def offline(self, back: bool, since: float) -> None:
        """The robot has not answered for a while (health.py), or answers again after that."""
        if not self.settings.get().messages.offline:
            return
        t = self._t()["offline"]
        when = time.strftime("%m-%d %H:%M", time.localtime(since))
        if back:
            embed = {"title": t["back"], "description": t["back_body"].format(
                since=when, minutes=round((time.time() - since) / 60)), "color": COLOR["ok"]}
        else:
            embed = {"title": t["down"].format(since=when), "description": t["down_body"], "color": COLOR["medium"]}
        self.channels.post(not back, {**embed, **self._link()})

    def on_own(self, own: bool, since: float) -> None:
        """The robot's onboard agent took it over, or the cockpit has it again (docs/onboard.md)."""
        if not self.settings.get().messages.offline:
            return
        t = self._t()["onboard"]
        if own:
            embed = {"title": t["own"].format(since=time.strftime("%m-%d %H:%M", time.localtime(since))),
                     "description": t["own_body"], "color": COLOR["medium"]}
        else:
            embed = {"title": t["back"], "description": t["back_body"].format(
                minutes=round((time.time() - (self.own_since or time.time())) / 60)), "color": COLOR["ok"]}
        self.own_since = since if own else None
        self.channels.post(False, {**embed, **self._link()})

    def onboard_records(self, folders: list[str]) -> None:
        """What the robot did while on its own came back (docs/onboard.md)."""
        t = self._t()["onboard"]
        runs = sum(f.startswith("patrol/") for f in folders)
        self.channels.post(False, {"title": t["records"], "description": t["records_body"].format(
            runs=runs, sessions=len(folders) - runs), "color": COLOR["low"], **self._link()})

    def _lost(self, link: dict) -> bool:
        """The robot cannot get home, and came back from being out of reach somewhere else than it stood: it most
        likely does not know where it is, which is told in place of the failure, once a jump and with the mention
        (on 2026-12-02 that night's forty messages all said it had not got onto its dock)."""
        jump = self.jumped()
        if jump is None:
            return False
        if self.lost_told != jump["at"]:
            self.lost_told = jump["at"]
            t = self._t()["lost"]
            self.channels.post(True, {
                "title": t["title"], "description": t["body"].format(minutes=jump["minutes"], m=jump["m"]),
                "color": COLOR["high"], **link})
        return True

    def autohome(self, kind: str, battery: int, why: str = "idle", sent: bool = True, tries: int = 0,
                 stopped: bool = False, away_min: int = 10, retry_min: int = 5, floor: int = 20) -> None:
        """What the watch over the robot off its dock did (autohome.py). It was sent home, left standing or low on
        battery: told without the mention, it is seeing to itself. It did not get there, or is nearly flat out
        there: with the mention, somebody has to go."""
        t = self._t()["autohome"]
        if kind == "going_home":
            body = t[f"{why}_body"].format(minutes=away_min, b=battery, floor=floor)
            if not sent:
                body += "\n" + t["not_sent"].format(minutes=retry_min)
            self.channels.post(False, {"title": t[why].format(b=battery), "description": body, "color": COLOR["low"], **self._link()})
        elif kind == "home_failed":
            if self._lost(self._link()):
                return
            self.channels.post(True, {"title": t["failed"].format(n=tries), "description": t["failed_body"].format(b=battery),
                                            "color": COLOR["medium"], **self._link()})
        elif kind == "flat":
            self.channels.post(True, {"title": t["flat"].format(b=battery),
                                            "description": t["flat_stopped" if stopped else "flat_body"],
                                            "color": COLOR["high"], **self._link()})

    def shelf_failed(self, name: str, reason: str, shelf: tuple[float, float], robot: tuple[float, float] | None,
                     photo: bytes | None) -> str:
        """A shelf move that is given up: how far it got, where both are, what the robot sees. Returns the words."""
        from .orders import WHY  # noqa: PLC0415
        t, why = self._t()["shelf_failed"], WHY.get(self.settings.get().messages.language, WHY["en"])
        spot = self.where or self._spot
        lines = [why.get(reason, why["robot_error"]), f"{t['shelf']}: {spot(*shelf)}"]
        if robot is not None:
            lines.append(f"{t['robot']}: {spot(*robot)}")
        title = t["title"].format(name=name)
        self.channels.post(True, {"title": title, "description": "\n".join(lines), "color": COLOR["medium"], **self._link()}, photo)
        return "\n".join([title, *lines])

    def stuck_together(self, a: str, b: str, m: float, seconds: int) -> None:
        """Two robots of several stand close together and neither moves, though both have somewhere to go (fleet.py)."""
        t = self._t()["stuck_together"]
        self.channels.post(True, {"title": t["title"].format(a=a, b=b), "description": t["body"].format(m=m, s=seconds),
                                  "color": COLOR["medium"], **self._link()})

    def capture_skipped(self, name: str, at: float, code: str) -> None:
        """A capture plan's start time that came and went without the run (docs/capture-plans.md, Start times)."""
        t = self._t()
        self.channels.post(False, {"title": t["capture_skipped"].format(name=name, at=time.strftime("%m-%d %H:%M",
                                                                                                time.localtime(at))),
                               "description": t["why"].get(code, code), "color": COLOR["medium"], **self._link()})

    def robot_moved(self, old: str, new: str) -> None:
        """The robot answers at another address now (adapters/kachaka_find.py)."""
        m = self._t()["moved"]
        self.channels.post(False, {"title": m["title"], "description": m["body"].format(old=old, new=new),
                               "color": COLOR["medium"], **self._link()})

    def someone_else(self, kind: str, command: str | None, pose) -> None:
        """Somebody other than this cockpit started a command on the robot ("command") or took manual control
        ("manual"); `pose` is the robot's (x, y, yaw) on the map, or None (foreign.py)."""
        t = self._t()
        f = t["foreign"]
        lines = [f["command"].format(what=f["cmd"].get(command, command)) if kind == "command" else f["manual"], f["who"]]
        if command == "return_home_command":
            lines.append(f["home"])
        if pose is not None:
            lines.append(f"{t['where']}: " + t["map"].format(x=pose[0], y=pose[1]))
        lines.append(f"{t['time']}: " + time.strftime("%m-%d %H:%M:%S"))
        self.channels.post(True, {"title": f["title"], "description": "\n".join(lines),
                                                                 "color": COLOR["medium"], **self._link()})

    # ---------- the sentry (sentry.py) ----------
    def _sentry_link(self, session: str, event: str | None = None) -> dict:
        """The cockpit opened on this stretch (and what it saw): its live camera, the photo, where on the map."""
        link = self.settings.get().messages.link
        if not link:
            return {}
        return {"url": f"{link}/?sentry={session}" + (f"&event={event}" if event else "")}

    def _incident(self, message: dict, kind: str, source: str, ref: str, target: str, title: str, where: str,
                  photo: str | None) -> dict:
        """The message as it goes out: for an alert of a kind that is an incident, it opens one, and its link opens
        that."""
        if self.desk is None:
            return message
        inc = self.desk.open(kind, source, ref, target, title, where, photo)
        return self.desk.message(inc, message)

    def _spot(self, x: float, y: float) -> str:
        t = self._t()
        name = self.near(x, y) if self.near is not None else None
        return t["near"].format(name=name) if name else t["map"].format(x=x, y=y)

    def sentry_started(self, s: SentrySession) -> None:
        st = self._t()["sentry"]
        self.channels.post(False, {"title": st["started"], "description": st["until"].format(at=_when(s.until)),
                               "color": COLOR["ok"], **self._sentry_link(s.id)})

    def sentry_event(self, s: SentrySession, ev: SentryEvent, photo: bytes | None) -> bool:
        """Somebody there, somebody lying down, smoke: at once, with its photo and the link. Whether it went out."""
        if not self.channels.ready():
            return False
        t = self._t()
        st = t["sentry"]
        sev = "medium" if ev.kind == "person" or ev.again else "high"
        x, y = (ev.x, ev.y) if ev.x is not None and ev.y is not None else (ev.from_x, ev.from_y)
        guard = (st["again"] if ev.again else
                 st["guarding"].format(minutes=round(GUARD_S / 60)) if ev.kind != "person" else "")
        desc = "\n".join(line for line in (ev.note, guard, st["open"]) if line)
        fields = [{"name": t["where"], "value": self._spot(x, y)},
                  {"name": t["time"], "value": _hhmm(ev.at)}]
        # a thing taken for somebody: one press on the page the link opens, and it is not told again (somebody there)
        # or told without the mention and not guarded (lying down)
        hint = {"person": st["standing_hint"], "person_down": st["standing_hint_down"]}.get(ev.kind, "")
        if ev.kind == "smoke" and ev.standing:  # as in the photo of a false alarm from there: without the mention, no incident
            self.channels.post(False, {"title": st["same_title"], "description": "\n".join(l for l in (ev.note, st["same_body"]) if l),
                                       "color": COLOR["low"], "fields": fields, **self._sentry_link(s.id, ev.id)}, photo)
            return True
        if ev.unsure:  # somebody lying down perhaps: without the mention, and it walked on
            body = (st["marked_body"], "") if ev.standing else (st["unsure_body"], hint)
            self.channels.post(False, {"title": st["unsure_down"], "description": "\n".join(l for l in (ev.note, *body) if l),
                                   "color": COLOR["medium"], "fields": fields, **self._sentry_link(s.id, ev.id)}, photo)
            return True
        if not ev.again:
            desc = "\n".join(line for line in (desc, hint) if line)
        title = st["again_title"] if ev.again else st["kind"][ev.kind]
        message = {"title": f"[{t['sev'][sev]}] {title}", "description": desc,
                   "color": COLOR[sev], "fields": fields, **self._sentry_link(s.id, ev.id)}
        if not ev.again:
            message = self._incident(message, SENTRY_KIND[ev.kind], "sentry", s.id, ev.id, title, self._spot(x, y),
                                     f"/api/sentry/sessions/{s.id}/photos/{ev.photo}" if ev.photo else None)
        # seen again: briefly, without the mention (somebody already saw to it)
        self.channels.post(not ev.again, message, photo)
        return True

    # ---------- the guard (guard.py) ----------
    def guard_event(self, s: GuardSession, g: GuardSighting, photo: bytes | None, mention: bool) -> bool:
        """Somebody there (the agent or a detector saw them), or perhaps (too dark): with the picture taken with the
        lights off and the link to the live camera. Whether it went out."""
        if not self.channels.ready():
            return False
        t = self._t()
        gt = t["guard"]
        sure = g.verdict == "person"
        where = gt["dock"] if s.where == "dock" or s.spot is None else self._spot(s.spot[0], s.spot[1])
        desc = "\n".join((gt["by"][g.by], gt["at"].format(where=where), gt["open"]))
        fields = [{"name": t["where"], "value": self._spot(g.x, g.y)},
                  {"name": t["time"], "value": _hhmm(g.at)}]
        message = {"title": gt["sure" if sure else "unsure"], "description": desc,
                   "color": COLOR["high" if sure else "medium"], "fields": fields, **self._link()}
        if sure:
            message = self._incident(message, "after_hours", "guard", s.id, g.id, gt["sure"], self._spot(g.x, g.y),
                                     f"/api/guard/sessions/{s.id}/photos/{g.photo}" if g.photo else None)
        self.channels.post(mention, message, photo)
        return True

    def guard_lit(self, s: GuardSession, g: GuardSighting, photo: bytes) -> None:
        """The second picture, the light on, after the message it follows (no mention)."""
        if not self.channels.ready():
            return
        gt = self._t()["guard"]
        self.channels.post(False, {"title": gt["lit"], "description": gt["lit_body"], "color": COLOR["low"], **self._link()},
                          photo)

    def guard_failed(self, s: GuardSession) -> None:
        """It stopped guarding on its own: with the mention, nobody guards now."""
        gt = self._t()["guard"]
        why = gt["failed_body"].get(s.note.code if s.note else "", gt["failed_body"][""])
        self.channels.post(True,
                          {"title": gt["failed"], "description": why, "color": COLOR["medium"], **self._link()})

    def sentry_paused(self, s: SentrySession, why: str) -> None:
        st = self._t()["sentry"]
        # stuck is with the mention: it could not get home either, and its battery runs down where it stands (on
        # 2026-11-20 it stood stuck from 04:24 until it ran flat, told once without one)
        stuck = why == "stuck"
        if stuck and self._lost(self._sentry_link(s.id)):
            return
        desc = st["why"][why] if stuck else f"{st['why'][why]}\n{st['back']}"
        message = {"title": st["paused"], "description": desc, "color": COLOR["medium" if stuck else "low"],
                   **self._sentry_link(s.id)}
        if stuck:
            message = self._incident(message, "stuck", "sentry", s.id, f"stuck-{int(time.time())}", st["why"][why],
                                     "", None)
        self.channels.post(stuck, message)

    def sentry_unanswered(self, s: SentrySession, ev: SentryEvent, minutes: int) -> None:
        """It guarded what it told for `minutes` and nobody pressed Continue or Home: it goes home. With the mention:
        if somebody does lie there, nobody has come."""
        st = self._t()["sentry"]
        what = st["kind"][ev.kind].split(":")[-1].split("：")[-1].strip()
        body, inc = st["unanswered_body"].format(what=what, minutes=minutes), None
        if self.desk is not None:  # with the incident's reminder due about now, in one message
            inc, reminder = self.desk.count_reminder("sentry", s.id, ev.id)
            body = "\n".join(x for x in (reminder, body) if x)
        message = {"title": st["unanswered"], "description": body, "color": COLOR["medium"], **self._sentry_link(s.id, ev.id)}
        self.channels.post(True, self.desk.message(inc, message) if inc is not None else message)

    def sentry_low(self, s: SentrySession, battery: float) -> None:
        """Off its dock, which it could not get back onto, and the battery nearly flat: with the mention."""
        st = self._t()["sentry"]
        self.channels.post(True,
                          {"title": st["low"].format(b=round(battery)), "description": st["low_body"],
                           "color": COLOR["medium"], **self._sentry_link(s.id)})

    def sentry_resumed(self, s: SentrySession) -> None:
        st = self._t()["sentry"]
        self.channels.post(False, {"title": st["resumed"], "color": COLOR["ok"], **self._sentry_link(s.id)})

    def sentry_no_agent(self, s: SentrySession, down: bool = False) -> None:
        """Nobody looks at its pictures: none set, or (`down`) the model set does not answer."""
        st = self._t()["sentry"]
        self.channels.post(False, {"title": st["no_agent"], "description": st["model_down_body" if down else "no_agent_body"],
                                   "color": COLOR["medium"], **self._sentry_link(s.id)})

    def sentry_sees_again(self, s: SentrySession) -> None:
        st = self._t()["sentry"]
        self.channels.post(False, {"title": st["sees_again"], "color": COLOR["ok"], **self._sentry_link(s.id)})

    def sentry_summary(self, s: SentrySession, since: float, final: bool) -> None:
        """What a stretch did since `since`: at its end, or once a day in a stretch over days off."""
        t = self._t()
        st = t["sentry"]
        end = s.ended or time.time()
        walks = [w for w in s.walks if w.started >= since]
        minutes = sum(((w.ended or end) - w.started) for w in walks) / 60.0
        lines = [st["walked"].format(n=len(walks), minutes=minutes, m=sum(w.distance for w in walks)),
                 st["points"].format(seen=s.seen, points=s.points)]
        for k, a in enumerate(s.areas, 1):
            lines.append(st["area"].format(name=a.name or st["area_name"].format(n=k), every=a.every_min, late=a.late,
                                           worst=a.worst_min))
        events = [e for e in s.events if e.at >= since]
        if events:
            counts = collections.Counter("person_down_unsure" if e.unsure else "smoke_same" if e.kind == "smoke" and e.standing else e.kind for e in events)
            lines.append(st["events"].format(list=t["sep"].join(st["count"][k].format(n=n) for k, n in counts.items())))
        else:
            lines.append(st["nothing"])
        if s.unreachable:
            spots = t["sep"].join(self.where(x, y) if self.where else t["map"].format(x=x, y=y) for x, y in s.unreachable[:5])
            lines.append(st["unreachable"].format(n=len(s.unreachable), list=spots))
        home_failed = [at for at in s.home_failed if at >= since]
        if home_failed:
            lines.append(st["home_failed"].format(n=len(home_failed)))
        pauses = [p for p in s.pauses if p.at >= since and p.why != "patrol"]
        if pauses:
            lines.append(st["pauses"].format(n=len(pauses)))
        if final and st["outcome"].get(s.outcome):
            lines.append(st["outcome"][s.outcome])
        link = self.settings.get().messages.link
        if final and link:
            night = time.strftime("%Y-%m-%d", time.localtime(s.started - 12 * 3600))  # noon to noon, as reports.night_of
            lines.append(t["report"].format(url=f"{link}/?report=night/{night}"))
        title = (st["summary"].format(start=_when(s.started), end=_hhmm(end)) if final
                 else st["daily"].format(start=_when(since)))
        self.channels.post(False, {"title": title, "description": "\n".join(lines)[:4000],
                               "color": COLOR["medium"] if events else COLOR["ok"], **self._sentry_link(s.id)})

    def test(self, kind: str) -> tuple[bool, str]:
        return self.channels.test(kind, self._t()["test"])

    # ---------- inside ----------
    def _raise(self, run: PatrolRun, ev: PatrolEventType, target: str, note: str, where: str, photo: str | None,
               live_run: bool) -> bool:
        with self.lock:
            done = self.sent.setdefault(run.id, set())
            while len(self.sent) > KEEP_RUNS:
                self.sent.popitem(last=False)
            if (ev.id, target) in done:
                return False
            done.add((ev.id, target))
            now = ev.tell and ev.live and live_run
            late = ev.tell and run.id in self.summed  # the summary has gone out: this one goes on its own
            if ev.tell and not late:
                self.later.setdefault(run.id, []).append((ev, where, note, photo, now, target))
            if now or late:
                self._told(run.id)[target] = (ev, where)
        if now or late:
            t = self._t()
            fields = [{"name": t["route"], "value": run.name},
                      {"name": t["where"], "value": where or "-"},
                      {"name": t["time"], "value": _hhmm(time.time())}]
            extra = t["late"] if late else t["looking"] if ev.reaction == "look_closer" and live_run else ""
            desc = "\n".join(x for x in (note, extra) if x)
            message = {"title": f"[{t['sev'][ev.severity]}] {self.name(ev)}", "description": desc,
                       "color": COLOR[ev.severity], "fields": fields, **self._link()}
            message = self._incident(message, ev.id, "patrol", run.id, target, self.name(ev), where,
                                     f"/api/patrol/runs/{run.id}/photos/{photo}" if photo else None)
            self.channels.post(True, message, self.photo(run.id, photo) if photo else None)
        return True

    def _link(self) -> dict:
        link = self.settings.get().messages.link
        return {"url": link} if link else {}

    def _where(self, run: PatrolRun, target: str) -> str:
        stop = next((s for s in run.stops if s.id == target), None)
        if stop is not None:
            return stop.name
        f = next((f for f in run.findings if f.id == target), None)
        if f is not None:
            return self._between(f.after, f.before)
        c = next((c for c in run.changes if c.id == target), None)
        if c is None:
            return ""
        t = self._t()
        near = min(run.stops, key=lambda s: (s.x - c.x) ** 2 + (s.y - c.y) ** 2, default=None)
        if near is not None and (near.x - c.x) ** 2 + (near.y - c.y) ** 2 <= 9:
            return t["near"].format(name=near.name)
        return t["map"].format(x=c.x, y=c.y)

    def _between(self, a: str, b: str) -> str:
        t = self._t()
        return t["between"].format(a=a or t["dock"], b=b or t["dock"])

    def _photo_of(self, run: PatrolRun, target: str) -> str | None:
        stop = next((s for s in run.stops if s.id == target), None)
        if stop is not None:
            return stop.photos[0] if stop.photos else None
        f = next((f for f in run.findings if f.id == target), None)
        if f is not None:
            return f.photo
        c = next((c for c in run.changes if c.id == target), None)
        return c.photo if c is not None else None
