# Arquitetura do Sistema

> **Versão de referência:** v0.9.1+  
> **Status:** Ativo / Estável

---

## 1. Visão Geral da Arquitetura Híbrida

O Geppetto Desktop adota um modelo híbrido local, combinando a robustez de um backend Python de alta performance para gerenciar processos de sistema e sockets com a flexibilidade de uma interface gráfica web moderna.

```
┌────────────────────────────────────────────────────────────────────────┐
│                        Janela Nativa (pywebview)                       │
│    (WKWebView no macOS / WebView2 no Windows — tela em React + Vite)   │
│                                                                        │
│   ┌────────────────────┐  ┌──────────────────┐  ┌──────────────────┐   │
│   │  Terminal xterm.js │  │  Stage (Canvas)  │  │   Config / Modais│   │
│   └─────────┬──────────┘  └────────┬─────────┘  └─────────┬────────┘   │
└─────────────┼──────────────────────┼──────────────────────┼────────────┘
              │                      │                      │
   WebSocket  │             REST API │ (com ui_token)       │
   (/ws)      │             (/api/*) │                      │
              ▼                      ▼                      ▼
┌────────────────────────────────────────────────────────────────────────┐
│                  Backend Local Geppetto (FastAPI / uvicorn)            │
│                  Bind: 127.0.0.1 (porta efêmera atribuída)             │
│                                                                        │
│   ┌───────────────────┐  ┌──────────────────┐  ┌───────────────────┐   │
│   │ Manager (Sessões) │  │ Licensing Engine │  │ Quota / Efficiency│   │
│   └─────────┬─────────┘  └──────────────────┘  └───────────────────┘   │
│             │                                                          │
│   ┌─────────┴─────────┐  ┌──────────────────┐  ┌───────────────────┐   │
│   │ Terminal Drivers  │  │ geppetto_app/proc│  │ Worktree Manager  │   │
│   │ (PTY / ConPTY)    │  │ (Console Oculto) │  │ (.geppetto-work.) │   │
│   └─────────┬─────────┘  └──────────────────┘  └───────────────────┘   │
└─────────────┼──────────────────────────────────────────────────────────┘
              │
              ▼ PTY I/O (Subprocessos reais isolados)
┌────────────────────────────────────────────────────────────────────────┐
│                 CLIs das Inteligências Artificiais                     │
│    Claude Code (claude) │ Antigravity (agy) │ Codex │ Cursor-Agent     │
│       Hooks HTTP e stdio MCP conectados ao backend (GEPPETTO_TOKEN por agente)    │
└────────────────────────────────────────────────────────────────────────┘
```

A comunicação entre a janela gráfica e o backend é estritamente local (`127.0.0.1`), sem conexões com a internet aberta exceto para verificações periódicas de licença e atualizações contra os endpoints oficiais da Lens Tech (`https://api.lenstech.com.br`).

---

## 2. Terminais Reais: PTY POSIX e ConPTY

Diferente de sistemas que executam comandos em modo não-interativo ou redirecionam stdout/stderr como pipes de texto simples, o Geppetto instancia cada IA dentro de um **pseudo-terminal nativo**:

- **macOS / Linux:** Utiliza a biblioteca `ptyprocess`, alocando um descritor de arquivo mestre/escravo POSIX.
- **Windows:** Utiliza a API ConPTY (Console Pseudo-Terminal) do Windows 10/11 através de bindings Ctypes nativos em `geppetto_app/terminal.py` (com fallback ou bibliotecas específicas, sem depender de janelas visíveis de console).

