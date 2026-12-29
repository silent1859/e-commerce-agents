"""MySQL connection pool management."""

from __future__ import annotations

import ecommerce_db

from shared.config import settings
from shared.product_cache import close_cache

_pool: ecommerce_db.Pool | None = None


async def init_db_pool() -> None:
    """Initialize the MySQL connection pool. Call in agent lifespan startup."""
    global _pool
    _pool = await ecommerce_db.create_pool(
        settings.DATABASE_URL,
        min_size=5,
        max_size=20,
    )


def get_pool() -> ecommerce_db.Pool:
    """Get the connection pool. Raises if not initialized."""
    if _pool is None:
        raise RuntimeError("DB pool not initialized — call init_db_pool() first")
    return _pool


async def close_db_pool() -> None:
    """Close the connection pool. Call in agent lifespan shutdown."""
    global _pool
    await close_cache()
    if _pool:
        from shared.langgraph_checkpoints import release_langgraph_savers

        release_langgraph_savers(_pool)
        await _pool.close()
        _pool = None
