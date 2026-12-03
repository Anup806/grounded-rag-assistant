from collections.abc import Generator

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import settings
from app.db.models import Base

database_url = settings.DATABASE_URL
if database_url.startswith("postgres://"):
    database_url = database_url.replace("postgres://", "postgresql://", 1)

engine_options: dict = {"pool_pre_ping": True}
if database_url.startswith("sqlite"):
    engine_options["connect_args"] = {"check_same_thread": False}

engine = create_engine(database_url, **engine_options)

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


def create_tables() -> bool:
    """Create all database tables on startup for the configured database."""
    Base.metadata.create_all(bind=engine)
    # Legacy documents have no reliable owner and must never remain searchable.
    if "documents" in inspect(engine).get_table_names():
        columns = {column["name"] for column in inspect(engine).get_columns("documents")}
    else:
        columns = set()
    legacy_documents = bool(columns and "session_id" not in columns)
    if legacy_documents:
        with engine.begin() as connection:
            connection.execute(text("ALTER TABLE documents ADD COLUMN session_id VARCHAR NOT NULL DEFAULT ''"))
    return legacy_documents


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency that yields a database session."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
