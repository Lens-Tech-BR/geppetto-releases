"""
Implementação da sessão isolada para o agente Gemini via Antigravity CLI (agy).
Mesmo tratamento de streaming do SonnetSession (leitor NDJSON compartilhado de BaseSession,
proteções da seção 1.3, timeouts da 1.4) — a UI nunca distingue os dois provedores porque
ambos emitem o mesmo contrato SessionEvent (docs/MIGRATION.md, Fase 1).

Normalização medida em runtime (não assumida) contra o agy instalado nesta máquina: o shape
NDJSON do agy usa a chave raiz "event" (não "type" como o Claude CLI), envelopando o conteúdo
em "init" / "step_update" / "result". Deltas de texto chegam incondicionalmente via
step_update.step_type == "agent_response" (o agy não expõe um equivalente confirmado ao
--include-partial-messages do Claude — por isso `stream_deltas` não altera o cmd do agy).
"""

from collections.abc import AsyncIterator

from ..events import SessionEvent, _now_iso
from .base import (
    DEFAULT_HARD_TIMEOUT_SECONDS,
    DEFAULT_IDLE_TIMEOUT_SECONDS,
    BaseSession,
    SessionStreamTimeout,
)

# Padrões textuais associados a estouro de limite de cota / rate limit OAuth no CLI
RATE_LIMIT_KEYWORDS = [
    "rate limit",
    "rate_limit",
    "quota",
    "resource exhausted",
    "429",
    "too many requests",
    "limit reached",
    "usage limit",
    "exceeded",
    "capacity",
]


def _check_rate_limit(text: str) -> bool:
    """Verifica se o texto do erro indica estouro de limites/cota OAuth."""
    text_lower = text.lower()
    return any(kw in text_lower for kw in RATE_LIMIT_KEYWORDS)


def _normalize_agy_usage(usage_raw: dict, session_id: str | None) -> dict:
    """Mapeia o shape de usage do agy (input_tokens/output_tokens/cache_read_tokens/
    thinking_tokens, sem custo em dólar — cota de assinatura) para o contrato comum."""
    return {
        "input_tokens": usage_raw.get("input_tokens"),
        "output_tokens": usage_raw.get("output_tokens"),
        "cache_creation_input_tokens": None,
        "cache_read_input_tokens": usage_raw.get("cache_read_tokens"),
        "total_cost_usd": None,
        "session_id": session_id,
        "thinking_tokens": usage_raw.get("thinking_tokens"),
    }


def _normalize_agy_event(raw: dict, task_id: str) -> list[SessionEvent]:
    """Mapeia um evento NDJSON bruto do agy (chave raiz "event") para SessionEvent."""
    ts = _now_iso()
    event_kind = raw.get("event")
    events: list[SessionEvent] = []

    if event_kind == "init":
        init_info = raw.get("init") or {}
        data = {
            "session_id": raw.get("conversation_id"),
            "cwd": init_info.get("cwd"),
            "model": None,
            "tools": init_info.get("tools"),
            "permission_mode": init_info.get("permission_mode"),
            "plugins": None,
            "skills": None,
        }
        events.append(SessionEvent(type="init", task_id=task_id, ts=ts, data=data, raw=raw))

    elif event_kind == "step_update":
        step = raw.get("step_update") or {}
        step_type = step.get("step_type")
        state = step.get("state")

        if step_type == "agent_response":
            text = step.get("text_delta")
            if text:
                events.append(SessionEvent(type="text", task_id=task_id, ts=ts, data={"text": text}, raw=raw))
            usage_raw = step.get("usage")
            if usage_raw:
                events.append(SessionEvent(
                    type="usage", task_id=task_id, ts=ts,
                    data=_normalize_agy_usage(usage_raw, raw.get("conversation_id")),
                    raw=raw,
                ))

        elif step_type == "tool":
            tool_info = step.get("tool_info") or {}
            step_id = str(step.get("step_index")) if step.get("step_index") is not None else None
            if state == "ACTIVE":
                events.append(SessionEvent(
                    type="tool_use", task_id=task_id, ts=ts,
                    data={"id": step_id, "name": step.get("tool_name"), "input": tool_info.get("parameters")},
                    raw=raw,
                ))
            elif state in ("DONE", "ERROR"):
                is_error = state == "ERROR"
                content = tool_info.get("result")
                if content is None:
                    content = tool_info.get("output")
                if content is None and is_error:
                    content = (tool_info.get("error") or {}).get("message")
                events.append(SessionEvent(
                    type="tool_result", task_id=task_id, ts=ts,
                    data={"tool_use_id": step_id, "content": content, "is_error": is_error},
                    raw=raw,
                ))
        # step_type == "user_input": eco do prompt, sem conteúdo novo — ignorado.

    elif event_kind == "rate_limit_event":
        events.append(SessionEvent(
            type="rate_limit", task_id=task_id, ts=ts,
            data=raw.get("rate_limit_info") or {}, raw=raw,
        ))

    elif event_kind == "result":
        result = raw.get("result") or {}
        usage_raw = result.get("usage") or {}
        events.append(SessionEvent(
            type="usage", task_id=task_id, ts=ts,
            data=_normalize_agy_usage(usage_raw, result.get("conversation_id")),
            raw=raw,
        ))

        status_val = str(result.get("status", "")).upper()
        is_error = status_val != "SUCCESS"
        if is_error:
            message = str(result.get("error") or result.get("response") or f"Falha reportada pelo agy (status={status_val})")
            if _check_rate_limit(message):
                message = f"[RATE_LIMIT_EXCEEDED] {message}"
            events.append(SessionEvent(type="error", task_id=task_id, ts=ts, data={"message": message}, raw=raw))

        events.append(SessionEvent(
            type="result", task_id=task_id, ts=ts,
            data={
                "status": "failed" if is_error else "done",
                "output": result.get("response", ""),
                "session_id": result.get("conversation_id"),
                "total_cost_usd": None,
            },
            raw=raw,
        ))

    elif event_kind == "error":
        events.append(SessionEvent(
            type="error", task_id=task_id, ts=ts,
            data={"message": str(raw.get("message") or raw)}, raw=raw,
        ))

    return events


