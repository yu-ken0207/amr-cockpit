"""Patrol events: which finding or verdict is which event, what it triggers, and the messages.

A verdict from an agent names the event it matched; the cockpit's own findings map to events here (a person met
on the way: somebody there after hours; a confirmed new obstacle in the corridor: something new in the way).
Every message is one sentence, with the photo and the link: what, and where in words. Live events are posted the
moment they come in, the rest together when the run ends, each once per run and spot. When agents judge a run's photos,
those wait for their last verdicts for a while after the run ends; one that comes in later still goes out on its own.
What the lidar alone found and an agent then judged normal is not told; if it had been, a short follow-up says so. How
a run or a night went is for the morning message (digest.py).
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

REST_WAIT_S = 150.0  # the longest what a run found waits for agents' verdicts on the last stops and the changes
SETTLE_POLL_S = 1.0
KEEP_RUNS = 20  # runs whose sent alerts are remembered (to post nothing twice)

COLOR = {"high": 0xFF453A, "medium": 0xFF9F0A, "low": 0xFFD60A, "ok": 0x30D158}
TEXT = {
    "en": {
        # what was found, each a message of one sentence: the photo and the link say the rest
        "say": {
            "person": "{where}: somebody there", "person_down": "{where}: somebody lying on the floor, the robot stays and watches",
            "smoke": "{where}: smoke or flames, the robot stays and watches",
            "again": "{where}: smoke or flames again, perhaps the same", "same": "{where}: looks like flames, the same as an earlier false alarm",
            "down_perhaps": "{where}: somebody lying on the floor perhaps, please look at the photo",
            "down_marked": "{where}: somebody lying on the floor perhaps, or the thing marked as fixed there",
            "smoke_perhaps": "{where}: smoke or flames perhaps, please look at the photo",
            "waits": ", the task waits {minutes} minutes for an answer",
            "guard": "{where}: somebody there while on guard", "guard_perhaps": "{where}: somebody there perhaps while on guard, please look at the photo",
            "perhaps": "perhaps {what}",
            "found": "{where}: {what}",
            "many": "{name}: {n} things found ({where})", "cleared": "{where}: the AI looked at the photo, nothing wrong",
            "task_person_down": "{where}: somebody lying on the floor, the robot stays and the task waits",
            "task_smoke": "{where}: smoke or flames, the robot stays and the task waits",
            "nobody": "{what}: nobody came for {minutes} minutes, the robot goes back to its dock"},
        "event": {"person_down": "Someone lying on the floor", "smoke_fire": "Smoke or flames",
                  "new_object": "Something new in the way", "gone": "Something gone", "door_open": "Door left open",
                  "after_hours": "Somebody there after hours", "check_failed": "Check failed"},
        "route": "Route", "where": "Where", "time": "Time", "between": "between {a} and {b}", "dock": "the dock",
        "map": "map ({x:.1f}, {y:.1f})",
        "looked": "Closer look taken: {event}, {where}", "open": "Open the cockpit",
        "obstacle": "The lidar found something new in the corridor",
        "person": "Somebody was met on the way", "test": "AMR Cockpit test message: patrol alerts will arrive here.",
        "sep": ", ",
        "near": "near {name}",
        "new_here": "something new in the way",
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
            "dock": "the dock",
            "lit": "Guard: with the light on", "lit_body": "The front light went on after the message above.",
            "failed": "Guard stopped", "failed_body": {"guard_unreachable": "It could not get to its spot.",
                                                      "dock_failed": "It could not get onto its dock.",
                                                      "": "It failed and stopped: see the server log."},
        },
        "sentry": {
            "kind": {"person": "Sentry: somebody there", "person_down": "Sentry: somebody lying on the floor",
                     "smoke": "Sentry: smoke or flames"},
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
            "low": "Sentry: not on the dock, battery {b} %", "low_body": "It could not get back onto its dock and keeps trying. Please put it on the dock.",
        },
    },
    "zh-TW": {
        "say": {
            "person": "{where}：有人", "person_down": "{where}：有人倒地，機器人停在現場看守",
            "smoke": "{where}：有煙或火光，機器人停在現場看守",
            "again": "{where}：再次看到煙或火光，可能是同一處", "same": "{where}：看起來像火光，和之前的誤報相同",
            "down_perhaps": "{where}：疑似有人倒地，請看照片確認",
            "down_marked": "{where}：疑似有人倒地，也可能是標示過的固定物品",
            "smoke_perhaps": "{where}：疑似有煙或火光，請看照片確認",
            "waits": "，任務暫停 {minutes} 分鐘等候回應",
            "guard": "{where}：警戒時發現有人", "guard_perhaps": "{where}：警戒時發現疑似有人，請看照片確認",
            "perhaps": "疑似{what}",
            "found": "{where}：{what}",
            "many": "{name}：發現 {n} 處異常（{where}）", "cleared": "{where}：AI 看過照片，沒有異常",
            "task_person_down": "{where}：有人倒地，機器人停在現場，任務暫停",
            "task_smoke": "{where}：有煙或火光，機器人停在現場，任務暫停",
            "nobody": "{what}：{minutes} 分鐘無人處理，機器人回充電座"},
        "event": {"person_down": "有人倒地", "smoke_fire": "冒煙或火光", "new_object": "走道出現新物品",
                  "gone": "物品不見", "door_open": "門未關", "after_hours": "下班後有人", "check_failed": "檢查未通過"},
        "route": "路線", "where": "地點", "time": "時間", "between": "{a} 至 {b}", "dock": "充電座",
        "map": "地圖 ({x:.1f}, {y:.1f})",
        "looked": "補拍完成：{event}，{where}", "open": "開啟駕駛台",
        "obstacle": "光達偵測到走道出現新物品",
        "person": "途中遇到人員", "test": "AMR Cockpit 測試通知：巡檢通知會傳送到此處。",
        "sep": "、",
        "near": "{name}附近",
        "new_here": "走道上多了東西",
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
            "dock": "充電座",
            "lit": "警戒：開燈後的照片", "lit_body": "上一則通知後，機器人已開啟前燈。",
            "failed": "警戒中斷", "failed_body": {"guard_unreachable": "機器人無法到達警戒點。",
                                                  "dock_failed": "機器人無法回充電座。",
                                                  "": "發生錯誤而停止，請查看伺服器紀錄。"},
        },
        "sentry": {
            "kind": {"person": "哨兵：有人", "person_down": "哨兵：有人倒地", "smoke": "哨兵：冒煙或火光"},
            "started": "哨兵開始", "until": "到 {at}。",
            "paused": "哨兵暫停", "resumed": "哨兵繼續",
            "why": {"someone": "有人正在使用機器人。", "someone_else": "有人透過駕駛台以外的方式控制機器人。",
                    "estop": "有人按了緊急停止。", "battery": "電量不足。", "patrol": "排程巡檢進行中。", "guard": "機器人警戒中。", "stuck": "機器人卡住且無法回充電座，請到現場查看。每 15 分鐘自動重試。"},
            "back": "機器人閒置 5 分鐘後會自動繼續。",
            "no_agent": "哨兵：目前無法判斷冒煙與倒地",
            "no_agent_body": "尚未設定看照片的 AI 模型（設定 › 模型 › 哨兵和巡檢），哨兵只偵測人員。",
            "model_down_body": "看照片的 AI 模型沒有回應。哨兵繼續巡邏，只偵測人員。恢復後會再通知。",
            "sees_again": "哨兵：已恢復判斷冒煙與倒地",
            "low": "哨兵：無法回充電座，電量剩 {b}%", "low_body": "機器人無法回充電座，正在自動重試。請將機器人放回充電座。",
        },
    },
    "ja": {
        "say": {
            "person": "{where}：人がいます", "person_down": "{where}：人が倒れています。ロボットがその場で見守っています",
            "smoke": "{where}：煙か火が見えます。ロボットがその場で見守っています",
            "again": "{where}：また煙か火が見えます。同じ所かもしれません", "same": "{where}：火のように見えますが、前の誤報と同じです",
            "down_perhaps": "{where}：人が倒れているかもしれません。写真を確認してください",
            "down_marked": "{where}：人が倒れているか、固定物と記録した物かもしれません",
            "smoke_perhaps": "{where}：煙か火かもしれません。写真を確認してください",
            "waits": "（タスクは {minutes} 分間、返事を待ちます）",
            "guard": "{where}：警戒中に人を見つけました", "guard_perhaps": "{where}：警戒中、人がいるかもしれません。写真を確認してください",
            "perhaps": "{what}かもしれない",
            "found": "{where}：{what}",
            "many": "{name}：{n} か所で異常（{where}）", "cleared": "{where}：AI が写真を確認し、異常はありません",
            "task_person_down": "{where}：人が倒れています。ロボットがその場に止まり、タスクは待っています",
            "task_smoke": "{where}：煙か火が見えます。ロボットがその場に止まり、タスクは待っています",
            "nobody": "{what}：{minutes} 分間、誰も対応していません。ロボットは充電ドックに戻ります"},
        "event": {"person_down": "人が倒れている", "smoke_fire": "煙や火", "new_object": "通路に新しい物",
                  "gone": "物がなくなった", "door_open": "ドアが開いたまま", "after_hours": "時間外に人がいる", "check_failed": "点検で異常"},
        "route": "ルート", "where": "場所", "time": "時刻", "between": "{a}と{b}の間", "dock": "充電ドック",
        "map": "地図 ({x:.1f}, {y:.1f})",
        "looked": "撮り直し完了：{event}、{where}", "open": "コックピットを開く",
        "obstacle": "LiDAR が通路に新しい物を検知",
        "person": "途中で人に会った", "test": "AMR Cockpit のテスト通知：巡回の通知はここに届きます。",
        "sep": "、",
        "near": "{name}付近",
        "new_here": "通路に物が増えています",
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
            "dock": "充電ドック",
            "lit": "警戒：ライト点灯後の写真", "lit_body": "上の通知のあと、前のライトをつけました。",
            "failed": "警戒中断", "failed_body": {"guard_unreachable": "警戒する場所まで行けませんでした。",
                                                  "dock_failed": "充電ドックに戻れませんでした。",
                                                  "": "エラーで止まりました。サーバーのログを見てください。"},
        },
        "sentry": {
            "kind": {"person": "見回り：人がいる", "person_down": "見回り：人が倒れている", "smoke": "見回り：煙や火"},
            "started": "見回り開始", "until": "{at} まで。",
            "paused": "見回り一時停止", "resumed": "見回り再開",
            "why": {"someone": "誰かがロボットを使っています。", "someone_else": "コックピット以外からロボットが操作されています。",
                    "estop": "非常停止が押されました。", "battery": "バッテリーが少なくなっています。", "patrol": "巡回中です。", "guard": "ロボットが警戒中です。", "stuck": "ロボットが動けなくなり、充電ドックにも戻れません。誰かが見に行かないと、その場でバッテリーが切れます。15 分ごとに自分でもう一度試します。"},
            "back": "ロボットが 5 分間使われなければ、自動で再開します。",
            "no_agent": "見回り：煙と倒れている人を判定できません",
            "no_agent_body": "写真を見る AI モデルが設定されていません（設定 › モデル › 見回りと巡回）。人がいるかだけを見ます。",
            "model_down_body": "写真を見る AI モデルが応答しません。見回りを続け、人がいるかだけを見ます。戻ったらお知らせします。",
            "sees_again": "見回り：煙と倒れている人の判定を再開しました",
            "low": "見回り：充電ドックに戻れません、バッテリー残り {b}%", "low_body": "ロボットが充電ドックに戻れず、再試行を続けています。ドックに戻してください。",
        },
    },
}


def _hhmm(t: float | None) -> str:
    return time.strftime("%H:%M", time.localtime(t)) if t else "--:--"


def _when(t: float) -> str:
    return time.strftime("%m-%d %H:%M", time.localtime(t))


class Alerts(PatrolHooks):
    """`photo(run_id, name)` reads a stored (masked) photo of a run, or None. `settled(run_id)` says whether the
    verdicts still expected for an ended run are in; without it what is left goes out as soon as the run ends."""

    def __init__(self, settings: PatrolSettingsStore, channels: Channels, photo,
                 settled: Callable[[str], bool] | None = None, wait_s: float = REST_WAIT_S,
                 verdicts: Callable[[str], dict[str, str]] | None = None,
                 held: Callable[[PatrolRun, PatrolChange], str | None] | None = None,
                 near: Callable[[float, float], str | None] | None = None,
                 jumped: Callable[[], dict | None] = lambda: None):
        """`verdicts(run_id)`: the agents' latest verdict on each target of a run (normal, abnormal, unclear).
        `held(run, change)`: why a change is only recorded, not told: "quiet" (in a record-only area), "first" (the
        route's last compared run did not have it), or None. `near(x, y)`: the saved place near a spot, if any.
        `jumped()`: the robot came back from being out of reach somewhere else than it stood (health.py), or None."""
        self.where: Callable[[float, float], str] | None = None  # a spot in words (reports.Where), set by the server
        self.room: Callable[[float, float], str] | None = None  # the same without a way on the map (reports.Where.near)
        # for the morning message (digest.py): what was told, and when no model looks at the sentry's pictures
        self.log: Callable[..., None] = lambda source, ref, target, where, what, at=None: None
        self.blind: Callable[[bool], None] = lambda on: None
        self.desk = None  # incidents.Desk, set by the server: alerts of the kinds that are incidents open one
        self.settings, self.channels, self.photo, self.near = settings, channels, photo, near
        self.settled, self.wait_s, self.verdicts, self.held = settled, wait_s, verdicts, held
        self.jumped, self.lost_told = jumped, None  # the jump that was told as the robot being lost
        self.own_since: float | None = None  # the robot is on its own since then (on_own)
        self.lock = threading.Lock()
        self.sent: collections.OrderedDict[str, set] = collections.OrderedDict()  # run id -> (event, target) handled
        self.later: dict[str, list] = {}  # run id -> items to tell when it ends: event, where, note, photo, posted live
        self.ended_runs: collections.OrderedDict[str, None] = collections.OrderedDict()  # runs whose items went out
        # run id -> target -> (event, where) for what was told as a finding: live, late or when it ended
        self.told: collections.OrderedDict[str, dict] = collections.OrderedDict()

    def _t(self) -> dict:
        return TEXT.get(self.settings.get().messages.language, TEXT["en"])

    def _say(self, key: str, **words) -> str:
        said = self._t()["say"][key].format(**words)
        return said if key == "perhaps" else said[:1].upper() + said[1:]  # that one is put into another line

    def _room(self, x: float, y: float) -> str:
        """A spot as somebody in the building knows it (never as coordinates), when the server can say."""
        return self.room(x, y) if self.room is not None else self._spot(x, y)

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
        """Whether a change is only recorded (`held`), not told."""
        c = next((c for c in run.changes if c.id == target), None)
        return c is not None and self.held is not None and ev.id not in self.URGENT and self.held(run, c) is not None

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
            self._rest(run)
        else:  # the run's own thread must not wait for agents
            threading.Thread(target=self._rest_when_settled, args=(run,), daemon=True, name="run-ended").start()

    def _rest_when_settled(self, run: PatrolRun) -> None:
        deadline = time.monotonic() + self.wait_s
        while time.monotonic() < deadline:
            try:
                if self.settled(run.id):
                    break
            except Exception:  # noqa: BLE001  a check that fails must not keep it back
                break
            time.sleep(SETTLE_POLL_S)
        self._rest(run)

    def _rest(self, run: PatrolRun) -> None:
        with self.lock:
            items = self.later.pop(run.id, [])
            self.ended_runs[run.id] = None
            while len(self.ended_runs) > KEEP_RUNS:
                self.ended_runs.popitem(last=False)
        said = self.verdicts(run.id) if self.verdicts is not None else {}
        items = [i for i in items if said.get(i[5]) != "normal"]
        with self.lock:
            told = self._told(run.id)
            for ev, where, *_, target in items:
                told[target] = (ev, where)
        self._found(run, [i for i in items if not i[4]])

    def _found(self, run: PatrolRun, items: list) -> None:
        """What was found and not told while it drove, in one sentence; how the run went is for the morning (digest.py)."""
        if not items:
            return
        worst = max((ev for ev, *_ in items), key=lambda e: ("low", "medium", "high").index(e.severity))
        places = list(dict.fromkeys(where or run.name for _, where, *_ in items))
        if len(items) == 1:
            ev, where, note, *_ = items[0]
            said = self._sentence(ev, places[0], note)
        else:
            said = self._say("many", name=run.name, n=len(items), where=self._t()["sep"].join(places[:4]))
        photo = next((p for _, _, _, p, *_ in items if p), None)
        for ev, where, note, _, _, target in items:
            self.log("patrol", run.id, target, where or run.name, note.strip().rstrip("。.") or self.name(ev))
        self.channels.post(False, {"title": said, "color": COLOR[worst.severity], "data": self._data(places[0], run=run), **self._run_link(run)},
                          self.photo(run.id, photo) if photo else None)

    def _sentence(self, ev: PatrolEventType, where: str, note: str) -> str:
        """An event in one sentence: what the one who judged it said, else the event's name."""
        return self._say("found", where=where, what=note.strip().rstrip("。.") or self.name(ev))

    def _data(self, where: str, at: float | None = None, run: PatrolRun | None = None) -> dict:
        """For a program of one's own (notify.py, webhook): what the sentence says, apart."""
        t = self._t()
        return {**({t["route"]: run.name} if run is not None else {}), t["where"]: where or "-", t["time"]: _hhmm(at or time.time())}

    def cleared(self, run: PatrolRun, target: str, note: str) -> None:
        """An agent judged a target normal: if it was already told as a finding, say it was not."""
        with self.lock:
            was = self.told.get(run.id, {}).pop(target, None)
        if was is not None:
            self.channels.post(False, {"title": self._say("cleared", where=was[1] or run.name), "color": COLOR["ok"], **self._run_link(run)})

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
        hold = sure and not again
        if hold:
            said = "🚨 " + self._say(f"task_{kind}", where=where)
        elif again:
            said = self._say("again", where=where)
        else:
            said = "⚠️ " + self._say("smoke_perhaps" if kind == "smoke" else "down_marked" if fixed else "down_perhaps", where=where)
            if waits:
                said += self._say("waits", minutes=waits)
        message = {"title": said, "color": COLOR["high" if hold else "medium"], "data": self._data(where), **self._chat_link(chat)}
        if hold:
            message = self._incident(message, SENTRY_KIND[kind], "assistant", task, target, self._t()["event"][SENTRY_KIND[kind]], where,
                                     f"/api/assistant/photos/{photo}" if photo else None)
        if not self.channels.ready():
            return False
        if not again:
            what = self._t()["event"][SENTRY_KIND[kind]]
            self.log("assistant", task, target, where, what if hold else self._say("perhaps", what=what))
        self.channels.post(hold, message, image)
        return True

    def lookout_unanswered(self, kind: str, where: str, goal: str, chat: str, minutes: int) -> None:
        """Nobody said how the task goes on: with the mention, as somebody may still lie there."""
        what = self._say("found", where=where, what=self._t()["event"][SENTRY_KIND[kind]])
        self.channels.post(True, {"title": self._say("nobody", what=what, minutes=minutes), "color": COLOR["medium"],
                                  "data": self._data(where), **self._chat_link(chat)})

    def why(self, code: str) -> str:
        """A reason in words, "" for one that has none here."""
        return self._t()["why"].get(code, "")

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
        """Somebody there, somebody lying down, smoke: at once, one sentence with its photo and the link, where the buttons
        are. Whether it went out."""
        if not self.channels.ready():
            return False
        x, y = (ev.x, ev.y) if ev.x is not None and ev.y is not None else (ev.from_x, ev.from_y)
        where = self._room(x, y)
        link = {"data": self._data(where, ev.at), **self._sentry_link(s.id, ev.id)}
        # without the mention: as in the photo of a false alarm from there; lying down perhaps, and it walked on; seen
        # again after somebody saw to it
        quiet = ("same" if ev.kind == "smoke" and ev.standing else
                 ("down_marked" if ev.standing else "down_perhaps") if ev.unsure else "again" if ev.again else None)
        if quiet is not None:
            mark = "⚠️ " if ev.unsure else ""
            if ev.unsure:
                self.log("sentry", s.id, ev.id, where, self._say("perhaps", what=self._t()["event"][SENTRY_KIND[ev.kind]]), ev.at)
            self.channels.post(False, {"title": mark + self._say(quiet, where=where), "color": COLOR["low" if quiet == "same" else "medium"], **link}, photo)
            return True
        high = ev.kind != "person"
        self.log("sentry", s.id, ev.id, where, self._t()["event"][SENTRY_KIND[ev.kind]], ev.at)
        message = {"title": ("🚨 " if high else "") + self._say(ev.kind, where=where), "color": COLOR["high" if high else "medium"], **link}
        message = self._incident(message, SENTRY_KIND[ev.kind], "sentry", s.id, ev.id, self._t()["sentry"]["kind"][ev.kind], where,
                                 f"/api/sentry/sessions/{s.id}/photos/{ev.photo}" if ev.photo else None)
        self.channels.post(True, message, photo)
        return True

    # ---------- the guard (guard.py) ----------
    def guard_event(self, s: GuardSession, g: GuardSighting, photo: bytes | None, mention: bool) -> bool:
        """Somebody there (the agent or a detector saw them), or perhaps (too dark): with the picture taken with the
        lights off and the link to the live camera. Whether it went out."""
        if not self.channels.ready():
            return False
        sure, where = g.verdict == "person", self._room(g.x, g.y)
        said = "🚨 " + self._say("guard", where=where) if sure else "⚠️ " + self._say("guard_perhaps", where=where)
        what = self._t()["event"]["after_hours"]
        self.log("guard", s.id, g.id, where, what if sure else self._say("perhaps", what=what), g.at)
        message = {"title": said, "color": COLOR["high" if sure else "medium"], "data": self._data(where, g.at), **self._link()}
        if sure:
            message = self._incident(message, "after_hours", "guard", s.id, g.id, self._t()["guard"]["sure"], where,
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
        x, y = (ev.x, ev.y) if ev.x is not None and ev.y is not None else (ev.from_x, ev.from_y)
        where = self._room(x, y)
        what = self._say("found", where=where, what=self._t()["event"][SENTRY_KIND[ev.kind]])
        inc = self.desk.count_reminder("sentry", s.id, ev.id) if self.desk is not None else None  # it is the incident's reminder due about now
        message = {"title": self._say("nobody", what=what, minutes=minutes), "color": COLOR["medium"], "data": self._data(where),
                   **self._sentry_link(s.id, ev.id)}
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
        self.blind(True)
        st = self._t()["sentry"]
        self.channels.post(False, {"title": st["no_agent"], "description": st["model_down_body" if down else "no_agent_body"],
                                   "color": COLOR["medium"], **self._sentry_link(s.id)})

    def sentry_sees_again(self, s: SentrySession) -> None:
        self.blind(False)
        st = self._t()["sentry"]
        self.channels.post(False, {"title": st["sees_again"], "color": COLOR["ok"], **self._sentry_link(s.id)})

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
            late = ev.tell and run.id in self.ended_runs  # what it found has gone out: this one goes on its own
            if ev.tell and not late:
                self.later.setdefault(run.id, []).append((ev, where, note, photo, now, target))
            if now or late:
                self._told(run.id)[target] = (ev, where)
        if now or late:
            high = ev.severity == "high"
            self.log("patrol", run.id, target, where or run.name, note.strip().rstrip("。.") or self.name(ev))
            message = {"title": ("🚨 " if high else "") + self._sentence(ev, where or run.name, note), "color": COLOR[ev.severity],
                       "data": self._data(where, run=run), **self._run_link(run)}
            message = self._incident(message, ev.id, "patrol", run.id, target, self.name(ev), where,
                                     f"/api/patrol/runs/{run.id}/photos/{photo}" if photo else None)
            self.channels.post(True, message, self.photo(run.id, photo) if photo else None)
        return True

    def _link(self) -> dict:
        link = self.settings.get().messages.link
        return {"url": link} if link else {}

    def _run_link(self, run: PatrolRun) -> dict:
        """The cockpit opened on this run's record."""
        link = self.settings.get().messages.link
        return {"url": f"{link}/?run={run.id}"} if link else {}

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
        return self._room(c.x, c.y)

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
