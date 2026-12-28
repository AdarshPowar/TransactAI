"""Deployment checks using only the project's disposable PostgreSQL fixture."""
from contextlib import closing
from types import SimpleNamespace

import psycopg2
import pytest
from sqlalchemy import text

from backend.api import settings
from backend.api.migrate import upgrade, VERSIONS
from backend.tests.phase2_postgres import BASELINE


@pytest.mark.parametrize("legacy", [False, True])
def test_install_upgrade_retry(postgres_cluster, legacy):
    with postgres_cluster.database() as name:
        if legacy:
            postgres_cluster.execute(name, BASELINE.read_text(encoding="utf-8"))
        with closing(psycopg2.connect(**postgres_cluster.options, dbname=name)) as conn:
            upgrade(conn)
            upgrade(conn)
        history = postgres_cluster.execute(name, "SELECT version FROM transactai_schema_migrations ORDER BY version")
        assert tuple(r[0] for r in history) == VERSIONS
        assert postgres_cluster.execute(name, "SELECT count(*) FROM transactions") == [(7 if legacy else 0,)]
        assert postgres_cluster.execute(name, "SELECT count(*) FROM feedback") == [(3 if legacy else 0,)]


def test_refuse_partial_schema(postgres_cluster):
    with postgres_cluster.database() as name:
        postgres_cluster.execute(name, "CREATE TABLE transactions(id int)")
        with closing(psycopg2.connect(**postgres_cluster.options, dbname=name)) as conn:
            with pytest.raises(RuntimeError, match="partial"):
                upgrade(conn)
        assert postgres_cluster.execute(name, "SELECT tablename FROM pg_tables WHERE schemaname='public'") == [
            ("transactions",)]


def test_readiness_checks_real_schema_and_model(postgres_cluster, isolated_api):
    http, engine = isolated_api
    assert http.get("/health").status_code == 200
    assert http.head("/health/live").status_code == 200
    assert http.get("/ready").status_code == 503
    http.app.state.classifier = SimpleNamespace(classifier=SimpleNamespace(model=object(), tokenizer=object()))
    assert http.get("/ready").status_code == 200
    assert http.head("/api/health").status_code == 200
    with engine.begin() as connection:
        connection.execute(text("ALTER TABLE transactions DROP CONSTRAINT uq_transactions_owner_event"))
    assert http.get("/ready").status_code == 503
    assert http.get("/health").status_code == 200


def test_file_secret_validation(tmp_path, monkeypatch):
    path = tmp_path / "jwt"
    monkeypatch.delenv("JWT_SECRET_KEY", raising=False)
    monkeypatch.setenv("JWT_SECRET_KEY_FILE", str(path))
    with pytest.raises(RuntimeError, match="Cannot read"):
        settings.secret("JWT_SECRET_KEY")
    path.write_text("short\n")
    with pytest.raises(RuntimeError, match="32"):
        settings.secret("JWT_SECRET_KEY", minimum=32)
    path.write_text("x" * 48 + "\n")
    assert settings.secret("JWT_SECRET_KEY", minimum=32) == "x" * 48
    monkeypatch.setenv("JWT_SECRET_KEY", "y" * 48)
    with pytest.raises(RuntimeError, match="only one"):
        settings.secret("JWT_SECRET_KEY")


@pytest.mark.parametrize("key", ["DB_NAME", "DB_HOST", "DB_USER", "DB_PASS", "DB_PORT", "TESTING"])
def test_production_never_falls_back_to_sqlite(key, monkeypatch):
    monkeypatch.setattr(settings, "PRODUCTION", True)
    monkeypatch.delenv("DB_PASS_FILE", raising=False)
    for name, value in {"DB_NAME": "test", "DB_HOST": "postgres", "DB_PORT": "5432",
                        "DB_USER": "test", "DB_PASS": "x" * 32, "TESTING": "false"}.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv(key, "true" if key == "TESTING" else "")
    with pytest.raises(RuntimeError):
        settings.database_config()
