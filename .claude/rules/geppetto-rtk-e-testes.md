---
paths:
  - "tests/**"
  - "geppetto_app/**"
  - "core/**"
  - "ui/tests/**"
---

# RTK e Validação de Testes

- **Nunca use `pytest` puro**: execute sempre com `rtk test` para filtrar saídas ruidosas e poupar tokens de contexto.
- **Backend Python**:
  - Testes: `rtk test .venv/bin/python -m pytest tests/` (ou recorte: `rtk test .venv/bin/python -m pytest tests/test_*.py`).
  - Linter: `.venv/bin/python -m ruff check geppetto_app tests` (ou `rtk ruff check geppetto_app tests` se no PATH).
  - Depuração crua: `rtk proxy .venv/bin/python -m pytest tests/ -k "<nome>" -vv`.
- **Testes Node puros (UI/Escritório)**:
  - `node --test ui/tests/office.test.mjs` (testes de temas, building, simulation, world e lifecycle sem DOM).
- **Recorte por área alterada**:
  - Catálogo/MCP: `tests/test_executor_choice.py`
  - Subprocessos e invariantes: `tests/test_hidden_subprocess.py`
  - Licenciamento: `tests/test_licensing.py`
  - Cota/Eficiência: `tests/test_efficiency.py`
- **3 falhas conhecidas de sandbox macOS (não bloqueiam)**:
  1. `test_claude_orchestrator_launch_has_hooks_statusline_and_mcp`
  2. `test_agy_usage_and_conversation_come_from_its_local_databases`
  3. `test_kill_takes_the_grandchild_too`
  *(Qualquer outra falha bloqueia a entrega/release).*
