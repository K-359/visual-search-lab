#!/bin/bash
# EC2 で bench.py を実行し、結果を results/ に保存する（SSM Run Command を使う。SSH・インバウンドの穴は不要）。
#
#   ./run_remote.sh <インスタンスID> setup          # Python・ライブラリ・モデルを入れる（初回だけ、10分ほど）
#   ./run_remote.sh <インスタンスID> env
#   ./run_remote.sh <インスタンスID> throughput --device cuda --max-sides 0,1024 --batch-sizes 4,8,16
#   ./run_remote.sh <インスタンスID> query-latency --device cpu --dtype fp32
#   ./run_remote.sh <インスタンスID> consistency --a cuda:bf16 --b cpu:fp32
#
# bench.py は gzip＋base64 にして小分けに送る（コマンドの長さの上限を避けるため）。
set -euo pipefail

ID=$1
shift
PROFILE=${VSL_AWS_PROFILE:-vsl}
REGION=ap-northeast-1
DIR=$(cd "$(dirname "$0")" && pwd)
mkdir -p "$DIR/results"

# 計測環境のライブラリは、Phase 0a・app と同じ版に固定する
PKGS="torch==2.15.0 torchvision==0.29.2 transformers==5.2.0 sentence-transformers==6.3.0 qwen-vl-utils==0.0.14 pillow==13.0.0 pillow-heif==1.8.1 numpy==2.5.5"
REVISION=bbd6cd4bf52cfc6716f752a2df80b2706720bd95

lines=("set -euo pipefail" "export HOME=/root HF_HOME=/opt/vsl/hf" "mkdir -p /opt/vsl && cd /opt/vsl")
if [ "$1" = setup ]; then
  lines+=(
    "export DEBIAN_FRONTEND=noninteractive"
    "apt-get update -q && apt-get install -y -q python3-venv"
    "[ -x boot/bin/uv ] || (python3 -m venv boot && boot/bin/pip install -q uv==0.13.9)"
    "boot/bin/uv venv --python 3.12 --allow-existing venv"
    "boot/bin/uv pip install --python venv/bin/python -q $PKGS"
    "venv/bin/python -c \"from huggingface_hub import snapshot_download as s; print(s('tencent/WeMM-Embedding-2B', revision='$REVISION'))\""
    "df -h / | tail -1"
  )
else
  lines+=(": > bench.py.gz.b64")
  while IFS= read -r chunk || [ -n "$chunk" ]; do  # 最後の行には改行がない
    lines+=("printf '%s' '$chunk' >> bench.py.gz.b64")
  done < <(gzip -9c "$DIR/bench.py" | base64 | tr -d '\n' | fold -w 2000)
  lines+=("base64 -d < bench.py.gz.b64 | gunzip > bench.py")
  args=$(printf '%q ' "$@")
  lines+=("HF_HUB_OFFLINE=1 venv/bin/python bench.py $args 2>/opt/vsl/bench.err || { tail -40 /opt/vsl/bench.err >&2; exit 1; }")
fi

params=$(python3 -c 'import json,sys; print(json.dumps({"commands": sys.argv[1:], "executionTimeout": ["7200"]}))' "${lines[@]}")
cmd_id=$(aws ssm send-command --profile "$PROFILE" --region "$REGION" --instance-ids "$ID" \
  --document-name AWS-RunShellScript --comment "vsl phase0b $1" --parameters "$params" \
  --query Command.CommandId --output text)
echo "送信しました: $cmd_id（終わるまで待ちます）" >&2

while :; do
  status=$(aws ssm get-command-invocation --profile "$PROFILE" --region "$REGION" --command-id "$cmd_id" \
    --instance-id "$ID" --query Status --output text 2>/dev/null || echo Pending)
  case "$status" in Pending | InProgress | Delayed) sleep 10 ;; *) break ;; esac
done

out="$DIR/results/$(date +%Y%m%d-%H%M%S)-$1.json"
aws ssm get-command-invocation --profile "$PROFILE" --region "$REGION" --command-id "$cmd_id" \
  --instance-id "$ID" --query StandardOutputContent --output text | tee "$out"
if [ "$status" != Success ]; then
  echo "失敗しました（$status）:" >&2
  aws ssm get-command-invocation --profile "$PROFILE" --region "$REGION" --command-id "$cmd_id" \
    --instance-id "$ID" --query StandardErrorContent --output text >&2
  exit 1
fi
echo "結果を保存しました: $out" >&2
