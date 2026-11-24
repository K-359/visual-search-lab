"""embed_images.py で作った run に対して日本語クエリで検索する。

クエリを省略すると対話モードになる（モデルを読み込んだまま何度も検索できる）。
--html を付けると結果をサムネイル付きのHTMLに書き出す。対話モードでは検索するたびに
書き直すので、ブラウザで開いておき、再読み込みすると最新の結果（一番上）が見られる。
HTMLとサムネイルには写真が含まれるので、書き出し先はSSDにする。

例:
    uv run python search.py runs/2b-1024 "夕焼けの海" "ラーメン"
    uv run python search.py /Volumes/VSL/runs/2b-512 --html /Volumes/VSL/search.html
"""

from __future__ import annotations

import argparse
import html
import time
from pathlib import Path

import numpy as np

import common


def search(model, embeddings: np.ndarray, query: str, instruction: str, top_k: int):
    q = model.encode([query], prompt=instruction, convert_to_numpy=True)[0].astype(np.float32)
    # 両方とも正規化済みなので内積 = cos類似度
    scores = embeddings @ q
    idx = np.argsort(-scores)[:top_k]
    return [(int(i), float(scores[i])) for i in idx]


def thumbnail(run_dir: Path, entry: dict) -> str:
    """HEIC はブラウザによって表示できないので JPEG サムネイルを作って使う。"""
    thumbs = run_dir / "thumbs"
    thumbs.mkdir(exist_ok=True)
    dst = thumbs / f"{entry['sha256'][:16]}.jpg"
    if not dst.exists():
        im, _ = common.load_image(Path(entry["path"]), 320)
        im.save(dst, "JPEG", quality=80)
    return dst.resolve().as_uri()


def write_html(path: Path, run_dir: Path, manifest: list[dict], results: list[tuple[str, list]]) -> None:
    parts = ["<meta charset='utf-8'><style>body{font-family:sans-serif}"
             ".g{display:flex;flex-wrap:wrap;gap:8px}.c{width:200px;font-size:11px;word-break:break-all}"
             "img{width:200px;height:200px;object-fit:cover}</style>"]
    for query, hits in reversed(results):  # 新しい検索を上に
        parts.append(f"<h2>{html.escape(query)}</h2><div class='g'>")
        for rank, (i, score) in enumerate(hits, 1):
            e = manifest[i]
            parts.append(f"<div class='c'><img src='{thumbnail(run_dir, e)}'>"
                         f"<br>#{rank} {score:.3f}<br>{html.escape(Path(e['path']).name)}</div>")
        parts.append("</div>")
    path.write_text("\n".join(parts))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("run_dir", type=Path)
    ap.add_argument("queries", nargs="*")
    ap.add_argument("--top-k", type=int, default=10)
    ap.add_argument("--device", default="auto")
    ap.add_argument("--dtype", default=None, help="省略時は run と同じ dtype（cpu なら fp32）")
    ap.add_argument("--instruction", default=common.QUERY_INSTRUCTION)
    ap.add_argument("--html", type=Path)
    args = ap.parse_args()

    embeddings, manifest, meta = common.load_run(args.run_dir)
    device = common.pick_device(args.device)
    dtype = args.dtype or ("fp32" if device == "cpu" else meta["dtype"])
    model = common.load_model(meta["model_id"], device, dtype)
    print(f"{len(manifest)} 枚 / {meta['model_id']} / device={device} dtype={dtype}")

    queries = args.queries
    results = []
    while True:
        if not queries:
            try:
                q = input("\nquery> ").strip()
            except EOFError:
                break
            if not q:
                break
            batch = [q]
        else:
            batch = queries
        for q in batch:
            t = time.perf_counter()
            hits = search(model, embeddings, q, args.instruction, args.top_k)
            ms = (time.perf_counter() - t) * 1000
            print(f"\n[{q}] {ms:.0f}ms")
            for rank, (i, score) in enumerate(hits, 1):
                print(f"  {rank:2d}. {score:.3f}  {manifest[i]['path']}")
            results.append((q, hits))
        if args.html:
            write_html(args.html, args.run_dir, manifest, results)
            print(f"\nHTMLを更新しました（ブラウザで再読み込み）: {args.html.resolve().as_uri()}")
        if queries:
            break


if __name__ == "__main__":
    main()
