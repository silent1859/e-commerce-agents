"""Product text and MySQL content fingerprint shared by the embedding writers."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from ecommerce_db import Connection

PRODUCT_FIELDS = "p.id, p.name, p.description, p.category, p.brand, p.price, p.specs"
SOURCE_HASH = "SHA2(JSON_ARRAY(p.name, p.description, p.category, p.brand, p.price, p.specs), 256)"


def build_embedding_text(product: Mapping[str, Any]) -> str:
    parts = [
        product["name"],
        product["description"],
        f"Category: {product['category']}",
        f"Brand: {product['brand']}" if product["brand"] else "",
        f"Price: ${product['price']:.2f}",
    ]
    if product["specs"]:
        specs = json.loads(product["specs"]) if isinstance(product["specs"], str) else product["specs"]
        parts.extend(f"{key}: {value}" for key, value in specs.items())
    return " | ".join(part for part in parts if part)


async def ensure_source_hash_column(conn: Connection) -> None:
    """Add the nullable fingerprint column to an existing catalog."""
    async with conn.named_lock("product-embeddings:schema"):
        exists = await conn.fetchval(
            """SELECT 1 FROM information_schema.columns
               WHERE table_schema = DATABASE() AND table_name = 'product_embeddings'
                 AND column_name = 'source_hash'"""
        )
        if not exists:
            await conn.execute(
                "ALTER TABLE product_embeddings ADD COLUMN source_hash CHAR(64) CHARACTER SET ascii COLLATE ascii_bin"
            )
