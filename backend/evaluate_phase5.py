"""Measure the hybrid classifier without accessing user data or a database."""
import argparse
from collections import Counter
import csv
import json
from pathlib import Path
import re

from core.inference import TransactionClassifier
from core.ledger import extract_amount, transaction_type
from train_merchants import LABELS, PAYMENT, ROOT

CASES = Path(__file__).parent / "tests/fixtures/phase5_sms.json"
# Take all eligible examples of two other payment templates. The names can be
# shared with the training rows. This is a template test, not a new-payee test.
OTHER_PAYMENT = re.compile(r"^(?:₹[\d,.]+ sent to |UPI payment of ₹[\d,.]+ to )", re.I)


def additional_cases():
    with (ROOT / "data/synthetic_training_data.csv").open(encoding="utf-8-sig") as source:
        for row in csv.DictReader(source):
            message = row["Description"]
            category = LABELS.get(row["Category"])
            if (category and OTHER_PAYMENT.match(message) and transaction_type(message) == "expense"
                    and extract_amount(message) is not None):
                if PAYMENT.match(message):
                    raise ValueError("Evaluation and training templates overlap")
                yield category, message


def evaluate(additional=False, baseline=False):
    cases = list(additional_cases()) if additional else json.loads(CASES.read_text(encoding="utf-8"))
    predictor = TransactionClassifier()
    if predictor.classifier.model is None or not cases:
        raise RuntimeError("The saved model and evaluation cases are required")
    # Match the Docker image, which has no optional sentence embeddings.
    predictor.classifier.use_sentence_fallback = False
    right, totals = Counter(), Counter()
    for start in range(0, len(cases), 32):
        batch = cases[start:start + 32]
        messages = [msg for _, msg in batch]
        if baseline:
            results = [dict(category=label, strategy=meta.get("strategy", "ML"))
                       for label, _, meta in predictor.classifier.predict_batch(messages)]
        else:
            results = predictor.predict_batch(messages)
        for i, ((expected, _), result) in enumerate(zip(batch, results, strict=True), start + 1):
            category = result["category"].lower()
            hit = expected == {"travel": "transport"}.get(category, category)
            right[expected] += int(hit)
            totals[expected] += 1
            if not additional:
                print(i, expected, category, result["strategy"], "OK" if hit else "MISS")
    for name in sorted(totals):
        print(f"{name} {right[name]}/{totals[name]}")
    correct = sum(right.values())
    print(f"Correct {correct}/{len(cases)} ({correct / len(cases):.1%})")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", action="store_true", help="Bypass the learned payee layer")
    parser.add_argument("--additional", action="store_true", help="Evaluate other synthetic templates")
    evaluate(**vars(parser.parse_args()))
