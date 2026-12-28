# api/crud.py
from .models import Transaction
from sqlalchemy.orm import Session
from .schemas import TransactionCreate
from .ledger import WITHHELD
from core.merchants import safe_merchant

def save_transaction(db: Session, data: TransactionCreate):
    txn = Transaction(raw_text=WITHHELD, amount=data.amount, txn_time=data.txn_time,
                      receiver_name=safe_merchant(data.receiver_name),
                      predicted_category=data.predicted_category, source=data.source)
    db.add(txn)
    db.commit()
    db.refresh(txn)  
    return txn
