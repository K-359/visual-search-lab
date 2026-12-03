# Phase 0a: Mac上でのモデル検証

Embeddingモデルの品質と速度を Apple Silicon の Mac 上で検証し、除外候補を洗い出すための**使い捨てスクリプト**です。
本番コードではありません。前処理とモデルの読み込みは、共通ライブラリ `app/src/vsl/embedding.py` と揃えています。

モデルの既定は WeMM-Embedding-2B です（2026-12-03 に Qwen3-VL-Embedding-2B から変更。[ADR 0017](../../docs/decisions/0017-embedding-model-wemm-2b.md)）。`--model 2b` で以前のモデルも使えます。下の結果ログの多くは以前のモデルで測ったものです。WeMM との比較は [phase0a-wemm](../phase0a-wemm/README.md) を参照してください。

計画は [docs/roadmap.md](../../docs/roadmap.md)、評価方針は [docs/evaluation.md](../../docs/evaluation.md) を参照してください。

## セットアップ

```bash
cd experiments/phase0a
uv sync
```

初回実行時にHugging Faceからモデルをダウンロードします（WeMM-Embedding-2Bで約5.4GB）。

## スクリプト

| スクリプト | 用途 |
|---|---|
| `scan_exclusions.sh` | 除外候補の洗い出し（Embedding → OCR）をまとめて実行。`Ctrl-C` で止めても、再実行で続きから処理 |
| `embed_images.py` | フォルダ内の画像をEmbedding化して `runs/<name>/` に保存。中断しても再実行で続きから処理 |
| `search.py` | 日本語クエリで検索。クエリ省略で対話モード、`--html` で結果をサムネイル付きHTMLに出力（対話モードでは検索ごとに更新） |
| `evaluate.py` | 評価セット（JSONL）で Recall@k / MRR@10 をカテゴリ別に集計 |
| `bench_query.py` | クエリEmbeddingの遅延・メモリ測定と、device/dtype間の一致度確認 |
| `inventory.py` | 書き出したフォルダの件数・サイズを拡張子別に集計（画像は開かない）。iPhoneの写真アプリの件数との照合用 |
| `ocr_scan.py` | Mac内蔵のOCRで機密情報らしい語や番号を探す。読み取った文字列は保存しない |
| `review_exclusions.py` | 除外候補をブラウザで確認し、除外リストに保存する（[手順](../../docs/setup/photo-exclusion.md)） |
| `make_samples.py` | 動作確認用の合成画像と評価セットを生成 |
| `common.py` | 前処理（EXIF回転補正・HEIC・縮小）、モデル読み込み、クエリ・画像のEmbedding |

## 使い方

```bash
# 書き出した件数を確認
uv run python inventory.py /Volumes/VSL/iphone-export

# 写真を Embedding 化（長辺512pxに縮小。出力先は暗号化したSSDにする）
uv run python embed_images.py /Volumes/VSL/iphone-export --out /Volumes/VSL/runs/wemm-512 --max-side 512

# 検索（対話モード）。HTMLをブラウザで開き、検索するたびに再読み込みすると写真で確認できる
uv run python search.py /Volumes/VSL/runs/wemm-512 --html /Volumes/VSL/search.html

# 評価
uv run python evaluate.py /Volumes/VSL/runs/wemm-512 eval/queries.jsonl
```

`data/`（画像）、`runs/`（Embedding・サムネイル）、`eval/`（評価セット）は個人データを含むため、gitの管理対象外です。実際の写真を処理するときは、`--out` を暗号化したSSDにしてください。

## 結果ログ

### 2026-10-31 処理速度（Mac 24GB、MPS、bf16、合成画像）

4032×3024pxのHEICを合成して測定した。1024px・バッチ4は48枚、それ以外は16枚。実際の写真では変わる可能性がある。

| 長辺 | バッチ | 枚/秒 | 3万枚の推計 | MPSメモリ |
|---|---|---|---|---|
| 1024px | 1 | 0.235 | 約35時間 | 4.9GB |
| 1024px | 4 | 0.242 | 約34時間 | 6.0GB |
| 1024px | 8 | 0.264 | 約32時間 | 7.1GB |
| 768px | 4 | 0.433 | 約19時間 | 6.0GB |
| 512px | 4 | 0.937 | 約9時間 | 5.0GB |

OCR（`ocr_scan.py`、Vision）は2.75枚/秒で、3万枚で約3時間。

**分かったこと**
- 当初の「一晩程度」という見積もりは、長辺1024pxでは外れた。バッチを増やしてもほとんど速くならず、解像度の影響が大きい
- 目標の「GPUで3万枚を2時間以内」との差が大きく、本番のインデックスにGPUを使う理由が実測で裏付けられた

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
