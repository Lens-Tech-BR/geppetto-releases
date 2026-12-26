"""
Integração cruzada da demanda de segurança (hardening 2026-11), para os 5 CLIs (claude, agy, codex, cursor, gemini).

Servidor uvicorn REAL em porta efêmera + helper REAL (`python -m geppetto_app.helper mcp`, JSON-RPC por stdin).
Cobre juntos: Host guard + token por agente, arquivos de sessão 0600 só com o token do próprio agente,
reabrir sessão após a limpeza, headers/CSP nas respostas reais, `/ws` com Origin estranho e licença em
`revalidation_required` fechando a ponte MCP. Nada de rede externa nem de CLI real (terminais falsos).
"""

import asyncio
import json
import os
import stat
import subprocess
import sys
import time
from contextlib import asynccontextmanager
from copy import deepcopy
from pathlib import Path

import httpx
import pytest
import uvicorn
from test_license_revalidation import LIMIT, _offline, _valid_token, seed_envelope
from test_licensing import _gate, fake_claude_on_path  # noqa: F401
from websockets.asyncio.client import connect as ws_connect
from websockets.exceptions import InvalidHandshake

from geppetto_app import paths
from geppetto_app import server as server_mod
from geppetto_app.desktop import _free_port
from geppetto_app.manager import Manager
from geppetto_app.server import create_app
from geppetto_app.settings import PRESETS, AppSettings, General, Profile, SettingsStore
from tests.test_desktop_app import FakeTerminal

ROOT = Path(__file__).resolve().parents[1]
CLIS = ["claude", "agy", "codex", "cursor", "gemini"]
UI = "ui-e2e-secret"
POSIX = sys.platform != "win32"


@pytest.fixture(autouse=True)
def _isolated_home(tmp_path, monkeypatch):
    for key in [k for k in os.environ if k.startswith("GEPPETTO_")]:
        monkeypatch.delenv(key)
    monkeypatch.setenv("GEPPETTO_HOME", str(tmp_path / "home"))
    bin_dir = tmp_path / "e2e-bin"  # nome próprio: o fixture fake_claude_on_path cria tmp_path/"bin"
    bin_dir.mkdir(exist_ok=True)
    for name in ("claude", "agy", "codex", "gemini", "cursor-agent"):
        exe = bin_dir / (name + (".exe" if sys.platform == "win32" else ""))
        # executável de verdade (o agy é invocado para registrar o MCP); no Windows o .exe vazio basta
        exe.write_bytes(b"" if sys.platform == "win32" else b"#!/bin/sh\nexit 0\n")
        exe.chmod(0o755)
    # nunca tocar ~/.cursor/mcp.json nem ~/.gemini reais (agy/cursor registram MCP global)
    fake_home = tmp_path / "fakehome"
    fake_home.mkdir(exist_ok=True)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))
    monkeypatch.setenv("GEPPETTO_AGY_DIR", str(fake_home / "agy"))
    monkeypatch.setenv("PATH", str(bin_dir) + os.pathsep + os.environ.get("PATH", ""))
    from geppetto_app import terminal
    monkeypatch.setattr(terminal, "fresh_path", lambda: os.environ["PATH"])
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<!doctype html><html><body>ok</body></html>", encoding="utf-8")
    (dist / "assets" / "app.js").write_text("console.log('ok');", encoding="utf-8")
    monkeypatch.setattr(server_mod, "ui_dist_dir", lambda: dist)


def _settings() -> dict:
    profiles = []
    providers = [deepcopy(p) for p in PRESETS if p.id in CLIS]
    for p in providers:
        profiles.append(Profile(id=p.id, provider=p.id, model=(p.models or ["default"])[0], label=p.id))
    return AppSettings(providers=providers, orchestrators=list(profiles), executors=list(profiles),
                       general=General(default_orchestrator="claude")).to_dict()


def env_token(agent_id: str) -> str:
    for term in reversed(FakeTerminal.instances):
        if term.env.get("GEPPETTO_AGENT_ID") == agent_id:
            return term.env["GEPPETTO_TOKEN"]
    raise AssertionError(f"sem terminal para {agent_id}")


@asynccontextmanager
async def serving(app_factory):
    """Sobe o uvicorn real numa porta efêmera; `app_factory(base_url)` devolve o app (e ajusta o Manager)."""
    port = _free_port()
    base = f"http://127.0.0.1:{port}"
    app = app_factory(base)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", ws="websockets"))
    serve = asyncio.create_task(server.serve())
    while not server.started:
        if serve.done():
            serve.result()
        await asyncio.sleep(0.05)
    try:
        yield base, port
    finally:
        server.should_exit = True
        await serve