### Benefícios do Terminal Real
1. **Suporte Total a TUIs:** Os CLIs renderizam elementos completos da interface de linha de comando: cores ANSI 24-bit, caixas de diálogo, cursores dinâmicos, spinners e barras de progresso.
2. **Intervenção Manual do Usuário:** Como o canal é bidirecional, o usuário pode clicar em qualquer painel da UI e digitar respostas diretamente para o CLI (ex: responder uma pergunta do Claude ou do Gemini).
3. **Detecção de Estado por Telas:** O backend renderiza a tela virtualmente em memória para inspecionar as últimas linhas visíveis e detectar estados de espera ou perguntas abertas.
4. **Resumo de Atividade por OSC 0/2:** `Manager._on_output` extrai títulos de janela OSC 0/2 (`extract_osc_titles` com buffer curto de até 512 chars para sequências partidas entre chunks) e os sanitiza (`clean_activity`, removendo spinners/braille e descartando títulos genéricos como nome do CLI, `cwd` ou `user@host`, limitado a 80 chars). Mudanças atualizam `Agent.activity` (exposto em `public()`, `brief()` e `record()`) e, quando vindas do orquestrador ativo da sessão, atualizam `Workspace.summary` (`public()`, `record()`, `workspaces.json` e evento WS `workspace`), usado também como título das notificações.

---

## 3. Subprocessos Invisíveis no Windows (`geppetto_app/proc.py`)

No sistema operacional Windows, processos com perfil GUI (como `Geppetto.exe`) que invocam subprocessos de console convencionais geram o efeito indesejado de "janelas pretas piscando" na tela a cada comando disparado.

Para impedir isso com garantia estrutural, **todo e qualquer subprocesso** executado no Geppetto passa obrigatoriamente pelas funções utilitárias de `geppetto_app/proc.py`:

- **Funções:** `run_hidden`, `popen_hidden`, `exec_hidden` e `shim_argv`.
- **Mecanismos Windows Aplicados:**
  - `creationflags |= CREATE_NO_WINDOW (0x08000000)`: instrui o subsistema Win32 a alocar um console sem janela associada. Processos filhos herdados (como shells e executáveis chamados por wrappers `.cmd`) herdam esse console oculto.
  - `startupinfo` com `dwFlags |= STARTF_USESHOWWINDOW (0x00000001)` e `wShowWindow = SW_HIDE (0)`: garante que mesmo que o executável filho tente forçar exibição de janela, o Win32 a mantenha oculta.
  - `shim_argv`: trata a linha de comando ao disparar scripts `.cmd` ou `.bat` instalados pelo Node/npm, evitando quebras na resolução de argumentos com espaços.
- **Invariante Verificado em Testes:** A suíte de testes do projeto conta com `tests/test_hidden_subprocess.py`, que analisa estaticamente as chamadas de código para garantir que nenhuma chamada direta a `subprocess.Popen`, `subprocess.run` ou `os.system` seja feita sem passar por `proc.py`.

---

## 4. Persistência Local em `~/.geppetto/`

