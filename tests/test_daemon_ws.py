"""
Testes do daemon como produtor REAL de eventos e do WebSocket resiliente.

Cobre o critério de aceite da Fase 3: dois clientes na mesma run recebem o mesmo stream,
e matar/reabrir um deles reconstrói a tela inteira via `?from_seq=N` sem perder evento.

O planner e as sessões são substituídos por dublês: o que está sob teste é o daemon
falando com o Scheduler de verdade, não a qualidade do plano do Opus.
"""

import asyncio
import contextlib
import json
import socket
import sys
from pathlib import Path

import httpx
import pytest
import uvicorn
import websockets

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import daemon as daemon_mod
from core.events import SessionEvent, _now_iso
from core.sessions.base import BaseSession


PLAN = [
    {"id": "t1", "agent": "sonnet", "kind": "text", "depends_on": [], "prompt": "primeira"},
    {"id": "t2", "agent": "gemini", "kind": "text", "depends_on": ["t1"], "prompt": "segunda"},
]


class _ScriptedSession(BaseSession):
    """Sessão que emite um stream previsível, com uma pausa para dar tempo de reconectar."""

    def __init__(self, delay: float = 0.25):
        super().__init__(command="fake", model="fake")
        self.delay = delay

    async def execute_stream(self, prompt, task_id: str = "", **kwargs):
        yield SessionEvent(type="init", task_id=task_id, ts=_now_iso(),
                           data={"session_id": f"s_{task_id}", "model": "fake"})
        for i in range(3):
            await asyncio.sleep(self.delay)
            yield SessionEvent(type="text", task_id=task_id, ts=_now_iso(),
                               data={"text": f"{task_id}:{i} "})
        yield SessionEvent(type="usage", task_id=task_id, ts=_now_iso(),
                           data={"input_tokens": 50, "output_tokens": 10,
                                 "total_cost_usd": 0.01, "session_id": f"s_{task_id}"})
        yield SessionEvent(type="result", task_id=task_id, ts=_now_iso(),
                           data={"status": "done", "session_id": f"s_{task_id}"})


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
async def daemon_server(tmp_path, monkeypatch):
    """Sobe o daemon real em porta efêmera, com planner e sessões dubladas."""
    runs_dir = tmp_path / "runs"
    runs_dir.mkdir()

    monkeypatch.setattr(daemon_mod, "get_runs_dir", lambda: runs_dir)
    monkeypatch.setattr(daemon_mod, "_cached_token", "token-de-teste", raising=False)
    monkeypatch.setattr(daemon_mod, "get_daemon_token", lambda: "token-de-teste")
    monkeypatch.setattr(
        daemon_mod, "load_config",
        lambda *a, **k: {"execution": {"max_parallel_tasks": 2}, "worktree": {"enabled": False}},
    )

    async def _fake_plan(demand, claude_command="claude", model="opus",
                         plan_output_path=None, timeout_seconds=None):
        if plan_output_path:
            plan_output_path.parent.mkdir(parents=True, exist_ok=True)
            plan_output_path.write_text(json.dumps(PLAN), encoding="utf-8")
        return [dict(t) for t in PLAN]

    monkeypatch.setattr(daemon_mod, "generate_plan", _fake_plan)
    monkeypatch.setattr(
        daemon_mod.Scheduler, "_create_session", lambda self, agent: _ScriptedSession()
    )

    port = _free_port()
    config = uvicorn.Config(daemon_mod.app, host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(config)
    task = asyncio.create_task(server.serve())

    for _ in range(100):
        await asyncio.sleep(0.05)
        if server.started:
            break
    else:
        raise RuntimeError("daemon não subiu")

    yield f"http://127.0.0.1:{port}", f"ws://127.0.0.1:{port}", "token-de-teste"

    server.should_exit = True
    with contextlib.suppress(asyncio.TimeoutError):
        await asyncio.wait_for(task, timeout=5)


async def _create_run(base_url: str, token: str) -> str:
    async with httpx.AsyncClient(timeout=10) as client:
        resp = await client.post(
            f"{base_url}/runs",
            json={"demand": "demanda de teste", "repo_path": ".", "base_ref": "main"},
            headers={"Authorization": f"Bearer {token}"},
        )
    assert resp.status_code == 201, resp.text
    return resp.json()["run_id"]


async def _drain(ws, collected: list, stop_after: int | None = None) -> bool:
    """Lê do WS até o evento final da run (ou até `stop_after` eventos). True = run acabou."""
    while True:
        raw = await asyncio.wait_for(ws.recv(), timeout=20)
        ev = json.loads(raw)
        collected.append(ev)
        if ev.get("type") in ("result", "error") and (ev.get("data") or {}).get("scope") == "run":
            return True
        if stop_after is not None and len(collected) >= stop_after:
            return False


@pytest.mark.asyncio
async def test_daemon_run_is_driven_by_real_scheduler(daemon_server):
    """
    POST /runs dispara o Scheduler de verdade: os eventos que chegam ao WS são os do
    stream das sessões, e ao final a run reporta tarefas concluídas com custo.
    """
    base_url, ws_url, token = daemon_server
    run_id = await _create_run(base_url, token)

    events: list = []
    async with websockets.connect(f"{ws_url}/runs/{run_id}/events?from_seq=0&token={token}") as ws:
        assert await _drain(ws, events)

    types = [e["type"] for e in events]
    assert "status_change" in types
    assert "usage" in types
    # texto incremental chega ao vivo (não é persistido no SQLite, mas passa pelo bus)
    assert any(e["type"] == "text" for e in events)

    # tarefas executadas de fato, com telemetria
    async with httpx.AsyncClient(timeout=10) as client:
        detail = (await client.get(f"{base_url}/runs/{run_id}",
                                   headers={"Authorization": f"Bearer {token}"})).json()

    assert detail["status"] == "completed"
    assert len(detail["tasks"]) == 2
    assert all(t["status"] == "done" for t in detail["tasks"])
    assert detail["totals"]["cost_usd"] > 0
    assert detail["totals"]["tokens_in"] == 100

    # o dependente enxergou o resultado do antecessor (ordem do DAG respeitada)
    by_id = {t["task_id"]: t for t in detail["tasks"]}
    assert by_id["t1"]["finished_at"] <= by_id["t2"]["started_at"]


@pytest.mark.asyncio
async def test_websocket_survives_reconnection_without_losing_events(daemon_server):
    """
    Critério de aceite da Fase 3: derrubar o cliente no meio da run e reconectar com
    `?from_seq=<último+1>` reconstrói a sequência inteira, sem buraco e sem duplicata.
    """
    base_url, ws_url, token = daemon_server
    run_id = await _create_run(base_url, token)

    # -- cliente A: conecta, lê um pedaço e MORRE no meio da run
    first_half: list = []
    async with websockets.connect(f"{ws_url}/runs/{run_id}/events?from_seq=0&token={token}") as ws:
        finished = await _drain(ws, first_half, stop_after=4)
    assert not finished, "a run terminou cedo demais para exercitar a reconexão"

    seqs_seen = [e["seq"] for e in first_half if e.get("seq") is not None]
    assert seqs_seen, "nenhum evento estrutural recebido antes da queda"
    last_seq = max(seqs_seen)

    await asyncio.sleep(0.4)  # fica fora do ar enquanto a run continua

    # -- cliente A': reconecta do ponto onde parou
    second_half: list = []
    async with websockets.connect(
        f"{ws_url}/runs/{run_id}/events?from_seq={last_seq + 1}&token={token}"
    ) as ws:
        assert await _drain(ws, second_half)

    resumed_seqs = [e["seq"] for e in second_half if e.get("seq") is not None]

    # nada duplicado entre as duas sessões...
    assert not (set(seqs_seen) & set(resumed_seqs)), "reconexão reentregou eventos já vistos"
    # ...e nada perdido: a união é contígua de 1 até o fim
    union = sorted(set(seqs_seen) | set(resumed_seqs))
    assert union == list(range(1, union[-1] + 1)), f"buraco na sequência: {union}"

    # a run inteira foi acompanhada
    assert any(e["type"] == "result" and (e.get("data") or {}).get("scope") == "run"
               for e in second_half)


@pytest.mark.asyncio
async def test_two_clients_receive_the_same_stream(daemon_server):
    """Dois clientes na mesma run veem exatamente a mesma sequência estrutural."""
    base_url, ws_url, token = daemon_server
    run_id = await _create_run(base_url, token)

    a: list = []
    b: list = []
    url = f"{ws_url}/runs/{run_id}/events?from_seq=0&token={token}"
    async with websockets.connect(url) as ws_a, websockets.connect(url) as ws_b:
        await asyncio.gather(_drain(ws_a, a), _drain(ws_b, b))

    seqs_a = [e["seq"] for e in a if e.get("seq") is not None]
    seqs_b = [e["seq"] for e in b if e.get("seq") is not None]
    assert seqs_a == seqs_b and seqs_a


@pytest.mark.asyncio
async def test_websocket_rejects_bad_token(daemon_server):
    """O daemon executa agentes com escrita em disco: sem token válido, nada passa."""
    base_url, ws_url, token = daemon_server
    run_id = await _create_run(base_url, token)

    with pytest.raises(websockets.exceptions.WebSocketException):
        async with websockets.connect(
            f"{ws_url}/runs/{run_id}/events?from_seq=0&token=errado"
        ) as ws:
            await asyncio.wait_for(ws.recv(), timeout=5)

    async with httpx.AsyncClient(timeout=10) as client:
        resp = await client.get(f"{base_url}/runs/{run_id}",
                                headers={"Authorization": "Bearer errado"})
    assert resp.status_code == 401
