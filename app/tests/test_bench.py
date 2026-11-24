"""Phase 0b の計測スクリプト（1ファイルで完結させるため、前処理を写している）が app と同じかを確かめる。"""

import importlib.util
from pathlib import Path

from vsl import embedding
from vsl.config import get_settings

BENCH = Path(__file__).resolve().parents[2] / "experiments" / "phase0b" / "bench.py"


def _load():
    spec = importlib.util.spec_from_file_location("bench", BENCH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_bench_matches_app_embedding(jpeg_with_gps, png_screenshot):
    bench = _load()
    s = get_settings()
    assert bench.DOC_INSTRUCTION == embedding.DOC_INSTRUCTION
    assert bench.QUERY_INSTRUCTION == embedding.QUERY_INSTRUCTION
    assert bench.MODEL_ID == s.model_id
    assert bench.MODEL_REVISION == s.model_revision
    for data in (jpeg_with_gps, png_screenshot):
        for max_side in (0, 512):
            assert bench.load_image(data, max_side).tobytes() == embedding.load_image(data, max_side).tobytes()
