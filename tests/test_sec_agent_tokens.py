"""
Token POR AGENTE (achado B1/B5): `GEPPETTO_TOKEN` de cada CLI só fala pelo próprio agente.

- `/hook/{agent}` e `/statusline/{agent}`: só o dono do token;
- `/mcp/{workspace}/*`: só o orquestrador daquele workspace (o cabeçalho X-Geppetto-Agent não conta);
- agente encerrado = token rejeitado; reabrir gera token novo; `?token=` só no `/ws`;
- B6: limites de `timeout_seconds`, tamanho do lote e do prompt.
"""

import asyncio
import json
import os
import subprocess
import sys
from dataclasses import asdict
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from geppetto_app import launch  # noqa: E402
from geppetto_app.manager import Manager  # noqa: E402
from geppetto_app.server import PROMPT_MAX_CHARS, SPAWN_MAX_AGENTS, WAIT_MAX_SECONDS, create_app  # noqa: E402
from geppetto_app.settings import PRESETS, SettingsStore, claude_agy_fixture  # noqa: E402

UI = "ui-secret"


@pytest.fixture(autouse=True)
def _isolated_home(tmp_path, monkeypatch):
    for key in [k for k in os.environ if k.startswith("GEPPETTO_")]:
        monkeypatch.delenv(key)
    monkeypatch.setenv("GEPPETTO_HOME", str(tmp_path / "home"))
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name in ("claude", "agy", "codex", "gemini", "cursor-agent"):
        exe = bin_dir / (name + (".exe" if sys.platform == "win32" else ""))
        exe.write_bytes(b"")
        exe.chmod(0o755)
    monkeypatch.setenv("PATH", str(bin_dir) + os.pathsep + os.environ.get("PATH", ""))
    from geppetto_app import terminal
    monkeypatch.setattr(terminal, "fresh_path", lambda: os.environ["PATH"])


class FakeTerminal:
    instances: list["FakeTerminal"] = []

    def __init__(self, argv, cwd, env, rows, cols, on_output, on_exit):
        self.argv, self.env, self.on_exit = argv, env, on_exit
        self.written: list[str] = []
        self.pid = 1
        FakeTerminal.instances.append(self)

    def write(self, data):
        self.written.append(data)

    def resize(self, rows, cols):
        pass

    def kill(self):
        self.on_exit(1)


def env_token(agent_id: str) -> str:
    """O GEPPETTO_TOKEN que o app entregou ao CLI daquele agente (último launch)."""
    for term in reversed(FakeTerminal.instances):
        if term.env.get("GEPPETTO_AGENT_ID") == agent_id:
            return term.env["GEPPETTO_TOKEN"]
    raise AssertionError(f"sem terminal para {agent_id}")


async def make_manager(tmp_path) -> Manager:
    FakeTerminal.instances.clear()
    data = claude_agy_fixture().to_dict()
    data["executors"] = [{"id": "sonnet", "provider": "claude", "model": "sonnet"},
                         {"id": "flash", "provider": "agy", "model": "gemini-3.8-flash-medium"}]
    store = SettingsStore(tmp_path / "app.json")
    store.save(data)
    mgr = Manager(store, base_url="http://127.0.0.1:1", token="global-t", terminal_factory=FakeTerminal,
                  state_path=tmp_path / "ws.json")
    await mgr.start(restore=False)
    return mgr


def client(mgr: Manager) -> httpx.AsyncClient:
    app = create_app(mgr, restore=False, ui_token=UI)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1")


def bearer(token: str, **extra) -> dict:
    return {"Authorization": f"Bearer {token}", **extra}


def task(**kw) -> dict:
    return {"executor": "sonnet", "prompt": "faça X", "task_type": "tests", "reason": "forte em testes", **kw}


async def two_workspaces(mgr, tmp_path):
    a = await mgr.create_workspace("a", str(tmp_path), None)
    b = await mgr.create_workspace("b", str(tmp_path), None)
    return a, b


# ----------------------------------------------------------------------------------- unidade
async def test_each_agent_gets_its_own_token_and_it_never_leaks(tmp_path):
    mgr = await make_manager(tmp_path)
    ws = await mgr.create_workspace("w", str(tmp_path), None)
    ex = await mgr.spawn(ws.id, "sonnet", "x", task_type="tests", reason="r")
    t_orch, t_ex = env_token(ws.orchestrator_id), env_token(ex.id)
    assert t_orch != t_ex and "global-t" not in (t_orch, t_ex)
    assert mgr.agent_for_token(t_orch).id == ws.orchestrator_id
    assert mgr.agent_for_token(t_ex).id == ex.id
    assert mgr.agent_for_token("") is None and mgr.agent_for_token("global-t") is None
    for agent in (mgr.agents[ws.orchestrator_id], ex):
        dump = json.dumps([agent.public(), agent.brief(), agent.record(), mgr.snapshot()], default=str)
        assert t_orch not in dump and t_ex not in dump
    await mgr.shutdown()


