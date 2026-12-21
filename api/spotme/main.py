"""App entrypoint: `uvicorn spotme.main:app`.

Env: SPOTME_ENGINE=fake|onnx (default onnx), SPOTME_MODEL_DIR (default api/models),
TRUST_PROXY=1 to honour the first X-Forwarded-For hop for rate limiting.

`app` is built lazily on first attribute access so importing this module (tests, tooling)
never opens a DB pool.
"""

import logging
import os
import threading
from pathlib import Path

from fastapi import FastAPI

from spotme import db
from spotme.config import get_settings
from spotme.db import get_pool
from spotme.engine import FaceEmbedding, FaceEngine, FakeEngine, seeded_vector
from spotme.routes import create_app

__all__ = ["create_app", "create_app_from_env", "startup_checks", "FAKE_FACE_SEED"]

log = logging.getLogger("spotme")

DEFAULT_MODEL_DIR = Path(__file__).resolve().parent.parent / "models"

# The fake engine maps ANY valid image to one face whose vector is seeded_vector(FAKE_FACE_SEED).
# Task 12's e2e seeding script should insert "matching" photos with `seeded_vector(1)` and
# "non-matching" ones with any other seed (e.g. seeded_vector(2)); the selfie can be any image.
FAKE_FACE_SEED = 1


def _build_engine() -> FaceEngine:
    kind = os.environ.get("SPOTME_ENGINE", "onnx").lower()
    if kind == "fake":
        face = FaceEmbedding(seeded_vector(FAKE_FACE_SEED), area=1.0)
        return FakeEngine(lambda image: [face], ready=True)
    if kind != "onnx":
        raise ValueError(f"SPOTME_ENGINE must be 'fake' or 'onnx', got {kind!r}")
    from spotme.engine.onnx_engine import OnnxEngine  # only place that imports ONNX code

    engine = OnnxEngine(Path(os.environ.get("SPOTME_MODEL_DIR") or DEFAULT_MODEL_DIR))
    # Load synchronously: `app` is built when uvicorn imports it, before it binds the port, so
    # Cloud Run's startup probe (with startup CPU boost) waits for the model. A background
    # thread was starved by request-based CPU throttling. A load failure exits the process.
    try:
        engine.load()
    except Exception:
        log.exception("face model failed to load")
        raise
    return engine


def startup_checks(pool) -> None:
    """Log loudly (ERROR) if the database is unusable for search, e.g. pgvector < 0.8.

    Never raises: a failed check must not stop the process from serving /health (which
    reports the DB itself). Migrations are NOT applied here: every `spotme` CLI command runs
    `db.migrate()` first, a deliberate owner step.
    """
    try:
        with pool.connection(timeout=30) as conn:
            db.check_pgvector(conn)
    except RuntimeError as e:  # our own check: message is safe to log
        log.error("startup check failed: %s", e)
    except Exception as e:  # driver errors: class name only (no DSN fragments in logs)
        log.error("startup check failed: %s", type(e).__name__)


def create_app_from_env() -> FastAPI:
    pool = get_pool()
    threading.Thread(
        target=startup_checks, args=(pool,), name="startup-checks", daemon=True
    ).start()
    return create_app(get_settings(), _build_engine(), pool)


_app: FastAPI | None = None


def __getattr__(name: str):
    global _app
    if name == "app":
        if _app is None:
            _app = create_app_from_env()
        return _app
    raise AttributeError(name)
