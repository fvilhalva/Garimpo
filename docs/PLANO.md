# Plano do Garimpo

Status: **aprovado**. Fase 0 concluída; Fase 1 em revisão.

Onde este plano diverge do prompt original, vale este plano. As divergências estão na seção 9.

## 1. Arquitetura

Monólito modular em Python, rodando direto no WSL. Só o Postgres fica no Docker.

```mermaid
flowchart LR
  F[Fontes] --> C[Coleta]
  C --> N[Normalização e filtro de dados pessoais]
  N --> D[(Postgres: deduplicação e versões)]
  D --> R[Regras YAML]
  R -->|vagas aprovadas| L[Extração com Ollama]
  R -->|editais| Q[Fila de avisos]
  L --> K[Ranking]
  K --> Q
  Q --> T[Telegram]
  T -->|Interessa / Não interessa| D
```

Um único processo (`garimpo run`) mantém três tarefas `asyncio`:

- **Agenda:** a cada minuto, procura jobs vencidos e os executa um por vez.
- **Lote do LLM:** processa os itens pendentes, um por vez.
- **Telegram:** long polling para comandos e botões.

Regras do desenho:

- O domínio não importa HTTP, banco, Telegram nem Ollama.
- **Agenda sem APScheduler:** um job está vencido quando `agora >= último sucesso + intervalo`. Depois de dias desligada, a máquina roda cada job uma vez, não uma por intervalo perdido.
- **Aviso com fila no banco:** o aviso é gravado junto com o item e enviado depois. Uma chave única impede avisos repetidos. Resta um caso raro: se o processo cair entre o envio e a gravação, a mensagem pode sair duas vezes. Entre repetir e perder, o plano prefere repetir.
- **LLM fora do ar não trava nada:** a vaga fica pendente e entra no resumo sem os campos extraídos.

## 2. Contratos

| Porta | Operação | Observação |
|---|---|---|
| `Source` | `async fetch(since) -> list[RawItem]` | Uma fonte nova exige um arquivo, um registro e config. |
| `Extractor` | texto -> modelo Pydantic validado | Sem ferramentas; texto delimitado como dado. |
| `Notifier` | envia avisos e recebe feedback | Telegram é a primeira implementação. |
| `GpuProbe` | VRAM livre, uso e temperatura | Isola o `nvidia-smi` e permite testar sem GPU. |

## 3. Schema do banco

| Tabela | Campos principais | Restrições |
|---|---|---|
| `job_state` | `job`, `last_success_at`, `last_attempt_at`, `consecutive_failures`, `profiles_hash` | PK `job` |
| `run` | `id`, `job`, `started_at`, `finished_at`, `status`, `collected`, `new`, `changed`, `filtered`, `errors`, `error_summary` | |
| `item` | `id`, `source`, `external_id`, `kind` (vaga/concurso), `url`, `title`, `organization`, `city`, `state`, `modality`, `profiles`, `published_at`, `deadline`, `current_version_id`, `first_seen_at`, `last_seen_at` | única (`source`, `external_id`) |
| `item_version` | `id`, `item_id`, `content_hash`, `text`, `seen_at` | única (`item_id`, `content_hash`) |
| `extraction` | `id`, `item_version_id`, `model`, `prompt_version`, `status`, `data` (JSONB), `attempts`, `latency_ms`, `tokens_per_s` | única (`item_version_id`, `model`, `prompt_version`) |
| `notification` | `id`, `dedup_key`, `item_version_id`, `kind`, `status`, `attempts`, `sent_at`, `message_id` | única `dedup_key` |
| `feedback` | `item_id`, `item_version_id`, `interested`, `created_at` | PK `item_id`; o último clique vale |

- Datas ficam em UTC; a conversão para o fuso configurado ocorre na exibição.
- Só é guardado o que passou por algum perfil; o resto apenas conta em `run.filtered`.
- Se os perfis mudarem, a coleta seguinte volta 30 dias e aplica os novos filtros.
- **Backup:** `pg_dump` diário, 7 cópias, em pasta fora do repositório. Fica no mesmo disco, portanto não protege contra perda do SSD.

## 4. Fontes

### Gupy (Fase 1)

- Endpoint: `https://portal.gupy.io/api/job-search/jobs`. Não documentado; tratado como instável.
- **Paginação:** `limit=100` funciona e `limit=500` retorna 400. O campo `total` não é confiável: com `limit=100` ele informou 100, mas `offset=100` trouxe outras 100 vagas. Paginar até página incompleta, data anterior a `since` ou teto de páginas.
- Resultados observados em ordem decrescente de publicação. O corte por data usa margem de alguns dias e não depende só disso.
- Vagas remotas têm `state` vazio. O filtro de local é feito nas regras, não na consulta.
- **Busca de controle:** um termo muito comum que nunca deveria dar zero. Se der, é falha da fonte; zero numa busca específica é normal.

