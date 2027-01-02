import asyncio
from pathlib import Path

import pytest
from alembic import command
from sqlalchemy import URL

from garimpo import cli
from garimpo.storage.database import alembic_config, current_revision, expected_revision

pytestmark = pytest.mark.integration
ROOT = Path(__file__).parents[2]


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
