"""
Implementação da sessão isolada para o agente Claude Sonnet via Claude CLI (claude).
Executa em subprocesso assíncrono headless, consumindo o leitor NDJSON compartilhado de
BaseSession e normalizando os eventos do Claude CLI (--output-format stream-json --verbose)
para o contrato SessionEvent (docs/MIGRATION.md, Fase 1).
"""

from collections.abc import AsyncIterator

from ..events import SessionEvent, _now_iso
from .base import (
    DEFAULT_HARD_TIMEOUT_SECONDS,
    DEFAULT_IDLE_TIMEOUT_SECONDS,
    BaseSession,
    SessionStreamTimeout,
)


def _normalize_claude_event(raw: dict, task_id: str, stream_deltas: bool = False) -> list[SessionEvent]:
    """
    Mapeia um evento NDJSON bruto do Claude CLI para um ou mais SessionEvent normalizados.
    Quando `stream_deltas=True`, o texto já chega via eventos "stream_event" incrementais
    (seção 1.6) — os blocos de texto/thinking do evento "assistant" completo são então
    omitidos aqui para não duplicar o texto já emitido delta a delta.
    """
    ts = _now_iso()
    raw_type = raw.get("type")
    events: list[SessionEvent] = []

    if raw_type == "system" and raw.get("subtype") == "init":
        data = {
            "session_id": raw.get("session_id"),
            "cwd": raw.get("cwd"),
            "model": raw.get("model"),
            "tools": raw.get("tools"),
            "permission_mode": raw.get("permissionMode"),
            "plugins": raw.get("plugins"),
            "skills": raw.get("skills"),
        }
        events.append(SessionEvent(type="init", task_id=task_id, ts=ts, data=data, raw=raw))

    elif raw_type in ("assistant", "user"):
        message = raw.get("message") or {}
        for block in message.get("content") or []:
            if not isinstance(block, dict):
                continue
            block_type = block.get("type")
            if block_type == "text" and block.get("text"):
                if not stream_deltas:
                    events.append(SessionEvent(type="text", task_id=task_id, ts=ts, data={"text": block["text"]}, raw=raw))
            elif block_type == "thinking" and block.get("thinking"):
                if not stream_deltas:
                    events.append(SessionEvent(type="thinking", task_id=task_id, ts=ts, data={"text": block["thinking"]}, raw=raw))
            elif block_type == "tool_use":
                events.append(SessionEvent(
                    type="tool_use", task_id=task_id, ts=ts,
                    data={"id": block.get("id"), "name": block.get("name"), "input": block.get("input")},
                    raw=raw,
                ))
            elif block_type == "tool_result":
                events.append(SessionEvent(
                    type="tool_result", task_id=task_id, ts=ts,
                    data={
                        "tool_use_id": block.get("tool_use_id"),
                        "content": block.get("content"),
                        "is_error": bool(block.get("is_error", False)),
                    },
                    raw=raw,
                ))

    elif raw_type == "stream_event":
        # Só ocorre com stream_deltas=True (--include-partial-messages): envelope bruto da
        # Messages API da Anthropic (medido em runtime — não documentado nas "stream-json" docs).
        inner = raw.get("event") or {}
        if inner.get("type") == "content_block_delta":
            delta = inner.get("delta") or {}
            if delta.get("type") == "text_delta" and delta.get("text"):
                events.append(SessionEvent(type="text", task_id=task_id, ts=ts, data={"text": delta["text"]}, raw=raw))
            elif delta.get("type") == "thinking_delta" and delta.get("thinking"):
                events.append(SessionEvent(type="thinking", task_id=task_id, ts=ts, data={"text": delta["thinking"]}, raw=raw))
        # message_start/content_block_start/content_block_stop/message_delta/message_stop
        # carregam apenas metadados de framing — sem conteúdo novo para o contrato da Fase 1.

    elif raw_type == "rate_limit_event":
        events.append(SessionEvent(
            type="rate_limit", task_id=task_id, ts=ts,
            data=raw.get("rate_limit_info") or {}, raw=raw,
        ))

    elif raw_type == "result":
        usage_raw = raw.get("usage") or {}
        usage_data = {
            "input_tokens": usage_raw.get("input_tokens"),
            "output_tokens": usage_raw.get("output_tokens"),
            "cache_creation_input_tokens": usage_raw.get("cache_creation_input_tokens"),
            "cache_read_input_tokens": usage_raw.get("cache_read_input_tokens"),
            "total_cost_usd": raw.get("total_cost_usd"),
            "session_id": raw.get("session_id"),
        }
        events.append(SessionEvent(type="usage", task_id=task_id, ts=ts, data=usage_data, raw=raw))

        is_error = bool(raw.get("is_error"))
        if is_error:
            message = str(raw.get("result") or raw.get("subtype") or "Erro reportado pelo Claude CLI")
            events.append(SessionEvent(type="error", task_id=task_id, ts=ts, data={"message": message}, raw=raw))

        events.append(SessionEvent(
            type="result", task_id=task_id, ts=ts,
            data={
                "status": "failed" if is_error else "done",
                "output": raw.get("result", ""),
                "session_id": raw.get("session_id"),
                "total_cost_usd": raw.get("total_cost_usd"),
            },
            raw=raw,
        ))

    # Outros subtypes (system/hook_started, hook_progress, hook_response,
    # post_turn_summary) ficam fora do contrato mínimo da Fase 1 — ignorados.
    return events


