#!/bin/bash
# PostgreSQL をダンプして、写真用バケットの backups/postgres/ に置く（ADR 0018）。
# vsl-backup.timer が起動の15分後と6時間ごとに、vsl-idle-stop が止める直前に実行する。手動では `sudo vsl-backup`。
# 写真用バケットのライフサイクルで、30日で消える。
set -euo pipefail
# shellcheck disable=SC1091
source /opt/vsl/current/release.env

tmp="$(mktemp /data/vsl-backup.XXXXXX)"
trap 'rm -f "$tmp"' EXIT
docker exec vsl-postgres-1 pg_dump -U vsl -d vsl --format=custom > "$tmp"
# 壊れたダンプを置かないよう、読めることを確かめてから置く
docker exec -i vsl-postgres-1 pg_restore --list < "$tmp" > /dev/null

key="backups/postgres/$(date -u +%Y%m%dT%H%M%SZ).dump"
aws s3 cp --region ap-northeast-1 --only-show-errors "$tmp" "s3://$S3_BUCKET/$key"
echo "置いた: $key（$(stat -c %s "$tmp") バイト）"
