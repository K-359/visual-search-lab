#!/bin/bash
# 除外候補の洗い出し（Embedding → OCR）をまとめて実行する。
#
# Ctrl-C で止めても、同じコマンドでもう一度実行すれば続きから再開する。
# 止めたときにやり直しになるのは、処理中の数十枚だけ。
#
# 例:
#   ./scan_exclusions.sh
#   ./scan_exclusions.sh /Volumes/VSL/iphone-export /Volumes/VSL/runs/2b-512
set -euo pipefail

SRC=${1:-/Volumes/VSL/iphone-export}
RUN=${2:-/Volumes/VSL/runs/2b-512}

cd "$(dirname "$0")"
if [ ! -d "$SRC" ]; then
  echo "$SRC が見つかりません。SSDを接続してください。" >&2
  exit 1
fi

# このスクリプトが動いている間はMacをスリープさせない（ディスプレイは消えてよい。蓋は閉じない）
caffeinate -is -w $$ &

# caffeinate や uv run を挟むと Ctrl-C が Python に届かないことがあったため、仮想環境の Python を直接使う
uv sync --quiet
PY=.venv/bin/python

"$PY" embed_images.py "$SRC" --out "$RUN" --max-side 512
"$PY" ocr_scan.py "$RUN"

echo "完了しました。次は review_exclusions.py で候補を確認します（docs/setup/photo-exclusion.md）。"
