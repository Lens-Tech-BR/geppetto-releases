# AGENTS.md — Fonte Única de Verdade do Geppetto

> **Fonte única compartilhada** importada por `CLAUDE.md` (`@.agents/AGENTS.md`), `GEMINI.md` (`@./.agents/AGENTS.md`) e referenciada por `codex.md`.
> Não replique este conteúdo nos arquivos de papel — cada arquivo de agente contém apenas seu papel específico e particularidades de CLI.

---

## 1. O que é o projeto

O **Geppetto** é um orquestrador de agentes de IA com **aplicativo desktop nativo** (`Geppetto.app` no macOS / `Geppetto.exe` no Windows) e **motor CLI legado** (`core/`, `cli.py`, `daemon.py`).

Um modelo orquestrador decompõe demandas em subtarefas (DAG de dependências) e as distribui entre agentes rodando em terminais reais isolados (PTY POSIX / ConPTY), exibidos via xterm.js com acompanhamento em tempo real e Palco 2D opcional.

Documentação detalhada da arquitetura e entregas:
- `docs/1-visao-geral.md` — visão geral, produto desktop, custo zero por CLIs locais e stack real
- `docs/2-arquitetura.md` — backend `geppetto_app/`, `pywebview`, PTY/ConPTY, `proc.py`, persistência e motor legado `core/`
- `docs/3-orquestracao-e-execucao.md` — protocolo orquestrador/agentes, MCP `helper.py`, hooks, cota e sugestões
- `docs/4-interface-e-escritorio.md` — frontend `ui/`, xterm.js, zoom, temas e Palco Escritório 2D (Habblaud)
- `docs/5-licenciamento-e-updates.md` — licenciamento Ed25519 (`GEP1`), `LicenseGate`, updates (`GEPR1`) e assinatura/release
- `docs/6-progresso.md` — histórico de entregas, marcos e padrão de registro

---

## Terminologia

- **Orquestrador**: a IA que entende a demanda, divide o trabalho, distribui as tarefas, revisa e sintetiza (EN: Orchestrator).
- **Agentes** (EN: Agents): as IAs que executam as tarefas distribuídas pelo Orquestrador, cada uma num terminal próprio. É o termo de produto, usado na UI, na documentação e na fala do orquestrador com o usuário. Não use mais "executor(es)" em texto para usuário nem em documentação.
- **Identificadores internos NÃO mudam** (mudá-los quebraria configurações salvas, sessões e o contrato MCP):
  - as chaves `executors` etc. do `app.json`/settings;
  - `role: "executor"`;
  - as ferramentas MCP `list_executors`/`spawn_agents` e os campos `executor`/`executors`/`failed_here`;
  - os símbolos Python/TS, as chaves i18n, as classes CSS, os valores `data-tour` e os IDs de perfil.

  Na documentação, cite esses nomes literalmente em `código`, por exemplo: "o agente (campo `executor`)".
- **Agentes de apoio** (`.claude/agents/*.md`) são definições de subagentes do Claude Code usados para desenvolver o próprio Geppetto. Não confundir com os Agentes do produto.

---

## 2. Stack real

- **Backend / Core:** Python 3.12+ (Python 3.14 para build), Typer, FastAPI + uvicorn, pywebview (`WKWebView` no macOS, `WebView2` no Windows), `asyncio` para concorrência (não introduzir threads sem justificativa).
- **Persistência:** SQLite (modo WAL) e arquivos JSON locais em `~/.geppetto/` (`app.json`, `workspaces.json`, `history.sqlite`, `license.json`). Nunca introduzir Redis, Postgres, Celery ou infraestrutura externa.
- **Terminais:** PTY POSIX via `ptyprocess` (macOS/Linux) e ConPTY (Windows), sem reintroduzir execução headless como forma de exibição no desktop.
- **Frontend:** React + TypeScript + Vite + xterm.js + arte procedural do Habblaud vendorizada em `ui/src/vendor/habblaud/`.

---

## 3. Onde as coisas estão

