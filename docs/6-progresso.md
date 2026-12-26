# Progresso e Histórico de Entregas

> **Versão de referência:** v0.9.2+  
> **Status:** Documento vivo mantido a cada entrega relevante

---

## 1. Como Registrar Novas Entregas

Toda entrega relevante (novas funcionalidades, correções estruturais ou publicação de releases) deve registrar uma nova entrada **no topo** da Seção 2 deste documento, seguindo o padrão estruturado abaixo:

```markdown
### YYYY-MM-DD · Commit/Release: `<hash>` ou `vX.Y.Z`
- **Resumo:** Uma ou duas frases explicando o objetivo da entrega e seu benefício direto.
- **Arquivos Principais:** Lista dos arquivos alterados ou criados (`modulo.py`, `Componente.tsx`, etc.).
- **Verificação:** Comandos executados para validação da entrega (testes automatizados, lint e build).
```

---

## 2. Histórico Cronológico Recente de Entregas

### 2026-12-26 · Release v0.10.0: app aberto, código público e 3 escolhas de agente
- **Resumo:** O app abre sem licença e sem a API remota (`features.REMOTE_API_ENABLED = False`), passa a ser MIT e o código-fonte vai para o público `Lens-Tech-BR/geppetto-releases` por `git archive`, sem histórico. Cada demanda é pontuada em seis critérios e recebe 3 escolhas de agente; catálogo com modelos novos; envio de relatórios desligado.
- **Arquivos Principais:** `geppetto_app/{features,licensing,update,catalog,prompts,helper,server}.py`, `LICENSE`, `README.md`, `.gitattributes`, `docs/RELEASE.md`, `docs/releases/v0.10.0.md`.
- **Verificação:** pytest, ruff, lint e build da UI, `node --test`, a mesma suíte no pacote exportado e build local.

### 2026-11-23 · Release v0.9.11: exportar agentes para o Orca
- **Resumo:** Configurações → Papéis ganha "Exportar agentes": grava em `~/Documents/geppetto-export-orca` um guia Markdown, um JSON e uma skill do Claude Code com agentes, orquestradores, forças por tipo de tarefa, a ordem de escolha do `catalog.ranking`, o histórico real e as regras de escolha adaptadas ao `orca orchestration worker-start --agent/--model/--effort`. A UI sugere instalar a skill (comando por plataforma, com botão de copiar) e abre a pasta; funciona também com a licença bloqueada. Inclui as correções ainda não publicadas desde a 0.9.10 (diálogos nativos pela API local, seletor de pasta assíncrono, log e recuo offline da revalidação da licença).
- **Arquivos Principais:** `geppetto_app/agents_export.py`, `geppetto_app/{manager,server}.py`, `ui/src/components/{AgentsExport,dialogs}.tsx`, `ui/src/i18n/{pt-BR,en}.ts`, `ui/src/styles.css`, `tests/test_agents_export.py`, `docs/{3-orquestracao-e-execucao,4-interface-e-escritorio}.md`, `docs/releases/v0.9.11.md`.
- **Verificação:** `tests/test_agents_export.py` (15 passed), suíte Python, ruff, `npm run lint`, `npm run build` e testes Node.

### 2026-11-22 · Terminologia: Executores → Agentes
- **Resumo:** Alinhamento de terminologia de produto: "executores" passa a se chamar "agentes" na UI, nos prompts e na documentação oficial. Identificadores internos (`app.json`, `role: "executor"`, ferramentas MCP `list_executors`/`spawn_agents`, campos `executor`/`executors`, símbolos de código) são mantidos por compatibilidade de contrato.
- **Arquivos Principais:** `.agents/AGENTS.md`, `CLAUDE.md`, `GEMINI.md`, `codex.md`, `README.md`, `docs/*`, `.claude/*`.
- **Verificação:** Inspeção de ocorrências via `rtk grep` e validação de consistência.

### 2026-11-22 · Pacote de melhorias de UX (branch `geppetto/melhorias-ux`)
- **Resumo:** (1) cabeçalho do painel mostra o resumo da atividade no lugar do slug (persistência só quando o resumo muda); (2) tutorial interativo de primeiro uso (`tourProbe.ts`); (3) worktrees em `<projeto>/.geppetto/worktrees`; (4) latência do spawn menor (lote paralelo, composer ocioso, `MCP_TIMEOUT` nos executores Claude); (5) grid de cards (`gridLayout.ts`); (6) seletor de pasta robusto no macOS 26: ativação do app, fallback `osascript` e, se `create_file_dialog` devolver vazio em < 0,4 s (`PICK_FOLDER_FAST_EMPTY_SECONDS`), trata-se como falha silenciosa e usa o fallback (nunca no Windows); (7) "Enviar para os devs" (`bugreport.py`): relatório com captura da janela, fila local e botão no rodapé do painel só quando `failed`; respostas `413`/`422` descartam o relatório na hora (status `rejected`), `401/404/429/5xx`/rede continuam na fila.
- **Arquivos Principais:** `geppetto_app/{desktop,bugreport,manager}.py`, `ui/src/{bugreport.ts,gridLayout.ts,tourProbe.ts}`, `ui/src/components/{Pane,BugReportDialog,dialogs}.tsx`, `docs/bug-reports-api.md`, `tests/{test_desktop_app,test_bugreport}.py`.
- **Verificação:** pytest, ruff, build da UI e testes Node: pytest 1098 passed, 37 skipped; ruff limpo; node 92/92; build UI ok.