O Geppetto mantém todos os seus dados de estado, configuração e histórico dentro do diretório do usuário em `~/.geppetto/` (ou `%USERPROFILE%\.geppetto\` no Windows). O design deliberado exclui dependências externas como Redis, Postgres ou serviços na nuvem:

| Arquivo | Formato | Finalidade |
|---|---|---|
| **`app.json`** | JSON | Configurações gerais da aplicação: CLIs de IAs instalados, perfis de orquestradores e agentes, preferências de automação, configurações do Palco 2D e limites gerais. |
| **`workspaces.json`** | JSON | Lista de workspaces ativos e abertos recentemente, histórico de abas e pastas de trabalho associadas. |
| **`history.sqlite`** | SQLite 3 (WAL) | Histórico de sessões, agentes instanciados, tarefas do DAG, eventos de execução e telemetria temporal. Opera em modo WAL (`Write-Ahead Logging`) com `busy_timeout=5000` para leituras e gravações concorrentes sem bloqueio. |
| **`usage-ledger.json`** | JSON | Livro-razão contábil com histórico detalhado de uso de tokens, chamadas realizadas, cache lido/gravado e cálculo de custos por modelo e sessão. |
| **`license.json`** | JSON | Token de licença comercial assinado (`GEP1`), dados da máquina (`mid`), plano, validade (`exp`), envelope `GEPR1` bruto da última checagem online (`remote_envelope`) e histórico de validações. Gravado com 0600 via `secure_fs`. |

---

## 5. Isolamento Concorrente com Git Worktrees

Quando múltiplos agentes recebem tarefas simultâneas de alteração de código, a edição direta na mesma pasta de trabalho causaria colisões e conflitos imediatos. Para resolver isso:

1. **Parâmetro `isolate: true`:**
   Ao disparar tarefas via `spawn_agents` com `isolate: true`, o Geppetto cria um `git worktree` dedicado em:
   ```
   <repo>/.geppetto/worktrees/<workspace-id>/<agent-id>/
   ```
   Tudo do Geppetto fica dentro do projeto, em `.geppetto/` (rascunhos em `.geppetto/tmp/` e worktrees em `.geppetto/worktrees/`). O caminho é passado explicitamente pelo `manager._launch` e não depende de `config.yaml` do projeto do usuário.
2. **Oculto ao Git do Projeto:**
   Antes de criar o worktree, o app grava `/.geppetto/` em `<git-common-dir>/info/exclude` (`geppetto_app/scratch.py::ensure_git_exclude`), sem tocar no `.gitignore` do usuário. Assim o `git status` do repositório principal não lista a pasta. Ferramentas de watch (`nodemon`, `vite`, `webpack`) e linters do projeto também não devem varrer os worktrees: o `ruff.toml` e o `.graphifyignore` do próprio repo excluem `.geppetto/`, e o pytest já ignora pastas que começam com `.`.
3. **Compatibilidade com CLIs:**
   No caso do Antigravity CLI (`agy`), a chamada é configurada com `cwd=<worktree_path>` e o parâmetro explícito `--add-dir <worktree_path>` para garantir o reconhecimento pleno do workspace.
4. **Ciclo de Vida e Integração:**
   Ao término da tarefa, as alterações na trilha isolada são commitadas. O orquestrador então revisa as entregas e mescla as branches no branch principal de trabalho em ordem cronológica segura.

---

## 6. Modelo de Segurança Local: Token da UI e Token por Agente

O backend escuta só em `127.0.0.1` e separa duas credenciais por execução:

```
                              ┌────────────────────────┐
                              │    Geppetto Backend    │
                              └───────────┬────────────┘
                  ┌───────────────────────┴───────────────────────┐
                  ▼                                               ▼
         [ Token da UI: ui_token ]                [ Token por agente: GEPPETTO_TOKEN ]
         - Gerado na inicialização                - Um token distinto para cada agente
         - Vai na URL só da primeira carga;         (`Manager.issue_agent_token`)
           a UI o move para sessionStorage        - Só em memória; nunca em `public()`,
           (`geppetto.ui_token`)                    `brief()`, `record()` nem logs
         - Autoriza `/api/*` e `/ws`              - Revogado ao matar/fechar; reabrir gera novo
                                                  - Autoriza só o que é do próprio agente
```

**Token por agente** (`issue_agent_token` / `agent_for_token` / `revoke_agent_token` em `geppetto_app/manager.py`):
- `/mcp/{workspace_id}/*` só aceita o token do **orquestrador do mesmo workspace**; o cabeçalho `X-Geppetto-Agent` não autoriza nada (é só informativo).
- Hooks (`/hook/{agent_id}/{event}`) e `/statusline/{agent_id}` só aceitam o token do **próprio agente** (`own_agent_only` em `server.py`).
- Um token de agente **nunca** abre `/api/*` nem `/ws`; `?token=` só é aceito no `/ws`.
- `agy` e `cursor` herdam o token pelo env do CLI; o registro MCP global (`register_mcp`) nunca leva token.
- Limites de `spawn_agents` validados no servidor: até 32 agentes por lote, `prompt` ≤ 200 000 caracteres, `0 < timeout ≤ 1800` s.

**Consequência:** um agente que inspecione o próprio env vê apenas o seu token, que não permite:
- Ler dados de licenciamento (e-mail, chave ou validade).
- Alterar `/api/settings`.
  - Campos de `General` (`geppetto_app/settings.py`): `executor_close_mode` (`auto`|`review`|`timer`, padrão `review`; substitui `close_completed_clis`, migrado para `auto`), `executor_close_after_seconds` (10..3600, padrão 120), `language` (`""`|`pt-BR`|`en`), `orchestrator_extra_instructions` e `executor_extra_instructions` (strip, máx. 4000), `onboarding_done` (bool, tutorial de primeiros passos concluído/pulado). Detalhes em `docs/3-orquestracao-e-execucao.md` §7.
- Ler `GET /api/prompts/preview`.
- Ler a saída de terminais (`/ws`) nem agir em nome de outro agente.

### 6.1 Endurecimento Web (`create_app` em `server.py`)
- **Host guard:** `Host` só `127.0.0.1`, `localhost` ou `[::1]`; outro valor recebe `421` (anti DNS rebinding). O parâmetro `trusted_hosts` existe só para testes.
- **Cabeçalhos:** `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer` e `X-Frame-Options: DENY` em toda resposta (inclusive nas recusas); `Content-Security-Policy` só quando não há `dev_origin` (Vite em dev).
- **`/ws`:** recusa `Origin` estranho com código de fechamento `4403`.

### 6.2 Arquivos e Logs (`geppetto_app/secure_fs.py`)
- `ensure_private_dir` (0700), `write_private_text` (0600, gravação atômica) e `chmod_private` são a via obrigatória para qualquer arquivo com segredo/estado em `~/.geppetto`.
- A home do app e `sessions/` ficam 0700. `close_workspace` apaga as pastas de sessão do workspace (somente dentro de `sessions_dir()`), e a inicialização remove sessões com mais de 7 dias (`_prune_stale_sessions`).
- `app.log` é rotativo (`RotatingFileHandler`), 0600, e o logger `httpx` fica em `WARNING` (não vaza URLs com token).
- `download_url` de update só é aceito se `https`, porta 443, sem userinfo e em host da allowlist (`geppetto_app/update.py`).

- **Update in-app (`geppetto_app/self_update.py`):** `SelfUpdater` (máquina de estados `idle→downloading→verifying→ready→installing`, ligado a `manager.updater`) baixa e verifica o pacote do update `GEPR1`; as rotas `/api/update*` são de `server.py`. O auxiliar `geppetto-helper apply-update --pid N --staged P --target P [--no-relaunch]` (`helper.py` → `run_apply_update_cli`) troca o bundle macOS depois que o app sai, com rollback e `updates/last.json`; no Windows roda o instalador Inno silencioso fora do Job Object. Detalhes e contratos em `docs/5-licenciamento-e-updates.md` §5.1. O canal (`general.update_channel`, `stable`/`beta`) escolhe a consulta de `update.py`; no macOS a versão completa do app vem da chave `GeppettoVersion` do `Info.plist` (§5.0).

---

### 6.3 Ponte nativa `WindowApi` e seletor de pasta (`geppetto_app/desktop.py`)

**Chamadas nativas pela API local (v0.9.11):** a CSP (`script-src 'self'`, sem `'unsafe-eval'`) bloqueia o `new Function` com que o pywebview monta `window.pywebview.api.*`, então a UI não usa mais a ponte JS. `POST /api/native/pick-folder` (sem corpo) é **assíncrono** (um `fetch` parado cai em ~60 s no WKWebView): responde na hora `{id, error: null}` e roda `manager.pick_folder` em background (`asyncio.create_task` + `asyncio.to_thread`; `busy` liberado no `finally`); ao terminar, emite pelo WS `{type: "pick_folder_result", id, path, error}` (exceção vira `error: "<Tipo>: msg"`). Sem janela nativa responde `{id: null, error: "unavailable"}`; com seletor já aberto, `{id: null, error: "busy"}`. `POST /api/native/open-url` (`{url}` → `{ok}`) segue síncrono. Ambas são rotas protegidas (token da UI) que usam `manager.pick_folder`/`manager.open_url` (registrados em `desktop.main` com `WindowApi.pick_folder`/`open_external_url`). O snapshot traz `native_dialogs: bool`. O `WindowApi`/`js_api` segue por compatibilidade.

`pick_folder` (`WindowApi`) devolve `{"path": str | null, "error": str | null}`: cancelar = `path` e `error` nulos; falha real = `error` preenchido (a UI `NewWorkspaceDialog` então mostra aviso e deixa digitar/colar o caminho, validado por `Manager.create_workspace`). No macOS 26 (Tahoe) o `NSOpenPanel` do pywebview pode não aparecer/abrir atrás da janela: o app é ativado antes (`NSApplication.activate` via `AppHelper.callAfter`) e, se `create_file_dialog` lançar exceção, cai no `osascript` `choose folder` (via `proc.run_hidden`; só `darwin`; rc 1/"User canceled" = cancelado). Diagnóstico em `~/.geppetto/app.log` (linhas `pick_folder:` com versão do macOS/pywebview, exceções e duração). Windows inalterado (sem fallback).

## 7. Núcleo Legado (`core/`, `cli.py`, `daemon.py`)

Além do aplicativo desktop gráfico, o repositório mantém o motor legado de linha de comando:

- **`cli.py` (Typer):** Ponto de entrada CLI para rodar o sistema diretamente no terminal (`python cli.py run "<demanda>"`).
- **`daemon.py` (FastAPI):** Serviço em background que gerenciava a fila de execuções antes da introdução da interface desktop completa.
- **`core/planner.py`:** Módulo que utiliza o modelo orquestrador para decompor demandas em arrays JSON estruturados com dependências.
- **`core/scheduler.py`:** Algoritmo de despacho contínuo do DAG de tarefas com semáforo dinâmico orientado a conclusão (`FIRST_COMPLETED`).
- **`daemon.py` (endurecido):** `/health` mínimo e sem auth; `/status` exige token (arquivo 0600); ids de execução validados (`_run_db_path`) contra path traversal.
- **`core/worktree.py`:** recusa nomes de branch/worktree iniciados por `-` e usa `--` nos comandos git; `helper_shell_command` escapa com `shlex.quote` / `list2cmdline`. Invariante: o prompt do agente nunca começa com `-`.
- **`core/governor.py`:** Controlador dinâmico de taxa e concorrência que monitora os cabeçalhos de rate limit dos CLIs e ajusta os slots de execução para prevenir throttles.


## Relatório para os devs (`bugreport.py`)

`geppetto_app/bugreport.py` monta, redige (`redact`), enfileira e envia o relatório (`POST {API_BASE}/v1/reports`, Bearer
`GEP1`; contrato em `docs/bug-reports-api.md`). Rotas locais (token da UI, nunca token de agente): `POST /api/bugreport/capture`
(`{kind, error}` → `{id, has_screenshot}`), `GET /api/bugreport/{id}/screenshot` (PNG same-origin; a UI o transforma em `blob:`,
sem afrouxar a CSP), `POST /api/bugreport/{id}/send` (`{description, include_log, include_screenshot}` → `{status: "sent"|"queued"}`)
e `DELETE /api/bugreport/{id}`. Rascunhos ficam só em memória; falha de envio (404, rede, 5xx…) grava
`~/.geppetto/reports/<id>/` (0700/0600 via `secure_fs`, máx. 20, 5 tentativas) e `resend_forever` reenvia com licença ativa.
A captura da janela é um callable `manager.capture_window(max_width) -> PNG | None` registrado por `desktop.py`
(`make_window_capturer`): macOS `WKWebView.takeSnapshotWithConfiguration_completionHandler_` na thread principal; Windows
`CoreWebView2.CapturePreviewAsync`; sem webview nativo o relatório segue sem imagem.
