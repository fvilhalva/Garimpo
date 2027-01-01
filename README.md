# Garimpo

Radar self-hosted de vagas e editais de concursos: coleta, filtra e extrai dados
com LLM local (Ollama) e envia alertas pelo Telegram.

> **Em construção.** A Fase 0 (esqueleto) está pronta; ainda não há coleta nem
> avisos. Veja o [plano](docs/PLANO.md).

## Como rodar

Requisitos: Linux ou WSL, [uv](https://docs.astral.sh/uv/) e Docker com Compose.

1. Crie a configuração local. Os dois arquivos são ignorados pelo Git.

   ```bash
   cp .env.example .env
   cp config/garimpo.example.yaml config/garimpo.local.yaml
   ```

2. Defina `GARIMPO_DB_PASSWORD` no `.env`, por exemplo com a saída de
   `openssl rand -hex 24`. O Postgres grava essa senha na primeira subida;
   trocá-la depois no `.env` não altera o banco já criado.

3. Suba o banco, crie as tabelas e confira:

   ```bash
   uv sync
   docker compose up -d --wait
   uv run alembic upgrade head
   uv run garimpo check
   ```

O banco usa a porta 5433, só em `127.0.0.1`, para não conflitar com um Postgres
já instalado.

## Desenvolvimento

```bash
uv run ruff check
uv run ruff format --check
uv run mypy
uv run pytest
```

Os testes de integração usam o Postgres do Compose e criam bancos descartáveis.
Sem Docker, rode `uv run pytest -m "not integration"`.

## Licença

[MIT](LICENSE)
