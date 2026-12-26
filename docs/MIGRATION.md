# Plano de Migração — Streaming, Worktrees e Daemon

> Objetivo: transformar o `geppetto-cli` (agente headless one-shot, saída em bloco) na
> engine capaz de sustentar uma UI multi-pane em tempo real — o modelo de ADE
> (missões → panes de agente → preview ao vivo → custo/tokens visíveis).
>
> Este documento é o pré-requisito de **qualquer** UI. TUI (Textual) ou desktop
> (Tauri + xterm.js) consomem exatamente a mesma interface de eventos definida aqui.

---

## Diagnóstico do estado atual

O que já existe e não precisa mudar:

- `core/planner.py` gera um DAG real com `depends_on` — a maioria dos concorrentes de mercado não tem planejamento, só paralelismo manual.
- `core/state.py` persiste em SQLite com propagação transitiva de `blocked`.
- Isolamento por subprocesso, sem herança de contexto.

O que impede a UI hoje:

| # | Problema | Onde | Impacto |
|---|---|---|---|
| 1 | Execução é *one-shot*: `communicate()` bloqueia até o fim e devolve tudo de uma vez | `sessions/sonnet.py:46`, `sessions/gemini.py:57` | Não existe output incremental → não existe pane ao vivo |
| 2 | Scheduler executa em **ondas**: `asyncio.gather` espera o lote inteiro antes de reavaliar o grafo | `scheduler.py:150` | Com `max_parallel=2` e um DAG largo, slots ficam ociosos e o grid "trava" visualmente |
| 3 | Sem worktrees: todos os agentes compartilham o mesmo working tree | — | Paralelismo real em código corrompe o repositório |
| 4 | Sem telemetria: tokens, custo e rate limit são descartados | ambas as sessions | Não há como renderizar `118k 288k` / `$1.69` / gauge de cota |
| 5 | Timeout global de 300s mata tarefa saudável | `config.yaml` `task_timeout_seconds` | Tarefa longa que está streamando é morta sem motivo |
| 6 | Sem camada de transporte: `on_task_update` é um callback in-process | `scheduler.py:52` | UI externa não consegue observar nada |
| 7 | Objeto de erro fabricado com `type("ErrorResult", (), {...})` | `scheduler.py:105` | Quebra o contrato de `SessionResult`; falha silenciosa em refactor |

---

## Fatos verificados no ambiente (2026-09-15)

Testado contra as CLIs instaladas nesta máquina — **não assumido, medido**:

```bash
claude -p "..." --output-format stream-json --verbose
```

- `--output-format stream-json` **exige** `--verbose` em modo `--print` (erro explícito sem ele).
- Tipos de evento emitidos, em NDJSON (um JSON por linha):
  - `system/init` → `session_id`, `cwd`, `model`, `tools`, `permissionMode`, `plugins`, `skills`
  - `system/hook_started` · `hook_progress` · `hook_response`
  - `assistant` → `message` (shape de mensagem Anthropic), `parent_tool_use_id` (atribuição de subagente), `request_id`
  - `rate_limit_event` → `rate_limit_info` ← **o gauge de cota sai de graça daqui**
  - `system/post_turn_summary` → `status_category`, `needs_action`
  - `result/success` → `usage`, `modelUsage`, `total_cost_usd`, `duration_ms`, `ttft_ms`, `session_id`, `is_error`, `stop_reason`, `permission_denials`
- `usage` real capturado: `input_tokens`, `cache_creation_input_tokens`, `cache_read_input_tokens`, `output_tokens`, `output_tokens_details.thinking_tokens`. Custo: `total_cost_usd`.
- Flags confirmadas no `claude`: `--include-partial-messages` (deltas token a token), `--input-format stream-json` (multi-turno num mesmo processo), `--session-id <uuid>`, `-r/--resume`, `--fork-session`, `-w/--worktree`, `--permission-mode`, `--bg`.
- `agy` (Antigravity) também suporta `--output-format stream-json` e `--input-format stream-json`, `--conversation <id>` para retomar, `--effort`. **Não** tem `-w/--worktree` → o worktree precisa ser criado por nós e passado via `cwd`.

Consequência de arquitetura: **não é necessário PTY.** `stream-json` dá streaming estruturado sem alocar pseudo-terminal — o que elimina a dependência de `pywinpty`/ConPTY e todo o parsing de ANSI. Isso é decisivo em Windows.

