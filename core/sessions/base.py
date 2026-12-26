"""
Módulo base para sessões de agentes locais via CLI em subprocessos.
Define o contrato padrão para agentes rodando em modo headless (claude, agy),
incluindo o leitor NDJSON compartilhado de streaming (docs/MIGRATION.md, Fase 1).
"""

import asyncio
import json
import os
import time
from abc import ABC
from collections.abc import AsyncIterator
from dataclasses import dataclass

from ..events import SessionEvent

# O StreamReader padrão do asyncio estoura em 64 KiB (LimitOverrunError); um tool_result
# com arquivo grande passa disso com facilidade (docs/MIGRATION.md, seção 1.3).
NDJSON_STREAM_LIMIT = 16 * 1024 * 1024

# Timeouts padrão de streaming (docs/MIGRATION.md, seção 1.4; espelha config.yaml).
DEFAULT_IDLE_TIMEOUT_SECONDS = 180
DEFAULT_HARD_TIMEOUT_SECONDS = 3600


class SessionStreamTimeout(Exception):
    """
    Levantado pelo leitor NDJSON quando o stream fica `idle_timeout_seconds` sem nenhum
    evento, ou quando `hard_timeout_seconds` (teto absoluto) é atingido.
    """

    def __init__(self, kind: str, elapsed: float):
        self.kind = kind  # "idle" | "hard"
        self.elapsed = elapsed
        super().__init__(f"timeout '{kind}' após {elapsed:.1f}s sem conclusão do stream")


@dataclass
class SessionResult:
    """
    Estrutura padrão de resultado retornado por qualquer sessão de agente.
    status: 'done' em caso de sucesso, ou 'failed' em caso de erro.
    output: texto de resposta gerado pelo modelo (se sucesso).
    error: mensagem descritiva do erro (ou indicação de rate limit) caso ocorra falha.
    """
    status: str
    output: str | None = None
    error: str | None = None

    @property
    def is_success(self) -> bool:
        """Verifica se a execução foi concluída com sucesso."""
        return self.status == "done"


async def _pump_stream(stream: asyncio.StreamReader | None, tag: str, queue: "asyncio.Queue") -> None:
    """
    Lê `stream` linha a linha e empurra para `queue` como ("<tag>", "line", texto).
    Ao fim do stream (ou erro de leitura), empurra ("<tag>", "__eof__", None).
    Rodar isto para stdout e stderr como tasks concorrentes evita o deadlock de ler
    um stream até o fim antes de começar o outro (docs/MIGRATION.md, seção 1.3-b).
    """
    if stream is None:
        await queue.put((tag, "__eof__", None))
        return
    while True:
        try:
            line = await stream.readline()
        except Exception as exc:  # noqa: BLE001 - qualquer falha do StreamReader vira log, nunca crash
            await queue.put((tag, "line", f"[erro de leitura do stream {tag}: {exc}]"))
            await queue.put((tag, "__eof__", None))
            return
        if not line:
            await queue.put((tag, "__eof__", None))
            return
        text = line.decode("utf-8", errors="replace").rstrip("\r\n")
        if text:
            await queue.put((tag, "line", text))


