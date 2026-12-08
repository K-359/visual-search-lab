#!/bin/bash
# 使われていなければ CPU機を止める（ADR 0019）。vsl-idle-stop.timer が5分ごとに実行する。
# shutdown で OS を止めると、EC2 では「停止」になる（EBS は残る）。IAM の権限は要らない。
#
# 次のすべてが成り立てば止める。1つでも成り立たなければ、理由を出して何もしない。
#   1. 起動から IDLE_MINUTES 分以上たっている
#   2. 最後の API へのアクセス（/api/healthz を除く）から IDLE_MINUTES 分以上たっている
#   3. tailnet に GPU機（vsl-gpu*）がオンラインでいない（indexer は API を通さないため）
#   4. 未処理のサムネイル（received）がない
#   5. CPU機の indexer が動いていて、インデックス待ち（thumbnailed）が残っている、ではない（ADR 0021）
#   6. faces が動いていて、顔を探していない写真が残っている、ではない（ADR 0025）
#   7. バックアップが動いていない
#   8. /run/vsl-keep-awake がない（`sudo touch /run/vsl-keep-awake` で一時的に止めないようにできる。再起動で消える）
#
# 調べられなかった項目（コンテナが動いていないなど）は「使われていない」として扱う。
# 途中で止まっても、キューは次の起動で続きから処理される。止め忘れの費用の方を重く見る。
# 止める直前に PostgreSQL をバックアップする（最後に使ったときの変更を、次の起動まで待たずに残す）。
#
# Web 画面から停止を頼まれたとき（ADR 0020）は、vsl-stop-request.path が --requested で実行する。
# 頼まれているので 1・2・4 は見ず、3・5・6・7・8 だけを見る。結果は /run/vsl-control/result に書き、api が画面に出す。
#
#   vsl-idle-stop --dry-run     # 判断だけ出して、止めない
#   vsl-idle-stop --requested   # Web 画面からの停止の依頼として判断する
set -uo pipefail

IDLE_MINUTES="${IDLE_MINUTES:-30}"
CONTROL=/run/vsl-control
mode="${1:-}"
dry_run=false
requested=false
case "$mode" in
  --dry-run) dry_run=true ;;
  --requested) requested=true; rm -f "$CONTROL/stop-requested" ;;
esac

# 頼まれたときは、api が待っている結果のファイルにも書く
answer() {
  if $requested; then
    printf '%s\n' "$1" > "$CONTROL/result.tmp" && mv "$CONTROL/result.tmp" "$CONTROL/result"
  fi
}
busy() { echo "使用中: $*"; answer "busy: $*"; exit 0; }

[ -e /run/vsl-keep-awake ] && busy "保守の作業中（/run/vsl-keep-awake がある）"

uptime_s="$(cut -d. -f1 /proc/uptime)"
if ! $requested; then
  [ "$uptime_s" -lt $((IDLE_MINUTES * 60)) ] && busy "起動から $((uptime_s / 60)) 分"

  # api のアクセスログの行: "... INFO vsl.api: GET /api/search 200 316ms"
  if logs="$(docker logs --since "${IDLE_MINUTES}m" vsl-api-1 2>&1)"; then
    n="$(grep -E ': (GET|POST|PUT|PATCH|DELETE) /' <<<"$logs" | grep -vc ' /api/healthz ')"
    [ "$n" -gt 0 ] && busy "直近 ${IDLE_MINUTES} 分に API へのアクセスが $n 件"
  fi
fi

if status="$(tailscale status --json 2>/dev/null)"; then
  gpus="$(python3 -c '
import json, sys
peers = (json.load(sys.stdin).get("Peer") or {}).values()
print(sum(1 for p in peers if p.get("HostName", "").startswith("vsl-gpu") and p.get("Online")))
' <<<"$status" 2>/dev/null || echo 0)"
  [ "$gpus" -gt 0 ] && busy "GPU機がインデックスを作成中"
fi

if ! $requested; then
  received="$(docker exec vsl-postgres-1 psql -U vsl -d vsl -tAc "SELECT count(*) FROM images WHERE status = 'received'" 2>/dev/null || echo 0)"
  [ "${received:-0}" -gt 0 ] && busy "未処理のサムネイルが $received 枚"
fi

# indexer が止まっている（壊れている）ときは待たない。失敗が続く画像は MAX_ATTEMPTS 回で failed になり、待ちから外れる
if [ "$(docker inspect -f '{{.State.Running}}' vsl-indexer-1 2>/dev/null)" = true ]; then
  pending="$(docker exec vsl-postgres-1 psql -U vsl -d vsl -tAc "SELECT count(*) FROM images WHERE status = 'thumbnailed'" 2>/dev/null || echo 0)"
  [ "${pending:-0}" -gt 0 ] && busy "インデックスを作成中、残り $pending 枚"
fi

if [ "$(docker inspect -f '{{.State.Running}}' vsl-faces-1 2>/dev/null)" = true ]; then
  faces="$(docker exec vsl-postgres-1 psql -U vsl -d vsl -tAc "SELECT count(*) FROM images WHERE faces_at IS NULL AND status IN ('thumbnailed', 'indexed')" 2>/dev/null || echo 0)"
  [ "${faces:-0}" -gt 0 ] && busy "顔を探している、残り $faces 枚"
fi

systemctl is-active --quiet vsl-backup.service && busy "バックアップ中"

if $dry_run; then
  echo "使われていない（--dry-run なので止めない）"
  exit 0
fi
if $requested; then
  echo "Web 画面から頼まれたので停止する（起動から $((uptime_s / 60)) 分）"
  answer "stopping"
  sleep 5 # api が結果を読んで画面に返す時間
else
  echo "使われていないので停止する（起動から $((uptime_s / 60)) 分）"
fi
# 失敗しても止める。止め忘れの費用の方を重く見る
systemctl start vsl-backup.service || echo "止める前のバックアップに失敗した（journalctl -u vsl-backup で確かめる）"
shutdown -h now
