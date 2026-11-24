"""原本の SHA-256 から ID を導出する。"""

from __future__ import annotations

import hashlib
import uuid
from typing import BinaryIO

# 名前空間付きの UUIDv5。同じ写真は、何度取り込み直しても同じ ID になる（Qdrant の upsert が冪等になる）
_NAMESPACE = uuid.UUID("5b8f3f0e-2d64-4c8e-9a7e-6f1f0a3c9d21")


def image_id(sha256: str) -> uuid.UUID:
    return uuid.uuid5(_NAMESPACE, sha256)


def sha256_stream(f: BinaryIO, chunk: int = 1 << 20) -> tuple[str, int]:
    h = hashlib.sha256()
    size = 0
    for block in iter(lambda: f.read(chunk), b""):
        h.update(block)
        size += len(block)
    return h.hexdigest(), size
