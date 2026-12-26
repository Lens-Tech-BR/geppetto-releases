---
name: geppetto-orchestration
description: Contrato de orquestração do Geppetto entre orquestrador e agentes. Use para entender o fluxo de prompts, hooks HTTP, servidor MCP do helper concorrente, resolução de effort, ciclo de vida dos agentes e integração de novos adaptadores de CLI.
---

# Contrato de Orquestração do Geppetto

Arquitetura de interação entre o agente orquestrador e os agentes no Geppetto Desktop e CLI.

## 1. Localização dos Prompts e Textos Centrais

Todos os textos do papel de orquestrador estão centralizados em `geppetto_app/prompts.py`, que usa exclusivamente a biblioteca padrão do Python para que o `geppetto-helper.exe` possa importá-lo rapidamente:

- **`ORCHESTRATOR_ROLE`**: Papel completo do orquestrador como arquiteto e engenheiro de prompt. Define a regra de que toda tarefa de implementação (código, testes, build, documentação) deve ser delegada via `spawn_agents`.
- **`HOW_TO_CHOOSE`**: Passos para pontuar a demanda (`complexity`), usar `choices` (1ª, 2ª e 3ª opção) e selecionar o agente ideal a partir das métricas expostas por `list_executors` (`task_type`, `difficulty`, `context_k`, `strengths`, `avoid_for`, `power`, `cost`, `speed`, `shell`, `history`, `failed_here`).
- **`INSTRUCTIONS`**: Instruções do servidor MCP expostas na inicialização do protocolo.
- **`CLAUDE_ADDENDUM`**: Instruções específicas para Claude Code (carregamento com ToolSearch, desativação de ferramentas nativas e aviso de bloqueio de edição).
- **`REMINDER_ON_PROMPT`**, **`REMINDER_AFTER_ANSWER`**, **`DENY_EDIT`**: Mensagens de reforço e resposta dos hooks HTTP. **`DENY_PERMISSION`** / **`DENIED_NOTE`**: o que o agente lê quando uma permissão é negada.

### O Limite de 4096 Caracteres das Instructions MCP
O Claude Code trunca silenciosamente o campo `instructions` do MCP em 4096 caracteres. Por isso:
- O texto `INSTRUCTIONS` deve permanecer estritamente abaixo de 4000 caracteres (atualmente ~3200 caracteres na v0.8.4).
- Os critérios detalhados de escolha do agente foram movidos para o campo `how_to_choose` retornado pela ferramenta `list_executors`.
- O teste protetor em `tests/test_executor_choice.py` garante essa barreira:
  ```python
  assert len(helper.INSTRUCTIONS) <= 4000
  ```

## 2. Injeção do Papel por Tipo de CLI

O método de entrega do papel de orquestrador varia conforme a capacidade do CLI (`geppetto_app/launch.py`):

1. **Claude Code (`claude`)**:
   - **Prompt de sistema**: Injetado via `--append-system-prompt="<ORCHESTRATOR_ROLE + CLAUDE_ADDENDUM>"`. Se for executado via shim `.cmd`/`.bat` (onde quebras de linha causam falhas no `cmd.exe`), o app grava `<session_dir>/role.md` e usa `--append-system-prompt-file=<session_dir>/role.md`.
   - **Desativação de subagentes nativos**: Passa `--disallowedTools=Agent,Task,Workflow`, pois os subagentes oficiais do ambiente são os agentes Geppetto abertos nos painéis.
   - **Permissão de ferramentas**: Passa `--allowedTools=mcp__geppetto`.
   - **MCP por sessão**: Configurado via `--mcp-config=<session_dir>/mcp.json`.
2. **CLIs Genéricos (Codex, Cursor, etc.)**:
   - Recebem o papel como a primeira mensagem interativa via `manager._orchestrator_briefing()`, com a instrução de responder apenas "Pronto." e aguardar a solicitação do usuário.
3. **Antigravity CLI (`agy`)**:
   - Como o `agy` não suporta MCP configurado por flag de sessão, o app registra o helper globalmente via `launch.ensure_global_mcp()` executando `agy mcp add`. O helper filtra internamente a exposição das ferramentas verificando `GEPPETTO_ROLE == "orchestrator"`.

## 3. Hooks HTTP Locais do Claude Code

