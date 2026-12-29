"""Product text and MySQL content fingerprint shared by the embedding writers."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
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


# Conservative UTF-8 byte budget, including the repeated title. The BGE
# endpoint still enforces its own tokenizer limit.
CHUNK_BYTES = 3072


def split_section(text: str, budget: int) -> list[str]:
    """Prefer paragraph and sentence ends, with a lossless Unicode fallback."""
    parts = []
    raw = text.encode()
    offset = 0
    while offset < len(raw):
        piece = raw[offset : offset + budget].decode(errors="ignore")
        if not piece:
            raise ValueError("No room for chunk content")
        if offset + budget < len(raw):
            breaks = list(re.finditer(r"[。！？.!?；;\n]|\s+", piece))
            if breaks and breaks[-1].end() >= len(piece) // 2:
                piece = piece[: breaks[-1].end()]
        parts.append(piece)
        offset += len(piece.encode())
    return parts


def product_chunks(product: Mapping[str, Any]) -> list[tuple[str, str]]:
    text = build_embedding_text(product)
    if len(text.encode()) <= CHUNK_BYTES:
        return [("product", text)]
    header = " | ".join(str(x) for x in (product["name"], product["category"], product["brand"]) if x)
    specs = product["specs"] or {}
    if isinstance(specs, str):
        specs = json.loads(specs)
    sections = [
        ("description", f"Price: ${product['price']:.2f} | {product['description']}"),
        ("specs", "\n".join(f"{k}: {v}" for k, v in specs.items())),
    ]
    chunks = []
    for kind, body in sections:
        prefix = f"{header} | {kind}: "
        for part in split_section(body, CHUNK_BYTES - len(prefix.encode())):
            chunks.append((kind, prefix + part))
    return chunks


async def ensure_source_hash_column(conn: Connection) -> None:
    """Upgrade old catalogs without rewriting legacy vectors or assigning false ordinals."""
    async with conn.named_lock("product-embeddings:schema"):
        columns = await conn.fetch(
            """SELECT COLUMN_NAME AS col FROM information_schema.columns
               WHERE table_schema = DATABASE() AND table_name = 'product_embeddings'"""
        )
        existing = {row["col"] for row in columns}
        definitions = {
            "source_hash": "CHAR(64) CHARACTER SET ascii COLLATE ascii_bin",
            "chunk_index": "INT UNSIGNED",
            "chunk_count": "INT UNSIGNED",
            "chunk_type": "VARCHAR(24)",
            "chunk_text": "TEXT",
        }
        changes = [
            f"ADD COLUMN {name} {definition}" for name, definition in definitions.items() if name not in existing
        ]
        if not await conn.fetchval(
            """SELECT 1 FROM information_schema.statistics WHERE table_schema = DATABASE()
               AND table_name = 'product_embeddings' AND index_name = 'uq_product_chunk' LIMIT 1"""
        ):
            changes.append("ADD UNIQUE KEY uq_product_chunk (product_id, embedding_model, chunk_index)")
        if changes:
            await conn.execute("ALTER TABLE product_embeddings " + ", ".join(changes))
