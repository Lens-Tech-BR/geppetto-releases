---
paths:
  - "geppetto_app/proc.py"
  - "geppetto_app/terminal.py"
  - "geppetto_app/winconsole.py"
  - "geppetto_app/winjob.py"
  - "core/worktree.py"
---

# Processos, Terminais e Ambiente Local

- **Subprocessos ocultos obrigatórios (`proc.py`)**:
  - Todo subprocesso deve usar `run_hidden`, `popen_hidden` ou `exec_hidden` de `geppetto_app/proc.py` (com `shim_argv` para `.cmd`).
  - Nunca invoque `subprocess.run/Popen`, `asyncio.create_subprocess_*` ou `os.system` direto em `geppetto_app/` ou `core/worktree.py`.
  - O teste `tests/test_hidden_subprocess.py` varre o AST e quebra se houver chamadas diretas.
- **Nomes e ids sem injeção**: `core/worktree.py` recusa nomes iniciados por `-` e usa `--` nos comandos git; `helper_shell_command` usa `shlex.quote`/`list2cmdline`; o daemon valida ids (`_run_db_path`), expõe só `/health` mínimo e `/status` autenticado (token 0600). Testes: `tests/test_sec_legacy_misc.py`.
- **Sem janelas no Windows**:
  - Flags de criação invisível (`CREATE_NO_WINDOW`, `STARTUPINFO`) em toda chamada background.
- **Finalização limpa e árvore de processos**:
  - **Windows**: associação a Job Object com `KILL_ON_JOB_CLOSE` (`winjob.py`) garantindo que nenhum subprocesso órfão sobreviva.
  - **macOS / Linux**: uso de grupos de processos (`setpgrp` / `killpg`) e propagação de SIGHUP/SIGKILL.
- **Zero infraestrutura externa**:
  - Arquitetura estritamente local: SQLite em modo WAL (`history.sqlite`) e arquivos JSON em `~/.geppetto/` (`app.json`, `workspaces.json`, `usage-ledger.json`).
  - Nunca introduza Redis, PostgreSQL, Celery, Docker ou serviços de mensageria externa.
