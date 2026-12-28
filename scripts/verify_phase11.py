"""Exercise the AWS origin behind a local substitute for API Gateway. No cloud credentials."""
import json
import os
from pathlib import Path
import secrets
import ssl
from tempfile import TemporaryDirectory
import time
from uuid import uuid4

import httpx
from local_https import CA_PATH, private_directory, require
from verify_phase4 import ROOT, check_api, run
from pg_backup import Postgres, load_keys
from deploy.aws.stage import stage

IMAGE = "transactai-aws-api:phase11"


def connect(compose, ca):
    host, port = compose("port", "edge", "443").rsplit(":", 1)
    require(host == "127.0.0.1" and port.isdigit() and int(port) != 18443, "Unsafe listener")
    origin = "https://localhost:" + port
    for attempt in range(30):
        try:
            pem = compose("exec", "-T", "edge", "cat", CA_PATH)
            if ca.exists():
                require(pem == ca.read_text(encoding="ascii").strip(), "TLS root changed")
            else:
                ca.write_text(pem + "\n", encoding="ascii")
            tls = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            tls.load_verify_locations(cadata=pem + "\n")
            with httpx.Client(base_url=origin, verify=tls, trust_env=False, timeout=10) as client:
                if client.get("/ready").status_code == 200:
                    return origin, tls
        except (httpx.TransportError, RuntimeError):
            if attempt == 29:
                raise
        time.sleep(1)
    raise RuntimeError("Origin failed readiness")


