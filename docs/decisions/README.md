# Architecture Decision Records (ADR)

重要な設計判断を記録します。一度決めたADRは書き換えず、変更する場合は新しいADRを作って古いものを「Superseded」にします。

## ステータス

- **Proposed**: 提案中。検証結果を待っている
- **Accepted**: 決定済み
- **Superseded by NNNN**: 別のADRで置き換えられた

## 一覧

| No. | タイトル | ステータス |
|---|---|---|
| [0001](0001-on-demand-gpu-and-cpu-search.md) | GPUはインデックス作成時のみ使い、検索はCPUで行う | Accepted |
| [0002](0002-embedding-model-2b.md) | EmbeddingモデルにQwen3-VL-Embedding-2Bを採用する | Superseded by 0017 |
| [0003](0003-postgresql-for-metadata-and-queue.md) | メタデータとジョブキューにPostgreSQLを使う | Accepted |
| [0004](0004-tailscale-and-on-demand-start.md) | Tailscaleの閉域網でアクセスし、Lambdaで起動する | Accepted |
| [0005](0005-frontend-react-spa.md) | フロントエンドはReact + Vite + TypeScriptのSPAにする | Accepted |
| [0006](0006-initial-import-via-image-capture.md) | 初回取り込みはイメージキャプチャ経由でCLIから行う | Accepted |
| [0007](0007-staged-rollout.md) | Phase 0 → Docker Compose → k3s の段階的に導入する | Superseded by 0022 |
| [0008](0008-evaluation-with-personal-photos.md) | 検索品質は個人の写真ライブラリで評価する | Accepted |
| [0009](0009-container-registry-ecr.md) | コンテナレジストリにAmazon ECRを使う | Accepted |
| [0010](0010-iac-terraform.md) | IaCにTerraformを使う | Accepted |
| [0011](0011-private-image-delivery.md) | 画像はAPI経由で配信し、S3のオブジェクト操作をVPC内に限定する | Accepted |
| [0012](0012-photo-upload-scope-and-gate.md) | アップロードする写真の範囲と、全件アップロードの条件を定める | Accepted |
| [0013](0013-exclusion-and-purge.md) | 除外はローカルの確認で行い、上げた後の削除手段を用意する | Accepted |
| [0014](0014-phase1-two-hosts.md) | Phase 1はCPU機と使い捨てGPU機の2台で動かす | Accepted |
| [0015](0015-container-imds-access.md) | IMDSに届くコンテナを通信制限で絞る | Accepted |
| [0016](0016-aws-resource-tagging.md) | AWSリソースにタグ project=visual-search-lab を付ける | Accepted |
| [0017](0017-embedding-model-wemm-2b.md) | EmbeddingモデルをWeMM-Embedding-2Bに変更する | Accepted |
| [0018](0018-backup-postgres-only.md) | PostgreSQL だけを写真用バケットにバックアップし、Qdrant は作り直す | Accepted |
| [0019](0019-start-lambda-and-idle-stop.md) | 起動は秘密のトークン付きの Lambda の関数 URL で受け、停止は CPU機が自分で判断する | Accepted |
| [0020](0020-stop-from-web-ui.md) | Web 画面から CPU機を止めるときは、API が目印のファイルを置き、CPU機が判断して止まる | Accepted |
| [0021](0021-cpu-indexer-for-weekly-uploads.md) | 毎週の追加分は CPU機の indexer で処理し、原本は api から受け取る | Accepted |
| [0022](0022-keep-compose-learn-kubernetes-locally.md) | 本番は Docker Compose のまま運用し、Kubernetes は手元で学ぶ | Superseded by 0023 |
| [0023](0023-end-kubernetes-learning.md) | このプロジェクトでの Kubernetes の学習を終え、本番は Docker Compose で続ける | Accepted |
| [0024](0024-search-by-place.md) | 場所で探すときは、座標を CPU機の中で都道府県・国に変え、クエリの地名に合う写真を上に並べる | Accepted |
| [0025](0025-people.md) | ピープルは、CPU機の中で顔を見つけてベクトルにし、まとめた顔に本人が名前を付ける | Accepted（一部を 0026・0027 で変更） |
| [0026](0026-faces-worker-without-aws.md) | faces ワーカーは AWS の権限を持たず、顔の切り抜きは保存せずに api が作る | Accepted |
| [0027](0027-select-person-to-filter.md) | 検索では、人は言葉から読まず、選んで絞る | Accepted |
| [0028](0028-cover-photo-by-looks.md) | ピープルの代表写真は、写りの良さで自動で選び、本人が変えられるようにする | Accepted |

## テンプレート

```markdown
# NNNN. タイトル

- ステータス: Proposed / Accepted / Superseded by NNNN
- 日付: YYYY-MM-DD

## コンテキスト
なぜこの判断が必要か。制約や前提。

## 決定
何を決めたか。

## 検討した選択肢
| 案 | 長所 | 短所 |

## 結果・影響
この判断によって何が起きるか。トレードオフ、今後の課題。
```
