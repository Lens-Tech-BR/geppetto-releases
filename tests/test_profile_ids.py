"""
Ids de perfil gerados (IA + modelo + reasoning/effort), migração dos ids manuais antigos, o PUT que ignora
o id enviado pela UI e o `profile_label` (nome do agente) gravado em cada agente.
"""

import json
import os
import sys
from dataclasses import asdict
from pathlib import Path

import httpx
from conftest import orchestrator_auth_hook
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from geppetto_app import efficiency  # noqa: E402
from geppetto_app.manager import Agent, Manager  # noqa: E402
from geppetto_app.server import create_app  # noqa: E402
from geppetto_app.settings import (  # noqa: E402
    PRESETS,
    SCHEMA_VERSION,
    Profile,
    SettingsStore,
    assign_profile_ids,
    claude_agy_fixture,
    from_dict,
    parse_settings,
    profile_id_for,
)


@pytest.fixture(autouse=True)
def _isolated_home(tmp_path, monkeypatch):
    for key in [k for k in os.environ if k.startswith("GEPPETTO_")]:
        monkeypatch.delenv(key)
    monkeypatch.setenv("GEPPETTO_HOME", str(tmp_path / "home"))


@pytest.fixture
def fake_bin(tmp_path, monkeypatch):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    # `claude`/`agy`/`codex` sem extensão (POSIX/Linux) e `.exe` (Windows), executáveis: `shutil.which` os acha em qualquer SO.
    for name in ("claude", "claude.exe", "agy", "agy.exe", "codex", "codex.exe"):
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


def _legacy_dict() -> dict:
    """Como um app.json antigo: ids digitados à mão ("opus", "sonnet", "gemini") e o padrão apontando para eles."""
    data = claude_agy_fixture().to_dict()
    data["providers"].append(asdict(next(p for p in PRESETS if p.id == "codex")))
    data["executors"].append({"id": "gpt", "provider": "codex", "model": "gpt-6-astra", "label": "Astra", "effort": "low"})
    data["executors"][0]["label"] = "Ana"  # sonnet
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


# ---------------------------------------------------------------------------------- a regra do id
@pytest.mark.parametrize(("provider", "model", "effort", "expected"), [
    ("claude", "sonnet", "xhigh", "claude-sonnet-xhigh"),
    ("codex", "gpt-6-astra", "low", "codex-gpt-6-astra-low"),
    ("agy", "gemini-4-hydrogen-medium", "", "agy-gemini-4-hydrogen-medium"),  # o nível já vem no modelo
    ("agy", "gemini-4-hydrogen-medium", "medium", "agy-gemini-4-hydrogen-medium"),  # …e não é repetido
    ("cursor", "grok-4.7-medium-fast", "", "cursor-grok-4.7-medium-fast"),
    ("claude", "opus", "", "claude-opus"),  # effort vazio = padrão: sem sufixo
    ("claude", "opus", "  HIGH ", "claude-opus-high"),
    ("claude", "default", "", "claude-default"),
    ("claude", "opus[1m]", "", "claude-opus-1m"),
    ("Minha_IA", "Modelo/Estranho:1", "", "minha-ia-modelo-estranho-1"),  # só [a-z0-9.-]
    ("agy", "", "", "agy-default"),
])
def test_profile_id_rule(provider, model, effort, expected):
    got = profile_id_for(provider, model, effort)
    assert got == expected
    assert got == got.lower() and all(c.isalnum() and c.isascii() or c in ".-" for c in got)
    assert not got.startswith("-") and not got.endswith("-") and "--" not in got


def test_profile_id_is_stable():
    assert profile_id_for("claude", "sonnet", "high") == profile_id_for("claude", "sonnet", "high")


def test_collisions_get_numbered_suffix_in_list_order():
    profiles = [Profile("", "claude", "sonnet", label=f"p{i}") for i in range(3)]
    profiles.append(Profile("", "claude", "sonnet-2"))  # o id natural "claude-sonnet-2" já foi tomado
    assign_profile_ids(profiles)
    assert [p.id for p in profiles] == ["claude-sonnet", "claude-sonnet-2", "claude-sonnet-3", "claude-sonnet-2-2"]
    again = [Profile("", "claude", "sonnet") for _ in range(3)] + [Profile("", "claude", "sonnet-2")]
    assign_profile_ids(again)
    assert [p.id for p in again] == [p.id for p in profiles]  # determinístico


