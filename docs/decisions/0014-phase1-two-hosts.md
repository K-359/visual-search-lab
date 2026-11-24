# 0014. Phase 1はCPU機と使い捨てGPU機の2台で動かす

- ステータス: Accepted
- 日付: 2026-11-24

## コンテキスト

- 設計書ではPhase 1を「Docker Composeで同等の構成を1台で動かす」としていたが、`indexer` はGPUを使い、検索はCPUで行う（[0001](0001-on-demand-gpu-and-cpu-search.md)）ため、1台では両立しない
- 未決定だった `thumbnailer` の置き場所と、最初の約3.4万枚のサムネイル生成の場所も、Phase 1の実装前に決める必要がある

## 決定

- Phase 1は、**CPUのEC2**（web、api、query-embedder、thumbnailer、PostgreSQL、QdrantをComposeで動かす）と、**取り込み時だけ起動する使い捨てのGPUのEC2**（indexer）の2台で動かす
- indexerは、Tailscale経由でCPU機のPostgreSQL・Qdrantにつなぐ。原本はS3から取得する
- `thumbnailer` は `api` とは別のコンテナにし、PostgreSQLのキューから処理を取る
- 最初の約3.4万枚のサムネイル・プレビューも、AWS側の `thumbnailer` で作る（iOSからのアップロードと同じ経路にし、処理を1か所にまとめる）

## 検討した選択肢

| 案 | 長所 | 短所 |
|---|---|---|
| **CPU機＋使い捨てGPU機（採用）** | Phase 2のk3s構成と同じ形で、移行しやすい。GPU料金は取り込み時だけ | 2台分の設定と、ホストをまたぐ接続が必要 |
| GPU機1台にすべて | 最も単純 | 検索で使っている間もGPU料金がかかる |
| thumbnailerを `api` 内のワーカーにする | コンテナが減る | k3s移行時に分け直すことになる。`api` が重くなる |
| 初回のサムネイルをMacの `import-cli` で作る | AWS側の処理時間が減る | サムネイル生成の処理がMacとAWSの2か所に分かれる |

## 結果・影響

- CPU機のインスタンスタイプは、Phase 0bの実測で決める（Phase 1から使う）
- 初回の取り込みでは、サムネイル生成に数時間かかる見込み [推測]。サムネイルができた写真から一覧に表示される
- 2台の間の通信はTailscaleで行い、セキュリティグループのインバウンドは開けない
