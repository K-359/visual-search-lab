# Terraform で AWS の土台を作る

コードは `deploy/terraform/` にある（[ADR 0010](../decisions/0010-iac-terraform.md)）。

| ディレクトリ | 作るもの | state の置き場所 |
|---|---|---|
| `bootstrap/` | Terraform の state を置くバケット（`vsl-tfstate-<アカウントID>`） | ローカル（git の管理外） |
| `main/` | VPC、S3（写真用・モデル用）、IAM ロール（CPU機・GPU機）、セキュリティグループ | `bootstrap/` で作ったバケット |

EC2 インスタンスはまだ含めていない（Phase 1 のデプロイで追加する）。

2026-12-04 に `bootstrap`（7個）と `main`（35個）を apply した。apply 後の `terraform plan` は差分なし。

## main で作るもの

| 種類 | 内容 |
|---|---|
| VPC | このプロジェクト専用（`10.42.0.0/16`）。デフォルトVPCは nebou-ogori と共有しているので使わない。パブリックサブネットを 1a・1c・1d に1つずつ（GPU機を空きのある AZ で起動するため）。NAT Gateway は使わない |
| S3 ゲートウェイエンドポイント | 追加料金なし。写真用バケットのオブジェクト操作はこの経路だけを許可する |
| セキュリティグループ `vsl-node` | インバウンドなし、アウトバウンドはすべて許可。VPC の default セキュリティグループは規則を外して使わない |
| 写真用バケット `vsl-photos-<アカウントID>` | パブリックアクセスを完全にブロック、TLS 必須、SSE-S3、バージョニング。古いバージョンは30日で削除。オブジェクトの読み書き・削除は VPC エンドポイント経由だけ（[ADR 0011](../decisions/0011-private-image-delivery.md)）。`prevent_destroy` で誤って消さないようにする |
| モデル用バケット `vsl-models-<アカウントID>` | パブリックアクセスを完全にブロック、TLS 必須。写真を含まないので VPC 限定にはせず、Mac から置ける |
| IAM ロール `vsl-cpu` | SSM で接続できる。写真の読み書きと削除マーカーの作成まで（古いバージョンの削除・バケットの設定変更は明示的に拒否）。モデルの読み取り。SSM パラメータは `/vsl/cpu/*` だけ |
| IAM ロール `vsl-gpu` | SSM で接続できる。原本（`originals/`）とモデルの読み取りだけ。SSM パラメータは `/vsl/gpu/*` だけ |

AWS 管理ポリシー `AmazonSSMManagedInstanceCore` は、すべての SSM パラメータの読み取りを許可している。そのままだと GPU機が CPU機のシークレットを読めてしまうので、自分のパス以外のパラメータの読み取りを明示的に拒否している。

## 手順

すべて【AWSの変更】。`apply` の前に `plan` の内容を確認する。

```bash
aws login --profile vsl
```

```bash
export AWS_PROFILE=vsl
```

### 1. state のバケットを作る（初回だけ）

```bash
cd deploy/terraform/bootstrap && terraform init && terraform plan
```

```bash
terraform apply
```

### 2. main を作る

```bash
cd ../main && cp backend.hcl.example backend.hcl
```

`backend.hcl` の `<アカウントID>` を書き換える（`terraform -chdir=../bootstrap output -raw state_bucket` で表示されるバケット名にする）。

```bash
terraform init -backend-config=backend.hcl && terraform plan
```

```bash
terraform apply
```

### 3. 写真を入れる前に確かめる

写真用バケットのポリシーを間違えるとアクセスできなくなる。写真を入れる前に、テスト用のオブジェクトで次を確かめる（security.md 6章）。

- Mac から写真用バケットにオブジェクトを置けない（`AccessDenied`）。2026-12-04 に確認済み（「explicit deny in a resource-based policy」）
- Mac から読めない。存在しないキーを読むと `AccessDenied` ではなく `NoSuchKey` が返った（2026-12-04）。存在するオブジェクトで `AccessDenied` になるかは、CPU機から置いた後に確かめる
- VPC 内の CPU機から、置く・読む・削除マーカーを置くことができる
- CPU機から古いバージョンを消せない
- GPU機から `originals/` を読めるが、書けない

## 費用

VPC、サブネット、インターネットゲートウェイ、ゲートウェイエンドポイント、セキュリティグループ、IAM は無料。S3 は保存量とリクエストに応じた従量課金で、空なら実質0円。state のバケットはごくわずか。
