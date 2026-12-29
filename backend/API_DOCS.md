# TransactAI backend integration

Use HTTPS for real accounts. The local development server normally listens on `http://127.0.0.1:8000`. Check `GET /health/live` for process liveness and `GET /ready` for database, encryption configuration and classifier readiness.

## Sessions

The deployed router uses the double `/auth/auth` prefix. Send JSON with `Content-Type: application/json`.

- `POST /auth/auth/signup` accepts `name`, `email`, `phone` and `password`. `POST /auth/auth/login` accepts `email` and `password`.
- Send `Authorization: Bearer <access_token>` on ledger requests. The backend determines the owner from the access token. Never include a user ID to select an account.
- `POST /auth/auth/refresh` accepts `{"refresh_token":"<current refresh token>"}`. Serialize refresh requests and replace both tokens together. An old refresh token receives HTTP 401 after rotation.
- `GET /auth/auth/me` returns the signed-in profile. `POST /auth/auth/logout` takes the bearer token and a refresh token in the body.

## Submit a bank event

`POST /classify` accepts either a bank SMS in `sms_text`, the existing `message` field, or `notification_text` with an optional `notification_title`. Use one format per request. Include the status in the submitted text so a failed or pending payment cannot look like a completed one. Only submit authorized, minimized bank events. Keep personal messages, authentication codes, account numbers and unnecessary balance details off the server.

```json
{
  "notification_title": "Payment successful",
  "notification_text": "Paid INR 320.50 to Uber via UPI",
  "event_id": "example-payment-47",
  "sms_received_at": "2025-06-01T00:03:57+05:30"
}
```

For an SMS, the equivalent example is

```json
{
  "sms_text": "INR 320.50 debited at Uber",
  "event_id": "example-payment-47",
  "sms_received_at": "2025-06-01T00:03:57+05:30"
}
```

Use a stable event ID of up to 160 characters across retries and sources. Give separate purchases distinct IDs. A recognized bank reference takes precedence. The existing `bank-sha256:` projection is also supported. A refund may reuse the original bank reference. Without a reference or an event ID, identical normalized text can collapse separate transactions. Include a time zone to preserve the receiving device’s calendar month. Omit the timestamp only when server time is appropriate.

| Response status | Meaning and client action |
| --- | --- |
| `saved` | Use the returned `id`, `amount`, `transaction_type`, `category`, `receiver` and `confidence`. A retry with `duplicate: true` refers to the existing row. Refresh totals from the backend. |
| `ignored` | No posting. Discard the event. |
| `needs_review` | There is no single reliable posting amount. Ask the user to check it before manual entry. |
| `low_confidence` | No posting. Review the suggested options. Check the direction if it is unknown. |

HTTP 409 indicates conflicting details for an existing reference. Reconcile the existing entry. HTTP 422 indicates invalid fields. Honor `Retry-After` on HTTP 429. After a transient failure, reuse the same event ID.

## Corrections and history

- `POST /manual-category` accepts `message`, `category` and the original event ID and receipt time. Supply the same combined title and body for a reviewed notification. A submitted amount cannot override an amount parsed from the message.
- `POST /transactions/{id}/category` with `{"category":"Taxi"}` changes an existing entry without creating another posting. `POST /add-category` validates a new label. A manual save or correction persists it for that user.
- `POST /transactions/manual` accepts a positive decimal `amount`, `category`, `direction`, zoned `occurred_at`, and a unique `event_id` of 64 lowercase hexadecimal characters.
- `GET /transactions?year=2025&month=6&limit=50` returns `results`, the page `count`, `available_months` and `next_cursor`. Pass the cursor as `after` with the same filters. Category filtering is case-sensitive.
- `GET /summary` covers all history. `GET /insights/monthly?year=2025&month=6` covers one month. Spending includes expenses only. Net cash flow equals income plus refunds minus expenses. Transfers and cash withdrawals have separate totals.

## Storage and classification

Python parses amounts as decimals and determines direction before saving. The merchant catalog, rules and trained classifier supply categories. Preserve returned category strings and support manual labels. Even high-confidence predictions can be wrong, so let users correct saved categories.

New automatic postings retain a recognized catalog name or `Unknown`. The server processes the submitted text in memory. New ledger and feedback entries use `[not retained]` for raw messages and leave cleaned text empty. History always withholds raw text. Legacy encrypted records can still contain historical messages.

Profile fields, transaction details, budgets and feedback use AES-GCM with keys held separately from PostgreSQL. Row IDs, ownership links, record creation times, keyed lookup fields and credential hashes remain available to the database. Never log tokens, request bodies or raw bank messages.

Use `python backend/evaluate_phase5.py`, `python backend/evaluate_phase5.py --additional` and `python backend/evaluate_notifications.py` from the repository root to evaluate the packaged pipeline. `python backend/evaluate_current_model.py` evaluates the transformer alone and reports which workbook labels it cannot score. These checks do not train the model. `/retrain-model` is a development-only operation and is unavailable in production.
