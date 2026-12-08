"""Qdrant の操作。アプリはエイリアス `images` を通して検索する（architecture.md 7章）。"""

from __future__ import annotations

import uuid
import warnings
from datetime import datetime

from qdrant_client import QdrantClient, models

from vsl.config import get_settings
from vsl.embedding import DIM, ModelInfo, collection_name

ALIAS = "images"


def client() -> QdrantClient:
    settings = get_settings()
    # 通信は Tailscale（WireGuard）か同じホストの中なので、http のまま API キーを送る
    if settings.qdrant_api_key:
        warnings.filterwarnings("ignore", message="Api key is used with an insecure connection")
    return QdrantClient(url=settings.qdrant_url, api_key=settings.qdrant_api_key, timeout=30)


def ensure_collection(qc: QdrantClient, info: ModelInfo) -> str:
    """モデルに対応するコレクションを用意する。エイリアスがまだなければ、このコレクションに向ける。

    エイリアスが別のコレクションを向いているときは変えない。切り替えは全件を作り直してから手で行う。
    """
    name = collection_name(info)
    if not qc.collection_exists(name):
        qc.create_collection(name, vectors_config=models.VectorParams(size=DIM, distance=models.Distance.COSINE))
        qc.create_payload_index(name, "taken_at", models.PayloadSchemaType.DATETIME)
        qc.create_payload_index(name, "is_screenshot", models.PayloadSchemaType.BOOL)
    aliases = {a.alias_name for a in qc.get_aliases().aliases}
    if ALIAS not in aliases:
        qc.update_collection_aliases(
            change_aliases_operations=[
                models.CreateAliasOperation(create_alias=models.CreateAlias(collection_name=name, alias_name=ALIAS))
            ]
        )
    return name


def alias_target(qc: QdrantClient) -> str | None:
    for a in qc.get_aliases().aliases:
        if a.alias_name == ALIAS:
            return a.collection_name
    return None


def upsert(qc: QdrantClient, collection: str, points: list[tuple[uuid.UUID, list[float], dict]]) -> None:
    qc.upsert(
        collection,
        points=[models.PointStruct(id=str(pid), vector=vec, payload=payload) for pid, vec, payload in points],
        wait=True,
    )


def payload(sha256: str, info: ModelInfo, taken_at: datetime | None, is_screenshot: bool | None) -> dict:
    return {
        "sha256": sha256,
        "model_id": info.model_id,
        "model_revision": info.model_revision,
        "instruction_ver": info.instruction_ver,
        "preprocess_ver": info.preprocess_ver,
        "taken_at": taken_at.isoformat() if taken_at else None,
        "is_screenshot": bool(is_screenshot),
    }


def search(qc: QdrantClient, vector: list[float], limit: int) -> list[tuple[uuid.UUID, float]]:
    if alias_target(qc) is None:
        return []
    res = qc.query_points(ALIAS, query=vector, limit=limit, with_payload=False)
    return [(uuid.UUID(str(p.id)), p.score) for p in res.points]


def similar(qc: QdrantClient, image_id: uuid.UUID, limit: int) -> list[tuple[uuid.UUID, float]] | None:
    """保存してあるこの画像のベクトルに近い画像を返す（この画像自身は除く）。インデックスがなければ None。"""
    if alias_target(qc) is None or not qc.retrieve(ALIAS, ids=[str(image_id)], with_payload=False):
        return None
    res = qc.query_points(
        ALIAS,
        query=str(image_id),  # 点の ID を渡すと、保存してあるベクトルで探す
        query_filter=models.Filter(must_not=[models.HasIdCondition(has_id=[str(image_id)])]),
        limit=limit,
        with_payload=False,
    )
    return [(uuid.UUID(str(p.id)), p.score) for p in res.points]


def delete_everywhere(qc: QdrantClient, image_id: uuid.UUID) -> None:
    """すべてのコレクションから消す（作り直し中の新しいコレクションにも残さない）。"""
    for c in qc.get_collections().collections:
        qc.delete(c.name, points_selector=models.PointIdsList(points=[str(image_id)]), wait=True)
