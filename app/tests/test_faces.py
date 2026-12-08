"""顔の処理（ADR 0025）。顔の写真は使わず、合成したベクトルと偽の検出器で試す。"""

import io
from datetime import datetime, timezone
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pytest
from PIL import Image

from vsl import faces
from vsl.config import get_settings

DIM = 128


def _group(rng, n: int, noise: float) -> np.ndarray:
    base = rng.standard_normal(DIM)
    x = base + noise * rng.standard_normal((n, DIM))
    return x / np.linalg.norm(x, axis=1, keepdims=True)


def test_dbscan_groups_people_and_leaves_strangers():
    rng = np.random.default_rng(0)
    a, b, c = _group(rng, 12, 0.3), _group(rng, 7, 0.3), _group(rng, 2, 0.3)  # c は2個しかない
    strangers = _group(rng, 1, 0.0)
    strangers = np.vstack([strangers, _group(rng, 1, 0.0), _group(rng, 1, 0.0)])
    x = np.vstack([b, strangers, a, c])
    labels = faces.dbscan(x, sim=0.6, min_samples=3, chunk=5)  # ブロックの境目もまたぐ
    assert set(labels[7 + 3:7 + 3 + 12]) == {1}  # いちばん大きいまとまりが 1
    assert set(labels[:7]) == {2}
    assert set(labels[7:10]) == {-1}  # 似た顔のない人はまとめない
    assert set(labels[-2:]) == {-1}  # min_samples に足りない


def test_dbscan_joins_a_chain_of_core_faces():
    """直接は遠くても、核の顔を介してつながれば同じまとまり（年月で少しずつ変わる顔）。"""
    rng = np.random.default_rng(1)
    start, end = rng.standard_normal(DIM), rng.standard_normal(DIM)
    steps = np.linspace(0, 1, 30)[:, None]
    x = (1 - steps) * start + steps * end + 0.01 * rng.standard_normal((30, DIM))
    x /= np.linalg.norm(x, axis=1, keepdims=True)
    assert float(x[0] @ x[-1]) < 0.6
    labels = faces.dbscan(x, sim=0.6, min_samples=3, chunk=7)
    assert set(labels) == {1}


def test_dbscan_attaches_border_face_to_nearest_core():
    rng = np.random.default_rng(2)
    a = _group(rng, 6, 0.2)
    center = a.mean(axis=0)
    # 核の1個とだけ近い顔（自分の近くに3個はない）
    border = a[0] + 0.9 * rng.standard_normal(DIM) * np.linalg.norm(a[0] - center)
    border /= np.linalg.norm(border)
    sims = a @ border
    labels = faces.dbscan(np.vstack([a, border]), sim=float(np.sort(sims)[-1]) - 1e-4, min_samples=2)
    assert labels[-1] == labels[int(np.argmax(sims))] != -1


def test_dbscan_empty_and_summary():
    assert faces.dbscan(np.zeros((0, DIM), np.float32), 0.5, 3).tolist() == []
    s = faces.summarize(np.array([1, 1, 1, 2, 2, -1]))
    assert s == {
        "faces": 6, "clusters": 2, "unclustered": 1, "sizes_top10": [3, 2],
        "clusters_by_size": {"100以上": 0, "20〜99": 0, "5〜19": 0, "2〜4": 2, "1": 0},
    }


# --- PostgreSQL を使うテスト ----------------------------------------------------


@pytest.fixture
def fconn(conn):
    """一時テーブルの faces（本物のデータに触れない）。images も conftest の一時テーブル。"""
    conn.execute("CREATE TEMP TABLE faces (LIKE public.faces INCLUDING ALL)")
    conn.execute("CREATE TEMP TABLE face_not_person (LIKE public.face_not_person INCLUDING ALL)")
    return conn


def _insert(conn, status: str, faces_at=None) -> uuid.UUID:
    i = uuid.uuid4()
    conn.execute(
        "INSERT INTO images (id, sha256, original_name, source, content_type, size_bytes, status, faces_at)"
        " VALUES (%s, %s, 'x.jpg', 'web', 'image/jpeg', 1, %s, %s)",
        (i, uuid.uuid4().hex * 2, status, faces_at),
    )
    time.sleep(0.001)  # created_at の順を決める
    return i