async def test_token_dies_with_the_agent_and_reopening_issues_a_new_one(tmp_path):
    mgr = await make_manager(tmp_path)
    ws = await mgr.create_workspace("w", str(tmp_path), None)
    ex = await mgr.spawn(ws.id, "sonnet", "x", task_type="tests", reason="r")
    old = env_token(ex.id)
    assert mgr.agent_for_token(old)
    await mgr.kill(ex.id)
    assert mgr.agent_for_token(old) is None
    async with client(mgr) as http:
        res = await http.post(f"/hook/{ex.id}/Stop", json={}, headers=bearer(old))
        assert res.status_code == 401
    orch_old = env_token(ws.orchestrator_id)
    await mgr.close_workspace(ws.id)
    assert mgr.agent_for_token(orch_old) is None
    await mgr.resume_workspace(ws.id)
    orch_new = env_token(ws.orchestrator_id)
    assert orch_new != orch_old and mgr.agent_for_token(orch_new).id == ws.orchestrator_id
    assert mgr.agent_for_token(orch_old) is None
    await mgr.shutdown()


# ----------------------------------------------------------------------------------- HTTP
async def test_orchestrator_controls_agents_and_executor_token_gets_403(tmp_path):
    mgr = await make_manager(tmp_path)
    ws, _ = await two_workspaces(mgr, tmp_path)
    orch = bearer(env_token(ws.orchestrator_id))
    async with client(mgr) as http:
        res = await http.post(f"/mcp/{ws.id}/spawn", json={"agents": [task()]}, headers=orch)
        assert res.status_code == 200, res.text
        ex_id = res.json()["agents"][0]["agent_id"]
        ex_token = env_token(ex_id)
        for forged in ({}, {"X-Geppetto-Agent": ws.orchestrator_id}, {"X-Geppetto-Agent": ex_id}):
            headers = bearer(ex_token, **forged)
            calls = [("POST", f"/mcp/{ws.id}/spawn", {"agents": [task()]}),
                     ("POST", f"/mcp/{ws.id}/send", {"agent_id": ex_id, "message": "oi"}),
                     ("POST", f"/mcp/{ws.id}/kill", {"agent_id": ex_id}),
                     ("POST", f"/mcp/{ws.id}/wait", {"agent_ids": [ex_id], "timeout_seconds": 1}),
                     ("GET", f"/mcp/{ws.id}/agents", None), ("GET", f"/mcp/{ws.id}/executors", None)]
            for method, path, body in calls:
                res = await http.request(method, path, json=body, headers=headers)
                assert res.status_code == 403, (method, path, forged)
        assert mgr.agents[ex_id].status != "killed"
        # nem o token global nem o da UI abrem a ponte
        for t in ("global-t", UI, ""):
            res = await http.get(f"/mcp/{ws.id}/agents", headers=bearer(t))
            assert res.status_code == 401
        assert (await http.get(f"/mcp/{ws.id}/agents", headers=orch)).status_code == 200
    await mgr.shutdown()


async def test_orchestrator_of_workspace_a_cannot_touch_workspace_b(tmp_path):
    mgr = await make_manager(tmp_path)
    a, b = await two_workspaces(mgr, tmp_path)
    ex_b = await mgr.spawn(b.id, "sonnet", "x", task_type="tests", reason="r")
    orch_a = bearer(env_token(a.orchestrator_id), **{"X-Geppetto-Agent": b.orchestrator_id})
    async with client(mgr) as http:
        for method, path, body in [("POST", f"/mcp/{b.id}/spawn", {"agents": [task()]}),
                                   ("POST", f"/mcp/{b.id}/send", {"agent_id": ex_b.id, "message": "x"}),
                                   ("POST", f"/mcp/{b.id}/kill", {"agent_id": ex_b.id}),
                                   ("POST", f"/mcp/{b.id}/wait", {"timeout_seconds": 1}),
                                   ("GET", f"/mcp/{b.id}/agents", None)]:
            assert (await http.request(method, path, json=body, headers=orch_a)).status_code == 403, path
    assert mgr.agents[ex_b.id].status != "killed"
    await mgr.shutdown()