---

## Fase 0 — Saneamento (pré-requisito, ~meio dia)

Sem isto, as fases seguintes são construídas sobre base instável.

**0.1 — Scheduler contínuo em vez de ondas.**
Trocar o loop de `gather(lote)` por despacho orientado a conclusão:

```python
pending: set[asyncio.Task] = set()
while True:
    await mark_blocked_tasks(...)
    for t in await get_ready_tasks(...):          # o semáforo segura o excesso
        pending.add(asyncio.create_task(self._execute_single_task(t)))
    if not pending:
        break                                      # nada rodando e nada pronto = fim
    done, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
    for d in done:
        d.result()                                 # propaga exceção real, não engole
```

Ganho: assim que **um** agente termina, o próximo entra no slot. É o que faz o grid parecer vivo.

**0.2 — Remover o `type("ErrorResult", ...)`** → retornar `SessionResult(status="failed", error=...)`.

**0.3 — SQLite em WAL.** Com daemon + UI lendo enquanto o scheduler escreve, o modo journal padrão vai gerar `database is locked`:

```python
conn.execute("PRAGMA journal_mode=WAL")
conn.execute("PRAGMA busy_timeout=5000")
conn.execute("PRAGMA synchronous=NORMAL")
```

**0.4 — Migração de schema.** Novas colunas em `tasks` e duas tabelas novas:

```sql
ALTER TABLE tasks ADD COLUMN kind TEXT DEFAULT 'text';   -- 'text' | 'code'
ALTER TABLE tasks ADD COLUMN track TEXT;                 -- trilha/worktree compartilhado
ALTER TABLE tasks ADD COLUMN cwd TEXT;                   -- diretório de execução
ALTER TABLE tasks ADD COLUMN session_id TEXT;            -- id de sessão da CLI (para resume)
ALTER TABLE tasks ADD COLUMN model TEXT;
ALTER TABLE tasks ADD COLUMN tokens_in INTEGER DEFAULT 0;
ALTER TABLE tasks ADD COLUMN tokens_out INTEGER DEFAULT 0;
ALTER TABLE tasks ADD COLUMN cache_read INTEGER DEFAULT 0;
ALTER TABLE tasks ADD COLUMN cache_write INTEGER DEFAULT 0;
ALTER TABLE tasks ADD COLUMN cost_usd REAL DEFAULT 0;
ALTER TABLE tasks ADD COLUMN started_at TIMESTAMP;
ALTER TABLE tasks ADD COLUMN finished_at TIMESTAMP;

CREATE TABLE runs (
    run_id TEXT PRIMARY KEY, demand TEXT, status TEXT,
    repo_path TEXT, base_ref TEXT, created_at TIMESTAMP, updated_at TIMESTAMP
);

CREATE TABLE events (            -- append-only; é o que permite replay na UI
    run_id TEXT, seq INTEGER, ts TIMESTAMP, task_id TEXT,
    type TEXT, payload TEXT,
    PRIMARY KEY (run_id, seq)
);
```

`seq` é monotônico por run. É o que permite a UI reconectar com `?from_seq=N` e não perder nada.

Novos status terminais a acomodar: `cancelled`, `conflict`.

---

## Fase 1 — Streaming (~2 dias)

**1.1 — Contrato de evento normalizado.** Novo `core/events.py`. Claude e Gemini emitem shapes diferentes; a UI nunca deve ver essa diferença:

```python
@dataclass(frozen=True)
class SessionEvent:
    type: Literal["init", "text", "thinking", "tool_use", "tool_result",
                  "usage", "rate_limit", "result", "error", "log"]
    task_id: str
    ts: str
    data: dict                 # payload já normalizado
    raw: dict | None = None    # evento original, para debug
```

**1.2 — `BaseSession.execute_stream()`** como async generator, e `execute()` reescrito como um *drain* dele:

```python
async def execute(self, ...) -> SessionResult:
    out, err, status = [], None, "failed"
    async for ev in self.execute_stream(...):
        if ev.type == "text":     out.append(ev.data["text"])
        elif ev.type == "result": status = ev.data["status"]
        elif ev.type == "error":  err = ev.data["message"]
    return SessionResult(status=status, output="".join(out), error=err)
```

Isso mantém `tests/test_smoke.py` e o `cli.py` atual funcionando sem alteração — a migração é aditiva, não quebra nada.

**1.3 — Leitura NDJSON.** Três armadilhas concretas:

