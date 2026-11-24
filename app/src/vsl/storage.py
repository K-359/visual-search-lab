"""原本・サムネイル・プレビューの保存先。

本番は S3、Mac での開発はローカルのディレクトリを使う。キーは原本の SHA-256 から決める。
"""

from __future__ import annotations

import os
import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import BinaryIO, Protocol

from vsl.config import get_settings


def original_key(sha256: str) -> str:
    return f"originals/{sha256}"


def thumbnail_key(sha256: str) -> str:
    return f"thumbnails/{sha256}.webp"


def preview_key(sha256: str) -> str:
    return f"previews/{sha256}.webp"


def all_keys(sha256: str) -> list[str]:
    return [original_key(sha256), thumbnail_key(sha256), preview_key(sha256)]


class ObjectNotFound(Exception):
    pass


class Storage(Protocol):
    def put_file(self, key: str, path: Path, content_type: str) -> None: ...
    def put_bytes(self, key: str, data: bytes, content_type: str) -> None: ...
    def get_bytes(self, key: str) -> bytes: ...
    def open_stream(self, key: str) -> tuple[Iterator[bytes], int]: ...
    def delete(self, key: str) -> None: ...


class LocalStorage:
    def __init__(self, root: Path):
        self.root = root

    def _path(self, key: str) -> Path:
        p = (self.root / key).resolve()
        if not p.is_relative_to(self.root.resolve()):
            raise ValueError("invalid key")
        return p

    def _write(self, key: str, src: BinaryIO) -> None:
        dst = self._path(key)
        dst.parent.mkdir(parents=True, exist_ok=True)
        tmp = dst.with_name(dst.name + ".tmp")
        with tmp.open("wb") as f:
            shutil.copyfileobj(src, f)
        os.replace(tmp, dst)  # 書き込み途中のファイルを読ませない

    def put_file(self, key: str, path: Path, content_type: str) -> None:
        with path.open("rb") as f:
            self._write(key, f)

    def put_bytes(self, key: str, data: bytes, content_type: str) -> None:
        import io

        self._write(key, io.BytesIO(data))

    def get_bytes(self, key: str) -> bytes:
        try:
            return self._path(key).read_bytes()
        except FileNotFoundError as e:
            raise ObjectNotFound(key) from e

    def open_stream(self, key: str) -> tuple[Iterator[bytes], int]:
        p = self._path(key)
        try:
            size = p.stat().st_size
        except FileNotFoundError as e:
            raise ObjectNotFound(key) from e

        def chunks() -> Iterator[bytes]:
            with p.open("rb") as f:
                yield from iter(lambda: f.read(1 << 16), b"")

        return chunks(), size

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)


class S3Storage:
    """S3 に保存する。認証情報は IAM ロール（IMDS）から得る。アクセスキーは使わない。

    削除は削除マーカーを置くだけ。古いバージョンはライフサイクルで消える（ADR 0013）。
    """

    def __init__(self, bucket: str):
        import boto3

        self.bucket = bucket
        self.s3 = boto3.client("s3")

    def put_file(self, key: str, path: Path, content_type: str) -> None:
        self.s3.upload_file(str(path), self.bucket, key, ExtraArgs={"ContentType": content_type})

    def put_bytes(self, key: str, data: bytes, content_type: str) -> None:
        self.s3.put_object(Bucket=self.bucket, Key=key, Body=data, ContentType=content_type)

    def _get(self, key: str) -> dict:
        try:
            return self.s3.get_object(Bucket=self.bucket, Key=key)
        except self.s3.exceptions.NoSuchKey as e:
            raise ObjectNotFound(key) from e

    def get_bytes(self, key: str) -> bytes:
        return self._get(key)["Body"].read()

    def open_stream(self, key: str) -> tuple[Iterator[bytes], int]:
        obj = self._get(key)
        return obj["Body"].iter_chunks(1 << 16), obj["ContentLength"]

    def delete(self, key: str) -> None:
        self.s3.delete_object(Bucket=self.bucket, Key=key)


def get_storage() -> Storage:
    s = get_settings()
    if s.storage_backend == "s3":
        if not s.s3_bucket:
            raise RuntimeError("STORAGE_BACKEND=s3 には S3_BUCKET が必要です")
        return S3Storage(s.s3_bucket)
    return LocalStorage(s.storage_local_root)
