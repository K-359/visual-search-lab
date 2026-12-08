# api・thumbnailer 用（app）と、query-embedder・indexer 用（ml）の2つのイメージを作る。
#   docker build --target app -t vsl-app app
#   docker build --target ml  -t vsl-ml  app
# ベースイメージはダイジェストで固定する（security.md）。更新するときはタグとダイジェストを両方書き換える
FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016 AS base
COPY --from=ghcr.io/astral-sh/uv:0.13.9@sha256:d3b601f0c7b118bc1753febf7c41cc80981df678445e0254284eecf84db79a7d /uv /bin/uv
# UV_NO_CACHE: uv のキャッシュをイメージに残さない（ml では PyTorch の分だけ数GB大きくなる）
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never UV_NO_CACHE=1 PYTHONUNBUFFERED=1
# ベースイメージの公開より後に出た Debian のセキュリティ更新を当てる（ECR のスキャンで openssl などが見つかったため）。
# ビルドのたびに中身が変わりうるが、デプロイはダイジェストで固定するので、動くものは変わらない
RUN apt-get update && apt-get upgrade -y --no-install-recommends && rm -rf /var/lib/apt/lists/*
WORKDIR /app
RUN useradd --uid 10001 --create-home vsl
COPY pyproject.toml uv.lock ./

FROM base AS app
RUN uv sync --locked --no-dev --no-install-project
# 顔の検出（YuNet、MIT）とベクトル（SFace、Apache-2.0）の重み（ADR 0025）。OpenCV Zoo のコミットとチェックサムで固定する
# --chmod は ADD が作るディレクトリにも付くので、ディレクトリは先に作っておく
RUN mkdir -p /app/models/faces
ARG OPENCV_ZOO=https://media.githubusercontent.com/media/opencv/opencv_zoo/48b10fa505aeb51fbd127fc60a5c660040e823b7/models
ADD --chmod=644 --checksum=sha256:8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4 \
    ${OPENCV_ZOO}/face_detection_yunet/face_detection_yunet_2023mar.onnx /app/models/faces/
ADD --chmod=644 --checksum=sha256:0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79 \
    ${OPENCV_ZOO}/face_recognition_sface/face_recognition_sface_2021dec.onnx /app/models/faces/
COPY src ./src
RUN uv sync --locked --no-dev
ENV PATH=/app/.venv/bin:$PATH FACE_MODEL_DIR=/app/models/faces
USER vsl

FROM base AS ml
RUN uv sync --locked --no-dev --extra ml --no-install-project
COPY src ./src
RUN uv sync --locked --no-dev --extra ml
# モデルのリポジトリの Python コード（trust_remote_code）は、HF_HOME が読み取り専用なので別の場所に展開させる
ENV PATH=/app/.venv/bin:$PATH HF_HUB_OFFLINE=1 HF_MODULES_CACHE=/tmp/hf-modules
USER vsl
