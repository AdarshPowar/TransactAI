"""Privacy checks use the same isolated, migrated PostgreSQL fixture as the ledger."""
from contextlib import closing
from hashlib import sha256
from pathlib import Path
import secrets
import shutil
import subprocess

import psycopg2
import pytest
from sqlalchemy import text

from backend.tests.test_phase3_ledger import ledger_api, post
from backend.tests.test_phase2_mobile import live_api
from backend.api.migrate import upgrade, provision_api

pytestmark = pytest.mark.usefixtures("postgres_cluster")

AUTH = "/auth/auth/"
DELETE = AUTH + "delete-account"
PASSWORD = "Fixture-password-123!"
CONFIRM = {"password": PASSWORD, "confirmation": "DELETE"}
SMS = "A/c XX9988 debited by INR 213.25 at Swiggy. UTR 212111070809 Avl Bal Rs 6777."
TABLES = ("users", "transactions", "feedback", "transaction_feedback", "budgets", "refresh_tokens")


def counts(engine, owner):
    with engine.connect() as db:
        return {table: db.scalar(text(f"SELECT count(*) FROM {table} WHERE "
                                      + ("id" if table == "users" else "user_id") + "=:uid"),
                                 {"uid": owner}) for table in TABLES}


def populate(http, headers):
    owner = http.get(AUTH + "me", headers=headers).json()["id"]
    post(http, headers, SMS)
    for path, body in [
        ("/manual-category", {"message": SMS, "clean_text": SMS, "category": "Dining"}),
        ("/feedback", {"raw_text": SMS, "predicted": "Food", "corrected": "Dining", "confidence": 0.9}),
        ("/budget/set", {"year": 2026, "month": 12, "category": "Dining", "amount": 400}),
    ]:
        assert http.post(path, headers=headers, json=body).status_code == 200
    return owner


def test_public_policy_and_deletion(isolated_api):
    http, _ = isolated_api
    policy = http.get("/privacy")
    assert policy.status_code == 200 and "TransactAI Privacy Policy" in policy.text
    assert 'href="/delete-account"' in policy.text
    page = http.get("/delete-account")
    assert 'pattern="DELETE"' in page.text and 'type="password"' in page.text
    assert "frame-ancestors 'none'" in page.headers["content-security-policy"]
    script = http.get("/delete-account.js")
    assert "send('login'" in script.text and "send('delete-account'" in script.text
    assert "localStorage" not in script.text and "sessionStorage" not in script.text
    assert all(r.headers["cache-control"] == "no-store" for r in (policy, page, script))
    root = Path(__file__).resolve().parents[2]
    assert (root / "backend/api/privacy.txt").read_text("utf8") == (
        root / "frontend/transact_ai_mobile/assets/privacy.txt").read_text("utf8")


def test_projection_replay_and_actual_storage(ledger_api):
    http, engine, alice, _, _ = ledger_api
    assert engine.dialect.name == "postgresql"
    owner = populate(http, alice)
    key = sha256(b"bank:posting:212111070809").hexdigest()
    result = post(http, alice, "Paid INR 213.25 at Swiggy", event_id="bank-sha256:" + key)
    assert result["duplicate"] and result["amount"] == 213.25
    with engine.connect() as db:
        from api.vault import open_record

        def owned(table):
            column = "id" if table == "users" else "user_id"
            row = db.execute(text(f"SELECT * FROM {table} WHERE {column}=:uid"), {"uid": owner}).mappings().one()
            assert row["sealed"].startswith("v1.")
            return open_record(table, row)

        txn = owned("transactions")
        assert (txn["raw_text"], txn["clean_text"], txn["receiver_name"], txn["dedup_key"]) == (
            "[not retained]", None, "Swiggy", key)
        correction = owned("feedback")
        assert (correction["message"], correction["clean_text"]) == ("[not retained]", None)
        legacy = db.execute(text("SELECT * FROM transactions WHERE user_id IS NULL")).mappings()
        assert sum(open_record("transactions", row)["raw_text"].startswith("Legacy sample ") for row in legacy) == 7
        assert db.scalar(text("SELECT count(*) FROM feedback WHERE user_id IS NULL")) == 3
        assert owned("transaction_feedback")["original_text"] == "[not retained]"
        user = owned("users")
        name, email, phone = user["first_name"], user["email"], user["phone"]
        password = db.scalar(text("SELECT password_hash FROM users WHERE id=:uid"), {"uid": owner})
        assert (name, email, phone) == ("alice", "alice@example.test", "12025550105")
        assert password.startswith("$argon2id$") and PASSWORD not in password
        assert all(value.startswith("$argon2id$") for value in db.scalars(text("SELECT token_hash FROM refresh_tokens")))
        for table in TABLES:
            data = db.scalar(text(f"SELECT json_agg(t)::text FROM {table} t"))
            assert not any(marker in data for marker in ["XX9988", "212111070809", "Avl Bal",
                           "alice@example.test", "12025550105", "Swiggy", "213.25", "Legacy sample", key])
    for path in ("/transactions", "/summary"):
        assert "XX9988" not in http.get(path, headers=alice).text


def test_no_message_leak_in_review_or_label_fields(ledger_api):
    http, engine, alice, _, model = ledger_api
    model.predict.return_value = {"category": "Other", "confidence": 0.22}
    message = "Paid Rs 100 to Confidential Person 556677 at private@bank"
    result = post(http, alice, message)
    assert result["status"] == "low_confidence" and result["receiver"] == "Unknown"
    assert "clean_text" not in result and "Confidential" not in str(result)
    for field in [{"receiver": "private@bank"}, {"category": SMS}]:
        assert http.post("/manual-category", headers=alice, json={
            "message": SMS, "category": "Food", **field}).status_code == 422
    assert http.post("/feedback", headers=alice, json={
        "raw_text": SMS, "predicted": "Food", "corrected": SMS, "confidence": 0.9}).status_code == 422
    with engine.connect() as db:
        assert db.scalar(text("SELECT count(*) FROM transactions WHERE user_id IS NOT NULL")) == 0


