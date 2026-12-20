# RingFence container. Build: docker build -t ringfence .   Run: see docker-compose.yml / docs/DEPLOY.md
# NOTE: written for Layer 9 but NOT built on the dev machine (Docker is not installed there).
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_LINK_MODE=copy \
    PATH="/opt/venv/bin:$PATH" \
    RINGFENCE_DB_PATH=/data/ringfence.db \
    PORT=8000

WORKDIR /app
RUN pip install --no-cache-dir "uv>=0.5" \
 && useradd --create-home --uid 1000 ringfence \
 && mkdir -p /data && chown ringfence /data

# dependencies first (cached layer), exactly as locked in uv.lock, without dev tools
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY backend/ringfence ./backend/ringfence
COPY frontend ./frontend
COPY scripts ./scripts
COPY config ./config
COPY data/cache ./data/cache
COPY data/recordings ./data/recordings
COPY data/incidents ./data/incidents

# which commit this image was built from, shown by /health (Render sets RENDER_GIT_COMMIT itself)
ARG GIT_COMMIT=""
ENV RINGFENCE_GIT_COMMIT=${GIT_COMMIT}

# uid 1000: Hugging Face Docker Spaces run containers as uid 1000 (verify against current HF docs)
USER ringfence
VOLUME ["/data"]
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import os,urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/health' % os.environ.get('PORT','8000'), timeout=4)"
CMD ["python", "scripts/start.py"]
