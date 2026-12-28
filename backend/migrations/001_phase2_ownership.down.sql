-- Revert only this migration. Refuse to discard Phase 2 data.
BEGIN;
SET LOCAL search_path = pg_catalog, public;
SET LOCAL lock_timeout = '5s';
DO $migration$
BEGIN
    IF to_regclass('public.transactai_schema_migrations') IS NULL THEN
        RETURN;
    END IF;
    LOCK TABLE public.transactai_schema_migrations IN EXCLUSIVE MODE;
    IF NOT EXISTS (SELECT FROM public.transactai_schema_migrations WHERE version = '001_phase2_ownership') THEN
        RETURN;
    END IF;
    IF EXISTS (SELECT FROM public.transactai_schema_migrations WHERE version = '002_phase3_ledger') THEN
        RAISE EXCEPTION 'Roll back 002_phase3_ledger first';
    END IF;

    LOCK TABLE public.budgets, public.feedback, public.refresh_tokens, public.transaction_feedback
        IN ACCESS EXCLUSIVE MODE;
    IF EXISTS (SELECT FROM public.refresh_tokens)
        OR EXISTS (SELECT FROM public.transaction_feedback)
        OR EXISTS (SELECT FROM public.feedback WHERE user_id IS NOT NULL)
        OR EXISTS (SELECT FROM public.budgets WHERE user_id IS NOT NULL) THEN
        RAISE EXCEPTION 'Rollback would discard Phase 2 records or ownership; restore from a reviewed backup instead';
    END IF;

    DROP TABLE public.refresh_tokens, public.transaction_feedback;
    ALTER TABLE public.feedback DROP COLUMN user_id;
    ALTER TABLE public.budgets DROP COLUMN user_id,
        ADD CONSTRAINT budgets_year_month_category_key UNIQUE (year, month, category);
    DELETE FROM public.transactai_schema_migrations WHERE version = '001_phase2_ownership';
END
$migration$;
COMMIT;
