"""名前を付けた人と顔のまとまり（ADR 0025）。顔の写真は使わず、合成した画像とベクトルで試す。"""

import contextlib
import io
import time
import uuid

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from vsl import faces, people, storage


@pytest.fixture
def pconn(conn):
    """一時テーブルの faces・people（本物のデータに触れない）。images も conftest の一時テーブル。"""
    conn.execute("CREATE TEMP TABLE faces (LIKE public.faces INCLUDING ALL)")
    conn.execute("CREATE TEMP TABLE people (LIKE public.people INCLUDING ALL)")
    conn.execute("CREATE TEMP TABLE face_not_person (LIKE public.face_not_person INCLUDING ALL)")
    return conn


def _image(conn, taken_at: str | None = None) -> uuid.UUID:
    i = uuid.uuid4()
    conn.execute(
        "INSERT INTO images (id, sha256, original_name, source, content_type, size_bytes, status, taken_at)"
        " VALUES (%s, %s, 'x.jpg', 'web', 'image/jpeg', 1, 'indexed', %s)",
        (i, uuid.uuid4().hex * 2, taken_at),
    )
    time.sleep(0.001)
    return i


def _faces(conn, image_id, cluster: int | None, n: int = 1, size: int = 80) -> list[int]:
    v = np.ones(128, np.float32) / np.sqrt(128)
    faces.save(conn, image_id, [faces.Face((0.1, 0.1, 0.2, 0.2), 0.95, size + k, v) for k in range(n)])
    rows = conn.execute("SELECT id FROM faces WHERE image_id = %s ORDER BY id", (image_id,)).fetchall()
    ids = [r["id"] for r in rows]
    conn.execute("UPDATE faces SET cluster = %s WHERE id = ANY(%s)", (cluster, ids))
    return ids


def test_naming_a_cluster_creates_person_and_lists_photos(pconn):
    old, new = _image(pconn, "2020-01-01 10:00"), _image(pconn, "2024-05-01 10:00")
    a = _faces(pconn, old, 1, n=2) + _faces(pconn, new, 1)
    _faces(pconn, _image(pconn), 2, n=3)
    _faces(pconn, _image(pconn), 3, n=2)  # 小さいまとまりは出さない
    clusters = people.list_clusters(pconn)
    assert [(c["cluster"], c["faces"], c["photos"]) for c in clusters] == [(1, 3, 2), (2, 3, 1)]
    assert clusters[0]["cover_face_id"] == a[1]  # いちばん大きい顔

    person, n = people.name_cluster(pconn, 1, " 花子 ")
    assert person["name"] == "花子" and n == 3
    assert [c["cluster"] for c in people.list_clusters(pconn)] == [2]
    rows, total = people.person_images(pconn, person["id"], 10, 0)
    assert total == 2 and [r["id"] for r in rows] == [new, old]  # 写真の日付の新しい順
    assert [(p["name"], p["photos"]) for p in people.list_people(pconn)] == [("花子", 2)]

    # 同じ名前を付けると、同じ人に足す
    again, n = people.name_cluster(pconn, 2, "花子")
    assert again["id"] == person["id"] and n == 3
    assert people.person_images(pconn, person["id"], 10, 0)[1] == 3
    assert people.name_cluster(pconn, 2, "花子")[1] == 0  # もう名前が付いている


def test_rename_rejects_taken_name(pconn):
    p1, _ = people.name_cluster(pconn, 1, "太郎")
    p2, _ = people.name_cluster(pconn, 2, "次郎")
    assert people.rename(pconn, p1["id"], "たろう")["name"] == "たろう"
    with pytest.raises(people.NameTaken):
        people.rename(pconn, p2["id"], "たろう")
    assert people.rename(pconn, 999999, "x") is None


def test_named_faces_are_not_clustered_again(pconn):
    _faces(pconn, _image(pconn), 1, n=3)
    _faces(pconn, _image(pconn), 2, n=3)
    people.name_cluster(pconn, 1, "花子")
    ids, _ = faces.load_for_clustering(pconn)
    assert len(ids) == 3