class Helper:
    """Processo REAL `geppetto_app.helper mcp <workspace>` falando JSON-RPC por stdin/stdout."""

    def __init__(self, proc):
        self.proc, self.n = proc, 0

    @classmethod
    async def start(cls, base, ws_id, agent_id, token):
        env = {**{k: v for k, v in os.environ.items() if not k.startswith("GEPPETTO_")},
               "GEPPETTO_URL": base, "GEPPETTO_TOKEN": token, "PYTHONPATH": str(ROOT),
               "GEPPETTO_AGENT_ID": agent_id, "GEPPETTO_WORKSPACE_ID": ws_id}
        proc = await asyncio.create_subprocess_exec(
            sys.executable, "-m", "geppetto_app.helper", "mcp", ws_id,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=env)
        self = cls(proc)
        await self.rpc("initialize", {"protocolVersion": "2025-06-18"})
        return self

    async def rpc(self, method, params=None):
        self.n += 1
        self.proc.stdin.write((json.dumps({"jsonrpc": "2.0", "id": self.n, "method": method,
                                           "params": params or {}}) + "\n").encode())
        await self.proc.stdin.drain()
        return json.loads(await asyncio.wait_for(self.proc.stdout.readline(), 60))

    async def call(self, name, **arguments):
        return await self.rpc("tools/call", {"name": name, "arguments": arguments})

    async def close(self):
        self.proc.stdin.close()
        await self.proc.wait()


def _task(cli: str, **kw) -> dict:
    return {"executor": cli, "prompt": "faça X", "task_type": "tests", "reason": "forte em testes", **kw}


def _bearer(token: str, **extra) -> dict:
    return {"Authorization": f"Bearer {token}", **extra}


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


