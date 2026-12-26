"""
Testes dos pontos de junção criados na integração das seis frentes:

1. Scheduler consumindo `execute_stream()` — cada SessionEvent chega ao barramento e
   obedece à política de dois níveis da seção 3.2 (estrutural no SQLite, tudo no JSONL).
2. Telemetria do stream (`usage`) aterrissando nas colunas de tokens/custo.
3. Governor de cota encolhendo o semáforo ao receber `rate_limit`, em vez de deixar a
   tarefa falhar com [RATE_LIMIT_EXCEEDED] (risco aberto nº 1 do MIGRATION.md).
4. Worktree por trilha: `code` roda no worktree da trilha, `text` roda no repo, e a run
   integra as branches ao final.
"""

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.bus import EventBus
from core.events import SessionEvent, _now_iso
from core.governor import DynamicSemaphore, QuotaGovernor
from core.scheduler import Scheduler, sanitize_track_name
from core.sessions.base import BaseSession
from core.sink import STRUCTURAL_EVENT_TYPES
from core.state import init_db, insert_tasks, upsert_run
from core import tasklog


# ==============================================================================
# Dublês
# ==============================================================================

class _ScriptedSession(BaseSession):
    """
    Sessão que reproduz uma sequência de SessionEvent definida pelo teste, registrando
    o `cwd` que o Scheduler passou — é assim que verificamos o roteamento por worktree
    sem invocar `claude`/`agy` de verdade.
    """

    seen_cwd: dict[str, str | None] = {}

    def __init__(self, events_for_task, record_into: dict):
        super().__init__(command="fake", model="fake")
        self._events_for_task = events_for_task
        self._record_into = record_into

    async def execute_stream(self, prompt, task_id: str = "", cwd=None, **kwargs):
        self._record_into[task_id] = cwd
        for ev in self._events_for_task(task_id):
            await asyncio.sleep(0)
            yield ev


def _text(task_id: str, text: str) -> SessionEvent:
    return SessionEvent(type="text", task_id=task_id, ts=_now_iso(), data={"text": text})


def _usage(task_id: str, **kw) -> SessionEvent:
    data = {
        "input_tokens": 100, "output_tokens": 20,
        "cache_read_input_tokens": 7, "cache_creation_input_tokens": 3,
        "total_cost_usd": 0.0125, "session_id": f"sess_{task_id}",
    }
    data.update(kw)
    return SessionEvent(type="usage", task_id=task_id, ts=_now_iso(), data=data)


def _result(task_id: str, status: str = "done") -> SessionEvent:
    return SessionEvent(
        type="result", task_id=task_id, ts=_now_iso(),
        data={"status": status, "session_id": f"sess_{task_id}"},
    )


async def _make_run(tmp_path: Path, plan: list[dict], config: dict) -> tuple[Path, Path, str]:
    run_id = "itest_run"
    run_dir = tmp_path / "runs" / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    db_path = run_dir / "state.sqlite"
    await init_db(db_path)
    await upsert_run(db_path, run_id, demand="demanda de teste", status="running")
    await insert_tasks(db_path, run_id, plan)
    return run_dir, db_path, run_id


# ==============================================================================
# 1 e 2. Streaming -> bus + dois níveis + telemetria
# ==============================================================================

