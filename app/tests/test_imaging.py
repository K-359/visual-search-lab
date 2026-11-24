import io
from datetime import datetime

from PIL import Image

from vsl import imaging
from vsl.embedding import load_image


def test_metadata_from_exif(jpeg_with_gps):
    meta, _, _ = imaging.process(jpeg_with_gps)
    assert (meta.width, meta.height) == (200, 300)  # 回転を補正した大きさ
    assert meta.taken_at == datetime(2024, 7, 15, 18, 30)
    assert meta.taken_at_offset == "+09:00"
    assert round(meta.gps_lat, 4) == 26.2083
    assert round(meta.gps_lon, 4) == -127.6708  # 西経は負
    assert meta.is_screenshot is False


def test_thumbnails_have_no_exif(jpeg_with_gps):
    _, thumb, preview = imaging.process(jpeg_with_gps)
    for data in (thumb, preview):
        im = Image.open(io.BytesIO(data))
        assert im.format == "WEBP"
        assert "exif" not in im.info
        assert len(im.getexif()) == 0
        assert im.size == (200, 300)


def test_png_without_camera_is_screenshot(png_screenshot):
    meta, thumb, _ = imaging.process(png_screenshot)
    assert meta.is_screenshot is True
    assert meta.taken_at is None and meta.gps_lat is None
    assert max(Image.open(io.BytesIO(thumb)).size) == imaging.THUMBNAIL_SIDE


def test_embedding_preprocess_matches_orientation(jpeg_with_gps):
    im = load_image(jpeg_with_gps, max_side=0)
    assert im.mode == "RGB" and im.size == (200, 300)
    assert load_image(jpeg_with_gps, max_side=150).size == (100, 150)
