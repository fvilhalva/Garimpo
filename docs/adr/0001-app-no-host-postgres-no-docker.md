# 1. App no WSL, Postgres no Docker

Status: aceita (janeiro de 2027)

## Contexto

O app precisa consultar o `nvidia-smi` antes de usar o LLM e falar com o Ollama,
que roda no WSL. Em container, isso exigiria o toolkit da NVIDIA e expor o
Ollama, que não tem autenticação, para fora de `localhost`.

## Decisão

O app roda direto no WSL, com `uv`. O Docker Compose sobe somente o Postgres,
com a porta publicada apenas em `127.0.0.1`.

## Consequências

- GPU e Ollama ficam acessíveis sem configuração adicional.
- `docker compose up` não sobe o projeto inteiro; o README descreve os dois passos.
- Os limites do Compose não alcançam o app, que terá os seus pelo systemd.
