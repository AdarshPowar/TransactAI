"""Deterministic INR parsing and transaction identity. No model or database calls."""
from dataclasses import dataclass
from decimal import Decimal
from hashlib import sha256
import re
import unicodedata


# Capture the entire numeric token before validating grouping. Never accept a
# valid-looking prefix of a malformed amount or the tail of an identifier.
_CURRENCY = r"(?:₹|Rs\.?|INR\.?|rupees?)"
_MONEY = re.compile(
    rf"(?:(?<!\w)|(?=₹))(?:(?P<prefix>{_CURRENCY})\s*[:=]?\s*)?"
    r"(?P<number>[0-9]+(?:[.,][0-9]+)*)"
    rf"(?:\s*(?P<suffix>{_CURRENCY})(?!\w|\s*[0-9]))?(?!\w|[.,][0-9])", re.I,
)
_VALID = re.compile(
    r"(?:[0-9]{1,10}|[0-9]{1,3}(?:,[0-9]{3})+|[0-9]{1,2}(?:,[0-9]{2})+,[0-9]{3})"
    r"(?:\.[0-9]{1,2})?"
)
_MAX = Decimal("9999999999.99")  # transactions.amount NUMERIC(12, 2)
_ACTION = (
    r"debited|credited|withdrawn|withdrawal|spent|paid|sent|received|transferred|"
    r"deposited|payment|purchase|refund(?:ed)?|salary|cashback|amount|amt|dr|cr|charged|deducted"
)
_BEFORE = re.compile(
    rf"\b(?:{_ACTION})\b(?:\s+(?:by|for|of|with|is|was|amount|amt|in|successfully)){{0,3}}"
    r"[\s:.,=-]*$", re.I,
)
_AFTER = re.compile(
    rf"^[\s:,-]*(?:(?:has been|is|was|successfully)\s+)?(?:{_ACTION})\b", re.I,
)
_AUXILIARY = re.compile(
    r"\b(?:bal(?:ance)?|bal\.?\s*avail(?:able)?|limit|outstanding|due|minimum|"
    r"reward points?|discount|cashback offer|fee|fees|charges?|gst|tax|savings?|"
    r"otp|pin|ref(?:erence)?|utr|rrn|txn id|transaction id|a/c|ac|acct|account|card|ending|mobile|"
    r"order|invoice|phone|customer id|cif|cheque|check|branch|call|contact|"
    r"available funds|balance available|ledger balance|wallet balance|reward|surcharge)"
    r"\b(?:[\s.:=#-]+(?:amount|amt|available|is|now|of|in|inr|no|number|id|with|after transaction|as on))*"
    r"[\s.:=#-]*$", re.I,
)
_AUX_AFTER = re.compile(
    r"^\s*(?:is (?:your )?(?:available )?bal(?:ance)?|outstanding|"
    r"credit limit|due|service charges?|processing fee|gst|cashback offer)\b", re.I,
)
_NON_POSTING = re.compile(
    r"\b(?:\d*otp\d*|pin\d*|passcode|password|one[ -]time (?:password|passcode)|verification code|do not share|"
    r"failed|declined|unsuccessful|cancelled|canceled|rejected|pending|scheduled|"
    r"failure|expired|timed out|processing failed|awaiting (?:approval|confirmation)|"
    r"(?:not|never) (?:yet )?(?:successful|completed|sent|transferred|refunded|deducted)|"
    r"(?:could not|unable to) (?:pay|send|transfer|debit|credit|process)|"
    r"(?:will|would|may|shall) (?:soon )?be (?:refunded|reversed|charged|deposited|paid|transferred)|"
    r"refund (?:has been |is )?(?:initiated|requested|approved|expected|processing)|"
    r"in progress|yet to be (?:paid|processed|credited|debited|refunded)|"
    r"(?:is |has been )?initiated|(?:cannot|could not) be (?:completed|processed)|"
    r"(?:approve|accept) (?:the |this )?(?:payment|request)|requested (?:money|payment|rs|inr)|"
    r"requested(?=\s*₹)|"
    r"(?:sent|received) (?:you )?(?:a |an )?(?:upi |money |payment |collect )?request|"
    r"(?:security|authentication|authori[sz]ation|login|one[ -]time) code|"
    r"will be (?:debited|credited|deducted|processed)|denied|"
    r"(?:not|never) (?:been )?(?:debited|credited|processed|charged|paid|received)|"
    r"payment request|collect request|requested (?:you |money )?to pay|request(?:ed)? for payment|"
    r"due date|payment due|minimum due|bill is due|reminder|pre[ -]?approved|"
    r"offer valid|win up to|pay now|autopay mandate|on hold|refund initiated|"
    r"is due|will debit|to be debited|being processed|not successful|payment reminder|"
    r"will be reversed|will be refunded|refund in progress|insufficient funds|"
    r"upcoming|scheduled debit|mandate created|has been requested|debit request|"
    r"processing your payment|refund requested|"
    r"request to pay|payment link|pay before|cashback offer|eligible for|up to|upto|"
    r"get cashback|win cashback|could not be processed|has not gone through)\b", re.I,
)
_REF = re.compile(
    r"\b(?:utr|rrn|(?:upi\s*)?ref(?:erence)?|(?:upi|txn|transaction|payment|bank)\s*id|"
    r"(?:txn|transaction)\s*(?:no|number))\b[\s.:=#/-]*(?:(?:no|number|id)\b[\s.:=#/-]*)?"
    r"([a-z0-9][a-z0-9-]{5,47})(?![\w@-])", re.I,
)


