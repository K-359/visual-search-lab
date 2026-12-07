# 0007. Phase 0 → Docker Compose → k3s の段階的に導入する

- ステータス: Superseded by [0022](0022-keep-compose-learn-kubernetes-locally.md)
- 日付: 2026-10-27

## コンテキスト

- 学習対象（k8s、GPU、ベクトルDB、AWS、CI/CD、GitOps、監視、バックアップ、コスト最適化）が多い
- 一度に広げると「インフラは立派だが、まだ1枚も検索できない」状態になりがち

## 決定

1. Phase 0: k8sを使わず、Mac（品質）とEC2（性能）でモデルを検証する
2. Phase 1: Docker ComposeでMVPを動かし、普段使いを始める
3. Phase 2: k3s（CPUノード＋使い捨てGPUノード）へ移行する
4. Phase 3: IaC、CI/CD、監視、バックアップ
5. Phase 4以降: GitOps、自動化、機能拡張、EKS検討

## 結果・影響

- 最初のマイルストーンは「自分の写真を日本語で検索できる手応えを得る」
- Composeからk3sへの移行を前提に、設定は環境変数で外出しし、k3s固有機能への依存を避ける
