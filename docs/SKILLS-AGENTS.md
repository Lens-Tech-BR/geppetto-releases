# Skills, Regras e Agentes do Geppetto

Este documento consolida as **skills**, **regras de área**, **subagentes** e a **fonte única de verdade** configuradas no repositório do Geppetto, estabelecendo diretrizes claras de especialização para assistentes de inteligência artificial (Claude Code, Gemini/Antigravity CLI, Codex, Cursor, etc.) e desenvolvedores humanos.

---

## 1. Visão Geral e Fonte Única de Verdade

O projeto organiza seu conhecimento operacional de forma modular:
- **Fonte Única Compartilhada (`.agents/AGENTS.md`):** O documento canônico de arquitetura, limites e invariantes do repositório, importado por `CLAUDE.md`, `GEMINI.md` e referenciado por `codex.md`.
- **Skills de Padrão** (`.claude/skills/<nome>/SKILL.md`): Pacotes de documentação técnica com foco procedural ("como fazer").
- **Skills de Fluxo:** Processos estruturados para guiar o ciclo de vida de uma demanda (início, validação e fechamento).
- **Regras por Área** (`.claude/rules/geppetto-*.md`): Restrições e invariantes automáticos carregados de acordo com os arquivos editados.
- **Subagentes** (`.claude/agents/<nome>.md`): Perfis especializados com papéis definidos, restrições e modelos adequados ("quem faz").

---

## 2. Catálogo de Skills

### 2.1 Skills de Padrão Técnico

| Skill | Localização | O Que Faz e Quando Usar |
|---|---|---|
| **`geppetto-dev`** | [`.claude/skills/geppetto-dev/SKILL.md`](../.claude/skills/geppetto-dev/SKILL.md) | **Ciclo de desenvolvimento.** Use para subir o app pelo código-fonte (`python -m geppetto_app`), rodar testes e linters via RTK (`rtk test .venv/bin/python -m pytest tests/`, `.venv/bin/python -m ruff check geppetto_app tests`), compilar a UI (`npm run build`), empacotar (`build.py` / `install-macos.sh`), inspecionar logs em `~/.geppetto/`, manter o grafo de arquitetura (`graphify-out/` mantido com `graphify update .`), sincronizar os 4 pontos de versão (`geppetto_app/__init__.py`, `geppetto_app/helper.py`, `ui/package.json` e Seção 7 de `SKILL.md`) e executar os fluxos "subir na main = publicar release" e "subir na beta = publicar prerelease" (com `graphify update .` sempre obrigatório). Inclui a subseção de **Build Local Pós-Demanda** (sem `--installer`) vs Release (com `--installer`). |
| **`geppetto-orchestration`** | [`.claude/skills/geppetto-orchestration/SKILL.md`](../.claude/skills/geppetto-orchestration/SKILL.md) | **Contrato orquestrador/agentes.** Use ao lidar com prompts (`geppetto_app/prompts.py`), barreira rígida de 4000 caracteres das `INSTRUCTIONS` MCP (~3200 chars atuais), entrega de papel por CLI, hooks HTTP (`PreToolUse`, `PostToolUse`, `PermissionRequest`), servidor MCP concorrente do helper (com as 6 ferramentas: `list_executors`, `spawn_agents`, `wait_agents`, `list_agents`, `send_to_agent`, `stop_agent`), Remote Control (`RC`), cálculo de `--effort`, sessões sem estado e recuperação de conversas `agy`. |
| **`geppetto-ui`** | [`.claude/skills/geppetto-ui/SKILL.md`](../.claude/skills/geppetto-ui/SKILL.md) | **Convenções de interface.** Use ao editar componentes em `ui/`, tokens CSS em `styles.css`, identidade visual por CLI em `ui/src/cli.ts`, tema neutro do xterm.js em `TerminalView.tsx`, rodapé de status em `Pane.tsx`, comunicação via WebSocket em `store.ts`, Escritório 2D Pixel Art Futurista no Palco (`Stage.tsx` + `office/`), tela dedicada de licença na abertura (`LicenseGate` e `LicensePanel.tsx`), banner de update assinado (`UpdateBanner.tsx`) e controle de zoom (`zoom.ts`, `ZoomToast.tsx`, `breakpoints.ts`). |
| **`geppetto-telemetry-and-clis`** | [`.claude/skills/geppetto-telemetry-and-clis/SKILL.md`](../.claude/skills/geppetto-telemetry-and-clis/SKILL.md) | **Telemetria e CLIs locais.** Use ao integrar telemetria, cotas, uso de contexto no rodapé, SQLite WAL multiplataforma e detecção de menus/perguntas por tela nos CLIs (`claude`, `agy`, `cursor`, `codex`, `gemini`). |

