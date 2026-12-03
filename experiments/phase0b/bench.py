"""Phase 0b: EC2 での性能計測（1ファイルで完結する。リポジトリを EC2 に置かずに済むようにするため）。

実際の写真は使わない。計測用の画像はこのスクリプトが合成する。
前処理・モデルの読み込みは app/src/vsl/embedding.py と同じにする（app/tests/test_bench.py で確かめる）。

サブコマンド:
    env            環境（CPU・メモリ・GPU・ライブラリ）を表示する
    throughput     インデックス作成の速さとピーク時のVRAM（GPU機）
    query-latency  クエリのEmbeddingにかかる時間とメモリ（CPU機）
    consistency    2つの設定（例: cuda:bf16 と cpu:fp32）で作ったベクトルの一致度

例:
    python bench.py throughput --device cuda --max-sides 768,1024,1280 --batch-sizes 4,8,16
    python bench.py query-latency --device cpu --dtype fp32
    python bench.py consistency --a cuda:bf16 --b cpu:fp32
"""

from __future__ import annotations

import argparse
import gc
import io
import json
import os
import platform
import resource
import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageOps
from pillow_heif import register_heif_opener

register_heif_opener()

MODEL_ID = "tencent/WeMM-Embedding-2B"
MODEL_REVISION = "bbd6cd4bf52cfc6716f752a2df80b2706720bd95"

QUERIES = [
    "沖縄の海で撮った夕焼け", "京都で食べた抹茶パフェ", "家で作ったカレー", "去年の健康診断の結果",
    "マンションの契約書", "雪の積もった山", "子どもの運動会", "ラーメンの写真", "桜並木", "空港のロビー",
    "新幹線の車窓", "誕生日ケーキ", "猫が寝ている写真", "夜景", "海外旅行のホテルの部屋", "レシート",
    "ホワイトボードの板書", "スクリーンショットのエラーメッセージ", "花火大会", "紅葉の神社", "ビーチ",
    "焼肉", "寿司", "コーヒーとケーキ", "雨の日の街", "動物園のキリン", "クリスマスツリー",
    "キャンプのテント", "結婚式", "古い家族写真",
]

# 計測用の画像の構成（iPhoneの写真を想定した大きさ）[推測]
IMAGE_MIX = [
    ("heic", (5712, 4284), 0.5),  # 24MP（最近のiPhoneの既定）
    ("heic", (4032, 3024), 0.25),  # 12MP
    ("jpeg", (1170, 2532), 0.25),  # スクリーンショットや保存した画像
]


# --- app/src/vsl/embedding.py と同じ前処理 -----------------------------------


def to_rgb(im: Image.Image) -> Image.Image:
    if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
        im = im.convert("RGBA")
        bg = Image.new("RGB", im.size, (255, 255, 255))
        bg.paste(im, mask=im.getchannel("A"))
        return bg
    return im.convert("RGB")


def load_image(data: bytes, max_side: int) -> Image.Image:
    with Image.open(io.BytesIO(data)) as im:
        out = to_rgb(ImageOps.exif_transpose(im))
    if max_side > 0:
        out.thumbnail((max_side, max_side), Image.Resampling.BICUBIC)
    return out


def fast_causal_conv1d(x, weight, bias=None, activation=None, seq_idx=None):
    import torch.nn.functional as F

    k = weight.shape[1]
    length = x.shape[-1]
    xp = F.pad(x, (k - 1, 0))
    out = sum(xp[:, :, i : i + length] * weight[:, i, None] for i in range(k))
    if bias is not None:
        out = out + bias[:, None]
    return F.silu(out) if activation in ("silu", "swish") else out


def patch_model(model) -> None:
    import torch

    for m in model.modules():
        if hasattr(m, "causal_conv1d_fn") and hasattr(m, "conv1d") and m.causal_conv1d_fn is None:
            m.causal_conv1d_fn = fast_causal_conv1d
        if hasattr(m, "lm_head") and hasattr(m, "embedding"):
            m.lm_head = torch.nn.Identity()


# --- 共通 ---------------------------------------------------------------------


def peak_rss_gb() -> float:
    kb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return kb / (1024**3 if sys.platform == "darwin" else 1024**2)  # macOS はバイト、Linux はKB


def load_model(device: str, dtype: str):
    import torch
    from sentence_transformers import SentenceTransformer

    dt = {"fp32": torch.float32, "bf16": torch.bfloat16, "fp16": torch.float16}[dtype]
    t = time.perf_counter()
    model = SentenceTransformer(
        MODEL_ID, revision=MODEL_REVISION, trust_remote_code=True, device=device, model_kwargs={"dtype": dt}
    )
    patch_model(model)
    return model, time.perf_counter() - t


def sync(device: str) -> None:
    import torch

    if device == "cuda":
        torch.cuda.synchronize()
    elif device == "mps":
        torch.mps.synchronize()


