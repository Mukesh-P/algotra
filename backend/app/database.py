from sqlalchemy import create_engine, event
from sqlalchemy.orm import declarative_base, sessionmaker

from .config import get_settings

settings = get_settings()
_is_sqlite = settings.database_url.startswith("sqlite")

# timeout = SQLite busy_timeout (seconds): a writer waits for the lock instead of
# failing instantly — needed because a background cache fetch and the live server
# write/read the same file concurrently.
connect_args = {"check_same_thread": False, "timeout": 30} if _is_sqlite else {}

# Bigger pool + pre-ping: the daily candle updater and the score refresher run in
# background threads while the UI keeps polling, so the default 5+10 pool could be
# exhausted during a heavy update (→ "QueuePool limit reached" 500s). WAL lets
# many readers run concurrently, so extra read connections are safe.
engine = create_engine(
    settings.database_url,
    connect_args=connect_args,
    future=True,
    pool_size=20,
    max_overflow=40,
    pool_timeout=60,
    pool_pre_ping=True,
)


if _is_sqlite:
    @event.listens_for(engine, "connect")
    def _sqlite_pragmas(dbapi_conn, _record):
        cur = dbapi_conn.cursor()
        # WAL lets readers and a single writer work at once (no "database is locked"
        # storms); busy_timeout backstops the connect_args timeout.
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA busy_timeout=30000")
        cur.execute("PRAGMA synchronous=NORMAL")
        cur.close()


SessionLocal = sessionmaker(
    bind=engine, autoflush=False, autocommit=False, future=True
)
Base = declarative_base()


def get_db():
    """FastAPI dependency yielding a scoped DB session."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db() -> None:
    # Import models so they register on Base.metadata before create_all.
    from . import models  # noqa: F401

    Base.metadata.create_all(bind=engine)
