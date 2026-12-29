"""Authenticated row payloads shared by the API and the offline migrator."""
import base64
from datetime import datetime
from decimal import Decimal
import hashlib
import hmac
import json
import secrets

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .keyring import configured_ring

# Column names before migration. The logical dedup_key is sealed. Its physical
# column holds a keyed, owner-scoped equality index.
FIELDS = {
    "users": ("first_name", "last_name", "gender", "email", "phone"),
    "transactions": ("raw_text", "clean_text", "amount", "transaction_type", "dedup_key",
                     "sender_name", "sender_phone", "receiver_name", "receiver_phone",
                     "txn_time", "predicted_category", "confidence", "source"),
    "feedback": ("message", "clean_text", "amount", "receiver_name", "chosen_category"),
    "transaction_feedback": ("original_text", "predicted_category", "corrected_category", "confidence"),
    "budgets": ("category", "amount"),
}
# Optional encrypted metadata. Legacy profile payloads remain readable. Keep
# FIELDS unchanged because it also describes the pre-encryption SQL columns.
PROFILE_STATE = {"security"}
BINDINGS = {
    "users": ("id", "password_hash", "email_key", "phone_key"),
    "transactions": ("id", "user_id", "dedup_key"),
    "feedback": ("id", "user_id", "transaction_id"),
    "transaction_feedback": ("id", "user_id"),
    "budgets": ("id", "user_id", "year", "month", "category_key"),
}


class StorageError(RuntimeError):
    def __init__(self):
        super().__init__("Encrypted storage verification failed")


def _json(value):
    return json.dumps(value, separators=(",", ":"), sort_keys=True, ensure_ascii=False,
                      allow_nan=False, default=str).encode("utf-8")


def lookup(domain, *parts, ring=None):
    ring = ring or configured_ring()
    key = ring.keys[ring.active].lookup
    return hmac.new(key, _json(["TransactAI/index/1", domain, *parts]), hashlib.sha256).hexdigest()


def _encrypt(ring, context, value):
    nonce = secrets.token_bytes(12)
    aad = _json(["TransactAI/1", ring.active, context])
    blob = AESGCM(ring.keys[ring.active].data).encrypt(nonce, _json(value), aad)
    return "v1." + ring.active + "." + base64.b64encode(nonce + blob).decode("ascii")


def _decrypt(ring, context, sealed):
    try:
        fmt, version, encoded = sealed.split(".")
        if fmt != "v1" or version != ring.active:
            raise StorageError()
        blob = base64.b64decode(encoded, validate=True)
        aad = _json(["TransactAI/1", version, context])
        data = AESGCM(ring.keys[version].data).decrypt(blob[:12], blob[12:], aad)
        return json.loads(data)
    except (KeyError, ValueError, AttributeError, TypeError, InvalidTag):
        raise StorageError() from None


def key_check(ring):
    return _encrypt(ring, "database", lookup("database", ring=ring))


def verify_key(ring, token):
    if not hmac.compare_digest(_decrypt(ring, "database", token), lookup("database", ring=ring)):
        raise StorageError()


def context(table, row):
    return [table, *(row[name] for name in BINDINGS[table])]


def seal_record(table, row, values, ring=None):
    ring = ring or configured_ring()
    payload = {key: values.get(key) for key in FIELDS[table]}
    tags = {}
    if table == "users":
        if "security" in values:
            payload["security"] = values["security"]
        email = payload["email"]
        tags["email_key"] = None if email is None else lookup("email", email, ring=ring)
        tags["phone_key"] = lookup("phone", payload["phone"].removeprefix("+"), ring=ring)
    elif table == "transactions":
        key = payload["dedup_key"]
        tags["dedup_key"] = None if key is None else lookup("event", row["user_id"], key, ring=ring)
        if isinstance(payload["txn_time"], datetime):
            payload["txn_time"] = payload["txn_time"].isoformat()
    elif table == "budgets":
        tags["category_key"] = lookup("budget", row["user_id"], row["year"], row["month"],
                                      payload["category"], ring=ring)
    return {**tags, "sealed": _encrypt(ring, context(table, {**row, **tags}), payload)}


def open_record(table, row, ring=None):
    data = _decrypt(ring or configured_ring(), context(table, row), row["sealed"])
    allowed = set(FIELDS[table])
    if not isinstance(data, dict) or (set(data) != allowed and not (
            table == "users" and set(data) == allowed | PROFILE_STATE and isinstance(data["security"], dict))):
        raise StorageError()
    if data.get("amount") is not None:
        data["amount"] = Decimal(str(data["amount"]))
    if table == "transactions" and data.get("confidence") is not None:
        data["confidence"] = Decimal(str(data["confidence"]))
    if data.get("txn_time") is not None:
        data["txn_time"] = datetime.fromisoformat(data["txn_time"])
    return data
