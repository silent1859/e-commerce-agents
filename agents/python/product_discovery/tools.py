"""Product Discovery tools — search, compare, semantic search, trending."""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Annotated

from agent_framework import tool
from ecommerce_db.search import search_terms, text_score
from openai import APIError
from pydantic import Field

from shared.agent_factory import create_embedding_client, get_embedding_model
from shared.config import settings
from shared.db import get_pool
from shared.factory import get_embedding_profile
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
VECTOR_SCORES_CTE = f"""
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
        SELECT product_id, SUM(x * y) / NULLIF(SQRT(SUM(x * x) * SUM(y * y)), 0) AS similarity
        FROM vector_components
        GROUP BY embedding_id, product_id
    ),
    vector_scores AS (
        SELECT product_id, MAX(similarity) AS similarity
        FROM embedding_scores
        GROUP BY product_id
    )
"""


@tool(name="search_products", description="Search the product catalog using natural language. Supports filtering by category, price range, and rating.")
async def search_products(
    query: Annotated[str | None, Field(description="Natural language search query (optional if using category filter)")] = None,
    category: Annotated[str | None, Field(description="Filter by category: Electronics, Clothing, Home, Sports, Books")] = None,
    min_price: Annotated[float | None, Field(description="Minimum price filter")] = None,
    max_price: Annotated[float | None, Field(description="Maximum price filter")] = None,
    min_rating: Annotated[float | None, Field(description="Minimum rating (1-5)")] = None,
    sort_by: Annotated[str | None, Field(description="Sort by: price_asc, price_desc, rating, newest")] = None,
    limit: Annotated[int, Field(description="Max results to return")] = 10,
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
                results.append({
                    "id": str(row["id"]),
                    "name": row["name"],
                    "category": row["category"],
                    "brand": row["brand"],
                    "price": float(row["price"]),
                    "original_price": float(row["original_price"]) if row["original_price"] else None,
                    "rating": float(row["rating"]),
                    "review_count": row["review_count"],
                    "specs": json.loads(row["specs"]) if isinstance(row["specs"], str) else dict(row["specs"]),
                })
    return results


@tool(name="semantic_search", description="Search products using semantic similarity via dense embeddings. Best for vague or descriptive queries like 'something cozy for winter' or 'gift for a tech enthusiast'.")
async def semantic_search(
    query: Annotated[str, Field(description="Descriptive search query in natural language")],
    limit: Annotated[int, Field(description="Max results")] = 5,
) -> list[dict]:
    pool = get_pool()
    safe_limit = clamp_limit(limit, default=5, maximum=50)
    candidates = max(safe_limit * 4, 20)
    model = get_embedding_model()
    profile = get_embedding_profile()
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
        WITH {VECTOR_SCORES_CTE},
        vec AS (
            SELECT product_id, similarity,
                   ROW_NUMBER() OVER (ORDER BY similarity DESC, product_id) AS position
            FROM vector_scores WHERE similarity IS NOT NULL
            ORDER BY similarity DESC, product_id LIMIT $4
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
        )
        SELECT p.id, p.name, p.description, p.category, p.brand, p.price, p.rating, p.image_url,
               fu.similarity, fu.score
        FROM fused fu
        JOIN products p ON p.id = fu.product_id
        ORDER BY fu.score DESC, p.rating DESC, p.id
        LIMIT $5
    """

    async with pool.acquire() as conn:
        rows = await conn.fetch(sql, embedding, profile, search_terms(query), candidates, safe_limit)
        return [
            {
                "id": str(r["id"]),
                "name": r["name"],
                "description": r["description"][:150],
                "category": r["category"],
                "brand": r["brand"],
                "price": float(r["price"]),
                "rating": float(r["rating"]),
                # None when only the text arm matched — the product has no embedding
                # row, or ranked outside the vector candidate window.
                "similarity": round(float(r["similarity"]), 3) if r["similarity"] is not None else None,
                "score": round(float(r["score"]), 5),
                "image_url": r["image_url"],
            }
            for r in rows
        ]


@tool(name="find_similar_products", description="Find products similar to a given product based on embedding similarity.")
async def find_similar_products(
    product_id: Annotated[str, Field(description="UUID of the reference product")],
    limit: Annotated[int, Field(description="Max results")] = 5,
) -> list[dict]:
    pool = get_pool()
    async with pool.acquire() as conn:
        profile = get_embedding_profile()
        ref = await conn.fetchval(
            f"""SELECT pe.embedding FROM product_embeddings pe JOIN products p ON p.id = pe.product_id
                WHERE pe.product_id = $1 AND pe.embedding_model = $2 AND {CURRENT_EMBEDDING}
                ORDER BY pe.created_at DESC LIMIT 1""",
            product_id, profile,
        )
        if not ref:
            return [{"error": f"No embedding found for product {product_id}"}]

        rows = await conn.fetch(
            f"""WITH {VECTOR_SCORES_CTE}
               SELECT p.id, p.name, p.category, p.brand, p.price, p.rating, s.similarity
               FROM vector_scores s JOIN products p ON p.id = s.product_id
               WHERE p.id <> $3 AND s.similarity IS NOT NULL
               ORDER BY s.similarity DESC, p.id
               LIMIT $4""",
            ref, profile, product_id, clamp_limit(limit, default=5, maximum=50),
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