def _normalize(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def _amount(message: str) -> Decimal | None:
    candidates = set()
    for match in _MONEY.finditer(message):
        raw = match["number"]
        left = message[max(0, match.start() - 75):match.start()]
        right = message[match.end():match.end() + 48]
        if _AUXILIARY.search(left) or _AUX_AFTER.search(right):
            continue
        currency = match["prefix"] or match["suffix"]
        if re.search(r"(?:₹|\brs\.?|\binr)\s*[-+.]\s*$", left):
            return None
        if not currency:
            # An unmarked number needs a direct posting cue. Reject dates,
            # mobile numbers, reference IDs and times even near a cue.
            if not (_BEFORE.search(left) or _AFTER.search(right)):
                continue
            if re.search(r"(?:[x*]{2,}|\b(?:txn|transaction|id|usd|eur|gbp|aed|cad|aud|sgd|jpy)|[$£€])\s*$", left):
                continue
            if re.match(r"^\s*(?:usd|eur|gbp|aed|cad|aud|sgd|jpy)\b", right):
                continue
            if re.search(r"(?:\d[/:.,]|[-+])\s*$", left) or re.match(r"^\s*[/:-]\d|^\s*%", right):
                continue
            if len(raw.split(".")[0].replace(",", "")) > 7:
                continue
        if len(raw) > 17 or not _VALID.fullmatch(raw):
            return None
        amount = Decimal(raw.replace(",", ""))
        if not 0 < amount <= _MAX or re.match(r"^\s*(?:%|(?:lakh|crore|million)\b)", right):
            return None
        candidates.add(amount)
    # A message with two different plausible postings requires confirmation.
    return candidates.pop() if len(candidates) == 1 else None


_FOOTER = re.compile(
    r"[.!;]\s*(?:(?:never|do not) share (?:your )?(?:otp|pin)(?:/(?:otp|pin))?(?: with anyone)?|"
    r"payment due date is (?:0?[1-9]|[12]\d|3[01]) (?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)(?: 20\d\d)?)[.!]?$"
)


def _posting_text(text: str) -> str:
    message = _normalize(text)
    if re.search(r"\b(?:debited|paid|spent|charged|credited|received|deposited|refunded|withdrawn)\b", message):
        return _FOOTER.sub("", message)
    return message


def extract_amount(text: str) -> Decimal | None:
    """Return a single unambiguous posted amount in rupees, preserving paise."""
    message = _posting_text(text)
    if _NON_POSTING.search(message):
        return None
    return _amount(message)


def _direction(message: str, category: str) -> str:
    if re.search(r"\b(?:refund(?:ed)?|reversal|reversed|chargeback)\b", message):
        return "refund"
    if re.search(r"\b(?:self[ -]?transfer|own account|between your accounts|to self)\b", message):
        return "transfer"
    if re.search(r"\b(?:cash withdrawal|withdrawn|atm withdrawal|atm cash)\b", message):
        return "cash_withdrawal"
    # A statement balance can end in CR or DR independently of the posting.
    direction_text = re.sub(r"\b(?:bal(?:ance)?|limit)\b[^;\n]{0,40}?\d\s*(?:cr|dr)\b", "", message)
    incoming = re.search(
        r"\b(?:credited|received|deposited|interest earned|upi[/ ]cr|credit alert)\b", direction_text,
    )
    outgoing = re.search(
        r"\b(?:debited|paid|spent|sent|purchased?|deducted|charged|transferred to|"
        r"payment (?:to|made|successful)|debit (?:transaction|alert)|upi[/ ]dr|bought|"
        r"card\b.{0,32}\bused for|(?:mobile |dth )?recharge\b.{0,50}\bsuccessful|"
        r"(?:neft|imps|rtgs) transfer\b.{0,60}\bto\b.{0,50}\bsuccessful|"
        r"upi transaction successful\b.{0,40}\bto|"
        r"upi transfer of\b.{0,32}\bto\b(?=.{1,80}\b(?:successful|ref(?:erence)?|utr|rrn)\b))\b",
        direction_text,
    )
    if incoming and outgoing:
        # Common UPI format: "A/c debited ... and <beneficiary> credited".
        if re.search(r"\bdebited\b.*(?:\band|&)\s+.+\bcredited\b", message):
            return "expense"
        return "unknown"
    if incoming:
        return "income"
    if outgoing:
        return "expense"
    if re.search(r"\b(?:salary|cashback|cr|credit of)\b", direction_text):
        return "income"
    if re.search(r"\b(?:payment of|debit of|dr)\b", direction_text):
        return "expense"
    label = category.strip().casefold().replace(" ", "_")
    if label in {"income", "salary", "upi_received", "interest", "cashback", "cash_deposit"}:
        return "income"
    if label in {"refund", "reversal", "chargeback"}:
        return "refund"
    if label in {"self_transfer", "transfer", "bank_transfer", "upi_transfer"}:
        return "transfer"
    if label in {"atm_cash", "cash_withdrawal"}:
        return "cash_withdrawal"
    return "expense" if label else "unknown"


def transaction_type(text: str, category: str = "") -> str:
    """Only explicit user/legacy categories may supply missing direction."""
    message = _posting_text(text)
    return "ignored" if _NON_POSTING.search(message) else _direction(message, category)


@dataclass(frozen=True)
class Posting:
    kind: str
    amount: Decimal | None


def parse_notification(text: str, category: str = "") -> Posting:
    """One normalized decision for automatic and user-confirmed bank alerts."""
    message = _posting_text(text)
    if _NON_POSTING.search(message):
        return Posting("ignored", None)
    return Posting(_direction(message, category), _amount(message))


def transaction_key(text: str, kind: str, event_id: str | None = None) -> str:
    """Prefer a bank reference shared by SMS and app alerts over a device ID."""
    message = _normalize(text)
    references = [m for m in _REF.finditer(message) if any(c.isdigit() for c in m[1])]
    if references:
        # A refund can quote the original payment's reference.
        reference = next((m for m in references if m[0].startswith(("utr", "rrn", "upi ref"))), references[0])
        identity = f"bank:{'refund' if kind == 'refund' else 'posting'}:{reference[1]}"
    elif event_id and re.fullmatch(r"bank-sha256:[a-f0-9]{64}", event_id):
        # The mobile projection hashes the same bank identity before upload.
        return event_id.split(":", 1)[1]
    elif event_id:
        identity = f"event:{event_id}"
    else:
        identity = f"text:{message}"
    return sha256(identity.encode()).hexdigest()
