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

from spotme.config import get_settings
from spotme.db import get_pool
from spotme.engine import FaceEmbedding, FaceEngine, FakeEngine, seeded_vector
from spotme.routes import create_app

__all__ = ["create_app", "create_app_from_env", "FAKE_FACE_SEED"]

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

    def _load() -> None:
        try:
            engine.load()
        except Exception:
            log.exception("face model failed to load")

    # Load in the background so the process answers /health 503 instead of hanging.
    threading.Thread(target=_load, name="model-loader", daemon=True).start()
    return engine


def create_app_from_env() -> FastAPI:
    return create_app(get_settings(), _build_engine(), get_pool())


_app: FastAPI | None = None


def __getattr__(name: str):
    global _app
    if name == "app":
        if _app is None:
            _app = create_app_from_env()
        return _app
    raise AttributeError(name)
