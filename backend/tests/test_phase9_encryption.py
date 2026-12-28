"""Phase 9 uses only synthetic data and the private Docker PostgreSQL fixture."""
from contextlib import closing
from datetime import datetime
from decimal import Decimal
import json
from uuid import uuid4

import psycopg2
from psycopg2.extras import RealDictCursor
import pytest
from sqlalchemy import text

from backend.api.keyring import Keyring, Keys, configured_ring, new_ring, read_ring
from backend.api.migrate import upgrade
from backend.api.vault import FIELDS, StorageError, lookup, open_record, seal_record
from backend.tests.phase2_postgres import BASELINE, UP, LEDGER_UP
from backend.tests.test_phase3_ledger import ledger_api, get, post
from backend.tests.test_phase8_privacy import populate, SMS, AUTH, PASSWORD

pytestmark = pytest.mark.usefixtures("postgres_cluster")


def test_key_file_required_wrong_size_reused_and_missing_fail_closed(tmp_path, monkeypatch):
    monkeypatch.delenv("TRANSACTAI_KEYRING_FILE", raising=False)
    with pytest.raises(RuntimeError):
        configured_ring()
    file = tmp_path / "test-only.keyring"
    monkeypatch.setenv("TRANSACTAI_KEYRING_FILE", str(file))
    with pytest.raises(RuntimeError):
        configured_ring()
    ring = new_ring()
    ring.write_new(file)
    assert read_ring(file) == ring
    before = file.read_bytes()
    with pytest.raises(FileExistsError):
        new_ring().write_new(file)
    assert file.read_bytes() == before
    data = json.loads(before)
    for invalid in ["truncated", data["keys"][ring.active][0]]:
        data["keys"][ring.active][1] = invalid
        file.write_text(json.dumps(data), encoding="ascii")
        with pytest.raises(RuntimeError, match="valid TransactAI"):
            read_ring(file)


def test_authenticated_ciphertext_is_randomized_bound_to_row_owner_and_table():
    row = {"id": uuid4(), "user_id": uuid4()}
    data = {"original_text": "legacy synthetic message", "corrected_category": "Synthetic Dining"}
    first = dict(row, **seal_record("transaction_feedback", row, data))
    second = dict(row, **seal_record("transaction_feedback", row, data))
    assert first["sealed"] != second["sealed"]
    assert "Synthetic Dining" not in first["sealed"]
    assert open_record("transaction_feedback", first)["corrected_category"] == "Synthetic Dining"
    for change in ({"id": uuid4()}, {"user_id": uuid4()}, {"sealed": "broken"}):
        with pytest.raises(StorageError):
            open_record("transaction_feedback", {**first, **change})
    with pytest.raises(StorageError):
        open_record("feedback", {**first, "transaction_id": None})


def test_no_clear_identifiers_or_business_columns_and_owner_scoped_indexes(ledger_api):
    http, engine, alice, bob, _ = ledger_api
    owners = {populate(http, alice), populate(http, bob)}
    with engine.connect() as db:
        assert db.scalar(text("SHOW server_version_num")).startswith("14")
        for table, private in FIELDS.items():
            columns = set(db.scalars(text("SELECT column_name FROM information_schema.columns "
                                          "WHERE table_schema='public' AND table_name=:name"), {"name": table}))
            assert "sealed" in columns
            assert not (columns & (set(private) - {"dedup_key"}))
            records = db.execute(text(f"SELECT * FROM {table}")).mappings().all()
            owned = [r for r in records if str(r["id" if table == "users" else "user_id"]) in owners]
            assert len(owned) == 2
            for row in owned:
                stored = json.dumps(dict(row), default=str)
                assert all(marker not in stored for marker in (
                    "alice@example.test", "bob@example.test", "12025550105", "12025550106",
                    "Swiggy", "Dining", "213.25", "XX9988", "Legacy sample", PASSWORD))
            if table in ("transactions", "budgets"):
                field = "dedup_key" if table == "transactions" else "category_key"
                assert owned[0][field] != owned[1][field]


def test_encrypted_identity_uniqueness_and_private_filters(ledger_api):
    http, _, alice, bob, _ = ledger_api
    for email, phone in [("alice@example.test", "12025550888"), ("other@example.test", "+12025550105")]:
        assert http.post(AUTH + "signup", json=dict(email=email, password=PASSWORD, phone=phone)).status_code == 400
    post(http, alice, SMS)
    post(http, alice, "INR 50.30 paid to Zomato")
    post(http, bob, SMS)
    results = get(http, alice, "/transactions", category="Food", min_amount=200, receiver="WiG")
    assert results["count"] == 1 and results["results"][0]["amount"] == 213.25
    assert get(http, alice, "/transactions", max_amount=50.30)["count"] == 1
    assert get(http, bob, "/transactions", receiver="zomato")["count"] == 0
    key = {"year": 2026, "month": 11, "category": "My Private Budget"}
    for amount in [82.47, 38.25]:
        assert http.post("/budget/set", headers=alice, json=dict(key, amount=amount)).status_code == 200
        assert get(http, alice, "/budget/status", **key)["budget_amount"] == amount
        assert get(http, bob, "/budget/status", **key)["budget_amount"] == 0
    assert http.post("/budget/reset", headers=alice, params=key).status_code == 200
    assert get(http, alice, "/budget/status", **key)["budget_amount"] == 0


