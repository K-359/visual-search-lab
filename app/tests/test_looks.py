"""代表写真を写りの良さで選ぶ（ADR 0028）。写真もモデルも使わず、合成した画像とベクトルで試す。"""

import io
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from types import SimpleNamespace

import httpx
import numpy as np
import pytest
from PIL import Image

from test_people import _faces, _image, client, pconn  # noqa: F401
from vsl import looks, people

T0 = datetime(2026, 1, 1)


def _rows(n: int, **over) -> list[dict]:
    rows = [{"id": i, "look": 0.0, "look_sharp": 100.0 + i, "size_px": 200, "taken": T0 + timedelta(days=i)} for i in range(n)]
    for k, values in over.items():
        for i, v in values.items():
            rows[i][k] = v
    return rows


def test_rank_prefers_look_then_size_and_keeps_every_face():
    assert looks.rank([], False) == []
    assert looks.rank(_rows(1), False) == [0]
    assert looks.rank(_rows(5, look={3: 0.2}, size_px={1: 400}), False)[:2] == [3, 1]
    # ぼけた顔（全体の15%）は、点が高くても後ろに回す
    order = looks.rank(_rows(20, look={7: 0.5, 3: 0.2}, look_sharp={7: 1.0}), False)
    assert order[0] == 3 and order.index(7) > 15 and sorted(order) == list(range(20))
    # 連写は、よい1枚だけを前に出す
    order = looks.rank(_rows(5, look={1: 0.3, 2: 0.29}, taken={2: T0 + timedelta(days=1, seconds=20)}), False)
    assert order[0] == 1 and order[-1] == 2
    rng = np.random.default_rng(0)
    for n in (1, 5, 30):
        rows = _rows(n, look=dict(enumerate(rng.random(n))), look_sharp=dict(enumerate(rng.random(n))))
        assert all(looks.best(rows, c) == looks.rank(rows, c)[0] for c in (False, True))
    assert looks.best([], False) is None


class FakeModel:
    """画像の赤さを「素敵」、青さを「笑っている子ども」の向きにする。"""

    def __init__(self):
        self.asked, self.error = [], None

    def embed_texts(self, texts):
        self.asked.append(texts)
        k = 0 if texts == looks.PROMPTS[False][0] else 2 if texts == looks.PROMPTS[True][0] else 1
        return np.tile(np.eye(3, dtype=np.float32)[k], (len(texts), 1))

    def embed_images(self, images):
        if self.error:
            raise self.error
        assert all(max(im.size) == looks.SIDE for im in images)
        return np.stack([np.asarray(im, dtype=np.float32).mean((0, 1)) / 255 + 0.01 for im in images])


def _webp(color) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (800, 600), color).save(buf, "WEBP")
    return buf.getvalue()


@pytest.fixture
def scorer(pconn):  # noqa: F811
    store: dict = {}

    def fetch(row):
        got = store[row["image_id"]]
        if isinstance(got, Exception):
            raise got
        return got

    with ThreadPoolExecutor(2) as pool:
        s = looks.Scorer(pconn, fetch, FakeModel(), pool, SimpleNamespace(stopped=False))
        s.store = store
        yield s


def _person(conn, store, cluster, name, colors, is_child=False):
    ids = []
    for k, c in enumerate(colors):
        img = _image(conn, f"2024-05-{k + 1:02d} 10:00")
        store[img] = c if isinstance(c, Exception) else _webp(c)
        ids += _faces(conn, img, cluster, size=200 - k)  # 先の写真ほど顔が大きい
    pid = people.name_cluster(conn, cluster, name)[0]["id"]
    people.set_child(conn, pid, is_child)
    return pid, ids


def _cover(conn, pid):
    return next(p["cover_face_id"] for p in people.list_people(conn) if p["id"] == pid)


DULL, NICE, BLUE = (90, 90, 90), (230, 60, 60), (60, 60, 230)


