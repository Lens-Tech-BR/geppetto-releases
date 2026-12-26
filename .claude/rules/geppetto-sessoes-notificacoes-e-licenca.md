---
paths:
  - "geppetto_app/manager.py"
  - "geppetto_app/server.py"
  - "geppetto_app/notify.py"
  - "geppetto_app/screen_input.py"
  - "geppetto_app/licensing.py"
  - "geppetto_app/update.py"
  - "geppetto_app/desktop.py"
---

# Sessões, Notificações, Menus Interativos e Licenciamento

- **Orquestrador marcado na sessão (`orchestrator_snapshot` / `provider_snapshot`)**:
  - Toda sessão iniciada grava seu snapshot de perfil e IA em `Workspace` e `Agent`.
  - Retomar (`resume_workspace`), reabrir (`reopen`) e relançar (`start_orchestrator`) **NUNCA** dependem de o perfil ou a IA continuarem presentes em `settings.orchestrators` ou `settings.providers` (que só valem para novas aberturas ou trocas explícitas).
  - `orchestrator_snapshot` e `provider_snapshot` ficam **apenas** em `record()`, **nunca** em `public()` ou `brief()` (pois contêm `env`).
  - `migrate_profile_ids` só renomeia ID quando `(provider, model)` batem exatamente com o snapshot marcado.
  - `resume_workspace` deve reverter `ws.open` se `start_orchestrator` falhar.

- **Silêncio absoluto após pausar sessão (`close_workspace`)**:
  - `_notify_needs_user` e `_check_demand` exigem `ws.open == True`.
  - `close_workspace` descarta `DemandTracker`, zera `attention`, `question`, `attention_tail` e `denial_pending`, e desanexa `agent.terminal = None` **antes** de chamar `term.kill()`.
  - `on_hook` ignora sessões fechadas e agentes em estado `exited`, `killed` ou `failed`.

- **Notificações nativas, foco real e menus interativos**:
  - No macOS (`notify.py`), use `osascript` direto + bounce do Dock (nunca `UNUserNotificationCenter` sem autorização nem `NSUserNotificationCenter`).
  - `is_in_view` combina `ui_focused` da WebView com `window_active` nativo do SO (`NSApplication.isActive` no macOS / `GetForegroundWindow` no Windows em `desktop.py`).
  - Em `screen_input.py`, rodapés fixos (`context left`, `shift+tab to cycle`) nunca entram em `_COMPOSER_FOOTERS`; `_idle_watch` detecta menus em `MENU_SETTLE` (~1,5s) sem encerrar o turno.

- **Arquivos e sessões**: segredos/estado em `~/.geppetto` só via `geppetto_app/secure_fs.py` (0700/0600). `close_workspace` apaga as pastas de sessão (apenas dentro de `sessions_dir()`) e a inicialização faz prune > 7 dias. `download_url` de update: só https/443/sem userinfo e na allowlist. Testes: `tests/test_sec_files_update.py`.
- **Web local**: não afrouxe Host guard (421), cabeçalhos/CSP nem a recusa de Origin do `/ws` (4403); `trusted_hosts` só em teste. Testes: `tests/test_sec_web_hardening.py`.
- **Licenciamento (`GEP1` / `GEPR1`)**: hoje desligado (`features.REMOTE_API_ENABLED = False`, `.agents/AGENTS.md` regra 6): o app abre sem licença e nada sai para a API. Não leia nem altere o `license.json` nesse modo. Os itens abaixo valem **só com `True`** e o código continua testado (fixture `remote_api_enabled`):
  - Mantenha chaveiros Ed25519 estritamente separados (`LICENSE_KEYS` vs `RESPONSE_KEYS`).
  - Revalidação online obrigatória a cada 7 dias (`MAX_OFFLINE_SECONDS`, **sem override**); estado remoto só do envelope `GEPR1` assinado persistido em `remote_envelope` e reverificado na carga; estado `revalidation_required` reaproveita `suspend_for_license` e libera sozinho quando a API volta. Testes: `tests/test_license_revalidation.py`.
  - `v` da telemetria só no formato `X.Y.Z` (contrato da API, senão 400); betas e versões de 4 partes omitem `v`.
  - API remota somente `GET` com `nonce` anti-replay, short-polling de 30s e bloqueio total sem licença válida.
- **Update in-app (`self_update.py`)**: instale só evento `verified` + SHA-256; baixe apenas de hosts permitidos (cada salto); apague somente dentro de `~/.geppetto/updates`; aplicador desanexado/fora do Job Object; mantenha `ShouldRelaunch` no `.iss`; resultado em `updates/last.json` consumido no boot. Testes: `tests/test_self_update.py`, `ui/tests/update-flow.test.cjs`, `tests/test_self_update_packaged.py`.
