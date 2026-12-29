# backend/api/auth.py
# ── Authentication & Authorization Utilities ──────────────────────────────
# Uses argon2 for password hashing and PyJWT for token management.
# All functions are pure (no FastAPI dependencies) so they can be used
# in both sync and async contexts.

import time
from uuid import UUID, uuid4
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError, InvalidHashError
import jwt as pyjwt

from .config import JWT_SECRET_KEY, JWT_ALGORITHM, ACCESS_TOKEN_EXPIRE_MINUTES, REFRESH_TOKEN_EXPIRE_DAYS


# ── Argon2 Password Hasher ─────────────────────────────────────────────
# Module-level hasher so we configure argon2 params once at import time.
# This avoids re-initializing costs on every hash/verify call.

_password_hasher = None


def _get_hasher():
    """Lazily initialize the argon2 PasswordHasher with configured costs."""
    global _password_hasher
    if _password_hasher is None:
        from argon2.low_level import Type
        _password_hasher = PasswordHasher(
            time_cost=3,
            memory_cost=65536,
            parallelism=4,
            hash_len=32,
            type=Type.ID,
        )
    return _password_hasher


# ── Password Hashing ───────────────────────────────────────────────────

def hash_password(plain_text: str) -> str:
    """Hash a plaintext password using Argon2id.

    Args:
        plain_text: The password to hash.

    Returns:
        Argon2 hash string (e.g. '$argon2id$v=19$m=65536,t=3,p=4$...').

    Raises:
        ValueError: If the password is empty or None.
    """
    if not plain_text or not plain_text.strip():
        raise ValueError("Password must not be empty")
    hasher = _get_hasher()
    return hasher.hash(plain_text.strip())


def verify_password(plain_text: str, hashed: str) -> bool:
    """Verify a plaintext password against an Argon2 hash.

    Args:
        plain_text: The password to verify.
        hashed: The stored Argon2 hash.

    Returns:
        True if the password matches, False otherwise.

    Raises:
        ValueError: If inputs are invalid or hash is malformed.
    """
    if not plain_text or not hashed:
        raise ValueError("Password and hash must be provided")
    try:
        hasher = _get_hasher()
        return hasher.verify(hashed, plain_text.strip())
    except (VerifyMismatchError, InvalidHashError):
        return False
    except Exception as e:
        raise ValueError(f"Password verification failed: {e}") from e


# ── JWT Token Utilities ─────────────────────────────────────────────────

def _now_utc():
    """Return current UTC timestamp as integer seconds since epoch."""
    return int(time.time())


def _encode_jwt(payload: dict, expires_minutes: int | None = None) -> str:
    """Encode a JWT token with expiration.

    Args:
        payload: Dict of claims to encode.
        expires_minutes: Expiry time in minutes. If None, uses
            ACCESS_TOKEN_EXPIRE_MINUTES for access tokens or
            REFRESH_TOKEN_EXPIRE_DAYS * 24 * 60 for refresh tokens.

    Returns:
        Encoded JWT string.
    """
    to_encode = payload.copy()
    issued_at = _now_utc()
    expire = issued_at + (expires_minutes or ACCESS_TOKEN_EXPIRE_MINUTES) * 60
    to_encode.update({"exp": expire, "iat": issued_at})
    return pyjwt.encode(to_encode, JWT_SECRET_KEY, algorithm=JWT_ALGORITHM)


def create_access_token(subject: str | int | UUID, **extra_claims) -> str:
    """Create a short-lived JWT access token.

    Args:
        subject: The user identity (typically user ID as string or int).
        **extra_claims: Additional claims to embed in the token.

    Returns:
        Encoded JWT access token string.
    """
    payload = {**extra_claims, "sub": str(subject), "token_use": "access", "jti": str(uuid4())}
    return _encode_jwt(payload, expires_minutes=ACCESS_TOKEN_EXPIRE_MINUTES)


def create_refresh_token(subject: str | int | UUID, *, token_id: UUID | None = None, **extra_claims) -> str:
    """Create a refresh-token JWT with longer expiry.

    Args:
        subject: The user identity (typically user ID).
        **extra_claims: Additional claims to embed in the token.

    Returns:
        Encoded JWT refresh token string.
    """
    payload = {**extra_claims, "sub": str(subject), "token_use": "refresh", "jti": str(token_id or uuid4())}
    return _encode_jwt(
        payload, expires_minutes=REFRESH_TOKEN_EXPIRE_DAYS * 24 * 60
    )