def test_cover_is_automatic_until_the_user_chooses(pconn, scorer):  # noqa: F811
    pid, ids = _person(pconn, scorer.store, 1, "花子", [DULL, DULL, NICE, DULL])
    assert _cover(pconn, pid) == ids[0]  # 採点する前は、大きい顔
    assert scorer.step() == 4 and scorer.step() == 0
    assert _cover(pconn, pid) == ids[2]

    got = people.cover_candidates(pconn, pid)
    assert got["chosen"] is None and got["auto"] == ids[2] and got["scored"] and got["faces"][0] == ids[2] and sorted(got["faces"]) == ids

    assert people.set_cover(pconn, pid, ids[1])
    assert _cover(pconn, pid) == ids[1] and people.cover_candidates(pconn, pid)["chosen"] == ids[1]
    assert people.set_cover(pconn, pid, None)
    assert _cover(pconn, pid) == ids[2]

    # 代表に選んだ顔を「この人ではない」で外すと、自動に戻り、点も残らない
    people.set_cover(pconn, pid, ids[2])
    people.remove_faces(pconn, pid, [ids[2]])
    assert _cover(pconn, pid) != ids[2]
    row = pconn.execute("SELECT look, look_kind FROM faces WHERE id = %s", (ids[2],)).fetchone()
    assert row == {"look": None, "look_kind": None}
    assert not people.set_cover(pconn, pid, ids[2])  # もうこの人の顔ではない


def test_new_photo_can_become_the_cover(pconn, scorer):  # noqa: F811
    pid, ids = _person(pconn, scorer.store, 1, "花子", [DULL, DULL, DULL])
    scorer.step()
    img = _image(pconn, "2024-06-01 10:00")
    scorer.store[img] = _webp(NICE)
    new = _faces(pconn, img, None)[0]
    pconn.execute("UPDATE faces SET person_id = %s, assigned_by = 'auto' WHERE id = %s", (pid, new))
    assert _cover(pconn, pid) != new  # 採点するまでは変わらない
    assert scorer.step() == 1 and _cover(pconn, pid) == new


def test_children_are_never_scored_for_looks(pconn, scorer):  # noqa: F811
    pid, ids = _person(pconn, scorer.store, 1, "子", [DULL, NICE, BLUE], is_child=True)
    scorer.step()
    assert scorer.embedder.asked == list(looks.PROMPTS[True])  # 大人の言葉は使っていない
    assert _cover(pconn, pid) == ids[2]

    # 印を変えると前の点を消して、採点し直す
    people.set_child(pconn, pid, False)
    assert pconn.execute("SELECT count(*) AS n FROM faces WHERE look IS NOT NULL").fetchone()["n"] == 0
    assert scorer.step() == 3 and _cover(pconn, pid) == ids[1]
    people.set_child(pconn, pid, True)
    kinds = pconn.execute("SELECT DISTINCT look_kind FROM faces").fetchall()
    assert kinds == [{"look_kind": None}]

    # 採点のあいだに「子ども」の印が付いたら、大人としての点は書かない
    people.set_child(pconn, pid, False)
    load = scorer._load
    scorer._load = lambda row: (people.set_child(pconn, pid, True), load(row))[1]
    scorer.pool = SimpleNamespace(submit=lambda f, r: SimpleNamespace(result=lambda: f(r)))
    scorer.step()
    assert pconn.execute("SELECT DISTINCT look_kind FROM faces").fetchall() == [{"look_kind": None}]


def test_merge_keeps_a_chosen_cover_and_delete_clears_scores(pconn, scorer):  # noqa: F811
    a, a_ids = _person(pconn, scorer.store, 1, "太郎", [DULL, DULL])
    b, b_ids = _person(pconn, scorer.store, 2, "たろう", [DULL, NICE])
    scorer.step(), scorer.step()
    people.set_cover(pconn, b, b_ids[0])
    people.rename(pconn, b, "太郎", merge=True)
    assert _cover(pconn, a) == b_ids[0]  # まとめた先で選んでいなければ引き継ぐ
    assert people.delete_person(pconn, a)
    assert pconn.execute("SELECT count(*) AS n FROM faces WHERE look_kind IS NOT NULL").fetchone()["n"] == 0


