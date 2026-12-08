# ロードマップ

ステータス: ドラフト。各Phaseの完了条件を満たしてから次へ進む。

## Phase 0: モデル検証（k8sなし）

最初のマイルストーン: **自分の写真を日本語で検索できる手応えを得る**。

**期限**: 無料プランの終了とクレジット（$200）の失効は **2027-02-01**（2026-10-29にコンソールで確認）。それまでに有料プランへ切り替える。GPUを使うPhase 0bは、クレジットが使えるうちに実施する。

### 0-準備
- [x] 外付けSSDの用意（エレコム ESD-ESK0500GBK 500GB。2026-11-05に一時不調、消去して復旧。[経過](setup/photo-export.md#ssdが故障したとき)）
- [x] イメージキャプチャでiPhoneの写真を外付けSSDに書き出す（[手順](setup/photo-export.md)。2026-11-23、約190GB、画像34,683件）
- [x] AWSアカウントの準備（[手順](setup/aws-account.md)）: IAMユーザー、予算アラート、`aws login`
- [x] 予算アラートからクレジットを除外する
- [x] IAMユーザーのパスワードを長いものに変更する
- [x] 有料プランへの切り替えとGPU vCPUクォータ申請（Phase 0bの前）。2026-11-24に有料プランへ切り替え、クォータ（オンデマンド・Spotとも8 vCPU）が承認された

### 0a: Macでの品質検証（費用0円）
- [x] 2BをM4 Mac（MPS）で動かす（スモークテスト済み。[結果ログ](../experiments/phase0a/README.md#結果ログ)）
- [x] 全件のEmbeddingをMacで作る（長辺512px、約5時間。`/Volumes/VSL/runs/2b-512`）。1024pxは未実施（約34時間 [推測]）
- [x] 全件（2B・長辺512px）を `search.py` で日本語検索し、手応えを確認する（2026-11-24。「悪くない」。最初のマイルストーンを達成）
- 評価セットの作成、入力解像度・instruction文の比較、ラベリングツールは**MVP稼働後に回す**（2026-11-24。[ADR 0008](decisions/0008-evaluation-with-personal-photos.md)）。MVPは2Bだけで検索し、8B・Rerankerは完成後に検討する
- [x] 除外の確認ツール（`ocr_scan.py`、`review_exclusions.py`）。合成画像で動作確認済み
- [x] アップロードしない写真の除外リストを作る（[手順](setup/photo-exclusion.md)。2026-11-24、442枚）
- [x] EmbeddingモデルをWeMM-Embedding-2Bに変更（2026-12-03。[ADR 0017](decisions/0017-embedding-model-wemm-2b.md)。合成データで日本語の検索とCPUの速度を確認）
- [x] 新しいSSDに書き出し直す（2026-12-04。除外リストの442件がすべて一致）
- [x] WeMM-Embedding-2Bで除外候補の洗い出しをやり直す（2026-12-04。約5.4時間。除外リストは442件から557件になり、全件が書き出したファイルと一致）

### 0b: EC2での性能検証（数ドル程度）

手順は [phase0b-runbook.md](setup/phase0b-runbook.md)、計測スクリプトは `experiments/phase0b/`。

使う写真は、見られても困らないものを少量に限る。計測後にインスタンスとボリュームを削除する。

| 測定項目 | 合格基準（仮） |
|---|---|
| g6.xlarge での2Bのスループット・ピーク時VRAM | 3万枚を2時間以内 |
| CPUインスタンス候補でのクエリEmbedding遅延 | p95 2秒以内 |
| GPU（BF16）とCPUで生成したEmbeddingの一致度 | cos類似度 0.99以上 |

- [x] CPU機の候補でクエリの遅延を測る（2026-12-04。m7g・m7i とも bf16 で p95 約300ms。[結果](../experiments/phase0b/README.md)）→ **m7i.xlarge** に決定
- [x] GPU機で、インデックス作成の速さと、GPU と CPU のベクトルの一致度を測る（2026-12-04。g6 は東京で空きがなく、g4dn.xlarge（T4、fp16）で測った。一致度は cos 0.9999 以上。3万枚は約4.4時間（1024px）で、ボトルネックはCPUでの画像の読み込み。[結果](../experiments/phase0b/README.md)。大阪のGクォータはオンデマンドだけ8 vCPUで承認された）

**完了条件**: 2Bの品質が実用的と確認でき、CPUノードのインスタンスタイプが決まる。

## Phase 1: Docker ComposeでMVP

- [x] AWS の土台（VPC・S3・IAM）と CPU機（m7i.xlarge）を Terraform で作る（2026-12-04。CPU機は Docker・Compose を入れ、Tailscale に参加済み。[手順](setup/terraform.md)）
- [x] api / web / query-embedder / thumbnailer / indexer / PostgreSQL / Qdrant をComposeで動かす（2026-12-06: AWS で全件の取り込み・インデックス・検索まで動作。2026-11-24: Macで、合成画像での取り込み・サムネイル・インデックス・検索・完全削除まで動作。EC2・S3は未確認。[手順](setup/local-dev.md)）。2026-12-05: GPU機（g6.xlarge）の indexer で合成画像のインデックスを作り、検索で正しい画像が1位になった。CPU機で indexer 以外を起動し、Mac から Tailscale 経由で検索の API まで動作（[手順](../deploy/aws/README.md)）。合成画像で、S3 への保存・サムネイル生成・API 経由の配信・完全削除（削除マーカー）まで確認
- [x] [security.md](security.md) の投入前チェックリストを満たす（全件を取り込む前に必須）（2026-12-06。GPU機の権限は、全件のインデックス作成のときに実機で確認）
- [x] import-cli で、除外リストの写真を除いて取り込む（2026-12-06: 34,570枚を取り込み、サムネイル・インデックスまで失敗0件。除外リストの557件はすべて一致。[結果](../deploy/aws/README.md#2026-12-06-の全件の取り込み)）
- [x] API経由の画像配信の性能を確認する（2026-12-06: 合成画像で、サムネイル約45ms、プレビュー約55ms、サムネイル30枚を6並列で約0.24秒、原本 2.4MB で約2.2秒。[結果](../deploy/aws/README.md#2026-12-06-の-phase-1-の残りの確認)）
- [x] 完全削除（F-11）を実装し、テスト用の写真で確認する（2026-12-06: `vsl-import purge` で、合成画像とテストの写真8枚の行が消え、S3 の3つのキーが 404 になり、除外リストに追加された）
- [x] iPhone・MacからTailscale経由で検索できる（2026-12-05: Mac・iPhone の Safari から `https://vsl-cpu.<tailnet名>.ts.net` を開けた。Mac では検索の API の応答も確認。写真を入れた後の検索結果は、インデックス作成の後に確かめる）
- [x] iOS SafariからのアップロードでのHEIC変換・位置情報の扱いを確認（2026-12-06: 既定では JPEG に変換され、位置情報が外れる。写真を選ぶ画面の「オプション」で位置情報をオン、フォーマットを「現在のフォーマット」にすると、HEIC のまま位置情報付きで届く）

**完了条件**: 要件 F-01〜F-11 とN-11を満たし、普段使いできる。

## Phase 2: Kubernetes を手元で学ぶ（終了）

2026-12-07 に、本番は k3s に移さず Compose のまま運用し、Kubernetes は Mac の手元のクラスタで学ぶことにした（[ADR 0022](decisions/0022-keep-compose-learn-kubernetes-locally.md)）。本番の写真やデータは使わず、合成画像で試す。

2026-12-08 に web を動かしたところで終えた。本番で使わないものを学び続けても、このプロジェクトの成果にならないため（[ADR 0023](decisions/0023-end-kubernetes-learning.md)）。

- [x] 手元のクラスタ（kind か k3d）を作る（2026-12-08: kind にした。web を Deployment と Service で動かした。[deploy/k8s](../deploy/k8s/README.md)）
- [x] Deployment / Service、ローリングアップデート、Pod が落ちたときの自動復旧を試す（2026-12-08）
- ~~StatefulSet / Job / PVC / Ingress / Secret でこのアプリを動かし、合成画像で取り込みから検索まで通す~~（やめた。ADR 0023）
- ~~NetworkPolicy で、コンテナの通信を本番と同じ形に絞る~~（やめた。ADR 0023）
- ~~CPUノード（k3s server）＋使い捨てGPUノード（k3s agent）の2ノード構成~~（やめた。ADR 0022）
- ~~NVIDIA device plugin、taint / toleration によるGPUスケジューリング~~（やめた。Mac では試せない）
- ~~Podごとの権限の分離~~（本番は Compose のまま、[ADR 0015](decisions/0015-container-imds-access.md) の通信制限で分けている）

本番の Compose の構成で、先に済ませたもの:

- [x] Lambdaによる起動、アイドル時の自動停止（2026-12-06: Phase 2 を待たずに Compose の構成で作った。自動停止は実機で動作し、30分使われなかった CPU機が自分で止まった。12-07 に iPhone のショートカットから起動し、検索できた。[ADR 0019](decisions/0019-start-lambda-and-idle-stop.md)）
- [x] 毎週の追加分を CPU機の indexer で処理する（2026-12-07 に CPU で 1枚約12秒と計測し、作って実機で動かした。合成画像4枚が約1分で検索できた。[ADR 0021](decisions/0021-cpu-indexer-for-weekly-uploads.md)）

## Phase 3: 運用基盤

本番の Compose の構成に対して進める。

- [x] 起動から検索可能になるまでの時間を測定（2026-12-08: 55秒。画面は25秒で開く。[deploy/aws/README.md](../deploy/aws/README.md)）
- [x] IaC（Terraform / OpenTofu）（Phase 1 の間に済んだ。VPC・CPU機・GPU機の起動テンプレート・S3・ECR・IAM・起動の Lambda・CloudTrail を `deploy/terraform/main` で管理している。予算のアラートだけはアカウントの設定として手で作った。[ADR 0010](decisions/0010-iac-terraform.md)）
- [x] CI/CD（GitHub Actions、マルチアーキテクチャのイメージビルド）（2026-12-08: CI はテストと web のビルドだけにした（`.github/workflows/ci.yml`）。イメージのビルドとデプロイは月に数回なので、手元の `release.sh` と `deploy.sh` のまま）
- [x] ログ・メトリクス・監視（2026-12-08: Prometheus などは入れない。たまっていた古いイメージをデプロイのたびに消すようにした。理由と今の備えは [deploy/aws/README.md](../deploy/aws/README.md)）
- [x] バックアップとリストア訓練（PostgreSQL、Qdrant、S3）（2026-12-08: PostgreSQL のダンプを S3 から別の DB に戻し、本番と一致した。Qdrant は作り直す方針（[ADR 0018](decisions/0018-backup-postgres-only.md)）。原本は S3 のバージョニングで守る）
- [x] デプロイ・ロールバック手順（2026-12-08: 戻すときは `deploy.sh` に前のリビジョンを指定する。注意点を [deploy/aws/README.md](../deploy/aws/README.md) に書いた。リハーサルはしない）

## Phase 4以降: 発展

2026-12-08 に、次の4つは作ると決めた。作る順番の案: 似た写真を探す → 撮影日・スクリーンショットでの絞り込み → 画像を入力にした検索 → 場所で探す（絞り込みで作る Qdrant の payload の仕組みを、場所でも使う）。

- ~~GitOps（Argo CD）~~（やめた。Kubernetes を使わないため。[ADR 0023](decisions/0023-end-kubernetes-learning.md)）
- ~~未処理件数に応じたGPUノードの自動起動~~（やめた。2026-12-08、本人と合意。毎週の追加分は CPU機の indexer で処理できている（[ADR 0021](decisions/0021-cpu-indexer-for-weekly-uploads.md)）。全件の作り直しのときだけ、GPU機を手で使う）
- [x] 似た写真を探す（2026-12-08: 写真を開いて右上のボタンを押すと、検索のタブに近い写真を並べる。`/api/images/{id}/similar`）
- [x] 画像を入力にした検索（2026-12-08: 検索バーの右の画像のボタンから選ぶ。query-embedder の `/embed-image` が、インデックスと同じ前処理で Embedding にする。画像は保存しない）
- [x] 撮影日・スクリーンショットでの絞り込み（2026-12-08: 検索と似た写真に「年」と「スクショを除く」を付けた。年は「写真」タブと同じ写真の日付で、Qdrant の payload の `date` で絞る。既存の画像には `vsl.payload_sync` で書き足す。スクリーンショットは 2,293枚）
- [x] 場所で探す（2026-12-08 に作った。[ADR 0024](decisions/0024-search-by-place.md)。緯度・経度を CPU機の中で地名に変え、クエリの地名に合う写真を上位に上げる。座標は外部に送らない）。2026-12-08 に数えると、位置情報があるのは 34,597枚中 13,746枚（40%）。iPhone のカメラの HEIC は 15,434枚中 13,589枚（88%）、LINE などから保存した JPEG は 16,989枚中 133枚だけ
- ピープル（2026-12-08 に作ると決めた。顔の検出とまとめる処理、名前を付ける画面までを出した。続けて、検索で人を選んで絞る（[ADR 0027](decisions/0027-select-person-to-filter.md)。最初は言葉から名前を読んでいた）・新しい写真の顔を名前の付いた人に自動で結び付ける・顔を外す／人をまとめる／名前を消す、を作った。[ADR 0025](decisions/0025-people.md)。YuNet で顔を見つけ、SFace でベクトルにして、まとめた顔に本人が名前を付ける。顔のデータは PostgreSQL に置き、外に出さない）
- 見つからなかった検索のメモによる評価セットの拡充（検索の言葉はサーバーに残さないので、本人が書き留める。2026-12-08 から1〜2週間使って集める）
- ~~OCRハイブリッド検索（書類検索の品質次第）~~（やめた。2026-12-08、本人の判断。書類の文字を含むクエリでも、今の Embedding で十分に見つかっている）
- ~~EKS移行の検討~~（やめた。ADR 0023）