def test_orchestrators_and_executors_are_separate_id_spaces():
    data = claude_agy_fixture().to_dict()
    data["orchestrators"] = [{"id": "x", "provider": "claude", "model": "sonnet"}]
    data["executors"] = [{"id": "y", "provider": "claude", "model": "sonnet"}]
    settings = from_dict(data)
    assert settings.orchestrators[0].id == settings.executors[0].id == "claude-sonnet"  # sem -2 entre papéis


def test_from_dict_recomputes_ids_ignoring_the_sent_one():
    data = claude_agy_fixture().to_dict()
    data["executors"][0]["id"] = "ia-do-usuario"  # sonnet
    data["executors"].append({"provider": "agy", "model": "gemini-4-hydrogen-medium"})  # perfil novo: sem id
    settings = from_dict(data)
    assert [p.id for p in settings.executors] == [
        "claude-sonnet", "agy-gemini-3.8-flash-medium", "agy-gemini-4-hydrogen-medium"]
    assert settings.orchestrators[0].id == "claude-opus" and settings.general.default_orchestrator == "claude-opus"


def test_id_follows_provider_model_and_effort_never_stale_label():
    """O bug "gemini-argon-low / Gemini 4 Argon · low" com modelo hydrogen-medium: id e rótulo manuais divergiam."""
    data = claude_agy_fixture().to_dict()
    data["executors"] = [{
        "id": "gemini-argon-low", "label": "Gemini 4 Argon · low", "provider": "agy", "model": "gemini-4-hydrogen-medium",
    }]
    settings = from_dict(data)
    assert settings.executors[0].id == "agy-gemini-4-hydrogen-medium"
    assert settings.executors[0].label == "Gemini 4 Argon · low"  # o rótulo é do usuário: mantido
    assert settings.id_aliases["executors"] == {"gemini-argon-low": "agy-gemini-4-hydrogen-medium"}


def test_labels_are_kept_and_trimmed_and_empty_is_fine():
    data = claude_agy_fixture().to_dict()
    data["executors"][0]["label"] = "  Bob "
    data["executors"][1].pop("label")
    sonnet, gemini = from_dict(data).executors
    assert sonnet.label == "Bob" and gemini.label == ""


def test_suggestions_use_the_same_id_function():
    cand = efficiency.Candidate(provider="agy", model="gemini-4-hydrogen-low", effort="")
    assert cand.profile_id == profile_id_for("agy", "gemini-4-hydrogen-low", "") == "agy-gemini-4-hydrogen-low"
    assert efficiency.Candidate(provider="claude", model="sonnet", effort="xhigh").profile_id == "claude-sonnet-xhigh"
    assert efficiency.Candidate(provider="codex", model="gpt-6-astra", effort="low").profile_id == "codex-gpt-6-astra-low"


# ---------------------------------------------------------------------------------- app.json antigo
def test_old_app_json_is_migrated_with_aliases_and_default_orchestrator(tmp_path):
    data = _legacy_dict()
    data["general"]["default_orchestrator"] = "opus"
    path = tmp_path / "app.json"
    path.write_text(json.dumps({"version": 4, **data}), encoding="utf-8")

    settings = SettingsStore(path).get()
    assert [p.id for p in settings.executors] == ["claude-sonnet", "agy-gemini-3.8-flash-medium", "codex-gpt-6-astra-low"]
    assert settings.general.default_orchestrator == "claude-opus"
    assert settings.executor("sonnet").id == "claude-sonnet"  # id antigo ainda resolve
    assert settings.orchestrator("opus").id == "claude-opus"
    assert settings.executor("nao-existe") is None

    saved = json.loads(path.read_text(encoding="utf-8"))  # gravado na hora, no padrão tmp + replace
    assert saved["version"] == SCHEMA_VERSION
    assert saved["general"]["default_orchestrator"] == "claude-opus"
    assert saved["id_aliases"] == {
        "orchestrators": {"opus": "claude-opus"},
        "executors": {"sonnet": "claude-sonnet", "gemini": "agy-gemini-3.8-flash-medium", "gpt": "codex-gpt-6-astra-low"},
    }
    assert not path.with_suffix(".tmp").exists()
    mtime = path.stat().st_mtime_ns
    assert SettingsStore(path).get().to_dict() == settings.to_dict()  # recarregar não muda nada
    assert path.stat().st_mtime_ns == mtime  # …nem reescreve o arquivo


