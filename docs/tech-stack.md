# 技術選定

ステータス: ドラフト。「確定」はADRで決定済み、「仮」はPhase 0以降の検証で確定する。

## 選定の観点

実装の簡潔さ / 学習価値 / 運用負荷 / AWS利用料金 / 将来の拡張性。
**学習価値が高い構成**と**単に複雑なだけの構成**を区別し、後者は採用しない。

## 一覧

| 領域 | 採用 | 状態 | 理由・備考 | ADR |
|---|---|---|---|---|
| Embeddingモデル | WeMM-Embedding-2B | 確定 | 2048次元（64〜2048で可変, MRL）、Apache-2.0。MMEB-v2 で Qwen3-VL-Embedding-2B より約5点高い。`trust_remote_code` が必要で、transformers 5.2.0 に固定する。CPUでは畳み込みの置き換えが必要（[experiments/phase0a-wemm](../experiments/phase0a-wemm/README.md)） | [0017](decisions/0017-embedding-model-wemm-2b.md)（[0002](decisions/0002-embedding-model-2b.md) を置き換え） |
| 推論実装 | sentence-transformers（PyTorch） | 仮 | モデルカードで公式にサポートされている。vLLM・ONNX等の最適化は必要になってから | ― |
| バックエンド | FastAPI（Python） | 確定 | 推論コードと言語を揃えられる | ― |
| フロントエンド | React + Vite + TypeScript（SPA, PWA） | 確定 | 画像グリッド・一括アップロードを作りやすい。静的配信でk8s上もシンプル。SSRは不要なのでNext.jsは過剰 | [0005](decisions/0005-frontend-react-spa.md) |
| ベクトルDB | Qdrant | 確定 | エイリアスによるblue/green再インデックス、payloadフィルタ、スナップショット | ― |
| メタデータDB・ジョブキュー | PostgreSQL | 確定 | 状態管理・重複判定に向く。`SKIP LOCKED` でキューを兼ねRedis不要。StatefulSet・バックアップの学習価値 | [0003](decisions/0003-postgresql-for-metadata-and-queue.md) |
| 画像ストレージ | Amazon S3 | 確定 | 原本の正。パブリックアクセス完全ブロック、API経由で配信し、オブジェクト操作はVPC内に限定 | [0011](decisions/0011-private-image-delivery.md) |
| ブロックストレージ | Amazon EBS（gp3） | 確定 | PostgreSQL・QdrantのPVC | ― |
| コンテナ | Docker（マルチアーキテクチャビルド） | 確定 | 開発機はarm64（Apple Silicon の Mac）、GPUノードはamd64のため最初からマルチアーキテクチャが必要 | ― |
| 本番・ローカル環境 | Docker Compose | 確定 | Mac の開発と AWS の本番の両方で使う | [0007](decisions/0007-staged-rollout.md) |
| オーケストレーション | なし（Docker Compose） | 確定 | 本番は CPU機1台を起動・停止して使うので、k3s を生かす場面が少ない | [0022](decisions/0022-keep-compose-learn-kubernetes-locally.md)、[0023](decisions/0023-end-kubernetes-learning.md) |
| 閉域網 | Tailscale | 確定 | 公開不要でiPhone・Macから安全にアクセスできる。費用もほぼかからない | [0004](decisions/0004-tailscale-and-on-demand-start.md) |
| 起動 | iOSショートカット → AWS Lambda（EC2 Start） | 確定 | 停止中はTailscale上でもオフラインのため、閉域網の外に起動手段が必要 | [0004](decisions/0004-tailscale-and-on-demand-start.md) |
| クラウド | AWS（東京リージョン） | 仮 | 個人写真を国内に置く。GPUのSpot在庫は要確認 | ― |
| CI/CD | GitHub Actions | 確定 | テストと web のビルドだけ。イメージのビルドとデプロイは手元のスクリプトで行う | ― |
| GitOps | Argo CD | 将来 | Phase 4以降 | ― |
| IaC | Terraform | 確定 | 情報量が多く学習の汎用性が高い。必要ならOpenTofuへ移行可能 | [0010](decisions/0010-iac-terraform.md) |
| コンテナレジストリ | Amazon ECR | 確定 | 数GBのMLイメージを同じリージョンのEC2へ速くpullできる | [0009](decisions/0009-container-registry-ecr.md) |
| 監視 | 未決定 | 未決定 | 未議論 | ― |

## 採用しなかった案

| 案 | 理由 |
|---|---|
| 8B（比較評価を含む） | CPU推論が重く検索にGPUが必要になるため、比較しても採用の選択肢にならない |
| GPUインスタンスの常時稼働 | 個人利用の頻度に対して費用が見合わない |
| g4dn（T4）を主力GPUにする | T4はBF16に非対応と認識しており [要確認]、L4（g6）を第一候補とする |
| SQLite | 複数Podからの書き込みに向かず、k8sとの相性が悪い |
| Qdrantのpayloadのみでメタデータ管理 | 未処理状態や取り込み履歴を管理しにくく、派生データを正にしてしまう |
| Redis / SQS 等のキュー | PostgreSQLで十分。コンポーネントを増やさない |
| Next.js | SSRサーバーが不要で過剰 |
| FastAPI + HTMX | 画像の多いUI・一括アップロードで操作性に限界 |
| インターネット公開＋認証 | 個人写真を扱うにはリスクと手間が大きい |
| 署名付きURLでの画像配信 | URLが漏れると期限内は誰でも取得でき、通信がTailscaleを通らない |
| クライアント側暗号化 | 検索のためにEC2で復号するので、効果が小さい割に複雑になる |
| GHCR | privateイメージの無料枠が小さく、数GBのMLイメージに向かない [要確認] |
| 公開データセットでの評価 | 実際の検索対象（個人の旅行・食事・書類写真）と分布が異なるため。個人データで評価する |
