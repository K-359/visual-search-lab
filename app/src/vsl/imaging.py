"""画像を開き、メタデータを取り出し、配信用のサムネイル・プレビューを作る。

配信用の画像には EXIF を付けない（位置情報を残さない。要件 N-07）。
"""

from __future__ import annotations

import io
from dataclasses import dataclass
from datetime import datetime

from PIL import ExifTags, Image, ImageOps
from pillow_heif import register_heif_opener

register_heif_opener()

THUMBNAIL_SIDE = 400
PREVIEW_SIDE = 1600

_EXIF_IFD = ExifTags.IFD.Exif
_GPS_IFD = ExifTags.IFD.GPSInfo
_DATETIME_ORIGINAL = ExifTags.Base.DateTimeOriginal
_OFFSET_TIME_ORIGINAL = ExifTags.Base.OffsetTimeOriginal
_USER_COMMENT = ExifTags.Base.UserComment
_MAKE = ExifTags.Base.Make


@dataclass
class Metadata:
    width: int
    height: int
    taken_at: datetime | None
    taken_at_offset: str | None
    gps_lat: float | None
    gps_lon: float | None
    is_screenshot: bool


def to_rgb(im: Image.Image) -> Image.Image:
    """透過のある画像は白い背景に合成して RGB にする。"""
    if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
        im = im.convert("RGBA")
        bg = Image.new("RGB", im.size, (255, 255, 255))
        bg.paste(im, mask=im.getchannel("A"))
        return bg
    return im.convert("RGB")


def _gps_degrees(values, ref) -> float | None:
    try:
        d, m, s = (float(v) for v in values)
    except (TypeError, ValueError):
        return None
    deg = d + m / 60 + s / 3600
    return -deg if ref in ("S", "W") else deg


def _taken_at(exif_ifd: dict) -> datetime | None:
    raw = exif_ifd.get(_DATETIME_ORIGINAL)
    if not raw:
        return None
    try:
        return datetime.strptime(str(raw).strip("\x00 "), "%Y:%m:%d %H:%M:%S")
    except ValueError:
        return None


def extract_metadata(raw: Image.Image, oriented: Image.Image) -> Metadata:
    """raw は開いたままの画像（EXIF を読む）、oriented は回転を補正した画像（大きさを読む）。"""
    exif = raw.getexif()
    exif_ifd = exif.get_ifd(_EXIF_IFD)
    gps = exif.get_ifd(_GPS_IFD)
    lat = lon = None
    if gps:
        lat = _gps_degrees(gps.get(2), gps.get(1))
        lon = _gps_degrees(gps.get(4), gps.get(3))
    comment = exif_ifd.get(_USER_COMMENT)
    if isinstance(comment, bytes):
        comment = comment.decode("utf-8", "ignore")
    # iOSのスクリーンショットはPNGで、UserCommentに「Screenshot」が入る [推測]。
    # カメラの情報（Make）がないPNGもスクリーンショットとみなす
    is_screenshot = "screenshot" in str(comment or "").lower() or (raw.format == "PNG" and not exif.get(_MAKE))
    offset = exif_ifd.get(_OFFSET_TIME_ORIGINAL)
    return Metadata(
        width=oriented.width,
        height=oriented.height,
        taken_at=_taken_at(exif_ifd),
        taken_at_offset=str(offset).strip("\x00 ") if offset else None,
        gps_lat=lat,
        gps_lon=lon,
        is_screenshot=bool(is_screenshot),
    )


def render_webp(im: Image.Image, max_side: int, quality: int) -> bytes:
    """長辺を max_side 以下に縮小した WebP を返す。EXIF は付けない。"""
    out = to_rgb(im)
    out.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    # 色を正しく表示するためICCプロファイルだけは残す（位置情報は含まない）
    out.save(buf, "WEBP", quality=quality, method=4, icc_profile=im.info.get("icc_profile"))
    return buf.getvalue()


def process(data: bytes) -> tuple[Metadata, bytes, bytes]:
    """メタデータ、サムネイル、プレビューを返す。"""
    raw = Image.open(io.BytesIO(data))
    oriented = ImageOps.exif_transpose(raw)
    meta = extract_metadata(raw, oriented)
    thumb = render_webp(oriented, THUMBNAIL_SIDE, 80)
    preview = render_webp(oriented, PREVIEW_SIDE, 85)
    return meta, thumb, preview
