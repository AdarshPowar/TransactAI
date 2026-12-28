"""Isolated HTTP test databases. PostgreSQL mode always launches a private server."""
from contextlib import ExitStack
import os
from pathlib import Path
import secrets
import sys
import tempfile

import pytest


def pytest_addoption(parser):
    parser.addoption("--phase2-postgres", action="store_true", help="Run against a freshly initialized PostgreSQL cluster")
    parser.addoption("--postgres-major", choices=("14", "16"), default="14", help="Docker PostgreSQL test image")


@pytest.fixture(scope="session")
def isolated_keys():
    from backend.api.keyring import new_ring
    with tempfile.TemporaryDirectory(prefix="transactai-test-keys-") as directory, pytest.MonkeyPatch.context() as patch:
        path = Path(directory) / "data_keys"
        new_ring().write_new(path)
        patch.setenv("TRANSACTAI_KEYRING_FILE", str(path))
        yield path


@pytest.fixture(scope="session")
def postgres_cluster(request, isolated_keys):
    if not request.config.getoption("--phase2-postgres"):
        pytest.skip("requires --phase2-postgres")
    from backend.tests.phase2_postgres import private_cluster

    with pytest.MonkeyPatch.context() as patch:
        for name in list(os.environ):
            if name.startswith("PG"):
                patch.delenv(name)
        terminal = request.config.pluginmanager.get_plugin("terminalreporter")
        major = request.config.getoption("--postgres-major")
        with private_cluster(int(major)) as cluster:
            if terminal:
                version = cluster.execute("postgres", "SHOW server_version")[0][0]
                terminal.write_line(f"Docker postgres:{major} running PostgreSQL {version}; disposable identity verified")
            yield cluster
        if terminal:
            terminal.write_line("Disposable Docker PostgreSQL container and its temporary storage removed")


@pytest.fixture(scope="session")
def migrated_template(postgres_cluster):
    from contextlib import closing
    import psycopg2
    from backend.api.migrate import upgrade
    from backend.tests.phase2_postgres import BASELINE

    with postgres_cluster.database() as database:
        postgres_cluster.execute(database, BASELINE.read_text(encoding="utf-8"))
        with closing(psycopg2.connect(**postgres_cluster.options, dbname=database)) as connection:
            upgrade(connection)
        yield database


def _api_modules():
    return [name for name in list(sys.modules) if name == "api" or name.startswith("api.")]


@pytest.fixture
def isolated_api(tmp_path, request, isolated_keys):
    import psycopg2
    from fastapi.testclient import TestClient
    from psycopg2.extensions import make_dsn, parse_dsn

    pg_mode = request.config.getoption("--phase2-postgres")
    sqlite_path = tmp_path / "isolation.sqlite"
    with ExitStack() as stack:
        if pg_mode:
            cluster = request.getfixturevalue("postgres_cluster")
            database = stack.enter_context(cluster.database(request.getfixturevalue("migrated_template")))
            expected = dict(host="127.0.0.1", port=str(cluster.options["port"]),
                            user=cluster.options["user"], dbname=database)
        patch = stack.enter_context(pytest.MonkeyPatch.context())
        patch.syspath_prepend(str(Path(__file__).resolve().parent / "backend"))
        patch.setenv("PYTHON_DOTENV_DISABLED", "1")
        patch.setenv("JWT_SECRET_KEY", secrets.token_urlsafe(48))
        patch.setenv("TESTING", "false" if pg_mode else "true")
        patch.setenv("SQLITE_DB_PATH", str(sqlite_path))
        if pg_mode:
            for name, value in (("DB_HOST", expected["host"]), ("DB_PORT", expected["port"]),
                                ("DB_NAME", database), ("DB_USER", expected["user"]),
                                ("DB_PASS", cluster.options["password"])):
                patch.setenv(name, value)

        connect = psycopg2.connect

        def guarded_connect(dsn=None, **kwargs):
            if not pg_mode:
                pytest.fail("SQLite test attempted to connect to PostgreSQL")
            params = parse_dsn(make_dsn(dsn, **kwargs))
            if any(params.get(k) != v for k, v in expected.items()):
                pytest.fail("Connection outside the private PostgreSQL test database")
            return connect(dsn, **kwargs)

        patch.setattr(psycopg2, "connect", guarded_connect)
        for name in _api_modules():
            patch.delitem(sys.modules, name)
        try:
            from api import db, database as raw_db

            engine = db.engine
            stack.callback(engine.dispose)
            if pg_mode:
                assert engine.dialect.name == "postgresql" and engine.url.database == database
                assert raw_db.pool is not None
                stack.callback(raw_db.pool.closeall)
                # Both storage paths are initialized normally. Disable only ML
                # model loading and the background scheduler during HTTP tests.
                patch.setattr(db, "TESTING", True)
            else:
                assert engine.dialect.name == "sqlite" and Path(engine.url.database) == sqlite_path
                assert raw_db.pool is None
            from api.main import app

            with TestClient(app) as http:
                yield http, engine
        finally:
            for name in _api_modules():
                sys.modules.pop(name)
