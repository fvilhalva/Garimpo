import asyncio
from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from sqlalchemy import URL, text
from sqlalchemy.ext.asyncio import create_async_engine

from garimpo import cli
from garimpo.config import load_settings
from garimpo.storage.database import alembic_config, current_revision, expected_revision

pytestmark = pytest.mark.integration
ROOT = Path(__file__).parents[2]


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


def test_migrations_match_tables_and_are_reversible(database_url: URL) -> None:
    config = alembic_config(database_url)
    command.upgrade(config, "head")
    command.check(config)
    assert asyncio.run(current_revision(database_url)) == expected_revision(database_url)
    command.downgrade(config, "base")
    assert asyncio.run(current_revision(database_url)) is None
    command.upgrade(config, "head")


def test_check_requires_migrations(
    database_url: URL, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert database_url.database is not None
    monkeypatch.setenv("GARIMPO_DB_NAME", database_url.database)
    monkeypatch.setenv("GARIMPO_CONFIG_FILE", str(ROOT / "config/garimpo.example.yaml"))

    assert cli.check() == 1
    assert "alembic upgrade head" in capsys.readouterr().err

    command.upgrade(alembic_config(database_url), "head")
    assert cli.check() == 0
