"""indexer の読み込み（並列・先読み）と、行と画像の対応を確かめる。

モデル・GPU・PostgreSQL・Qdrant・S3 は使わない。queue と vectors.upsert を差し替え、
原本は合成画像（単色、行ごとに大きさが違う）を使う。
"""

import io
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from types import SimpleNamespace

import httpx
import numpy as np
import pytest
from PIL import Image

from vsl import indexer, queue, storage, vectors
from vsl.config import get_settings
from vsl.embedding import FakeEmbedder


def _png(width: int) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (width, 10), (width % 256, 0, 0)).save(buf, "PNG")
    return buf.getvalue()


def _row(width: int) -> dict:
    return {
        "id": uuid.uuid4(), "sha256": f"{width:064x}", "taken_at": None, "file_time": None,
        "created_at": datetime(2026, 12, 8, 1, 0, tzinfo=timezone.utc), "is_screenshot": False, "width": width,
    }


class FakeStore:
    def __init__(self, objects: dict[str, bytes], barrier: threading.Barrier | None = None):
        self.objects, self.barrier = objects, barrier

    def get_bytes(self, key: str) -> bytes:
        if self.barrier is not None:
            self.barrier.wait(timeout=5)  # 同時に読み込んでいなければ BrokenBarrierError になる
        if key not in self.objects:
            raise storage.ObjectNotFound(key)
        return self.objects[key]


class WidthEmbedder:
    """画像の幅をベクトルにする。どの行にどの画像が対応したかを見分けるため。"""

    def __init__(self, on_embed=None):
        self.info = FakeEmbedder(get_settings()).info
        self.on_embed = on_embed
        self.calls: list[list[int]] = []

    def embed_images(self, images):
        self.calls.append([im.width for im in images])
        if self.on_embed:
            self.on_embed()
        return np.array([[im.width, 0.0] for im in images], dtype=np.float32)


class FakeQueue:
    def __init__(self, batches: list[list[dict]]):
        self.batches = list(batches)
        self.claims = 0
        self.failed: list[uuid.UUID] = []
        self.completed: list[uuid.UUID] = []
        self.upserted: dict[uuid.UUID, list[float]] = {}

    def install(self, monkeypatch):
        monkeypatch.setattr(queue, "claim", self.claim)
        monkeypatch.setattr(queue, "fail", lambda conn, stage, i, err, m: self.failed.append(i))
        monkeypatch.setattr(queue, "complete", lambda conn, stage, i, fields=None: self.completed.append(i))
        monkeypatch.setattr(vectors, "upsert", lambda qc, c, points: self.upserted.update({p[0]: p[1] for p in points}))

    def claim(self, conn, stage, limit, lease):
        assert stage == "index"
        self.claims += 1
        return self.batches.pop(0) if self.batches else []


def _objects(rows):
    return {storage.original_key(r["sha256"]): _png(r["width"]) for r in rows}


def _run(fq, store, embedder, threads=4, stopper=None):
    stopper = stopper or SimpleNamespace(stopped=False)
    with ThreadPoolExecutor(threads) as pool:
        ix = indexer.Indexer(None, indexer.from_storage(store), embedder, None, "c", get_settings(), 16, pool, stopper)
        while ix.step():
            pass
        ix.drain()
    return ix


def test_rows_match_images_and_failures_are_recorded(monkeypatch):
    rows = [_row(w) for w in range(20, 36)]
    objects = _objects(rows)
    missing, broken = rows[3], rows[10]
    del objects[storage.original_key(missing["sha256"])]
    objects[storage.original_key(broken["sha256"])] = b"not an image"
    fq = FakeQueue([rows])
    fq.install(monkeypatch)

    ix = _run(fq, FakeStore(objects), WidthEmbedder())

    assert fq.failed == [missing["id"], broken["id"]]
    ok = [r for r in rows if r not in (missing, broken)]
    assert fq.completed == [r["id"] for r in ok]
    assert {i: v[0] for i, v in fq.upserted.items()} == {r["id"]: r["width"] for r in ok}
    assert ix.stats["images"] == len(ok)


