# 0017. EmbeddingモデルをWeMM-Embedding-2Bに変更する

- ステータス: Accepted
- 日付: 2026-12-03
- [0002](0002-embedding-model-2b.md) を置き換える

## コンテキスト

- 2026年8月に、Tencent（WeChat）が WeMM-Embedding（2B・4B・9B）を公開した。2Bは Qwen3.5-2B をもとにしたモデルで、Apache-2.0
- 公開ベンチマーク MMEB-v2 の平均は、WeMM-Embedding-2B が 77.9、今のモデルの Qwen3-VL-Embedding-2B が 73.2（画像 79.6 / 75.0。モデルカードより）。Qwen3-VL-Embedding-8B（77.8）と同程度
- 本番のインデックスはまだ作っていない。いま変えれば作り直しが要らない
- [0002](0002-embedding-model-2b.md) の前提（検索はCPUで行う、[0001](0001-on-demand-gpu-and-cpu-search.md)）は変えない。CPUで実用的な速度で動くことが条件になる

Apple Silicon の Mac で、合成データだけを使って試した（[experiments/phase0a-wemm](../../experiments/phase0a-wemm/README.md)）。

| 項目 | WeMM-Embedding-2B | Qwen3-VL-Embedding-2B |
|---|---|---|
| 日本語 → 英文（16組）、日本語 → 合成画像（15枚） | 16/16、14/15 が1位 | 16/16、14/15 が1位 |
| クエリ遅延（CPU, fp32） | p95 218ms（下の2つの対処をした場合） | p95 232ms |
| 最大RSS（CPU, fp32） | 10.9GB（同上） | 13.3GB |
| 画像処理（MPS, bf16, 長辺512px） | 1.74枚/秒 | 2.05枚/秒 |

## 決定

- Embeddingモデルを **tencent/WeMM-Embedding-2B** に変更する。リビジョンは `bbd6cd4bf52cfc6716f752a2df80b2706720bd95` に固定する
- 次元数は2048のまま。instruction は使わず、モデルカードどおり `encode_query` / `encode_document` を使う
- モデルのリポジトリの Python コードを実行する必要がある（`trust_remote_code=True`）。読んで問題がないことを確かめたリビジョンだけを使い、リビジョンを上げるときは差分を読む
- `transformers==5.2.0`（モデルカードの推奨）に固定する。版によって前処理が変わり、5.2.0 と 5.21 で画像のベクトルが cos 最小 0.95 までずれた。indexer と query-embedder は同じ版で動かす
- CPUで速く動かすため、読み込んだ後に次の2つを行う（`app/src/vsl/embedding.py`）
  - linear attention の畳み込みを、同じ結果になる計算に置き換える。専用ライブラリ（causal-conv1d）はCUDA専用で、ないと transformers がCPUで遅い経路を使い、遅延が約6倍（p95 1.35秒）になった
  - Embedding で使わない `lm_head`（約5億パラメータ）を外す
- 入力する画像の長辺の上限を必ず指定する。既定は1280px（以前のモデルの既定の上限、約131万画素に近い）。前処理の既定の上限は約1,680万画素で、iPhoneの原寸がほぼそのまま入ってしまう。最終的な値は Phase 0b で速度と品質を見て決める

## 検討した選択肢

| 案 | 長所 | 短所 |
|---|---|---|
| **WeMM-Embedding-2B（採用）** | ベンチマークで約5点高い。CPUの遅延とメモリは今と同程度にできる | `trust_remote_code` が必要。CPUでは対処が要る。モデルカードは日本語に触れていない（合成データでは問題なかった） |
| Qwen3-VL-Embedding-2B のまま | 対処が要らない。sentence-transformers に公式対応 | ベンチマークで劣る |
| WeMM-Embedding-4B | さらに約1点高い | CPUでの検索が重くなる。[0001](0001-on-demand-gpu-and-cpu-search.md) と両立しにくい |

## 結果・影響

- コレクション名は `images_wemm2b_v1_maxside1280` になる。Qwen のベクトルとは比べられない
- 合成データでは2つのモデルの差は出ていない。実際の写真での品質は、評価セットで確かめる（[evaluation.md](../evaluation.md)）
- 画像処理は約15%遅い。Macでの除外候補の洗い出し（長辺512px）は、以前の約5時間から約6時間になる見込み [推測]
- 除外候補の洗い出しを新しいモデルでやり直す。それまでの除外リストは捨てずに残し、新しく見つかった候補を上乗せする（本人のチェックはモデルに関係なく有効なため）
- EC2のCPU・GPUでの速度は Phase 0b で測る
