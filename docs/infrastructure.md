# インフラストラクチャ

ステータス: ドラフト。料金・インスタンス仕様はすべて **[要確認]**（公式ドキュメント・料金ページで確認すること）。

## 1. 方針

- AWS 東京リージョン（ap-northeast-1）を仮採用
- **使う時だけ起動**。アイドル時は自動停止し、平常時の月額は3,000円以内を目安にする
- GPUはインデックス作成時だけ使う。検索はCPUで行う
- インターネットに公開しない（Tailscaleの閉域網のみ）
- セキュリティの方針と全件アップロード前のチェックリストは [security.md](security.md) を参照
- 将来のEKS移行を妨げない

## 2. ノード構成（Phase 2の目標）

| ノード | ライフサイクル | 役割 | インスタンス候補 |
|---|---|---|---|
| CPUノード | 必要時に起動 / アイドル時に停止（EBSは保持） | k3s server、web、api、query-embedder、thumbnailer、Qdrant、PostgreSQL | **m7i.xlarge**（Intel、4 vCPU・16GB、$0.2604/時）。2026-12-04 に Phase 0b の実測で決定。query-embedder は bf16 で動かす（p95 271ms、メモリ約3.8GB）。m7g.xlarge（Graviton）もほぼ同じ速さで2割安いが、GPU機と同じ x86_64 にしてコンテナイメージを1種類にするため見送った（[結果](../experiments/phase0b/README.md)） |
| GPUノード | インデックス作成時に作成 → 処理後に**削除**（使い捨て） | k3s agent、indexer | g6.xlarge（NVIDIA L4, 24GB）第一候補、g5.xlarge（A10G）予備。Spot候補。2026-12-04 時点で東京の g6・g5 は空きがなく、g4dn.xlarge（T4、$0.71/時、fp16）で計測した（3万枚で約4.4時間。[結果](../experiments/phase0b/README.md)） |

GPUノードを使い捨てにすることで、GPUノードのEBS費用がかからず、Spotとも相性が良い。
Kubernetesのノード参加・離脱、taint / toleration、nodeSelector、NVIDIA device plugin を学ぶ題材にもなる。

### 事前に必要な作業

- **GPUのvCPUクォータ申請**（「Running On-Demand G and VT instances」およびSpot用）。新規アカウントでは0または小さいことがあり、承認に数日かかる場合がある [要確認]

## 3. ストレージ

| 用途 | サービス | 備考 |
|---|---|---|
| 原本・サムネイル・プレビュー | S3 | パブリックアクセス完全ブロック。API経由で配信し、オブジェクト操作はVPCエンドポイント経由に限定。バージョニングを有効にする |
| モデル重み | S3（写真用とは別のバケット） | GPUノード起動時にS3から取得（コンテナイメージに焼き込まない）。写真は含まないので、VPC限定の対象にせず、Macから配置できるようにする |
| PostgreSQL・Qdrant | EBS gp3（CPUノード） | k3sのPVC。EBSは暗号化する |
| バックアップ | S3（写真用バケットの `backups/postgres/`） | PostgreSQL のダンプだけ。CPU機の稼働中に6時間ごと、30日で消える。Qdrant は原本から作り直す（[ADR 0018](decisions/0018-backup-postgres-only.md)） |

## 4. ネットワーク・アクセス制御

- このプロジェクト専用のVPCを作る（デフォルトVPCは nebou-ogori と共有しているため使わない）。パブリックサブネットのみで、**NAT Gatewayは使わない**（固定費が大きいため）。Terraform のコードと手順は [setup/terraform.md](setup/terraform.md)
- S3へはVPCのゲートウェイエンドポイント経由でアクセスする（追加料金なし）。写真用バケットのオブジェクト操作はこの経路だけを許可する（[ADR 0011](decisions/0011-private-image-delivery.md)）
- IMDSv2を必須にする
- セキュリティグループのインバウンドは原則すべて閉じる。アクセスはTailscale経由
- パブリックIPv4は稼働中のみ自動割り当て（Elastic IPは使わない。パブリックIPv4は時間課金 [要確認]）
- 例外として、起動用Lambdaのみ閉域網の外に置く。許可する操作はEC2の起動のみ
- k3sのAPIサーバーも公開しない

## 5. 起動・停止

| 操作 | 方法 |
|---|---|
| CPUノードの起動 | iOSショートカット → Lambda の関数 URL（秘密のトークンをヘッダーで送る。`StartInstances`のみ許可。[ADR 0019](decisions/0019-start-lambda-and-idle-stop.md)）。MacからはCLI |
| CPUノードの停止 | アイドル30分で自動停止。CPU機の systemd タイマーが5分ごとに、API のアクセスログ・GPU機の有無・処理の状態を見て判断する（[ADR 0019](decisions/0019-start-lambda-and-idle-stop.md)） |
| GPUノードの作成・削除 | MVPでは手動（`make index` やGitHub Actionsの手動実行など）。Phase 4で未処理件数に応じた自動化を検討 |