| Caminho | Responsabilidade |
|---|---|
| `geppetto_app/` | Backend desktop: servidor FastAPI/WS, `Manager`, terminais, MCP `helper.py`, hooks, catálogo, cota, eficiência, licenciamento, `proc.py` |
| `core/` | Motor CLI legado: `planner.py`, `scheduler.py`, `state.py`, `worktree.py`, `governor.py`, `sessions/` |
| `ui/src/` | Frontend React + TypeScript: store, painéis xterm.js, configurações, `LicenseGate`, `Stage.tsx` / `office/` |
| `tests/` | Suíte Python (`pytest`), incluindo ConPTY/PTY real e invariantes (`test_hidden_subprocess.py`, etc.) |
| `ui/tests/` | Testes Node puros de UI/escritório (`node --test ui/tests/office.test.mjs`) |
| `packaging/` | PyInstaller (`geppetto.spec`), `build.py`, `build_bootloader.py`, assinatura, Inno Setup e DMG |
| `docs/` | Documentação viva (`1..6`), guias (`RELEASE.md`, `SKILLS-AGENTS.md`, `ASSINATURA.md`) e `releases/` |
| `graphify-out/` | Grafo de arquitetura/dependências gerado pelo `graphify` (versionado) |

---

## 4. Regras que o código não conta

1. **Nunca alterar configs globais dos CLIs do usuário:** nunca edite `~/.claude/settings.json`, `~/.claude.json` ou `~/.gemini/antigravity-cli/settings.json`. Configurações de sessão ficam isoladas na pasta da sessão/worktree.
2. **Limite de `INSTRUCTIONS`:** a constante `INSTRUCTIONS` em `geppetto_app/prompts.py` deve ter **<= 4000 caracteres** (garantido para caber no argv/prompt de sistema sem truncamento).
3. **Agentes sem estado e "negar e relatar":** cada agente recebe apenas sua tarefa e dependências. Permissões que o CLI não libera são negadas automaticamente e registradas em `Agent.denied`, **exceto** confiança de pasta (`TRUST_PHRASES`), que vira `needs_user` (`attention_kind: "trust"`) com carência de `general.trust_wait_seconds`.
4. **Todo subprocesso passa por `geppetto_app/proc.py`:** use sempre `run_hidden`, `popen_hidden` ou `exec_hidden` (e `shim_argv` para `.cmd`). Nunca chame `subprocess.run/Popen`, `asyncio.create_subprocess_*` ou `os.system` direto em `geppetto_app/` ou `core/worktree.py` — `tests/test_hidden_subprocess.py` falha em violações.
5. **IDs de perfil são gerados, nunca digitados:** `geppetto_app/settings.py` calcula os IDs via `profile_id_for` / `assign_profile_ids` (`<provider>-<modelo>[-<effort>]`) e mantém `id_aliases` para migração transparente sem quebrar sessões ou orquestradores.
6. **Base aberta, API remota desligada (`geppetto_app/features.py`: `REMOTE_API_ENABLED = False`):** o app abre e funciona sem licença e **nenhuma** requisição sai para `licensing.api_base()`: tudo conta como licenciado (`licensing.OpenLicense`, `required: false` em `GET /api/license`), updates só pelo GitHub (não verificados, nunca obrigatórios) e envio de relatórios desligado. É decisão do dono, numa constante única: não crie override por env nem por `app.json`, não leia nem altere o `license.json` do usuário nesse modo e não apague o código de licença, que segue reversível e testado (fixture `remote_api_enabled`; modo aberto em `tests/test_open_mode.py`). Com `True` volta o licenciamento na abertura: tokens `GEP1` e envelopes `GEPR1` verificados em Ed25519 (`geppetto_app/licensing.py`) e, sem licença ativa, `LicenseGate` bloqueia inicialização/restauração de terminais, orquestradores e Remote Control (`RC`).
7. **Dois gatilhos de publicação, "subir na main" e "subir na beta":** o repositório público `Lens-Tech-BR/geppetto-releases` guarda os instaladores **e o código-fonte** (sem o histórico do privado): em todo "subir na main", antes da tag, publique o fonte com `git archive` num commit por cima da `main` pública, sem force (`docs/RELEASE.md`, "Publicar o código-fonte"; o que fica de fora está em `.gitattributes` com `export-ignore`). Arquivo interno novo entra no `export-ignore` no mesmo commit. **"Subir na main" = publicar release completo:** nunca faça apenas `git push` na `main`. Siga rigorosamente o checklist em `docs/RELEASE.md` e o agente `.claude/agents/geppetto-release.md`. Em **todo** deploy/release, `graphify update .` é **obrigatório e incondicional** antes do `git add`/`git commit` de release (não depende de haver mudanças estruturais). O "subir na main" termina entregando um texto de anúncio para WhatsApp em bloco de código (formato e exemplo em `docs/RELEASE.md`, passo 10; link de download sempre `https://geppetto.lenstech.com.br/download`, nunca o GitHub); nunca na beta.
   **"Subir na beta" = publicar versão de teste (prerelease), SÓ no repositório privado:** versão `X.Y.Z-beta.N` nos 4 pontos obrigatórios (`X.Y.Z` = a PRÓXIMA versão estável; `N` começa em 1 e sobe a cada nova beta da mesma versão), notas `docs/releases/vX.Y.Z-beta.N.md` marcadas como beta, `graphify update .` obrigatório, suíte verde, commit, tag `vX.Y.Z-beta.N` no commit testado e push da tag (e da branch em que ela está). **Nunca** faz merge nem push na `main` e nunca marca "latest". O CI publica a beta como prerelease **apenas** em `Lens-Tech-BR/geppetto-app` (privado): o job `public` do `release.yml` não roda para tags com `-` (e aborta se rodar), então a beta **nunca** vai para `Lens-Tech-BR/geppetto-releases` (de onde usuários e a `geppetto-api` baixam). Para instalar: `gh release download vX.Y.Z-beta.N --repo Lens-Tech-BR/geppetto-app` (exige acesso ao privado) e instalar manualmente; quem testa precisa de acesso ao repositório privado. Betas não chegam pela API nem pelo update dentro do app, e isso é intencional. Aprovada a beta, "subir na main" publica `X.Y.Z` (sem sufixo) com o código aprovado, faz o merge na `main` e segue o checklist de sempre: a beta **nunca** é "promovida" reaproveitando binários (a estável é um build novo com tag própria). Correção durante a beta = nova `-beta.N+1` (versão publicada é imutável). Passo a passo: `docs/RELEASE.md` ("Versões beta / subir na beta").
