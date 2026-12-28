"""Phase 2 HTTP isolation checks using real JWTs and a fresh database per test."""
from dataclasses import dataclass, field
from datetime import datetime
from unittest.mock import Mock
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker


DAY = "2024-01-15"
MONTH = {"year": 2024, "month": 1}


@dataclass(frozen=True)
class Account:
    id: UUID
    headers: dict = field(repr=False)


@dataclass(frozen=True)
class Purchase:
    account: Account
    text: str
    category: str
    amount: float


@pytest.fixture
def sessions(isolated_api):
    # Each test owns a fresh database, including independently committed raw SQL.
    return sessionmaker(bind=isolated_api[1])


@pytest.fixture
def client(isolated_api):
    return isolated_api[0]


def _signup(client, sessions, label, phone):
    from api.auth import decode_jwt
    from api.models import User

    email = f"{label}@example.test"
    response = client.post(client.app.url_path_for("signup"), json={
        "name": label, "email": email, "phone": phone, "password": "Fixture-password-123!",
    })
    assert response.status_code == 201, f"Signup returned HTTP {response.status_code}"
    token = response.json()["access_token"]
    with sessions() as db:
        from api.vault import lookup
        user = db.query(User).filter_by(email_key=lookup("email", email)).one()
        assert user.email == email
        assert user.phone == phone.removeprefix("+")
        assert UUID(decode_jwt(token)["sub"]) == user.id
        return Account(user.id, {"Authorization": f"Bearer {token}"})


@pytest.fixture
def user_a(client, sessions):
    return _signup(client, sessions, "alice", "+12025550101")


@pytest.fixture
def user_b(client, sessions):
    return _signup(client, sessions, "bob", "+12025550102")


@pytest.fixture
def purchases(user_a, user_b):
    assert user_a.id != user_b.id
    return (
        Purchase(user_a, "Alice paid Rs 12.50 for groceries", "Food", 12.50),
        Purchase(user_b, "Bob paid Rs 41.00 for fuel", "Fuel", 41.00),
    )


@pytest.fixture
def legacy_transaction(sessions):
    from api.models import Transaction

    with sessions.begin() as db:
        db.add(Transaction(user_id=None, raw_text="Unowned legacy row", amount=900,
                           predicted_category="Legacy", txn_time=datetime.fromisoformat(DAY)))


@pytest.fixture
def ledger(sessions, purchases, legacy_transaction):
    from api.models import Transaction

    with sessions.begin() as db:
        for p in purchases:
            db.add(Transaction(user_id=p.account.id, raw_text=p.text, amount=p.amount,
                               predicted_category=p.category, txn_time=datetime.fromisoformat(DAY)))
    return purchases


def _ok(response):
    assert response.status_code == 200, response.text
    return response.json()


class TestAuthUnauthenticated:
    def test_unauthenticated_protected_returns_401(self, client):
        for path in (client.app.url_path_for("me"), "/transactions", "/summary"):
            assert client.get(path).status_code == 401

    def test_unauthenticated_feedback_returns_401(self, client):
        response = client.post("/feedback", json={
            "raw_text": "test", "predicted": "Food", "corrected": "Food", "confidence": 0.5,
        })
        assert response.status_code == 401

    def test_unauthenticated_budget_returns_401(self, client):
        assert client.post("/budget/set", json={**MONTH, "category": "Food", "amount": 100}).status_code == 401
        assert client.get("/budget/status", params=MONTH).status_code == 401


class TestJWTValidation:
    def test_invalid_jwt_401(self, client):
        from api.auth import create_access_token

        for path in (client.app.url_path_for("me"), "/transactions"):
            for token in ("invalid-token", create_access_token("invalid-subject")):
                assert client.get(path, headers={"Authorization": f"Bearer {token}"}).status_code == 401


class TestTransactionIsolation:
    def test_user_isolation_transactions(self, client, purchases, legacy_transaction, monkeypatch):
        classifier = Mock(spec=["predict"])
        monkeypatch.setattr(client.app.state, "classifier", classifier)
        for p in purchases:
            classifier.predict.return_value = {"category": p.category, "confidence": 0.99}
            saved = _ok(client.post("/classify", json={"sms_text": p.text}, headers=p.account.headers))
            assert saved["status"] == "saved"

        for p in purchases:
            listing = _ok(client.get("/transactions", headers=p.account.headers))
            assert listing["count"] == 1
            assert [(r["raw_text"], r["amount"], r["category"]) for r in listing["results"]] == [
                ("[not retained]", p.amount, p.category)]
            summary = _ok(client.get("/summary", headers=p.account.headers))
            assert summary["total_transactions"] == 1
            assert summary["total_spent"] == p.amount
            assert summary["category_summary"] == {p.category: p.amount}
            assert summary["latest_transaction"]["id"] == listing["results"][0]["id"]