class SonnetSession(BaseSession):
    """
    Agente baseado no Claude CLI (`claude`), com streaming NDJSON normalizado.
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
        Dispara o `claude` CLI em modo `--output-format stream-json --verbose` e emite
        SessionEvent conforme as linhas NDJSON chegam.

        `cwd` é o worktree da trilha quando a tarefa é `kind: code`; `permission_mode`
        evita que o agente trave num prompt de permissão sem TTY (MIGRATION.md, 2.4).
        """
        final_prompt = self.format_prompt(prompt, dependency_results)

        cmd = [self.command, "-p", final_prompt, "--output-format", "stream-json", "--verbose"]
        if self.model:
            cmd.extend(["--model", self.model])
        if stream_deltas:
            cmd.append("--include-partial-messages")
        if permission_mode:
            cmd.extend(["--permission-mode", permission_mode])

        idle = idle_timeout_seconds if idle_timeout_seconds is not None else DEFAULT_IDLE_TIMEOUT_SECONDS
        hard = hard_timeout_seconds if hard_timeout_seconds is not None else DEFAULT_HARD_TIMEOUT_SECONDS

        saw_result = False
        returncode = None

        try:
            async for kind, payload in self._stream_ndjson(
                cmd, idle_timeout_seconds=idle, hard_timeout_seconds=hard, cwd=cwd
            ):
                if kind == "stderr":
                    yield SessionEvent(type="log", task_id=task_id, ts=_now_iso(), data={"message": payload})
                elif kind == "returncode":
                    returncode = payload
                elif kind == "stdout_json":
                    for ev in _normalize_claude_event(payload, task_id, stream_deltas=stream_deltas):
                        if ev.type == "result":
                            saw_result = True
                        yield ev
                # "stdout_raw": linha de stdout não-JSON (ex.: aviso informativo) — ignorada.
        except SessionStreamTimeout as timeout_exc:
            yield SessionEvent(
                type="error", task_id=task_id, ts=_now_iso(),
                data={"message": f"Timeout de {timeout_exc.kind} após {timeout_exc.elapsed:.1f}s no Claude CLI."},
            )
            yield SessionEvent(type="result", task_id=task_id, ts=_now_iso(), data={"status": "failed"})
            return
        except Exception as exc:  # noqa: BLE001 - qualquer falha vira SessionEvent de erro, nunca crash do scheduler
            yield SessionEvent(
                type="error", task_id=task_id, ts=_now_iso(),
                data={"message": f"Exceção ao processar stream do Claude CLI ({exc.__class__.__name__}): {exc}"},
            )
            yield SessionEvent(type="result", task_id=task_id, ts=_now_iso(), data={"status": "failed"})
            return

        if not saw_result:
            yield SessionEvent(
                type="error", task_id=task_id, ts=_now_iso(),
                data={"message": f"Claude CLI encerrou (code {returncode}) sem emitir evento 'result'."},
            )
            yield SessionEvent(type="result", task_id=task_id, ts=_now_iso(), data={"status": "failed"})
