import io
import os

import psycopg
import pytest
from PIL import ExifTags, Image

from vsl import db


@pytest.fixture
def jpeg_with_gps() -> bytes:
    """90度回転・撮影日時・位置情報つきの JPEG（300x200、表示上は 200x300）。"""
    im = Image.new("RGB", (300, 200), (200, 50, 50))
    exif = Image.Exif()
    exif[ExifTags.Base.Make] = "Apple"
    exif[ExifTags.Base.Orientation] = 6
    ifd = exif.get_ifd(ExifTags.IFD.Exif)
    ifd[ExifTags.Base.DateTimeOriginal] = "2024:07:15 18:30:00"
    ifd[ExifTags.Base.OffsetTimeOriginal] = "+09:00"
    gps = exif.get_ifd(ExifTags.IFD.GPSInfo)
    gps[1], gps[2], gps[3], gps[4] = "N", (26.0, 12.0, 30.0), "W", (127.0, 40.0, 15.0)
    buf = io.BytesIO()
    im.save(buf, "JPEG", exif=exif)
    return buf.getvalue()


@pytest.fixture
def png_screenshot() -> bytes:
    buf = io.BytesIO()
    Image.new("RGBA", (1170, 2532), (0, 0, 0, 0)).save(buf, "PNG")
    return buf.getvalue()


@pytest.fixture
def conn():
    """PostgreSQL の接続。一時テーブルの images を使うので、本物のデータに触れない。

    つながらなければ飛ばす。CI では VSL_REQUIRE_DB=1 にして、飛ばさずに失敗させる（黙って飛ばされるのを防ぐ）。
    """
    try:
        c = db.connect()
    except psycopg.OperationalError:
        if os.environ.get("VSL_REQUIRE_DB") == "1":
            raise
        pytest.skip("PostgreSQL に接続できません")
    db.migrate(c)
    c.execute("CREATE TEMP TABLE images (LIKE public.images INCLUDING ALL)")
    yield c
    c.close()
