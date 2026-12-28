"""Atomic legacy backfill and offline key rotation. Only ciphertext is sent back to PostgreSQL."""
from psycopg2.extras import RealDictCursor

from .keyring import Keyring
from .vault import FIELDS, StorageError, key_check, open_record, seal_record, verify_key

VERSION = "003_phase9_encryption"


def _rewrite(cursor, table, source, target):
    # All identifiers are fixed by FIELDS/seal_record. Keyset pagination keeps
    # memory bounded even during an all-or-nothing maintenance transaction.
    last = None
    while True:
        cursor.execute(f"SELECT * FROM public.{table} WHERE (%s::uuid IS NULL OR id > %s::uuid) "
                       "ORDER BY id LIMIT 250", (last, last))
        batch = cursor.fetchall()
        if not batch:
            break
        for row in batch:
            values = open_record(table, row, source) if source else row
            encrypted = seal_record(table, row, values, target)
            columns = ", ".join(f"{field}=%s" for field in encrypted)
            cursor.execute(f"UPDATE public.{table} SET {columns} WHERE id=%s RETURNING *",
                           (*encrypted.values(), row["id"]))
            stored = cursor.fetchone()
            verified = open_record(table, stored, target)
            if any(verified[name] != values[name] for name in FIELDS[table]):
                raise StorageError()
        last = batch[-1]["id"]


def migrate_private_data(connection, directory, ring, *, rotate=False):
    with connection.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute("BEGIN")
        try:
            cur.execute("SET LOCAL search_path = pg_catalog, public")
            cur.execute("LOCK TABLE public.transactai_schema_migrations IN EXCLUSIVE MODE")
            cur.execute("SELECT 1 FROM public.transactai_schema_migrations WHERE version=%s", (VERSION,))
            installed = bool(cur.fetchone())
            old = None
            if installed:
                cur.execute("SELECT key_check FROM public.transactai_key_state WHERE singleton")
                state = cur.fetchone()
                if not state:
                    raise StorageError()
                token = state["key_check"]
                parts = token.split(".")
                if len(parts) != 3 or parts[1] not in ring.keys:
                    raise StorageError()
                old = Keyring(parts[1], ring.keys)
                verify_key(old, token)
                if old.active == ring.active:
                    cur.execute("COMMIT")
                    return
                if not rotate:
                    raise StorageError()
            elif rotate:
                raise RuntimeError("Rotation requires an encrypted database")

            cur.execute("LOCK TABLE public.users, public.transactions, public.feedback, "
                        "public.transaction_feedback, public.budgets IN ACCESS EXCLUSIVE MODE")
            if not installed:
                cur.execute((directory / f"{VERSION}.up.sql").read_text(encoding="utf8"))
            if installed:
                for table in FIELDS:
                    cur.execute(f"ALTER TABLE public.{table} DROP CONSTRAINT ck_{table}_active_key")
            for table in FIELDS:
                _rewrite(cur, table, old, ring)
            if not installed:
                for table, fields in FIELDS.items():
                    drops = ", ".join(f"DROP COLUMN {name}" for name in fields if name != "dedup_key")
                    cur.execute(f"ALTER TABLE public.{table} ALTER COLUMN sealed SET NOT NULL, {drops}")
                    # Force a new heap without the old dropped attribute values.
                    cur.execute(f"ALTER TABLE public.{table} ALTER COLUMN sealed TYPE text USING (sealed || '')")
                    cur.execute(f"ALTER TABLE public.{table} ADD CONSTRAINT ck_{table}_sealed "
                                r"CHECK (sealed ~ '^v1\.[a-f0-9]{24}\.[A-Za-z0-9+/]{38,}={0,2}$')")
                cur.execute("""
                    ALTER TABLE public.users ALTER COLUMN phone_key SET NOT NULL,
                        ADD UNIQUE(email_key), ADD UNIQUE(phone_key);
                    ALTER TABLE public.budgets ALTER COLUMN category_key SET NOT NULL,
                        ADD CONSTRAINT budgets_user_year_month_category_key
                        UNIQUE (user_id, year, month, category_key);
                    CREATE INDEX IF NOT EXISTS ix_transactions_encrypted_owner ON public.transactions(user_id);
                """)
                cur.execute("INSERT INTO public.transactai_schema_migrations(version) VALUES (%s)", (VERSION,))
            for table in FIELDS:
                # Reject writes by stale API instances after an offline rotation.
                cur.execute(f"ALTER TABLE public.{table} ADD CONSTRAINT ck_{table}_active_key "
                            "CHECK (split_part(sealed, '.', 2) = %s)", (ring.active,))
            cur.execute("INSERT INTO public.transactai_key_state(singleton,key_check) VALUES(true,%s) "
                        "ON CONFLICT(singleton) DO UPDATE SET key_check=excluded.key_check", (key_check(ring),))
            cur.execute("COMMIT")
        except BaseException:
            cur.execute("ROLLBACK")
            raise
