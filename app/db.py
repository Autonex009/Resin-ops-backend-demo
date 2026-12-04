import asyncio
import math
import os
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any
from uuid import UUID

from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

# One lazily-opened pool per process. Autocommit matches the old neon-http
# driver, where every statement committed on its own (imports were never
# wrapped in a transaction). prepare_threshold=None because Neon's pooled URL
# goes through PgBouncer in transaction mode.
_pool: AsyncConnectionPool | None = None
_pool_lock = asyncio.Lock()


async def get_pool() -> AsyncConnectionPool:
    global _pool
    if _pool is None:
        async with _pool_lock:
            if _pool is None:
                pool = AsyncConnectionPool(
                    os.environ["DATABASE_URL"],
                    min_size=1,
                    max_size=12,
                    open=False,
                    kwargs={"autocommit": True, "row_factory": dict_row, "prepare_threshold": None},
                )
                await pool.open()
                _pool = pool
    return _pool


async def fetch_all(query: str, params: Any = None) -> list[dict[str, Any]]:
    pool = await get_pool()
    async with pool.connection() as conn:
        cur = await conn.execute(query, params)
        return await cur.fetchall()


async def fetch_one(query: str, params: Any = None) -> dict[str, Any] | None:
    rows = await fetch_all(query, params)
    return rows[0] if rows else None


async def execute(query: str, params: Any = None) -> None:
    pool = await get_pool()
    async with pool.connection() as conn:
        await conn.execute(query, params)


# Postgres values -> the JSON the Next.js/Drizzle backend used to send:
# numeric stays a string ("246.00"), dates are "yyyy-mm-dd", timestamps are
# JS-style ISO strings with milliseconds and a Z.
def to_json(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: to_json(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [to_json(v) for v in value]
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, UUID):
        return str(value)
    return value


def num(value: Any) -> int | float:
    """JS Number(): 1755.90 -> 1755.9, 520.00 -> 520 (not 520.0)."""
    n = float(value)
    return int(n) if n.is_integer() else n


def js_round(x: float) -> int:
    """JS Math.round (halves round up), unlike Python's banker's rounding."""
    return math.floor(x + 0.5)
