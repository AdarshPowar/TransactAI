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
_EATS = {"uber eats", "ubereats", "uber *eats", "uber eats india"}


@lru_cache(maxsize=1)
def _spelling_variants():
    # Only apostrophes and spaces may differ. Discard collisions and never
    # treat a longer descriptor, arbitrary suffix or VPA as the same payee.
    variants = {}
    for name in _counts():
        key = name.replace("'", "").replace(" ", "")
        if len(key) >= 6:
            variants[key] = None if key in variants else name
    return variants


def _catalog_name(name):
    key = normalize_name(name or "").replace("’", "'")
    if key in _counts() or key in _EATS:
        return key
    ride = _RIDE.fullmatch(key)
    if ride:
        return ride[1]
    return _spelling_variants().get(key.replace("'", "").replace(" ", ""))


def safe_merchant(name):
    """Only return a catalog label. Never retain an arbitrary SMS fragment."""
    key = _catalog_name(name)
    if not key:
        return "Unknown"
    if key == normalize_name(name):
        return name.strip()
    return key.title()


def merchant_prediction(message):
    """Require a named merchant, repeated label support and a posted debit."""
    if transaction_type(message) != "expense":
        return None
    name = _catalog_name(extract_recipient(message))
    if name in _EATS:
        return {"category": "food", "confidence": 0.96, "strategy": "MERCHANT_RULE", "ml_prob": None}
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
