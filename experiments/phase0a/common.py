"""Phase 0a 検証スクリプト共通の処理。

ここでの前処理・instruction は本番の共通ライブラリ `embedding` の原型になる。
query 側と index 側で必ず同じ関数を使うこと。
"""

from __future__ import annotations

import hashlib
import json
import os
import resource
import signal
import sys
from collections import Counter
from pathlib import Path

import numpy as np
import torch
from PIL import Image, ImageOps
from pillow_heif import register_heif_opener

register_heif_opener()

MODEL_IDS = {
    "wemm": "tencent/WeMM-Embedding-2B",  # 既定（ADR 0017）
    "2b": "Qwen/Qwen3-VL-Embedding-2B",
    "8b": "Qwen/Qwen3-VL-Embedding-8B",
}
DEFAULT_MODEL = "wemm"
# モデルのリポジトリの Python コードを実行するので、中身を確認したリビジョンに固定する（app と同じ）
REVISIONS = {"tencent/WeMM-Embedding-2B": "bbd6cd4bf52cfc6716f752a2df80b2706720bd95"}
# Qwen3-VL-Embedding のモデルカードの既定 instruction（system prompt として全入力に付く）。WeMM には instruction がない
DOC_INSTRUCTION = "Represent the user's input."
# モデルカードの推奨に従い instruction は英語で書く
QUERY_INSTRUCTION = "Retrieve images that match the user's query."

IMAGE_EXTS = {".heic", ".heif", ".jpg", ".jpeg", ".png", ".webp"}
DTYPES = {"fp32": torch.float32, "fp16": torch.float16, "bf16": torch.bfloat16}


def pick_device(name: str) -> str:
    if name != "auto":
        return name
    if torch.cuda.is_available():
        return "cuda"
    if torch.backends.mps.is_available():
        return "mps"
    return "cpu"


def resolve_model_id(name: str) -> str:
    return MODEL_IDS.get(name, name)


def is_wemm(model_id: str) -> bool:
    return "wemm-embedding" in model_id.lower()


def doc_instruction(model_id: str, instruction: str | None) -> str | None:
    """記録用。WeMM は instruction を使わないので None。"""
    return None if is_wemm(model_id) else (instruction or DOC_INSTRUCTION)


def model_revision(model_id: str) -> str | None:
    """ローカルキャッシュ上のスナップショットのコミットハッシュを返す。"""
    try:
        from huggingface_hub import snapshot_download

        return Path(snapshot_download(model_id, revision=REVISIONS.get(model_id), local_files_only=True)).name
    except Exception:
        return None


def fast_causal_conv1d(x, weight, bias=None, activation=None, seq_idx=None):
    """app/src/vsl/embedding.py と同じ。CPU で transformers の畳み込みが遅い経路になるのを避ける。"""
    k = weight.shape[1]
    length = x.shape[-1]
    xp = torch.nn.functional.pad(x, (k - 1, 0))
    out = sum(xp[:, :, i : i + length] * weight[:, i, None] for i in range(k))
    if bias is not None:
        out = out + bias[:, None]
    return torch.nn.functional.silu(out) if activation in ("silu", "swish") else out


def load_model(model: str, device: str, dtype: str):
    from sentence_transformers import SentenceTransformer

    model_id = resolve_model_id(model)
    kwargs = {}
    if is_wemm(model_id):
        kwargs = {"trust_remote_code": True, "revision": REVISIONS.get(model_id)}
    m = SentenceTransformer(model_id, device=device, model_kwargs={"dtype": DTYPES[dtype]}, **kwargs)
    m.vsl_wemm = is_wemm(model_id)
    if m.vsl_wemm:
        for mod in m.modules():
            if hasattr(mod, "causal_conv1d_fn") and hasattr(mod, "conv1d") and mod.causal_conv1d_fn is None:
                mod.causal_conv1d_fn = fast_causal_conv1d
            if hasattr(mod, "lm_head") and hasattr(mod, "embedding"):
                mod.lm_head = torch.nn.Identity()  # Embedding では使わない（約5億パラメータ）
    return m


def encode_query(model, texts: list[str], instruction: str | None = None) -> np.ndarray:
    """クエリのEmbedding。WeMM は encode_query、Qwen は instruction を prompt に付ける。"""
    if getattr(model, "vsl_wemm", False):
        v = model.encode_query(texts, convert_to_numpy=True, show_progress_bar=False)
    else:
        v = model.encode(texts, prompt=instruction or QUERY_INSTRUCTION, convert_to_numpy=True, show_progress_bar=False)
    return v.astype(np.float32)


