# api/insights.py
from fastapi import APIRouter, Depends, HTTPException, Query
from typing import Optional, Dict, Any
from sqlalchemy.orm import Session
from collections import defaultdict
from datetime import datetime, date, timedelta

from api.db import get_db
from api.ledger import WITHHELD, entry_type, summarize, owned_transactions, totals_for
from api.dependencies import get_current_user

router = APIRouter()

@router.get("/monthly")
def monthly_insights(
    year: Optional[int] = None,
    month: Optional[int] = None,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
) -> Dict[str, Any]:
    """
    Returns category-wise totals and daily breakdown for the requested month,
    scoped to the current authenticated user. Defaults to current year/month if not provided.
    """
    if year is None or month is None:
        today = date.today()
        year = today.year if year is None else year
        month = today.month if month is None else month

    try:
        if year > 9998:
            raise ValueError
        start = date(year, month, 1)
    except Exception as e:
        raise HTTPException(status_code=400, detail="Invalid year/month")

    # compute next month start
    if month == 12:
        next_month = date(year + 1, 1, 1)
    else:
        next_month = date(year, month + 1, 1)

    totals = summarize(db, current_user.id, start, next_month, daily=True)
    expenses = totals["category_summary"]
    totals["highest_spending_category"] = max(expenses, key=expenses.get, default=None)
    totals["daily_breakdown"] = totals.pop("daily")
    return {"year": year, "month": month, **totals}


@router.get("/weekly")
def weekly_insights(
    days: int = Query(7, ge=1, le=30),
    end_date: Optional[date] = None,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
) -> Dict[str, Any]:
    """
    Returns last `days` daily totals and category splits for the current user.
    Default days=7 (last 7 days).
    """
    if end_date is None:
        end = date.today()
    else:
        end = end_date

    start = end - timedelta(days=days-1)  # inclusive

    totals = summarize(db, current_user.id, start, end + timedelta(days=1), daily=True)
    return {"start_date": str(start), "end_date": str(end), **totals}


@router.get("/daily")
def daily_insights(
    on_date: Optional[date] = None,
    db: Session = Depends(get_db),
    limit: int = 100,
    current_user=Depends(get_current_user),
) -> Dict[str, Any]:
    """
    Returns transactions & totals for a specific date (defaults to today) for the current user.
    """
    if on_date is None:
        on_date = date.today()

    start = datetime.combine(on_date, datetime.min.time())
    end = start + timedelta(days=1)

    transactions = sorted(owned_transactions(db, current_user.id, start, end),
                          key=lambda t: t.txn_time, reverse=True)
    totals = totals_for(transactions)
    transactions = transactions[:limit]

    results = [
        {
            "id": str(t.id),
            "raw_text": WITHHELD,
            "transaction_type": entry_type(t),
            "amount": float(t.amount) if t.amount else None,
            "category": t.predicted_category,
            "receiver": t.receiver_name,
            "timestamp": t.txn_time,
            "confidence": float(t.confidence) if t.confidence else None
        }
        for t in transactions
    ]

    return {
        "date": str(on_date),
        **totals,
        "transactions_count": len(results),
        "transactions": results
    }


@router.get("/trends")
def trends_insights(
    months: int = Query(6, ge=1, le=36),
    end_month: Optional[str] = None,  # "2025-11"
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
) -> Dict[str, Any]:
    """
    Returns month-wise totals for the last `months` months for the current user.
    end_month format: "YYYY-MM" (defaults to current month)
    """
    if end_month:
        try:
            end_year, end_m = map(int, end_month.split("-"))
            end_date = date(end_year, end_m, 1)
        except:
            raise HTTPException(status_code=400, detail="Invalid end_month format (YYYY-MM)")
    else:
        today = date.today()
        end_date = date(today.year, today.month, 1)

    # Build months list (oldest -> newest)
    months_list = []
    current = end_date
    for _ in range(months):
        months_list.append(current)
        # move to previous month
        if current.month == 1:
            current = date(current.year - 1, 12, 1)
        else:
            current = date(current.year, current.month - 1, 1)
    months_list = list(reversed(months_list))

    results = []
    income = []
    net = []
    monthly = defaultdict(list)
    for txn in owned_transactions(db, current_user.id):
        if txn.txn_time:
            month = txn.txn_time.date().replace(day=1)
            if months_list[0] <= month <= months_list[-1]:
                monthly[month].append(txn)
    for m in months_list:
        totals = totals_for(monthly[m])
        label = f"{m.year}-{m.month:02d}"
        results.append({"month": label, "total": totals["total_spent"]})
        income.append({"month": label, "total": totals["total_income"]})
        net.append({"month": label, "total": totals["net_cash_flow"]})

    return {"months": results, "income_months": income, "net_months": net}
