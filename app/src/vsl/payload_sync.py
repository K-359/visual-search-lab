"""Qdrant の絞り込み用の payload（date・is_screenshot・場所）を、PostgreSQL の内容で書き直す。ベクトルは変えない。

先に、位置情報があってまだ場所（都道府県・国）を付けていない写真に、場所を付ける（ADR 0024）。
絞り込みを足す前にインデックスを作った画像に、書き足すために使う。何度実行しても同じ結果になる。
CPU機では api のコンテナの中で実行する（PostgreSQL と Qdrant に届くため）。

    docker exec vsl-api-1 python -m vsl.payload_sync
"""

from __future__ import annotations

import argparse
import logging
import time

from qdrant_client import QdrantClient, models

from vsl import db, places, vectors
from vsl.worker import setup_logging

log = logging.getLogger(__name__)


def run(conn, qc: QdrantClient, batch: int = 500) -> int:
    """インデックス済みの画像の payload を書き直し、件数を返す。インデックスがなければ 0。"""
    filled = places.fill_missing(conn)
    log.info("場所を付けました: %d 件", filled)
    collection = vectors.alias_target(qc)
    if collection is None:
        return 0
    # 既存のコレクションには date・場所の索引がない。すでにあっても失敗しない
    qc.create_payload_index(collection, "date", models.PayloadSchemaType.DATETIME)
    vectors.ensure_place_indexes(qc, collection)
    done = 0
    last = None
    while True:
        rows = conn.execute(
            "SELECT id, taken_at, file_time, created_at, is_screenshot, place_country, place_admin1 FROM images"
            " WHERE status = 'indexed' AND (%(last)s::uuid IS NULL OR id > %(last)s::uuid) ORDER BY id LIMIT %(n)s",
            {"last": last, "n": batch},
        ).fetchall()
        if not rows:
            return done
        vectors.sync_payload(qc, collection, rows)
        done += len(rows)
        last = rows[-1]["id"]
        log.info("%d 件を書き直しました", done)


def main() -> None:
    argparse.ArgumentParser(description=__doc__.splitlines()[0]).parse_args()
    setup_logging()
    t = time.perf_counter()
    with db.connect() as conn:
        n = run(conn, vectors.client())
    log.info("終わりました: %d 件（%.1f 秒）", n, time.perf_counter() - t)


if __name__ == "__main__":
    main()
