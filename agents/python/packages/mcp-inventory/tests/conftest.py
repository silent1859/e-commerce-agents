"""
Shared pytest fixtures for ecommerce-mcp-inventory tests.

Policy:
- Never mock the database. DB tests use `mysql_pool` which provisions a
  real Postgres container via testcontainers.
- Uses the same production schema (docker/mysql/init.sql) as the main test suite.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator, Generator
from pathlib import Path

import ecommerce_db
import pytest
import pytest_asyncio
from testcontainers.community.mysql import MySqlContainer

REPO_ROOT = Path(__file__).resolve().parents[5]  # agents/python/packages/mcp-inventory/tests -> repo root
INIT_SQL = REPO_ROOT / "docker" / "mysql" / "init.sql"


@pytest.fixture(scope="session")
def mysql_container() -> Generator[MySqlContainer, None, None]:
    container = MySqlContainer("mysql:8.4", dbname="ecommerce_test", seed=str(INIT_SQL.parent))
    container.start()
    try:
        yield container
    finally:
        container.stop()


@pytest.fixture(scope="session")
def database_url(mysql_container: MySqlContainer) -> str:
    return mysql_container.get_connection_url()


@pytest_asyncio.fixture
async def mysql_pool(
    database_url: str,
) -> AsyncGenerator[ecommerce_db.Pool, None]:
    pool = await ecommerce_db.create_pool(database_url, min_size=1, max_size=5)
    try:
        yield pool
    finally:
        await pool.close()
