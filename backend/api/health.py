"""Liveness stays independent of database and model readiness."""
from contextlib import closing

from fastapi import APIRouter, HTTPException, Request

from .db import engine
from .migrate import check_schema
from .keyring import configured_ring

router = APIRouter(tags=["System"])


@router.api_route("/health", methods=["GET", "HEAD"])
@router.api_route("/health/live", methods=["GET", "HEAD"])
def health_check():
    return {"success": True, "status": "alive"}


def model_loaded(predictor):
    inner = getattr(predictor, "classifier", predictor)
    loaded = getattr(inner, "model", None) is not None or getattr(inner, "session", None) is not None
    return loaded and getattr(inner, "tokenizer", None) is not None


def verify_database():
    configured_ring()
    with closing(engine.raw_connection()) as connection, closing(connection.cursor()) as cursor:
        if engine.dialect.name == "postgresql":
            cursor.execute("SET LOCAL statement_timeout = '2s'")
            check_schema(cursor)
        else:
            cursor.execute("SELECT 1")


@router.api_route("/api/health", methods=["GET", "HEAD"])
@router.api_route("/ready", methods=["GET", "HEAD"])
def readiness(request: Request):
    try:
        verify_database()
    except Exception:
        raise HTTPException(503, "Database unavailable or schema incompatible") from None
    if not model_loaded(request.app.state.classifier):
        raise HTTPException(503, "Classifier unavailable")
    return {"status": "ready", "model_loaded": True}
