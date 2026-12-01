"""Offline, read-only import of legacy LangGraph SQLite state into PostgreSQL.

Stop old workflow writers before running. IDs, parent links, serialized values
and pending writes are copied unchanged in one transaction. Re-running an
identical import is safe; conflicting PostgreSQL data aborts the whole import.
Run with ``python -m shared.migrate_langgraph_sqlite`` from the Python app.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

import asyncpg

from shared.config import settings
from shared.langgraph_checkpoints import AsyncpgCheckpointSaver


def read_legacy(path: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    if not path.is_file():
        raise ValueError("Legacy checkpoint file does not exist")
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("BEGIN")
        checkpoint_columns = {row[1] for row in conn.execute("PRAGMA table_info(checkpoints)")}
        write_columns = {row[1] for row in conn.execute("PRAGMA table_info(writes)")}
        required = {
            "thread_id",
            "checkpoint_ns",
            "checkpoint_id",
            "parent_checkpoint_id",
            "type",
            "checkpoint",
            "metadata",
        }
        if (
            not required <= checkpoint_columns
            or not {"thread_id", "checkpoint_ns", "checkpoint_id", "task_id", "idx", "channel", "type", "value"}
            <= write_columns
        ):
            raise ValueError("Unsupported legacy checkpoint schema; no data was imported")
        checkpoints = [dict(row) for row in conn.execute("SELECT * FROM checkpoints")]
        writes = [dict(row) for row in conn.execute("SELECT * FROM writes")]
    for row in checkpoints:
        metadata = row["metadata"]
        row["metadata"] = json.loads(metadata) if metadata is not None else {}
    for row in writes:
        row.setdefault("task_path", "")
    return checkpoints, writes


async def migrate(path: Path, pool: asyncpg.Pool, *, schema: str) -> dict[str, int]:
    checkpoints, writes = await asyncio.to_thread(read_legacy, path)
    saver = AsyncpgCheckpointSaver(pool, schema=schema)
    await saver.setup()
    counts = {"checkpoints": 0, "writes": 0, "already_present": 0}
    async with pool.acquire() as conn, conn.transaction():
        await conn.execute("SELECT pg_advisory_xact_lock(hashtextextended($1, 0))", f"langgraph-import:{schema}")
        for row in checkpoints:
            keys = (row["thread_id"], row["checkpoint_ns"], row["checkpoint_id"])
            existing = await conn.fetchrow(
                f"SELECT * FROM {saver.tables}.checkpoints "
                "WHERE thread_id=$1 AND checkpoint_ns=$2 AND checkpoint_id=$3",
                *keys,
            )
            if existing:
                if (
                    existing["parent_checkpoint_id"] != row["parent_checkpoint_id"]
                    or existing["type"] != row["type"]
                    or bytes(existing["checkpoint"]) != bytes(row["checkpoint"])
                    or json.loads(existing["metadata"]) != row["metadata"]
                ):
                    raise ValueError("Conflicting target checkpoint; transaction rolled back")
                counts["already_present"] += 1
                continue
            await conn.execute(
                f"INSERT INTO {saver.tables}.checkpoints "
                "(thread_id,checkpoint_ns,checkpoint_id,parent_checkpoint_id,type,checkpoint,metadata) "
                "VALUES ($1,$2,$3,$4,$5,$6,$7::jsonb)",
                *keys,
                row["parent_checkpoint_id"],
                row["type"],
                row["checkpoint"],
                json.dumps(row["metadata"]),
            )
            counts["checkpoints"] += 1
        for row in writes:
            keys = (row["thread_id"], row["checkpoint_ns"], row["checkpoint_id"], row["task_id"], row["idx"])
            existing = await conn.fetchrow(
                f"SELECT * FROM {saver.tables}.writes "
                "WHERE thread_id=$1 AND checkpoint_ns=$2 AND checkpoint_id=$3 AND task_id=$4 AND idx=$5",
                *keys,
            )
            if existing:
                if (
                    existing["task_path"] != row["task_path"]
                    or existing["channel"] != row["channel"]
                    or existing["type"] != row["type"]
                    or bytes(existing["value"]) != bytes(row["value"])
                ):
                    raise ValueError("Conflicting target pending write; transaction rolled back")
                counts["already_present"] += 1
                continue
            await conn.execute(
                f"INSERT INTO {saver.tables}.writes "
                "(thread_id,checkpoint_ns,checkpoint_id,task_id,idx,task_path,channel,type,value) "
                "VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9)",
                *keys,
                row["task_path"],
                row["channel"],
                row["type"],
                row["value"],
            )
            counts["writes"] += 1
    return counts


async def main_async(path: Path, schema: str) -> None:
    pool = await asyncpg.create_pool(settings.DATABASE_URL, min_size=1, max_size=2)
    try:
        print(json.dumps(await migrate(path, pool, schema=schema)))
    finally:
        await pool.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sqlite", type=Path, required=True, help="Stopped legacy workflow database; opened read-only")
    parser.add_argument("--schema", default=settings.LANGGRAPH_CHECKPOINT_SCHEMA)
    arguments = parser.parse_args()
    asyncio.run(main_async(arguments.sqlite, arguments.schema))
