"""写真の一覧（「写真」のタブと「状況」のタブの失敗一覧）。

並びは2つ。続きは、最後の行の並びの値を詰めたカーソル（文字列）で取る。
- taken: 写真アプリに近い日付の新しい順。EXIF の撮影日時、なければ写真アプリの日付（file_time。SSD に書き出した
  ファイルの更新日時）、それもなければアップロードした日時（日本時間）で並べる
- added: アップロードした日時の新しい順
"""

from __future__ import annotations

import base64
import json
from datetime import datetime
from typing import Literal

Order = Literal["taken", "added"]

# (式, 型) を左から順に比べる。最後の id で同じ値の行も1回ずつ取れる
_ORDERS: dict[str, list[tuple[str, str]]] = {
    "taken": [
        # taken_at は EXIF の現地時刻のまま、file_time は日本時間（どちらも timestamp）。created_at は日本時間にそろえる
        ("COALESCE(taken_at, file_time, created_at AT TIME ZONE 'Asia/Tokyo')", "timestamp"),
        ("id", "uuid"),
    ],
    "added": [("created_at", "timestamptz"), ("id", "uuid")],
}


PHOTO_DATE = _ORDERS["taken"][0][0]  # 写真の日付（vectors.photo_date と同じ決め方）


def years(conn) -> list[dict]:
    """写真の日付の年ごとの枚数（新しい年から）。検索の年の絞り込みの選択肢に使う。"""
    return conn.execute(
        f"SELECT extract(year FROM {PHOTO_DATE})::int AS year, count(*) AS count FROM images"
        " WHERE status = 'indexed' GROUP BY 1 ORDER BY 1 DESC"
    ).fetchall()


class BadCursor(ValueError):
    pass


def _encode(values: list) -> str:
    raw = json.dumps([v.isoformat() if hasattr(v, "isoformat") else str(v) for v in values])
    return base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")


def _decode(cursor: str, n: int) -> list[str]:
    try:
        values = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
    except ValueError as e:
        raise BadCursor(cursor) from e
    if not (isinstance(values, list) and len(values) == n and all(isinstance(v, str) for v in values)):
        raise BadCursor(cursor)
    return values


def page(conn, order: Order, limit: int, status: str | None = None,
         cursor: str | None = None) -> tuple[list[dict], str | None]:
    """1ページ分の行と、次のページのカーソル（なければ None）を返す。"""
    keys = _ORDERS[order]
    where, params = ["true"], []
    if status:
        where.append("status = %s")
        params.append(status)
    if cursor:
        values = _decode(cursor, len(keys))
        cols = ", ".join(expr for expr, _ in keys)
        vals = ", ".join(f"%s::{typ}" for _, typ in keys)
        where.append(f"({cols}) < ({vals})")
        params += values
    select = ", ".join(f"{expr} AS _k{i}" for i, (expr, _) in enumerate(keys))
    order_by = ", ".join(f"{expr} DESC" for expr, _ in keys)
    try:
        rows = conn.execute(
            f"SELECT *, {select} FROM images WHERE {' AND '.join(where)} ORDER BY {order_by} LIMIT %s",
            (*params, limit),
        ).fetchall()
    except Exception as e:  # カーソルの値が型に合わない（手で作られたなど）
        if cursor and type(e).__name__ in ("InvalidDatetimeFormat", "InvalidTextRepresentation", "DatetimeFieldOverflow"):
            raise BadCursor(cursor) from e
        raise
    nxt = _encode([rows[-1][f"_k{i}"] for i in range(len(keys))]) if len(rows) == limit else None
    return rows, nxt


def set_file_times(conn, items: list[tuple[str, datetime]]) -> list[str]:
    """(sha256, 写真アプリの日付) を書き込む。登録されていない sha256 を返す。何度実行しても同じ結果になる。"""
    missing = []
    with conn.transaction():
        for sha256, file_time in items:
            cur = conn.execute("UPDATE images SET file_time = %s, updated_at = now() WHERE sha256 = %s", (file_time, sha256))
            if cur.rowcount == 0:
                missing.append(sha256)
    return missing