### 2026-11-22 · "Reportar problema": botão na StatusBar e anexos de imagem (branch `geppetto/melhorias-ux`)
- **Resumo:** botão "Reportar problema" na StatusBar (também no modo `minimal`) e link no `GuidePanel`, no lugar do ícone da TopBar; o diálogo ganhou textarea maior com contador (obrigatória ≥ 10 no relato manual) e até 3 imagens PNG/JPEG ≤ 5 MB (botão, arrastar, colar). Backend: rotas locais `POST/DELETE /api/bugreport/{id}/attachments[/{aid}]` com corpo cru, magic bytes e remoção de metadados (JPEG APP1/APP13/COM; PNG eXIf/tEXt/iTXt/zTXt/tIME) sem dependência nova; fila persiste os anexos em 0600; multipart ganha partes `attachments` e `meta.attachments` (corpo ≤ 22 MB).
- **Arquivos Principais:** `geppetto_app/{bugreport,server}.py`, `ui/src/{bugreport.ts,bugreportCore.ts,App.tsx,styles.css,i18n/*}`, `ui/src/components/{BugReportDialog,GuidePanel,TopBar}.tsx`, `docs/{bug-reports-api,4-interface-e-escritorio}.md`, `tests/test_bugreport.py`, `ui/tests/bugreport.test.mjs`.
- **Verificação:** `pytest tests/`, `ruff check`, `npm run build`, `node --test ui/tests/*.test.*`, `graphify update .`.

### 2026-11-22 · Texto de anúncio para WhatsApp ao fim de todo "subir na main"
- **Resumo:** novo passo 10 em `docs/RELEASE.md` (formato WhatsApp, conteúdo e exemplo da v0.9.8); referenciado em `AGENTS.md` regra 7, regra de versão/release, agente `geppetto-release` e `geppetto-dev` §8. Link de download sempre `https://geppetto.lenstech.com.br/download` (nunca o GitHub). Nunca em beta.
- **Arquivos Principais:** `docs/RELEASE.md`, `.agents/AGENTS.md`, `.claude/rules/geppetto-versao-e-release.md`, `.claude/agents/geppetto-release.md`, `.claude/skills/geppetto-dev/SKILL.md`.
- **Verificação:** só documentação.

### 2026-11-22 · Banner de update instalável quando o update chega depois da UI
- **Resumo:** o estado de instalação guardado antes do update (`unverified`) sobrepunha o evento verificado. `install_capability(None)` agora dá `(False, None)`, `check_for_updates` reemite `update_progress`, a UI refaz `refreshUpdate()` e `resolveUpdateView` ignora install ocioso sem versão.
- **Arquivos Principais:** `geppetto_app/self_update.py`, `geppetto_app/update.py`, `ui/src/updateFlow.ts`, `ui/src/store.ts`.
- **Verificação:** `tests/test_self_update.py`, `ui/tests/update-flow.test.cjs`, suíte completa.

### 2026-11-22 · Betas só no repositório privado
- **Resumo:** Decisão: tags `vX.Y.Z-beta.N` ficam somente em `Lens-Tech-BR/geppetto-app` (prerelease). O job `public` do `release.yml` não roda para tags com `-` (`if:` + checagem defensiva no passo) e perdeu o ramo `--prerelease`. Seletor "Canal de atualizações" removido da UI (backend `update_channel` e defesa "estável ignora prerelease" mantidos). Regras e docs de "subir na beta" atualizados; lista de pendências da API virou nota de futuro.
- **Arquivos Principais:** `.github/workflows/release.yml`, `tests/test_ci_workflows.py`, `ui/src/components/dialogs.tsx`, `ui/src/i18n/`, `.agents/AGENTS.md`, `docs/RELEASE.md`.
- **Verificação:** `tests/test_ci_workflows.py`, suíte Python, ruff, build da UI e testes Node.

### 2026-11-22 · Canal beta, trava de republicação e fechamento de empacotamento (commits `a352201`, `3b9c47f` + fechamento)
- **Resumo:** `general.update_channel` (`stable`/`beta`) com eco do canal no envelope `GEPR1`, sem downgrade e fallback GitHub do beta (maior versão entre beta e estável); `GeppettoVersion` no `Info.plist` (chaves Apple só `x.y.z`); `release_guard.py` impede republicar a mesma tag com binário diferente (sem `--clobber`); tag `vX.Y.Z-beta.N` vira prerelease; `SHA256SUMS*.txt` com `--installer` lista só o instalador; `verify` do `release.yml` exige tag == `v` + `__version__`. Fechamento: `validate_app_bundle` passou a aceitar versão beta (antes quebrava ao comparar `CFBundleShortVersionString` com a versão completa).
- **Arquivos Principais:** `packaging/{build,metadata,release_guard}.py`, `packaging/geppetto.spec`, `.github/workflows/{release,ci}.yml`, `geppetto_app/{update,self_update,settings,server}.py`, `ui/src/{components/dialogs.tsx,components/UpdateBanner.tsx,updateFlow.ts}`, `tests/{test_release_guard,test_update_channel,test_packaging_macos,test_ci_workflows,test_self_update_packaged}.py`, `docs/{RELEASE,5-licenciamento-e-updates,4-interface-e-escritorio,2-arquitetura}.md`.
- **Verificação:** `pytest tests/` 1033 passed / 37 skipped / 0 failed; ruff limpo; `npm run build` ok; `node --test ui/tests/*.test.*` 75 pass / 0 fail; `tests/test_self_update_packaged.py` 2 passed; build local `dist/Geppetto.app` com `codesign --verify --deep --strict` ok. Build beta real feito numa cópia descartável com `__version__ = "0.9.6-beta.1"` (Info.plist: `GeppettoVersion` 0.9.6-beta.1, `CFBundle*Version` 0.9.6, `validate_app_bundle` ok); o repositório continua em 0.9.5. **Não validado:** workflow real no GitHub (prerelease, guard por digest, checagem tag x versão), Windows (`FileVersion`/Inno com beta) e a `geppetto-api` (canal, eco, prerelease → beta).
- **Gatilho "subir na beta" e defesa no app:** novo gatilho irmão do "subir na main" (versão `X.Y.Z-beta.N`, tag no commit testado, sem merge/push na `main`, sem "latest"; estável depois é build novo) documentado em `.agents/AGENTS.md` (regras 7, 16, 17), `docs/RELEASE.md`, `.claude/rules/geppetto-versao-e-release.md`, `.claude/agents/geppetto-release.md`, `geppetto-dev` §7/§8 e `docs/SKILLS-AGENTS.md`, com o estado atual da `geppetto-api` (ignora prerelease, só `stable`) e o que falta nela. `geppetto_app/update.py`: canal `stable` ignora versão com sufixo prerelease, mesmo assinada (`tests/test_update_channel.py`).

