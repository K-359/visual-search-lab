"""Qdrant の操作。qdrant-client のメモリ上のモードで試す（サーバーは要らない）。"""

import uuid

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
