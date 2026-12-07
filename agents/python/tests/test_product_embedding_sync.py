from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import httpx
import pytest
from ecommerce_db import Pool
from openai import APIConnectionError

import shared.db as db
from product_discovery import tools
from product_discovery.embedding_sync import sync_once

PROFILE = "sync-test"


async def insert_product(pool: Pool) -> UUID:
    pid = uuid4()
    async with pool.acquire() as conn:
        await conn.execute(
            """INSERT INTO products (id, name, description, price, category)
               VALUES ($1, 'Headphones', 'Original', 10, 'A')""",
            pid,
        )
    return pid


def embedding_response() -> SimpleNamespace:
    return SimpleNamespace(data=[SimpleNamespace(index=0, embedding=[1.0, 0.0])])


async def test_sync_retries_and_hides_an_outdated_vector(clean_db: Pool, monkeypatch: pytest.MonkeyPatch) -> None:
    pid = await insert_product(clean_db)
    create = AsyncMock(return_value=embedding_response())
    client = SimpleNamespace(embeddings=SimpleNamespace(create=create))
    monkeypatch.setattr(db, "_pool", clean_db)
    monkeypatch.setattr(tools, "get_embedding_profile", lambda: PROFILE)
    monkeypatch.setattr(tools, "get_embedding_model", lambda: PROFILE)
    monkeypatch.setattr(tools, "create_embedding_client", lambda: client)

    async with clean_db.acquire() as conn:
        assert await sync_once(conn, client, PROFILE, PROFILE) == (1, 0)
        assert await sync_once(conn, client, PROFILE, PROFILE) == (0, 0)
        create.assert_awaited_once()
        original = await conn.fetchval("SELECT source_hash FROM product_embeddings WHERE product_id = $1", pid)
        await conn.execute("UPDATE products SET description = 'Revised' WHERE id = $1", pid)
        create.side_effect = APIConnectionError(request=httpx.Request("POST", "http://embedding.test"))
        with pytest.raises(APIConnectionError):
            await sync_once(conn, client, PROFILE, PROFILE)

    results = await tools.semantic_search(query="Headphones")
    assert len(results) == 1 and results[0]["similarity"] is None
    assert "error" in (await tools.find_similar_products(product_id=str(pid)))[0]

    create.side_effect = None
    async with clean_db.acquire() as conn:
        assert await sync_once(conn, client, PROFILE, PROFILE) == (1, 0)
        assert "Revised" in create.call_args.kwargs["input"][0]
        assert (
            await conn.fetchval(
                "SELECT COUNT(*) FROM product_embeddings WHERE product_id = $1 AND source_hash <> $2", pid, original
            )
            == 1
        )
        await conn.execute("UPDATE products SET is_active = FALSE WHERE id = $1", pid)
        assert await sync_once(conn, client, PROFILE, PROFILE) == (0, 0)

    assert await tools.semantic_search(query="Headphones") == []
    async with clean_db.acquire() as conn:
        await conn.execute("DELETE FROM products WHERE id = $1", pid)
        assert await conn.fetchval("SELECT COUNT(*) FROM product_embeddings WHERE product_id = $1", pid) == 0


async def test_sync_discards_an_embedding_if_product_changes_during_inference(clean_db: Pool) -> None:
    pid = await insert_product(clean_db)

    async def edit_during_inference(**_: object) -> SimpleNamespace:
        async with clean_db.acquire() as conn:
            await conn.execute("UPDATE products SET description = 'Latest' WHERE id = $1", pid)
        return embedding_response()

    create = AsyncMock(side_effect=edit_during_inference, return_value=embedding_response())
    client = SimpleNamespace(embeddings=SimpleNamespace(create=create))
    async with clean_db.acquire() as conn:
        assert await sync_once(conn, client, PROFILE, PROFILE) == (0, 0)
        assert await conn.fetchval("SELECT COUNT(*) FROM product_embeddings WHERE product_id = $1", pid) == 0
        create.side_effect = None
        assert await sync_once(conn, client, PROFILE, PROFILE) == (1, 0)
        assert "Latest" in create.call_args.kwargs["input"][0]
