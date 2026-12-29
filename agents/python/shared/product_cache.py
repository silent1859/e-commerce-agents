"""Cache public catalog reads only. MySQL remains authoritative for checkout."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import random
from collections.abc import Awaitable, Callable
from typing import Any
from uuid import uuid4

from redis.asyncio import Redis
from redis.exceptions import RedisError

from shared.config import settings
from shared.product_bloom import definitely_absent

logger = logging.getLogger(__name__)
_client: Redis | None = None
_ERRORS = (RedisError, OSError, TimeoutError, ValueError)
# Invalidation revokes a pending fill as well as deleting the cached value.
_FINISH = """
if redis.call('GET', KEYS[2]) ~= ARGV[1] then return 0 end
if ARGV[2] ~= '' then redis.call('SET', KEYS[1], ARGV[2], 'EX', ARGV[3]) end
return redis.call('DEL', KEYS[2])
"""


def client() -> Redis:
    global _client
    if _client is None:
        _client = Redis.from_url(
            settings.REDIS_URL, decode_responses=True, socket_connect_timeout=0.15, socket_timeout=0.25
        )
    return _client


async def close_cache() -> None:
    global _client
    if _client is not None:
        await _client.aclose()
        _client = None


def epoch_key() -> str:
    return settings.PRODUCT_CACHE_NAMESPACE + ":epoch"


async def invalidate_catalog() -> None:
    """Rotate the catalog generation after a committed catalog change."""
    if not settings.PRODUCT_CACHE_ENABLED:
        return
    try:
        async with asyncio.timeout(0.4):
            await client().set(epoch_key(), uuid4().hex)
    except _ERRORS:
        logger.warning("Catalog invalidation failed, relying on bounded TTL")


def entry_key(epoch: str, kind: str, identity: str) -> str:
    digest = hashlib.sha256(identity.encode()).hexdigest()
    return f"{settings.PRODUCT_CACHE_NAMESPACE}:{epoch}:{kind}:{digest}"


async def invalidate_stock(product_ids: list[str]) -> None:
    if not settings.PRODUCT_CACHE_ENABLED or not product_ids:
        return
    try:
        async with asyncio.timeout(0.4):
            cache = client()
            epoch = await cache.get(epoch_key()) or "0"
            keys = [entry_key(epoch, "detail", pid) for pid in product_ids]
            await cache.delete(*keys, *(key + ":fill" for key in keys))
    except _ERRORS:
        logger.warning("Stock invalidation failed, relying on bounded TTL")


async def cached(
    kind: str, identity: str, ttl: int, load: Callable[[], Awaitable[Any]], *, check_product: bool = False
) -> Any:
    if not settings.PRODUCT_CACHE_ENABLED:
        return await load()
    owner = uuid4().hex
    try:
        async with asyncio.timeout(12 if kind == "semantic" else 2):
            cache = client()
            epoch = await cache.get(epoch_key()) or "0"
            key = entry_key(epoch, kind, identity)
            lease = key + ":fill"
            while True:
                raw = await cache.get(key)
                if raw is not None:
                    return json.loads(raw)
                if check_product:
                    if await definitely_absent(cache, epoch_key(), epoch, identity):
                        return None
                    check_product = False
                if await cache.set(lease, owner, nx=True, ex=20):
                    break
                await asyncio.sleep(random.uniform(0.025, 0.06))
    except _ERRORS:
        # Keep the loader outside the Redis exception handler.
        pass
    else:
        payload = ""
        try:
            try:
                async with asyncio.timeout(0.3):
                    raw = await cache.get(key)
                    if raw is not None:
                        return json.loads(raw)
            except _ERRORS:
                pass
            value = await load()
            if not value or (isinstance(value, dict) and "error" in value):
                ttl = 10
            try:
                encoded = json.dumps(value, ensure_ascii=False, allow_nan=False)
                if len(encoded.encode()) <= 512_000:
                    payload = encoded
            except (ValueError, TypeError):
                logger.warning("Skipping non-JSON catalog result")
            return value
        finally:
            try:
                async with asyncio.timeout(0.4):
                    await cache.eval(_FINISH, 2, key, lease, owner, payload, ttl + random.randint(0, ttl // 5))
            except _ERRORS:
                logger.debug("Skipped cache fill, lease will expire")
    return await load()