### Querido Diário (Fase 1)

- Endpoint: `https://api.queridodiario.org.br/gazettes`. O endereço `.ok.org.br` do prompt não conectou nos testes.
- Busca por frase entre aspas, com `published_since` e trechos. O aviso usa o trecho e o link; não precisa ler PDF.
- A mesma edição pode aparecer com arquivos diferentes: deduplicar também por (`município`, `data`, `edição`, hash do trecho).
- Verificar a cobertura do município ao carregar a configuração.

### FGV (Fase 2, condicional)

- **Condição:** alguém ler os [termos de uso](https://conhecimento.fgv.br/sites/default/files/2026.01.16-termos-de-uso-fgv-conhecimento.pdf) e confirmar que não proíbem coleta automatizada. O `robots.txt` não bloqueia `/concursos`.
- Adaptador próprio: a lista de concursos é paginada; na página conferida, o documento inspecionado traz data, título e link no HTML.
- Acompanha só os concursos escolhidos na config.
- Documento novo gera aviso. Troca do arquivo na mesma URL só será detectada se o servidor informar `ETag` ou `Last-Modified`; **ainda não testado**.

### Greenhouse (Fase 4)

- `boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true`, com empresas na config.
- Zero vagas é resposta válida; 404 indica empresa configurada errada.

### Fora

| Fonte | Motivo |
|---|---|
| Lever | Nenhuma das seis empresas brasileiras testadas foi encontrada. |
| Cebraspe | Página depende de JavaScript. |
| FCC | `robots.txt` proíbe `/concursos/` e PDFs. |
| Vunesp | Retornou 403 ao acesso automatizado. |
| Cesgranrio | Documentos ficam em outro portal; reavaliar depois. |
| Diário Oficial da União | `robots.txt` bloqueia; o INLABS exige cadastro. |
| PCI Concursos | Termos proíbem. |

Em todas: timeout, retry com backoff só para erro transitório, intervalo entre requisições, User-Agent do projeto sem dados pessoais. Uma falha não derruba as outras.

## 5. Regras, LLM e limites

- **Perfis (YAML):** cada perfil é do tipo `vaga` ou `concurso` e serve a qualquer área. Vagas filtram cargo, nível, local e modalidade; concursos, cargo, escolaridade e local. As duas buscas rodam juntas, ou só uma, conforme os perfis existentes.
- **Comparação** sem acento, maiúsculas ou pontuação, por palavra inteira, com `*` opcional no fim.
- **LLM só para vagas.** Editais são avisados com título, trecho quando houver, e link.
- **Modelo:** `qwen3:14b` por padrão, trocável por variável de ambiente, *thinking* desligado, `num_ctx` de até 8192 e `keep_alive` curto. Comparar só com `gemma4:12b`.
- **Anti-chute:** para salário e prazo, o modelo devolve também o trecho de origem. Se o trecho não existir no texto, o campo vira `null`.
- **Dado da fonte vence o do LLM:** empresa, modalidade e prazo já vêm da Gupy.
- **Antes de cada item:** checar VRAM livre, uso e temperatura. Se não estiver bom, adiar. Com o modelo do próprio lote já carregado, a checagem de VRAM é dispensada.
- `OLLAMA_NUM_PARALLEL=1` e `OLLAMA_MAX_LOADED_MODELS=1` são configuração do serviço Ollama, que continua só em `localhost`.
- Os limites de CPU e memória do Compose valem para o Postgres. O app recebe limite equivalente pelo systemd; a soma respeita 4 CPUs e 4 GB. O Ollama fica fora dessa soma.

## 6. Telegram, segurança e dados pessoais

- Resumo diário **sempre enviado**, mesmo vazio: a ausência dele indica que algo parou. Com a máquina desligada no horário, sai ao ligar.
- Alerta imediato para retificação e para prazo próximo de vaga. Prazo de edital só existe se for informado à mão na config.
- Comandos: `/vagas`, `/editais`, `/status`. Botões "Interessa" e "Não interessa".
- Mensagens de até 4096 caracteres e `callback_data` de até 64 bytes, só com identificador curto.
- Atualizações de qualquer outro `chat_id` são ignoradas.
- O Telegram guarda cliques por no máximo 24 horas. Se a máquina ficar desligada além disso, eles se perdem.
- **Aviso de coleta parada:** fonte sem sucesso há X dias gera um alerta e aparece no `/status`.
- **Dados pessoais:** documentos individuais (convocação para perícia, decisão sobre candidato etc.) são descartados antes de gravar; só o hash da URL fica. O filtro é por palavras no título e pode errar. Título e nome de arquivo descartados não vão para o log.
- Segredos só no `.env`; filtros reais em `config/*.local.yaml`, ambos ignorados pelo Git. Verificação de segredos no CI.

## 7. Árvore de pastas

```
src/garimpo/
  domain/         # modelos, regras, normalização, hash, filtro de dados pessoais
  application/    # coletar, filtrar, extrair, notificar, agenda
  sources/        # gupy.py, querido_diario.py, fgv.py, greenhouse.py
  llm/            # cliente Ollama, prompts, schemas, checagem da GPU
  storage/        # tabelas, repositórios, migrations
  notify/         # interface e Telegram
  config.py
  cli.py
tests/            # unit/, sources/ (respostas gravadas), integration/
config/           # *.example.yaml
deploy/           # unidade systemd de usuário
evals/
docs/adr/
compose.yaml      # só Postgres, porta apenas em 127.0.0.1
```

## 8. Fases

Cada fase termina com lint, tipos e testes, um roteiro de teste manual e uma parada para aprovação.

### Fase 0: esqueleto

Inclui `uv`, Postgres no Compose, config, migrations, CI, licença MIT, `.gitignore` e e-mail `noreply` no Git deste repositório.

**Pronto quando:** `garimpo check` valida config e banco, e o CI está verde.

### Fase 1: vagas e concursos de ponta a ponta

Perfis de filtro, Gupy, Querido Diário, deduplicação, agenda com recuperação, resumo diário, botões, `/vagas`, `/concursos`, `/status`, alerta de retificação, aviso de falha repetida e backup.

**Pronto quando:** rodar duas vezes não repete item nem aviso; dias desligada geram uma só execução por job; restaurar um backup funciona; o bot responde no Telegram real.

### Fase 2: mais fontes de concursos

FGV, se os termos de uso permitirem, e estudo de fontes para concursos estaduais e federais.

**Pronto quando:** um documento novo gera um único aviso e um documento individual não chega ao banco.

### Fase 3: extração com LLM e avaliação mínima

Ollama, limites de GPU, ranking e `evals/` com 20 a 30 vagas rotuladas à mão. O script roda só sob comando e grava acerto por campo, JSON válido, latência e tokens/s em CSV.

**Pronto quando:** derrubar o Ollama no meio do lote não perde itens, e há números para decidir se o modelo ajuda. Metas de acerto são definidas após a primeira medição.

### Fase 4: Greenhouse e documentação

Greenhouse, README completo e ADRs finais (os ADRs de cada decisão são escritos na fase em que ela é implementada).

**Pronto quando:** uma instalação limpa funciona seguindo só o README.

## 9. Diferenças em relação ao prompt

| Prompt | Plano |
|---|---|
| `docker compose up` sobe tudo | Compose sobe só o Postgres; o app roda via `uv` e systemd |
| Observador genérico com seletor CSS | Adaptador testado por banca |
| APScheduler | Agenda própria baseada no último sucesso |
| LLM resume editais | Aviso com título, trecho e link |
| Extrair texto de PDF | Fora do MVP; o Querido Diário já fornece trechos |
| Lever | Fora |
| `/pausar` e `/retomar` | Fora |
| Editais na Fase 1 | Vagas privadas e concursos juntos na Fase 1 |
| `evals/` na Fase 5 | Junto com o LLM, na Fase 3 |
| Ubuntu 24.04 | Ubuntu 26.04 |

## 10. Decisões assumidas

Estas respostas não foram dadas explicitamente. Corrija o que estiver errado:

1. **Postgres** em vez de SQLite, supondo que o projeto também serve de portfólio.
2. **MIT**, como no prompt, substituindo o arquivo GPLv3 atual.
3. **Atraso até ligar o PC é aceitável**; não há coleta em nuvem.
4. **INLABS fora**, porque exige cadastro.

Necessário antes de cada fase:

- **Fase 0:** autorização para instalar `uv` e as dependências do projeto.
- **Fase 1:** token do bot e `chat_id`, colocados por você no `.env`.
- **Fase 2:** concursos da FGV e leitura dos termos dela.
- **Fase 3:** autorização para instalar o Ollama e baixar cerca de 9 GB de modelo (mais uns 8 GB para comparar).

## 11. Riscos que permanecem

- A API da Gupy pode mudar ou fechar sem aviso.
- A cobertura de editais é pequena: **não use o Garimpo como única forma de acompanhar prazos**.
- O WSL pode encerrar quando não há terminal aberto, mesmo com systemd. A Fase 1 precisa testar isso; a solução provável é uma tarefa no Agendador do Windows, criada só com sua autorização.
- Qualidade e velocidade do modelo nesta máquina ainda não foram medidas.
