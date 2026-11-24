"""環境変数から設定を読む。

Compose と k3s のどちらでも同じ書き方で渡せるよう、設定はすべて環境変数にする（ADR 0007）。
パスワードなどのシークレットは `*_FILE` でファイルのパスを渡す（Compose の secrets、k8s の Secret）。
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path


def _env(name: str, default: str | None = None) -> str | None:
    """`NAME` か、`NAME_FILE` が指すファイルの中身を返す。"""
    path = os.environ.get(f"{name}_FILE")
    if path:
        return Path(path).read_text().strip()
    return os.environ.get(name, default)


@dataclass(frozen=True)
class Settings:
    database_url: str
    qdrant_url: str
    storage_backend: str  # local / s3
    storage_local_root: Path
    s3_bucket: str | None
    query_embedder_url: str
    embedding_backend: str  # qwen / fake（fake はテスト用。検索結果に意味はない）
    model_id: str
    model_revision: str | None
    model_dtype: str
    device: str
    max_side: int  # 0 ならモデルの前処理の上限（max_pixels）に任せる
    max_upload_mb: int
    lease_seconds: int
    max_attempts: int


def _database_url() -> str:
    url = _env("DATABASE_URL")
    if url:
        return url
    password = _env("POSTGRES_PASSWORD", "")
    host = os.environ.get("POSTGRES_HOST", "localhost")
    port = os.environ.get("POSTGRES_PORT", "5432")
    user = os.environ.get("POSTGRES_USER", "vsl")
    db = os.environ.get("POSTGRES_DB", "vsl")
    return f"postgresql://{user}:{password}@{host}:{port}/{db}"


@lru_cache
def get_settings() -> Settings:
    return Settings(
        database_url=_database_url(),
        qdrant_url=os.environ.get("QDRANT_URL", "http://localhost:6333"),
        storage_backend=os.environ.get("STORAGE_BACKEND", "local"),
        storage_local_root=Path(os.environ.get("STORAGE_LOCAL_ROOT", "./.data/storage")),
        s3_bucket=os.environ.get("S3_BUCKET"),
        query_embedder_url=os.environ.get("QUERY_EMBEDDER_URL", "http://localhost:8001"),
        embedding_backend=os.environ.get("EMBEDDING_BACKEND", "qwen"),
        model_id=os.environ.get("MODEL_ID", "Qwen/Qwen3-VL-Embedding-2B"),
        # 取得したモデルの中身が変わらないよう、リビジョンを固定する（security.md）
        model_revision=os.environ.get("MODEL_REVISION", "9f2f7e710d6d81056aa5c0a4f04764fec6bb7bda") or None,
        model_dtype=os.environ.get("MODEL_DTYPE", "auto"),
        device=os.environ.get("DEVICE", "auto"),
        max_side=int(os.environ.get("MAX_SIDE", "0")),
        max_upload_mb=int(os.environ.get("MAX_UPLOAD_MB", "200")),
        lease_seconds=int(os.environ.get("LEASE_SECONDS", "600")),
        max_attempts=int(os.environ.get("MAX_ATTEMPTS", "3")),
    )
