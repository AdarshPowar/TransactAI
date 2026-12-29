"""Only metadata, keyed indexes, credential hashes and sealed rows are mapped."""
import uuid

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.sql import func
from sqlalchemy.orm import relationship

from .db import Base
from .vault import BINDINGS, FIELDS, PROFILE_STATE, open_record, seal_record


class EncryptedRow:
    """Private properties are decrypted lazily and updated only by resealing a whole row."""
    id = Column(UUID(as_uuid=True), primary_key=True)
    sealed = Column(Text, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    def __init__(self, **values):
        table = self.__tablename__
        self.id = values.pop("id", None) or uuid.uuid4()
        for field in ("user_id", "transaction_id", "password_hash", "created_at"):
            if field in values:
                setattr(self, field, values.pop(field))
        if table == "transactions":
            values.setdefault("sender_name", "You")
            values.setdefault("source", "mobile")
        self._seal(values)

    def stored(self):
        return {name: getattr(self, name) for name in (*BINDINGS[self.__tablename__], "sealed")}

    def _seal(self, values):
        table = self.__tablename__
        if not values.keys() <= set(FIELDS[table]) | (PROFILE_STATE if table == "users" else set()):
            raise ValueError("Unsupported private field")
        if table == "transactions" and values.get("transaction_type") not in {
            None, "income", "expense", "refund", "transfer", "cash_withdrawal"
        }:
            raise ValueError("Invalid transaction type")
        for field, value in seal_record(table, self.stored(), values).items():
            setattr(self, field, value)

    def _data(self):
        row = self.stored()
        if self.__dict__.get("_snapshot") != row:
            self._clear_values = open_record(self.__tablename__, row)
            self._snapshot = row
        return self._clear_values

    def revise(self, **changes):
        self._seal({**self._data(), **changes})

    def verify_storage(self):
        self._data()


def private(name):
    return property(lambda row: row._data()[name])


class Transaction(EncryptedRow, Base):
    __tablename__ = "transactions"
    __table_args__ = (UniqueConstraint("user_id", "dedup_key", name="uq_transactions_owner_event"),)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), index=True)
    user = relationship("User", back_populates="transactions")
    dedup_key = Column(String(64))
    raw_text = private("raw_text")
    clean_text = private("clean_text")
    amount = private("amount")
    transaction_type = private("transaction_type")
    sender_name = private("sender_name")
    sender_phone = private("sender_phone")
    receiver_name = private("receiver_name")
    receiver_phone = private("receiver_phone")
    txn_time = private("txn_time")
    predicted_category = private("predicted_category")
    confidence = private("confidence")
    source = private("source")


class Feedback(EncryptedRow, Base):
    __tablename__ = "feedback"
    transaction_id = Column(UUID(as_uuid=True), ForeignKey("transactions.id"), unique=True)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"))
    user = relationship("User", back_populates="feedback_rows")
    message = private("message")
    clean_text = private("clean_text")
    amount = private("amount")
    receiver_name = private("receiver_name")
    chosen_category = private("chosen_category")


class User(EncryptedRow, Base):
    __tablename__ = "users"
    email_key = Column(String(64), unique=True)
    phone_key = Column(String(64), unique=True, nullable=False)
    password_hash = Column(String(255), nullable=False)

    first_name = private("first_name")
    last_name = private("last_name")
    gender = private("gender")
    email = private("email")
    phone = private("phone")

    @property
    def security(self):
        return dict(self._data().get("security", {}))

    def reset_password(self, password_hash):
        # The password hash is authenticated as part of the profile binding.
        values = self._data()
        state = self.security
        state.pop("challenge", None)
        state["version"] = state.get("version", 0) + 1
        self.password_hash = password_hash
        self._seal({**values, "security": state})

    transactions = relationship("Transaction", order_by=Transaction.created_at, back_populates="user")
    refresh_tokens = relationship("RefreshToken", order_by="RefreshToken.created_at", back_populates="user")
    feedback_rows = relationship("Feedback", back_populates="user")


class RefreshToken(Base):
    __tablename__ = "refresh_tokens"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)

    user_id = Column(
        UUID(as_uuid=True),
        ForeignKey("users.id"),
        nullable=False,
        index=True,
    )

    token_hash = Column(
        String(128),
        nullable=False,
    )  # Argon2id hash of the raw refresh-token JWT string

    is_active = Column(
        Boolean,
        nullable=False,
        default=True,
    )  # soft-delete: True = valid, False = revoked/rotated

    created_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
    )

    expires_at = Column(
        DateTime(timezone=True),
        nullable=True,
    )

    # Relationship back to user
    user = relationship("User", back_populates="refresh_tokens")
