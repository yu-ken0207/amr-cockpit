# 開發

[English](development.md) | **繁體中文** | [日本語](development.ja.md)

[回到 README](../README.zh-TW.md)

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
(cd web && npm ci && npm run build)        # 需要 Node.js 20 以上
.venv/bin/python -m amr_cockpit --adapter mock
.venv/bin/python -m pytest              # 伺服器測試（有幾個會讓模擬機器人實際開；有裝偵測器才會跑它的測試）
(cd web && npm test && npm run typecheck)
(cd web && npm run dev)                 # http://localhost:5173，資料轉給 8960 上的伺服器
```

想參與開發請看 [CONTRIBUTING.md](../CONTRIBUTING.md)（英文）。資安問題請照 [SECURITY.md](../SECURITY.md) 私下回報。各版本的改動在 [CHANGELOG.md](../CHANGELOG.md)。

## 架構

每個檔案的第一行都寫了它是做什麼的。

```
amr_cockpit/                                                    Python 伺服器（FastAPI）
  adapters/                                                     每種機器人一個模組：base.py（介面）、kachaka.py、ros2.py、mock.py
  teleop.py, safety.py, zones.py                                手動駕駛、防碰撞、禁行區
  planner.py, route_runner.py, corridor.py                      避開牆和禁行區的路線、照著走、路上多出來的東西
  maps.py, own_places.py, things.py                             地圖、存好的地點、東西在哪裡看過
  patrol.py, scheduler.py, onway.py, recording.py               巡檢、時間到自動開始、路上記錄什麼
  compare.py, coverage.py, patrol_judge.py                      跟之前比有什麼不同、照片照到了什麼、模型的判斷
  sentry.py, guard.py, lookout.py                               下班後看守、定點看守、做事時順便留意
  judge.py, models.py, people.py, look.py                       背後的模型：看照片、認人、比對相似度
  alerts.py, notify.py, incidents.py, digest.py                 通知什麼、送到哪裡、誰接手、早上的總結
  assistant.py, actions.py, commands.py, todo.py, orders.py     一句話變成步驟並執行、斜線指令、待辦清單、長期交代
  chats.py, hearing.py, addressed.py                            對話紀錄、語音、是不是在跟機器人說話
  mcp_server.py, asks.py                                        給外部 AI 代理用的工具和問題
  shelf_mover.py, delivery.py, finder.py, guide.py, follow_me.py  搬架子、送東西、找東西、帶路、跟隨
  capture.py, capture_plans.py, reshoot.py, area.py             為 3D 重建拍照
  twin_sync.py, dry_run.py, sim2real.py                         實體機器人旁邊的模擬分身
  access.py, auth.py, audit.py, privacy.py                      角色、登入、操作紀錄、遮住人物
  records.py, reports.py, report_pdf.py                         把紀錄寫成文字、PDF 和 CSV
  server.py, protocol.py                                        網頁和 WebSocket；所有訊息的定義，有版本
web/                                                            React + TypeScript + Vite
  src/api/                                                      WebSocket 連線、REST、產生的型別
  src/features/                                                 網頁的每個部分一個資料夾
  src/i18n/                                                     英文、繁體中文、日文的文字
schema/                                                         產生的 JSON schema
```

瀏覽器和伺服器之間用一條 WebSocket 傳 JSON（狀態每秒 10 次，指令反方向），另外有幾個 REST API 和 MJPEG 鏡頭串流（裝了 webrtc 選配也能用 WebRTC 影像）；MJPEG 每張畫面都附上長度和拍下的時間（`X-Taken`，跟狀態訊息的 `at` 用同一個時鐘），網頁就能一張一張讀，也知道每張有多舊。訊息只在 `protocol.py` 定義一次；`python -m amr_cockpit.protocol > schema/protocol.schema.json` 和 `npm run gen:protocol` 會重新產生 schema 和 TypeScript 型別，兩邊對不上時測試會失敗。

### 接新的機器人

在 `amr_cockpit/adapters/base.py` 繼承 `RobotAdapter`：

- 描述這台機器人：`body`（車身外框）、`lidar`、`cameras`（每顆鏡頭裝在哪、往哪個角度看，畫路線和點地面找位置都要用；機器人有發布 static TF 的話，照 Kachaka 轉接層那樣直接讀）、`max_linear`、`max_angular`，以及 `features`（畫面要提供哪些功能：`map`、`navigation`、`docking`、`speech`、`lights_front` 等）；
- 用自己的執行緒把資料放進去：`status`、`scan`、`odom`、`pose`、各鏡頭的 JPEG；
- 實作 `set_velocity` 和 `release`，再加上 `features` 裡承諾的指令。

最後在 `adapters/__init__.py` 登記。機器人沒有列在 `features` 的功能，畫面上都不會出現。`adapters/ros2.py` 是任何用 Nav2 的 ROS 2 機器人都能用的例子。
