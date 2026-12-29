"""Versioned product-ID Bloom snapshot using plain Redis 7 strings and GETBIT."""

from __future__ import annotations

import asyncio
from hashlib import sha256
from struct import unpack
from uuid import uuid4

from ecommerce_db import OperationalError
from redis.asyncio import Redis

# Never publish a partial ID list. Larger catalogs need a paginated background build.
MAX_IDS = 100_000
TTL = 60
_CHECK = """
local bits = redis.call('STRLEN', KEYS[1]) * 8
if bits == 0 then return -1 end
if (redis.call('GET', KEYS[2]) or '0') ~= ARGV[1] then return 1 end
for i = 2, #ARGV do
    if redis.call('GETBIT', KEYS[1], tonumber(ARGV[i]) % bits) == 0 then return 0 end
end
return 1
"""
_PUBLISH = """
if redis.call('GET', KEYS[2]) ~= ARGV[1] then return 0 end
redis.call('DEL', KEYS[2])
if (redis.call('GET', KEYS[3]) or '0') ~= ARGV[2] then return 0 end
redis.call('SET', KEYS[1], ARGV[3], 'EX', ARGV[4])
return 1
"""


def hashes(product_id: str) -> tuple[int, ...]:
    # MySQL CHAR ignores trailing spaces. UUID records can be returned in lowercase.
    canonical = product_id.rstrip(" ").lower().encode()
    return unpack(">7I", sha256(canonical).digest()[:28])


def bitmap(ids: list[str]) -> bytes:
    data = bytearray(max(128, (len(ids) * 12 + 7) // 8))
    for pid in ids:
        for h in hashes(pid):
            bit = h % (8 * len(data))
            data[bit // 8] |= 128 >> (bit % 8)
    return bytes(data)


async def definitely_absent(cache: Redis, epoch_key: str, epoch: str, product_id: str) -> bool:
    """Called only on detail cache misses. Redis failures use the caller's fail-open path."""
    from shared.db import get_pool

    key = f"{epoch_key}:{epoch}:bloom:v1"
    args = (key, epoch_key, epoch, *hashes(product_id))
    result = await cache.eval(_CHECK, 2, *args)
    if result != -1:
        return result == 0
    lease = key + ":build"
    owner = uuid4().hex
    if not await cache.set(lease, owner, nx=True, ex=10):
        return False
    # A failed or oversized scan leaves the short lease in place to throttle retries.
    try:
        async with asyncio.timeout(1.0):
            rows = await get_pool().fetch(f"SELECT id FROM products LIMIT {MAX_IDS + 1}")
            if len(rows) > MAX_IDS:
                return False
            data = await asyncio.to_thread(bitmap, [str(row["id"]) for row in rows])
    except (TimeoutError, OperationalError):
        return False
    if not await cache.eval(_PUBLISH, 3, key, lease, epoch_key, owner, epoch, data, TTL):
        return False
    return await cache.eval(_CHECK, 2, *args) == 0
