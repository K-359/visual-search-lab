"""座標 → 都道府県・国と、検索の言葉の地名の読み取り（ADR 0024）。"""

import uuid

import numpy as np
import pytest
from qdrant_client import QdrantClient

from vsl import embedding, places, vectors


@pytest.mark.parametrize(
    ("lat", "lon", "admin1", "country"),
    [
        (26.21, 127.68, "沖縄県", "日本"),  # 那覇
        (26.5, 127.9, "沖縄県", "日本"),  # 沖縄の近くの海の上（10km 以内のいちばん近い州県）
        (35.0116, 135.7681, "京都府", "日本"),
        (43.06, 141.35, "北海道", "日本"),
        (21.28, -157.83, "ハワイ州", "アメリカ合衆国"),  # ワイキキ
    ],
)
def test_lookup(lat, lon, admin1, country):
    p = places.lookup(lat, lon)
    assert (p.admin1, p.country) == (admin1, country)


def test_lookup_returns_none_far_from_land_or_without_gps():
    assert places.lookup(30.0, 140.0) is None  # 太平洋のまんなか
    assert places.lookup(None, None) is None


@pytest.mark.parametrize(
    ("q", "value", "word"),
    [
        ("沖縄の海で撮った夕焼け", "沖縄県", "沖縄"),  # 語尾の「県」がなくても読む
        ("北海道のラーメン", "北海道", "北海道"),  # 「道」は取らない
        ("東京都庁", "東京都", "東京都"),  # 「京都」より長い「東京都」を選ぶ
        ("横浜の夜景", "神奈川県", "横浜"),  # よく使う地名は都道府県として読む
        ("ハワイの海", "ハワイ州", "ハワイ"),
        ("韓国のカフェ", "韓国", "韓国"),  # 国
        ("アメリカ旅行", "アメリカ合衆国", "アメリカ"),
    ],
)
def test_find_in_query(q, value, word):
    r = places.find_in_query(q)
    assert (r.value, r.word) == (value, word)


@pytest.mark.parametrize("q", ["健康診断の書類", "日本酒", "中央線", "北口の改札", "南国のビーチ"])
def test_find_in_query_ignores_ordinary_words(q):
    assert places.find_in_query(q) is None


def test_label():
    assert places.label("日本", "沖縄県") == "沖縄県"
    assert places.label("アメリカ合衆国", "ハワイ州") == "アメリカ合衆国 ハワイ州"
    assert places.label(None, None) is None


def test_fill_missing(conn):
    rows = {"naha": (26.21, 127.68), "sea": (30.0, 140.0), "nogps": (None, None)}
    ids = {}
    for name, (lat, lon) in rows.items():
        ids[name] = uuid.uuid4()
        conn.execute(
            "INSERT INTO images (id, sha256, original_name, source, content_type, size_bytes, gps_lat, gps_lon)"
            " VALUES (%s, %s, %s, 'web', 'image/jpeg', 1, %s, %s)",
            (ids[name], uuid.uuid4().hex * 2, name, lat, lon),
        )
    assert places.fill_missing(conn, batch=1) == 1  # 1件ずつでも、海の上で止まらずに最後まで進む
    got = {r["original_name"]: r["place_admin1"] for r in conn.execute("SELECT original_name, place_admin1 FROM images")}
    assert got == {"naha": "沖縄県", "sea": None, "nogps": None}
    assert places.fill_missing(conn) == 0  # もう一度実行しても変わらない


def test_search_puts_place_first_but_keeps_others(monkeypatch):
    from vsl.api import main

    qc = QdrantClient(":memory:")
    info = embedding.ModelInfo("fake", None, embedding.INSTRUCTION_VER, embedding.preprocess_ver(1280))
    name = vectors.ensure_collection(qc, info)
    rng = np.random.default_rng(0)
    q = rng.standard_normal(embedding.DIM)
    near_other = (q + 0.1 * rng.standard_normal(embedding.DIM)).tolist()  # クエリにいちばん近いが、沖縄ではない
    far_okinawa = (q + 0.8 * rng.standard_normal(embedding.DIM)).tolist()  # 遠いが、沖縄
    no_gps = (q + 0.5 * rng.standard_normal(embedding.DIM)).tolist()
    a, b, c = (str(uuid.uuid4()) for _ in range(3))
    vectors.upsert(qc, name, [
        (a, near_other, {"place_admin1": "神奈川県"}),
        (b, far_okinawa, {"place_admin1": "沖縄県"}),
        (c, no_gps, {"place_admin1": None}),
    ])
    monkeypatch.setitem(main.state, "qdrant", qc)
    monkeypatch.setattr(main, "_hits_out", lambda hits: [{"id": str(i)} for i, _ in hits])

    pq = places.find_in_query("沖縄の海")
    out = main._search_vector(q.tolist(), info.__dict__, 10, vectors.Filters(), 0.0, pq)
    assert [r["id"] for r in out["results"]] == [b, a, c]  # 沖縄を先に、残りは近い順
    assert out["place"] == {"name": "沖縄県", "word": "沖縄", "count": 1}
    plain = main._search_vector(q.tolist(), info.__dict__, 10, vectors.Filters(), 0.0)
    assert [r["id"] for r in plain["results"]] == [a, c, b] and plain["place"] is None
