"""payload の書き直し。PostgreSQL（一時テーブル）と、メモリ上の Qdrant を使う。"""

import uuid
from datetime import datetime, timezone

from qdrant_client import QdrantClient

from vsl import payload_sync, vectors
from vsl.embedding import DIM, ModelInfo


def test_run_writes_date_for_indexed_images(conn):
    qc = QdrantClient(":memory:")
    assert payload_sync.run(conn, qc) == 0  # インデックスがなければ何もしない

    name = vectors.ensure_collection(qc, ModelInfo("m", "r", "i", "p"))
    ids = [uuid.uuid4() for _ in range(3)]
    for n, i in enumerate(ids):
        conn.execute(
            "INSERT INTO images (id, sha256, original_name, source, content_type, size_bytes, status, file_time, created_at)"
            " VALUES (%s, %s, %s, 'web', 'image/jpeg', 1, 'indexed', %s, %s)",
            (i, uuid.uuid4().hex * 2, f"{n}", datetime(2024, 12, 25, n), datetime(2026, 1, 1, tzinfo=timezone.utc)),
        )
    vectors.upsert(qc, name, [(i, [1.0] + [0.0] * (DIM - 1), {"taken_at": None}) for i in ids])

    assert payload_sync.run(conn, qc, batch=2) == 3  # 2件ずつでも全部書く
    dates = {p.id: p.payload["date"] for p in qc.retrieve(name, ids=[str(i) for i in ids], with_payload=True)}
    assert dates == {str(i): f"2024-12-25T{n:02d}:00:00" for n, i in enumerate(ids)}
