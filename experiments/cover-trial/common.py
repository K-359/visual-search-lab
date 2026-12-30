"""代表写真の試作で共通に使う場所と読み込み。写真・ベクトル・名前は .data/cover-trial/（Git の対象外）だけに置く。"""

import csv
import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA = Path(os.environ.get("COVER_DATA", ROOT / ".data" / "cover-trial"))
API = os.environ.get("VSL_API", "").rstrip("/")


@dataclass(frozen=True)
class Candidate:
    person: int
    face: int
    image: str
    box: tuple[float, float, float, float]
    size: int
    cover: bool


def candidates() -> list[Candidate]:
    with open(DATA / "candidates.csv") as f:
        return [Candidate(int(r[0]), int(r[1]), r[2], tuple(float(v) for v in r[3:7]), int(r[7]), r[8] == "1")
                for r in csv.reader(f)]
