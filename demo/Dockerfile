FROM ghcr.io/astral-sh/uv:0.8.17-python3.13-bookworm-slim AS builder

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv

WORKDIR /app

COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project

COPY tessa_demo ./tessa_demo
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev

FROM python:3.13-slim-bookworm AS runtime

ENV PATH=/opt/venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

RUN groupadd --system --gid 10001 tessa \
    && useradd --system --uid 10001 --gid tessa --home-dir /app --shell /usr/sbin/nologin tessa

COPY --from=builder --chown=tessa:tessa /opt/venv /opt/venv

WORKDIR /app
USER tessa

EXPOSE 8600

HEALTHCHECK --interval=10s --timeout=3s --start-period=10s --retries=5 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8600/health', timeout=2)"]

# The rooms list ignores its status filter, so the first run of the demo ends in a real finding.
CMD ["python", "-m", "tessa_demo", "--host", "0.0.0.0", "--port", "8600", "--database", "--defect", "dirty_filter_ignored"]