8. **Graphify-First (proibido varrer às cegas):** antes de investigar qualquer demanda, bug ou módulo, consulte o `graphify` (seção 5) — nunca saia varrendo diretórios e arquivos com `grep`, `rg`, `find`, `ls` ou leituras inteiras.
9. **Build local ao fim de toda demanda de código:** demanda que altere `geppetto_app/`, `core/`, `ui/` ou `packaging/` termina, depois da suíte verde, gerando o build local executável (skill `geppetto-build-local`, seção 6) para o usuário testar imediatamente.
10. **Token por agente (nunca global):** cada agente tem o próprio `GEPPETTO_TOKEN` (`Manager.issue_agent_token`/`agent_for_token`/`revoke_agent_token`, só em memória, nunca em `public()`/`brief()`/`record()`/logs). Nunca reintroduza token global nem autorize por cabeçalho (`X-Geppetto-Agent` é só informativo); `/mcp/*` só aceita o orquestrador do mesmo workspace, hooks/statusLine só o próprio agente e token de agente nunca abre `/api/*` nem `/ws`. Registro MCP global nunca leva token. Detalhes: `docs/2-arquitetura.md` §6.
11. **Arquivos privados via `secure_fs`:** todo arquivo com segredo ou estado em `~/.geppetto` usa `geppetto_app/secure_fs.py` (`ensure_private_dir` 0700, `write_private_text` 0600 atômico, `chmod_private`). Nunca grave segredo com `open`/`write_text` direto.
12. **Host guard e CSP não se afrouxam:** o middleware de `create_app` mantém Host só `127.0.0.1`/`localhost`/`[::1]` (421), cabeçalhos `nosniff`/`no-referrer`/`X-Frame-Options: DENY`, CSP (só sem `dev_origin`) e Origin do `/ws` (4403). `trusted_hosts` existe só para teste. O token da UI não fica na URL (`sessionStorage`).
13. **Licença sem override de revalidação (só com `REMOTE_API_ENABLED = True`, regra 6):** `MAX_OFFLINE_SECONDS` (7 dias) não tem env/config para burlar; o estado remoto vem só do envelope `GEPR1` assinado (`remote_envelope`). Detalhes: `docs/5-licenciamento-e-updates.md` §4.1.
14. **Supply chain:** GitHub Actions sempre fixadas por SHA de 40 dígitos e `permissions` mínimas por job; ao mudar `requirements.txt`, regenere `requirements.lock` (comando em `docs/RELEASE.md`). `tests/test_ci_workflows.py` guarda essas invariantes.
15. **Update in-app só com evento verificado:** `geppetto_app/self_update.py` só instala evento `verified` com SHA-256 igual, hosts permitidos em cada redirecionamento e `codesign`/Authenticode conferidos; a limpeza nunca apaga fora de `~/.geppetto/updates`; o aplicador (`geppetto-helper apply-update` / instalador Inno) roda desanexado e fora do Job Object do app; `packaging/geppetto.iss` mantém `ShouldRelaunch` (`/RELAUNCH=1`). Detalhes: `docs/5-licenciamento-e-updates.md` §5.1.
16. **Versão publicada é imutável:** nunca contorne o `packaging/release_guard.py` nem reintroduza `--clobber` em `gh release upload` (privado ou público); binário diferente para a mesma tag falha o job de propósito. Correção = nova versão (`X.Y.Z+1` ou `-beta.N+1`). Beta = tag `vX.Y.Z-beta.N` → prerelease (`--prerelease --latest=false`) só no repositório privado (o job `public` pula tags com `-`), com a tag igual a `v` + `__version__`; fluxo na regra 7.
17. **Versão completa no macOS = `GeppettoVersion`:** `CFBundleShortVersionString`/`CFBundleVersion` são só numéricas (`metadata.numeric_version`); `self_update.bundle_version` e `build.py::validate_app_bundle` usam `GeppettoVersion`. O `SHA256SUMS*.txt` publicado (`build.py --installer`) lista **só o instalador**. O canal de update (`general.update_channel`: `stable` padrão; `beta` só por edição manual do `app.json`, sem seletor na UI e sem betas no público) exige eco do mesmo `channel` no envelope `GEPR1` e nunca faz downgrade; o canal `stable` ignora qualquer versão com sufixo prerelease, mesmo assinada (`docs/5-licenciamento-e-updates.md` §5.0).
18. **Termo de produto = Agentes; identificadores `executor*` são contrato e não se renomeiam:** o produto, a UI, a documentação e a fala do orquestrador usam "Agentes" para as IAs que executam tarefas. Nomes internos de código, chaves de configuração (`app.json`), `role: "executor"`, ferramentas MCP (`list_executors`), campos (`executor`, `executors`) e símbolos Python/TS mantêm `executor*` intacto por estabilidade de contrato e compatibilidade.

