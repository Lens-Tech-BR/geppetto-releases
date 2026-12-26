"""
Contrato de evento normalizado, compartilhado entre as sessões de agentes (Claude, Gemini)
e qualquer consumidor futuro (daemon, UI). Ver docs/MIGRATION.md, seção 1.1.
"""

import asyncio
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
from typing import Literal

EventType = Literal[
    "init", "text", "thinking", "tool_use", "tool_result",
    "usage", "rate_limit", "result", "error", "log",
]


@dataclass(frozen=True)
class SessionEvent:
    """
    Evento normalizado de uma sessão de agente.
    type: categoria do evento, já mapeada para o vocabulário comum entre CLIs.
    task_id: tarefa à qual o evento pertence.
    ts: timestamp ISO 8601 UTC.
    data: payload já normalizado, no formato esperado pelo `type`.
    raw: evento original da CLI de origem, preservado para debug.
    """
    type: EventType
    task_id: str
    ts: str
    data: dict
    raw: dict | None = None


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _sync_append_event(db_path: Path, run_id: str, task_id: str, event: SessionEvent) -> int:
    import json

    conn = sqlite3.connect(str(db_path), timeout=30.0, isolation_level=None)
    try:
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute("BEGIN IMMEDIATE")
        try:
            cursor = conn.execute(
                "SELECT COALESCE(MAX(seq), 0) + 1 FROM events WHERE run_id = ?",
                (run_id,),
            )
            seq = cursor.fetchone()[0]
            conn.execute(
                """
                INSERT INTO events (run_id, seq, ts, task_id, type, payload)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (run_id, seq, event.ts, task_id, event.type, json.dumps(event.data)),
            )
            conn.execute("COMMIT")
            return seq
        except BaseException:
            conn.execute("ROLLBACK")
            raise
    finally:
        conn.close()


async def append_event(db_path: Path, run_id: str, task_id: str, event: SessionEvent) -> int:
    """
    Grava um SessionEvent na tabela `events`, atribuindo um `seq` monotônico por run
    de forma atômica (SELECT MAX + INSERT na mesma transação/conexão).
    Retorna o `seq` atribuído.
    """
    return await asyncio.to_thread(_sync_append_event, db_path, run_id, task_id, event)
