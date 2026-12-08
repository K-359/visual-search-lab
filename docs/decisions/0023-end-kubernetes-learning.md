# 0023. このプロジェクトでの Kubernetes の学習を終え、本番は Docker Compose で続ける

- ステータス: Accepted
- 日付: 2026-12-08

## コンテキスト

- [ADR 0022](0022-keep-compose-learn-kubernetes-locally.md) では、本番は Compose のまま運用し、Kubernetes は Mac の手元のクラスタで学ぶことにした
- 2026-12-08 に kind でクラスタを作り、web を Deployment と Service で動かした（[deploy/k8s](../../deploy/k8s/README.md)）。Service の DNS、ローリングアップデート、自動復旧、調べ方を確かめた
- このアプリは本番で Kubernetes を使わないので、手元で動かしても本番の役には立たない。Kubernetes を学ぶなら、このプロジェクトでなくてもよい

## 決定

- **このプロジェクトでの Kubernetes の学習は、ここで終える**。StatefulSet・PVC・Ingress・NetworkPolicy などは扱わない
- **本番は Docker Compose で続ける**（ADR 0022 の本番についての決定を引き継ぐ）
- `deploy/k8s/` のマニフェストと学んだことの記録は、そのまま残す。今後は更新しない
- 次は Phase 3（運用基盤）を、本番の Compose の構成に対して進める

## 検討した選択肢

| 案 | 長所 | 短所 |
|---|---|---|
| **ここで終える（採用）** | 本番の役に立つ作業（Phase 3）に時間を使える | データを持つもの（StatefulSet・PVC）など、Kubernetes の大事な部分は学ばないまま |
| StatefulSet と PVC だけもう1回やる | Kubernetes の難しいところに一度触れられる | 本番で使わないので、このプロジェクトの成果にならない |

## 結果・影響

- ADR 0022 は Superseded にする。本番を Compose で動かす方針は、この ADR がそのまま引き継ぐ
- README と要件（[requirements.md](../requirements.md)）の学習の目的から、Kubernetes を外す
- ロードマップの Phase 2 で残っていた項目はやめる
