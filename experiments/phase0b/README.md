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

### 2026-12-04 CPU機の候補（東京、WeMM-Embedding-2B）

m7g.xlarge（Graviton3、arm64）と m7i.xlarge（Intel、x86_64）。どちらも 4 vCPU・16GB、Ubuntu 24.04、torch 2.15.0 / transformers 5.2.0 / sentence-transformers 6.3.0。クエリは日本語30件 × 3周。結果の JSON は `results/` にある。

| 項目 | m7g.xlarge | m7i.xlarge |
|---|---|---|
| 料金（オンデマンド） | $0.2108/時 | $0.2604/時 |
| torch のスレッド数 | 4 | 2（4 vCPU は2コア×ハイパースレッド） |
| クエリ遅延（fp32） | p50 519ms / p95 539ms | p50 696ms / p95 807ms |
| クエリ遅延（bf16） | p50 292ms / p95 307ms | p50 263ms / p95 271ms |
| 最大RSS（fp32 / bf16） | 14.5GB / 3.9GB | 14.6GB / 3.8GB |
| bf16 と fp32 の一致度（クエリ） | cos 最小 0.99987 | cos 最小 0.99985 |
| bf16 と fp32 の一致度（画像） | cos 最小 0.99864 | cos 最小 0.99867 |

**分かったこと**
- どちらも合格基準（p95 2秒以内）を大きく下回った
- **bf16 の方が速く、メモリは約4分の1。** 一致度も cos 0.998 以上で、fp32 との差は小さい。Graviton3 と Intel（AMX）は bf16 の演算に対応している。Apple Silicon の Mac の CPU では bf16 の方が遅かったので、Mac とは逆の結果
- fp32 は読み込み時のピークが14.5GBで、16GBの機械では余裕がない。同じ機械で PostgreSQL・Qdrant なども動かすので、CPU機では bf16 を使う
- 画像を CPU で処理する一致度の計測は、m7i が約10分、m7g が約40分かかった。インデックス作成は GPU で行うので、本番には影響しない
- `run_remote.sh` は、SSM がスクリプトを `sh`（dash）で実行するため、`set -o pipefail` で止まっていた。`set -eu` に直した
