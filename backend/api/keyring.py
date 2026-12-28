"""File-only key provisioning. Never print key material or replace a key file."""
import argparse
import base64
from dataclasses import dataclass
from functools import lru_cache
import json
import os
from pathlib import Path
import re
import secrets


@dataclass(frozen=True, repr=False)
class Keys:
    data: bytes
    lookup: bytes


@dataclass(frozen=True, repr=False)
class Keyring:
    active: str
    keys: dict[str, Keys]

    def next(self):
        version = secrets.token_hex(12)
        return Keyring(version, {**self.keys, version: Keys(secrets.token_bytes(32), secrets.token_bytes(32))})

    def current_only(self):
        return Keyring(self.active, {self.active: self.keys[self.active]})

    def write_new(self, path):
        path = Path(path)
        payload = {"active": self.active, "keys": {
            version: [base64.b64encode(value).decode("ascii") for value in (pair.data, pair.lookup)]
            for version, pair in self.keys.items()
        }}
        # Exclusive creation. Restrict the host directory as well, particularly
        # on Windows where file ACLs are inherited from the parent.
        with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w", encoding="ascii") as out:
            json.dump(payload, out)
            out.flush()
            os.fsync(out.fileno())


def new_ring():
    return Keyring("", {}).next()


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate field")
    return result


def read_ring(path):
    try:
        path = Path(path)
        if not path.is_file() or path.stat().st_size > 65536:
            raise ValueError
        if os.name != "nt":
            # Compose bind-mounts files read-only into an unprivileged process.
            # A non-mounted key must be private or have a private parent.
            mode = path.stat().st_mode
            readonly = os.statvfs(path).f_flag & os.ST_RDONLY
            if not readonly and (mode & 0o022 or (mode & 0o077 and path.parent.stat().st_mode & 0o077)):
                raise ValueError
        config = json.loads(path.read_text(encoding="ascii"), object_pairs_hook=_unique)
        if set(config) != {"active", "keys"} or config["active"] not in config["keys"]:
            raise ValueError
        keys, seen = {}, set()
        for version, values in config["keys"].items():
            if not re.fullmatch("[a-f0-9]{24}", version) or not isinstance(values, list) or len(values) != 2:
                raise ValueError
            for value in values:
                raw = base64.b64decode(value, validate=True)
                if len(raw) != 32 or len(set(raw)) < 8 or raw in seen:
                    raise ValueError
                seen.add(raw)
            keys[version] = Keys(*(base64.b64decode(v, validate=True) for v in values))
        return Keyring(config["active"], keys)
    except (ValueError, TypeError, OSError, KeyError, AttributeError, RecursionError):
        raise RuntimeError("Cannot load a valid TransactAI encryption keyring") from None


@lru_cache(maxsize=1)
def _cached(path):
    return read_ring(path)


def configured_ring():
    filename = os.environ.get("TRANSACTAI_KEYRING_FILE")
    if not filename or not Path(filename).is_absolute():
        raise RuntimeError("Set TRANSACTAI_KEYRING_FILE to an absolute path to the mounted secret")
    return _cached(filename)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("init", "stage-rotation", "current-only"))
    parser.add_argument("destination", type=Path)
    parser.add_argument("--source", type=Path)
    args = parser.parse_args()
    if args.action == "init":
        if args.source:
            parser.error("init does not accept a source")
        ring = new_ring()
    else:
        if not args.source:
            parser.error("provide the secure --source file")
        old = read_ring(args.source)
        ring = old.next() if args.action == "stage-rotation" else old.current_only()
    ring.write_new(args.destination)
    print("Created a new keyring file. Back it up separately from PostgreSQL.")
