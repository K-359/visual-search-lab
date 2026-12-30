"""未処理の画像を Embedding にして Qdrant に登録する（thumbnailed → indexed）。

手が空いているときは、ピープルの代表写真のための採点もする（looks.py、ADR 0028）。

大量の取り込みは GPU 機で行う（ADR 0014）。週に100枚ほどの追加は CPU機で動かし続ける（ADR 0021）。
Mac では MPS で動く。

CPU機では原本を S3 からではなく api から受け取る（ORIGINALS_URL）。モデルのリポジトリのコードを実行する
コンテナに、AWS の権限を渡さないため（ADR 0015、ADR 0021）。

原本の取得とデコードは CPU で行い、GPU での Embedding より遅い（experiments/phase0b/README.md）。
そこで複数のスレッドで並列に読み込み、さらに次のバッチの読み込みを今のバッチの Embedding と重ねる（先読み）。

例:
    python -m vsl.indexer --exit-when-empty
"""

from __future__ import annotations

import argparse
import logging
import os
import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor

import httpx
from PIL import Image

from vsl import db, embedding, looks, queue, storage, vectors
from vsl.config import Settings, get_settings
from vsl.embedding import Embedder
from vsl.storage import ObjectNotFound, Storage
from vsl.worker import Stopper, run_loop, setup_logging

log = logging.getLogger("vsl.indexer")


Fetch = Callable[[dict], bytes]  # images の行から原本のバイト列を返す（スレッドから呼ぶ）


def from_storage(store: Storage) -> Fetch:
    return lambda row: store.get_bytes(storage.original_key(row["sha256"]))


def from_api(base_url: str) -> Fetch:
    """api の /api/images/{id}/original から受け取る（CPU機。ADR 0021）。"""
    base = base_url.rstrip("/")

    def fetch(row: dict) -> bytes:
        res = httpx.get(f"{base}/api/images/{row['id']}/original", timeout=120)
        if res.status_code == 404:
            raise ObjectNotFound(str(row["id"]))
        res.raise_for_status()
        return res.content

    return fetch


def load_original(fetch: Fetch, row: dict, max_side: int) -> Image.Image:
    """原本を取得してデコードする（スレッドで動かす。DB には触れない）。"""
    return embedding.load_image(fetch(row), max_side)


class Indexer:
    """1バッチずつ借りて登録する。読み込みは pool のスレッドで行い、DB・Qdrant にはメインスレッドだけが触れる。"""

    def __init__(self, conn, fetch: Fetch, embedder: Embedder, qc, collection: str,
                 settings: Settings, batch: int, pool: ThreadPoolExecutor, stopper) -> None:
        self.conn, self.fetch, self.embedder = conn, fetch, embedder
        self.qc, self.collection, self.settings = qc, collection, settings
        self.batch, self.pool, self.stopper = batch, pool, stopper
        self.pending: list[tuple[dict, Future[Image.Image]]] = []  # 先読みしているバッチ
        self.stats = {"images": 0, "sec": 0.0}

    def _claim_and_load(self) -> list[tuple[dict, Future[Image.Image]]]:
        rows = queue.claim(self.conn, "index", self.batch, self.settings.lease_seconds)
        return [(r, self.pool.submit(load_original, self.fetch, r, self.settings.max_side)) for r in rows]

    def step(self) -> int:
        current, self.pending = self.pending or self._claim_and_load(), []
        if not current:
            return 0
        t = time.perf_counter()
        ok_rows, images = [], []
        for row, fut in current:  # 借りた順のまま、行と画像を対応させる
            try:
                images.append(fut.result())
                ok_rows.append(row)
            except Exception as e:
                log.warning("画像を読み込めませんでした id=%s error=%s", row["id"], type(e).__name__)
                queue.fail(self.conn, "index", row["id"], repr(e), self.settings.max_attempts)
        # 次のバッチを借りて、Embedding のあいだに読み込んでおく。止めるときは借りない
        if not self.stopper.stopped:
            self.pending = self._claim_and_load()
        if not ok_rows:
            return len(current)
        info = self.embedder.info
        try:
            vecs = self.embedder.embed_images(images)
            vectors.upsert(self.qc, self.collection, [
                (r["id"], v.tolist(), vectors.payload(
                    r["sha256"], info, r["taken_at"], r["is_screenshot"], vectors.photo_date(r),
                    (r.get("place_country"), r.get("place_admin1")),
                ))
                for r, v in zip(ok_rows, vecs, strict=True)
            ])
        except Exception as e:
            log.exception("Embedding・登録に失敗しました（%d 枚）", len(ok_rows))
            for r in ok_rows:
                queue.fail(self.conn, "index", r["id"], repr(e), self.settings.max_attempts)
            return len(current)
        for r in ok_rows:
            queue.complete(self.conn, "index", r["id"])
        self.stats["images"] += len(ok_rows)
        self.stats["sec"] += time.perf_counter() - t
        log.info("%d 枚を登録しました（累計 %d 枚、%.2f 枚/s）",
                 len(ok_rows), self.stats["images"], self.stats["images"] / self.stats["sec"])
        return len(current)

    def drain(self) -> None:
        """先読みしたバッチが残っていれば処理する（借りたまま終わらない）。"""
        while self.pending:
            self.step()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    # GPU に一度に渡す枚数は embed_images の batch_size（4）で、--batch は VRAM に影響しない。
    # Phase 0b ではバッチの大きさで速さはほとんど変わらなかった。先読みで2バッチ分を借りても、
    # 16枚なら数十秒で終わり、LEASE_SECONDS（既定600秒）に十分おさまる
    ap.add_argument("--batch", type=int, default=16, help="1回に借りる枚数")
    ap.add_argument("--load-threads", type=int, default=os.cpu_count() or 4,
                    help="原本の取得・デコードに使うスレッド数（既定は vCPU 数）")
    ap.add_argument("--exit-when-empty", action="store_true", help="処理するものがなくなったら終了する")
    args = ap.parse_args()
    setup_logging()
    settings = get_settings()
    fetch = from_api(settings.originals_url) if settings.originals_url else from_storage(storage.get_storage())
    stopper = Stopper()

    t0 = time.perf_counter()
    embedder = embedding.make_embedder(settings)
    log.info("モデルを読み込みました %.1fs model=%s", time.perf_counter() - t0, embedder.info.model_id)
    qc = vectors.client()
    collection = vectors.ensure_collection(qc, embedder.info)
    log.info("コレクション: %s（エイリアス images → %s）", collection, vectors.alias_target(qc))
    log.info("バッチ %d 枚、読み込みのスレッド %d、原本: %s", args.batch, args.load_threads,
             "api" if settings.originals_url else settings.storage_backend)

    with db.connect() as conn, ThreadPoolExecutor(args.load_threads, thread_name_prefix="load") as pool:
        db.migrate(conn)
        indexer = Indexer(conn, fetch, embedder, qc, collection, settings, args.batch, pool, stopper)
        step = indexer.step
        if settings.originals_url and not args.exit_when_empty:  # 動かし続ける CPU機だけ。写真のインデックスを先にする
            scorer = looks.Scorer(conn, looks.from_api(settings.originals_url), embedder, pool, stopper)
            step = lambda: indexer.step() or scorer.step()  # noqa: E731
        run_loop(step, stopper, idle_sleep=10.0, exit_when_empty=args.exit_when_empty)
        indexer.drain()
    log.info("indexer を終了しました（%d 枚）", indexer.stats["images"])


if __name__ == "__main__":
    main()
