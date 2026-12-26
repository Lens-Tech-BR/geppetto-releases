"""
O orquestrador fica MARCADO na sessão (e no agente) quando ela nasce: retomar, reabrir e reiniciar não dependem
do que está em Configurações (orquestradores e IAs) naquele momento.
"""

import json
import os
import sys
from copy import deepcopy
from pathlib import Path

import httpx
from conftest import orchestrator_auth_hook
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from geppetto_app.manager import Manager  # noqa: E402
from geppetto_app.server import create_app  # noqa: E402
from geppetto_app.settings import SettingsStore, claude_agy_fixture  # noqa: E402


@pytest.fixture(autouse=True)
def _isolated_home(tmp_path, monkeypatch):
    for key in [k for k in os.environ if k.startswith("GEPPETTO_")]:
        monkeypatch.delenv(key)
    monkeypatch.setenv("GEPPETTO_HOME", str(tmp_path / "home"))


@pytest.fixture(autouse=True)
def fake_bin(tmp_path, monkeypatch):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    for name in ("claude", "claude.exe", "agy", "agy.exe", "codex", "codex.exe", "cursor-agent", "cursor-agent.exe"):
        stub = bin_dir / name
        stub.write_text("#!/bin/sh\nexit 0\n")
        stub.chmod(0o755)
    monkeypatch.setenv("PATH", str(bin_dir) + os.pathsep + os.environ.get("PATH", ""))
    return bin_dir


class FakeTerminal:
    instances: list["FakeTerminal"] = []

    def __init__(self, argv, cwd, env, rows, cols, on_output, on_exit):
        self.argv, self.cwd, self.on_exit = argv, cwd, on_exit
        self.written: list[str] = []
        self.pid = 1
        FakeTerminal.instances.append(self)

    def write(self, data):
        self.written.append(data)

    def resize(self, rows, cols):
        pass

    def kill(self):
        self.on_exit(1)


def _settings_dict(orchestrator: dict | None = None) -> dict:
    """claude + agy; o orquestrador padrão é o `orchestrator` (perfil sem id: o id é gerado)."""
    data = claude_agy_fixture().to_dict()
    data["orchestrators"] = [orchestrator or {"provider": "claude", "model": "opus", "label": "Maestro", "effort": "high"}]
    data["general"]["default_orchestrator"] = ""
    return data


async def _manager(tmp_path, data: dict | None = None, restore: bool = False) -> Manager:
    FakeTerminal.instances.clear()
    store = SettingsStore(tmp_path / "app.json")
    if data is not None:
        store.save(data)
    mgr = Manager(store, base_url="http://127.0.0.1:1", token="t", terminal_factory=FakeTerminal,
                  state_path=tmp_path / "ws.json")
    await mgr.start(restore=restore)
    return mgr


def _client(mgr: Manager) -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=create_app(mgr, restore=False))
    return httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1", headers={"Authorization": "Bearer t"},
                             event_hooks={"request": [orchestrator_auth_hook(mgr)]})


async def _put(http: httpx.AsyncClient, mgr: Manager, mutate) -> None:
    body = deepcopy(mgr.settings.to_dict())
    mutate(body)
    res = await http.put("/api/settings", json=body)
    assert res.status_code == 200, res.text


def _argv_value(argv: list[str], flag: str) -> str:
    return argv[argv.index(flag) + 1]


# ---------------------------------------------------------------------------------- 1. perfil removido
async def test_resume_works_after_orchestrator_profile_is_removed(tmp_path, fake_bin):
    mgr = await _manager(tmp_path, _settings_dict())
    ws = await mgr.create_workspace("w", str(tmp_path))
    orch = mgr.agents[ws.orchestrator_id]
    assert (ws.orchestrator_profile, ws.orchestrator_label, ws.orchestrator_provider, ws.orchestrator_model) == (
        "claude-opus-high", "Maestro", "claude", "opus")
    assert orch.effort == "high" and orch.provider_snapshot and orch.provider_snapshot["id"] == "claude"
    assert "orchestrator_snapshot" not in ws.public()  # o snapshot carrega o env da IA: nunca vai para o WS
    ws.orchestrator_session_id = orch.session_id = "sessao-xyz"
    await mgr.close_workspace(ws.id)

    async with _client(mgr) as http:
        await _put(http, mgr, lambda b: b.update(orchestrators=[]))  # nenhum orquestrador sobra
        assert mgr.settings.orchestrators == []
        res = await http.post(f"/api/workspaces/{ws.id}/resume")
    assert res.status_code == 200, res.text
    assert ws.open and ws.orchestrator_id == orch.id  # o MESMO agente
    argv = FakeTerminal.instances[-1].argv
    assert _argv_value(argv, "--resume") == "sessao-xyz"
    assert _argv_value(argv, "--model") == "opus"
    assert "--effort=high" in argv
    assert (orch.profile_label, ws.orchestrator_profile, orch.effort) == ("Maestro", "claude-opus-high", "high")
    await mgr.shutdown()