def _webp() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (40, 30), (10, 20, 30)).save(buf, "WEBP")
    return buf.getvalue()


def _face(seed: int, size: int = 80, score: float = 0.95) -> faces.Face:
    v = np.random.default_rng(seed).standard_normal(DIM).astype(np.float32)
    return faces.Face((0.1, 0.2, 0.3, 0.4), score, size, v / np.linalg.norm(v))


def test_worker_processes_only_thumbnailed_photos_once(fconn):
    todo = [_insert(fconn, "thumbnailed"), _insert(fconn, "indexed")]
    skip = [_insert(fconn, "received"), _insert(fconn, "failed"), _insert(fconn, "indexed", faces_at=datetime.now(timezone.utc))]
    broken = _insert(fconn, "indexed")
    seen = []

    def fetch(row):
        seen.append(row["id"])
        if row["id"] == broken:
            raise faces.ObjectNotFound("x")
        return _webp()

    calls = []

    def detect(bgr):  # 最初の写真（いちばん古い todo[0]）にだけ顔が2個ある
        assert bgr.shape == (30, 40, 3)
        calls.append(1)
        return [_face(1), _face(2, size=30)] if len(calls) == 1 else []

    with ThreadPoolExecutor(2) as pool:
        w = faces.Worker(fconn, fetch, detect, pool, batch=2)
        while w.step():
            pass
    assert sorted(seen, key=str) == sorted([*todo, broken], key=str)
    assert w.stats == {**w.stats, "images": 3, "faces": 2, "errors": 1}
    rows = fconn.execute("SELECT image_id, box, size_px, model, array_length(embedding, 1) AS dim FROM faces").fetchall()
    assert {r["image_id"] for r in rows} == {todo[0]}
    assert rows[0]["box"] == pytest.approx([0.1, 0.2, 0.3, 0.4])
    assert {r["dim"] for r in rows} == {DIM} and {r["model"] for r in rows} == {faces.MODEL}
    err = fconn.execute("SELECT faces_at, faces_error FROM images WHERE id = %s", (broken,)).fetchone()
    assert err["faces_at"] is not None and err["faces_error"] == "ObjectNotFound"
    assert all(
        fconn.execute("SELECT faces_at FROM images WHERE id = %s", (i,)).fetchone()["faces_at"] is None
        for i in skip[:2]
    )
    st = faces.stats(fconn)
    assert st["images"] == {"todo": 0, "done": 3, "errors": 1}
    assert st["faces"]["faces"] == 2 and st["faces"]["assignable"] == 1


def test_worker_stops_at_limit(fconn):
    for _ in range(5):
        _insert(fconn, "indexed")
    with ThreadPoolExecutor(1) as pool:
        w = faces.Worker(fconn, lambda r: _webp(), lambda b: [], pool, batch=2, limit=3)
        while w.step():
            pass
    assert w.stats["images"] == 3
    assert faces.stats(fconn)["images"]["todo"] == 2


def test_save_skips_deleted_photo(fconn):
    i = _insert(fconn, "indexed")
    fconn.execute("DELETE FROM images WHERE id = %s", (i,))
    assert not faces.save(fconn, i, [_face(1)])
    assert fconn.execute("SELECT count(*) AS n FROM faces").fetchone()["n"] == 0


def test_cluster_writes_only_assignable_faces(fconn):
    rng = np.random.default_rng(3)
    i = _insert(fconn, "indexed")
    group = _group(rng, 4, 0.1).astype(np.float32)
    big = [faces.Face((0, 0, 0.1, 0.1), 0.95, 80, v) for v in group]
    small = faces.Face((0, 0, 0.01, 0.01), 0.95, 25, group[0])  # 小さい顔はまとめない
    faces.save(fconn, i, [*big, small])
    ids, x = faces.load_for_clustering(fconn)
    assert len(ids) == 4
    faces.write_clusters(fconn, ids, faces.dbscan(x, 0.5, 3))
    rows = fconn.execute("SELECT size_px, cluster FROM faces ORDER BY id").fetchall()
    assert [r["cluster"] for r in rows] == [1, 1, 1, 1, None]


