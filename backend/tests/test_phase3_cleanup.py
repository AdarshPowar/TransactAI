"""Regressions for delayed Android inbox imports and payee extraction."""
from datetime import datetime

import pytest

from backend.core.preprocessor import extract_recipient
from backend.tests.test_phase3_ledger import get, ledger_api, post


@pytest.mark.parametrize("message, expected", [
    ("A/c XX1234 debited by Rs 350.25 at Swiggy. UPI Ref No 630000000001. Avl Bal Rs 65000.00", "Swiggy"),
    ("Paid INR 149.75 at Zomato. UTR 630000000003", "Zomato"),
    ("Rs 25.10 credited as refund from Swiggy. UTR 630000000001", "Swiggy"),
    ("Card used at 09:35 at Blue Tokai Coffee on 04/08/25", "Blue Tokai Coffee"),
    ("Paid Rs 25 to Corner Store via UPI Ref: 345678910123", "Corner Store"),
    ("INR 50 debited to A/c XX2323. UPI Ref No 234567891234", "Unknown"),
    ("UPI Ref No: 987654321123. Paid Rs 500 to 9988776655", "Unknown"),
    ("Paid Rs 150 to cafe@okbank. UTR 630000000011", "cafe@okbank"),
    ("Salary INR 40000 credited to account XX9876", "You"),
])
def test_extract_named_recipient(message, expected):
    assert extract_recipient(message) == expected


def test_delayed_import_uses_local_month_and_original_time(ledger_api):
    http, _, alice, bob, _ = ledger_api
    sms = "Paid INR 350.25 at Swiggy. UTR 630000000001"
    original = "2025-03-01T00:02:03.123+05:30"
    first = post(http, alice, sms, sms_received_at=original)
    assert first["receiver"] == "Swiggy"
    retry = post(http, alice, sms, sms_received_at="2025-04-01T00:00:00Z")
    assert retry["duplicate"] and retry["id"] == first["id"]
    rows = get(http, alice, "/transactions")["results"]
    assert len(rows) == 1
    assert datetime.fromisoformat(rows[0]["timestamp"]) == datetime(2025, 3, 1, 0, 2, 3, 123000)
    assert get(http, alice, "/insights/daily", on_date="2025-03-01")["total_spent"] == 350.25
    for month, expected in [(2, 0), (3, 350.25), (4, 0)]:
        actual = get(http, alice, "/insights/monthly", year=2025, month=month)
        assert actual["total_spent"] == expected
    assert get(http, bob, "/transactions")["count"] == 0


def test_manual_sms_preserves_date_and_payee(ledger_api):
    http, _, alice, bob, _ = ledger_api
    for ref, receiver, expected in [(1, "Unknown", "Zomato"), (2, "My cafe", "My cafe")]:
        response = http.post("/manual-category", headers=bob, json={
            "message": f"Paid INR 149.75 at Zomato. UTR 63000000000{ref}",
            "category": "Food", "receiver": receiver,
            "sms_received_at": "2025-03-31T23:59:59-07:00",
        })
        assert response.status_code == 200, response.text
        assert response.json()["receiver"] == expected
    assert get(http, bob, "/insights/daily", on_date="2025-03-31")["total_spent"] == 299.50
    assert get(http, alice, "/transactions")["count"] == 0


def test_invalid_dates_rejected_before_writes(ledger_api):
    http, _, alice, _, model = ledger_api
    for value in ("yesterday", "2025-02-30T00:00:00Z", "2025-03-01T12:00:00",
                  "2099-01-01T00:00:00Z", "1970-01-01T00:00:00Z", 12345):
        sms = "Paid INR 100 at Store"
        for path, fields in [("/classify", {"sms_text": sms}),
                             ("/manual-category", {"message": sms, "category": "Food"})]:
            result = http.post(path, headers=alice, json={**fields, "sms_received_at": value})
            assert result.status_code == 422, result.text
    assert get(http, alice, "/transactions")["count"] == 0
    model.predict.assert_not_called()