def test_pending_takes_many_days_first(pconn, scorer, monkeypatch):  # noqa: F811
    monkeypatch.setattr(looks, "PER_PERSON", 3)
    same_day = [_image(pconn, f"2024-05-01 10:0{k}") for k in range(3)]
    ids = [_faces(pconn, i, 1, size=300 - k)[0] for k, i in enumerate(same_day)]
    other = [_faces(pconn, _image(pconn, f"2024-05-0{d} 10:00"), 1, size=80)[0] for d in (2, 3)]
    people.name_cluster(pconn, 1, "花子")
    assert {r["id"] for r in looks.pending(pconn)} == {ids[0], *other}


def test_failures_do_not_loop_or_lose_the_photo_index(pconn, scorer):  # noqa: F811
    def status(code):
        return httpx.HTTPStatusError("x", request=httpx.Request("GET", "http://a"), response=httpx.Response(code))

    pid, ids = _person(pconn, scorer.store, 1, "花子", [status(404), NICE])
    gone = next(iter(scorer.store))
    scorer.store[gone] = status(503)  # api が起動中。記録せずに待つ
    assert scorer.step() == 0 and len(looks.pending(pconn)) == 2
    scorer.store[gone] = status(404)  # プレビューがない顔は、点なしで終わりにする
    assert scorer.step() == 2 and looks.pending(pconn) == [] and _cover(pconn, pid) == ids[1]

    _person(pconn, scorer.store, 2, "次郎", [DULL])
    scorer.stopper.stopped = True
    assert scorer.step() == 0 and len(looks.pending(pconn)) == 1
    scorer.stopper.stopped = False
    scorer.embedder.error = RuntimeError("model")
    assert scorer.step() == 0 and scorer.disabled and len(looks.pending(pconn)) == 1


def test_cover_api(client, pconn):  # noqa: F811
    c, _ = client
    ids = _faces(pconn, _image(pconn), 1, n=3) + _faces(pconn, _image(pconn), 2, n=3)
    pid = c.post("/api/people", json={"cluster": 1, "name": "花子"}).json()["id"]
    assert c.put(f"/api/people/{pid}/child", json={"is_child": True}).json() == {"is_child": True}
    c.post("/api/people", json={"cluster": 2, "name": "太郎"})
    assert {p["name"]: p["is_child"] for p in c.get("/api/people").json()["people"]} == {"花子": True, "太郎": False}

    body = c.get(f"/api/people/{pid}/cover", params={"limit": 2}).json()
    assert body["chosen"] is None and body["auto"] == ids[2] and body["scored"] is False and body["is_child"] is True
    assert [f["id"] for f in body["faces"]] == [ids[2], ids[1]] and body["next"] == 2
    assert "look" not in str(body)
    assert c.get(f"/api/people/{pid}/cover", params={"offset": 2, "limit": 2}).json()["next"] is None

    assert c.put(f"/api/people/{pid}/cover", json={"face_id": ids[0]}).json() == {"chosen": ids[0]}
    covers = {p["id"]: p["cover_url"] for p in c.get("/api/people").json()["people"]}
    assert covers[pid] == f"/api/faces/{ids[0]}/thumbnail"
    assert c.put(f"/api/people/{pid}/cover", json={"face_id": ids[4]}).status_code == 404  # 別の人の顔
    assert c.put(f"/api/people/{pid}/cover", json={}).status_code == 422
    assert c.put(f"/api/people/{pid}/cover", json={"face_id": None}).json() == {"chosen": None}
    assert c.put(f"/api/people/{pid}/child", json={"is_child": False}).json() == {"is_child": False}
    assert c.get("/api/people/999999/cover").status_code == 404
    assert c.put("/api/people/999999/cover", json={"face_id": None}).status_code == 404
    assert c.put("/api/people/999999/child", json={"is_child": True}).status_code == 404
