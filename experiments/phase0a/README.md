# Phase 0a: Mac上でのモデル検証

Qwen3-VL-Embedding の品質と速度を、Apple Silicon の Mac上で検証するための**使い捨てスクリプト**です。
本番コードではありません。ここで固まった前処理・instruction は、後で共通ライブラリ `embedding` に移植します。

計画は [docs/roadmap.md](../../docs/roadmap.md)、評価方針は [docs/evaluation.md](../../docs/evaluation.md) を参照してください。

## セットアップ

```bash
cd experiments/phase0a
uv sync
```

初回実行時にHugging Faceからモデルをダウンロードします（2Bで約4GB）。

## スクリプト

| スクリプト | 用途 |
|---|---|
| `embed_images.py` | フォルダ内の画像をEmbedding化して `runs/<name>/` に保存。中断しても再実行で続きから処理 |
| `search.py` | 日本語クエリで検索。クエリ省略で対話モード、`--html` で結果をサムネイル付きHTMLに出力 |
| `evaluate.py` | 評価セット（JSONL）で Recall@k / MRR@10 をカテゴリ別に集計 |
| `bench_query.py` | クエリEmbeddingの遅延・メモリ測定と、device/dtype間の一致度確認 |
| `inventory.py` | 書き出したフォルダの件数・サイズを拡張子別に集計（画像は開かない）。iPhoneの写真アプリの件数との照合用 |
| `make_samples.py` | 動作確認用の合成画像と評価セットを生成 |
| `common.py` | 前処理（EXIF回転補正・HEIC・縮小）、instruction、モデル読み込み |

## 使い方

```bash
# 書き出した件数を確認
uv run python inventory.py /Volumes/VSL/iphone-export

# 写真を Embedding 化（長辺1024pxに縮小）
uv run python embed_images.py /Volumes/VSL/iphone-export --out runs/2b-1024 --max-side 1024

# 検索（対話モード）
uv run python search.py runs/2b-1024

# 評価
uv run python evaluate.py runs/2b-1024 eval/queries.jsonl
```

`data/`（画像）、`runs/`（Embedding・サムネイル）、`eval/`（評価セット）は個人データを含むため、gitの管理対象外です。

## 結果ログ

### 2026-10-28 スモークテスト（Mac 24GB、合成画像6枚）

| 項目 | 結果 | 備考 |
|---|---|---|
| モデル | Qwen/Qwen3-VL-Embedding-2B | 2048次元、sentence-transformers 6.2 / transformers 5.21 / torch 2.14 |
| 読み込み | 約5秒（MPS, bf16） | ダウンロード済みの場合 |
| 画像処理（MPS, bf16） | 動作確認のみ | 6枚では初回のウォームアップが支配的なため、スループットは未計測 |
| クエリ遅延（CPU, fp32） | p50 185ms / p95 239ms | 最大RSS 13.2GB（読み込み時のピークを含む） |
| クエリ遅延（CPU, bf16） | p50 653ms / p95 737ms | 最大RSS 3.4GB。Apple Silicon のCPUではbf16の方が遅い |
| CPU(fp32) と MPS(bf16) の一致度 | cos 最小 0.9977 / 平均 0.9999 | 合格基準 0.99 を満たす（EC2のGPU/CPUでの確認はPhase 0b） |
| 合成画像での検索 | 6クエリ中5件が1位、全件が5位以内 | 合成画像なので品質評価としての意味はない。動作確認のみ |

**分かったこと**
- 2BのクエリEmbeddingは、Apple Silicon のCPUで十分速い。EC2のCPUはApple Siliconより遅いと想定されるため、Phase 0bで実測する
- CPUでfp32にすると、メモリ使用量が10GB超になる。CPUノードはメモリ16GBクラスが必要になる可能性がある。bf16はメモリが小さいが、CPUのbf16演算性能（Graviton系やIntel AMX）次第で速度が変わる
- モデルカードの参考実装（`scripts/qwen3_vl_embedding.py`）の `MAX_PIXELS` は約184万画素、sentence-transformers の設定（`preprocessor_config.json`）は約131万画素で、値が異なる。本プロジェクトでは**自前で長辺を縮小してから入力**するため、どちらの経路でも同じ入力になるようにしている
