"""Start the dedicated localhost installation, or test a different temporary one."""
import argparse
import json
import os
from pathlib import Path
import socket
import ssl
import sys
from tempfile import TemporaryDirectory
import time
from uuid import uuid4

import httpx
from verify_phase4 import ROOT, check_api, run

PROJECT = "transactai-https-local"
PORT = 18443
IMAGE = "transactai-p7-api:local"
CA_PATH = "/data/caddy/pki/authorities/local/root.crt"


def require(ok, detail):
    if not ok:
        raise RuntimeError(detail)


def private_directory(path):
    if not path.exists():
        path.mkdir(parents=True, mode=0o700)
        if os.name == "nt":
            user = run("whoami")
            run("icacls", str(path), "/inheritance:r", "/grant:r", user + ":(OI)(CI)F")
    require(path.is_dir() and not path.is_symlink(), "Expected a private settings directory")
    if os.name != "nt":
        require(not path.stat().st_mode & 0o077, "Use mode 0700 on local settings")


def local_environment(project, directory, verification, image=IMAGE):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("COMPOSE_", "DOCKER_"))}
    env.pop("TRANSACTAI_KEYRING_PATH", None)
    env.update(TRANSACTAI_SECRETS_DIR=(directory / "secrets").as_posix(),
               TRANSACTAI_IMAGE=image, ALLOWED_ORIGINS="", TRANSACTAI_HOST="localhost",
               HTTPS_BIND="127.0.0.1", HTTPS_PORT="0" if verification else str(PORT),
               COMPOSE_DISABLE_ENV_FILE="1")
    endpoint = run("docker", "context", "inspect", "--format", "{{.Endpoints.docker.Host}}", env=env)
    require(endpoint.startswith(("npipe://", "unix://")), "A local Docker engine is required")
    empty = directory / "empty.env"
    empty.write_bytes(b"")
    args = ["docker", "compose", "--env-file", str(empty), "-p", project,
            "-f", "docker-compose.yml", "-f", "docker-compose.https.yml"]
    if verification:
        override = directory / "temporary.yml"
        override.write_text("""
services:
  postgres:
    volumes: !reset []
    tmpfs: ["/var/lib/postgresql/data:rw,size=768m"]
    restart: "no"
  backend:
    restart: "no"
  gateway:
    restart: "no"
""", encoding="utf-8")
        args.extend(["-f", str(override)])

    def compose(*cmd):
        return run(*args, *cmd, env=env)

    conf = json.loads(compose("config", "--format", "json"))
    require(conf["name"] == project, "Unexpected Docker project")
    services = conf["services"]
    pg, api = services["postgres"], services["backend"]
    require(pg["image"] == "postgres:14" and not pg.get("ports") and not api.get("ports"),
            "PostgreSQL 14 and an unpublished API are required")
    require(api["image"] == image and api["environment"]["DB_HOST"] == "postgres"
            and services["migrate"]["environment"]["DB_HOST"] == "postgres", "Unexpected database host")
    ports = services["gateway"]["ports"]
    require(len(ports) == 1 and ports[0]["host_ip"] == "127.0.0.1" and ports[0]["target"] == 443,
            "Unexpected gateway port")
    if verification:
        require(not pg.get("volumes") and pg.get("tmpfs"), "Verification requires temporary storage")
    else:
        require(len(pg["volumes"]) == 1 and pg["volumes"][0]["source"] == "postgres_data"
                and pg["volumes"][0]["type"] == "volume", "Unexpected database volume")
    for name, volume in conf.get("volumes", {}).items():
        require(volume["name"] == f"{project}_{name}" and not volume.get("external"), "Foreign volume")
    label = f"label=com.docker.compose.project={project}"
    containers = run("docker", "ps", "-aq", "--filter", label, env=env)
    volumes = run("docker", "volume", "ls", "-q", env=env).splitlines()
    existing = any(v.startswith(project + "_") for v in volumes)
    installation = directory / "project"
    if verification or not installation.exists():
        require(not containers and not existing, "Refusing to adopt an existing Docker project")
        if not verification:
            installation.write_text(project, encoding="ascii")
    else:
        require(installation.read_text(encoding="ascii") == project, "Local installation mismatch")
        if existing:
            require(all((directory / "secrets" / s).is_file() for s in ("db_owner","db_api","jwt","data_keys")),
                    "Restore the local installation's original secrets")
    run(sys.executable, "scripts/init_secrets.py", env=env)
    def postgres_tmpfs():
        return json.loads(run("docker", "inspect", "--format", "{{json .HostConfig.Tmpfs}}",
                              compose("ps", "-q", "postgres"), env=env)) or {}

    return compose, postgres_tmpfs