### 2026-11-22 · Update dentro do app (commits `88a4b94`, `959c8a9`, `24ca78f`)
- **Resumo:** O app baixa, verifica (`GEPR1` + SHA-256 + hosts permitidos + `codesign`/Authenticode) e instala o update sozinho: no macOS troca o bundle via `geppetto-helper apply-update` (rollback, `last.json`, aviso no boot); no Windows roda o instalador Inno silencioso fora do Job Object (`/RELAUNCH=1`). UI com download/progresso/instalar e fallback para o link manual (`reason`).
- **Arquivos Principais:** `geppetto_app/self_update.py`, `geppetto_app/{server,helper,desktop,manager,update}.py`, `packaging/geppetto.iss`, `ui/src/{updateFlow.ts,store.ts,types.ts,components/UpdateBanner.tsx}`, `tests/test_self_update.py`, `tests/test_self_update_packaged.py`, `ui/tests/update-flow.test.cjs`, `docs/5-licenciamento-e-updates.md` §5.1.
- **Verificação:** `pytest tests/` 997 passed / 35 skipped / 0 failed (antes do E2E novo); `tests/test_self_update_packaged.py` 2 passed (macOS, `dist/Geppetto.app` v0.9.5 → 99.0.0 reassinado ad-hoc: sucesso e rollback com staged ausente); ruff limpo; `npm run build` ok; `node --test ui/tests/*.test.*` 74 pass / 0 fail; build local com `codesign --verify --deep --strict` ok. **Não validado:** Windows real (instalador silencioso, breakaway, Authenticode, `/RELAUNCH=1`), relançamento real da janela macOS, fluxo completo pela UI e download real do GitHub (CDN/redirecionamentos).

### 2026-11-22 · Branch `security/hardening-2026-11` (endurecimento de segurança, commit `1354fbc`)
- **Resumo:** Auditoria de segurança em 6 frentes: (A) token `GEPPETTO_TOKEN` por agente, `/mcp/*` só do orquestrador do workspace, hooks/statusLine só do próprio agente, limites de `spawn_agents`; (B) `secure_fs` (0700/0600), apagamento e prune de sessões, `app.log` rotativo 0600, allowlist de `download_url`; (C) Host guard (421), cabeçalhos/CSP, Origin do `/ws` (4403), token da UI em `sessionStorage` e aviso de `auto_mode`; (D) CI com actions por SHA, `permissions` mínimas, `requirements.lock` com hashes, `pip-audit`/`npm audit`, `ci.yml` e Dependabot; (E) daemon `/status` autenticado, ids validados, `core/worktree.py` sem nomes iniciados por `-`; (F) revalidação online obrigatória da licença a cada 7 dias (`revalidation_required`, `remote_envelope`). Documentação atualizada em `docs/2`, `3`, `4`, `5`, `RELEASE.md` e nas regras de IA.
- **Arquivos Principais:** `geppetto_app/{manager,server,secure_fs,paths,desktop,update,licensing,launch,history,settings}.py`, `core/{scheduler,worktree}.py`, `daemon.py`, `ui/src/{store.ts,types.ts,components/LicensePanel.tsx,components/dialogs.tsx}`, `.github/{workflows/ci.yml,workflows/release.yml,dependabot.yml}`, `requirements.lock`, `tests/test_sec_*.py`, `tests/test_license_revalidation.py`, `tests/test_ci_workflows.py`, `ui/tests/store-token.test.cjs`.
- **Verificação:** pytest 963 passed / 35 skipped; ruff limpo.

### 2026-11-22 · Release v0.9.5
- **Resumo:** Release `v0.9.5` com nova identidade visual, Ctrl/⌘+Clique em links, interface e prompts em PT/EN com troca ao vivo, tutorial com spotlight, painel "Primeiros passos", fechamento dos executores em 3 modos, instruções personalizadas, catálogo com Terminal-Bench 4.1 e modelos novos, e suíte de testes sem falhas conhecidas de macOS. Versão sincronizada nos 4 pontos obrigatórios; notas em `docs/releases/v0.9.5.md`.
- **Arquivos Principais:** `geppetto_app/__init__.py`, `geppetto_app/helper.py`, `ui/package.json`, `.claude/skills/geppetto-dev/SKILL.md`, `docs/releases/v0.9.5.md`, `docs/RELEASE.md`, `docs/6-progresso.md`.
- **Verificação:** pytest 823 passed / 35 skipped; ruff limpo; `npm run lint`, `npm run build` e `node --test` (67 passed).

### 2026-11-22 · Catálogo: Terminal-Bench 4.1 e modelos novos
- **Resumo:** Terminal-Bench passa de 4.0 para 4.1 (leaderboard de 2026-11-09, mesmas 66 tarefas) com novos valores `terminal` por modelo (Sonnet 64, Haiku 40, Luna 15, Argon/Hydrogen 56, Grok 39, Muse 47) e `gpt-oss-120b` swe_pro 16 (Scale Labs); `swe_pro`/`livebench` não foram reverificados. Entradas novas: Gemini 4 Neon, GPT-6.2 Sol (regex do 6.1 Sol corrigido), Kimi K3.1 Pro e GLM 5.3, com o campo `benchmarks_inherited` marcando SWE-bench Pro/LiveBench herdados. Correções confirmadas nas páginas oficiais: Fable `moderate`, GPT-5.3 Codex $1,75/$14, DeepSeek Flash 1M, GLM 5.2/5.3 $1,40/$4,40 no Cursor, avisos de preço de Carbon/Argon e `AGY_MEASURED` em agy 1.5.14.
- **Arquivos Principais:** `geppetto_app/catalog.py`, `geppetto_app/catalog_i18n.py`, `geppetto_app/efficiency.py`, `ui/src/i18n/{pt-BR,en}.ts`, `docs/3-orquestracao-e-execucao.md`, `tests/test_catalog_2026_11.py`, `tests/test_efficiency.py`.
- **Verificação:** `rtk test .venv/bin/python -m pytest tests/` (823 passed, 35 skipped); `ruff check geppetto_app tests` limpo; `npm run build` e `node --test tests/*.test.mjs tests/*.test.cjs` (67 pass).

