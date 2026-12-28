"""Migration checks against synthetic baselines in the private PostgreSQL cluster."""
from functools import partial

import psycopg2
import pytest

from backend.tests.phase2_postgres import BASELINE, DOWN, UP


@pytest.fixture
def baseline(postgres_cluster):
    with postgres_cluster.database() as name:
        execute = partial(postgres_cluster.execute, name)
        execute(BASELINE.read_text(encoding="utf-8"))
        yield execute


def snapshot(execute):
    # The only intended change to existing rows is a new NULL ownership column.
    return [
        execute(f"SELECT to_jsonb(t) - 'user_id' FROM public.{table} t ORDER BY id")
        for table in ("transactions", "feedback", "budgets")
    ]


@pytest.mark.parametrize("legacy_budget", [False, True], ids=["audited-empty-budgets", "unowned-legacy-budget"])
def test_forward_retry_and_rollback_preserve_legacy_rows(baseline, legacy_budget):
    execute = baseline
    if legacy_budget:
        execute("INSERT INTO budgets(year,month,category,amount) VALUES (2024,1,'Food',100)")
    before = snapshot(execute)

    for _ in range(2):
        execute(UP.read_text(encoding="utf-8"))
    assert snapshot(execute) == before
    assert execute("SELECT count(*) FROM transactions WHERE user_id IS NULL") == [(7,)]
    assert execute("SELECT count(*) FROM feedback WHERE user_id IS NULL") == [(3,)]
    assert execute("SELECT count(*) FROM budgets WHERE user_id IS NULL") == [(int(legacy_budget),)]
    assert execute("SELECT count(*) FROM transactai_schema_migrations WHERE version='001_phase2_ownership'") == [(1,)]
    assert execute("""SELECT table_name FROM information_schema.columns WHERE table_schema='public'
                      AND table_name IN ('budgets','feedback','transactions','transaction_feedback','refresh_tokens')
                      AND column_name='user_id' AND data_type='uuid' ORDER BY table_name""") == [
        (name,) for name in ("budgets", "feedback", "refresh_tokens", "transaction_feedback", "transactions")
    ]
    assert execute("""SELECT is_nullable FROM information_schema.columns
                      WHERE table_schema='public' AND table_name='budgets' AND column_name='user_id'""") == [
        ("YES" if legacy_budget else "NO",)
    ]
    assert execute("""SELECT conrelid::regclass::text FROM pg_constraint
                      WHERE confrelid='public.users'::regclass AND convalidated AND contype='f'
                      AND pg_get_constraintdef(oid) = 'FOREIGN KEY (user_id) REFERENCES users(id)'
                      ORDER BY 1""") == [
        (name,) for name in ("budgets", "feedback", "refresh_tokens", "transaction_feedback", "transactions")
    ]
    for index in ("ix_budgets_user_id", "ix_feedback_user_id", "ix_refresh_tokens_user_id",
                  "ix_transaction_feedback_user_id"):
        assert execute("SELECT to_regclass(%s) IS NOT NULL", ("public." + index,)) == [(True,)]
    with pytest.raises((psycopg2.errors.NotNullViolation, psycopg2.errors.CheckViolation)):
        execute("INSERT INTO budgets(year,month,category,amount) VALUES (2024,2,'Fuel',50)")
    with pytest.raises(psycopg2.errors.ForeignKeyViolation):
        execute("INSERT INTO budgets(user_id,year,month,category,amount) VALUES (gen_random_uuid(),2024,2,'Fuel',50)")

    for _ in range(2):
        execute(DOWN.read_text(encoding="utf-8"))
    assert snapshot(execute) == before
    assert execute("SELECT to_regclass('public.transaction_feedback'), to_regclass('public.refresh_tokens')") == [(None, None)]
    assert execute("""SELECT count(*) FROM information_schema.columns WHERE table_schema='public'
                      AND table_name IN ('feedback','budgets') AND column_name='user_id'""") == [(0,)]
    assert execute("""SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conrelid='public.budgets'::regclass
                      AND contype='u'""") == [("UNIQUE (year, month, category)",)]
    execute(UP.read_text(encoding="utf-8"))
    assert snapshot(execute) == before


def test_partial_baseline_rolls_back_entire_upgrade(baseline):
    execute = baseline
    execute("CREATE TABLE public.refresh_tokens(existing_value integer); INSERT INTO public.refresh_tokens VALUES (17)")
    with pytest.raises(psycopg2.errors.DuplicateTable):
        execute(UP.read_text(encoding="utf-8"))
    assert execute("SELECT existing_value FROM public.refresh_tokens") == [(17,)]
    assert execute("SELECT to_regclass('public.transaction_feedback'),to_regclass('public.transactai_schema_migrations')") == [(None, None)]
    assert execute("""SELECT count(*) FROM information_schema.columns WHERE table_schema='public'
                      AND table_name IN ('budgets','feedback') AND column_name='user_id'""") == [(0,)]
    assert execute("""SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conrelid='public.budgets'::regclass
                      AND contype='u'""") == [("UNIQUE (year, month, category)",)]


def test_rollback_refuses_to_discard_new_ownership(baseline):
    execute = baseline
    execute(UP.read_text(encoding="utf-8"))
    execute("""WITH owner AS (
                 INSERT INTO users(id,first_name,phone,password_hash) VALUES (gen_random_uuid(),'Test','100','unused')
                 RETURNING id
               )
               INSERT INTO feedback(id,user_id,message,chosen_category)
               SELECT gen_random_uuid(),id,'owned feedback','Food' FROM owner""")
    with pytest.raises(psycopg2.errors.RaiseException, match="Rollback would discard"):
        execute(DOWN.read_text(encoding="utf-8"))
    assert execute("SELECT count(*) FROM feedback WHERE user_id IS NOT NULL") == [(1,)]
    assert execute("SELECT count(*) FROM transactai_schema_migrations") == [(1,)]
    assert execute("SELECT to_regclass('public.refresh_tokens') IS NOT NULL") == [(True,)]
