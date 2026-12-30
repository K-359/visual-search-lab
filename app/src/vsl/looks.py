"""ピープルの代表写真を、写りの良さで選ぶ（ADR 0028）。

名前を付けた人の顔ごとに、頭から肩までを切り出して画像検索と同じモデルでベクトルにし、「素敵に写っている」などの言葉に
近く、「写りの悪い」などの言葉から遠いほど高い点を付ける。点は同じ人の写真の中で比べるためだけに使う（人どうしは比べない）。
点・写真の ID はログに出さず、数だけを出す。

採点は indexer が、インデックス待ちの写真がないときに1人分ずつ行う。並べるのは api（people.py）が行う。
"""

from __future__ import annotations

import io
import logging
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

import httpx
import numpy as np
from PIL import Image

from vsl.embedding import Embedder

log = logging.getLogger("vsl.looks")

# 言葉・切り出し方・はっきりさの測り方のどれかを変えたら上げる。版の違う点どうしは比べられないので、全部を採点し直す
VERSION = "v1"
SIDE = 448  # モデルに渡す切り抜きの長辺（px）
PER_PERSON = 60  # 1人あたり採点する顔の数。多くの日から、大きい顔を先に選ぶ
BATCH = 8

# 大人: その日の見栄え。髪・肌・表情・光・雰囲気を言葉にする
# 子ども: 見栄えは採点せず、楽しそうに笑っているかだけを見る
PROMPTS: dict[bool, tuple[list[str], list[str]]] = {
    False: (
        [
            "髪型が整っていて、素敵に写っている人の写真",
            "肌がきれいで表情が明るく、垢抜けた雰囲気の人の写真",
            "おしゃれをして、とても見栄えよく写っている人の写真",
            "a flattering portrait of a stylish, well-groomed person with great hair and glowing skin",
            "a photo of a person looking their best, charming and confident, in beautiful light",
        ],
        [
            "髪がぼさぼさで、疲れて暗い印象の人の写真",
            "無表情で写っている証明写真",
            "変な顔や半目で写ってしまった、写りの悪い人の写真",
            "an unflattering photo of a tired, gloomy person with messy hair and dull skin",
            "a plain ID photo of an expressionless person in harsh light",
        ],
    ),
    True: (
        ["楽しそうに笑っている子どもの写真", "a photo of a happy smiling child"],
        ["泣いている、または不機嫌な子どもの写真", "a blurry photo of a crying or upset child"],
    ),
}

# 写真の日付（listing.PHOTO_DATE と同じ決め方）。faces・people にも created_at があるので、images を i として書く
TAKEN = "COALESCE(i.taken_at, i.file_time, i.created_at AT TIME ZONE 'Asia/Tokyo')"

SIZE_WEIGHT = 0.3  # 同じくらいなら、大きく写っている方
SHARP_WEIGHT_CHILD = 0.5
BLUR_DROP = 0.15  # いちばんぼけている側から、後ろに回す割合
BLUR_MIN_FACES = 10  # 顔がこれより少なければ、ぼけでは外さない
SAME_SHOT_SEC = 60  # この秒数以内に撮った写真は連写とみなし、よい1枚だけを前に出す


def kind(is_child: bool) -> str:
    return f"{'child' if is_child else 'adult'}/{VERSION}"


KIND_SQL = f"CASE WHEN p.is_child THEN '{kind(True)}' ELSE '{kind(False)}' END"


# --- 並べる（api） --------------------------------------------------------------


def _z(x: np.ndarray) -> np.ndarray:
    sd = x.std()
    return (x - x.mean()) / sd if sd > 1e-9 else np.zeros_like(x)


def _order(rows: list[dict], is_child: bool) -> tuple[list[int], list[int]]:
    """代表に向く順の添字を、(はっきり写っている顔, ぼけた顔) に分けて返す。"""
    look, sharp, size = (np.array([r[k] for r in rows], dtype=float) for k in ("look", "look_sharp", "size_px"))
    score = _z(look) + SIZE_WEIGHT * _z(np.log(size))
    if is_child:
        score = score + SHARP_WEIGHT_CHILD * _z(np.log1p(sharp))
    blurry = sharp < np.quantile(sharp, BLUR_DROP) if len(rows) >= BLUR_MIN_FACES else np.zeros(len(rows), bool)
    order = sorted(range(len(rows)), key=lambda i: (-score[i], rows[i]["id"]))
    return [i for i in order if not blurry[i]], [i for i in order if blurry[i]]


