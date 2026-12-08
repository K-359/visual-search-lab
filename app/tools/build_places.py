"""場所の検索に使う州・県の境界のファイル（app/src/vsl/geodata/places.json.gz）を作る（ADR 0024）。

元のデータは Natural Earth の Admin 1 – States, Provinces（1:10m、パブリックドメイン。日本語名は Wikidata 由来の CC0）。
国の日本語名は CLDR（babel）から付ける。境界は簡略化し、座標は小数3桁（約100m）に丸める。

    curl -LO https://naciscdn.org/naturalearth/10m/cultural/ne_10m_admin_1_states_provinces.zip   # 展開しておく
    uv run --no-project --with pyshp --with shapely --with babel python app/tools/build_places.py <展開した .shp>
"""

import gzip
import json
import sys
from pathlib import Path

import shapefile
from babel import Locale
from shapely.geometry import mapping, shape

OUT = Path(__file__).resolve().parents[1] / "src/vsl/geodata/places.json.gz"
TOLERANCE = 0.01  # 度（約1km）。海岸の写真は、外れても10km以内のいちばん近い州県にする（places.py）
# Natural Earth で iso_a2 が -99 になっている国
ISO2_BY_ADM0 = {"FRA": "FR", "NOR": "NO", "KOS": "XK", "SOL": "SO", "CYN": "CY"}
# CLDR の名前のほかに、検索の言葉として読む国の呼び方
COUNTRY_ALIASES = {"US": ["アメリカ", "米国"], "GB": ["英国"], "KR": ["韓国"], "CN": ["中国"], "TW": ["台湾"]}


def _round(obj):
    if isinstance(obj, float):
        return round(obj, 3)
    if isinstance(obj, (list, tuple)):
        return [_round(x) for x in obj]
    return obj


def main(shp: str) -> None:
    territories = Locale("ja").territories
    r = shapefile.Reader(shp, encoding="utf-8")
    fields = [f[0] for f in r.fields[1:]]
    out = []
    for sr in r.iterShapeRecords():
        d = dict(zip(fields, sr.record))
        cc = d["iso_a2"] if d["iso_a2"] != "-99" else ISO2_BY_ADM0.get(d["adm0_a3"])
        country = territories.get(cc) if cc else None
        if not country or not d["name_ja"]:
            continue  # 日本語の名前がないもの（ごく一部）は使わない
        geom = shape(sr.shape.__geo_interface__).simplify(TOLERANCE, preserve_topology=True)
        if geom.is_empty:
            continue
        out.append({"cc": cc, "c": country, "a": d["name_ja"], "g": _round(mapping(geom)["coordinates"]), "t": geom.geom_type})
    data = {"source": "Natural Earth admin 1 (10m), public domain; names: Wikidata (CC0), CLDR",
            "aliases": COUNTRY_ALIASES, "places": out}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(OUT, "wt", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
    print(f"{len(out)} 件 → {OUT}（{OUT.stat().st_size / 1e6:.1f}MB）")


if __name__ == "__main__":
    main(sys.argv[1])
