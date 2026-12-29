"""Explicit equivalents across the legacy category list and trained model labels."""
from collections.abc import Collection

AUTO_SAVE_CONFIDENCE = 0.60


# Fuel, Grocery, UPI_Transfer, Fund Transfer and Cashback have no single
# counterpart in the 22-class model. Never guess a neighbouring class.
_EQUIVALENTS = {
    "ATM Withdrawal": "atm_cash",
    "Bills": "bill_payment",
    "EMI": "emi_loan",
    "Medical": "healthcare",
    "Transport": "travel",
}


def model_label(label: str, available: Collection[str]) -> str | None:
    if label in available:
        return label
    candidate = _EQUIVALENTS.get(label, label.casefold())
    return candidate if candidate in available else None
