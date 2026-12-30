# アーキテクチャ

ステータス: 本番の構成。CPU機と使い捨てのGPU機を、それぞれ Docker Compose で動かす（[ADR 0014](decisions/0014-phase1-two-hosts.md)）。k3s には移さない（[ADR 0022](decisions/0022-keep-compose-learn-kubernetes-locally.md)）

## 1. 全体像

```
[iPhone / Mac] ──Tailscale──▶ [CPU機: Docker Compose]（使う時だけ起動・アイドル時に自動停止）
      │                         ├─ web            React SPA（静的配信）
      │                         ├─ api            FastAPI
      │                         ├─ query-embedder WeMM-Embedding-2B（CPU）
      │                         ├─ thumbnailer    サムネイル生成・EXIF抽出
      │                         ├─ indexer        毎週の追加分（CPU）
      │                         ├─ faces          顔の検出・ベクトル（YuNet＋SFace、CPU）
      │                         ├─ Qdrant         (EBS)
      │                         └─ PostgreSQL     (EBS)
      │
      └─(起動要求)─▶ [Lambda: EC2 Start]
                                [GPU機: Docker Compose]（全件を作り直すときだけ作成→処理後に削除・Spot候補）
                                  └─ indexer      WeMM-Embedding-2B（GPU）
                                [Amazon S3] 原本 / サムネイル・プレビュー / モデル重み / バックアップ
[Mac] import-cli ──Tailscale──▶ api（初回一括取り込み。S3へは直接送らない）

CPUノード・GPUノード ──VPCゲートウェイエンドポイント──▶ S3（オブジェクト操作はこの経路のみ）
```

## 2. データの役割分担（Source of Truth）

| データ | 保存先 | 位置づけ |
|---|---|---|
| 原本画像 | S3 | **正**。失ってはいけない |
| サムネイル・プレビュー | S3 | 原本から再生成可能 |
| メタデータ・処理状態・ジョブキュー | PostgreSQL | **正**。失ってはいけない |
| 顔（枠・ベクトル） | PostgreSQL | 派生データ（プレビューから作り直せる）。生体情報なので外に出さない（[ADR 0025](decisions/0025-people.md)） |
| Embedding・ベクトルインデックス | Qdrant | **派生データ**。S3＋PostgreSQLから再構築可能 |
| モデル重み | S3 | Hugging Faceからの再取得を避けるためのキャッシュ |

## 3. コンポーネント

| コンポーネント | 実行場所 | 役割 |
|---|---|---|
| `web` | CPUノード | React + Vite + TypeScript のSPA。PWAとしてiPhoneのホーム画面に追加可能 |
| `api` | CPUノード | FastAPI。アップロード、検索、メタデータ、処理状況、画像の配信 |
| `query-embedder` | CPUノード | テキストクエリのEmbedding生成。モデルでメモリを数GB使うため `api` と分離 |
| `thumbnailer` | CPUノード | サムネイル・プレビュー生成、EXIF抽出。インデックス前でも一覧表示できるようにする |
| `indexer` | GPUノード（Phase 1 では、毎週の追加分は CPU機でも動かす。[ADR 0021](decisions/0021-cpu-indexer-for-weekly-uploads.md)） | 未処理画像をバッチでEmbedding化し、Qdrantにupsert。CPU機では、手が空いているときにピープルの代表写真のための採点もする（[ADR 0028](decisions/0028-cover-photo-by-looks.md)） |
| `faces` | CPUノード | 顔をまだ探していない写真のプレビューを `api` から受け取り、顔を見つけてベクトルにして PostgreSQL に書く。近い顔をまとめる（`python -m vsl.faces cluster`）。AWS の権限を持たない（[ADR 0025](decisions/0025-people.md)・[0026](decisions/0026-faces-worker-without-aws.md)） |
| `import-cli` | Mac | 初回一括取り込み。除外リストの写真を除き、ハッシュを事前照会して未登録分だけ `api` に送る。完全削除（`purge`）も行う |
| `embedding`（共通ライブラリ） | ― | `query-embedder` と `indexer` で**前処理・instruction・モデル読み込みを完全に共通化**する |

## 4. 画像の状態遷移とジョブ処理

```
アップロード ──▶ [received] ─thumbnailer─▶ [thumbnailed] ─indexer(GPU)─▶ [indexed]
                    │                            │
                    └──────── 失敗 ──────────────┴─▶ [failed] (attempts, last_error) ──手動で再投入──▶
```

