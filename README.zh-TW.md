# AMR Cockpit

**用瀏覽器開機器人，就像開車一樣。**

[![Tests](https://github.com/yu-ken0207/amr-cockpit/actions/workflows/tests.yml/badge.svg)](https://github.com/yu-ken0207/amr-cockpit/actions/workflows/tests.yml) [![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-blue)](LICENSE) ![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue) ![ROS 2 + Nav2](https://img.shields.io/badge/ROS%202-Nav2-22314E) ![Kachaka](https://img.shields.io/badge/robot-Kachaka-ff7a00)

[English](README.md) | **繁體中文** | [日本語](README.ja.md)

![在地圖上畫禁行區、開到邊緣停下、路線繞過去，再巡檢一圈並查看紀錄](docs/images/demo.zh-TW.gif)

前鏡頭是擋風玻璃，後鏡頭是後照鏡，要走的路直接畫在地上。在地圖上畫出不能去的地方，隨時按 W/A/S/D 接手；沒人在的時候，就讓它照排程自己巡檢。

**支援** [Kachaka](https://kachaka.life/)、用 Nav2 導航的 ROS 2 機器人（在 Jazzy 上用 Isaac Sim 的 Nova Carter 測過）、內建的模擬機器人、你自己的機器人（寫一個 [adapter 類別](#接新的機器人)就能接）。

## 一分鐘試用

不需要機器人：模擬機器人會在一間小辦公室裡跑。

```bash
pipx install amr-cockpit
amr-cockpit
```

也可以用 Docker：`docker run --rm -p 127.0.0.1:8960:8960 ghcr.io/yu-ken0207/amr-cockpit`

打開 <http://localhost:8960>，按「離開充電座」，再用 W/A/S/D 開。要改程式的話，請從原始碼執行，見[開發](#開發)。

## 重點功能

<table>
<tr>
<td width="50%"><img src="docs/images/zh-TW/ar-route.jpg" alt="鏡頭畫面上畫出的規劃路線"><br><b>鏡頭上的導航。</b>選地點或點一下地板，路線就畫在前方的路面上，像汽車的 AR 導航。</td>
<td width="50%"><img src="docs/images/zh-TW/keep-out.jpg" alt="鏡頭畫面上的紅色禁行區牆"><br><b>看得到的禁行區。</b>在地圖上畫好，鏡頭裡就會出現紅色的牆。規劃的路線會繞過去，手動開到邊緣會自己停。</td>
</tr>
<tr>
<td width="50%"><img src="docs/images/zh-TW/reverse.jpg" alt="倒車時主畫面換成後鏡頭"><br><b>預設就安全。</b>伺服器會預測下一秒車身會掃過哪裡，離任何東西 5 公分以內之前就減速或停下。倒車時換成後鏡頭。在看的人都能按 STOP。</td>
<td width="50%"><img src="docs/images/zh-TW/patrol.jpg" alt="巡檢路線編輯畫面"><br><b>排程巡檢。</b>在地圖上放停靠點，寫好每一站要看什麼，試跑一次之後就能照排程跑，跑完自己回充電座。</td>
</tr>
<tr>
<td width="50%"><img src="docs/images/zh-TW/records.jpg" alt="巡檢紀錄：路線和每站照片"><br><b>每次巡檢都有紀錄。</b>走過的路線、每一站的照片（人會打馬賽克）、路上遇到的狀況，還能沿著地圖重播。</td>
<td width="50%"><img src="docs/images/zh-TW/phone.jpg" alt="手機上的駕駛台和觸控搖桿"><br><b>手機也能開。</b>小螢幕有自己的版面和搖桿：推越遠越快，放開就停。</td>
</tr>
</table>

還有：下班後自己巡邏的**哨兵**，看到有人、冒煙或有人倒在地上就發通知；站在門口看守的**警戒**；**跟隨模式**和**帶路**；用貨架送東西；**通知**可以發到 Discord、Slack、Telegram、LINE 或自己的 webhook；一晚、一次巡檢或一個月的**報告**（PDF 和 CSV）；要有人接手、結案的**事件**，沒人接手會再通知；**帳號**分成只能看、可操作和管理員，並有誰做了什麼的**操作紀錄**；拍 3D 重建用的照片；跟前幾趟比出哪裡變了；運作狀態紀錄；介面有英文、日本語、繁體中文。**[所有功能](docs/features.zh-TW.md)**

### 它不是什麼

它不是 RViz、Foxglove 那種開發工具，沒有 topic 瀏覽或參數編輯。AMR Cockpit 是給每天使用機器人的人用的操作台。

## 模擬機器人的其他設定

模擬機器人會在一間小辦公室裡跑，有牆、桌子、充電座、光達和兩個即時算出來的鏡頭畫面。想看網頁怎麼補影像延遲，可以在設定檔的 `[robot.mock]` 加上 `camera_delay = 0.25`，模擬鏡頭就會像真的機器人一樣晚一點才到。在同一段加上 `walker = true`，辦公室裡會有一個人走來走去，可以試跟隨模式。加上 `caller = [3.2, 1.4]`，那裡會有一個人蹲著拍手，可以試可愛模式。

模擬鏡頭看到的是 3D 辦公室：家具、木地板、事先算好的光線，人有身體。有 GPU 時用 GPU 畫，沒有時用 Mesa 在 CPU 上畫（一張約 40 毫秒）。ARM 電腦要先 `pip install moderngl`（在 ARM 上要用 g++ 編譯）。OpenGL 打不開時，紀錄會寫原因，鏡頭改畫原本的平面辦公室；設 `AMR_COCKPIT_FLAT_OFFICE=1` 也會畫平面的。辦公室怎麼做、怎麼改，見 [tools/office/](tools/office/README.md)。

## 開 Kachaka

1. 在 Kachaka App 的設定裡打開 API。
2. 在和機器人同一個網路的電腦上，安裝 Kachaka 用的套件並啟動：

   ```bash
   pipx install "amr-cockpit[kachaka]"
   amr-cockpit
   ```

3. 打開 <http://localhost:8960>，按「連接你的機器人」（之後從「設定 > 機器人」進去）。按「搜尋網路」會列出找到的 Kachaka，選你的那台、看一下鏡頭畫面，再按「儲存並重新啟動」。

選好的機器人存在 `~/.config/amr-cockpit/cockpit.toml`，駕駛台每次啟動都會讀它。其他設定也寫在這個檔案裡：可以從 [`cockpit.example.toml`](cockpit.example.toml) 複製，或用 `--config` 指定別的檔案。

Kachaka 的 API 沒有密碼，同一個網路上誰都能開這台機器人。不用的時候請在 App 把 API 關掉。

駕駛台在讀光達時，光達會一直轉，停在充電座上也一樣。在 `[robot.kachaka]` 加上 `rest_on_dock = true`，機器人停在充電座上沒事做，或在別處停了 1 分鐘沒人操作時，駕駛台就不讀光達、前鏡頭和物體辨識。只打開網頁不會叫醒它們：畫面顯示最後一張照片和拍攝時間，按「看即時畫面」會播 1 分鐘；後鏡頭不會帶動光達，會一直播。離開充電座、開車、巡檢或執行任務時會自動恢復；在那之前，地圖上看不到光達偵測的障礙物。預設關閉。

路由器如果分給機器人新的位址（例如停電後），駕駛台會自己找回來：機器人沒回應超過 30 秒，就在同一個 /24 網段找開著 API 埠的機器，只接受序號跟記住的一樣的那台（記在資料資料夾的 `kachaka.json`），不會誤連到網路上的其他 Kachaka。找到後會發通知告訴你新位址。在路由器幫機器人保留固定位址，就不會發生這種情況。

### 開機自動啟動

排程巡檢和低電量自動回家，都只在伺服器開著時才有效。要讓它跟著電腦開機啟動（Linux 和 systemd），在平常啟動的指令後面加上 `--install-service`：

```bash
amr-cockpit --config cockpit.toml --install-service
```

它會裝好一個用同樣選項執行的 systemd 使用者服務、馬上啟動，並設定成沒人登入也會跑；最後這步如果要管理員權限，會印出要執行的那一行。`--remove-service` 會移除，「設定 > 機器人」可以看到有沒有開。看輸出：`journalctl --user -u amr-cockpit -f`。用 Docker 的話，執行容器時改加 `--restart unless-stopped`。

要重啟或換新網頁、又不想打斷機器人正在做的事，就等它停在充電座、沒有任務在跑再動手：`until python tools/idle_check.py; do sleep 60; done && systemctl --user restart amr-cockpit`。要把這樣運作的 clone 換到較新的 commit，用 `python tools/update_live.py --to origin/main --wait 3600`：它會等到機器人閒置、打包網頁、重啟，起不來就自動退回。手邊沒有網頁時，也能在那台電腦上叫機器人回充電座或暫停哨兵：`python tools/send.py home --take`、`python tools/send.py sentry_stop`。

## 開 ROS 2 機器人（Nav2）

ROS 2 adapter 就是一個普通的 ROS 2 節點：讀光達、里程計、tf、地圖和鏡頭，用 `cmd_vel` 和 Nav2 的 `navigate_to_pose` 開車。它用你電腦上 ROS 2 裡的 rclpy（在 Jazzy 上用 NVIDIA Isaac Sim 的 Nova Carter 測過）。

```bash
source /opt/ros/jazzy/setup.bash              # ROS_DOMAIN_ID、RMW 也要跟機器人一樣
python3 -m venv ~/amr-cockpit                 # 用 ROS 2 用的那個 Python，rclpy 才載入得了
~/amr-cockpit/bin/pip install "amr-cockpit[ros2]"
~/amr-cockpit/bin/amr-cockpit
```

在「設定 > 機器人」選「ROS 2（Nav2）」，按「讀取 topic」：光達、里程計、地圖、Nav2 和鏡頭的 topic 會依機器人發布的內容自動填好，有 `/clock` 時也會打開「使用模擬器時間」。選好車身（Nova Carter、TurtleBot 4，或自己填尺寸），按「儲存並重新啟動」。同樣的設定也可以寫在設定檔的 `[robot.ros2]`（參考 [`cockpit.example.toml`](cockpit.example.toml)）。鏡頭裝在哪裡從 tf 讀，tf 沒有那個座標時用 `mount` 寫明。存好的地點也寫在設定檔，id 是 `home` 的那個就是「回家」和巡檢結束時的終點。模擬器的光達常常一次只送一圈的一部分，adapter 會把 0.4 秒內收到的拼起來。用模擬器時要設 `use_sim_time = true`。

## 按鍵

| 按鍵 | 動作 |
|---|---|
| W / ↑ | 前進 |
| A、D / ←、→ | 原地轉；和前進一起按是轉彎 |
| S / ↓ | 倒車（主畫面換成後鏡頭）；倒車時 A、D 跟開車一樣，往左打車尾就往左 |
| Shift（按著） | 慢速 |
| 空白鍵 | 停止，也會取消機器人正在做的事；沒有控制權時是緊急停止 |
| 點畫面上的地面 | 選取那個位置 |
| Enter / Esc | 前往選取的位置 / 取消選取 |
| P / T / M / L | 拍照 / 深度相機 / 大地圖 / 車燈 |

同一時間只有一個人能開。打開網頁只是在看；沒人在控制時，按方向鍵或任何指令就會拿到控制權。導航途中按任何方向鍵，就換成手動開。

用手機或平板時，按鍵換成搖桿：往要去的方向推，推越遠越快，放開就停；往後拉是倒車，轉向跟按鍵一樣。手機上其他按鈕、車速上限和轉向速度都收在「選單」裡。

也可以用手把（Xbox 配置）開：按住 LB，左搖桿前後、右搖桿轉向；RB 慢速，B 停止。放開 LB 就停。

手動開車都會自動錄下來，包含鏡頭畫面（人會打馬賽克），可以在「駕駛紀錄」重播，見[駕駛紀錄](docs/drive-records.md)。

## 設定

參考 [`cockpit.example.toml`](cockpit.example.toml)。最重要的是誰可以連進來：

```toml
[auth]
allow_networks = ["127.0.0.0/8", "::1/128"]   # 從這些網段連進來不用登入
token = ""                                     # 其他人用這個權杖登入；空白就不能用權杖登入
```

想讓每個人用自己的帳號，並分成只能看、可操作和管理員，見[帳號與角色](docs/accounts.md)。不用 VPN 從外面連（Cloudflare 通道，以及影像用的 STUN/TURN），見[從外面連](docs/remote.md)。想用一句話（打字或用說的）交代機器人做事，由助理照步驟做、遇到狀況才問自己網路裡的語言模型，見[助理](docs/assistant.md)（英文）。一個駕駛台管多台機器人、把任務派給最近的空閒機器人，見[多台機器人](docs/fleet.md)。想讓 Kachaka 連不到駕駛台時離線自主（接著巡檢或哨兵，不然回充電座），見[離線自主](docs/onboard.md)（英文）。

權杖也可以用環境變數 `AMR_COCKPIT_TOKEN` 設定。禁行區、照片和巡檢紀錄存在 `data_dir` 底下（沒設的話存在 `~/.local/share/amr-cockpit`，或環境變數 `AMR_COCKPIT_DATA` 指定的地方）。

如果要讓 AI 看巡檢結果，還要多設一項：哪些電腦可以拿到打碼前的巡檢照片、寫入判斷結果。

```toml
[agent]
allow_networks = ["127.0.0.0/8", "::1/128"]   # 預設只有本機；把跑 AI 的那台電腦加進來
```

要用 HTTPS，就在同一台電腦上的駕駛台前面放一個轉送程式，例如 `tailscale serve --bg 8960`（用 `serve`，不要用 `funnel`，`funnel` 會把駕駛台公開到網際網路上）。經過本機轉送進來的連線，會照轉送程式附上的真正來源（`X-Forwarded-For`）判斷，所以從那裡進來的人不會被當成本機：上面的網段設定和 AI 專用的功能一樣照規則走。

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
  teleop.py, safety.py 手動駕駛迴圈和防撞；拍攝計畫的原地轉圈和沿路線開
  planner.py           在地圖上規劃路線，繞開牆和禁行區
  route_runner.py      照規劃好的路線一段一段開
  shelf_mover.py       搬家具：開到家具前、交給機器人載起來、繞開禁行區載過去
  zones.py             禁行區：儲存、把邊界當障礙、車身離禁行區多遠
  patrol.py            巡檢路線、執行和紀錄
  scheduler.py         時間到就開始巡檢或拍攝計畫，並刪掉過期的紀錄
  onway.py             巡檢在站和站之間記下的東西
  recording.py         沿路錄下前後鏡頭，以及每張照片拍攝的位置
  coverage.py          照片拍到了多少光達看到的地方；死角和補拍點
  capture.py           拍攝模式：開過去、原地轉圈、每張畫面都存（照樣遮人）
  capture_plans.py     拍攝計畫：存版本、轉圈點照路線順序排好並檢查有沒有空間轉
  area.py              拍攝計畫在框選範圍內的預設路線：車道、轉圈點、死巷
  turns.py             車身在某個位置能朝哪些方向、最寬能轉多大的扇形
  compare.py           跟同時段前幾趟比，哪裡多了、哪裡少了
  maps.py              存下的地圖，以及把新地圖對齊到舊地圖
  look.py              選用的外觀比對模型（用 numpy 跑的 DINOv2 小型版）
  corridor.py          和試跑那趟比，找出走道上多出來的東西
  privacy.py           幫存下來的照片裡的人打馬賽克
  people.py            選裝的第二個人物偵測器
  protocol.py          所有訊息的定義（有版本號），JSON schema 和 TypeScript 型別都從這裡產生
web/                   React + TypeScript + Vite
  src/api/             WebSocket 連線、REST、自動產生的協定型別
  src/features/        cameras、drive、gauges、map、status、talk、tof、shelf、patrol、auth
schema/                自動產生的協定 JSON schema
```

瀏覽器和伺服器之間用一條 WebSocket 傳 JSON（狀態每秒 10 次，指令反方向），另外有幾個 REST API 和 MJPEG 鏡頭串流（裝了 webrtc 選配也能用 WebRTC 影像）；MJPEG 每張畫面都附上長度和拍下的時間（`X-Taken`，跟狀態訊息的 `at` 用同一個時鐘），網頁就能一張一張讀，也知道每張有多舊。訊息只在 `protocol.py` 定義一次；`python -m amr_cockpit.protocol > schema/protocol.schema.json` 和 `npm run gen:protocol` 會重新產生 schema 和 TypeScript 型別，兩邊對不上時測試會失敗。

### 接新的機器人

在 `amr_cockpit/adapters/base.py` 繼承 `RobotAdapter`：

- 描述這台機器人：`body`（車身外框）、`lidar`、`cameras`（每顆鏡頭裝在哪、往哪個角度看，畫路線和點地面找位置都要用；機器人有發布 static TF 的話，照 Kachaka 轉接層那樣直接讀）、`max_linear`、`max_angular`，以及 `features`（畫面要提供哪些功能：`map`、`navigation`、`docking`、`speech`、`lights_front` 等）；
- 用自己的執行緒把資料放進去：`status`、`scan`、`odom`、`pose`、各鏡頭的 JPEG；
- 實作 `set_velocity` 和 `release`，再加上 `features` 裡承諾的指令。

最後在 `adapters/__init__.py` 登記。機器人沒有列在 `features` 的功能，畫面上都不會出現。`adapters/ros2.py` 是任何用 Nav2 的 ROS 2 機器人都能用的例子。

## 開發

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
(cd web && npm ci && npm run build)        # 需要 Node.js 20 以上
.venv/bin/python -m amr_cockpit --adapter mock
.venv/bin/python -m pytest              # 伺服器測試（有幾個會讓模擬機器人實際開；有裝偵測器才會跑它的測試）
(cd web && npm test && npm run typecheck)
(cd web && npm run dev)                 # http://localhost:5173，資料轉給 8960 上的伺服器
```

想參與開發請看 [CONTRIBUTING.md](CONTRIBUTING.md)（英文）。資安問題請照 [SECURITY.md](SECURITY.md) 私下回報。各版本的改動在 [CHANGELOG.md](CHANGELOG.md)。

## 授權

[Apache License 2.0](LICENSE)。Kachaka 是 Preferred Robotics, Inc. 的商標，AMR Cockpit 是獨立的專案。