class BaseSession(ABC):
    """
    Interface para sessões de agentes baseados em subprocesso CLI.
    Cada chamada dispara um comando isolado em modo não-interativo (-p / --print),
    sem reter histórico entre tarefas.
    """

    def __init__(self, command: str = "claude", model: str | None = None):
        """
        Inicializa a sessão com o executável da CLI e modelo configurado.
        """
        self.command = command
        self.model = model

    def format_prompt(self, prompt: str, dependency_results: dict[str, str] | None = None) -> str:
        """
        Monta o prompt final injetando estritamente os resultados das dependências imediatas,
        sem adicionar qualquer outro histórico de conversas prévias da mesma run.
        """
        if not dependency_results:
            return prompt

        context_lines = [
            "Contexto de tarefas anteriores das quais esta tarefa depende diretamente:"
        ]
        for dep_id, dep_output in dependency_results.items():
            context_lines.append(f"\n--- Resultado da Tarefa [{dep_id}] ---")
            context_lines.append(dep_output)

        context_lines.append("\n==================================================")
        context_lines.append("Sua tarefa atual a ser executada:")
        context_lines.append(prompt)

        return "\n".join(context_lines)

    async def _stream_ndjson(
        self,
        cmd: list[str],
        idle_timeout_seconds: float | None = None,
        hard_timeout_seconds: float | None = None,
        cwd: str | None = None,
    ) -> AsyncIterator[tuple[str, object]]:
        """
        Executa `cmd` em subprocesso headless e produz tuplas (kind, payload) conforme
        as linhas NDJSON chegam, em tempo real:

          ("stdout_json", dict)  -> uma linha de stdout parseada como JSON
          ("stdout_raw", str)    -> linha de stdout que não é JSON válido (ignorada pelo chamador)
          ("stderr", str)        -> uma linha de stderr (o chamador normaliza para type="log")
          ("returncode", int)    -> código de saída do processo, ao final

        Implementa as três proteções da seção 1.3 do MIGRATION.md: limit=16MiB no
        StreamReader, leitura concorrente de stdout/stderr via tasks, e ambiente/decode
        preparados para Windows (PYTHONIOENCODING=utf-8, errors="replace").

        Levanta SessionStreamTimeout se `idle_timeout_seconds` (tempo sem NENHUM evento)
        ou `hard_timeout_seconds` (teto absoluto) estourarem.

        `cwd` é o diretório de execução do subprocesso — é por aqui que a tarefa `kind:
        code` roda dentro do worktree da sua trilha (docs/MIGRATION.md, Fase 2).
        """
        env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
            limit=NDJSON_STREAM_LIMIT,
            cwd=cwd,
        )
        self._proc = proc

        queue: asyncio.Queue = asyncio.Queue()
        pumps = [
            asyncio.create_task(_pump_stream(proc.stdout, "stdout", queue)),
            asyncio.create_task(_pump_stream(proc.stderr, "stderr", queue)),
        ]
        open_streams = {"stdout", "stderr"}
        start = time.monotonic()

        try:
            while open_streams:
                wait_for = idle_timeout_seconds
                if hard_timeout_seconds is not None:
                    remaining_hard = hard_timeout_seconds - (time.monotonic() - start)
                    if remaining_hard <= 0:
                        raise SessionStreamTimeout("hard", time.monotonic() - start)
                    wait_for = remaining_hard if wait_for is None else min(wait_for, remaining_hard)

                try:
                    tag, kind, payload = await asyncio.wait_for(queue.get(), timeout=wait_for)
                except asyncio.TimeoutError:
                    elapsed = time.monotonic() - start
                    if hard_timeout_seconds is not None and elapsed >= hard_timeout_seconds - 0.01:
                        raise SessionStreamTimeout("hard", elapsed)
                    raise SessionStreamTimeout("idle", elapsed)

                if kind == "__eof__":
                    open_streams.discard(tag)
                    continue

                if tag == "stderr":
                    yield ("stderr", payload)
                    continue

                try:
                    yield ("stdout_json", json.loads(payload))
                except json.JSONDecodeError:
                    yield ("stdout_raw", payload)

            returncode = await proc.wait()
            yield ("returncode", returncode)
        finally:
            for p in pumps:
                if not p.done():
                    p.cancel()
            if proc.returncode is None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
                try:
                    await proc.wait()
                except Exception:  # noqa: BLE001, S110 - cleanup best-effort, não deve mascarar a exceção original
                    pass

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
        Async generator de SessionEvent normalizado (docs/MIGRATION.md, seção 1.1/1.2).
        Ponto de extensão implementado por cada provedor (sonnet.py, gemini.py); a
        leitura NDJSON de baixo nível é compartilhada via `_stream_ndjson`.
        """
        raise NotImplementedError("Provedor de sessão deve implementar execute_stream().")
        yield  # pragma: no cover - mantém a assinatura como async generator

    async def send_input(self, text: str) -> bool:
        """
        Escreve um texto diretamente no stdin do subprocesso da CLI em execução, caso
        o agente esteja bloqueado esperando input do usuário (ferramentas interativas).
        """
        if not hasattr(self, "_proc") or self._proc is None:
            return False
        if self._proc.returncode is not None:
            return False
        if self._proc.stdin is not None:
            try:
                self._proc.stdin.write(f"{text}\n".encode("utf-8"))
                await self._proc.stdin.drain()
                return True
            except Exception:
                # Caso o stdin já esteja quebrado/fechado
                pass
        return False

    async def execute(
        self,
        prompt: str,
        dependency_results: dict[str, str] | None = None,
        timeout_seconds: int | None = None,
        task_id: str = "",
        idle_timeout_seconds: float | None = None,
        hard_timeout_seconds: float | None = None,
        cwd: str | None = None,
        permission_mode: str | None = None,
    ) -> SessionResult:
        """
        `execute()` é o dreno de `execute_stream()` (docs/MIGRATION.md, seção 1.2) —
        preserva o contrato anterior (tests/test_smoke.py, cli.py) sem alteração de shape.
        """
        out: list[str] = []
        err: str | None = None
        status = "failed"
        async for ev in self.execute_stream(
            prompt,
            dependency_results=dependency_results,
            timeout_seconds=timeout_seconds,
            task_id=task_id,
            idle_timeout_seconds=idle_timeout_seconds,
            hard_timeout_seconds=hard_timeout_seconds,
            cwd=cwd,
            permission_mode=permission_mode,
        ):
            if ev.type == "text":
                out.append(ev.data["text"])
            elif ev.type == "result":
                status = ev.data["status"]
            elif ev.type == "error":
                err = ev.data["message"]
        return SessionResult(status=status, output="".join(out), error=err)