### 2026-11-22 · Onboarding, idioma PT/EN, fechamento dos executores e instruções personalizadas
- **Resumo:** Primeira experiência guiada: tutorial passo a passo (`Tour`) que abre automaticamente no máximo uma vez por execução do app, enquanto `onboarding_done` for `false` (concluir ou pular salva `true` e preserva o restante das configurações); painel "Primeiros passos" (`GuidePanel`) acessível pela barra superior; e Configurações reorganizadas. Interface e prompts do orquestrador/executores ganham pt-BR e en, com seletor de idioma e prévia. O antigo `close_completed_clis` vira `executor_close_mode` com três modos (`auto`, `review` como padrão, `timer`). Instruções extras do orquestrador e dos executores (limite de 4000 caracteres na UI, com "Ver núcleo fixo" via `GET /api/prompts/preview`) e dicas condicionais de graphify/rtk nos prompts.
- **Arquivos Principais:** `geppetto_app/prompts.py`, `geppetto_app/settings.py`, `geppetto_app/manager.py`, `geppetto_app/server.py`, `geppetto_app/launch.py`, `ui/src/components/dialogs.tsx`, `ui/src/components/Tour.tsx`, `ui/src/components/tourLayout.ts`, `ui/src/components/GuidePanel.tsx`, `ui/src/guide/content.ts`, `ui/src/i18n/` (`pt-BR.ts`, `en.ts`), `ui/src/App.tsx`, `ui/src/components/TopBar.tsx`, `ui/src/components/WorkspaceView.tsx`, `ui/src/components/Sidebar.tsx`, `ui/src/components/UsageMenu.tsx`, `ui/src/types.ts`, `ui/src/styles.css`, `ui/tests/tour.test.mjs`, `ui/tests/i18n.test.mjs`, `ui/tests/license-loading.test.cjs`, `tests/test_prompts_language_and_close_modes.py`, `tests/test_desktop_app.py`, `docs/4-interface-e-escritorio.md`.
- **Idioma EN no backend (modo `en`):** protocolo do orquestrador e dos executores (instruções e ferramentas MCP), catálogo (rótulos de tipos de tarefa e dificuldades, legenda e descrições), notas de cota, erros de `spawn`, mensagens de licença (`geppetto_app/licensing.py` e rotas de `geppetto_app/server.py`: 401/403/400 e a página "Interface não compilada") e notificações de `geppetto_app/manager.py` (suspensão por licença, sessão restaurada, `[process ended · code N]`) passam a responder em inglês. Os textos em pt-BR não mudam, e a UI segue identificando erros pelo `code` estável (`license.error.*`).
- **Correção de 2 falhas de teste (causa em teste, não em produção):** as correções ficam só em `tests/test_desktop_app.py` e `tests/test_posix_terminal.py`. (1) `test_claude_orchestrator_launch_has_hooks_statusline_and_mcp`: o fixture `fake_claude_on_path` criava `claude.exe` também no POSIX e, como `terminal.fresh_path()` põe o PATH do shell de login na frente, o `claude` real da máquina era resolvido; agora cria `claude` com `+x` no POSIX e faz monkeypatch de `terminal.fresh_path`, ficando hermético. (2) `test_kill_takes_the_grandchild_too`: no macOS `os.killpg(pgid, 0)` devolve `EPERM` (e não `ESRCH`) quando o grupo só tem zumbis; o teste passa a tratar `PermissionError` como grupo morto, como já faz `_signal_group` em produção.
- **Verificação:** `rtk test .venv/bin/python -m pytest tests/` → 802 passed, 35 skipped, 0 failed (incluindo as 2 falhas corrigidas, que também passam isoladas: 2 passed); `.venv/bin/python -m ruff check geppetto_app tests` → All checks passed; `cd ui && npm run lint` → exit 0; `cd ui && npm run build` (tsc -b + vite build) → ok; `cd ui && node --test tests/*.test.mjs tests/*.test.cjs` → 56 pass, 0 fail; `rtk proxy graphify update .` → 4634 nós, 12103 arestas, 205 comunidades; `rtk proxy .venv/bin/python packaging/build.py` → `dist/Geppetto.app` + `dist/SHA256SUMS-macos.txt` (assinatura ad-hoc, não notarizado).

### 2026-11-22 · Ctrl/Cmd+Clique para abrir links e link do portal na ativação
- **Resumo:** `window.open` não funciona no WKWebView/WebView2, então os links dos terminais não abriam. Novo `WindowApi.open_url` (só `http`/`https`/`mailto`; `open`/`xdg-open` via `popen_hidden`, `webbrowser.open` no Windows) e helper `openExternal` na UI; `TerminalView` abre links de texto e OSC 8 apenas com Ctrl/⌘+Clique; `UpdateBanner` usa o mesmo helper. A tela de ativação (`LicenseGate`) e o painel de licença ganham "Abrir portal do cliente" com `PORTAL_URL` (`https://geppetto.lenstech.com.br/painel`).
- **Arquivos Principais:** `geppetto_app/desktop.py`, `ui/src/format.ts`, `ui/src/store.ts`, `ui/src/components/TerminalView.tsx`, `ui/src/components/UpdateBanner.tsx`, `ui/src/components/LicensePanel.tsx`, `ui/src/styles.css`, `tests/test_desktop_app.py`, `docs/4-interface-e-escritorio.md`.
- **Verificação:** `pytest` (testes `open_url`), `ruff`, `node --test ui/tests/office.test.mjs`, `rtk proxy graphify update .`.

