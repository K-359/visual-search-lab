"""未処理の画像を Embedding にして Qdrant に登録する（thumbnailed → indexed）。

GPU 機で、取り込みのときだけ動かす（ADR 0014）。Mac では MPS で動く。

例:
    python -m vsl.indexer --exit-when-empty
"""

from __future__ import annotations

import argparse
import logging
import time

from vsl import db, embedding, queue, storage, vectors
from vsl.config import get_settings
from vsl.worker import Stopper, run_loop, setup_logging

log = logging.getLogger("vsl.indexer")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--batch", type=int, default=16, help="1回に借りる枚数")
    ap.add_argument("--exit-when-empty", action="store_true", help="処理するものがなくなったら終了する")
    args = ap.parse_args()
    setup_logging()
    settings = get_settings()
    store = storage.get_storage()
    stopper = Stopper()

    t0 = time.perf_counter()
    embedder = embedding.make_embedder(settings)
    log.info("モデルを読み込みました %.1fs model=%s", time.perf_counter() - t0, embedder.info.model_id)
    qc = vectors.client()
    collection = vectors.ensure_collection(qc, embedder.info)
    log.info("コレクション: %s（エイリアス images → %s）", collection, vectors.alias_target(qc))

    stats = {"images": 0, "sec": 0.0}
    with db.connect() as conn:
        db.migrate(conn)

        def step() -> int:
            rows = queue.claim(conn, "index", args.batch, settings.lease_seconds)
            if not rows:
                return 0
            t = time.perf_counter()
            ok_rows, images = [], []
            for row in rows:
                try:
                    data = store.get_bytes(storage.original_key(row["sha256"]))
                    images.append(embedding.load_image(data, settings.max_side))
                    ok_rows.append(row)
                except Exception as e:
                    log.warning("画像を読み込めませんでした id=%s error=%s", row["id"], type(e).__name__)
                    queue.fail(conn, "index", row["id"], repr(e), settings.max_attempts)
            if not ok_rows:
                return len(rows)
            try:
                vecs = embedder.embed_images(images)
                vectors.upsert(qc, collection, [
                    (r["id"], v.tolist(), vectors.payload(r["sha256"], embedder.info, r["taken_at"], r["is_screenshot"]))
                    for r, v in zip(ok_rows, vecs, strict=True)
                ])
            except Exception as e:
                log.exception("Embedding・登録に失敗しました（%d 枚）", len(ok_rows))
                for r in ok_rows:
                    queue.fail(conn, "index", r["id"], repr(e), settings.max_attempts)
                return len(rows)
            for r in ok_rows:
                queue.complete(conn, "index", r["id"])
            stats["images"] += len(ok_rows)
            stats["sec"] += time.perf_counter() - t
            log.info("%d 枚を登録しました（累計 %d 枚、%.2f 枚/s）",
                     len(ok_rows), stats["images"], stats["images"] / stats["sec"])
            return len(rows)

        run_loop(step, stopper, idle_sleep=10.0, exit_when_empty=args.exit_when_empty)
    log.info("indexer を終了しました（%d 枚）", stats["images"])


if __name__ == "__main__":
    main()
