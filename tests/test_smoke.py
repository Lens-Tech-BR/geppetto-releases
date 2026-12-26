"""
Smoke tests para validar a lógica interna do esqueleto:
- Persistência e regras de bloqueio no SQLite (core.state)
- Extração de JSON e validação do DAG (core.planner)
- Interface de sessões (core.sessions.base) e detecção de rate limit (core.sessions.gemini)
"""

import asyncio
import json
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.planner import _extract_json_from_text, _validate_dag
from core.sessions.base import BaseSession, SessionResult
from core.sessions.gemini import _check_rate_limit
from core.state import (
    get_all_tasks,
    get_ready_tasks,
    init_db,
    insert_tasks,
    mark_blocked_tasks,
    update_task_status,
)


def test_planner_parsing_and_dag_validation():
    sample_text = """
    Aqui está a decomposição planejada para sua demanda:
    ```json
    [
      {
        "id": "task_1",
        "agent": "sonnet",
        "depends_on": [],
        "prompt": "Construir a API REST"
      },
      {
        "id": "task_2",
        "agent": "gemini",
        "depends_on": ["task_1"],
        "prompt": "Pesquisar documentação e criar testes"
      }
    ]
    ```
    Plano concluído com sucesso.
    """
    extracted = _extract_json_from_text(sample_text)
    tasks = json.loads(extracted)
    assert len(tasks) == 2
    _validate_dag(tasks)
    print("[PASS] Planner JSON extraction and DAG validation passed.")


async def test_state_lifecycle_and_blocking():
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "state.sqlite"
        run_id = "test_run_123"

        # 1. Inicialização
        await init_db(db_path)

        # 2. Inserção
        plan = [
            {"id": "t1", "agent": "sonnet", "depends_on": [], "prompt": "Passo 1"},
            {"id": "t2", "agent": "gemini", "depends_on": ["t1"], "prompt": "Passo 2"},
            {"id": "t3", "agent": "sonnet", "depends_on": ["t2"], "prompt": "Passo 3"},
        ]
        await insert_tasks(db_path, run_id, plan)

        # 3. Tarefas prontas inicialmente (apenas t1)
        ready = await get_ready_tasks(db_path, run_id)
        assert len(ready) == 1 and ready[0]["task_id"] == "t1"

        # 4. Falha na tarefa t1 propaga bloqueio transitivo para t2 e t3
        await update_task_status(db_path, run_id, "t1", "failed", "Falha intencional de teste")
        blocked = await mark_blocked_tasks(db_path, run_id)
        assert "t2" in blocked and "t3" in blocked

        all_tasks = await get_all_tasks(db_path, run_id)
        statuses = {t["task_id"]: t["status"] for t in all_tasks}
        assert statuses == {"t1": "failed", "t2": "blocked", "t3": "blocked"}
        print("[PASS] State lifecycle and transitive blocking passed.")


def test_session_base_formatting():
    class DummySession(BaseSession):
        async def execute(self, prompt, dependency_results=None, timeout_seconds=None):
            return SessionResult(status="done", output="dummy")

    session = DummySession(command="dummy-cmd", model="dummy-model")
    prompt = "Escreva um README"
    deps = {"t1": "API criada com FastAPI", "t2": "Docker configurado"}
    formatted = session.format_prompt(prompt, deps)

    assert "API criada com FastAPI" in formatted
    assert "Docker configurado" in formatted
    assert "Escreva um README" in formatted
    print("[PASS] BaseSession prompt formatting passed.")


def test_gemini_rate_limit_detection():
    sample_error = "Error: UNAVAILABLE (code 503): Resource exhausted, rate limit reached."
    assert _check_rate_limit(sample_error) is True
    sample_normal = "Syntax error on line 4"
    assert _check_rate_limit(sample_normal) is False
    print("[PASS] Gemini rate limit keyword detection passed.")


if __name__ == "__main__":
    test_planner_parsing_and_dag_validation()
    test_session_base_formatting()
    test_gemini_rate_limit_detection()
    asyncio.run(test_state_lifecycle_and_blocking())
    print("\nTodos os testes internos passaram com sucesso!")
