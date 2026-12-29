"""Phase 13 API checks. Require the guarded Docker fixture even when run alone."""
import pytest
from sqlalchemy import text
from backend.tests.test_phase3_ledger import get, ledger_api

pytestmark = pytest.mark.usefixtures("postgres_cluster")
AUTH = "/auth/auth/"


@pytest.fixture
def mailbox(ledger_api, monkeypatch):
    from api import recovery
    sent = []
    monkeypatch.setattr(recovery, "mail_config", lambda: ())
    monkeypatch.setattr(recovery, "deliver", lambda _, address, purpose, code: sent.append((address, purpose, code)))
    return sent


def test_verified_reset_closes_every_session_and_rejects_replay(ledger_api, mailbox):
    http, engine, alice, bob, _ = ledger_api
    address = {"email": "alice@example.test"}
    original = {"password": "Fixture-password-123!", **address}
    tokens = http.post(AUTH + "login", json=original).json()
    assert http.post(AUTH + "reset/request", json=address).json() == {"status": "accepted"}
    assert not mailbox
    assert http.post(AUTH + "verify/request", headers=alice).status_code == 202
    email, purpose, code = mailbox[-1]
    assert email == address["email"] and purpose == "verification"
    assert http.post(AUTH + "verify/confirm", headers=bob, json={"code": code}).status_code == 400
    assert http.post(AUTH + "verify/confirm", headers=alice, json={"code": code}).status_code == 200
    assert get(http, alice, AUTH + "me")["email_verified"] is True
    assert http.post(AUTH + "reset/request", json=address).json() == http.post(
        AUTH + "reset/request", json={"email": "missing@example.test"}).json()
    email, purpose, code = mailbox[-1]
    assert purpose == "reset"
    with engine.connect() as conn:
        assert all(code not in v and email not in v for v in conn.scalars(text("SELECT sealed FROM users")))
    payload = {**address, "code": code, "new_password": "A-different-8492"}
    assert http.post(AUTH + "reset/confirm", json=payload).status_code == 200
    assert http.post(AUTH + "reset/confirm", json=payload).status_code == 400
    assert http.get("/summary", headers=alice).status_code == 401
    assert http.get("/summary", headers=bob).status_code == 200
    assert http.post(AUTH + "refresh", json={"refresh_token": tokens["refresh_token"]}).status_code == 401
    assert http.post(AUTH + "login", json=original).status_code == 401
    login = http.post(AUTH + "login", json={**address, "password": payload["new_password"]})
    rotated = http.post(AUTH + "refresh", json={"refresh_token": login.json()["refresh_token"]}).json()
    assert get(http, {"Authorization": "Bearer " + rotated["access_token"]}, AUTH + "me")["email_verified"]


def test_code_expiration_attempts_and_throttle(ledger_api, mailbox, monkeypatch):
    from api import recovery
    http, _, alice, _, _ = ledger_api
    def send():
        return http.post(AUTH + "verify/request", headers=alice)
    def confirm(value):
        return http.post(AUTH + "verify/confirm", headers=alice, json={"code": value})
    assert send().status_code == 202
    first = mailbox[-1][2]
    for _ in range(5):
        assert confirm("incorrect").status_code == 400
    assert confirm(first).status_code == 400
    assert send().status_code == 202
    real = recovery.time.time()
    with monkeypatch.context() as patch:
        from types import SimpleNamespace
        patch.setattr(recovery, "time", SimpleNamespace(time=lambda: real + 601))
        assert confirm(mailbox[-1][2]).status_code == 400
    assert send().status_code == 202
    assert send().status_code == 429


def test_no_email_configuration_and_validation_privacy(ledger_api, monkeypatch):
    http, _, alice, _, _ = ledger_api
    monkeypatch.delenv("SMTP_HOST", raising=False)
    assert http.post(AUTH + "verify/request", headers=alice).status_code == 503
    bad = http.post(AUTH + "reset/confirm", json={"code": "secret-code", "new_password": "sensitive"})
    assert bad.status_code == 422 and "sensitive" not in bad.text and "secret-code" not in bad.text


def test_manual_budget_correction_and_user_boundary(ledger_api):
    http, _, alice, bob, model = ledger_api
    period = {"year": 2025, "month": 12}
    entry = dict(category="Food", amount="150.35", direction="expense", event_id="a"*64,
                 occurred_at="2025-12-31T23:59:00-07:00")
    def save(**changes):
        return http.post("/transactions/manual", headers=alice, json={**entry, **changes})
    first = save().json()
    assert save().json()["duplicate"] and first["amount"] == 150.35
    assert save(direction="income").status_code == 409
    assert save(amount="12.345").status_code == 422
    assert save(event_id="b"*64, direction="income", category="Salary", amount="500").status_code == 200
    model.predict.assert_not_called()
    assert get(http, alice, "/insights/monthly", **period)["net_cash_flow"] == 349.65
    for amount, remaining in (("200.35", 50), ("130", -20.35)):
        assert http.post("/budget/set", headers=alice, json={**period, "category":"Food","amount":amount}).status_code == 200
        assert get(http, alice, "/budget/status", **period)["budgets"][0]["remaining"] == remaining
    assert get(http, bob, "/budget/status", **period)["budgets"] == []
    url = f"/transactions/{first['id']}/category"
    for user, status in ((bob, 404), (alice, 200), (alice, 200)):
        assert http.post(url, headers=user, json={"category": "Dining"}).status_code == status
    assert get(http, alice, "/summary")["category_summary"] == {"Dining":150.35}
    assert get(http, alice, "/budget/status", **period)["budgets"][0]["spent"] == 0
    assert http.post("/budget/reset", headers=alice, params={**period, "category":"Food"}).status_code == 200
    assert get(http, alice, "/budget/status", **period)["budgets"] == []
    assert http.get("/budget/status", headers=alice, params={**period, "month":13}).status_code == 422
