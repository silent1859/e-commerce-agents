"""Poll MySQL for active products whose embeddings are missing or stale."""

from __future__ import annotations

import argparse
import asyncio
import logging
import math
from typing import Any

import ecommerce_db
from openai import APIError, APIStatusError

from shared.config import settings
from shared.factory import get_embedding_model, get_embedding_profile, get_embeddings_client
from shared.product_cache import close_cache, invalidate_catalog
from shared.product_embeddings import PRODUCT_FIELDS, SOURCE_HASH, ensure_source_hash_column, product_chunks

logger = logging.getLogger(__name__)


# An older single-vector row has NULL ordinals and is rebuilt on the next scan.
COMPLETE = f"""SELECT 1 FROM product_embeddings pe
    WHERE pe.product_id = p.id AND pe.embedding_model = $1 AND pe.source_hash = {SOURCE_HASH}
    GROUP BY pe.product_id
    HAVING COUNT(*) = MIN(pe.chunk_count) AND MIN(pe.chunk_count) = MAX(pe.chunk_count)
       AND MIN(pe.chunk_index) = 0 AND MAX(pe.chunk_index) = COUNT(*) - 1"""


async def encode_children(client: Any, model: str, chunks: list[tuple[str, str]]) -> list[list[float]]:
    vectors = []
    for start in range(0, len(chunks), 20):
        texts = [text for _, text in chunks[start : start + 20]]
        async with asyncio.timeout(30):
            response = await client.embeddings.create(model=model, input=texts)
        items = sorted(response.data, key=lambda item: item.index)
        if [item.index for item in items] != list(range(len(texts))):
            raise ValueError("Incomplete or duplicate child embeddings")
        for item in items:
            vector = item.embedding
            if not vector or not all(math.isfinite(v) for v in vector) or not any(vector):
                raise ValueError("Invalid embedding")
            if (model == "BAAI/bge-m3" and len(vector) != 1024) or (vectors and len(vector) != len(vectors[0])):
                raise ValueError("Unexpected embedding dimensions")
            vectors.append(vector)
    return vectors


async def sync_once(
    conn: ecommerce_db.Connection, client: Any, model: str, profile: str, *, force: bool = False
) -> tuple[int, int]:
    """Return the number stored and the number of invalid products to retry."""
    stored = failed = 0
    cursor = ""
    while rows := await conn.fetch(
        f"""SELECT {PRODUCT_FIELDS}, {SOURCE_HASH} AS source_hash
            FROM products p
            WHERE p.is_active AND p.id > $2 AND ($3 OR NOT EXISTS ({COMPLETE}))
            ORDER BY p.id LIMIT 50""",
        profile,
        cursor,
        force,
    ):
        cursor = str(rows[-1]["id"])
        for product in rows:
            product_id, source_hash = product["id"], product["source_hash"]
            try:
                chunks = product_chunks(product)
                vectors = await encode_children(client, model, chunks)
            except APIStatusError as error:
                if error.status_code not in (400, 422):
                    raise
                logger.warning("Embedding input rejected for product %s (%d)", product_id, error.status_code)
                failed += 1
                continue
            except (TypeError, ValueError):
                logger.warning("Invalid embedding input or output for product %s", product_id)
                failed += 1
                continue

            # Serialize writes by model with the bulk generator. Hold a row
            # lock only during commit, and discard work based on stale input.
            async with conn.named_lock(f"embeddings:{profile}"), conn.transaction():
                latest = await conn.fetchval(
                    f"SELECT {SOURCE_HASH} FROM products p WHERE p.id = $1 AND p.is_active FOR UPDATE",
                    product_id,
                )
                if latest != source_hash:
                    continue
                if not force and await conn.fetchval(
                    f"SELECT 1 FROM products p WHERE p.id = $2 AND EXISTS ({COMPLETE})", profile, product_id
                ):
                    continue
                await conn.execute(
                    "DELETE FROM product_embeddings WHERE product_id = $1 AND embedding_model = $2",
                    product_id,
                    profile,
                )
                await conn.executemany(
                    """INSERT INTO product_embeddings
                       (product_id, embedding, embedding_model, source_hash,
                        chunk_index, chunk_count, chunk_type, chunk_text)
                       VALUES ($1, $2, $3, $4, $5, $6, $7, $8)""",
                    [
                        (product_id, vectors[i], profile, source_hash, i, len(chunks), kind, text)
                        for i, (kind, text) in enumerate(chunks)
                    ],
                )
            stored += 1
            await invalidate_catalog()
    return stored, failed


async def run(*, once: bool, interval: float, force: bool = False) -> int:
    model, profile = get_embedding_model(), get_embedding_profile()
    client = get_embeddings_client()
    try:
        while True:
            try:
                conn = await ecommerce_db.connect(settings.DATABASE_URL)
                try:
                    await ensure_source_hash_column(conn)
                    stored, failed = await sync_once(conn, client, model, profile, force=force)
                finally:
                    await conn.close()
                if stored or failed or once:
                    logger.info("Product embeddings for %s: stored=%d, retry=%d", profile, stored, failed)
                if once:
                    return int(failed > 0)
            except (APIError, TimeoutError, ecommerce_db.OperationalError) as error:
                logger.warning("Product embedding sync will retry after %s", type(error).__name__)
                if once:
                    return 1
            await asyncio.sleep(interval)
    finally:
        await close_cache()
        await client.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true", help="Synchronize once and exit")
    parser.add_argument("--interval", type=float, default=10, help="Seconds between catalog scans")
    args = parser.parse_args()
    if not math.isfinite(args.interval) or args.interval <= 0:
        parser.error("--interval must be a positive number")
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    raise SystemExit(asyncio.run(run(once=args.once, interval=args.interval)))


if __name__ == "__main__":
    main()