async def test_agy_orchestrator_resumes_with_conversation_after_removal(tmp_path, fake_bin):
    agy = {"provider": "agy", "model": "gemini-4-argon-high", "label": "Argos"}
    mgr = await _manager(tmp_path, _settings_dict(agy))
    ws = await mgr.create_workspace("w", str(tmp_path))
    orch = mgr.agents[ws.orchestrator_id]
    assert ws.orchestrator_profile == "agy-gemini-4-argon-high"
    ws.orchestrator_session_id = orch.session_id = "conv-123"
    await mgr.close_workspace(ws.id)

    async with _client(mgr) as http:
        await _put(http, mgr, lambda b: b.update(orchestrators=[]))
        res = await http.post(f"/api/workspaces/{ws.id}/resume")
    assert res.status_code == 200, res.text
    argv = FakeTerminal.instances[-1].argv
    assert "conv-123" in argv and "gemini-4-argon-high" in argv
    assert (ws.orchestrator_id, orch.profile_label, orch.model) == (orch.id, "Argos", "gemini-4-argon-high")
    await mgr.shutdown()


# ---------------------------------------------------------------------------------- 2. IA desativada/removida
@pytest.mark.parametrize("how", ["disabled", "removed"])
async def test_resume_works_after_provider_is_disabled_or_removed(tmp_path, fake_bin, how):
    mgr = await _manager(tmp_path, _settings_dict())
    ws = await mgr.create_workspace("w", str(tmp_path))
    orch = mgr.agents[ws.orchestrator_id]
    ws.orchestrator_session_id = orch.session_id = "sessao-xyz"
    await mgr.close_workspace(ws.id)

    def mutate(body):
        body["orchestrators"] = []
        body["executors"] = [x for x in body["executors"] if x["provider"] != "claude"]
        if how == "disabled":
            for prov in body["providers"]:
                if prov["id"] == "claude":
                    prov["enabled"] = False
        else:
            body["providers"] = [p for p in body["providers"] if p["id"] != "claude"]

    async with _client(mgr) as http:
        await _put(http, mgr, mutate)
        res = await http.post(f"/api/workspaces/{ws.id}/resume")
    assert res.status_code == 200, res.text
    assert ws.open and ws.orchestrator_id == orch.id
    assert orch.status != "failed", orch.error
    argv = FakeTerminal.instances[-1].argv
    assert _argv_value(argv, "--resume") == "sessao-xyz" and _argv_value(argv, "--model") == "opus"
    assert "--effort=high" in argv
    # Nova sessão, ao contrário, continua exigindo IA configurada e ativa.
    with pytest.raises(ValueError):
        await mgr.create_workspace("outra", str(tmp_path))
    await mgr.shutdown()


# ---------------------------------------------------------------------------------- 3. formato antigo
def _write_old_state(tmp_path: Path, open_: bool) -> None:
    ws = {"id": "ws_old", "name": "Velha", "cwd": str(tmp_path), "slug": "velha", "orchestrator_profile": "claude-opus-high",
          "orchestrator_id": "ag_orch", "orchestrator_session_id": "sessao-1", "created_at": 1.0, "open": open_,
          "closed_at": None if open_ else 5.0, "seq": 0}
    orch = {"id": "ag_orch", "workspace_id": "ws_old", "role": "orchestrator", "profile_id": "claude-opus-high",
            "profile_label": "Maestro", "provider_id": "claude", "adapter": "claude", "model": "opus", "effort": "high",
            "title": "Orquestrador · Maestro", "cwd": str(tmp_path), "name": "velha", "status": "exited",
            "started_at": 2.0, "session_id": "sessao-1"}
    (tmp_path / "ws.json").write_text(json.dumps({"version": 2, "workspaces": [ws], "agents": [orch]}), encoding="utf-8")


