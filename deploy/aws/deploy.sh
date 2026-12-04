#!/bin/bash
# Mac で実行: release.sh で作った配布物を、SSM で CPU機に展開して起動する（CPU機は起動しておく）。
#   deploy/aws/deploy.sh <リビジョン>
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
export AWS_PROFILE="${AWS_PROFILE:-vsl}" AWS_REGION=ap-northeast-1

REV="${1:?リビジョンを指定する（release.sh の最後に表示される）}"
[[ "$REV" =~ ^[0-9a-f]{12}$ ]] || { echo "リビジョンの形式が違う: $REV"; exit 1; }
tf() { terraform -chdir=deploy/terraform/main output -raw "$1"; }
ID="$(tf cpu_instance_id)"
MODELS_BUCKET="$(tf models_bucket)"

# SSM の AWS-RunShellScript は sh で動くので、pipefail は使わない
d="/opt/vsl/releases/$REV"
script="set -eu; mkdir -p $d; aws s3 cp --region $AWS_REGION s3://$MODELS_BUCKET/deploy/$REV.tgz $d.tgz; tar -xzf $d.tgz -C $d; rm -f $d.tgz; bash $d/host/install.sh"
params="$(jq -cn --arg s "$script" '{commands: [$s], executionTimeout: ["3600"]}')"
cid="$(aws ssm send-command --instance-ids "$ID" --document-name AWS-RunShellScript \
  --comment "vsl deploy $REV" --parameters "$params" --query Command.CommandId --output text)"
echo "SSM コマンド $cid を実行中（イメージの取得に数分かかる）"

while :; do
  sleep 10
  st="$(aws ssm get-command-invocation --command-id "$cid" --instance-id "$ID" --query Status --output text 2>/dev/null || echo Pending)"
  case "$st" in Pending | InProgress | Delayed) continue ;; esac
  break
done
aws ssm get-command-invocation --command-id "$cid" --instance-id "$ID" \
  --query '[StandardOutputContent,StandardErrorContent]' --output text
echo "結果: $st"
[ "$st" = Success ]