def decode_jwt(token: str, verify_exp: bool = True) -> dict:
    """Decode and validate a JWT token.

    Args:
        token: The encoded JWT string.
        verify_exp: Whether to verify the token's expiration time.

    Returns:
        Decoded payload dict.

    Raises:
        pyjwt.ExpiredSignatureError: If the token is expired and
            verify_exp is True.
        pyjwt.InvalidTokenError: If the token is invalid.
    """
    return pyjwt.decode(
        token, JWT_SECRET_KEY, algorithms=[JWT_ALGORITHM],
        options={"verify_exp": verify_exp, "require": ["exp"] if verify_exp else []},
    )


def _uuid_claim(payload: dict, name: str) -> UUID:
    value = payload.get(name)
    if not isinstance(value, str):
        raise pyjwt.InvalidTokenError(f"Missing or invalid {name} claim")
    try:
        return UUID(value)
    except ValueError as exc:
        raise pyjwt.InvalidTokenError(f"Invalid {name} claim") from exc


def decode_user_id(token: str) -> UUID:
    """Return the verified access token's user ID."""
    return access_identity(token)[0]


def access_identity(token: str) -> tuple[UUID, int]:
    payload = decode_jwt(token)
    if "token_use" not in payload:
        # Previously issued access tokens had only sub, iat and exp. Their
        # lifetime distinguishes them from the old long-lived refresh tokens.
        issued_at, expires = payload.get("iat"), payload.get("exp")
        if not isinstance(issued_at, int) or not isinstance(expires, int):
            raise pyjwt.InvalidTokenError("Missing token lifetime")
        lifetime = expires - issued_at
        access_limit = ACCESS_TOKEN_EXPIRE_MINUTES * 60
        # The old issuer read the clock twice, possibly a second apart.
        shortest_legacy_refresh = REFRESH_TOKEN_EXPIRE_DAYS * 86400 - 1
        if not 0 < lifetime <= access_limit or lifetime >= shortest_legacy_refresh:
            raise pyjwt.InvalidTokenError("Expected an access token")
    elif payload["token_use"] != "access":
        raise pyjwt.InvalidTokenError("Expected an access token")
    return _uuid_claim(payload, "sub"), payload.get("version", 0)


def decode_refresh_identity(token: str) -> tuple[UUID, UUID | None]:
    """Older refresh tokens lack a row ID and must be matched by stored hash."""
    payload = decode_jwt(token)
    user_id = _uuid_claim(payload, "sub")
    if "token_use" not in payload:
        return user_id, None
    if payload["token_use"] != "refresh":
        raise pyjwt.InvalidTokenError("Expected a refresh token")
    return user_id, _uuid_claim(payload, "jti")


# ── Token Type Detection ───────────────────────────────────────────────

def get_token_subject(token: str) -> str | None:
    """Extract the 'sub' (subject) claim from a JWT token without
    verifying expiration. Useful for identifying a user from a token
    that may be revoked or expired.

    Args:
        token: The encoded JWT string.

    Returns:
        The subject claim value as string, or None if the token is
        malformed.
    """
    try:
        payload = decode_jwt(token, verify_exp=False)
        return payload.get("sub")
    except Exception:
        return None


# ── Revocation Support ─────────────────────────────────────────────────
# In-memory set of revoked JTI (JWT ID) values. In production this would
# be a Redis cache or DB table. Kept in-memory for Phase 1 simplicity;
# the refresh-token DB table (Phase 1 db.py changes) provides the
# persistent revocation layer.

_revoked_tokens: set[str] = set()


def is_token_revoked(jti: str) -> bool:
    """Check whether a JWT ID has been revoked.

    Args:
        jti: The JWT 'jti' claim value.

    Returns:
        True if the token has been explicitly revoked.
    """
    return jti in _revoked_tokens


def revoke_token(jti: str) -> None:
    """Mark a JWT ID as revoked.

    Args:
        jti: The JWT 'jti' claim value to revoke.
    """
    _revoked_tokens.add(jti)


def revoke_all_user_tokens(user_id: str) -> None:
    """Revoke all active JWTs for a given user.

    In Phase 1 this is a no-op (revocation is handled by the
    refresh_tokens DB table). This function is a placeholder for
    Phase 2 / Redis-integration.
    """
    pass  # revocation is handled by refresh_tokens table


# ── Convenience: extract user claims from a request ────────────────────
# These are intentionally minimal — FastAPI dependencies in
 # dependencies.py use these utilities.
