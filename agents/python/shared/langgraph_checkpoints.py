"""Complete LangGraph checkpoints in MySQL using the application's async MySQL pool.

Checkpoint blobs preserve LangGraph's own serializer and channel versions. Pending
task writes, including interrupts/resume values, are durable alongside snapshots.
No SQLite or in-memory fallback is used by the application.
"""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import AsyncIterator, Sequence
from typing import Any, cast
from uuid import uuid4

import ecommerce_db
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import (
    WRITES_IDX_MAP,
    BaseCheckpointSaver,
    ChannelVersions,
    Checkpoint,
    CheckpointMetadata,
    CheckpointTuple,
    get_checkpoint_id,
    get_checkpoint_metadata,
)


class MySqlCheckpointSaver(BaseCheckpointSaver[str]):
    """Async-only saver; isolated table prefix avoids the MAF/UI metadata tables."""

    def __init__(self, pool: ecommerce_db.Pool, *, schema: str = "langgraph") -> None:
        super().__init__()
        if not re.fullmatch(r"[a-z_][a-z0-9_]{0,47}", schema):
            raise ValueError("Invalid LangGraph checkpoint schema")
        self.pool = pool
        self.schema = schema
        self.checkpoints = f"`{schema}_checkpoints`"
        self.writes = f"`{schema}_writes`"
        self._ready = False
        self._setup_lock = asyncio.Lock()

    async def setup(self) -> None:
        async with self._setup_lock:
            if self._ready:
                return
            async with self.pool.acquire() as conn:
                await conn.execute(f"""
                    CREATE TABLE IF NOT EXISTS {self.checkpoints} (
                        thread_id VARCHAR(255) NOT NULL,
                        checkpoint_ns VARCHAR(384) NOT NULL DEFAULT '',
                        checkpoint_id VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
                        parent_checkpoint_id VARCHAR(64),
                        type VARCHAR(32) NOT NULL,
                        checkpoint LONGBLOB NOT NULL,
                        metadata JSON NOT NULL,
                        PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id)
                    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;
                """)
                await conn.execute(f"""
                    CREATE TABLE IF NOT EXISTS {self.writes} (
                        thread_id VARCHAR(255) NOT NULL,
                        checkpoint_ns VARCHAR(384) NOT NULL DEFAULT '',
                        checkpoint_id VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
                        task_id VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
                        task_path TEXT NOT NULL,
                        idx INTEGER NOT NULL,
                        channel TEXT NOT NULL,
                        type VARCHAR(32) NOT NULL,
                        value LONGBLOB NOT NULL,
                        PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id, task_id, idx)
                    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;
                """)
            self._ready = True

    async def _tuple(self, conn: ecommerce_db.Connection, row: ecommerce_db.Record) -> CheckpointTuple:
        config: RunnableConfig = {
            "configurable": {
                "thread_id": row["thread_id"],
                "checkpoint_ns": row["checkpoint_ns"],
                "checkpoint_id": row["checkpoint_id"],
            }
        }
        writes = await conn.fetch(
            f"SELECT task_id, channel, type, value FROM {self.writes} "
            "WHERE thread_id=$1 AND checkpoint_ns=$2 AND checkpoint_id=$3 ORDER BY task_path, task_id, idx",
            row["thread_id"],
            row["checkpoint_ns"],
            row["checkpoint_id"],
        )
        parent = (
            {"configurable": {**config["configurable"], "checkpoint_id": row["parent_checkpoint_id"]}}
            if row["parent_checkpoint_id"]
            else None
        )
        return CheckpointTuple(
            config,
            self.serde.loads_typed((row["type"], bytes(row["checkpoint"]))),
            cast(CheckpointMetadata, json.loads(row["metadata"])),
            parent,
            [
                (item["task_id"], item["channel"], self.serde.loads_typed((item["type"], bytes(item["value"]))))
                for item in writes
            ],
        )

    async def aget_tuple(self, config: RunnableConfig) -> CheckpointTuple | None:
        await self.setup()
        values = config["configurable"]
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                f"SELECT * FROM {self.checkpoints} WHERE thread_id=$1 AND checkpoint_ns=$2 "
                "AND ($3 IS NULL OR checkpoint_id=$3) ORDER BY checkpoint_id DESC LIMIT 1",
                str(values["thread_id"]),
                values.get("checkpoint_ns", ""),
                get_checkpoint_id(config),
            )
            return await self._tuple(conn, row) if row else None

    async def alist(
        self,
        config: RunnableConfig | None,
        *,
        filter: dict[str, Any] | None = None,
        before: RunnableConfig | None = None,
        limit: int | None = None,
    ) -> AsyncIterator[CheckpointTuple]:
        await self.setup()
        conditions, args = [], []
        if config:
            for key in ("thread_id", "checkpoint_ns"):
                if key in config["configurable"]:
                    args.append(str(config["configurable"][key]))
                    conditions.append(f"{key}=${len(args)}")
            if ident := get_checkpoint_id(config):
                args.append(ident)
                conditions.append(f"checkpoint_id=${len(args)}")
        if filter:
            args.append(json.dumps(filter))
            conditions.append(f"JSON_CONTAINS(metadata, ${len(args)})")
        if before:
            args.append(get_checkpoint_id(before))
            conditions.append(f"checkpoint_id < ${len(args)}")
        query = f"SELECT * FROM {self.checkpoints}"
        if conditions:
            query += " WHERE " + " AND ".join(conditions)
        query += " ORDER BY checkpoint_id DESC"
        if limit is not None:
            if limit < 0:
                raise ValueError("Checkpoint limit must be non-negative")
            args.append(limit)
            query += f" LIMIT ${len(args)}"
        async with self.pool.acquire() as conn:
            # Materialize rows before yielding, so nested saver operations do
            # not hold the pool connection while a consumer processes a row.
            rows = await conn.fetch(query, *args)
            items = [await self._tuple(conn, row) for row in rows]
        for item in items:
            yield item

    async def aput(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> RunnableConfig:
        await self.setup()
        values = config["configurable"]
        kind, payload = self.serde.dumps_typed(checkpoint)
        await self.pool.execute(
            f"INSERT INTO {self.checkpoints} "
            "(thread_id,checkpoint_ns,checkpoint_id,parent_checkpoint_id,type,checkpoint,metadata) "
            "VALUES ($1,$2,$3,$4,$5,$6,$7) "
            "ON DUPLICATE KEY UPDATE parent_checkpoint_id=VALUES(parent_checkpoint_id), type=VALUES(type), "
            "checkpoint=VALUES(checkpoint), metadata=VALUES(metadata)",
            str(values["thread_id"]),
            values.get("checkpoint_ns", ""),
            checkpoint["id"],
            get_checkpoint_id(config),
            kind,
            payload,
            json.dumps(get_checkpoint_metadata(config, metadata)),
        )
        return {
            "configurable": {
                "thread_id": str(values["thread_id"]),
                "checkpoint_ns": values.get("checkpoint_ns", ""),
                "checkpoint_id": checkpoint["id"],
            }
        }

    async def aput_writes(
        self,
        config: RunnableConfig,
        writes: Sequence[tuple[str, Any]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        await self.setup()
        if not writes:
            return
        values = config["configurable"]
        conflict = (
            "ON DUPLICATE KEY UPDATE channel=VALUES(channel), type=VALUES(type), value=VALUES(value), "
            "task_path=VALUES(task_path)"
            if all(channel in WRITES_IDX_MAP for channel, _ in writes)
            else "ON DUPLICATE KEY UPDATE idx=idx"
        )
        records = [
            (
                str(values["thread_id"]),
                values.get("checkpoint_ns", ""),
                values["checkpoint_id"],
                task_id,
                task_path,
                WRITES_IDX_MAP.get(channel, index),
                channel,
                *self.serde.dumps_typed(value),
            )
            for index, (channel, value) in enumerate(writes)
        ]
        await self.pool.executemany(
            f"INSERT INTO {self.writes} "
            "(thread_id,checkpoint_ns,checkpoint_id,task_id,task_path,idx,channel,type,value) "
            "VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9) " + conflict,
            records,
        )

    async def adelete_thread(self, thread_id: str) -> None:
        await self.setup()
        async with self.pool.acquire() as conn, conn.transaction():
            await conn.execute(f"DELETE FROM {self.writes} WHERE thread_id=$1", str(thread_id))
            await conn.execute(f"DELETE FROM {self.checkpoints} WHERE thread_id=$1", str(thread_id))

    def get_next_version(self, current: str | int | float | None, channel: None) -> str:
        # Preserve compatibility with integer versions and legacy SQLite's
        # zero-padded '<counter>.<suffix>' strings after a data migration.
        counter = int(str(current).split(".")[0]) if current is not None else 0
        return f"{counter + 1:032}.{uuid4().hex}"


_savers: dict[tuple[ecommerce_db.Pool, str], MySqlCheckpointSaver] = {}


async def get_langgraph_saver() -> MySqlCheckpointSaver:
    from shared.config import settings
    from shared.db import get_pool

    pool = get_pool()
    key = (pool, settings.LANGGRAPH_CHECKPOINT_SCHEMA)
    if key not in _savers:
        _savers[key] = MySqlCheckpointSaver(pool, schema=key[1])
    await _savers[key].setup()
    return _savers[key]


def release_langgraph_savers(pool: ecommerce_db.Pool) -> None:
    for key in list(_savers):
        if key[0] is pool:
            del _savers[key]
