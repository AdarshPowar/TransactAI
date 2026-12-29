"""Email possession checks and password recovery. No plaintext code is stored."""
import logging
import os
import re
import secrets
import smtplib
import ssl
import time
from email.message import EmailMessage

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import BaseModel, Field, SecretStr
from sqlalchemy.orm import Session

from .auth import hash_password
from .db import get_db
from .dependencies import get_current_user
from .limits import throttle
from .models import RefreshToken, User
from .schemas import SignupRequest
from .settings import secret
from .vault import lookup

router = APIRouter(prefix="/auth", tags=["Account security"])
log = logging.getLogger(__name__)
ACK = {"status": "accepted"}
MAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,63}")


class Address(BaseModel, extra="forbid"):
    email: str = Field(min_length=3, max_length=254)


class Code(BaseModel, extra="forbid"):
    code: SecretStr


class Reset(Address, Code):
    new_password: SecretStr


def mail_config():
    try:
        host, sender = os.environ["SMTP_HOST"], os.environ["SMTP_FROM"]
        if not host or not MAIL.fullmatch(sender):
            raise ValueError
        return host, int(os.getenv("SMTP_PORT", "465")), sender, secret("SMTP_USER"), secret("SMTP_PASSWORD")
    except (RuntimeError, ValueError, KeyError):
        raise HTTPException(503, "Email delivery is not configured.") from None


def deliver(config, destination, purpose, code):
    host, port, sender, username, password = config
    try:
        message = EmailMessage()
        message["Subject"] = "TransactAI password reset" if purpose == "reset" else "Verify your TransactAI email"
        message["From"], message["To"] = sender, destination
        message.set_content(f"Your TransactAI {purpose} code is {code}. It expires in 10 minutes. "
                            "Never share this code. Ignore this email if you did not request it.")
        with smtplib.SMTP_SSL(host, port, context=ssl.create_default_context(), timeout=10) as server:
            server.login(username, password)
            server.send_message(message)
    except Exception:
        # Do not log SMTP diagnostics, addresses or challenge data.
        log.error("account_email_delivery_failed")


def locked(db, **match):
    return db.query(User).filter_by(**match).populate_existing().with_for_update().one_or_none()


def issue(db, user, purpose, tasks, config):
    if not user or not user.email or not MAIL.fullmatch(user.email):
        return ACK
    state = user.security
    if (purpose == "reset") != bool(state.get("verified")):
        return ACK
    code = f"{secrets.randbelow(100000000):08d}"
    state["challenge"] = dict(purpose=purpose, expires=int(time.time()) + 600, remaining=5,
                              digest=lookup("challenge", user.id, purpose, code))
    destination = user.email
    user.revise(security=state)
    db.commit()
    tasks.add_task(deliver, config, destination, purpose, code)
    return ACK


def consume(db, user, purpose, code):
    state = user.security if user else {}
    pending = state.get("challenge", {})
    if (pending.get("purpose") == purpose and pending.get("expires", 0) > time.time()
            and pending.get("remaining", 0) > 0):
        if secrets.compare_digest(pending["digest"], lookup("challenge", user.id, purpose, code)):
            state.pop("challenge")
            return state
        pending["remaining"] -= 1
        if not pending["remaining"]:
            state.pop("challenge")
        user.revise(security=state)
        db.commit()
    raise HTTPException(400, "Invalid or expired code.")


@router.post("/verify/request", status_code=202)
def request_verification(tasks: BackgroundTasks, current=Depends(get_current_user), db: Session = Depends(get_db)):
    throttle("verify", current.id, 3, 600)
    return issue(db, locked(db, id=current.id), "verification", tasks, mail_config())


@router.post("/verify/confirm")
def verify(payload: Code, current=Depends(get_current_user), db: Session = Depends(get_db)):
    throttle("verify-check", current.id, 12, 600)
    user = locked(db, id=current.id)
    state = consume(db, user, "verification", payload.code.get_secret_value())
    user.revise(security={**state, "verified": True})
    db.commit()
    return {"status": "verified"}


@router.post("/reset/request", status_code=202)
def request_reset(payload: Address, tasks: BackgroundTasks, db: Session = Depends(get_db)):
    throttle("reset", payload.email, 3, 600)
    config = mail_config()
    return issue(db, locked(db, email_key=lookup("email", payload.email)), "reset", tasks, config)


@router.post("/reset/confirm")
def reset(payload: Reset, db: Session = Depends(get_db)):
    throttle("reset-check", payload.email, 12, 600)
    password = payload.new_password.get_secret_value()
    try:
        if password != password.strip() or len(password) > 256:
            raise ValueError
        SignupRequest.password_must_be_strong(password)
    except ValueError:
        raise HTTPException(422, "Use 8–256 characters with letters and digits and no outer spaces.") from None
    user = locked(db, email_key=lookup("email", payload.email))
    consume(db, user, "reset", payload.code.get_secret_value())
    user.reset_password(hash_password(password))
    db.query(RefreshToken).filter_by(user_id=user.id).delete(synchronize_session=False)
    db.commit()
    return {"status": "reset"}