Configurados por agente em `<session_dir>/settings.json` apontando para `http://127.0.0.1:<porta>/hook/<agent_id>/<event>` (`geppetto_app/launch.py` e `manager.py`):

| Hook | Matcher | Destinatário | Ação e Resposta do Servidor |
|---|---|---|---|
| `SessionStart` | — | Todos | Notifica início do CLI. Aciona `agent.ready.set()` e muda status para `idle`. |
| `UserPromptSubmit` | — | Todos | Notifica envio de prompt do usuário. Para o orquestrador, responde com `{"additionalContext": REMINDER_ON_PROMPT}`. |
| `Stop` | — | Todos | Notifica fim do turno. Extrai `last_assistant_message` do payload (resultado da tarefa), muda status para `idle`. |
| `Notification` | — | Todos | Dispara quando o Claude Code requer atenção. Tipos como `permission_prompt`, `elicitation_dialog` e `agent_needs_input` ativam `attention` (`question = message`) e notificam o usuário nativamente se a janela estiver fora de foco. Limpo em `Stop`, `SessionStart` e `UserPromptSubmit`. |
| `PreToolUse` | `Edit\|Write\|MultiEdit\|NotebookEdit` | Orquestrador | Intercepta tentativa de alteração de arquivo. Se o arquivo estiver dentro da pasta do projeto (`_inside`), retorna `{"permissionDecision": "deny", "permissionDecisionReason": DENY_EDIT}`. Permite edições fora da pasta raiz (ex.: rascunhos, planos). |
| `PreToolUse` | `AskUserQuestion\|ExitPlanMode` | Orquestrador | Detecta pergunta do orquestrador ao usuário, ativa `attention` e notifica "precisa de você" se a janela estiver fora de foco. Permite a execução da ferramenta. |
| `PostToolUse` | `AskUserQuestion\|ExitPlanMode` | Orquestrador | Dispara após o usuário responder a uma pergunta ou plano. Limpa o alerta de atenção e responde com `{"additionalContext": REMINDER_AFTER_ANSWER}` para reforçar a delegação. |
| `PermissionRequest` | — | Agentes (`role: "executor"`) | Dispara quando o diálogo de permissão apareceria. Responde `{"hookSpecificOutput": {"hookEventName": "PermissionRequest", "decision": {"behavior": "deny", "message": DENY_PERMISSION}}}` e registra a negação em `agent.denied` (`tool`, `detail` truncado). Não vira `needs_user`. |

Agentes e sessões avulsas não recebem `PreToolUse` nem `PostToolUse`; só agentes (`role: "executor"`) recebem `PermissionRequest`. Todos recebem `Notification`.

### Negar e relatar (agentes)
O que o CLI do usuário não libera é negado sem perguntar e relatado; o modo automático e o `permission_mode` não mudam. Claude: hook `PermissionRequest` acima. Outros CLIs: ao disparar `attention` num agente, o app espera a tela assentar, grava o texto da pergunta em `denied` (`source: "screen"`), envia `Provider.deny_keys` (vazio = Esc; agy = Esc) e a mensagem `DENIED_NOTE`. Perguntas de confiança de pasta (`TRUST_PHRASES`) não são negadas: ficam como `needs_user` com `question`. Agentes trabalham apenas na pasta do projeto ou worktree, sem `--add-dir` da pasta de sessão. A pasta de rascunho fica no projeto (`.geppetto/tmp/<agent_id>/`, oculta pelo `.git/info/exclude` e apagada ao fechar o agente). O agy agente recebe `--settings` com `trustedWorkspaces: [cwd]` para não parar na confiança de pasta de worktrees novos (o Claude herda a confiança do repo).

## 4. Servidor MCP do Helper Concorrente

O executável auxiliar `geppetto-helper` (ou `geppetto-helper.exe` no Windows) roda o servidor stdio `geppetto` (`geppetto_app/helper.py`):

