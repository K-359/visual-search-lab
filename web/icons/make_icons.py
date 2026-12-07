"""Seek のアイコン（icon.svg と同じ絵）を PNG に書き出す。SVG を描ける道具がなくても動くよう、Pillow で描く。

    cd app && uv run python ../web/icons/make_icons.py

iOS はホーム画面で角を自動で丸めるので、PNG は角のない正方形にする（manifest の maskable にも使う）。
"""

from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parent.parent / "public"
SS = 8  # 縁をなめらかにするため、大きく描いてから縮める


def draw(size: int) -> Image.Image:
    s = size * SS / 96  # 96 の座標を実際の大きさに直す
    big = size * SS
    im = Image.new("RGBA", (big, big), "#0F6E56")

    back = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    ImageDraw.Draw(back).rounded_rectangle([30 * s, 20 * s, 74 * s, 64 * s], radius=8 * s, fill="#5DCAA5")
    back = back.rotate(-10, center=(52 * s, 42 * s), resample=Image.BICUBIC)
    im.alpha_composite(back)

    d = ImageDraw.Draw(im)
    d.rounded_rectangle([22 * s, 30 * s, 68 * s, 76 * s], radius=8 * s, fill="#FFFFFF")
    d.ellipse([31 * s, 39 * s, 41 * s, 49 * s], fill="#EF9F27")
    d.polygon([(26 * s, 70 * s), (40 * s, 54 * s), (49 * s, 63 * s), (55 * s, 57 * s), (64 * s, 70 * s)], fill="#1D9E75")
    return im.resize((size, size), Image.LANCZOS).convert("RGB")


for name, size in [("apple-touch-icon.png", 180), ("icon-192.png", 192), ("icon-512.png", 512)]:
    draw(size).save(OUT / name, optimize=True)
    print(name, size)
