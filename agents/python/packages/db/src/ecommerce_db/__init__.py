"""Shared async MySQL connection and query API."""

from __future__ import annotations

import hashlib
import json
import re
import ssl
from collections.abc import AsyncIterator, Iterable, Sequence
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from types import TracebackType
from typing import Any, Self
from urllib.parse import parse_qs, unquote, urlsplit
from uuid import UUID, uuid4

import aiomysql
from opentelemetry import trace
from pymysql import IntegrityError, OperationalError
from pymysql.constants import CLIENT, FIELD_TYPE

__all__ = ["Connection", "IntegrityError", "OperationalError", "Pool", "Record", "connect", "create_pool"]

# Numbered placeholders let dynamic queries reuse an argument in multiple
# predicates. PyMySQL escapes and binds the resulting positional parameters.
_TRACER = trace.get_tracer(__name__)
_PARAMETER = re.compile(r"\$([1-9][0-9]*)")
_JSON_ARRAYS = {
    "agents_involved",
    "allowed_audiences",
    "allowed_grant_types",
    "allowed_roles",
    "allowed_scopes",
    "applicable_categories",
    "capabilities",
    "categories",
    "input_types",
    "output_types",
    "product_names",
}


class Record(dict[str, Any]):
    """Row with named columns and ordinal access for scalar queries."""

    def __getitem__(self, key: str | int) -> Any:
        if isinstance(key, int):
            return tuple(self.values())[key]
        return super().__getitem__(key)


def _value(value: Any) -> Any:
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, datetime) and value.tzinfo is not None:
        return value.astimezone(UTC).replace(tzinfo=None)
    if isinstance(value, (list, tuple, dict)):
        return json.dumps(value, default=str, allow_nan=False)
    return value


def _bind(query: str, args: Sequence[Any]) -> tuple[str, tuple[Any, ...] | None]:
    if not args:
        return query, None
    params = tuple(_value(value) for value in args)
    positions = _PARAMETER.findall(query)
    if set(map(int, positions)) != set(range(1, len(params) + 1)):
        raise ValueError("SQL parameters must correspond to the supplied arguments")
    ordered = tuple(params[int(position) - 1] for position in positions)
    sql = _PARAMETER.sub(
        lambda match: "UNHEX(%s)" if isinstance(params[int(match[1]) - 1], bytes) else "%s",
        query.replace("%", "%%"),
    )
    return sql, tuple(value.hex() if isinstance(value, bytes) else value for value in ordered)


def _record(columns: Sequence, values: Sequence[Any]) -> Record:
    row = Record()
    for (name, kind, _, length, *_), value in zip(columns, values, strict=True):
        if value is not None:
            if kind == FIELD_TYPE.STRING and isinstance(value, str) and length in (36, 144):
                try:
                    value = UUID(value)
                except ValueError:
                    pass
            elif kind in (FIELD_TYPE.DATETIME, FIELD_TYPE.TIMESTAMP):
                value = value.replace(tzinfo=UTC)
            elif kind == FIELD_TYPE.TINY and length == 1:
                value = bool(value)
            elif name in _JSON_ARRAYS and isinstance(value, str):
                value = json.loads(value)
        row[name] = value
    return row


def _options(dsn: str) -> dict[str, Any]:
    url = urlsplit(dsn)
    if url.scheme != "mysql" or not url.hostname or not url.path.strip("/"):
        raise ValueError("DATABASE_URL must be a mysql://user:password@host:port/database URL")
    query = parse_qs(url.query)
    mode = query.get("ssl-mode", ["DISABLED"])[0].upper()
    tls = None
    if mode in {"REQUIRED", "VERIFY_CA", "VERIFY_IDENTITY"}:
        tls = ssl.create_default_context(cafile=query.get("ssl-ca", [None])[0])
        tls.check_hostname = mode == "VERIFY_IDENTITY"
        if mode == "REQUIRED":
            tls.verify_mode = ssl.CERT_NONE
    elif mode != "DISABLED":
        raise ValueError("Invalid MySQL ssl-mode")
    return {
        "host": url.hostname,
        "port": url.port or 3306,
        "user": unquote(url.username or ""),
        "password": unquote(url.password or ""),
        "db": unquote(url.path.lstrip("/")),
        "charset": "utf8mb4",
        "client_flag": CLIENT.FOUND_ROWS,
        "connect_timeout": 10,
        "autocommit": True,
        "init_command": "SET SESSION time_zone = '+00:00'",
        "ssl": tls,
    }


