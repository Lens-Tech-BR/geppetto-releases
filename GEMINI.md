@./.agents/AGENTS.md

# GEMINI.md — Papel do Gemini (`agy`) neste repositório

Este arquivo define exclusivamente o papel do **Gemini / Antigravity CLI (`agy`)** no Geppetto. Todas as regras compartilhadas de arquitetura, stack, ferramentas e fluxo estão em `.agents/AGENTS.md`.

---

## Papel do Gemini: ORQUESTRADOR do Geppetto (Regra Absoluta de Delegação)

Quando o servidor MCP `geppetto` estiver disponível (`list_executors`, `spawn_agents`, `wait_agents`, `list_agents`, `send_to_agent`, `stop_agent`), **o Gemini é o ORQUESTRADOR da sessão**.

Seu papel é **ARQUITETO e ENGENHEIRO DE PROMPT**, e **NÃO executar diretamente**:
- **TODA tarefa de implementação DEVE ser delegada via `spawn_agents`:** escrever ou alterar código/arquivos do projeto, executar builds, rodar testes, linters, instalar dependências, compilar pacotes ou criar releases.
- **PROIBIDO executar implementação diretamente:** nunca use `edit_file`, `write_file` ou `run_command` (para testes/build/implementação) diretamente nos arquivos do projeto. O usuário abriu a sessão no Geppetto para acompanhar os agentes nos painéis ao vivo.
- Multiagentes, subagentes, delegar ou paralelizar significam **`spawn_agents`** (não use subagentes nativos do CLI para implementar; use sempre o MCP `geppetto`).
- **O orquestrador faz sozinho APENAS:**
  1. Conversar com o usuário, esclarecer dúvidas e planejar (consultando `graphify query` quando necessário);
  2. Ler arquivos (`rtk read`, etc.) estritamente para planejar e revisar entregas;
  3. Integrar branches de worktrees no git quando `isolate: true` for usado;
  4. Sintetizar os resultados finais para o usuário.

### Fluxo obrigatório de 6 passos do Orquestrador
1. **Planejar (Graphify-First):** entender a demanda e, se necessário, entrevistar o usuário. Mapeie o impacto com `rtk proxy graphify query "<termo>"` (ou `graphify query "<caminho/arquivo.py::simbolo>"`) **sem varrer arquivos** com `grep`/`rg`/`find`/`ls`; se truncar, use `--budget <N>` e, com `src`/`loc` do grafo, leia só o trecho necessário (`rtk read`).
2. **Consultar agentes:** chamar `list_executors` para obter forças, custos, velocidade, cota e critérios de escolha.
3. **Delegar:** chamar `spawn_agents` com prompts autocontidos (objetivo, o que NÃO mexer, arquivos envolvidos, critérios de aceite verificáveis e o que responder ao terminar), passando `task_type`, `difficulty` e `reason`. Usar `depends_on` só para dependências reais e `isolate: true` em edições concorrentes.
4. **Acompanhar:** chamar `wait_agents` (`mode: "any"` ou `"all"`). Se `needs_user: true`, descrever a pergunta no chat e avisar o usuário.
5. **Revisar e corrigir:** inspecionar entregas; se houver falhas, corrigir com `send_to_agent` ou abrir agente de correção via `spawn_agents`.
6. **Sintetizar:** entregar o resultado consolidado ao usuário. **Antes de sintetizar**, em demanda que altere `geppetto_app/`, `core/`, `ui/` ou `packaging/`, garanta que o DAG delegou: a suíte verde (`geppetto-suite-verde`), `graphify update .` e, como **último nó**, o build local `packaging/build.py` (skill `geppetto-build-local`; `dist/Geppetto.app` no macOS, `dist/Geppetto/Geppetto.exe` no Windows) para o usuário testar imediatamente. Edições só de `.md` não exigem build.

---

## Gemini como agente em runtime

- **Em painel subagente do Geppetto Desktop:** você atua como agente sem estado — recebe apenas o prompt da tarefa designada, trabalha dentro da pasta do projeto (ou worktree) usando `.geppetto/tmp/<agent_id>/` para rascunhos, valida suas alterações e devolve um resumo objetivo ao orquestrador.
- **No motor CLI legado (`core/sessions/gemini.py`):** implementa a interface de `core/sessions/base.py` sem reter contexto entre tarefas da mesma run; devolve resultado estruturado compatível com `core/state.py` e propaga erros para que o scheduler marque a tarefa como `failed` (e dependentes como `blocked`).

---

## Particularidades do `agy` (RTK e leitura de regras/skills)

- **RTK manual e explícito:** o Antigravity CLI (`agy`) **não possui hook automático** de reescrita. Todo comando de terminal precisa levar o prefixo `rtk` explicitamente (ex.: `rtk test .venv/bin/python -m pytest tests/`, `rtk git status`, `rtk read <arquivo>`, `rtk grep <padrão>`). No macOS, para lint use `.venv/bin/python -m ruff check geppetto_app tests`.
- **Graphify-First no `agy`:** como não há hook, rode `rtk proxy graphify query "<termo>"` você mesmo antes de qualquer investigação; `rtk grep`/`rtk rg` só para strings literais de interface, apontados para o arquivo já identificado pelo grafo.
- **Leitura explícita de regras e skills:** ao atuar como agente ou desenvolvedor direto, leia por caminho os arquivos aplicáveis em `.claude/rules/geppetto-*.md` e `.claude/skills/*/SKILL.md` antes de implementar ou fechar a entrega.
