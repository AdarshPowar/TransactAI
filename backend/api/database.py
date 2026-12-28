from contextlib import closing, contextmanager

from psycopg2.pool import ThreadedConnectionPool
from .config import DB_CONFIG
from .db import TESTING

# Create a connection pool (min=1, max=10 connections)
pool = None if TESTING else ThreadedConnectionPool(1, 10, **DB_CONFIG)


@contextmanager
def transaction_cursor(connection_pool):
    """Commit a successful write and return only reusable connections."""
    conn = connection_pool.getconn()
    discard = False
    try:
        with closing(conn.cursor()) as cursor:
            yield cursor
        conn.commit()
    except BaseException:
        try:
            conn.rollback()
        except Exception:
            discard = True
        raise
    finally:
        connection_pool.putconn(conn, close=discard)

def get_conn():
    if pool is None:
        raise RuntimeError("PostgreSQL is disabled in test mode")
    return pool.getconn()

def release_conn(conn):
    pool.putconn(conn)
