"""候補の写真を api から読み、頭から肩までを切り出してベクトルにする。

ログには件数だけを出す。途中で止めても、続きから始められる。
"""

import io
import sys
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor

import cv2
import httpx
import numpy as np
from PIL import Image

from common import API, DATA, Candidate, candidates
from vsl import people
from vsl.config import get_settings
from vsl.embedding import make_embedder

SIDE = 448  # モデルに渡す切り抜きの長辺
IMAGES_PER_STEP = 16

# 大人: その日の見栄え。髪・肌・表情・光・雰囲気を言葉にし、逆の写真から遠いほど高くする
# 子ども: 見栄えは採点せず、楽しそうに笑っているかだけを見る
PROMPTS = {
    "adult_pos": [
        "髪型が整っていて、素敵に写っている人の写真",
        "肌がきれいで表情が明るく、垢抜けた雰囲気の人の写真",
        "おしゃれをして、とても見栄えよく写っている人の写真",
        "a flattering portrait of a stylish, well-groomed person with great hair and glowing skin",
        "a photo of a person looking their best, charming and confident, in beautiful light",
    ],
    "adult_neg": [
        "髪がぼさぼさで、疲れて暗い印象の人の写真",
        "無表情で写っている証明写真",
        "変な顔や半目で写ってしまった、写りの悪い人の写真",
        "an unflattering photo of a tired, gloomy person with messy hair and dull skin",
        "a plain ID photo of an expressionless person in harsh light",
    ],
    "child_pos": ["楽しそうに笑っている子どもの写真", "a photo of a happy smiling child"],
    "child_neg": ["泣いている、または不機嫌な子どもの写真", "a blurry photo of a crying or upset child"],
}


def head(im: Image.Image, box) -> Image.Image:
    """顔の枠から、髪と肩が入るところまで広げて切り出す。"""
    w, h = im.size
    x, y, bw, bh = box[0] * w, box[1] * h, box[2] * w, box[3] * h
    s = max(bw, bh)
    cx = x + bw / 2
    out = im.crop((round(max(cx - 1.3 * s, 0)), round(max(y - 0.8 * s, 0)),
                   round(min(cx + 1.3 * s, w)), round(min(y + bh + 1.2 * s, h))))
    scale = SIDE / max(out.size)
    return out.resize((max(round(out.width * scale), 32), max(round(out.height * scale), 32)), Image.Resampling.LANCZOS)


def sharpness(im: Image.Image, box) -> float:
    w, h = im.size
    face = im.crop((round(box[0] * w), round(box[1] * h), round((box[0] + box[2]) * w), round((box[1] + box[3]) * h)))
    gray = np.asarray(face.convert("L").resize((112, 112), Image.Resampling.LANCZOS))
    return float(cv2.Laplacian(gray, cv2.CV_64F).var())


def load(client: httpx.Client, image: str, cands: list[Candidate]) -> list[tuple[Candidate, Image.Image, float]]:
    res = client.get(f"{API}/api/images/{image}/preview")
    if res.status_code == 404:
        return []  # 候補を書き出した後に消された写真
    res.raise_for_status()
    with Image.open(io.BytesIO(res.content)) as raw:
        im = raw.convert("RGB")
    out = []
    for c in cands:
        (DATA / "faces" / f"{c.face}.webp").write_bytes(people.crop(res.content, list(c.box)))  # アプリの表示と同じ切り抜き
        out.append((c, head(im, c.box), sharpness(im, c.box)))
    return out


def main() -> None:
    if not API:
        sys.exit("VSL_API に api の URL を指定してください")
    (DATA / "faces").mkdir(parents=True, exist_ok=True)
    (DATA / "steps").mkdir(exist_ok=True)
    done = {int(i) for p in (DATA / "steps").glob("*.npz") for i in np.load(p)["face"]}
    by_image: dict[str, list[Candidate]] = defaultdict(list)
    for c in candidates():
        if c.face not in done:
            by_image[c.image].append(c)
    print(f"済み {len(done)} 個、残り {sum(map(len, by_image.values()))} 個（写真 {len(by_image)} 枚）", flush=True)

    emb = make_embedder(get_settings())
    np.savez(DATA / "prompts.npz", **{k: emb.embed_texts(v) for k, v in PROMPTS.items()})
    images, n, t0 = list(by_image.items()), 0, time.perf_counter()
    with httpx.Client(timeout=60, transport=httpx.HTTPTransport(retries=5)) as client, ThreadPoolExecutor(6) as pool:
        for i in range(0, len(images), IMAGES_PER_STEP):
            got = [x for xs in pool.map(lambda kv: load(client, *kv), images[i:i + IMAGES_PER_STEP]) for x in xs]
            if not got:
                continue
            vec = emb.embed_images([g[1] for g in got])
            faces = np.array([g[0].face for g in got])
            np.savez(DATA / "steps" / f"{faces[0]}.npz", face=faces, vec=vec, sharp=np.array([g[2] for g in got]))
            n += len(got)
            print(f"{n} 個、{n / (time.perf_counter() - t0):.2f} 個/秒", flush=True)
    print("終わりました", flush=True)


if __name__ == "__main__":
    main()
