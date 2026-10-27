# 0010. IaCにTerraformを使う

- ステータス: Accepted
- 日付: 2026-10-27

## コンテキスト

- VPC、EC2、S3、ECR、IAM、Lambdaなどをコードで管理し、作り直せるようにしたい
- 学習としての汎用性も重視する

## 決定

- IaCツールはTerraformを使う
- stateはS3に置く（ロック方式はPhase 3で決定）

## 検討した選択肢

| 案 | 長所 | 短所 |
|---|---|---|
| **Terraform（採用）** | 情報量が多く、学習としての汎用性が高い | ライセンスがBSL |
| OpenTofu | オープンソースのライセンス。Terraformとほぼ互換 | 情報量はTerraformより少ない |

## 結果・影響

- 互換性が高いため、必要になればOpenTofuへの移行も比較的容易
