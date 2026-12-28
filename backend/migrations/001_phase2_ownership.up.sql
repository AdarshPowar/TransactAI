-- Phase 2, from the audited public schema. Run the complete file.
BEGIN;
SET LOCAL search_path = pg_catalog, public;
SET LOCAL lock_timeout = '5s';
CREATE TABLE IF NOT EXISTS public.transactai_schema_migrations (
    version text PRIMARY KEY,
    applied_at timestamptz NOT NULL DEFAULT now()
);
LOCK TABLE public.transactai_schema_migrations IN EXCLUSIVE MODE;

DO $migration$
BEGIN
    IF EXISTS (SELECT FROM public.transactai_schema_migrations WHERE version = '001_phase2_ownership') THEN
        RETURN;
    END IF;

    -- A partial or different baseline must fail atomically. Never adopt or drop
    -- pre-existing objects whose history the down migration cannot establish.
    LOCK TABLE public.budgets, public.feedback IN ACCESS EXCLUSIVE MODE;
    IF NOT EXISTS (
        SELECT FROM pg_constraint fk
        JOIN pg_attribute owner ON owner.attrelid = fk.conrelid AND fk.conkey = ARRAY[owner.attnum]
        JOIN pg_attribute parent ON parent.attrelid = fk.confrelid AND fk.confkey = ARRAY[parent.attnum]
        WHERE fk.conrelid = 'public.transactions'::regclass AND fk.confrelid = 'public.users'::regclass
          AND fk.contype = 'f' AND fk.convalidated AND owner.attname = 'user_id'
          AND owner.atttypid = 'uuid'::regtype AND NOT owner.attnotnull AND parent.attname = 'id'
    ) THEN
        RAISE EXCEPTION 'Expected the audited nullable transactions.user_id foreign key to users.id';
    END IF;
    IF NOT EXISTS (
        SELECT FROM pg_constraint
        WHERE conrelid = 'public.budgets'::regclass AND conname = 'budgets_year_month_category_key'
          AND contype = 'u' AND pg_get_constraintdef(oid) = 'UNIQUE (year, month, category)'
    ) THEN
        RAISE EXCEPTION 'Expected the audited global budget constraint on (year, month, category)';
    END IF;

    ALTER TABLE public.feedback ADD COLUMN user_id uuid
        CONSTRAINT fk_feedback_user REFERENCES public.users(id);
    CREATE INDEX ix_feedback_user_id ON public.feedback(user_id);

    ALTER TABLE public.budgets ADD COLUMN user_id uuid
        CONSTRAINT fk_budgets_user REFERENCES public.users(id);
    IF EXISTS (SELECT FROM public.budgets WHERE user_id IS NULL) THEN
        -- Existing rows may remain unowned. New/updated rows must have an owner.
        ALTER TABLE public.budgets ADD CONSTRAINT budgets_owner_required
            CHECK (user_id IS NOT NULL) NOT VALID;
    ELSE
        ALTER TABLE public.budgets ALTER COLUMN user_id SET NOT NULL;
    END IF;
    ALTER TABLE public.budgets DROP CONSTRAINT budgets_year_month_category_key,
        ADD CONSTRAINT budgets_user_year_month_category_key UNIQUE (user_id, year, month, category);
    CREATE INDEX ix_budgets_user_id ON public.budgets(user_id);

    CREATE TABLE public.transaction_feedback (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        user_id uuid NOT NULL REFERENCES public.users(id),
        original_text text NOT NULL,
        predicted_category text NOT NULL,
        corrected_category text NOT NULL,
        confidence double precision NOT NULL,
        created_at timestamptz NOT NULL DEFAULT now()
    );
    CREATE INDEX ix_transaction_feedback_user_id ON public.transaction_feedback(user_id);

    CREATE TABLE public.refresh_tokens (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        user_id uuid NOT NULL REFERENCES public.users(id),
        token_hash varchar(128) NOT NULL,
        is_active boolean NOT NULL DEFAULT true,
        created_at timestamptz DEFAULT now(),
        expires_at timestamptz
    );
    CREATE INDEX ix_refresh_tokens_user_id ON public.refresh_tokens(user_id);
    INSERT INTO public.transactai_schema_migrations(version) VALUES ('001_phase2_ownership');
END
$migration$;
COMMIT;