class TestFeedbackOwnership:
    def test_manual_category_stores_feedback_under_user(self, client, sessions, purchases):
        from api.models import Feedback, Transaction

        def feedback_rows(db):
            return {(r.user_id, r.message, r.chosen_category, r.amount) for r in db.query(Feedback)}

        def transaction_rows(db):
            return {(r.user_id, r.raw_text, r.predicted_category, r.amount) for r in db.query(Transaction)}

        with sessions() as db:
            prior_feedback = feedback_rows(db)
            prior_transactions = transaction_rows(db)
        for p in purchases:
            data = {"message": p.text, "category": p.category, "amount": p.amount,
                    "receiver": "Store", "clean_text": p.text}
            assert _ok(client.post("/manual-category", json=data, headers=p.account.headers))["status"] == "saved_with_feedback"
        expected = {(p.account.id, "[not retained]", p.category, p.amount) for p in purchases}
        with sessions() as db:
            assert feedback_rows(db) == prior_feedback | expected
            assert transaction_rows(db) == prior_transactions | expected

    def test_legacy_feedback_ignores_client_user_id(self, client, purchases, sessions, monkeypatch):
        from api import main
        from api.vault import open_record

        def decoded(row):
            data = open_record("transaction_feedback", row)
            return (row["user_id"], data["original_text"], data["predicted_category"],
                    data["corrected_category"], data["confidence"])

        postgres = sessions.kw["bind"].dialect.name == "postgresql"
        if postgres:
            assert main.db_pool is not None
        else:
            pool = Mock(spec=["getconn", "putconn"])
            monkeypatch.setattr(main, "db_pool", pool)
        alice, bob = purchases
        for owner, other in ((alice, bob), (bob, alice)):
            data = {"user_id": str(other.account.id), "raw_text": owner.text, "predicted": "Other",
                    "corrected": owner.category, "confidence": 0.9}
            assert _ok(client.post("/feedback", json=data, headers=owner.account.headers))["status"] == "success"
            if not postgres:
                conn = pool.getconn.return_value
                cursor = conn.cursor.return_value
                cursor.execute.assert_called_once()
                statement, params = cursor.execute.call_args.args
                sql = " ".join(statement.lower().split())
                assert "insert into transaction_feedback (id, user_id, sealed)" in sql
                assert decoded(dict(zip(("id", "user_id", "sealed"), params))) == (
                    owner.account.id, "[not retained]", "Other", owner.category, 0.9)
                conn.commit.assert_called_once_with()
                pool.putconn.assert_called_once_with(conn, close=False)
                pool.reset_mock()
        if postgres:
            with sessions() as db:
                rows = [decoded(row) for row in db.execute(text(
                    "SELECT * FROM public.transaction_feedback")).mappings()]
            assert set(rows) == {(p.account.id, "[not retained]", "Other", p.category, 0.9) for p in purchases}


class TestBudgetIsolation:
    def test_budget_isolation_user_a(self, client, ledger):
        key = {**MONTH, "category": "Food"}
        a, b = ledger
        for p, cap in ((a, 100), (b, 200)):
            assert _ok(client.post("/budget/set", json={**key, "amount": cap}, headers=p.account.headers))["status"] == "ok"

        for p, cap, spent in ((a, 100, a.amount), (b, 200, 0)):
            response = _ok(client.get("/budget/status", params=key, headers=p.account.headers))
            assert (response["budget_amount"], response["spent"], response["remaining"]) == (cap, spent, cap - spent)
            budgets = _ok(client.get("/budget/status", params=MONTH, headers=p.account.headers))["budgets"]
            assert budgets == [{"category": "Food", "budget_amount": cap, "spent": spent, "remaining": cap - spent}]

        _ok(client.post("/budget/reset", params=key, headers=a.account.headers))
        assert _ok(client.get("/budget/status", params=MONTH, headers=a.account.headers))["budgets"] == []
        assert _ok(client.get("/budget/status", params=key, headers=b.account.headers))["budget_amount"] == 200


class TestInsightsIsolation:
    def test_insights_isolation_monthly(self, client, ledger):
        for p in ledger:
            data = _ok(client.get("/insights/monthly", params=MONTH, headers=p.account.headers))
            assert data["total_transactions"] == 1
            assert data["total_spent"] == p.amount
            assert data["category_summary"] == {p.category: p.amount}
            assert data["daily_breakdown"] == [{"date": DAY, "total": p.amount}]

    def test_insights_isolation_weekly(self, client, ledger):
        for p in ledger:
            data = _ok(client.get("/insights/weekly", params={"days": 7, "end_date": DAY}, headers=p.account.headers))
            assert data["total_spent"] == p.amount
            assert data["daily"] == [{"date": DAY, "total": p.amount}]
            assert data["category_summary"] == {p.category: p.amount}

    def test_insights_isolation_daily(self, client, ledger):
        for p in ledger:
            data = _ok(client.get("/insights/daily", params={"on_date": DAY}, headers=p.account.headers))
            assert data["transactions_count"] == 1
            assert data["total_spent"] == p.amount
            assert [(r["raw_text"], r["amount"]) for r in data["transactions"]] == [("[not retained]", p.amount)]

    def test_insights_isolation_trends(self, client, ledger):
        for p in ledger:
            data = _ok(client.get("/insights/trends", params={"months": 2, "end_month": "2024-01"}, headers=p.account.headers))
            assert data["months"] == [{"month": "2023-12", "total": 0}, {"month": "2024-01", "total": p.amount}]