@pytest.mark.parametrize("open_", [False, True])
async def test_old_state_without_snapshots_resumes_after_profile_removed(tmp_path, fake_bin, open_):
    data = _settings_dict()
    data["orchestrators"] = []  # o orquestrador já tinha sido removido do app.json antes de abrir o app
    (tmp_path / "app.json").write_text(json.dumps({**data, "version": 5}), encoding="utf-8")
    _write_old_state(tmp_path, open_)
    mgr = await _manager(tmp_path, restore=True)  # _restore → (open) ensure_open_orchestrators
    ws = mgr.workspaces["ws_old"]
    assert mgr.settings.orchestrators == []
    # as marcações foram deduzidas do agente antigo
    assert ws.orchestrator_snapshot and ws.orchestrator_snapshot["provider"]["id"] == "claude"
    assert (ws.orchestrator_label, ws.orchestrator_provider, ws.orchestrator_model) == ("Maestro", "claude", "opus")
    assert mgr.agents["ag_orch"].provider_snapshot["id"] == "claude"
    if not open_:
        assert FakeTerminal.instances == []
        await mgr.resume_workspace("ws_old")
    assert ws.open and ws.orchestrator_id == "ag_orch"
    argv = FakeTerminal.instances[-1].argv
    assert _argv_value(argv, "--resume") == "sessao-1" and "--effort=high" in argv
    disk = json.loads((tmp_path / "ws.json").read_text(encoding="utf-8"))
    assert disk["workspaces"][0]["orchestrator_snapshot"]["profile"]["model"] == "opus"
    assert disk["agents"][0]["provider_snapshot"]["id"] == "claude"
    await mgr.shutdown()


async def test_v1_state_without_agents_infers_orchestrator_from_profile_id(tmp_path, fake_bin):
    data = _settings_dict()
    data["orchestrators"] = []
    (tmp_path / "app.json").write_text(json.dumps({**data, "version": 5}), encoding="utf-8")
    old = [{"id": "ws_v1", "name": "V1", "cwd": str(tmp_path), "slug": "v1", "orchestrator_profile": "claude-opus-high",
            "orchestrator_session_id": "sessao-9", "open": False, "closed_at": 3.0}]
    (tmp_path / "ws.json").write_text(json.dumps(old), encoding="utf-8")
    mgr = await _manager(tmp_path, restore=True)
    await mgr.resume_workspace("ws_v1")
    ws = mgr.workspaces["ws_v1"]
    orch = mgr.agents[ws.orchestrator_id]
    assert (orch.provider_id, orch.model, orch.effort) == ("claude", "opus", "high")
    assert _argv_value(FakeTerminal.instances[-1].argv, "--resume") == "sessao-9"
    await mgr.shutdown()


# ---------------------------------------------------------------------------------- 4. "Reiniciar orquestrador"
async def test_restart_button_works_after_orchestrator_removed(tmp_path, fake_bin):
    mgr = await _manager(tmp_path, _settings_dict())
    ws = await mgr.create_workspace("w", str(tmp_path))
    orch = mgr.agents[ws.orchestrator_id]
    ws.orchestrator_session_id = orch.session_id = "sessao-xyz"
    async with _client(mgr) as http:
        await _put(http, mgr, lambda b: b.update(orchestrators=[]))
        await mgr.kill(orch.id)  # o CLI caiu
        assert orch.status in ("exited", "killed", "failed")
        res = await http.post(f"/api/workspaces/{ws.id}/orchestrator", json={"resume": True})
    assert res.status_code == 200, res.text
    assert res.json()["id"] == orch.id and ws.orchestrator_id == orch.id
    assert _argv_value(FakeTerminal.instances[-1].argv, "--resume") == "sessao-xyz"
    await mgr.shutdown()


