"""Linha de comando do Garimpo."""

import argparse
import asyncio
import sys

import yaml
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from garimpo.config import load_app_config, load_settings
from garimpo.storage.database import current_revision, expected_revision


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


def main() -> int:
    parser = argparse.ArgumentParser(prog="garimpo")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check", help="valida a configuração e o banco")
    parser.parse_args()
    return check()
