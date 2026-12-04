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

### 2026-12-04 GPU機（東京、g4dn.xlarge、WeMM-Embedding-2B）

g6.xlarge（L4）と g5.xlarge（A10G）は東京で空きがない状態が続いたため（Spotの空きのスコア 1/10）、空きのあった g4dn.xlarge（NVIDIA T4 16GB、4 vCPU、$0.71/時）で測った。T4 は bf16 の演算に対応していないので fp16 を使った。合成画像128枚（半分が24MPのHEIC）。

| 長辺 | GPUでの処理（バッチ4 / 8 / 16） | ピーク時のVRAM | 3万枚の見込み（読み込みと並行） |
|---|---|---|---|
| 768px | 4.79 / 4.85 / 4.73 枚/秒 | 4.5〜5.5GB | 約4.3時間 |
| 1024px | 2.53 / 2.51 / 2.43 枚/秒 | 4.8〜6.6GB | 約4.4時間 |
| 1280px | 1.50 / 1.50 / 1.45 枚/秒 | 5.1〜8.0GB | 約5.6時間 |

| 一致度（GPU fp16 と CPU fp32） | cos 最小 | cos 平均 |
|---|---|---|
| クエリ | 1.00000 | 1.00000 |
| 画像 | 0.99993 | 0.99996 |

**分かったこと**
- **GPU（fp16）で作ったベクトルは、CPU（fp32）とほぼ同じ**（cos 0.9999 以上）。CPU機は bf16 で動かすが、bf16 も fp32 と cos 0.998 以上一致するので、組み合わせても問題ない [推測]
- **合格基準（3万枚を2時間以内）には届かない。ボトルネックは GPU ではなく、CPU での画像の読み込み。** 4 vCPU で24MPのHEICを並列に読み込んでも約1.9枚/秒で（`hours_for_30k_overlapped` から逆算）、768px・1024px では GPU が読み込みを待っている。1枚ずつ順に読み込むと約12〜17時間かかる
- バッチの大きさは速さにほとんど影響しない
- 費用は、1024px で3万枚なら約4.4時間 × $0.71 ≒ $3 [推測]
- 計測中、SSM のコマンドが `bench.py` の終了後も「実行中」のまま返らず、`throughput` の JSON（読み込みの速さを含む）を取れなかった。結果の表は、`bench.py` が stderr に出した各設定の値から写した（`results/20261204-2205-g4dn-throughput-fp16.json`）
