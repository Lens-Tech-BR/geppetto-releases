"""
Governor de cota — risco aberto nº 1 do docs/MIGRATION.md.

Problema: N agentes simultâneos contra uma assinatura batem no limite da janela e a
tarefa morre com `[RATE_LIMIT_EXCEEDED]` depois de já ter queimado tokens.

Solução: o `rate_limit_event` que as CLIs emitem (seção 1.5) chega antes do throttle.
Ao recebê-lo, reduzimos a concorrência efetiva do Scheduler em vez de deixar a task
falhar. Quando a pressão passa, a concorrência volta a subir gradualmente.

É o que autoriza `max_parallel_tasks: 4` — sem o governor, 4 é imprudente.
"""

import asyncio
import logging
from typing import Any

logger = logging.getLogger("geppetto.governor")

# Frações de utilização da janela de cota a partir das quais reagimos.
WARNING_UTILIZATION = 0.85
CRITICAL_UTILIZATION = 0.95

# Status textuais que as CLIs usam em `rate_limit_info.status`.
_CRITICAL_STATUSES = {"rejected", "exceeded", "throttled", "blocked", "limit_reached"}
_WARNING_STATUSES = {"allowed_warning", "warning", "approaching_limit", "degraded"}
_OK_STATUSES = {"allowed", "ok", "normal", "available"}


class DynamicSemaphore:
    """
    Semáforo cujo limite pode ser alterado em runtime.

    `asyncio.Semaphore` não serve: seu limite é fixo na construção e não há como
    encolher. Aqui, reduzir o limite não interrompe quem já está executando — apenas
    impede novas aquisições até que o número de detentores caia abaixo do novo limite.
    """

    def __init__(self, limit: int):
        if limit < 1:
            raise ValueError("limite do semáforo deve ser >= 1")
        self._limit = limit
        self._held = 0
        self._condition = asyncio.Condition()

    @property
    def limit(self) -> int:
        return self._limit

    @property
    def held(self) -> int:
        return self._held

    async def acquire(self) -> None:
        async with self._condition:
            await self._condition.wait_for(lambda: self._held < self._limit)
            self._held += 1

    async def release(self) -> None:
        async with self._condition:
            self._held = max(0, self._held - 1)
            self._condition.notify_all()

    async def set_limit(self, new_limit: int) -> None:
        """Altera o limite e acorda os esperadores caso ele tenha aumentado."""
        new_limit = max(1, int(new_limit))
        async with self._condition:
            if new_limit == self._limit:
                return
            self._limit = new_limit
            self._condition.notify_all()

    def __aenter__(self):
        return _SemaphoreContext(self).__aenter__()

    def __aexit__(self, *exc_info):
        return _SemaphoreContext(self).__aexit__(*exc_info)


class _SemaphoreContext:
    """Context manager de aquisição/liberação, para uso como `async with semaphore`."""

    def __init__(self, sem: "DynamicSemaphore"):
        self._sem = sem

    async def __aenter__(self) -> "DynamicSemaphore":
        await self._sem.acquire()
        return self._sem

    async def __aexit__(self, *exc_info) -> bool:
        await self._sem.release()
        return False


def _extract_utilization(info: dict[str, Any]) -> float | None:
    """
    Extrai a fração de cota já consumida de um `rate_limit_info`.

    O shape não é estável entre CLIs nem entre versões: aceitamos a forma aninhada real
    do Claude CLI (`unifiedWindows.{five_hour,seven_day}.utilization`, medida na run de
    aceite de 2026-09-15), uma fração pronta no topo (`utilization`, `used_pct`) ou um
    par usado/limite sob vários nomes.

    Com múltiplas janelas, vale a MAIS apertada: bater no limite de 5 horas throttla
    tanto quanto bater no semanal.

    Retorna None quando o payload não permite inferir nada — nesse caso o governor
    decide apenas pelo `status`.
    """
    windows = info.get("unifiedWindows") or info.get("unified_windows")
    if isinstance(windows, dict):
        utilizations = [
            float(w["utilization"])
            for w in windows.values()
            if isinstance(w, dict)
            and isinstance(w.get("utilization"), (int, float))
            and not isinstance(w.get("utilization"), bool)
        ]
        if utilizations:
            worst = max(utilizations)
            return worst / 100.0 if worst > 1 else worst

    for key in ("utilization", "used_pct", "usage_pct", "percent_used"):
        val = info.get(key)
        if isinstance(val, (int, float)) and not isinstance(val, bool):
            return float(val) / 100.0 if val > 1 else float(val)

    def _num(keys: tuple[str, ...]) -> float | None:
        for k in keys:
            v = info.get(k)
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                return float(v)
        return None

    limit = _num(("limit", "max", "total", "quota", "allowed"))
    used = _num(("used", "used_tokens", "tokens_used", "requests_used", "consumed"))
    if used is not None and limit:
        return used / limit

    remaining = _num(("remaining", "remaining_tokens", "tokens_remaining", "requests_remaining"))
    if remaining is not None and limit:
        return 1.0 - (remaining / limit)

    return None


