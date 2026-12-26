# 📊 Dashboard de Evolução — Geppetto CLI

> **Visão executiva do status atual do projeto, roadmap técnico de transição para streaming/worktrees/daemon e matriz de riscos.**
> Visualização: [Versão HTML](dashboard.html) · Referência técnica completa: [`PROJECT.md`](../PROJECT.md) · [`docs/MIGRATION.md`](MIGRATION.md) · [`docs/PROMPTS.md`](PROMPTS.md).

---

## 📈 Status Geral do Projeto

| Componente | Estado Atual | Tecnologia | Próximo Passo |
|---|---|---|---|
| **Planejador (Orquestrador)** | ✅ Operacional | Claude Opus 5 via `claude -p` (JSON) | Adicionar classificação `kind: 'text' \| 'code'` |
| **Agentes (Sessões)** | ✅ Operacional (One-shot) | `claude -p` e `agy -p` (JSON) | Migrar para streaming NDJSON (`stream-json`) |
| **Scheduler (Despacho)** | ✅ Operacional (Ondas) | `asyncio.gather` por lote | Despacho contínuo com `asyncio.FIRST_COMPLETED` |
| **Persistência de Estado** | ✅ Operacional | SQLite local via `asyncio.to_thread` | Ativar modo WAL e expandir schema (`events`, `runs`) |
| **Isolamento de Código** | ⏳ Planejado | Repositório compartilhado | Git Worktrees dinâmicos fora da árvore raiz |
| **Transporte & UI** | ⏳ Planejado | Callback in-process de terminal | Daemon FastAPI + WebSockets + Barramento Pub/Sub |

---

## 🗺️ Roadmap de Evolução por Fases

```mermaid
gantt
    title Roadmap de Evolução — Geppetto CLI
    dateFormat  YYYY-MM-DD
    section Fase Base
    Esqueleto Funcional (One-Shot)           :done,    des1, 2026-09-14, 2026-09-15
    section Onda 0
    Fase 0: Saneamento e Contratos           :active,  des2, 2026-09-15, 2026-09-16
    section Onda 1 (Paralelo)
    Fase 1: Streaming NDJSON e Telemetria   :         des3, 2026-09-16, 2026-09-17
    Fase 2: Git Worktrees para Código        :         des4, 2026-09-16, 2026-09-17
    Fase 3: Daemon FastAPI e WebSocket Bus   :         des5, 2026-09-16, 2026-09-17
    Fase 4: Suíte de Testes da Fase 1        :         des6, 2026-09-16, 2026-09-17
    section Onda 2
    Integração Geral e Governor de Cota      :         des7, 2026-09-17, 2026-09-18
    section Futuro
    UI Multi-Pane em Tempo Real (TUI/Desktop):         des8, 2026-09-18, 2026-09-22
```

---

## 📋 Detalhamento das Próximas Fases

### 🟡 Fase 0 — Saneamento & Congelamento de Contratos (Onda 0 · Solo · ~1h)
*Objetivo: Estabilizar o motor assíncrono e congelar interfaces compartilhadas antes do paralelismo de desenvolvimento.*

- [ ] **0.1 Scheduler Contínuo:** Substituir o lote `asyncio.gather` por `asyncio.wait(pending, return_when=FIRST_COMPLETED)`. Slots liberam imediatamente conforme cada agente conclui.
- [ ] **0.2 Padronização de Erros:** Eliminar objetos de erro fabricados dinamicamente; retornar estritamente `SessionResult(status="failed", error=...)`.
- [ ] **0.3 SQLite em Modo WAL:** Ativar `PRAGMA journal_mode=WAL`, `PRAGMA busy_timeout=5000` e `PRAGMA synchronous=NORMAL` para evitar bloqueios concorrentes de leitura/escrita.
- [ ] **0.4 Migração de Schema:** Adicionar colunas `kind`, `track`, `cwd`, `session_id`, `tokens_in`, `tokens_out`, `cost_usd` na tabela `tasks`, e criar tabelas `runs` e `events`.
- [ ] **0.5 Contrato Congelado (`core/events.py`):** Definir o dataclass imutável `SessionEvent` e helper atômico `append_event(db_path, run_id, ...)`.

---

### 🔵 Fase 1 — Streaming Unificado & Telemetria em Tempo Real (Onda 1 · Sessão 1)
*Objetivo: Permitir que saídas dos agentes sejam visualizadas em tempo real token a token sem esperar o fim do comando.*

