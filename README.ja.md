# AMR Cockpit

**ロボットを、車のようにブラウザで運転。**

[![Tests](https://github.com/yu-ken0207/amr-cockpit/actions/workflows/tests.yml/badge.svg)](https://github.com/yu-ken0207/amr-cockpit/actions/workflows/tests.yml) [![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-blue)](LICENSE) ![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue) ![ROS 2 + Nav2](https://img.shields.io/badge/ROS%202-Nav2-22314E) ![Kachaka](https://img.shields.io/badge/robot-Kachaka-ff7a00)

[English](README.md) | [繁體中文](README.zh-TW.md) | **日本語**

![地図に進入禁止エリアを描き、境界で止まり、ルートが避けて通る。続いて巡回して記録を見る](docs/images/demo.ja.gif)

前方カメラがフロントガラス、後方カメラがバックミラー。進む道は床の上に描かれます。入ってほしくない場所を地図に描き、W/A/S/D でいつでも運転を代われます。誰もいないときは、スケジュールどおりに巡回させておけます。

**対応** [Kachaka](https://kachaka.life/)・Nav2 で走る ROS 2 ロボット(Jazzy と Isaac Sim の Nova Carter で確認)・内蔵のシミュレーション用ロボット・お手持ちのロボット([アダプタークラス](#新しいロボットをつなぐ)をひとつ書くだけ)。

## 1 分で試す

ロボットは要りません。シミュレーション用ロボットが小さなオフィスを走ります。

```bash
pipx install amr-cockpit
amr-cockpit
```

Docker でも動きます: `docker run --rm -p 127.0.0.1:8960:8960 ghcr.io/yu-ken0207/amr-cockpit`

http://localhost:8960 を開き、「充電ドックから出る」を押して W/A/S/D で運転します。コードを変更する場合はソースから動かします([開発](#開発)を参照)。

## 主な機能

<table>
<tr>
<td width="50%"><img src="docs/images/ja/ar-route.jpg" alt="カメラ映像に描かれた計画ルート"><br><b>カメラの上のナビ。</b>場所を選ぶか床をクリックすると、ルートが前方の路面に描かれます。車の AR ナビのように。</td>
<td width="50%"><img src="docs/images/ja/keep-out.jpg" alt="カメラ映像に映る赤い進入禁止の壁"><br><b>見える進入禁止エリア。</b>地図に描くと、カメラには赤い壁として映ります。ルートは避けて通り、手動運転では境界で止まります。</td>
</tr>
<tr>
<td width="50%"><img src="docs/images/ja/reverse.jpg" alt="バック時に後方カメラがメイン画面になる"><br><b>はじめから安全。</b>サーバーが 1 秒先を予測し、車体が何かに 5 cm まで近づく前に減速・停止します。バックすると後方カメラに切り替わります。見ている人は誰でも STOP を押せます。</td>
<td width="50%"><img src="docs/images/ja/patrol.jpg" alt="巡回ルートの編集画面"><br><b>定期巡回。</b>地図に停止点を置き、それぞれで確認することを書いて一度試し走行すれば、あとはスケジュールどおり。最後は自分でドックに戻ります。</td>
</tr>
<tr>
<td width="50%"><img src="docs/images/ja/records.jpg" alt="巡回の記録:経路と停止点ごとの写真"><br><b>巡回はすべて記録。</b>走った経路、停止点ごとの写真(人にはモザイク)、途中で出会ったもの、地図に沿った再生。</td>
<td width="50%"><img src="docs/images/ja/phone.jpg" alt="スマートフォンの運転画面とタッチスティック"><br><b>スマートフォンでも。</b>小さい画面用のレイアウトとタッチスティック。遠くまで倒すほど速く、離せば止まります。</td>
</tr>
</table>

ほかにも:業務時間外に自分で歩き回り、人・煙・床に倒れている人を見つけたら知らせる**見回り**、ドアのそばで見張る**警戒**、**追従モード**と**道案内**、棚での配達、Discord・Slack・Telegram・LINE・自前の webhook への**通知**、一晩・巡回 1 回・1 か月の**レポート**(PDF と CSV)、誰かが対応して完了にする**インシデント**(未対応なら再通知)、閲覧のみ・操作可・管理者に分けられる**アカウント**と誰が何をしたかの**操作ログ**、3D 再構成用の撮影、前回までとの変化、稼働状況の履歴、英語・日本語・繁體中文の画面。**[すべての機能](docs/features.ja.md)**

### 開発ツールではありません

RViz や Foxglove のようなトピックの閲覧やパラメーター編集はありません。AMR Cockpit は、ロボットを毎日使う人のための操作画面です。

## シミュレーション用ロボットの設定

シミュレーション用ロボットが、壁・机・充電ドック・LiDAR・2 台の描画カメラを備えた小さなオフィスを走ります。映像の遅れをページがどう補うか見たいときは、設定ファイルの `[robot.mock]` に `camera_delay = 0.25` と書くと、実機と同じようにカメラ映像が遅れて届きます。同じ場所に `walker = true` と書くと、オフィスを歩き回る人が現れ、追従モードを試せます。`caller = [3.2, 1.4]` と書くと、そこで人がしゃがんで手を叩き、かわいいモードを試せます。

## Kachaka を運転する

1. Kachaka アプリの設定で API をオンにします。
2. ロボットと同じネットワークのマシンで、Kachaka 用の追加パッケージを入れて起動します。

   ```bash
   pipx install "amr-cockpit[kachaka]"
   amr-cockpit
   ```

3. http://localhost:8960 を開き、「ロボットをつなぐ」を押します（あとからは「設定 › ロボット」）。「ネットワークを検索」で見つかった Kachaka が並ぶので、お使いのロボットを選び、カメラの映像を確かめて「保存して再起動」を押します。

選んだロボットは `~/.config/amr-cockpit/cockpit.toml` に保存され、コックピットは起動のたびにこれを読みます。ほかの設定もこのファイルに書きます。[`cockpit.example.toml`](cockpit.example.toml) をもとにするか、`--config` で別のファイルを指定してください。

Kachaka の API にはパスワードがなく、同じネットワーク上の誰でもロボットを動かせます。使わないときはアプリで API をオフにしてください。

コックピットがライダーを読んでいる間は、充電ドックの上でもライダーが回り続けます。`[robot.kachaka]` に `rest_on_dock = true` と書くと、ロボットが充電ドックで何もしていないとき、またはほかの場所で 1 分間誰も操作していないときは、ライダー、前カメラ、物体認識を読みません。ページを開いただけでは起動せず、最後の画像と撮影時刻が表示されます。「ライブ映像を見る」で 1 分間再生します。後ろカメラはライダーを回さないため、常に再生します。ドックを離れる、運転する、巡回や作業を始めると再び読み始めます。それまで地図にライダーの障害物は表示されません。初期設定ではオフです。

ルーターがロボットに別のアドレスを割り当てた場合（停電のあとなど）、コックピットは自分で見つけ直します。ロボットが 30 秒応答しないと、同じ /24 ネットワークで API ポートが開いている機器を探し、覚えているシリアル番号（データフォルダーの `kachaka.json`）と同じロボットだけにつなぎます。同じネットワークにある別の Kachaka を使うことはありません。見つけたら新しいアドレスを通知します。ルーターでロボットのアドレスを固定すれば、このようなことは起きません。

### 起動時に自動で立ち上げる

定期巡回と低バッテリー時の自動帰還は、サーバーが動いている間しか働きません。マシンの起動と一緒に立ち上げるには(Linux と systemd)、いつもの起動コマンドに `--install-service` を付けます:

```bash
amr-cockpit --config cockpit.toml --install-service
```

同じオプションで動く systemd のユーザーサービスを入れてすぐ起動し、誰もログインしていなくても動くようにします。最後の手順に管理者権限が要るときは、実行するコマンドを表示します。`--remove-service` で外し、「設定 › ロボット」で状態を確認できます。出力は `journalctl --user -u amr-cockpit -f`。Docker ならコンテナを `--restart unless-stopped` で動かします。

## ROS 2 ロボット(Nav2)を運転する

ROS 2 アダプターは普通の ROS 2 ノードです。LiDAR、オドメトリ、tf、地図、カメラを読み、`cmd_vel` と Nav2 の `navigate_to_pose` で走らせます。rclpy はお使いの ROS 2 のものを使います(Jazzy と NVIDIA Isaac Sim の Nova Carter で確認済み)。

```bash
source /opt/ros/jazzy/setup.bash              # ROS_DOMAIN_ID と RMW もロボットと同じにする
python3 -m venv ~/amr-cockpit                 # ROS 2 と同じ Python で作ると rclpy が読み込める
~/amr-cockpit/bin/pip install "amr-cockpit[ros2]"
~/amr-cockpit/bin/amr-cockpit
```

「設定 › ロボット」で「ROS 2（Nav2）」を選び、「トピックを読み込む」を押します。LiDAR、オドメトリ、地図、Nav2、カメラのトピックがロボットの出しているものから埋まり、`/clock` があれば「シミュレーター時刻」もオンになります。車体（Nova Carter、TurtleBot 4、または寸法）を選んで「保存して再起動」を押します。同じ設定は設定ファイルの `[robot.ros2]` にも書けます([`cockpit.example.toml`](cockpit.example.toml) を参照)。カメラの取り付け位置は tf から読み、tf にそのフレームがなければ `mount` で指定します。登録地点も設定ファイルに書き、id が `home` の地点が「ホーム」と巡回の終わりの行き先です。シミュレーターの LiDAR は 1 回転を何回かに分けて送ることが多いので、0.4 秒分をつなぎ合わせます。シミュレーターでは `use_sim_time = true` にしてください。

## キー操作

| キー | 動作 |
|---|---|
| W / ↑ | 前進 |
| A、D / ←、→ | その場で旋回、前進と一緒に押すとカーブ |
| S / ↓ | 後退(後方カメラがメイン画面になります)。後退中の A・D は車と同じで、左に切ると車体の後ろが左へ動きます |
| Shift(押したまま) | 低速 |
| Space | 停止。ロボットが実行中の動作も取り消します。操作していない人が押すと非常停止 |
| 床をクリック | そこにピンを置く |
| Enter / Esc | ピンへ行く / ピンを消す |
| P / T / M / L | 写真 / 深度カメラ / 全体地図 / ライト |

同時に操作できるのは 1 人だけです。ページを開いただけでは見るだけで、誰も操作していなければ方向キーやコマンドで操作権を取ります。自動走行中に方向キーを押すと手動運転に切り替わります。

スマートフォンやタブレットでは、キーの代わりにスティックで運転します。行きたい方向へ押し、遠くまで押すほど速く、離すと止まります。手前に引くと後退し、ハンドルはキーと同じです。スマートフォンでは、ほかのボタンや最高速度・旋回の速さは「メニュー」にあります。

ゲームパッド(Xbox 配置)でも運転できます。LB を押しながら左スティックで前後、右スティックで旋回、RB で低速、B で停止。LB を離すと止まります。

手動走行はカメラ映像も含めて自動で記録され(人はモザイク)、「走行記録」で再生できます。[走行記録](docs/drive-records.md)をご覧ください。VPN なしで外から使うには(Cloudflare のトンネルと、映像用の STUN/TURN)、[外から使う](docs/remote.md)をご覧ください。一文(入力または音声)でロボットに仕事を頼み、アシスタントが手順どおりに進め、何かあったときだけ自分のネットワークの言語モデルに聞くようにするには、[アシスタント](docs/assistant.md)(英語)をご覧ください。一つのコックピットで複数台を動かし、いちばん近い空いているロボットにタスクを出すには、[複数台のロボット](docs/fleet.md)をご覧ください。

## 設定

[`cockpit.example.toml`](cockpit.example.toml) を参照してください。大事なのは接続を許可する範囲です。

```toml
[auth]
allow_networks = ["127.0.0.0/8", "::1/128"]   # ここからの接続はログイン不要
token = ""                                     # それ以外はこのトークンでログイン。空ならトークンは無効
```

一人ずつアカウントを作り、閲覧のみ・操作可・管理者に分けるには、[アカウントと権限](docs/accounts.md)をご覧ください。

トークンは環境変数 `AMR_COCKPIT_TOKEN` でも設定できます。進入禁止エリア、写真、巡回の記録は `data_dir` の下に保存されます(未設定なら `~/.local/share/amr-cockpit`、または環境変数 `AMR_COCKPIT_DATA` の場所)。

巡回の結果を AI に確認させる場合は、設定がもう一つあります。モザイク前の巡回写真を取得し、判定結果を書き込めるマシンのアドレスです。

```toml
[agent]
allow_networks = ["127.0.0.0/8", "::1/128"]   # 既定ではこのマシンだけ。AI を動かすマシンを追加してください
```

HTTPS にするには、同じマシンでコックピットの前にプロキシを置きます。たとえば `tailscale serve --bg 8960` です(`funnel` ではなく `serve` を使ってください。`funnel` はインターネットに公開してしまいます)。このマシンのプロキシを通った接続は、プロキシが付ける本当の接続元(`X-Forwarded-For`)で判断するので、そこから来た人がこのマシン扱いになることはありません。上のネットワーク設定も AI 用の機能も、その接続元に対して効きます。

### 巡回写真の人にはモザイクをかける

巡回写真は保存する前に、写っている人全員に粗いモザイクをかけます。誰かは分かりませんが姿勢は分かるので、床に倒れている人は倒れているように見えます。ロボット自身が検出した人には必ずモザイクをかけます。保存する画像そのものをもう一度確認したい場合は、2 つ目の検出器(YOLOX-nano、Apache-2.0、約 4 MB)を追加で入れられます。

```bash
.venv/bin/pip install -e ".[people]"
.venv/bin/python -m amr_cockpit --config cockpit.toml --get-people-model
```

どの検出器を使っているかは、サーバーの起動時に表示されます。体の大半が隠れている人や、とても暗い画像では、モザイクが漏れることがあります。巡回を始める前に、そこで働く人に知らせてください。

## 安全面:できること、できないこと

- **誰でも押せる非常停止**:赤い「非常停止」ボタンは、運転している人だけでなく見ている人も押せます(Space でも可)。手動運転・経路走行・ロボット自身の動作を止め、ロックされます。誰かが「解除」を 2 回押すまで、低バッテリー時の自動帰還も含めて何も動きません。
- 衝突防止は 2D LiDAR だけを使います。LiDAR の高さより低い物や高い物(ケーブル、机の縁など)は見えません。
- 後方を LiDAR で見られないロボット(Kachaka など)では、後退は最大 0.1 m/s で、地図上の壁と LiDAR が直前 10 秒に見たものだけを避けます。後ろに新しく現れたものは後方カメラでしか見えません。
- 充電ドック上、ロボット自身の動作の実行中、エラー発生中、家具を載せている間は手動運転できません(衝突判定は車体だけを対象にしています)。
- 進入禁止エリアを守らせているのはこのシステムで、ロボット自身ではありません。ロボットの経路計画でも避けさせたい場合は、ロボット側のソフトウェアにも同じエリアを設定してください。家具を載せる・置く動作はロボット自身が行い、コックピットはエリアに入る前に止めます。
- 巡回も手動のナビゲーションと同じ経路計画を使い、進入禁止エリアも同じように守ります。非常停止を押すと巡回はその場で終わり、運転キーを押すと操作を引き継げて、巡回は一時停止します。
- これは遠隔運転のためのツールで、安全認証を受けたシステムではありません。ロボットの周囲には必ず責任者を置いてください。

## 仕組み

```
amr_cockpit/           Python サーバー(FastAPI)
  adapters/            ロボットの種類ごとのモジュール:base.py(インターフェース)、kachaka.py、mock.py
  teleop.py, safety.py 手動運転ループと衝突防止。撮影プランのその場回転とルート走行
  planner.py           地図上の経路計画(壁と進入禁止エリアを避ける)
  route_runner.py      計画した経路を区間ごとに走る
  shelf_mover.py       家具の運搬:家具の前まで走り、ロボットが載せ、エリアを避けて運ぶ
  zones.py             進入禁止エリア:保存、境界を障害物として扱う、車体との距離
  patrol.py            巡回のルート、実行、記録
  scheduler.py         時間になったら巡回や撮影プランを始め、古い記録を消す
  onway.py             地点と地点の間で巡回が記録するもの
  recording.py         移動中の前後のカメラと、各写真を撮った位置
  coverage.py          LiDAR が捉えた所のうち写真に写った分、死角と撮影ポイント
  capture.py           撮影モード:走行、その場で回転、全フレーム保存(人物はマスク)
  capture_plans.py     撮影プラン:版ごとに保存、回転地点をルート順に並べ、回れる空間を確認
  area.py              囲んだ範囲での撮影プランの標準ルート:車線、回転地点、行き止まり
  turns.py             その場所で車体が向ける方向と、回れる最大の扇形
  compare.py           同じ時間帯の前回までと比べた変化
  maps.py              保存した地図と、新しい地図を古い地図に合わせる処理
  look.py              任意の見た目比較モデル(numpy で動く DINOv2 small)
  corridor.py          試走と比べて、通路に増えた物を見つける
  privacy.py           保存する写真の人にモザイクをかける
  people.py            オプションの 2 つ目の人物検出器
  protocol.py          すべてのメッセージの定義(バージョンつき)。JSON スキーマと TypeScript の型はここから生成
web/                   React + TypeScript + Vite
  src/api/             WebSocket 接続、REST、生成されたプロトコルの型
  src/features/        cameras、drive、gauges、map、status、talk、tof、shelf、patrol、auth
schema/                生成されたプロトコルの JSON スキーマ
```

ブラウザとサーバーは 1 本の WebSocket で JSON をやり取りし(状態は毎秒 10 回、指令は逆方向)、ほかにいくつかの REST API と MJPEG のカメラ映像があります(webrtc オプションを入れれば WebRTC の映像も使えます)。MJPEG の各フレームには長さと撮影時刻(`X-Taken`、状態メッセージの `at` と同じ時計)が付くので、ページは 1 枚ずつ読み、それぞれがどれだけ古いかもわかります。メッセージの定義は `protocol.py` だけにあり、`python -m amr_cockpit.protocol > schema/protocol.schema.json` と `npm run gen:protocol` でスキーマと TypeScript の型を作り直します。両者が食い違うとテストが失敗します。

### 新しいロボットをつなぐ

`amr_cockpit/adapters/base.py` の `RobotAdapter` を継承します。

- ロボットを記述する:`body`(車体の外形)、`lidar`、`cameras`(各カメラの取り付け位置と向き。経路の描画とクリックした床の位置の計算に使う。ロボットが static TF を出していれば、Kachaka アダプターのようにそこから読む)、`max_linear`、`max_angular`、`features`(画面に出す機能:`map`、`navigation`、`docking`、`speech`、`lights_front` など)
- 自分のスレッドでデータを入れる:`status`、`scan`、`odom`、`pose`、各カメラの JPEG
- `set_velocity` と `release`、そして `features` で約束した指令を実装する

最後に `adapters/__init__.py` に登録します。`features` にない機能は画面に表示されません。Nav2 を使う ROS 2 ロボットなら `adapters/ros2.py` がそのまま使えます。

## 開発

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
(cd web && npm ci && npm run build)        # Node.js 20 以上
.venv/bin/python -m amr_cockpit --adapter mock
.venv/bin/python -m pytest              # サーバーのテスト(いくつかはシミュレーション用ロボットを実際に走らせます。検出器のテストは検出器を入れたときだけ)
(cd web && npm test && npm run typecheck)
(cd web && npm run dev)                 # http://localhost:5173、8960 のサーバーへ転送
```

開発に参加する方は [CONTRIBUTING.md](CONTRIBUTING.md)（英語）をご覧ください。セキュリティの問題は [SECURITY.md](SECURITY.md) の手順で非公開で報告してください。バージョンごとの変更は [CHANGELOG.md](CHANGELOG.md) にあります。

## ライセンス

[Apache License 2.0](LICENSE)。Kachaka は Preferred Robotics, Inc. の商標です。AMR Cockpit は独立したプロジェクトです。