- **キュー**: `images` テーブルの状態列＋ `SELECT … FOR UPDATE SKIP LOCKED`。Redis・SQSは使わない
- **リース**: 処理中の行に `locked_until` を設定。ワーカー（Spot中断など）が落ちても期限切れで再処理される
- **冪等性**: QdrantのPoint IDは原本SHA-256から決定的に導出してupsertする。何度やり直しても同じ結果になる
- **再試行**: 最大3回。超えたら `failed` とし、UIの失敗一覧から確認・再投入する

## 5. 主要なデータフロー

### 5.1 アップロード（Web UI）

1. `web` → `api` に multipart でアップロード
2. `api` がSHA-256を計算し、PostgreSQLのunique制約で重複判定
3. 新規なら原本をS3に保存し、`received` で登録
4. `thumbnailer` がサムネイル・プレビュー生成とEXIF抽出を行い `thumbnailed` へ

### 5.2 一括取り込み（import-cli）

1. Macのローカルフォルダ（イメージキャプチャで書き出したもの）を走査し、SHA-256を計算
2. 除外リスト（SHA-256）に含まれる写真を取り除く（[ADR 0012](decisions/0012-photo-upload-scope-and-gate.md)）
3. `POST /api/images/check` で未登録のハッシュだけを取得
4. 未登録分だけ `POST /api/images` でアップロード（中断・再実行しても安全）

### 5.3 インデックス作成

1. 全件を作り直すときだけ、手動でGPUノードを作成する（自動化はしない。毎週の追加分は CPU機の indexer が処理する。[ADR 0021](decisions/0021-cpu-indexer-for-weekly-uploads.md)）
2. `indexer` が `thumbnailed` の画像をバッチで取得 → S3から原本取得 → 前処理 → Embedding → Qdrantにupsert → `indexed`
3. 未処理がなくなったらGPUノードを削除

### 5.4 検索

1. `web` → `api`: `GET /api/search?q=...`
2. `api` → `query-embedder`: クエリをEmbedding化
3. `api` → Qdrant: 上位K件を取得（エイリアス `images` 経由）
4. `api` → PostgreSQL: メタデータを結合
5. サムネイルのAPIパス（`/api/images/{id}/thumbnail`）を付けて返す

### 5.5 完全削除（[ADR 0013](decisions/0013-exclusion-and-purge.md)）

1. `import-cli purge` が、対象の写真を `DELETE /api/images/{id}` で削除する
2. `api` がQdrantのポイントとPostgreSQLの行を消し、S3の原本・サムネイル・プレビューに削除マーカーを置く
3. `import-cli` が除外リストにSHA-256を追加し、再度アップロードされないようにする
4. S3の古いバージョンとバックアップは、保持期間が過ぎると消える

## 6. API（案）