def _webp(w: int, h: int) -> bytes:
    im = Image.new("RGB", (w, h), (0, 0, 255))
    im.paste((255, 0, 0), (int(w * 0.4), int(h * 0.4), int(w * 0.6), int(h * 0.6)))  # 「顔」
    buf = io.BytesIO()
    im.save(buf, "WEBP")
    return buf.getvalue()


def test_crop_is_square_around_face_and_stays_inside():
    out = Image.open(io.BytesIO(people.crop(_webp(1600, 1200), [0.4, 0.4, 0.2, 0.2])))
    assert out.size == (people.FACE_SIDE, people.FACE_SIDE)
    r, g, b = out.getpixel((people.FACE_SIDE // 2, people.FACE_SIDE // 2))
    assert r > 200 and b < 50  # 真ん中が顔
    edge = Image.open(io.BytesIO(people.crop(_webp(1600, 1200), [0.95, 0.9, 0.05, 0.1])))
    assert edge.size == (people.FACE_SIDE, people.FACE_SIDE)  # 端の顔でも画像の外を切らない


@pytest.fixture
def client(pconn, monkeypatch, tmp_path):
    from vsl.api import main

    store = storage.LocalStorage(tmp_path)
    monkeypatch.setattr(main, "_conn", lambda: contextlib.nullcontext(pconn))
    monkeypatch.setitem(main.state, "storage", store)
    return TestClient(main.app), store


def test_people_api_flow(client, pconn):
    c, store = client
    img = _image(pconn)
    sha = pconn.execute("SELECT sha256 FROM images WHERE id = %s", (img,)).fetchone()["sha256"]
    store.put_bytes(storage.preview_key(sha), _webp(800, 600), "image/webp")
    face_ids = _faces(pconn, img, 1, n=3)

    body = c.get("/api/people").json()
    assert body["people"] == [] and body["clusters"][0]["cluster"] == 1
    assert body["clusters"][0]["cover_url"] == f"/api/faces/{face_ids[-1]}/thumbnail"
    assert "embedding" not in str(body)
    assert len(c.get("/api/people/clusters/1").json()["faces"]) == 3
    assert c.get("/api/people/clusters/9").status_code == 404

    assert c.post("/api/people", json={"cluster": 1, "name": "  "}).status_code == 422
    made = c.post("/api/people", json={"cluster": 1, "name": "花子"}).json()
    assert made["added_faces"] == 3
    assert c.post("/api/people", json={"cluster": 1, "name": "花子"}).status_code == 404
    imgs = c.get(f"/api/people/{made['id']}/images").json()
    assert imgs["total"] == 1 and imgs["images"][0]["id"] == str(img) and imgs["next"] is None
    assert c.patch(f"/api/people/{made['id']}", json={"name": "はなこ"}).json()["name"] == "はなこ"

    res = c.get(f"/api/faces/{face_ids[0]}/thumbnail")
    assert res.status_code == 200 and res.headers["content-type"] == "image/webp"
    assert c.get("/api/faces/999999/thumbnail").status_code == 404


# --- 名前を読む・直す ----------------------------------------------------------


def test_find_in_query_takes_longest_name_and_strips_it(pconn):
    people.name_cluster(pconn, 1, "花子")
    long_, _ = people.name_cluster(pconn, 2, "山田花子")
    assert people.find_in_query(pconn, "沖縄の海") is None
    pq = people.find_in_query(pconn, "山田花子さんの誕生日 沖縄")
    assert (pq.id, pq.name, pq.rest) == (long_["id"], "山田花子", "誕生日 沖縄")
    assert people.find_in_query(pconn, "花子ちゃん").rest == ""


def test_remove_faces_keeps_them_away_and_merge_and_delete(pconn):
    img = _image(pconn)
    a = _faces(pconn, img, 1, n=3)
    b = _faces(pconn, _image(pconn), 2, n=3)
    p1, _ = people.name_cluster(pconn, 1, "太郎")
    p2, _ = people.name_cluster(pconn, 2, "たろう")
    rows, total = people.person_faces(pconn, p1["id"], 10, 0)
    assert total == 3 and rows[0]["id"] == a[0]  # 小さい顔から
    assert people.remove_faces(pconn, p1["id"], [a[0], b[0]]) == 1  # 別の人の顔は外さない
    assert pconn.execute("SELECT person_id FROM face_not_person").fetchall() == [{"person_id": p1["id"]}]

    # 同じ名前に変えると、merge のときだけまとめる
    with pytest.raises(people.NameTaken):
        people.rename(pconn, p2["id"], "太郎")
    merged = people.rename(pconn, p2["id"], "太郎", merge=True)
    assert merged["id"] == p1["id"]
    assert people.get_person(pconn, p2["id"]) is None
    assert people.person_faces(pconn, p1["id"], 10, 0)[1] == 5

    assert people.delete_person(pconn, p1["id"])
    assert pconn.execute("SELECT count(*) AS n FROM faces WHERE person_id IS NOT NULL").fetchone()["n"] == 0
    assert pconn.execute("SELECT count(*) AS n FROM face_not_person").fetchone()["n"] == 0


def test_filtered_images_respects_year(pconn):
    old, new = _image(pconn, "2020-01-01 10:00"), _image(pconn, "2024-05-01 10:00")
    _faces(pconn, old, 1, n=2)
    _faces(pconn, new, 1)
    p, _ = people.name_cluster(pconn, 1, "花子")
    assert [r["id"] for r in people.filtered_images(pconn, p["id"], None, False, 10)] == [new, old]
    assert [r["id"] for r in people.filtered_images(pconn, p["id"], 2020, False, 10)] == [old]


@pytest.fixture
def search_api(pconn, monkeypatch):
    """名前を読む検索。Qdrant はメモリ上、query-embedder は偽物、PostgreSQL は一時テーブル。"""
    import httpx
    from qdrant_client import QdrantClient

    from vsl import embedding, vectors
    from vsl.api import main

    qc = QdrantClient(":memory:")
    info = embedding.ModelInfo("fake", None, embedding.INSTRUCTION_VER, embedding.preprocess_ver(1280))
    name = vectors.ensure_collection(qc, info)
    imgs = [_image(pconn) for _ in range(4)]
    base = np.ones(embedding.DIM, dtype=np.float32) / np.sqrt(embedding.DIM)
    rng = np.random.default_rng(0)
    points = []
    for k, i in enumerate(imgs):  # 後ろの写真ほどクエリに近い
        v = base + (3 - k) * 0.3 * rng.standard_normal(embedding.DIM)
        points.append((i, (v / np.linalg.norm(v)).tolist(), {"is_screenshot": False}))
    vectors.upsert(qc, name, points)
    _faces(pconn, imgs[0], 1, n=3)  # 花子は、いちばん遠い写真にだけ写っている
    people.name_cluster(pconn, 1, "花子")
    texts = []

    def handler(req: httpx.Request) -> httpx.Response:
        import json

        texts.append(json.loads(req.content)["texts"][0])
        return httpx.Response(200, json={"vectors": [base.tolist()], "info": info.__dict__})

    monkeypatch.setitem(main.state, "http", httpx.Client(transport=httpx.MockTransport(handler), base_url="http://qe"))
    monkeypatch.setitem(main.state, "qdrant", qc)
    monkeypatch.setattr(main, "_conn", lambda: contextlib.nullcontext(pconn))
    monkeypatch.setattr(main, "_hits_out", lambda hits: [{"id": str(i)} for i, _ in hits])
    yield TestClient(main.app), imgs, texts
    qc.close()


def test_search_reads_person_name_and_puts_their_photos_first(search_api):
    c, imgs, texts = search_api
    body = c.get("/api/search", params={"q": "花子の海", "limit": 4}).json()
    assert texts == ["海"]  # 名前は Embedding に渡さない
    assert body["person"]["name"] == "花子" and body["person"]["count"] == 1
    assert body["results"][0]["id"] == str(imgs[0])  # 遠くても、花子の写真が先
    assert {r["id"] for r in body["results"]} == {str(i) for i in imgs}

    plain = c.get("/api/search", params={"q": "花子の海", "limit": 4, "no_person": "true"}).json()
    assert plain["person"] is None and plain["results"][0]["id"] == str(imgs[3])

    only = c.get("/api/search", params={"q": "花子"}).json()
    assert len(texts) == 2  # 名前だけなら Embedding を作らない
    assert [r["id"] for r in only["results"]] == [str(imgs[0])]
