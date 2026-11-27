# 0016. AWSリソースにタグ project=visual-search-lab を付ける

- ステータス: Accepted
- 日付: 2026-11-27

## コンテキスト

- 同じAWSアカウント（CLIのプロファイル `vsl`）で、別プロジェクトの nebou-ogori もCDKでリソースを作ることになった
- タグがないと、どのリソースがどちらのものか、費用がどちらにかかっているかを区別できない
- nebou-ogori は、タグ `project=nebou-ogori` を付ける。スタック名は `NebouOgori*`、CDKのqualifierは `nebouogr`
- Phase 0b の準備で作ったセキュリティグループには、`Project=vsl` という別の形のタグが付いていた。タグのキーは大文字と小文字を区別するので、`Project` と `project` は別のキーとして扱われる

## 決定

- このプロジェクトで作るAWSリソースには、すべてタグ **`project=visual-search-lab`** を付ける
  - キーは nebou-ogori と同じ小文字の `project` にする
  - 請求設定で、コスト配分タグ `project` を有効にする。nebou-ogori の分と合わせて、後でまとめて行う
- Terraform では、AWSプロバイダの `default_tags` で付ける（[infrastructure.md](../infrastructure.md) 9章）
- CLIで作る場合は、作成コマンドの `--tags` や `--tag-specifications` で付ける。後から付けるのではなく、作るときに付ける
- 古い `Project=vsl` は使わない。付いているものは `project=visual-search-lab` に付け替える
- アカウント全体で共有しているものには付けない。IAMユーザー `koki`、グループ `Admins`、予算 `monthly-total`、Cost Anomaly Detection のモニター、デフォルトVPCが該当する
- nebou-ogori のリソースには触らない。スタック `NebouOgori*`、タグ `project=nebou-ogori`、CDKのブートストラップで作られるもの（qualifier `nebouogr`）が該当する

## 検討した案

| 案 | 長所 | 短所 |
|---|---|---|
| **タグで分ける（採用）** | すぐできる。費用もタグごとに集計できる | 付け忘れると混ざる |
| プロジェクトごとにアカウントを分ける（AWS Organizations） | 権限も費用も完全に分かれる | 当面は Organizations を使わない方針（[setup/aws-account.md](../setup/aws-account.md)） |

## 結果・影響

- 付け忘れを見つけるために、タグエディタや `aws resourcegroupstaggingapi get-resources` で、タグのないリソースを定期的に確認する
- 一部のリソースは、`default_tags` だけではタグが付かない。たとえば Auto Scaling グループから起動したインスタンスや、起動テンプレートの中身がそうなので、個別に指定する [要確認]
- IAMのタグは、費用の集計には使われない（IAMは無料）。どちらのプロジェクトのものかを見分けるために付ける
