# AWSアカウントの準備手順

対象: 既存のAWSアカウント（rootユーザーのみ、rootはパスキーMFA設定済み、無料利用枠のクレジット$100＋ミッション達成で追加$100を取得済み、他は未使用）。

確認日: 2026-10-29。AWSの仕様・画面は変わることがあるため、各手順で公式ドキュメントを確認すること。

## 先に知っておくべきこと（公式ドキュメントで確認済み）

| 事実 | 本プロジェクトへの影響 |
|---|---|
| **無料プランで使えるEC2は無料利用枠対象のタイプのみ**（2025年7月15日以降に作成したアカウントでは t3.micro / t3.small / t4g.micro / t4g.small / c7i-flex.large / m7i-flex.large）。GPUインスタンスは含まれない | Phase 0b（GPUでの検証）の前に**有料プランへの切り替えが必要** |
| **無料プランは、作成から6か月経過またはクレジットを使い切った時点で終了し、アカウントが自動的に閉鎖される**。閉鎖後90日以内に有料プランへ切り替えなければ、データを含めて削除される | 写真を置く前に有料プランへ切り替える必要がある |
| 有料プランへ切り替えても、**残りのクレジットは自動的に今後の請求に充当される** | 切り替えても$200は無駄にならない |
| 有料プランでは、クレジットを超えた分は通常どおり課金される | **切り替える前に予算アラートを設定する** |
| AWS Organizationsに参加すると無料プランは自動的に有料プランへ切り替わり、追加クレジットを獲得できなくなる | 当面はOrganizations・IAM Identity Centerを使わず、IAMユーザーで始める |
| クレジットの有効期限はFAQ内で「6か月」と「12か月」の記載が混在している [要確認] | 正確な期限はコンソールのクレジット画面で確認する |

