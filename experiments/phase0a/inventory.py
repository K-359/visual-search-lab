"""書き出したフォルダの中身を集計する（画像は開かず、ファイル名とサイズだけを見る）。

イメージキャプチャでの書き出し後に、件数が iPhone の写真アプリの表示と合うかを確認するために使う。

例:
    uv run python inventory.py /Volumes/VSL/iphone-export
"""

from __future__ import annotations

import argparse
import re
from collections import Counter, defaultdict
from pathlib import Path

from common import IMAGE_EXTS

VIDEO_EXTS = {".mov", ".mp4", ".m4v"}
EDITED = re.compile(r"^IMG_E\d+", re.IGNORECASE)  # 編集後の書き出し（例: IMG_E1234.HEIC）


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("root", type=Path)
    args = ap.parse_args()

    count: Counter[str] = Counter()
    size: defaultdict[str, int] = defaultdict(int)
    stems: defaultdict[str, set[str]] = defaultdict(set)
    edited = 0
    for p in args.root.rglob("*"):
        if not p.is_file() or p.name.startswith("."):
            continue
        ext = p.suffix.lower() or "(なし)"
        count[ext] += 1
        size[ext] += p.stat().st_size
        stems[str(p.with_suffix("")).lower()].add(ext)
        if ext in IMAGE_EXTS and EDITED.match(p.name):
            edited += 1

    print(f"{'拡張子':<8} {'件数':>8} {'サイズ(GB)':>11}")
    for ext, n in count.most_common():
        print(f"{ext:<8} {n:>8} {size[ext] / 1e9:>11.2f}")
    print(f"{'合計':<8} {sum(count.values()):>8} {sum(size.values()) / 1e9:>11.2f}")

    images = sum(n for ext, n in count.items() if ext in IMAGE_EXTS)
    videos = sum(n for ext, n in count.items() if ext in VIDEO_EXTS)
    live = sum(1 for exts in stems.values() if exts & IMAGE_EXTS and exts & VIDEO_EXTS)
    print()
    print(f"画像（検索対象の拡張子）: {images}")
    print(f"  うち編集後のコピー（IMG_E*）: {edited}")
    print(f"動画ファイル: {videos}")
    print(f"  うちLive Photosの動画部分（同名の画像あり）: {live}")
    print(f"  単独の動画（写真アプリの「ビデオ」に相当）: {videos - live}")
    others = sorted(ext for ext in count if ext not in IMAGE_EXTS | VIDEO_EXTS)
    if others:
        print(f"その他の拡張子: {', '.join(others)}")


if __name__ == "__main__":
    main()
