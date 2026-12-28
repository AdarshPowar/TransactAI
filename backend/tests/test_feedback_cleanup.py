"""Failure recovery for the legacy writer on the disposable PostgreSQL server."""
import psycopg2
from psycopg2 import extensions
import pytest
from sqlalchemy import text


@pytest.mark.parametrize("timing", ["IMMEDIATE", "DEFERRED"], ids=["insert-error", "commit-error"])
def test_failed_write_returns_idle_connection(postgres_cluster, isolated_api, monkeypatch, timing):
    from api import main

    client, engine = isolated_api
    signup = client.post(client.app.url_path_for("signup"), json={
        "name": "Feedback", "email": "feedback@example.test",
        "phone": "+12025550111", "password": "Test-password-123!",
    })
    assert signup.status_code == 201
    headers = {"Authorization": "Bearer " + signup.json()["access_token"]}
    # Both failures come from PostgreSQL. The constraint exists only in this test database.
    with engine.begin() as db:
        db.exec_driver_sql("ALTER TABLE public.transaction_feedback ADD COLUMN test_slot int DEFAULT 1, "
                           "ADD CONSTRAINT test_feedback_unique "
                           f"UNIQUE (user_id, test_slot) DEFERRABLE INITIALLY {timing}")

    pool = main.db_pool
    monkeypatch.setattr(pool, "maxconn", 1)
    cursors, returns = [], []

    class ObservedCursor(extensions.cursor):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            cursors.append(self)

    conn = pool.getconn()
    pid = conn.get_backend_pid()
    conn.cursor_factory = ObservedCursor
    pool.putconn(conn)
    putconn = pool.putconn

    def observe_return(conn, *, close=False):
        # Capture state before psycopg2's pool can sanitize the connection itself.
        returns.append((conn.get_backend_pid(), conn.get_transaction_status(), close))
        putconn(conn, close=close)

    monkeypatch.setattr(pool, "putconn", observe_return)

    def feedback(message, category):
        return client.post("/feedback", headers=headers, json={
            "raw_text": message, "predicted": message, "corrected": category, "confidence": 0.9,
        })

    assert feedback("first", "original").status_code == 200
    assert feedback("first", "must roll back").status_code == 500
    with engine.begin() as db:
        db.exec_driver_sql("ALTER TABLE public.transaction_feedback ALTER COLUMN test_slot SET DEFAULT 2")
    assert feedback("next", "recovered").status_code == 200
    assert returns == [(pid, extensions.TRANSACTION_STATUS_IDLE, False)] * 3
    assert len(cursors) == 3 and all(cursor.closed for cursor in cursors)
    with engine.connect() as db:
        from api.vault import open_record
        rows = [open_record("transaction_feedback", row) for row in db.execute(text(
            "SELECT * FROM public.transaction_feedback ORDER BY test_slot")).mappings()]
        assert [(row["original_text"], row["predicted_category"], row["corrected_category"]) for row in rows] == [
            ("[not retained]", "first", "original"), ("[not retained]", "next", "recovered")]


def test_unusable_connection_is_discarded(postgres_cluster, isolated_api, monkeypatch):
    from api.database import pool, transaction_cursor

    monkeypatch.setattr(pool, "maxconn", 1)
    returned = []
    putconn = pool.putconn

    def observe_return(conn, *, close=False):
        returned.append(close)
        putconn(conn, close=close)

    monkeypatch.setattr(pool, "putconn", observe_return)
    with pytest.raises(psycopg2.InterfaceError):
        with transaction_cursor(pool) as cursor:
            previous_pid = cursor.connection.get_backend_pid()
            cursor.connection.close()
            cursor.execute("SELECT 1")
    assert returned == [True]
    with transaction_cursor(pool) as cursor:
        cursor.execute("SELECT pg_backend_pid()")
        assert cursor.fetchone()[0] != previous_pid
    assert returned == [True, False]
