# wa7600-dtcp

HUMAX **WA-7600**（J:COM の Smart J:COM Box）が LAN に出す **DTCP-IP 配信**を PC で受信し、復号できるか調べた記録です。結論は「同一 L2 にいればできる」で、実際に復号した映像まで確認しています。

自作部分は MIT です。調査は自分が所有する実機に対して行いました。

## 結論

- DTCP-IP の相互認証（AKE）は通る。添付の証明書ペアで成立し、SRM も受け取れる
- 同一サブネットからなら、メディアの HEAD が `200` + `Content-Type: application/x-dtcp1` を返し、GET で暗号化ストリームが流れる
- pydtcpip で復号した出力は MPEG-2 TS としてそのまま解釈できる（映像・音声・字幕とも破綻なし）
- **STB への「録画機器の登録」は不要**。ストリーミングなのでコピー回数も消費しない

## 前提

- クライアントは **STB と同じ L2（192.168.0.0/24 側）** に置く必要がある
  - 別セグメント（ルータ越し）だと、SSDP の M-SEARCH が届かず、メディアの 9000 も TCP は受けるが応答しない
  - ルータの NAT 越しでも AKE 自体は成功するため、認証だけでは切り分けられない
- [uv](https://docs.astral.sh/uv/) が必要（Python 3.13 以上と [pydtcpip](https://github.com/tsukumijima/pydtcpip) は uv が入れる）
- DTCP-IP の証明書ペア（88 バイト証明書 + 20 バイト秘密鍵）が必要。**本リポジトリには含めない**ので、次の形式の env ファイルを自分で用意する

```dotenv
PYDTCPIP_CERTIFICATE=<証明書の hex>
PYDTCPIP_PRIVATE_KEY=<秘密鍵の hex>
```

## 使い方

Mirakurun のチューナーとして使うためのコマンドです。BonDriver は Windows の DLL なので、Linux の Mirakurun ではコマンドとして差し込むのが素直です（EDCB/KonomiTV も Mirakurun 経由で動きます）。

```bash
export WA7600_HOST=192.168.0.96
export WA7600_CREDENTIALS=/path/to/credentials.env

uv run wa7600-dtcp channels     # channels.yml の断片
uv run wa7600-dtcp rec 22414323 # 復号した TS を stdout へ
uv run wa7600-dtcp serve        # 復号した TS を http://<自分>:47622/<HCHANNEL>.ts で配信
uv run wa7600-dtcp epg          # J:COM の番組表サイトの番組表を EDCB に入れ続ける
```

| 環境変数 | 内容 |
|---|---|
| `WA7600_HOST` | STB の IP（`epg` 以外で必須） |
| `WA7600_CREDENTIALS` | 証明書ペアの env ファイル。無指定なら `PYDTCPIP_CERTIFICATE` / `PYDTCPIP_PRIVATE_KEY` 環境変数を使う |
| `WA7600_SERVICES` | `serve` が配信して分かったネットワーク ID / TSID / サービス ID を残す YAML。EDCB の `ChSet5.txt` を作るのに使える（無指定なら残さない） |
| `WA7600_TUNERS` | `serve` の同時接続数（既定 1） |
| `WA7600_COOLDOWN` | `serve` が切断後に次の配信を受けるまでの秒数（既定 8） |
| `WA7600_HTTP_PORT` | `serve` の待ち受けポート（既定 47622） |
| `WA7600_EPG_DIR` | `epg` が書く EDCB の `Setting/EpgData`（`epg` で必須。`WA7600_SERVICES` も必須） |
| `WA7600_EDCB_HOST` / `WA7600_EDCB_PORT` | `epg` が番組表を読み直させる EpgTimerSrv（ホストは必須、ポートは既定 4510） |
| `WA7600_GUIDE_AREA` | J:COM の番組表サイトの地域（既定 108） |
| `WA7600_EPG_INTERVAL` | `epg` が番組表を取り直す間隔の時間数（既定 6） |

STB の ContentDirectory を Browse して DR モード（`profile=0`）の `res` を集め、その URL を pydtcpip で復号します。URL は次の形で、`HCHANNEL` の ID をチャンネルとして扱います。

```
http://192.168.0.96:9000/web/tuner/HCHANNEL:<id>.ts?profile=0?CONTENTPROTECTIONTYPE=DTCP1&DTCP1HOST=192.168.0.96&DTCP1PORT=9001
```

STB の出力は 4 バイトのヘッダ付き（192 バイト周期）なので、188 バイト TS に直してから出します。

## Mirakurun につなぐ

`channels` の出力を Mirakurun の `channels.yml` に足し、`tuners.yml` に次の 1 件を足します。Mirakurun は種別だけでチューナーを選ぶので、他のチューナーと取り合わないよう `channels.yml` に足すチャンネルの `type` は `SKY` に書き換えます。

```yaml
- name: WA-7600
  types: [SKY]
  command: curl -sfN http://127.0.0.1:47622/<channel>.ts
  isDisabled: false
```

`<channel>` は Mirakurun が HCHANNEL の ID に置換します（`%channel%` ではない）。

## 番組表

STB はストリームにも DLNA にも番組表を出さないので、`epg` が [J:COM の番組表サイト](https://tvguide.myjcom.jp/) から BS / ＣＡＴＶ の 8 日分を取ります。`WA7600_SERVICES` のサービスをサービス ID で突き合わせ、EIT[schedule] を収めた TS を `<ネットワーク ID><TSID>_epg.dat` として `WA7600_EPG_DIR` に書き、EpgTimerSrv に読み直させます。EDCB は 7 日より古い `EpgData` を消すので、動かし続ける必要があります。

## 制限

- STB は 2 本まで同時に張れることを実測で確認しましたが、セッションを繰り返すと不安定になります。既定は 1 本 (`WA7600_TUNERS`) で、余裕があるときだけ 2 にしてください。切断後しばらく次の配信を受け付けないこともあります。Mirakurun のサービススキャンのタイムアウトは既定 20 秒では足りないため、フォーク側で 90 秒に延ばしています
- 番組表は番組名・番組記述・ジャンルだけです。J:COM の番組表サイトに無いサブチャンネルと地上波には付きません
- NIT / SDT / PAT は合成しています。サービス名は ARIB 文字符号で入れています。ネットワーク ID は BS が 4、ＣＡＴＶ が 0xFFFE（ケーブルテレビのリマックスの値で、STB からは確かめられない）、地上波は既存の地上波チューナーと重ならないよう仮の 1 です

`docker-dtv-aio-server` への組み込みは別リポジトリ側で行います。

`lan_fake.py` は STB の機器一覧に自分を出すための最小限のダミーです。復号だけなら不要です。

## 参考

- [pydtcpip](https://github.com/tsukumijima/pydtcpip) — DTCP-IP の実装
- [BonDriver_pydtcpip](https://github.com/tototaku-k/BonDriver_pydtcpip) — Windows/TVTest 向け BonDriver。M2TS → TS の再同期処理を参考にした
- [SonyNasne-DTCP](https://github.com/mar1mo-41414/SonyNasne-DTCP) — 別機種での解析例

## 観測したポート

| ポート | 内容 |
|---|---|
| 9000 | メディア配信（同一サブネットからのみ応答） |
| 9001 / 9998 | DTCP-IP AKE |
| 50001 | ContentDirectory / ConnectionManager |
| 55200 | MediaRenderer |
| 56789 / 56790 | DIAL |
| 56997 | JLabs 系。常に 412 を返す（役割不明） |

## 分かっていないこと

- 56997 が常に 412 を返す理由と役割
- 9998 の役割（AKE は成立する）
- Move（ダビング）。実機に録画が無く未検証
- レコーダー登録時の DLPA（`X_DtcpPlus` / RSRegiSocket）の要否

## 法的な扱い

- 本リポジトリのコードは MIT（[LICENSE](LICENSE)）。pydtcpip は依存で、コードは同梱していない
- DTCP-IP、DLNA などは各団体の商標。本リポジトリは非公式で、DTLA・J:COM・HUMAX 等と提携していない
- ファームウェアやバイナリは含めない
- `credentials/` の証明書ペアは非公式に流通しているもの。出所・再配布可否・安全性は保証しない。秘密鍵を含むので各自の判断で扱う。本リポジトリには含めていない
- `frame.png` は放送画面の 1 フレーム。録画 TS 自体は同梱していない
- 対象は自分で所有する機器と、自分で録画・視聴する番組に限る
