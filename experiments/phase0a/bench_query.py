"""クエリ（テキスト）Embedding の遅延とメモリを測る。

--compare-device を付けると、同じテキストを別の device/dtype でも Embedding 化し、
cos類似度で一致度を確認する（本番の「GPU で index・CPU で query」を想定した検証）。

例:
    uv run python bench_query.py --device cpu --dtype fp32
    uv run python bench_query.py --device cpu --dtype fp32 --compare-device mps --compare-dtype bf16
"""

from __future__ import annotations

import argparse
import json
import statistics
import time

import numpy as np

import common

QUERIES = [
    "夕焼けの海辺で撮った写真",
    "京都で食べた抹茶パフェ",
    "家で作ったカレー",
    "ラーメン",
    "雪の積もった神社",
    "展望台からの夜景",
    "去年の健康診断の結果",
    "電気代の請求書",
    "レシート",
    "マンションの契約書",
    "地図のスクリーンショット",
    "エラーメッセージの画面",
    "黒い猫がソファで寝ている",
    "沖縄の青い海",
    "お寿司のカウンター",
    "前に撮った青い看板のお店",
]


def encode_all(model, device: str, instruction: str) -> tuple[np.ndarray, list[float]]:
    vecs, latencies = [], []
    for q in QUERIES:
        t = time.perf_counter()
        v = common.encode_query(model, [q], instruction)[0]
        common.sync_device(device)
        latencies.append((time.perf_counter() - t) * 1000)
        vecs.append(v.astype(np.float32))
    return np.stack(vecs), latencies


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model", default=common.DEFAULT_MODEL)
    ap.add_argument("--device", default="cpu")
    ap.add_argument("--dtype", default="fp32", choices=common.DTYPES)
    ap.add_argument("--rounds", type=int, default=3, help="クエリ一覧を何周するか（1周目はウォームアップとして除外）")
    ap.add_argument("--compare-device")
    ap.add_argument("--compare-dtype", default="bf16", choices=common.DTYPES)
    ap.add_argument("--instruction", default=None, help="Qwen のみ。省略時はモデルカードの既定")
    args = ap.parse_args()

    t = time.perf_counter()
    model = common.load_model(args.model, args.device, args.dtype)
    load_sec = time.perf_counter() - t

    latencies: list[float] = []
    for r in range(max(args.rounds, 2)):
        base, lat = encode_all(model, args.device, args.instruction)
        if r > 0:
            latencies += lat
    latencies.sort()
    report = {
        "model": common.resolve_model_id(args.model),
        "device": args.device,
        "dtype": args.dtype,
        "load_sec": round(load_sec, 1),
        "queries": len(latencies),
        "p50_ms": round(statistics.median(latencies), 1),
        "p95_ms": round(latencies[int(len(latencies) * 0.95) - 1], 1),
        "max_ms": round(latencies[-1], 1),
        **common.peak_memory_gb(args.device),
    }

    if args.compare_device:
        del model
        other = common.load_model(args.model, args.compare_device, args.compare_dtype)
        cmp_vecs, _ = encode_all(other, args.compare_device, args.instruction)
        cos = (base * cmp_vecs).sum(axis=1)  # どちらも正規化済み
        report["compare"] = {
            "device": args.compare_device,
            "dtype": args.compare_dtype,
            "cos_min": round(float(cos.min()), 5),
            "cos_mean": round(float(cos.mean()), 5),
        }

    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