@pytest.mark.asyncio
async def test_scheduler_streams_events_to_bus_and_two_level_storage(tmp_path: Path):
    """
    O Scheduler consome execute_stream(); cada evento é publicado no bus, TODOS vão para o
    JSONL do pane e SÓ os estruturais entram na tabela `events` do SQLite (seção 3.2).
    """
    plan = [{"id": "t1", "agent": "sonnet", "kind": "text", "depends_on": [], "prompt": "faça algo"}]
    config = {"execution": {"max_parallel_tasks": 2}, "worktree": {"enabled": False}}
    run_dir, db_path, run_id = await _make_run(tmp_path, plan, config)

    def events(task_id):
        return [
            SessionEvent(type="init", task_id=task_id, ts=_now_iso(),
                         data={"session_id": "sess_abc", "model": "sonnet", "cwd": None}),
            _text(task_id, "parte 1 "),
            _text(task_id, "parte 2"),
            SessionEvent(type="tool_use", task_id=task_id, ts=_now_iso(),
                         data={"id": "tu1", "name": "Read", "input": {}}),
            _usage(task_id),
            _result(task_id),
        ]

    bus = EventBus()
    received: list[dict] = []
    queue = await bus.subscribe(run_id)

    seen_cwd: dict = {}
    scheduler = Scheduler(run_id=run_id, db_path=db_path, config=config,
                          run_dir=run_dir, bus=bus)
    scheduler._create_session = lambda agent: _ScriptedSession(events, seen_cwd)

    tasks = await scheduler.run()

    while not queue.empty():
        received.append(queue.get_nowait())

    # -- barramento recebeu o stream inteiro, texto incremental incluso
    types_on_bus = [e["type"] for e in received]
    assert types_on_bus.count("text") == 2, f"texto incremental não chegou ao bus: {types_on_bus}"
    assert "tool_use" in types_on_bus and "usage" in types_on_bus

    # -- nível 2: JSONL tem TUDO
    entries = await tasklog.tail(run_dir, "t1")
    jsonl_types = [e["type"] for e in entries]
    assert jsonl_types.count("text") == 2, "scrollback bruto deveria conter os deltas de texto"

    # -- nível 1: SQLite tem SÓ o estrutural
    import sqlite3
    with sqlite3.connect(str(db_path)) as conn:
        rows = conn.execute(
            "SELECT type, seq FROM events WHERE run_id = ? ORDER BY seq", (run_id,)
        ).fetchall()
    sql_types = {r[0] for r in rows}
    assert "text" not in sql_types, "evento 'text' jamais pode ir para a tabela events"
    assert sql_types <= STRUCTURAL_EVENT_TYPES
    assert {"init", "tool_use", "usage", "result", "status_change"} <= sql_types

    # -- seq monotônico e sem buraco: é o que sustenta o ?from_seq=N da UI
    seqs = [r[1] for r in rows]
    assert seqs == list(range(1, len(seqs) + 1)), f"seq não é monotônico contíguo: {seqs}"

    # -- resultado e telemetria persistidos
    t1 = tasks[0]
    assert t1["status"] == "done"
    assert t1["result"] == "parte 1 parte 2"
    assert t1["tokens_in"] == 100 and t1["tokens_out"] == 20
    assert t1["cache_read"] == 7 and t1["cache_write"] == 3
    assert abs(float(t1["cost_usd"]) - 0.0125) < 1e-9
    assert t1["session_id"] == "sess_t1"


# ==============================================================================
# 3. Governor de cota
# ==============================================================================

@pytest.mark.asyncio
async def test_rate_limit_event_shrinks_scheduler_concurrency(tmp_path: Path):
    """
    Risco aberto nº 1: ao receber rate_limit, o semáforo do Scheduler encolhe em runtime.
    A tarefa NÃO falha por causa disso — é exatamente o ponto do governor.
    """
    plan = [
        {"id": f"t{i}", "agent": "sonnet", "kind": "text", "depends_on": [], "prompt": f"p{i}"}
        for i in range(4)
    ]
    config = {"execution": {"max_parallel_tasks": 4}, "worktree": {"enabled": False}}
    run_dir, db_path, run_id = await _make_run(tmp_path, plan, config)

    def events(task_id):
        evs = []
        if task_id == "t0":
            evs.append(SessionEvent(type="rate_limit", task_id=task_id, ts=_now_iso(),
                                    data={"status": "rejected", "resets_at": "2026-09-15T12:00:00Z"}))
        evs.extend([_text(task_id, f"ok {task_id}"), _result(task_id)])
        return evs

    scheduler = Scheduler(run_id=run_id, db_path=db_path, config=config, run_dir=run_dir,
                          bus=EventBus())
    scheduler._create_session = lambda agent: _ScriptedSession(events, {})

    assert scheduler.semaphore.limit == 4
    tasks = await scheduler.run()

    assert scheduler.semaphore.limit < 4, "governor não reduziu a concorrência após rate_limit"
    assert scheduler.governor.adjustments, "nenhum ajuste de cota registrado"
    assert scheduler.governor.adjustments[0]["reason"] == "critica"
    # E a run terminou normalmente, sem [RATE_LIMIT_EXCEEDED]
    assert all(t["status"] == "done" for t in tasks), [t["status"] for t in tasks]


