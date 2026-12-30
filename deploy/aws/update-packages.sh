#!/bin/bash
# Mac で実行: Python と npm の部品を、指定の範囲の中の最新にする（lockfile だけを変える。README の「週に1回のセキュリティの点検」）。
# 写真と検索の言葉のベクトルを決める部品は上げない。版が変わると、作ってあるインデックスとベクトルがずれるため（ADR 0017）。
# これらを上げるときは、合成画像でベクトルが変わらないことを確かめてから、別に行う。
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"

HOLD=(torch torchvision transformers sentence-transformers tokenizers qwen-vl-utils pillow pillow-heif opencv-python-headless)

locked() {
  python3 -I -c 'import sys, tomllib
print(next(p["version"] for p in tomllib.load(open("app/uv.lock", "rb"))["package"] if p["name"] == sys.argv[1]))' "$1"
}

args=()
for name in "${HOLD[@]}"; do
  version="$(locked "$name")"
  args+=(--upgrade-package "$name==$version")
done
uv lock --project app --upgrade "${args[@]}"
npm --prefix web update --package-lock-only --no-audit --no-fund
git diff --stat -- app/uv.lock web/package-lock.json