- **Ferramentas expostas**:
  - `list_executors`: Consulta perfil, custo, velocidade, contexto, histórico, `choices` e o guia `how_to_choose`.
  - `spawn_agents`: Cria um ou mais subagentes em lote; `complexity` (seis inteiros 0–2) calcula a `difficulty` no servidor.
  - `wait_agents`: Bloqueia aguardando conclusão (`mode="all"` ou `mode="any"`). Retorna antecipadamente caso algum agente aguardado entre no estado `needs_user: true` (parado numa pergunta; `question` traz o texto visível e o orquestrador o descreve no chat, nunca manda o usuário a outro painel). Cada agente traz `denied`; negações não fazem o wait voltar.
  - `list_agents`: Status atual de todos os agentes do workspace.
  - `send_to_agent`: Envia mensagens de acompanhamento ou pedidos de correção para um agente já aberto.
  - `stop_agent`: Encerra o processo de um subagente.
- **Concorrência multi-thread**:
  - Cada chamada `tools/call` roda numa `threading.Thread(daemon=True)`. Chamadas lentas como `wait_agents` não impedem o atendimento imediato de mensagens como `list_agents` ou `stop_agent`.
  - Escrita no `stdout` é serializada sob `threading.Lock()`, garantindo mensagens JSON-RPC atômicas e sem intercalação de bytes.
  - Ao fechar o `stdin`, aguarda até 2s para que chamadas em voo respondam antes de terminar.

### 4.1 Autenticação por Agente (invariantes)
- Cada agente recebe o próprio `GEPPETTO_TOKEN` (`Manager.issue_agent_token` / `agent_for_token` / `revoke_agent_token`; só em memória, nunca em `public()`/`brief()`/`record()`/logs; revogado em kill/close; reabrir gera novo).
- `/mcp/*` só aceita o orquestrador do mesmo workspace; `X-Geppetto-Agent` não autoriza nada. Hooks e statusLine só do próprio agente (`own_agent_only`). Token de agente nunca abre `/api/*` nem `/ws`; `?token=` só no `/ws`.
- `spawn_agents`: máx. 32 agentes por lote, prompt <= 200_000 caracteres, `0 < timeout <= 1800`. `agy`/`cursor` herdam o token pelo env; `register_mcp` nunca leva token. O prompt do agente nunca começa com `-`.
- Testes: `tests/test_sec_agent_tokens.py`, `tests/test_sec_integration_e2e.py`.

## 5. Resolução de Effort por Perfil

O nível de esforço de raciocínio é configurado por perfil e resolvido em `manager.Manager._effort`:

1. **Agente Claude**: Recebe o `effort` do perfil (`settings.py`). Se vazio, adota o `default_effort` do catálogo para aquele modelo (Opus 5.5 = medium, Sonnet 5.5 = high, Haiku = medium, Fable = high). É **sempre explícito** no argv (`--effort=<nível>`) para impedir que preferências globais gravadas interativamente pelo comando `/effort` vazem para os agentes.
2. **Orquestrador Claude**: Usa o `effort` do perfil se preenchido; se vazio, não passa nenhum argumento `--effort` (preserva a escolha do usuário).
3. **Sessões Avulsas e CLIs não-Claude**: Não recebem `--effort`.
4. **Formato no argv**: Sempre com `=` (`--effort=high`), evitando que um argumento solto seja interpretado pelo CLI como prompt.

## 6. Composição do Prompt do Agente (`_compose_prompt`)

Sessões de agentes são independentes e **sem estado acumulado**. O app constrói o prompt completo injetado no agente reunindo:
1. Instrução inicial fixa de contexto ("Você é um agente do Geppetto, numa sessão nova...").
2. Contexto direto de dependências (`depends_on`): inclui os resultados das tarefas das quais ele depende:
   ```
   Contexto de tarefas anteriores das quais esta tarefa depende diretamente:
   --- Resultado de [<dep_id>] <dep.title> ---
   <dep.result>
   ```
3. A instrução da tarefa atual (`agent.prompt`).
4. Indicação de git worktree isolado se `isolate: true` (com a branch correspondente).
5. Regra de permissões: negado automaticamente, sem pedir ao usuário, trabalhar no projeto/worktree e na pasta de rascunho relativa (`.geppetto/tmp/<agent_id>/`) sem acessar nada fora do projeto, listar no resumo o que foi negado.
6. Solicitação de resumo objetivo e critérios de verificação ao concluir.

## 7. Ciclo de Vida e Status do Agente

