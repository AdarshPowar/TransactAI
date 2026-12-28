"""Apply the audited PostgreSQL schema under a session-wide migration lock."""
import argparse
from contextlib import closing
from pathlib import Path

import psycopg2

from .settings import database_config, secret
from .keyring import configured_ring
from .encrypt_migration import VERSION, migrate_private_data
from .vault import FIELDS, StorageError, verify_key

SQL_DIR = Path(__file__).resolve().parents[1] / "migrations"
VERSIONS = ("001_phase2_ownership", "002_phase3_ledger", VERSION)
BASE_TABLES = {"users", "transactions", "feedback", "budgets"}
APP_USER = "transactai_api"


def check_schema(cursor, ring=None):
    """Used by migration, startup and readiness. Do not trust version markers alone."""
    cursor.execute("SELECT version FROM public.transactai_schema_migrations ORDER BY version")
    if tuple(row[0] for row in cursor) != VERSIONS:
        raise RuntimeError("Database migrations are missing or incompatible")
    cursor.execute("""
        SELECT u.id, u.password_hash, u.email_key, u.phone_key, u.sealed, u.created_at,
               t.id, t.user_id, t.dedup_key, t.sealed, t.created_at,
               f.user_id, f.transaction_id, f.sealed, b.user_id, b.sealed,
               b.year, b.month, b.category_key, tf.user_id, tf.sealed, r.token_hash, r.user_id, r.is_active, r.expires_at
        FROM public.users u, public.transactions t, public.feedback f, public.budgets b,
             public.transaction_feedback tf, public.refresh_tokens r
        LIMIT 0
    """)
    cursor.execute("""
        SELECT count(*) FROM pg_constraint WHERE convalidated AND contype = 'u' AND (
            (conrelid = 'public.transactions'::regclass AND conname = 'uq_transactions_owner_event'
             AND pg_get_constraintdef(oid) = 'UNIQUE (user_id, dedup_key)')
         OR (conrelid = 'public.budgets'::regclass AND conname = 'budgets_user_year_month_category_key'
             AND pg_get_constraintdef(oid) = 'UNIQUE (user_id, year, month, category_key)'))
    """)
    if cursor.fetchone()[0] != 2:
        raise RuntimeError("Required ledger or budget constraints are absent")
    cursor.execute("""
        SELECT table_name, column_name FROM information_schema.columns
        WHERE table_schema='public' AND table_name=ANY(%s)
    """, (list(FIELDS),))
    if any(column in FIELDS[table] and column != "dedup_key" for table, column in cursor):
        raise RuntimeError("Unexpected plaintext columns in encrypted schema")
    cursor.execute("SELECT key_check FROM public.transactai_key_state WHERE singleton")
    row = cursor.fetchone()
    if not row:
        raise StorageError()
    verify_key(ring or configured_ring(), row[0])


def upgrade(connection, *, ring=None, rotate=False, allow_legacy=True):
    # The existing migration scripts each own their BEGIN/COMMIT. A session
    # advisory lock protects the entire sequence, including the empty check.
    ring = ring or configured_ring()
    connection.autocommit = True
    with connection.cursor() as cur:
        cur.execute("SET lock_timeout = '15s'")
        cur.execute("SELECT pg_advisory_lock(hashtext('transactai.migrate'))")
        try:
            cur.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
            existing = {r[0] for r in cur}
            applied = ()
            if rotate and "transactai_key_state" not in existing:
                raise RuntimeError("Rotation requires an encrypted database")
            if not existing:
                cur.execute((SQL_DIR / "000_initial.sql").read_text(encoding="utf-8"))
            elif not BASE_TABLES.issubset(existing):
                raise RuntimeError("Unrecognized or partial public schema. No baseline applied.")
            if "transactai_schema_migrations" in existing:
                cur.execute("SELECT version FROM public.transactai_schema_migrations ORDER BY version")
                applied = tuple(r[0] for r in cur)
                if applied != VERSIONS[:len(applied)]:
                    raise RuntimeError("Unrecognized migration history")
            if existing and VERSION not in applied and not allow_legacy:
                raise RuntimeError("Back up the legacy database and explicitly request --encrypt-existing")
            for version in VERSIONS[:-1]:
                if version in applied:
                    continue
                cur.execute((SQL_DIR / f"{version}.up.sql").read_text(encoding="utf-8"))
            migrate_private_data(connection, SQL_DIR, ring, rotate=rotate)
            check_schema(cur, ring)
        finally:
            # Clear a failed script transaction before releasing the lock.
            if connection.get_transaction_status() != psycopg2.extensions.TRANSACTION_STATUS_IDLE:
                cur.execute("ROLLBACK")
            cur.execute("SELECT pg_advisory_unlock(hashtext('transactai.migrate'))")


def provision_api(connection, options, password):
    connection.autocommit = False
    with connection, connection.cursor() as cur:
        cur.execute("SELECT pg_advisory_xact_lock(hashtext('transactai.provision'))")
        cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (APP_USER,))
        if cur.fetchone() is None:
            cur.execute("CREATE ROLE transactai_api LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD %s",
                        (password,))
        else:
            # An existing application account must already accept the
            # supplied credential. Never reset another role's password.
            with closing(psycopg2.connect(**{**options, "user": APP_USER, "password": password})):
                pass
        cur.execute("""
            SELECT 1 FROM pg_roles r WHERE rolname = %s AND rolcanlogin AND NOT
              (rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls)
              AND NOT EXISTS (SELECT 1 FROM pg_auth_members WHERE member = r.oid)
        """, (APP_USER,))
        if not cur.fetchone():
            raise RuntimeError("Unexpected privileges for the API role")
        cur.execute("""
            REVOKE CREATE ON SCHEMA public FROM PUBLIC;
            GRANT USAGE ON SCHEMA public TO transactai_api;
            GRANT SELECT ON public.transactai_schema_migrations, public.transactai_key_state TO transactai_api;
            GRANT SELECT, INSERT, UPDATE ON public.users, public.transactions, public.feedback,
                public.transaction_feedback, public.refresh_tokens, public.budgets TO transactai_api;
            GRANT DELETE ON public.budgets, public.refresh_tokens, public.transaction_feedback,
                public.feedback, public.transactions, public.users TO transactai_api;
        """)


def main():
    parser = argparse.ArgumentParser()
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--rotate", action="store_true")
    actions.add_argument("--encrypt-existing", action="store_true")
    args = parser.parse_args()
    configured_ring()
    options = database_config()
    if not all(options.get(k) for k in ("host", "dbname", "user", "password")):
        raise RuntimeError("Explicit PostgreSQL connection required")
    password = secret("APP_DB_PASS", minimum=24)
    if password == options["password"]:
        raise RuntimeError("Use different owner and API passwords")
    with closing(psycopg2.connect(**options)) as conn:
        upgrade(conn, rotate=args.rotate, allow_legacy=args.encrypt_existing)
        provision_api(conn, options, password)
    with closing(psycopg2.connect(**{**options, "user": APP_USER, "password": password})) as app:
        with app.cursor() as cur:
            check_schema(cur)
    print("PostgreSQL migrations and application access verified:", *VERSIONS)


if __name__ == "__main__":
    main()