def encode_images(model, images: list, instruction: str | None = None, batch_size: int = 4) -> np.ndarray:
    if getattr(model, "vsl_wemm", False):
        v = model.encode_document(images, batch_size=batch_size, convert_to_numpy=True, show_progress_bar=False)
    else:
        v = model.encode(images, prompt=instruction or DOC_INSTRUCTION, batch_size=batch_size,
                         convert_to_numpy=True, show_progress_bar=False)
    return v.astype(np.float32)


def load_image(path: Path, max_side: int) -> tuple[Image.Image, tuple[int, int]]:
    """EXIF の回転を補正し、長辺を max_side 以下に縮小した RGB 画像と元のサイズを返す。"""
    with Image.open(path) as im:
        im = ImageOps.exif_transpose(im)
        original_size = im.size
        im = im.convert("RGB")
        if max_side > 0:
            im.thumbnail((max_side, max_side), Image.Resampling.BICUBIC)
        return im, original_size


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def birth(path: Path) -> float:
    """ファイルの作成日時。イメージキャプチャで書き出すと撮影日時になる。"""
    st = path.stat()
    return getattr(st, "st_birthtime", st.st_mtime)


def iter_images(root: Path) -> list[Path]:
    return sorted(
        p
        for p in root.rglob("*")
        if p.is_file() and p.suffix.lower() in IMAGE_EXTS and not p.name.startswith(".")
    )


def sync_device(device: str) -> None:
    if device == "mps":
        torch.mps.synchronize()
    elif device == "cuda":
        torch.cuda.synchronize()


def peak_memory_gb(device: str) -> dict[str, float]:
    """プロセスの最大RSSと、アクセラレータが確保しているメモリ（GB）。"""
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    # macOS は bytes、Linux は KiB で返る
    rss_bytes = rss if sys.platform == "darwin" else rss * 1024
    result = {"max_rss_gb": round(rss_bytes / 1e9, 2)}
    if device == "mps":
        result["mps_driver_allocated_gb"] = round(torch.mps.driver_allocated_memory() / 1e9, 2)
    elif device == "cuda":
        result["cuda_max_allocated_gb"] = round(torch.cuda.max_memory_allocated() / 1e9, 2)
    return result


def stop_on_signals() -> None:
    """ターミナルを閉じたとき（SIGHUP）や kill（SIGTERM）も、Ctrl-C と同じく中断として扱う。"""

    def interrupt(signum, frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, interrupt)
    signal.signal(signal.SIGHUP, interrupt)


def ignore_stop_signals() -> None:
    """中断の後始末の途中で、2回目の Ctrl-C で止まらないようにする。"""
    for s in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(s, signal.SIG_IGN)


def read_jsonl(path: Path) -> list[dict]:
    """JSONLを読む。書き込み中に止めて途中で切れた最後の行は捨てる。"""
    if not path.exists():
        return []
    lines = path.read_text().splitlines()
    rows = []
    for i, line in enumerate(lines):
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            if i != len(lines) - 1:
                raise
    return rows


def write_jsonl(path: Path, rows: list[dict]) -> None:
    """JSONLを書き直す。途中で止めても元のファイルが壊れないよう、一時ファイルから置き換える。"""
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
    os.replace(tmp, path)


def repair_jsonl(path: Path) -> list[dict]:
    """途中で切れた最後の行を除いて書き直す。追記の前に呼ぶ（切れた行の後ろに続けて書かないため）。"""
    rows = read_jsonl(path)
    if path.exists():
        write_jsonl(path, rows)
    return rows


def read_manifest(run_dir: Path) -> list[dict]:
    """manifest.jsonl を読む。npy と行数が合わない chunk（書き込み中に止めたもの）の行は除く。"""
    rows = read_jsonl(run_dir / "manifest.jsonl")
    bad = set()
    for chunk, n in Counter(r["chunk"] for r in rows).items():
        try:
            if np.load(run_dir / f"emb_{chunk:05d}.npy", mmap_mode="r").shape[0] != n:
                bad.add(chunk)
        except (OSError, ValueError):
            bad.add(chunk)
    return [r for r in rows if r["chunk"] not in bad]


def load_run(run_dir: Path) -> tuple[np.ndarray, list[dict], dict]:
    """embed_images.py の出力を (embeddings, manifest, meta) として読み込む。途中までの run も読める。"""
    meta = json.loads((run_dir / "meta.json").read_text())
    manifest = read_manifest(run_dir)
    chunks = sorted({m["chunk"] for m in manifest})
    embeddings = np.concatenate([np.load(run_dir / f"emb_{c:05d}.npy") for c in chunks])
    manifest.sort(key=lambda m: (m["chunk"], m["row"]))
    if len(embeddings) != len(manifest):
        raise RuntimeError(f"embeddings({len(embeddings)}) と manifest({len(manifest)}) の件数が一致しません")
    return embeddings, manifest, meta