class QuotaGovernor:
    """
    Traduz sinais de cota em um limite de concorrência para o Scheduler.

    Escala de pressão:
      - crítica  -> limite cai para `min_limit` (serializa a run e preserva a cota)
      - atenção  -> limite cai pela metade
      - normal   -> limite sobe de 1 em 1 até `max_limit` (recuperação gradual,
                    para não voltar direto ao nível que causou o throttle)
    """

    def __init__(self, semaphore: DynamicSemaphore, max_limit: int, min_limit: int = 1):
        self.semaphore = semaphore
        self.max_limit = max(1, int(max_limit))
        self.min_limit = max(1, min(int(min_limit), self.max_limit))
        self.last_info: dict[str, Any] | None = None
        self.adjustments: list[dict[str, Any]] = []
        self._pending: asyncio.Queue = asyncio.Queue()
        self._consecutive_ok = 0

    # -- entrada de sinais ---------------------------------------------------

    def observe(self, info: dict[str, Any]) -> int:
        """
        Processa um `rate_limit_info`. Síncrono de propósito: é chamado de dentro do
        sink de eventos, que não pode bloquear o produtor. O ajuste real do semáforo é
        enfileirado e aplicado por `apply_pending()` no loop do Scheduler.
        Retorna o novo limite alvo.
        """
        info = dict(info or {})
        self.last_info = info
        status = str(info.get("status") or info.get("state") or "").lower()
        utilization = _extract_utilization(info)

        critical = status in _CRITICAL_STATUSES or (
            utilization is not None and utilization >= CRITICAL_UTILIZATION
        )
        warning = status in _WARNING_STATUSES or (
            utilization is not None and utilization >= WARNING_UTILIZATION
        )

        current = self.semaphore.limit
        if critical:
            target, reason = self.min_limit, "critica"
            self._consecutive_ok = 0
        elif warning:
            target, reason = max(self.min_limit, current // 2), "atencao"
            self._consecutive_ok = 0
        elif status in _OK_STATUSES or utilization is not None:
            self._consecutive_ok += 1
            target, reason = min(self.max_limit, current + 1), "recuperacao"
        else:
            # Payload que não diz nada de útil: não mexe na concorrência.
            return current

        return self._schedule(target, reason, status, utilization)

    def observe_rate_limit_error(self, message: str) -> int:
        """
        Sinal de reforço: o `agy` reporta estouro de cota como texto de erro
        (`[RATE_LIMIT_EXCEEDED]`) e não como `rate_limit_event`. Tratado como crítico.
        """
        self.last_info = {"status": "rejected", "source": "error_message", "message": message}
        self._consecutive_ok = 0
        return self._schedule(self.min_limit, "critica", "rejected", None)

    def _schedule(self, target: int, reason: str, status: str, utilization: float | None) -> int:
        target = max(self.min_limit, min(self.max_limit, int(target)))
        current = self.semaphore.limit
        if target != current:
            self.adjustments.append({
                "from": current,
                "to": target,
                "reason": reason,
                "status": status,
                "utilization": utilization,
            })
            logger.warning(
                "Governor de cota: concorrencia %d -> %d (motivo=%s, status=%s, utilizacao=%s)",
                current, target, reason, status or "-",
                "-" if utilization is None else f"{utilization * 100:.0f}%",
            )
            self._pending.put_nowait(target)
        return target

    # -- aplicação -----------------------------------------------------------

    async def apply_pending(self) -> None:
        """Aplica no semáforo os ajustes enfileirados por `observe()`."""
        target = None
        while not self._pending.empty():
            target = self._pending.get_nowait()
        if target is not None:
            await self.semaphore.set_limit(target)

    def snapshot(self) -> dict[str, Any]:
        """Estado corrente do governor, para o sumário da run e o /health do daemon."""
        return {
            "current_limit": self.semaphore.limit,
            "max_limit": self.max_limit,
            "min_limit": self.min_limit,
            "in_flight": self.semaphore.held,
            "adjustments": list(self.adjustments),
            "last_rate_limit_info": self.last_info,
        }