### 2.2 Skills de Fluxo por Demanda

| Skill de Fluxo | Finalidade e Momento de Execução |
|---|---|
| **`geppetto-mapa-de-impacto`** | **Início de demanda (Graphify-First).** Executada antes de alterar qualquer código. Busca **primeiro** no `graphify query` (proibida a varredura cega com `grep`/`rg`/`find`/`ls`) para identificar módulos dependentes e chamadas cruzadas, e lê só o trecho indicado por `src`/`loc` via RTK. |
| **`geppetto-suite-verde`** | **Validação intermediária e final.** Roda a suíte de testes de forma orientada ao impacto da demanda: testes Python específicos via `rtk test pytest`, checagem de tipos/linting com ruff, testes Node de interface/escritório (`node --test ui/tests/office.test.mjs`) e build do frontend (`npm run build`). Aprovada em demanda de código, o passo seguinte é `geppetto-build-local`. |
| **`geppetto-build-local`** | [`.claude/skills/geppetto-build-local/SKILL.md`](../.claude/skills/geppetto-build-local/SKILL.md) — **Build local obrigatório ao final de toda demanda de código.** Gera o executável com `packaging/build.py` (`dist/Geppetto.app` no macOS / `dist/Geppetto/Geppetto.exe` no Windows) para teste imediato do usuário; no modo Orquestrador é o último nó do DAG. |
| **`geppetto-relatorio-de-execucao`** | **Fechamento padronizado de entrega.** Gera a síntese estruturada da entrega para o orquestrador (incluindo o item **Build Local Gerado**: caminho em `dist/` e validação do bundle) e registra nova entrada em `docs/6-progresso.md` contendo data, commit/release, resumo, arquivos alterados e status das verificações. |

---

## 3. Regras por Área (`.claude/rules/`)

As regras fornecem restrições cirúrgicas aplicadas automaticamente a agentes e desenvolvedores conforme os arquivos trabalhados:

