#!/bin/bash
# GPU機の準備をして、indexer をバックグラウンドで動かす（deploy/aws/gpu-index.sh が SSM で実行する。root で動く）。
# 展開済みの配布物（/opt/vsl/releases/<リビジョン>）の中から実行する。
# indexer が終わると、GPU機は自分で終了（terminate）する（host/gpu-job.sh）。
set -euo pipefail

REL="$(cd "$(dirname "$0")/.." && pwd)"
REGION=ap-northeast-1
cd "$REL"
# shellcheck disable=SC1091
source ./release.env

echo "--- 1. GPU"
nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv,noheader

echo "--- 2. Tailscale に参加する（エフェメラル。削除されると tailnet からも消える）"
if [ ! -f /etc/yum.repos.d/tailscale.repo ]; then
  curl -fsSL -o /etc/yum.repos.d/tailscale.repo https://pkgs.tailscale.com/stable/amazon-linux/2023/tailscale.repo
fi
dnf install -y -q tailscale
systemctl enable --now tailscaled
if ! tailscale status >/dev/null 2>&1; then
  keyfile="$(mktemp /run/vsl-ts-key.XXXXXX)"
  aws ssm get-parameter --region "$REGION" --name /vsl/gpu/tailscale-authkey --with-decryption \
    --query Parameter.Value --output text | tr -d '\r\n' > "$keyfile"
  tailscale up --auth-key="file:$keyfile" --hostname=vsl-gpu
  rm -f "$keyfile"
fi
CPU_IP="$(tailscale ip -4 vsl-cpu)"
echo "vsl-cpu: $CPU_IP"
for port in 5432 6333; do
  timeout 5 bash -c "echo > /dev/tcp/$CPU_IP/$port" || { echo "vsl-cpu の $port につながらない"; exit 1; }
done

echo "--- 3. シークレットを SSM パラメータストアから書き出す"
install -d -m 0700 /opt/vsl/secrets
for name in postgres-password qdrant-api-key; do
  f="/opt/vsl/secrets/${name//-/_}"
  (umask 077 && aws ssm get-parameter --region "$REGION" --name "/vsl/gpu/$name" --with-decryption \
    --query Parameter.Value --output text | tr -d '\r\n' > "$f")
  [ -s "$f" ] || { echo "/vsl/gpu/$name が空"; exit 1; }
  chown 10001:10001 "$f" # ml のイメージはユーザー 10001 で動く
  chmod 0400 "$f"
done

echo "--- 4. 権限を確かめる（security.md。GPU機は原本を読めるが、書き込み・削除はできない）"
expect_denied() { # <説明> <コマンド...>
  local what=$1 out
  shift
  if out="$("$@" 2>&1)"; then
    echo "GPU機が $what できてしまった。IAM ロールを確かめる"; exit 1
  fi
  echo "$out" | grep -q AccessDenied || { echo "$what: 想定外のエラー: $out"; exit 1; }
  echo "拒否された: $what"
}
expect_denied "原本への書き込み" aws s3api put-object --region "$REGION" --bucket "$S3_BUCKET" --key originals/_gpu-permission-check
expect_denied "原本の削除" aws s3api delete-object --region "$REGION" --bucket "$S3_BUCKET" --key originals/_gpu-permission-check
expect_denied "サムネイルの読み取り" aws s3api get-object --region "$REGION" --bucket "$S3_BUCKET" --key thumbnails/_gpu-permission-check.webp /dev/null
expect_denied "CPU機のパラメータの読み取り" aws ssm get-parameter --region "$REGION" --name /vsl/cpu/postgres-password
aws s3api list-objects-v2 --region "$REGION" --bucket "$S3_BUCKET" --prefix originals/ --max-items 1 >/dev/null
echo "許可された: 原本の一覧"

echo "--- 5. モデルの重みとイメージを取得する"
mkdir -p /opt/vsl/models
aws s3 sync --region "$REGION" --only-show-errors "s3://$MODELS_BUCKET/hf/" /opt/vsl/models/
aws ecr get-login-password --region "$REGION" | docker login --username AWS --password-stdin "$ECR_REGISTRY"
docker pull --quiet "$ML_IMAGE"
docker logout "$ECR_REGISTRY" >/dev/null
# コンテナから GPU を使えるか（NVIDIA Container Toolkit と、PyTorch の CUDA 版がドライバーに合うか）
docker run --rm --gpus all --entrypoint python "$ML_IMAGE" \
  -c 'import torch; assert torch.cuda.is_available(); print("CUDA", torch.version.cuda, torch.cuda.get_device_name())'

# T4（g4dn）は bf16 に対応していないので fp16 にする。L4（g6）・A10G（g5）は bf16
TOKEN="$(curl -s -X PUT -H 'X-aws-ec2-metadata-token-ttl-seconds: 60' http://169.254.169.254/latest/api/token)"
ITYPE="$(curl -s -H "X-aws-ec2-metadata-token: $TOKEN" http://169.254.169.254/latest/meta-data/instance-type)"
case "$ITYPE" in g4dn.*) DTYPE=fp16 ;; *) DTYPE=bf16 ;; esac
echo "$ITYPE: $DTYPE"

cat > /opt/vsl/index.env <<ENV
POSTGRES_HOST=$CPU_IP
POSTGRES_PASSWORD_FILE=/run/secrets/postgres_password
QDRANT_URL=http://$CPU_IP:6333
QDRANT_API_KEY_FILE=/run/secrets/qdrant_api_key
STORAGE_BACKEND=s3
S3_BUCKET=$S3_BUCKET
AWS_DEFAULT_REGION=$REGION
HF_HOME=/models
MODEL_DTYPE=$DTYPE
ENV

echo "--- 6. indexer を動かす（systemd の vsl-index。ログは journalctl -u vsl-index）"
systemctl reset-failed vsl-index 2>/dev/null || true
systemd-run --unit vsl-index --collect -p StandardOutput=journal bash "$REL/host/gpu-job.sh" "$ML_IMAGE"
sleep 5
systemctl is-active vsl-index
