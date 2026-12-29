# backend/api/routers/auth.py
# Authentication Endpoints ────────────────────────────────────────────────
# FastAPI route definitions for: signup, login, refresh, logout, me
# All endpoints are standalone — no user-level ownership in Phase 1.

from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Body, HTTPException, status, Depends
from jwt import InvalidTokenError
from pydantic import BaseModel, SecretStr
from sqlalchemy import delete, text, bindparam
from sqlalchemy.dialects.postgresql import UUID as SqlUUID
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from api.db import get_db
from api.models import User, RefreshToken, Feedback, Transaction
from api.schemas import (
    SignupRequest,
    LoginRequest,
    TokenResponse,
    UserProfile,
    RefreshRequest,
    LogoutRequest,
)
from api.auth import (
    hash_password,
    verify_password,
    create_access_token,
    create_refresh_token,
    decode_refresh_identity,
)
from api.dependencies import get_current_user
from api.vault import lookup
from api.config import ACCESS_TOKEN_EXPIRE_MINUTES
from api.limits import throttle

router = APIRouter(prefix="/auth", tags=["Authentication"])


class DeleteAccount(BaseModel, extra="forbid"):
    password: SecretStr
    confirmation: Literal["DELETE"]


@router.post("/delete-account")
def delete_account(payload: DeleteAccount, db: Session = Depends(get_db),
                   current_user: User = Depends(get_current_user)):
    """Reauthenticate the bearer and erase only this account, atomically."""
    owner = current_user.id
    try:
        user = db.query(User).filter_by(id=owner).populate_existing().with_for_update().one_or_none()
        password = payload.password.get_secret_value()
        if user is None or not password.strip() or not verify_password(password, user.password_hash):
            raise HTTPException(403, "Check your current password.")
        # Use this transaction for the legacy tables too, never the separate pool.
        if db.get_bind().dialect.name == "postgresql":
            db.execute(text("DELETE FROM transaction_feedback WHERE user_id=:uid"), {"uid": owner})
        db.execute(text("DELETE FROM budgets WHERE user_id=:uid").bindparams(
            bindparam("uid", type_=SqlUUID(as_uuid=True))), {"uid": owner})
        for model in (Feedback, RefreshToken, Transaction):
            db.execute(delete(model).where(model.user_id == owner))
        db.execute(delete(User).where(User.id == owner))
        db.commit()
    except (SQLAlchemyError, ValueError):
        db.rollback()
        raise HTTPException(500, "Account deletion failed. Please retry.") from None
    return {"status": "deleted"}


def _matching_refresh_ids(active, token, token_id):
    candidates = active if token_id is None else active.filter(RefreshToken.id == token_id)
    # Legacy tokens could match multiple salted rows issued in the same second.
    return [
        row.id for row in candidates.with_entities(RefreshToken.id, RefreshToken.token_hash)
        if row.token_hash and verify_password(token, row.token_hash)
    ]


def _issue_token_pair(db: Session, user_id: UUID) -> TokenResponse:
    """Stage the refresh session in the same transaction as signup or rotation."""
    token_id = uuid4()
    refresh_token = create_refresh_token(user_id, token_id=token_id)
    db.add(RefreshToken(id=token_id, user_id=user_id, token_hash=hash_password(refresh_token)))
    version = db.get(User, user_id).security.get("version", 0)
    return TokenResponse(
        access_token=create_access_token(user_id, **({"version": version} if version else {})),
        refresh_token=refresh_token,
        expires_in=ACCESS_TOKEN_EXPIRE_MINUTES * 60,
    )


def _check_signup_identity(db: Session, payload: SignupRequest):
    existing = db.query(User).filter(
        (User.email_key == lookup("email", payload.email)) |
        (User.phone_key == lookup("phone", payload.phone))
    ).first()
    if existing is not None:
        raise HTTPException(status_code=400, detail="Unable to register with these details.")


# ── POST /auth/signup ────────────────────────────────────────────────
@router.post(
    "/signup",
    response_model=TokenResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a new user account",
)
def signup(
    payload: SignupRequest,
    db: Session = Depends(get_db),
):
    """Register a new user account.

    Args:
        payload: SignupRequest with name, email, phone, password.
        db: SQLAlchemy session.

    Returns:
        TokenResponse with access_token and refresh_token on success.

    Raises:
        HTTPException(400):
            - Duplicate email address or phone number
            - Password too short / invalid
    """
    throttle("signup", payload.email, 8)
    _check_signup_identity(db, payload)

    # Hash the password
    try:
        password_hash = hash_password(payload.password)
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e),
        )

    # Create the user
    user = User(
        email=payload.email,
        phone=payload.phone,
        first_name=payload.name or "",
        password_hash=password_hash,
    )

    db.add(user)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        # A concurrent signup may have claimed the email or phone since the check.
        _check_signup_identity(db, payload)
        raise

    tokens = _issue_token_pair(db, user.id)
    db.commit()
    return tokens


