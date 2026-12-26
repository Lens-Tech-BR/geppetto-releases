"""
Ponto único de saída de eventos: política de persistência em dois níveis
(docs/MIGRATION.md, seção 3.2) + fan-out no barramento (seção 3.1).

Existe para que o Scheduler e o daemon usem exatamente o mesmo caminho de gravação
sem que `core/` precise importar `daemon.py` (a dependência é só no sentido
daemon -> core).

Dois níveis:
  1. `runs/<run_id>/tasks/<task_id>.jsonl` — TODO evento, append-only (scrollback do pane).
  2. tabela `events` do SQLite — SÓ eventos estruturais, com `seq` monotônico por run
     (é o que a UI usa para reconstruir estado e para reconectar com ?from_seq=N).
"""

import logging
import sqlite3
from pathlib import Path
from typing import Any, Callable

from . import tasklog
from .bus import EventBus, get_bus
from .events import SessionEvent, append_event

logger = logging.getLogger("geppetto.sink")

# Eventos que entram no SQLite. `text`/`thinking`/`log` ficam de fora: persistir cada
# delta de texto geraria dezenas de milhares de linhas por task e inviabilizaria o banco.
STRUCTURAL_EVENT_TYPES = {
    "init",
    "tool_use",
    "tool_result",
    "result",
    "error",
    "usage",
    "status_change",
    "rate_limit",
}


class EventSink:
    """
    Sink de eventos de uma run. Instanciado pelo Scheduler e reutilizado pelo daemon.

    `on_rate_limit` permite ao governor de cota (core/governor.py) reagir a
    `rate_limit` sem que o sink conheça o scheduler.
    """

    def __init__(
        self,
        run_id: str,
        run_dir: Path,
        bus: EventBus | None = None,
        on_rate_limit: Callable[[dict], None] | None = None,
    ) -> None:
        self.run_id = run_id
        self.run_dir = Path(run_dir)
        self.db_path = self.run_dir / "state.sqlite"
        self.bus = bus if bus is not None else get_bus()
        self.on_rate_limit = on_rate_limit

    async def emit(self, event: SessionEvent) -> dict[str, Any]:
        """
        Grava o evento nos dois níveis e publica no barramento.
        Retorna o payload publicado (com `seq` quando estrutural, None caso contrário).
        """
        task_id = event.task_id

        # Nível 2 — scrollback bruto completo.
        try:
            await tasklog.append(self.run_dir, task_id, event)
        except (OSError, RuntimeError) as exc:
            logger.warning("Falha ao gravar scrollback da task %s: %s", task_id, exc)

        # Nível 1 — só estrutural, com seq monotônico por run.
        seq: int | None = None
        if event.type in STRUCTURAL_EVENT_TYPES and self.db_path.exists():
            try:
                seq = await append_event(self.db_path, self.run_id, task_id, event)
            except (sqlite3.Error, OSError) as exc:
                logger.error("Falha ao persistir evento estrutural (%s): %s", event.type, exc)

        if event.type == "rate_limit" and self.on_rate_limit:
            try:
                self.on_rate_limit(event.data or {})
            except Exception as exc:  # noqa: BLE001 - governor nunca pode derrubar a run
                logger.error("Governor falhou ao processar rate_limit: %s", exc)

        payload = {
            "run_id": self.run_id,
            "task_id": task_id,
            "seq": seq,
            "type": event.type,
            "ts": event.ts,
            "data": event.data,
        }
        # publish_nowait: assinante lento é descartado, nunca bloqueia o agente.
        self.bus.publish_nowait(self.run_id, payload)
        return payload


async def record_and_broadcast_event(
    run_id: str,
    task_id: str,
    event: SessionEvent,
    runs_dir: Path,
    bus: EventBus | None = None,
    on_rate_limit: Callable[[dict], None] | None = None,
) -> dict[str, Any]:
    """
    Forma avulsa do sink, para chamadores que não mantêm um EventSink vivo
    (endpoints do daemon que emitem um evento isolado).
    """
    sink = EventSink(run_id, Path(runs_dir) / run_id, bus=bus, on_rate_limit=on_rate_limit)
    return await sink.emit(event)