### 2026-11-18 · Nova identidade visual e ícones oficiais do Geppetto
- **Resumo:** Logo oficial (G em 4 lâminas + `>_` sobre disco de vidro fumê) aplicada em toda a marca: favicon e marca da UI (componente `BrandMark`, que usa a variante simplificada até 32 px) substituem o antigo "G" em gradiente e o favicon roxo do Vite; `.icns` (10 tamanhos via `iconutil`) e `.ico` (7 frames PNG RGBA) são regerados por `packaging/make_icon.py` (renderização nativa via `WKWebView` no macOS, `cairosvg` como fallback, sem Pillow) a partir de `packaging/logo.svg` / `logo-small.svg`. Testes garantem estrutura dos ícones e que `ui/public/favicon.svg` e `ui/src/assets/logo.svg` são cópias exatas dos SVGs oficiais.
- **Arquivos Principais:** `packaging/logo.svg`, `packaging/logo-small.svg`, `packaging/make_icon.py`, `packaging/geppetto.icns`, `packaging/geppetto.ico`, `ui/public/favicon.svg`, `ui/src/assets/logo.svg`, `ui/src/assets/logo-small.svg`, `ui/src/components/BrandMark.tsx`, `ui/src/components/TopBar.tsx`, `ui/src/components/LicensePanel.tsx`, `ui/src/App.tsx`, `ui/src/styles.css`, `tests/test_packaging_macos.py`, `docs/6-progresso.md`.
- **Verificação:** `.venv/bin/python packaging/make_icon.py`, `rtk test .venv/bin/python -m pytest tests/`, `.venv/bin/python -m ruff check geppetto_app tests packaging`, `node --test ui/tests/office.test.mjs`, `cd ui && npm run lint && npm run build`, `rtk proxy graphify update .`, `rtk proxy .venv/bin/python packaging/build.py`.

### 2026-11-18 · Hotfix responsivo v0.9.4 em Configurações → Papéis
- **Resumo:** Fichas e sugestões de orquestradores/executores passam a se adaptar ao container (`@container settings`) em qualquer largura de janela e nível de zoom (até 175–200%): `.meta-pill` encolhe com reticências (`flex: 0 1 auto; min-width: 0`), `.sug-grid`/`.orch-sug-grid` usam `minmax(min(Npx, 100%), 1fr)` e os botões dos cards quebram linha (`white-space: normal`). `OrchestratorFields` exibe "Fora do catálogo" para modelos genéricos, igual a `ExecutorFields`. Versão mantida em `0.9.4` (tag atualizada).
- **Arquivos Principais:** `ui/src/styles.css`, `ui/src/components/dialogs.tsx`, `ui/src/components/ExecutorSuggestions.tsx`, `docs/releases/v0.9.4.md`, `docs/6-progresso.md`.
- **Verificação:** `cd ui && npm run lint && npm run build`, `node --test ui/tests/office.test.mjs`, `.venv/bin/python -m ruff check geppetto_app tests daemon.py`, `rtk test .venv/bin/python -m pytest tests/`, `rtk proxy graphify update .`.

### 2026-11-18 · Release v0.9.4
- **Resumo:** Release `v0.9.4` consolidando o ciclo: catálogo de modelos nov/2026 com média multi-benchmark, preços por 1M de tokens e sugestões de orquestrador; sessões com snapshot de orquestrador/IA/`effort`; notificações precisas (silêncio ao pausar, menus interativos em ~1,5s, notificação nativa só com janela fora de foco); telemetria de contexto/consumo no rodapé de Cursor e Codex (macOS e Windows); prompts de orquestrador e executores mais assertivos; e governança Graphify-First com build local obrigatório. Versão sincronizada nos 4 pontos obrigatórios e notas completas em `docs/releases/v0.9.4.md`.
- **Arquivos Principais:** `geppetto_app/__init__.py`, `geppetto_app/helper.py`, `ui/package.json`, `.claude/skills/geppetto-dev/SKILL.md`, `docs/releases/v0.9.4.md`, `docs/6-progresso.md`.
- **Verificação:** `cd ui && npm run lint && npm run build`, `node --test ui/tests/office.test.mjs`, `.venv/bin/python -m ruff check geppetto_app tests packaging daemon.py`, `rtk test .venv/bin/python -m pytest tests/`, `rtk proxy graphify update .`.

### 2026-11-18 · Assertividade dos prompts de runtime do Orquestrador e dos Executores
- **Resumo:** Pacote de 7 melhorias nos prompts de runtime (`geppetto_app/prompts.py`, `geppetto_app/manager.py`, `geppetto_app/helper.py`): (1) novo `AGY_ORCHESTRATOR_BRIEFING` enxuto entregue via `-i` ao orquestrador `agy` na abertura (apontando para `mcp/geppetto/instructions.md` sem colidir com `_EXECUTOR_PREVIEW`), cobrindo repositórios sem `GEMINI.md`; (2) bloqueio nominal de subagentes nativos (`Agent`, `Task`, `Workflow`, `invoke_subagent`, `swarm`, `run_workflow`) e de edições diretas via shell (`sed`, `python -c`, `>`); (3) coesão código + testes unitários no mesmo executor (anti-micro-fragmentação) e validação integrada pós-paralelismo/worktree; (4) contrato `Spec-First` entre agentes paralelos, mapa cirúrgico e exigência de não-regressão; (5) revisão real por `git diff`/leitura e critério explícito `send_to_agent` (executor `idle`) vs. `spawn_agents` com `retry_of`; (6) precedência do papel de executor em `_compose_prompt` sobre regras globais de orquestração/build em `CLAUDE.md`/`GEMINI.md`/`AGENTS.md`, mais bloqueio de `AskUserQuestion`/`ask_question`/`ExitPlanMode` e watchers (`--watch`, `tail -f`, `--no-pager`); (7) higiene de commit em worktrees (`isolate: true`, sem `.geppetto/`) e resumo final estruturado em 4 tópicos (`Alterado`, `Contratos/decisões`, `Verificações`, `Negados/pendências`).
- **Arquivos Principais:** `geppetto_app/prompts.py`, `geppetto_app/manager.py`, `geppetto_app/helper.py`, `tests/test_desktop_app.py`, `tests/test_executor_choice.py`, `docs/3-orquestracao-e-execucao.md`, `docs/6-progresso.md`.
- **Verificação:** `rtk test .venv/bin/python -m pytest tests/test_desktop_app.py tests/test_executor_choice.py tests/test_quota_intelligence.py tests/test_cursor_codex_telemetry.py tests/test_session_orchestrator_snapshot.py`, `.venv/bin/python -m ruff check geppetto_app tests`.

