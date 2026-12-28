-- Existing transactions stay intact. The application resolves their type on read.
BEGIN;
SET LOCAL search_path = pg_catalog, public;
SET LOCAL lock_timeout = '5s';
LOCK TABLE public.transactai_schema_migrations IN EXCLUSIVE MODE;

DO $migration$
BEGIN
    IF EXISTS (SELECT FROM public.transactai_schema_migrations WHERE version = '002_phase3_ledger') THEN
        RETURN;
    END IF;
    IF NOT EXISTS (SELECT FROM public.transactai_schema_migrations WHERE version = '001_phase2_ownership') THEN
        RAISE EXCEPTION 'Apply 001_phase2_ownership first';
    END IF;

    ALTER TABLE public.transactions
        ADD COLUMN transaction_type varchar(20),
        ADD COLUMN dedup_key varchar(64),
        ADD CONSTRAINT ck_transactions_type
            CHECK (transaction_type IN ('expense', 'income', 'refund', 'transfer', 'cash_withdrawal')),
        ADD CONSTRAINT uq_transactions_owner_event UNIQUE (user_id, dedup_key);
    ALTER TABLE public.feedback
        ADD COLUMN transaction_id uuid UNIQUE REFERENCES public.transactions(id);

    INSERT INTO public.transactai_schema_migrations(version) VALUES ('002_phase3_ledger');
END
$migration$;
COMMIT;
