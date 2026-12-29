"""Chunk boundaries, real MySQL replacement, and Redis lease/invalidation semantics."""

import asyncio
import math
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from ecommerce_db import Pool
from redis.asyncio import Redis

from product_discovery import tools
from product_discovery.embedding_sync import encode_children, sync_once
from product_discovery.evidence import BUDGET, pack_products, token_count
from shared import db, product_cache
from shared.product_embeddings import (
    CHUNK_BYTES,
    build_embedding_text,
    ensure_source_hash_column,
    product_chunks,
    split_section,
)


def test_chunk_boundaries() -> None:
    product = dict(name="耳机", category="audio", brand="品牌", price=20, description="短描述", specs={})
    assert product_chunks(product) == [("product", build_embedding_text(product))]
    text = "😀耳机。\n" * 1200 + "x" * 9000 + "尾部"
    assert "".join(split_section(text, 100)) == text
    chunks = product_chunks({**product, "description": text, "specs": {"续航": "45小时"}})
    assert all(t.startswith("耳机") and len(t.encode()) <= CHUNK_BYTES for _, t in chunks)
    assert chunks[-1][0] == "specs" and "45小时" in chunks[-1][1]
    assert "尾部" in chunks[-2][1]


class Encoder:
    def __init__(self) -> None:
        self.calls = 0
        self.embeddings = self

    async def create(self, model: str, input: list[str]) -> Any:
        self.calls += 1
        return SimpleNamespace(
            data=[
                SimpleNamespace(index=i, embedding=[1.0, 0.0] if "battery" in t else [0.0, 1.0])
                for i, t in reversed(list(enumerate(input)))
            ]
        )


async def test_multi_batch_order() -> None:
    encoder = Encoder()
    vectors = await encode_children(encoder, "test", [("specs", "battery")] + [("description", "x")] * 22)
    assert encoder.calls == 2
    assert vectors == [[1.0, 0.0]] + [[0.0, 1.0]] * 22


async def test_rebuild_and_retrieve(clean_db: Pool, monkeypatch: pytest.MonkeyPatch) -> None:
    pid = str(uuid4())
    encoder = Encoder()
    monkeypatch.setattr(db, "_pool", clean_db)
    monkeypatch.setattr(tools, "get_embedding_profile", lambda: "test")
    monkeypatch.setattr(tools, "get_embedding_model", lambda: "test")
    monkeypatch.setattr(tools, "create_embedding_client", lambda: encoder)
    async with clean_db.acquire() as conn:
        await ensure_source_hash_column(conn)
        await conn.execute(
            """INSERT INTO products(id, name, description, category, price, specs)
                           VALUES ($1, 'Headset', $2, 'A', 20, $3)""",
            pid,
            "超长" * 3000,
            {"battery": "45h"},
        )
        assert await sync_once(conn, encoder, "test", "test") == (1, 0)
        assert await sync_once(conn, encoder, "test", "test") == (0, 0)
        results = await tools.semantic_search(query="battery")
        assert len(results) == 1 and results[0]["id"] == pid
        assert results[0]["chunk_type"] == "specs" and "45h" in results[0]["matched_chunk"]
        await conn.execute("DELETE FROM product_embeddings WHERE product_id=$1 AND chunk_index=1", pid)
        assert await sync_once(conn, encoder, "test", "test") == (1, 0)
        await conn.execute("UPDATE products SET description='short' WHERE id=$1", pid)
        assert await sync_once(conn, encoder, "test", "test") == (1, 0)
        assert await conn.fetchval("SELECT COUNT(*) FROM product_embeddings WHERE product_id=$1", pid) == 1
        short = (await tools.semantic_search(query="battery"))[0]
        assert short["description"] == "short" and "45h" in str(short["specs"])


async def test_cache_coalesces_and_invalidates(redis_client: Redis, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(product_cache.settings, "PRODUCT_CACHE_ENABLED", True)
    monkeypatch.setattr(product_cache, "_client", redis_client)
    calls = 0

    async def load() -> dict:
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.04)
        return {"stock": calls}

    async def read() -> dict:
        return await product_cache.cached("detail", "a", 20, load)

    assert await asyncio.gather(*(read() for _ in range(8))) == [{"stock": 1}] * 8
    assert calls == 1
    await product_cache.invalidate_stock(["a"])
    assert await read() == {"stock": 2}
    await product_cache.invalidate_catalog()
    assert await read() == {"stock": 3}


