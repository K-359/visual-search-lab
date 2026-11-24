"""images テーブルを使ったジョブキュー（SELECT ... FOR UPDATE SKIP LOCKED）。

- ワーカーは行を「借りる」（locked_until を未来にする）。落ちても期限が切れれば別のワーカーが拾う
- 失敗したら attempts を増やし、上限を超えたら failed にする
"""

from __future__ import annotations

import uuid

import psycopg

# 状態の遷移: 入力の状態 → 成功したときの状態と、失敗したときの段階名
STAGES = {
    "thumbnail": ("received", "thumbnailed"),
    "index": ("thumbnailed", "indexed"),
}


def claim(conn: psycopg.Connection, stage: str, limit: int, lease_seconds: int) -> list[dict]:
    src, _ = STAGES[stage]
    return conn.execute(
        """
        UPDATE images SET locked_until = now() + make_interval(secs => %(lease)s), updated_at = now()
        WHERE id IN (
            SELECT id FROM images
            WHERE status = %(src)s AND (locked_until IS NULL OR locked_until < now())
            ORDER BY created_at
            LIMIT %(limit)s
            FOR UPDATE SKIP LOCKED
        )
        RETURNING *
        """,
        {"lease": lease_seconds, "src": src, "limit": limit},
    ).fetchall()


def complete(conn: psycopg.Connection, stage: str, image_id: uuid.UUID, fields: dict | None = None) -> bool:
    """成功を記録する。途中で削除された・再投入された行は更新しない。"""
    src, dst = STAGES[stage]
    fields = fields or {}
    sets = "".join(f", {k} = %({k})s" for k in fields)
    cur = conn.execute(
        f"""
        UPDATE images SET status = %(dst)s, attempts = 0, last_error = NULL, failed_stage = NULL,
            locked_until = NULL, updated_at = now(){sets}
        WHERE id = %(id)s AND status = %(src)s
        """,
        {**fields, "dst": dst, "src": src, "id": image_id},
    )
    return cur.rowcount == 1


def fail(conn: psycopg.Connection, stage: str, image_id: uuid.UUID, error: str, max_attempts: int) -> None:
    """失敗を記録する。上限に達したら failed、そうでなければ少し待ってから再処理する。"""
    src, _ = STAGES[stage]
    conn.execute(
        """
        UPDATE images SET
            attempts = attempts + 1,
            last_error = left(%(error)s, 1000),
            status = CASE WHEN attempts + 1 >= %(max)s THEN 'failed' ELSE status END,
            failed_stage = CASE WHEN attempts + 1 >= %(max)s THEN %(stage)s ELSE failed_stage END,
            locked_until = CASE WHEN attempts + 1 >= %(max)s THEN NULL
                                ELSE now() + make_interval(secs => 30 * (attempts + 1)) END,
            updated_at = now()
        WHERE id = %(id)s AND status = %(src)s
        """,
        {"error": error, "max": max_attempts, "stage": stage, "id": image_id, "src": src},
    )


def retry(conn: psycopg.Connection, image_id: uuid.UUID) -> bool:
    """failed の画像を、失敗した段階の入力の状態に戻す。"""
    cur = conn.execute(
        """
        UPDATE images SET
            status = CASE failed_stage WHEN 'thumbnail' THEN 'received' ELSE 'thumbnailed' END,
            failed_stage = NULL, attempts = 0, last_error = NULL, locked_until = NULL, updated_at = now()
        WHERE id = %s AND status = 'failed'
        """,
        (image_id,),
    )
    return cur.rowcount == 1
