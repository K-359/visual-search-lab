import io
from pathlib import Path

from vsl import cli, ids
from vsl.embedding import FakeEmbedder, ModelInfo, collection_name


def test_image_id_is_deterministic():
    sha, size = ids.sha256_stream(io.BytesIO(b"abc"))
    assert size == 3
    assert ids.image_id(sha) == ids.image_id(sha)
    assert ids.image_id(sha) != ids.image_id("0" * 64)


def test_collection_name_changes_with_preprocess():
    a = ModelInfo("tencent/WeMM-Embedding-2B", "rev", "v1", "maxside1280")
    b = ModelInfo("tencent/WeMM-Embedding-2B", "rev", "v1", "maxside1024")
    assert collection_name(a) == "images_wemm2b_v1_maxside1280"
    assert collection_name(a) != collection_name(b)


def test_collection_name_changes_with_model():
    old = ModelInfo("Qwen/Qwen3-VL-Embedding-2B", "rev", "v1", "maxside1280")
    new = ModelInfo("tencent/WeMM-Embedding-2B", "rev", "v1", "maxside1280")
    assert collection_name(old) == "images_q3vl2b_v1_maxside1280"
    assert collection_name(old) != collection_name(new)


def test_fake_embedder_never_shares_real_collection():
    from vsl.config import get_settings

    fake = FakeEmbedder(get_settings())
    assert collection_name(fake.info).startswith("images_fake_")


def test_batches_split_by_count(tmp_path: Path):
    files = []
    for i in range(cli.BATCH_FILES + 3):
        p = tmp_path / f"{i}.jpg"
        p.write_bytes(b"x")
        files.append(p)
    out = cli.batches(files)
    assert [len(b) for b in out] == [cli.BATCH_FILES, 3]


def test_read_jsonl_ignores_truncated_last_line(tmp_path: Path):
    p = tmp_path / "x.jsonl"
    p.write_text('{"sha256": "a"}\n{"sha2')
    assert cli.read_jsonl(p) == [{"sha256": "a"}]


def test_file_times_uses_jst_and_oldest_copy():
    rows = [
        {"path": "/x/AAAA0001.JPEG", "sha256": "a" * 64, "mtime": 1735003689.0},  # 2024-12-24 10:28:09 JST
        {"path": "/x/AAAA0001 1.JPEG", "sha256": "a" * 64, "mtime": 1735003689.0 + 3600},
        {"path": "/x/IMG_0001.MOV", "sha256": "b" * 64, "mtime": 1.0},  # 写真でないものは送らない
        {"path": "/x/IMG_0002.HEIC", "sha256": "c" * 64},  # 日時がない
    ]
    assert cli.file_times(rows) == {"a" * 64: "2024-12-24T10:28:09"}
