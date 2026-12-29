"""Synthetic processing tests. No device, network model download or personal SMS."""
from decimal import Decimal
from unittest.mock import patch

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.core.labels import model_label
from backend.core.ledger import extract_amount, parse_notification, transaction_type
from backend.core.merchants import merchant_prediction
from backend.core.rules import RuleEngine
from backend.tests.test_phase3_ledger import get, ledger_api, post


@pytest.mark.parametrize("message,kind,amount", [
    ("Debit alert\nINR 1,24,520.45 at Zomato. Avl bal INR 1,25,000", "expense", "124520.45"),
    ("UPI transaction successful: INR 120.00 to Zomato", "expense", "120"),
    ("UPI/DR/234567891234 INR 250.50 at Shop", "expense", "250.50"),
    ("UPI/CR/234567891234 ₹255.25 from Person", "income", "255.25"),
    ("Credit alert\nRs.14,200.05 to account XX3014. Balance INR 15,200", "income", "14200.05"),
    ("Mobile recharge of Rs 249 successful for mobile XX7821", "expense", "249"),
    ("NEFT transfer of INR 5800 to A/c XX4717 successful.", "expense", "5800"),
    ("UPI transfer of Rs 980 to Alex. Ref 990215000123", "expense", "980"),
    ("Payment successful\n₹320.50 paid to Uber via UPI. UTR 123456789012", "expense", "320.50"),
    ("Card charged 142.65 at Store. Never share your OTP.", "expense", "142.65"),
    ("Refund of Rs 149 credited from Amazon. Balance INR 900", "refund", "149"),
])
def test_posted_notifications(message, kind, amount):
    decision = parse_notification(message)
    assert decision.kind == transaction_type(message) == kind
    assert decision.amount == extract_amount(message) == Decimal(amount)


@pytest.mark.parametrize("message", [
    "Refund has been initiated for ₹375",
    "Your refund of INR 299 will be credited soon",
    "Payment of ₹500 is in progress",
    "A refund of ₹550 has been initiated",
    "Alex requested ₹500 to be paid via UPI",
    "You received a payment request for ₹40",
    "Verification code 123456 for payment of INR 75",
    "Payment to Zomato for ₹250 was not completed",
    "UPI payment of ₹250 timed out",
    "Transaction failure: INR 255 debited",
    "Payment successful\nYour one-time code for payment of INR 300 is 123456",
    "Payment of Rs 310 awaiting approval",
    "Unable to transfer ₹510 to account",
    "Your payment of ₹540 is on hold",
])
def test_incomplete_alerts_are_never_payments_even_if_manually_labeled(message):
    decision = parse_notification(message, "Food")
    assert decision.kind == transaction_type(message) == "ignored"
    assert decision.amount is extract_amount(message) is None
    assert merchant_prediction(message) is None


@pytest.mark.parametrize("message", [
    "Paid 500 USD to Cafe",
    "Paid AED 500 at Store",
    "INR 200 debited, INR 300 credited",
    "Credit alert: account 2345. Avail balance INR 2000.00",
])
def test_do_not_use_a_foreign_amount_balance_or_ambiguous_value(message):
    assert parse_notification(message).amount is None


@pytest.mark.parametrize("message,expected", [
    ("UPI payment of ₹1,000 to Swiggy successful. UPI Ref: 555555121212", "food"),
    ("Your UPI payment to Swiggy of ₹259.99 was successful", "food"),
    ("₹259.99 paid to Swiggy\nBank reference number: 903456789011", "food"),
    ("Payment successful\nPaid to Uber\n₹225.00\nUPI transaction ID: 222300004455", "transport"),
    ("Paid Rs 420.05 to IndianOil via UPI", "fuel"),
    ("Paid Rs 560 to Dominos via UPI", "food"),
])
def test_notice_format_preserves_merchant_evidence(message, expected):
    assert merchant_prediction(message)["category"] == expected


def test_rules_only_promote_compatible_labels():
    labels = {"healthcare", "shopping", "bill_payment", "travel", "refund", "atm_cash"}
    engine = RuleEngine()
    assert model_label("Medical", labels) == "healthcare"
    assert model_label("Grocery", labels) is None
    assert model_label("Food", {"Food", "food"}) == "Food"
    assert model_label("UPI_Transfer", labels) is None
    assert engine.for_model("Paid Rs 500 at hospital pharmacy for medical bill", "", labels).category == "healthcare"
    assert engine.for_model("Paid Rs 500 for diesel at petrol pump", "", labels) is None
    assert engine.for_model("Salary credited from Amazon shopping store", "", labels) is None
    assert engine.for_model("Refund of INR 800 credited from Amazon shopping store", "", labels).category == "refund"
    assert engine.for_model("Paid Rs 55 at Shop", "amazon shopping store", labels) is None


