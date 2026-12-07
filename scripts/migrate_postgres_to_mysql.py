"""Copy a stopped PostgreSQL deployment into a fresh MySQL schema."""

from __future__ import annotations

import argparse
import asyncio
import os
import re
from collections.abc import Sequence

import asyncpg
import ecommerce_db

# Parent tables precede dependent tables so MySQL can enforce foreign keys
# throughout the import. Product vectors are regenerated with the chosen model.
TABLES = (
    "users",
    "products",
    "price_history",
    "orders",
    "order_items",
    "order_status_history",
    "returns",
    "carts",
    "cart_items",
    "reviews",
    "warehouses",
    "warehouse_inventory",
    "carriers",
    "shipping_rates",
    "restock_schedule",
    "coupons",
    "promotions",
    "loyalty_tiers",
    "agent_catalog",
    "access_requests",
    "agent_permissions",
    "conversations",
    "messages",
    "usage_logs",
    "agent_execution_steps",
    "tool_approval_requests",
    "idempotency_keys",
    "agent_memories",
    "workflow_checkpoints",
    "hitl_requests",
    "oauth_clients",
    "oauth_signing_keys",
    "oauth_tokens",
)
IGNORED_COLUMNS = {"products": {"search_vector"}}


def identifier(name: str, quote: str) -> str:
    if re.fullmatch(r"[a-z_][a-z0-9_]{0,63}", name) is None:
        raise ValueError(f"Unexpected database identifier: {name!r}")
    return f"{quote}{name}{quote}"


async def copy_table(
    source: asyncpg.Connection,
    target: ecommerce_db.Connection,
    source_schema: str,
    source_table: str,
    target_table: str,
) -> int:
    source_name = (
        f"{identifier(source_schema, chr(34))}.{identifier(source_table, chr(34))}"
    )
    target_name = identifier(target_table, "`")
    source_columns = await source.fetch(
        """SELECT column_name, udt_name FROM information_schema.columns
           WHERE table_schema = $1 AND table_name = $2 ORDER BY ordinal_position""",
        source_schema,
        source_table,
    )
    if not source_columns:
        raise ValueError(f"Missing source table: {source_schema}.{source_table}")
    target_columns = {
        row["column_name"]
        for row in await target.fetch(
            """SELECT COLUMN_NAME AS column_name FROM information_schema.columns
               WHERE table_schema = DATABASE() AND table_name = $1""",
            target_table,
        )
    }
    names = [
        row["column_name"]
        for row in source_columns
        if row["column_name"] not in IGNORED_COLUMNS.get(source_table, set())
    ]
    if set(names) - target_columns:
        raise ValueError(
            f"Missing MySQL columns for {target_table}: {sorted(set(names) - target_columns)}"
        )
    vector_columns = {
        row["column_name"] for row in source_columns if row["udt_name"] == "vector"
    }
    selected = ", ".join(
        f"{identifier(name, chr(34))}::text"
        if name in vector_columns
        else identifier(name, chr(34))
        for name in names
    )
    sql = f"SELECT {selected} FROM {source_name}"
    if source_table == "workflow_checkpoints":
        sql += " ORDER BY seq, created_at, checkpoint_id"
    columns = ", ".join(identifier(name, "`") for name in names)
    parameters = ", ".join(f"${i}" for i in range(1, len(names) + 1))
    insert = f"INSERT INTO {target_name} ({columns}) VALUES ({parameters})"
    cursor = await source.cursor(sql)
    count = 0
    while batch := await cursor.fetch(200):
        await target.executemany(insert, [tuple(row) for row in batch])
        count += len(batch)
    if count != await target.fetchval(f"SELECT COUNT(*) FROM {target_name}"):
        raise ValueError(f"Row count mismatch in {target_table}. Import rolled back.")
    return count


async def migrate(
    source_url: str, target_url: str, legacy_schema: str, *, apply: bool
) -> None:
    identifier(legacy_schema, chr(34))
    source = await asyncpg.connect(source_url)
    try:
        target = await ecommerce_db.connect(target_url)
        try:
            async with source.transaction(isolation="repeatable_read", readonly=True):
                tables = [("public", table, table) for table in TABLES]
                if await source.fetchval(
                    "SELECT to_regclass($1)", f"{legacy_schema}.checkpoints"
                ):
                    tables.extend(
                        (legacy_schema, name, f"langgraph_{name}")
                        for name in ("checkpoints", "writes")
                    )
                async with target.named_lock("postgres-to-mysql"), target.transaction():
                    for table in (
                        *TABLES,
                        "product_embeddings",
                        "langgraph_checkpoints",
                        "langgraph_writes",
                    ):
                        if await target.fetchval(
                            f"SELECT 1 FROM {identifier(table, chr(96))} LIMIT 1"
                        ):
                            raise ValueError(
                                f"MySQL table {table} already contains rows. Use a fresh MySQL database."
                            )
                    for schema, table, destination in tables:
                        if apply:
                            count = await copy_table(
                                source, target, schema, table, destination
                            )
                        else:
                            qualified = f"{identifier(schema, chr(34))}.{identifier(table, chr(34))}"
                            count = await source.fetchval(
                                f"SELECT COUNT(*) FROM {qualified}"
                            )
                        print(f"{destination}: {count}")
                    if apply:
                        for table, column in (
                            ("orders", "total"),
                            ("order_items", "subtotal"),
                            ("returns", "refund_amount"),
                        ):
                            sql = f"SELECT COALESCE(SUM({column}), 0) FROM {table}"
                            if await source.fetchval(sql) != await target.fetchval(sql):
                                raise ValueError(
                                    f"Amount mismatch in {table}.{column}. Import rolled back."
                                )
        finally:
            await target.close()
    finally:
        await source.close()
    print("Import committed." if apply else "Dry run complete. No rows written.")


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--langgraph-schema",
        default="langgraph",
        help="Checkpoint schema on the old server.",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Write and verify the import in one transaction.",
    )
    args = parser.parse_args(argv)
    source = os.environ.get("LEGACY_DATABASE_URL")
    target = os.environ.get("DATABASE_URL")
    if not source or not target:
        parser.error("Set LEGACY_DATABASE_URL and DATABASE_URL.")
    asyncio.run(migrate(source, target, args.langgraph_schema, apply=args.apply))


if __name__ == "__main__":
    main()
