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
    qdrant_api_key: str | None  # AWS では必須（GPU機から tailnet 経由でつなぐため）。Mac での開発では使わない
    storage_backend: str  # local / s3
    storage_local_root: Path
    s3_bucket: str | None
    query_embedder_url: str
    embedding_backend: str  # wemm / fake（fake はテスト用。検索結果に意味はない）
    model_id: str
    model_revision: str | None
    model_dtype: str
    device: str
    max_side: int  # 入力する画像の長辺の上限（px）。値を変えたら全件を作り直す
    max_upload_mb: int
    lease_seconds: int
    max_attempts: int
    control_dir: Path | None  # CPU機を止めるための目印を置く場所（ADR 0020）。AWS の CPU機でだけ設定する
    originals_url: str | None  # indexer が原本を受け取る api の URL（CPU機。ADR 0021）。なければ保存先から直接読む
    face_model_dir: Path  # 顔の検出・ベクトルのモデル（ADR 0025）。イメージに入れてある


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
        qdrant_api_key=_env("QDRANT_API_KEY") or None,
        storage_backend=os.environ.get("STORAGE_BACKEND", "local"),
        storage_local_root=Path(os.environ.get("STORAGE_LOCAL_ROOT", "./.data/storage")),
        s3_bucket=os.environ.get("S3_BUCKET"),
        query_embedder_url=os.environ.get("QUERY_EMBEDDER_URL", "http://localhost:8001"),
        embedding_backend=os.environ.get("EMBEDDING_BACKEND", "wemm"),
        model_id=os.environ.get("MODEL_ID", "tencent/WeMM-Embedding-2B"),
        # 取得したモデルの中身が変わらないよう、リビジョンを固定する（security.md）
        model_revision=os.environ.get("MODEL_REVISION", "bbd6cd4bf52cfc6716f752a2df80b2706720bd95") or None,
        model_dtype=os.environ.get("MODEL_DTYPE", "auto"),
        device=os.environ.get("DEVICE", "auto"),
        # 以前のモデルの既定の上限（約131万画素）に近い値。Phase 0b で速度と品質を見て決め直す
        max_side=int(os.environ.get("MAX_SIDE", "1280")),
        max_upload_mb=int(os.environ.get("MAX_UPLOAD_MB", "200")),
        lease_seconds=int(os.environ.get("LEASE_SECONDS", "600")),
        max_attempts=int(os.environ.get("MAX_ATTEMPTS", "3")),
        control_dir=Path(os.environ["CONTROL_DIR"]) if os.environ.get("CONTROL_DIR") else None,
        originals_url=os.environ.get("ORIGINALS_URL") or None,
        face_model_dir=Path(os.environ.get("FACE_MODEL_DIR", "./.data/models/faces")),
    )