### 2026-11-18 · Catálogo de modelos nov/2026, média multi-benchmark, custos por 1M tokens e sugestões de equipe
- **Resumo:** (1) **Catálogo atualizado:** Anthropic 5.5/Fable 5.2, Google Gemini 4 Carbon/Argon/Hydrogen + Flash 3.8, OpenAI GPT-6.2 Astra / 6.1 Sol / 6.1 Terra / 6 Luna e Cursor (Composer 2.5, Grok 4.7, Muse Wonder 1.0, Kimi K3, DeepSeek V4.1 Flash, GLM 5.2) com sufixos compostos `-fast`/`-thinking`/`-extra-high`. (2) **Média multi-benchmark sem viés** (`benchmark_avg` 0–100: Terminal-Bench 4.0 40%, SWE-bench Pro 35%, LiveBench 2.0 25%) e **preços por 1M de tokens** (`price` + `blended_price` agêntico 80/20). (3) **`fit_score`** diferencia força confirmada (`+3`) de estimada (`+2`); **`suggest_orchestrators`** recomenda Custo-benefício e Máxima capacidade para orquestrar. (4) **Integração:** `make_candidate` usa `catalog._lookup_base` (nível real inclusive em `-high-fast`, bônus contado uma única vez). (5) **UI:** preços, nota de Demandas, `OrchestratorSuggestions` e `OrchestratorFields` (`Ideal p/ orquestrar` / `Bom` / `Pouco indicado`).
- **Arquivos Principais:** `geppetto_app/catalog.py`, `geppetto_app/efficiency.py`, `geppetto_app/settings.py`, `geppetto_app/history.py`, `geppetto_app/server.py`, `geppetto_app/prompts.py`, `daemon.py`, `ui/src/types.ts`, `ui/src/format.ts`, `ui/src/components/ExecutorSuggestions.tsx`, `ui/src/components/dialogs.tsx`, `ui/src/styles.css`, `tests/test_executor_choice.py`, `tests/test_efficiency.py`, `tests/test_quota_intelligence.py`, `docs/3-orquestracao-e-execucao.md`, `docs/4-interface-e-escritorio.md`.
- **Verificação:** `rtk test .venv/bin/python -m pytest tests/`, `.venv/bin/python -m ruff check geppetto_app tests daemon.py`, `node --test ui/tests/office.test.mjs`, `cd ui && npm run lint && npm run build`, `rtk proxy graphify update .`, `rtk proxy .venv/bin/python packaging/build.py`.

### 2026-11-18 · Governança, fluxo e empacotamento local (Graphify-First, build local, graphify em releases)
- **Resumo:** (1) **Graphify-First sem varredura cega:** antes de investigar qualquer demanda, consultar `rtk proxy graphify query "<termo>"` em vez de `grep`/`rg`/`find`/`ls`/leituras inteiras; `rtk grep` restrito a strings literais já localizadas pelo grafo. (2) **Build local obrigatório pós-demanda:** o fluxo por demanda passou a 4 etapas (Graphify-First → Implementação → Validação → Build Local + Relatório); demandas que alteram `geppetto_app/`, `core/`, `ui/` ou `packaging/` terminam com `packaging/build.py` (sem `--installer`), e o orquestrador delega isso no último nó do DAG. (3) **`graphify update .` obrigatório e incondicional em todo deploy/release**, sem a exceção de "mudança estrutural" (`docs/RELEASE.md`, `geppetto-release`, rule de versão). (4) **Novos artefatos:** rules `geppetto-graphify-e-fluxo`, `geppetto-telemetria-e-multiplataforma` e `geppetto-sessoes-notificacoes-e-licenca`; skills `geppetto-build-local` e `geppetto-telemetry-and-clis`; subagente `geppetto-packager`; subagentes backend/frontend/reviewer atualizados; índices em `docs/SKILLS-AGENTS.md` e `.agents/AGENTS.md`.
- **Arquivos Principais:** `.agents/AGENTS.md`, `CLAUDE.md`, `GEMINI.md`, `codex.md`, `docs/RELEASE.md`, `docs/SKILLS-AGENTS.md`, `docs/6-progresso.md`, `.claude/rules/geppetto-graphify-e-fluxo.md`, `.claude/rules/geppetto-telemetria-e-multiplataforma.md`, `.claude/rules/geppetto-sessoes-notificacoes-e-licenca.md`, `.claude/rules/geppetto-versao-e-release.md`, `.claude/skills/geppetto-build-local/SKILL.md`, `.claude/skills/geppetto-telemetry-and-clis/SKILL.md`, `.claude/skills/geppetto-dev/SKILL.md`, `.claude/skills/geppetto-mapa-de-impacto/SKILL.md`, `.claude/skills/geppetto-suite-verde/SKILL.md`, `.claude/skills/geppetto-relatorio-de-execucao/SKILL.md`, `.claude/agents/geppetto-packager.md`, `.claude/agents/geppetto-backend.md`, `.claude/agents/geppetto-frontend.md`, `.claude/agents/geppetto-reviewer.md`, `.claude/agents/geppetto-release.md`.
- **Verificação:** `rtk test .venv/bin/python -m pytest tests/test_packaging.py tests/test_packaging_macos.py tests/test_update.py tests/test_hidden_subprocess.py`, `.venv/bin/python -m ruff check geppetto_app tests packaging`, `rtk proxy graphify update .`, `rtk proxy .venv/bin/python packaging/build.py` (`dist/Geppetto.app` + `dist/SHA256SUMS-macos.txt`).

