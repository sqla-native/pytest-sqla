"""``sqla_seed``: rows every test starts with, inserted once, as the schema is built.

**Where.** Only in a schema pytest-sqla builds, right after its tables, by the
worker that builds it. The rows are committed, so they outlive every test's
rollback, and they go when the schema goes. With ``sqla_schema = none`` the
database is not pytest-sqla's to write to, and the setting is refused.

**All or nothing.** In create mode the seed runs in the transaction that
creates the tables, under the schema lock: a seed that raises leaves neither
rows nor tables, and a sibling worker never sees half of them. After
``sqla_schema = alembic`` it runs in a transaction of its own, still under the
lock of the database pytest-sqla created, which is dropped when it raises.

**A sync Session, whatever the driver.** An async-only URL runs the seed inside
``run_sync``, so one plain function serves both. The session joins with
``create_savepoint``: a ``commit()`` or ``rollback()`` inside the seed ends its
savepoint, never the build's transaction.
"""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Callable, Mapping
from typing import Any

import pytest
from sqlalchemy.engine import URL, Connection
from sqlalchemy.orm import Session

from ._engines import async_schema_engine, schema_engine

Seed = Callable[[Session], object]


def checked(value: object, described: str) -> Seed | None:
    """The seed function, or None. ``described`` names where it came from."""
    if value is None:
        return None
    if not callable(value):
        pytest.fail(
            f"pytest-sqla: {described} is a {type(value).__name__}, not a function that takes a "
            "Session.",
            pytrace=False,
        )
    if inspect.iscoroutinefunction(value):
        pytest.fail(
            f"pytest-sqla: {described} is an async function. Make it a plain one that takes a "
            "sync Session: pytest-sqla runs it through the async driver when that is the only "
            "one configured.",
            pytrace=False,
        )
    return value


def plant(connection: Connection, seed: Seed) -> None:
    """Run ``seed`` in a savepoint of the connection's open transaction."""
    with Session(connection, join_transaction_mode="create_savepoint") as session:
        planted = seed(session)
        if inspect.iscoroutine(planted):
            planted.close()
            raise TypeError(
                "pytest-sqla: the sqla_seed function returned a coroutine, so it inserted "
                "nothing. Make it a plain function that takes a sync Session."
            )
        session.commit()


def plant_after_migrating(
    url: URL, engine_options: Mapping[str, Any], lock_timeout: float, seed: Seed
) -> None:
    """Run ``seed`` in a transaction of its own; call it where no event loop runs."""
    if url.get_dialect().is_async:
        asyncio.run(_plant_async(url, engine_options, lock_timeout, seed))
        return
    engine = schema_engine(url, engine_options, lock_timeout)
    try:
        with engine.begin() as connection:
            plant(connection, seed)
    finally:
        engine.dispose()


async def _plant_async(
    url: URL, engine_options: Mapping[str, Any], lock_timeout: float, seed: Seed
) -> None:
    engine = async_schema_engine(url, engine_options, lock_timeout)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(plant, seed)
    finally:
        await engine.dispose()