# ------------------------------------------------------------------------------------ pilha completa por CLI
@pytest.mark.parametrize("cli", CLIS)
async def test_hardening_stack_over_real_server_and_helper(tmp_path, cli):
    FakeTerminal.instances.clear()
    store = SettingsStore(tmp_path / "app.json")
    store.save(_settings())
    mgr = Manager(store, base_url="http://127.0.0.1:1", token="never-used", terminal_factory=FakeTerminal,
                  state_path=tmp_path / "ws.json")
    await mgr.start(restore=False)

    def factory(base):
        mgr.base_url = base
        return create_app(mgr, restore=False, ui_token=UI)

    helpers: list[Helper] = []
    try:
        async with serving(factory) as (base, port):
            ws = await mgr.create_workspace("w", str(tmp_path), cli)
            orch_id = ws.orchestrator_id
            orch_tok = env_token(orch_id)

            # ---- orquestrador (helper real) abre um executor do mesmo CLI
            orch = await Helper.start(base, ws.id, orch_id, orch_tok)
            helpers.append(orch)
            spawned = await orch.call("spawn_agents", agents=[_task(cli, title="A")])
            assert not spawned["result"].get("isError"), spawned
            ex_id = json.loads(spawned["result"]["content"][0]["text"])["agents"][0]["agent_id"]
            ex_tok = env_token(ex_id)
            assert len({orch_tok, ex_tok}) == 2 and UI not in (orch_tok, ex_tok)

            async with httpx.AsyncClient(base_url=base, timeout=20) as http:
                # ---- Host guard: loopback passa; qualquer outro Host cai mesmo com token válido
                ok = await http.get(f"/mcp/{ws.id}/agents", headers=_bearer(orch_tok))
                assert ok.status_code == 200, ok.text
                for evil in ("evil.com", f"evil.com:{port}", f"127.0.0.1.evil.com:{port}"):
                    res = await http.get(f"/mcp/{ws.id}/agents", headers=_bearer(orch_tok, Host=evil))
                    assert res.status_code == 421, evil
                    res = await http.get("/api/state", headers=_bearer(UI, Host=evil))
                    assert res.status_code == 421, evil

                # ---- token por agente: o executor (mesmo forjando o id do orquestrador) leva 403; sem token 401
                for forged in ({}, {"X-Geppetto-Agent": orch_id}):
                    for method, path, body in [
                            ("POST", f"/mcp/{ws.id}/spawn", {"agents": [_task(cli)]}),
                            ("POST", f"/mcp/{ws.id}/send", {"agent_id": ex_id, "message": "oi"}),
                            ("POST", f"/mcp/{ws.id}/kill", {"agent_id": ex_id}),
                            ("GET", f"/mcp/{ws.id}/agents", None)]:
                        res = await http.request(method, path, json=body, headers=_bearer(ex_tok, **forged))
                        assert res.status_code == 403, (method, path, res.text)
                assert (await http.get(f"/mcp/{ws.id}/agents")).status_code == 401
                assert (await http.get(f"/mcp/{ws.id}/agents", headers=_bearer("nope"))).status_code == 401
                assert (await http.get(f"/mcp/{ws.id}/agents", headers=_bearer(UI))).status_code == 401
                # token do agente não abre a API da UI; token na query não vale em HTTP
                assert (await http.get("/api/state", headers=_bearer(orch_tok))).status_code == 401
                assert (await http.get(f"/mcp/{ws.id}/agents?token={orch_tok}")).status_code == 401

                # ---- helper real do executor: tudo negado; o executor segue vivo
                ex = await Helper.start(base, ws.id, orch_id, ex_tok)  # forja o id do orquestrador
                helpers.append(ex)
                for name, args in [("spawn_agents", {"agents": [_task(cli)]}),
                                   ("send_to_agent", {"agent_id": ex_id, "message": "oi"}),
                                   ("stop_agent", {"agent_id": ex_id}),
                                   ("wait_agents", {"agent_ids": [ex_id], "timeout_seconds": 1})]:
                    res = await ex.call(name, **args)
                    assert res["result"]["isError"], (name, res)
                assert mgr.agents[ex_id].status != "killed"
                assert len([a for a in mgr.agents.values() if a.role == "executor"]) == 1
                listed = await orch.call("list_agents")
                assert not listed["result"].get("isError"), listed

                # ---- headers de segurança + CSP nas respostas reais
                for path, headers in (("/", {}), ("/assets/app.js", {}), ("/api/state", _bearer(UI))):
                    res = await http.get(path, headers=headers)
                    assert res.status_code == 200, path
                    assert res.headers["X-Content-Type-Options"] == "nosniff"
                    assert res.headers["X-Frame-Options"] == "DENY"
                    assert res.headers["Referrer-Policy"] == "no-referrer"
                    csp = res.headers["Content-Security-Policy"]
                    assert "default-src 'self'" in csp and "script-src 'self'" in csp
                    assert "unsafe-eval" not in csp and "frame-ancestors 'none'" in csp
                bad = await http.get("/api/state", headers=_bearer(UI, Host="evil.com"))
                assert bad.headers["X-Content-Type-Options"] == "nosniff"  # até a recusa leva os headers

            # ---- /ws: Origin estranho recusado antes de aceitar; o da própria porta passa (com o token da UI)
            for origin in ("https://evil.com", f"http://evil.com:{port}", f"http://127.0.0.1:{port + 1}", "null"):
                with pytest.raises(InvalidHandshake):
                    async with ws_connect(f"ws://127.0.0.1:{port}/ws?token={UI}", origin=origin):
                        pass
            with pytest.raises(InvalidHandshake):  # origem ok, mas sem o token da UI
                async with ws_connect(f"ws://127.0.0.1:{port}/ws", origin=f"http://127.0.0.1:{port}"):
                    pass
            with pytest.raises(InvalidHandshake):  # o token de um agente não abre o /ws da UI
                async with ws_connect(f"ws://127.0.0.1:{port}/ws?token={orch_tok}", origin=f"http://127.0.0.1:{port}"):
                    pass
            async with ws_connect(f"ws://127.0.0.1:{port}/ws?token={UI}", origin=f"http://127.0.0.1:{port}") as sock:
                assert json.loads(await asyncio.wait_for(sock.recv(), 10))["type"] == "snapshot"

            # ---- arquivos de sessão: 0600/0700, só o token do PRÓPRIO agente
            tokens = {orch_id: orch_tok, ex_id: ex_tok}
            for agent_id, own in tokens.items():
                sdir = paths.sessions_dir() / agent_id
                files = [p for p in sdir.rglob("*") if p.is_file()]
                if cli == "claude":  # os demais CLIs levam MCP/token por env/argv e podem não gravar nada na pasta
                    assert files, f"{cli}: sem arquivos de sessão em {sdir}"
                term = next(t for t in reversed(FakeTerminal.instances) if t.env.get("GEPPETTO_AGENT_ID") == agent_id)
                blob = json.dumps([term.argv, {k: v for k, v in term.env.items() if k != "GEPPETTO_TOKEN"}], default=str)
                for other_id, other in tokens.items():
                    if other_id != agent_id:
                        assert other not in blob, (cli, "argv/env")
                assert UI not in blob and "never-used" not in blob, (cli, "argv/env")
                for f in files:
                    text = f.read_text(encoding="utf-8", errors="replace")
                    for other_id, other in tokens.items():
                        if other_id != agent_id:
                            assert other not in text, (cli, f)
                    assert UI not in text and "never-used" not in text, (cli, f)
                    if POSIX:
                        assert _mode(f) == 0o600, (cli, f, oct(_mode(f)))
                if POSIX:
                    assert (not sdir.exists() or _mode(sdir) == 0o700) and _mode(paths.sessions_dir()) == 0o700
            if POSIX:
                assert _mode(paths.home_dir()) == 0o700

            # ---- pausar limpa as pastas de sessão (só dentro de sessions_dir) e retomar funciona
            outside = tmp_path / "keep.txt"
            outside.write_text("keep", encoding="utf-8")
            await mgr.close_workspace(ws.id)
            assert not (paths.sessions_dir() / orch_id).exists()
            assert outside.is_file() and paths.sessions_dir().is_dir()
            assert mgr.agent_for_token(orch_tok) is None  # token morre com a sessão
            await mgr.resume_workspace(ws.id)
            new_tok = env_token(orch_id)
            assert new_tok != orch_tok and mgr.agent_for_token(new_tok).id == orch_id
            if cli == "claude":
                assert any((paths.sessions_dir() / orch_id).iterdir()), "sessão não regenerada ao retomar"
            async with httpx.AsyncClient(base_url=base, timeout=20) as http:
                assert (await http.get(f"/mcp/{ws.id}/agents", headers=_bearer(new_tok))).status_code == 200
                assert (await http.get(f"/mcp/{ws.id}/agents", headers=_bearer(orch_tok))).status_code == 401
    finally:
        for h in helpers:
            await h.close()
        await mgr.shutdown()


