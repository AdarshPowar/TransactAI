"""Fit a small supervised categorical model from completed synthetic payments."""
from collections import Counter, defaultdict
import csv
import json
from pathlib import Path
import re

from core.ledger import transaction_type
from core.merchants import normalize_name

ROOT = Path(__file__).parent
# Only the anchored purchase templates have a trustworthy merchant label.
PAYMENT = re.compile(r"^(?:paid ₹[\d,.]+|₹[\d,.]+ paid successfully) to ([^.\n]+?)(?:\.|$)", re.I)
LABELS = {"Transport": "transport", "Food": "food", "Shopping": "shopping",
          "Medical": "healthcare", "Subscription": "subscription", "Bills": "bill_payment",
          "Fuel": "fuel", "Grocery": "grocery"}


def fit():
    counts = defaultdict(Counter)
    with (ROOT / "data/synthetic_training_data.csv").open(encoding="utf-8-sig") as source:
        for row in csv.DictReader(source):
            message = row["Description"]
            match = PAYMENT.match(message)
            category = LABELS.get(row["Category"])
            if not match or not category or transaction_type(message) != "expense":
                continue
            name = normalize_name(match[1])
            if name and len(name) <= 50 and not re.search(r"\d{5}|@|failed|pending|refund", name):
                counts[name][category] += 1
    output = ROOT / "core/merchant_counts.json"
    output.write_text(json.dumps(counts, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"Learned {len(counts)} payees from {sum(sum(c.values()) for c in counts.values())} completed payments")


if __name__ == "__main__":
    fit()
