"""query-embedder と indexer の共通ライブラリ。

前処理・instruction・モデルの読み込みを、検索側とインデックス側で必ず同じにするためのもの
（architecture.md 3章）。値を変えたら INSTRUCTION_VER / PREPROCESS_VER を上げ、全件を作り直す。

モデルは WeMM-Embedding-2B（ADR 0017）。transformers の版によって出力が変わるので、
pyproject.toml で版を固定し、query-embedder と indexer を同じイメージで動かす。

torch などの重い依存は、使うときに読み込む（api・thumbnailer のイメージには入れない）。
"""

from __future__ import annotations

import hashlib
import io
from dataclasses import dataclass
from typing import Protocol

import numpy as np
from PIL import Image, ImageOps

from vsl.config import Settings
from vsl.imaging import to_rgb

# WeMM-Embedding には instruction がない。モデルカードどおり encode_query / encode_document を使う
INSTRUCTION_VER = "v1"
DIM = 2048
# 前処理（qwen-vl-utils）の既定の上限は約1,680万画素（1枚で最大16,384トークン）で、
# iPhoneの原寸がほぼそのまま入ってしまう。長辺の上限を必ず指定する
MIN_MAX_SIDE = 64


def preprocess_ver(max_side: int) -> str:
    return f"maxside{max_side}"


def fast_causal_conv1d(x, weight, bias=None, activation=None, seq_idx=None):
    """Qwen3.5 の linear attention にある、深さ方向の因果的畳み込み（x: [B, C, L]、weight: [C, K]）。

    専用ライブラリ（causal-conv1d、CUDA専用）がないと、transformers は nn.Conv1d(groups=チャネル数) で
    計算する。CPU ではこれが遅い経路になり、クエリの処理時間の約7割を占めた（Apple Silicon の Macで p95 1.35秒）。
    カーネル幅は4なので、ずらして掛けて足すだけで同じ結果になる（experiments/phase0a-wemm）。
    """
    import torch.nn.functional as F

    k = weight.shape[1]
    length = x.shape[-1]
    xp = F.pad(x, (k - 1, 0))
    out = sum(xp[:, :, i : i + length] * weight[:, i, None] for i in range(k))
    if bias is not None:
        out = out + bias[:, None]
    return F.silu(out) if activation in ("silu", "swish") else out


def load_image(data: bytes, max_side: int) -> Image.Image:
    """EXIF の回転を補正し、RGB にして、必要なら長辺を max_side 以下に縮小する。"""
    with Image.open(io.BytesIO(data)) as im:
        out = to_rgb(ImageOps.exif_transpose(im))
    if max_side > 0:
        out.thumbnail((max_side, max_side), Image.Resampling.BICUBIC)
    return out


@dataclass(frozen=True)
class ModelInfo:
    model_id: str
    model_revision: str | None
    instruction_ver: str
    preprocess_ver: str


def collection_name(info: ModelInfo) -> str:
    """モデル・前処理・instruction が変わったら、別のコレクションに作り直す（blue/green）。"""
    model = info.model_id.split("/")[-1].lower().replace("qwen3-vl-embedding-", "q3vl").replace("-embedding-", "")
    return f"images_{model}_{info.instruction_ver}_{info.preprocess_ver}".replace("-", "_")


class Embedder(Protocol):
    info: ModelInfo

    def embed_texts(self, texts: list[str]) -> np.ndarray: ...
    def embed_images(self, images: list[Image.Image]) -> np.ndarray: ...


class WeMMEmbedder:
    def __init__(self, settings: Settings):
        import torch
        from sentence_transformers import SentenceTransformer

        if settings.max_side < MIN_MAX_SIDE:
            raise ValueError(f"MAX_SIDE={settings.max_side} は使えません。長辺の上限（例: 1280）を指定してください")
        device = settings.device
        if device == "auto":
            device = "cuda" if torch.cuda.is_available() else "mps" if torch.backends.mps.is_available() else "cpu"
        dtype = settings.model_dtype
        if dtype == "auto":
            dtype = "fp32" if device == "cpu" else "bf16"
        self.device = device
        # モデルのリポジトリにある Python コード（modeling_*.py）を実行する。リビジョンを固定し、
        # 中身を確認したもの（experiments/phase0a-wemm/README.md）だけを使う
        self.model = SentenceTransformer(
            settings.model_id,
            revision=settings.model_revision,
            trust_remote_code=True,
            device=device,
            model_kwargs={"dtype": {"fp32": torch.float32, "bf16": torch.bfloat16, "fp16": torch.float16}[dtype]},
        )
        for m in self.model.modules():
            if hasattr(m, "causal_conv1d_fn") and hasattr(m, "conv1d") and m.causal_conv1d_fn is None:
                m.causal_conv1d_fn = fast_causal_conv1d
            # 次のトークンを予測する層（約5億パラメータ）は、Embedding では使わない
            if hasattr(m, "lm_head") and hasattr(m, "embedding"):
                m.lm_head = torch.nn.Identity()
        self.info = ModelInfo(
            model_id=settings.model_id,
            model_revision=settings.model_revision,
            instruction_ver=INSTRUCTION_VER,
            preprocess_ver=preprocess_ver(settings.max_side),
        )

    def embed_texts(self, texts: list[str]) -> np.ndarray:
        return self.model.encode_query(texts, convert_to_numpy=True, show_progress_bar=False).astype(np.float32)

    def embed_images(self, images: list[Image.Image], batch_size: int = 4) -> np.ndarray:
        return self.model.encode_document(
            images, batch_size=batch_size, convert_to_numpy=True, show_progress_bar=False
        ).astype(np.float32)


class FakeEmbedder:
    """テスト用。入力のハッシュから決まるベクトルを返す。検索結果に意味はない。"""

    def __init__(self, settings: Settings):
        self.info = ModelInfo(
            model_id="fake",
            model_revision=None,
            instruction_ver=INSTRUCTION_VER,
            preprocess_ver=preprocess_ver(settings.max_side),
        )

    @staticmethod
    def _vec(seed: bytes) -> np.ndarray:
        rng = np.random.default_rng(int.from_bytes(hashlib.sha256(seed).digest()[:8], "big"))
        v = rng.standard_normal(DIM).astype(np.float32)
        return v / np.linalg.norm(v)

    def embed_texts(self, texts: list[str]) -> np.ndarray:
        return np.stack([self._vec(t.encode()) for t in texts])

    def embed_images(self, images: list[Image.Image], batch_size: int = 4) -> np.ndarray:
        return np.stack([self._vec(im.resize((8, 8)).tobytes()) for im in images])


def make_embedder(settings: Settings) -> Embedder:
    if settings.embedding_backend == "fake":
        return FakeEmbedder(settings)
    return WeMMEmbedder(settings)
