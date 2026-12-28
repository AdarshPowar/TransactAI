"""A private PostgreSQL cluster for integration tests. Never accepts an existing DSN."""
from contextlib import closing, contextmanager
from pathlib import Path
import os
import secrets
import subprocess
import time
from uuid import uuid4

import psycopg2
from psycopg2 import sql


BASELINE = Path(__file__).parent / "fixtures" / "phase2_baseline.sql"
MIGRATION = Path(__file__).resolve().parents[1] / "migrations"
UP = MIGRATION / "001_phase2_ownership.up.sql"
DOWN = MIGRATION / "001_phase2_ownership.down.sql"
LEDGER_UP = MIGRATION / "002_phase3_ledger.up.sql"
LEDGER_DOWN = MIGRATION / "002_phase3_ledger.down.sql"


class PrivateCluster:
    def __init__(self, port, user, password):
        self.options = dict(host="127.0.0.1", hostaddr="127.0.0.1", port=port, user=user,
                            password=password, connect_timeout=5)

    def execute(self, database, statement, args=None):
        with closing(psycopg2.connect(dbname=database, **self.options)) as conn:
            conn.autocommit = True
            with conn.cursor() as cursor:
                cursor.execute(statement, args)
                return cursor.fetchall() if cursor.description else []

    @contextmanager
    def database(self, template="template0"):
        name = "case_" + uuid4().hex
        self.execute("postgres", sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(
            sql.Identifier(name), sql.Identifier(template)))
        try:
            yield name
        finally:
            self.execute("postgres", sql.SQL("DROP DATABASE {}").format(sql.Identifier(name)))


def _docker(*args, env=None, timeout=120):
    result = subprocess.run(["docker", *args], env=env, capture_output=True, text=True,
                            errors="replace", timeout=timeout)
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or result.stdout.strip())
    return result.stdout.strip()


@contextmanager
def private_cluster(major=14):
    """Create and remove a Docker PostgreSQL server without mounting any host data."""
    if major not in (14, 16):
        raise ValueError("Unsupported disposable PostgreSQL version")
    # Match the AWS rehearsal without retagging a developer's local postgres:14 image.
    image = "postgres:14.25" if major == 14 else "postgres:16"
    instance = uuid4().hex
    user = "phase2_" + instance
    password = secrets.token_urlsafe(32)
    container = _docker(
        "create", "--name", "transactai-phase2-" + instance,
        "--label", "transactai.test=phase2", "--publish", "127.0.0.1::5432/tcp",
        "--tmpfs", "/var/lib/postgresql/data:rw,size=1g",
        "--env", "POSTGRES_DB=postgres", "--env", "POSTGRES_USER=" + user,
        "--env", "POSTGRES_PASSWORD", image,
        env={**os.environ, "POSTGRES_PASSWORD": password}, timeout=300,
    )
    try:
        _docker("start", container)
        binding = _docker("port", container, "5432/tcp")
        host, port = binding.rsplit(":", 1)
        if host != "127.0.0.1":
            raise RuntimeError("Expected a single loopback-only PostgreSQL port")
        cluster = PrivateCluster(int(port), user, password)
        deadline = time.monotonic() + 90
        while True:
            try:
                identity = cluster.execute("postgres", """
                    SELECT current_setting('server_version_num')::integer / 10000, current_user
                """)
                break
            except psycopg2.OperationalError:
                if time.monotonic() >= deadline or _docker("inspect", "-f", "{{.State.Running}}", container) != "true":
                    raise RuntimeError("Disposable Docker PostgreSQL server did not become ready") from None
                time.sleep(0.5)
        if identity != [(major, user)]:
            raise RuntimeError("Unexpected PostgreSQL version or disposable cluster identity")
        yield cluster
    finally:
        _docker("rm", "--force", "--volumes", container)
