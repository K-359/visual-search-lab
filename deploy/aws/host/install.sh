#!/bin/bash
# CPU機でアプリを起動する（deploy/aws/deploy.sh が SSM で実行する。root で動く）。
# 展開済みの配布物（/opt/vsl/releases/<リビジョン>）の中から実行する。何度実行しても同じ結果になる。
set -euo pipefail

REL="$(cd "$(dirname "$0")/.." && pwd)"
REGION=ap-northeast-1
cd "$REL"
# shellcheck disable=SC1091
source ./release.env # ECR_REGISTRY・MODELS_BUCKET などを読む

echo "--- 1. IMDS への通信を絞る（ADR 0015）"
install -m 0755 host/imds-guard.sh /usr/local/sbin/vsl-imds-guard
install -m 0644 host/vsl-imds-guard.service /etc/systemd/system/vsl-imds-guard.service
systemctl daemon-reload
systemctl enable vsl-imds-guard.service
systemctl restart vsl-imds-guard.service

echo "--- 2. シークレットを SSM パラメータストアから書き出す"
install -d -m 0700 /opt/vsl/secrets
umask 077
aws ssm get-parameter --region "$REGION" --name /vsl/cpu/postgres-password --with-decryption \
  --query Parameter.Value --output text | tr -d '\r\n' > /opt/vsl/secrets/postgres_password.tmp
[ -s /opt/vsl/secrets/postgres_password.tmp ] || { echo "パスワードが空"; exit 1; }
mv /opt/vsl/secrets/postgres_password.tmp /opt/vsl/secrets/postgres_password
# api・thumbnailer はユーザー 10001 で動く。postgres は root のうちに読む
chown 10001:10001 /opt/vsl/secrets/postgres_password
chmod 0400 /opt/vsl/secrets/postgres_password
umask 022

echo "--- 3. モデルの重みをモデル用バケットから置く"
mkdir -p /data/models
aws s3 sync --region "$REGION" --only-show-errors "s3://$MODELS_BUCKET/hf/" /data/models/
du -sh /data/models

echo "--- 4. イメージを取得して起動する"
aws ecr get-login-password --region "$REGION" | docker login --username AWS --password-stdin "$ECR_REGISTRY"
compose=(docker compose --project-name vsl --env-file release.env -f compose.yaml -f compose.aws.yaml --profile ml)
"${compose[@]}" pull --quiet
"${compose[@]}" up -d --remove-orphans
docker logout "$ECR_REGISTRY" >/dev/null
ln -sfn "$REL" /opt/vsl/current

echo "--- 5. Tailscale で HTTPS で公開する（tailnet の中だけ）"
tailscale serve --bg --https=443 http://127.0.0.1:8080 || echo "tailscale serve に失敗した。管理画面で HTTPS を有効にしてから実行し直す"

"${compose[@]}" ps --format 'table {{.Service}}\t{{.State}}\t{{.Status}}'