---

## 5. Ferramentas obrigatórias

### Grafo de Arquitetura (`graphify`) — Graphify-First
- **Regra:** antes de investigar qualquer demanda, bug ou módulo, o desenvolvedor ou IA (orquestrador ou agente) **DEVE buscar primeiro no `graphify`** (`rtk proxy graphify query "<termo>"` ou `graphify query "<caminho/arquivo.py::simbolo>"`), **em vez de varrer diretórios e arquivos com `grep`, `rg`, `find`, `ls` ou leituras inteiras** (skill `geppetto-mapa-de-impacto`).
- **Boas práticas:**
  1. Em caso de ambiguidade (ex.: `orchestrator` ou `build`), qualifique com `caminho/arquivo.py::simbolo` ou use o `id` completo retornado pelo próprio `graphify query`.
  2. Se a resposta vier truncada pelo orçamento padrão de 2000 tokens, use `--budget <N>` ou consulte o símbolo específico em vez de recorrer a `grep` global.
  3. Com o `src=<arquivo>` e `loc=L<linha>` devolvidos pelo grafo, leia cirurgicamente apenas o trecho necessário (`rtk read` / intervalo de linhas).
  4. `rtk grep` / `rtk rg` ficam restritos a buscar strings literais de interface/mensagens que não são nós do grafo, e sempre apontados para o arquivo/pasta já identificado pelo `graphify`.
- `graphify-out/` é **intencionalmente versionado fora do `.gitignore`**. Atualize com `graphify update .` ao validar demandas com mudanças estruturais e, **sempre e incondicionalmente, em todo deploy/release ("subir na main" e "subir na beta")** antes do commit.

### RTK — economia de tokens (obrigatório)
Use o Rust Token Killer (`rtk`) em comandos de terminal para filtrar saída ruidosa antes de entrar no contexto:

| Em vez de | Use sempre |
|---|---|
| `pytest tests/` | `rtk test .venv/bin/python -m pytest tests/` |
| `ruff check` | `.venv/bin/python -m ruff check geppetto_app tests` (ou `rtk ruff`) |
| `git status/diff/log` | `rtk git status` · `rtk git diff` · `rtk git log` |
| `cat <arquivo>` em volume | `rtk read <arquivo>` |
| `grep` / `rg` | `rtk grep <padrão> <path>` · `rtk rg` |
| `ls` / `tree` / `find` | `rtk ls` · `rtk tree` · `rtk find` |
| logs ruidosos / JSON | `rtk err <cmd>` · `rtk json <arquivo>` |

