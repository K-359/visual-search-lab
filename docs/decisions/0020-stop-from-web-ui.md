# 0020. Web 画面から CPU機を止めるときは、API が目印のファイルを置き、CPU機が判断して止まる

- ステータス: Accepted
- 日付: 2026-12-07

## コンテキスト

- [ADR 0019](0019-start-lambda-and-idle-stop.md) で、CPU機は30分使われなければ自分で止まるようにした。使い終わってすぐ止めたいときは、Mac の CLI か AWS コンソールが要る
- iPhone で使い終わったら、その場で Web 画面から止めたい
- API のコンテナは CPU機の OS を操作できない。IMDS には届くので、IAM で `ec2:StopInstances` を許せば止められる

## 決定

- API に `POST /api/system/stop` を足す。API は、CPU機の `/run/vsl-control`（コンテナの中では `/control`）に目印のファイル `stop-requested` を置き、結果のファイル `result` を最大10秒待って返す
- CPU機の systemd の path ユニット（`vsl-stop-request.path`）が目印に気づき、`vsl-idle-stop --requested` を動かす
  - 「起動から30分」「API へのアクセス」「未処理のサムネイル」は見ない（止めてほしいと頼まれているため。サムネイルは次の起動で続きから作る）
  - **GPU機がオンライン、バックアップ中、`/run/vsl-keep-awake` があるときは止めない**。理由を `result` に書き、Web 画面に出す
  - 止めるときは `result` に書いてから数秒待ち、`shutdown -h now` で止める
- `/run/vsl-control` は tmpfs で、再起動すると消える。systemd-tmpfiles で起動のたびに、API のユーザー（10001）だけが書ける形で作る
- Web 画面の「状況」のタブに「サーバーを停止」のボタンを置き、押す前に確かめる
- `CONTROL_DIR` を設定していない環境（Mac での開発）では、API は 503 を返す

## 検討した選択肢

| 案 | 長所 | 短所 |
|---|---|---|
| **目印のファイルを置き、CPU機が判断する（採用）** | IAM を変えない。GPU機の処理中などを、自動停止と同じ判断で避けられる | CPU機側に仕組み（path ユニット）が1つ増える |
| API に `ec2:StopInstances` を許す | 仕組みが少ない | CPU機のロールの権限が増える。GPU機の処理中かどうかを API が調べる必要がある |
| 起動用の Lambda に停止も足す | iPhone のショートカットからも止められる | 閉域網の外の入口でできることが増える（ADR 0019 で起動だけに絞った） |

## 結果・影響

- API が乗っ取られると、CPU機を止められる。ただし、できるのは止めることだけで、データは失われない（止まっても、キューは次の起動で続きから処理される）
- API のコンテナが書けるホストの場所が `/run/vsl-control` だけ増える。中に置くのは目印と結果だけ
- Phase 2（k3s）では、目印の置き場所（hostPath など）を置き換える
