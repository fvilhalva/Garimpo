"""Linha de comando do Garimpo."""

import argparse
import asyncio
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime

import yaml
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from garimpo.application.service import (
    AlreadyRunningError,
    Sessions,
    collect_once,
    run,
    single_instance,
)
from garimpo.config import Settings, load_app_config, load_settings
from garimpo.domain.models import Kind
from garimpo.notify.telegram import create_bot
from garimpo.storage.database import current_revision, expected_revision
from garimpo.storage.repository import latest_items

LIST_LIMIT = 50


def _describe(error: ValidationError) -> str:
    return "; ".join(
        f"{'.'.join(map(str, detail['loc'])) or 'arquivo'}: {detail['msg']}"
        for detail in error.errors(include_input=False, include_url=False)
    )


def _fail(message: str) -> int:
    print(f"ERRO  {message}", file=sys.stderr)
    return 1


def check() -> int:
    """Valida ambiente, YAML, conexão e migrations, sem alterar nada."""
    try:
        settings = load_settings()
    except ValidationError as error:
        return _fail(f"ambiente (.env, prefixo GARIMPO_): {_describe(error)}")
    print("OK    ambiente")

    path = settings.config_file
    try:
        load_app_config(path)
    except ValidationError as error:
        return _fail(f"{path}: {_describe(error)}")
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as error:
        return _fail(f"{path}: {error}")
    print(f"OK    {path}")

    url = settings.database_url
    try:
        current = asyncio.run(current_revision(url))
    except (OSError, SQLAlchemyError) as error:
        return _fail(f"banco em {url.host}:{url.port}: {error or type(error).__name__}")
    expected = expected_revision(url)
    if current != expected:
        return _fail(
            f"banco na versão {current or 'vazia'}, esperada {expected}; "
            "rode: uv run alembic upgrade head"
        )
    print(f"OK    banco (migration {current})")
    return 0


@asynccontextmanager
async def _database(settings: Settings, exclusive: bool) -> AsyncIterator[Sessions]:
    engine = create_async_engine(settings.database_url, pool_pre_ping=True)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        if exclusive:
            async with single_instance(engine):
                yield sessions
        else:
            yield sessions
    finally:
        await engine.dispose()


async def _collect() -> int:
    settings = load_settings()
    config = load_app_config(settings.config_file)
    async with _database(settings, exclusive=True) as sessions:
        return 0 if await collect_once(config, sessions) else 1


async def _list() -> int:
    settings = load_settings()
    async with _database(settings, exclusive=False) as sessions, sessions() as session:
        for kind, heading in ((Kind.JOB, "VAGAS"), (Kind.NOTICE, "CONCURSOS")):
            print(f"\n{heading}")
            for found in await latest_items(session, kind, datetime.now(UTC), LIST_LIMIT):
                item = found.item
                place = "/".join(filter(None, (item.city, item.state))) or item.modality
                print("-", " | ".join(filter(None, (item.title, item.organization, place))))
                if kind is Kind.NOTICE:
                    print(f"    {found.version.text}")
                print(f"    {item.url}")
    return 0


async def _run() -> int:
    settings = load_settings()
    if settings.telegram_token is None or settings.telegram_chat_id is None:
        return _fail("defina GARIMPO_TELEGRAM_TOKEN e GARIMPO_TELEGRAM_CHAT_ID no .env")
    config = load_app_config(settings.config_file)
    token = settings.telegram_token.get_secret_value()
    async with _database(settings, exclusive=True) as sessions:
        await run(settings, config, sessions, token, settings.telegram_chat_id)
    return 0


async def _chat_id() -> int:
    settings = load_settings()
    if settings.telegram_token is None:
        return _fail("defina GARIMPO_TELEGRAM_TOKEN no .env")
    async with create_bot(settings.telegram_token.get_secret_value()) as bot:
        print("Envie qualquer mensagem ao seu bot no Telegram (espero 60 segundos)...")
        for update in await bot.get_updates(timeout=60, request_timeout=70):
            if update.message:
                print(f"GARIMPO_TELEGRAM_CHAT_ID={update.message.chat.id}")
                return 0
    return _fail("nenhuma mensagem recebida")


COMMANDS = {
    "collect": ("coleta uma vez, sem Telegram", _collect),
    "list": ("mostra no terminal o que foi guardado", _list),
    "run": ("roda a agenda e o bot do Telegram", _run),
    "chat-id": ("descobre o id do seu chat no Telegram", _chat_id),
}


def main() -> int:
    parser = argparse.ArgumentParser(prog="garimpo")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check", help="valida a configuração e o banco")
    for name, (description, _) in COMMANDS.items():
        commands.add_parser(name, help=description)
    command = parser.parse_args().command
    if command != "chat-id":
        result = check()
        if command == "check" or result != 0:
            return result
    try:
        return asyncio.run(COMMANDS[command][1]())
    except AlreadyRunningError:
        return _fail("o Garimpo já está rodando em outro processo")
