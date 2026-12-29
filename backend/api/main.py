from fastapi import FastAPI, HTTPException, Depends, Query, BackgroundTasks
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, StrictStr, condecimal, constr
from typing import Optional, Dict, Literal
from fastapi.exceptions import RequestValidationError
from api.limits import auth_source, throttle
import logging
import math
import os
import traceback
from sqlalchemy.orm import Session
from datetime import datetime
from decimal import Decimal
from uuid import UUID, uuid4
from heapq import nlargest, nsmallest
from fastapi.responses import JSONResponse
from api.vault import StorageError, seal_record
from api.keyring import configured_ring

from api.settings import PRODUCTION
from api.config import ALLOWED_ORIGINS
from api.health import model_loaded, verify_database, router as health_router

from core.preprocessor import extract_recipient

# Routers
from api.models import Feedback, Transaction
from api.ledger import WITHHELD, entry_type, find_replay, record_transaction, sms_time, summarize, owned_transactions
from api.privacy import router as privacy_router, validate_label
from core.merchants import safe_merchant as merchant_label
from core.ledger import parse_notification
from core.labels import AUTO_SAVE_CONFIDENCE
from api.db import TESTING, engine, get_db
from api.dependencies import get_current_user
from api.insights import router as insights_router
from api.budget import router as budget_router
from api.predict import router as predict_router
from api.routers.auth import router as auth_router
from api.recovery import router as recovery_router
from api.ledger import apply_category, totals_for

from api.database import pool as db_pool, transaction_cursor

# ============================================================
# 3. FASTAPI APP INITIALIZATION
# ============================================================