起動待ち時間の上限は設けない（要件 N-01）。

## 6. 月額費用の見積もり（平常時）

すべて **[要確認]**。為替は1ドル=150円で仮計算。

| 項目 | 前提 | 概算 |
|---|---|---|
| S3 | 原本約100GB＋サムネイル。バージョニングの増分は小さい想定 [推測] | 約$2.5 |
| CPUノードのEBS | 約50GB gp3 | 約$4〜5 |
| CPUノードの稼働 | m7i.xlarge を月30時間程度 [推測] | 約$8 |
| パブリックIPv4 | 稼働中のみ | 1ドル未満 |
| GPUノード | 平常時の追加分のみ | 数ドル以内 |
| **合計** | | **約$10〜15（約1,500〜2,300円）** |

スポット費用: 初回3万枚のインデックス作成はGPUで1〜2時間 [推測] の見込みで、一回あたり数ドル。

## 7. AWSアカウントの準備

手順は [setup/aws-account.md](setup/aws-account.md) を参照。要点:

- 無料プランではGPUインスタンスを使えず、作成から6か月またはクレジットを使い切った時点でアカウントが閉鎖される。予算アラートを設定したうえで、Phase 0bの前に有料プランへ切り替える（残りのクレジットは引き継がれる）
- 日常の操作は管理用IAMユーザー（パスキーMFA）で行い、CLIは `aws login` で長期のアクセスキーを作らない
- AWS Organizations・IAM Identity Centerは当面使わない
- GPUのvCPUクォータ（オンデマンド・Spotとも8 vCPU）を東京リージョンで申請する
- 2026-12-04、大阪（ap-northeast-3）でも同じ値を申請した。東京のGPUに空きがない状態が続いているため、Phase 0b の計測用の保険。大阪で使えるGPUは g4dn.xlarge（T4）と g6e.xlarge（L40S）だけで、g6・g5 はない。写真のS3は東京にあり、VPCのゲートウェイエンドポイント経由に限定するので（[ADR 0011](decisions/0011-private-image-delivery.md)）、本番のインデックス作成にはそのままでは使えない

## 8. シークレット

2026-11-24に決定。

- PostgreSQLのパスワード、Tailscaleの認証キーなどは、**SSMパラメータストアのSecureString**（標準の階層、AWS管理のキー `aws/ssm`）に置く。追加の費用はほぼかからない [要確認]
- 各ホストは起動時に、自分のIAMロールで必要なパラメータだけを読む。ロールが読めるパラメータは、パス（例: `/vsl/cpu/*`、`/vsl/gpu/*`）で絞る
- 読んだ値はホスト上のファイル（権限0600）に書き、Composeの `secrets` でコンテナに渡す。環境変数やユーザーデータには平文で書かない
- 使い捨てのGPU機には、Tailscaleの**エフェメラル**な認証キーを使い、インスタンスを削除したらTailscaleからもノードが消えるようにする。認証キーには有効期限がある [要確認]
- Phase 2では、起動時に読んだ値からk8sのSecretを作る（External Secrets Operatorなどは必要になったら検討）

## 9. タグ

2026-11-27に決定（[ADR 0016](decisions/0016-aws-resource-tagging.md)）。同じAWSアカウントを、別プロジェクトの nebou-ogori と共有しているため。

- このプロジェクトで作るリソースには、すべて **`project=visual-search-lab`** を付ける
  - キーは小文字の `project` にする。nebou-ogori と揃えるため
  - 請求設定で、コスト配分タグ `project` を有効にする（2026-12-07 に確かめたら Active になっていた）
- Terraformでは、プロバイダの `default_tags` で付ける。Terraformのコードを書き始めるとき、最初にこの設定を入れる

  ```hcl
  provider "aws" {
    region = "ap-northeast-1"
    default_tags {
      tags = {
        project = "visual-search-lab"
      }
    }
  }
  ```

- CLIで作るときは、作成コマンドの `--tags` や `--tag-specifications` で、作ると同時に付ける。例は [setup/phase0b-runbook.md](setup/phase0b-runbook.md) を参照
- アカウント全体で共有しているもの（IAMユーザー `koki`、グループ `Admins`、予算、Cost Anomaly Detection、デフォルトVPC）には付けない
- **nebou-ogori のリソースには触らない**。スタック `NebouOgori*`、タグ `project=nebou-ogori`、CDKのqualifier `nebouogr` のものが該当する
- タグのないリソースは、次のコマンドで探せる。ただし、一度もタグが付いたことのないリソースは表示されない場合がある [要確認]。その場合は、サービスごとの一覧と見比べる

  ```bash
  aws resourcegroupstaggingapi get-resources --profile vsl --query 'ResourceTagMappingList[].[ResourceARN,Tags]'
  ```

## 10. 未決定事項

- 監視（ログ・メトリクス）の構成
