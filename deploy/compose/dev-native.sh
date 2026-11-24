#!/bin/bash
# Mac 上で直接動かすプロセス（query-embedder・indexer・import-cli）に、開発用の接続先を渡して実行する。
#   deploy/compose/dev-native.sh python -m vsl.query_embedder
#   deploy/compose/dev-native.sh python -m vsl.indexer --exit-when-empty
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
export POSTGRES_HOST=localhost
export POSTGRES_PASSWORD_FILE="$ROOT/deploy/compose/secrets/postgres_password"
export QDRANT_URL=http://localhost:6333
export STORAGE_BACKEND=local
export STORAGE_LOCAL_ROOT="$ROOT/.data/storage"
export VSL_API=${VSL_API:-http://localhost:8080}
# 相対パスの引数がそのまま使えるよう、カレントディレクトリは変えない
exec uv run --project "$ROOT/app" --extra ml "$@"
