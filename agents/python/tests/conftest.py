"""
Shared pytest fixtures for every agents/ test module.

Policy:
- Never mock the database. Tests that touch DB use the `mysql_pool` fixture
  which provisions a real Postgres container via testcontainers.
- Never mock Redis either, for the same reason — tests that touch it use the
  `redis_client` fixture (a real container via testcontainers).
- Never call a real LLM. Tests use the `fake_chat_client` fixture.
- Session-scoped containers so the test suite is fast; per-test clean slate
  via the `clean_db`/`redis_client` fixtures (delete/flush between tests,
  keep the container itself running for the whole session).
"""

from __future__ import annotations

import os
from collections.abc import AsyncGenerator, Generator
from pathlib import Path
from typing import Any
from uuid import uuid4

import ecommerce_db
import pytest
import pytest_asyncio
import redis.asyncio as redis_asyncio
from testcontainers.community.mysql import MySqlContainer
from testcontainers.community.redis import RedisContainer

REPO_ROOT = Path(__file__).resolve().parents[3]
# Existing tests pin reference MAF contracts; test_langgraph_runtime explicitly
# selects LangGraph and exercises its real graphs without provider requests.
os.environ.setdefault("AGENT_FRAMEWORK", "maf")
# Only explicit integration tests may use the isolated Redis container.
os.environ["PRODUCT_CACHE_ENABLED"] = "false"
INIT_SQL = REPO_ROOT / "docker" / "mysql" / "init.sql"


def pytest_configure(config: pytest.Config) -> None:
    """Fail fast with a clear message if agent_framework's __init__.py got wiped.

    A plain `uv sync` re-resolution has been observed to leave this file
    empty. Root cause: uv hardlinks installed site-packages files back into
    its shared cache on Linux, so any in-place write to the file — e.g. an
    older version of patch_maf.py's write_text() — truncates the cache's
    copy too, corrupting every future `uv sync` (in this or any other
    project) that resolves to the same cache entry. Once the cache itself is
    corrupted, `uv sync --reinstall-package` alone just re-links the same
    broken archive — the cache entry has to be purged first. Without this
    check, the failure mode is a confusing ImportError deep inside an
    unrelated test. See issue #5.
    """
    import agent_framework

    init_path = Path(agent_framework.__file__)
    if init_path.read_text().strip() == "":
        pytest.exit(
            f"agent_framework's __init__.py is empty ({init_path}) — the "
            "installed package is broken. Recover with:\n"
            "  cd agents/python\n"
            "  uv cache clean agent-framework-core\n"
            "  uv sync --reinstall-package agent-framework-core --all-packages --extra dev",
            returncode=1,
        )


# ─────────────────────── Postgres fixture ───────────────────────


@pytest.fixture(scope="session")
def mysql_container() -> Generator[MySqlContainer, None, None]:
    """One Postgres container per test session — fast and isolated."""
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
    """Asyncpg pool against the shared test container."""
    pool = await ecommerce_db.create_pool(database_url, min_size=1, max_size=5)
    try:
        yield pool
    finally:
        await pool.close()


@pytest_asyncio.fixture
async def clean_db(mysql_pool: ecommerce_db.Pool) -> AsyncGenerator[ecommerce_db.Pool, None]:
    """Clear all data tables before the test; schema stays. Use when the test mutates DB."""
    async with mysql_pool.acquire() as conn:
        tables = await conn.fetch(
            "SELECT table_name FROM information_schema.tables WHERE table_schema = DATABASE()"
        )
        await conn.execute("SET FOREIGN_KEY_CHECKS=0")
        try:
            for row in tables:
                await conn.execute(f"DELETE FROM `{row['TABLE_NAME']}`")
        finally:
            await conn.execute("SET FOREIGN_KEY_CHECKS=1")
    yield mysql_pool


@pytest_asyncio.fixture
async def langgraph_checkpoint_db(
    mysql_pool: ecommerce_db.Pool,
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncGenerator[ecommerce_db.Pool, None]:
    """Real isolated checkpoint schema, sharing the app's real MySQL pool."""
    from shared import db
    from shared.config import settings
    from shared.langgraph_checkpoints import release_langgraph_savers

    schema = "test_langgraph_" + uuid4().hex
    monkeypatch.setattr(settings, "LANGGRAPH_CHECKPOINT_SCHEMA", schema)
    monkeypatch.setattr(db, "_pool", mysql_pool)
    try:
        yield mysql_pool
    finally:
        release_langgraph_savers(mysql_pool)
        # Only the freshly generated schema in the testcontainer is removed.
        assert schema.startswith("test_langgraph_") and schema.removeprefix("test_langgraph_").isalnum()
        await mysql_pool.execute(f"DROP TABLE IF EXISTS `{schema}_writes`, `{schema}_checkpoints`")


# ─────────────────────── Redis fixture ───────────────────────────


@pytest.fixture(scope="session")
def redis_container() -> Generator[RedisContainer, None, None]:
    """One Redis container per test session, mirroring mysql_container."""
    container = RedisContainer("redis:7-alpine")
    container.start()
    try:
        yield container
    finally:
        container.stop()


@pytest_asyncio.fixture
async def redis_client(redis_container: RedisContainer) -> AsyncGenerator[redis_asyncio.Redis, None]:
    """Real async Redis client against the shared test container, flushed before each test.

    RedisContainer.get_client() returns the sync `redis.Redis` — build the
    async client ourselves from the same host/port so it matches what
    shared/rate_limit.py actually uses at runtime (redis.asyncio.Redis).
    """
    client = redis_asyncio.Redis(
        host=redis_container.get_container_host_ip(),
        port=int(redis_container.get_exposed_port(6379)),
        decode_responses=True,
    )
    try:
        await client.flushdb()
        yield client
    finally:
        await client.aclose()


# ─────────────────────── Fake LLM fixtures ──────────────────────


class FakeChatClient:
    """
    Deterministic stand-in for the MAF ChatClient. Queue canned responses and
    assert on observed inputs. No real LLM traffic.
    """

    def __init__(self) -> None:
        self._responses: list[str] = []
        self.call_count: int = 0
        self.received_prompts: list[list[dict[str, Any]]] = []

    def enqueue(self, *responses: str) -> FakeChatClient:
        self._responses.extend(responses)
        return self

    async def complete(self, messages: list[dict[str, Any]], **_kwargs: Any) -> str:
        self.call_count += 1
        self.received_prompts.append(messages)
        if not self._responses:
            raise RuntimeError("FakeChatClient has no enqueued responses. Call enqueue(...) before invoking.")
        return self._responses.pop(0)


@pytest.fixture
def fake_chat_client() -> FakeChatClient:
    return FakeChatClient()


# ─────────────────────── Canary fixture ─────────────────────────


@pytest.fixture
def sample_env(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    """
    A minimal set of env vars every service needs. Use monkeypatch to set more per test.
    Keeps tests from accidentally reading the developer's real .env.
    """
    env = {
        "LLM_PROVIDER": "openai",
        "OPENAI_API_KEY": "test-key",
        "LLM_MODEL": "gpt-4.1",
        "JWT_SECRET": "test-secret-" + "0" * 48,
        "AGENT_SHARED_SECRET": "test-agent-secret",
        "OTEL_ENABLED": "false",
        "DATABASE_URL": os.environ.get("DATABASE_URL", "mysql://test:test@localhost/test"),
    }
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    return env
