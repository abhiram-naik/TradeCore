"""Async SQLAlchemy engine (psycopg 3 driver)."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine


def make_engine(url: str) -> AsyncEngine:
    return create_async_engine(
        url,
        pool_size=10,
        max_overflow=5,
        pool_pre_ping=True,   # Neon closes idle connections; detect and replace them
        pool_recycle=300,
    )
