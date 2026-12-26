"""
Scrollback bruto por tarefa (`runs/<run_id>/tasks/<task_id>.jsonl`).
Nível 2 da política de persistência em dois níveis (docs/MIGRATION.md, seção 3.2):
o SQLite guarda apenas eventos estruturais, enquanto TODO o stream — inclusive os
milhares de `text`/`thinking` de uma tarefa longa — cai aqui, append-only.
"""

import asyncio
import json
from dataclasses import asdict
from pathlib import Path

from .events import SessionEvent


# Eventos de escopo de run (integração, status da run) chegam com task_id vazio; vão
# para um arquivo próprio em vez de se misturarem ao scrollback de alguma tarefa.
RUN_SCOPE_LOG = "_run"


def _sanitize(task_id: str) -> str:
    """Neutraliza separadores de caminho num task_id vindo do plano do Opus."""
    cleaned = "".join(c if (c.isalnum() or c in "-_.") else "_" for c in str(task_id)).strip("_")
    return cleaned or RUN_SCOPE_LOG


def task_log_path(run_dir: Path, task_id: str) -> Path:
    """Caminho do arquivo de scrollback bruto de uma tarefa."""
    return Path(run_dir) / "tasks" / f"{_sanitize(task_id)}.jsonl"


def _sync_append(run_dir: Path, task_id: str, event: SessionEvent) -> None:
    path = task_log_path(run_dir, task_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    record = asdict(event)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")


async def append(run_dir: Path, task_id: str, event: SessionEvent) -> None:
    """
    Acrescenta um SessionEvent ao arquivo JSONL de scrollback bruto da tarefa
    (`<run_dir>/tasks/<task_id>.jsonl`), append-only.
    """
    await asyncio.to_thread(_sync_append, run_dir, task_id, event)


def _sync_read_all(run_dir: Path, task_id: str) -> list[dict]:
    path = task_log_path(run_dir, task_id)
    if not path.exists():
        return []
    entries: list[dict] = []
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        for idx, line in enumerate(f):
            line = line.strip()
            if not line:
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                # Linha truncada por escrita concorrente/interrompida: preserva como log cru
                record = {"type": "log", "task_id": task_id, "data": {"message": line}}
            # `seq` local do arquivo (posição na linha), usado por read_from para reconexão.
            record["seq"] = idx
            entries.append(record)
    return entries


async def tail(run_dir: Path, task_id: str, lines: int = 2000) -> list[dict]:
    """
    Retorna as últimas `lines` entradas do scrollback bruto da tarefa.
    """
    entries = await asyncio.to_thread(_sync_read_all, run_dir, task_id)
    if lines is not None and lines >= 0:
        return entries[-lines:] if lines else []
    return entries


async def read_from(run_dir: Path, task_id: str, seq: int) -> list[dict]:
    """
    Retorna as entradas do scrollback bruto da tarefa a partir de `seq` (inclusive),
    para reconexão da UI sem perda de eventos.
    """
    entries = await asyncio.to_thread(_sync_read_all, run_dir, task_id)
    return [e for e in entries if e.get("seq", 0) >= seq]
