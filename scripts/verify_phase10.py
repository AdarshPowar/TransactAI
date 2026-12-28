"""Exercise encrypted recovery on a new tmpfs PostgreSQL 14 project only."""
import argparse
import os
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
from uuid import uuid4

import httpx

from local_https import https_checks, local_environment, private_directory, require
from verify_phase4 import run
from pg_backup import Postgres, load_keys
from backend.api.keyring import new_ring
from backend.api.vault import StorageError

IMAGE = "transactai-phase10-api:check"


def verify_recovery(compose, tmpfs, directory, project):
    origin, tls, accounts = https_checks(compose, tmpfs, directory, True)
    pg = Postgres(project)
    assert pg.container == compose("ps", "-q", "postgres")
    assert "/var/lib/postgresql/data" in tmpfs()
    assert compose("exec", "-T", "backend", "id", "-u") == "10001"
    compose("exec", "-T", "backend", "sh", "-ec",
            "test ! -w /app && test ! -e /run/secrets/db_owner && test ! -e /run/secrets/backup.key")
    compose("exec", "-T", "postgres", "sh", "-ec", "test ! -e /run/secrets/data_keys")

    with httpx.Client(base_url=origin, verify=tls, timeout=30, trust_env=False) as api:
        for route in ("/privacy", "/delete-account"):
            assert api.get(route).status_code == 200, route
        login = api.post("/auth/auth/login", json=accounts[0][0])
        assert login.status_code == 200
        session = login.json()
    assert int(pg.sql("transactai", "SELECT count(*) FROM public.refresh_tokens")) > 0
    print("PASS runtime permissions, secret separation, privacy and deletion pages")

    backup_dir = directory / "archives"
    backup_dir.mkdir(mode=0o700)
    archive = backup_dir / "test.taibak"
    key_path = directory / "backup.key"
    if not key_path.exists():
        key_path.write_bytes(secrets.token_bytes(32))
    keys = load_keys(key_path, directory / "secrets/data_keys", archive)
    pg.backup(archive, *keys)
    data = archive.read_bytes()
    assert b"PGDMP" not in data and b"demo0@example.test" not in data
    assert all((directory / "secrets" / f).read_bytes() not in data for f in ("jwt", "db_owner", "data_keys"))
    bad = backup_dir / "bad.taibak"
    bad.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
    for path, key, ring in ((bad, *keys), (archive, secrets.token_bytes(32), keys[1]),
                            (archive, keys[0], new_ring())):
        try:
            pg.restore(path, key, ring)
        except (ValueError, StorageError):
            continue
        raise AssertionError("Accepted invalid backup or keys")
    assert pg.sql("postgres", "SELECT count(*) FROM pg_database WHERE datname LIKE 'recovery_%'") == "0"
    print("PASS modified archive, wrong backup key and wrong data key rejected before restore")

    restored = pg.restore(archive, *keys)
    for table in ("users", "transactions", "budgets", "feedback", "transaction_feedback"):
        query = f"SELECT count(*), md5(string_agg(sealed, ',' ORDER BY id)) FROM public.{table}"
        before = pg.sql("transactai", query)
        assert int(before.split("|")[0]) >= 2, table
        assert pg.sql(restored, query) == before, table
    print("PASS matching encrypted users, ledger, budgets and both feedback tables, zero restored refresh tokens")

    # Re-use only this disposable cluster. The gateway must point at the new backend.
    compose("stop", "gateway", "backend")
    compose("rm", "-f", "gateway", "backend", "migrate")
    (directory / "secrets/jwt").unlink()
    (directory / "secrets/jwt").write_text(secrets.token_urlsafe(48), encoding="ascii")
    override = directory / "temporary.yml"
    with override.open("a", encoding="utf-8") as out:
        out.write(f"  migrate:\n    environment:\n      DB_NAME: {restored}\n")
    config = override.read_text(encoding="utf-8").replace(
        "  backend:\n", f"  backend:\n    environment:\n      DB_NAME: {restored}\n")
    override.write_text(config, encoding="utf-8")
    compose("up", "--no-build", "--wait", "--wait-timeout", "240", "gateway")
    assert compose("ps", "-q", "postgres") == pg.container and "/var/lib/postgresql/data" in tmpfs()
    assert compose("exec", "-T", "backend", "printenv", "DB_NAME") == restored
    host, port = compose("port", "gateway", "443").rsplit(":", 1)
    assert host == "127.0.0.1" and port.isdigit()
    with httpx.Client(base_url="https://localhost:" + port, verify=tls, timeout=30, trust_env=False) as api:
        assert api.get("/ready").json()["model_loaded"]
        old = {"Authorization": "Bearer " + session["access_token"]}
        assert api.get("/summary", headers=old).status_code == 401
        assert api.post("/auth/auth/refresh", json={"refresh_token": session["refresh_token"]}).status_code == 401
        for credentials, amount in accounts:
            login = api.post("/auth/auth/login", json=credentials)
            assert login.status_code == 200
            headers = {"Authorization": "Bearer " + login.json()["access_token"]}
            summary = api.get("/summary", headers=headers).json()
            assert summary["total_spent"] == amount and summary["total_transactions"] == 1
            budget = api.get("/budget/status?year=2026&month=3&category=food", headers=headers)
            assert budget.json()["budget_amount"] == 600
    print("PASS recovery migration, fresh JWT, rejection of both old tokens, two logins, isolated totals and budgets")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", action="store_true")
    args = parser.parse_args()
    require(__debug__, "Enable Python assertions for verification")
    project = "transactai-recovery-" + uuid4().hex
    with TemporaryDirectory(prefix="transactai-recovery-") as temp:
        directory = Path(temp) / "verify"
        if os.name == "nt":
            vault = str(Path(temp) / "test-vault")
            script = ["pwsh.exe", "-NoProfile", "-File", "scripts/DeploymentKeys.ps1", "-Vault", vault]
            run(*script, "-Action", "Initialize")
            run(*script, "-Action", "Check")
            run(*script, "-Action", "Export", "-Destination", str(directory))
            print("PASS temporary DPAPI vault initialization, verification and private export")
        else:
            private_directory(directory)
        compose, tmpfs = local_environment(project, directory, True, image=IMAGE)
        try:
            if args.build:
                compose("build", "backend")
            verify_recovery(compose, tmpfs, directory, project)
        finally:
            compose("down", "--volumes", "--timeout", "10")
            print("Removed disposable recovery stack and temporary storage")


if __name__ == "__main__":
    main()
