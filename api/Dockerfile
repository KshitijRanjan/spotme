# syntax=docker/dockerfile:1
# SpotMe API image (build context: api/). Cloud Run: listens on $PORT (default 8080), non-root,
# face model weights baked in (sha256-verified at build time, see spotme/engine/onnx_engine.py).
#
#   docker build -t spotme-api api/
#   docker run --rm -p 8080:8080 -e SPOTME_ENGINE=fake -e DATABASE_URL=... spotme-api

# python:3.11.18-slim-trixie, multi-arch index digest (checked 2026-12-21). Bump tag + digest together.
ARG PYTHON_IMAGE=python:3.11.18-slim-trixie@sha256:d53230baf257e695b3d3096b8bfe47bb24ebde171eb74b9d3c5164cf017849cf

# --- runtime dependencies only (no dev extras), every version pinned by requirements.lock ---
FROM ${PYTHON_IMAGE} AS deps
ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1
RUN python -m venv /opt/venv
COPY requirements.lock /tmp/requirements.lock
RUN /opt/venv/bin/pip install --only-binary=:all: -r /tmp/requirements.lock \
    && /opt/venv/bin/pip uninstall -y pip setuptools

# --- face model weights: pinned URLs, sha256-verified by download_models() ---
# Only the engine package is copied so app code changes do not re-download ~250 MB.
FROM deps AS models
WORKDIR /src
COPY spotme/__init__.py spotme/__init__.py
COPY spotme/engine/ spotme/engine/
RUN /opt/venv/bin/python -m spotme.engine.onnx_engine /models \
    && chmod 0755 /models && chmod 0644 /models/*.onnx \
    && rm -f /models/*.part \
    && ls -l /models

# --- runtime ---
FROM ${PYTHON_IMAGE} AS runtime
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PATH=/opt/venv/bin:$PATH \
    PYTHONPATH=/app \
    SPOTME_MODEL_DIR=/app/models \
    PORT=8080
RUN groupadd --system --gid 10001 spotme \
    && useradd --system --uid 10001 --gid spotme --no-create-home \
       --home-dir /nonexistent --shell /usr/sbin/nologin spotme
WORKDIR /app
COPY --from=deps /opt/venv /opt/venv
COPY --from=models /models /app/models
COPY migrations/ /app/migrations/
COPY spotme/ /app/spotme/
# Precompile as root (files stay root-owned and read-only for the app user).
RUN python -m compileall -q /app/spotme
USER 10001:10001
EXPOSE 8080
# One worker: the ONNX engine serialises inference behind a lock and holds ~260 MB of model;
# Cloud Run scales out with instances instead. Shell form so ${PORT} expands; exec so uvicorn
# is PID 1 and receives SIGTERM.
CMD ["sh", "-c", "exec uvicorn spotme.main:app --host 0.0.0.0 --port \"${PORT:-8080}\" --workers 1 --timeout-graceful-shutdown 8"]
