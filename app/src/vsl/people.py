"""名前を付けた人と、名前のない顔のまとまり（ADR 0025）。

顔のまとまりは `python -m vsl.faces cluster` が faces.cluster に書く。名前を付けると people に人ができ、
そのまとまりの顔が人に結び付く（faces.person_id）。顔の切り抜きは保存せず、プレビューから作る（ADR 0026）。
"""

from __future__ import annotations

import io

import psycopg
from PIL import Image

from vsl.listing import PHOTO_DATE

FACE_SIDE = 192  # 画面に出す顔の切り抜きの一辺（px）
FACE_MARGIN = 0.35  # 顔の枠の外側に足す余白（枠の大きさに対する割合）
MIN_CLUSTER = 3  # これより小さいまとまりは画面に出さない

# 代表の顔: 大きくて検出のスコアが高いもの
_BEST = "f.size_px * f.score DESC, f.id"
_BEST2 = "f2.size_px * f2.score DESC, f2.id"


class NameTaken(ValueError):
    pass


def list_people(conn) -> list[dict]:
    """名前を付けた人（写真の多い順）。"""
    return conn.execute(
        f"""
        SELECT p.id, p.name, count(DISTINCT f.image_id) AS photos,
               (SELECT f2.id FROM faces f2 WHERE f2.person_id = p.id AND f2.assigned_by <> 'auto'
                ORDER BY {_BEST2} LIMIT 1) AS cover_face_id
        FROM people p LEFT JOIN faces f ON f.person_id = p.id
        GROUP BY p.id ORDER BY photos DESC, p.name
        """
    ).fetchall()


def list_clusters(conn, min_size: int = MIN_CLUSTER, limit: int = 60) -> list[dict]:
    """名前のない顔のまとまり（大きい順）。"""
    return conn.execute(
        f"""
        SELECT cluster, count(*) AS faces, count(DISTINCT image_id) AS photos,
               (SELECT f.id FROM faces f WHERE f.cluster = c.cluster AND f.person_id IS NULL
                ORDER BY {_BEST} LIMIT 1) AS cover_face_id
        FROM faces c WHERE cluster IS NOT NULL AND person_id IS NULL
        GROUP BY cluster HAVING count(*) >= %s ORDER BY count(*) DESC, cluster LIMIT %s
        """,
        (min_size, limit),
    ).fetchall()


def cluster_faces(conn, cluster: int, limit: int = 24) -> list[int]:
    """まとまりの顔（名前を付ける前に、同じ人か見て確かめる）。"""
    rows = conn.execute(
        f"SELECT f.id FROM faces f WHERE f.cluster = %s AND f.person_id IS NULL ORDER BY {_BEST} LIMIT %s",
        (cluster, limit),
    ).fetchall()
    return [r["id"] for r in rows]


def name_cluster(conn, cluster: int, name: str) -> tuple[dict, int]:
    """まとまりに名前を付ける。同じ名前の人がいれば、その人に足す。(人, 結び付けた顔の数) を返す。"""
    name = name.strip()
    with conn.transaction():
        person = conn.execute(
            "INSERT INTO people (name) VALUES (%s) ON CONFLICT (name) DO UPDATE SET name = EXCLUDED.name"
            " RETURNING id, name",
            (name,),
        ).fetchone()
        n = conn.execute(
            "UPDATE faces SET person_id = %s, assigned_by = 'cluster', cluster = NULL"
            " WHERE cluster = %s AND person_id IS NULL",
            (person["id"], cluster),
        ).rowcount
    return person, n


def rename(conn, person_id: int, name: str) -> dict | None:
    try:
        return conn.execute(
            "UPDATE people SET name = %s WHERE id = %s RETURNING id, name", (name.strip(), person_id)
        ).fetchone()
    except psycopg.errors.UniqueViolation:
        raise NameTaken(name) from None


def get_person(conn, person_id: int) -> dict | None:
    return conn.execute("SELECT id, name FROM people WHERE id = %s", (person_id,)).fetchone()


def person_images(conn, person_id: int, limit: int, offset: int) -> tuple[list[dict], int]:
    """その人が写っている写真（写真の日付の新しい順）と、全部の枚数。"""
    total = conn.execute(
        "SELECT count(DISTINCT image_id) AS n FROM faces WHERE person_id = %s", (person_id,)
    ).fetchone()["n"]
    rows = conn.execute(
        f"""
        SELECT i.* FROM images i
        WHERE i.id IN (SELECT image_id FROM faces WHERE person_id = %s)
        ORDER BY {PHOTO_DATE} DESC, i.id LIMIT %s OFFSET %s
        """,
        (person_id, limit, offset),
    ).fetchall()
    return rows, total


def face_for_crop(conn, face_id: int) -> dict | None:
    return conn.execute(
        "SELECT f.box, i.sha256 FROM faces f JOIN images i ON i.id = f.image_id WHERE f.id = %s", (face_id,)
    ).fetchone()


def crop(preview: bytes, box: list[float]) -> bytes:
    """プレビューから顔のまわりを正方形に切り抜いた WebP を返す。"""
    with Image.open(io.BytesIO(preview)) as im:
        im = im.convert("RGB")
        w, h = im.size
        x, y, bw, bh = box[0] * w, box[1] * h, box[2] * w, box[3] * h
        side = max(bw, bh) * (1 + 2 * FACE_MARGIN)
        cx, cy = x + bw / 2, y + bh / 2
        side = min(side, w, h)
        left = min(max(cx - side / 2, 0), w - side)
        top = min(max(cy - side / 2, 0), h - side)
        face = im.crop((round(left), round(top), round(left + side), round(top + side)))
        face = face.resize((FACE_SIDE, FACE_SIDE), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        face.save(buf, "WEBP", quality=80)
    return buf.getvalue()

