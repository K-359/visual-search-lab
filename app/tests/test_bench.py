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
    assert bench.MODEL_ID == s.model_id
    assert bench.MODEL_REVISION == s.model_revision
    for data in (jpeg_with_gps, png_screenshot):
        for max_side in (0, 512, 1280):
            assert bench.load_image(data, max_side).tobytes() == embedding.load_image(data, max_side).tobytes()


def test_bench_conv_matches_app():
    torch = __import__("pytest").importorskip("torch")
    bench = _load()
    g = torch.Generator().manual_seed(0)
    x = torch.randn(2, 6, 9, generator=g)
    w = torch.randn(6, 4, generator=g)
    for act in (None, "silu"):
        assert torch.equal(bench.fast_causal_conv1d(x, w, activation=act), embedding.fast_causal_conv1d(x, w, activation=act))


def test_fast_conv_matches_depthwise_conv1d():
    """transformers の既定の計算（nn.Conv1d(groups=チャネル数) の先頭 L 個に SiLU）と同じ結果になる。"""
    torch = __import__("pytest").importorskip("torch")
    g = torch.Generator().manual_seed(1)
    c, k, length = 6, 4, 9
    conv = torch.nn.Conv1d(c, c, kernel_size=k, groups=c, padding=k - 1, bias=False)
    with torch.no_grad():
        conv.weight.copy_(torch.randn(c, 1, k, generator=g))
    x = torch.randn(2, c, length, generator=g)
    expected = torch.nn.functional.silu(conv(x)[:, :, :length])
    got = embedding.fast_causal_conv1d(x, conv.weight.squeeze(1), activation="silu")
    assert torch.allclose(got, expected, atol=1e-6)
