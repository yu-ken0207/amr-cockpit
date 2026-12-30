# AMR Cockpit

**ロボットを、車のようにブラウザで運転。業務時間のあとは、見回りを任せられます。**

[![Tests](https://github.com/yu-ken0207/amr-cockpit/actions/workflows/tests.yml/badge.svg)](https://github.com/yu-ken0207/amr-cockpit/actions/workflows/tests.yml) [![PyPI](https://img.shields.io/pypi/v/amr-cockpit)](https://pypi.org/project/amr-cockpit/) [![Docker](https://img.shields.io/badge/docker-ghcr.io-2496ED)](https://github.com/yu-ken0207/amr-cockpit/pkgs/container/amr-cockpit) [![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-blue)](LICENSE)

[English](README.md) | [繁體中文](README.zh-TW.md) | **日本語**

![カメラ映像に描かれたルートを走り、夜はオフィスを見回って倒れている人を見つけスマートフォンに知らせ、巡回写真を比べ、ひとことの指示を実行する](docs/images/demo.ja.gif)

AMR Cockpit は、ロボットを毎日使う人が開く画面です。運転する、行き先を伝える、巡回と見張りを任せる、見つけたものを確認する。すべて自分のパソコンで動き、写真は自分のネットワークにあるモデルが判断します。

**対応** [Kachaka](https://kachaka.life/)、Nav2 で走る ROS 2 ロボット(Jazzy と Isaac Sim の Nova Carter で確認)、[お手持ちのロボット](docs/development.ja.md#新しいロボットをつなぐ)(アダプタークラスをひとつ書くだけ)。

## 1 分で試す

ロボットは要りません。シミュレーション用ロボットが小さなオフィスを走ります。

```bash
pipx install amr-cockpit
amr-cockpit
```

Docker でも動きます: `docker run --rm -p 127.0.0.1:8960:8960 ghcr.io/yu-ken0207/amr-cockpit`

http://localhost:8960 を開き、「充電ドックから出る」、続けて「手動運転」を押して、W/A/S/D で運転します。

## できること

<table>
<tr>
<td width="50%"><img src="docs/images/ja/sentry.jpg" alt="床に倒れている人を見つけ、その場にとどまる見回り"><br><b>業務時間のあとの見回り。</b> 自分で歩き回り、人、煙、床に倒れている人を探します。見つけたらその場にとどまります。</td>
<td width="50%"><img src="docs/images/ja/phone.jpg" alt="スマートフォンで開いた通知。写真と対応ボタンがある"><br><b>ひとことで知らせます。</b> 写真とリンク付きで、Discord、Slack、Telegram、LINE、自前の webhook へ。誰かが対応するまで、もう一度知らせます。</td>
</tr>
<tr>
<td width="50%"><img src="docs/images/ja/changes.jpg" alt="同じ場所の写真 2 枚。2 枚目に新しい箱が枠で示されている"><br><b>変化がわかります。</b> スケジュールどおりに巡回し、停止点ごとに撮影して前回の写真と並べます。人にはモザイクがかかります。</td>
<td width="50%"><img src="docs/images/ja/assistant.jpg" alt="アシスタントへのひとことと、そこから作られた手順"><br><b>言ったことをします。</b> 入力でも声でも。先に手順を見せ、「開始」を押すまで動きません。</td>
</tr>
<tr>
<td width="50%"><img src="docs/images/ja/drive.jpg" alt="床にルートが描かれ、進入禁止エリアが赤い壁で見える運転画面"><br><b>車のように運転。</b> ルートは前方の路面に、進入禁止エリアは見える壁に。何かに触れる前に減速します。</td>
<td width="50%"><img src="docs/images/ja/home.jpg" alt="ホーム画面:地図、カメラ、次の予定、アシスタント"><br><b>ひとつの画面で。</b> 地図、カメラ、次の予定がまとまり、見ている人は誰でも緊急停止を押せます。スマートフォンでも使えます。</td>
</tr>
</table>

ほかにも、追従、道案内、棚での配達、ドアのそばでの警戒、複数台の管理、PDF レポート、アカウントと操作ログがあります。**[すべての機能](docs/features.ja.md)**

開発ツールではありません。トピックの閲覧やパラメーター編集はありません。

## ロボットをつなぐ

| ロボット | インストール | 次に |
|---|---|---|
| Kachaka | `pipx install "amr-cockpit[kachaka]"` | 「ロボットをつなぐ」を押すと、ネットワークから探します。[手順](docs/setup.ja.md#kachaka-を運転する) |
| ROS 2(Nav2) | ROS 2 の Python で `pip install "amr-cockpit[ros2]"` | 「トピックを読み込む」で LiDAR、地図、カメラが入ります。[手順](docs/setup.ja.md#ros-2-ロボットnav2を運転する) |
| お手持ちのロボット | Python のクラスをひとつ | [新しいロボットをつなぐ](docs/development.ja.md#新しいロボットをつなぐ) |

運転、地図、進入禁止エリア、定期巡回、人の検出にモデルは要りません。写真の判断(煙、倒れている人、変化)とアシスタントには、Ollama など OpenAI 互換サーバーのモデルが必要です。`gemma4:12b` なら 12 GB のグラフィックカードで動き、クラウドに送る必要はありません。「設定 › モデル」で指定します。

## どのくらい見えるか

`gemma4:12b` での測定です。小規模な自前のテストで、保証ではありません。

| テスト | 結果 |
|---|---|
| 実際の巡回写真 80 枚に箱を描き込み、見つけた | 80 枚中 67 枚 |
| 同じ 80 枚で何も増えていないのに、報告した | 80 枚中 2 枚 |
| 公開されている火災動画の画面で、炎に気づいた | 38 枚中 37 枚 |
| 公開されている煙の動画の画面で、煙に気づいた | 50 枚中 40 枚 |
| オフィスの写真に描き込んだ小さな炎や薄い煙に気づいた | 60 枚中 28 枚 |
| シミュレーターのオフィスで床に倒れた人を、見回り開始から 2 分以内に見つけた | 11 回中 4 回 |
| 炎も煙もないのに、報告した | 177 枚中 0 枚 |
| ロボット宛てでない会話を、指示として実行した | 210 回中 1 回 |

小さな火や薄い煙は、およそ半分を見落とします。シミュレーターで倒れている人は、それ以上に見落としました。火災報知器の代わりにはなりません。測り方:[docs/results.md](docs/results.md)(英語)。

## 安全面:できること、できないこと

- **誰でも押せる非常停止**:赤い「非常停止」ボタンは、運転している人だけでなく見ている人も押せます(Space でも可)。手動運転・経路走行・ロボット自身の動作を止め、ロックされます。誰かが「解除」を 2 回押すまで、低バッテリー時の自動帰還も含めて何も動きません。
- 衝突防止は 2D LiDAR だけを使います。LiDAR の高さより低い物や高い物(ケーブル、机の縁など)は見えません。
- 後方を LiDAR で見られないロボット(Kachaka など)では、後退は最大 0.1 m/s で、地図上の壁と LiDAR が直前 10 秒に見たものだけを避けます。後ろに新しく現れたものは後方カメラでしか見えません。
- 充電ドック上、ロボット自身の動作の実行中、エラー発生中、家具を載せている間は手動運転できません(衝突判定は車体だけを対象にしています)。
- 進入禁止エリアを守らせているのはこのシステムで、ロボット自身ではありません。ロボットの経路計画でも避けさせたい場合は、ロボット側のソフトウェアにも同じエリアを設定してください。家具を載せる・置く動作はロボット自身が行い、コックピットはエリアに入る前に止めます。
- 巡回も手動のナビゲーションと同じ経路計画を使い、進入禁止エリアも同じように守ります。非常停止を押すと巡回はその場で終わり、運転キーを押すと操作を引き継げて、巡回は一時停止します。
- これは遠隔運転のためのツールで、安全認証を受けたシステムではありません。ロボットの周囲には必ず責任者を置いてください。

## ドキュメント

- **準備**:[ロボットと設定](docs/setup.ja.md)、[アカウント](docs/accounts.md)、[外から使う](docs/remote.md)、[複数台](docs/fleet.md)
- **使う**:[運転](docs/driving.ja.md)、[巡回](docs/patrol.md)、[見回り](docs/sentry.md)、[警戒](docs/guard.md)、[アシスタント](docs/assistant.md)、[通知](docs/notifications.md)、[インシデント](docs/incidents.md)、[レポート](docs/reports.md)
- **開発する**:[仕組みと開発](docs/development.ja.md)、[MCP ツール](docs/mcp.md)、[エージェント API](docs/patrol.md#agent-api)
- **プロジェクト**:[ロードマップ](ROADMAP.md)、[変更履歴](CHANGELOG.md)、[参加する](CONTRIBUTING.md)、[セキュリティ](SECURITY.md)

日本語版があるのは「ロボットと設定」「運転」「仕組みと開発」だけで、ほかは英語です。うまく動かないとき、対応していないロボットがあるときは [issue](https://github.com/yu-ken0207/amr-cockpit/issues/new/choose) へどうぞ。

## ライセンス

[Apache License 2.0](LICENSE)。Kachaka は Preferred Robotics, Inc. の商標です。AMR Cockpit は独立したプロジェクトです。
