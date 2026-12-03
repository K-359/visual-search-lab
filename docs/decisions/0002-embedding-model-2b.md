# 0002. EmbeddingモデルにQwen3-VL-Embedding-2Bを採用する

- ステータス: Superseded by [0017](0017-embedding-model-wemm-2b.md)
- 日付: 2026-10-27（2026-10-29 更新: 8Bとの比較を取りやめて確定）

## コンテキスト

- 検索をCPUで行う方針（[0001](0001-on-demand-gpu-and-cpu-search.md)）
- 8BはBF16で重みが約16GB [要確認] あり、CPU推論はメモリ・遅延の両面で厳しいと想定 [推測]
- 2Bは2048次元（64〜2048で可変）、Apache-2.0、sentence-transformersに公式対応（モデルカードで確認済み）
- Apple Silicon の MacのCPU（fp32）で、2BのクエリEmbedding遅延は p95 239ms（[Phase 0aの結果ログ](../../experiments/phase0a/README.md#結果ログ)）

## 決定

- Qwen3-VL-Embedding-2B を採用する
- 8Bとの比較は行わない。8Bを使うにはGPUでの検索が必要になり、[0001](0001-on-demand-gpu-and-cpu-search.md) の構成と両立しないため、比較しても採用の選択肢にならない
- 品質は個人評価セットでの絶対値（Recall@10など）で判断する

## 検討した選択肢

| 案 | 長所 | 短所 |
|---|---|---|
| **2B（採用）** | CPU推論が実用的な速度。Apple Silicon の Macでも動く | 8Bより品質が低い可能性（MMEB-V2: 2B 73.2 / 8B 77.8。モデルカードより） |
| 8B | 品質が高い可能性 | CPU推論が困難。検索にGPUが必要になる |

## 結果・影響

- 品質が不足した場合は、まず入力解像度・instructionの調整とOCRハイブリッド検索を検討する。8Bの再検討は、それでも不足する場合の最後の手段とし、構成の見直し（[0001](0001-on-demand-gpu-and-cpu-search.md) の置き換え）を伴う
- コレクション名・payloadにモデルIDとリビジョンを記録し、将来のモデル変更時はblue/greenで再インデックスする
