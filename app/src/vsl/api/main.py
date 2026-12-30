"""検索・アップロード・画像配信の API（architecture.md 6章）。

検索クエリ・ファイル名・位置情報はログに出さない（security.md）。アクセスログもクエリ文字列を含めない。

例:
    python -m vsl.api --port 8000
"""

from __future__ import annotations

import dataclasses
import hashlib
import logging
import re
import tempfile
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import quote

import httpx
from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field

from vsl import control, db, embedding, ids, listing, people, places, queue, storage, vectors
from vsl.config import get_settings
from vsl.worker import setup_logging

log = logging.getLogger("vsl.api")

CONTENT_TYPES = {
    ".heic": "image/heic",
    ".heif": "image/heif",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
}
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
IMMUTABLE = "private, max-age=31536000, immutable"  # 中身は SHA-256 で決まるので変わらない

state: dict = {}


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    with db.connect() as conn:
        db.migrate(conn)
    state["pool"] = db.make_pool()
    state["storage"] = storage.get_storage()
    state["qdrant"] = vectors.client()
    state["http"] = httpx.Client(base_url=settings.query_embedder_url, timeout=60)
    yield
    state["http"].close()
    state["pool"].close()


app = FastAPI(title="Visual Search Lab", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def access_log(request: Request, call_next):
    """メソッド・ルート・ステータス・時間だけを記録する（クエリ文字列やIDの中身は記録しない）。"""
    t = time.perf_counter()
    response = await call_next(request)
    route = request.scope.get("route")
    path = getattr(route, "path", "-")
    log.info("%s %s %d %.0fms", request.method, path, response.status_code, (time.perf_counter() - t) * 1000)
    return response


def _conn():
    return state["pool"].connection()


def _image_out(row: dict) -> dict:
    has_thumbnail = row["status"] in ("thumbnailed", "indexed") or (
        row["status"] == "failed" and row["failed_stage"] == "index"
    )
    base = f"/api/images/{row['id']}"
    out = {
        "id": str(row["id"]),
        "sha256": row["sha256"],
        "original_name": row["original_name"],
        "status": row["status"],
        "width": row["width"],
        "height": row["height"],
        "taken_at": row["taken_at"].isoformat() if row["taken_at"] else None,
        "is_screenshot": row["is_screenshot"],
        "place": places.label(row.get("place_country"), row.get("place_admin1")),  # 都道府県・国（座標は返さない）
        "created_at": row["created_at"].isoformat(),
        "thumbnail_url": f"{base}/thumbnail" if has_thumbnail else None,
        "preview_url": f"{base}/preview" if has_thumbnail else None,
        "original_url": f"{base}/original",
    }
    if row["status"] == "failed":
        out["failed_stage"] = row["failed_stage"]
        out["last_error"] = row["last_error"]
    return out


def _get_row(conn, image_id: uuid.UUID) -> dict:
    row = conn.execute("SELECT * FROM images WHERE id = %s", (image_id,)).fetchone()
    if not row:
        raise HTTPException(404, "画像が見つかりません")
    return row


@app.get("/api/healthz")
def healthz() -> dict:
    with _conn() as conn:
        conn.execute("SELECT 1")
    return {"ok": True}


# --- アップロード -------------------------------------------------------------


def _save_upload(f: UploadFile, source: str, max_bytes: int) -> dict:
    name = Path(f.filename or "").name
    ctype = CONTENT_TYPES.get(Path(name).suffix.lower())
    if not ctype:
        return {"name": name, "result": "error", "error": "対応していない形式です"}
    with tempfile.NamedTemporaryFile(prefix="vsl-upload-") as tmp:
        h, size = hashlib.sha256(), 0
        for block in iter(lambda: f.file.read(1 << 20), b""):
            size += len(block)
            if size > max_bytes:
                return {"name": name, "result": "error", "error": "ファイルが大きすぎます"}
            h.update(block)
            tmp.write(block)
        tmp.flush()
        sha = h.hexdigest()
        image_id = ids.image_id(sha)
        with _conn() as conn:
            if conn.execute("SELECT 1 FROM images WHERE sha256 = %s", (sha,)).fetchone():
                return {"name": name, "result": "duplicate", "id": str(image_id), "sha256": sha}
            # 先に原本を保存してから登録する（登録済みなのに原本がない状態を作らない）
            state["storage"].put_file(storage.original_key(sha), Path(tmp.name), ctype)
            cur = conn.execute(
                """
                INSERT INTO images (id, sha256, original_name, source, content_type, size_bytes)
                VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (sha256) DO NOTHING
                """,
                (image_id, sha, name, source, ctype, size),
            )
    result = "new" if cur.rowcount == 1 else "duplicate"
    return {"name": name, "result": result, "id": str(image_id), "sha256": sha}


@app.post("/api/images")
def upload(
    files: Annotated[list[UploadFile], File()],
    source: Annotated[str, Form(pattern="^(web|import)$")] = "web",
) -> dict:
    max_bytes = get_settings().max_upload_mb * 1024 * 1024
    return {"results": [_save_upload(f, source, max_bytes) for f in files]}


class CheckRequest(BaseModel):
    sha256: list[str] = Field(max_length=5000)


@app.post("/api/images/check")
def check(req: CheckRequest) -> dict:
    """未登録の SHA-256 だけを返す（import-cli 用）。"""
    hashes = [h.lower() for h in req.sha256]
    if any(not SHA256_RE.match(h) for h in hashes):
        raise HTTPException(422, "SHA-256 の形式が正しくありません")
    with _conn() as conn:
        found = {r["sha256"] for r in conn.execute("SELECT sha256 FROM images WHERE sha256 = ANY(%s)", (hashes,))}
    return {"missing": [h for h in dict.fromkeys(hashes) if h not in found]}


# --- 一覧・メタデータ・画像 ---------------------------------------------------


@app.get("/api/images")
def list_images(
    status: Annotated[str | None, Query(pattern="^(received|thumbnailed|indexed|failed)$")] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 60,
    order: Literal["taken", "added"] = "added",
    cursor: Annotated[str | None, Query(max_length=500)] = None,
) -> dict:
    """新しい順に返す（order=taken は撮影日時、added はアップロードした日時）。続きは next を cursor に渡して取る。"""
    with _conn() as conn:
        try:
            rows, nxt = listing.page(conn, order, limit, status, cursor)
        except listing.BadCursor:
            raise HTTPException(400, "cursor が正しくありません") from None
    return {"images": [_image_out(r) for r in rows], "next": nxt}


class FileTime(BaseModel):
    sha256: str = Field(pattern="^[0-9a-f]{64}$")
    file_time: datetime  # 写真アプリの日付（日本時間、時差なし）


class FileTimes(BaseModel):
    items: list[FileTime] = Field(min_length=1, max_length=1000)


@app.post("/api/images/file-times")
def set_file_times(body: FileTimes) -> dict:
    """写真アプリの日付を書き込む（import-cli の file-times。「写真」のタブの並びに使う）。"""
    if any(i.file_time.tzinfo is not None for i in body.items):
        raise HTTPException(422, "file_time は時差なしの日本時間で送ってください")
    with _conn() as conn:
        missing = listing.set_file_times(conn, [(i.sha256, i.file_time) for i in body.items])
        # 絞り込みに使う Qdrant の date も合わせる（インデックス済みの画像だけ）
        rows = conn.execute(
            "SELECT * FROM images WHERE sha256 = ANY(%s) AND status = 'indexed'", ([i.sha256 for i in body.items],)
        ).fetchall()
    collection = vectors.alias_target(state["qdrant"])
    if rows and collection is not None:
        vectors.sync_payload(state["qdrant"], collection, rows)
    log.info("写真アプリの日付を書き込みました: %d 件（未登録 %d 件）", len(body.items) - len(missing), len(missing))
    return {"updated": len(body.items) - len(missing), "missing": missing}


@app.get("/api/images/{image_id}")
def get_image(image_id: uuid.UUID) -> dict:
    with _conn() as conn:
        return _image_out(_get_row(conn, image_id))


def _stream(key: str, media_type: str, headers: dict) -> StreamingResponse:
    try:
        chunks, size = state["storage"].open_stream(key)
    except storage.ObjectNotFound:
        raise HTTPException(404, "画像がまだありません") from None
    return StreamingResponse(chunks, media_type=media_type, headers={"Content-Length": str(size), **headers})


@app.get("/api/images/{image_id}/thumbnail")
def thumbnail(image_id: uuid.UUID) -> StreamingResponse:
    with _conn() as conn:
        row = _get_row(conn, image_id)
    return _stream(storage.thumbnail_key(row["sha256"]), "image/webp", {"Cache-Control": IMMUTABLE})


@app.get("/api/images/{image_id}/preview")
def preview(image_id: uuid.UUID) -> StreamingResponse:
    with _conn() as conn:
        row = _get_row(conn, image_id)
    return _stream(storage.preview_key(row["sha256"]), "image/webp", {"Cache-Control": IMMUTABLE})


@app.get("/api/images/{image_id}/original")
def original(image_id: uuid.UUID) -> StreamingResponse:
    """原本（位置情報を含む）。Tailscale 内からだけ届く。"""
    with _conn() as conn:
        row = _get_row(conn, image_id)
    disposition = f"inline; filename*=UTF-8''{quote(row['original_name'])}"
    return _stream(
        storage.original_key(row["sha256"]),
        row["content_type"],
        {"Cache-Control": IMMUTABLE, "Content-Disposition": disposition},
    )


# --- 処理状況・再試行・削除 ---------------------------------------------------


@app.get("/api/status")
def status() -> dict:
    with _conn() as conn:
        rows = conn.execute("SELECT status, count(*) AS n FROM images GROUP BY status").fetchall()
    counts = {s: 0 for s in ("received", "thumbnailed", "indexed", "failed")}
    counts.update({r["status"]: r["n"] for r in rows})
    return {"counts": counts, "total": sum(counts.values())}


@app.post("/api/images/{image_id}/retry")
def retry(image_id: uuid.UUID) -> dict:
    with _conn() as conn:
        if not queue.retry(conn, image_id):
            raise HTTPException(409, "失敗した画像ではありません")
        return _image_out(_get_row(conn, image_id))


@app.delete("/api/images/{image_id}")
def delete(image_id: uuid.UUID) -> dict:
    """完全削除（import-cli purge 用）。Qdrant → S3 → PostgreSQL の順に消す。

    途中で失敗しても行が残るので、もう一度実行すれば最後まで消える。
    S3 は削除マーカーを置くだけで、古いバージョンはライフサイクルで消える（ADR 0013）。
    """
    with _conn() as conn:
        row = _get_row(conn, image_id)
        vectors.delete_everywhere(state["qdrant"], image_id)
        for key in storage.all_keys(row["sha256"]):
            state["storage"].delete(key)
        conn.execute("DELETE FROM images WHERE id = %s", (image_id,))
    return {"id": str(image_id), "sha256": row["sha256"]}


@app.post("/api/system/stop")
def stop_server() -> dict:
    """CPU機を止めるよう頼む（ADR 0020）。止めるかどうかは CPU機が決める。"""
    control_dir = get_settings().control_dir
    if control_dir is None or not control_dir.is_dir():
        raise HTTPException(503, "この環境では、画面から停止できません")
    stopping, message = control.request_stop(control_dir)
    log.info("停止の依頼: %s", {True: "停止する", False: "停止しない", None: "返事なし"}[stopping])
    return {"stopping": stopping, "message": message}


# --- 検索 ---------------------------------------------------------------------


@app.get("/api/search")
def search(
    q: Annotated[str, Query(max_length=200)] = "",
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    year: Annotated[int | None, Query(ge=1900, le=2100)] = None,
    no_screenshots: bool = False,
    no_place: bool = False,
    person: Annotated[int | None, Query(ge=1)] = None,
) -> dict:
    """q に都道府県・州・国の名前があれば、その場所の写真を上に並べる（ADR 0024）。no_place で読まない。

    person を選ぶと、その人が写っている写真だけに絞る（ADR 0027）。q が空なら、その人の写真を新しい順に返す。
    """
    t = time.perf_counter()
    q = q.strip()
    if not q and person is None:
        raise HTTPException(422, "言葉か人を指定してください")
    filters = _filters(year, no_screenshots, person)
    if not q:
        with _conn() as conn:
            rows = people.filtered_images(conn, person, year, no_screenshots, limit)
        return {"results": [_image_out(r) for r in rows], "place": None, "indexed": True,
                "took_ms": round((time.perf_counter() - t) * 1000), "embed_ms": 0}
    try:
        res = state["http"].post("/embed", json={"texts": [q]})
        res.raise_for_status()
    except httpx.HTTPError:
        raise HTTPException(503, "クエリのEmbeddingを作れませんでした（query-embedder を確認してください）") from None
    body = res.json()
    place = None if no_place else places.find_in_query(q)
    return _search_vector(body["vectors"][0], body["info"], limit, filters, t, place)


def _filters(year: int | None, no_screenshots: bool, person: int | None) -> vectors.Filters:
    """検索の絞り込み。person はその人が写っている写真の ID に変える（いなければ 404）。"""
    ids = None
    if person is not None:
        with _conn() as conn:
            if not people.get_person(conn, person):
                raise HTTPException(404, "この人は見つかりません")
            ids = tuple(str(i) for i in people.image_ids(conn, person))
    return vectors.Filters(year, no_screenshots, ids=ids)


MAX_QUERY_IMAGE_BYTES = 50 * 1024 * 1024


@app.post("/api/search/image")
def search_by_image(
    file: Annotated[UploadFile, File()],
    limit: Annotated[int, Query(ge=1, le=100)] = 60,
    year: Annotated[int | None, Query(ge=1900, le=2100)] = None,
    no_screenshots: bool = False,
    person: Annotated[int | None, Query(ge=1)] = None,
) -> dict:
    """画像に見た目の近い写真を探す。画像は保存せず、ログにも出さない（ファイル名も残さない）。"""
    t = time.perf_counter()
    data = file.file.read(MAX_QUERY_IMAGE_BYTES + 1)
    if len(data) > MAX_QUERY_IMAGE_BYTES:
        raise HTTPException(413, "画像が大きすぎます（50MB まで）")
    try:
        # CPU では1枚に10秒ほどかかる。テキストの検索より長く待つ
        res = state["http"].post("/embed-image", content=data, timeout=180)
    except httpx.HTTPError:
        raise HTTPException(503, "画像のEmbeddingを作れませんでした（query-embedder を確認してください）") from None
    if res.status_code in (400, 413):
        raise HTTPException(res.status_code, res.json().get("detail", "画像として読めませんでした"))
    if res.status_code != 200:
        raise HTTPException(503, "画像のEmbeddingを作れませんでした（query-embedder を確認してください）")
    body = res.json()
    return _search_vector(body["vector"], body["info"], limit, _filters(year, no_screenshots, person), t)


def _search_vector(
    vector: list[float],
    info: dict,
    limit: int,
    filters: vectors.Filters,
    t: float,
    place: places.PlaceQuery | None = None,
) -> dict:
    """クエリのベクトルで探す。t は受け付けた時刻（perf_counter）。

    place があれば、その場所の結果を先に、残りを後に並べる。位置情報のない写真も出るよう、絞り込みにはしない。
    """
    embed_ms = (time.perf_counter() - t) * 1000
    qc = state["qdrant"]
    target = vectors.alias_target(qc)
    expected = embedding.collection_name(embedding.ModelInfo(**info))
    if target is not None and target != expected:
        # モデルや前処理が違うベクトル同士を比べても意味がない
        raise HTTPException(503, f"検索用のモデル（{expected}）とインデックス（{target}）が一致しません")
    if filters.ids is not None and not filters.ids:
        hits = []  # 選んだ人の写真がない
    else:
        hits = vectors.search(qc, vector, limit, filters)
    place_out = None
    if place is not None and hits:
        local = vectors.search(qc, vector, limit, dataclasses.replace(filters, place=(place.field, place.value)))
        seen = {h[0] for h in local}
        hits = (local + [h for h in hits if h[0] not in seen])[:limit]
        place_out = {"name": place.value, "word": place.word, "count": len(local)}
    return {
        "results": _hits_out(hits),
        "place": place_out,
        "indexed": target is not None,
        "took_ms": round((time.perf_counter() - t) * 1000),
        "embed_ms": round(embed_ms),
    }


@app.get("/api/images/{image_id}/similar")
def similar(
    image_id: uuid.UUID,
    limit: Annotated[int, Query(ge=1, le=100)] = 60,
    year: Annotated[int | None, Query(ge=1900, le=2100)] = None,
    no_screenshots: bool = False,
    person: Annotated[int | None, Query(ge=1)] = None,
) -> dict:
    """この写真に見た目の近い写真。保存してあるベクトルで探すので、Embedding は作らない。"""
    t = time.perf_counter()
    with _conn() as conn:
        _get_row(conn, image_id)  # なければ 404
    hits = vectors.similar(state["qdrant"], image_id, limit, _filters(year, no_screenshots, person))
    if hits is None:
        raise HTTPException(409, "この写真はまだインデックスがないので、似た写真を探せません")
    return {"results": _hits_out(hits), "took_ms": round((time.perf_counter() - t) * 1000)}


@app.get("/api/years")
def photo_years() -> dict:
    """写真の日付の年ごとの枚数。検索の年の絞り込みに使う。"""
    with _conn() as conn:
        return {"years": listing.years(conn)}


# --- ピープル（ADR 0025） -----------------------------------------------------
# 顔のベクトルは返さない。顔は ID と切り抜きの URL だけを返す


def _face_url(face_id: int | None) -> str | None:
    return f"/api/faces/{face_id}/thumbnail" if face_id is not None else None


def _person_out(row: dict) -> dict:
    return {"id": row["id"], "name": row["name"], "photos": row.get("photos"), "cover_url": _face_url(row.get("cover_face_id")),
            "is_child": row["is_child"]}


class PersonName(BaseModel):
    name: str = Field(min_length=1, max_length=50, pattern=r"\S")


class Rename(PersonName):
    merge: bool = False  # 同じ名前の人がいれば、その人にまとめる


class FaceIds(BaseModel):
    face_ids: list[int] = Field(min_length=1, max_length=500)


class NewPerson(PersonName):
    cluster: int = Field(ge=1)
    is_child: bool = False


class Cover(BaseModel):
    face_id: int | None  # None なら自動に戻す


class Child(BaseModel):
    is_child: bool


@app.get("/api/people")
def list_people() -> dict:
    """名前を付けた人と、名前のない顔のまとまり。"""
    with _conn() as conn:
        named = people.list_people(conn)
        clusters = people.list_clusters(conn)
    return {
        "people": [_person_out(r) for r in named],
        "clusters": [
            {"cluster": r["cluster"], "faces": r["faces"], "photos": r["photos"], "cover_url": _face_url(r["cover_face_id"])}
            for r in clusters
        ],
    }


@app.get("/api/people/clusters/{cluster}")
def cluster_faces(cluster: int) -> dict:
    """名前を付ける前に見るための、まとまりの顔。"""
    with _conn() as conn:
        face_ids = people.cluster_faces(conn, cluster)
    if not face_ids:
        raise HTTPException(404, "このまとまりはありません（まとめ直されたか、名前が付いています）")
    return {"cluster": cluster, "faces": [{"id": i, "url": _face_url(i)} for i in face_ids]}


@app.post("/api/people")
def create_person(body: NewPerson) -> dict:
    """まとまりに名前を付ける。同じ名前の人がいれば、その人に足す。"""
    with _conn() as conn:
        person, n = people.name_cluster(conn, body.cluster, body.name, body.is_child)
    if n == 0:
        raise HTTPException(404, "このまとまりはありません（まとめ直されたか、名前が付いています）")
    return {"id": person["id"], "name": person["name"], "added_faces": n}


@app.patch("/api/people/{person_id}")
def rename_person(person_id: int, body: Rename) -> dict:
    """名前を変える。同じ名前の人がいれば 409。merge なら、その人にまとめる（この人は消える）。"""
    with _conn() as conn:
        try:
            row = people.rename(conn, person_id, body.name, merge=body.merge)
        except people.NameTaken:
            raise HTTPException(409, "同じ名前の人がいます") from None
    if not row:
        raise HTTPException(404, "この人は見つかりません")
    return {"id": row["id"], "name": row["name"]}


@app.delete("/api/people/{person_id}")
def delete_person(person_id: int) -> dict:
    """名前を消す。顔は名前のない状態に戻る。"""
    with _conn() as conn:
        if not people.delete_person(conn, person_id):
            raise HTTPException(404, "この人は見つかりません")
    return {"id": person_id, "deleted": True}


@app.get("/api/people/{person_id}/faces")
def person_faces(
    person_id: int,
    limit: Annotated[int, Query(ge=1, le=200)] = 60,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> dict:
    """その人に結び付いた顔（自動で結び付けた顔、小さい顔から）。間違いを外すときに使う。"""
    with _conn() as conn:
        if not people.get_person(conn, person_id):
            raise HTTPException(404, "この人は見つかりません")
        rows, total = people.person_faces(conn, person_id, limit, offset)
    nxt = offset + len(rows)
    return {
        "faces": [{"id": r["id"], "url": _face_url(r["id"]), "auto": r["assigned_by"] == "auto"} for r in rows],
        "total": total,
        "next": nxt if nxt < total else None,
    }


@app.post("/api/people/{person_id}/faces/remove")
def remove_person_faces(person_id: int, body: FaceIds) -> dict:
    """「この人ではない」顔を外す。自動で結び付けるときも、この人には戻さない。"""
    with _conn() as conn:
        n = people.remove_faces(conn, person_id, body.face_ids)
    return {"removed": n}


@app.get("/api/people/{person_id}/cover")
def cover_candidates(
    person_id: int,
    limit: Annotated[int, Query(ge=1, le=200)] = 12,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> dict:
    """代表写真の候補（写りの良い順。ADR 0028）。chosen は本人が選んだ顔（なければ null）、auto は自動の1位。点は返さない。"""
    with _conn() as conn:
        res = people.cover_candidates(conn, person_id)
    if not res:
        raise HTTPException(404, "この人は見つかりません")
    nxt = offset + limit
    return {
        **{k: res[k] for k in ("chosen", "auto", "scored", "is_child")},
        "faces": [{"id": i, "url": _face_url(i)} for i in res["faces"][offset:nxt]],
        "next": nxt if nxt < len(res["faces"]) else None,
    }


@app.put("/api/people/{person_id}/cover")
def set_cover(person_id: int, body: Cover) -> dict:
    """代表写真を選ぶ。face_id が null なら自動に戻す。"""
    with _conn() as conn:
        if not people.set_cover(conn, person_id, body.face_id):
            raise HTTPException(404, "この人か、この人の顔が見つかりません")
    return {"chosen": body.face_id}


@app.put("/api/people/{person_id}/child")
def set_child(person_id: int, body: Child) -> dict:
    """「子ども」の印を変える。付けた人は見栄えを採点しない（ADR 0028）。"""
    with _conn() as conn:
        if not people.get_person(conn, person_id):
            raise HTTPException(404, "この人は見つかりません")
        people.set_child(conn, person_id, body.is_child)
    return {"is_child": body.is_child}


@app.get("/api/people/{person_id}/images")
def person_images(
    person_id: int,
    limit: Annotated[int, Query(ge=1, le=200)] = 120,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> dict:
    """その人が写っている写真（写真の日付の新しい順）。"""
    with _conn() as conn:
        person = people.get_person(conn, person_id)
        if not person:
            raise HTTPException(404, "この人は見つかりません")
        rows, total = people.person_images(conn, person_id, limit, offset)
    nxt = offset + len(rows)
    return {"person": person, "images": [_image_out(r) for r in rows], "total": total, "next": nxt if nxt < total else None}


@app.get("/api/faces/{face_id}/thumbnail")
def face_thumbnail(face_id: int) -> Response:
    """顔の切り抜き。保存せず、プレビューから作る（ADR 0026）。顔の ID は作り直すと変わるので、中身は変わらない。"""
    with _conn() as conn:
        row = people.face_for_crop(conn, face_id)
    if not row:
        raise HTTPException(404, "顔が見つかりません")
    try:
        preview_bytes = state["storage"].get_bytes(storage.preview_key(row["sha256"]))
    except storage.ObjectNotFound:
        raise HTTPException(404, "顔が見つかりません") from None
    return Response(people.crop(preview_bytes, row["box"]), media_type="image/webp", headers={"Cache-Control": IMMUTABLE})


def _hits_out(hits: list[tuple[uuid.UUID, float]]) -> list[dict]:
    """Qdrant の結果に、PostgreSQL の画像の情報を付ける。PostgreSQL にない（消した）画像は外す。"""
    with _conn() as conn:
        rows = {r["id"]: r for r in conn.execute("SELECT * FROM images WHERE id = ANY(%s)", ([h[0] for h in hits],))}
    return [{**_image_out(rows[i]), "score": round(s, 4)} for i, s in hits if i in rows]


def main() -> None:
    import argparse

    import uvicorn

    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8000)
    args = ap.parse_args()
    setup_logging()
    uvicorn.run(app, host=args.host, port=args.port, access_log=False)


if __name__ == "__main__":
    main()
