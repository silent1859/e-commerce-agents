"""Real PostgreSQL persistence, recovery, concurrency and legacy-state import."""

from __future__ import annotations

import asyncio
import sqlite3
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from typing import Any
from uuid import uuid4

import ecommerce_db
import pytest
from langchain_core.messages import AIMessage
from langgraph.checkpoint.base import empty_checkpoint
from langgraph.constants import RESUME

from orchestrator.modes.langgraph_modes import LangGraphReturnReplaceMode, checkpoint_store
from shared.config import settings
from shared.context import current_user_email, current_user_role
from shared.langgraph_checkpoints import MySqlCheckpointSaver, get_langgraph_saver, release_langgraph_savers
from shared.migrate_langgraph_sqlite import migrate, read_legacy


def config(thread: str = "one", namespace: str = "") -> dict:
    return {"configurable": {"thread_id": thread, "checkpoint_ns": namespace}}


def checkpoint(ident: str, **values: Any) -> dict:
    value = empty_checkpoint()
    value.update(id=ident, channel_values=values)
    return value


@pytest.mark.asyncio
async def test_state_pending_writes_and_messages_survive_new_pool(
    langgraph_checkpoint_db: ecommerce_db.Pool,
    database_url: str,
) -> None:
    saver = await get_langgraph_saver()
    parent = await saver.aput(config(), checkpoint("001", count=1), {"source": "input", "step": 0}, {})
    child = await saver.aput(
        parent,
        checkpoint("002", messages=[AIMessage(content="saved")], blob=b"binary"),
        {"source": "loop", "step": 1},
        {},
    )
    await saver.aput_writes(child, [(RESUME, True)], "approval", "approval-path")
    release_langgraph_savers(langgraph_checkpoint_db)
    async with await ecommerce_db.create_pool(database_url, min_size=1, max_size=2) as other_pool:
        restored = await MySqlCheckpointSaver(other_pool, schema=settings.LANGGRAPH_CHECKPOINT_SCHEMA).aget_tuple(
            config()
        )
    assert restored is not None
    assert restored.checkpoint["channel_values"]["messages"] == [AIMessage(content="saved")]
    assert restored.checkpoint["channel_values"]["blob"] == b"binary"
    assert restored.parent_config == parent
    assert restored.pending_writes == [("approval", RESUME, True)]


@pytest.mark.asyncio
async def test_writes_idempotency_special_updates_and_task_path_order(langgraph_checkpoint_db: ecommerce_db.Pool) -> None:
    saver = await get_langgraph_saver()
    saved = await saver.aput(config(), checkpoint("001"), {"source": "input", "step": 0}, {})
    await saver.aput_writes(saved, [("result", "first")], "z", "a")
    await saver.aput_writes(saved, [("result", "second")], "z", "a")
    await saver.aput_writes(saved, [(RESUME, False)], "a", "z")
    await saver.aput_writes(saved, [(RESUME, True)], "a", "z")
    restored = await saver.aget_tuple(saved)
    assert restored.pending_writes == [("z", "result", "first"), ("a", RESUME, True)]


@pytest.mark.asyncio
async def test_history_namespace_filter_pagination_and_delete(langgraph_checkpoint_db: ecommerce_db.Pool) -> None:
    saver = await get_langgraph_saver()
    first = await saver.aput(config(), checkpoint("001", count=1), {"source": "input", "step": 0, "tag": "a"}, {})
    second = await saver.aput(first, checkpoint("002", count=2), {"source": "loop", "step": 1, "tag": "b"}, {})
    await saver.aput(config(namespace="child"), checkpoint("003"), {"source": "input", "step": 0}, {})
    await saver.aput(config(thread="other"), checkpoint("004"), {"source": "input", "step": 0}, {})
    assert [row.checkpoint["id"] async for row in saver.alist(config(), limit=1)] == ["002"]
    assert [row.checkpoint["id"] async for row in saver.alist(config(), before=second)] == ["001"]
    assert [row.checkpoint["id"] async for row in saver.alist(None, filter={"tag": "b"})] == ["002"]
    await saver.adelete_thread("one")
    assert await saver.aget_tuple(config()) is None
    assert await saver.aget_tuple(config(namespace="child")) is None
    assert await saver.aget_tuple(config(thread="other")) is not None


