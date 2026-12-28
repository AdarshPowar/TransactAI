import os

from .settings import PRODUCTION, database_config, secret

DB_CONFIG = database_config()
JWT_SECRET_KEY = secret("JWT_SECRET_KEY", minimum=32 if PRODUCTION else 1)
if PRODUCTION and JWT_SECRET_KEY == DB_CONFIG["password"]:
    raise RuntimeError("JWT and database secrets must differ")
JWT_ALGORITHM = "HS256"
# Access token expiry — short-lived for security
ACCESS_TOKEN_EXPIRE_MINUTES = int(os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", "15"))
# Refresh token expiry — longer-lived; supports multiple active sessions
REFRESH_TOKEN_EXPIRE_DAYS = int(os.getenv("REFRESH_TOKEN_EXPIRE_DAYS", "30"))

# ── argon2 Configuration ──────────────────────────────────────────
# passlib argon2 defaults; adjustable via env if needed.
ARGON2_MEMORY_COST = int(os.getenv("ARGON2_MEMORY_COST", "65536"))  # KiB
ARGON2_TIME_COST = int(os.getenv("ARGON2_TIME_COST", "3"))  # iterations
ARGON2_PARALLELISM = int(os.getenv("ARGON2_PARALLELISM", "4"))  # parallel threads

ALLOWED_ORIGINS = [
    origin.strip() for origin in os.getenv(
        "ALLOWED_ORIGINS", "" if PRODUCTION else "http://localhost:3000,https://transactai.onrender.com"
    ).split(",") if origin.strip()
]
if PRODUCTION and "*" in ALLOWED_ORIGINS:
    raise RuntimeError("Specify individual production CORS origins")
