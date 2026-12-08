"""検索クエリの文や画像を Embedding にする API（api から呼ばれる）。

クエリの文はログに出さない（security.md）。クエリの画像は保存せず、ログにも出さない。

例:
    python -m vsl.query_embedder --port 8001
"""

from __future__ import annotations

import argparse
import logging
import threading
import time
from contextlib import asynccontextmanager
from dataclasses import asdict

import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from PIL import Image, UnidentifiedImageError
from pydantic import BaseModel, Field

from vsl import embedding
from vsl.config import get_settings
from vsl.worker import setup_logging

log = logging.getLogger("vsl.query_embedder")
state: dict = {}
_lock = threading.Lock()  # モデルの推論は1件ずつ行う
MAX_IMAGE_BYTES = 50 * 1024 * 1024  # api のアップロードの上限より小さくはしない


@asynccontextmanager
async def lifespan(app: FastAPI):
    embedder = embedding.make_embedder(get_settings())
    # 起動してすぐに1回推論しておく。モデルの重みは使われたときにディスクから読まれ、
    # 最初の推論には準備の時間もかかるため、しないと起動後の最初の検索が20秒ほどかかる。
    # 終わるまで /healthz は ok にしない（deploy/aws/README.md の 2026-12-07 の計測）
    t = time.perf_counter()
    embedder.embed_texts(["ウォームアップ"])
    log.info("ウォームアップが終わりました %.1fs", time.perf_counter() - t)
    state["embedder"] = embedder
    yield


app = FastAPI(title="vsl query-embedder", lifespan=lifespan, docs_url=None, redoc_url=None)


class EmbedRequest(BaseModel):
    texts: list[str] = Field(min_length=1, max_length=16)


@app.get("/healthz")
def healthz() -> dict:
    return {"ok": "embedder" in state}


@app.get("/info")
def info() -> dict:
    return asdict(state["embedder"].info)


@app.post("/embed")
async def embed(req: EmbedRequest) -> dict:
    texts = [t[:500] for t in req.texts]

    def run():
        with _lock:
            return state["embedder"].embed_texts(texts)

    vecs = await run_in_threadpool(run)
    return {"vectors": vecs.tolist(), "info": asdict(state["embedder"].info)}


@app.post("/embed-image")
async def embed_image(request: Request) -> dict:
    """本文の画像のバイト列を Embedding にする。前処理はインデックスと同じ（embedding.load_image、MAX_SIDE）。

    同じ前処理でないと、同じ写真でもベクトルがずれて見つからなくなる。CPU では1枚に10秒ほどかかる。
    """
    data = await request.body()
    if not data:
        raise HTTPException(400, "画像がありません")
    if len(data) > MAX_IMAGE_BYTES:
        raise HTTPException(413, "画像が大きすぎます")
    max_side = get_settings().max_side

    def run():
        try:
            image = embedding.load_image(data, max_side)
        except (UnidentifiedImageError, Image.DecompressionBombError, OSError, ValueError):
            raise HTTPException(400, "画像として読めませんでした") from None
        with _lock:
            t = time.perf_counter()
            vec = state["embedder"].embed_images([image], batch_size=1)[0]
            return vec, (time.perf_counter() - t) * 1000

    vec, ms = await run_in_threadpool(run)
    log.info("画像の Embedding: %.0fms", ms)  # 画像の中身や名前は出さない
    return {"vector": vec.tolist(), "info": asdict(state["embedder"].info), "embed_ms": round(ms)}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8001)
    args = ap.parse_args()
    setup_logging()
    uvicorn.run(app, host=args.host, port=args.port, access_log=False)


if __name__ == "__main__":
    main()