def best(rows: list[dict], is_child: bool) -> int | None:
    """rank() の1位だけを返す（一覧で全員分を出すときに使う）。"""
    return rows[_order(rows, is_child)[0][0]]["id"] if rows else None


def rank(rows: list[dict], is_child: bool) -> list[int]:
    """1人分の採点済みの顔（id・look・look_sharp・size_px・taken）を、代表に向く順の ID にする。

    連写の2枚目からと、ぼけた顔は後ろに回す（なくしはしない）。
    """
    if not rows:
        return []
    clear, blurry = _order(rows, is_child)
    front, again, taken = [], [], []
    for i in clear:
        t = rows[i]["taken"]
        if any(abs((t - u).total_seconds()) <= SAME_SHOT_SEC for u in taken):
            again.append(i)
        else:
            front.append(i)
            taken.append(t)
    return [rows[i]["id"] for i in front + again + blurry]


# --- 採点する（indexer） ---------------------------------------------------------


def head(im: Image.Image, box: list[float]) -> Image.Image:
    """顔の枠から、髪と肩が入るところまで広げて切り出す。"""
    w, h = im.size
    x, y, bw, bh = box[0] * w, box[1] * h, box[2] * w, box[3] * h
    s = max(bw, bh)
    cx = x + bw / 2
    out = im.crop((round(max(cx - 1.3 * s, 0)), round(max(y - 0.8 * s, 0)),
                   round(min(cx + 1.3 * s, w)), round(min(y + bh + 1.2 * s, h))))
    scale = SIDE / max(out.size)
    return out.resize((max(round(out.width * scale), 32), max(round(out.height * scale), 32)), Image.Resampling.LANCZOS)


def sharpness(im: Image.Image, box: list[float]) -> float:
    import cv2

    w, h = im.size
    x0, y0 = round(box[0] * w), round(box[1] * h)
    face = im.crop((x0, y0, max(round((box[0] + box[2]) * w), x0 + 1), max(round((box[1] + box[3]) * h), y0 + 1)))
    gray = np.asarray(face.convert("L").resize((112, 112), Image.Resampling.LANCZOS))
    return float(cv2.Laplacian(gray, cv2.CV_64F).var())


def pending(conn) -> list[dict]:
    """まだ採点していない顔を、1人分だけ返す。本人が代表を選んでいない人を先にする。"""
    return conn.execute(
        f"""
        WITH f AS (
            SELECT f.id, f.person_id, f.image_id, f.box, f.look_kind, f.size_px * f.score AS s,
                   row_number() OVER (PARTITION BY f.person_id, ({TAKEN})::date
                                      ORDER BY f.size_px * f.score DESC, f.id) AS nth
            FROM faces f JOIN images i ON i.id = f.image_id
            WHERE f.person_id IS NOT NULL AND i.is_screenshot IS NOT TRUE
        ), r AS (  -- 同じ日の2枚目より、別の日の1枚目を先にする
            SELECT *, row_number() OVER (PARTITION BY person_id ORDER BY nth, s DESC, id) AS rn FROM f
        ), todo AS (
            SELECT r.id, r.person_id, r.image_id, r.box, p.is_child, (p.cover_face_id IS NOT NULL) AS chosen
            FROM r JOIN people p ON p.id = r.person_id
            WHERE r.rn <= {PER_PERSON} AND r.look_kind IS DISTINCT FROM {KIND_SQL}
        )
        SELECT * FROM todo WHERE person_id = (SELECT person_id FROM todo ORDER BY chosen, person_id LIMIT 1)
        ORDER BY image_id, id
        """
    ).fetchall()


Fetch = Callable[[dict], bytes]  # image_id を持つ行から、プレビューのバイト列を返す（スレッドから呼ぶ）