@pytest.mark.asyncio
async def test_dynamic_semaphore_shrink_blocks_new_acquires():
    """
    Encolher o limite não interrompe quem já roda, mas barra novas aquisições até que
    os detentores caiam abaixo do novo limite.
    """
    sem = DynamicSemaphore(3)
    await sem.acquire()
    await sem.acquire()
    assert sem.held == 2

    await sem.set_limit(1)
    blocked = asyncio.create_task(sem.acquire())
    await asyncio.sleep(0.05)
    assert not blocked.done(), "aquisição deveria estar bloqueada com limite reduzido"

    await sem.release()
    await asyncio.sleep(0.05)
    assert not blocked.done(), "ainda há 1 detentor e o limite é 1"

    await sem.release()
    await asyncio.wait_for(blocked, timeout=1.0)
    assert sem.held == 1


def test_governor_recovers_gradually():
    """Depois da pressão passar, a concorrência volta de 1 em 1 — não salta de volta ao teto."""
    async def _run():
        sem = DynamicSemaphore(4)
        gov = QuotaGovernor(sem, max_limit=4)
        gov.observe({"status": "rejected"})
        await gov.apply_pending()
        assert sem.limit == 1

        for expected in (2, 3, 4, 4):
            gov.observe({"status": "allowed"})
            await gov.apply_pending()
            assert sem.limit == expected

    asyncio.run(_run())


# ==============================================================================
# 4. Worktrees por trilha
# ==============================================================================

