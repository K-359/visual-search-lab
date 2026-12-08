"""Qdrant の操作。qdrant-client のメモリ上のモードで試す（サーバーは要らない）。"""

import uuid
from datetime import datetime, timezone

import numpy as np
import pytest
from qdrant_client import QdrantClient

from vsl import vectors
from vsl.embedding import DIM, ModelInfo

INFO = ModelInfo("test/model", "rev", "i1", "p1")


def _vec(seed: int, base: np.ndarray | None = None, noise: float = 0.0) -> list[float]:
    rng = np.random.default_rng(seed)
    v = rng.standard_normal(DIM) if base is None else base + noise * rng.standard_normal(DIM)
    return (v / np.linalg.norm(v)).tolist()


@pytest.fixture
def qc():
    c = QdrantClient(":memory:")
    yield c
    c.close()


def test_similar_returns_nearest_without_itself(qc):
    name = vectors.ensure_collection(qc, INFO)
    base = np.random.default_rng(0).standard_normal(DIM)
    me, near, far = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    vectors.upsert(
        qc,
        name,
        [
            (me, _vec(1, base, 0.1), {}),
            (near, _vec(2, base, 0.3), {}),  # me に近い
            (far, _vec(3), {}),  # 無関係
        ],
    )
    hits = vectors.similar(qc, me, limit=10)
    assert [h[0] for h in hits] == [near, far]
    assert hits[0][1] > hits[1][1]


def test_similar_respects_limit(qc):
    name = vectors.ensure_collection(qc, INFO)
    ids = [uuid.uuid4() for _ in range(5)]
    vectors.upsert(qc, name, [(i, _vec(n), {}) for n, i in enumerate(ids)])
    assert len(vectors.similar(qc, ids[0], limit=2)) == 2


def test_similar_is_none_without_index(qc):
    assert vectors.similar(qc, uuid.uuid4(), limit=10) is None  # コレクションもエイリアスもない
    vectors.ensure_collection(qc, INFO)
    assert vectors.similar(qc, uuid.uuid4(), limit=10) is None  # この画像のベクトルがない


def _points_with(qc, items):
    """items: [(id, date, is_screenshot)]。すべて同じ向きのベクトルにして、絞り込みだけで結果が決まるようにする。"""
    name = vectors.ensure_collection(qc, INFO)
    v = _vec(0)
    vectors.upsert(qc, name, [(i, v, {"date": d.isoformat(), "is_screenshot": s}) for i, d, s in items])
    return name


def test_search_filters_by_year_and_screenshot(qc):
    a, b, c, d = (uuid.uuid4() for _ in range(4))
    _points_with(qc, [
        (a, datetime(2024, 1, 1, 0, 0), False),  # 2024年の最初
        (b, datetime(2024, 12, 31, 23, 59), True),  # 2024年の最後（スクショ）
        (c, datetime(2025, 1, 1, 0, 0), False),  # 2025年
        (d, datetime(2023, 12, 31, 23, 59), False),  # 2023年
    ])
    got = lambda f: {h[0] for h in vectors.search(qc, _vec(0), 10, f)}  # noqa: E731
    assert got(vectors.Filters()) == {a, b, c, d}
    assert got(vectors.Filters(year=2024)) == {a, b}
    assert got(vectors.Filters(no_screenshots=True)) == {a, c, d}
    assert got(vectors.Filters(year=2024, no_screenshots=True)) == {a}


def test_similar_applies_filters_and_still_excludes_itself(qc):
    me, other, old = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    _points_with(qc, [
        (me, datetime(2024, 5, 1), False),
        (other, datetime(2024, 6, 1), False),
        (old, datetime(2020, 6, 1), False),
    ])
    assert [h[0] for h in vectors.similar(qc, me, 10, vectors.Filters(year=2024))] == [other]


def test_photo_date_falls_back_like_the_photos_tab():
    created = datetime(2026, 12, 7, 15, 30, tzinfo=timezone.utc)  # 日本時間では 12-08 00:30
    row = {"taken_at": None, "file_time": None, "created_at": created}
    assert vectors.photo_date(row) == datetime(2026, 12, 8, 0, 30)
    assert vectors.photo_date({**row, "file_time": datetime(2024, 12, 25, 9, 0)}) == datetime(2024, 12, 25, 9, 0)
    assert vectors.photo_date({**row, "file_time": datetime(2024, 12, 25), "taken_at": datetime(2019, 4, 1)}) == datetime(2019, 4, 1)


def test_sync_payload_rewrites_date_without_touching_vectors(qc):
    pid = uuid.uuid4()
    name = _points_with(qc, [(pid, datetime(2000, 1, 1), False)])
    row = {"id": pid, "taken_at": None, "file_time": datetime(2024, 12, 25, 9, 0), "created_at": None, "is_screenshot": True}
    vectors.sync_payload(qc, name, [row])
    p = qc.retrieve(name, ids=[str(pid)], with_payload=True, with_vectors=True)[0]
    assert p.payload["date"] == "2024-12-25T09:00:00"
    assert p.payload["is_screenshot"] is True
    assert np.allclose(p.vector, _vec(0), atol=1e-6)
