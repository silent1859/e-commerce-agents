"""Generate product embeddings with the same provider used by retrieval."""

from __future__ import annotations

import asyncio
import logging

import ecommerce_db
from shared.config import settings
from shared.factory import (
    get_embedding_model,
    get_embedding_profile,
    get_embeddings_client,
)
from shared.product_embeddings import (
    PRODUCT_FIELDS,
    SOURCE_HASH,
    build_embedding_text,
    ensure_source_hash_column,
)

logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
logger = logging.getLogger(__name__)
BATCH_SIZE = 20


async def main() -> None:
    conn = await ecommerce_db.connect(settings.DATABASE_URL)
    try:
        await ensure_source_hash_column(conn)
        products = await conn.fetch(
            f"SELECT {PRODUCT_FIELDS}, {SOURCE_HASH} AS source_hash FROM products p ORDER BY p.id"
        )
        if not products:
            logger.warning("No products found. Run seed.py first.")
            return

        client = get_embeddings_client()
        model = get_embedding_model()
        profile = get_embedding_profile()
        records = []
        try:
            for start in range(0, len(products), BATCH_SIZE):
                batch = products[start : start + BATCH_SIZE]
                response = await client.embeddings.create(
                    model=model, input=[build_embedding_text(p) for p in batch]
                )
                vectors = sorted(response.data, key=lambda item: item.index)
                if [item.index for item in vectors] != list(range(len(batch))):
                    raise ValueError(
                        "Embedding endpoint returned incomplete or duplicate results"
                    )
                records.extend(
                    (product["id"], item.embedding, profile, product["source_hash"])
                    for product, item in zip(batch, vectors, strict=True)
                )
        finally:
            await client.close()

        async with conn.named_lock(f"embeddings:{profile}"), conn.transaction():
            current = {
                row["id"]: row["source_hash"]
                for row in await conn.fetch(
                    f"SELECT p.id, {SOURCE_HASH} AS source_hash FROM products p ORDER BY p.id FOR UPDATE"
                )
            }
            ready = [
                record for record in records if current.get(record[0]) == record[3]
            ]
            await conn.executemany(
                "DELETE FROM product_embeddings WHERE product_id = $1 AND embedding_model = $2",
                [(record[0], profile) for record in ready],
            )
            await conn.executemany(
                """INSERT INTO product_embeddings (product_id, embedding, embedding_model, source_hash)
                   VALUES ($1, $2, $3, $4)""",
                ready,
            )
        logger.info("Stored %d product embeddings for %s", len(ready), profile)
    finally:
        await conn.close()


if __name__ == "__main__":
    asyncio.run(main())
