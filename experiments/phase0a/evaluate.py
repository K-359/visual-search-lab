"""評価セットで検索品質（Recall@k, MRR@10）を測る。

評価セットは JSONL で、1行に1クエリ:
    {"id": "q001", "query": "京都で食べた抹茶パフェ", "category": "food", "relevant": ["<sha256 または ファイル名>"]}

例:
    uv run python evaluate.py runs/2b-1024 eval/queries.jsonl
"""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path

import numpy as np

import common


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("run_dir", type=Path)
    ap.add_argument("eval_file", type=Path)
    ap.add_argument("--device", default="auto")
    ap.add_argument("--dtype", default=None)
    ap.add_argument("--instruction", default=common.QUERY_INSTRUCTION)
    ap.add_argument("--ks", default="1,5,10")
    args = ap.parse_args()

    embeddings, manifest, meta = common.load_run(args.run_dir)
    ks = [int(k) for k in args.ks.split(",")]
    # 正解は sha256 でもファイル名でも指定できるようにする
    key_to_idx: dict[str, int] = {}
    for i, m in enumerate(manifest):
        key_to_idx[m["sha256"]] = i
        key_to_idx[Path(m["path"]).name] = i

    items = [json.loads(line) for line in args.eval_file.read_text().splitlines() if line.strip()]
    device = common.pick_device(args.device)
    dtype = args.dtype or ("fp32" if device == "cpu" else meta["dtype"])
    model = common.load_model(meta["model_id"], device, dtype)
    q_emb = model.encode([it["query"] for it in items], prompt=args.instruction, convert_to_numpy=True)
    scores = q_emb.astype(np.float32) @ embeddings.T
    ranking = np.argsort(-scores, axis=1)

    per_cat: dict[str, list[dict]] = defaultdict(list)
    details = []
    for it, order in zip(items, ranking):
        relevant = {key_to_idx[r] for r in it["relevant"] if r in key_to_idx}
        missing = [r for r in it["relevant"] if r not in key_to_idx]
        if missing:
            print(f"警告: {it['id']} の正解 {missing} が run に含まれていません")
        if not relevant:
            continue
        rank = next((pos + 1 for pos, i in enumerate(order) if i in relevant), None)
        row = {f"recall@{k}": len(relevant & set(order[:k].tolist())) / len(relevant) for k in ks}
        row["mrr@10"] = 1 / rank if rank and rank <= 10 else 0.0
        per_cat[it.get("category", "-")].append(row)
        per_cat["ALL"].append(row)
        details.append({"id": it["id"], "query": it["query"], "first_hit_rank": rank, **row})

    metrics = [f"recall@{k}" for k in ks] + ["mrr@10"]
    print(f"\n{meta['model_id']}  max_side={meta['max_side']}  instruction={args.instruction!r}")
    print(f"{'category':<16}{'n':>4}" + "".join(f"{m:>11}" for m in metrics))
    for cat in sorted(per_cat, key=lambda c: (c == "ALL", c)):
        rows = per_cat[cat]
        print(f"{cat:<16}{len(rows):>4}" + "".join(f"{np.mean([r[m] for r in rows]):>11.3f}" for m in metrics))

    out = args.run_dir / f"eval_{args.eval_file.stem}.json"
    out.write_text(json.dumps({"instruction": args.instruction, "details": details}, ensure_ascii=False, indent=2))
    print(f"\n詳細: {out}")


if __name__ == "__main__":
    main()