def test_deletion_rejects_forgery_and_requires_confirmation(ledger_api):
    http, engine, alice, bob, _ = ledger_api
    owner = populate(http, alice)
    other = http.get(AUTH + "me", headers=bob).json()["id"]
    before = counts(engine, owner)
    assert http.post(DELETE, json=CONFIRM).status_code in (401, 403)
    for fields, expected in [({"user_id": other}, 422), ({"password": "wrong"}, 403),
                             ({"password": ""}, 403), ({"confirmation": "no"}, 422)]:
        response = http.post(DELETE, headers=alice, json={**CONFIRM, **fields})
        assert response.status_code == expected
        assert PASSWORD not in response.text
    assert counts(engine, owner) == before


def test_two_users_delete_all_sessions_and_reregister(ledger_api):
    http, engine, alice, bob, _ = ledger_api
    owner, other = populate(http, alice), populate(http, bob)
    before = counts(engine, other)
    assert all(before.values())
    credentials = {"email": "alice@example.test", "password": PASSWORD}
    session = http.post(AUTH + "login", json=credentials).json()
    rotated = http.post(AUTH + "refresh", json={"refresh_token": session["refresh_token"]}).json()
    assert counts(engine, owner)["refresh_tokens"] == 3
    headers = {"Authorization": "Bearer " + rotated["access_token"]}
    assert http.post(DELETE, headers=headers, json=CONFIRM).json() == {"status": "deleted"}
    assert not any(counts(engine, owner).values())
    assert counts(engine, other) == before
    assert http.get("/summary", headers=bob).json()["total_spent"] == 213.25
    for old in (alice, headers):
        assert http.get(AUTH + "me", headers=old).status_code == 401
    for old in (rotated, session):
        assert http.post(AUTH + "refresh", json={"refresh_token": old["refresh_token"]}).status_code == 401
    assert http.post(AUTH + "login", json=credentials).status_code == 401
    signup = http.post(AUTH + "signup", json={**credentials, "phone": "+12025550105", "name": "alice"})
    assert signup.status_code == 201
    new = {"Authorization": "Bearer " + signup.json()["access_token"]}
    assert http.get("/summary", headers=new).json()["total_transactions"] == 0


def test_failure_at_last_delete_rolls_back_every_table(ledger_api):
    http, engine, alice, _, _ = ledger_api
    owner = populate(http, alice)
    before = counts(engine, owner)
    assert all(before.values())
    with engine.begin() as db:
        db.execute(text("CREATE TABLE synthetic_blocker (owner uuid REFERENCES users(id))"))
        db.execute(text("INSERT INTO synthetic_blocker VALUES (:owner)"), {"owner": owner})
    result = http.post(DELETE, headers=alice, json=CONFIRM)
    assert result.status_code == 500 and "synthetic_blocker" not in result.text
    assert counts(engine, owner) == before
    with engine.begin() as db:
        db.execute(text("DROP TABLE synthetic_blocker"))
    assert http.post(DELETE, headers=alice, json=CONFIRM).status_code == 200
    assert not any(counts(engine, owner).values())


def test_production_role_can_delete_but_cannot_change_schema(postgres_cluster):
    with postgres_cluster.database() as name:
        options = dict(postgres_cluster.options, dbname=name)
        password = secrets.token_urlsafe(32)
        with closing(psycopg2.connect(**options)) as conn:
            upgrade(conn)
            provision_api(conn, options, password)
        options.update(user="transactai_api", password=password)
        with closing(psycopg2.connect(**options)) as conn, conn.cursor() as cur:
            for table in TABLES:
                cur.execute(f"DELETE FROM {table} WHERE false")
            cur.execute("SELECT has_schema_privilege('public', 'CREATE'), "
                        "has_table_privilege('users', 'TRUNCATE')")
            assert cur.fetchone() == (False, False)


def test_web_deletion_script_against_disposable_api(live_api):
    """Run the served JavaScript with a small form harness and real HTTP requests."""
    http, route, requests = live_api
    node = shutil.which("node")
    if not node:
        pytest.skip("Node is needed to execute the account deletion form script")
    profile = {"name": "web", "email": "web@example.test", "phone": "12025550202", "password": PASSWORD}
    created = http.post(route("signup"), json=profile)
    assert created.status_code == 201
    script = http.get("/delete-account.js").text
    harness = """
    const base = 'http://127.0.0.1:PORT/';
    const fetch = (path, init) => globalThis.fetch(new URL(path, base), init);
    let submit, removed = false;
    const fields = {'#password':'Fixture-password-123!', '#email':'web@example.test', '#confirmation':'DELETE'};
    const controls = {addEventListener: (name, callback) => {submit = callback;},
      reset: () => {}, remove: () => {removed = true;}, querySelector: key => ({value:fields[key]})};
    const document = {getElementById: id => id === 'erase' ? controls : {}};
    """.replace("PORT", str(http.base_url.port))
    run = subprocess.run([node, "--input-type=module"], input=harness + script +
                         "await submit({preventDefault(){}}); if(!removed) process.exit(1);",
                         text=True, encoding="utf8", capture_output=True, timeout=30)
    assert run.returncode == 0, run.stderr
    assert ("POST", route("delete_account"), 200, True) in requests
    assert http.get(route("me"), headers={
        "Authorization": "Bearer " + created.json()["access_token"]}).status_code == 401
