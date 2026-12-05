# Terraform で AWS の土台を作る

コードは `deploy/terraform/` にある（[ADR 0010](../decisions/0010-iac-terraform.md)）。

| ディレクトリ | 作るもの | state の置き場所 |
|---|---|---|
| `bootstrap/` | Terraform の state を置くバケット（`vsl-tfstate-<アカウントID>`） | ローカル（git の管理外） |
| `main/` | VPC、S3（写真用・モデル用）、ECR、IAM ロール（CPU機・GPU機）、セキュリティグループ、CPU機 | `bootstrap/` で作ったバケット |

GPU機は使い捨てなので、インスタンスは Terraform に含めず、起動テンプレート（`gpu.tf`）だけを持つ。取り込みのときに `deploy/aws/gpu-index.sh` で作り、終わると自分で終了する。

2026-12-04 に `bootstrap`（7個）と `main`（35個）を apply した。同じ日に CPU機（3個）を追加で apply した。apply 後の `terraform plan` は差分なし。

CPU機の起動時の準備は約1分で終わった（Docker 25.0.18、Compose v5.8.1、Tailscale 1.106.4）。`/data` はデータ用 EBS（xfs）で、Docker のデータは `/data/docker` にある。Tailscale には `vsl-cpu` として参加した。セキュリティグループでインバウンドを閉じているので、Mac との通信は Tailscale の中継サーバー（DERP、東京）経由になることがある（`tailscale ping` で約30ms）。

## main で作るもの

| 種類 | 内容 |
|---|---|
| VPC | このプロジェクト専用（`10.42.0.0/16`）。デフォルトVPCは nebou-ogori と共有しているので使わない。パブリックサブネットを 1a・1c・1d に1つずつ（GPU機を空きのある AZ で起動するため）。NAT Gateway は使わない |
| S3 ゲートウェイエンドポイント | 追加料金なし。写真用バケットのオブジェクト操作はこの経路だけを許可する |
| セキュリティグループ `vsl-node` | インバウンドなし、アウトバウンドはすべて許可。VPC の default セキュリティグループは規則を外して使わない |
| 写真用バケット `vsl-photos-<アカウントID>` | パブリックアクセスを完全にブロック、TLS 必須、SSE-S3、バージョニング。古いバージョンは30日で削除。PostgreSQL のバックアップ（`backups/postgres/`）も30日で削除（[ADR 0018](../decisions/0018-backup-postgres-only.md)）。オブジェクトの読み書き・削除は VPC エンドポイント経由だけ（[ADR 0011](../decisions/0011-private-image-delivery.md)）。`prevent_destroy` で誤って消さないようにする |
| モデル用バケット `vsl-models-<アカウントID>` | パブリックアクセスを完全にブロック、TLS 必須。写真を含まないので VPC 限定にはせず、Mac から置ける。モデルの重み（`hf/`）と、デプロイの配布物（`deploy/`）を置く（[deploy/aws/README.md](../../deploy/aws/README.md)） |
| ECR `vsl/app`・`vsl/ml`・`vsl/web`（`ecr.tf`） | タグは上書き不可、push 時にスキャン、直近5個だけ残す。CPU機・GPU機のロールは pull だけ（GPU機は `vsl/ml` だけ）。push は Mac から管理者で行う |
| IAM ロール `vsl-cpu` | SSM で接続できる。写真の読み書きと削除マーカーの作成まで（古いバージョンの削除・バケットの設定変更は明示的に拒否）。モデルの読み取り。SSM パラメータは `/vsl/cpu/*` だけ |
| IAM ロール `vsl-gpu` | SSM で接続できる。原本（`originals/`）とモデルの読み取りだけ。SSM パラメータは `/vsl/gpu/*` だけ |

| CloudTrail の証跡 `vsl-account`（`cloudtrail.tf`） | 全リージョンの管理イベントを記録する（アカウント全体なので nebou-ogori の操作も含む）。ログは `vsl-cloudtrail-<アカウントID>` に1年残し、ログファイルの検証を有効にする。データイベントは記録しない |
| CPU機 `vsl-cpu`（`cpu.tf`） | m7i.xlarge、Amazon Linux 2023、ap-northeast-1a。IMDSv2 必須でホップ制限2（[ADR 0015](../decisions/0015-container-imds-access.md)）。ルートの EBS（16GB）とは別に、データ用の EBS（40GB、gp3、暗号化、`prevent_destroy`）を `/data` に付け、Docker のイメージとボリュームを置く。インスタンスを作り直してもデータを引き継げる |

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

