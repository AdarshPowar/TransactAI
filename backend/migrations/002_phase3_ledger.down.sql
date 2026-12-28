BEGIN;
SET LOCAL search_path = pg_catalog, public;
SET LOCAL lock_timeout = '5s';
LOCK TABLE public.transactai_schema_migrations IN EXCLUSIVE MODE;

DO $migration$
BEGIN
    IF NOT EXISTS (SELECT FROM public.transactai_schema_migrations WHERE version = '002_phase3_ledger') THEN
        RETURN;
    END IF;
    LOCK TABLE public.transactions, public.feedback IN ACCESS EXCLUSIVE MODE;
    IF EXISTS (SELECT FROM public.transactions WHERE transaction_type IS NOT NULL OR dedup_key IS NOT NULL)
        OR EXISTS (SELECT FROM public.feedback WHERE transaction_id IS NOT NULL) THEN
        RAISE EXCEPTION 'Rollback would discard Phase 3 transaction data';
    END IF;
    ALTER TABLE public.feedback DROP COLUMN transaction_id;
    ALTER TABLE public.transactions DROP COLUMN dedup_key, DROP COLUMN transaction_type;
    DELETE FROM public.transactai_schema_migrations WHERE version = '002_phase3_ledger';
END
$migration$;
COMMIT;
