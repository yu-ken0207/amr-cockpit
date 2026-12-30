# 開発

[English](development.md) | [繁體中文](development.zh-TW.md) | **日本語**

[README に戻る](../README.ja.md)

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
(cd web && npm ci && npm run build)        # Node.js 20 以上
.venv/bin/python -m amr_cockpit --adapter mock
.venv/bin/python -m pytest              # サーバーのテスト(いくつかはシミュレーション用ロボットを実際に走らせます。検出器のテストは検出器を入れたときだけ)
(cd web && npm test && npm run typecheck)
(cd web && npm run dev)                 # http://localhost:5173、8960 のサーバーへ転送
```

開発に参加する方は [CONTRIBUTING.md](../CONTRIBUTING.md)（英語）をご覧ください。セキュリティの問題は [SECURITY.md](../SECURITY.md) の手順で非公開で報告してください。バージョンごとの変更は [CHANGELOG.md](../CHANGELOG.md) にあります。

## 仕組み

どのファイルも、1 行目に役割が書いてあります。

```
amr_cockpit/                                                    Python サーバー(FastAPI)
  adapters/                                                     ロボットの種類ごとのモジュール:base.py(インターフェース)、kachaka.py、ros2.py、mock.py
  teleop.py, safety.py, zones.py                                手動運転、衝突防止、進入禁止エリア
  planner.py, route_runner.py, corridor.py                      壁とエリアを避ける経路、その走行、途中に増えた物
  maps.py, own_places.py, things.py                             地図、保存した場所、物を見かけた場所
  patrol.py, scheduler.py, onway.py, recording.py               巡回、時刻になったら開始、途中の記録
  compare.py, coverage.py, patrol_judge.py                      前回までとの違い、写真に写った範囲、モデルの判定
  sentry.py, guard.py, lookout.py                               業務時間後の見回り、一か所での見張り、作業中の見守り
  judge.py, models.py, people.py, look.py                       使うモデル:写真の判定、人の検出、類似度
  alerts.py, notify.py, incidents.py, digest.py                 何を、どこへ知らせるか、誰が対応するか、朝のまとめ
  assistant.py, actions.py, commands.py, todo.py, orders.py     ひとことを手順にして実行、スラッシュコマンド、やること、継続の指示
  chats.py, hearing.py, addressed.py                            会話の記録、音声、ロボット宛ての言葉かどうか
  mcp_server.py, asks.py                                        外部の AI エージェント向けのツールと質問
  shelf_mover.py, delivery.py, finder.py, guide.py, follow_me.py  棚の運搬、届け物、探し物、道案内、追従
  capture.py, capture_plans.py, reshoot.py, area.py             3D 再構成のための撮影
  twin_sync.py, dry_run.py, sim2real.py                         実機のとなりで動くシミュレーションの分身
  access.py, auth.py, audit.py, privacy.py                      役割、サインイン、操作記録、人物のマスク
  records.py, reports.py, report_pdf.py                         記録を文章、PDF、CSV に
  server.py, protocol.py                                        ページと WebSocket。すべてのメッセージの定義(バージョン付き)
web/                                                            React + TypeScript + Vite
  src/api/                                                      WebSocket 接続、REST、生成した型
  src/features/                                                 ページの部分ごとに 1 フォルダー
  src/i18n/                                                     英語、繁体字中国語、日本語の文言
schema/                                                         生成した JSON スキーマ
```

ブラウザとサーバーは 1 本の WebSocket で JSON をやり取りし(状態は毎秒 10 回、指令は逆方向)、ほかにいくつかの REST API と MJPEG のカメラ映像があります(webrtc オプションを入れれば WebRTC の映像も使えます)。MJPEG の各フレームには長さと撮影時刻(`X-Taken`、状態メッセージの `at` と同じ時計)が付くので、ページは 1 枚ずつ読み、それぞれがどれだけ古いかもわかります。メッセージの定義は `protocol.py` だけにあり、`python -m amr_cockpit.protocol > schema/protocol.schema.json` と `npm run gen:protocol` でスキーマと TypeScript の型を作り直します。両者が食い違うとテストが失敗します。

### 新しいロボットをつなぐ

`amr_cockpit/adapters/base.py` の `RobotAdapter` を継承します。

- ロボットを記述する:`body`(車体の外形)、`lidar`、`cameras`(各カメラの取り付け位置と向き。経路の描画とクリックした床の位置の計算に使う。ロボットが static TF を出していれば、Kachaka アダプターのようにそこから読む)、`max_linear`、`max_angular`、`features`(画面に出す機能:`map`、`navigation`、`docking`、`speech`、`lights_front` など)
- 自分のスレッドでデータを入れる:`status`、`scan`、`odom`、`pose`、各カメラの JPEG
- `set_velocity` と `release`、そして `features` で約束した指令を実装する

最後に `adapters/__init__.py` に登録します。`features` にない機能は画面に表示されません。Nav2 を使う ROS 2 ロボットなら `adapters/ros2.py` がそのまま使えます。
