"""PostgreSQL を使うテスト。Compose の postgres（開発用）が動いていなければ飛ばす。

    deploy/compose/dev-native.sh pytest app/tests
"""

import uuid

import psycopg
import pytest

from vsl import db, queue
from vsl.config import get_settings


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


def _insert(conn, n=1):
    ids_ = []
    for _ in range(n):
        i = uuid.uuid4()
        conn.execute(
            "INSERT INTO images (id, sha256, original_name, source, content_type, size_bytes)"
            " VALUES (%s, %s, 'x.jpg', 'web', 'image/jpeg', 1)",
            (i, uuid.uuid4().hex * 2),
        )
        ids_.append(i)
    return ids_


def test_claim_leases_rows_once(conn):
    _insert(conn, 3)
    first = queue.claim(conn, "thumbnail", 2, 60)
    second = queue.claim(conn, "thumbnail", 2, 60)
    assert len(first) == 2 and len(second) == 1
    assert not queue.claim(conn, "thumbnail", 2, 60)


def test_complete_moves_to_next_stage(conn):
    (i,) = _insert(conn)
    queue.claim(conn, "thumbnail", 1, 60)
    assert queue.complete(conn, "thumbnail", i, {"width": 10})
    row = conn.execute("SELECT status, width, locked_until FROM images WHERE id = %s", (i,)).fetchone()
    assert row == {"status": "thumbnailed", "width": 10, "locked_until": None}
    assert queue.claim(conn, "index", 1, 60)[0]["id"] == i


def test_fail_then_failed_then_retry(conn):
    (i,) = _insert(conn)
    max_attempts = get_settings().max_attempts
    for _ in range(max_attempts):
        queue.fail(conn, "thumbnail", i, "boom", max_attempts)
    row = conn.execute("SELECT status, failed_stage, attempts FROM images WHERE id = %s", (i,)).fetchone()
    assert row == {"status": "failed", "failed_stage": "thumbnail", "attempts": max_attempts}
    assert queue.retry(conn, i)
    row = conn.execute("SELECT status, attempts, last_error FROM images WHERE id = %s", (i,)).fetchone()
    assert row == {"status": "received", "attempts": 0, "last_error": None}


def test_failure_before_limit_backs_off(conn):
    (i,) = _insert(conn)
    queue.claim(conn, "thumbnail", 1, 60)
    queue.fail(conn, "thumbnail", i, "boom", 3)
    assert not queue.claim(conn, "thumbnail", 1, 60)  # 待ち時間のあいだは拾わない
