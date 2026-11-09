# AMR Cockpit

在瀏覽器裡開自主移動機器人（AMR），就像坐在車上一樣：前鏡頭是擋風玻璃，後鏡頭是後照鏡，地圖、禁行區和路線導航都在同一個畫面上。支援 [Kachaka](https://kachaka.life/)、內建的模擬機器人，以及任何你寫好 adapter 的機器人。

[English](README.md) | **繁體中文** | [日本語](README.ja.md)

## 有哪些功能

- **擋風玻璃畫面**：前鏡頭滿版，地面上畫出車身接下來會走的路線，紅、黃、綠橫線是 0.3、0.6、1 公尺；認出來的人會框起來，1 公尺內變紅色。禁行區像路面標線一樣畫在地上，規劃好的路線也會像 AR 導航一樣畫在地上。點地面上的位置就能放大頭針。倒車時換成後鏡頭。
- **用鍵盤開，有防撞**：W/A/S/D 或方向鍵。伺服器從機器人實際的移動狀態出發，用光達預測接下來 1 秒車身會掃過哪裡，離任何東西不到 5 公分前就減速或停下。放開按鍵、切換視窗或斷線，0.3 秒內就下停車指令（實測 Kachaka 在 0.5 到 0.9 秒內停穩）。最高速度和轉向靈敏度都可以調。
- **像汽車導航的地圖**：小地圖跟著車子、車頭朝上，開車時自動放大。大地圖可以縮放、拖曳。放一根大頭針或選一個地點，就算出路線、距離和預計時間。路線由伺服器規劃，會繞開牆和禁行區；禁行區旁邊只剩窄縫時，寧可繞遠一點走寬的路。機器人每一段都用它自己的導航開，避開現場的障礙物；駕駛台只在要繞開禁行區的地方加轉角，機器人過不去時會停下並說明原因。按「回家」或低電量自動回家也走同樣規劃的路，最後一段由機器人自己對準充電座。搬家具也一樣：開去拿家具、載著家具走（照家具的寬度規劃）都會繞開禁行區，載起來和放下由機器人自己做。
- **擋得住的禁行區**：在網頁上畫的禁行區存在伺服器上。手動駕駛時把邊界當成牆。機器人自己導航時，快要碰到就取消：駕駛台用機器人實際的速度往前預估一秒，因為碰到才取消的話，機器人會滑進去一大段。被擋在禁行區旁邊的機器人，轉身離開時車角可以稍微掃過邊界。
- **排程巡檢**：在地圖上放站點（存好的地點或地圖上任一點，可以指定朝向），每一站寫下「這一站要看什麼」。路線完整試跑過一次，就能排時間讓它自己跑，不用有人在旁邊開：它會等電量夠、確定沒人在開，打開車燈，到每一站拍照；到不了的站會先拍下擋路的東西再跳過，最後回充電座。巡檢途中按任何方向鍵就能接手開，巡檢會先暫停。
- **巡檢紀錄**：每一趟都會留下走過的路、各站照片和路上遇到的事：碰到人、卡住或繞路的地方，還有試跑時沒有、走道上多出來的東西。整趟可以沿著地圖重播。存下來的照片裡，人都會打馬賽克。其他 AI 程式（例如看照片找異常的視覺模型）可以在巡檢進行中就收到每一站的照片，看完把判斷結果寫回紀錄。詳細規格見 [docs/patrol.md](docs/patrol.md)（英文）。
- **其他儀表**：電量、車燈、機器人錯誤（用原廠的說明文字）、影像延遲和畫面張數、低電量自動回充電座、拍照存證（所有鏡頭加上當時位置）、對講、搬家具、深度相機；機器人有這個功能才會出現。
- **三種語言**：English、日本語、繁體中文。
- **登入**：信任的網段（例如 VPN）不用登入，其他人用存取權杖登入。

## 沒有機器人也能試

模擬機器人會在一間小辦公室裡跑，有牆、桌子、充電座、光達和兩個即時算出來的鏡頭畫面。

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
(cd web && npm ci && npm run build)        # 需要 Node.js 20 以上
.venv/bin/python -m amr_cockpit --adapter mock
```

打開 http://localhost:8960，按「離開充電座」，再用 W/A/S/D 開。

## 開 Kachaka

1. 在 Kachaka App 的設定裡打開 API。
2. 安裝 Kachaka 用的套件，寫好設定檔：

   ```bash
   .venv/bin/pip install -e ".[kachaka]"
   cp cockpit.example.toml cockpit.toml     # 把 adapter 改成 "kachaka"，填上機器人的位址
   .venv/bin/python -m amr_cockpit --config cockpit.toml
   ```

Kachaka 的 API 沒有密碼，同一個網路上誰都能開這台機器人。不用的時候請在 App 把 API 關掉。

### 開機自動啟動

排程巡檢和低電量自動回家，都只在伺服器開著時才有效。要讓它跟著電腦開機啟動，請裝成 systemd 使用者服務：[deploy/amr-cockpit.service](deploy/amr-cockpit.service) 裡有設定檔和四個步驟。

## 按鍵

| 按鍵 | 動作 |
|---|---|
| W / ↑ | 前進 |
| A、D / ←、→ | 原地轉；和前進一起按是轉彎 |
| S / ↓ | 倒車（主畫面換成後鏡頭）；倒車時 A、D 跟開車一樣，往左打車尾就往左 |
| Shift（按著） | 慢速 |
| 空白鍵 | 停車，也會取消機器人正在做的事；沒有控制權時是緊急停止 |
| 點畫面上的地面 | 在那裡放大頭針 |
| Enter / Esc | 開到大頭針 / 清掉大頭針 |
| P / T / M / L | 拍照 / 深度相機 / 大地圖 / 車燈 |

同一時間只有一個人能開。打開網頁只是在看；沒人在控制時，按方向鍵或任何指令就會拿到控制權。導航途中按任何方向鍵，就換成手動開。

## 設定

參考 [`cockpit.example.toml`](cockpit.example.toml)。最重要的是誰可以連進來：

```toml
[auth]
allow_networks = ["127.0.0.0/8", "::1/128"]   # 從這些網段連進來不用登入
token = ""                                     # 其他人用這個權杖登入；空白就是關掉登入
```

權杖也可以用環境變數 `AMR_COCKPIT_TOKEN` 設定。禁行區、照片和巡檢紀錄存在 `data_dir` 底下。

如果要讓 AI 看巡檢結果，還要多設一項：哪些電腦可以拿到打碼前的巡檢照片、寫入判斷結果。

```toml
[agent]
allow_networks = ["127.0.0.0/8", "::1/128"]   # 預設只有本機；把跑 AI 的那台電腦加進來
```

### 巡檢照片裡的人會打馬賽克

巡檢照片存檔前，畫面裡的每個人都會打上粗馬賽克：認不出是誰，但看得出姿勢，倒在地上的人存下來還是看得出倒在地上。機器人自己認出來的人一定會打碼；想在存檔前對同一張畫面再檢查一次，可以另外裝第二個偵測器（YOLOX-nano，Apache-2.0 授權，約 4 MB）：

```bash
.venv/bin/pip install -e ".[people]"
.venv/bin/python -m amr_cockpit --config cockpit.toml --get-people-model
```

伺服器啟動時會顯示用了哪些偵測器。還是可能有人沒打到，例如大半個身體被擋住，或畫面很暗的時候，所以開始巡檢前，請先告訴在那裡工作的人。

## 安全：做得到和做不到的

- **誰都能按的緊急停止**：紅色的「緊急停止」按鈕不只控制的人能按，在旁邊看的人也能按（也可以按空白鍵）。按下後會停掉手動駕駛、路線和機器人自己的指令，而且會一直鎖住：要有人按兩次「解除」，機器人才會再動，低電量自動回家也會等。
- 防撞只靠 2D 光達，比光達低或高的東西（電線、桌子邊緣）看不到。
- 光達看不到車子後面的機型（例如 Kachaka），倒車最快 0.1 m/s，後方只會避開地圖上的牆和光達最近 10 秒看過的東西。後面新出現的東西只看得到後鏡頭。
- 停在充電座上、機器人正在執行自己的指令、回報錯誤，或載著家具時，都不能手動開（防撞只算車身本身）。
- 禁行區是由這套系統負責擋，不是機器人自己。想讓機器人自己規劃路線時也繞開，請在機器人的軟體裡設一樣的禁行區。載起和放下家具是機器人自己的動作，駕駛台會在它碰到禁行區之前停下。
- 巡檢和手動導航用同一套路線規劃，禁行區一樣擋得住。按緊急停止，巡檢就在原地結束；按方向鍵可以接手開，巡檢會先暫停。
- 這是遠端駕駛工具，不是通過安全認證的系統。機器人周圍仍然要有人負責。

## 架構

```
amr_cockpit/           Python 伺服器（FastAPI）
  adapters/            每種機器人一個模組：base.py（介面）、kachaka.py、mock.py
  teleop.py, safety.py 手動駕駛迴圈和防撞
  planner.py           在地圖上規劃路線，繞開牆和禁行區
  route_runner.py      照規劃好的路線一段一段開
  shelf_mover.py       搬家具：開到家具前、交給機器人載起來、繞開禁行區載過去
  zones.py             禁行區：儲存、把邊界當障礙、車身離禁行區多遠
  patrol.py            巡檢路線、執行和紀錄
  scheduler.py         時間到就開始巡檢，並刪掉過期的紀錄
  onway.py             巡檢在站和站之間記下的東西
  corridor.py          和試跑那趟比，找出走道上多出來的東西
  privacy.py           幫存下來的照片裡的人打馬賽克
  people.py            選裝的第二個人物偵測器
  protocol.py          所有訊息的定義（有版本號），JSON schema 和 TypeScript 型別都從這裡產生
web/                   React + TypeScript + Vite
  src/api/             WebSocket 連線、REST、自動產生的協定型別
  src/features/        cameras、drive、gauges、map、status、talk、tof、shelf、patrol、auth
schema/                自動產生的協定 JSON schema
```

瀏覽器和伺服器之間用一條 WebSocket 傳 JSON（狀態每秒 10 次，指令反方向），另外有幾個 REST API 和 MJPEG 鏡頭串流。訊息只在 `protocol.py` 定義一次；`python -m amr_cockpit.protocol > schema/protocol.schema.json` 和 `npm run gen:protocol` 會重新產生 schema 和 TypeScript 型別，兩邊對不上時測試會失敗。

### 接新的機器人

在 `amr_cockpit/adapters/base.py` 繼承 `RobotAdapter`：

- 描述這台機器人：`body`（車身外框）、`lidar`、`cameras`（每顆鏡頭裝在哪、往哪個角度看，畫路線和點地面找位置都要用；機器人有發布 static TF 的話，照 Kachaka 轉接層那樣直接讀）、`max_linear`、`max_angular`，以及 `features`（畫面要提供哪些功能：`map`、`navigation`、`docking`、`speech`、`lights_front` 等）；
- 用自己的執行緒把資料放進去：`status`、`scan`、`odom`、`pose`、各鏡頭的 JPEG；
- 實作 `set_velocity` 和 `release`，再加上 `features` 裡承諾的指令。

最後在 `adapters/__init__.py` 登記。機器人沒有列在 `features` 的功能，畫面上都不會出現。下一個要做的是 ROS 2 / Nav2 adapter。

## 開發

```bash
.venv/bin/python -m pytest              # 伺服器測試（有幾個會讓模擬機器人實際開；有裝偵測器才會跑它的測試）
(cd web && npm test && npm run typecheck)
(cd web && npm run dev)                 # http://localhost:5173，資料轉給 8960 上的伺服器
```

## 授權

[Apache License 2.0](LICENSE)。Kachaka 是 Preferred Robotics, Inc. 的商標，AMR Cockpit 是獨立的專案。
