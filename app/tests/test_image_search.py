"""画像での検索。query-embedder は fake のモデルで、api は query-embedder と PostgreSQL を差し替えて試す。"""

import io

import httpx
import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image
from qdrant_client import QdrantClient

from vsl import embedding, vectors
from vsl.config import get_settings


def _jpeg(color=(200, 50, 50), size=(300, 200)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, "JPEG")
    return buf.getvalue()


@pytest.fixture
def embedder_client(monkeypatch):
    monkeypatch.setenv("EMBEDDING_BACKEND", "fake")
    get_settings.cache_clear()
    from vsl import query_embedder

    with TestClient(query_embedder.app) as c:  # lifespan でモデル（fake）を読む
        yield c
    get_settings.cache_clear()


def test_embed_image_returns_vector_with_index_preprocess(embedder_client):
    res = embedder_client.post("/embed-image", content=_jpeg())
    assert res.status_code == 200
    body = res.json()
    assert len(body["vector"]) == embedding.DIM
    assert body["info"]["preprocess_ver"] == embedding.preprocess_ver(get_settings().max_side)
    # 同じ画像なら同じベクトル
    assert body["vector"] == embedder_client.post("/embed-image", content=_jpeg()).json()["vector"]


def test_embed_image_rejects_non_images(embedder_client):
    assert embedder_client.post("/embed-image", content=b"").status_code == 400
    assert embedder_client.post("/embed-image", content=b"not an image").status_code == 400


@pytest.fixture
def api(monkeypatch):
    from vsl.api import main

    qc = QdrantClient(":memory:")
    info = embedding.ModelInfo("fake", None, embedding.INSTRUCTION_VER, embedding.preprocess_ver(1280))
    name = vectors.ensure_collection(qc, info)
    v = np.ones(embedding.DIM, dtype=np.float32) / np.sqrt(embedding.DIM)
    vectors.upsert(qc, name, [("00000000-0000-0000-0000-000000000001", v.tolist(), {"is_screenshot": False})])
    calls = []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(req)
        if req.content == b"broken":
            return httpx.Response(400, json={"detail": "画像として読めませんでした"})
        return httpx.Response(200, json={"vector": v.tolist(), "info": info.__dict__, "embed_ms": 5})

    monkeypatch.setitem(main.state, "http", httpx.Client(transport=httpx.MockTransport(handler), base_url="http://qe"))
    monkeypatch.setitem(main.state, "qdrant", qc)
    # PostgreSQL の代わりに、ID とスコアだけ返す
    monkeypatch.setattr(main, "_hits_out", lambda hits: [{"id": str(i), "score": round(s, 4)} for i, s in hits])
    yield TestClient(main.app), calls
    qc.close()


def test_search_by_image_forwards_bytes_and_returns_hits(api):
    client, calls = api
    data = _jpeg()
    res = client.post("/api/search/image", files={"file": ("秘密の名前.jpg", data, "image/jpeg")})
    assert res.status_code == 200
    assert [r["id"] for r in res.json()["results"]] == ["00000000-0000-0000-0000-000000000001"]
    assert calls[0].url.path == "/embed-image"
    assert calls[0].content == data  # 縮小などは query-embedder がインデックスと同じ前処理で行う
    assert b"\xe7\xa7\x98" not in calls[0].content  # ファイル名は送らない


def test_search_by_image_passes_unreadable_image_as_400(api):
    client, _ = api
    res = client.post("/api/search/image", files={"file": ("x.jpg", b"broken", "image/jpeg")})
    assert res.status_code == 400
    assert "読めません" in res.json()["detail"]
