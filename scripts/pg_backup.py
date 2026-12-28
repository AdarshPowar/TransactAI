"""Encrypted logical backups for a named, local TransactAI Docker Compose project."""
import argparse
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
from tempfile import NamedTemporaryFile
from uuid import uuid4

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend.api.keyring import read_ring
from backend.api.vault import verify_key

FORMAT = b"TransactAI/pg14/1\n"
LIMIT = 128 * 1024 * 1024
OWNER = "transactai_owner"
DATABASE = "transactai"
SOCKET = "/var/run/postgresql"
KEY_QUERY = "SELECT key_check FROM public.transactai_key_state WHERE singleton"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def load_keys(key_path, ring_path, archive):
    for path in (key_path, ring_path, archive):
        require(path.is_absolute() and not path.is_symlink(), "Use absolute, non-symlink paths")
        require(not path.resolve().is_relative_to(ROOT), "Keep backups and keys outside the repository")
    for path in (key_path, ring_path):
        require(path.is_file() and path.parent.resolve() != archive.parent.resolve(),
                "Keep keys separate from archives")
        if os.name == "posix":
            require(not (path.stat().st_mode & 0o077 and path.parent.stat().st_mode & 0o077),
                    "Restrict access to key files")
    require(key_path.stat().st_size == 32, "Expected a 32-byte backup key")
    key = key_path.read_bytes()
    ring = read_ring(ring_path)
    require(all(key not in (pair.data, pair.lookup) for pair in ring.keys.values()),
            "Use a separate backup key")
    return key, ring


def encrypt(dump, token, key):
    require(dump.startswith(b"PGDMP") and len(dump) <= LIMIT, "Incomplete or oversized custom archive")
    nonce = secrets.token_bytes(12)
    payload = token.encode("ascii") + b"\n" + dump
    return FORMAT + nonce + AESGCM(key).encrypt(nonce, payload, FORMAT)


def decrypt(blob, key, ring):
    require(blob.startswith(FORMAT) and len(FORMAT) + 28 < len(blob) <= LIMIT + 4096,
            "Invalid or oversized backup")
    start = len(FORMAT)
    try:
        payload = AESGCM(key).decrypt(blob[start:start + 12], blob[start + 12:], FORMAT)
    except InvalidTag:
        raise ValueError("Backup authentication failed") from None
    token, _, dump = payload.partition(b"\n")
    require(dump.startswith(b"PGDMP") and len(dump) <= LIMIT, "Invalid PostgreSQL archive")
    verify_key(ring, token.decode("ascii"))
    return dump


def save_new(path, data):
    # Publish only a complete, flushed ciphertext without overwriting a concurrent writer.
    with NamedTemporaryFile(dir=path.parent, suffix=".taibak.partial", delete=False) as out:
        temp = Path(out.name)
        try:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
            out.close()
            if os.name == "nt":
                os.rename(temp, path)  # Windows rename fails when the destination exists.
            else:
                os.link(temp, path)
        finally:
            out.close()
            temp.unlink(missing_ok=True)


def docker(*args, payload=None, limit=8192):
    # Ignore ambient endpoint overrides. Never print SQL, stderr, rows or credentials.
    env = {k: v for k, v in os.environ.items() if not k.startswith(("DOCKER_", "COMPOSE_"))}
    with subprocess.Popen(["docker", *args], stdin=subprocess.PIPE if payload is not None else subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env) as proc:
        try:
            if payload is None:
                result = proc.stdout.read(limit + 1)
                require(len(result) <= limit, "Docker output exceeds the configured size limit")
                proc.wait()
            else:
                result, _ = proc.communicate(payload)
            if proc.returncode:
                raise RuntimeError(f"Docker {args[0]} failed. Check the project and PostgreSQL access.")
            return result
        finally:
            if proc.poll() is None:
                proc.kill()


class Postgres:
    def __init__(self, project):
        require(re.fullmatch(r"transactai-[a-z0-9][a-z0-9_-]*", project), "Name the TransactAI project")
        endpoint = docker("context", "inspect", "--format", "{{.Endpoints.docker.Host}}").strip()
        require(endpoint.startswith((b"unix://", b"npipe://")), "Require a local Docker context")
        identifier = docker("ps", "--no-trunc", "-q",
                            "--filter", f"label=com.docker.compose.project={project}",
                            "--filter", "label=com.docker.compose.service=postgres").decode().strip()
        require(re.fullmatch(r"[a-f0-9]{64}", identifier), "Expected exactly one running PostgreSQL service")
        image = docker("inspect", "--format", "{{.Config.Image}}", identifier).strip()
        require(image in (b"postgres:14", b"postgres:14.25",
                          b"postgres:14.25@sha256:c0e9c0e9bac7e4c1834b698217a03ee5c708de30d313c84a506972de0e24b059"),
                "Use the PostgreSQL 14 service")
        self.container = identifier
        require(self.sql("postgres", "SHOW server_version_num").startswith("14"), "Require PostgreSQL 14")

    def command(self, name, *args, **kwargs):
        return docker("exec", "-i", self.container, name, "-w", "-h", SOCKET, "-U", OWNER, *args, **kwargs)

    def sql(self, database, query):
        return self.command("psql", "-XAt", "-v", "ON_ERROR_STOP=1", "-d", database,
                            "-c", query).decode("ascii").strip()

    def backup(self, path, key, ring):
        require(not path.exists(), "Refusing to replace a backup")
        token = self.sql(DATABASE, KEY_QUERY)
        verify_key(ring, token)
        dump = self.command("pg_dump", "-Fc", "--no-owner", "--no-acl",
                            "--exclude-table-data=public.refresh_tokens", "-d", DATABASE, limit=LIMIT)
        require(token == self.sql(DATABASE, KEY_QUERY), "Database keys changed during backup")
        save_new(path, encrypt(dump, token, key))

    def restore(self, path, key, ring):
        with path.open("rb") as source:
            dump = decrypt(source.read(LIMIT + 4097), key, ring)
        # There is deliberately no caller-supplied destination, DROP, --create or --clean.
        database = "recovery_" + uuid4().hex
        self.command("createdb", "-T", "template0", database)
        print("Created isolated recovery database", database, flush=True)
        self.command("pg_restore", "--single-transaction", "--exit-on-error", "--no-owner",
                     "--no-acl", "-d", database, payload=dump)
        verify_key(ring, self.sql(database, KEY_QUERY))
        require(self.sql(database, "SELECT count(*) FROM public.refresh_tokens") == "0",
                "Unexpected recovered sessions")
        return database


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["create", "restore"])
    parser.add_argument("--project", required=True)
    parser.add_argument("--backup-key", type=Path, required=True)
    parser.add_argument("--keyring", type=Path, required=True)
    parser.add_argument("--archive", type=Path, required=True)
    args = parser.parse_args()
    key, ring = load_keys(args.backup_key, args.keyring, args.archive)
    pg = Postgres(args.project)
    if args.action == "create":
        pg.backup(args.archive, key, ring)
        print("Encrypted backup written. Keep the matching keyring and backup key separately.")
    else:
        pg.restore(args.archive, key, ring)
        print("Recovery is offline. Reconcile deletions, rotate JWT credentials and verify before cutover.")


if __name__ == "__main__":
    main()