def test_alert_validation_review_and_logs(ledger_api, caplog):
    http, _, alice, _, model = ledger_api
    for payload in [
        {"notification_text": [], "notification_title": "Paid Rs 55"},
        {"notification_text": " ", "notification_title": "Paid Rs 55"},
        {"notification_text": "Rs 55", "notification_title": 123},
    ]:
        assert http.post("/classify", headers=alice, json=payload).status_code == 422
    for title in ["Payment failed", "OTP 123456", "Payment pending"]:
        result = http.post("/classify", headers=alice, json={
            "notification_title": title, "notification_text": "Paid ₹500 at Swiggy",
        })
        assert result.json()["status"] == "ignored"
    assert post(http, alice, "Paid ₹100 and ₹200 to store")["status"] == "needs_review"
    model.predict.assert_not_called()
    for bad in [{"confidence": float("nan")}, {"confidence": 1.3, "category": "food"},
                {"confidence": 1}, {"category": "OTP 123456", "confidence": 0.9}]:
        model.predict.return_value = bad
        assert post(http, alice, "Paid ₹100 to Swiggy")["status"] == "low_confidence"
    model.predict.side_effect = RuntimeError("PRIVATE_MARKER_908133")
    response = post(http, alice, "Paid ₹100 to PRIVATE_MARKER_908133")
    assert response["status"] == "low_confidence"
    assert "PRIVATE_MARKER_908133" not in caplog.text + str(response)
    assert get(http, alice, "/transactions")["count"] == 0


def test_two_owners_with_packaged_classifier_and_sealed_ledger(ledger_api, monkeypatch):
    from api.ledger import WITHHELD, training_records
    from api.models import Transaction
    from api.vault import open_record
    from core.inference import TransactionClassifier

    http, engine, alice, bob, _ = ledger_api
    classifier = TransactionClassifier()
    assert classifier.classifier.model is not None
    # The production CPU image has DistilBERT and no optional sentence encoder.
    classifier.classifier.use_sentence_fallback = False
    monkeypatch.setattr(http.app.state, "classifier", classifier)
    assert http.get("/ready").status_code == 200
    alert = {
        "notification_title": "Payment successful",
        "notification_text": "₹320.50 paid to Uber via UPI. UTR 123456789012. Avl Bal ₹1500",
        "event_id": "bank-app-123", "sms_received_at": "2025-06-01T00:03:57+05:30",
    }
    assert http.post("/classify", json=alert).status_code == 401
    first = http.post("/classify", headers=alice, json=alert).json()
    assert (first["category"], first["merchant"], first["amount"]) == ("transport", "Uber", 320.50)
    assert first["duplicate"] is False
    with patch.object(classifier, "predict", side_effect=AssertionError) as spy:
        replay = post(http, alice, "A/c XX9876 debited INR 320.50 at Uber. UPI Ref 123456789012")
        assert replay["duplicate"] and replay["id"] == first["id"]
        spy.assert_not_called()
    other = http.post("/classify", headers=bob, json=alert).json()
    assert not other["duplicate"] and other["id"] != first["id"]
    assert http.post(f"/transactions/{first['id']}/category", headers=bob, json={"category": "Food"}).status_code == 404

    cases = [
        ("Salary of INR 8,500.00 credited to A/c XX1234. UTR 641220780103.", "salary", "income"),
        ("Refund of INR 15.25 credited from Uber. UTR 123456789012", "refund", "refund"),
        ("Paid INR 412.75 at Swiggy. UTR 210837004122", "food", "expense"),
        ("Paid Rs 100 to hospital pharmacy for medical bill", "healthcare", "expense"),
    ]
    predictions = classifier.predict_batch([m for m, _, _ in cases])
    assert {"ML", "RULE", "MERCHANT_FREQUENCY"} <= {p["strategy"] for p in predictions}
    for (message, label, kind), prediction in zip(cases, predictions, strict=True):
        saved = post(http, alice, message)
        assert saved["category"] == prediction["category"] == label
        assert saved["transaction_type"] == kind
    summary = get(http, alice, "/summary")
    assert (summary["total_income"], summary["total_spent"], summary["total_refunds"]) == (8500, 833.25, 15.25)
    assert summary["net_cash_flow"] == 7682
    assert get(http, bob, "/summary")["total_spent"] == 320.5
    assert get(http, alice, "/transactions", year=2025, month=6)["count"] == 1
    assert "123456789012" not in str(get(http, alice, "/transactions"))

    with engine.connect() as conn:
        rows = conn.execute(select(Transaction.__table__).where(Transaction.user_id.is_not(None))).mappings().all()
        assert len(rows) == 6
        for row in rows:
            assert row["sealed"].startswith("v1.")
            assert all(value not in str(row) for value in ("XX1234", "123456789012", "320.50", "Swiggy"))
            payload = open_record("transactions", row)
            assert (payload["raw_text"], payload["clean_text"]) == (WITHHELD, None)
        rides = [r for r in rows if open_record("transactions", r)["amount"] == Decimal("320.50")]
        assert len({r["dedup_key"] for r in rides}) == 2

    assert http.post(f"/transactions/{first['id']}/category", headers=alice, json={"category": "Taxi"}).status_code == 200
    with Session(engine) as session:
        assert all(row["Description"] != WITHHELD and row["Category"] != "Taxi"
                   for row in training_records(session))
