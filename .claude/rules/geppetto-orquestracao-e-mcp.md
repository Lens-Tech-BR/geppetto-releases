---
paths:
  - "geppetto_app/prompts.py"
  - "geppetto_app/helper.py"
  - "geppetto_app/launch.py"
  - "geppetto_app/manager.py"
  - "geppetto_app/screen_input.py"
---

# Orquestração e Servidor MCP

- **Limite rígido de `INSTRUCTIONS`**: em `geppetto_app/prompts.py`, `len(INSTRUCTIONS) <= 4000`. O Claude Code trunca silenciosamente em 4096 caracteres. Validado por `tests/test_executor_choice.py`.
- **Token por agente (`GEPPETTO_TOKEN`)**: nunca reintroduza token global nem autorização por `X-Geppetto-Agent`. `/mcp/*` só aceita o orquestrador do mesmo workspace; hooks/statusLine só o próprio agente (`own_agent_only`); token de agente nunca abre `/api/*` nem `/ws`; `register_mcp` nunca leva token. Limites: 32 agentes por lote, prompt <= 200_000 caracteres, `0 < timeout <= 1800`. O prompt do agente nunca começa com `-`. Testes: `tests/test_sec_agent_tokens.py`, `tests/test_sec_integration_e2e.py`.
- **Nunca alterar configs globais do usuário**: proibido editar `~/.claude/settings.json`, `~/.claude.json` ou `~/.gemini/...`. Injeções de Claude Code ocorrem por sessão via `--settings` em `sessions/<agente>/settings.json`.
- **Agentes sem estado**:
  - Montados via `_compose_prompt`: recebem estritamente seu prompt e os resultados de dependências diretas (`depends_on`). Sem vazamento de histórico.
  - Pasta temporária de rascunho sempre relativa ao projeto: `.geppetto/tmp/<agent_id>/` (oculta pelo `.git/info/exclude` e limpa ao encerrar o agente).
- **Negar e relatar vs. Confiança**:
  - Permissões não liberadas em agentes são negadas automaticamente via hook `PermissionRequest` ou `Provider.deny_keys` e registradas em `agent.denied` (`tool`, `detail`). Não abrem diálogo nem travam o wait.
  - Apenas perguntas de confiança de pasta (`TRUST_PHRASES`) viram `needs_user: true` (`attention_kind: "trust"`).
- **Concorrência do Helper MCP (`helper.py`)**:
  - Chamadas de ferramentas rodam em `threading.Thread(daemon=True)`.
  - Serialização estrita de saída no `stdout` com `threading.Lock()`.
