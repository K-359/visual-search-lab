"""フォルダ内の画像を Embedding 化して runs/<name>/ に保存する。

中断しても同じコマンドで再実行すれば続きから処理する（3万枚を一晩で回す想定）。

例:
    uv run python embed_images.py ~/Pictures/export --out runs/2b-1024 --max-side 1024
"""

from __future__ import annotations

import argparse
import json
import platform
import time
from pathlib import Path

import numpy as np
import sentence_transformers
import torch
import transformers

import common


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("image_dir", type=Path)
    ap.add_argument("--out", type=Path, required=True, help="出力先ディレクトリ（runs/<name>）")
    ap.add_argument("--model", default="2b", help="2b / 8b / Hugging Face のモデルID")
    ap.add_argument("--device", default="auto", help="auto / mps / cuda / cpu")
    ap.add_argument("--dtype", default="bf16", choices=common.DTYPES)
    ap.add_argument("--max-side", type=int, default=1024, help="入力画像の長辺の上限（0で縮小しない）")
    ap.add_argument("--batch-size", type=int, default=4)
    ap.add_argument("--chunk-size", type=int, default=256, help="この枚数ごとにディスクへ書き出す")
    ap.add_argument("--limit", type=int, default=0, help="先頭からN枚だけ処理する（0で全件）")
    ap.add_argument("--instruction", default=common.DOC_INSTRUCTION)
    args = ap.parse_args()

    device = common.pick_device(args.device)
    model_id = common.resolve_model_id(args.model)
    out: Path = args.out
    out.mkdir(parents=True, exist_ok=True)
    manifest_path = out / "manifest.jsonl"
    meta_path = out / "meta.json"

    # 同じ出力先で条件を変えて再実行すると、異なる条件の Embedding が混ざるので拒否する
    settings = {
        "model_id": model_id,
        "dtype": args.dtype,
        "max_side": args.max_side,
        "instruction": args.instruction,
    }
    if meta_path.exists():
        prev = json.loads(meta_path.read_text())
        diff = {k: (prev.get(k), v) for k, v in settings.items() if prev.get(k) != v}
        if diff:
            raise SystemExit(f"{out} は別の条件で作成済みです: {diff}")

    done: set[str] = set()
    next_chunk = 0
    if manifest_path.exists():
        rows = [json.loads(line) for line in manifest_path.read_text().splitlines() if line]
        done = {r["path"] for r in rows}
        next_chunk = max((r["chunk"] for r in rows), default=-1) + 1

    images = common.iter_images(args.image_dir.expanduser())
    if args.limit:
        images = images[: args.limit]
    todo = [p for p in images if str(p) not in done]
    print(f"対象 {len(images)} 枚 / 処理済み {len(images) - len(todo)} 枚 / 残り {len(todo)} 枚 / device={device}")
    if not todo:
        return

    t0 = time.perf_counter()
    model = common.load_model(args.model, device, args.dtype)
    load_sec = time.perf_counter() - t0
    print(f"モデル読み込み {load_sec:.1f}s")

    errors_path = out / "errors.jsonl"
    processed = 0
    encode_sec = 0.0
    for start in range(0, len(todo), args.chunk_size):
        batch_paths = todo[start : start + args.chunk_size]
        imgs, rows = [], []
        for p in batch_paths:
            try:
                im, (w, h) = common.load_image(p, args.max_side)
            except Exception as e:  # 壊れた画像・未対応形式は記録して飛ばす
                with errors_path.open("a") as f:
                    f.write(json.dumps({"path": str(p), "error": repr(e)}, ensure_ascii=False) + "\n")
                continue
            imgs.append(im)
            rows.append({"path": str(p), "sha256": common.sha256_file(p), "width": w, "height": h})
        if not imgs:
            continue

        t = time.perf_counter()
        emb = model.encode(imgs, prompt=args.instruction, batch_size=args.batch_size, convert_to_numpy=True)
        common.sync_device(device)
        encode_sec += time.perf_counter() - t

        # 先に npy を書き、最後に manifest を追記する（manifest にある chunk だけが有効）
        np.save(out / f"emb_{next_chunk:05d}.npy", emb.astype(np.float32))
        with manifest_path.open("a") as f:
            for i, r in enumerate(rows):
                f.write(json.dumps({**r, "chunk": next_chunk, "row": i}, ensure_ascii=False) + "\n")
        next_chunk += 1
        processed += len(imgs)
        rate = processed / encode_sec
        print(f"  {processed}/{len(todo)} 枚  {rate:.2f} 枚/s  残り約 {(len(todo) - processed) / rate / 60:.1f} 分")

    meta = {
        **settings,
        "model_revision": common.model_revision(model_id),
        "embedding_dim": int(model.get_sentence_embedding_dimension() or emb.shape[1]),
        "device": device,
        "last_run": {
            "images": processed,
            "load_sec": round(load_sec, 1),
            "encode_sec": round(encode_sec, 1),
            "images_per_sec": round(processed / encode_sec, 3) if encode_sec else None,
            "batch_size": args.batch_size,
            **common.peak_memory_gb(device),
        },
        "versions": {
            "python": platform.python_version(),
            "torch": torch.__version__,
            "transformers": transformers.__version__,
            "sentence_transformers": sentence_transformers.__version__,
        },
    }
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2))
    print(json.dumps(meta["last_run"], ensure_ascii=False))


if __name__ == "__main__":
    main()