async def test_explicit_switch_marks_the_new_orchestrator(tmp_path, fake_bin):
    data = _settings_dict()
    data["orchestrators"].append({"provider": "agy", "model": "gemini-4-hydrogen-medium", "label": "Hidro"})
    mgr = await _manager(tmp_path, data)
    ws = await mgr.create_workspace("w", str(tmp_path))
    first = ws.orchestrator_id
    async with _client(mgr) as http:
        res = await http.post(f"/api/workspaces/{ws.id}/orchestrator", json={"orchestrator": "agy-gemini-4-hydrogen-medium"})
    assert res.status_code == 200, res.text
    assert ws.orchestrator_id != first and first not in mgr.agents
    assert (ws.orchestrator_profile, ws.orchestrator_provider, ws.orchestrator_model, ws.orchestrator_label) == (
        "agy-gemini-4-hydrogen-medium", "agy", "gemini-4-hydrogen-medium", "Hidro")
    assert mgr.agents[ws.orchestrator_id].provider_id == "agy"
    await mgr.shutdown()


# ---------------------------------------------------------------------------------- 5. linha editada
async def test_editing_a_settings_row_does_not_hijack_started_sessions(tmp_path, fake_bin):
    mgr = await _manager(tmp_path, _settings_dict({"provider": "claude", "model": "opus", "label": "Maestro"}))
    ws = await mgr.create_workspace("w", str(tmp_path))
    orch = mgr.agents[ws.orchestrator_id]
    assert ws.orchestrator_profile == "claude-opus"
    ws.orchestrator_session_id = orch.session_id = "sessao-xyz"
    await mgr.close_workspace(ws.id)

    def swap_row(body):  # a MESMA linha passa a ser agy + gemini
        body["orchestrators"][0].update(provider="agy", model="gemini-4-hydrogen-medium")

    async with _client(mgr) as http:
        await _put(http, mgr, swap_row)
        assert mgr.settings.orchestrators[0].provider == "agy"
        res = await http.post(f"/api/workspaces/{ws.id}/resume")
    assert res.status_code == 200, res.text
    assert (ws.orchestrator_provider, ws.orchestrator_model) == ("claude", "opus")
    assert (orch.provider_id, orch.model, orch.adapter) == ("claude", "opus", "claude")
    assert ws.orchestrator_profile == "claude-opus" and orch.profile_id == "claude-opus"
    argv = FakeTerminal.instances[-1].argv
    assert _argv_value(argv, "--model") == "opus" and _argv_value(argv, "--resume") == "sessao-xyz"
    await mgr.shutdown()


async def test_same_ia_and_model_rename_still_follows_the_new_id(tmp_path, fake_bin):
    mgr = await _manager(tmp_path, _settings_dict({"provider": "claude", "model": "opus"}))
    ws = await mgr.create_workspace("w", str(tmp_path))
    orch = mgr.agents[ws.orchestrator_id]
    async with _client(mgr) as http:
        await _put(http, mgr, lambda b: b["orchestrators"][0].update(effort="high"))
    assert (ws.orchestrator_profile, orch.profile_id, orch.effort) == ("claude-opus-high", "claude-opus-high", "high")
    assert ws.orchestrator_snapshot["profile"]["effort"] == "high"
    await mgr.shutdown()


# ---------------------------------------------------------------------------------- 6. rollback
async def test_failed_resume_leaves_the_workspace_closed(tmp_path, fake_bin):
    (tmp_path / "app.json").write_text(json.dumps({**_settings_dict(), "version": 5}), encoding="utf-8")
    old = [{"id": "ws_bad", "name": "Ruim", "cwd": str(tmp_path), "slug": "ruim", "orchestrator_profile": "fantasma-modelo-x",
            "open": False, "closed_at": 3.0}]
    (tmp_path / "ws.json").write_text(json.dumps(old), encoding="utf-8")
    mgr = await _manager(tmp_path, restore=True)
    ws = mgr.workspaces["ws_bad"]
    assert not ws.open
    async with _client(mgr) as http:
        res = await http.post("/api/workspaces/ws_bad/resume")
    assert res.status_code >= 400
    assert ws.open is False and ws.closed_at == 3.0
    assert ws.orchestrator_id is None and not mgr.agents
    with pytest.raises(ValueError, match="não existe mais nas configurações"):
        await mgr.resume_workspace("ws_bad")
    assert ws.open is False
    await mgr.shutdown()
