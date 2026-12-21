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


R2_ENV = {
    "R2_ENDPOINT_URL": "https://r2.example.com",
    "R2_ACCESS_KEY_ID": "id",
    "R2_SECRET_ACCESS_KEY": "key",
    "R2_BUCKET": "b",
}
JOB = "projects/p-1/locations/europe-west3/jobs/spotme-import"


def _settings(monkeypatch, env):
    from spotme.config import get_settings

    for k in [*R2_ENV, "CLOUD_RUN_IMPORT_JOB", "ADMIN_SECRET"]:
        monkeypatch.delenv(k, raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    return get_settings()


def test_build_storage_and_runner_none_when_unconfigured(monkeypatch):
    s = _settings(monkeypatch, {"R2_BUCKET": "b"})
    assert main._build_storage(s) is None
    assert main._build_runner(s) is None


def test_build_storage_and_runner_when_configured(monkeypatch):
    from spotme.jobs import CloudRunJobRunner
    from spotme.storage import R2Storage

    s = _settings(monkeypatch, {**R2_ENV, "CLOUD_RUN_IMPORT_JOB": JOB})
    assert isinstance(main._build_storage(s), R2Storage)
    runner = main._build_runner(s)
    assert isinstance(runner, CloudRunJobRunner) and runner.job_name == JOB


def test_build_runner_rejects_malformed_job_name(monkeypatch):
    import pytest

    s = _settings(monkeypatch, {"CLOUD_RUN_IMPORT_JOB": "spotme-import"})
    with pytest.raises(ValueError):
        main._build_runner(s)


def test_admin_secret_from_env_is_stripped_and_hidden(monkeypatch):
    s = _settings(monkeypatch, {"ADMIN_SECRET": "abc-secret-value\n"})
    assert s.admin_secret == "abc-secret-value"
    assert "abc-secret-value" not in repr(s)


def test_create_app_from_env_passes_storage_and_runner(monkeypatch):
    seen = {}
    _settings(monkeypatch, {**R2_ENV, "CLOUD_RUN_IMPORT_JOB": JOB})
    monkeypatch.setattr(main, "get_pool", lambda: object())
    monkeypatch.setattr(main, "startup_checks", lambda pool: None)
    monkeypatch.setattr(main, "_build_engine", lambda: "engine")
    monkeypatch.setattr(
        main, "create_app", lambda s, e, p, **kw: seen.update(kw, engine=e) or "app"
    )
    assert main.create_app_from_env() == "app"
    assert seen["engine"] == "engine"
    assert seen["storage"] is not None and seen["runner"].job_name == JOB
