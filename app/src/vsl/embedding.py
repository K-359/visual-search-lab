"""query-embedder と indexer の共通ライブラリ。

前処理・instruction・モデルの読み込みを、検索側とインデックス側で必ず同じにするためのもの
（architecture.md 3章）。値を変えたら INSTRUCTION_VER / PREPROCESS_VER を上げ、全件を作り直す。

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

# モデルカードの既定の instruction。Phase 0a と同じ（experiments/phase0a/common.py）
DOC_INSTRUCTION = "Represent the user's input."
QUERY_INSTRUCTION = "Retrieve images that match the user's query."
INSTRUCTION_VER = "v1"
DIM = 2048


def preprocess_ver(max_side: int) -> str:
    # 0 はモデルの前処理の上限（max_pixels）に任せる
    return f"maxside{max_side}"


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
    model = info.model_id.split("/")[-1].lower().replace("qwen3-vl-embedding-", "q3vl")
    return f"images_{model}_{info.instruction_ver}_{info.preprocess_ver}".replace("-", "_")


class Embedder(Protocol):
    info: ModelInfo

    def embed_texts(self, texts: list[str]) -> np.ndarray: ...
    def embed_images(self, images: list[Image.Image]) -> np.ndarray: ...


class QwenEmbedder:
    def __init__(self, settings: Settings):
        import torch
        from sentence_transformers import SentenceTransformer

        device = settings.device
        if device == "auto":
            device = "cuda" if torch.cuda.is_available() else "mps" if torch.backends.mps.is_available() else "cpu"
        dtype = settings.model_dtype
        if dtype == "auto":
            dtype = "fp32" if device == "cpu" else "bf16"
        self.device = device
        self.model = SentenceTransformer(
            settings.model_id,
            revision=settings.model_revision,
            device=device,
            model_kwargs={"dtype": {"fp32": torch.float32, "bf16": torch.bfloat16, "fp16": torch.float16}[dtype]},
        )
        self.info = ModelInfo(
            model_id=settings.model_id,
            model_revision=settings.model_revision,
            instruction_ver=INSTRUCTION_VER,
            preprocess_ver=preprocess_ver(settings.max_side),
        )

    def embed_texts(self, texts: list[str]) -> np.ndarray:
        return self.model.encode(
            texts, prompt=QUERY_INSTRUCTION, convert_to_numpy=True, show_progress_bar=False
        ).astype(np.float32)

    def embed_images(self, images: list[Image.Image], batch_size: int = 4) -> np.ndarray:
        return self.model.encode(
            images, prompt=DOC_INSTRUCTION, batch_size=batch_size, convert_to_numpy=True, show_progress_bar=False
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
    return QwenEmbedder(settings)