@pytest.fixture
def git_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "t@t"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "t"], cwd=repo, check=True, capture_output=True)
    (repo / "README.md").write_text("base\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True, env=env)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True, env=env)
    return repo


@pytest.mark.asyncio
async def test_code_tasks_run_in_worktree_and_text_tasks_do_not(tmp_path: Path, git_repo: Path):
    """
    Critério de aceite da Fase 2, pelo lado do Scheduler: tarefa `code` recebe o cwd do
    worktree da sua trilha; tarefa `text` recebe cwd None (roda no repo, em leitura).
    Tarefas `code` encadeadas compartilham a MESMA trilha — worktree por tarefa quebraria
    a visibilidade dos arquivos escritos pela dependência (MIGRATION.md, 2.1).
    """
    plan = [
        {"id": "c1", "agent": "sonnet", "kind": "code", "depends_on": [], "prompt": "escreva"},
        {"id": "c2", "agent": "sonnet", "kind": "code", "depends_on": ["c1"], "prompt": "refine"},
        {"id": "c3", "agent": "sonnet", "kind": "code", "depends_on": [], "prompt": "outra trilha"},
        {"id": "x1", "agent": "gemini", "kind": "text", "depends_on": [], "prompt": "pesquise"},
    ]
    config = {
        "execution": {"max_parallel_tasks": 4},
        "worktree": {"enabled": True, "root": str(tmp_path / "wts"), "base_ref": "main"},
    }
    run_dir, db_path, run_id = await _make_run(tmp_path, plan, config)

    seen_cwd: dict = {}

    def events(task_id):
        # Tarefa 'code' escreve no worktree (sem commitar, como faz o agente real);
        # é o que dá conteúdo para a integração ao fim da run.
        cwd = seen_cwd.get(task_id)
        if cwd:
            (Path(cwd) / f"{task_id}.txt").write_text(f"escrito por {task_id}\n", encoding="utf-8")
        return [_text(task_id, f"ok {task_id}"), _result(task_id)]

    scheduler = Scheduler(run_id=run_id, db_path=db_path, config=config, run_dir=run_dir,
                          repo_path=git_repo, base_ref="main", bus=EventBus())
    scheduler._create_session = lambda agent: _ScriptedSession(events, seen_cwd)

    tasks = await scheduler.run()
    by_id = {t["task_id"]: t for t in tasks}

    # text não recebe worktree
    assert seen_cwd["x1"] is None
    assert by_id["x1"]["track"] is None

    # code recebe, e o cwd é um worktree git de verdade
    for tid in ("c1", "c2", "c3"):
        assert seen_cwd[tid] is not None, f"{tid} deveria ter rodado num worktree"
        assert Path(seen_cwd[tid]).exists()
        assert (Path(seen_cwd[tid]) / ".git").exists()

    # c2 herda a trilha de c1; c3 abre a sua
    assert by_id["c1"]["track"] == by_id["c2"]["track"]
    assert seen_cwd["c1"] == seen_cwd["c2"]
    assert by_id["c3"]["track"] != by_id["c1"]["track"]

    # integração rodou ao fim da run e trouxe o trabalho das DUAS trilhas
    assert scheduler.integration_report is not None
    assert scheduler.integration_report.success, scheduler.integration_report.errors
    assert len(scheduler.integration_report.merged_branches) == 2

    for tid in ("c1", "c2", "c3"):
        assert (git_repo / f"{tid}.txt").exists(), f"trabalho de {tid} não chegou ao repo base"
    assert not (git_repo / "x1.txt").exists(), "tarefa 'text' não deveria escrever no repo"

    branches = subprocess.run(
        ["git", "branch", "--list", f"geppetto/{run_id}/*"],
        cwd=git_repo, capture_output=True, text=True,
    ).stdout
    assert f"geppetto/{run_id}/" in branches


def test_sanitize_track_name_shortens_long_tracks():
    """
    docs/FINDINGS.md, 2.3: nome de trilha longo faz o `git worktree add` estourar com
    "fatal: '$GIT_DIR' too big" no Windows. O nome é encurtado de forma determinística.
    """
    short = sanitize_track_name("task_1")
    assert short == "task_1"

    long_track = "subtrack_" + ("segment_" * 25)
    hashed = sanitize_track_name(long_track)
    assert len(hashed) <= 39
    assert hashed == sanitize_track_name(long_track), "encurtamento deve ser determinístico"
    assert hashed != sanitize_track_name(long_track + "x")

    assert sanitize_track_name("feat/nova coisa") == "feat_nova_coisa"


# ==============================================================================
# Persistência de scrollback
# ==============================================================================

@pytest.mark.asyncio
async def test_tasklog_tail_and_read_from(tmp_path: Path):
    """O scrollback bruto é append-only e relê a partir de um seq, para reabrir o pane."""
    run_dir = tmp_path / "run"
    for i in range(10):
        await tasklog.append(run_dir, "t1", _text("t1", f"linha {i}"))

    all_entries = await tasklog.tail(run_dir, "t1", lines=100)
    assert len(all_entries) == 10
    assert all_entries[0]["data"]["text"] == "linha 0"

    last3 = await tasklog.tail(run_dir, "t1", lines=3)
    assert [e["data"]["text"] for e in last3] == ["linha 7", "linha 8", "linha 9"]

    from_5 = await tasklog.read_from(run_dir, "t1", 5)
    assert [e["data"]["text"] for e in from_5] == [f"linha {i}" for i in range(5, 10)]

    # arquivo é JSONL legítimo, uma entrada por linha
    path = tasklog.task_log_path(run_dir, "t1")
    lines = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(lines) == 10


# ==============================================================================
# Fatos medidos na run de aceite real (2026-09-15)
# ==============================================================================

# Payload de rate_limit_event capturado do `claude` v2.1.260 durante a run de aceite.
# Guardado literal: a utilização vem ANINHADA em unifiedWindows, não no topo — ler só o
# topo faria o governor enxergar "allowed" e AUMENTAR a concorrência justamente quando a
# janela estivesse quase estourada.
REAL_RATE_LIMIT_INFO = {
    "status": "allowed",
    "resetsAt": 1789517400,
    "rateLimitType": "five_hour",
    "overageStatus": "rejected",
    "overageDisabledReason": "org_level_disabled",
    "isUsingOverage": False,
    "unifiedWindows": {
        "five_hour": {"utilization": 0.27, "resetsAt": 1789517400},
        "seven_day": {"utilization": 0.35, "resetsAt": 1789858800},
    },
}


def test_governor_reads_real_nested_quota_shape():
    """A janela mais apertada é a que governa, e ela vem aninhada em unifiedWindows."""
    from core.governor import _extract_utilization

    assert _extract_utilization(REAL_RATE_LIMIT_INFO) == 0.35

    hot = dict(REAL_RATE_LIMIT_INFO)
    hot["unifiedWindows"] = {
        "five_hour": {"utilization": 0.97},
        "seven_day": {"utilization": 0.35},
    }
    assert _extract_utilization(hot) == 0.97

    # Sob pressão crítica o governor reduz, MESMO com status "allowed" no topo.
    sem = DynamicSemaphore(4)
    gov = QuotaGovernor(sem, max_limit=4)
    assert gov.observe(hot) == 1
    assert gov.adjustments[-1]["reason"] == "critica"

    # E com a run folgada (35%) ele não estrangula a concorrência.
    sem2 = DynamicSemaphore(4)
    gov2 = QuotaGovernor(sem2, max_limit=4)
    assert gov2.observe(REAL_RATE_LIMIT_INFO) == 4
    assert not gov2.adjustments


@pytest.mark.asyncio
async def test_integration_commits_worktree_changes_before_merging(tmp_path: Path, git_repo: Path):
    """
    Regressão da run de aceite: o agente edita a árvore do worktree mas não commita.
    Sem commitar a trilha antes do merge, `integrate()` fazia merge de uma branch idêntica
    à base — reportava sucesso e não integrava NADA, e o trabalho morria no remove_track.
    """
    plan = [{"id": "c1", "agent": "sonnet", "kind": "code", "depends_on": [], "prompt": "escreva"}]
    config = {
        "execution": {"max_parallel_tasks": 2},
        "worktree": {"enabled": True, "root": str(tmp_path / "wts"), "base_ref": "main"},
    }
    run_dir, db_path, run_id = await _make_run(tmp_path, plan, config)

    seen_cwd: dict = {}

    def events(task_id):
        # Simula o agente: escreve no worktree e NÃO commita.
        wt = Path(seen_cwd[task_id])
        (wt / "novo_arquivo.py").write_text("VALOR = 42\n", encoding="utf-8")
        (wt / "README.md").write_text("base\nlinha adicionada\n", encoding="utf-8")
        return [_text(task_id, "editei"), _result(task_id)]

    scheduler = Scheduler(run_id=run_id, db_path=db_path, config=config, run_dir=run_dir,
                          repo_path=git_repo, base_ref="main", bus=EventBus())
    scheduler._create_session = lambda agent: _ScriptedSession(events, seen_cwd)

    await scheduler.run()

    report = scheduler.integration_report
    assert report is not None, "integração não rodou"
    assert report.success, report.errors
    assert report.merged_branches, "nenhuma branch integrada — merge foi no-op"

    # O trabalho do agente chegou ao repositório base, incluindo o arquivo NOVO.
    assert (git_repo / "novo_arquivo.py").exists(), "arquivo novo não foi integrado"
    assert (git_repo / "novo_arquivo.py").read_text(encoding="utf-8").strip() == "VALOR = 42"
    assert "linha adicionada" in (git_repo / "README.md").read_text(encoding="utf-8")

    # E o repositório base ficou limpo.
    status = subprocess.run(["git", "status", "--porcelain"], cwd=git_repo,
                            capture_output=True, text=True).stdout.strip()
    assert status == "", f"repo base não ficou limpo: {status}"


@pytest.mark.asyncio
async def test_integration_is_skipped_when_no_track_changed(tmp_path: Path, git_repo: Path):
    """Trilha sem alteração não vira commit vazio nem merge — a integração é dispensada."""
    plan = [{"id": "c1", "agent": "sonnet", "kind": "code", "depends_on": [], "prompt": "nada"}]
    config = {
        "execution": {"max_parallel_tasks": 2},
        "worktree": {"enabled": True, "root": str(tmp_path / "wts2"), "base_ref": "main"},
    }
    run_dir, db_path, run_id = await _make_run(tmp_path, plan, config)

    scheduler = Scheduler(run_id=run_id, db_path=db_path, config=config, run_dir=run_dir,
                          repo_path=git_repo, base_ref="main", bus=EventBus())
    scheduler._create_session = lambda agent: _ScriptedSession(
        lambda tid: [_text(tid, "sem mudanças"), _result(tid)], {}
    )

    await scheduler.run()

    assert scheduler.integration_report is None
    head_count = subprocess.run(["git", "rev-list", "--count", "HEAD"], cwd=git_repo,
                                capture_output=True, text=True).stdout.strip()
    assert head_count == "1", "commit vazio foi criado no repo base"
