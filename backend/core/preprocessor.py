import re
from typing import List, Optional

if __package__:
    from .ledger import extract_amount
else:  # Allow the standalone self-test below.
    from ledger import extract_amount


# ============================================================
# 2. MERCHANT CLEANUP
# ============================================================

# A merchant may follow the verb directly or follow the amount.
_PAYEE = re.compile(
    r"(?=\b(?:at|to|towards|purchased? from|bought from|merchant\s*[:=-]?)"
    r"\s+([^\n,;|()]{1,120}))", re.I,
)
_END_PAYEE = re.compile(
    r"\.(?:\s|$)|\s+[-–]\s+|(?:\s+|/)(?:via|using|on|for|with|through|from|"
    r"by|txn|transaction|upi|utr|rrn|ref(?:erence)?|avl|avail(?:able)?|avbl|bal(?:ance)?|"
    r"at|date|time|credited|debited|and|a/c|card|account|inr|rs|successful(?:ly)?|"
    r"bank ref(?:erence)?|of(?=\s*(?:₹|inr|rs\.?)\s*\d))\b|\s+₹", re.I,
)
_NOT_PAYEE = re.compile(
    r"^(?:a/c|ac|acct|account|bank account|card|atm|your|our|my|you|self|"
    r"upi|ref|utr|rs|inr|pay|receive|transfer|verify|block|report|call|contact|"
    r"avoid|cancel|dispute|stop|click|visit|https?|xx+\d*)\b", re.I,
)
_UPI_ADDRESS = re.compile(r"[\w.-]+@[\w.-]+")


def _merchant(fragment: str) -> str | None:
    value = _END_PAYEE.split(fragment, maxsplit=1)[0].strip(" .:/-")
    value = " ".join(value.split())
    if not value or _NOT_PAYEE.match(value) or len(value) > 80:
        return None
    if _UPI_ADDRESS.fullmatch(value):
        return value
    if not any(c.isalpha() for c in value) or re.search(r"\d{6,}|^\d{1,2}:\d{2}", value):
        return None
    return value


def extract_recipient(text: str) -> str:
    """Extract a named counterparty without treating account or reference digits as a name."""
    message = " ".join(text.split())
    if re.search(r"\b(?:refund(?:ed)?|reversal|chargeback)\b", message, re.I):
        source = re.search(r"\bfrom\s+([^,;|()]{1,120})", message, re.I)
        return (_merchant(source[1]) if source else None) or "You"
    if (re.search(r"\b(?:credited|received|deposited|reversed|deposit)\b", message, re.I)
            and not re.search(r"\b(?:debited|paid|sent|spent)\b", message, re.I)):
        return "You"

    # Search each cue independently so an earlier time or account can't hide a later payee.
    for match in _PAYEE.finditer(message):
        if name := _merchant(match[1]):
            return name
    address = _UPI_ADDRESS.search(message)
    return address[0].rstrip(".") if address else "Unknown"


# ============================================================
# 4. SEMANTIC CATEGORY BOOSTING (HUGE ML ACCURACY IMPROVEMENT)
# ============================================================

CATEGORY_HINTS = {
    "shopping": ["amazon", "flipkart", "myntra", "ajio", "meesho", "shop", "firstcry", "shopping", "purchase", "buy"],
    "food": ["swiggy", "zomato", "restaurant", "pizza", "burger", "kfc", "mcd", "mcdonalds", "food", "order"],
    "fuel": ["petrol", "fuel", "diesel", "hpcl", "bpcl", "indianoil", "ioc"],
    "grocery": ["bigbasket", "dmart", "grocery", "mart", "grofers", "grocery"],
    "bills": ["electricity", "water", "recharge", "postpaid", "bill", "mobile"],
    "subscription": ["prime", "netflix", "spotify", "membership", "renew", "subscription"],
    "transport": ["uber", "ola", "auto", "cab", "metro", "train", "taxi", "ride"],
    "salary": ["salary", "payout", "credited"],
}


def semantic_boost(t: str) -> str:
    """Adds semantic tokens to improve ML accuracy."""
    boost = []
    for cat, words in CATEGORY_HINTS.items():
        if any(w in t for w in words):
            boost.append(cat)
    return " ".join(boost)


# ============================================================
# 5. CORE MODEL CLEANING — BANKING GRADE
# ============================================================

# Remove longer tokens before their prefixes (gpay before gp).
NOISE = (
    "google", "gpay", "upi", "phonepe", "paytm",
    "using", "via", "transaction", "ref", "gp",
    "debited", "credited"
)

def clean_text_for_model(text: str) -> str:
    t = text.lower()

    # Remove special chars
    t = re.sub(r"[^a-z0-9 ]", " ", t)

    # Remove noise tokens
    for n in NOISE:
        t = t.replace(n, "")

    # Collapse spacing
    t = re.sub(r"\s+", " ", t).strip()

    # Add semantic category hints
    boost = semantic_boost(t)
    if boost:
        t = f"{t} {boost}"

    return t


# ============================================================
# 6. MAIN PREPROCESSOR CLASS
# ============================================================

class TransactionPreprocessor:
    def clean(self, text: str) -> str:
        return clean_text_for_model(text)

    def clean_text(self, text: str) -> str:
        return clean_text_for_model(text)

    def clean_batch(self, texts: List[str], max_workers: Optional[int] = None):
        """
        Clean a batch of texts. Supports optional max_workers for parallel processing.
        If max_workers is None or <= 1, processes sequentially.
        """
        if max_workers is None or max_workers <= 1:
            return [clean_text_for_model(t) for t in texts]

        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=max_workers) as ex:
            return list(ex.map(clean_text_for_model, texts))


# ============================================================
# 7. SELF-TEST
# ============================================================

if __name__ == "__main__":
    samples = [
        "Rs 4000 paid to Amazon via GPay",
        "₹850 paid at McDonald's using Google Pay",
        "Sent ₹500 to Rahul Sharma via UPI",
        "Rs 2500 bought from Flipkart using PhonePe",
        "Payment of ₹1299 made to Netflix",
        "₹399 credited to your account from Bank",
    ]

    for s in samples:
        print("\n---")
        print("RAW:", s)
        print("AMOUNT:", extract_amount(s))
        print("RECIPIENT:", extract_recipient(s))
        print("CLEAN:", clean_text_for_model(s))
