"""一覧の並びとカーソル。Compose の postgres（開発用）が動いていなければ飛ばす。"""

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from vsl import listing


def _insert(conn, name, taken_at, created_at):
    conn.execute(
        "INSERT INTO images (id, sha256, original_name, source, content_type, size_bytes, taken_at, created_at)"
        " VALUES (%s, %s, %s, 'web', 'image/jpeg', 1, %s, %s)",
        (uuid.uuid4(), uuid.uuid4().hex * 2, name, taken_at, created_at),
    )


def _names(rows):
    return [r["original_name"] for r in rows]


def _walk(conn, order, limit, **kw):
    seen, cursor = [], None
    while True:
        rows, cursor = listing.page(conn, order, limit, cursor=cursor, **kw)
        seen += _names(rows)
        if cursor is None:
            return seen


def test_taken_order_falls_back_to_file_time_then_upload_time(conn):
    upload = datetime(2026, 12, 6, 6, 0, tzinfo=timezone.utc)  # 日本時間 15:00
    _insert(conn, "old.heic", datetime(2020, 1, 1, 12, 0), upload)
    _insert(conn, "new.heic", datetime(2026, 12, 6, 14, 0), upload - timedelta(days=30))
    _insert(conn, "saved_2024.jpeg", None, upload)
    _insert(conn, "web_upload.jpeg", None, upload)  # 写真アプリの日付もない → アップロードした日時（15:00）
    sha = conn.execute("SELECT sha256 FROM images WHERE original_name = 'saved_2024.jpeg'").fetchone()["sha256"]
    assert listing.set_file_times(conn, [(sha, datetime(2024, 12, 24, 10, 28)), ("f" * 64, datetime(2024, 1, 1))]) == ["f" * 64]

    rows, nxt = listing.page(conn, "taken", 10)
    assert _names(rows) == ["web_upload.jpeg", "new.heic", "saved_2024.jpeg", "old.heic"]
    assert nxt is None

    rows, _ = listing.page(conn, "added", 10)
    assert _names(rows)[-1] == "new.heic"


@pytest.mark.parametrize("order", ["taken", "added"])
@pytest.mark.parametrize("limit", [1, 3, 4])
def test_cursor_walks_all_rows_once_even_with_ties(conn, order, limit):
    same_time = datetime(2026, 12, 6, 12, 0)
    for i in range(8):
        _insert(conn, f"{i}.jpg", same_time if i < 5 else None, datetime(2026, 12, 6, 3, 0, tzinfo=timezone.utc))
    seen = _walk(conn, order, limit)
    assert sorted(seen) == sorted(f"{i}.jpg" for i in range(8))  # taken では8枚とも 12:00（日本時間）で並ぶ


def test_status_filter(conn):
    _insert(conn, "a.jpg", None, datetime(2026, 12, 6, tzinfo=timezone.utc))
    conn.execute("UPDATE images SET status = 'failed', failed_stage = 'index'")
    _insert(conn, "b.jpg", None, datetime(2026, 12, 6, tzinfo=timezone.utc))
    rows, _ = listing.page(conn, "added", 10, status="failed")
    assert _names(rows) == ["a.jpg"]


@pytest.mark.parametrize("cursor", ["%%%", "WyJ4Il0", listing._encode(["not-a-date", "x"])])
def test_bad_cursor(conn, cursor):
    with pytest.raises(listing.BadCursor):
        listing.page(conn, "taken", 10, cursor=cursor)


def test_years_counts_indexed_by_photo_date(conn):
    jst = timezone(timedelta(hours=9))
    _insert(conn, "a", datetime(2024, 7, 1), datetime(2026, 1, 1, tzinfo=jst))
    _insert(conn, "b", None, datetime(2025, 12, 31, 23, 30, tzinfo=jst))  # 撮影日時なし → アップロード日（日本時間）
    _insert(conn, "c", datetime(2024, 1, 1), datetime(2026, 1, 1, tzinfo=jst))
    _insert(conn, "d", datetime(2023, 1, 1), datetime(2026, 1, 1, tzinfo=jst))
    conn.execute("UPDATE images SET status = 'indexed' WHERE original_name <> 'd'")  # d はまだ検索できない
    assert [(r["year"], r["count"]) for r in listing.years(conn)] == [(2025, 1), (2024, 2)]