class GeminiSession(BaseSession):
    """
    Agente baseado no Antigravity CLI (`agy`), com streaming NDJSON normalizado.
    """

    async def execute_stream(
        self,
        prompt: str,
        dependency_results: dict[str, str] | None = None,
        timeout_seconds: int | None = None,
        task_id: str = "",
        idle_timeout_seconds: float | None = None,
        hard_timeout_seconds: float | None = None,
        stream_deltas: bool = False,
        cwd: str | None = None,
        permission_mode: str | None = None,
    ) -> AsyncIterator[SessionEvent]:
        """
        Dispara o `agy` CLI em modo `--output-format stream-json` e emite SessionEvent
        conforme as linhas NDJSON chegam, no mesmo contrato do SonnetSession. O agy já
        emite texto incrementalmente por padrão (medido em runtime); `stream_deltas` é
        aceito por simetria de interface mas não altera o cmd (flag não confirmada no agy).

        Sobre `cwd`: docs/FINDINGS.md, seção 1 — o agy roda nativamente dentro de um git
        worktree via `cwd` (Teste 3), mas passar também `--add-dir <cwd>` faz o workspace
        ser reconhecido de imediato, sem a busca recursiva que estourou timeout no Teste 1.
        Por isso mandamos os dois. `permission_mode` não tem equivalente no agy (o controle
        é a flag `--dangerously-skip-permissions`), então é aceito e ignorado.
        """
        final_prompt = self.format_prompt(prompt, dependency_results)

        cmd = [self.command]
        if cwd:
            cmd.extend(["--add-dir", str(cwd)])
        cmd.extend(["-p", final_prompt, "--output-format", "stream-json"])
        if self.model and self.model != "default":
            cmd.extend(["--model", self.model])
        if permission_mode:
            cmd.extend(["--dangerously-skip-permissions"])

        idle = idle_timeout_seconds if idle_timeout_seconds is not None else DEFAULT_IDLE_TIMEOUT_SECONDS
        hard = hard_timeout_seconds if hard_timeout_seconds is not None else DEFAULT_HARD_TIMEOUT_SECONDS

        saw_result = False
        returncode = None
        log_lines: list[str] = []

        try:
            async for kind, payload in self._stream_ndjson(
                cmd, idle_timeout_seconds=idle, hard_timeout_seconds=hard, cwd=cwd
            ):
                if kind == "stderr":
                    log_lines.append(payload)
                    yield SessionEvent(type="log", task_id=task_id, ts=_now_iso(), data={"message": payload})
                elif kind == "returncode":
                    returncode = payload
                elif kind == "stdout_json":
                    for ev in _normalize_agy_event(payload, task_id):
                        if ev.type == "result":
                            saw_result = True
                        yield ev
                # "stdout_raw": linha de stdout não-JSON (o agy mistura avisos em texto puro
                # no stdout quando uma permissão é negada em modo headless) — ignorada.
        except SessionStreamTimeout as timeout_exc:
            yield SessionEvent(
                type="error", task_id=task_id, ts=_now_iso(),
                data={"message": f"Timeout de {timeout_exc.kind} após {timeout_exc.elapsed:.1f}s no Antigravity CLI."},
            )
            yield SessionEvent(type="result", task_id=task_id, ts=_now_iso(), data={"status": "failed"})
            return
        except Exception as exc:  # noqa: BLE001 - qualquer falha vira SessionEvent de erro, nunca crash do scheduler
            yield SessionEvent(
                type="error", task_id=task_id, ts=_now_iso(),
                data={"message": f"Exceção ao processar stream do Antigravity CLI ({exc.__class__.__name__}): {exc}"},
            )
            yield SessionEvent(type="result", task_id=task_id, ts=_now_iso(), data={"status": "failed"})
            return

        if not saw_result:
            raw_error = "\n".join(log_lines) or f"Processo encerrou com código {returncode}"
            if _check_rate_limit(raw_error):
                message = f"[RATE_LIMIT_EXCEEDED] Limite de requisições/OAuth atingido no Antigravity CLI: {raw_error}"
            else:
                message = f"Antigravity CLI (agy) encerrou (code {returncode}) sem emitir evento 'result': {raw_error}"
            yield SessionEvent(type="error", task_id=task_id, ts=_now_iso(), data={"message": message})
            yield SessionEvent(type="result", task_id=task_id, ts=_now_iso(), data={"status": "failed"})
