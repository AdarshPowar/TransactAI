"""Guard the merchant layer separately from the model's synthetic accuracy check."""
import pytest

from backend.core.merchants import merchant_prediction, rank_with_merchant


@pytest.mark.parametrize("name,category", [
    ("Uber", "transport"),
    ("UBER INDIA PVT LTD", "transport"),
    ("Uber *Trip", "transport"),
    ("Uber BV", "transport"),
    ("Ola Cabs", "transport"),
    ("Rapido Auto", "transport"),
    ("Uber Eats", "food"),
    ("UBEREATS", "food"),
    ("Swiggy", "food"),
])
def test_posted_debit(name, category):
    result = merchant_prediction(f"INR 125.00 debited at {name} via UPI. Avl Bal INR 3100")
    assert result["category"] == category
    assert 0.88 <= result["confidence"] < 1


@pytest.mark.parametrize("message", [
    "INR 179 credited as a refund from Uber",
    "INR 179 credited to Uber",
    "Salary from Uber credited INR 50,000",
    "Payment of Rs 200 to Uber failed",
    "OTP for payment of Rs 200 to Uber is 123456",
    "Paid INR 80 to Cola",
    "Paid INR 80 to Huberman",
    "Paid INR 80 to Uber Electronics",
    "Paid INR 80 to uber@example",
    "Paid INR 80 to Metro",
    "Paid INR 80 to Alex for an Uber trip",
])
def test_no_merchant_override(message):
    assert merchant_prediction(message) is None


def test_top_k_promotes_once_without_changing_original():
    original = [{"category": "shopping", "confidence": 0.7},
                {"category": "transport", "confidence": 0.2},
                {"category": "food", "confidence": 0.1}]
    ranked = rank_with_merchant("Rs 55 spent at Uber", original, 3)
    assert [x["category"] for x in ranked] == ["transport", "shopping", "food"]
    assert sum(x["confidence"] for x in ranked) == pytest.approx(1)
    assert rank_with_merchant("INR 55 credited from Uber", original, 1) == original[:1]
    assert original[0]["confidence"] == 0.7


def test_mixed_batch_keeps_clean_text_and_result_order():
    from backend.core.inference import TransactionClassifier

    class Predictor:
        model = tokenizer = object()

        def predict_batch(self, messages, cleaned):
            assert messages == ["Paid Rs 10 at Unseen Place"]
            assert cleaned == ["unknown"]
            return [("other", 0.6, {"strategy": "ML"})]

    wrapper = object.__new__(TransactionClassifier)
    wrapper.classifier = Predictor()
    results = wrapper.predict_batch(
        ["Paid Rs 70 at Uber", "Paid Rs 10 at Unseen Place", "Paid Rs 75 at Uber Eats"],
        ["ride", "unknown", "meal"],
    )
    assert [r["category"] for r in results] == ["transport", "other", "food"]


def test_fallback_agrees_on_uber_labels():
    from types import SimpleNamespace
    from backend.core.inference import TransactionClassifier

    wrapper = object.__new__(TransactionClassifier)
    wrapper.classifier = SimpleNamespace(model=None, tokenizer=None)
    sms = ["Paid Rs 75 to Uber", "Paid Rs 60 at Uber Eats"]
    assert [wrapper.predict(msg)["category"] for msg in sms] == ["transport", "food"]
    assert wrapper.predict_batch(sms) == [wrapper.predict(msg) for msg in sms]
    with pytest.raises(ValueError, match="length"):
        wrapper.predict_batch(sms, ["one"])