def test_aliases_follow_later_renames_and_drop_dead_targets():
    first, renames = parse_settings(_legacy_dict())
    assert renames["executors"]["sonnet"] == "claude-sonnet"
    data = first.to_dict()
    data["executors"][0]["effort"] = "high"  # claude-sonnet → claude-sonnet-high
    second, renames = parse_settings(data)
    assert renames["executors"] == {"claude-sonnet": "claude-sonnet-high"}
    assert second.id_aliases["executors"]["sonnet"] == "claude-sonnet-high"  # a cadeia é compactada
    assert second.id_aliases["executors"]["claude-sonnet"] == "claude-sonnet-high"
    assert second.executor("sonnet").effort == "high"
    data = second.to_dict()
    data["executors"] = [p for p in data["executors"] if p["provider"] != "claude"]
    third, _ = parse_settings(data)
    assert "sonnet" not in third.id_aliases["executors"]  # destino removido: o alias não vale mais


# ---------------------------------------------------------------------------------- PUT /api/settings
async def test_put_settings_ignores_the_sent_id_and_returns_generated_ones(tmp_path, fake_bin):
    mgr = await _manager(tmp_path, claude_agy_fixture().to_dict())
    body = mgr.settings.to_dict()
    body["id_aliases"] = {"executors": {"hacker": "claude-sonnet"}}  # a UI não controla os aliases
    sonnet = next(p for p in body["executors"] if p["provider"] == "claude")
    sonnet["id"] = "id-inventado-pela-ui"
    sonnet["label"] = "Ana"
    body["executors"].append({"id": "", "provider": "claude", "model": "haiku", "effort": "low", "label": ""})
    async with _client(mgr) as http:
        res = await http.put("/api/settings", json=body)
    assert res.status_code == 200
    saved = res.json()
    ids = [p["id"] for p in saved["executors"]]
    assert ids == ["claude-sonnet", "agy-gemini-3.8-flash-medium", "claude-haiku-low"]
    assert [p["label"] for p in saved["executors"]][:1] == ["Ana"]
    assert "hacker" not in saved["id_aliases"]["executors"]
    assert saved["id_aliases"]["executors"]["id-inventado-pela-ui"] == "claude-sonnet"
    on_disk = json.loads((tmp_path / "app.json").read_text(encoding="utf-8"))
    assert [p["id"] for p in on_disk["executors"]] == ids
    await mgr.shutdown()


async def test_put_settings_updates_live_references_and_persisted_state(tmp_path, fake_bin):
    """Troca de effort do perfil em uso: sessão, agentes (vivos e no workspaces.json) e padrão seguem o id novo."""
    mgr = await _manager(tmp_path, claude_agy_fixture().to_dict())
    ws = await mgr.create_workspace("w", str(tmp_path))
    ex = await mgr.spawn(ws.id, "claude-sonnet", "tarefa")
    orch = mgr.agents[ws.orchestrator_id]
    assert (ws.orchestrator_profile, orch.profile_id, ex.profile_id) == ("claude-opus", "claude-opus", "claude-sonnet")

    body = mgr.settings.to_dict()
    next(p for p in body["orchestrators"])["effort"] = "high"
    next(p for p in body["executors"] if p["provider"] == "claude")["effort"] = "xhigh"
    async with _client(mgr) as http:
        res = await http.put("/api/settings", json=body)
    assert res.status_code == 200
    assert res.json()["general"]["default_orchestrator"] == "claude-opus-high"
    assert (ws.orchestrator_profile, orch.profile_id, ex.profile_id) == (
        "claude-opus-high", "claude-opus-high", "claude-sonnet-xhigh")
    disk = json.loads((tmp_path / "ws.json").read_text(encoding="utf-8"))
    assert disk["workspaces"][0]["orchestrator_profile"] == "claude-opus-high"
    assert {a["id"]: a["profile_id"] for a in disk["agents"]} == {orch.id: "claude-opus-high", ex.id: "claude-sonnet-xhigh"}

    # Orquestradores que lembram o id antigo continuam funcionando, e id desconhecido lista as opções.
    assert (await mgr.spawn(ws.id, "claude-sonnet", "outra")).profile_id == "claude-sonnet-xhigh"
    assert (await mgr.spawn(ws.id, "sonnet", "legada")).profile_id == "claude-sonnet-xhigh"
    with pytest.raises(ValueError, match="Disponíveis: claude-sonnet-xhigh"):
        await mgr.spawn(ws.id, "nao-existe", "x")
    await mgr.shutdown()


