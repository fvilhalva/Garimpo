import asyncio
from collections.abc import AsyncIterator, Iterator
from uuid import uuid4

import pytest
import pytest_asyncio
from alembic import command
from sqlalchemy import URL, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from garimpo.config import load_settings
from garimpo.storage.database import alembic_config


async def _execute(url: URL, statement: str) -> None:
    engine = create_async_engine(url, isolation_level="AUTOCOMMIT")
    try:
        async with engine.connect() as connection:
            await connection.execute(text(statement))
    finally:
        await engine.dispose()


@pytest.fixture
def database_url() -> Iterator[URL]:
    """Banco descartável: os testes nunca tocam nos dados reais."""
    main_url = load_settings().database_url
    name = f"garimpo_test_{uuid4().hex}"
    asyncio.run(_execute(main_url, f'CREATE DATABASE "{name}"'))
    try:
        yield main_url.set(database=name)
    finally:
        asyncio.run(_execute(main_url, f'DROP DATABASE "{name}" WITH (FORCE)'))


@pytest.fixture
def migrated_url(database_url: URL) -> URL:
    command.upgrade(alembic_config(database_url), "head")
    return database_url


@pytest_asyncio.fixture
async def sessions(migrated_url: URL) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(migrated_url)
    try:
        yield async_sessionmaker(engine, expire_on_commit=False)
    finally:
        await engine.dispose()
