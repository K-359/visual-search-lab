#!/bin/bash
# GPU機で indexer を動かし、終わったら GPU機を終了（terminate）する（host/gpu-setup.sh が起動する）。
# 未処理の画像がなくなると indexer は終了する（--exit-when-empty）。
# 失敗したときは、SSM で原因を調べられるよう30分待ってから終了する。
set -uo pipefail
IMAGE="$1"

# GPU機には indexer しか置かないので、ホストのネットワークで動かす（tailnet の vsl-cpu に直接つなぐ）
docker run --rm --name vsl-indexer --gpus all --network host \
  --env-file /opt/vsl/index.env \
  -v /opt/vsl/models:/models:ro \
  -v /opt/vsl/secrets/postgres_password:/run/secrets/postgres_password:ro \
  -v /opt/vsl/secrets/qdrant_api_key:/run/secrets/qdrant_api_key:ro \
  "$IMAGE" python -m vsl.indexer --exit-when-empty
status=$?
echo "indexer の終了コード: $status"

[ "$status" -eq 0 ] || { echo "失敗したので30分後に終了する"; sleep 1800; }
tailscale logout || true
shutdown -h now
