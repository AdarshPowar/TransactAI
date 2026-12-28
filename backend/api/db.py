import os

from sqlalchemy import URL, create_engine, event
from sqlalchemy.orm import declarative_base, sessionmaker

from .settings import PRODUCTION, database_config

TESTING = os.getenv("TESTING", "").lower() == "true"
_settings = database_config()

if TESTING or not _settings["host"]:
    _sqlite_path = os.getenv("SQLITE_DB_PATH", f"./{_settings['dbname']}.db")
    DATABASE_URL = f"sqlite:///{_sqlite_path}"
    engine = create_engine(DATABASE_URL, connect_args={"timeout": 10}, hide_parameters=TESTING)

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection, _record):
        connection.execute("PRAGMA foreign_keys=ON")
else:
    DATABASE_URL = URL.create(
        "postgresql+psycopg2", username=_settings["user"], password=_settings["password"],
        host=_settings["host"], port=int(_settings["port"]), database=_settings["dbname"],
    )
    engine = create_engine(
        DATABASE_URL, pool_pre_ping=True, pool_size=5, max_overflow=10, pool_timeout=3,
        hide_parameters=True, connect_args={"connect_timeout": _settings["connect_timeout"]},
    )

SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
Base = declarative_base()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
