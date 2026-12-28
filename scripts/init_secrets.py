"""Create fresh Compose secret files. Existing secrets are never replaced."""
import os
from pathlib import Path
import secrets
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.api.keyring import new_ring, read_ring

if __name__ == "__main__":
    destination = Path(os.environ.get("TRANSACTAI_SECRETS_DIR") or ".secrets")
    destination.mkdir(mode=0o700, parents=True, exist_ok=True)
    if os.name != "nt" and destination.stat().st_mode & 0o077:
        raise SystemExit("Use a private directory with mode 0700")
    key_file = destination / "data_keys"
    if key_file.exists():
        read_ring(key_file)
        print("Kept existing data_keys")
    elif any((destination / name).exists() for name in ("db_owner", "db_api", "jwt")):
        raise SystemExit("Missing data_keys. Restore the original keyring or initialize a new installation separately.")
    else:
        new_ring().write_new(key_file)
        if os.name != "nt":
            key_file.chmod(0o444)
        print("Generated data_keys. Back up the keyring separately.")
    for name in ("db_owner", "db_api", "jwt", "pgadmin"):
        try:
            # File-based Compose secrets are bind mounts. Keep their parent
            # private and let the unprivileged container UID read each mount.
            path = destination / name
            with path.open("x", encoding="ascii") as handle:
                handle.write(secrets.token_urlsafe(48))
            if os.name != "nt":
                path.chmod(0o444)
            print("Generated", name)
        except FileExistsError:
            print("Kept existing", name)
