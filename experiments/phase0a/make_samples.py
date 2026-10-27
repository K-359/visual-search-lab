"""動作確認用の合成画像と評価セットを作る（個人の写真が手元に来るまでのスモークテスト用）。

例:
    uv run python make_samples.py data/samples
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

import common  # noqa: F401  HEIC の保存に pillow-heif の登録が必要

FONT = "/System/Library/Fonts/ヒラギノ角ゴシック W3.ttc"
MONO = "/System/Library/Fonts/Menlo.ttc"


def font(path: str, size: int) -> ImageFont.FreeTypeFont:
    try:
        return ImageFont.truetype(path, size)
    except OSError:
        return ImageFont.load_default(size)


def sunset() -> Image.Image:
    im = Image.new("RGB", (1200, 800))
    d = ImageDraw.Draw(im)
    for y in range(480):  # 空: 紫 → オレンジ
        t = y / 480
        d.line([(0, y), (1200, y)], fill=(int(120 + 135 * t), int(60 + 90 * t), int(140 - 100 * t)))
    d.ellipse([520, 380, 680, 540], fill=(255, 200, 80))
    d.rectangle([0, 480, 1200, 800], fill=(30, 50, 90))  # 海
    for y in range(500, 800, 18):
        d.line([(560, y), (640, y)], fill=(230, 150, 70), width=3)
    return im


def blue_sky() -> Image.Image:
    im = Image.new("RGB", (1200, 800), (90, 160, 235))
    d = ImageDraw.Draw(im)
    for x, y, w in [(150, 150, 300), (600, 250, 380), (300, 450, 260), (850, 120, 220)]:
        d.ellipse([x, y, x + w, y + w // 2], fill=(250, 250, 250))
    return im


def receipt() -> Image.Image:
    im = Image.new("RGB", (600, 1000), (245, 245, 240))
    d = ImageDraw.Draw(im)
    lines = ["領収書", "", "らーめん 一番", "2026年10月1日", "", "醤油ラーメン   900円", "餃子           300円", "", "合計         ¥1,200"]
    for i, s in enumerate(lines):
        d.text((60, 80 + i * 70), s, fill=(20, 20, 20), font=font(FONT, 44 if i == 0 else 34))
    return im


def terminal_error() -> Image.Image:
    im = Image.new("RGB", (1400, 800), (25, 25, 30))
    d = ImageDraw.Draw(im)
    lines = [
        ("$ curl http://localhost:8000/api/search", (200, 200, 200)),
        ("curl: (7) Failed to connect to localhost port 8000", (240, 90, 90)),
        ("Error: connect ECONNREFUSED 127.0.0.1:8000", (240, 90, 90)),
        ("Traceback (most recent call last):", (240, 90, 90)),
        ('  File "app.py", line 42, in <module>', (200, 200, 200)),
        ("ConnectionRefusedError: [Errno 61] Connection refused", (240, 90, 90)),
    ]
    for i, (s, c) in enumerate(lines):
        d.text((40, 40 + i * 60), s, fill=c, font=font(MONO, 30))
    return im


def diagram() -> Image.Image:
    im = Image.new("RGB", (1400, 800), (255, 255, 255))
    d = ImageDraw.Draw(im)
    boxes = {"Ingress": (80, 340), "API Pod": (460, 340), "Qdrant": (860, 180), "PostgreSQL": (860, 500)}
    for name, (x, y) in boxes.items():
        d.rounded_rectangle([x, y, x + 300, y + 120], radius=16, outline=(50, 100, 200), width=5, fill=(230, 240, 255))
        d.text((x + 30, y + 40), name, fill=(20, 40, 90), font=font(FONT, 36))
    for (x1, y1), (x2, y2) in [((380, 400), (460, 400)), ((760, 380), (860, 240)), ((760, 420), (860, 560))]:
        d.line([(x1, y1), (x2, y2)], fill=(50, 50, 50), width=5)
    d.text((80, 60), "Kubernetes Architecture", fill=(0, 0, 0), font=font(FONT, 48))
    return im


def curry() -> Image.Image:
    im = Image.new("RGB", (1000, 1000), (180, 140, 100))  # テーブル
    d = ImageDraw.Draw(im)
    d.ellipse([100, 100, 900, 900], fill=(250, 250, 250))  # 皿
    d.ellipse([180, 220, 560, 780], fill=(255, 252, 240))  # ご飯
    d.chord([420, 180, 840, 820], 270, 90, fill=(170, 100, 30))  # ルー
    for x, y in [(600, 380), (700, 500), (620, 620)]:
        d.ellipse([x, y, x + 60, y + 50], fill=(230, 120, 40))  # にんじん
    return im


SAMPLES = {
    "sunset.jpg": (sunset, "travel", "夕焼けの海辺で撮った写真"),
    "sky.png": (blue_sky, "travel", "青空と白い雲"),
    "receipt.heic": (receipt, "document", "ラーメン屋のレシート"),
    "terminal_error.png": (terminal_error, "screenshot", "エラーメッセージのスクリーンショット"),
    "k8s_diagram.png": (diagram, "screenshot", "Kubernetesのアーキテクチャ図"),
    "curry.jpg": (curry, "food", "カレーライス"),
}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("out_dir", type=Path)
    ap.add_argument("--eval-out", type=Path, default=Path("eval/samples.jsonl"))
    args = ap.parse_args()

    args.out_dir.mkdir(parents=True, exist_ok=True)
    args.eval_out.parent.mkdir(parents=True, exist_ok=True)
    with args.eval_out.open("w") as f:
        for i, (name, (make, category, query)) in enumerate(SAMPLES.items(), 1):
            make().save(args.out_dir / name)
            f.write(json.dumps({"id": f"s{i:03d}", "query": query, "category": category, "relevant": [name]}, ensure_ascii=False) + "\n")
    print(f"{len(SAMPLES)} 枚を {args.out_dir} に、評価セットを {args.eval_out} に書き出しました")


if __name__ == "__main__":
    main()
