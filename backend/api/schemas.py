# api/schemas.py
from pydantic import BaseModel, Field, validator
from typing import Optional
from datetime import datetime


# ── Transaction Schemas (unchanged from original) ──────────────────────
class TransactionCreate(BaseModel):
    raw_text: str
    clean_text: Optional[str]
    amount: Optional[float]
    sender_name: Optional[str]
    receiver_name: Optional[str]
    sender_phone: Optional[str]
    receiver_phone: Optional[str]
    txn_time: Optional[datetime]
    predicted_category: Optional[str]
    confidence: Optional[float]
    source: Optional[str] = "mobile"
    payment_app: Optional[str] = None


class TransactionResponse(TransactionCreate):
    id: str
    created_at: datetime

    class Config:
        orm_mode = True


# ── Authentication Schemas ─────────────────────────────────────────────
class SignupRequest(BaseModel):
    """Input for user registration."""

    name: Optional[str] = Field(
        default=None,
        description="User's full name. Optional — can be set later in profile.",
    )
    email: str = Field(
        description="User's email address. Used as the unique identifier.",
    )
    phone: str = Field(description="Phone number with up to 15 digits and an optional leading +.")
    password: str = Field(
        description="User's password. Minimum 8 characters, at least 1 letter and 1 digit.",
    )

    @validator("phone", pre=True, allow_reuse=True)
    def normalize_phone(cls, value):
        if not isinstance(value, str):
            raise ValueError("Phone number must be a string")
        digits = value.strip().removeprefix("+")
        if not digits.isascii() or not digits.isdigit() or len(digits) > 15:
            raise ValueError("Phone number must contain 1 to 15 digits")
        return digits

    @validator("password", allow_reuse=True)
    def password_must_be_strong(cls, v: str) -> str:
        if len(v) < 8:
            raise ValueError("Password must be at least 8 characters long")
        if not any(c.isalpha() for c in v):
            raise ValueError("Password must contain at least one letter")
        if not any(c.isdigit() for c in v):
            raise ValueError("Password must contain at least one digit")
        return v


class LoginRequest(BaseModel):
    """Input for user login."""

    email: str = Field(description="User's email address")
    password: str = Field(description="User's password")


class RefreshRequest(BaseModel):
    """Input for token refresh.

    The refresh_token is a JWT string sent in the request body.
    """
    refresh_token: str = Field(description="Valid refresh token JWT string")


class FeedbackRequest(BaseModel):
    """Input for feedback submission.

    The feedback_text is the original message, and chosen_category
    is the user-selected category for model retraining.
    """
    feedback_text: str = Field(description="The original transaction message")
    chosen_category: str = Field(description="The corrected category label")
    amount: Optional[float] = Field(
        default=None, description="Transaction amount"
    )
    receiver: Optional[str] = Field(
        default=None, description="Receiver phone or name"
    )


class LogoutRequest(BaseModel):
    """Input for user logout.

    Optional refresh_token field — if provided, the refresh token
    is explicitly revoked in the DB. If omitted, the current user's
    active refresh token is still revoked via the get_current_user
    dependency chain.
    """
    refresh_token: Optional[str] = Field(
        default=None,
        description="Optional refresh token to revoke on logout.",
    )


class TokenResponse(BaseModel):
    """Response returned by signup, login, and refresh endpoints."""

    access_token: str = Field(description="Short-lived JWT access token")
    refresh_token: str = Field(description="Long-lived JWT refresh token")
    token_type: str = Field(default="bearer", description="Token type")
    expires_in: int = Field(
        description="Access token lifetime in seconds"
    )


class UserProfile(BaseModel):
    """Public profile view of a user — returned by GET /auth/me."""

    id: str = Field(description="User's unique identifier (UUID as string)")
    email: str = Field(description="User's email address")
    first_name: str = Field(default="", description="User's first name")
    email_verified: bool = False
    last_name: str = Field(default="", description="User's last name")

    class Config:
        from_attributes = True


# ── Internal user schema ───────────────────────────────────────────────
class _UserInternal(BaseModel):
    """Internal user schema — mirrors DB fields; password_hash never
    serialized to public APIs.

    Used by auth routes for consistent data transfer without exposing
    sensitive fields.
    """
    id: str
    email: str
    first_name: Optional[str] = None
    last_name: Optional[str] = None
    password_hash: str  # noqa: A002 — internal only
    created_at: datetime

    class Config:
        arbitrary_types_allowed = True


# ── Date/time helpers ──────────────────────────────────────────────────
def format_utc(dt: datetime) -> str:
    """Format a datetime as ISO 8601 UTC string."""
    return dt.replace(microsecond=0).isoformat() + "Z"
