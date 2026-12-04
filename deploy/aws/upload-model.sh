#!/bin/bash
# Mac で実行: Hugging Face のキャッシュにあるモデルを、モデル用バケットに置く（約5GB、初回とモデルを変えたときだけ）。
# CPU機は HF_HUB_OFFLINE=1 で動かすので、キャッシュと同じ配置（hub/models--…/snapshots/<リビジョン>/）で置く。
# リビジョンは app/src/vsl/config.py の MODEL_REVISION と同じにする。
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
export AWS_PROFILE="${AWS_PROFILE:-vsl}" AWS_REGION=ap-northeast-1

MODEL_DIR="models--tencent--WeMM-Embedding-2B"
REVISION="bbd6cd4bf52cfc6716f752a2df80b2706720bd95"
SNAP="$HOME/.cache/huggingface/hub/$MODEL_DIR/snapshots/$REVISION"
[ -d "$SNAP" ] || { echo "モデルがキャッシュにない: $SNAP"; exit 1; }

MODELS_BUCKET="$(terraform -chdir=deploy/terraform/main output -raw models_bucket)"
DEST="s3://$MODELS_BUCKET/hf/hub/$MODEL_DIR"

# キャッシュのファイルは blobs/ へのシンボリックリンクなので、実体を置く（aws s3 sync の既定）
aws s3 sync --only-show-errors "$SNAP/" "$DEST/snapshots/$REVISION/"
printf '%s' "$REVISION" | aws s3 cp - "$DEST/refs/main"
aws s3 ls --recursive --summarize --human-readable "$DEST/" | tail -2
