# AMR Cockpit

自律移動ロボット(AMR)を、乗り込んだような感覚でブラウザから運転できます。前方カメラがフロントガラス、後方カメラがバックミラーになり、地図・進入禁止エリア・経路ナビゲーションを同じ画面で扱えます。[Kachaka](https://kachaka.life/)、内蔵のシミュレーション用ロボット、そしてアダプターを書いたあらゆるロボットで動きます。

[English](README.md) | [繁體中文](README.zh-TW.md) | **日本語**

## できること

- **フロントガラス画面**:前方カメラを全画面に表示し、車体がこれから通る範囲を床に描きます(0.3 / 0.6 / 1 m の目印つき)。検出された人は枠で囲み、1 m 以内なら赤くなります。進入禁止エリアは路面標示のように床に描かれ、計画した経路も AR ナビのように床に表示されます。床の上をクリックするとそこにピンを置けます。後退中は後方カメラに切り替わります。
- **キーボード運転と衝突防止**:W/A/S/D または矢印キー。サーバーが LiDAR の点から 1 秒先の車体の通り道を予測し、何かに 5 cm 以内まで近づく前に減速・停止します。キーを離す、ウィンドウを切り替える、接続が切れると 0.3 秒以内に止まります。最高速度と旋回の感度は調整できます。
- **カーナビのような地図**:ミニ地図はロボットに追従して進行方向が上になり、走行中は拡大します。全体地図は拡大縮小とドラッグができます。ピンを置くと最短経路と距離・到着時間を表示し、ロボットはその経路を角ごとに区切って走ります。各区間の障害物回避はロボット自身が行います。
- **効く進入禁止エリア**:画面で描いたエリアはサーバーに保存されます。手動運転ではエリアの境界を壁として扱い、ロボット自身の自動走行がエリアに触れると止めます。
- **その他の計器**:バッテリー、ライト、ロボットのエラー(メーカーの説明文)、遅延とフレームレート、低バッテリー時の自動帰還、記録写真(全カメラと位置)、スピーカーでの発話、家具の運搬、深度カメラ。ロボットが対応している機能だけが表示されます。
- **3 言語**:English、日本語、繁體中文。
- **ログイン**:信頼できるネットワーク(VPN など)からはログイン不要、それ以外はアクセストークンでログインします。

## ロボットなしで試す

シミュレーション用ロボットが、壁・机・充電ドック・LiDAR・2 台の描画カメラを備えた小さなオフィスを走ります。

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
(cd web && npm ci && npm run build)        # Node.js 20 以上
.venv/bin/python -m amr_cockpit --adapter mock
```

http://localhost:8960 を開き、「充電ドックから出る」を押して W/A/S/D で運転します。

## Kachaka を運転する

1. Kachaka アプリの設定で API をオンにします。
2. Kachaka 用の追加パッケージを入れ、設定ファイルを書きます。

   ```bash
   .venv/bin/pip install -e ".[kachaka]"
   cp cockpit.example.toml cockpit.toml     # adapter = "kachaka" とロボットのアドレスを設定
   .venv/bin/python -m amr_cockpit --config cockpit.toml
   ```

Kachaka の API にはパスワードがなく、同じネットワーク上の誰でもロボットを動かせます。使わないときはアプリで API をオフにしてください。

## キー操作

| キー | 動作 |
|---|---|
| W / ↑ | 前進 |
| A、D / ←、→ | その場で旋回、前進と一緒に押すとカーブ |
| S / ↓ | 後退(後方カメラがメイン画面になります) |
| Shift(押したまま) | 低速 |
| Space | 停止。ロボットが実行中の動作も取り消します |
| 床をクリック | そこにピンを置く |
| Enter / Esc | ピンへ行く / ピンを消す |
| P / T / M / L | 写真 / 深度カメラ / 全体地図 / ライト |

自動走行中に方向キーを押すと手動運転に切り替わります。

## 設定

[`cockpit.example.toml`](cockpit.example.toml) を参照してください。大事なのは接続を許可する範囲です。

```toml
[auth]
allow_networks = ["127.0.0.0/8", "::1/128"]   # ここからの接続はログイン不要
token = ""                                     # それ以外はこのトークンでログイン。空ならログイン無効
```

トークンは環境変数 `AMR_COCKPIT_TOKEN` でも設定できます。進入禁止エリアと写真は `data_dir` の下に保存されます。

## 安全面:できること、できないこと

- 衝突防止は 2D LiDAR だけを使います。LiDAR の高さより低い物や高い物(ケーブル、机の縁など)は見えません。
- 後方を LiDAR で見られないロボット(Kachaka など)では、直前にまっすぐ来た道を戻る後退しかできません(最大 30 cm)。
- 充電ドック上、ロボット自身の動作の実行中、エラー発生中、家具を載せている間は手動運転できません(衝突判定は車体だけを対象にしています)。
- 進入禁止エリアを守らせているのはこのシステムで、ロボット自身ではありません。ロボットの経路計画でも避けさせたい場合は、ロボット側のソフトウェアにも同じエリアを設定してください。
- これは遠隔運転のためのツールで、安全認証を受けたシステムではありません。ロボットの周囲には必ず責任者を置いてください。

## 仕組み

```
amr_cockpit/           Python サーバー(FastAPI)
  adapters/            ロボットの種類ごとのモジュール:base.py(インターフェース)、kachaka.py、mock.py
  teleop.py, safety.py 手動運転ループと衝突防止
  route_runner.py      計画した経路を区間ごとに走る
  zones.py             進入禁止エリア:保存、境界を障害物として扱う、車体との接触判定
  protocol.py          すべてのメッセージの定義(バージョンつき)。JSON スキーマと TypeScript の型はここから生成
web/                   React + TypeScript + Vite
  src/api/             WebSocket 接続、REST、生成されたプロトコルの型
  src/features/        cameras、drive、gauges、map、status、talk、tof、shelf、auth
schema/                生成されたプロトコルの JSON スキーマ
```

ブラウザとサーバーは 1 本の WebSocket で JSON をやり取りし(状態は毎秒 10 回、指令は逆方向)、ほかにいくつかの REST API と MJPEG のカメラ映像があります。メッセージの定義は `protocol.py` だけにあり、`python -m amr_cockpit.protocol > schema/protocol.schema.json` と `npm run gen:protocol` でスキーマと TypeScript の型を作り直します。両者が食い違うとテストが失敗します。

### 新しいロボットをつなぐ

`amr_cockpit/adapters/base.py` の `RobotAdapter` を継承します。

- ロボットを記述する:`body`(車体の外形)、`lidar`、`cameras`(経路の描画に使う取り付け高さを含む)、`max_linear`、`max_angular`、`features`(画面に出す機能:`map`、`navigation`、`docking`、`speech`、`lights_front` など)
- 自分のスレッドでデータを入れる:`status`、`scan`、`odom`、`pose`、各カメラの JPEG
- `set_velocity` と `release`、そして `features` で約束した指令を実装する

最後に `adapters/__init__.py` に登録します。`features` にない機能は画面に表示されません。次は ROS 2 / Nav2 アダプターを作る予定です。

## 開発

```bash
.venv/bin/python -m pytest              # サーバーのテスト(いくつかはシミュレーション用ロボットを実際に走らせます)
(cd web && npm test && npm run typecheck)
(cd web && npm run dev)                 # http://localhost:5173、8960 のサーバーへ転送
```

## ライセンス

[Apache License 2.0](LICENSE)。Kachaka は Preferred Robotics, Inc. の商標です。AMR Cockpit は独立したプロジェクトです。
