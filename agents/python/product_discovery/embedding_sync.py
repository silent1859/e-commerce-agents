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
from shared.product_embeddings import PRODUCT_FIELDS, SOURCE_HASH, build_embedding_text, ensure_source_hash_column

logger = logging.getLogger(__name__)


async def sync_once(conn: ecommerce_db.Connection, client: Any, model: str, profile: str) -> tuple[int, int]:
    """Return the number stored and the number of invalid products to retry."""
    stored = failed = 0
    cursor = ""
    while rows := await conn.fetch(
        f"""SELECT {PRODUCT_FIELDS}, {SOURCE_HASH} AS source_hash
            FROM products p
            WHERE p.is_active AND p.id > $2 AND NOT EXISTS (
                SELECT 1 FROM product_embeddings pe
                WHERE pe.product_id = p.id AND pe.embedding_model = $1 AND pe.source_hash = {SOURCE_HASH}
            )
            ORDER BY p.id LIMIT 50""",
        profile,
        cursor,
    ):
        cursor = str(rows[-1]["id"])
        for product in rows:
            product_id, source_hash = product["id"], product["source_hash"]
            try:
                async with asyncio.timeout(30):
                    response = await client.embeddings.create(model=model, input=[build_embedding_text(product)])
                if len(response.data) != 1 or response.data[0].index != 0:
                    raise ValueError("Unexpected response count or index")
                embedding = response.data[0].embedding
                if not embedding or not all(math.isfinite(value) for value in embedding) or not any(embedding):
                    raise ValueError("Invalid embedding")
                if model == "BAAI/bge-m3" and len(embedding) != 1024:
                    raise ValueError("Unexpected BGE-M3 dimensions")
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
                if await conn.fetchval(
                    """SELECT 1 FROM product_embeddings
                       WHERE product_id = $1 AND embedding_model = $2 AND source_hash = $3 LIMIT 1""",
                    product_id,
                    profile,
                    source_hash,
                ):
                    continue
                await conn.execute(
                    "DELETE FROM product_embeddings WHERE product_id = $1 AND embedding_model = $2",
                    product_id,
                    profile,
                )
                await conn.execute(
                    """INSERT INTO product_embeddings (product_id, embedding, embedding_model, source_hash)
                       VALUES ($1, $2, $3, $4)""",
                    product_id,
                    embedding,
                    profile,
                    source_hash,
                )
                stored += 1
    return stored, failed


async def run(*, once: bool, interval: float) -> int:
    model, profile = get_embedding_model(), get_embedding_profile()
    client = get_embeddings_client()
    try:
        while True:
            try:
                conn = await ecommerce_db.connect(settings.DATABASE_URL)
                try:
                    await ensure_source_hash_column(conn)
                    stored, failed = await sync_once(conn, client, model, profile)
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
