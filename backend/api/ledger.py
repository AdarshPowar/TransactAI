"""Owner-scoped ledger writes and Decimal calculations for the API."""
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import SQLAlchemyError

from core.ledger import transaction_key, transaction_type
from .models import Feedback, Transaction
from .vault import lookup

# Required by the legacy schema. A display label must never contain the input text.
WITHHELD = "[not retained]"


def training_records(db):
    """Do not train on identical privacy placeholders from modern corrections."""
    return [
        {"Description": row.message, "Category": row.chosen_category}
        for row in db.scalars(select(Feedback))
        if row.message and row.message.strip() not in ("", WITHHELD) and row.chosen_category
    ]


def entry_type(row):
    # Rows from before migration 002 were stored without a direction.
    return row.transaction_type or transaction_type(row.raw_text, row.predicted_category or "")


def sms_time(value):
    """Keep the receiving device's calendar day in the existing local TIMESTAMP column."""
    if value is None:
        return None
    try:
        if not isinstance(value, str) or len(value) > 40 or "T" not in value:
            raise ValueError
        received = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if received.tzinfo is None or received.year < 1990:
            raise ValueError
        if received > datetime.now(timezone.utc) + timedelta(minutes=10):
            raise ValueError
    except (ValueError, OverflowError) as exc:
        raise HTTPException(422, "Invalid SMS receipt time. Include the device time zone.") from exc
    # Converting to server time here would shift midnight SMS into a different month.
    return received.replace(tzinfo=None)


def _check_posting(txn, amount, kind):
    if txn.amount != amount or (kind != "unknown" and txn.transaction_type != kind):
        raise HTTPException(409, "Conflicting amount or direction for this transaction reference")


def _saved_result(txn, *, manual=False, duplicate=True):
    return {
        "status": "saved_with_feedback" if manual else "saved",
        "id": str(txn.id), "duplicate": duplicate, "category": txn.predicted_category,
        "transaction_type": txn.transaction_type, "amount": txn.amount,
        "confidence": float(txn.confidence or 0),
        "receiver": txn.receiver_name, "merchant": txn.receiver_name,
    }


def find_replay(db, owner, message, amount, kind, event_id):
    """A retry can recover the original response even without a classifier."""
    txn = db.scalar(select(Transaction).where(
        Transaction.user_id == owner,
        Transaction.dedup_key == lookup("event", owner, transaction_key(message, kind, event_id)),
    ))
    if txn is not None:
        _check_posting(txn, amount, kind)
        return _saved_result(txn)


def record_transaction(db, owner, *, message, amount, kind, category, receiver,
                       confidence, event_id, manual=False, received_at=None):
    """A unique owner/event pair arbitrates retries, including simultaneous POSTs."""
    key = transaction_key(message, kind, event_id)
    fields = dict(
        user_id=owner, raw_text=WITHHELD, clean_text=None, amount=amount,
        transaction_type=kind, dedup_key=key, receiver_name=receiver,
        txn_time=received_at or datetime.now(), predicted_category=category, confidence=confidence,
        source="mobile",
    )
    insert = sqlite_insert if db.get_bind().dialect.name == "sqlite" else pg_insert
    owned = select(Transaction).where(Transaction.user_id == owner).with_for_update()
    keyed = owned.where(Transaction.dedup_key == lookup("event", owner, key))
    try:
        created = False
        txn = db.scalar(keyed)
        if txn is None and not (event_id and event_id.startswith("manual-")):
            # Never create a second entry to compensate for a historic parsing
            # mistake. A mismatched amount needs explicit reconciliation.
            legacy = owned.where(Transaction.dedup_key.is_(None)).order_by(Transaction.id)
            txn = next((item for item in db.scalars(legacy) if item.raw_text == message), None)
            if txn is not None:
                txn.revise(dedup_key=key, transaction_type=kind)

        if txn is None:
            statement = insert(Transaction).values(**Transaction(**fields).stored()).on_conflict_do_nothing(
                index_elements=["user_id", "dedup_key"]
            ).returning(Transaction.id)
            created = db.scalar(statement) is not None
            txn = db.scalar(keyed)
        _check_posting(txn, amount, kind)

        if manual:
            apply_category(db, txn, category)

        result = _saved_result(txn, manual=manual, duplicate=not created)
        db.commit()
        return result
    except HTTPException:
        db.rollback()
        raise
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(500, "Could not save the transaction") from exc


def apply_category(db, txn, category):
    """Caller holds the owner's transaction row lock through commit."""
    txn.revise(predicted_category=category, confidence=0)
    feedback = db.scalar(select(Feedback).where(
        Feedback.user_id == txn.user_id, Feedback.transaction_id == txn.id,
    ))
    if feedback is None:
        db.add(Feedback(transaction_id=txn.id, user_id=txn.user_id, message=WITHHELD,
                        clean_text=None, amount=txn.amount, receiver_name=txn.receiver_name,
                        chosen_category=category))
    else:
        feedback.revise(chosen_category=category)


def owned_transactions(db, owner, start=None, end=None):
    """Scope in SQL before decrypting. No cleartext query parameters or arithmetic in PostgreSQL."""
    query = select(Transaction).where(Transaction.user_id == owner).execution_options(yield_per=256)
    for row in db.scalars(query):
        if start is not None:
            if row.txn_time is None:
                continue
            when = row.txn_time if isinstance(start, datetime) else row.txn_time.date()
            if not start <= when < end:
                continue
        yield row


def summarize(db, owner, start=None, end=None, *, daily=False):
    return totals_for(owned_transactions(db, owner, start, end), daily=daily)


def totals_for(rows, *, daily=False):

    totals = defaultdict(Decimal)
    expenses = defaultdict(Decimal)
    expense_counts = defaultdict(int)
    per_day = defaultdict(Decimal)
    count = 0
    for row in rows:
        kind, category, amount = entry_type(row), row.predicted_category, row.amount
        count += 1
        if amount is None or kind in ("ignored", "unknown"):
            continue
        totals[kind] += amount
        if kind == "expense":
            expenses[category or "Unknown"] += amount
            expense_counts[category or "Unknown"] += 1
            if daily:
                per_day[row.txn_time.date().isoformat()] += amount

    result = {
        "total_income": totals["income"],
        "total_spent": totals["expense"],
        "total_refunds": totals["refund"],
        "total_transfers": totals["transfer"],
        "total_cash_withdrawals": totals["cash_withdrawal"],
        "net_cash_flow": totals["income"] + totals["refund"] - totals["expense"],
        "total_transactions": count,
        "category_summary": dict(expenses),
        "category_counts": dict(expense_counts),
    }
    if daily:
        result["daily"] = [{"date": day, "total": amount} for day, amount in sorted(per_day.items())]
    return result
