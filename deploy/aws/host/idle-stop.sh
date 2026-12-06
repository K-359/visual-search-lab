#!/bin/bash
# 使われていなければ CPU機を止める（ADR 0019）。vsl-idle-stop.timer が5分ごとに実行する。
# shutdown で OS を止めると、EC2 では「停止」になる（EBS は残る）。IAM の権限は要らない。
#
# 次のすべてが成り立てば止める。1つでも成り立たなければ、理由を出して何もしない。
#   1. 起動から IDLE_MINUTES 分以上たっている
#   2. 最後の API へのアクセス（/api/healthz を除く）から IDLE_MINUTES 分以上たっている
#   3. tailnet に GPU機（vsl-gpu*）がオンラインでいない（indexer は API を通さないため）
#   4. 未処理のサムネイル（received）がない
#   5. バックアップが動いていない
#   6. /run/vsl-keep-awake がない（`sudo touch /run/vsl-keep-awake` で一時的に止めないようにできる。再起動で消える）
#
# 調べられなかった項目（コンテナが動いていないなど）は「使われていない」として扱う。
# 途中で止まっても、キューは次の起動で続きから処理される。止め忘れの費用の方を重く見る。
#
#   vsl-idle-stop --dry-run   # 判断だけ出して、止めない
set -uo pipefail

IDLE_MINUTES="${IDLE_MINUTES:-30}"
dry_run=false
[ "${1:-}" = "--dry-run" ] && dry_run=true

busy() { echo "使用中: $*"; exit 0; }

[ -e /run/vsl-keep-awake ] && busy "/run/vsl-keep-awake がある"

uptime_s="$(cut -d. -f1 /proc/uptime)"
[ "$uptime_s" -lt $((IDLE_MINUTES * 60)) ] && busy "起動から $((uptime_s / 60)) 分"

# api のアクセスログの行: "... INFO vsl.api: GET /api/search 200 316ms"
if logs="$(docker logs --since "${IDLE_MINUTES}m" vsl-api-1 2>&1)"; then
  n="$(grep -E ': (GET|POST|PUT|PATCH|DELETE) /' <<<"$logs" | grep -vc ' /api/healthz ')"
  [ "$n" -gt 0 ] && busy "直近 ${IDLE_MINUTES} 分に API へのアクセスが $n 件"
fi

if status="$(tailscale status --json 2>/dev/null)"; then
  gpus="$(python3 -c '
import json, sys
peers = (json.load(sys.stdin).get("Peer") or {}).values()
print(sum(1 for p in peers if p.get("HostName", "").startswith("vsl-gpu") and p.get("Online")))
' <<<"$status" 2>/dev/null || echo 0)"
  [ "$gpus" -gt 0 ] && busy "GPU機が $gpus 台オンライン"
fi

received="$(docker exec vsl-postgres-1 psql -U vsl -d vsl -tAc "SELECT count(*) FROM images WHERE status = 'received'" 2>/dev/null || echo 0)"
[ "${received:-0}" -gt 0 ] && busy "未処理のサムネイルが $received 枚"

systemctl is-active --quiet vsl-backup.service && busy "バックアップ中"

if $dry_run; then
  echo "使われていない（--dry-run なので止めない）"
  exit 0
fi
echo "使われていないので停止する（起動から $((uptime_s / 60)) 分）"
shutdown -h now
