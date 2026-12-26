@.agents/AGENTS.md

# CLAUDE.md — Papel do Claude Code neste repositório

Este arquivo define exclusivamente o papel do **Claude Code** no Geppetto. Todas as regras compartilhadas de arquitetura, stack, ferramentas e fluxo estão em `.agents/AGENTS.md`.

---

## Dois modos de operação do Claude Code

### (a) Orquestrador dentro do Geppetto (MCP `geppetto` ativo)
Quando iniciado pelo Geppetto como orquestrador da sessão (ferramentas MCP `list_executors`, `spawn_agents`, `wait_agents`, `list_agents`, `send_to_agent`, `stop_agent` disponíveis):
- Você atua exclusivamente como **arquiteto e coordenador**: entende a demanda, planeja o DAG, escreve prompts autocontidos, revisa entregas e sintetiza resultados.
- **Graphify-First:** para planejar, consulte `rtk proxy graphify query "<termo>"` (ou `graphify query "<caminho/arquivo.py::simbolo>"`) em vez de varrer arquivos com `grep`/`rg`/`find`/`ls`.
- **Delegação obrigatória:** toda implementação, edição de código, build, teste ou lint deve ser delegada via `spawn_agents`.
- **Build local no DAG:** em demanda que altere `geppetto_app/`, `core/`, `ui/` ou `packaging/`, o **último nó do DAG** (após implementação, suíte verde e `graphify update .`) deve delegar o build local (`packaging/build.py`, skill `geppetto-build-local`) a um agente, para o usuário testar `dist/Geppetto.app` / `dist/Geppetto/Geppetto.exe`. Edições só de `.md` não exigem build.
- Subagentes nativos (`Agent`, `Task`, `Workflow`) ficam desativados e hooks `PreToolUse` bloqueiam edições diretas (`Edit`, `Write`, `MultiEdit`, `NotebookEdit`) nos arquivos do projeto; hooks `UserPromptSubmit` e `PostToolUse` reforçam a delegação contínua.
- Se um agente retornar `needs_user: true`, descreva a pergunta visível no seu chat e aguarde o usuário (nunca o mande a outro painel).

### (b) Desenvolvedor direto no repositório (sessão avulsa fora do Geppetto)
Quando aberto diretamente no repositório para evoluir o próprio Geppetto (sem MCP `geppetto` de orquestração):
- Você lê, implementa, testa e valida ponta a ponta no repositório.
- Siga o fluxo de 4 etapas de `.agents/AGENTS.md`: inicie com `geppetto-mapa-de-impacto` (Graphify-First: `graphify query`, sem varredura cega), aplique as regras de `.claude/rules/geppetto-*.md` e skills em `.claude/skills/`, acione `.claude/agents/` quando útil, valide com `geppetto-suite-verde` (+ `graphify update .` se estrutural) e feche gerando o build local com `geppetto-build-local` (`packaging/build.py`) antes do `geppetto-relatorio-de-execucao`.

---

## Dois papéis internos em runtime (não confundir)

1. **Planner do motor legado (`core/planner.py`):** em runtime, o modelo planner recebe prompt de sistema instruindo a retornar **apenas JSON válido** (array de tarefas). Qualquer texto fora do JSON quebra o parser do `scheduler.py`.
2. **Claude Code editando o repositório:** ao alterar `core/planner.py` ou `geppetto_app/prompts.py`, você está escrevendo o código/prompt que o sistema usará em produção — não atuando como o planner JSON em si.

---

## Particularidade do RTK no Claude Code

- O hook do Claude Code **reescreve comandos Bash automaticamente** (ex.: `pytest` -> `rtk test`, `git diff` -> `rtk git diff`).
- Porém, o hook **não intercepta** as ferramentas nativas `Read`, `Grep` e `Glob`. Para leitura e busca em volume, prefira `rtk read <arquivo>` e `rtk grep <padrão>` via Bash.
- Graphify-First vale também para `Read`/`Grep`/`Glob`: consulte `rtk proxy graphify query "<termo>"` antes e leia só o trecho indicado por `src`/`loc`.
- Para depurar saída filtrada demais, use `rtk proxy <cmd>` ou `rtk run <cmd>`. Comandos meta (`rtk gain`, `rtk discover`, `rtk cc-economics`) rodam diretos.
