"""
Módulo do Scheduler de execução assíncrona do DAG de tarefas.

Orquestra o disparo contínuo orientado a conclusão (asyncio.wait com FIRST_COMPLETED),
controle de concorrência com semáforo dinâmico governado por cota, propagação de
bloqueio de dependências e atualização de estado no SQLite.

Agentes operam através de chamadas headless aos CLIs locais (claude, agy), consumidos
via `execute_stream()` — cada SessionEvent é publicado no barramento e persistido pela
política de dois níveis (docs/MIGRATION.md, seção 3.2). Tarefas `kind: code` rodam dentro
do worktree da sua trilha (Fase 2) e as trilhas são integradas ao fim da run.
"""

import asyncio
import hashlib
import logging
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from . import worktree as worktree_mod
from .events import SessionEvent, _now_iso
from .governor import DynamicSemaphore, QuotaGovernor
from .sessions import GeminiSession, SessionResult, SonnetSession
from .sink import EventSink
from .state import (
    get_all_tasks,
    get_ready_tasks,
    get_task_outputs,
    mark_blocked_tasks,
    record_task_telemetry,
    update_task_status,
)

logger = logging.getLogger("geppetto.scheduler")

# docs/FINDINGS.md, seção 2.3: no Windows o `git worktree add` estoura com
# "fatal: '$GIT_DIR' too big" muito antes do limite de 260 chars do caminho, porque o
# nome da trilha entra em $GIT_DIR/worktrees/<name>/gitdir. Encurtamos aqui, no ponto de
# junção, em vez de mudar o contrato de core/worktree.py.
MAX_TRACK_NAME_LEN = 50


def sanitize_track_name(track: str) -> str:
    """
    Devolve um nome de trilha seguro para virar branch e diretório de worktree.
    Nomes longos viram `<prefixo de 30>_<sha256[:8]>`, determinístico entre runs.
    Levanta ValueError se o nome começar com '-': sem isso ele viraria opção do git.
    """
    safe = "".join(c if (c.isalnum() or c in "-_") else "_" for c in str(track)) or "track"
    if safe.startswith("-"):
        raise ValueError(f"Nome de trilha recusado: {track!r} (não pode começar com '-')")
    if len(safe) <= MAX_TRACK_NAME_LEN:
        return safe
    digest = hashlib.sha256(str(track).encode("utf-8")).hexdigest()[:8]
    return f"{safe[:30]}_{digest}"


