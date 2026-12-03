# WeMM-Embedding-2B の試用（Apple Silicon の Mac）

[WeMM-Embedding-2B](https://huggingface.co/tencent/WeMM-Embedding-2B) を今のモデル（Qwen3-VL-Embedding-2B）と比べるための**使い捨てスクリプト**です。**個人の写真は使いません。** 画像はすべて `trial.py` が描く合成画像と、`experiments/phase0a/data/samples` の合成画像です。

モデルカードが `transformers==5.2.0` を推奨しているため、`experiments/phase0a`（transformers 5.21）とは別の環境にしています。

## 使い方

```bash
cd experiments/phase0a-wemm
uv sync
uv run python trial.py wemm latency       # CPU fp32 のクエリ遅延
uv run python trial.py wemm throughput    # MPS bf16、長辺512pxの画像処理速度
uv run python trial.py wemm retrieval --compare

# 同じ条件で Qwen を測る（phase0a の環境で実行）
cd ../phase0a && uv run python ../phase0a-wemm/trial.py qwen latency
```

## モデル

| 項目 | 内容 |
|---|---|
| リビジョン | `bbd6cd4bf52cfc6716f752a2df80b2706720bd95`（2026-09-03）。`trial.py` で固定 |
| ライセンス | Apache-2.0 |
| パラメータ数 | 2.72B（実測）。うち `lm_head` の0.51BはEmbeddingに使わない |
| 重み | `model.safetensors` 5.4GB（bf16） |
| `trust_remote_code` | 必要。`modeling_wemm_embedding.py`（Qwen3.5のモデルを継承し、最後のトークンを取り出して正規化するだけ）と `modeling_st_wemm.py`（sentence-transformers用の前処理）の2つ。どちらもネットワークやファイルには触れないことを読んで確認した |
| instruction | なし（`encode_query` / `encode_document` を使う） |

## 結果ログ

### 2026-12-03（Mac 24GB、合成データ）

| 項目 | WeMM-Embedding-2B | Qwen3-VL-Embedding-2B |
|---|---|---|
| クエリ遅延（CPU, fp32） | p50 229ms / p95 278ms（畳み込みを置き換えた場合）<br>p50 1,300ms / p95 1,348ms（transformers のまま） | p50 179ms / p95 232ms |
| 最大RSS（CPU, fp32） | 16.2GB | 13.3GB |
| 画像処理（MPS, bf16, 長辺512px, バッチ4） | 1.74枚/秒（3万枚で約4.8時間） | 2.05枚/秒（約4.1時間） |
| MPSメモリ | 6.0GB | 5.0GB |
| 日本語 → 英文（16組） | 16件すべて1位 | 16件すべて1位 |
| 日本語 → 合成画像（15枚） | 14件が1位。カレーの絵が5位 | 14件が1位。カレーの絵が2位 |
| CPU fp32 と MPS bf16 の一致度 | cos 最小 0.9969 / 平均 0.9998 | cos 最小 0.9980 / 平均 0.9998 |

画像処理の速度は、縮小済みの画像を渡して測った。HEICの読み込みと縮小の時間を含まないので、[phase0a の結果](../phase0a/README.md#結果ログ)（0.937枚/秒）とは直接比べられない。

**分かったこと**
- **日本語で検索できる。** モデルカードの対応言語は中国語と英語だけだが、日本語のクエリを英文や書類の画像（健康診断、請求書、契約書、免許証など）に正しく結びつけた。ただし合成データは易しく、2つのモデルの差は出ていない。品質の差は、実際の写真の評価セットでしか分からない
- **CPUでは、そのままだと約6倍遅い。** 原因はモデルではなく実装にある。Qwen3.5 の linear attention にある深さ方向の畳み込み（カーネル幅4）を、専用ライブラリ（causal-conv1d、CUDA専用）がないと transformers が `nn.Conv1d(groups=チャネル数)` で計算し、CPUでは遅い経路になる（プロファイルで処理時間の約7割）。ずらして掛けて足す計算に置き換えると出力は一致し（cos 1.000000）、遅延はQwenに近くなった。`trial.py` の `fast_causal_conv1d`。本番で使うなら同じ置き換えが必要
- **transformers のバージョンで出力が変わる。** 5.2.0 と 5.21 で、画像のベクトルが cos 最小 0.950、クエリは 0.991 までずれた。速度は変わらなかった。indexer と query-embedder は同じバージョンに固定する必要がある
- メモリはQwenより約3GB多い。使わない `lm_head`（fp32で約2GB）を外せば減らせる見込み [推測]
- MPSでは、畳み込みの置き換えの有無で速度はほぼ変わらない（1.74 / 1.79枚/秒）