```
waiting ──deps ok──▶ queued ──slot livre──▶ starting ──1º prompt──▶ running ──Stop──▶ idle
   │                                                                  ▲               │
   └─dep falhou──▶ blocked                                            └─usuário digita┘
(qualquer estado com processo) ──processo saiu──▶ exited | failed      kill ──▶ killed
```

- `waiting`: Aguardando conclusão de dependências.
- `queued`: Dependências concluídas com sucesso; na fila aguardando slot de paralelismo (`max_parallel`).
- `starting`: Processo PTY (ConPTY no Windows ou PTY POSIX no macOS) em inicialização; aguarda hook `SessionStart` ou silêncio da tela.
- `running`: Executando a tarefa.
- `idle`: Turno concluído com resultado disponível. O processo continua aberto no terminal.
- `blocked`: Dependência falhou ou foi bloqueada.
- `failed`: Encerrou com código de erro ou sem emitir resultado.
- `exited`: Processo finalizado com sucesso.
- `killed`: Processo abortado manualmente.

## 8. Detecção de Fim de Turno em CLIs Genéricos

CLIs sem hooks HTTP (`agy`, `gemini`, `codex`, `cursor`):
- O app monitora a inatividade pelo método `_idle_watch()`.
- Após `idle_seconds` sem novos caracteres emitidos no terminal (configurável em `general.idle_seconds`, padrão 15s), com prompt processado e sem alerta de `attention`:
  - O terminal emulado (`pyte.HistoryScreen`) é lido.
  - A função `extract_answer()` em `geppetto_app/screen_text.py` extrai a resposta ignorando cabeçalhos de raciocínio e ferramentas.
  - O status transita para `idle` e o resultado fica disponível.
- Perguntas são detectadas via `ATTENTION_PHRASES`. Em agente, pergunta de permissão é negada pela tela (`deny_keys` + mensagem, registrada em `denied`); pergunta de confiança de pasta (e qualquer pergunta em outros papéis) marca `attention = True` (`needs_user`, com `question`), impedindo falsos encerramentos.

## 9. Como Adicionar um Novo Adaptador de CLI

1. **Preset em `geppetto_app/settings.py`**:
   - Adicionar uma nova instância de `Provider` em `PRESETS` com `id`, `name`, `command`, `adapter` (`claude` ou `generic`), lista padrão de `models`, `args`, `prompt_args`, `dir_args`, `auto_args` e `resume_args`.
2. **Catálogo em `geppetto_app/catalog.py`**:
   - Cadastrar em `CLI_INFO` com as capacidades (`mcp`, `shell`, `turn_end`, `usage`).
   - Adicionar os modelos suportados no dicionário `MODELS`, definindo `family`, `power`, `cost_tier`, `speed`, `context_k`, `strengths` e `avoid_for`.
3. **Identidade Visual em `ui/src/cli.ts`**:
   - Adicionar a variante em `CliKind`, registrar o glifo e cores em `CLI_LOOK`, e tratar o casamento de executável em `cliKind()`.

## 10. Remote Control (`RC`) do Orquestrador Claude

- Switch "RC" no cabeçalho do painel e tag na sessão na barra lateral (`POST /api/agents/{id}/remote-control`).
- Digita `/remote-control` direto no PTY e sincroniza o estado inspecionando o rodapé do terminal pyte (`detect_rc_state`), identificando ativação `/rc` ou desconexão sem conflitar com digitação manual ou autocompletes.
- Ao retomar um orquestrador com RC ativo, relança passando `--remote-control=<slug>`.

## 11. Descoberta e Retomada de Conversas (`agy`)

- Implementado em `geppetto_app/agy.py` via consulta local a `conversation_summaries.db` (`find_conversation`), compatível com Windows, macOS e Linux.
- Garante recuperação precisa do ID de conversa para uso com `--conversation <id>` sem associar acidentalmente conversas de agentes na mesma pasta com a do orquestrador.

## 12. Grafo de Arquitetura (`graphify-out/`)

- O repositório mantém o grafo de conhecimento arquitetural na pasta `graphify-out/`.
- **Intencionalmente versionado no repositório (fora do `.gitignore`)** para acesso imediato de orquestradores, agentes e desenvolvedores humanos após o `git pull`.
- Atualize sempre com `graphify update .` ao introduzir mudanças arquiteturais relevantes.