| メソッド | パス | 用途 |
|---|---|---|
| POST | `/api/images` | 複数ファイルのアップロード。ファイルごとに「新規」か「重複」かを返す |
| POST | `/api/images/check` | ハッシュのリストを受け取り、未登録のものを返す（import-cli用） |
| GET | `/api/images/{id}` | メタデータ |
| GET | `/api/images/{id}/thumbnail` | サムネイル（位置情報なし） |
| GET | `/api/images/{id}/preview` | プレビュー（位置情報なし） |
| GET | `/api/images/{id}/original` | 原本（位置情報あり） |
| GET | `/api/search?q=&limit=&year=&no_screenshots=&no_place=&person=` | テキスト検索。year は写真の日付の年、no_screenshots でスクショを除く。q の都道府県・州・国の名前を読み取り、その場所の写真を先に並べる（no_place で読まない。[ADR 0024](decisions/0024-search-by-place.md)）。person を選ぶと、その人が写っている写真だけに絞る。q が空なら、その人の写真を新しい順に返す（[ADR 0027](decisions/0027-select-person-to-filter.md)） |
| POST | `/api/search/image?limit=&year=&no_screenshots=&person=` | 画像で検索（multipart の `file`）。画像は保存しない。query-embedder がインデックスと同じ前処理で Embedding にする |
| GET | `/api/years` | 写真の日付の年ごとの枚数（検索の年の選択肢） |
| GET | `/api/images/{id}/similar?limit=&year=&no_screenshots=&person=` | この写真に見た目の近い写真（保存してあるベクトルで探す。この写真自身は除く） |
| GET | `/api/people` | 名前を付けた人と、名前のない顔のまとまり（[ADR 0025](decisions/0025-people.md)）。顔のベクトルは返さない |
| GET | `/api/people/clusters/{n}` | まとまりの顔（名前を付ける前に見る） |
| POST | `/api/people` | まとまりに名前を付ける（`{cluster, name, is_child}`）。同じ名前の人がいれば、その人に足す |
| PATCH | `/api/people/{id}` | 名前を変える（`{name, merge}`）。同じ名前の人がいれば 409、merge ならその人にまとめる |
| GET | `/api/people/{id}/images?limit=&offset=` | その人が写っている写真（写真の日付の新しい順） |
| DELETE | `/api/people/{id}` | 名前を消す（顔は名前のない状態に戻る） |
| GET | `/api/people/{id}/faces?limit=&offset=` | その人の顔（自動で結び付けた顔、小さい顔から） |
| POST | `/api/people/{id}/faces/remove` | 「この人ではない」顔を外す（`{face_ids}`）。自動で結び付けるときも、この人には戻さない |
| GET | `/api/people/{id}/cover?limit=&offset=` | 代表写真の候補（写りの良い順。[ADR 0028](decisions/0028-cover-photo-by-looks.md)）。点は返さない |
| PUT | `/api/people/{id}/cover` | 代表写真を選ぶ（`{face_id}`）。null なら自動に戻す |
| PUT | `/api/people/{id}/child` | 「子ども」の印を変える（`{is_child}`）。付けた人は見栄えを採点しない |
| GET | `/api/faces/{id}/thumbnail` | 顔の切り抜き。保存せず、プレビューから作る（[ADR 0026](decisions/0026-faces-worker-without-aws.md)） |
| GET | `/api/status` | 状態ごとの件数 |
| POST | `/api/images/{id}/retry` | 失敗した画像の再投入 |
| DELETE | `/api/images/{id}` | 完全削除（`import-cli purge` 用。UIからは呼ばない） |

## 7. ベクトル検索の設計

| 項目 | 方針 |
|---|---|
| コレクション名 | `images_<model>_<version>`（例: `images_wemm2b_v1_maxside1280`）。アプリはエイリアス `images` 経由でアクセス |
| 距離 | Cosine |
| 次元数 | モデルの標準次元をそのまま使う（2Bは2048次元。モデルカードで確認済み）。3万枚規模ではMRLによる次元削減・量子化は不要 |
| Point ID | 原本SHA-256から導出したUUID |
| payload | `sha256`, `model_id`, `model_revision`, `instruction_ver`, `preprocess_ver`, `taken_at`（payload indexを作成）, `is_screenshot` |
| 再インデックス | 新コレクションを作成 → 全件再生成 → 評価 → エイリアス切り替え（blue/green）。切り戻しはエイリアスを戻すだけ |
| スコア | Cosine類似度の絶対値はクエリ間で比較できないため、閾値で足切りせず上位K件を表示。スコアはデバッグ用に小さく表示 |

## 8. 画像の前処理

- EXIFの回転補正、HEICのデコード（pillow-heif などを想定）
- Embeddingに入力する画像は、長辺を `MAX_SIDE`（既定1280px、4:3で約123万画素・視覚トークン約1,200個）に縮小してから渡す。WeMM-Embedding の前処理（qwen-vl-utils）の既定の上限は約1,680万画素で、指定しないとiPhoneの原寸がほぼそのまま入ってしまうため、上限は必ず指定する（[ADR 0017](decisions/0017-embedding-model-wemm-2b.md)）。値は Phase 0b で決め直す
- 本番の上限を既定値のままにするか下げるかは、Phase 0aの結果とPhase 0bの処理速度で決める。除外候補の洗い出しには長辺512pxを使った
- 配信用のサムネイル・プレビューはJPEGまたはWebPで生成し、位置情報を除去

## 9. 画像の配信

- サムネイル・プレビュー・原本は `api` がS3から取得して返す。通信はTailscale内で完結する（[ADR 0011](decisions/0011-private-image-delivery.md)）
- 署名付きURLは使わない。バケットはパブリックアクセスを完全ブロックし、オブジェクト操作はVPCエンドポイント経由だけに制限する（[security.md](security.md)）
- サムネイルにはブラウザでキャッシュできるレスポンスヘッダー（`Cache-Control: private`）を付ける。性能はPhase 1で確認する

## 10. 未決定事項

- iOS SafariからのアップロードでHEICがJPEGに変換される場合の重複判定（同じ写真が別バイト列になる）[要確認]