def https_checks(compose, postgres_tmpfs, directory, verification):
    compose("up", "--no-build", "--wait", "--wait-timeout", "240", "gateway")
    pg_status = json.loads(compose("ps", "--format", "json", "postgres"))
    require(pg_status["Health"] == "healthy" and pg_status["Image"] == "postgres:14", "Wrong server")
    if verification:
        require("/var/lib/postgresql/data" in postgres_tmpfs(), "Missing PostgreSQL tmpfs")
        version = compose("exec", "-T", "postgres", "psql", "-U", "transactai_owner", "-d", "transactai",
                          "-Atc", "SHOW server_version")
        require(version.startswith("14."), "Expected PostgreSQL 14")
        print("Verified disposable Docker PostgreSQL", version, flush=True)
    host, port = compose("port", "gateway", "443").rsplit(":", 1)
    require(host == "127.0.0.1" and port.isdigit() and (verification or int(port) == PORT),
            "Unexpected HTTPS listener")
    origin = "https://localhost:" + port
    ca = directory / "localhost-ca.crt"
    for attempt in range(30):
        try:
            pem = compose("exec", "-T", "gateway", "cat", CA_PATH)
            der = ssl.PEM_cert_to_DER_cert(pem)
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            context.load_verify_locations(cadata=der)
            with socket.create_connection((host, int(port)), timeout=4) as conn:
                with context.wrap_socket(conn, server_hostname="localhost") as sock:
                    print("Verified", sock.version(), origin, flush=True)
            break
        except (OSError, ValueError, RuntimeError):
            if attempt == 29:
                raise
            time.sleep(1)
    if ca.exists():
        require(ssl.PEM_cert_to_DER_cert(ca.read_text(encoding="ascii")) == der, "Local CA changed")
    else:
        ca.write_text(pem + "\n", encoding="ascii")
    with httpx.Client(base_url=origin, verify=context, timeout=45, trust_env=False) as api:
        status = api.get("/ready")
        require(status.status_code == 200 and status.json()["model_loaded"], "Backend unavailable")
        require(status.headers.get("cache-control") == "no-store", "Missing cache policy")
        require(api.get("/docs").status_code == 404 and api.get("/summary").status_code == 401,
                "Unexpected public routes")
        print("PASS TLS hostname, readiness, loaded classifier, no-store, hidden docs and anonymous rejection")
        accounts = []
        if verification:
            accounts = check_api(api)
            dart = os.environ.get("PHASE2_DART", "dart")
            mobile = ROOT / "frontend/transact_ai_mobile"
            print(run(dart, "--packages=" + str(mobile / ".dart_tool/package_config.json"),
                      str(mobile / "test/probes/phase7_https.dart"), origin, str(ca), "--disposable"))
    print("Public CA certificate", ca if not verification else "verified in temporary workspace")
    return origin, context, accounts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["start", "verify"])
    parser.add_argument("--build", action="store_true", help="Build the local API image from current sources")
    args = parser.parse_args()
    verify = args.action == "verify"
    if verify:
        require(__debug__, "Enable Python assertions for verification")
    with TemporaryDirectory(prefix="transactai-tls-") as temp:
        directory = Path(temp) / "verify" if verify else Path(
            os.environ.get("LOCALAPPDATA") or Path.home() / ".local/share") / "TransactAI/https"
        private_directory(directory)
        project = "transactai-https-check-" + uuid4().hex if verify else PROJECT
        compose, postgres_tmpfs = local_environment(project, directory, verify)
        if args.build:
            compose("build", "backend")
        try:
            https_checks(compose, postgres_tmpfs, directory, verify)
        finally:
            if verify:
                compose("down", "--volumes", "--timeout", "10")
                print("Removed isolated HTTPS verification stack and temporary storage")


if __name__ == "__main__":
    main()