async def test_revoke_inflight_fill(redis_client: Redis, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(product_cache.settings, "PRODUCT_CACHE_ENABLED", True)
    monkeypatch.setattr(product_cache, "_client", redis_client)

    async def stale() -> int:
        await product_cache.invalidate_stock(["x"])
        return 2

    async def current() -> int:
        return 1

    await product_cache.cached("detail", "x", 20, stale)
    assert await product_cache.cached("detail", "x", 20, current) == 1


async def test_catalog_endpoints(clean_db: Pool, redis_client: Redis, monkeypatch: pytest.MonkeyPatch) -> None:
    from orchestrator.routes import legacy

    monkeypatch.setattr(product_cache.settings, "PRODUCT_CACHE_ENABLED", True)
    monkeypatch.setattr(product_cache, "_client", redis_client)
    monkeypatch.setattr(db, "_pool", clean_db)
    pid = str(uuid4())
    await clean_db.execute(
        """INSERT INTO products(id, name, description, category, price)
                           VALUES ($1, 'Headset', 'audio', 'A', 20)""",
        pid,
    )
    assert (await legacy.get_product(pid))["price"] == 20
    assert (await legacy.list_products(category="A"))["total"] == 1
    assert (await legacy.list_products(category="B"))["total"] == 0
    assert (await tools.get_product_details(product_id=pid))["price"] == 20
    assert (await tools.search_products(category="A"))[0]["price"] == 20
    await clean_db.execute("UPDATE products SET price=30 WHERE id=$1", pid)
    assert (await legacy.get_product(pid))["price"] == 20
    await product_cache.invalidate_catalog()
    assert (await legacy.get_product(pid))["price"] == 30
    assert (await tools.get_product_details(product_id=pid))["price"] == 30
    assert (await tools.search_products(category="A"))[0]["price"] == 30
    assert (await legacy.list_products(category="A"))["products"][0]["price"] == 30


async def test_unreachable_cache_loads_once(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(product_cache.settings, "PRODUCT_CACHE_ENABLED", True)
    async with Redis(host="127.0.0.1", port=0, socket_connect_timeout=0.05) as unavailable:
        monkeypatch.setattr(product_cache, "_client", unavailable)
        calls = 0

        async def load() -> str:
            nonlocal calls
            calls += 1
            return "db"

        assert await product_cache.cached("detail", "p", 5, load) == "db"
        assert calls == 1


async def test_migrate_existing_catalog(clean_db: Pool) -> None:
    async with clean_db.acquire() as conn:
        await conn.execute("""ALTER TABLE product_embeddings DROP INDEX uq_product_chunk,
                           DROP COLUMN chunk_index, DROP COLUMN chunk_count, DROP COLUMN chunk_text,
                           DROP COLUMN chunk_type""")
        await ensure_source_hash_column(conn)
        await ensure_source_hash_column(conn)
        assert await conn.fetch("SELECT chunk_index, chunk_count, chunk_text, chunk_type FROM product_embeddings") == []


async def test_bloom_blocks_unknown_ids_and_refreshes(
    clean_db: Pool, redis_client: Redis, monkeypatch: pytest.MonkeyPatch
) -> None:
    from fastapi import HTTPException

    from orchestrator.routes import legacy
    from shared.product_bloom import definitely_absent

    monkeypatch.setattr(product_cache.settings, "PRODUCT_CACHE_ENABLED", True)
    monkeypatch.setattr(product_cache, "_client", redis_client)
    monkeypatch.setattr(db, "_pool", clean_db)
    pid, new_id = str(uuid4()), str(uuid4())
    insert = "INSERT INTO products(id, name, description, category, price) VALUES ($1, 'Headset','audio','A',20)"
    await clean_db.execute(insert, pid)
    epoch_key = product_cache.epoch_key()
    assert not await definitely_absent(redis_client, epoch_key, "0", pid)
    assert not await definitely_absent(redis_client, epoch_key, "0", pid.upper() + " ")
    assert await definitely_absent(redis_client, epoch_key, "0", new_id)

    async def must_not_load() -> None:
        pytest.fail("Absent product should not reach the detail loader")

    assert await product_cache.cached("detail", new_id, 20, must_not_load, check_product=True) is None
    with pytest.raises(HTTPException) as error:
        await legacy.get_product(new_id)
    assert error.value.status_code == 404
    assert "error" in await tools.get_product_details(product_id=new_id)
    assert await redis_client.dbsize() == 1
    await clean_db.execute(insert, new_id)
    await product_cache.invalidate_catalog()
    assert (await legacy.get_product(new_id))["id"] == new_id
    assert (await tools.get_product_details(product_id=new_id))["id"] == new_id
    assert not await definitely_absent(redis_client, epoch_key, "0", new_id)


async def test_bloom_fails_open_and_false_positive(
    clean_db: Pool, redis_client: Redis, monkeypatch: pytest.MonkeyPatch
) -> None:
    from shared import product_bloom

    monkeypatch.setattr(product_cache.settings, "PRODUCT_CACHE_ENABLED", True)
    monkeypatch.setattr(product_cache, "_client", redis_client)
    monkeypatch.setattr(db, "_pool", clean_db)
    epoch_key = product_cache.epoch_key()
    key = f"{epoch_key}:0:bloom:v1"
    pid = str(uuid4())
    await clean_db.execute("INSERT INTO products(id,name,description,category,price) VALUES ($1,'A','B','C',1)", pid)
    monkeypatch.setattr(product_bloom, "MAX_IDS", 0)
    assert not await product_bloom.definitely_absent(redis_client, epoch_key, "0", pid)
    assert not await redis_client.exists(key)
    assert (await tools.get_product_details(product_id=pid))["id"] == pid
    # Saturate every bit to force a false positive. MySQL still decides existence.
    await redis_client.set(key, bytes([255]) * 128, ex=60)
    missing = str(uuid4())
    assert "error" in await tools.get_product_details(product_id=missing)
    negative = product_cache.entry_key("0", "agent-detail", missing)
    assert 0 < await redis_client.ttl(negative) <= 12


async def test_semantic_parent_bonus(clean_db: Pool, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(db, "_pool", clean_db)
    monkeypatch.setattr(tools, "get_embedding_profile", lambda: "test")
    monkeypatch.setattr(tools, "get_embedding_model", lambda: "test")
    monkeypatch.setattr(tools, "create_embedding_client", Encoder)
    cases = {
        "multi": [("a", 0.95), ("a", 0.949), ("b", 0.90), ("c", 0.88), ("d", 0.87)],
        "single": [("single", 0.965)],
        "capped": [("x", 0.93), ("y", 0.929), ("z", 0.928)],
        "relative": [("one", 0.94), ("two", 0.83)],
        "absolute": [("low", 0.75), ("lower", 0.69)],
    }
    async with clean_db.acquire() as conn:
        await ensure_source_hash_column(conn)
        for name, hits in cases.items():
            pid = str(uuid4())
            await conn.execute(
                "INSERT INTO products(id,name,description,category,price) VALUES ($1,$2,'short','A',20)", pid, name
            )
            for index, (text, score) in enumerate(hits):
                await conn.execute(
                    """INSERT INTO product_embeddings
                    (product_id,embedding_model,embedding,chunk_index,chunk_count,chunk_type,chunk_text)
                    VALUES ($1,'test',$2,$3,$4,'description',$5)""",
                    pid,
                    [score, math.sqrt(1 - score**2)],
                    index,
                    len(hits),
                    text,
                )
    results = await tools.semantic_search(query="battery", limit=5)
    assert [r["name"] for r in results] == list(cases)
    assert results[0]["similarity"] == 0.95
    assert results[0]["matched_chunk"] == "a"
    assert [r["matched_chunk"] for r in results[0]["additional_chunks"]] == ["b", "c"]
    assert results[1]["description"] == "short"
    assert all("additional_chunks" not in r for r in results[3:])


@pytest.mark.parametrize("offline", [False, True])
def test_pack_budget(offline: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    if offline:
        monkeypatch.setattr("product_discovery.evidence._encoding", lambda: None)
    rows = [
        dict(
            id=i,
            name="item",
            price=1,
            rating=4,
            category="a",
            brand=None,
            image_url=None,
            similarity=0.9,
            score=0.01,
            matched_chunk="超长😀" * 300,
            description="text",
            chunk_type="description",
            chunk_index=0,
            specs=None,
        )
        for i in range(5)
    ]
    packed = pack_products(rows)
    assert len(packed) == 5 and token_count(packed) <= BUDGET
    assert all(item["matched_chunk"].endswith("...") for item in packed)
