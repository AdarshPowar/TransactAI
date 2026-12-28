"""Provision a NEW installation from separate Secrets Manager values, without logging them."""
import base64
import hashlib
import json
import os
from pathlib import Path
import subprocess


def stage(destination, fetch):
    names = ("db_owner", "db_api", "jwt", "data", "lookup")
    values = {name: fetch(name) for name in names}
    if len(set(values.values())) != len(names) or any(
            not v.isascii() or not v.isalnum() or len(v) != 64 for v in values.values()):
        raise ValueError("Require five distinct, generated Secrets Manager values")
    # Each independent 64-character random seed provides a fixed-size key.
    keys = [hashlib.sha256(values[name].encode("ascii")).digest() for name in ("data", "lookup")]
    version = hashlib.sha256(b"TransactAI/aws/1" + b"".join(keys)).hexdigest()[:24]
    ring = {"active": version, "keys": {version: [base64.b64encode(k).decode("ascii") for k in keys]}}
    destination.mkdir(mode=0o700, exist_ok=False)
    for name, value in {"data_keys": json.dumps(ring), **{n: values[n] for n in names[:3]}}.items():
        path = destination / name
        with path.open("x", encoding="ascii") as output:
            output.write(value)
            output.flush()
            os.fsync(output.fileno())
        # Compose bind mounts must be readable by the non-root API and postgres UIDs.
        if os.name == "posix":
            path.chmod(0o444)


def from_aws(name):
    return subprocess.check_output([
        "aws", "secretsmanager", "get-secret-value", "--secret-id", os.environ["SECRET_" + name.upper()],
        "--query", "SecretString", "--output", "text", "--no-cli-pager",
    ], text=True).strip()


if __name__ == "__main__":
    stage(Path("/opt/transactai/secrets"), from_aws)
