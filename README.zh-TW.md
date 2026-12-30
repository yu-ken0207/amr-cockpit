# AMR Cockpit

**用瀏覽器開機器人，就像開車一樣。下班後，它幫你看著。**

[![Tests](https://github.com/yu-ken0207/amr-cockpit/actions/workflows/tests.yml/badge.svg)](https://github.com/yu-ken0207/amr-cockpit/actions/workflows/tests.yml) [![PyPI](https://img.shields.io/pypi/v/amr-cockpit)](https://pypi.org/project/amr-cockpit/) [![Docker](https://img.shields.io/badge/docker-ghcr.io-2496ED)](https://github.com/yu-ken0207/amr-cockpit/pkgs/container/amr-cockpit) [![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-blue)](LICENSE)

[English](README.md) | **繁體中文** | [日本語](README.ja.md)

![機器人沿著畫在鏡頭上的路線開；晚上自己巡辦公室，發現有人倒地就通知手機；比對巡檢照片；照一句話做事](docs/images/demo.zh-TW.gif)

AMR Cockpit 是每天使用機器人的人打開的那一頁：開車、叫它去某個地方、讓它巡檢和看守，再看它發現了什麼。它跑在你自己的電腦上，照片由你自己網路裡的模型判讀。

**支援** [Kachaka](https://kachaka.life/)、用 Nav2 導航的 ROS 2 機器人（在 Jazzy 上用 Isaac Sim 的 Nova Carter 測過），以及[你自己的機器人](docs/development.zh-TW.md#接新的機器人)（寫一個 adapter 類別就能接）。

## 一分鐘試用

不需要機器人：模擬機器人會在一間小辦公室裡跑。

```bash
pipx install amr-cockpit
amr-cockpit
```

也可以用 Docker：`docker run --rm -p 127.0.0.1:8960:8960 ghcr.io/yu-ken0207/amr-cockpit`

打開 <http://localhost:8960>，按「離開充電座」，再按「手動駕駛」，用 W/A/S/D 開。

## 它能做什麼

<table>
<tr>
<td width="50%"><img src="docs/images/zh-TW/sentry.jpg" alt="哨兵發現有人倒在地上，留在現場"><br><b>下班後自己看守。</b> 它會自己到處走，留意有沒有人、冒煙或有人倒在地上，發現後留在現場。</td>
<td width="50%"><img src="docs/images/zh-TW/phone.jpg" alt="手機上打開的通知，有照片和接手的按鈕"><br><b>一句話通知你。</b> 附照片和連結，可以發到 Discord、Slack、Telegram、LINE 或自己的 webhook。沒人接手會再通知，直到有人處理。</td>
</tr>
<tr>
<td width="50%"><img src="docs/images/zh-TW/changes.jpg" alt="同一個地方的兩張照片，第二張框出新出現的箱子"><br><b>看得出哪裡變了。</b> 照排程巡檢，每一站都拍照，跟上次的照片放在一起比。照片裡的人會打馬賽克。</td>
<td width="50%"><img src="docs/images/zh-TW/assistant.jpg" alt="跟助理說一句話，它列出要做的步驟"><br><b>說一句話就去做。</b> 打字或用說的都可以。它先列出步驟，你按「開始」才會動。</td>
</tr>
<tr>
<td width="50%"><img src="docs/images/zh-TW/drive.jpg" alt="駕駛畫面，地上畫著路線，禁行區是紅色的牆"><br><b>像開車一樣開。</b> 路線畫在前方的路面上，禁行區是看得到的牆，快碰到東西前會自己減速。</td>
<td width="50%"><img src="docs/images/zh-TW/home.jpg" alt="首頁：地圖、鏡頭、接下來要做的事和助理"><br><b>一頁看完。</b> 地圖、鏡頭、接下來要做的事都在這裡，在看的人都能按緊急停止。手機也能用。</td>
</tr>
</table>

它還會跟著你走、幫訪客帶路、用貨架送東西、在門口看守，也能同時管多台機器人、產生 PDF 報告，並有帳號和操作紀錄。**[所有功能](docs/features.zh-TW.md)**

它不是開發工具，沒有 topic 瀏覽或參數編輯。

## 連接你的機器人

| 機器人 | 安裝 | 接著 |
|---|---|---|
| Kachaka | `pipx install "amr-cockpit[kachaka]"` | 按「連接機器人」，它會在網路上找到機器人。[步驟](docs/setup.zh-TW.md#開-kachaka) |
| ROS 2（Nav2） | 用 ROS 2 的 Python 執行 `pip install "amr-cockpit[ros2]"` | 按「讀取 topic」，光達、地圖和鏡頭會自動填好。[步驟](docs/setup.zh-TW.md#開-ros-2-機器人nav2) |
| 你自己的 | 寫一個 Python 類別 | [接新的機器人](docs/development.zh-TW.md#接新的機器人) |

開車、地圖、禁行區、排程巡檢和偵測人都不需要模型。判讀照片（冒煙、有人倒地、哪裡變了）和助理需要一個模型，放在 Ollama 這類相容 OpenAI API 的伺服器上：`gemma4:12b` 用 12 GB 的顯卡就能跑，不必把資料送到雲端。在「設定 > 模型」填。

## 它看得多準

用 `gemma4:12b` 量的。這些是我們自己做的小規模測試，不是保證。

| 測試 | 結果 |
|---|---|
| 在 80 張真的巡檢照片裡畫上箱子，有找到 | 80 張中 67 張 |
| 同樣 80 張、沒有新東西，卻回報有 | 80 張中 2 張 |
| 公開火災影片的畫面，看出有火 | 38 張中 37 張 |
| 公開煙霧影片的畫面，看出有煙 | 50 張中 40 張 |
| 在辦公室照片裡畫上小火或淡煙，有看出來 | 60 張中 28 張 |
| 模擬辦公室的地上躺著一個人，哨兵開始後兩分鐘內找到 | 11 趟中 4 趟 |
| 沒有火也沒有煙，卻回報有 | 177 張中 0 張 |
| 辦公室裡的閒聊，卻當成命令去做 | 210 次中 1 次 |

小火和淡煙大約有一半會漏看，模擬裡倒地的人漏得更多。它不能取代火災警報器。每一項怎麼量的：[docs/results.md](docs/results.md)（英文）。

## 安全：做得到和做不到的

- **誰都能按的緊急停止**：紅色的「緊急停止」按鈕不只控制的人能按，在旁邊看的人也能按（也可以按空白鍵）。按下後會停掉手動駕駛、路線和機器人自己的指令，而且會一直鎖住：要有人按兩次「解除」，機器人才會再動，低電量自動回家也會等。
- 防撞只靠 2D 光達，比光達低或高的東西（電線、桌子邊緣）看不到。
- 光達看不到車子後面的機型（例如 Kachaka），倒車最快 0.1 m/s，後方只會避開地圖上的牆和光達最近 10 秒看過的東西。後面新出現的東西只看得到後鏡頭。
- 停在充電座上、機器人正在執行自己的指令、回報錯誤，或載著家具時，都不能手動開（防撞只算車身本身）。
- 禁行區是由這套系統負責擋，不是機器人自己。想讓機器人自己規劃路線時也繞開，請在機器人的軟體裡設一樣的禁行區。載起和放下家具是機器人自己的動作，駕駛台會在它碰到禁行區之前停下。
- 巡檢和手動導航用同一套路線規劃，禁行區一樣擋得住。按緊急停止，巡檢就在原地結束；按方向鍵可以接手開，巡檢會先暫停。
- 這是遠端駕駛工具，不是通過安全認證的系統。機器人周圍仍然要有人負責。

## 文件

- **安裝設定**：[機器人和設定](docs/setup.zh-TW.md)、[帳號](docs/accounts.md)、[從外面連](docs/remote.md)、[多台機器人](docs/fleet.md)
- **使用**：[開車](docs/driving.zh-TW.md)、[巡檢](docs/patrol.md)、[哨兵](docs/sentry.md)、[警戒](docs/guard.md)、[助理](docs/assistant.md)、[通知](docs/notifications.md)、[事件](docs/incidents.md)、[報告](docs/reports.md)
- **開發**：[架構和開發](docs/development.zh-TW.md)、[MCP 工具](docs/mcp.md)、[給 AI 用的 API](docs/patrol.md#agent-api)
- **專案**：[接下來要做的](ROADMAP.md)、[版本紀錄](CHANGELOG.md)、[參與開發](CONTRIBUTING.md)、[資安回報](SECURITY.md)

只有安裝設定、開車、架構和開發有中文版，其他文件是英文。遇到問題，或你的機器人不在支援清單裡？歡迎[開 issue](https://github.com/yu-ken0207/amr-cockpit/issues/new/choose)，用中文寫也可以。

## 授權

[Apache License 2.0](LICENSE)。Kachaka 是 Preferred Robotics, Inc. 的商標，AMR Cockpit 是獨立的專案。