def test_schema_is_not_an_sql_input_and_legacy_channel_versions_continue() -> None:
    with pytest.raises(ValueError):
        MySqlCheckpointSaver(None, schema='public"; DROP TABLE users;--')
    saver = MySqlCheckpointSaver(None)
    assert saver.get_next_version("00000000000000000000000000000002.123", None).startswith(
        "00000000000000000000000000000003."
    )
    assert saver.get_next_version(7, None).startswith("00000000000000000000000000000008.")


@pytest.mark.asyncio
async def test_missing_database_does_not_fall_back_to_sqlite_or_memory(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("shared.db._pool", None)
    with pytest.raises(RuntimeError, match="DB pool not initialized"):
        async with checkpoint_store():
            raise AssertionError("No storage fallback may be yielded")


async def paused_return(monkeypatch: pytest.MonkeyPatch) -> tuple[dict, dict, list[str]]:
    monkeypatch.setattr(settings, "RETURN_HITL_THRESHOLD", 100)
    calls: list[str] = []

    async def eligibility(**kwargs: Any) -> dict:
        return {"eligible": True}

    async def initiate(**kwargs: Any) -> dict:
        calls.append(current_user_email.get())
        return {"return_id": "ret-migrated", "refund_amount": 500}

    async def products(**kwargs: Any) -> list:
        return []

    async def tier() -> dict:
        return {"tier": "gold"}

    tools = {
        "check_return_eligibility": eligibility,
        "initiate_return": initiate,
        "search_products": products,
        "get_loyalty_tier": tier,
    }
    email = current_user_email.set("alice@example.com")
    role = current_user_role.set("customer")
    try:
        async with checkpoint_store() as saver:
            mode = LangGraphReturnReplaceMode(tools)
            events = [
                event
                async for event in mode._stream(
                    mode.build_graph(saver),
                    {
                        "owner": "alice@example.com",
                        "owner_role": "customer",
                        "session_id": str(uuid4()),
                        "order_id": str(uuid4()),
                        "order_total": 500,
                        "reason": "test",
                    },
                    {"configurable": {"thread_id": str(uuid4())}},
                )
            ]
        assert events[-1].payload["pending_approval"] and not calls
        return events[-1].payload, tools, calls
    finally:
        current_user_email.reset(email)
        current_user_role.reset(role)


async def resume_return(paused: dict, tools: dict) -> list:
    email = current_user_email.set("alice@example.com")
    role = current_user_role.set("customer")
    try:
        return [
            event
            async for event in LangGraphReturnReplaceMode(tools).resume(
                checkpoint_id=paused["latest_checkpoint_id"], request_id=paused["request_id"], approved=True
            )
        ]
    finally:
        current_user_email.reset(email)
        current_user_role.reset(role)


@pytest.mark.asyncio
async def test_two_concurrent_approvals_only_create_one_return(
    langgraph_checkpoint_db: ecommerce_db.Pool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    paused, tools, calls = await paused_return(monkeypatch)
    results = await asyncio.gather(resume_return(paused, tools), resume_return(paused, tools), return_exceptions=True)
    assert calls == ["alice@example.com"]
    assert sum(isinstance(result, list) for result in results) == 1
    assert any(isinstance(result, ValueError) for result in results)


@pytest.mark.asyncio
async def test_new_pool_and_graph_resume_without_any_local_state(
    langgraph_checkpoint_db: ecommerce_db.Pool,
    database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    paused, tools, calls = await paused_return(monkeypatch)
    release_langgraph_savers(langgraph_checkpoint_db)
    async with await ecommerce_db.create_pool(database_url, min_size=1, max_size=4) as pool:
        monkeypatch.setattr("shared.db._pool", pool)
        result = await resume_return(paused, tools)
        release_langgraph_savers(pool)
    assert calls == ["alice@example.com"]
    assert "ret-migrated" in result[-1].payload["text"]


async def legacy_snapshot(pool: ecommerce_db.Pool, schema: str, path: Path) -> None:
    """Write the actual legacy SQLite table format, without its removed driver."""
    checkpoints = await pool.fetch(f'SELECT * FROM `{schema}_checkpoints`')
    writes = await pool.fetch(f'SELECT * FROM `{schema}_writes`')
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.executescript("""
            CREATE TABLE checkpoints (thread_id TEXT, checkpoint_ns TEXT, checkpoint_id TEXT,
                parent_checkpoint_id TEXT, type TEXT, checkpoint BLOB, metadata BLOB);
            CREATE TABLE writes (thread_id TEXT, checkpoint_ns TEXT, checkpoint_id TEXT,
                task_id TEXT, task_path TEXT, idx INTEGER, channel TEXT, type TEXT, value BLOB);
        """)
        conn.executemany("INSERT INTO checkpoints VALUES (?,?,?,?,?,?,?)", [tuple(row.values()) for row in checkpoints])
        conn.executemany("INSERT INTO writes VALUES (?,?,?,?,?,?,?,?,?)", [tuple(row.values()) for row in writes])


@pytest.mark.asyncio
async def test_legacy_import_preserves_interrupts_and_resumes_without_source_file(
    langgraph_checkpoint_db: ecommerce_db.Pool,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    paused, tools, calls = await paused_return(monkeypatch)
    path = tmp_path / "old.sqlite"
    await legacy_snapshot(langgraph_checkpoint_db, settings.LANGGRAPH_CHECKPOINT_SCHEMA, path)
    original_hash = sha256(path.read_bytes()).digest()
    checkpoints, writes = read_legacy(path)
    saver = await get_langgraph_saver()
    await saver.adelete_thread(paused["request_id"].split(":")[0])
    result = await migrate(path, langgraph_checkpoint_db, schema=settings.LANGGRAPH_CHECKPOINT_SCHEMA)
    assert result["checkpoints"] == len(checkpoints) and result["writes"] == len(writes)
    again = await migrate(path, langgraph_checkpoint_db, schema=settings.LANGGRAPH_CHECKPOINT_SCHEMA)
    assert again == {"checkpoints": 0, "writes": 0, "already_present": len(checkpoints) + len(writes)}
    assert sha256(path.read_bytes()).digest() == original_hash
    path.unlink()  # Only the test-owned legacy file; recovery must now be Postgres-only.
    release_langgraph_savers(langgraph_checkpoint_db)
    await resume_return(paused, tools)
    assert calls == ["alice@example.com"]


@pytest.mark.asyncio
async def test_import_conflict_rolls_back_all_target_changes(
    langgraph_checkpoint_db: ecommerce_db.Pool,
    tmp_path: Path,
) -> None:
    saver = await get_langgraph_saver()
    one = await saver.aput(config(), checkpoint("001", count=1), {"source": "input", "step": 0}, {})
    await saver.aput(one, checkpoint("002", count=2), {"source": "loop", "step": 1}, {})
    path = tmp_path / "old.sqlite"
    await legacy_snapshot(langgraph_checkpoint_db, settings.LANGGRAPH_CHECKPOINT_SCHEMA, path)
    await saver.adelete_thread("one")
    await saver.aput(config(), checkpoint("002", count=999), {"source": "input", "step": 0}, {})
    with pytest.raises(ValueError, match="Conflicting target checkpoint"):
        await migrate(path, langgraph_checkpoint_db, schema=settings.LANGGRAPH_CHECKPOINT_SCHEMA)
    assert [row.checkpoint["id"] async for row in saver.alist(None)] == ["002"]
    assert (await saver.aget(config()))["channel_values"]["count"] == 999
