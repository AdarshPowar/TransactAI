# backend/api/dependencies.py
# FastAPI Dependency Injectors for Authentication ────────────────────────────────────
# These are reusable dependencies that FastAPI routes use to extract
# the current authenticated user from the Authorization: Bearer <jwt> header.

from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jwt import ExpiredSignatureError, InvalidTokenError
from sqlalchemy.orm import Session
from typing import Optional

from .auth import access_identity
from .db import get_db
from .models import User


# HTTP Bearer scheme — extracts credentials from Authorization header
bearer_scheme = HTTPBearer(auto_error=False)


def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> User:
    """FastAPI dependency that returns the current authenticated User.

    Dependency chain:
    1. Checks for `Authorization: Bearer <jwt>` header
    2. Decodes the JWT and validates signature/expiry
    3. Looks up the User record from the DB
    4. Raises HTTP 401 if any step fails

    Args:
        request: FastAPI request object.
        credentials: Parsed Bearer token from the Authorization header.
        db: SQLAlchemy session dependency.

    Returns:
        User ORM instance if authentication succeeds.

    Raises:
        HTTPException(401, detail="Not authenticated"):
            - Missing or malformed Authorization header
            - Invalid JWT signature or expired token
            - User not found in database
    """
    if credentials is None:
        raise HTTPException(status_code=401, detail="Not authenticated")

    try:
        user_id, version = access_identity(credentials.credentials)
    except ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Token has expired")
    except InvalidTokenError:
        raise HTTPException(status_code=401, detail="Invalid token")

    # Look up user in database
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=401, detail="User not found")

    user.verify_storage()
    if user.security.get("version", 0) != version:
        raise HTTPException(401, "Sign in again")
    return user


def get_current_user_optional(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(
        HTTPBearer(auto_error=False)
    ),
    db: Session = Depends(get_db),
) -> Optional[User]:
    """Like `get_current_user` but returns None instead of raising 401
    when no Authorization header is present.

    Useful for endpoints that work both with and without auth.

    Args:
        credentials: Optional Bearer token.
        db: SQLAlchemy session.

    Returns:
        User instance if authenticated, None otherwise.
    """
    if credentials is None:
        return None
    try:
        user_id, version = access_identity(credentials.credentials)
    except InvalidTokenError:
        return None
    user = db.get(User, user_id)
    return user if user and user.security.get("version", 0) == version else None


def has_role(user: User, role_name: str) -> bool:
    """Check whether a user has a particular role.

    Phase 1 note: Stub — always returns True. Full RBAC in Phase 2.
    """
    return True
