---
name: geppetto-telemetry-and-clis
description: Arquitetura de telemetria, coleta de uso/cota e detecção de menus/perguntas dos CLIs locais (Claude Code, Antigravity/agy, Cursor e Codex) no Geppetto Desktop.
---

# Telemetria e Integração com CLIs Locais

Documentação de ponta a ponta de como o Geppetto coleta uso de tokens, janela de contexto, cota de planos e estado de interação nos terminais dos CLIs locais.

## 1. Registry Plugável (`geppetto_app/telemetry.py`)

Toda integração com bancos/logs de CLIs externos segue o protocolo `TelemetryProvider` registrado em `geppetto_app/telemetry.py`:
- `find_conversation(...)`: associa um agente/diretório à conversa local do CLI (respeitando `_norm_dir` para prefixos verbatim `\\?\`, 8.3 e symlinks).
- `read_usage(...)`: retorna tokens, custo/estimativa e ocupação da janela de contexto. Deve aceitar `session_id == ""` e recorrer ao fallback de tela (`parse_screen_usage`) enquanto o `session_id` ainda não foi associado.
- `read_quota(...)`: consulta a cota disponível do provedor sem bloquear o loop principal.
- `tracker_for(...)`: instancia/retorna o rastreador por agente/provedor.

## 2. Como Cada CLI Funciona por Dentro

### Claude Code
- **Mecanismo**: hooks HTTP locais + `statusLine` enviados pelo binário `geppetto-helper` diretamente ao servidor FastAPI do Geppetto.
- **Polling de banco**: não utiliza polling de SQLite; eventos chegam em tempo real via `on_hook`.

### Antigravity (`geppetto_app/agy.py`)
- **Bancos locais**: `conversation_summaries.db` e `conversations/<id>.db` (com metadados em protobuf no campo `gen_metadata`).
- **Cota**: obtida via execução oculta (`geppetto_app/proc.py`) de `agy -p /usage --output-format json`.
- **Variável de sobrescrita**: `GEPPETTO_AGY_DIR`.

### Cursor (`geppetto_app/cursor.py`)
- **Estrutura local**: `chats/<md5>/<id>/meta.json` + `store.db` (protobuf armazenado em `latestRootBlobId`).
- **Descoberta de diretório**: gera variantes MD5 de `cwd` e suporta múltiplas raízes no Windows.
- **WAL ativo no Windows/macOS**: quando `store.db` está sob lock com `.db-wal` ativo, copia `.db` + `.db-wal` (e `.db-shm` se existir) para um `tempfile.TemporaryDirectory()` antes de abrir com `as_uri() + "?mode=ro"` — **nunca** cai direto em `?immutable=1`, pois isso perderia turnos recentes em andamento.
- **Fallback de tela**: `parse_screen_usage` extrai `NNK · NN%` da saída do terminal (inclusive quando `session_id == ""`).
- **Cota**: consultada via `DashboardService`.
- **Variáveis de sobrescrita**: `GEPPETTO_CURSOR_DIR`, `GEPPETTO_CURSOR_AUTH_FILE`.

### Codex (`geppetto_app/codex.py`)
- **Bancos e logs**: suporta qualquer arquivo `state_*.sqlite` dinâmico (também usando cópia em temp dir quando houver WAL ativo) e varredura direta de `sessions/**/*.jsonl` (`session_meta` + `token_count`) — essencial para execuções com `--no-daemon` ou locks SQLite no Windows.
- **Normalização de caminhos**: trata prefixos verbatim emitidos por `std::fs::canonicalize` em Rust (`\\?\UNC\`, `\\?\`, `//?/`, `\??\`), `file:///C:/...` e caminhos 8.3.
- **Fallback de tela**: extrai `NN% context left` / `context used` da saída do terminal.
- **Variável de sobrescrita**: `GEPPETTO_CODEX_DIR` / `CODEX_HOME`.

> **Segurança**: nunca logar nem persistir tokens de `auth.json` ou Keychain.

## 3. Ciclo de Coleta no `Manager` e Renderização na UI

- **Polling periódico**: `Manager._poll_agent_tracker` coleta métricas a cada **3 segundos** para agentes ativos.
- **Coleta final garantida**: disparada também em `_end_turn_by_silence`, `_on_exit` e `close_workspace` para não perder o último turno.
- **Renderização (`ui/src/components/Pane.tsx`)**: exibe porcentagem de contexto, tokens e estimativa `~XXk tok` quando há `context_size` + `context_pct` disponíveis.

## 4. Detecção de Menus Interativos e Perguntas (`screen_input.py`)

- `geppetto_app/screen_input.py` analisa o conteúdo visível do terminal para distinguir:
  - **Menus interativos**: detectados por `_idle_watch` em `MENU_SETTLE` (**~1,5s**) sem encerrar prematuramente o turno do agente. Rodapés fixos como `context left` e `shift+tab to cycle` nunca devem entrar em `_COMPOSER_FOOTERS`.
  - **Negações em agentes (`ATTENTION_PHRASES`)**: agentes permanecem sob política "negar e relatar" (`Agent.denied`), exceto confiança de pasta (`TRUST_PHRASES`), que aciona `needs_user` (`attention_kind: "trust"`).
