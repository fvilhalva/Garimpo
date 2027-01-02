from pathlib import Path

import pytest
from pydantic import ValidationError

from garimpo import cli
from garimpo.config import load_app_config, load_settings

ROOT = Path(__file__).parents[2]


@pytest.fixture(autouse=True)
def isolated_environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Impede que o .env ou as variáveis de quem desenvolve afetem os testes."""
    for name in ("PASSWORD", "HOST", "PORT", "USER", "NAME"):
        monkeypatch.delenv(f"GARIMPO_DB_{name}", raising=False)
    monkeypatch.delenv("GARIMPO_CONFIG_FILE", raising=False)
    monkeypatch.chdir(tmp_path)


def test_example_config_is_valid() -> None:
    config = load_app_config(ROOT / "config/garimpo.example.yaml")
    assert config.timezone.key == "America/Sao_Paulo"
    assert config.digest_time.hour == 8


@pytest.mark.parametrize(
    "content",
    [
        "",
        "timezone: Lugar/Nenhum\ndigest_time: '08:00'\n",
        "timezone: America/Sao_Paulo\ndigest_time: '25:00'\n",
        "timezone: America/Sao_Paulo\ndigest_time: '08:00'\ndigest_tme: '09:00'\n",
    ],
    ids=["vazio", "fuso", "horario", "chave-desconhecida"],
)
def test_invalid_config_is_rejected(tmp_path: Path, content: str) -> None:
    path = tmp_path / "config.yaml"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(ValidationError):
        load_app_config(path)


def test_password_with_special_characters_is_kept_and_hidden(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    password = "a@b:c/d%e"
    monkeypatch.setenv("GARIMPO_DB_PASSWORD", password)
    settings = load_settings()
    assert settings.database_url.password == password
    assert password not in repr(settings)
    assert password not in str(settings.database_url)


@pytest.mark.parametrize("password", [None, ""])
def test_check_reports_missing_password(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], password: str | None
) -> None:
    if password is not None:
        monkeypatch.setenv("GARIMPO_DB_PASSWORD", password)
    assert cli.check() == 1
    assert "db_password" in capsys.readouterr().err.lower()


def test_check_reports_missing_config_file(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("GARIMPO_DB_PASSWORD", "x")
    assert cli.check() == 1
    assert "garimpo.local.yaml" in capsys.readouterr().err


def test_check_reports_unreachable_database_without_leaking_password(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("GARIMPO_DB_PASSWORD", "senha-secreta")
    monkeypatch.setenv("GARIMPO_DB_PORT", "1")
    monkeypatch.setenv("GARIMPO_CONFIG_FILE", str(ROOT / "config/garimpo.example.yaml"))
    assert cli.check() == 1
    error = capsys.readouterr().err
    assert "127.0.0.1:1" in error
    assert "senha-secreta" not in error
