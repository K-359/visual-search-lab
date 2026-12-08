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
# 1つのパラメータを読んで、ファイルに書く（所有者 uid、権限 0400）
write_secret() { # <パラメータ名> <ファイル> <uid>
  local tmp="$2.tmp"
  (umask 077 && aws ssm get-parameter --region "$REGION" --name "$1" --with-decryption \
    --query Parameter.Value --output text | tr -d '\r\n' > "$tmp")
  [ -s "$tmp" ] || { echo "$1 が空"; exit 1; }
  chown "$3:$3" "$tmp"
  chmod 0400 "$tmp"
  mv "$tmp" "$2"
}
# api・thumbnailer はユーザー 10001 で動く。PostgreSQL と Qdrant は root のうちに読む
write_secret /vsl/cpu/postgres-password /opt/vsl/secrets/postgres_password 10001
write_secret /vsl/cpu/qdrant-api-key /opt/vsl/secrets/qdrant_api_key 10001
(umask 077 && printf 'service:\n  api_key: "%s"\n' "$(cat /opt/vsl/secrets/qdrant_api_key)" > /opt/vsl/secrets/qdrant_local.yaml)
chmod 0400 /opt/vsl/secrets/qdrant_local.yaml

echo "--- 3. モデルの重みをモデル用バケットから置く"
mkdir -p /data/models
aws s3 sync --region "$REGION" --only-show-errors "s3://$MODELS_BUCKET/hf/" /data/models/
du -sh /data/models

echo "--- 4. イメージを取得して起動する"
# api が Web 画面からの停止の目印を置く場所（ADR 0020）。コンテナより先に作る
install -m 0644 host/vsl-control.conf /etc/tmpfiles.d/vsl-control.conf
systemd-tmpfiles --create /etc/tmpfiles.d/vsl-control.conf
aws ecr get-login-password --region "$REGION" | docker login --username AWS --password-stdin "$ECR_REGISTRY"
compose=(docker compose --project-name vsl --env-file release.env -f compose.yaml -f compose.aws.yaml --profile ml)
"${compose[@]}" pull --quiet
"${compose[@]}" up -d --remove-orphans
# 動いているコンテナが使っていないイメージを消す。消さないと、ml のイメージ（6.5GB、上の層は共有）がデプロイのたびに /data にたまる。
# 前の版に戻すときは、ECR から取り直す（直近5個が残っている）
docker image prune --all --force | tail -1
docker logout "$ECR_REGISTRY" >/dev/null
ln -sfn "$REL" /opt/vsl/current

echo "--- 4b. PostgreSQL のバックアップのタイマー（ADR 0018）"
install -m 0755 host/backup.sh /usr/local/sbin/vsl-backup
install -m 0644 host/vsl-backup.service host/vsl-backup.timer /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now vsl-backup.timer

echo "--- 4c. 使われていなければ止めるタイマー（ADR 0019）"
install -m 0755 host/idle-stop.sh /usr/local/sbin/vsl-idle-stop
install -m 0644 host/vsl-idle-stop.service host/vsl-idle-stop.timer /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now vsl-idle-stop.timer
# Web 画面からの停止の依頼を見張る（ADR 0020）
install -m 0644 host/vsl-stop-request.path host/vsl-stop-request.service /etc/systemd/system/
systemctl daemon-reload
rm -f /run/vsl-control/stop-requested # 前の依頼が残っていたら、デプロイの直後に止まらないよう消す
systemctl enable --now vsl-stop-request.path

echo "--- 5. Tailscale で tailnet の中にだけ公開する"
# Web 画面（HTTPS）と、GPU機の indexer が使う PostgreSQL・Qdrant（TCP の転送）
tailscale serve --bg --https=443 http://127.0.0.1:8080 || echo "tailscale serve に失敗した。管理画面で HTTPS を有効にしてから実行し直す"
tailscale serve --bg --tcp=5432 tcp://127.0.0.1:5432
tailscale serve --bg --tcp=6333 tcp://127.0.0.1:6333
tailscale serve status

"${compose[@]}" ps --format 'table {{.Service}}\t{{.State}}\t{{.Status}}'
