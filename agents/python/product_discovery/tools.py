"""Product Discovery tools — search, compare, semantic search, trending."""

from __future__ import annotations

import asyncio
import json
import logging
import math
from typing import Annotated

from agent_framework import tool
from ecommerce_db.search import search_terms, text_score
from openai import APIError
from pydantic import Field

from product_discovery.evidence import pack_products
from shared.agent_factory import create_embedding_client, get_embedding_model
from shared.config import settings
from shared.db import get_pool
from shared.factory import get_embedding_profile
from shared.product_cache import cached
from shared.product_embeddings import SOURCE_HASH
from shared.search import RRF_K
from shared.tool_inputs import clamp_limit

SORT_CLAUSES = {
    "price_asc": "p.price ASC",
    "price_desc": "p.price DESC",
    "rating": "p.rating DESC",
    "newest": "p.created_at DESC",
}
RATING_SORT = "p.rating DESC, p.review_count DESC"
logger = logging.getLogger(__name__)

# LIMIT keeps the query JSON materialized once. Expand only the stored
# vector and look up the corresponding query component by array position.
CURRENT_EMBEDDING = f"(pe.source_hash IS NULL OR pe.source_hash = {SOURCE_HASH})"
CHILD_SCORES_CTE = f"""
    query_embedding AS (SELECT CAST($1 AS JSON) AS embedding LIMIT 1),
    vector_components AS (
        SELECT pe.id AS embedding_id, pe.product_id, d.component AS x,
               CAST(NULLIF(
                   JSON_UNQUOTE(JSON_EXTRACT(q.embedding, CONCAT('$[', d.n - 1, ']'))), 'null'
               ) AS DOUBLE) AS y
        FROM product_embeddings pe
        JOIN products p ON p.id = pe.product_id AND p.is_active = TRUE
        CROSS JOIN query_embedding q
        JOIN JSON_TABLE(pe.embedding, '$[*]' COLUMNS (n FOR ORDINALITY, component DOUBLE PATH '$')) AS d
        WHERE pe.embedding_model = $2 AND JSON_LENGTH(pe.embedding) = JSON_LENGTH(q.embedding)
          AND {CURRENT_EMBEDDING}
    ),
    embedding_scores AS (
        SELECT embedding_id, product_id,
               SUM(x * y) / NULLIF(SQRT(SUM(x * x) * SUM(y * y)), 0) AS similarity
        FROM vector_components
        GROUP BY embedding_id, product_id
    ),
"""
VECTOR_SCORES_CTE = (
    CHILD_SCORES_CTE
    + """
    ranked_chunks AS (
        SELECT product_id, embedding_id, similarity,
               ROW_NUMBER() OVER (PARTITION BY product_id ORDER BY similarity DESC, embedding_id) AS child_rank
        FROM embedding_scores WHERE similarity IS NOT NULL
    ),
    vector_scores AS (
        SELECT product_id, embedding_id, similarity FROM ranked_chunks WHERE child_rank = 1
    )
"""
)


# Only semantic search rewards additional evidence. Keep raw cosine for callers.
PARENT_SCORES_CTE = (
    CHILD_SCORES_CTE
    + """
    dedup AS (
        SELECT e.*, ROW_NUMBER() OVER (
            PARTITION BY e.product_id, SHA2(TRIM(pe.chunk_text), 256)
            ORDER BY e.similarity DESC, e.embedding_id
        ) AS copy_rank
        FROM embedding_scores e JOIN product_embeddings pe ON pe.id = e.embedding_id
        WHERE e.similarity IS NOT NULL
    ),
    ranked_chunks AS (
        SELECT product_id, embedding_id, similarity,
               ROW_NUMBER() OVER (PARTITION BY product_id ORDER BY similarity DESC, embedding_id) AS child_rank,
               GREATEST(0.70, MAX(similarity) OVER (PARTITION BY product_id) - 0.10) AS cutoff
        FROM dedup WHERE copy_rank = 1
    ),
    evidence AS (
        SELECT * FROM ranked_chunks
        WHERE child_rank = 1 OR (child_rank IN (2, 3) AND similarity > cutoff)
    ),
    vector_scores AS (
        SELECT product_id, MAX(similarity) AS similarity,
               MAX(similarity) + LEAST(0.03, SUM(
                   CASE child_rank WHEN 2 THEN 0.30 WHEN 3 THEN 0.15 ELSE 0 END
                   * (similarity - cutoff)
               )) AS ranking_score
        FROM evidence GROUP BY product_id
    )
"""
)