def rehearse(directory):
    project = "transactai-p11-" + uuid4().hex
    key_dir = directory / "secrets"
    stage(key_dir, lambda _: secrets.token_hex(32))
    empty = directory / "empty.env"
    empty.touch()
    environment = {k: v for k, v in os.environ.items()
                   if not k.startswith(("TRANSACTAI_", "DOCKER_", "COMPOSE_"))}
    environment.update(TRANSACTAI_PRIVATE_IP="127.0.0.1", TRANSACTAI_IMAGE=IMAGE, ALLOWED_ORIGINS="",
                       TRANSACTAI_SECRETS_DIR=key_dir.as_posix(), COMPOSE_DISABLE_ENV_FILE="1")

    def docker(*cmd):
        return run("docker", *cmd, env=environment)

    endpoint = docker("context", "inspect", "--format", "{{.Endpoints.docker.Host}}")
    require(endpoint.startswith(("npipe://", "unix://")), "Require a local Docker endpoint")
    override = directory / "test.yml"
    (directory / "Caddyfile").write_text(
        "{\n admin off\n skip_install_trust\n}\nhttps://localhost {\n reverse_proxy gateway:8080\n}\n",
        encoding="ascii")
    override.write_text(f"""
services:
  postgres:
    restart: "no"
  backend:
    restart: "no"
  gateway:
    ports: !reset []
    restart: "no"
  edge:
    image: caddy:2.11.9-alpine@sha256:003a97808e781aa9f7e75cc2f43d34d461099031faf5e20faefb9f61126836f0
    networks: [ingress]
    depends_on:
      gateway:
        condition: service_healthy
    ports: ["127.0.0.1::443"]
    volumes:
      - "{directory.as_posix()}/Caddyfile:/etc/caddy/Caddyfile:ro"
      - test_ca:/data
    tmpfs: [/config]
volumes:
  test_ca:
""", encoding="utf-8")

    def compose(*cmd):
        return docker("compose", "--env-file", str(empty), "-p", project, "-f", "docker-compose.yml",
                      "-f", "deploy/aws/compose.yml", "-f", str(override), *cmd)

    cfg = json.loads(compose("config", "--format", "json"))
    services = cfg["services"]
    require(cfg["name"] == project and services["backend"]["image"] == IMAGE, "Unexpected project or API")
    require(cfg["networks"]["database"]["internal"] and cfg["networks"]["api"]["internal"],
            "Internal networks required")
    require(all(not s.get("ports") for n, s in services.items() if n != "edge"), "Unexpected port")
    require(services["edge"]["ports"][0]["host_ip"] == "127.0.0.1", "Loopback required")
    for name in ("backend", "migrate"):
        service = services[name]
        require(service["environment"]["DB_HOST"] == "postgres" and "build" not in service, "Unexpected target")
    pg = services["postgres"]
    require(pg["image"].startswith("postgres:14.25@sha256:") and len(pg["volumes"]) == 1 and
            pg["volumes"][0]["source"] == "postgres_data" and pg["volumes"][0]["type"] == "volume",
            "Require a new PostgreSQL 14.25 volume")
    for name, spec in cfg["volumes"].items():
        require(spec["name"] == project + "_" + name and not spec.get("external"), "Foreign volume")
    label = "label=com.docker.compose.project=" + project
    require(not docker("ps", "-aq", "--filter", label) and
            not docker("volume", "ls", "-q", "--filter", "name=" + project) and
            not docker("network", "ls", "-q", "--filter", "name=" + project), "Existing Docker resources")
    start = ("up", "--wait", "--wait-timeout", "240", "--no-build", "edge")
    try:
        compose(*start)
        db = Postgres(project)
        assert db.container == compose("ps", "-q", "postgres")
        assert db.sql("transactai", "SHOW server_version").startswith("14.25")
        assert db.sql("transactai", "SELECT count(*) FROM users") == "0"
        assert db.sql("transactai", "SELECT count(*) FROM transactai_schema_migrations") == "3"
        assert db.sql("transactai", "SELECT rolsuper FROM pg_roles WHERE rolname='transactai_api'") == "f"
        print("PASS fresh Docker PostgreSQL 14.25, three migrations, isolated networks and API role")
        ca = directory / "ca.crt"
        origin, tls = connect(compose, ca)
        with httpx.Client(base_url=origin, verify=tls, trust_env=False, timeout=40) as client:
            for route in ("/privacy", "/delete-account", "/delete-account.js", "/ready"):
                reply = client.get(route)
                assert reply.status_code == 200 and reply.headers["cache-control"] == "no-store"
                assert reply.headers["strict-transport-security"] == "max-age=31536000"
            assert client.get("/openapi.json").status_code == client.get("/docs").status_code == 404
            print("PASS local TLS, privacy, deletion page and script, no-store, HSTS and restricted docs")
            accounts = check_api(client)
        mobile = ROOT / "frontend/transact_ai_mobile"
        print(run(os.environ.get("PHASE2_DART", "dart"), "--packages=" + str(mobile / ".dart_tool/package_config.json"),
                  str(mobile / "test/probes/phase7_https.dart"), origin, str(ca), "--disposable"))
        archives = directory / "archives"
        archives.mkdir(mode=0o700)
        backup = archives / "drill.taibak"
        key = directory / "backup.key"
        key.write_bytes(secrets.token_bytes(32))
        keys = load_keys(key, key_dir / "data_keys", backup)
        db.backup(backup, *keys)
        recovery = db.restore(backup, *keys)
        assert db.sql(recovery, "SELECT count(*) FROM transactions") == "3"
        print("PASS encrypted backup and restore into a new recovery database")
        compose("down", "--timeout", "15")
        compose(*start)
        assert compose("ps", "-q", "postgres") != db.container
        origin, tls = connect(compose, ca)
        with httpx.Client(base_url=origin, verify=tls, trust_env=False, timeout=40) as client:
            for credentials, amount in accounts:
                login = client.post("/auth/auth/login", json=credentials)
                assert login.status_code == 200
                headers = {"Authorization": "Bearer " + login.json()["access_token"]}
                summary = client.get("/summary", headers=headers).json()
                assert summary["total_transactions"] == 1 and summary["total_spent"] == amount
        print("PASS container recreation, durable encrypted storage, both logins and per-user totals")
    finally:
        compose("down", "--volumes", "--timeout", "15")
        require(not docker("ps", "-aq", "--filter", label) and not docker("volume", "ls", "-q", "--filter", label),
                "Temporary resources remain")
        print("Removed only the temporary Phase 11 stack and its volumes")


if __name__ == "__main__":
    require(__debug__, "Run without Python optimization")
    with TemporaryDirectory(prefix="transactai-p11-") as temp:
        path = Path(temp) / "drill"
        private_directory(path)
        rehearse(path)