def free(model) -> None:
    import torch

    del model
    gc.collect()
    if torch.cuda.is_available():
        torch.cuda.empty_cache()


def synth_image(i: int, size: tuple[int, int]) -> Image.Image:
    """写真らしく、圧縮で小さくなりすぎない合成画像（グラデーション＋図形＋ノイズ）。"""
    rng = np.random.default_rng(i)
    w, h = size
    x = np.linspace(0, 1, w, dtype=np.float32)[None, :, None]
    y = np.linspace(0, 1, h, dtype=np.float32)[:, None, None]
    c0, c1, c2 = (rng.random(3, dtype=np.float32) * 255 for _ in range(3))
    arr = c0 * (1 - x) * (1 - y) + c1 * x + c2 * y * (1 - x)
    arr = arr + rng.normal(0, 12, (h, w, 1)).astype(np.float32)
    im = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))
    draw = ImageDraw.Draw(im)
    for _ in range(12):
        x0, y0 = int(rng.integers(0, w)), int(rng.integers(0, h))
        r = int(rng.integers(w // 30, w // 6))
        draw.ellipse((x0 - r, y0 - r, x0 + r, y0 + r), fill=tuple(int(v) for v in rng.integers(0, 255, 3)))
    return im


def make_images(out: Path, n: int) -> list[Path]:
    out.mkdir(parents=True, exist_ok=True)
    plan = []
    for fmt, size, ratio in IMAGE_MIX:
        plan += [(fmt, size)] * round(n * ratio)
    paths = []
    for i, (fmt, size) in enumerate(plan[:n]):
        p = out / f"bench_{i:04d}_{size[0]}x{size[1]}.{fmt}"
        if not p.exists():
            im = synth_image(i, size)
            if fmt == "heic":
                im.save(p, "HEIF", quality=80)
            else:
                im.save(p, "JPEG", quality=88)
        paths.append(p)
    return paths


def compare_images() -> list[Image.Image]:
    """一致度の比較用。PNG（可逆）で作るので、どの機械でも同じ画素になる。"""
    out = []
    for i in range(16):
        buf = io.BytesIO()
        synth_image(1000 + i, (1024, 768)).save(buf, "PNG")
        out.append(load_image(buf.getvalue(), 1024))
    return out


def emit(result: dict) -> None:
    print(json.dumps(result, ensure_ascii=False, indent=2), flush=True)


# --- サブコマンド -------------------------------------------------------------


def cmd_env(args: argparse.Namespace) -> None:
    import sentence_transformers
    import torch
    import transformers

    info = {
        "platform": platform.platform(),
        "machine": platform.machine(),
        "cpu_count": os.cpu_count(),
        "python": platform.python_version(),
        "torch": torch.__version__,
        "transformers": transformers.__version__,
        "sentence_transformers": sentence_transformers.__version__,
        "cuda": torch.cuda.is_available(),
    }
    if torch.cuda.is_available():
        p = torch.cuda.get_device_properties(0)
        info.update(gpu=p.name, vram_gb=round(p.total_memory / 1024**3, 1), bf16=torch.cuda.is_bf16_supported())
    try:
        mem_kb = int(next(line for line in open("/proc/meminfo") if line.startswith("MemTotal")).split()[1])
        info["mem_gb"] = round(mem_kb / 1024**2, 1)
    except OSError:
        pass
    emit(info)


def cmd_throughput(args: argparse.Namespace) -> None:
    import torch

    paths = make_images(Path(args.image_dir), args.n)
    raw = [p.read_bytes() for p in paths]
    results = {"images": len(raw), "device": args.device, "dtype": args.dtype, "configs": []}

    # 画像の読み込み（デコード・回転補正・縮小）の速さ。1スレッドと全コアで測る
    for max_side in args.max_sides:
        t = time.perf_counter()
        for d in raw:
            load_image(d, max_side)
        serial = len(raw) / (time.perf_counter() - t)
        with ThreadPoolExecutor(max_workers=os.cpu_count()) as pool:
            t = time.perf_counter()
            list(pool.map(lambda d: load_image(d, max_side), raw))
            parallel = len(raw) / (time.perf_counter() - t)
        results.setdefault("decode", []).append(
            {"max_side": max_side, "serial_img_per_s": round(serial, 2), "parallel_img_per_s": round(parallel, 2)}
        )

    model, load_sec = load_model(args.device, args.dtype)
    results["model_load_sec"] = round(load_sec, 1)
    for max_side in args.max_sides:
        warm = [load_image(d, max_side) for d in raw[:4]]
        model.encode_document(warm, batch_size=4, show_progress_bar=False)
        for bs in args.batch_sizes:
            if args.device == "cuda":
                torch.cuda.reset_peak_memory_stats()
            encode_sec = 0.0
            try:
                for start in range(0, len(raw), 32):
                    imgs = [load_image(d, max_side) for d in raw[start : start + 32]]
                    sync(args.device)
                    t = time.perf_counter()
                    model.encode_document(imgs, batch_size=bs, show_progress_bar=False)
                    sync(args.device)
                    encode_sec += time.perf_counter() - t
            except torch.OutOfMemoryError:
                results["configs"].append({"max_side": max_side, "batch_size": bs, "error": "OOM"})
                torch.cuda.empty_cache()
                continue
            rate = len(raw) / encode_sec
            cfg = {"max_side": max_side, "batch_size": bs, "encode_img_per_s": round(rate, 2)}
            if args.device == "cuda":
                cfg["peak_vram_gb"] = round(torch.cuda.max_memory_allocated() / 1024**3, 2)
            decode = next(d for d in results["decode"] if d["max_side"] == max_side)
            # 読み込みを並列にして Embedding と重ねた場合の見込み（遅い方で決まる）
            overall = min(rate, decode["parallel_img_per_s"])
            cfg["hours_for_30k_overlapped"] = round(30000 / overall / 3600, 2)
            cfg["hours_for_30k_serial"] = round(30000 / (1 / (1 / rate + 1 / decode["serial_img_per_s"])) / 3600, 2)
            results["configs"].append(cfg)
            print(json.dumps(cfg, ensure_ascii=False), file=sys.stderr, flush=True)
    results["peak_rss_gb"] = round(peak_rss_gb(), 2)
    emit(results)


def cmd_query_latency(args: argparse.Namespace) -> None:
    import torch

    if args.threads:
        torch.set_num_threads(args.threads)
    model, load_sec = load_model(args.device, args.dtype)
    model.encode_query(QUERIES[:2], show_progress_bar=False)  # 初回の準備を除く
    times = []
    for _ in range(args.repeat):
        for q in QUERIES:
            sync(args.device)
            t = time.perf_counter()
            model.encode_query([q], show_progress_bar=False)
            sync(args.device)
            times.append((time.perf_counter() - t) * 1000)
    times.sort()
    emit({
        "device": args.device,
        "dtype": args.dtype,
        "threads": torch.get_num_threads(),
        "model_load_sec": round(load_sec, 1),
        "queries": len(times),
        "p50_ms": round(statistics.median(times)),
        "p95_ms": round(times[int(len(times) * 0.95) - 1]),
        "max_ms": round(times[-1]),
        "peak_rss_gb": round(peak_rss_gb(), 2),
    })


def _embed_set(spec: str) -> tuple[np.ndarray, np.ndarray]:
    device, dtype = spec.split(":")
    model, _ = load_model(device, dtype)
    texts = model.encode_query(QUERIES, convert_to_numpy=True, show_progress_bar=False)
    images = model.encode_document(compare_images(), batch_size=4, convert_to_numpy=True, show_progress_bar=False)
    free(model)
    return texts.astype(np.float32), images.astype(np.float32)


def _cos(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    return (a * b).sum(1) / (np.linalg.norm(a, axis=1) * np.linalg.norm(b, axis=1))


def cmd_consistency(args: argparse.Namespace) -> None:
    ta, ia = _embed_set(args.a)
    tb, ib = _embed_set(args.b)
    ct, ci = _cos(ta, tb), _cos(ia, ib)
    # 比較用の画像は互いによく似た合成画像なので、順位の一致は指標にしない（cos だけを見る）
    emit({
        "a": args.a,
        "b": args.b,
        "text_cos_min": round(float(ct.min()), 5),
        "text_cos_mean": round(float(ct.mean()), 5),
        "image_cos_min": round(float(ci.min()), 5),
        "image_cos_mean": round(float(ci.mean()), 5),
    })


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("env").set_defaults(func=cmd_env)

    tp = sub.add_parser("throughput")
    tp.add_argument("--device", default="cuda")
    tp.add_argument("--dtype", default="bf16")
    tp.add_argument("--n", type=int, default=128, help="計測に使う画像の枚数")
    tp.add_argument("--max-sides", type=lambda s: [int(x) for x in s.split(",")], default=[768, 1024, 1280])
    tp.add_argument("--batch-sizes", type=lambda s: [int(x) for x in s.split(",")], default=[4, 8, 16])
    tp.add_argument("--image-dir", default="/tmp/vsl-bench-images")
    tp.set_defaults(func=cmd_throughput)

    ql = sub.add_parser("query-latency")
    ql.add_argument("--device", default="cpu")
    ql.add_argument("--dtype", default="fp32")
    ql.add_argument("--threads", type=int, default=0, help="0 なら torch の既定")
    ql.add_argument("--repeat", type=int, default=2)
    ql.set_defaults(func=cmd_query_latency)

    cs = sub.add_parser("consistency")
    cs.add_argument("--a", default="cuda:bf16")
    cs.add_argument("--b", default="cpu:fp32")
    cs.set_defaults(func=cmd_consistency)

    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