class Scheduler:
    """
    Controlador do ciclo de execução do grafo de tarefas de uma run.
    """

    def __init__(
        self,
        run_id: str,
        db_path: Path,
        config: Dict[str, Any],
        on_task_update: Optional[Callable[[Dict[str, Any]], None]] = None,
        run_dir: Optional[Path] = None,
        repo_path: Optional[Path] = None,
        base_ref: Optional[str] = None,
        bus: Optional[Any] = None,
        continuous_mode: Optional[bool] = None,
    ):
        self.run_id = run_id
        self.db_path = Path(db_path)
        self.config = config
        self.on_task_update = on_task_update
        self.run_dir = Path(run_dir) if run_dir else self.db_path.parent

        # Extração de parâmetros de execução e comandos da configuração
        execution_cfg = config.get("execution", {})
        self.max_parallel_tasks = execution_cfg.get("max_parallel_tasks", 2)
        self.timeout_seconds = execution_cfg.get("task_timeout_seconds", 300)
        self.idle_timeout_seconds = execution_cfg.get("idle_timeout_seconds", 180)
        self.hard_timeout_seconds = execution_cfg.get("hard_timeout_seconds", 3600)
        self.permission_mode = execution_cfg.get("permission_mode", "acceptEdits")

        # Configurações de comandos e modelos
        self.commands = config.get("commands", {})
        self.models_cfg = config.get("models", {})

        # Worktrees por trilha (Fase 2)
        worktree_cfg = config.get("worktree", {}) or {}
        self.worktrees_enabled = bool(worktree_cfg.get("enabled", False))
        self.worktree_root = worktree_cfg.get("root")
        self.repo_path = Path(repo_path) if repo_path else Path.cwd()
        self.base_ref = base_ref or worktree_cfg.get("base_ref", "main")

        # Semáforo dinâmico + governor de cota: o limite encolhe ao primeiro sinal de
        # rate limit em vez de deixar a task falhar com [RATE_LIMIT_EXCEEDED].
        self.semaphore = DynamicSemaphore(self.max_parallel_tasks)
        self.governor = QuotaGovernor(self.semaphore, max_limit=self.max_parallel_tasks)

        # Sink de eventos: dois níveis de persistência + fan-out no barramento.
        self.sink = EventSink(
            run_id=run_id,
            run_dir=self.run_dir,
            bus=bus,
            on_rate_limit=self.governor.observe,
        )

        # asyncio.Task em voo por task_id — é o que torna POST /tasks/{id}/interrupt
        # capaz de matar o subprocesso de verdade, e não só mudar o status no banco.
        self._in_flight: Dict[str, asyncio.Task] = {}
        self.active_sessions: Dict[str, Any] = {}

        # Trilhas resolvidas na preparação da run: {task_id: (track, worktree_path)}
        self.tracks: Dict[str, Optional[str]] = {}
        self.track_paths: Dict[str, Path] = {}
        self.integration_report: Optional[worktree_mod.IntegrationReport] = None

        # Controle de modo interativo
        if continuous_mode is not None:
            self.continuous_mode = continuous_mode
        else:
            self.continuous_mode = bool(config.get("continuous_mode", False))
        self.new_tasks_event = asyncio.Event()

    # ------------------------------------------------------------------
    # Notificação e criação de sessões
    # ------------------------------------------------------------------

    def _notify(self, task: Dict[str, Any]) -> None:
        """Dispara callback de interface/terminal caso fornecido."""
        if self.on_task_update:
            self.on_task_update(task)

    async def _emit_status(self, task: Dict[str, Any]) -> None:
        """
        Publica a mudança de status como evento estrutural. É o que permite a uma UI
        externa acompanhar o grid de tarefas sem depender do callback in-process.
        """
        await self.sink.emit(SessionEvent(
            type="status_change",
            task_id=str(task.get("task_id", "")),
            ts=_now_iso(),
            data={
                "status": task.get("status"),
                "agent": task.get("agent"),
                "kind": task.get("kind"),
                "track": task.get("track"),
                "cwd": task.get("cwd"),
            },
        ))
        self._notify(task)

    def _create_session(self, agent: str):
        """
        Instancia a sessão isolada para o agente especificado via CLI.
        """
        agent = agent.lower()
        roles = {
            "sonnet": ("executor", "claude", "sonnet"),
            "gemini": ("general_executor", "agy", "default"),
        }
        if agent not in roles:
            raise ValueError(f"Agente não suportado: '{agent}'")
        role, default_cli, default_model = roles[agent]
        configured = self.models_cfg.get(role) or self.models_cfg.get(agent, {})
        cli = configured.get("cli", default_cli)
        command = self.commands.get(cli, cli)
        model = configured.get("model", default_model)
        adapter = configured.get("adapter")
        if adapter is None:
            adapter = "agy" if Path(str(cli)).stem.lower() in ("agy", "gemini") else "claude"
        session_class = GeminiSession if adapter == "agy" else SonnetSession
        return session_class(command=command, model=model)

    # ------------------------------------------------------------------
    # Fase 2 — trilhas e worktrees
    # ------------------------------------------------------------------

    async def prepare_tracks(self) -> Dict[str, Optional[str]]:
        """
        Resolve a trilha de cada tarefa (`resolve_tracks`) e cria um worktree por trilha
        `code`. Persiste `track` e `cwd` em cada task, que é o que o daemon usa depois
        para servir `/tasks/{id}/diff`.

        Tarefas `kind: text` não recebem worktree: rodam no repositório em modo leitura.
        """
        tasks = await get_all_tasks(self.db_path, self.run_id)
        if not tasks:
            return {}

        # resolve_tracks é função pura sobre o shape do plano ("id"), não o da tabela.
        plan_shape = [
            {
                "id": t["task_id"],
                "kind": t.get("kind") or "text",
                "depends_on": t.get("depends_on") or [],
            }
            for t in tasks
        ]
        resolved = worktree_mod.resolve_tracks(plan_shape)

        self.tracks = {}
        for t in tasks:
            task_id = t["task_id"]
            raw_track = resolved.get(task_id)
            try:
                self.tracks[task_id] = sanitize_track_name(raw_track) if raw_track else None
            except ValueError as exc:
                # Trilha recusada nunca chega ao git: a tarefa cai para o repositório base, como numa
                # falha de worktree, e o motivo fica registrado como evento de erro da run.
                logger.error("Trilha recusada para a tarefa %s: %s", task_id, exc)
                self.tracks[task_id] = None
                await self.sink.emit(SessionEvent(
                    type="error",
                    task_id=task_id,
                    ts=_now_iso(),
                    data={"message": str(exc)},
                ))

        if not self.worktrees_enabled:
            if any(self.tracks.values()):
                logger.info(
                    "Trilhas resolvidas mas worktree.enabled=false — tarefas 'code' rodarão no repositório."
                )
            return self.tracks

        distinct_tracks = sorted({tr for tr in self.tracks.values() if tr})
        for track in distinct_tracks:
            try:
                path = await worktree_mod.create_track(
                    repo=self.repo_path,
                    run_id=self.run_id,
                    track=track,
                    base_ref=self.base_ref,
                    root=self.worktree_root,
                )
                self.track_paths[track] = path
                logger.info("Trilha '%s' criada em %s", track, path)
            except (RuntimeError, OSError, ValueError) as exc:
                # Falha de worktree não derruba a run: a trilha cai para o repositório
                # base e o motivo fica registrado como evento de erro da run.
                logger.error("Falha ao criar worktree da trilha '%s': %s", track, exc)
                await self.sink.emit(SessionEvent(
                    type="error",
                    task_id="",
                    ts=_now_iso(),
                    data={"message": f"Falha ao criar worktree da trilha '{track}': {exc}"},
                ))

        # Persiste track/cwd por tarefa
        for task_id, track in self.tracks.items():
            cwd = str(self.track_paths[track]) if track and track in self.track_paths else None
            await record_task_telemetry(
                self.db_path, self.run_id, task_id, track=track, cwd=cwd
            )

        return self.tracks

    def _cwd_for(self, task: Dict[str, Any]) -> Optional[str]:
        """Diretório de execução da tarefa: o worktree da sua trilha, se houver."""
        track = self.tracks.get(task["task_id"]) or task.get("track")
        if track and track in self.track_paths:
            return str(self.track_paths[track])
        cwd = task.get("cwd")
        return str(cwd) if cwd else None

    async def integrate(self) -> Optional[worktree_mod.IntegrationReport]:
        """
        Merge sequencial das trilhas no repositório base ao fim da run.
        Conflito não é erro fatal: a branch fica viva e a tarefa correspondente é
        marcada como `conflict` (docs/MIGRATION.md, 2.3).
        """
        if not self.worktrees_enabled or not self.track_paths:
            return None

        # O agente edita a árvore do worktree mas não commita. Sem este passo a branch da
        # trilha continua em base_ref e o merge seguinte seria um no-op que reportaria
        # "sucesso" sem ter integrado nada (medido na run de aceite de 2026-09-15).
        committed: list[str] = []
        for track in sorted(self.track_paths):
            task_ids = [tid for tid, tr in self.tracks.items() if tr == track]
            message = (
                f"geppetto({self.run_id}): trilha {track}"
                + (f" [{', '.join(sorted(task_ids))}]" if task_ids else "")
            )
            try:
                if await worktree_mod.commit_track(self.track_paths[track], message):
                    committed.append(track)
            except (RuntimeError, OSError) as exc:
                logger.error("Falha ao commitar a trilha '%s': %s", track, exc)
                await self.sink.emit(SessionEvent(
                    type="error", task_id="", ts=_now_iso(),
                    data={"message": f"Falha ao commitar a trilha '{track}': {exc}"},
                ))

        if not committed:
            logger.info("Nenhuma trilha produziu alterações — integração dispensada.")
            return None

        branches = [f"geppetto/{self.run_id}/{track}" for track in committed]
        report = await worktree_mod.integrate(self.repo_path, branches)
        self.integration_report = report

        # Tarefas cuja trilha conflitou entram em status 'conflict'.
        conflicted_tracks = {
            b.rsplit("/", 1)[-1] for b in report.conflicts
        }
        if conflicted_tracks:
            for task_id, track in self.tracks.items():
                if track in conflicted_tracks:
                    await update_task_status(
                        self.db_path, self.run_id, task_id, "conflict",
                        result=(
                            f"Trilha '{track}' conflitou na integração; branch "
                            f"geppetto/{self.run_id}/{track} mantida para resolução manual."
                        ),
                    )

        await self.sink.emit(SessionEvent(
            type="status_change",
            task_id="",
            ts=_now_iso(),
            data={
                "scope": "run",
                "status": "integrated" if report.success else "integrated_with_conflicts",
                "merged_branches": report.merged_branches,
                "conflicts": report.conflicts,
                "conflict_files": report.conflict_files,
                "errors": report.errors,
            },
        ))
        return report

    # ------------------------------------------------------------------
    # Execução de uma tarefa
    # ------------------------------------------------------------------

    async def _execute_single_task(self, task: Dict[str, Any]) -> None:
        """
        Executa uma única tarefa dentro dos limites do semáforo dinâmico, consumindo
        `execute_stream()` evento a evento: cada SessionEvent é publicado no barramento e
        persistido pela política de dois níveis antes de o próximo chegar.
        """
        task_id = task["task_id"]
        agent = task["agent"]

        current = asyncio.current_task()
        if current is not None:
            self._in_flight[task_id] = current

        await self.semaphore.acquire()
        try:
            # 1. Atualiza status para 'running'
            await update_task_status(
                db_path=self.db_path,
                run_id=self.run_id,
                task_id=task_id,
                status="running",
            )
            task["status"] = "running"
            task["track"] = self.tracks.get(task_id) or task.get("track")
            task["cwd"] = self._cwd_for(task)
            await self._emit_status(task)

            # 2. Coleta saídas das dependências satisfeitas
            dep_results = await get_task_outputs(
                db_path=self.db_path,
                run_id=self.run_id,
                task_ids=task["depends_on"],
            )

            # 3. Consome o stream do agente
            exec_result = await self._drain_stream(task, agent, dep_results)

            # 4. Grava resultado final no SQLite
            final_status = exec_result.status
            final_text = exec_result.output if exec_result.status == "done" else exec_result.error

            await update_task_status(
                db_path=self.db_path,
                run_id=self.run_id,
                task_id=task_id,
                status=final_status,
                result=final_text,
            )

            task["status"] = final_status
            task["result"] = final_text
            await self._emit_status(task)
        except asyncio.CancelledError:
            # Interrupção externa: o subprocesso já morreu com o generator; só registra.
            await update_task_status(
                db_path=self.db_path,
                run_id=self.run_id,
                task_id=task_id,
                status="cancelled",
                result="Interrompida por solicitação externa.",
            )
            task["status"] = "cancelled"
            await self._emit_status(task)
            raise
        finally:
            self._in_flight.pop(task_id, None)
            await self.semaphore.release()

    def cancel_task(self, task_id: str) -> bool:
        """
        Cancela a execução em voo de uma tarefa. O `finally` de `_stream_ndjson` mata o
        subprocesso, então cancelar a asyncio.Task encerra o agente de fato.
        Retorna False se a tarefa não estiver em execução.
        """
        running = self._in_flight.get(task_id)
        if running is None or running.done():
            return False
        running.cancel()
        return True

    async def send_input_to_task(self, task_id: str, text: str) -> bool:
        """
        Envia texto pelo stdin do subprocesso da sessão da tarefa em execução, caso aplicável.
        """
        session = self.active_sessions.get(task_id)
        if session and hasattr(session, "send_input"):
            return await session.send_input(text)
        return False

    async def _drain_stream(
        self,
        task: Dict[str, Any],
        agent: str,
        dep_results: Dict[str, str],
    ) -> SessionResult:
        """
        Itera `execute_stream()`, despachando cada evento para o sink e extraindo do
        stream o que precisa ser persistido em colunas: texto de saída, telemetria de
        `usage` e o `session_id` (que habilita `--resume` num retry futuro).
        """
        task_id = task["task_id"]
        output_parts: list[str] = []
        error_message: Optional[str] = None
        status = "failed"

        try:
            session = self._create_session(agent)
            self.active_sessions[task_id] = session
        except Exception as exc:  # noqa: BLE001 - agente desconhecido não derruba a run
            message = f"Exceção inesperada na inicialização do agente CLI: {exc}"
            await self.sink.emit(SessionEvent(
                type="error", task_id=task_id, ts=_now_iso(), data={"message": message}
            ))
            return SessionResult(status="failed", output=None, error=message)

        cwd = self._cwd_for(task)

        try:
            async for event in session.execute_stream(
                prompt=task["prompt"],
                dependency_results=dep_results,
                timeout_seconds=self.timeout_seconds,
                task_id=task_id,
                idle_timeout_seconds=self.idle_timeout_seconds,
                hard_timeout_seconds=self.hard_timeout_seconds,
                cwd=cwd,
                permission_mode=self.permission_mode if cwd else None,
            ):
                await self.sink.emit(event)

                if event.type == "text":
                    output_parts.append(event.data.get("text", ""))
                elif event.type == "usage":
                    await record_task_telemetry(
                        self.db_path, self.run_id, task_id, usage=event.data
                    )
                elif event.type == "init":
                    await record_task_telemetry(
                        self.db_path, self.run_id, task_id,
                        session_id=event.data.get("session_id"),
                        model=event.data.get("model"),
                    )
                elif event.type == "error":
                    error_message = event.data.get("message")
                    # Backstop do governor: o agy reporta cota estourada como texto de
                    # erro, não como rate_limit_event (core/sessions/gemini.py).
                    if error_message and "[RATE_LIMIT_EXCEEDED]" in error_message:
                        self.governor.observe_rate_limit_error(error_message)
                elif event.type == "result":
                    status = event.data.get("status", "failed")
                    if event.data.get("session_id"):
                        await record_task_telemetry(
                            self.db_path, self.run_id, task_id,
                            session_id=event.data["session_id"],
                        )
                    # Algumas CLIs entregam o texto final só no evento result.
                    if not output_parts and event.data.get("output"):
                        output_parts.append(str(event.data["output"]))
        except Exception as exc:  # noqa: BLE001 - falha do provedor vira task failed, não crash da run
            message = f"Exceção ao consumir stream do agente ({exc.__class__.__name__}): {exc}"
            logger.exception("Falha ao consumir stream da task %s", task_id)
            await self.sink.emit(SessionEvent(
                type="error", task_id=task_id, ts=_now_iso(), data={"message": message}
            ))
            return SessionResult(status="failed", output="".join(output_parts), error=message)
        finally:
            self.active_sessions.pop(task_id, None)

        return SessionResult(
            status=status,
            output="".join(output_parts),
            error=error_message,
        )

    # ------------------------------------------------------------------
    # Loop principal
    # ------------------------------------------------------------------

    async def add_tasks(self, tasks: List[Dict[str, Any]]) -> None:
        """
        Adiciona novas tarefas geradas dinamicamente ao grafo no SQLite
        e acorda o loop do scheduler caso ele estivesse ocioso.
        """
        from .state import insert_tasks
        await insert_tasks(self.db_path, self.run_id, tasks)
        self.new_tasks_event.set()

    async def run(self) -> List[Dict[str, Any]]:
        """
        Loop principal do scheduler, com despacho contínuo orientado a conclusão:
        - Prepara as trilhas/worktrees da run.
        - Marca tarefas bloqueadas.
        - Identifica e dispara tarefas prontas ainda não despachadas (o semáforo segura o excesso).
        - Aplica os ajustes de concorrência pedidos pelo governor de cota.
        - Aguarda a PRIMEIRA tarefa em andamento concluir (asyncio.wait + FIRST_COMPLETED) e
          reavalia o grafo imediatamente — não espera o lote inteiro como o `gather` fazia.
        - Repete até que todas as tarefas atinjam estado terminal, e então integra as trilhas.
        """
        terminal_statuses = {"done", "failed", "blocked", "cancelled", "conflict"}
        pending: set[asyncio.Task] = set()
        dispatched_ids: set[str] = set()

        await self.prepare_tracks()

        try:
            while True:
                # Passo 0: aplica reduções/recuperações de concorrência pedidas pelo governor
                await self.governor.apply_pending()

                # Passo 1: Propaga bloqueios de tarefas cujas dependências falharam
                newly_blocked_ids = await mark_blocked_tasks(self.db_path, self.run_id)
                if newly_blocked_ids:
                    all_tasks = await get_all_tasks(self.db_path, self.run_id)
                    for t in all_tasks:
                        if t["task_id"] in newly_blocked_ids:
                            await self._emit_status(t)

                # Passo 2: Dispara tarefas prontas que ainda não foram despachadas nesta run.
                # O semáforo em _execute_single_task segura o excesso além do limite corrente;
                # já criar a Task aqui é o que garante que o slot seja ocupado assim que abrir,
                # sem esperar o loop reavaliar get_ready_tasks() a cada conclusão.
                ready_tasks = await get_ready_tasks(self.db_path, self.run_id)
                for task in ready_tasks:
                    if task["task_id"] in dispatched_ids:
                        continue
                    dispatched_ids.add(task["task_id"])
                    pending.add(asyncio.create_task(self._execute_single_task(task)))

                if pending:
                    done, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
                    for d in done:
                        d.result()  # propaga exceção real, não engole
                    continue

                # Passo 3: nada rodando e nada pronto — avalia se terminou ou há deadlock
                all_current_tasks = await get_all_tasks(self.db_path, self.run_id)
                all_terminal = all(t["status"] in terminal_statuses for t in all_current_tasks)

                if all_terminal:
                    if self.continuous_mode:
                        # Emite um evento vazio avisando que a run está ociosa
                        await self.sink.emit(SessionEvent(
                            type="status_change", task_id="", ts=_now_iso(),
                            data={"scope": "run", "status": "idle"}
                        ))
                        await self.new_tasks_event.wait()
                        self.new_tasks_event.clear()
                        continue
                    else:
                        break

                # Se não há prontas, nada em andamento e nem todas terminaram, há deadlock ou
                # bloqueio pendente. Marca o restante como bloqueado para evitar loop infinito.
                stuck_tasks = [t for t in all_current_tasks if t["status"] not in terminal_statuses]
                for stuck in stuck_tasks:
                    await update_task_status(
                        db_path=self.db_path,
                        run_id=self.run_id,
                        task_id=stuck["task_id"],
                        status="blocked",
                        result="Bloqueada por impossibilidade de resolução de dependências no grafo.",
                    )
                    stuck["status"] = "blocked"
                    await self._emit_status(stuck)

                break
        finally:
            # Tarefas ainda vivas (cancelamento externo da run) não podem vazar.
            for p in pending:
                p.cancel()
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)

        await self.integrate()

        return await get_all_tasks(self.db_path, self.run_id)