@tool(
    name="search_products",
    description="Search the product catalog using natural language. "
    "Supports filtering by category, price range, and rating.",
)
async def search_products(
    query: Annotated[
        str | None, Field(description="Natural language search query (optional if using category filter)")
    ] = None,
    category: Annotated[
        str | None, Field(description="Filter by category: Electronics, Clothing, Home, Sports, Books")
    ] = None,
    min_price: Annotated[float | None, Field(description="Minimum price filter")] = None,
    max_price: Annotated[float | None, Field(description="Maximum price filter")] = None,
    min_rating: Annotated[float | None, Field(description="Minimum rating (1-5)")] = None,
    sort_by: Annotated[str | None, Field(description="Sort by: price_asc, price_desc, rating, newest")] = None,
    limit: Annotated[int, Field(description="Max results to return")] = 10,
) -> list[dict]:
    filters = (query, category, min_price, max_price, min_rating, sort_by, limit)
    return await cached("keyword", json.dumps(filters), 60, lambda: _search_products(*filters))


async def _search_products(
    query: str | None,
    category: str | None,
    min_price: float | None,
    max_price: float | None,
    min_rating: float | None,
    sort_by: str | None,
    limit: int,
) -> list[dict]:
    pool = get_pool()
    safe_limit = clamp_limit(limit, default=10, maximum=100)
    conditions = ["p.is_active = TRUE"]
    args: list = []
    idx = 1

    relevance = None
    if terms := search_terms(query):
        relevance = text_score(f"${idx}")
        conditions.append(f"{relevance} > 0")
        args.append(terms)
        idx += 1

    if category:
        conditions.append(f"p.category = ${idx}")
        args.append(category)
        idx += 1

    if min_price is not None:
        conditions.append(f"p.price >= ${idx}")
        args.append(min_price)
        idx += 1

    if max_price is not None:
        conditions.append(f"p.price <= ${idx}")
        args.append(max_price)
        idx += 1

    if min_rating is not None:
        conditions.append(f"p.rating >= ${idx}")
        args.append(min_rating)
        idx += 1

    # An explicit sort_by always wins. Otherwise rank by text relevance when
    # there is a query (the old code ordered by rating regardless, so a weak
    # match with good reviews outranked an exact one), else by rating.
    if sort_by in SORT_CLAUSES:
        order = SORT_CLAUSES[sort_by]
    elif relevance:
        order = f"{relevance} DESC, {RATING_SORT}"
    else:
        order = RATING_SORT

    where = " AND ".join(conditions)
    sql = f"""
        SELECT p.id, p.name, p.description, p.category, p.brand, p.price,
               p.original_price, p.rating, p.review_count, p.specs, p.image_url
        FROM products p
        WHERE {where}
        ORDER BY {order}
        LIMIT {safe_limit}
    """

    async with pool.acquire() as conn:
        rows = await conn.fetch(sql, *args)
        return [
            {
                "id": str(r["id"]),
                "name": r["name"],
                "description": r["description"][:150],
                "category": r["category"],
                "brand": r["brand"],
                "price": float(r["price"]),
                "original_price": float(r["original_price"]) if r["original_price"] else None,
                "on_sale": r["original_price"] is not None and r["price"] < r["original_price"],
                "rating": float(r["rating"]),
                "review_count": r["review_count"],
                "image_url": r["image_url"],
            }
            for r in rows
        ]


@tool(name="get_product_details", description="Get complete details for a specific product including full specs.")
async def get_product_details(
    product_id: Annotated[str, Field(description="UUID of the product")],
) -> dict:
    result = await cached("agent-detail", product_id, 120, lambda: _agent_detail(product_id), check_product=True)
    return result if result is not None else {"error": f"Product not found: {product_id}"}


async def _agent_detail(product_id: str) -> dict:
    pool = get_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """SELECT id, name, description, category, brand, price, original_price,
                      image_url, rating, review_count, specs
               FROM products WHERE id = $1""",
            product_id,
        )
        if not row:
            return {"error": f"Product not found: {product_id}"}

        return {
            "id": str(row["id"]),
            "name": row["name"],
            "description": row["description"],
            "category": row["category"],
            "brand": row["brand"],
            "price": float(row["price"]),
            "original_price": float(row["original_price"]) if row["original_price"] else None,
            "on_sale": row["original_price"] is not None and row["price"] < row["original_price"],
            "rating": float(row["rating"]),
            "review_count": row["review_count"],
            "specs": json.loads(row["specs"]) if isinstance(row["specs"], str) else dict(row["specs"]),
        }


