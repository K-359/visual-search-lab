# 0022. 本番は Docker Compose のまま運用し、Kubernetes は手元で学ぶ

- ステータス: Superseded by [0023](0023-end-kubernetes-learning.md)
- 日付: 2026-12-07

## コンテキスト

- [ADR 0007](0007-staged-rollout.md) では、Phase 2 で本番を k3s（CPUノード＋使い捨てGPUノード）に移すことにしていた
- Phase 1 の Compose の構成で、普段使いに要るものがそろった
  - 起動は Lambda から、停止は CPU機が自分で判断する（[ADR 0019](0019-start-lambda-and-idle-stop.md)、[ADR 0020](0020-stop-from-web-ui.md)）
  - 毎週の追加分は CPU機の indexer で処理する（[ADR 0021](0021-cpu-indexer-for-weekly-uploads.md)）
  - コンテナから IMDS への通信を絞った（[ADR 0015](0015-container-imds-access.md)）
- 本番の使い方は「CPU機1台を、使う時だけ起動して、使わなければ止める」。GPU機を使うのは、モデルを替えて全件を作り直すときくらいになった
- このプロジェクトの目的の1つは Kubernetes を学ぶこと（[requirements.md](../requirements.md)）

## 決定

- **本番は k3s に移さず、Docker Compose のまま運用する**
- **Kubernetes は Mac の手元のクラスタ（kind か k3d。始めるときに決める）で学ぶ**。このアプリのマニフェストを書き、合成画像で取り込みから検索まで動かす
  - 学ぶもの: Deployment、StatefulSet、Job、PVC、Service、Ingress、Secret、NetworkPolicy、ローリングアップデートとロールバック
  - 学ばないもの: GPU ノードの参加・離脱、NVIDIA device plugin、taint / toleration による GPU の振り分け（Mac では試せない）
- 手元のマニフェストは本番にデプロイしない。本番の写真やデータも使わない
- Phase 3（IaC、CI/CD、監視、バックアップ）は、本番の Compose の構成に対して進める

## 検討した選択肢

| 案 | 長所 | 短所 |
|---|---|---|
| **本番は Compose、Kubernetes は手元で学ぶ（採用）** | 本番が壊れない。AWS の費用がかからない。動作を確かめた仕組みを作り直さずに済む | GPU の振り分けは学べない。本番の運用としての Kubernetes の経験は得られない |
| 本番を k3s に移す（ADR 0007 の計画） | 実際に使うサービスで Kubernetes を運用できる | 2ノード構成を生かす場面がほとんどない。k3s の起動時間とメモリの分、起動から検索までが遅くなる [推測]。自動停止の判定、デプロイ、IMDS の遮断などを作り直す |
| Kubernetes の学習をやめる | 作業が減る | プロジェクトの目的の1つがなくなる |
| nebou-ogori を Kubernetes に移す | ずっと動くサービスなので、使い方は Kubernetes に近い | 今はサーバーレスでコンテナがなく、ほぼ書き直しになる。常に動くノードの費用がかかり、止まったときに寝坊の判定が抜ける |

## 結果・影響

- ADR 0007 の段階的な導入のうち、Phase 2 の内容を「手元で学ぶ」に置き換える。Phase 0・1・3・4 の考え方はそのまま引き継ぐ
- ADR 0001・0014 などにある「Phase 2 で k3s に移る」前提の記述は、そのまま残す（ADR は書き換えない）。本番の構成は Compose のまま続く
- [ADR 0019](0019-start-lambda-and-idle-stop.md) の「k3s に移るときに、使われているかの調べ方を置き換える」作業は要らなくなる
- 要件 N-10（将来の EKS 移行を妨げない）は残す。設定を環境変数に外出しする方針は変えない
- 手元のクラスタでは、[ADR 0015](0015-container-imds-access.md)・[ADR 0021](0021-cpu-indexer-for-weekly-uploads.md) の通信制限を NetworkPolicy で書いてみる
