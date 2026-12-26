---
name: geppetto-suite-verde
description: Protocolo de validação de testes e suíte verde para fechamento de tarefas e depuração. Contém a matriz 'Mexeu em -> Rode', comandos obrigatórios com RTK e triagem de falhas conhecidas no macOS.
---

# Suíte Verde e Protocolo de Validação

Guia para seleção de testes rápidos durante o desenvolvimento e validação completa no fechamento de tarefas.

## 1. Matriz "Mexeu em -> Rode"

Sempre utilize o prefixo `rtk` nos comandos Python para filtrar ruído e economizar tokens de contexto:

| Mexeu em | Comando de Teste Mínimo |
|---|---|
| `geppetto_app/efficiency.py`, `catalog.py` | `rtk test .venv/bin/python -m pytest tests/test_efficiency.py` |
| `geppetto_app/prompts.py`, `geppetto_app/helper.py` | `rtk test .venv/bin/python -m pytest tests/test_executor_choice.py` |
| `geppetto_app/proc.py`, `core/worktree.py` | `rtk test .venv/bin/python -m pytest tests/test_hidden_subprocess.py` |
| `geppetto_app/licensing.py` | `rtk test .venv/bin/python -m pytest tests/test_licensing.py` |
| `geppetto_app/settings.py` | `rtk test .venv/bin/python -m pytest tests/test_settings.py` |
| `geppetto_app/desktop.py`, `server.py`, `manager.py` | `rtk test .venv/bin/python -m pytest tests/test_desktop_app.py` |
| Token por agente, `/mcp/*`, hooks/statusLine (`manager.py`, `server.py`, `helper.py`) | `rtk test .venv/bin/python -m pytest tests/test_sec_agent_tokens.py tests/test_sec_integration_e2e.py` |
| Host guard/CSP/Origin `/ws` (`server.py`) | `rtk test .venv/bin/python -m pytest tests/test_sec_web_hardening.py` |
| `geppetto_app/secure_fs.py`, `paths.py`, `update.py`, sessões/logs | `rtk test .venv/bin/python -m pytest tests/test_sec_files_update.py tests/test_update.py` |
| `packaging/build.py`, `metadata.py`, `geppetto.spec`, `release_guard.py`, `.github/workflows/release.yml`/`ci.yml`, `general.update_channel`, `update.py` (canal) | `rtk test .venv/bin/python -m pytest tests/test_packaging.py tests/test_packaging_macos.py tests/test_release_guard.py tests/test_ci_workflows.py tests/test_update_channel.py tests/test_update.py` + `node --test ui/tests/update-flow.test.cjs` |
| `geppetto_app/self_update.py`, rotas `/api/update*`, `helper.py apply-update`, `packaging/geppetto.iss`, `ui/src/updateFlow.ts`/`UpdateBanner.tsx` | `rtk test .venv/bin/python -m pytest tests/test_self_update.py tests/test_update.py` + `node --test ui/tests/update-flow.test.cjs` (+ `tests/test_self_update_packaged.py` no macOS com `dist/Geppetto.app`) |
| `geppetto_app/licensing.py` (revalidação 7 dias) | `rtk test .venv/bin/python -m pytest tests/test_license_revalidation.py tests/test_licensing.py` |
| `daemon.py`, `core/worktree.py`, `core/scheduler.py` | `rtk test .venv/bin/python -m pytest tests/test_sec_legacy_misc.py tests/test_hidden_subprocess.py` |
| `.github/workflows/*`, `requirements.lock`, `dependabot.yml` | `rtk test .venv/bin/python -m pytest tests/test_ci_workflows.py` |
| `ui/src/store.ts` (token da UI) | `node --test ui/tests/store-token.test.cjs` |
| `ui/src/components/office/**` | `node --test ui/tests/office.test.mjs` |
| `ui/src/**` (qualquer arquivo da UI) | `cd ui && npm run lint && npm run build && cd ..` |
| **Release / Fechamento de Demanda** | Suíte completa (ver Seção 2) |

## 2. Validação Completa de Fechamento

Ao concluir tarefas amplas ou antes de releases, execute a suíte completa:

```bash
# 1. Testes do Backend Python
rtk test .venv/bin/python -m pytest tests/

# 2. Linter Python
.venv/bin/python -m ruff check geppetto_app tests

# 3. Testes do Palco Escritório (Node puro)
node --test ui/tests/office.test.mjs

# 4. Linter e Build da Interface
cd ui && npm run lint && npm run build && cd ..
```

### Próximo passo obrigatório: Build Local

Aprovada a suíte verde em uma demanda que altere `geppetto_app/`, `core/`, `ui/` ou `packaging/`, o passo seguinte **obrigatório** é a skill `geppetto-build-local` (`packaging/build.py` → `dist/Geppetto.app` no macOS / `dist/Geppetto/Geppetto.exe` no Windows), antes do `geppetto-relatorio-de-execucao`. Se a demanda alterou a estrutura de módulos, rode também `graphify update .`. Edições exclusivamente de `.md` dispensam o build.

## 3. Triagem de Falhas Conhecidas no macOS

Os antigos "falhas de sandbox" `test_claude_orchestrator_launch_has_hooks_statusline_and_mcp` e `test_kill_takes_the_grandchild_too` eram bugs de teste, já corrigidos (não os trate mais como ruído):

- **Fixture `fake_claude_on_path`** (`tests/test_desktop_app.py`): em produção `terminal.fresh_path()` põe o PATH do shell de login na frente; o fixture agora também faz monkeypatch de `terminal.fresh_path` e cria o executável como `claude` (`+x`) no POSIX, ficando hermético mesmo com o `claude` real instalado.
- **`test_kill_takes_the_grandchild_too`** (`tests/test_posix_terminal.py`): no macOS `os.killpg(pgid, 0)` devolve `EPERM` (não `ESRCH`) para grupo só com zumbis; o teste trata `PermissionError` como "grupo morto" (como já faz `_signal_group` em produção).

Única falha ambiental que ainda pode ocorrer em sandbox restrito:

1. **`test_agy_usage_and_conversation_come_from_its_local_databases`**:
   - *Causa*: Sandbox bloqueia leitura em diretórios de perfil global do usuário (`~/.gemini/antigravity-cli/`).

### Critério de Aceite:
- Se **apenas** o teste do agy acima falhar no macOS (e o restante passar), a suíte é considerada **verde**.
- **Qualquer outra falha é impeditiva**: se outro teste falhar, interrompa e corrija antes de entregar.
