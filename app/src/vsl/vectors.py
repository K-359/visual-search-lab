"""Qdrant の操作。アプリはエイリアス `images` を通して検索する（architecture.md 7章）。"""

from __future__ import annotations

import uuid
import warnings
from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

from qdrant_client import QdrantClient, models

from vsl.config import get_settings
from vsl.embedding import DIM, ModelInfo, collection_name

ALIAS = "images"
JST = ZoneInfo("Asia/Tokyo")


@dataclass(frozen=True)
class Filters:
    """検索の絞り込み。year は写真の日付（photo_date）の年。"""

    year: int | None = None
    no_screenshots: bool = False
    place: tuple[str, str] | None = None  # (payload のキー, 値)。例: ("place_admin1", "沖縄県")
    ids: tuple[str, ...] | None = None  # この写真の中だけで探す（名前の付いた人が写っている写真。ADR 0025）

    def to_qdrant(self, exclude_id: uuid.UUID | None = None) -> models.Filter | None:
        must: list = []
        must_not: list = []
        if self.year is not None:
            must.append(
                models.FieldCondition(
                    key="date",
                    range=models.DatetimeRange(gte=datetime(self.year, 1, 1), lt=datetime(self.year + 1, 1, 1)),
                )
            )
        if self.place is not None:
            must.append(models.FieldCondition(key=self.place[0], match=models.MatchValue(value=self.place[1])))
        if self.ids is not None:
            must.append(models.HasIdCondition(has_id=list(self.ids)))
        if self.no_screenshots:
            must_not.append(models.FieldCondition(key="is_screenshot", match=models.MatchValue(value=True)))
        if exclude_id is not None:
            must_not.append(models.HasIdCondition(has_id=[str(exclude_id)]))
        if not must and not must_not:
            return None
        return models.Filter(must=must or None, must_not=must_not or None)


def photo_date(row: dict) -> datetime:
    """写真の日付（現地時刻）。撮影日時、なければ写真アプリの日付、それもなければアップロードした日時（日本時間）。

    一覧の「撮影日の新しい順」（listing の order=taken）と同じ決め方。
    """
    return row.get("taken_at") or row.get("file_time") or row["created_at"].astimezone(JST).replace(tzinfo=None)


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
        qc.create_payload_index(name, "date", models.PayloadSchemaType.DATETIME)
        ensure_place_indexes(qc, name)
    aliases = {a.alias_name for a in qc.get_aliases().aliases}
    if ALIAS not in aliases:
        qc.update_collection_aliases(
            change_aliases_operations=[
                models.CreateAliasOperation(create_alias=models.CreateAlias(collection_name=name, alias_name=ALIAS))
            ]
        )
    return name


def ensure_place_indexes(qc: QdrantClient, name: str) -> None:
    """場所の絞り込み用の索引。すでにあっても失敗しない。"""
    for key in ("place_country", "place_admin1"):
        qc.create_payload_index(name, key, models.PayloadSchemaType.KEYWORD)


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


def payload(
    sha256: str,
    info: ModelInfo,
    taken_at: datetime | None,
    is_screenshot: bool | None,
    date: datetime | None = None,
    place: tuple[str | None, str | None] = (None, None),
) -> dict:
    return {
        "sha256": sha256,
        "model_id": info.model_id,
        "model_revision": info.model_revision,
        "instruction_ver": info.instruction_ver,
        "preprocess_ver": info.preprocess_ver,
        "taken_at": taken_at.isoformat() if taken_at else None,
        "is_screenshot": bool(is_screenshot),
        "date": date.isoformat() if date else None,  # 絞り込み用の写真の日付（photo_date）
        "place_country": place[0],  # 場所で探すための国・都道府県（ADR 0024）
        "place_admin1": place[1],
    }


def search(
    qc: QdrantClient, vector: list[float], limit: int, filters: Filters = Filters()
) -> list[tuple[uuid.UUID, float]]:
    if alias_target(qc) is None:
        return []
    res = qc.query_points(ALIAS, query=vector, query_filter=filters.to_qdrant(), limit=limit, with_payload=False)
    return [(uuid.UUID(str(p.id)), p.score) for p in res.points]


def similar(
    qc: QdrantClient, image_id: uuid.UUID, limit: int, filters: Filters = Filters()
) -> list[tuple[uuid.UUID, float]] | None:
    """保存してあるこの画像のベクトルに近い画像を返す（この画像自身は除く）。インデックスがなければ None。"""
    if alias_target(qc) is None or not qc.retrieve(ALIAS, ids=[str(image_id)], with_payload=False):
        return None
    res = qc.query_points(
        ALIAS,
        query=str(image_id),  # 点の ID を渡すと、保存してあるベクトルで探す
        query_filter=filters.to_qdrant(exclude_id=image_id),
        limit=limit,
        with_payload=False,
    )
    return [(uuid.UUID(str(p.id)), p.score) for p in res.points]


def sync_payload(qc: QdrantClient, collection: str, rows: list[dict]) -> None:
    """PostgreSQL の行から、絞り込みに使う payload（date・is_screenshot・場所）を書き直す。ベクトルは変えない。"""
    qc.batch_update_points(
        collection,
        update_operations=[
            models.SetPayloadOperation(
                set_payload=models.SetPayload(
                    payload={
                        "date": photo_date(r).isoformat(),
                        "is_screenshot": bool(r["is_screenshot"]),
                        "place_country": r.get("place_country"),
                        "place_admin1": r.get("place_admin1"),
                    },
                    points=[str(r["id"])],
                )
            )
            for r in rows
        ],
        wait=True,
    )


def delete_everywhere(qc: QdrantClient, image_id: uuid.UUID) -> None:
    """すべてのコレクションから消す（作り直し中の新しいコレクションにも残さない）。"""
    for c in qc.get_collections().collections:
        qc.delete(c.name, points_selector=models.PointIdsList(points=[str(image_id)]), wait=True)
