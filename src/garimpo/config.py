"""Configuração: segredos e conexão vêm do ambiente; preferências, do YAML."""

from datetime import time
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL

from garimpo.domain.models import JobProfile, NoticeProfile, Profile


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="GARIMPO_",
        env_file=".env",
        env_ignore_empty=True,
        extra="ignore",
        hide_input_in_errors=True,
    )

    db_password: SecretStr = Field(min_length=1)
    db_host: str = "127.0.0.1"
    db_port: int = 5433
    db_user: str = "garimpo"
    db_name: str = "garimpo"
    config_file: Path = Path("config/garimpo.local.yaml")
    telegram_token: SecretStr | None = None
    telegram_chat_id: int | None = None
    backup_dir: Path = Path("~/.local/share/garimpo/backups")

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
    perfis: list[Profile] = Field(min_length=1)

    @field_validator("perfis")
    @classmethod
    def _unique_names(cls, profiles: list[Profile]) -> list[Profile]:
        names = [profile.nome for profile in profiles]
        if len(names) != len(set(names)):
            raise ValueError("há perfis com o mesmo nome")
        return profiles

    @property
    def job_profiles(self) -> list[JobProfile]:
        return [profile for profile in self.perfis if isinstance(profile, JobProfile)]

    @property
    def notice_profiles(self) -> list[NoticeProfile]:
        return [profile for profile in self.perfis if isinstance(profile, NoticeProfile)]


def load_settings() -> Settings:
    return Settings()


def load_app_config(path: Path) -> AppConfig:
    with path.open(encoding="utf-8") as file:
        return AppConfig.model_validate(yaml.safe_load(file))