### 2026-11-18 · Notificações pós-pause, menus interativos e telemetria Cursor/Codex
- **Resumo:** (1) Pausar uma sessão não gera mais notificação nem "Demanda concluída" fantasma: hooks e detecções por tela atrasados são descartados quando a sessão está fechada ou o terminal foi desanexado, e a coleta final de usage roda ao pausar. (2) Menus interativos e perguntas (`AskUserQuestion`/`ExitPlanMode`, checkboxes, radios, `Notification` `idle_prompt`/`elicitation_dialog`) são detectados em ~1,5s, também em sessão avulsa; a notificação nativa do macOS usa só `osascript` + bounce do Dock e só dispara com a janela realmente fora de foco (`window_active` via `_is_app_foreground` e eventos `focused`/`blurred`/`minimized`/`restored` do pywebview). (3) Telemetria de uso/contexto no rodapé de agentes Cursor e Codex: Windows (WAL de `store.db`/`state_*.sqlite` copiado para diretório temporário, prefixos `\\?\`, URIs `file:///C:/...`, variantes de cwd), fallback para rollouts `.jsonl` do Codex e para o percentual lido da tela antes do `session_id`; novo `_poll_agent_tracker` (a cada 3 ticks); a UI mostra `~N tok` estimado, tooltip de contexto e avisos `warning`.
- **Arquivos Principais:** `geppetto_app/manager.py`, `geppetto_app/notify.py`, `geppetto_app/desktop.py`, `geppetto_app/launch.py`, `geppetto_app/screen_input.py`, `geppetto_app/agy.py`, `geppetto_app/cursor.py`, `geppetto_app/codex.py`, `ui/src/store.ts`, `ui/src/types.ts`, `ui/src/styles.css`, `ui/src/components/Pane.tsx`, `tests/test_notifications.py`, `tests/test_input_request.py`, `tests/test_cursor_codex_telemetry.py`, `tests/test_desktop_app.py`.
- **Verificação:** `rtk test .venv/bin/python -m pytest tests/`, `.venv/bin/python -m ruff check geppetto_app tests`, `node --test ui/tests/office.test.mjs`, `cd ui && npm run lint && npm run build`.

### 2026-11-17 · Sessão marca o próprio orquestrador (snapshot)
- **Resumo:** Cada sessão nova passa a gravar o perfil de orquestrador e a IA (snapshot) usados ao iniciar, e a retomada (`resume_workspace` / `start_orchestrator`) e a reabertura de agentes usam essa marcação em vez de `settings.orchestrators`/`settings.providers`. Sessões antigas continuam retomando, mesmo após remoção, desativação ou edição posterior de perfis e IAs nas configurações (marcação deduzida do legado em `_backfill_marks`). A UI exibe o rótulo marcado na sessão sem depender dos perfis cadastrados.
- **Arquivos Principais:** `geppetto_app/manager.py`, `geppetto_app/server.py`, `tests/test_session_orchestrator_snapshot.py`, `ui/src/types.ts`, `ui/src/cli.ts`, `ui/src/components/WorkspaceView.tsx`, `ui/src/components/dialogs.tsx`, `docs/6-progresso.md`.
- **Verificação:** `rtk test .venv/bin/python -m pytest tests/`, `.venv/bin/python -m ruff check geppetto_app tests`, `node --test ui/tests/office.test.mjs`, `cd ui && npm run lint && npm run build`.

### 2026-11-17 · Release `v0.9.3`
- **Resumo:** Release `v0.9.3` de validação do fluxo ponta a ponta de publicação pública (`Lens-Tech-BR/geppetto-releases`), fallback de updates (`GITHUB_LATEST` / `GITHUB_RELEASES`) e notificação automática no aplicativo via `/v1/updates/latest`. Sincronização da versão nos 4 pontos obrigatórios e criação de `docs/releases/v0.9.3.md`.
- **Arquivos Principais:** `geppetto_app/__init__.py`, `geppetto_app/helper.py`, `ui/package.json`, `.claude/skills/geppetto-dev/SKILL.md`, `docs/releases/v0.9.3.md`, `docs/6-progresso.md`.
- **Verificação:** `rtk test .venv/bin/python -m pytest tests/`, `.venv/bin/python -m ruff check geppetto_app tests`, `node --test ui/tests/office.test.mjs`, `cd ui && npm run lint && npm run build`.

### 2026-11-16 · Release `v0.9.2`
- **Resumo:** Release v0.9.2 com versão sincronizada nos 4 pontos, notas em `docs/releases/v0.9.2.md` e novo workflow de publicação paralela macOS/Windows. Inclui: Short-polling de licença ajustado para 30 segundos (`RECHECK_INTERVAL`/`RECHECK_POLL = 30`) com telemetria horária (`TELEMETRY_INTERVAL = 3600`), suporte ao status remoto `released` (com reativação automática via `iat` maior e rótulo `"Dispositivo liberado"`), corte de `sleep` no `exp` local em `revalidate_forever()`, notificação urgente na suspensão por perda de licença (`suspend_for_license`) e polling de atualizações a cada 10 minutos (`UPDATE_POLL = 10 * 60`) com deduplicação, notificação nativa do SO e restauração de `update_available` no `snapshot`.
- **Arquivos Principais:** `.github/workflows/release.yml`, `packaging/geppetto.iss`, `geppetto_app/licensing.py`, `geppetto_app/update.py`, `geppetto_app/manager.py`, `ui/src/types.ts`, `ui/src/components/LicensePanel.tsx`, `ui/src/store.ts`, `tests/test_licensing.py`, `tests/test_update.py`.
- **Verificação:** `rtk test .venv/bin/python -m pytest tests/`, `.venv/bin/python -m ruff check geppetto_app tests`, `node --test ui/tests/office.test.mjs`, `cd ui && npm run lint && npm run build`.

### 2026-11-16 · Commit `4ca58fe`
- **Resumo:** Ancoragem dos custos calculados no motor de sugestões de executores aos preços reais de tabela (`price[1]` e medições do ledger) e sincronização reativa imediata das sugestões na interface gráfica.
- **Arquivos Principais:** `geppetto_app/efficiency.py`, `ui/src/components/ExecutorSuggestions.tsx`.
- **Verificação:** `rtk test .venv/bin/python -m pytest tests/` e validação de cálculo de custo por pacote.

### 2026-11-16 · Release `v0.9.1` (Commit `23726d5`)
- **Resumo:** Publicação do release v0.9.1 com pacotes de executores calculados estritamente sobre IAs habilitadas no painel e recálculo dinâmico ao salvar configurações.
- **Arquivos Principais:** `geppetto_app/__init__.py`, `geppetto_app/helper.py`, `ui/package.json`, `docs/releases/v0.9.1.md`.
- **Verificação:** Suíte de testes verde, build da UI e verificação dos 4 pontos de versão.

### 2026-11-16 · Commit `70a067c`
- **Resumo:** Correção no seletor de sugestões para filtrar apenas os provedores com status `enabled: true`, prevenindo que modelos sem credenciais configuradas fossem sugeridos nos pacotes Econômico, Equilibrado e Completo.
- **Arquivos Principais:** `geppetto_app/efficiency.py`, `geppetto_app/server.py`.
- **Verificação:** Testes unitários de geração de sugestões de executores.

### 2026-11-16 · Release `v0.9.0` (Commit `bd3e7a5`)
- **Resumo:** Marco maior com Escritório 2D compartilhado multi-workspace, três temas procedurais completos (Futuro, Cyberpunk e Academia), monitoramento inteligente de cotas com análise de pressão/expiração, ID automático de perfis (`<provider>-<modelo>[-<effort>]`) e melhorias gerais de UX.
- **Arquivos Principais:** `ui/src/components/Stage.tsx`, `ui/src/components/office/themes/`, `geppetto_app/quota.py`, `geppetto_app/settings.py`, `geppetto_app/screen_input.py`, `docs/releases/v0.9.0.md`.
- **Verificação:** Suíte completa de testes no Python e testes Node de layout do escritório (`node --test ui/tests/office.test.mjs`).

### 2026-11-16 · Commit `0088984`
- **Resumo:** Pré-visualização ao vivo dos identificadores de perfil gerados na tela de edição e ordenação dos medidores de cota por pressão de consumo no menu superior.
- **Arquivos Principais:** `ui/src/components/Dialogs.tsx`, `ui/src/components/UsageMenu.tsx`, `geppetto_app/quota.py`.
- **Verificação:** Testes de interface e validação visual de reatividade.

### 2026-11-16 · Commits `1187c42` e `d705959`
- **Resumo:** Implementação completa da arte procedural e layout do tema **Cyberpunk** para o Palco Escritório 2D, com ambientação néon, iluminação futurista e testes de posicionamento de estações.
- **Arquivos Principais:** `ui/src/components/office/themes/cyberpunk.ts`, `ui/src/components/office/themes/cyberpunk-layout.ts`.
- **Verificação:** `node --test ui/tests/office.test.mjs`.

### 2026-11-16 · Commits `a2dda15` e `fc08b40`
- **Resumo:** Implementação do tema procedural **Academia** (`gym`) com equipamentos esportivos, área de aquecimento e simulação dos agentes treinando durante o processamento.
- **Arquivos Principais:** `ui/src/components/office/themes/gym.ts`, `ui/src/components/office/themes/index.ts`.
- **Verificação:** Testes automatizados de renderização e colisão de sprites.

### 2026-11-16 · Commits `8d3cdf8` e `f066698`
- **Resumo:** Estruturação da infraestrutura de temas do escritório e filtro para exibição exclusiva de sessões e agentes em andamento (limpeza visual de agentes finalizados).
- **Arquivos Principais:** `ui/src/components/office/world.ts`, `ui/src/components/Stage.tsx`.
- **Verificação:** Validação em múltiplos workspaces simultâneos.

### 2026-11-16 · Commits `3a74d25` e `ae856dc`
- **Resumo:** Geração automática e determinação de identificadores de perfis combinando IA, modelo e esforço de raciocínio (`profile_id_for`), desacoplando o "Nome do agente" (customizado pelo usuário) do identificador interno.
- **Arquivos Principais:** `geppetto_app/settings.py`, `geppetto_app/catalog.py`, `ui/src/components/Dialogs.tsx`.
- **Verificação:** Testes de regressão em `tests/test_profile_ids.py`.

### 2026-11-14 · Release `v0.8.5`
- **Resumo:** Transição da infraestrutura de licenciamento e atualizações para a API definitiva de produção (`https://api.lenstech.com.br`), expurgo de chaves públicas de teste dos binários e compatibilidade com `/v1/updates/latest`.
- **Arquivos Principais:** `geppetto_app/licensing.py`, `geppetto_app/server.py`, `docs/releases/v0.8.5.md`.
- **Verificação:** Testes de assinatura Ed25519 offline e revalidação contra a API Lens Tech.

### 2026-11-14 · Release `v0.8.4` / `v0.8.4.1`
- **Resumo:** Lançamento do Palco Escritório 2D Pixel Art Futurista (Habblaud Engine), catálogo expandido com Gemini 4 (Argon, Hydrogen e Carbon) com suporte a `xhigh`, Claude Fable 5.2, Antigravity com Opus/Sonnet 5.5 e presets atualizados de Codex e Cursor.
- **Arquivos Principais:** `ui/src/components/Stage.tsx`, `ui/src/vendor/habblaud/`, `geppetto_app/catalog.py`, `docs/releases/v0.8.4.md`.
- **Verificação:** Testes end-to-end de integração e compilação dos pacotes de release macOS e Windows.