async def test_hooks_and_statusline_only_for_the_token_owner(tmp_path):
    mgr = await make_manager(tmp_path)
    ws = await mgr.create_workspace("w", str(tmp_path), None)
    ex = await mgr.spawn(ws.id, "sonnet", "x", task_type="tests", reason="r")
    other = await mgr.spawn(ws.id, "sonnet", "y", task_type="tests", reason="r")
    mine = bearer(env_token(ex.id))
    async with client(mgr) as http:
        assert (await http.post(f"/hook/{ex.id}/Stop", json={}, headers=mine)).status_code == 200
        assert (await http.post(f"/statusline/{ex.id}", json={}, headers=mine)).status_code == 200
        for path in (f"/hook/{other.id}/Stop", f"/hook/{ws.orchestrator_id}/Stop",
                     f"/statusline/{other.id}", f"/statusline/{ws.orchestrator_id}"):
            assert (await http.post(path, json={}, headers=mine)).status_code == 403, path
        assert (await http.post(f"/hook/{ex.id}/Stop", json={}, headers=bearer("global-t"))).status_code == 401
        assert (await http.post(f"/hook/{ex.id}/Stop", json={}, headers=bearer(UI))).status_code == 401
    await mgr.shutdown()


async def test_query_token_rejected_on_http_and_accepted_only_on_ws(tmp_path):
    from fastapi.testclient import TestClient
    from starlette.websockets import WebSocketDisconnect

    mgr = await make_manager(tmp_path)
    ws = await mgr.create_workspace("w", str(tmp_path), None)
    agent_tok = env_token(ws.orchestrator_id)
    async with client(mgr) as http:
        assert (await http.get(f"/api/state?token={UI}")).status_code == 401
        assert (await http.get("/api/state", headers=bearer(UI))).status_code == 200
        assert (await http.get("/api/state", headers={"X-Geppetto-Token": UI})).status_code == 200
        assert (await http.get(f"/mcp/{ws.id}/agents?token={agent_tok}")).status_code == 401
        assert (await http.post(f"/hook/{ws.orchestrator_id}/Stop?token={agent_tok}", json={})).status_code == 401
    app = create_app(mgr, restore=False, ui_token=UI)
    with TestClient(app) as tc:
        with tc.websocket_connect(f"/ws?token={UI}") as sock:
            assert sock.receive_json()["type"] == "snapshot"
        with pytest.raises(WebSocketDisconnect):
            with tc.websocket_connect(f"/ws?token={agent_tok}") as sock:
                sock.receive_json()
    await mgr.shutdown()


async def test_b6_limits_on_wait_and_spawn(tmp_path):
    mgr = await make_manager(tmp_path)
    ws = await mgr.create_workspace("w", str(tmp_path), None)
    orch = bearer(env_token(ws.orchestrator_id))
    async with client(mgr) as http:
        for bad in (-1, 0, WAIT_MAX_SECONDS + 1, "abc", float("inf"), True, [1]):
            body = '{"timeout_seconds": %s}' % ("Infinity" if bad == float("inf") else json.dumps(bad))
            res = await http.post(f"/mcp/{ws.id}/wait", content=body, headers={**orch, "Content-Type": "application/json"})
            assert res.status_code == 400, (bad, res.text)
        nan = await http.post(f"/mcp/{ws.id}/wait", content='{"timeout_seconds": NaN}',
                              headers={**orch, "Content-Type": "application/json"})
        assert nan.status_code == 400
        ok = await http.post(f"/mcp/{ws.id}/wait", json={"timeout_seconds": 0.05, "agent_ids": []}, headers=orch)
        assert ok.status_code == 200
        big = await http.post(f"/mcp/{ws.id}/spawn", json={"agents": [task() for _ in range(SPAWN_MAX_AGENTS + 1)]},
                              headers=orch)
        assert big.status_code == 400
        long_prompt = await http.post(f"/mcp/{ws.id}/spawn", headers=orch,
                                      json={"agents": [task(prompt="x" * (PROMPT_MAX_CHARS + 1))]})
        assert long_prompt.status_code == 400
        assert not [a for a in mgr.agents.values() if a.role == "executor"]
    await mgr.shutdown()


# ----------------------------------------------------------------------------------- adaptadores
@pytest.mark.parametrize("provider_id", ["claude", "agy", "codex", "cursor", "gemini"])
@pytest.mark.parametrize("role", ["orchestrator", "executor"])
def test_launch_spec_carries_only_the_agents_own_token(provider_id, role, tmp_path, monkeypatch):
    provider = next(p for p in PRESETS if p.id == provider_id)
    monkeypatch.setattr(launch, "resolve_command", lambda _c: str(tmp_path / "bin" / provider.command))
    tokens = {"own": "OWN-TOKEN-aaaa", "other": "OTHER-TOKEN-bbbb"}

    def build(token):
        ctx = launch.LaunchContext(
            agent_id=f"ag_{token[:3]}", workspace_id="ws_1", role=role,
            model=(provider.models or ["default"])[0], cwd=str(tmp_path), session_dir=tmp_path / token[:3],
            base_url="http://127.0.0.1:9", token=token, permission_mode="default", prompt="faça X",
        )
        spec = launch.build_launch(provider, ctx)
        files = "".join(p.read_text(encoding="utf-8", errors="replace")
                        for p in sorted((tmp_path / token[:3]).rglob("*")) if p.is_file())
        return json.dumps([spec.argv, spec.env], default=str) + files

    own, other = build(tokens["own"]), build(tokens["other"])
    assert tokens["own"] in own and tokens["other"] not in own
    assert tokens["other"] in other and tokens["own"] not in other
    assert UI not in own and "global-t" not in own