# ---------------------------------------------------------------------------------- workspaces.json antigo
def _write_legacy_state(tmp_path: Path, status: str = "idle") -> None:
    ws = {"id": "ws_old", "name": "Velha", "cwd": str(tmp_path), "slug": "velha", "orchestrator_profile": "opus",
          "orchestrator_id": "ag_orch", "orchestrator_session_id": "sessao-1", "created_at": 1.0, "open": True,
          "closed_at": None, "seq": 1}
    base = {"workspace_id": "ws_old", "adapter": "claude", "provider_id": "claude", "title": "t", "cwd": str(tmp_path),
            "status": status, "started_at": 2.0}
    orch = {**base, "id": "ag_orch", "role": "orchestrator", "profile_id": "opus", "model": "opus", "name": "velha",
            "title": "Orquestrador · opus"}
    ex = {**base, "id": "ag_ex", "role": "executor", "profile_id": "sonnet", "model": "sonnet", "name": "velha-1",
          "task_type": "tests", "result": "feito"}
    sess = {**base, "id": "ag_s", "role": "session", "profile_id": "claude", "model": "default", "name": "velha-2"}
    (tmp_path / "ws.json").write_text(json.dumps({"version": 2, "workspaces": [ws], "agents": [orch, ex, sess]}),
                                      encoding="utf-8")


async def test_old_sessions_resume_the_right_orchestrator_after_migration(tmp_path, fake_bin):
    (tmp_path / "app.json").write_text(json.dumps({"version": 4, **_legacy_dict()}), encoding="utf-8")
    _write_legacy_state(tmp_path)
    mgr = await _manager(tmp_path, restore=True)  # o app abre: migra app.json e, ao restaurar, o workspaces.json
    ws = mgr.workspaces["ws_old"]
    assert ws.orchestrator_profile == "claude-opus"
    assert mgr.agents["ag_orch"].profile_id == "claude-opus"
    assert mgr.agents["ag_ex"].profile_id == "claude-sonnet"
    assert mgr.agents["ag_s"].profile_id == "claude"  # sessão avulsa: o "perfil" é a IA, não muda
    assert mgr.agents["ag_ex"].profile_label == "Ana"  # agentes antigos ganham o rótulo atual do perfil
    assert mgr.agents["ag_orch"].profile_label == "Opus"  # o rótulo do fixture
    assert mgr.agents["ag_orch"].title == "Orquestrador · Opus"  # o título mostra o nome do agente, não o id antigo
    # A sessão aberta voltou com o MESMO orquestrador (--resume), sem erro por id inexistente.
    assert ws.orchestrator_id == "ag_orch"
    argv = FakeTerminal.instances[-1].argv
    assert argv[argv.index("--resume") + 1] == "sessao-1"
    disk = json.loads((tmp_path / "ws.json").read_text(encoding="utf-8"))
    assert disk["workspaces"][0]["orchestrator_profile"] == "claude-opus"
    assert {a["id"]: a["profile_id"] for a in disk["agents"]}["ag_ex"] == "claude-sonnet"
    await mgr.shutdown()


async def test_resume_closed_session_with_old_id_when_workspaces_json_was_not_migrated(tmp_path, fake_bin):
    """Queda entre as duas gravações: app.json já novo (com aliases), workspaces.json ainda com o id antigo."""
    store = SettingsStore(tmp_path / "app.json")
    store.save(_legacy_dict())
    _write_legacy_state(tmp_path, status="exited")
    state = json.loads((tmp_path / "ws.json").read_text(encoding="utf-8"))
    state["workspaces"][0]["open"] = False
    (tmp_path / "ws.json").write_text(json.dumps(state), encoding="utf-8")

    mgr = Manager(store, base_url="http://127.0.0.1:1", token="t", terminal_factory=FakeTerminal, state_path=tmp_path / "ws.json")
    FakeTerminal.instances.clear()
    await mgr._restore()
    ws = mgr.workspaces["ws_old"]
    assert not ws.open and ws.orchestrator_profile == "claude-opus"
    await mgr.resume_workspace("ws_old")
    argv = FakeTerminal.instances[-1].argv
    assert argv[argv.index("--resume") + 1] == "sessao-1" and mgr.agents["ag_orch"].profile_id == "claude-opus"
    await mgr.shutdown()


