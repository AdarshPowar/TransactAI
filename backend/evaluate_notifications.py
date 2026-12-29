"""Offline check of the packaged hybrid classifier on the legacy workbook test split.

Run with python backend/evaluate_notifications.py. No training, writes or network
access. This diagnostic cannot prove generalization to unfamiliar merchants.
"""
from collections import Counter

from core.inference import TransactionClassifier
from core.labels import AUTO_SAVE_CONFIDENCE
from core.ledger import parse_notification
from evaluate_current_model import load_dataset, split_dataset
from train_merchants import LABELS


def expected_categories(label):
    # The workbook merges both directions. Score just the category family
    # here. The HTTP regression tests check direction and amount separately.
    if label == "UPI_Transfer":
        return {"upi_received", "upi_payment"}
    if label == "Transport":
        return {"transport", "travel"}
    if label in {"Refund", "Salary"}:
        return {label.lower()}
    return {LABELS[label]}


def evaluate():
    _, _, sample = split_dataset(load_dataset())
    classifier = TransactionClassifier()
    if classifier.classifier.model is None:
        raise RuntimeError("A complete saved model is required")
    classifier.classifier.use_sentence_fallback = False
    counts = Counter()
    correct = Counter()
    automatically_saved = 0
    strategies = Counter()
    errors = Counter()
    for start in range(0, len(sample), 32):
        batch = sample.iloc[start:start + 32]
        messages = list(batch.Description)
        results = classifier.predict_batch(messages)
        for label, message, result in zip(batch.Category, messages, results, strict=True):
            posting = parse_notification(message)
            counts[label] += 1
            strategies[result["strategy"]] += 1
            if (posting.kind in {"unknown", "ignored"} or posting.amount is None
                    or result["confidence"] < AUTO_SAVE_CONFIDENCE):
                errors[label, "review or ignored"] += 1
                continue
            automatically_saved += 1
            if result["category"] in expected_categories(label):
                correct[label] += 1
            else:
                errors[label, result["category"]] += 1
    for label in sorted(counts):
        print(f"{label} {correct[label]}/{counts[label]}")
    print("Strategies", dict(strategies))
    print("Most common misses by expected and predicted label", errors.most_common(12))
    total = len(sample)
    right = sum(correct.values())
    print(f"Eligible for automatic save {automatically_saved}/{total}")
    print(f"Correct automatic categories {right}/{total} ({right/total:.2%})")
    if automatically_saved:
        print(f"Accuracy among eligible postings {right/automatically_saved:.2%}")


if __name__ == "__main__":
    evaluate()