# ------------------------------------------------------------------------------------ licença x ponte MCP
@pytest.mark.usefixtures("remote_api_enabled")
@pytest.mark.usefixtures("fake_claude_on_path")
@pytest.mark.parametrize("cli", CLIS)
async def test_revalidation_required_blocks_mcp_bridge_over_real_server(tmp_path, monkeypatch, cli):
    app, manager, lic, ws = await _gate(tmp_path, monkeypatch, token=_valid_token())
    helper = None

    def factory(base):
        manager.base_url = base
        return app

    try:
        async with serving(factory) as (base, port):
            orch_id = manager.workspaces[ws.id].orchestrator_id  # o restore do lifespan recria o orquestrador
            manager.agents[orch_id].provider = cli  # a trava vale para o orquestrador de qualquer CLI

            def alive_token() -> str:
                # a trava mata o orquestrador (token revogado => 401); simulamos um processo que sobreviveu
                # com token válido para provar que a LICENÇA, por si só, fecha a ponte (403)
                manager.agents[orch_id].status = "running"
                return manager.issue_agent_token(orch_id)

            async with httpx.AsyncClient(base_url=base, timeout=20) as http:
                ui = {"Authorization": "Bearer ui-t"}
                assert (await http.get("/api/license", headers=ui)).json()["status"] == "active"
                helper = await Helper.start(base, ws.id, orch_id, alive_token())
                ok = await helper.call("list_agents")
                assert not ok["result"].get("isError"), ok

                _offline(lic)
                seed_envelope(lic.path, iat=int(time.time()) - LIMIT - 5)
                body = (await http.post("/api/license/refresh", headers=ui)).json()
                assert body["status"] == "revalidation_required" and not body["valid"]

                await helper.close()
                helper = await Helper.start(base, ws.id, orch_id, alive_token())
                for name, args in [("spawn_agents", {"agents": [_task(cli)]}),
                                   ("send_to_agent", {"agent_id": orch_id, "message": "m"})]:
                    res = await helper.call(name, **args)
                    assert res["result"]["isError"], (cli, name, res)
                    assert "revalid" in json.dumps(res).lower() or "licen" in json.dumps(res).lower(), res
                for path, payload in [(f"/mcp/{ws.id}/spawn", {"agents": [_task(cli)]}),
                                      (f"/mcp/{ws.id}/send", {"agent_id": orch_id, "message": "m"})]:
                    res = await http.post(path, json=payload, headers=_bearer(alive_token()))
                    assert res.status_code == 403, (path, res.text)
                # Host guard continua valendo por cima da licença
                res = await http.post(f"/mcp/{ws.id}/send", json={"agent_id": orch_id, "message": "m"},
                                      headers=_bearer(alive_token(), Host="evil.com"))
                assert res.status_code == 421
    finally:
        if helper is not None:
            await helper.close()
