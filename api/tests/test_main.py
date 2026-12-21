import logging

from spotme import db, main


def test_startup_check_logs_error_when_pgvector_too_old(pool, monkeypatch, caplog):
    monkeypatch.setattr(db, "server_pgvector_version", lambda c: "0.7.0")
    with caplog.at_level(logging.ERROR, logger="spotme"):
        main.startup_checks(pool)
    assert any("pgvector 0.7.0 < 0.8" in r.getMessage() for r in caplog.records)


def test_startup_check_quiet_when_pgvector_ok(pool, caplog):
    with caplog.at_level(logging.ERROR, logger="spotme"):
        main.startup_checks(pool)
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]


def test_build_engine_onnx_loads_synchronously(monkeypatch, tmp_path):
    """The model loads before the app exists, so uvicorn only listens once it is ready."""
    import threading

    from spotme.engine import onnx_engine

    calls = []
    monkeypatch.setattr(
        onnx_engine.OnnxEngine,
        "load",
        lambda self: calls.append((self, threading.current_thread())),
    )
    monkeypatch.setenv("SPOTME_ENGINE", "onnx")
    monkeypatch.setenv("SPOTME_MODEL_DIR", str(tmp_path))
    engine = main._build_engine()
    assert calls == [(engine, threading.current_thread())]  # on this thread, before returning


def test_build_engine_onnx_ready_with_real_weights(monkeypatch):
    import pytest

    from spotme.engine.onnx_engine import models_present

    if not models_present(main.DEFAULT_MODEL_DIR):
        pytest.skip("model weights absent")
    monkeypatch.setenv("SPOTME_ENGINE", "onnx")
    monkeypatch.delenv("SPOTME_MODEL_DIR", raising=False)
    assert main._build_engine().ready


def test_build_engine_onnx_raises_and_logs_when_models_missing(monkeypatch, tmp_path, caplog):
    import pytest

    monkeypatch.setenv("SPOTME_ENGINE", "onnx")
    monkeypatch.setenv("SPOTME_MODEL_DIR", str(tmp_path))
    with caplog.at_level(logging.ERROR, logger="spotme"), pytest.raises(FileNotFoundError):
        main._build_engine()
    assert any("face model failed to load" in r.getMessage() for r in caplog.records)


def test_build_engine_fake_is_ready(monkeypatch):
    monkeypatch.setenv("SPOTME_ENGINE", "fake")
    assert main._build_engine().ready
