# Phase 0b: EC2での性能計測

手順は [docs/setup/phase0b-runbook.md](../../docs/setup/phase0b-runbook.md)。実際の写真は使わない。

| ファイル | 内容 |
|---|---|
| `bench.py` | 計測スクリプト（1ファイルで完結。前処理は app と同じ。`app/tests/test_bench.py` で確認） |
| `run_remote.sh` | SSM Run Command で EC2 の `bench.py` を実行し、結果を `results/` に保存する |
| `results/` | 計測結果（JSON） |

## 結果ログ

### 2026-11-24 Mac（Apple Silicon、24GB）での試し（手順の確認用）

合成画像8枚（24MP・12MPのHEICと、スクリーンショット大のJPEG）。

| 項目 | 結果 |
|---|---|
| Embedding（MPS、BF16、長辺の上限なし＝約131万画素） | 0.25枚/秒（3万枚で約34時間） |
| Embedding（MPS、BF16、長辺1024px） | 0.44枚/秒 |
| 画像の読み込み（1スレッド / 10スレッド） | 2.4枚/秒 / 9.6枚/秒 |
| クエリの遅延（CPU、FP32、4スレッド） | p50 199ms / p95 267ms、メモリ 8.5GB |
| MPS（BF16）とCPU（FP32）の一致度 | クエリ cos 最小 0.9996、画像 cos 最小 0.9991 |

- 画像の読み込み（HEICのデコード）は1スレッドだと遅い。GPU機（4 vCPU）では、読み込みが Embedding より遅くなる可能性がある。`throughput` の `decode` と `hours_for_30k_*` で確かめる
- 合成画像は実際の写真よりファイルが大きい（24MPで9〜12MB）。デコードの時間は長めに出る [推測]