# ── POST /auth/login ────────────────────────────────────────────────
@router.post(
    "/login",
    response_model=TokenResponse,
    summary="Log in with email and password",
)
def login(
    payload: LoginRequest,
    db: Session = Depends(get_db),
):
    """Authenticate an existing user and issue tokens.

    Args:
        payload: LoginRequest with email, password.
        db: SQLAlchemy session.

    Returns:
        TokenResponse with access_token and refresh_token on success.

    Raises:
        HTTPException(401):
            - Invalid credentials (email not found or password mismatch)
    """
    # Look up user by email
    throttle("login", payload.email, 12)
    user = db.query(User).filter(User.email_key == lookup("email", payload.email)).with_for_update().first()
    if not user or user.email != payload.email:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    # Verify password
    if not verify_password(payload.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    tokens = _issue_token_pair(db, user.id)
    db.commit()
    return tokens


# ── POST /auth/refresh ───────────────────────────────────────────────
@router.post(
    "/refresh",
    response_model=TokenResponse,
    summary="Refresh access token using refresh token",
)
def refresh(
    payload: RefreshRequest,
    db: Session = Depends(get_db),
):
    """Exchange a refresh token for a new access token (and new refresh token).

    Refresh-token rotation: the used refresh token is revoked and a new
    one is issued. This prevents token reuse attacks.

    Args:
        payload: RefreshRequest with refresh_token.
        db: SQLAlchemy session.

    Returns:
        TokenResponse with new access_token and new refresh_token.

    Raises:
        HTTPException(401):
            - Missing or malformed refresh token
            - Expired refresh token
            - Revoked refresh token
            - Invalid refresh token format
    """
    refresh_token = payload.refresh_token
    if not refresh_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token required",
        )

    try:
        user_id, token_id = decode_refresh_identity(refresh_token)
    except InvalidTokenError:
        raise HTTPException(status_code=401, detail="Invalid or expired refresh token")

    if db.get(User, user_id) is None:
        raise HTTPException(status_code=401, detail="User not found")

    active = db.query(RefreshToken).filter(
        RefreshToken.user_id == user_id, RefreshToken.is_active.is_(True)
    )
    matching_ids = _matching_refresh_ids(active, refresh_token, token_id)
    if not matching_ids:
        raise HTTPException(status_code=401, detail="Invalid or revoked refresh token")

    # Serialize the consume/issue transaction with password resets. Keep the
    # expensive token verification outside the row lock.
    if not db.query(User).filter_by(id=user_id).populate_existing().with_for_update().first():
        raise HTTPException(401, "Sign in again")

    # Recheck active at write time. Only the request that consumes the token
    # may issue its replacement, even when two requests verified the same hash.
    consumed = active.filter(RefreshToken.id.in_(matching_ids)).update(
        {RefreshToken.is_active: False}, synchronize_session=False
    )
    if not consumed:
        raise HTTPException(status_code=401, detail="Invalid or revoked refresh token")

    tokens = _issue_token_pair(db, user_id)
    db.commit()
    return tokens


# ── POST /auth/logout ────────────────────────────────────────────────
@router.post(
    "/logout",
    summary="Log out the current user",
)
def logout(
    payload: LogoutRequest | None = Body(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Invalidate the current user's refresh token.

    After logging out, the user must re-authenticate (login) to get
    new tokens. The access token remains valid until its natural
    expiry (15 minutes), but no new requests should be authorized
    without a fresh login.

    Args:
        payload: Optional LogoutRequest with refresh_token for revocation.
        db: SQLAlchemy session.
        current_user: Injected by get_current_user dependency.

    Returns:
        JSON response `{"status": "success"}`.
    """
    active = db.query(RefreshToken).filter(
        RefreshToken.user_id == current_user.id, RefreshToken.is_active.is_(True)
    )
    if payload is not None and payload.refresh_token is not None:
        try:
            owner, token_id = decode_refresh_identity(payload.refresh_token)
        except InvalidTokenError:
            raise HTTPException(status_code=401, detail="Invalid refresh token")
        if owner != current_user.id:
            raise HTTPException(status_code=401, detail="Invalid refresh token")
        matching = _matching_refresh_ids(active, payload.refresh_token, token_id)
        if matching:
            active.filter(RefreshToken.id.in_(matching)).update(
                {RefreshToken.is_active: False}, synchronize_session=False
            )
            db.commit()
        return {"status": "success"}

    # Preserve the existing behavior for clients without a refresh-token body.
    rt_row = active.first()
    if rt_row:
        rt_row.is_active = False
        db.commit()

    return {"status": "success"}


# ── GET /auth/me ────────────────────────────────────────────────────
@router.get(
    "/me",
    response_model=UserProfile,
    summary="Get current authenticated user's profile",
)
def me(current_user: User = Depends(get_current_user)) -> UserProfile:
    """Return the profile of the currently authenticated user.

    This endpoint is protected — requires a valid Bearer token.

    Args:
        current_user: Injected by get_current_user dependency.

    Returns:
        UserProfile with the user's identity information.
    """
    return UserProfile(
        id=str(current_user.id),
        email=current_user.email,
        email_verified=current_user.security.get("verified", False),
        first_name=current_user.first_name or "",
        last_name=current_user.last_name or "",
    )
