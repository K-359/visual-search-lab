# api・thumbnailer 用（app）と、query-embedder・indexer 用（ml）の2つのイメージを作る。
#   docker build --target app -t vsl-app app
#   docker build --target ml  -t vsl-ml  app
FROM python:3.12-slim AS base
COPY --from=ghcr.io/astral-sh/uv:0.13.9 /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never PYTHONUNBUFFERED=1
WORKDIR /app
RUN useradd --uid 10001 --create-home vsl
COPY pyproject.toml uv.lock ./

FROM base AS app
RUN uv sync --locked --no-dev --no-install-project
COPY src ./src
RUN uv sync --locked --no-dev
ENV PATH=/app/.venv/bin:$PATH
USER vsl

FROM base AS ml
RUN uv sync --locked --no-dev --extra ml --no-install-project
COPY src ./src
RUN uv sync --locked --no-dev --extra ml
# モデルのリポジトリの Python コード（trust_remote_code）は、HF_HOME が読み取り専用なので別の場所に展開させる
ENV PATH=/app/.venv/bin:$PATH HF_HUB_OFFLINE=1 HF_MODULES_CACHE=/tmp/hf-modules
USER vsl