def from_api(base_url: str) -> Fetch:
    base = base_url.rstrip("/")

    def fetch(row: dict) -> bytes:
        res = httpx.get(f"{base}/api/images/{row['image_id']}/preview", timeout=60)
        res.raise_for_status()
        return res.content

    return fetch


def _temporary(e: Exception) -> bool:
    """api が起動中・再起動中など、写真のせいではない失敗か。"""
    return isinstance(e, httpx.TransportError) or (isinstance(e, httpx.HTTPStatusError) and e.response.status_code >= 500)


class Scorer:
    """名前を付けた人の顔を、1人分ずつ採点する。1人分がそろってから書くので、途中の点で代表が入れ替わらない。"""

    def __init__(self, conn, fetch: Fetch, embedder: Embedder, pool: ThreadPoolExecutor, stopper) -> None:
        self.conn, self.fetch, self.embedder, self.pool, self.stopper = conn, fetch, embedder, pool, stopper
        self.prompts: dict[bool, np.ndarray] = {}
        self.disabled = False

    def _direction(self, is_child: bool) -> np.ndarray:
        if is_child not in self.prompts:
            pos, neg = (self.embedder.embed_texts(t).mean(axis=0) for t in PROMPTS[is_child])
            self.prompts[is_child] = pos - neg
        return self.prompts[is_child]

    def _load(self, row: dict) -> tuple[Image.Image, float]:
        with Image.open(io.BytesIO(self.fetch(row))) as raw:
            im = raw.convert("RGB")
        return head(im, row["box"]), sharpness(im, row["box"])

    def step(self) -> int:
        """1人分を採点し、採点した顔の数を返す。することがなければ 0。"""
        if self.disabled:
            return 0
        rows = pending(self.conn)
        if not rows:
            return 0
        is_child, t = rows[0]["is_child"], time.perf_counter()
        done: list[tuple[int, float | None, float | None]] = []
        try:
            direction = self._direction(is_child)
            for i in range(0, len(rows), BATCH):
                if self.stopper.stopped:
                    return 0  # 書かずにやめる。次に動いたときに、この人からやり直す
                ok, images, sharp = [], [], []
                part = rows[i:i + BATCH]
                for row, fut in [(r, self.pool.submit(self._load, r)) for r in part]:
                    try:
                        im, s = fut.result()
                    except Exception as e:  # 消された・壊れたプレビューなど。点なしで記録し、やり直し続けない
                        if _temporary(e):
                            raise
                        done.append((row["id"], None, None))
                        continue
                    ok.append(row["id"])
                    images.append(im)
                    sharp.append(s)
                if ok:
                    v = self.embedder.embed_images(images)
                    v = v / np.linalg.norm(v, axis=1, keepdims=True)
                    done += [(f, float(x), s) for f, x, s in zip(ok, v @ direction, sharp, strict=True)]
        except Exception as e:
            if _temporary(e):
                log.warning("api からプレビューを受け取れません（%s）。待ってからやり直します", type(e).__name__)
                return 0
            # モデルの失敗。写真のインデックスは止めず、採点だけをやめる（コンテナを起動し直すと、また試す）
            log.exception("代表写真の採点に失敗しました。次に起動するまで採点しません")
            self.disabled = True
            return 0
        # 採点のあいだに外された顔や、「子ども」の印が変わった人には書かない
        self.conn.execute(
            f"""
            UPDATE faces f SET look = v.look, look_sharp = v.sharp, look_kind = {KIND_SQL}
            FROM unnest(%s::bigint[], %s::real[], %s::real[]) AS v(id, look, sharp), people p
            WHERE f.id = v.id AND p.id = f.person_id AND p.id = %s AND p.is_child = %s
            """,
            ([d[0] for d in done], [d[1] for d in done], [d[2] for d in done], rows[0]["person_id"], is_child),
        )
        log.info("代表写真のために顔 %d 個を採点しました（採点できない顔 %d 個、%.1f 秒）",
                 len(done), sum(d[1] is None for d in done), time.perf_counter() - t)
        return len(done)
