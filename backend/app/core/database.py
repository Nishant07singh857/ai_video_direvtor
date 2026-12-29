import logging

from fastapi import HTTPException
from sqlalchemy.exc import InterfaceError, OperationalError
from sqlalchemy.exc import TimeoutError as SQLAlchemyTimeoutError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from app.core.config import settings

logger = logging.getLogger(__name__)


class Base(DeclarativeBase):
    ...


from sqlalchemy import event
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles

@compiles(JSONB, 'sqlite')
def compile_jsonb_sqlite(type_, compiler, **kw):
    return 'JSON'

if settings.DATABASE_URL.startswith("sqlite"):
    engine = create_async_engine(
        settings.DATABASE_URL,
        echo=settings.DEBUG,
    )
    
    # Writers queue instead of failing instantly with "database is locked"
    # under concurrency; FK enforcement matches Postgres behaviour.
    _sqlite_busy_timeout_ms = settings.SQLITE_BUSY_TIMEOUT_MS

    @event.listens_for(engine.sync_engine, "connect")
    def set_sqlite_pragma(dbapi_connection, connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA synchronous=NORMAL")
        cursor.execute(f"PRAGMA busy_timeout={_sqlite_busy_timeout_ms}")
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()
else:
    engine = create_async_engine(
        settings.DATABASE_URL,
        echo=settings.DEBUG,
        # Pool budget: api(2 workers)+3 celery processes x (5+5) = 50
        # connections max, half of default Postgres max_connections=100
        # (was 10+10 per process = up to 100, starving migrations/admin).
        pool_size=5,
        max_overflow=5,
        pool_timeout=60,
        pool_recycle=1800,
        pool_pre_ping=True,
        connect_args={
            "statement_cache_size": 0,
            "prepared_statement_cache_size": 0,
        }
    )

async_session_maker = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


async def get_db() -> AsyncSession:
    session = async_session_maker()
    try:
        yield session
    except Exception:
        # A failed request must not leave a half-written transaction to be
        # committed by a later user of a pooled connection.  Roll back
        # (best-effort: the DB may be the thing that is down), then re-raise
        # so the middleware can map it to a clean 503/500.
        try:
            await session.rollback()
        except Exception:
            pass
        raise
    finally:
        await session.close()


def is_db_unavailable(exc: BaseException) -> bool:
    """True for transient DB failures clients should retry (lock/pool/conn)."""
    return isinstance(
        exc, (OperationalError, InterfaceError, SQLAlchemyTimeoutError, TimeoutError)
    )


def db_error_http_exception(exc: Exception, context: str) -> HTTPException:
    """Map a DB failure to a clean client error; never leak str(exc).

    The raw exception (SQL, parameters, hashes) is logged server-side only.
    Transient lock/pool/connection failures become 503 + Retry-After so
    clients back off instead of treating them as permanent 500s.
    """
    logger.exception("Database error during %s", context, exc_info=exc)
    if is_db_unavailable(exc):
        return HTTPException(
            status_code=503,
            detail="Database temporarily unavailable, please retry",
            headers={"Retry-After": "2"},
        )
    return HTTPException(status_code=500, detail="Internal server error")


# NOTE: no init_db()/create_all helper here on purpose: schema comes from
# Alembic migrations (Postgres). A create_all shortcut wired into prod
# would silently drift from migrations. Dev SQLite tables are created by
# scripts/seed_demo_project.py explicitly.
