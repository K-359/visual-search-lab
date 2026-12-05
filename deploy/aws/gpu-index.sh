#!/bin/bash
# Mac で実行: GPU機を起動して、未処理の画像のインデックスを作る。終わると GPU機は自分で終了する。
#   deploy/aws/gpu-index.sh <リビジョン> [--spot]
# CPU機は起動しておき、同じリビジョンを deploy.sh で反映しておく（PostgreSQL・Qdrant を tailnet に出すため）。
# 進み具合は Web 画面か /api/status で見る。GPU機のログは SSM で journalctl -u vsl-index。
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
export AWS_PROFILE="${AWS_PROFILE:-vsl}" AWS_REGION=ap-northeast-1

REV="${1:?リビジョンを指定する}"
[[ "$REV" =~ ^[0-9a-f]{12}$ ]] || { echo "リビジョンの形式が違う: $REV"; exit 1; }
market=()
[ "${2:-}" = "--spot" ] && market=(--instance-market-options 'MarketType=spot,SpotOptions={SpotInstanceType=one-time,InstanceInterruptionBehavior=terminate}')

tf() { terraform -chdir=deploy/terraform/main output "$@"; }
MODELS_BUCKET="$(tf -raw models_bucket)"
TEMPLATE="$(tf -raw gpu_launch_template)"
CPU_ID="$(tf -raw cpu_instance_id)"
SUBNETS="$(tf -json subnet_ids | jq -r '.[]')"

state="$(aws ec2 describe-instances --instance-ids "$CPU_ID" --query 'Reservations[0].Instances[0].State.Name' --output text)"
[ "$state" = running ] || { echo "CPU機が起動していない（$state）"; exit 1; }

# 空きのある GPU を、性能の高い順・AZ の順に試す（2026-12 時点で東京の g6・g5 は空きがないことが多い）
ID=""
for type in g6.xlarge g5.xlarge g4dn.xlarge; do
  for subnet in $SUBNETS; do
    if out="$(aws ec2 run-instances --launch-template "LaunchTemplateName=$TEMPLATE" --instance-type "$type" \
      --subnet-id "$subnet" ${market[@]+"${market[@]}"} --query 'Instances[0].InstanceId' --output text 2>&1)"; then
      ID="$out"
      echo "起動した: $ID（$type、$subnet）"
      break 2
    fi
    case "$out" in
      *InsufficientInstanceCapacity* | *Unsupported* | *SpotMaxPriceTooLow* | *capacity*) echo "空きなし: $type $subnet" ;;
      *) echo "$out"; exit 1 ;;
    esac
  done
done
[ -n "$ID" ] || { echo "どの GPU にも空きがなかった"; exit 1; }

echo "SSM につながるのを待つ"
aws ec2 wait instance-running --instance-ids "$ID"
until [ "$(aws ssm describe-instance-information --filters "Key=InstanceIds,Values=$ID" \
  --query 'InstanceInformationList[0].PingStatus' --output text)" = Online ]; do sleep 10; done

d="/opt/vsl/releases/$REV"
script="set -eu; mkdir -p $d; aws s3 cp --region $AWS_REGION s3://$MODELS_BUCKET/deploy/$REV.tgz $d.tgz; tar -xzf $d.tgz -C $d; rm -f $d.tgz; bash $d/host/gpu-setup.sh"
params="$(jq -cn --arg s "$script" '{commands: [$s], executionTimeout: ["3600"]}')"
cid="$(aws ssm send-command --instance-ids "$ID" --document-name AWS-RunShellScript \
  --comment "vsl gpu $REV" --parameters "$params" --query Command.CommandId --output text)"
while :; do
  sleep 10
  st="$(aws ssm get-command-invocation --command-id "$cid" --instance-id "$ID" --query Status --output text 2>/dev/null || echo Pending)"
  case "$st" in Pending | InProgress | Delayed) continue ;; esac
  break
done
aws ssm get-command-invocation --command-id "$cid" --instance-id "$ID" \
  --query '[StandardOutputContent,StandardErrorContent]' --output text | tail -40
echo "準備の結果: $st（GPU機: $ID）"
if [ "$st" != Success ]; then
  echo "準備に失敗した。調べ終わったら GPU機を削除する: aws ec2 terminate-instances --instance-ids $ID"
  exit 1
fi
