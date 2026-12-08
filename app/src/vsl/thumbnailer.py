"""サムネイル・プレビューを作り、EXIF からメタデータを取り出す（received → thumbnailed）。

例:
    python -m vsl.thumbnailer
"""

from __future__ import annotations

import argparse
import logging

from vsl import db, imaging, places, queue, storage
from vsl.config import get_settings
from vsl.worker import Stopper, run_loop, setup_logging

log = logging.getLogger("vsl.thumbnailer")


def process_one(conn, store: storage.Storage, row: dict, max_attempts: int) -> None:
    try:
        data = store.get_bytes(storage.original_key(row["sha256"]))
        meta, thumb, preview = imaging.process(data)
        store.put_bytes(storage.thumbnail_key(row["sha256"]), thumb, "image/webp")
        store.put_bytes(storage.preview_key(row["sha256"]), preview, "image/webp")
    except Exception as e:  # 壊れた画像・未対応の形式など。ファイル名はログに出さない
        log.warning("サムネイルの作成に失敗しました id=%s error=%s", row["id"], type(e).__name__)
        queue.fail(conn, "thumbnail", row["id"], repr(e), max_attempts)
        return
    place = places.lookup(meta.gps_lat, meta.gps_lon)  # 手元のデータで決める（座標は外部に送らない。ADR 0024）
    queue.complete(conn, "thumbnail", row["id"], {
        "width": meta.width,
        "height": meta.height,
        "taken_at": meta.taken_at,
        "taken_at_offset": meta.taken_at_offset,
        "gps_lat": meta.gps_lat,
        "gps_lon": meta.gps_lon,
        "is_screenshot": meta.is_screenshot,
        "place_country": place.country if place else None,
        "place_admin1": place.admin1 if place else None,
    })


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--exit-when-empty", action="store_true", help="処理するものがなくなったら終了する")
    args = ap.parse_args()
    setup_logging()
    settings = get_settings()
    store = storage.get_storage()
    stopper = Stopper()
    with db.connect() as conn:
        db.migrate(conn)

        def step() -> int:
            rows = queue.claim(conn, "thumbnail", 1, settings.lease_seconds)
            for row in rows:
                process_one(conn, store, row, settings.max_attempts)
            return len(rows)

        log.info("thumbnailer を開始しました")
        run_loop(step, stopper, idle_sleep=2.0, exit_when_empty=args.exit_when_empty)


if __name__ == "__main__":
    main()