@tool(name="compare_products", description="Compare 2-3 products side-by-side on key attributes.")
async def compare_products(
    product_ids: Annotated[list[str], Field(description="List of 2-3 product UUIDs to compare")],
) -> list[dict]:
    if len(product_ids) < 2 or len(product_ids) > 3:
        return [{"error": "Please provide 2-3 product IDs to compare"}]

    pool = get_pool()
    results = []
    async with pool.acquire() as conn:
        for pid in product_ids:
            row = await conn.fetchrow(
                """SELECT id, name, category, brand, price, original_price, rating, review_count, specs
                   FROM products WHERE id = $1""",
                pid,
            )
            if row:
                results.append(
                    {
                        "id": str(row["id"]),
                        "name": row["name"],
                        "category": row["category"],
                        "brand": row["brand"],
                        "price": float(row["price"]),
                        "original_price": float(row["original_price"]) if row["original_price"] else None,
                        "rating": float(row["rating"]),
                        "review_count": row["review_count"],
                        "specs": json.loads(row["specs"]) if isinstance(row["specs"], str) else dict(row["specs"]),
                    }
                )
    return results


@tool(
    name="semantic_search",
    description="Search products using semantic similarity via dense embeddings. "
    "Best for vague or descriptive queries like 'something cozy for winter' or 'gift for a tech enthusiast'.",
)
async def semantic_search(
    query: Annotated[str, Field(description="Descriptive search query in natural language")],
    limit: Annotated[int, Field(description="Max results")] = 5,
) -> list[dict]:
    safe_limit = clamp_limit(limit, default=5, maximum=50)
    profile = get_embedding_profile()
    identity = json.dumps(["parent-v2", profile, query, safe_limit])
    return await cached("semantic", identity, 45, lambda: _semantic_search(query, safe_limit, profile))


async def _semantic_search(query: str, safe_limit: int, profile: str) -> list[dict]:
    pool = get_pool()
    candidates = max(safe_limit * 4, 20)
    model = get_embedding_model()
    embedding = None
    if await pool.fetchval("SELECT 1 FROM product_embeddings WHERE embedding_model = $1 LIMIT 1", profile):
        try:
            async with asyncio.timeout(10 if settings.EMBEDDING_BASE_URL else None):
                client = create_embedding_client()
                response = await client.embeddings.create(model=model, input=[query])
                if response.data:
                    embedding = response.data[0].embedding
        except (APIError, TimeoutError) as error:
            logger.warning("Query embeddings unavailable (%s); using full-text search", type(error).__name__)

    relevance = text_score("$3")
    sql = f"""
        WITH {PARENT_SCORES_CTE},
        vec AS (
            SELECT product_id, similarity,
                   ROW_NUMBER() OVER (ORDER BY ranking_score DESC, product_id) AS position
            FROM vector_scores WHERE similarity IS NOT NULL
            ORDER BY ranking_score DESC, product_id LIMIT $4
        ),
        fts AS (
            SELECT p.id AS product_id,
                   ROW_NUMBER() OVER (ORDER BY {relevance} DESC, p.id) AS position
            FROM products p
            WHERE p.is_active = TRUE AND {relevance} > 0
            ORDER BY {relevance} DESC, p.id LIMIT $4
        ),
        scores AS (
            SELECT product_id, similarity, 1.0 / ({RRF_K} + position) AS score FROM vec
            UNION ALL
            SELECT product_id, NULL, 1.0 / ({RRF_K} + position) AS score FROM fts
        ),
        fused AS (
            SELECT product_id, MAX(similarity) AS similarity, SUM(score) AS score
            FROM scores GROUP BY product_id
        ),
        winners AS (
            SELECT fu.*, p.rating FROM fused fu JOIN products p ON p.id = fu.product_id
            ORDER BY fu.score DESC, p.rating DESC, p.id LIMIT $5
        )
        SELECT p.id, p.name, LEFT(p.description, 3073) AS description, p.category, p.brand,
               p.price, p.rating, p.image_url, w.similarity, w.score,
               CASE WHEN pe.chunk_count > 1 THEN pe.chunk_text END AS matched_chunk,
               CASE WHEN pe.chunk_count = 1 THEN p.specs END AS specs,
               pe.chunk_type, pe.chunk_index
        FROM winners w
        JOIN products p ON p.id = w.product_id
        LEFT JOIN evidence e ON e.product_id = w.product_id AND w.similarity IS NOT NULL
        LEFT JOIN product_embeddings pe ON pe.id = e.embedding_id
        ORDER BY w.score DESC, p.rating DESC, p.id, e.child_rank
    """

    async with pool.acquire() as conn:
        rows = await conn.fetch(sql, embedding, profile, search_terms(query), candidates, safe_limit)
    return await asyncio.to_thread(pack_products, rows)


