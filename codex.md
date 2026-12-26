# codex.md — Papel do Codex neste repositório

> **Fonte compartilhada obrigatória:** leia `.agents/AGENTS.md` antes de iniciar qualquer trabalho neste repositório. Lá estão a arquitetura, stack, regras críticas, ferramentas (`graphify`, RTK) e o fluxo padrão.
> O Codex não carrega `.claude/` automaticamente — leia por caminho `.claude/rules/geppetto-*.md` e `.claude/skills/*/SKILL.md` aplicáveis à sua tarefa.

---

## Papel do Codex

### 1. Agente de precisão / Desenvolvedor direto
- Atua com foco em alterações cirúrgicas, depuração rigorosa, contratos de backend/frontend e validação objetiva.
- Leia os arquivos relevantes antes de editar, preserve alterações existentes e mantenha compatibilidade estrita com os contratos do módulo (`geppetto_app/` ou `core/`).
- Inicie mapeando impacto com `graphify query` (`geppetto-mapa-de-impacto`, Graphify-First: sem varredura cega com `grep`/`rg`/`find`/`ls`), siga `.claude/rules/geppetto-*.md`, valide com `geppetto-suite-verde` (+ `graphify update .` se estrutural) e, em demanda que altere `geppetto_app/`, `core/`, `ui/` ou `packaging/`, gere o build local com `geppetto-build-local` (`packaging/build.py`) antes de fechar com `geppetto-relatorio-de-execucao`.
- Em painel de agente do Geppetto, trabalhe sem estado entre tarefas, restrito à pasta do projeto/worktree (rascunhos em `.geppetto/tmp/<agent_id>/`).

### 2. Orquestrador (quando MCP `geppetto` estiver ativo)
- Se o servidor MCP `geppetto` estiver disponível (`list_executors`, `spawn_agents`, `wait_agents`, `list_agents`, `send_to_agent`, `stop_agent`), atue como arquiteto/coordenador: delegue toda implementação, build e testes via `spawn_agents`, acompanhe com `wait_agents`, revise as entregas e sintetize o resultado ao usuário.
- Planeje com `graphify query` (sem varrer arquivos). Em demanda de código, o **último nó do DAG** (após implementação, suíte verde e `graphify update .`) deve delegar o build local (`packaging/build.py`, skill `geppetto-build-local`) a um agente, para o usuário testar o app em `dist/`.

---

## Particularidade do Codex (RTK explícito)

O ambiente do Codex **não reescreve comandos automaticamente**. Prefixe `rtk` manualmente em todo comando que tenha equivalente:
- Testes: `rtk test .venv/bin/python -m pytest tests/`
- Lint: `.venv/bin/python -m ruff check geppetto_app tests` (ou `rtk ruff`)
- Grafo primeiro: `rtk proxy graphify query "<termo>"`; `rtk grep`/`rtk rg` só para strings literais de interface, apontados para o arquivo já identificado pelo grafo.
- Git e leitura em volume: `rtk git status`, `rtk git diff`, `rtk read <arquivo>`, `rtk grep <padrão>`
- Depuração sem filtro: `rtk proxy <cmd>` ou `rtk run <cmd>`; meta: `rtk gain`, `rtk --help`.