def test_loads_in_parallel(monkeypatch):
    rows = [_row(w) for w in range(20, 28)]
    fq = FakeQueue([rows[:4], rows[4:]])
    fq.install(monkeypatch)

    _run(fq, FakeStore(_objects(rows), barrier=threading.Barrier(4)), WidthEmbedder(), threads=4)

    assert not fq.failed
    assert sorted(fq.completed) == sorted(r["id"] for r in rows)


def test_next_batch_is_claimed_before_embedding(monkeypatch):
    rows = [_row(w) for w in range(20, 26)]
    fq = FakeQueue([rows[:2], rows[2:4], rows[4:]])
    fq.install(monkeypatch)
    claims_at_embed = []
    embedder = WidthEmbedder(on_embed=lambda: claims_at_embed.append(fq.claims))

    _run(fq, FakeStore(_objects(rows)), embedder)

    assert claims_at_embed == [2, 3, 4]  # 各バッチの Embedding の前に、次のバッチを借りている
    assert embedder.calls == [[20, 21], [22, 23], [24, 25]]
    assert fq.completed == [r["id"] for r in rows]


def test_stop_finishes_prefetched_batch_without_claiming_more(monkeypatch):
    rows = [_row(w) for w in range(20, 26)]
    fq = FakeQueue([rows[:2], rows[2:4], rows[4:]])
    fq.install(monkeypatch)
    stopper = SimpleNamespace(stopped=False)
    with ThreadPoolExecutor(2) as pool:
        ix = indexer.Indexer(None, indexer.from_storage(FakeStore(_objects(rows))), WidthEmbedder(), None, "c", get_settings(), 16, pool, stopper)
        ix.step()  # 1つ目を登録し、2つ目を先読みしている
        stopper.stopped = True
        ix.drain()

    assert fq.claims == 2
    assert fq.completed == [r["id"] for r in rows[:4]]


def test_embedding_failure_fails_loaded_rows(monkeypatch):
    rows = [_row(w) for w in range(20, 24)]
    objects = _objects(rows)
    del objects[storage.original_key(rows[0]["sha256"])]
    fq = FakeQueue([rows])
    fq.install(monkeypatch)

    def boom():
        raise RuntimeError("CUDA out of memory")

    _run(fq, FakeStore(objects), WidthEmbedder(on_embed=boom))

    assert fq.failed == [r["id"] for r in rows]  # 読み込めなかった1枚、続いて Embedding に失敗した3枚
    assert not fq.completed and not fq.upserted


@pytest.mark.parametrize("threads", [1, 3])
def test_order_is_kept_with_any_thread_count(monkeypatch, threads):
    rows = [_row(w) for w in range(20, 40)]
    fq = FakeQueue([rows[i:i + 16] for i in range(0, len(rows), 16)])
    fq.install(monkeypatch)
    embedder = WidthEmbedder()

    _run(fq, FakeStore(_objects(rows)), embedder, threads=threads)

    assert [w for call in embedder.calls for w in call] == [r["width"] for r in rows]


def _fake_get(status: int, calls: list[str]):
    def get(url, timeout):
        calls.append(url)
        return httpx.Response(status, content=b"original-bytes", request=httpx.Request("GET", url))
    return get


def test_from_api_fetches_original_by_id(monkeypatch):
    calls: list[str] = []
    monkeypatch.setattr(httpx, "get", _fake_get(200, calls))
    row = _row(20)

    assert indexer.from_api("http://api:8000/")(row) == b"original-bytes"
    assert calls == [f"http://api:8000/api/images/{row['id']}/original"]


def test_from_api_errors(monkeypatch):
    monkeypatch.setattr(httpx, "get", _fake_get(404, []))
    with pytest.raises(storage.ObjectNotFound):
        indexer.from_api("http://api:8000")(_row(20))
    monkeypatch.setattr(httpx, "get", _fake_get(503, []))
    with pytest.raises(httpx.HTTPStatusError):
        indexer.from_api("http://api:8000")(_row(20))
