"""Exercise the real API image. Never accept an external project, database or URL."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
from tempfile import TemporaryDirectory
from uuid import uuid4

import httpx

ROOT = Path(__file__).resolve().parents[1]


def run(*args, env=None):
    result = subprocess.run(args, cwd=ROOT, env=env, text=True, capture_output=True, errors="replace")
    if result.returncode:
        raise RuntimeError((result.stderr or result.stdout)[-1800:])
    return result.stdout.strip()


@contextmanager
def isolated_stack():
    if not __debug__:
        raise RuntimeError("Run verification with Python assertions enabled")
    project = "transactai-verify-" + uuid4().hex
    image = project + ":verify"
    with TemporaryDirectory(prefix=project) as temp:
        directory = Path(temp)
        override = directory / "verify.yml"
        override.write_text("""
services:
  postgres:
    restart: "no"
    volumes: !reset []
    tmpfs:
      - /var/lib/postgresql/data:rw,size=768m
  backend:
    restart: "no"
""")
        empty = directory / "empty.env"
        empty.touch()
        env = {**os.environ, "TRANSACTAI_IMAGE": image, "API_PORT": "0", "COMPOSE_PROFILES": "",
               "TRANSACTAI_SECRETS_DIR": (directory / "secrets").as_posix(), "ALLOWED_ORIGINS": ""}
        env.pop("TRANSACTAI_KEYRING_PATH", None)
        run(sys.executable, "scripts/init_secrets.py", env=env)

        def compose(*args):
            return run("docker", "compose", "-p", project, "--env-file", str(empty),
                       "-f", "docker-compose.yml", "-f", str(override), *args, env=env)

        conf = json.loads(compose("config", "--format", "json"))
        pg = conf["services"]["postgres"]
        assert conf["name"] == project and pg["image"] == "postgres:14"
        assert not pg.get("volumes") and not pg.get("ports") and pg["tmpfs"]
        assert not run("docker", "ps", "-aq", "--filter", f"label=com.docker.compose.project={project}")
        print("Building isolated image", flush=True)
        try:
            compose("build", "backend")
            compose("up", "--no-build", "--wait", "--wait-timeout", "180", "backend")
            cid = compose("ps", "-q", "postgres")
            state = json.loads(run("docker", "inspect", cid))[0]
            assert state["Config"]["Labels"]["com.docker.compose.project"] == project
            assert "/var/lib/postgresql/data" in state["HostConfig"]["Tmpfs"]
            assert all(m["Destination"] != "/var/lib/postgresql/data" for m in state["Mounts"])
            host, port = compose("port", "backend", "8000").rsplit(":", 1)
            assert host == "127.0.0.1" and port.isdigit()
            with httpx.Client(base_url=f"http://{host}:{port}", timeout=30, trust_env=False) as api:
                yield compose, api
        finally:
            compose("down", "--volumes", "--timeout", "8")
            if run("docker", "image", "ls", "-q", image):
                run("docker", "image", "rm", image)
            print("Removed the temporary Compose stack and verification image")


def check_api(api):
    accounts = []
    assert api.get("/health").status_code == api.head("/ready").status_code == 200
    assert api.get("/api/health").json()["model_loaded"]
    assert api.post("/retrain-model").status_code == 404
    assert api.get("/summary").status_code == 401
    print("PASS readiness, model, liveness, disabled training and anonymous rejection")
    for idx, amount in enumerate((350.25, 149.75)):
        payload = {"name": f"Demo{idx}", "email": f"demo{idx}@example.test",
                   "phone": f"+1202555010{idx}", "password": secrets.token_hex(16) + "Aa9!"}
        res = api.post("/auth/auth/signup", json=payload)
        assert res.status_code == 201, res.status_code
        accounts.append(({"email": payload["email"], "password": payload["password"]}, amount))
        old = {"refresh_token": res.json()["refresh_token"]}
        rotated = api.post("/auth/auth/refresh", json=old)
        assert rotated.status_code == 200
        assert api.post("/auth/auth/refresh", json=old).status_code == 401
        headers = {"Authorization": "Bearer " + rotated.json()["access_token"]}
        assert api.get("/summary", headers=headers).json()["total_transactions"] == 0
        sms = {"sms_text": f"A/c XX1234 debited by Rs {amount} at Swiggy. UPI Ref No 630000000001. Avl Bal Rs 65000.00"}
        for duplicate in (False, True):
            res = api.post("/classify", headers=headers, json=sms)
            assert res.status_code == 200, res.status_code
            row = res.json()
            assert row["status"] == "saved" and row["duplicate"] is duplicate
            assert row["amount"] == amount and row["transaction_type"] == "expense"
        labels = api.post("/add-category", headers=headers, json={"category": f"Label{idx}"})
        assert labels.status_code == 200 and f"Label{1-idx}" not in labels.json()["categories"]
        manual = api.post("/manual-category", headers=headers, json={
            "message": sms["sms_text"], "category": f"Label{idx}"})
        assert manual.status_code == 200 and manual.json()["duplicate"]
        assert api.post("/feedback", headers=headers, json={
            "raw_text": "Synthetic feedback", "predicted": "food", "corrected": "Food", "confidence": 0.85,
        }).status_code == 200
        summary = api.get("/summary", headers=headers).json()
        assert summary["total_spent"] == amount and summary["total_transactions"] == 1
        assert api.post("/budget/set", headers=headers, json={
            "month": 3, "year": 2026, "category": "food", "amount": 600
        }).status_code == 200
        assert api.post("/auth/auth/logout", headers=headers, json={
            "refresh_token": rotated.json()["refresh_token"]
        }).status_code == 200
        print("PASS user", idx + 1, "rotation, reuse rejection, classification, deduplication, private categories, feedback, totals, budget and logout")
    return accounts


def verify():
    with isolated_stack() as (compose, api):
        def sql(query):
            return compose("exec", "-T", "postgres", "psql", "-v", "ON_ERROR_STOP=1",
                           "-U", "transactai_owner", "-d", "transactai", "-Atc", query)

        print("PostgreSQL", sql("SHOW server_version"))
        assert sql("SHOW server_version_num").startswith("14")
        assert sql("SELECT count(*) FROM transactions") == "0"
        assert sql("SELECT has_schema_privilege('transactai_api','public','CREATE')") == "f"
        assert sql("SELECT rolsuper FROM pg_roles WHERE rolname='transactai_api'") == "f"
        assert compose("exec", "-T", "backend", "id", "-u") == "10001"
        compose("exec", "-T", "backend", "sh", "-ec",
                "test ! -w /app && test ! -w /app/api && test ! -e /app/data")
        compose("exec", "-T", "backend", "sh", "-ec",
                "test ! -e /app/.env && test ! -e /app/.venv && test ! -e /run/secrets/db_owner")
        print("PASS empty installation, restricted database role and non-root API without owner credentials")
        check_api(api)
        assert sql("SELECT count(*) FROM transaction_feedback") == "2"
        assert sql("SELECT count(DISTINCT user_id) FROM transactions") == "2"
        compose("run", "--rm", "--no-deps", "migrate")
        assert sql("SELECT count(*) FROM transactai_schema_migrations") == "3"
        assert sql("SELECT count(*) FROM transactions") == "2"
        print("PASS repeat migration preserved both transactions")
        sql("ALTER TABLE transactai_schema_migrations RENAME TO hidden_history")
        try:
            assert api.get("/ready").status_code == 503
            assert api.get("/health").status_code == 200
        finally:
            sql("ALTER TABLE hidden_history RENAME TO transactai_schema_migrations")
        assert api.get("/ready").status_code == 200
        print("PASS schema failure returned readiness 503 with liveness 200, restored readiness 200")


if __name__ == "__main__":
    verify()
