"""Synthetic INR examples. The parser must never take a number from a model."""
from decimal import Decimal

import pytest

from backend.core.ledger import transaction_key, transaction_type
from backend.core.preprocessor import extract_amount


@pytest.mark.parametrize("message, expected", [
    ("A/c XX1234 debited by Rs 350.00 at Swiggy. Available balance Rs 1500.", "350.00"),
    ("Acct 123456 debited INR 1,250; UPI Ref: 123456789101. Avbl Bal 1,555", "1250"),
    ("A/c 4321 credited with Rs.1,25,000.75. New balance: INR 3,12,498.00", "125000.75"),
    ("Card ending in 4321 was used for INR 1,250,000.50 at MART", "1250000.50"),
    ("UPI Ref No: 987654321123. Paid ₹500 to 9988776655", "500"),
    ("Txn ID: AB123456. 31/01/26 12:45:10 INR499.90 spent at Store", "499.90"),
    ("Avail Bal Rs 5000.00. Rs. 20 paid via UPI", "20"),
    ("Rs 450.10 debited. Fee Rs 5.00, GST Rs 0.90", "450.10"),
    ("₹1,25,000/- was credited to account 12345678", "125000"),
    ("Received 123.4 INR from a friend", "123.40"),
    ("Paid 499.50 at the bakery on 31-03-2026", "499.50"),
    ("A/c XX7777 credited by 455.40 on 05/09/2025", "455.40"),
    ("Rs. 0.01 credited. Ref 888888", "0.01"),
    ("Your account was debited by Rs 9,99,99,99,999.99", "9999999999.99"),
    ("Paid ₹ 150.00 (INR 150) on 02/02", "150"),
    ("Salary credited: INR\u00a050,000.00; Avl Bal: Rs 65,000", "50000"),
    ("500 rupees paid to Shop 42", "500"),
    ("Refund of Rs. 20.25 credited against UPI ref 987654321000", "20.25"),
    ("Rs 200 debited from a/c 9087. If not you call 18001234567", "200"),
    ("Debit card 1234: transaction amount INR 700.50, credit limit Rs 50000", "700.50"),
    ("Paid₹421.75 to shop. Available balance INR. 7700.12", "421.75"),
    ("A/c XX 1234 debited INR.350 available balance Rs 1000", "350"),
    ("Rs 80 debited from Card ** 5678. UTR 748383923831", "80"),
    ("Paid 249.75 on 2026-11-01. Balance Rs 5000", "249.75"),
])
def test_only_transaction_amount(message, expected):
    amount = extract_amount(message)
    assert isinstance(amount, Decimal)
    assert amount == Decimal(expected)


@pytest.mark.parametrize("message", [
    "", "A/c XX1234", "Account 1234 debited; UTR 124567890123", "Card ending 9876 debited",
    "Txn ID: 123456. UPI Ref 123456789012", "OTP 222111 for purchase of Rs 99",
    "Your available balance is ₹8,234.70", "Current credit limit: INR 85000",
    "UPI sent to 9876543210", "Sent 9876543210", "Paid on 22/09/2025 11:42:30",
    "Payment made on 2025-12-15: ref 69278221", "Rs. 800 payment failed",
    "Your account will be debited by Rs 850", "Pending payment INR 350",
    "Debit of Rs 500 declined. Avl balance Rs 300", "Payment request for Rs 400 from merchant",
    "Bill payment due Rs 999", "Refund initiated for Rs 500", "INR 0 debited",
    "Paid INR 12,34.56", "Paid Rs 1,234.567", "Paid Rs 1,00,00,00,0000",
    "Paid INR 10000000000.00", "Paid ₹300 and ₹400", "Rs. 100 debited. INR 200 credited.",
    "Paid 12:30", "Your balance is 5555.00", "Rs 2 lakh credited", "Paid Rs -120",
    "Paid -120", "USD 200 debited", "Txn 123456 debited", "A/c XX 1234 credited",
    "Paid 250 at cafe and INR 450 at store", "Get cashback up to ₹750 on payment",
    "Debit request for INR 550", "Refund requested for Rs 150", "Paid INR .50",
])
def test_ambiguous_invalid_or_non_posting_returns_none(message):
    assert extract_amount(message) is None


@pytest.mark.parametrize("message, expected", [
    ("Your salary of INR 50000 has been credited", "income"),
    ("INR 100 received via UPI", "income"),
    ("INR 20 credited as a refund for a purchase", "refund"),
    ("INR 30 debited, transaction reversed", "refund"),
    ("Rs 100 debited for self transfer", "transfer"),
    ("Cash withdrawal of Rs 2500 from ATM", "cash_withdrawal"),
    ("Rs 200 paid using your credit card", "expense"),
    ("Rs 80 debited from A/c xx34 and Shop credited", "expense"),
    ("INR 80 at Shop", "unknown"),
    ("INR 500 payment declined", "ignored"),
])
def test_direction_uses_posting_text(message, expected):
    assert transaction_type(message) == expected


def test_event_identity_precedence():
    debit = transaction_key("Rs 100 debited UPI Ref No: 123456789012", "expense", "sms-1")
    assert debit == transaction_key("Paid ₹100 to Food Store. UTR 123456789012", "expense", "app-2")
    assert debit == transaction_key("Paid ₹100. Ref: ORDER998822 UTR 123456789012", "expense")
    assert debit != transaction_key("Refund ₹100 UTR 123456789012", "refund")
    assert transaction_key("  Paid  Rs 50 ", "expense") == transaction_key("paid rs 50", "expense")
    assert transaction_key("Paid Rs 50", "expense", "one") != transaction_key("Paid Rs 50", "expense", "two")
