"""一覧の並びとカーソル。Compose の postgres（開発用）が動いていなければ飛ばす。"""

import uuid
from datetime import datetime, timedelta, timezone

import psycopg
import pytest

from vsl import db, listing


@pytest.fixture
def conn():
    try:
        c = db.connect()
    except psycopg.OperationalError:
        pytest.skip("PostgreSQL に接続できません")
    db.migrate(c)
    c.execute("CREATE TEMP TABLE images (LIKE public.images INCLUDING ALL)")  # 本物のデータに触れない
    yield c
    c.close()


def _insert(conn, name, taken_at, created_at):
    conn.execute(
        "INSERT INTO images (id, sha256, original_name, source, content_type, size_bytes, taken_at, created_at)"
        " VALUES (%s, %s, %s, 'web', 'image/jpeg', 1, %s, %s)",
        (uuid.uuid4(), uuid.uuid4().hex * 2, name, taken_at, created_at),
    )


def _names(rows):
    return [r["original_name"] for r in rows]


def test_taken_order_uses_upload_time_in_jst_when_no_exif(conn):
    upload = datetime(2026, 12, 6, 6, 0, tzinfo=timezone.utc)  # 日本時間 15:00
    _insert(conn, "old.heic", datetime(2020, 1, 1, 12, 0), upload)
    _insert(conn, "new.heic", datetime(2026, 12, 6, 14, 0), upload)
    _insert(conn, "saved.png", None, upload)  # 日本時間 15:00 として並ぶ
    _insert(conn, "later.heic", datetime(2026, 12, 6, 16, 0), upload - timedelta(days=30))

    rows, nxt = listing.page(conn, "taken", 10)
    assert _names(rows) == ["later.heic", "saved.png", "new.heic", "old.heic"]
    assert nxt is None

    rows, _ = listing.page(conn, "added", 10)
    assert _names(rows)[-1] == "later.heic"


@pytest.mark.parametrize("order", ["taken", "added"])
def test_cursor_walks_all_rows_once_even_with_ties(conn, order):
    same_time = datetime(2026, 12, 6, 12, 0)
    for i in range(7):
        _insert(conn, f"{i}.jpg", same_time if i < 5 else None, datetime(2026, 12, 6, 3, 0, tzinfo=timezone.utc))
    seen, nxt = [], None
    while True:
        kw = {"before": datetime.fromisoformat(nxt["before"]), "before_id": uuid.UUID(nxt["before_id"])} if nxt else {}
        rows, nxt = listing.page(conn, order, 3, **kw)
        seen += _names(rows)
        if nxt is None:
            break
    assert sorted(seen) == sorted(f"{i}.jpg" for i in range(7))
    assert len(seen) == 7


def test_status_filter(conn):
    _insert(conn, "a.jpg", None, datetime(2026, 12, 6, tzinfo=timezone.utc))
    conn.execute("UPDATE images SET status = 'failed', failed_stage = 'index'")
    _insert(conn, "b.jpg", None, datetime(2026, 12, 6, tzinfo=timezone.utc))
    rows, _ = listing.page(conn, "added", 10, status="failed")
    assert _names(rows) == ["a.jpg"]
