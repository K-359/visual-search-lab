# 0021. 毎週の追加分は CPU機の indexer で処理し、原本は api から受け取る

- ステータス: Accepted
- 日付: 2026-12-07

## コンテキスト

- [ADR 0014](0014-phase1-two-hosts.md) では、インデックスの作成を使い捨ての GPU機だけで行うことにした。GPU機は Mac の `gpu-index.sh` から起動するので、iPhone から写真を上げても、Mac で操作するまで検索に出ない
- 普段の追加は週に100枚ほどの見込み
- 2026-12-07 に CPU機（m7i.xlarge、bf16）で合成画像（24MP）を測った（[deploy/aws/README.md](../../deploy/aws/README.md)）
  - 1枚あたり約12.5秒（読み込み0.8秒、Embedding 11.7秒）で、100枚なら約21分
  - メモリは最大5.8GB。query-embedder などを合わせても、空きは十分ある
- CPU機で AWS の権限（IMDS）を持つのは api と thumbnailer だけ（[ADR 0015](0015-container-imds-access.md)）。indexer のイメージはモデルのリポジトリのコード（`trust_remote_code`）を実行する

## 決定

- CPU機でも indexer を常に動かす（`compose.aws.yaml`、profile `ml`）。`thumbnailed` の画像があれば、10秒以内に処理を始める
  - bf16。読み込みのスレッドは2
  - `cpu_shares: 256` にし、CPU が混んでいるときは検索（api・query-embedder）を優先する
  - `mem_limit: 8g`
- **原本は S3 からではなく、api の `/api/images/{id}/original` から受け取る**（`ORIGINALS_URL`）。indexer には AWS の権限を渡さない。IP は自動で割り当てるので、IMDS にもインターネットにも届かない
- 大量の作成（全件の作り直しなど）は、これまでどおり GPU機で行う。キューは `FOR UPDATE SKIP LOCKED` なので、両方が同時に動いても同じ画像を二重に処理しない
- 自動停止（[ADR 0019](0019-start-lambda-and-idle-stop.md)）と Web 画面からの停止（[ADR 0020](0020-stop-from-web-ui.md)）は、CPU機の indexer が動いていて、インデックス待ち（`thumbnailed`）が残っているあいだは止めない
  - indexer が止まっている（壊れている）ときは待たない。失敗が続く画像は、3回で `failed` になって待ちから外れる
- あわせて、query-embedder は起動してすぐに1回推論しておく（ウォームアップ）。起動後の最初の検索が20秒ほどかかっていたため。終わるまで `/healthz` は ok にしない

## 検討した選択肢

| 案 | 長所 | 短所 |
|---|---|---|
| **CPU機の indexer で、原本は api から（採用）** | iPhone だけで完結する。AWS の権限を持つコンテナが増えない | 処理中は CPU を取り合い、検索が少し遅くなる。CPU機が動く時間が少し延びる（100枚で約20分、約0.09ドル） |
| CPU機の indexer に IMDS を許す | 原本を S3 から直接読める | リモートのコードを実行するコンテナが、写真用バケットの書き込み・削除の権限を持つ |
| 未処理がたまったら GPU機を自動で起動する | 速い | CPU機などに `ec2:RunInstances` が要る。仕組みが大きい（ロードマップの Phase 4） |
| 今のまま（Mac から GPU機） | 変更がない | iPhone だけでは検索できるようにならない |

## 結果・影響

- 写真を上げると、サムネイルの後に CPU機で自動でインデックスが作られる。100枚で20分ほど
- indexer は api を通して、すべての原本（位置情報を含む）を読める。ただし、同じネットワークのほかのコンテナも、もともと api には届いていた。新しく持つのは PostgreSQL と Qdrant の接続情報（GPU機の indexer と同じ）
- CPU機のメモリの使用量が、最大で6GBほど増える
- indexer が原本を受け取るたびに api のアクセスログに残るので、処理中と処理後の30分は自動停止しない
- Phase 2（k3s）でも、CPU ノードに indexer の Deployment を置けば同じ形になる
