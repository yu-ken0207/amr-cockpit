# 連接機器人和設定

[English](setup.md) | **繁體中文** | [日本語](setup.ja.md)

[回到 README](../README.zh-TW.md)

## 開 Kachaka

1. 在 Kachaka App 的設定裡打開 API。
2. 在和機器人同一個網路的電腦上，安裝 Kachaka 用的套件並啟動：

   ```bash
   pipx install "amr-cockpit[kachaka]"
   amr-cockpit
   ```

3. 打開 <http://localhost:8960>，按「連接機器人」（之後從「設定 > 機器人」進去）。按「搜尋網路」會列出找到的 Kachaka，選你的那台、看一下鏡頭畫面，再按「儲存並重新啟動」。

選好的機器人存在 `~/.config/amr-cockpit/cockpit.toml`，駕駛台每次啟動都會讀它。其他設定也寫在這個檔案裡：可以從 [`cockpit.example.toml`](../cockpit.example.toml) 複製，或用 `--config` 指定別的檔案。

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

在「設定 > 機器人」選「ROS 2（Nav2）」，按「讀取 topic」：光達、里程計、地圖、Nav2 和鏡頭的 topic 會依機器人發布的內容自動填好，有 `/clock` 時也會打開「使用模擬器時間」。選好車身（Nova Carter、TurtleBot 4，或自己填尺寸），按「儲存並重新啟動」。同樣的設定也可以寫在設定檔的 `[robot.ros2]`（參考 [`cockpit.example.toml`](../cockpit.example.toml)）。鏡頭裝在哪裡從 tf 讀，tf 沒有那個座標時用 `mount` 寫明。存好的地點也寫在設定檔，id 是 `home` 的那個就是「回家」和巡檢結束時的終點。模擬器的光達常常一次只送一圈的一部分，adapter 會把 0.4 秒內收到的拼起來。用模擬器時要設 `use_sim_time = true`。

## 設定

參考 [`cockpit.example.toml`](../cockpit.example.toml)。最重要的是誰可以連進來：

```toml
[auth]
allow_networks = ["127.0.0.0/8", "::1/128"]   # 從這些網段連進來不用登入
token = ""                                     # 其他人用這個權杖登入；空白就不能用權杖登入
```

免登入的網段，只在用 IP 位址或別的網站不可能有的名稱開啟時才免登入：單一個字（`robot-pc`）、`localhost`，或結尾是 `.local`、`.internal`、`.home.arpa`、`.ts.net`。不然外面的網站可以把自己的網址指到這台電腦，透過你網路裡的瀏覽器操作駕駛台。用其他網址開啟的話要寫進設定，否則從那裡進來都要登入：

```toml
[server]
names = ["cockpit.example.com"]
```

別的網站的頁面也不能更改這裡的任何東西，這類要求一律拒絕（403，`other_site`）。用程式呼叫 API 不受影響。前面有代理伺服器時，要讓它保留 `Host`，或送出 `X-Forwarded-Host`。

想讓每個人用自己的帳號，並分成只能看、可操作和管理員，見[帳號與角色](accounts.md)。不用 VPN 從外面連（Cloudflare 通道，以及影像用的 STUN/TURN），見[從外面連](remote.md)。想用一句話（打字或用說的）交代機器人做事，由助理照步驟做、遇到狀況才問自己網路裡的語言模型，見[助理](assistant.md)（英文）。一個駕駛台管多台機器人、把任務派給最近的空閒機器人，見[多台機器人](fleet.md)。想讓 Kachaka 連不到駕駛台時離線自主（接著巡檢或哨兵，不然回充電座），見[離線自主](onboard.md)（英文）。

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

## 模擬機器人的其他設定

模擬機器人會在一間小辦公室裡跑，有牆、桌子、充電座、光達和兩個即時算出來的鏡頭畫面。想看網頁怎麼補影像延遲，可以在設定檔的 `[robot.mock]` 加上 `camera_delay = 0.25`，模擬鏡頭就會像真的機器人一樣晚一點才到。在同一段加上 `walker = true`，辦公室裡會有一個人走來走去，可以試跟隨模式。加上 `caller = [3.2, 1.4]`，那裡會有一個人蹲著拍手，可以試可愛模式。

模擬鏡頭看到的是 3D 辦公室：家具、木地板、事先算好的光線，人有身體。有 GPU 時用 GPU 畫，沒有時用 Mesa 在 CPU 上畫（一張約 40 毫秒）。ARM 電腦要先 `pip install moderngl`（在 ARM 上要用 g++ 編譯）。OpenGL 打不開時，紀錄會寫原因，鏡頭改畫原本的平面辦公室；設 `AMR_COCKPIT_FLAT_OFFICE=1` 也會畫平面的。辦公室怎麼做、怎麼改，見 [tools/office/](../tools/office/README.md)。