- **Limite de linha.** O `StreamReader` padrão estoura em 64 KiB e levanta `LimitOverrunError`; um `tool_result` com arquivo grande passa disso com facilidade. Abrir o processo com `limit=16 * 1024 * 1024`.
- **stderr em paralelo.** Ler `stdout` e depois `stderr` causa deadlock quando o buffer de stderr enche. Consumir os dois com tasks concorrentes; stderr vira evento `log`.
- **Encoding no Windows.** Forçar `env={**os.environ, "PYTHONIOENCODING": "utf-8"}` e decodificar com `errors="replace"`.

**1.4 — Timeout por ociosidade, não por duração.** Substituir `task_timeout_seconds` por dois parâmetros:

```yaml
execution:
  idle_timeout_seconds: 180     # sem NENHUM evento por 3min = travou
  hard_timeout_seconds: 3600    # teto absoluto de segurança
```

Uma tarefa de 40 minutos que emite eventos continuamente é saudável e não pode ser morta.

**1.5 — Telemetria.** Do evento `result`: gravar `usage.*` e `total_cost_usd` nas colunas novas. Do `rate_limit_event`: propagar `rate_limit_info` como evento **de run** (não de task) → alimenta o gauge de cota da UI e permite ao scheduler **auto-reduzir a concorrência** antes de tomar throttle, em vez de falhar com `[RATE_LIMIT_EXCEEDED]` depois.

**1.6 — Deltas.** Usar `--include-partial-messages` apenas quando o pane estiver em foco. Emitir delta token a token para 6 panes simultâneos é ruído de I/O sem ganho: panes fora de foco recebem só eventos estruturais.

**Critério de aceite:** `python cli.py run "..."` mostra texto aparecendo incrementalmente e imprime tokens/custo por tarefa no sumário final.

---

## Fase 2 — Worktrees (~2 dias)

**2.1 — Trilha, não tarefa.** Um worktree por **trilha** do DAG, não por tarefa. Tarefas encadeadas (`t2 depends_on t1`, ambas `kind: code`) precisam enxergar os arquivos que a anterior escreveu — worktree por tarefa quebraria isso. Regra:

- `kind: "text"` (pesquisa, doc, síntese — o típico do Gemini) → **sem** worktree, roda no repo em modo leitura.
- `kind: "code"` → herda a trilha da primeira dependência `code`; se não houver, abre trilha nova.

Isso exige estender o schema do plano no `planner.py` com `kind` e ajustar o system prompt do planejador para classificar cada tarefa. É a única mudança de contrato do planner.

**2.2 — `core/worktree.py`.**

```python
async def create_track(repo: Path, run_id: str, track: str, base_ref: str) -> Path
async def remove_track(repo: Path, path: Path, keep_branch: bool = True) -> None
async def diff(path: Path, base_ref: str) -> str
async def integrate(repo: Path, branches: list[str]) -> IntegrationReport
```

Comando base: `git worktree add -b geppetto/<run_id>/<track> <path> <base_ref>`.

**Localização:** `<repo>/../.geppetto-worktrees/<run_id>/<track>` — **fora** da árvore do repositório. Worktree aninhado dentro do próprio repo confunde `git status`, ferramentas de watch e o próprio agente.

**Windows:** habilitar `git config --global core.longpaths true` no bootstrap; o caminho `../.geppetto-worktrees/<run>/<track>/node_modules/...` estoura 260 caracteres facilmente. Além disso, `git worktree remove` falha se algum processo ainda tem handle aberto no diretório — sempre encerrar o subprocesso antes de remover, com `--force` como fallback.

**2.3 — Integração.** Ao fim da run, merge **sequencial** das branches em ordem topológica do DAG. Conflito não é erro fatal: marca a task como `conflict`, mantém a branch viva e reporta. Nunca tentar resolver conflito automaticamente nesta fase.

**2.4 — `--permission-mode`.** Um agente sem TTY dentro de um worktree trava em prompt de permissão. Configurável, com default conservador:

```yaml
execution:
  permission_mode: "acceptEdits"   # 'bypassPermissions' só em worktree descartável
```

**Critério de aceite:** dois agentes `kind: code` editam o mesmo arquivo em paralelo, ambos concluem, e a integração reporta o conflito sem corromper o repo original.

---

## Fase 3 — Daemon (~3 dias)