app = FastAPI(
    docs_url=None if PRODUCTION else "/docs",
    redoc_url=None if PRODUCTION else "/redoc",
    openapi_url=None if PRODUCTION else "/openapi.json",
    title="TransactAI API",
    version="2.0",
    description="Financial transaction categorization and ledger API",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(health_router)
app.include_router(privacy_router)


@app.exception_handler(RequestValidationError)
async def validation_error(request, exc):
    # Pydantic errors can otherwise echo credentials and bank details.
    return JSONResponse(status_code=422, content={"detail": "Check the submitted fields."})


@app.exception_handler(StorageError)
async def storage_unavailable(request, exc):
    return JSONResponse(status_code=503, content={"detail": "Protected account data unavailable"})


# Load ML Model on Startup
# ============================================================

logger = logging.getLogger(__name__)

def _load_classifier():
    from core.inference import TransactionClassifier, create_predictor
    runtime = os.getenv("TRANSACTAI_INFERENCE_BACKEND")
    return create_predictor(runtime=runtime) if runtime else TransactionClassifier()


app.state.classifier = None
if not TESTING:
    try:
        app.state.classifier = _load_classifier()
        print("✅ Classifier Loaded into app.state.classifier")
    except Exception:
        if PRODUCTION:
            raise
        traceback.print_exc()


# ============================================================
# Categories
# ============================================================

CATEGORIES = [
    "Food",
    "Grocery",
    "Fuel",
    "Shopping",
    "Medical",
    "Bills",
    "Transport",
    "Refund",
    "Salary",
    "Subscription",
    "UPI_Transfer",
]


# ============================================================
# Schemas
# ============================================================

class ManualCategoryRequest(BaseModel):
    message: str
    category: str
    amount: Optional[condecimal(ge=0, max_digits=12, decimal_places=2)] = None
    event_id: Optional[constr(strip_whitespace=True, min_length=1, max_length=160)] = None
    sms_received_at: Optional[StrictStr] = None
    receiver: Optional[str] = None


class FeedbackModel(BaseModel):
    user_id: Optional[str] = None
    raw_text: str
    predicted: str
    corrected: str
    confidence: float


# ============================================================
# Root Endpoint
# ============================================================

@app.get("/")
def root():
    return {"status": "TransactAI API is running 🚀"}


# ============================================================
# Include Routers
# ============================================================

app.include_router(insights_router, prefix="/insights")
app.include_router(budget_router, prefix="/budget")
if not PRODUCTION:
    app.include_router(predict_router, prefix="/api")
    app.include_router(predict_router)
app.include_router(auth_router, prefix="/auth", dependencies=[Depends(auth_source)])
app.include_router(recovery_router, prefix="/auth", dependencies=[Depends(auth_source)])


# ============================================================
# Main Classification Endpoint
# ============================================================

@app.post("/classify")
def classify(payload: Dict, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    """Accept an SMS/message or a bank notification body and optional title."""
    text = payload.get("sms_text") or payload.get("message")
    if not text and "notification_text" in payload:
        body = payload["notification_text"]
        title = payload.get("notification_title", "")
        if not isinstance(title, str) or not isinstance(body, str) or not body.strip():
            raise HTTPException(422, "Invalid notification")
        text = f"{title.strip()}\n{body.strip()}"
    if not isinstance(text, str) or not text.strip():
        raise HTTPException(status_code=400, detail="Missing 'sms_text' or 'message' field")
    throttle("classification", current_user.id, 240)
    text = text.strip()
    event_id = payload.get("event_id")
    if event_id is not None:
        if not isinstance(event_id, str) or not 1 <= len(event_id.strip()) <= 160:
            raise HTTPException(422, "Invalid event ID")
        event_id = event_id.strip()

    received_at = sms_time(payload.get("sms_received_at"))
    posting = parse_notification(text)
    kind, amount = posting.kind, posting.amount
    if kind == "ignored" or amount is None:
        return {
            "status": "ignored" if kind == "ignored" else "needs_review",
            "message": "No completed transaction." if kind == "ignored" else "No single reliable transaction amount.",
            "amount": None, "transaction_type": kind, "confidence": 0.0,
        }

    replay = find_replay(db, current_user.id, text, amount, kind, event_id)
    if replay:
        return replay
    receiver = merchant_label(extract_recipient(text))
    # The classifier supplies a category only. It cannot change money or direction.
    category, confidence = None, 0.0
    if app.state.classifier is not None:
        try:
            result = app.state.classifier.predict(text)
            confidence = float(result.get("confidence", result.get("ml_prob")) or 0)
            category = result.get("category")
            if not math.isfinite(confidence) or not 0 <= confidence <= 1:
                raise ValueError("Invalid model score")
            if not isinstance(category, str) or not category.strip():
                confidence = 0.0
            else:
                validate_label(category)
        except Exception:
            if PRODUCTION:
                raise HTTPException(503, "Classification unavailable") from None
            # Exceptions from external tokenizers can include the entire input.
            logger.warning("Classification unavailable. Request requires review.")
            confidence = 0.0
    if confidence >= AUTO_SAVE_CONFIDENCE and kind != "unknown":
        return record_transaction(
            db, current_user.id, message=text, amount=amount, kind=kind, event_id=event_id,
            category=category, receiver=receiver,
            confidence=confidence, received_at=received_at,
        )
    return {
        "status": "low_confidence", "confidence": confidence, "transaction_type": kind,
        "options": _category_options(db, current_user.id), "allow_new_category": True, "amount": amount,
        "receiver": receiver, "merchant": receiver,
    }


@app.post("/manual-category")
def manual_category(request: ManualCategoryRequest, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    message, category = request.message.strip(), request.category.strip()
    if not message or not category:
        raise HTTPException(400, "Missing required fields")
    validate_label(category)
    posting = parse_notification(message, category)
    kind = posting.kind
    if kind in ("ignored", "unknown"):
        raise HTTPException(422, "No unambiguous completed transaction")
    parsed = posting.amount
    # A manually entered amount is valid for a free-form entry with no
    # numbers. Never substitute a client-provided balance or ID for an SMS amount.
    if parsed is None and any(c.isdigit() for c in message):
        raise HTTPException(422, "No single reliable transaction amount")
    amount = parsed or request.amount
    if not amount:
        raise HTTPException(422, "A positive amount is required")
    receiver = (request.receiver or "").strip()
    if not receiver or receiver.casefold() == "unknown":
        receiver = merchant_label(extract_recipient(message))
    else:
        validate_label(receiver)
    return record_transaction(
        db, current_user.id, message=message, amount=amount, kind=kind, category=category,
        receiver=receiver, received_at=sms_time(request.sms_received_at),
        confidence=0,
        event_id=request.event_id, manual=True,
    )


# ============================================================
# Add New Category
# ============================================================

def _category_options(db, owner):
    # Manual saves already persist the chosen label. Never modify a process-wide
    # list with a user's private categories.
    chosen = {row.chosen_category for row in db.query(Feedback).filter(Feedback.user_id == owner)}
    return list(dict.fromkeys([*CATEGORIES, *sorted(chosen)]))


@app.post("/add-category")
def add_category(payload: Dict, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    # Flutter validates the new label here, then persists it via /manual-category.
    value = payload.get("category")
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= 100:
        raise HTTPException(400, "Provide a category of 1 to 100 characters")
    validate_label(value)
    categories = _category_options(db, current_user.id)
    if value.strip() not in categories:
        categories.append(value.strip())
    return {"status": "added", "categories": categories}


# ============================================================
# Transactions List
# ============================================================

class ManualEntry(BaseModel, extra="forbid"):
    category: StrictStr
    amount: condecimal(gt=0, max_digits=12, decimal_places=2)
    direction: Literal["income", "expense", "refund", "transfer", "cash_withdrawal"]
    occurred_at: StrictStr
    event_id: StrictStr


@app.post("/transactions/manual")
def enter_transaction(payload: ManualEntry, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    throttle("manual", current_user.id, 120)
    category = payload.category.strip()
    validate_label(category)
    if len(payload.event_id) != 64 or any(c not in "0123456789abcdef" for c in payload.event_id):
        raise HTTPException(422, "Invalid entry ID")
    if not payload.occurred_at:
        raise HTTPException(422, "Choose a date")
    return record_transaction(
        db, current_user.id, message="Manual entry", amount=payload.amount, kind=payload.direction,
        event_id="manual-" + payload.event_id, category=category, receiver=None, confidence=0,
        received_at=sms_time(payload.occurred_at),
    )


class CategoryEdit(BaseModel, extra="forbid"):
    category: StrictStr


@app.post("/transactions/{transaction_id}/category")
def change_category(transaction_id: UUID, payload: CategoryEdit, db: Session = Depends(get_db),
                    current_user=Depends(get_current_user)):
    label = payload.category.strip()
    validate_label(label)
    txn = db.query(Transaction).filter_by(id=transaction_id, user_id=current_user.id).with_for_update().first()
    if txn is None:
        raise HTTPException(404, "Transaction not found")
    apply_category(db, txn, label)
    db.commit()
    return {"status": "updated", "category": label}


@app.get("/transactions")
def get_transactions(
    category: Optional[str] = None,
    receiver: Optional[str] = None,
    min_amount: Optional[float] = None,
    max_amount: Optional[float] = None,
    limit: int = 50,
    offset: int = 0,
    sort: str = "desc",
    year: Optional[int] = None,
    month: Optional[int] = None,
    after: Optional[UUID] = None,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    throttle("history", current_user.id, 180)
    if not 0 <= offset <= 10000 or not 1 <= limit <= 200 or (offset and after is not None):
        raise HTTPException(422, "Invalid page")
    if (year is None) != (month is None) or (
            year is not None and not (1 <= year <= 9998 and 1 <= month <= 12)):
        raise HTTPException(422, "Specify a valid year and month together")
    lower = None if min_amount is None else Decimal(str(min_amount))
    upper = None if max_amount is None else Decimal(str(max_amount))

    def order(row):
        return row.txn_time or datetime.min, row.id

    def period(row):
        return (row.txn_time.year, row.txn_time.month) if row.txn_time else None

    # Look up the cursor inside this account. A timestamp alone cannot distinguish
    # simultaneous transactions. Newer inserts must not shift the following page.
    boundary = None
    if after is not None:
        anchor = db.query(Transaction).filter_by(user_id=current_user.id, id=after).first()
        if anchor is None or (year is not None and period(anchor) != (year, month)):
            raise HTTPException(422, "Invalid page cursor")
        boundary = order(anchor)
    months = set()

    def matches():
        for row in owned_transactions(db, current_user.id):
            if category and row.predicted_category != category:
                continue
            if receiver and receiver.casefold() not in (row.receiver_name or "").casefold():
                continue
            if lower is not None and (row.amount is None or row.amount < lower):
                continue
            if upper is not None and (row.amount is None or row.amount > upper):
                continue
            bucket = period(row)
            if bucket:
                months.add(bucket)
            if year is not None and bucket != (year, month):
                continue
            if boundary is not None and (order(row) <= boundary if sort == "asc" else order(row) >= boundary):
                continue
            yield row

    # Timestamps are encrypted. Stream the owner's rows and retain a page-sized
    # heap for cursor requests instead of sorting the entire decrypted ledger.
    take = nsmallest if sort == "asc" else nlargest
    page = take(offset + limit + 1, matches(), key=order)[offset:]
    rows = page[:limit]

    return {
        "count": len(rows),
        "next_cursor": str(rows[-1].id) if len(page) > limit else None,
        "available_months": [f"{y:04d}-{m:02d}" for y, m in sorted(months, reverse=True)],
        "results": [
            {
                "id": str(t.id),
                "raw_text": WITHHELD,
                "transaction_type": entry_type(t),
                "amount": float(t.amount) if t.amount else None,
                "category": t.predicted_category,
                "receiver": t.receiver_name,
                "timestamp": t.txn_time,
                "confidence": float(t.confidence) if t.confidence else None,
            }
            for t in rows
        ],
    }


# ============================================================
# Summary Analytics
# ============================================================

@app.get("/summary")
def get_summary(db: Session = Depends(get_db), current_user=Depends(get_current_user)):

    throttle("summary", current_user.id, 180)
    latest = None

    def entries():
        nonlocal latest
        for row in owned_transactions(db, current_user.id):
            if latest is None or (row.txn_time or datetime.min, row.id) > (latest.txn_time or datetime.min, latest.id):
                latest = row
            yield row

    summary = totals_for(entries())
    category_summary = summary["category_summary"]

    latest_txn = None

    if latest:
        latest_txn = {
            "id": str(latest.id),
            "transaction_type": entry_type(latest),
            "amount": float(latest.amount) if latest.amount else None,
            "category": latest.predicted_category,
            "receiver": latest.receiver_name,
            "timestamp": latest.txn_time,
        }

    highest_category = max(category_summary, key=category_summary.get) if category_summary else None

    return {
        **summary,
        "highest_spending_category": highest_category,
        "latest_transaction": latest_txn,
    }


# ============================================================
# Legacy Feedback API (Psycopg2)
# ============================================================

@app.post("/feedback")
def feedback(
    data: FeedbackModel,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    validate_label(data.predicted)
    validate_label(data.corrected)
    if db_pool is None:
        raise HTTPException(status_code=503, detail="PostgreSQL feedback storage is disabled")
    try:
        with transaction_cursor(db_pool) as cursor:
            record = {"id": uuid4(), "user_id": current_user.id}
            encrypted = seal_record("transaction_feedback", record, {
                "original_text": WITHHELD, "predicted_category": data.predicted,
                "corrected_category": data.corrected, "confidence": data.confidence,
            })
            cursor.execute(
                """
                INSERT INTO transaction_feedback
                (id, user_id, sealed)
                VALUES (%s, %s, %s)
                """,
                (record["id"], current_user.id, encrypted["sealed"]),
            )

        return {"status": "success", "message": "feedback stored ✔"}

    except Exception:
        raise HTTPException(status_code=500, detail="Feedback write failed") from None


# ============================================================
# Retraining Endpoint
# ============================================================

def retrain_model(background_tasks: BackgroundTasks, db: Session = Depends(get_db)):
    """
    Retrain the model with feedback data. Runs in background.
    Authorization deferred to Phase 3 (administrative operation).
    """
    from api.ledger import training_records
    records = training_records(db)
    if not records:
        return {"status": "no_feedback", "message": "No feedback rows found; skipping retrain."}

    import pandas as pd
    feedback_df = pd.DataFrame(records)

    def _worker(df):
        try:
            try:
                from backend.training.train_model import train_with_feedback
            except ModuleNotFoundError:  # pragma: no cover - legacy import fallback
                from training.train_model import train_with_feedback
            print("[RETRAIN] started with:", len(df), "records")
            train_with_feedback(df)
            print("[RETRAIN] Training complete")

            # Reload classifier
            replacement = _load_classifier()
            if not model_loaded(replacement):
                raise RuntimeError("Failed to reload the trained classifier")
            app.state.classifier = replacement
            print("[RETRAIN] Model reloaded successfully")
        except Exception:
            logger.error("Feedback training or classifier reload failed")

    background_tasks.add_task(_worker, feedback_df)

    return {"status": "accepted", "message": "Retraining started in background"}


# ============================================================
# Model training is a local administrative operation.
if not PRODUCTION:
    app.add_api_route("/retrain-model", retrain_model, methods=["POST"])


@app.on_event("startup")
def verify_startup():
    configured_ring()
    if engine.dialect.name == "postgresql":
        verify_database()
    if PRODUCTION:
        if not model_loaded(app.state.classifier):
            raise RuntimeError("A loaded classifier is required in production")
    elif engine.dialect.name == "sqlite":
        from api.db import Base
        Base.metadata.create_all(bind=engine)


# Startup Scheduler (Optional)
# ============================================================

if not TESTING and not PRODUCTION:
    try:
        from api.scheduler import run_nightly_retrain
    except ImportError:
        print("⚠️  Scheduler module not found - skipping nightly retrain setup")
    else:
        @app.on_event("startup")
        def start_scheduler():
            try:
                run_nightly_retrain(app, hour=3, minute=0)
            except Exception as e:
                print("Failed to start nightly scheduler:", e)
