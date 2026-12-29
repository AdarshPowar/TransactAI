"""Phase 3 HTTP and concurrency regressions. All accounts and messages are synthetic."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from decimal import Decimal
from threading import Barrier
from unittest.mock import Mock

import psycopg2
import pytest
from sqlalchemy import select, text

from backend.tests.phase2_postgres import BASELINE, LEDGER_DOWN, LEDGER_UP, UP


@pytest.fixture
def ledger_api(isolated_api):
    http, engine = isolated_api

    def signup(name, number):
        response = http.post(http.app.url_path_for("signup"), json={
            "email": f"{name}@example.test", "password": "Fixture-password-123!",
            "phone": number, "name": name,
        })
        assert response.status_code == 201
        return {"Authorization": "Bearer " + response.json()["access_token"]}

    # Deliberately wrong money, direction and category signals must never
    # override the deterministic amount or turn a credit into spending.
    model = Mock(spec=["predict"])
    model.predict.return_value = {
        "category": "Food", "confidence": 0.99, "amount": 990, "transaction_type": "expense",
    }
    # isolated_api creates a new app for each test. Restore its original
    # classifier before that app shuts down, including on assertion failure.
    original = http.app.state.classifier
    http.app.state.classifier = model
    try:
        yield http, engine, signup("alice", "+12025550105"), signup("bob", "+12025550106"), model
    finally:
        http.app.state.classifier = original


def post(http, who, message, **extra):
    response = http.post("/classify", headers=who, json={"sms_text": message, **extra})
    assert response.status_code == 200, response.text
    return response.json()


def get(http, who, path, **params):
    response = http.get(path, headers=who, params=params)
    assert response.status_code == 200, response.text
    return response.json()


def test_python_calculations_across_summary_dates_and_budgets(ledger_api):
    http, _, alice, bob, _ = ledger_api
    purchases = [
        ("Salary INR 50,000 credited to A/c 5678", "income", 50000),
        ("A/c XX1234 debited by Rs 350.00 at Swiggy. Available balance Rs 1500.", "expense", 350),
        ("₹4,650.10 paid to store", "expense", 4650.10),
        ("Rs 0.20 spent at kiosk", "expense", 0.20),
        ("Refund of Rs. 25.10 credited", "refund", 25.10),
        ("Self transfer of Rs. 1,000 debited", "transfer", 1000),
        ("Cash withdrawal of Rs 2000 at an ATM", "cash_withdrawal", 2000),
    ]
    for sms, kind, amount in purchases:
        result = post(http, alice, sms)
        assert (result["transaction_type"], result["amount"], result["duplicate"]) == (kind, amount, False)
    post(http, bob, "Salary of INR 75000 credited")
    assert get(http, bob, "/summary")["total_spent"] == 0
    assert get(http, bob, "/summary")["category_summary"] == {}
    listing = get(http, alice, "/transactions")
    assert all(r["raw_text"] == "[not retained]" for r in listing["results"])
    assert sorted((r["amount"], r["transaction_type"]) for r in listing["results"]) == sorted(
        (amount, kind) for _, kind, amount in purchases)

    today = date.fromisoformat(listing["results"][0]["timestamp"][:10])
    month = dict(year=today.year, month=today.month)
    day = today.isoformat()
    for path, params in [
        ("/summary", {}), ("/insights/monthly", month), ("/insights/weekly", {"end_date": day}),
        ("/insights/daily", {"on_date": day}),
    ]:
        data = get(http, alice, path, **params)
        assert data["total_transactions"] == 7
        assert data["total_spent"] == 5000.30
        assert data["total_income"] == 50000
        assert data["total_refunds"] == 25.10
        assert data["total_transfers"] == 1000
        assert data["total_cash_withdrawals"] == 2000
        assert data["net_cash_flow"] == 45024.80
        assert data["category_summary"] == {"Food": 5000.30}
        assert data["category_counts"] == {"Food": 3}
    trend = get(http, alice, "/insights/trends", months=1, end_month=day[:7])
    assert trend["months"][0]["total"] == 5000.30
    assert trend["income_months"][0]["total"] == 50000
    assert trend["net_months"][0]["total"] == 45024.80
    key = {**month, "category": "food"}
    assert http.post("/budget/set", headers=alice, json={**key, "amount": 5000.40}).status_code == 200
    for status in [get(http, alice, "/budget/status", **key),
                   get(http, alice, "/budget/status", **month)["budgets"][0]]:
        assert status["spent"] == 5000.30 and status["remaining"] == 0.10


def test_unposted_and_ambiguous_messages_cannot_be_saved(ledger_api):
    http, _, alice, _, model = ledger_api
    for message in ["Balance INR 5400", "OTP 123456 to pay INR 300", "Rs 800 transfer pending",
                    "Payment of Rs 500 failed", "Paid INR 500 and INR 600", "A/c XX1234 debited"]:
        assert post(http, alice, message)["status"] in {"ignored", "needs_review"}
        response = http.post("/manual-category", headers=alice,
                             json={"message": message, "category": "Food", "amount": 1234})
        assert response.status_code == 422
    model.predict.assert_not_called()
    assert get(http, alice, "/transactions")["count"] == 0


def test_replay_across_sources_owners_and_corrections(ledger_api):
    http, engine, alice, bob, _ = ledger_api
    message = "A/c XX1234 debited by INR 350.00 to shop. UPI Ref No 123456789012"
    saved = post(http, alice, message, event_id="sms-1")
    again = post(http, alice, "Paid ₹350 to Shop, UTR: 123456789012", event_id="app-1")
    assert again["duplicate"] and again["id"] == saved["id"]
    assert post(http, bob, message)["id"] != saved["id"]
    assert post(http, alice, "Refund ₹350 credited UTR 123456789012")["id"] != saved["id"]
    for category in ("Bills", "Bills", "Shopping"):
        response = http.post("/manual-category", headers=alice, json={
            "message": message, "amount": 1234, "category": category,
        })
        assert response.status_code == 200
        assert response.json()["id"] == saved["id"] and response.json()["amount"] == 350
    with engine.connect() as connection:
        from api.vault import open_record
        from api.models import Feedback
        # Use typed UUIDs for the authenticated row identity on both dialects.
        query = select(Feedback.__table__).where(Feedback.transaction_id.is_not(None))
        rows = [open_record("feedback", row) for row in connection.execute(query).mappings()]
        assert [(r["chosen_category"], r["amount"]) for r in rows] == [("Shopping", 350)]
    assert get(http, alice, "/summary")["category_summary"] == {"Shopping": 350}
    assert get(http, alice, "/summary")["net_cash_flow"] == 0
    assert get(http, bob, "/summary")["category_summary"] == {"Food": 350}
    conflict = http.post("/classify", headers=alice, json={"message": "Rs 600 paid UTR 123456789012"})
    assert conflict.status_code == 409


def test_distinct_purchases_and_no_reference_retries(ledger_api):
    http, _, alice, _, _ = ledger_api
    first = post(http, alice, "Paid Rs 10.50 at Cafe")
    assert post(http, alice, "PAID  Rs 10.50 at cafe ")["id"] == first["id"]
    for event in ["sms-1", "sms-2"]:
        original = post(http, alice, "Paid Rs 12.50 at Cafe", event_id=event)
        assert not original["duplicate"]
        assert post(http, alice, "Paid Rs 12.50 at Cafe", event_id=event)["id"] == original["id"]
    for ref in ("120000001", "120000002"):
        assert not post(http, alice, f"Paid Rs 10 at cafe UTR {ref}")["duplicate"]
    assert get(http, alice, "/transactions")["count"] == 5
    assert get(http, alice, "/summary")["total_spent"] == 55.50


def test_retry_after_manual_save_without_classifier(ledger_api):
    http, _, alice, bob, _ = ledger_api
    http.app.state.classifier = None
    sms = "Paid ₹30.20 at Cafe"
    assert post(http, alice, sms, event_id="sms-19")["status"] == "low_confidence"
    saved = http.post("/manual-category", headers=alice, json={
        "message": sms, "category": "Tea", "event_id": "sms-19",
    }).json()
    replay = post(http, alice, sms, event_id="sms-19")
    assert replay["status"] == "saved" and replay["duplicate"]
    assert replay["id"] == saved["id"] and replay["category"] == "Tea"
    assert post(http, bob, sms, event_id="sms-19")["status"] == "low_confidence"
    assert get(http, alice, "/summary")["total_spent"] == 30.20


def test_legacy_amount_conflict_requires_review(ledger_api):
    from uuid import UUID
    from api.models import Transaction
    from sqlalchemy.orm import Session

    http, engine, alice, _, _ = ledger_api
    owner = UUID(get(http, alice, http.app.url_path_for("me"))["id"])
    sms = "A/c XX1234 debited by INR 350"
    with Session(engine) as db:
        db.add(Transaction(user_id=owner, raw_text=sms, amount=Decimal("1234"), predicted_category="Bills"))
        db.commit()
    assert http.post("/classify", headers=alice, json={"message": sms}).status_code == 409
    with Session(engine) as db:
        row = db.query(Transaction).filter_by(user_id=owner).one()
        assert row.amount == 1234 and row.dedup_key is None


def test_concurrent_classification_and_manual_retry(postgres_cluster, ledger_api):
    http, engine, alice, _, _ = ledger_api
    ready = Barrier(6)
    message = "Paid INR 75 at Tea House. UTR 678901234567"

    def submit(i):
        ready.wait(timeout=10)
        if i % 2:
            return post(http, alice, message)
        response = http.post("/manual-category", headers=alice, json={"message": message, "category": "Drinks"})
        assert response.status_code == 200
        return response.json()

    with ThreadPoolExecutor(max_workers=6) as workers:
        results = list(workers.map(submit, range(6)))
    assert len({result["id"] for result in results}) == 1
    assert sum(not result["duplicate"] for result in results) == 1
    assert get(http, alice, "/summary")["category_summary"] == {"Drinks": 75}
    with engine.connect() as connection:
        assert connection.scalar(text("SELECT count(*) FROM feedback WHERE transaction_id IS NOT NULL")) == 1


def test_manual_failure_rolls_back_both_writes_and_allows_retry(postgres_cluster, ledger_api):
    http, engine, alice, _, _ = ledger_api
    with engine.begin() as conn:
        # Force the second write to fail without referencing a plaintext category.
        conn.exec_driver_sql("ALTER TABLE feedback ADD CONSTRAINT reject_test CHECK (user_id IS NULL)")
    body = {"message": "Rs 17.40 paid at shop", "category": "Rejected"}
    assert http.post("/manual-category", headers=alice, json=body).status_code == 500
    assert get(http, alice, "/summary")["total_transactions"] == 0
    with engine.begin() as conn:
        conn.exec_driver_sql("ALTER TABLE feedback DROP CONSTRAINT reject_test")
    body["category"] = "Food"
    assert http.post("/manual-category", headers=alice, json=body).status_code == 200
    assert get(http, alice, "/summary")["total_spent"] == 17.40


def test_legacy_salaries_and_replayed_expenses(ledger_api):
    from api.models import Transaction
    from sqlalchemy.orm import Session

    http, engine, alice, _, _ = ledger_api
    from uuid import UUID
    owner = UUID(get(http, alice, http.app.url_path_for("me"))["id"])
    with Session(engine) as db:
        db.add_all([
            Transaction(user_id=owner, raw_text="November payroll", amount=Decimal("50000"), predicted_category="Salary"),
            Transaction(user_id=owner, raw_text="Paid INR 5000 at Store", amount=Decimal("5000"), predicted_category="Food"),
        ])
        db.commit()
    assert post(http, alice, "Paid INR 5000 at Store")["duplicate"]
    summary = get(http, alice, "/summary")
    assert summary["total_transactions"] == 2
    assert summary["total_income"] == 50000 and summary["net_cash_flow"] == 45000


def test_ledger_upgrade_and_guarded_rollback(postgres_cluster):
    with postgres_cluster.database() as database:
        def run(statement):
            return postgres_cluster.execute(database, statement)

        for script in (BASELINE, UP):
            run(script.read_text())
        original = run("SELECT * FROM transactions ORDER BY id")
        for script in (LEDGER_UP, LEDGER_UP, LEDGER_DOWN, LEDGER_DOWN):
            run(script.read_text())
        assert run("SELECT * FROM transactions ORDER BY id") == original
        run(LEDGER_UP.read_text())
        run("INSERT INTO transactions (id, raw_text, transaction_type) VALUES (gen_random_uuid(),'test','income')")
        with pytest.raises(psycopg2.errors.RaiseException, match="would discard"):
            run(LEDGER_DOWN.read_text())
        assert run("SELECT count(*) FROM transactions WHERE transaction_type = 'income'") == [(1,)]
