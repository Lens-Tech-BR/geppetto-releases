"""
Barramento de eventos in-process com pub/sub e fan-out para múltiplos assinantes.
Implementa a Seção 3.1 do docs/MIGRATION.md.

Regra crítica: Assinante lento é descartado imediatamente (não bloqueia o produtor).
Uma interface (UI) travada ou lenta não pode degradar a execução dos agentes.
"""

import asyncio
import logging
from typing import Any

logger = logging.getLogger("geppetto.bus")


class EventBus:
    """
    Barramento pub/sub in-process por run_id com garantia de não-bloqueio.
    Cada assinante recebe uma fila com tamanho limitado (`maxsize`).
    Caso a fila encha (QueueFull), o assinante é sumariamente descartado.
    """

    def __init__(self, default_queue_size: int = 1000) -> None:
        self.default_queue_size = default_queue_size
        # Mapeamento de run_id -> conjunto de filas de assinantes ativos
        self._subscribers: dict[str, set[asyncio.Queue]] = {}
        # Lock assíncrono para operações de registro e remoção de assinantes
        self._lock = asyncio.Lock()

    async def subscribe(self, run_id: str, maxsize: int | None = None) -> asyncio.Queue:
        """
        Inscreve um novo assinante para receber eventos do `run_id` informado.
        Retorna uma asyncio.Queue onde os eventos serão depositados.
        """
        queue_size = maxsize if maxsize is not None else self.default_queue_size
        queue: asyncio.Queue = asyncio.Queue(maxsize=queue_size)
        async with self._lock:
            if run_id not in self._subscribers:
                self._subscribers[run_id] = set()
            self._subscribers[run_id].add(queue)
            logger.debug("Novo assinante inscrito na run %s (total: %d)", run_id, len(self._subscribers[run_id]))
        return queue

    async def unsubscribe(self, run_id: str, queue: asyncio.Queue) -> None:
        """
        Cancela a inscrição de uma fila de assinante e libera os recursos.
        """
        async with self._lock:
            if run_id in self._subscribers and queue in self._subscribers[run_id]:
                self._subscribers[run_id].discard(queue)
                logger.debug("Assinante removido da run %s (restantes: %d)", run_id, len(self._subscribers[run_id]))
                if not self._subscribers[run_id]:
                    del self._subscribers[run_id]

    def publish_nowait(self, run_id: str, event: Any) -> int:
        """
        Publica um evento de forma síncrona/imediata para todos os assinantes da run.
        Não bloqueia. Assinantes com fila cheia são descartados sumariamente.
        Retorna o número de assinantes que receberam o evento com sucesso.
        """
        subscribers = self._subscribers.get(run_id)
        if not subscribers:
            return 0

        dropped: list[asyncio.Queue] = []
        delivered = 0

        # Itera sobre uma cópia da lista de assinantes para tolerar mutação segura
        for queue in list(subscribers):
            try:
                queue.put_nowait(event)
                delivered += 1
            except asyncio.QueueFull:
                # REGRA CRÍTICA: Assinante lento é DESCARTADO, nunca bloqueia o produtor.
                dropped.append(queue)
                logger.warning(
                    "Assinante lento detectado na run %s (capacidade de %d esgotada). Assinante descartado.",
                    run_id,
                    queue.maxsize,
                )

        if dropped:
            for slow_queue in dropped:
                subscribers.discard(slow_queue)
            if not subscribers:
                self._subscribers.pop(run_id, None)

        return delivered

    async def publish(self, run_id: str, event: Any) -> int:
        """
        Publica um evento para todos os assinantes da run.
        Encaminha para publish_nowait para garantir não-bloqueio.
        """
        return self.publish_nowait(run_id, event)

    def subscriber_count(self, run_id: str) -> int:
        """Retorna o número de assinantes ativos para uma dada run."""
        subscribers = self._subscribers.get(run_id)
        return len(subscribers) if subscribers else 0


# Instância global padrão compartilhada pelo daemon
_default_bus = EventBus()


def get_bus() -> EventBus:
    """Retorna a instância global padrão do barramento de eventos."""
    return _default_bus
