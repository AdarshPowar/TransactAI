"""Configuration shared by the HTTP process and the database migrator."""
import os
from pathlib import Path

from dotenv import load_dotenv

if os.getenv("TRANSACTAI_ENV", "").strip().lower() != "production":
    load_dotenv(Path(__file__).resolve().parents[1] / ".env")
PRODUCTION = os.getenv("TRANSACTAI_ENV", "").strip().lower() == "production"


def secret(name, *, minimum=1):
    value, filename = os.getenv(name), os.getenv(name + "_FILE")
    if filename is not None:
        if value is not None:
            raise RuntimeError(f"Set only one of {name} and {name}_FILE")
        try:
            value = Path(filename).read_text(encoding="utf-8").rstrip("\r\n")
        except (OSError, UnicodeError):
            raise RuntimeError(f"Cannot read {name}_FILE") from None
    if not value or not value.strip() or len(value.strip()) < minimum or "\x00" in value:
        raise RuntimeError(f"{name} must be set with at least {minimum} characters")
    return value


def database_config():
    if PRODUCTION and os.getenv("TESTING", "").lower() == "true":
        raise RuntimeError("Production cannot use the test database")
    config = {
        "host": os.getenv("DB_HOST", "").strip(),
        "dbname": os.getenv("DB_NAME", "" if PRODUCTION else "postgres").strip(),
        "port": os.getenv("DB_PORT", "5432").strip(),
        "user": os.getenv("DB_USER", "").strip(),
        "connect_timeout": 3,
    }
    if PRODUCTION or config["host"] and os.getenv("TESTING", "").lower() != "true":
        if not all(config.values()) or not config["port"].isdigit() or not 1 <= int(config["port"]) <= 65535:
            raise RuntimeError("Explicit DB_HOST, DB_NAME, DB_USER and a valid DB_PORT are required")
        config["password"] = secret("DB_PASS", minimum=24 if PRODUCTION else 1)
    return config
