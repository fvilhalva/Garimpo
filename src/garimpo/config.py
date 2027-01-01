"""Configuração: segredos e conexão vêm do ambiente; preferências, do YAML."""

from datetime import time
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="GARIMPO_",
        env_file=".env",
        extra="ignore",
        hide_input_in_errors=True,
    )

    db_password: SecretStr = Field(min_length=1)
    db_host: str = "127.0.0.1"
    db_port: int = 5433
    db_user: str = "garimpo"
    db_name: str = "garimpo"
    config_file: Path = Path("config/garimpo.local.yaml")

    @property
    def database_url(self) -> URL:
        return URL.create(
            "postgresql+asyncpg",
            username=self.db_user,
            password=self.db_password.get_secret_value(),
            host=self.db_host,
            port=self.db_port,
            database=self.db_name,
        )


class AppConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    timezone: ZoneInfo
    digest_time: time


def load_settings() -> Settings:
    return Settings()


def load_app_config(path: Path) -> AppConfig:
    with path.open(encoding="utf-8") as file:
        return AppConfig.model_validate(yaml.safe_load(file))
