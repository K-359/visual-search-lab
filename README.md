# Visual Search Lab

自分の写真ライブラリを自然言語（日本語）で検索できる、セルフホスト型の画像検索システム。

Kubernetes / GPU推論 / ベクトル検索 / AWS / CI/CD / 運用 を、**自分が実際に使い続けるサービス**を題材に学ぶための個人プロジェクトです。

> **現在のステータス: 普段使い中（Phase 1 完了）**。AWS の CPU機で Docker Compose を動かし、iPhone から検索・写真の追加ができる。本番は Compose のまま運用し、Kubernetes は手元のクラスタで学ぶ（[ADR 0022](docs/decisions/0022-keep-compose-learn-kubernetes-locally.md)）

## コンセプト

- iPhoneで撮りためた約3万枚の写真（旅行・食事・書類など）を「京都で食べた抹茶パフェ」「去年の健康診断の書類」のような言葉で探せるようにする
- 画像のEmbeddingは [WeMM-Embedding-2B](https://huggingface.co/tencent/WeMM-Embedding-2B) で生成し、Qdrantで近傍検索する
- GPUは**インデックス作成時だけ**一時的に起動し、検索はCPUで行う。サーバー全体も使う時だけ起動してコストを抑える
- インターネットには公開せず、Tailscaleの閉域網からiPhone / Macでアクセスする。画像もTailscale内のAPIを経由して配信する

## 構成の概要

```
[iPhone / Mac] ──Tailscale──▶ CPU機（Docker Compose・使う時だけ起動）
                                ├─ web (React SPA) / api (FastAPI)
                                ├─ query-embedder (WeMM-Embedding-2B, CPU)
                                ├─ indexer（毎週の追加分, CPU）
                                ├─ Qdrant / PostgreSQL (EBS)
                              GPU機（全件を作り直すときだけ作成→削除）
                                └─ indexer (WeMM-Embedding-2B, GPU)
                              Amazon S3（原本・サムネイル・モデル重み・バックアップ）
```

詳細は [docs/architecture.md](docs/architecture.md) を参照してください。

## リポジトリの構成

| ディレクトリ | 内容 |
|---|---|
| `app/` | Python のサービス（api、thumbnailer、query-embedder、indexer、import-cli）と共通ライブラリ |
| `web/` | React + Vite + TypeScript の画面 |
| `deploy/compose/` | Docker Compose（Mac の開発用と AWS の本番用） |
| `deploy/k8s/` | 手元の Kubernetes（kind）で学ぶためのマニフェスト。本番では使わない |
| `deploy/aws/` | AWS へのリリース・デプロイの手順とスクリプト |
| `experiments/phase0a/` | Phase 0a の検証用スクリプト |

## ドキュメント

| ドキュメント | 内容 |
|---|---|
| [docs/requirements.md](docs/requirements.md) | 機能要件・非機能要件・MVPスコープ |
| [docs/architecture.md](docs/architecture.md) | コンポーネント・データフロー・状態遷移 |
| [docs/tech-stack.md](docs/tech-stack.md) | 技術選定と採用理由 |
| [docs/infrastructure.md](docs/infrastructure.md) | AWS の構成・費用見積もり |
| [docs/security.md](docs/security.md) | セキュリティ方針・全件アップロード前のチェックリスト |
| [docs/evaluation.md](docs/evaluation.md) | 検索品質の評価方針・評価セット |
| [docs/roadmap.md](docs/roadmap.md) | Phase 0〜の開発計画 |
| [docs/setup/aws-account.md](docs/setup/aws-account.md) | AWSアカウントの準備手順 |
| [docs/setup/photo-export.md](docs/setup/photo-export.md) | iPhoneの写真を外付けSSDに書き出す手順 |
| [docs/setup/photo-exclusion.md](docs/setup/photo-exclusion.md) | アップロードしない写真を除外する手順 |
| [docs/setup/local-dev.md](docs/setup/local-dev.md) | Macでの開発（Phase 1のCompose） |
| [docs/setup/phase0b-runbook.md](docs/setup/phase0b-runbook.md) | Phase 0b: EC2での性能計測の手順 |
| [docs/decisions/](docs/decisions/) | 設計判断の記録（ADR） |

## 表記ルール

ドキュメント中の以下のマーカーは情報の確度を表します。

- **[要確認]**: 公式ドキュメントで確認が必要な情報（料金・モデル仕様など変わり得るもの）
- **[推測]**: 実測が必要な見積もり