def test_global_mcp_registrations_never_embed_a_token():
    from geppetto_app.paths import helper_env
    assert not any("TOKEN" in k for k in helper_env())  # agy/cursor herdam GEPPETTO_TOKEN do env do CLI do agente


async def test_manager_passes_the_agents_token_for_every_adapter(tmp_path):
    mgr = await make_manager(tmp_path)
    ws = await mgr.create_workspace("w", str(tmp_path), None)
    agy_profile = next(p.id for p in mgr.settings.executors if p.provider == "agy")
    agy_ex = await mgr.spawn(ws.id, agy_profile, "x", task_type="tests", reason="r")
    claude_ex = await mgr.spawn(ws.id, "sonnet", "x", task_type="tests", reason="r")
    tokens = {a: env_token(a) for a in (ws.orchestrator_id, agy_ex.id, claude_ex.id)}
    assert len(set(tokens.values())) == 3
    for agent_id, token in tokens.items():
        assert mgr.agent_for_token(token).id == agent_id
    await mgr.shutdown()


# ----------------------------------------------------------------------------------- integração real
async def test_real_helper_over_uvicorn_orchestrator_ok_executor_denied(tmp_path):
    import uvicorn

    from geppetto_app.desktop import _free_port

    mgr = await make_manager(tmp_path)
    port = _free_port()
    base = f"http://127.0.0.1:{port}"
    mgr.base_url = base
    server = uvicorn.Server(uvicorn.Config(create_app(mgr, restore=False, ui_token=UI), host="127.0.0.1",
                                           port=port, log_level="warning"))
    serve = asyncio.create_task(server.serve())
    while not server.started:
        await asyncio.sleep(0.05)
    procs = []

    async def helper(agent_id, ws_id, token):
        env = {**{k: v for k, v in os.environ.items() if not k.startswith("GEPPETTO_")},
               "GEPPETTO_URL": base, "GEPPETTO_TOKEN": token, "PYTHONPATH": str(ROOT),
               "GEPPETTO_AGENT_ID": agent_id, "GEPPETTO_WORKSPACE_ID": ws_id}
        proc = await asyncio.create_subprocess_exec(
            sys.executable, "-m", "geppetto_app.helper", "mcp", ws_id,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=env)
        procs.append(proc)
        n = 0

        async def rpc(method, params=None):
            nonlocal n
            n += 1
            proc.stdin.write((json.dumps({"jsonrpc": "2.0", "id": n, "method": method, "params": params or {}}) + "\n").encode())
            await proc.stdin.drain()
            return json.loads(await asyncio.wait_for(proc.stdout.readline(), 60))

        await rpc("initialize", {"protocolVersion": "2025-06-18"})
        return rpc

    try:
        ws = await mgr.create_workspace("w", str(tmp_path), None)
        orch_rpc = await helper(ws.orchestrator_id, ws.id, env_token(ws.orchestrator_id))
        spawn = await orch_rpc("tools/call", {"name": "spawn_agents", "arguments": {"agents": [task(title="A")]}})
        assert not spawn["result"].get("isError"), spawn
        ex_id = json.loads(spawn["result"]["content"][0]["text"])["agents"][0]["agent_id"]

        # o executor usa o PRÓPRIO token (e até forja o id do orquestrador): tudo negado
        ex_rpc = await helper(ws.orchestrator_id, ws.id, env_token(ex_id))
        for name, args in [("spawn_agents", {"agents": [task()]}),
                           ("send_to_agent", {"agent_id": ex_id, "message": "oi"}),
                           ("stop_agent", {"agent_id": ex_id}),
                           ("wait_agents", {"agent_ids": [ex_id], "timeout_seconds": 1})]:
            res = await ex_rpc("tools/call", {"name": name, "arguments": args})
            assert res["result"]["isError"], (name, res)
        assert mgr.agents[ex_id].status != "killed"
        assert len([a for a in mgr.agents.values() if a.role == "executor"]) == 1
    finally:
        for proc in procs:
            proc.stdin.close()
            await proc.wait()
        server.should_exit = True
        await serve
        await mgr.shutdown()


def test_asdict_of_provider_has_no_token():  # sanidade: nada do token entra em settings
    assert not any("token" in k.lower() for k in asdict(PRESETS[0]))