async def test_unresolvable_old_id_still_errors_clearly(tmp_path, fake_bin):
    mgr = await _manager(tmp_path, claude_agy_fixture().to_dict())
    with pytest.raises(ValueError, match="orquestrador"):
        await mgr.create_workspace("w", str(tmp_path), orchestrator_profile="sumiu")
    ws = await mgr.create_workspace("w", str(tmp_path), orchestrator_profile="opus")  # antigo → claude-opus
    assert ws.orchestrator_profile == "claude-opus"
    await mgr.shutdown()


async def test_restart_orchestrator_endpoint_accepts_old_id_and_validates_before_killing(tmp_path, fake_bin):
    mgr = await _manager(tmp_path, claude_agy_fixture().to_dict())
    ws = await mgr.create_workspace("w", str(tmp_path))
    async with _client(mgr) as http:
        bad = await http.post(f"/api/workspaces/{ws.id}/orchestrator", json={"orchestrator": "sumiu"})
        assert bad.status_code == 400 and ws.orchestrator_id in mgr.agents  # nada foi derrubado
        ok = await http.post(f"/api/workspaces/{ws.id}/orchestrator", json={"orchestrator": "opus"})
        assert ok.status_code == 200 and ws.orchestrator_profile == "claude-opus"
    await mgr.shutdown()


# ---------------------------------------------------------------------------------- profile_label e list_executors
async def test_agent_public_has_profile_label_recorded_at_opening(tmp_path, fake_bin):
    data = claude_agy_fixture().to_dict()
    data["orchestrators"][0]["label"] = "Maestro"
    data["executors"][0]["label"] = "Ana"
    data["executors"][1]["label"] = ""  # sem nome do agente
    mgr = await _manager(tmp_path, data)
    ws = await mgr.create_workspace("w", str(tmp_path))
    orch = mgr.agents[ws.orchestrator_id]
    ana = await mgr.spawn(ws.id, "claude-sonnet", "a")
    unnamed = await mgr.spawn(ws.id, "agy-gemini-3.8-flash-medium", "b")
    session = await mgr.open_session(ws.id, "claude")
    assert orch.public()["profile_label"] == "Maestro" and "Maestro" in orch.title
    assert ana.public()["profile_label"] == "Ana"
    assert unnamed.public()["profile_label"] == "" and session.public()["profile_label"] == ""

    # Muda o rótulo e o id do perfil: o agente já aberto mantém o nome da abertura.
    body = mgr.settings.to_dict()
    next(p for p in body["executors"] if p["provider"] == "claude").update(label="Zeca", effort="high")
    async with _client(mgr) as http:
        assert (await http.put("/api/settings", json=body)).status_code == 200
    assert ana.profile_id == "claude-sonnet-high" and ana.public()["profile_label"] == "Ana"
    newer = await mgr.spawn(ws.id, "claude-sonnet-high", "c")
    assert newer.public()["profile_label"] == "Zeca"

    # Sobrevive ao app: gravado no workspaces.json e relido.
    mgr._save_state()
    stored = {a["id"]: a for a in json.loads((tmp_path / "ws.json").read_text(encoding="utf-8"))["agents"]}
    assert stored[ana.id]["profile_label"] == "Ana"
    assert Agent.from_record(stored[ana.id]).profile_label == "Ana"
    await mgr.shutdown()


async def test_list_executors_ids_are_generated_and_label_comes_along(tmp_path, fake_bin):
    data = claude_agy_fixture().to_dict()
    data["executors"][0]["label"] = "Ana"
    mgr = await _manager(tmp_path, data)
    ws = await mgr.create_workspace("w", str(tmp_path))
    async with _client(mgr) as http:
        payload = (await http.get(f"/mcp/{ws.id}/executors")).json()
    by_id = {e["id"]: e for e in payload["executors"]}
    assert list(by_id) == ["claude-sonnet", "agy-gemini-3.8-flash-medium"]
    assert by_id["claude-sonnet"]["label"] == "Ana"
    assert by_id["agy-gemini-3.8-flash-medium"]["label"]  # sem nome: o label cai para o id, nunca vazio
    async with _client(mgr) as http:  # o spawn do MCP aceita o id gerado
        res = await http.post(f"/mcp/{ws.id}/spawn", json={"agents": [
            {"executor": "claude-sonnet", "prompt": "x", "task_type": "tests", "reason": "r"}]})
    assert res.status_code == 200 and res.json()["agents"][0]["executor"] == "claude-sonnet"
    await mgr.shutdown()
