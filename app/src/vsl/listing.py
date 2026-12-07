"""写真の一覧（「写真」のタブと「状況」のタブの失敗一覧）。

並びは2つ。続きは、最後の行の並びの値を詰めたカーソル（文字列）で取る。
- taken: 撮影日時の新しい順。撮影日時のない画像（アプリから保存した画像など。2026-12-07 時点で約1.6万枚）は、
  その後ろにアップロードした日時の新しい順で並べる
- added: アップロードした日時の新しい順
"""

from __future__ import annotations

import base64
import json
from typing import Literal

Order = Literal["taken", "added"]

# (式, 型) を左から順に比べる。最後の id で同じ値の行も1回ずつ取れる
_ORDERS: dict[str, list[tuple[str, str]]] = {
    "taken": [
        ("(taken_at IS NOT NULL)", "boolean"),
        # taken_at は EXIF の現地時刻のまま（timestamp）。撮影日時のない行は created_at を日本時間にそろえる
        ("COALESCE(taken_at, created_at AT TIME ZONE 'Asia/Tokyo')", "timestamp"),
        ("id", "uuid"),
    ],
    "added": [("created_at", "timestamptz"), ("id", "uuid")],
}


class BadCursor(ValueError):
    pass


def _encode(values: list) -> str:
    raw = json.dumps([v.isoformat() if hasattr(v, "isoformat") else str(v).lower() if isinstance(v, bool) else str(v)
                      for v in values])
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
