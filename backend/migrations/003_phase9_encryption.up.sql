-- Executed only inside api.migrate's locked encryption/backfill transaction.
-- The Python step seals and verifies all rows before removing the plaintext columns.
ALTER TABLE public.users ADD COLUMN sealed text, ADD COLUMN email_key varchar(64), ADD COLUMN phone_key varchar(64);
ALTER TABLE public.transactions ADD COLUMN sealed text;
ALTER TABLE public.feedback ADD COLUMN sealed text;
ALTER TABLE public.transaction_feedback ADD COLUMN sealed text;
ALTER TABLE public.budgets ADD COLUMN sealed text, ADD COLUMN category_key varchar(64);
CREATE TABLE public.transactai_key_state (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    key_check text NOT NULL
);
