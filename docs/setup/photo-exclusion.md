# アップロードしない写真を除外する手順

対象: [書き出し](photo-export.md)が終わった状態。方針は [security.md](../security.md) と [ADR 0013](../decisions/0013-exclusion-and-purge.md) を参照。

**すべてMacの中で完結し、写真は外に出ない。** 最初のアップロードより前に行う。写真を確認するのは本人だけで、AIエージェントには見せない。

## 流れ

| # | 作業 | 所要時間の目安 |
|---|---|---|
| 1 | 全件のEmbeddingを作る | 約9時間（長辺512px）[推測] |
| 2 | 全件をOCRにかける | 約3時間 [推測] |
| 3 | 候補をブラウザで確認し、チェックを付ける | 候補の数による |
| 4 | 追加の語で探す | 必要なだけ |

所要時間は、Apple Silicon の Mac（24GB）で合成画像を処理したときの実測からの推計（[結果ログ](../../experiments/phase0a/README.md#結果ログ)）。実際の写真では変わる可能性がある。

## 1. 全件のEmbeddingを作る

候補の洗い出しには長辺512pxで十分と考え、まず1晩で終わる設定で作る [推測]。文字は手順2のOCRで補う。

```bash
cd experiments/phase0a
caffeinate -dis uv run python embed_images.py /Volumes/VSL/iphone-export --out /Volumes/VSL/runs/2b-512 --max-side 512
```

- **出力先は必ずSSDにする**。確認画面が書類の縮小画像を出力先に保存するため
- 電源につないでおく。止まっても、同じコマンドを再実行すれば続きから処理する

## 2. 全件をOCRにかける

```bash
caffeinate -dis uv run python ocr_scan.py /Volumes/VSL/runs/2b-512
```

- 「個人番号」「パスワード」などの語と、検査用数字が合う12桁の番号・16桁のカード番号を探す
- 読み取った文字列は保存せず、当たった語と番号の種類だけを記録する
- 探す語を追加するときは `--extra-keyword 語` を付け、`ocr.jsonl` を消して再実行する

## 3. 候補を確認する

```bash
uv run python review_exclusions.py /Volumes/VSL/runs/2b-512 --list /Volumes/VSL/exclude/exclude.jsonl
```

表示されたURLをブラウザで開く。サーバーはこのMacの中だけで動く。チェックはその都度保存され、終了は `Ctrl-C`。

1. **OCRの候補**はページの先頭に並ぶ。「OCR候補の未確認」が0枚になるまで確認する
2. 続きは検索のスコアが高い順に並ぶ。「最後の該当以降」が**100枚程度**になったら終了の目安（結果を見て調整する）
3. 除外する写真にチェックを付け、ページの下の「このページを確認済みにして次へ」を押す
4. 「チェックした写真に似たものを見る」で、同じカードを撮った別の写真などを探す
5. 写真をクリックすると拡大して確認できる

## 4. 追加の語で探す

検索語は自分だけが決めればよく、リポジトリにも残らない。

```bash
uv run python review_exclusions.py /Volumes/VSL/runs/2b-512 --list /Volumes/VSL/exclude/exclude.jsonl --extra-query 探したい語
```

## 除外リストの中身

`exclude.jsonl` の1行が1枚で、`import-cli` はこのSHA-256の写真を送らない。

| `reason` | 意味 |
|---|---|
| `manual` | 本人がチェックした写真 |
| `same_photo` | チェックした写真と同じ番号の、編集後のコピーなど（`IMG_E1234` など） |
| `unprocessed` | 読み込めず、確認できなかった画像。確認できないので除外しておく |

## この方法の限界

- 検索もOCRも漏れがあるので、該当する写真がすべて見つかるとは限らない。確認の枚数を増やすほど漏れは減る
- SHA-256は完全に同じファイルにしか一致しない。同じ番号でない再保存やスクリーンショットは別の写真として扱うので、「似たものを見る」で探す
- Live Photosの動画部分はこの確認の対象外。動画はアップロードしないので影響はないが、動画を扱うようになったら見直す
- 上げた後に見つかった場合は、[完全削除](../security.md#7-上げた後に見つかった場合)で対応する