**3.1 — Barramento.** `core/bus.py`: pub/sub in-process com fan-out para N assinantes via `asyncio.Queue(maxsize=...)`. Assinante lento é **descartado**, nunca bloqueia o produtor — uma UI travada não pode travar os agentes.

**3.2 — Persistência de eventos em dois níveis.** Persistir todo `text_delta` no SQLite inviabiliza o banco (dezenas de milhares de linhas por task):

- **SQLite `events`** → só eventos estruturais (`init`, `tool_use`, `result`, `error`, `usage`, mudança de status). É o que a UI usa para reconstruir o estado.
- **`runs/<run_id>/tasks/<task_id>.jsonl`** → stream bruto completo, append-only. É o "scrollback" do pane; a UI lê o tail do arquivo ao abrir o pane.

**3.3 — `daemon.py` (FastAPI + uvicorn).**

```
POST   /runs                          { demand, repo_path } -> { run_id }
GET    /runs                          lista com status agregado  (sidebar de missões)
GET    /runs/{id}                     detalhe + tarefas + totais de token/custo
WS     /runs/{id}/events?from_seq=N   replay a partir de N, depois live
GET    /tasks/{id}/log?tail=2000      scrollback do pane
GET    /tasks/{id}/diff               diff do worktree da trilha
POST   /tasks/{id}/interrupt          cancela o subprocesso
POST   /tasks/{id}/retry              re-executa (com --resume quando houver session_id)
POST   /runs/{id}/integrate           dispara merge das trilhas
GET    /health                        inclui rate_limit_info corrente
```

O `from_seq` é o detalhe que faz a UI ser robusta: fechar o app, reabrir e não perder nada.

**3.4 — Segurança.** Bind em `127.0.0.1` obrigatório. Token gerado em `~/.geppetto/daemon.token`, exigido em `Authorization`. Este daemon executa agentes com permissão de escrita em disco — expor em `0.0.0.0` é entregar execução remota de código.

**3.5 — `cli.py` vira cliente.** `python cli.py run "..."` passa a falar com o daemon (subindo-o se não estiver de pé) e renderiza os eventos com Rich. Preservar `--local` para o modo embutido atual, que é o que os testes usam.

**3.6 — Dependências novas:** `fastapi`, `uvicorn[standard]`, `websockets`, `httpx`; testes com `pytest` + `pytest-asyncio`.

**Critério de aceite:** dois clientes WebSocket na mesma run recebem o mesmo stream; matar e reabrir um deles reconstrói a tela inteira via `from_seq`.

---

## Fase 4 — UI (fora deste escopo, mas o contrato já serve)

- **TUI (Textual)** — dias, não semanas; mesmo stack Python; grid de panes com `RichLog` por task. Caminho para validar a engine rápido.
- **Desktop (Tauri + React + xterm.js)** — panes reais, webview para o preview ao vivo, custo de build maior. É o modelo do produto de referência.

Ambas consomem apenas `WS /runs/{id}/events` + `GET /tasks/{id}/log`. A escolha pode ser adiada até o fim da Fase 3 sem retrabalho.

---

## Ordem de execução e risco

| Fase | Esforço | Risco | Bloqueia |
|---|---|---|---|
| 0 — Saneamento | 0,5 dia | baixo | tudo |
| 1 — Streaming | 2 dias | **médio** — parsing NDJSON, buffers, encoding Windows | 3, 4 |
| 2 — Worktrees | 2 dias | **alto** — paths longos e handles abertos no Windows; merge | integração |
| 3 — Daemon | 3 dias | médio — backpressure e replay | 4 |

Fases 1 e 2 são independentes entre si e podem ser paralelizadas.

**Riscos abertos, a decidir:**

1. **Cota.** 6 panes simultâneos contra assinatura Claude Max vão bater em limite de janela. Mitigação: governor que lê `rate_limit_event` e reduz o semáforo dinamicamente. Subir `max_parallel_tasks` de 2 para 4 só **depois** que o governor existir.
2. **`agy` não tem worktree nativo** e o suporte a `cwd` arbitrário precisa ser validado — testar antes de fechar a Fase 2.
3. **Custo real.** Probe medido nesta máquina: `$0.074` para um prompt trivial de 4 tokens de saída (o peso está em `cache_creation: 14k`). Seis agentes em paralelo custam mais do que a intuição sugere — a telemetria da Fase 1 é o que torna isso visível antes de virar surpresa.
