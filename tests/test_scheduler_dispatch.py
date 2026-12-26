"""
Testes do despacho contínuo do Scheduler (docs/MIGRATION.md, seção 0.1):
com um DAG de tarefas independentes e max_parallel_tasks=2, a concorrência deve se
manter em 2 slots ocupados durante toda a execução, nunca caindo para 0 antes do fim.

Nota de instrumentação: a ocupação é medida no PRÓPRIO semáforo, não dentro da sessão
fake. Desde que o Scheduler passou a consumir `execute_stream()` publicando cada evento
no sink (I/O em thread: JSONL + SQLite), o corpo da sessão deixou de ser um proxy honesto
do slot — o slot é adquirido antes desse I/O, então medir lá dentro subestimava a
concorrência e tornava o teste uma corrida de cronômetro contra o disco. As asserções
continuam sendo as mesmas duas: os 2 slots se ocupam, e a concorrência não cai a zero
antes do fim.
"""

import asyncio
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.events import SessionEvent, _now_iso
from core.governor import DynamicSemaphore
from core.scheduler import Scheduler
from core.sessions.base import BaseSession
from core.state import init_db, insert_tasks


class _TrackedSemaphore(DynamicSemaphore):
    """
    Semáforo instrumentado: registra o pico de slots simultaneamente ocupados e detecta
    janelas em que a ocupação caiu a zero com trabalho ainda pendente.

    O instante entre `release()` e o `acquire()` do sucessor é legitimamente zero (o
    sucessor precisa reentrar no lock da Condition), então uma queda a zero só é acusada
    se ela SOBREVIVER a duas voltas do event loop — que é o tempo de sobra para um
    despacho contínuo preencher o slot. Despacho em ondas, ao contrário, deixa o zero
    parado enquanto o lote inteiro é aguardado.
    """

    def __init__(self, limit: int, total_tasks: int):
        super().__init__(limit)
        self.total_tasks = total_tasks
        self.max_held = 0
        self.completed = 0
        self.premature_idle = False
        self._started = False

    async def acquire(self) -> None:
        await super().acquire()
        self._started = True
        self.max_held = max(self.max_held, self.held)

    async def release(self) -> None:
        await super().release()
        self.completed += 1
        if self._started and self.held == 0 and self.completed < self.total_tasks:
            asyncio.create_task(self._confirm_idle())

    async def _confirm_idle(self) -> None:
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        if self.held == 0 and self.completed < self.total_tasks:
            self.premature_idle = True


class _FakeSession(BaseSession):
    """
    Sessão fake que só dorme e emite um stream mínimo. O delay cresce com a ordem de
    largada, escalonando os términos para que o despacho contínuo tenha uma janela real
    para preencher o slot liberado antes da próxima conclusão.

    Implementa `execute_stream()` porque é o que o Scheduler consome desde a Fase 1
    (docs/MIGRATION.md, seção 1.2): `execute()` passou a ser apenas o dreno do stream.
    """

    _order = 0

    def __init__(self, base_delay: float = 0.05, stagger: float = 0.05):
        super().__init__(command="fake", model="fake")
        self.base_delay = base_delay
        self.stagger = stagger

    async def execute_stream(self, prompt, task_id: str = "", **kwargs):
        order = _FakeSession._order
        _FakeSession._order += 1
        await asyncio.sleep(self.base_delay + order * self.stagger)
        yield SessionEvent(
            type="text", task_id=task_id, ts=_now_iso(), data={"text": f"ok:{prompt}"}
        )
        yield SessionEvent(
            type="result", task_id=task_id, ts=_now_iso(), data={"status": "done"}
        )


class _FakeSessionScheduler(Scheduler):
    """Scheduler com sessão fake e semáforo instrumentado."""

    def __init__(self, *args, total_tasks: int, **kwargs):
        super().__init__(*args, **kwargs)
        self.semaphore = _TrackedSemaphore(self.max_parallel_tasks, total_tasks)
        self.governor.semaphore = self.semaphore

    def _create_session(self, agent: str):
        return _FakeSession()


async def _run_independent_dag(max_parallel_tasks: int, num_tasks: int) -> _TrackedSemaphore:
    with tempfile.TemporaryDirectory() as tmpdir:
        run_dir = Path(tmpdir)
        db_path = run_dir / "state.sqlite"
        run_id = "dispatch_test_run"

        await init_db(db_path)

        plan = [
            {"id": f"t{i}", "agent": "sonnet", "kind": "text", "depends_on": [], "prompt": f"tarefa {i}"}
            for i in range(num_tasks)
        ]
        await insert_tasks(db_path, run_id, plan)

        _FakeSession._order = 0
        config = {
            "execution": {"max_parallel_tasks": max_parallel_tasks},
            "worktree": {"enabled": False},
        }
        scheduler = _FakeSessionScheduler(
            run_id=run_id, db_path=db_path, config=config,
            run_dir=run_dir, total_tasks=num_tasks,
        )

        results = await scheduler.run()
        assert all(t["status"] == "done" for t in results), [t["status"] for t in results]

        return scheduler.semaphore


def test_continuous_dispatch_keeps_slots_occupied():
    sem = asyncio.run(_run_independent_dag(max_parallel_tasks=2, num_tasks=4))

    assert sem.max_held == 2, (
        "Esperado que os 2 slots de max_parallel_tasks fiquem ocupados simultaneamente "
        f"em algum momento; máximo observado: {sem.max_held}"
    )
    assert not sem.premature_idle, (
        "Concorrência caiu para 0 antes de todas as tarefas terminarem — "
        "indica despacho em ondas (gather de lote) em vez de despacho contínuo."
    )
    print("[PASS] Continuous dispatch keeps 2 slots occupied until completion.")


if __name__ == "__main__":
    test_continuous_dispatch_keeps_slots_occupied()
    print("\nTodos os testes de despacho do scheduler passaram com sucesso!")
