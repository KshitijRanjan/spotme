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
