"""座標を都道府県・州と国に変え、検索の言葉から地名を読み取る（ADR 0024）。

座標は外部に送らず、手元のデータ（geodata/places.json.gz、Natural Earth の州・県）だけで決める。
データは app/tools/build_places.py で作る。
"""

from __future__ import annotations

import functools
import gzip
import json
from dataclasses import dataclass
from importlib import resources

from shapely import Point, STRtree
from shapely.geometry import shape

NEAREST_MAX_DEG = 0.1  # どの州県にも入らない点（海岸など）は、約10km 以内のいちばん近い州県にする
# 州県の名前から取り除いて、短い呼び方でも読めるようにする語尾（長いものから）。北海道の「道」は取らない
_SUFFIXES = ("特別自治市", "特別市", "自治区", "自治州", "州", "省", "県", "府", "都", "市")
# 検索の言葉にあっても、場所として読まない名前。国内の写真が多いと絞り込みにならず、「日本酒」なども誤って読むため
_IGNORE = {"日本"}
# 方角などのありふれた語の州県（「中央県」「東部州」など）は読まない。「中央線」などを誤って読むため
_GENERIC = {
    "中央", "中部", "中南部", "中西", "北東", "北西", "北部", "南東", "南西", "南部", "東北部", "東南部", "東部", "西部",
    "首都", "北", "南", "極北", "沿岸", "海岸", "湾岸", "赤道", "高原", "紅海",
}
# 都道府県・州の名前ではないが、よく使う地名（市・観光地）。読んだら、その都道府県・州として扱う
_AREA_ALIASES = {
    "北海道": ["札幌", "函館", "小樽", "富良野"], "宮城県": ["仙台"], "栃木県": ["日光"],
    "東京都": ["渋谷", "新宿", "銀座", "浅草", "お台場"], "神奈川県": ["横浜", "鎌倉", "箱根"],
    "長野県": ["軽井沢"], "静岡県": ["熱海", "伊豆"], "石川県": ["金沢"], "岐阜県": ["白川郷"], "愛知県": ["名古屋"],
    "京都府": ["嵐山", "祇園"], "大阪府": ["道頓堀", "梅田", "難波"], "兵庫県": ["神戸"], "広島県": ["宮島"],
    "福岡県": ["博多"], "大分県": ["別府", "湯布院"], "沖縄県": ["那覇", "石垣", "宮古島"],
    "ハワイ州": ["ワイキキ", "ホノルル"], "カリフォルニア州": ["ロサンゼルス", "サンフランシスコ"], "ネバダ州": ["ラスベガス"],
}


@dataclass(frozen=True)
class Place:
    country: str  # 国の日本語名（例: 日本）
    admin1: str  # 都道府県・州の日本語名（例: 沖縄県）
    cc: str  # 国コード（ISO 3166-1 alpha-2）


@dataclass(frozen=True)
class PlaceQuery:
    """検索の言葉から読み取った場所。field は Qdrant の payload のキー。"""

    field: str  # place_admin1 / place_country
    value: str
    word: str  # 言葉の中で見つけた部分（例: 沖縄）


@dataclass
class _Data:
    places: list[Place]
    tree: STRtree
    names: dict[str, tuple[str, str]]  # 呼び方 → (field, value)


@functools.cache
def _data() -> _Data:
    raw = json.loads(gzip.decompress(resources.files("vsl.geodata").joinpath("places.json.gz").read_bytes()))
    places, geoms = [], []
    names: dict[str, tuple[str, str]] = {}
    for p in raw["places"]:
        places.append(Place(p["c"], p["a"], p["cc"]))
        geoms.append(shape({"type": p["t"], "coordinates": p["g"]}))
        for name in _names(p["a"], p["cc"]):
            names.setdefault(name, ("place_admin1", p["a"]))
    admin1s = {p.admin1 for p in places}
    for admin1, aliases in _AREA_ALIASES.items():
        if admin1 in admin1s:  # データにない名前は使わない
            for name in aliases:
                names.setdefault(name, ("place_admin1", admin1))
    countries = {p.country: p.cc for p in places}
    for country, cc in countries.items():
        for name in [country, *raw["aliases"].get(cc, [])]:
            names.setdefault(name, ("place_country", country))  # 同じ呼び方の州県があれば、州県を優先する
    for name in _IGNORE:
        names.pop(name, None)
    return _Data(places, STRtree(geoms), names)


def _names(admin1: str, cc: str) -> list[str]:
    """州県の呼び方（正式な名前と、語尾を除いた形）。ありふれた語の州県は読まない。"""
    short = next((admin1[: -len(s)] for s in _SUFFIXES if admin1.endswith(s)), admin1)
    if admin1 in _GENERIC or short in _GENERIC:
        return []
    return [admin1, short] if short != admin1 and len(short) >= 2 else [admin1]


def lookup(lat: float | None, lon: float | None) -> Place | None:
    """座標の都道府県・州と国。どこにも当たらなければ None。"""
    if lat is None or lon is None:
        return None
    d = _data()
    pt = Point(lon, lat)
    hit = d.tree.query(pt, predicate="intersects")
    if len(hit) == 0:
        hit = d.tree.query_nearest(pt, max_distance=NEAREST_MAX_DEG)
    return d.places[int(min(hit))] if len(hit) else None


def find_in_query(q: str) -> PlaceQuery | None:
    """検索の言葉にある都道府県・州・国の名前のうち、いちばん長いもの。"""
    best: tuple[str, tuple[str, str]] | None = None
    for name, target in _data().names.items():
        if name in q and (best is None or len(name) > len(best[0])):
            best = (name, target)
    if best is None:
        return None
    word, (field, value) = best
    return PlaceQuery(field, value, word)


def label(country: str | None, admin1: str | None) -> str | None:
    """画面に出す名前。日本は都道府県だけ、海外は国と州。"""
    if not admin1:
        return None
    return admin1 if country == "日本" else f"{country} {admin1}"


def fill_missing(conn, batch: int = 1000) -> int:
    """位置情報があって、まだ場所を付けていない写真に付ける。付けた件数を返す（海の上などは付けない）。"""
    done, last = 0, None
    while True:
        rows = conn.execute(
            "SELECT id, gps_lat, gps_lon FROM images WHERE gps_lat IS NOT NULL AND place_admin1 IS NULL"
            " AND (%(last)s::uuid IS NULL OR id > %(last)s::uuid) ORDER BY id LIMIT %(n)s",
            {"last": last, "n": batch},
        ).fetchall()
        if not rows:
            return done
        for r in rows:
            p = lookup(r["gps_lat"], r["gps_lon"])
            if p is not None:
                conn.execute(
                    "UPDATE images SET place_country = %s, place_admin1 = %s WHERE id = %s",
                    (p.country, p.admin1, r["id"]),
                )
                done += 1
        last = rows[-1]["id"]
