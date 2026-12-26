"""
Histórico das tarefas dos executores, em ~/.geppetto/history.sqlite (sqlite3 da biblioteca padrão).

Uma linha por tarefa (agent_id), regravada quando o estado ou o usage mudam. O orquestrador vê o
agregado por provider+modelo × task_type em `list_executors`. O histórico só orienta: abaixo de
MIN_SAMPLES tarefas avaliadas (concluídas + falhas) ele aparece com `weighs: false` e não pesa.

Resultado de cada tarefa:
    done       entregou resultado (pronto, ou encerrado/interrompido depois de entregar)
    failed     o CLI saiu sem resultado ou nem abriu
    blocked    uma dependência falhou (não conta contra o executor)
    cancelled  interrompida ou sessão encerrada antes do resultado (não conta contra o executor)
    running    em andamento (fica fora da agregação)
"""

import logging
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from typing import Any

from .secure_fs import chmod_private

logger = logging.getLogger("geppetto.history")

MIN_SAMPLES = 5

COLUMNS = (
    "agent_id", "workspace_id", "executor", "provider", "model", "task_type", "difficulty", "title",
    "reason", "retry_of", "outcome", "corrections", "created_at", "started_at", "finished_at",
    "duration_s", "cost_usd", "tokens_in", "tokens_out",
)
SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    agent_id TEXT PRIMARY KEY,
    workspace_id TEXT, executor TEXT, provider TEXT, model TEXT,
    task_type TEXT, difficulty TEXT, title TEXT, reason TEXT, retry_of TEXT,
    outcome TEXT, corrections INTEGER DEFAULT 0, redone INTEGER DEFAULT 0,
    created_at REAL, started_at REAL, finished_at REAL, duration_s REAL,
    cost_usd REAL, tokens_in INTEGER, tokens_out INTEGER, updated_at REAL
)
"""


def outcome_of(status: str, has_result: bool) -> str:
    """Resultado da tarefa a partir do estado do agente."""
    if status == "idle":
        return "done"
    if status in ("exited", "killed"):
        return "done" if has_result else "cancelled"
    if status in ("failed", "blocked"):
        return status
    return "running"


class TaskHistory:
    def __init__(self, path: Path):
        self.path = path
        self._ready = False

    def _chmod_files(self) -> None:
        chmod_private(self.path)
        chmod_private(Path(f"{self.path}-wal"))
        chmod_private(Path(f"{self.path}-shm"))

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=5)
        db.execute("PRAGMA synchronous=NORMAL")
        if not self._ready:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute(SCHEMA)
            self._ready = True
        self._chmod_files()
        return db

    def record(self, row: dict[str, Any]) -> None:
        """Insere ou atualiza a tarefa (o `redone` marcado por uma nova tentativa é preservado)."""
        values = [row.get(c) for c in COLUMNS] + [time.time()]
        updates = ", ".join(f"{c} = excluded.{c}" for c in (*COLUMNS[1:], "updated_at"))
        sql = (f"INSERT INTO tasks ({', '.join(COLUMNS)}, updated_at) VALUES ({', '.join('?' * len(values))}) "
               f"ON CONFLICT(agent_id) DO UPDATE SET {updates}")
        self._write(sql, values)

    def mark_redone(self, agent_id: str) -> None:
        """A tarefa foi refeita por outro agente (`retry_of`): o resultado dela não serviu."""
        self._write("UPDATE tasks SET redone = 1 WHERE agent_id = ?", [agent_id])

    def _write(self, sql: str, values: list[Any]) -> None:
        try:
            with closing(self._connect()) as db, db:
                db.execute(sql, values)
            self._chmod_files()
        except sqlite3.Error:
            logger.warning("Não foi possível gravar o histórico em %s", self.path, exc_info=True)

    def stats(self) -> dict[tuple[str, str], dict[str, dict[str, Any]]]:
        """Agregado por (provider, modelo) → task_type → {n, ok, fix, min, usd, weighs, …}."""
        try:
            with closing(self._connect()) as db:
                rows = db.execute(
                    "SELECT provider, model, task_type, outcome, corrections, redone, duration_s, cost_usd "
                    "FROM tasks WHERE outcome != 'running' AND task_type != ''"
                ).fetchall()
        except sqlite3.Error:
            logger.warning("Não foi possível ler o histórico em %s", self.path, exc_info=True)
            return {}
        groups: dict[tuple[str, str, str], list[tuple]] = {}
        for provider, model, task_type, *rest in rows:
            groups.setdefault((provider, model, task_type), []).append(tuple(rest))
        out: dict[tuple[str, str], dict[str, dict[str, Any]]] = {}
        for (provider, model, task_type), items in groups.items():
            out.setdefault((provider, model), {})[task_type] = _summarize(items)
        return out


def _summarize(items: list[tuple]) -> dict[str, Any]:
    count = {o: sum(1 for i in items if i[0] == o) for o in ("done", "failed", "blocked", "cancelled")}
    rated = [i for i in items if i[0] in ("done", "failed")]
    n = len(rated)
    clean = sum(1 for outcome, _c, redone, *_ in rated if outcome == "done" and not redone)
    fixed = sum(1 for _o, corrections, *_ in rated if corrections)
    durations = [d for outcome, _c, _r, d, _u in rated if outcome == "done" and d is not None and d > 0]
    costs = [u for *_, u in rated if u is not None and u > 0]
    summary: dict[str, Any] = {
        "n": n,
        "ok": round(clean / n, 2) if n else None,
        "fix": round(fixed / n, 2) if n else None,
        "min": round(sum(durations) / len(durations) / 60, 1) if durations else None,
        "usd": round(sum(costs) / len(costs), 2) if costs else None,
        "weighs": n >= MIN_SAMPLES,
    }
    summary.update({k: count[k] for k in ("blocked", "cancelled") if count[k]})
    return summary
