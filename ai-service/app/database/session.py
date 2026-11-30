"""SQLAlchemy 2.x Database Session and Async Engine Configuration.

Provides async engine and sessionmaker using asyncpg, supporting both
asyncpg connection pool operations and high-level SQLAlchemy ORM sessions.
"""

from collections.abc import AsyncGenerator
import logging
from typing import Any

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from app.core.config import get_settings
from app.core.errors import ServiceUnavailableError

logger = logging.getLogger("research_os.database")


class Base(DeclarativeBase):
    """Base declarative model for ResearchOS."""
    pass


_async_engine: AsyncEngine | None = None
_async_session_factory: async_sessionmaker[AsyncSession] | None = None


def get_async_db_url(url: str | None = None) -> str:
    """Format connection URL for SQLAlchemy asyncpg driver."""
    settings = get_settings()
    raw_url = url or settings.effective_database_url or ""
    if not raw_url:
        return ""
    if raw_url.startswith("postgres://"):
        raw_url = raw_url.replace("postgres://", "postgresql+asyncpg://", 1)
    elif raw_url.startswith("postgresql://"):
        raw_url = raw_url.replace("postgresql://", "postgresql+asyncpg://", 1)
    
    # Strip unsupported sslmode parameter if present for asyncpg
    # asyncpg handles SSL via query parameters differently or ssl=True
    if "sslmode=" in raw_url:
        import urllib.parse
        parsed = urllib.parse.urlparse(raw_url)
        query_params = urllib.parse.parse_qs(parsed.query)
        sslmode = query_params.pop("sslmode", None)
        # asyncpg accepts ssl in connect_args or ssl=require/verify-full
        new_query = urllib.parse.urlencode(query_params, doseq=True)
        raw_url = urllib.parse.urlunparse(parsed._replace(query=new_query))
    return raw_url


def init_engine() -> AsyncEngine:
    """Initialize the asynchronous SQLAlchemy engine."""
    global _async_engine, _async_session_factory
    if _async_engine is not None:
        return _async_engine

    db_url = get_async_db_url()
    if not db_url:
        logger.warning("DATABASE_URL is not set; SQLAlchemy async engine disabled.")
        raise ServiceUnavailableError(
            message="Database URL is not configured",
            code="DATABASE_CONFIG_MISSING",
        )

    connect_args: dict[str, Any] = {}
    # If connecting to Neon or cloud Postgres with SSL
    if "neon.tech" in db_url or "ssl=require" in db_url:
        import ssl
        ssl_ctx = ssl.create_default_context()
        ssl_ctx.check_hostname = False
        ssl_ctx.verify_mode = ssl.CERT_NONE
        connect_args["ssl"] = ssl_ctx

    _async_engine = create_async_engine(
        db_url,
        echo=False,
        future=True,
        pool_pre_ping=True,
        pool_size=10,
        max_overflow=20,
        connect_args=connect_args,
    )
    _async_session_factory = async_sessionmaker(
        bind=_async_engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
    )
    logger.info("SQLAlchemy 2.x async engine initialized.")
    return _async_engine


async def close_engine() -> None:
    """Close async engine gracefully."""
    global _async_engine, _async_session_factory
    if _async_engine is not None:
        await _async_engine.dispose()
        _async_engine = None
        _async_session_factory = None
        logger.info("SQLAlchemy 2.x async engine disposed.")


async def get_db_session() -> AsyncGenerator[AsyncSession, None]:
    """FastAPI dependency yielding an async SQLAlchemy session with transaction management."""
    global _async_session_factory
    if _async_session_factory is None:
        init_engine()
    assert _async_session_factory is not None
    async with _async_session_factory() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()
