"""フォルダ内の画像を Embedding 化して runs/<name>/ に保存する。

Ctrl-C などで途中で止めても、同じコマンドで再実行すれば続きから処理する。
止めたときにやり直しになるのは、処理中の chunk（既定64枚、512pxで約1分）だけ。

例:
    uv run python embed_images.py ~/Pictures/export --out runs/wemm-1024 --max-side 1024
"""

from __future__ import annotations

import argparse
import json
import platform
import sys
import time
from pathlib import Path

import numpy as np
import sentence_transformers
import torch
import transformers

import common


def encode_all(model, args, device: str, todo: list[Path], out: Path, next_chunk: int, stats: dict) -> None:
    manifest_path = out / "manifest.jsonl"
    errors_path = out / "errors.jsonl"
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
        emb = common.encode_images(model, imgs, args.instruction, args.batch_size)
        common.sync_device(device)
        stats["encode_sec"] += time.perf_counter() - t

        # 先に npy を書き、最後に manifest を追記する（npy と行数が合う chunk だけが有効）
        np.save(out / f"emb_{next_chunk:05d}.npy", emb.astype(np.float32))
        with manifest_path.open("a") as f:
            f.write("".join(
                json.dumps({**r, "chunk": next_chunk, "row": i}, ensure_ascii=False) + "\n" for i, r in enumerate(rows)
            ))
        next_chunk += 1
        stats["images"] += len(imgs)
        done = stats["images"]
        rate = done / stats["encode_sec"]
        print(f"  {done}/{len(todo)} 枚  {rate:.2f} 枚/s  残り約 {(len(todo) - done) / rate / 60:.1f} 分", flush=True)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("image_dir", type=Path)
    ap.add_argument("--out", type=Path, required=True, help="出力先ディレクトリ（runs/<name>）")
    ap.add_argument("--model", default=common.DEFAULT_MODEL, help="wemm / 2b / 8b / Hugging Face のモデルID")
    ap.add_argument("--device", default="auto", help="auto / mps / cuda / cpu")
    ap.add_argument("--dtype", default="bf16", choices=common.DTYPES)
    ap.add_argument("--max-side", type=int, default=1024, help="入力画像の長辺の上限（0で縮小しない）")
    ap.add_argument("--batch-size", type=int, default=4)
    ap.add_argument("--chunk-size", type=int, default=64, help="この枚数ごとにディスクへ書き出す")
    ap.add_argument("--limit", type=int, default=0, help="先頭からN枚だけ処理する（0で全件）")
    ap.add_argument("--instruction", default=None, help="Qwen のみ。省略時はモデルカードの既定")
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
        "instruction": common.doc_instruction(model_id, args.instruction),
    }
    meta = json.loads(meta_path.read_text()) if meta_path.exists() else {}
    diff = {k: (meta.get(k), v) for k, v in settings.items() if meta and meta.get(k) != v}
    if diff:
        raise SystemExit(f"{out} は別の条件で作成済みです: {diff}")

    # 前回途中で止めた chunk の行と、途中で切れた行を除いてから続きを書く
    rows = common.read_manifest(out)
    if manifest_path.exists():
        common.write_jsonl(manifest_path, rows)
    common.repair_jsonl(out / "errors.jsonl")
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

    # 途中までの run も search.py や review_exclusions.py で開けるよう、条件は最初に書いておく
    meta.update({
        **settings,
        "model_revision": common.model_revision(model_id),
        "embedding_dim": int(getattr(model, "get_embedding_dimension", model.get_sentence_embedding_dimension)()),
        "device": device,
        "versions": {
            "python": platform.python_version(),
            "torch": torch.__version__,
            "transformers": transformers.__version__,
            "sentence_transformers": sentence_transformers.__version__,
        },
    })
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2))

    stats = {"images": 0, "encode_sec": 0.0}
    interrupted = False
    common.stop_on_signals()
    try:
        encode_all(model, args, device, todo, out, next_chunk, stats)
    except KeyboardInterrupt:
        common.ignore_stop_signals()
        interrupted = True

    meta["last_run"] = {
        "images": stats["images"],
        "load_sec": round(load_sec, 1),
        "encode_sec": round(stats["encode_sec"], 1),
        "images_per_sec": round(stats["images"] / stats["encode_sec"], 3) if stats["encode_sec"] else None,
        "batch_size": args.batch_size,
        "interrupted": interrupted,
        **common.peak_memory_gb(device),
    }
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2))
    if interrupted:
        print("\n中断しました。同じコマンドで続きから再開できます。")
        sys.exit(130)
    print(json.dumps(meta["last_run"], ensure_ascii=False))


if __name__ == "__main__":
    main()