### 3. CPU機を作る

CPU機は初回の起動時に `cpu-user-data.sh.tftpl` を実行し、データ用 EBS のフォーマットと `/data` へのマウント、Docker と Compose（GitHub のリリースをハッシュで確かめる）、Tailscale のインストールと参加を行う。結果は CPU機の `/var/log/vsl-bootstrap.log` に残る。

**先に Tailscale の認証キーを SSM パラメータストアに置く**と、起動時に自動で Tailscale に参加する。キーはユーザーデータや Terraform には書かない（state に平文で残るため）。

1. Tailscale の管理画面（Settings → Keys → Generate auth key）でキーを作る。Reusable と Ephemeral はオフ（CPU機は使い捨てではない）、有効期限は短くてよい（1日など）
2. Mac で次を実行し、キーを貼り付ける（画面にもシェルの履歴にも残らない）

   ```bash
   read -rs TS_KEY && aws ssm put-parameter --name /vsl/cpu/tailscale-authkey --type SecureString --value "$TS_KEY" && unset TS_KEY
   ```

3. CPU機を作る

   ```bash
   terraform plan -out=cpu.tfplan
   ```

   ```bash
   terraform apply cpu.tfplan
   ```

4. Tailscale の管理画面に `vsl-cpu` が現れたら、そのノードの「Disable key expiry」を選ぶ（既定では180日ごとに再認証が要る）。キーはもう使わないので、パラメータを消してよい

   ```bash
   aws ssm delete-parameter --name /vsl/cpu/tailscale-authkey
   ```

キーを置く前に作った場合や、準備が途中で失敗した場合は、SSM で `sudo bash /var/lib/cloud/instance/user-data.txt` を実行し直す（何度実行しても同じ結果になる）。

使わないときは停止する。停止中も EBS（計56GB）の料金はかかる。

```bash
aws ec2 stop-instances --instance-ids "$(terraform output -raw cpu_instance_id)"
```

### 4. 写真を入れる前に確かめる

写真用バケットのポリシーを間違えるとアクセスできなくなる。写真を入れる前に、テスト用のオブジェクト（写真ではない短いテキスト、`test/permcheck-20261205.txt`）で確かめた（security.md 6章）。CPU機での操作は SSM の Run Command で行った。

| 操作 | どこから | 結果 |
|---|---|---|
| 置く（2回。2つのバージョンができる）・読む・一覧 | CPU機 | 成功（2026-12-05） |
| 古いバージョンを消す | CPU機 | 拒否（IAM の明示的な拒否） |
| 削除マーカーを置く | CPU機 | 成功。その後の読み取りは 404 |
| 古いバージョンを読む・バージョンの一覧 | CPU機 | 拒否（権限を持たせていない） |
| バケットポリシーの削除・バージョニングの停止 | CPU機 | 拒否（IAM の明示的な拒否） |
| GPU用の SSM パラメータ（`/vsl/gpu/*`）を読む | CPU機 | 拒否（IAM の明示的な拒否） |
| モデル用バケットの一覧 | CPU機 | 成功 |
| 置く | Mac | 拒否（2026-12-04。バケットポリシーの明示的な拒否） |
| 読む・メタデータを見る・古いバージョンを読む | Mac | 拒否（2026-12-05。403、バケットポリシーの明示的な拒否） |
| 削除マーカーを置く・古いバージョンを消す | Mac | 拒否（バケットポリシーの明示的な拒否） |
| バージョンの一覧 | Mac | 成功。キー名と件数は管理者に見える（バケットの操作は制限の対象外） |

テスト用のオブジェクトは、誰も消せないことを確かめたとおり手動では消せない。古いバージョンはライフサイクルで30日後に消え、残った削除マーカーもその後に片付く。費用はほぼかからない。

GPU機から `originals/` を読めて書けないことは、GPU機を作るときに確かめる。

## 費用

VPC、サブネット、インターネットゲートウェイ、ゲートウェイエンドポイント、セキュリティグループ、IAM は無料。S3 は保存量とリクエストに応じた従量課金で、空なら実質0円。state のバケットはごくわずか。

CPU機は、稼働中に m7i.xlarge が $0.2604/時とパブリックIPv4が $0.005/時、停止中も EBS（gp3 56GB）が月 $5 前後かかる [要確認]。