Para saída crua de depuração, use `rtk proxy <cmd>` ou `rtk run <cmd>`.

### Skills, Regras e Agentes do Projeto
- **Skills de padrão** (`.claude/skills/*/SKILL.md`): `geppetto-dev` (ciclo backend/build), `geppetto-orchestration` (contrato orquestrador/agentes/MCP), `geppetto-ui` (convenções React/xterm/Palco), `geppetto-telemetry-and-clis` (telemetria, cotas, uso de contexto no rodapé, SQLite WAL multiplataforma e detecção de menus/perguntas por tela nos CLIs `claude`, `agy`, `cursor`, `codex`, `gemini`).
- **Skills de fluxo**: `geppetto-mapa-de-impacto` (início de demanda, Graphify-First), `geppetto-suite-verde` (validação final), `geppetto-build-local` (build local executável obrigatório ao fim de toda demanda de código), `geppetto-relatorio-de-execucao` (fechamento padronizado).
- **Regras por área**: `.claude/rules/geppetto-*.md` (aplicáveis ao editar cada módulo), incluindo `geppetto-graphify-e-fluxo.md` (global: busca via `graphify query`, build local pós-demanda e `graphify update .` em deploys), `geppetto-telemetria-e-multiplataforma.md` (URIs SQLite, `.db-wal`, `_norm_dir`, isolamento de telemetria/cotas) e `geppetto-sessoes-notificacoes-e-licenca.md` (`orchestrator_snapshot`, `close_workspace`, notificações nativas, `MENU_SETTLE`, invariantes `GEP1`/`GEPR1`).
- **Agentes de apoio**: `.claude/agents/geppetto-backend.md`, `geppetto-frontend.md`, `geppetto-reviewer.md`, `geppetto-release.md` e `geppetto-packager.md` (build local pós-demanda, PyInstaller `geppetto.spec`, validação de bundles e diagnóstico de `dist/`). Índice completo em `docs/SKILLS-AGENTS.md`.

---

## 6. Fluxo por demanda e Precedência

Todo ciclo segue **4 etapas**:

1. **Início (Graphify-First):** execute `geppetto-mapa-de-impacto` — `graphify query` primeiro, sem varredura cega de arquivos; depois leitura cirúrgica dos alvos (`src`/`loc` do grafo).
2. **Implementação:** siga as regras de área em `.claude/rules/geppetto-*.md` e as skills de padrão aplicáveis.
3. **Validação:** `geppetto-suite-verde` (pytest, ruff, build UI/node tests conforme impacto) + `graphify update .` quando a demanda tiver mudanças estruturais.
4. **Build local + Relatório:** em demanda que altere `geppetto_app/`, `core/`, `ui/` ou `packaging/`, gere o build local com `geppetto-build-local` (`packaging/build.py`, **sem** `--installer`) e entregue conforme `geppetto-relatorio-de-execucao`.
   - **macOS:** `.venv/bin/python packaging/build.py` → `dist/Geppetto.app` (assinado ad-hoc) + `dist/SHA256SUMS-macos.txt`. Se a sessão roda dentro do `/Applications/Geppetto.app` aberto, **não** sobrescreva `/Applications/Geppetto.app` a quente: entregue `dist/Geppetto.app` e informe o comando de cópia/abertura.
   - **Windows:** `python packaging/build.py` (ou `.venv\Scripts\python packaging/build.py`) → `dist/Geppetto/Geppetto.exe` + `geppetto-helper.exe` + `dist/SHA256SUMS.txt`.
   - **Orquestrador:** como ele não roda builds, o **último nó do DAG** de `spawn_agents` (após implementação e suíte verde) deve delegar o build local a um agente.
   - *Exceção:* perguntas puramente conversacionais ou edições exclusivas de `.md` que não entram no comportamento do binário não exigem recompilar, a menos que o usuário peça.

**Ordem de precedência em caso de conflito:**
**código real > `docs/` > plano**.

---

## 7. Documentação viva

- **`docs/1..5`:** atualize junto com qualquer mudança de fluxo, contrato ou arquitetura.
- **`docs/6-progresso.md`:** atualize ao fechar entregas relevantes.
- **`docs/releases/vX.Y.Z.md`:** crie apenas nos releases; nunca edite notas de releases antigas.
