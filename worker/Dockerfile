FROM python:3.12-slim AS builder

COPY --from=ghcr.io/astral-sh/uv:0.9.15 /uv /usr/local/bin/uv

WORKDIR /app
ENV UV_COMPILE_BYTECODE=0 \
    UV_LINK_MODE=copy

COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-install-project --no-dev && \
    find /app/.venv -name "*.a" -delete && \
    find /app/.venv -type d -name "__pycache__" -exec rm -rf {} +

FROM python:3.12-slim AS runtime

RUN groupadd --system appuser && useradd --system --gid appuser --create-home appuser

WORKDIR /app
COPY --from=builder --chown=appuser:appuser /app/.venv /app/.venv
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

COPY --chown=appuser:appuser app ./app
COPY --chown=appuser:appuser core ./core
COPY --chown=appuser:appuser domain ./domain
COPY --chown=appuser:appuser repositories ./repositories
COPY --chown=appuser:appuser worker ./worker

USER appuser

EXPOSE 9100

HEALTHCHECK --interval=10s --timeout=3s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:9100/health', timeout=2)"]

CMD ["python", "-m", "worker.worker.main"]
