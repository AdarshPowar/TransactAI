# api/budget.py
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, condecimal
from typing import Optional, Dict, Any
from sqlalchemy.orm import Session
from sqlalchemy import bindparam, text
from uuid import uuid4
from sqlalchemy.dialects.postgresql import UUID
from datetime import date
from api.db import get_db, engine
from api.ledger import summarize
from api.privacy import validate_label
from api.vault import lookup, seal_record, open_record
from decimal import Decimal
from api.dependencies import get_current_user

router = APIRouter()

# PostgreSQL DDL belongs exclusively to the migration service.
if engine.dialect.name == "sqlite":
    with engine.begin() as conn:
        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS budgets (
                id TEXT DEFAULT (lower(hex(randomblob(16)))) PRIMARY KEY,
                user_id TEXT NOT NULL,
                year INT NOT NULL,
                month INT NOT NULL,
                category_key VARCHAR(64) NOT NULL,
                sealed TEXT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(user_id, year, month, category_key)
            )
        """))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_budgets_user_id ON budgets (user_id)"))


def validate_period(year, month):
    if not 1990 <= year <= 9998 or not 1 <= month <= 12:
        raise HTTPException(422, "Invalid budget month")


class BudgetSetRequest(BaseModel):
    year: int
    month: int
    category: str
    amount: condecimal(ge=0, max_digits=12, decimal_places=2)


class BudgetStatusResponse(BaseModel):
    year: int
    month: int
    category: str
    budget_amount: float
    spent: float
    remaining: float


def _owner_sql(statement):
    # Raw SQL needs an explicit UUID binding for SQLite and PostgreSQL.
    return text(statement).bindparams(bindparam("uid", type_=UUID(as_uuid=True)))


@router.post("/set")
def set_budget(
    payload: BudgetSetRequest,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
) -> Dict[str, Any]:
    """
    Set or update budget for (year, month, category) for the current user.
    """
    validate_period(payload.year, payload.month)
    payload.category = payload.category.strip()
    validate_label(payload.category)
    row = dict(id=uuid4(), user_id=current_user.id, year=payload.year, month=payload.month)
    values = dict(category=payload.category, amount=payload.amount)
    encrypted = seal_record("budgets", row, values)
    try:
        sql = _owner_sql("""
            INSERT INTO budgets (id, user_id, year, month, category_key, sealed)
            VALUES (:id, :uid, :year, :month, :category_key, :sealed)
            ON CONFLICT (user_id, year, month, category_key)
            DO NOTHING RETURNING id
        """)
        sql = sql.bindparams(bindparam("id", type_=UUID(as_uuid=True)))
        params = dict(uid=current_user.id, year=payload.year, month=payload.month, **encrypted)
        if db.execute(sql, dict(id=row["id"], **params)).first() is None:
            where = " WHERE user_id=:uid AND year=:year AND month=:month AND category_key=:category_key"
            lock = " FOR UPDATE" if db.get_bind().dialect.name == "postgresql" else ""
            existing = db.execute(_owner_sql("SELECT id, sealed FROM budgets" + where + lock)
                                  .columns(id=UUID(as_uuid=True)), params).one()
            row.update(id=existing.id, category_key=encrypted["category_key"], sealed=existing.sealed)
            open_record("budgets", row)
            params.update(seal_record("budgets", row, values))
            db.execute(_owner_sql("UPDATE budgets SET sealed=:sealed" + where), params)
        db.commit()
    except Exception:
        db.rollback()
        raise HTTPException(status_code=500, detail="Budget request failed") from None

    return {"status": "ok", "year": payload.year, "month": payload.month, "category": payload.category, "amount": payload.amount}


@router.get("/status")
def budget_status(
    year: int,
    month: int,
    category: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
) -> Any:
    """
    Returns budget vs spent for a month (and optionally a category) for the current user.
    """
    validate_period(year, month)
    start = date(year, month, 1)
    if month == 12:
        next_month = date(year + 1, 1, 1)
    else:
        next_month = date(year, month + 1, 1)

    expenses = summarize(db, current_user.id, start, next_month)["category_summary"]
    sql = "SELECT id, category_key, sealed FROM budgets WHERE user_id=:uid AND year=:y AND month=:m"
    params = {"uid": current_user.id, "y": year, "m": month}
    if category:
        sql += " AND category_key=:category_key"
        params["category_key"] = lookup("budget", current_user.id, year, month, category)
    budgets = {}
    for stored in db.execute(_owner_sql(sql).columns(id=UUID(as_uuid=True)), params).mappings():
        values = open_record("budgets", dict(stored, user_id=current_user.id, year=year, month=month))
        budgets[values["category"]] = values["amount"]

    def status(name):
        budget = Decimal(str(budgets.get(name, 0)))
        spent = sum((amount for label, amount in expenses.items()
                     if label.strip().casefold() == name.strip().casefold()), Decimal(0))
        return {"category": name, "budget_amount": budget, "spent": spent, "remaining": budget - spent}

    if category:
        return {"year": year, "month": month, **status(category)}
    return {"year": year, "month": month, "budgets": [status(name) for name in budgets]}


@router.post("/reset")
def reset_budget(
    year: int,
    month: int,
    category: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    """
    Reset (delete) budget entries for the month or for (month+category) for the current user.
    """
    validate_period(year, month)
    if category is not None:
        validate_label(category)
    try:
        if category:
            db.execute(
                _owner_sql("DELETE FROM budgets WHERE user_id=:uid AND year=:y AND month=:m AND category_key=:c"),
                {"uid": current_user.id, "y": year, "m": month,
                 "c": lookup("budget", current_user.id, year, month, category)}
            )
        else:
            db.execute(
                _owner_sql("DELETE FROM budgets WHERE user_id=:uid AND year=:y AND month=:m"),
                {"uid": current_user.id, "y": year, "m": month}
            )
        db.commit()
    except Exception:
        db.rollback()
        raise HTTPException(status_code=500, detail="Budget request failed") from None

    return {"status": "ok"}
