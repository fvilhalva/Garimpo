# Garimpo

Radar self-hosted de vagas e editais de concursos: coleta, filtra e extrai dados
com LLM local (Ollama) e envia alertas pelo Telegram.

> **Em construção.** A Fase 1 coleta vagas privadas e concursos e avisa pelo
> Telegram. A extração com LLM ainda não existe. Veja o [plano](docs/PLANO.md).

## O que ele procura

Você descreve o que quer em **perfis**, no YAML. Cada perfil é independente e
serve para qualquer área:

| Tipo | Fonte | Filtros |
|---|---|---|
| `vaga` | Gupy | cargo, nível, estado, modalidade |
| `concurso` | Querido Diário (diários oficiais municipais) | cargo, escolaridade, estado |

Crie só perfis de vaga, só de concurso ou ambos. O
[exemplo](config/garimpo.example.yaml) traz vagas júnior de desenvolvimento e
dados, e concursos de TI com nível superior. Para outra área, troque os cargos:

```yaml
perfis:
  - nome: Enfermagem
    tipo: concurso
    cargos: [enfermeir*, técnico de enfermagem]
    escolaridade: [tecnico, superior]
    estados: [MS, SP]
```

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

4. Teste a coleta, ainda sem Telegram:

   ```bash
   uv run garimpo collect
   uv run garimpo list
   ```

5. Crie um bot com o [@BotFather](https://t.me/BotFather) e ponha o token no
   `.env`, em `GARIMPO_TELEGRAM_TOKEN`. Descubra o id do chat e grave-o em
   `GARIMPO_TELEGRAM_CHAT_ID`:

   ```bash
   uv run garimpo chat-id
   ```

6. Inicie o serviço:

   ```bash
   uv run garimpo run
   ```

Comandos do bot: `/vagas`, `/concursos` e `/status`.

Para mantê-lo em segundo plano, use a unidade [systemd](deploy/garimpo.service);
as instruções estão no próprio arquivo.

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

## Limitações

- Concursos vêm só de municípios cobertos pelo Querido Diário. Estaduais e
  federais ainda não aparecem. **Não use o Garimpo como única forma de
  acompanhar prazos.**
- A API da Gupy não é documentada e pode mudar sem aviso.
- As regras leem texto extraído de PDF; tabelas quebradas podem esconder cargos.
- Nada é coletado com a máquina desligada. Ao ligar, a coleta é retomada. Cliques
  nos botões se perdem após 24 horas desligada, limite do Telegram.

## Licença

[MIT](LICENSE)
