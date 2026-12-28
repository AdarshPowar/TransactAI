"""Synthetic release cases. Never run the API fixture against a configured database."""
import pytest
from sqlalchemy import text

from backend.tests.test_phase3_ledger import get, ledger_api, post

pytestmark = pytest.mark.usefixtures("postgres_cluster")


def test_complete_history_and_local_month_totals(ledger_api):
    http, _, alice, bob, _ = ledger_api
    expected = set()
    for i in range(36):
        when = "2025-10-31T23:59:59+05:30" if i < 5 else "2025-11-01T00:00:00+05:30"
        expected.add(post(http, alice, "Paid INR 10 at Swiggy",
                          event_id=f"payment-{i}", sms_received_at=when)["id"])
    first = get(http, alice, "/transactions", limit=30)
    assert first["count"] == 30 and first["available_months"] == ["2025-11", "2025-10"]
    assert first["next_cursor"] == first["results"][-1]["id"]
    assert get(http, alice, "/summary")["total_spent"] == 360
    for month, count in ((10, 5), (11, 31)):
        period = dict(year=2025, month=month)
        data = get(http, alice, "/insights/monthly", **period)
        assert data["total_spent"] == count * 10 and data["total_transactions"] == count
        assert data["highest_spending_category"] == "Food"
        items = get(http, alice, "/transactions", **period, limit=30)
        assert items["count"] == min(30, count)
        assert items["available_months"] == first["available_months"]
        assert all(row["timestamp"].startswith(f"2025-{month}-") for row in items["results"])
        if month == 11:
            last = get(http, alice, "/transactions", **period, after=items["next_cursor"])
            assert last["count"] == 1 and not last["next_cursor"]
        assert get(http, bob, "/insights/monthly", **period)["total_transactions"] == 0
    assert not get(http, bob, "/transactions")["available_months"]
    assert http.get("/transactions", headers=bob, params={"after": first["next_cursor"]}).status_code == 422
    # A new payment arriving between requests must not displace a tied row.
    post(http, alice, "Paid INR 45", event_id="later", sms_received_at="2025-11-02T12:00:00Z")
    rest = get(http, alice, "/transactions", limit=30, after=first["next_cursor"])
    assert rest["count"] == 6 and rest["next_cursor"] is None
    assert {row["id"] for row in first["results"] + rest["results"]} == expected
    asc = get(http, alice, "/transactions", limit=5, sort="asc")
    assert all(row["timestamp"].startswith("2025-10") for row in asc["results"])
    assert get(http, alice, "/transactions", sort="asc", after=asc["next_cursor"])["count"] == 32


def test_month_boundaries_credits_refunds_and_bad_filters(ledger_api):
    http, _, alice, _, _ = ledger_api
    for event, date, message in (
        ("expense", "2025-12-31T23:59:59-07:00", "Paid INR 150.25 at Swiggy"),
        ("salary", "2026-01-01T00:00:00+05:30", "Salary INR 10,000 credited"),
        ("refund", "2026-01-01T00:00:00+05:30", "Refund INR 10.25 credited"),
    ):
        post(http, alice, message, event_id=event, sms_received_at=date)
    dec = get(http, alice, "/insights/monthly", year=2025, month=12)
    jan = get(http, alice, "/insights/monthly", year=2026, month=1)
    assert dec["total_spent"] == 150.25 and dec["net_cash_flow"] == -150.25
    assert jan["total_spent"] == 0 and jan["total_income"] == 10000
    assert jan["total_refunds"] == 10.25 and jan["net_cash_flow"] == 10010.25
    assert jan["highest_spending_category"] is None
    assert get(http, alice, "/transactions", year=2026, month=1)["count"] == 2
    for params in ({"year": 2026}, {"month": 1}, {"month": 13, "year": 2026},
                   {"after": "broken"}, {"limit": 201}, {"offset": -1}):
        assert http.get("/transactions", headers=alice, params=params).status_code == 422
    for m in (0, 13):
        assert http.get("/insights/monthly", headers=alice, params={"month": m}).status_code == 400


def test_distinct_purchases_retries_and_correction(ledger_api):
    http, engine, alice, bob, _ = ledger_api
    msg = "Paid INR 150 at Swiggy"
    a, b = "a" * 64, "b" * 64
    first = post(http, alice, msg, event_id=a)
    assert post(http, alice, msg, event_id=a)["duplicate"]
    assert get(http, alice, "/summary")["total_spent"] == 150
    second = post(http, alice, msg, event_id=b)
    assert first["id"] != second["id"]
    for _ in range(2):
        response = http.post("/manual-category", headers=alice, json={
            "message": msg, "category": "Dining", "amount": 150, "event_id": a,
        })
        assert response.status_code == 200 and response.json()["id"] == first["id"]
    summary = get(http, alice, "/summary")
    assert summary["total_spent"] == 300 and summary["category_summary"] == {"Dining": 150, "Food": 150}
    assert post(http, alice, msg, event_id=b)["category"] == "Food"
    assert post(http, bob, msg, event_id=a)["id"] != first["id"]
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM feedback WHERE transaction_id IS NOT NULL")) == 1


def test_completed_sms_footers_and_rejections(ledger_api):
    http, _, alice, _, _ = ledger_api
    for i, sms in enumerate((
        "A/c XX1234 debited INR 150 at Swiggy. Avl Bal INR 900. Never share your PIN.",
        "Your card was charged INR 150 at Swiggy. Payment due date is 15 Jan.",
        "A/c XX1234 debited INR 150 at Amazon. Never share OTP.",
    )):
        saved = post(http, alice, sms, event_id=f"row-{i}")
        assert saved["amount"] == 150 and saved["transaction_type"] == "expense"
        assert post(http, alice, sms, event_id=f"row-{i}")["duplicate"]
    for sms in (
        "OTP 654321 to pay INR 200. Never share OTP.",
        "OTP654321 for INR 150 paid via UPI. Never share OTP.",
        "Your card was not charged INR 150 at Swiggy. Never share OTP.",
        "Payment of INR 200 failed. Never share your PIN.",
        "Paid INR 150 pending. Payment due date is 15 Jan.",
        "Paid INR 150. Never share OTP 123456.",
        "INR 150 payment due date is 15 Jan.",
    ):
        assert post(http, alice, sms)["status"] == "ignored"
    assert get(http, alice, "/summary")["total_spent"] == 450