参考:
- [Choosing a plan（AWS Billing User Guide）](https://docs.aws.amazon.com/awsaccountbilling/latest/aboutv2/free-tier-plans.html)
- [Track your Free Tier usage for Amazon EC2](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/ec2-free-tier-usage.html)
- [AWS Free Tier FAQs](https://aws.amazon.com/free/faqs/)
- [Login for AWS local development using console credentials](https://docs.aws.amazon.com/cli/latest/userguide/cli-configure-sign-in.html)

## 手順の全体像

| # | 作業 | 誰で操作 | いつ |
|---|---|---|---|
| 1 | 現状を確認する（プラン、クレジット残高・期限、アカウント作成日） | root | 今すぐ |
| 2 | rootの安全確認 | root | 今すぐ |
| 3 | IAMユーザーが請求情報を見られるようにする | root | 今すぐ |
| 4 | 管理用IAMユーザーを作る | root | 今すぐ |
| 5 | IAMユーザーでサインインし、パスキーMFAを設定する | IAMユーザー | 今すぐ |
| 6 | 予算アラートを設定する | IAMユーザー | 今すぐ |
| 7 | MacのCLIを `aws login` で設定する | IAMユーザー | 今すぐ |
| 8 | 有料プランへ切り替える | root | Phase 0bの前（遅くとも無料プラン終了前） |
| 9 | 東京リージョンでのGPU提供状況を確認し、クォータを申請する | IAMユーザー | 手順8の直後 |

手順1〜7は無料プランのままで行え、費用はかからない。

---

## 1. 現状を確認する（root）

1. rootでコンソールにサインインし、[Billing and Cost Management](https://console.aws.amazon.com/costmanagement/) を開く
2. 次の4点をメモする
   - アカウントのプラン（Free / Paid）
   - クレジット残高
   - クレジットの有効期限（左メニューの「クレジット」）
   - 無料プランの終了日（＝アカウント作成日から6か月後）
3. 右上のリージョンを **アジアパシフィック（東京）ap-northeast-1** にしておく

## 2. rootの安全確認（root）

1. 右上のアカウント名 → **セキュリティ認証情報**
2. 確認すること
   - MFA: パスキーが登録されている（済み）
   - **アクセスキー: 1つもないこと**（あれば削除する。rootのアクセスキーは作らない）
3. 任意: パスキーをなくしたときに備えて、2つ目のMFAデバイス（別のパスキーやセキュリティキー）を登録する。iCloudキーチェーンで同期しているパスキーなら、Macを失っても復旧できる

## 3. IAMユーザーが請求情報を見られるようにする（root）

既定では、IAMユーザーは管理者権限があっても請求画面を見られない。

1. 右上のアカウント名 → **アカウント**
2. 「**IAM ユーザーおよびロールによる請求情報へのアクセス**」→ 編集 → **IAM アクセスをアクティブ化** → 更新

## 4. 管理用IAMユーザーを作る（root）

1. [IAMコンソール](https://console.aws.amazon.com/iam/) → **ユーザーグループ** → グループを作成
   - 名前: `Admins`
   - ポリシー: `AdministratorAccess`
2. **ユーザー** → ユーザーを作成
   - ユーザー名: 例 `koki`
   - 「AWS マネジメントコンソールへのユーザーアクセスを提供する」にチェック → 「IAM ユーザーを作成します」
   - パスワード: **「カスタムパスワード」を選び、パスワードマネージャーで生成した長いもの**を設定する。自動生成を選んで「次回のサインイン時に新しいパスワードを作成する」をオフにすると、短いパスワードのまま残ってしまう
   - 作成後に変更する場合は、IAMユーザーでサインイン → 右上のユーザー名 → セキュリティ認証情報 → **コンソールパスワードを更新**
   - グループ: `Admins` に追加
3. 任意: IAMダッシュボードで**アカウントエイリアス**（例: `vsl-koki`）を作ると、サインインURLが `https://vsl-koki.signin.aws.amazon.com/console` になり覚えやすい
4. 作成後に表示される**コンソールサインインURL**を控える

`AdministratorAccess` は全権限なので、CLIの `aws login` に必要な `SignInLocalDevelopmentAccess` も含まれる。

## 5. IAMユーザーでサインインし、パスキーMFAを設定する（IAMユーザー）

1. rootからサインアウトし、手順4のURLから `koki` でサインイン
2. 右上のユーザー名 → **セキュリティ認証情報** → **MFA デバイスの割り当て** → 「パスキーまたはセキュリティキー」を選び登録
3. 以後、日常の操作はすべてこのIAMユーザーで行い、**rootは手順8のような限られた作業以外では使わない**

## 6. 予算アラートを設定する（IAMユーザー）

有料プランに切り替える前に必ず設定する。GPUノードの削除し忘れや自動停止の失敗に、早く気づくため。

1. [AWS Budgets](https://console.aws.amazon.com/billing/home#/budgets) → 予算を作成
2. 「**カスタマイズ（詳細）**」→「**コスト予算**」
3. 設定
   - 名前: `monthly-total`
   - 期間: 月別、定期的な予算
   - 予算額: **$20**（固定）
   - 範囲: すべての AWS のサービス
   - **「クレジット」を集計対象から外す**。予算は既定でクレジットを含めて集計する（APIの `IncludeCredit` の既定値は true）ため、そのままだと**クレジットが残っている間は利用額が0ドル扱いになり、アラートが鳴らない**。画面では「高度なオプション」ではなく、予算範囲のフィルター（「料金タイプ」など）として表示される場合がある [要確認: 画面の項目名]
   - 設定後の確認は `aws budgets describe-budgets --account-id <アカウントID> --profile vsl` で行える
   - CLIで設定する場合は、予算の定義に次の `FilterExpression` を加えて `aws budgets update-budget` を実行する（本プロジェクトではこの方法で設定済み。2026-10-29）

     ```json
     "FilterExpression": {"Not": {"Dimensions": {"Key": "RECORD_TYPE", "Values": ["Credit"]}}}
     ```
4. アラートの閾値
   - 実際のコストが50%（$10）
   - 実際のコストが100%（$20）
   - 予測コストが100%
   - 通知先: 自分のメールアドレス
5. 任意: **Cost Anomaly Detection**（無料）で、サービス単位の異常検知モニターを作っておく

予算は2つまで無料 [要確認]。

## 7. MacのCLIを `aws login` で設定する（IAMユーザー）

長期のアクセスキーを作らず、コンソールのサインインから一時的な認証情報を得る方式（AWS CLI 2.32.0以上。このMacには2.39.1が入っている）。

```bash
aws login --profile vsl
```

- 初回はリージョンを聞かれるので `ap-northeast-1` と入力する
- ブラウザが開くので、IAMユーザー `koki` でサインインする（rootではなく）

確認:

```bash
aws sts get-caller-identity --profile vsl
```

`"Arn": "arn:aws:iam::<アカウントID>:user/koki"` と表示されれば成功。

ログインの最後に `Configure AWS skills and the AWS MCP server for your AI coding agent(s)? [y/n/never]` と聞かれた場合は `n` と答える。AIエージェントにAWSを直接操作させる設定は、必要になった時点で改めて判断する（`never` を選ぶと今後は聞かれなくなる）。認証は最大12時間有効で、切れたら `aws login --profile vsl` をやり直す。

Terraformなど、まだこの方式に対応していないツールには、`~/.aws/config` に次のプロファイルを追加して使う。

```ini
[profile vsl-process]
credential_process = aws configure export-credentials --profile vsl --format process
region = ap-northeast-1
```

## 8. 有料プランへ切り替える（root）

**タイミング**: 手順6の予算アラートを設定した後、Phase 0b（GPU検証）を始める前。遅くとも、手順1で確認した無料プランの終了日より前に行う。

1. rootでサインイン
2. [Upgrade plan](https://console.aws.amazon.com/billing/home?#/freetier/upgrade) → 内容を確認して **Upgrade account**
3. 切り替え後、クレジット画面で残高が引き継がれていることを確認する

切り替え後は、クレジットを超えた分が課金される。使わないリソースを残さないこと。

## 9. GPUの提供状況を確認し、クォータを申請する（IAMユーザー）

### 9-1. 東京リージョンでg6.xlargeが使えるか確認する

```bash
aws ec2 describe-instance-type-offerings --profile vsl --region ap-northeast-1 --location-type availability-zone --filters Name=instance-type,Values=g6.xlarge,g5.xlarge --output table
```

確認結果（2026-10-29。2026-11-24に再確認し、同じだった）:

| タイプ | 提供されているAZ | vCPU | メモリ | GPU |
|---|---|---|---|---|
| g6.xlarge | ap-northeast-1a, 1c | 4 | 16 GiB | NVIDIA L4（約22GiB） |
| g5.xlarge | ap-northeast-1a, 1c | 4 | 16 GiB | NVIDIA A10G（約22GiB） |

提供されていても、その時点で空き容量があるとは限らない（特にSpot）。

### 9-2. クォータを申請する

申請前の値（2026-10-29）: オンデマンド・Spotとも **0 vCPU**。申請しないとGPUインスタンスを1台も起動できない。

1. [Service Quotas](https://console.aws.amazon.com/servicequotas/) → リージョンが東京であることを確認 → **Amazon Elastic Compute Cloud (Amazon EC2)**
2. 次の2つを検索し、それぞれ「クォータの引き上げをリクエスト」

| クォータ名 | 単位 | 申請値 | 理由 |
|---|---|---|---|
| Running On-Demand G and VT instances | vCPU | **8** | g6.xlarge（4 vCPU）を1台＋余裕 |
| All G and VT Spot Instance Requests | vCPU | **8** | 同上（Spotでのインデックス作成用） |

- 申請日: 2026-11-24（2つとも8 vCPU）。同じ日に承認され、CLIでも8.0になっていることを確認した
- 新しいアカウントでは、承認に数日かかったり、申請より少ない値で承認されたりすることがある
- 却下された場合は、サポートケースで用途（個人の機械学習推論の検証、使う時だけ起動、1台のみ）を説明して再申請する

---

## 写真を置く前に

S3のアカウント全体の公開ブロックやEBSの既定の暗号化など、写真をAWSに置く前に必要な設定は、[security.md](../security.md) のチェックリストにまとめている。

---

## やらないこと

- rootのアクセスキーを作る
- IAMユーザーに長期のアクセスキーを作る（CLIは `aws login`、GitHub ActionsはOIDCを使う）
- AWS Organizations・IAM Identity Center・Control Towerを有効にする（当面）
- 予算アラートを設定する前に有料プランへ切り替える
