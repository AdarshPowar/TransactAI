"""Conservative merchant evidence for the deployed hybrid classifier."""
from functools import lru_cache
import json
from pathlib import Path
import re
import unicodedata

from .ledger import transaction_type
from .preprocessor import extract_recipient


def normalize_name(name):
    return " ".join(unicodedata.normalize("NFKC", name).casefold().split())


@lru_cache(maxsize=1)
def _counts():
    return json.loads(Path(__file__).with_name("merchant_counts.json").read_text(encoding="utf-8"))


_RIDE = re.compile(r"(uber|ola|rapido)(?:[ *.-]+(?:india|trip|rides?|cabs?|auto|taxi|bv|mobility|pvt|ltd))*")


def safe_merchant(name):
    """Only return a catalog label. Never retain an arbitrary SMS fragment."""
    key = normalize_name(name or "")
    if key in _counts() or key in {"uber eats", "ubereats", "uber *eats", "uber eats india"}:
        return name.strip()
    ride = _RIDE.fullmatch(key)
    return ride[1].title() if ride else "Unknown"


def merchant_prediction(message):
    """Require a named merchant, repeated label support and a posted debit."""
    if transaction_type(message) != "expense":
        return None
    name = normalize_name(extract_recipient(message))
    if name in {"uber eats", "ubereats", "uber *eats", "uber eats india"}:
        return {"category": "food", "confidence": 0.96, "strategy": "MERCHANT_RULE", "ml_prob": None}
    ride = _RIDE.fullmatch(name)
    if ride:
        name = ride[1]
    # No substring, fuzzy or bare VPA match. Common words and ambiguous
    # billers must go to the text model rather than override its decision.
    if name in {"best", "vi", "more", "metro", "freshmenu", "subway", "meds", "reliance", "zoom", "notion"}:
        return None
    counts = _counts().get(name)
    if not counts:
        return None
    category = max(counts, key=counts.get)
    support, total = counts[category], sum(counts.values())
    # Add-one smoothing for the most frequent class versus the rest.
    score = (support + 1) / (total + 2)
    if support < 7 or score < 0.88:
        return None
    return {"category": category, "confidence": round(score, 4),
            "strategy": "MERCHANT_FREQUENCY", "ml_prob": None,
            "metadata": {"support": support, "observations": total}}


def rank_with_merchant(message, predictions, k):
    evidence = merchant_prediction(message)
    if not evidence:
        return predictions[:k]
    label = evidence["category"]
    first = {"category": label, "confidence": evidence["confidence"]}
    rest = [p for p in predictions if p["category"] != label]
    # Distribute the residual mass among the other candidates.
    mass = sum(p["confidence"] for p in rest) or 1
    return ([first] + [dict(p, confidence=(1 - first["confidence"]) * p["confidence"] / mass)
                       for p in rest])[:k]
