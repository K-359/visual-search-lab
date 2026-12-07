"""写真の一覧（「写真」のタブと「状況」のタブの失敗一覧）。

並びは2つ。続きはカーソル（並びの値と ID）で取る。
- taken: 撮影日時の新しい順。撮影日時のない画像（保存した画像など）は、アップロードした日時（日本時間）で並べる
- added: アップロードした日時の新しい順
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

Order = Literal["taken", "added"]

# taken_at は EXIF の現地時刻のまま（timestamp）、created_at は timestamptz なので、日本時間にそろえる
_SORT_KEYS: dict[str, str] = {
    "taken": "COALESCE(taken_at, created_at AT TIME ZONE 'Asia/Tokyo')",
    "added": "created_at",
}


def page(conn, order: Order, limit: int, status: str | None = None,
         before: datetime | None = None, before_id: uuid.UUID | None = None) -> tuple[list[dict], dict | None]:
    """1ページ分の行と、次のページのカーソル（なければ None）を返す。"""
    key = _SORT_KEYS[order]
    where, params = ["true"], []
    if status:
        where.append("status = %s")
        params.append(status)
    if before is not None:
        if before_id is not None:
            where.append(f"({key}, id) < (%s, %s)")
            params += [before, before_id]
        else:  # 以前の画面との互換（並びの値だけ）
            where.append(f"{key} < %s")
            params.append(before)
    rows = conn.execute(
        f"SELECT *, {key} AS sort_at FROM images WHERE {' AND '.join(where)} ORDER BY {key} DESC, id DESC LIMIT %s",
        (*params, limit),
    ).fetchall()
    nxt = None
    if len(rows) == limit:
        last = rows[-1]
        nxt = {"before": last["sort_at"].isoformat(), "before_id": str(last["id"])}
    return rows, nxt