def test_model_loads_and_finds_no_face_in_blank_image():
    """モデルのファイルがあるときだけ（CI にはない）。"""
    d = get_settings().face_model_dir
    if not (d / faces.RECOGNIZER_FILE).is_file():
        pytest.skip("顔のモデルがありません")
    m = faces.FaceModel(d)
    assert m.detect(np.full((480, 640, 3), 128, np.uint8)) == []


def test_worker_waits_when_api_is_unreachable(fconn):
    """api が起動中でつながらないときは、失敗として記録せず、あとで同じ写真をやり直す。"""
    import httpx

    i = _insert(fconn, "indexed")
    up = []

    def fetch(row):
        if not up:
            raise httpx.ConnectError("refused")
        return _webp()

    with ThreadPoolExecutor(1) as pool:
        w = faces.Worker(fconn, fetch, lambda b: [], pool, batch=2)
        assert w.step() == 0
        assert fconn.execute("SELECT faces_at FROM images WHERE id = %s", (i,)).fetchone()["faces_at"] is None
        up.append(1)
        assert w.step() == 1
    row = fconn.execute("SELECT faces_at, faces_error FROM images WHERE id = %s", (i,)).fetchone()
    assert row["faces_at"] is not None and row["faces_error"] is None


def test_decide_needs_similarity_votes_and_margin():
    persons = np.array([1, 1, 1, 2, 2])
    sims = np.array([
        [0.80, 0.75, 0.10, 0.20, 0.10],  # 1 に近い → 1
        [0.80, 0.10, 0.10, 0.20, 0.10],  # 1 の顔1つだけに近い（票が足りない）
        [0.80, 0.75, 0.10, 0.75, 0.72],  # 1 と 2 の差が小さい（似た別人を取り違えない）
        [0.60, 0.55, 0.10, 0.20, 0.10],  # 類似度が足りない
        [0.80, 0.75, 0.10, 0.20, 0.10],  # 1 は「この人ではない」と外されている
    ], dtype=np.float32)
    rejected = [set(), set(), set(), set(), {1}]
    assert faces.decide(sims, persons, rejected) == [1, None, None, None, None]
    assert faces.decide(sims, np.array([], dtype=np.int64), rejected) == [None] * 5


def test_worker_assigns_new_faces_to_named_people(fconn):
    rng = np.random.default_rng(5)
    ref_img = _insert(fconn, "received")  # worker の対象にしない
    group = _group(rng, 5, 0.1).astype(np.float32)
    faces.save(fconn, ref_img, [faces.Face((0, 0, 0.1, 0.1), 0.95, 80, v) for v in group[:4]])
    fconn.execute("UPDATE faces SET person_id = 7, assigned_by = 'cluster'")  # 名前を付けた人（ID 7）
    new = _insert(fconn, "indexed")
    stranger = _group(rng, 1, 0.0)[0].astype(np.float32)

    def detect(bgr):
        return [faces.Face((0, 0, 0.1, 0.1), 0.95, 80, group[4]), faces.Face((0.5, 0, 0.1, 0.1), 0.95, 80, stranger),
                faces.Face((0, 0.5, 0.05, 0.05), 0.95, 25, group[4])]  # 小さい顔は結び付けない

    with ThreadPoolExecutor(1) as pool:
        w = faces.Worker(fconn, lambda r: _webp(), detect, pool, batch=4)
        while w.step():
            pass
    rows = fconn.execute(
        "SELECT size_px, person_id, assigned_by FROM faces WHERE image_id = %s ORDER BY id", (new,)).fetchall()
    assert [(r["person_id"], r["assigned_by"]) for r in rows] == [(7, "auto"), (None, None), (None, None)]
    assert w.stats["assigned"] == 1
    # 自動で結び付けた顔は、次の判断の基準にしない
    assert len(faces.load_references(fconn).person_ids) == 4