def parent_vector(values: list) -> list[float]:
    """Mean of normalized children for a stable product-to-product query."""
    total: list[float] = []
    for raw in values:
        vector = json.loads(raw) if isinstance(raw, str) else raw
        if not vector:
            continue
        norm = math.hypot(*vector)
        if not norm or not math.isfinite(norm):
            continue
        if not total:
            total = [0.0] * len(vector)
        if len(total) != len(vector):
            return []
        for index, component in enumerate(vector):
            total[index] += component / norm
    norm = math.hypot(*total)
    return [x / norm for x in total] if norm else []


@tool(
    name="find_similar_products", description="Find products similar to a given product based on embedding similarity."
)
async def find_similar_products(
    product_id: Annotated[str, Field(description="UUID of the reference product")],
    limit: Annotated[int, Field(description="Max results")] = 5,
) -> list[dict]:
    pool = get_pool()
    async with pool.acquire() as conn:
        profile = get_embedding_profile()
        refs = await conn.fetch(
            f"""SELECT pe.embedding FROM product_embeddings pe JOIN products p ON p.id = pe.product_id
                WHERE pe.product_id = $1 AND pe.embedding_model = $2 AND p.is_active AND {CURRENT_EMBEDDING}
                ORDER BY pe.chunk_index, pe.id""",
            product_id,
            profile,
        )
        ref = parent_vector([row["embedding"] for row in refs])
        if not ref:
            return [{"error": f"No embedding found for product {product_id}"}]

        rows = await conn.fetch(
            f"""WITH {VECTOR_SCORES_CTE}
               SELECT p.id, p.name, p.category, p.brand, p.price, p.rating, s.similarity
               FROM vector_scores s JOIN products p ON p.id = s.product_id
               WHERE p.id <> $3 AND s.similarity IS NOT NULL
               ORDER BY s.similarity DESC, p.id
               LIMIT $4""",
            ref,
            profile,
            product_id,
            clamp_limit(limit, default=5, maximum=50),
        )
        return [
            {
                "id": str(r["id"]),
                "name": r["name"],
                "category": r["category"],
                "brand": r["brand"],
                "price": float(r["price"]),
                "rating": float(r["rating"]),
                "similarity": round(float(r["similarity"]), 3),
            }
            for r in rows
        ]


@tool(name="get_trending_products", description="Get trending products based on recent order volume.")
async def get_trending_products(
    category: Annotated[str | None, Field(description="Optional category filter")] = None,
    days: Annotated[int, Field(description="Trending period in days")] = 30,
    limit: Annotated[int, Field(description="Max results")] = 10,
) -> list[dict]:
    pool = get_pool()
    safe_limit = clamp_limit(limit, default=10, maximum=50)
    conditions = ["o.created_at >= NOW() - INTERVAL $1 DAY"]
    args: list = [str(days)]
    idx = 2

    if category:
        conditions.append(f"p.category = ${idx}")
        args.append(category)
        idx += 1

    where = " AND ".join(conditions)
    sql = f"""
        SELECT p.id, p.name, p.category, p.brand, p.price, p.rating,
               COUNT(oi.id) as order_count,
               SUM(oi.quantity) as units_sold
        FROM products p
        JOIN order_items oi ON oi.product_id = p.id
        JOIN orders o ON oi.order_id = o.id
        WHERE {where}
        GROUP BY p.id, p.name, p.category, p.brand, p.price, p.rating
        ORDER BY units_sold DESC
        LIMIT {safe_limit}
    """

    async with pool.acquire() as conn:
        rows = await conn.fetch(sql, *args)
        return [
            {
                "id": str(r["id"]),
                "name": r["name"],
                "category": r["category"],
                "brand": r["brand"],
                "price": float(r["price"]),
                "rating": float(r["rating"]),
                "order_count": r["order_count"],
                "units_sold": r["units_sold"],
            }
            for r in rows
        ]