def test_tampering_returns_generic_error_and_preserves_other_owner(ledger_api):
    http, engine, alice, bob, _ = ledger_api
    owner = populate(http, alice)
    other = populate(http, bob)
    with engine.begin() as db:
        db.execute(text("UPDATE transactions SET sealed=(SELECT sealed FROM transactions WHERE user_id=:other) "
                        "WHERE user_id=:owner"), {"other": other, "owner": owner})
    result = http.get("/transactions", headers=alice)
    assert result.status_code == 503 and result.json() == {"detail": "Protected account data unavailable"}
    assert get(http, bob, "/summary")["total_spent"] == 213.25


def _legacy(cluster, name):
    for script in (BASELINE, UP, LEDGER_UP):
        cluster.execute(name, script.read_text(encoding="utf8"))
    owner = cluster.execute(name, """INSERT INTO users(id,first_name,phone,email,password_hash)
        VALUES (gen_random_uuid(),'Legacy synthetic','+12025550333','legacy@example.test','synthetic')
        RETURNING id""")[0][0]
    txn = cluster.execute(name, """INSERT INTO transactions(id,user_id,raw_text,clean_text,amount,txn_time,
        confidence,receiver_name,transaction_type,dedup_key) VALUES(gen_random_uuid(),%s,'Old bank body',
        'old normalized',123.45,'2025-11-09 11:31:27',0.945,'Legacy Store','expense','event-one') RETURNING id""",
        (owner,))[0][0]
    cluster.execute(name, """INSERT INTO feedback(id,user_id,transaction_id,message,chosen_category,amount)
        VALUES(gen_random_uuid(),%s,%s,'Synthetic prior SMS','Legacy correction',123.45)""", (owner, txn))
    cluster.execute(name, """INSERT INTO transaction_feedback(user_id,original_text,predicted_category,
        corrected_category,confidence) VALUES(%s,'Prior SMS','food','Legacy Dining',0.91)""", (owner,))
    cluster.execute(name, """INSERT INTO budgets(user_id,year,month,category,amount)
        VALUES(%s,2025,11,'Private budget',300.12)""", (owner,))
    return owner


def _snapshot(conn, keys):
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        snapshot = {}
        for table in FIELDS:
            cur.execute(f"SELECT * FROM public.{table} ORDER BY id")
            records = cur.fetchall()
            snapshot[table] = [(r, open_record(table, r, keys)) for r in records]
        return snapshot


def test_legacy_backfill_full_rotation_reindex_and_retire(postgres_cluster):
    cluster = postgres_cluster
    old = new_ring()
    staged = old.next()
    with cluster.database() as name, closing(psycopg2.connect(dbname=name, **cluster.options)) as conn:
        owner = _legacy(cluster, name)
        with pytest.raises(RuntimeError, match="encrypt-existing"):
            upgrade(conn, ring=old, allow_legacy=False)
        upgrade(conn, ring=old)
        before = _snapshot(conn, old)
        assert before["users"][0][1]["email"] == "legacy@example.test"
        assert before["users"][0][0]["phone_key"] == lookup("phone", "12025550333", ring=old)
        item = next(data for row, data in before["transactions"] if row["user_id"] == owner)
        assert item["raw_text"] == "Old bank body" and item["confidence"] == Decimal("0.945")
        assert item["amount"] == Decimal("123.45") and item["txn_time"] == datetime(2025, 11, 9, 11, 31, 27)
        with pytest.raises(StorageError):
            upgrade(conn, ring=staged)
        with pytest.raises(StorageError):
            upgrade(conn, ring=new_ring(), rotate=True)
        key = old.keys[old.active]
        wrong = Keyring(old.active, {old.active: Keys(key.data, staged.keys[staged.active].lookup)})
        with pytest.raises(StorageError):
            upgrade(conn, ring=wrong)
        upgrade(conn, ring=staged, rotate=True)
        current = staged.current_only()
        upgrade(conn, ring=current)
        after = _snapshot(conn, current)
        for table in FIELDS:
            assert len(before[table]) == len(after[table]) > 0
            for (was, original), (now, decoded) in zip(before[table], after[table]):
                assert was["id"] == now["id"] and was["sealed"] != now["sealed"] and original == decoded
                for field in ["phone_key", "email_key", "dedup_key", "category_key"]:
                    if was.get(field):
                        assert was[field] != now[field]
        with pytest.raises(StorageError):
            upgrade(conn, ring=old)
        with pytest.raises(psycopg2.errors.CheckViolation):
            cluster.execute(name, "UPDATE users SET sealed=%s WHERE id=%s", (before["users"][0][0]["sealed"], owner))


def test_failed_rotation_is_atomic(postgres_cluster):
    cluster = postgres_cluster
    keys = new_ring()
    with cluster.database() as name, closing(psycopg2.connect(dbname=name, **cluster.options)) as conn:
        _legacy(cluster, name)
        upgrade(conn, ring=keys)
        original = _snapshot(conn, keys)
        # A late constraint error must unwind already rewritten rows and indexes.
        cluster.execute(name, "ALTER TABLE budgets ADD CONSTRAINT stop_test CHECK (sealed=%s)",
                        (original["budgets"][0][0]["sealed"],))
        with pytest.raises(psycopg2.errors.CheckViolation):
            upgrade(conn, ring=keys.next(), rotate=True)
        upgrade(conn, ring=keys)
        assert _snapshot(conn, keys) == original