| Regra | Arquivo | Escopo e Invariantes |
|---|---|---|
| **RTK e Testes** | `.claude/rules/geppetto-rtk-e-testes.md` | Uso obrigatório do Rust Token Killer (`rtk`) em comandos de terminal ruidosos (`rtk test`, `rtk ruff`, `rtk git`, `rtk read`, etc.). Proíbe comandos diretos que desperdiçam contexto. |
| **Orquestração e MCP** | `.claude/rules/geppetto-orquestracao-e-mcp.md` | Regra de ouro da delegação obrigatória: o orquestrador nunca edita código diretamente. Limite de 4000 caracteres em `INSTRUCTIONS`, protocolo "negar e relatar" e criação de scratch em `.geppetto/tmp/<agent_id>/`. |
| **Processos e Ambiente** | `.claude/rules/geppetto-processos-e-ambiente.md` | Obrigatório usar `geppetto_app/proc.py` (`run_hidden`, `popen_hidden`, `exec_hidden`) para qualquer subprocesso, prevenindo janelas de console piscando no Windows. Proíbe tocar em configs globais dos CLIs do usuário em `~`. |
| **Interface e Palco** | `.claude/rules/geppetto-ui.md` | Desacoplamento entre xterm.js e estado do React via WebSocket direto. Regra `zoom: 1/z` para precisão do mouse, breakpoints calculados via `innerWidth / zoom` e renderização procedural do Escritório 2D. |
| **Versão e Release** | `.claude/rules/geppetto-versao-e-release.md` | Sincronização obrigatória e simultânea dos 4 pontos de versão (`geppetto_app/__init__.py`, `geppetto_app/helper.py`, `ui/package.json`, `.claude/skills/geppetto-dev/SKILL.md`) antes de tags ou releases; `graphify update .` obrigatório em todo deploy/release; publicação via `release.yml` e `Lens-Tech-BR/geppetto-releases`. |
| **Graphify e Fluxo** | `.claude/rules/geppetto-graphify-e-fluxo.md` | Regra global: busca obrigatória via `graphify query` (proibida varredura cega de arquivos), build local pós-demanda e `graphify update .` em deploys. |
| **Telemetria e Multiplataforma** | `.claude/rules/geppetto-telemetria-e-multiplataforma.md` | URIs SQLite (`as_uri()`), leitura de `.db-wal` via cópia temporária no Windows, normalização `_norm_dir` (`\\?\`, 8.3, symlinks) e isolamento de telemetria/cotas. |
| **Sessões, Notificações e Licença** | `.claude/rules/geppetto-sessoes-notificacoes-e-licenca.md` | Snapshot de orquestrador/IA marcado na sessão (`orchestrator_snapshot`), silêncio absoluto em sessão pausada (`close_workspace`), notificações nativas (`osascript`/toast + foco real `window_active`), detecção rápida de menus (`MENU_SETTLE`) e invariantes `GEP1`/`GEPR1`. |

---

## 4. Catálogo de Subagentes

| Subagente | Arquivo | Modelo | Ferramentas | Quando Delegar |
|---|---|---|---|---|
| **`geppetto-backend`** | [`.claude/agents/geppetto-backend.md`](../.claude/agents/geppetto-backend.md) | `sonnet` | Herdadas | Tarefas de implementação e correção no backend Python (`geppetto_app/` e `core/`), ConPTY (Windows) e PTY POSIX (macOS), rotas FastAPI, MCP helper concorrente, gate de licença na abertura, Remote Control, hooks HTTP e testes em `tests/`. |
| **`geppetto-frontend`** | [`.claude/agents/geppetto-frontend.md`](../.claude/agents/geppetto-frontend.md) | `sonnet` | Herdadas | Alterações nos componentes React, terminais xterm.js, grid de painéis, CSS, diálogos de configuração, Escritório 2D Pixel Art Futurista (`Stage.tsx` e `office/`), tela de licença (`LicenseGate`), zoom e build em `ui/`. |
| **`geppetto-reviewer`** | [`.claude/agents/geppetto-reviewer.md`](../.claude/agents/geppetto-reviewer.md) | `sonnet` | `Read, Grep, Glob, Bash` (somente leitura) | Revisão de diffs e PRs contra as regras do projeto: sem dependências externas pesadas, sessões de agentes sem estado acumulado, barreira de 4000 chars das instructions MCP, gate de licença, paridade macOS/Windows e `graphify-out/` versionado fora do `.gitignore`. |
| **`geppetto-release`** | `.claude/agents/geppetto-release.md` (interno) | `sonnet` | Herdadas | Quando o usuário pedir para **"subir na main"**, **"subir na beta"** (prerelease `X.Y.Z-beta.N` só no repositório privado, sem tocar a `main`) ou publicar release: testes, sincronização de versão nos 4 pontos obrigatórios, patch notes em `docs/releases/vX.Y.Z.md`, `graphify update .` obrigatório, tag (aciona `.github/workflows/release.yml`) e, como fallback, instalador local + `gh release create/upload` no repositório privado e, só para estáveis, em `Lens-Tech-BR/geppetto-releases`. Fluxo em `docs/RELEASE.md` (interno). |
| **`geppetto-packager`** | [`.claude/agents/geppetto-packager.md`](../.claude/agents/geppetto-packager.md) | `sonnet` | Herdadas | Build local pós-demanda (`packaging/build.py`), PyInstaller (`geppetto.spec`), validação de bundles macOS/Windows e diagnóstico de artefatos em `dist/`. Delegue a ele o último nó do DAG de toda demanda de código. |

---

## 5. Fluxo Padrão por Demanda

Todo ciclo de desenvolvimento no Geppetto deve seguir estritamente as quatro etapas:

```
┌────────────────────────────────────────────────────────────────────────┐
│                        Fluxo Padrão por Demanda                        │
│                                                                        │
│   1. INÍCIO (Graphify-First)                                           │
│      - Execute a skill `geppetto-mapa-de-impacto`                      │
│      - `graphify query` PRIMEIRO; proibido varrer arquivos às cegas    │
│        (`grep`/`rg`/`find`/`ls`)                                       │
│      - Leia só o trecho indicado por `src`/`loc` via `rtk read`        │
│                                                                        │
│   2. IMPLEMENTAÇÃO (Regras e Especialização)                           │
│      - Consulte a fonte única em `.agents/AGENTS.md`                   │
│      - Respeite as regras da área em `.claude/rules/`                  │
│      - Siga as skills de padrão (`dev`, `orchestration`, `ui`,         │
│        `telemetry-and-clis`)                                           │
│      - Precedência obrigatória: código real > `docs/` > plano          │
│                                                                        │
│   3. VALIDAÇÃO                                                         │
│      - Execute a validação com `geppetto-suite-verde`                  │
│      - `graphify update .` se houve mudança estrutural                 │
│        (sempre em deploy/release)                                      │
│                                                                        │
│   4. BUILD LOCAL + RELATÓRIO                                           │
│      - Demanda de código: `geppetto-build-local`                       │
│        (`packaging/build.py` → `dist/Geppetto.app` /                   │
│        `dist/Geppetto/Geppetto.exe`); agente `geppetto-packager`       │
│      - Orquestrador: build é o último nó do DAG de `spawn_agents`      │
│      - Gere o relatório via `geppetto-relatorio-de-execucao`           │
│      - Registre a entrega no topo de `docs/6-progresso.md`             │
└────────────────────────────────────────────────────────────────────────┘
```

---

## 6. Como Criar uma Nova Skill ou Regra

### 6.1 Criando uma Nova Skill
As skills devem ser criadas dentro de `.claude/skills/<nome>/SKILL.md`:
1. Crie o diretório com nome em kebab-case: `.claude/skills/<nome>/`.
2. Adicione o frontmatter YAML com `name` e `description` concisa (essencial para acionamento pelo modelo).
3. Escreva instruções diretas, acionáveis, com caminhos de arquivos reais e comandos com prefixo `rtk`.

### 6.2 Criando uma Nova Regra de Área
As regras devem ser adicionadas em `.claude/rules/<nome>.md`:
1. Use formato markdown objetivo com cabeçalho indicando o escopo de arquivos aplicável.
2. Defina invariantes proibitivos ("NUNCA faça X") e caminhos recomendados ("SEMPRE use Y").

---

## 7. Como Outros CLIs Aproveitam Este Conteúdo

Todo o ecossistema de documentação do Geppetto é formatado em **GitHub Flavored Markdown (GFM)** puro:
- **Google Gemini / Antigravity CLI (`agy`):** Lê diretamente `.agents/AGENTS.md`, `.claude/skills/*/SKILL.md` e as regras de área para alinhar seu comportamento em sessões de orquestração ou execução.
- **Codex CLI e Cursor Agent:** Carregam sob demanda as diretrizes de `.agents/` e `.claude/` para guiar suas inferências.
- **Desenvolvedores Humanos:** Encontram na documentação uma fonte única e clara sobre padrões de engenharia e regras de negócio do repositório.