class Connection:
    def __init__(self, raw: aiomysql.Connection) -> None:
        self._raw = raw

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[None]:
        await self._raw.begin()
        try:
            yield
            await self._raw.commit()
        except BaseException:
            try:
                await self._raw.rollback()
            except BaseException:
                self._raw.close()
            raise

    @asynccontextmanager
    async def named_lock(self, name: str) -> AsyncIterator[None]:
        key = hashlib.sha256(name.encode()).hexdigest()
        if await self.fetchval("SELECT GET_LOCK($1, 30)", key) != 1:
            raise TimeoutError(f"Could not acquire MySQL lock: {name}")
        try:
            yield
        finally:
            try:
                await self.fetchval("SELECT RELEASE_LOCK($1)", key)
            except BaseException:
                self._raw.close()
                raise

    async def _execute(self, cursor: aiomysql.Cursor, query: str, args: Sequence[Any]) -> int:
        operation = query.strip().split(None, 1)[0].upper()
        with _TRACER.start_as_current_span(
            f"MySQL {operation}",
            kind=trace.SpanKind.CLIENT,
            attributes={"db.system.name": "mysql", "db.operation.name": operation, "db.query.text": query},
        ):
            return await cursor.execute(*_bind(query, args))

    async def fetch(self, query: str, *args: Any) -> list[Record]:
        async with self._raw.cursor() as cursor:
            await self._execute(cursor, query, args)
            return [_record(cursor.description, row) for row in await cursor.fetchall()]

    async def fetchrow(self, query: str, *args: Any) -> Record | None:
        async with self._raw.cursor() as cursor:
            await self._execute(cursor, query, args)
            row = await cursor.fetchone()
            return None if row is None else _record(cursor.description, row)

    async def fetchval(self, query: str, *args: Any) -> Any:
        row = await self.fetchrow(query, *args)
        return None if row is None else row[0]

    async def execute(self, query: str, *args: Any) -> int:
        async with self._raw.cursor() as cursor:
            return await self._execute(cursor, query, args)

    async def insert(self, query: str, *args: Any) -> UUID | None:
        """Insert a row with a new UUID bound as the first parameter."""
        ident = uuid4()
        return ident if await self.execute(query, ident, *args) else None

    async def insert_and_fetch(self, query: str, select: str, *args: Any) -> Record | None:
        ident = await self.insert(query, *args)
        return None if ident is None else await self.fetchrow(select, ident)

    async def executemany(self, query: str, records: Iterable[Sequence[Any]]) -> None:
        bound = [_bind(query, record) for record in records]
        if bound:
            async with self._raw.cursor() as cursor:
                await cursor.executemany(bound[0][0], [params for _, params in bound])

    async def close(self) -> None:
        await self._raw.ensure_closed()


class Pool:
    def __init__(self, raw: aiomysql.Pool) -> None:
        self._raw = raw

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, traceback: TracebackType | None
    ) -> None:
        await self.close()

    @asynccontextmanager
    async def acquire(self) -> AsyncIterator[Connection]:
        async with self._raw.acquire() as raw:
            yield Connection(raw)

    async def fetch(self, query: str, *args: Any) -> list[Record]:
        async with self.acquire() as conn:
            return await conn.fetch(query, *args)

    async def fetchrow(self, query: str, *args: Any) -> Record | None:
        async with self.acquire() as conn:
            return await conn.fetchrow(query, *args)

    async def fetchval(self, query: str, *args: Any) -> Any:
        async with self.acquire() as conn:
            return await conn.fetchval(query, *args)

    async def execute(self, query: str, *args: Any) -> int:
        async with self.acquire() as conn:
            return await conn.execute(query, *args)

    async def insert(self, query: str, *args: Any) -> UUID | None:
        async with self.acquire() as conn:
            return await conn.insert(query, *args)

    async def insert_and_fetch(self, query: str, select: str, *args: Any) -> Record | None:
        async with self.acquire() as conn, conn.transaction():
            return await conn.insert_and_fetch(query, select, *args)

    async def executemany(self, query: str, records: Iterable[Sequence[Any]]) -> None:
        async with self.acquire() as conn, conn.transaction():
            await conn.executemany(query, records)

    async def close(self) -> None:
        self._raw.close()
        await self._raw.wait_closed()


async def connect(dsn: str) -> Connection:
    return Connection(await aiomysql.connect(**_options(dsn)))


async def create_pool(dsn: str, *, min_size: int = 1, max_size: int = 10) -> Pool:
    return Pool(await aiomysql.create_pool(minsize=min_size, maxsize=max_size, **_options(dsn)))
