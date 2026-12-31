from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, declarative_base

from .config import DATABASE_URL

engine = create_engine(
    DATABASE_URL,
    connect_args={"check_same_thread": False},
    echo=False,
)

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

Base = declarative_base()


def get_db():
    """FastAPI dependency that yields a database session."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db():
    """Create a fresh schema; never mutate an existing outdated database.

    Existing databases must be migrated explicitly with
    ``python -m app.db_migrate --db <path> --apply`` after a dry run and a
    verified snapshot.  Startup fails closed if the schema is outdated.
    """
    from . import models  # noqa: F401
    from .db_migrate import ensure_schema_for_startup

    ensure_schema_for_startup(engine)