- [ ] `BaseSession.execute_stream()` implementado como gerador assíncrono gerando `SessionEvent`.
- [ ] Invocação com `--output-format stream-json --verbose` em ambas as CLIs (`claude` e `agy`).
- [ ] Normalização dos eventos: `system/init` → `init`, `assistant` → `text`, `tool_use`, `rate_limit_event`, `result`.
- [ ] Proteções no Windows: buffer com limite de 16MB (`limit=16*1024*1024`), leitura concorrente de `stdout` e `stderr`, encoding UTF-8.
- [ ] Timeout de ociosidade (`idle_timeout_seconds` mede tempo sem eventos; `hard_timeout_seconds` como teto absoluto).
- [ ] Extração de telemetria completa: tokens de entrada, tokens gerados, tokens de cache e custo total em USD.

---

### 🔵 Fase 2 — Git Worktrees para Agentes de Código (Onda 1 · Sessão 2)
*Objetivo: Executar múltiplos agentes alterando arquivos de código em paralelo sem colisão nem sujeira no repositório.*

- [ ] Módulo `core/worktree.py`: funções `create_track`, `remove_track`, `diff` e `integrate`.
- [ ] Worktrees alocados fora da árvore de código: `../.geppetto-worktrees/<run_id>/<track>`.
- [ ] Suporte a caminhos longos no Windows (`core.longpaths`) e cleanup idempotente com `git worktree prune`.
- [ ] Classificação no planejador: tarefas `'code'` recebem ou herdam trilhas; tarefas `'text'` rodam no repo base.
- [ ] Integração sequencial topológica (`integrate()`): marcação de status `'conflict'` sem resolução destrutiva arbitrária.

---

### 🔵 Fase 3 — Daemon Local & Barramento de Eventos (Onda 1 · Sessão 3)
*Objetivo: Transformar o Geppetto em um serviço local seguro para suportar UIs externas e múltiplos observadores.*

- [ ] Barramento in-process `core/bus.py` com pub/sub desacoplado (clientes lentos são descartados para não travar os agentes).
- [ ] Servidor FastAPI (`daemon.py`) com WebSockets (`/runs/{id}/events?from_seq=N`).
- [ ] Persistência de 2 níveis: eventos estruturais no SQLite e stream bruto integral em `runs/<run_id>/tasks/<task_id>.jsonl`.
- [ ] Segurança por design: bind restrito a `127.0.0.1` e autenticação por token local em `~/.geppetto/daemon.token`.

---

### 🔵 Fase 4 — Suíte de Testes da Fase 1 (Onda 1 · Sessão 4)
*Objetivo: Validar especificação e contratos com fixtures gravadas de NDJSON.*

- [ ] Testes de normalização idêntica de eventos entre Claude e Gemini.
- [ ] Testes de linhas longas (>64KiB em `tool_result`).
- [ ] Testes de robustez para `idle_timeout_seconds` vs processos ativos.

---

### 🟣 Fase 5 — Integração Geral & Governor de Cota (Onda 2 · Solo)
*Objetivo: Junção dos módulos das fases 1, 2 e 3 em funcionamento ponta a ponta.*

- [ ] Scheduler consumindo `execute_stream()`, publicando no barramento e alocando worktrees por tarefa.
- [ ] **Rate Limit Governor:** Redução dinâmica de concorrência (`max_parallel_tasks`) caso o Claude ou o Gemini emitam `rate_limit_event`, evitando falhas imediatas.
- [ ] `cli.py` operando como cliente do daemon local (com flag `--local` para execução embutida sem daemon).

---

## ⚠️ Matriz de Riscos & Decisões Tomadas

| Risco Técnico | Probabilidade | Impacto | Estratégia de Mitigação |
|---|---|---|---|
| **Throttling de Cota OAuth / Sessão** | Média | Alto | Concorrência padrão conservadora (`max_parallel_tasks: 2`); governor dinâmico que reduz slots ao detectar evento de rate limit. |
| **`agy` com `cwd` arbitrário** | Média | Alto | Validar empiricamente se o `agy` respeita `cwd` para execução dentro de worktrees externos; documentado em `docs/MIGRATION.md`. |
| **Handles de arquivo abertos no Windows** | Alta | Médio | Garantir encerramento estrito de subprocessos antes de `git worktree remove --force`; pruning automático prévio. |
| **Deadlock em buffers de subprocesso** | Alta | Alto | Leitura concorrente e assíncrona de `stdout` e `stderr` com buffer ampliado para 16MB. |
| **Inchaço de SQLite por deltas de streaming** | Alta | Alto | Política de persistência em dois níveis: deltas de texto ficam em `.jsonl` em disco; SQLite guarda apenas eventos estruturais e status. |

---

## ⚡ Próxima Ação Imediata Recomendada

A aplicação está pronta para iniciar a **Onda 0 (Fase 0: Saneamento)**:
1. Executar o prompt da **Fase 0** documentado em [`docs/PROMPTS.md`](PROMPTS.md#onda-0--fase-0-saneamento-solo-sonnet-5-ou-opus-5).
2. Atualizar o scheduler para despacho contínuo (`FIRST_COMPLETED`) e criar `core/events.py`.
