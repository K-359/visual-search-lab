"""名前を付けた人と、名前のない顔のまとまり（ADR 0025）。

顔のまとまりは `python -m vsl.faces cluster` が faces.cluster に書く。名前を付けると people に人ができ、
そのまとまりの顔が人に結び付く（faces.person_id）。顔の切り抜きは保存せず、プレビューから作る（ADR 0026）。
"""

from __future__ import annotations

import io
import re
from dataclasses import dataclass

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


# --- 検索の言葉から名前を読む ----------------------------------------------------

# 名前のあとに付きやすい呼び方。Embedding に渡す言葉からは、名前と一緒に除く
_HONORIFIC = r"(?:さん|ちゃん|くん|君|さま|様)?(?:の|と|が|は)?"


@dataclass(frozen=True)
class PersonQuery:
    id: int
    name: str
    rest: str  # 名前を除いた言葉（Embedding に渡す）。空なら名前だけで探している


def find_in_query(conn, q: str) -> PersonQuery | None:
    """q に含まれる、名前を付けた人のうち、いちばん長い名前を返す。"""
    hits = [r for r in conn.execute("SELECT id, name FROM people").fetchall() if r["name"] in q]
    if not hits:
        return None
    best = max(hits, key=lambda r: (len(r["name"]), -r["id"]))
    rest = re.sub(re.escape(best["name"]) + _HONORIFIC, " ", q, count=1)
    return PersonQuery(best["id"], best["name"], " ".join(rest.split()))


def image_ids(conn, person_id: int) -> list:
    """その人が写っている写真の ID（Qdrant の点の ID と同じ）。"""
    rows = conn.execute("SELECT DISTINCT image_id FROM faces WHERE person_id = %s", (person_id,)).fetchall()
    return [r["image_id"] for r in rows]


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


def rename(conn, person_id: int, name: str, merge: bool = False) -> dict | None:
    """名前を変える。同じ名前の人がいれば、merge のときはその人にまとめ（この人は消える）、そうでなければ NameTaken。"""
    name = name.strip()
    other = conn.execute("SELECT id, name FROM people WHERE name = %s AND id <> %s", (name, person_id)).fetchone()
    if other:
        if not merge:
            raise NameTaken(name)
        return merge_into(conn, person_id, other["id"])
    try:
        return conn.execute("UPDATE people SET name = %s WHERE id = %s RETURNING id, name", (name, person_id)).fetchone()
    except psycopg.errors.UniqueViolation:
        raise NameTaken(name) from None


def merge_into(conn, person_id: int, into_id: int) -> dict | None:
    """person_id の顔を into_id に移し、person_id を消す。"""
    with conn.transaction():
        if not conn.execute("SELECT 1 FROM people WHERE id = %s", (person_id,)).fetchone():
            return None
        conn.execute("UPDATE faces SET person_id = %s WHERE person_id = %s", (into_id, person_id))
        # 「この人ではない」は、まとめた先の人にも引き継ぐ
        conn.execute(
            "INSERT INTO face_not_person (face_id, person_id) SELECT face_id, %s FROM face_not_person"
            " WHERE person_id = %s ON CONFLICT DO NOTHING",
            (into_id, person_id),
        )
        conn.execute("DELETE FROM face_not_person WHERE person_id = %s", (person_id,))
        conn.execute("DELETE FROM people WHERE id = %s", (person_id,))
        return conn.execute("SELECT id, name FROM people WHERE id = %s", (into_id,)).fetchone()


def delete_person(conn, person_id: int) -> bool:
    """名前を消す。顔は名前のない状態に戻る（次にまとめ直したときに、名前のない顔として出る）。"""
    with conn.transaction():
        conn.execute(
            "UPDATE faces SET person_id = NULL, assigned_by = NULL, cluster = NULL WHERE person_id = %s", (person_id,)
        )
        conn.execute("DELETE FROM face_not_person WHERE person_id = %s", (person_id,))  # 外部キーでも消えるが明示する
        return conn.execute("DELETE FROM people WHERE id = %s", (person_id,)).rowcount == 1


def person_faces(conn, person_id: int, limit: int, offset: int) -> tuple[list[dict], int]:
    """その人に結び付いた顔。間違いを見つけやすいよう、自動で結び付けた顔、小さい・自信のない顔から並べる。"""
    total = conn.execute("SELECT count(*) AS n FROM faces WHERE person_id = %s", (person_id,)).fetchone()["n"]
    rows = conn.execute(
        """
        SELECT f.id, f.assigned_by FROM faces f WHERE f.person_id = %s
        ORDER BY (f.assigned_by = 'auto') DESC, f.size_px * f.score, f.id LIMIT %s OFFSET %s
        """,
        (person_id, limit, offset),
    ).fetchall()
    return rows, total


def remove_faces(conn, person_id: int, face_ids: list[int]) -> int:
    """「この人ではない」顔を外す。自動で結び付けるときに、同じ人へは戻さない。"""
    with conn.transaction():
        removed = [r["id"] for r in conn.execute(
            "UPDATE faces SET person_id = NULL, assigned_by = NULL, cluster = NULL"
            " WHERE person_id = %s AND id = ANY(%s) RETURNING id",
            (person_id, face_ids),
        ).fetchall()]
        if removed:
            conn.execute(
                "INSERT INTO face_not_person (face_id, person_id) SELECT unnest(%s::bigint[]), %s"
                " ON CONFLICT DO NOTHING",
                (removed, person_id),
            )
    return len(removed)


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


def filtered_images(conn, person_id: int, year: int | None, no_screenshots: bool, limit: int) -> list[dict]:
    """名前だけで探したときの結果。その人の写真を新しい順に、年・スクショの絞り込みを効かせて返す。"""
    where = ["i.id IN (SELECT image_id FROM faces WHERE person_id = %s)", "i.status = 'indexed'"]
    params: list = [person_id]
    if year is not None:
        where.append(f"extract(year FROM {PHOTO_DATE}) = %s")
        params.append(year)
    if no_screenshots:
        where.append("i.is_screenshot IS NOT TRUE")
    params.append(limit)
    return conn.execute(
        f"SELECT i.* FROM images i WHERE {' AND '.join(where)} ORDER BY {PHOTO_DATE} DESC, i.id LIMIT %s", params
    ).fetchall()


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

