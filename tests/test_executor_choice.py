"""
Escolha de executor: catálogo de capacidades, perfis estruturados (migração do app.json), payload
de list_executors, spawn com task_type/reason e histórico por executor × tipo de tarefa.
"""

import asyncio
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

from core import planner  # noqa: E402
from geppetto_app import catalog, helper, prompts  # noqa: E402
from geppetto_app import settings as settings_mod  # noqa: E402
from geppetto_app.history import MIN_SAMPLES, TaskHistory, outcome_of  # noqa: E402
from geppetto_app.manager import Manager  # noqa: E402
from geppetto_app.server import create_app  # noqa: E402
from geppetto_app.settings import (  # noqa: E402
    PRESETS,
    SCHEMA_VERSION,
    SettingsStore,
    claude_agy_fixture,
    from_dict,
)


@pytest.fixture(autouse=True)
def _isolated_home(tmp_path, monkeypatch):
    for key in [k for k in os.environ if k.startswith("GEPPETTO_")]:
        monkeypatch.delenv(key)
    monkeypatch.setenv("GEPPETTO_HOME", str(tmp_path / "home"))


@pytest.fixture
def fake_bin(tmp_path, monkeypatch):
    """Executáveis claude/agy/codex resolvíveis por build_launch (não rodam: o terminal é falso)."""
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
    def __init__(self, argv, cwd, env, rows, cols, on_output, on_exit):
        self.argv, self.on_exit = argv, on_exit
        self.written: list[str] = []
        self.pid = 1

    def write(self, data):
        self.written.append(data)

    def resize(self, rows, cols):
        pass

    def kill(self):
        self.on_exit(1)


def _four_executors(**gemini_overrides) -> dict:
    """Opus, Sonnet, Gemini 3.8 Flash e Codex (GPT-6.1 Sol) — a configuração da simulação."""
    data = claude_agy_fixture().to_dict()
    data["providers"].append(asdict(next(p for p in PRESETS if p.id == "codex")))
    data["executors"] = [
        {"id": "opus", "provider": "claude", "model": "opus"},
        {"id": "sonnet", "provider": "claude", "model": "sonnet"},
        {"id": "gemini-flash", "provider": "agy", "model": "gemini-3.8-flash-medium", **gemini_overrides},
        {"id": "codex", "provider": "codex", "model": "gpt-6.1-sol"},
    ]
    return data


async def _manager(tmp_path, data: dict | None = None) -> Manager:
    store = SettingsStore(tmp_path / "app.json")
    store.save(data or _four_executors())
    mgr = Manager(store, base_url="http://127.0.0.1:1", token="t", terminal_factory=FakeTerminal,
                  state_path=tmp_path / "ws.json")
    await mgr.start(restore=False)
    return mgr


def _client(mgr: Manager) -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=create_app(mgr, restore=False))
    return httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1", headers={"Authorization": "Bearer t"},
                             event_hooks={"request": [orchestrator_auth_hook(mgr)]})


def _task(**kw) -> dict:
    return {"executor": "sonnet", "prompt": "faça X", "task_type": "tests", "reason": "forte em testes", **kw}


# ---------------------------------------------------------------------------------- catálogo
def test_catalog_resolves_the_preset_models():
    cases = {
        ("claude", "claude", "opus"): "claude-opus",
        ("claude", "claude", "default"): "claude-opus",  # default = Opus 5.6 nos planos Pro/Max
        ("claude", "claude", "sonnet"): "claude-sonnet",
        ("claude", "claude", "haiku"): "claude-haiku",
        ("claude", "claude", "fable"): "claude-fable",
        ("claude", "claude", "sonnet[1m]"): "claude-sonnet",
        ("claude", "claude", "claude-fable-5-2"): "claude-fable",
        ("agy", "generic", "gemini-4-argon-medium"): "gemini-4-argon",
        ("agy", "generic", "gemini-4-hydrogen-high"): "gemini-4-hydrogen",
        ("agy", "generic", "gemini-4-hydrogen-xhigh"): "gemini-4-hydrogen",
        ("agy", "generic", "gemini-3.8-flash-high"): "gemini-3.8-flash",
        ("agy", "generic", "gemini-3.1-pro-low"): "gemini-3.1-pro",
        ("agy", "generic", "claude-opus-5-5-high"): "claude-opus-5-5",
        ("C:/x/agy.exe", "generic", "gpt-oss-120b-medium"): "gpt-oss-120b",
        ("gemini", "generic", "gemini-3.8-flash"): "gemini-3.8-flash",
        ("codex.cmd", "generic", "gpt-6.1-sol"): "gpt-6.1-sol",
        ("codex", "generic", "gpt-6-luna"): "gpt-6-luna",
        ("cursor-agent", "generic", "auto"): "cursor-auto",
        ("agent", "generic", "composer-2.5"): "cursor-composer",
    }
    for (command, adapter, model), entry in cases.items():
        card = catalog.describe(command, adapter, "", model)
        assert (card["entry"], card["match"]) == (entry, "exact"), (command, model)
        assert card["mcp"] is True and card["shell"] is True
    for preset in PRESETS:  # todo modelo de preset é conhecido (exato ou pela família)
        for model in preset.models:
            assert catalog.describe(preset.command, preset.adapter, preset.id, model)["match"] != "generic"
    opus = catalog.describe("claude", "claude", "claude", "opus")
    assert (opus["cost"], opus["speed"], opus["context_k"], opus["model_name"]) == (4, "moderate", 1000, "Claude Opus 5.6")
    assert "complex_impl" in opus["strengths"] and "small_change" in opus["avoid_for"]


def test_unknown_models_fall_back_to_family_or_generic():
    family = catalog.describe("claude", "claude", "claude", "claude-sonnet-4-6")
    assert family["match"] == "family" and family["entry"] == "claude-sonnet"
    assert family["strengths"] == [] and "small_change" in family["strengths_est"]  # tudo estimado
    assert {"cost", "speed", "context_k", "power"} <= set(family["estimated"])
    pro = catalog.describe("gemini", "generic", "gemini", "gemini-3.8-pro")  # fora da doc oficial
    assert (pro["entry"], pro["match"]) == ("gemini-3.1-pro", "family")

    generic = catalog.describe("meu-cli", "generic", "minha-ia", "modelo-x")
    assert (generic["cli"], generic["entry"], generic["match"]) == ("generic", "generic", "generic")
    assert generic["mcp"] is None and generic["shell"] is None
    assert generic["strengths"] == generic["strengths_est"] == generic["avoid_for"] == []
    assert {"cost", "power", "speed", "context_k", "mcp", "shell"} <= set(generic["estimated"])
    assert generic["short_id"] == "minha-ia"
    assert catalog.describe("agy", "generic", "agy", "default")["entry"] == "generic"


def test_catalog_entries_are_sourced_and_use_the_closed_taxonomy():
    for info in catalog.MODELS.values():
        types = info.strengths + info.strengths_est + info.weaknesses
        assert set(types) <= set(catalog.TASK_TYPES), info.key
        assert not set(info.strengths + info.strengths_est) & set(info.weaknesses), info.key
        assert 1 <= info.cost_tier <= 5 and info.speed in catalog.SPEEDS and 1 <= info.power <= 5
        assert info.estimated <= catalog.ALL_FIELDS, info.key
        if info.price is None:  # sem preço oficial o custo é estimado
            assert "cost" in info.estimated, info.key
        if info.context_k is None:
            assert "context_k" in info.estimated, info.key
        if info.key != "generic":
            assert info.sources and all(s.startswith("https://") or "medido" in s for s in info.sources), info.key
    for cli in catalog.CLI_INFO.values():
        assert cli.key == "generic" or cli.sources


def test_reasoning_levels_shift_speed_and_power_one_step():
    order = list(catalog.SPEEDS)
    low, medium, high = (catalog.lookup("agy", f"gemini-3.8-flash-{lv}")[0] for lv in ("low", "medium", "high"))
    assert order.index(low.speed) > order.index(medium.speed) > order.index(high.speed)  # mais nível = mais lento
    assert low.power < medium.power < high.power
    assert "speed" in high.estimated and medium.estimated == catalog.MODELS["gemini-3.8-flash"].estimated
    pro_low = catalog.lookup("agy", "gemini-3.1-pro-low")[0]  # padrão high; o agy só tem low e high
    assert pro_low.speed == "fast" and pro_low.power == 3.2

    h_high, _, h_level_high = catalog.lookup("agy", "gemini-4-hydrogen-high")
    h_xhigh, _, h_level_xhigh = catalog.lookup("agy", "gemini-4-hydrogen-xhigh")
    assert h_level_high == "high" and h_level_xhigh == "xhigh"
    assert h_xhigh.power > h_high.power


def test_cost_tier_bands_follow_the_official_output_price():
    assert [catalog.cost_tier(p) for p in (0.5, 3.75, 10, 20, 50)] == [1, 2, 3, 4, 5]


def test_recommended_executor_model_per_cli(monkeypatch):
    agy_models = ["gemini-4-hydrogen-high", "gemini-4-hydrogen-medium", "gemini-4-neon-high"]
    assert catalog.recommended_model("claude", []) == "sonnet"
    assert catalog.recommended_model("agy", agy_models) == "gemini-4-hydrogen-medium"
    assert catalog.recommended_model("agy", ["gemini-5-hydrogen-medium", "x"]) == "gemini-5-hydrogen-medium"
    assert catalog.recommended_model("codex", ["gpt-6.2-sol", "gpt-6-luna"]) == "gpt-6.2-sol"
    assert catalog.recommended_model("codex", []) == "default"
    assert catalog.recommended_model("cursor", ["auto"]) == "default"

    async def fake_detect(command, models_cmd=None):
        installed = command in ("claude", "agy")
        return {"command": command, "installed": installed, "path": command if installed else None,
                "version": "1", "models": agy_models if command == "agy" else []}

    monkeypatch.setattr(settings_mod, "detect", fake_detect)
    found = {p["id"]: p for p in asyncio.run(settings_mod.scan_presets())}
    assert (found["claude"]["recommended_model"], found["claude"]["suggested_id"]) == ("sonnet", "sonnet")
    assert (found["agy"]["recommended_model"], found["agy"]["suggested_id"]) == ("gemini-4-hydrogen-medium",
                                                                                 "gemini-hydrogen")


# ---------------------------------------------------------------------------------- perfil e migração
def test_v3_app_json_migrates_to_v4_without_refilling_emptied_fields(tmp_path):
    """Como o ~/.geppetto/app.json real (v3): executores sem os campos novos e sem descrição."""
    data = claude_agy_fixture().to_dict()
    for prof in data["orchestrators"] + data["executors"]:
        for key in ("strengths", "avoid_for", "cost_tier"):
            prof.pop(key)
        prof["description"] = ""
    data["providers"][1]["dir_args"] = []  # esvaziado pelo usuário depois da migração v3
    path = tmp_path / "app.json"
    path.write_text(json.dumps({"version": 3, **data}), encoding="utf-8")

    settings = SettingsStore(path).get()
    assert all(p.strengths is None and p.avoid_for is None and p.cost_tier is None for p in settings.executors)
    assert settings.provider("agy").dir_args == []  # o preset não é reaplicado na v3 → v4
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["version"] == SCHEMA_VERSION == 5  # v5: ids gerados + id_aliases
    assert saved["id_aliases"]["executors"] == {"sonnet": "claude-sonnet", "gemini": "agy-gemini-3.8-flash-medium"}
    assert saved["executors"][0]["strengths"] is None and "cost_tier" in saved["executors"][0]


def test_profile_overrides_roundtrip_and_validation(tmp_path):
    data = claude_agy_fixture().to_dict()
    data["executors"][0].update(strengths=["tests", "frontend", "inexistente", "tests"],
                                avoid_for=["docs", "frontend"], cost_tier=9)
    data["executors"][1].update(strengths=[], cost_tier="2")
    sonnet, gemini = from_dict(data).executors
    assert sonnet.strengths == ["tests"]  # desconhecido e repetido saem; nas duas listas, evitar vence
    assert sonnet.avoid_for == ["docs", "frontend"] and sonnet.cost_tier is None  # custo fora de 1–5
    assert gemini.strengths == [] and gemini.cost_tier == 2  # lista vazia é escolha do usuário
    assert gemini.avoid_for is None  # ausente = herda do catálogo

    store = SettingsStore(tmp_path / "app.json")
    store.save(data)
    reloaded = SettingsStore(tmp_path / "app.json").get()
    assert reloaded.executors[0].strengths == ["tests"] and reloaded.executors[1].cost_tier == 2


# ---------------------------------------------------------------------------------- list_executors
async def test_list_executors_merges_catalog_user_config_and_history(tmp_path, fake_bin):
    mgr = await _manager(tmp_path, _four_executors(strengths=["docs"], cost_tier=1))
    ws = await mgr.create_workspace("w", str(tmp_path))
    for i in range(MIN_SAMPLES):  # Sonnet em testes: amostra mínima, uma correção
        mgr.history.record({"agent_id": f"s{i}", "provider": "claude", "model": "sonnet", "task_type": "tests",
                            "outcome": "done", "corrections": int(i == 0), "duration_s": 600, "cost_usd": 0.4})
    for i in range(2):  # Codex em implementação: abaixo do mínimo, não pesa
        mgr.history.record({"agent_id": f"c{i}", "provider": "codex", "model": "gpt-6.1-sol",
                            "task_type": "complex_impl", "outcome": "failed"})
    failed = await mgr.spawn(ws.id, "codex", "x", task_type="complex_impl", reason="r")
    await mgr._on_exit(failed.id, 3)

    async with _client(mgr) as http:
        payload = (await http.get(f"/mcp/{ws.id}/executors")).json()
    by_id = {e["id"]: e for e in payload["executors"]}
    assert payload["history_min_samples"] == MIN_SAMPLES and payload["task_types"] == catalog.TASK_TYPES
    assert payload["how_to_choose"] == prompts.HOW_TO_CHOOSE  # critérios saem das instructions do MCP
    # ids gerados (IA + modelo + effort); os ids manuais de `_four_executors` viraram aliases
    assert list(by_id) == ["claude-opus", "claude-sonnet", "agy-gemini-3.8-flash-medium", "codex-gpt-6.1-sol"]

    sonnet = by_id["claude-sonnet"]
    assert sonnet["model_name"] == "Claude Sonnet 5.6" and sonnet["cost"] == 3 and sonnet["shell"] is True
    assert "small_change" in sonnet["strengths"] and "tests*" in sonnet["strengths"]  # estimado com *
    assert sonnet["from_user"] == [] and sonnet["description"]  # descrição vazia herda o catálogo
    assert sonnet["history"]["tests"] == {"n": 5, "ok": 1.0, "fix": 0.2, "min": 10.0, "usd": 0.4, "weighs": True}

    gemini = by_id["agy-gemini-3.8-flash-medium"]  # o usuário vence o catálogo
    assert gemini["strengths"] == ["docs"] and gemini["cost"] == 1
    assert {"strengths", "cost"} <= set(gemini["from_user"]) and "cost" not in gemini["estimated"]
    assert gemini["level"] == "medium" and gemini["context_k"] == 1049

    codex = by_id["codex-gpt-6.1-sol"]
    assert codex["history"]["complex_impl"]["weighs"] is False
    assert [f["agent_id"] for f in codex["failed_here"]] == [failed.id]
    assert by_id["claude-opus"]["failed_here"] == []

    ranking = payload["ranking"]
    sonnet_id, flash_id, codex_id, opus_id = (
        "claude-sonnet", "agy-gemini-3.8-flash-medium", "codex-gpt-6.1-sol", "claude-opus")
    assert ranking["small_change"] == [sonnet_id, flash_id, codex_id]  # Opus evita small_change
    assert ranking["complex_impl"] == [sonnet_id, codex_id, opus_id, flash_id]  # empate → custo, velocidade
    assert ranking["tests"][0] == sonnet_id  # histórico bom com amostra mínima soma
    await mgr.shutdown()


def test_ranking_applies_history_only_with_minimum_sample():
    def ex(eid, cost, history=None):
        return {"id": eid, "strengths": ["tests"], "avoid_for": [], "cost": cost, "speed": "fast", "power": 3,
                "history": history or {}}

    bad_small = {"tests": {"n": 3, "ok": 0.0, "fix": 1.0, "weighs": False}}
    bad_big = {"tests": {"n": 6, "ok": 0.3, "fix": 0.5, "weighs": True}}
    assert catalog.ranking([ex("a", 1, bad_small), ex("b", 2)])["tests"] == ["a", "b"]  # não pesa
    assert catalog.ranking([ex("a", 1, bad_big), ex("b", 2)])["tests"] == ["b", "a"]  # pesa


async def test_catalog_resolve_endpoint_and_snapshot(tmp_path, fake_bin):
    mgr = await _manager(tmp_path)
    async with _client(mgr) as http:
        card = (await http.post("/api/catalog/resolve", json={
            "provider": {"id": "agy", "command": "agy", "adapter": "generic"}, "model": "gemini-3.8-flash-high",
        })).json()
        unsaved = (await http.post("/api/catalog/resolve", json={
            "provider": {"id": "ia9", "command": "C:/x/outra.exe", "adapter": "generic"}, "model": "y",
        })).json()
    assert (card["entry"], card["level"], card["short_id"]) == ("gemini-3.8-flash", "high", "gemini-flash")
    assert unsaved["entry"] == "generic" and unsaved["short_id"] == "ia9"
    assert mgr.snapshot()["task_types"] == catalog.TASK_TYPES
    await mgr.shutdown()


# ---------------------------------------------------------------------------------- spawn
async def test_spawn_requires_task_type_and_reason(tmp_path, fake_bin):
    mgr = await _manager(tmp_path)
    ws = await mgr.create_workspace("w", str(tmp_path))
    url = f"/mcp/{ws.id}/spawn"
    async with _client(mgr) as http:
        missing = await http.post(url, json={"agents": [{"executor": "sonnet", "prompt": "x"}]})
        assert missing.status_code == 400
        assert "task_type ausente" in missing.json()["detail"] and "reason é obrigatório" in missing.json()["detail"]
        invalid = await http.post(url, json={"agents": [_task(), _task(task_type="codigo", difficulty="extrema")]})
        assert invalid.status_code == 400 and "complex_impl" in invalid.json()["detail"]
        assert "difficulty" in invalid.json()["detail"]
        assert not [a for a in mgr.agents.values() if a.role == "executor"]  # lote recusado inteiro

        ok = await http.post(url, json={"agents": [_task(difficulty="medium", title="Testes do módulo")]})
    assert ok.status_code == 200
    brief = ok.json()["agents"][0]
    assert brief["task_type"] == "tests" and "warning" not in brief
    agent = mgr.agents[brief["agent_id"]]
    assert (agent.task_type, agent.reason, agent.difficulty) == ("tests", "forte em testes", "medium")
    assert agent.public()["reason"] == "forte em testes" and agent.public()["corrections"] == 0
    await mgr.shutdown()

    record = next(a for a in json.loads((tmp_path / "ws.json").read_text(encoding="utf-8"))["agents"]
                  if a["id"] == agent.id)
    assert (record["task_type"], record["reason"], record["difficulty"]) == ("tests", "forte em testes", "medium")
    mgr2 = Manager(mgr.store, token="t", terminal_factory=FakeTerminal, state_path=tmp_path / "ws.json")
    await mgr2.start(restore=True)
    assert mgr2.agents[agent.id].reason == "forte em testes"  # sobrevive ao restart
    await mgr2.shutdown()


async def test_retry_of_same_executor_warns_and_marks_redone(tmp_path, fake_bin):
    mgr = await _manager(tmp_path)
    ws = await mgr.create_workspace("w", str(tmp_path))
    url = f"/mcp/{ws.id}/spawn"
    async with _client(mgr) as http:
        first = (await http.post(url, json={"agents": [_task()]})).json()["agents"][0]["agent_id"]
        await mgr._on_exit(first, 3)  # falhou
        same = (await http.post(url, json={"agents": [_task(retry_of=first)]})).json()["agents"][0]
        other = (await http.post(url, json={"agents": [_task(executor="codex", retry_of=first)]})).json()["agents"][0]
        unknown = await http.post(url, json={"agents": [_task(retry_of="ag_nao_existe")]})
    assert "mesmo agente" in same["warning"] and "warning" not in other
    assert unknown.status_code == 400
    assert mgr.agents[same["agent_id"]].retry_of == first

    done = await mgr.spawn(ws.id, "opus", "y", task_type="refactor", reason="r")
    await mgr.on_hook(done.id, "Stop", {"last_assistant_message": "pronto"})
    await mgr.spawn(ws.id, "sonnet", "y de novo", task_type="refactor", reason="r", retry_of=done.id)
    assert mgr.history.stats()[("claude", "opus")]["refactor"]["ok"] == 0.0  # refeita: não conta como sucesso
    assert done.id in [f["agent_id"] for f in mgr.executors_payload(ws.id)["executors"][0]["failed_here"]]
    await mgr.shutdown()


def test_mcp_schema_and_instructions_require_the_justification():
    tools = helper.handle_message("ws", {"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]
    spawn = next(t for t in tools if t["name"] == "spawn_agents")
    item = spawn["inputSchema"]["properties"]["agents"]["items"]
    assert {"task_type", "reason"} <= set(item["required"])
    assert item["properties"]["task_type"]["enum"] == list(catalog.TASK_TYPES)
    assert item["properties"]["difficulty"]["enum"] == list(catalog.DIFFICULTIES)
    assert "retry_of" in item["properties"]
    role, how_to_choose = prompts.ORCHESTRATOR_ROLE, " ".join(prompts.HOW_TO_CHOOSE)
    assert all(key in role for key in catalog.TASK_TYPES)
    for rule in ("avoid_for", "history_min_samples", "mais barato", "maior `power`", "retry_of", "`reason`"):
        assert rule in role and rule in how_to_choose
    assert "how_to_choose" in helper.INSTRUCTIONS  # as instructions do MCP apontam para list_executors


def test_mcp_instructions_fit_the_claude_code_limit():
    """O Claude Code 2.1.319 trunca as instructions de servidor MCP em 4096 caracteres."""
    assert len(helper.INSTRUCTIONS) <= 4000
    assert helper.INSTRUCTIONS.rstrip().endswith("Não faça você mesmo o trabalho que foi delegado.")


def test_orchestrator_prompts_cover_guardrails_cohesion_contracts_and_review():
    assert 200 <= len(prompts.AGY_ORCHESTRATOR_BRIEFING) <= 380
    assert prompts.AGY_ORCHESTRATOR_BRIEFING.startswith("Você é o ORQUESTRADOR")
    assert "instructions.md" in prompts.AGY_ORCHESTRATOR_BRIEFING
    assert "spawn_agents" in prompts.AGY_ORCHESTRATOR_BRIEFING
    for tool_name in ("invoke_subagent", "swarm", "run_workflow"):
        assert tool_name in prompts.AGY_ORCHESTRATOR_BRIEFING

    for text in (prompts.ORCHESTRATOR_ROLE, prompts.INSTRUCTIONS):
        # Bloqueio nominal de subagentes nativos e edições por shell
        for native in ("Agent", "Task", "Workflow", "invoke_subagent", "swarm", "run_workflow"):
            assert native in text
        assert "sed" in text and "python -c" in text
        # Coesão código + testes unitários e validação integrada
        assert "micro-fragment" in text and "testes unitários" in text
        # Contrato compartilhado em paralelo, mapa cirúrgico e não-regressão
        assert "contrato" in text.lower() and "não-regressão" in text
        # Revisão real de diff/trechos e critério send_to_agent vs retry_of
        assert "git diff" in text and "send_to_agent" in text and "retry_of" in text
    assert "micro-fragmentar" in " ".join(prompts.HOW_TO_CHOOSE)
    assert len(prompts.INSTRUCTIONS) <= 4000


# ---------------------------------------------------------------------------------- histórico
def test_outcome_of_each_agent_state():
    assert outcome_of("idle", True) == "done"
    assert outcome_of("exited", True) == "done" and outcome_of("exited", False) == "cancelled"
    assert outcome_of("killed", True) == "done" and outcome_of("killed", False) == "cancelled"
    assert outcome_of("failed", False) == "failed" and outcome_of("blocked", False) == "blocked"
    assert all(outcome_of(s, False) == "running" for s in ("waiting", "queued", "starting", "running"))


async def test_history_records_outcomes_corrections_and_cost(tmp_path, fake_bin):
    mgr = await _manager(tmp_path)
    ws = await mgr.create_workspace("w", str(tmp_path))

    def spawn(**kw):
        return mgr.spawn(ws.id, "sonnet", "tarefa", task_type="tests", reason="r", **kw)

    done = await spawn()
    corrected = await spawn()
    crashed = await spawn()
    blocked = await spawn(depends_on=[crashed.id])
    await mgr.on_hook(done.id, "Stop", {"last_assistant_message": "ok"})
    mgr.on_statusline(done.id, {"cost": {"total_cost_usd": 0.5}, "context_window": {"total_input_tokens": 900}})
    await mgr.send(corrected.id, "faltou o caso de borda", correction=True)
    await mgr.on_hook(corrected.id, "Stop", {"last_assistant_message": "corrigido"})
    await mgr._on_exit(crashed.id, 3)
    cancelled = await spawn()
    await mgr.kill(cancelled.id)
    closed_after = await spawn()
    await mgr.on_hook(closed_after.id, "Stop", {"last_assistant_message": "ok"})
    await mgr.kill(closed_after.id)  # interrompido depois de entregar: continua concluído

    assert blocked.status == "blocked" and corrected.corrections == 1
    stats = mgr.history.stats()[("claude", "sonnet")]["tests"]
    assert (stats["n"], stats["ok"], stats["fix"], stats["usd"]) == (4, 0.75, 0.25, 0.5)
    assert stats["blocked"] == 1 and stats["cancelled"] == 1 and stats["weighs"] is False
    await mgr.on_hook((await spawn()).id, "Stop", {"last_assistant_message": "ok"})
    assert mgr.history.stats()[("claude", "sonnet")]["tests"]["weighs"] is True  # 5 avaliadas
    await mgr.shutdown()

    reread = TaskHistory(tmp_path / "history.sqlite").stats()  # persiste entre instâncias
    assert reread[("claude", "sonnet")]["tests"]["n"] == 5


async def test_orchestrator_messages_count_as_corrections_only_for_executors(tmp_path, fake_bin):
    mgr = await _manager(tmp_path)
    ws = await mgr.create_workspace("w", str(tmp_path))
    agent = await mgr.spawn(ws.id, "sonnet", "x", task_type="tests", reason="r")
    async with _client(mgr) as http:
        await http.post(f"/mcp/{ws.id}/send", json={"agent_id": agent.id, "message": "ajuste"})
        await http.post(f"/api/workspaces/{ws.id}/demand", json={"text": "nova demanda"})
    assert agent.corrections == 1 and mgr.agents[ws.orchestrator_id].corrections == 0
    await mgr.shutdown()


# ---------------------------------------------------------------------------------- planner legado
def test_legacy_planner_uses_the_same_taxonomy():
    tasks = [{"id": "t1", "agent": "gemini", "kind": "text", "task_type": "RESEARCH", "depends_on": [], "prompt": "p"},
             {"id": "t2", "agent": "sonnet", "depends_on": ["t1"], "prompt": "p"}]  # task_type é opcional
    planner._validate_dag(tasks)
    assert tasks[0]["task_type"] == "research"
    with pytest.raises(ValueError, match="task_type inválido"):
        planner._validate_dag([{"id": "t", "agent": "sonnet", "task_type": "codigo", "depends_on": [], "prompt": "p"}])
    assert set(planner.LEGACY_AGENT_BY_TYPE) == set(catalog.TASK_TYPES)
    assert all(key in planner.PLANNER_SYSTEM_PROMPT for key in catalog.TASK_TYPES)


def test_catalog_default_effort_and_executor_view_effort():
    from geppetto_app.catalog import describe, executor_view
    from geppetto_app.settings import Profile, Provider

    expected = {"opus": "medium", "sonnet": "high", "haiku": "medium", "fable": "high"}
    for model, effort in expected.items():
        assert describe("claude", "claude", "claude", model)["default_effort"] == effort
    assert describe("agy", "generic", "agy", "gemini-3.8-flash-high")["default_effort"] is None

    claude = Provider(id="claude", name="Claude", command="claude", adapter="claude")
    assert executor_view(Profile(id="a", provider="claude", model="opus"), claude)["effort"] == "medium"
    for level in ("xhigh", "max"):
        view = executor_view(Profile(id="a", provider="claude", model="sonnet", effort=level), claude)
        assert view["effort"] == level
    agy = Provider(id="agy", name="agy", command="agy", adapter="generic")
    assert executor_view(Profile(id="g", provider="agy", model="gemini-3.8-flash-high"), agy)["effort"] == ""
    codex = Provider(id="custom", name="Codex", command="codex", adapter="generic")
    assert describe("codex", "generic", "custom", "gpt-6.1-sol")["default_effort"] is None
    assert executor_view(Profile(id="c", provider="custom", model="gpt-6.1-sol"), codex)["effort"] == ""
    assert executor_view(Profile(id="c", provider="custom", model="gpt-6.1-sol", effort="xhigh"), codex)["effort"] == "xhigh"


def test_model_level_split_join_and_cli_efforts():
    from geppetto_app.catalog import cli_efforts, describe, join_level, split_level

    assert split_level("gemini-4-hydrogen-medium") == ("gemini-4-hydrogen", "medium")
    assert split_level("gpt-5.6-sol-xhigh") == ("gpt-5.6-sol", "xhigh")
    assert split_level("composer-2.5-fast") == ("composer-2.5-fast", None)
    assert split_level("default") == ("default", None)

    assert join_level("gemini-4-hydrogen", "medium") == "gemini-4-hydrogen-medium"
    assert join_level("gpt-5.6-sol", "high") == "gpt-5.6-sol-high"
    assert join_level("composer-2.5", None) == "composer-2.5"
    assert join_level("default", "high") == "default"

    efforts = cli_efforts()
    assert efforts["claude"]["mode"] == "flag" and efforts["claude"]["label"] == "Effort"
    assert efforts["codex"]["mode"] == "flag" and efforts["codex"]["levels"] == ["minimal", "low", "medium", "high", "xhigh", "max", "ultra"]
    assert efforts["agy"]["mode"] == "model_suffix" and efforts["cursor"]["mode"] == "model_suffix"
    assert efforts["gemini"]["mode"] == "none" and efforts["generic"]["mode"] == "none"
    assert describe("gemini", "generic", "gemini", "gemini-4-hydrogen")["effort_mode"] == "none"
    assert describe("cursor-agent", "generic", "cursor", "gpt-5.6-sol-medium")["effort_mode"] == "model_suffix"


# ---------------------------------------------------------------------------------- catálogo nov/2026
def test_catalog_resolves_new_models_and_cursor_composite_suffixes():
    cases = [
        # (comando, modelo, entrada esperada, nível esperado)
        ("agy", "gemini-4-carbon-high", "gemini-4-carbon", "high"),
        ("agy", "gemini-pro-orchestrator", "gemini-4-carbon", None),
        ("agy", "gemini-pro-orchestrator-argon", "gemini-4-argon", None),
        ("codex", "gpt-6.1-terra", "gpt-6.1-terra", None),
        ("codex", "terra", "gpt-6.1-terra", None),
        ("codex", "gpt-6.2-astra", "gpt-6.2-astra", None),
        ("cursor-agent", "muse-wonder-1.0-high", "muse-wonder", "high"),
        ("cursor-agent", "kimi-k3-high", "kimi-k3", "high"),
        ("cursor-agent", "deepseek-v41-flash-1017-medium", "deepseek-flash", "medium"),
        ("cursor-agent", "glm-5.2-high", "glm-5", "high"),
        ("cursor-agent", "claude-opus-5-5-high-fast", "claude-opus-5-5", "high"),
        ("cursor-agent", "grok-4.7-medium-fast", "cursor-grok", "medium"),
        ("cursor-agent", "gpt-5.6-sol-xhigh-fast", "gpt-6.1-sol", "xhigh"),
        ("cursor-agent", "gpt-5.5-extra-high", "gpt-5.5", "xhigh"),
        ("cursor-agent", "composer-2.5-fast", "cursor-composer", None),  # `-fast` sem nível: id exato
        ("agy", "claude-opus-4-6-thinking", "claude-opus", None),  # família; `-thinking` não atrapalha
        ("cursor-agent", "claude-opus-5-thinking-high", "claude-opus", "high"),
    ]
    for command, model, entry, level in cases:
        card = catalog.describe(command, "generic", "", model)
        assert card["entry"] == entry and card["level"] == level, (model, card["entry"], card["level"])
        assert card["match"] in ("exact", "family"), model
    assert catalog.describe("cursor-agent", "generic", "", "claude-opus-5-5-high-fast")["match"] == "exact"
    assert catalog.describe("agy", "generic", "", "claude-opus-4-6-thinking")["match"] == "family"
    assert catalog.split_level("gpt-5.6-sol-none") == ("gpt-5.6-sol", "none")
    assert catalog.split_level("gpt-6-sol-ultra") == ("gpt-6-sol", "ultra")


def test_new_cards_carry_price_benchmarks_and_orchestrator_fit():
    assert catalog.benchmark_composite({"terminal": 66, "swe_pro": 80, "livebench": 83}) == 75  # .4/.35/.25
    assert catalog.benchmark_composite({"terminal": 60}) == 60  # normaliza pelos pesos presentes
    assert catalog.benchmark_composite({}) is None and catalog.benchmark_composite(None) is None
    assert catalog.blended_usd((2, 10)) == 3.6 and catalog.blended_usd(None) is None

    carbon = catalog.describe("agy", "generic", "agy", "gemini-4-carbon-medium")
    argon = catalog.describe("agy", "generic", "agy", "gemini-4-argon-medium")
    hydrogen = catalog.describe("agy", "generic", "agy", "gemini-4-hydrogen-medium")
    assert carbon["price"] == [4.0, 20.0] and argon["price"] == [2.0, 10.0]
    assert carbon["blended_price"] == 7.2 and carbon["price_note"] == "" and carbon["cost"] == 4
    assert carbon["power"] > argon["power"] > hydrogen["power"]
    assert carbon["benchmarks"] == {"terminal": 64.5, "swe_pro": 99.22, "livebench": 83.3}
    assert carbon["benchmark_avg"] == 81 and carbon["orchestrator_fit"] == "ideal"
    assert catalog.describe("agy", "generic", "agy", "gemini-3.8-flash-medium")["orchestrator_fit"] == "avoid"
    assert catalog.describe("claude", "claude", "claude", "haiku")["orchestrator_fit"] == "avoid"
    opus = catalog.describe("claude", "claude", "claude", "opus")
    assert (opus["price"], opus["blended_price"], opus["orchestrator_fit"]) == ([4, 20], 7.2, "ideal")
    # o nível move a média multi-benchmark junto com o power (ajuste leve)
    high = catalog.describe("agy", "generic", "agy", "gemini-4-carbon-high")["benchmark_avg"]
    low = catalog.describe("agy", "generic", "agy", "gemini-4-carbon-low")["benchmark_avg"]
    assert low < carbon["benchmark_avg"] < high

    generic = catalog.describe("meu-cli", "generic", "x", "modelo-x")
    assert generic["benchmarks"] is None and generic["benchmark_avg"] is None
    assert generic["orchestrator_fit"] == "unknown" and "MCP" in generic["orchestrator_note"]
    assert catalog.describe("cursor-agent", "generic", "", "cursor-composer-x")["match"] == "family"


async def test_spawn_complexity_wins_over_difficulty_and_payload_has_choices(tmp_path, fake_bin):
    mgr = await _manager(tmp_path)
    ws = await mgr.create_workspace("w", str(tmp_path))
    hard = dict.fromkeys(catalog.COMPLEXITY_CRITERIA, 2)
    async with _client(mgr) as http:
        bad = await http.post(f"/mcp/{ws.id}/spawn", json=_task(complexity={"files": 1}))
        assert bad.status_code == 400 and "complexity" in bad.text and not [
            a for a in mgr.agents.values() if a.role == "executor"]
        res = await http.post(f"/mcp/{ws.id}/spawn", json={"agents": [
            _task(executor="claude-sonnet", difficulty="low", complexity=hard),
            _task(executor="claude-sonnet", difficulty="low"),
        ]})
        assert res.status_code == 200, res.text
        assert [mgr.agents[a["agent_id"]].difficulty for a in res.json()["agents"]] == ["high", "low"]
        payload = (await http.get(f"/mcp/{ws.id}/executors")).json()
        assert set(payload["choices"]) == set(catalog.TASK_TYPES) and "choices" in payload["legend"]
        assert 1 <= len(payload["choices"]["tests"]["normal"]) <= 3
        mgr.detected = {**mgr.detected, "providers": {"claude": {"installed": False}}}
        payload = (await http.get(f"/mcp/{ws.id}/executors")).json()
        assert not any(i.startswith("claude-") for v in payload["choices"].values() for i in v["normal"] + v["high"])
    item = next(t for t in helper.TOOLS if t["name"] == "spawn_agents")["inputSchema"]["properties"]["agents"]["items"]
    assert item["properties"]["complexity"]["required"] == list(catalog.COMPLEXITY_CRITERIA)
    assert "complexity" not in item["required"]
    await mgr.shutdown()


async def test_list_executors_exposes_price_and_benchmark_avg(tmp_path, fake_bin):
    mgr = await _manager(tmp_path)
    ws = await mgr.create_workspace("w", str(tmp_path))
    async with _client(mgr) as http:
        payload = (await http.get(f"/mcp/{ws.id}/executors")).json()
    by_id = {e["id"]: e for e in payload["executors"]}
    opus = by_id["claude-opus"]
    assert opus["price"] == [4, 20] and opus["blended_price"] == 7.2 and opus["price_note"] == ""
    assert opus["benchmark_avg"] == 82 and opus["benchmarks_series"] == "v2"
    flash = by_id["agy-gemini-3.8-flash-medium"]
    assert flash["price"] == [0.75, 3.75] and "01/01/2027" in flash["price_note"]
    assert {"price", "blended_price", "benchmark_avg"} <= set(payload["legend"])
    await mgr.shutdown()


def test_levels_are_strictly_monotonic_in_power_and_speed():
    order = list(catalog.SPEEDS)  # índice maior = mais rápido
    infos = [catalog.lookup("agy", f"gemini-3.8-flash-{lv}")[0] for lv in ("low", "medium", "high", "xhigh", "max")]
    powers = [i.power for i in infos]
    assert powers == sorted(set(powers)) and len(set(powers)) == 5  # low < medium < high < xhigh < max
    speeds = [order.index(i.speed) for i in infos]
    assert speeds == sorted(speeds, reverse=True)  # mais nível nunca fica mais rápido
    flash = {lv: catalog.lookup("agy", f"gemini-3.8-flash-{lv}")[0].speed for lv in ("low", "medium", "high")}
    assert flash == {"low": "fastest", "medium": "fast", "high": "moderate"}
    assert catalog.lookup("agy", "gemini-3.1-pro-low")[0].speed == "fast"
    assert catalog.lookup("agy", "gemini-3.1-pro-high")[0] is catalog.MODELS["gemini-3.1-pro"]  # nível padrão: igual
    # nível sem base_level (Codex) ou desconhecido não mexe na ficha
    sol = catalog.MODELS["gpt-6.1-sol"]
    assert catalog._with_level(sol, "high") is sol and catalog._with_level(sol, None) is sol


def test_fit_score_separates_confirmed_from_estimated_strengths():
    def ex(strengths, avoid=(), history=None):
        return {"strengths": strengths, "avoid_for": list(avoid), "history": history or {}}

    assert catalog.fit_score(ex(["tests"]), "tests") == 3  # confirmado ou escolhido pelo usuário
    assert catalog.fit_score(ex(["tests*"]), "tests") == 2  # estimado
    assert catalog.fit_score(ex(["docs"]), "tests") == 0
    assert catalog.fit_score(ex(["tests"], avoid=["tests"]), "tests") == -3
    good = {"tests": {"n": 10, "ok": 0.9, "fix": 0.0, "weighs": True}}
    assert catalog.fit_score(ex(["tests*"], history=good), "tests") == 3
    confirmed, estimated = ex(["tests"]), ex(["tests*"])
    confirmed["id"], confirmed["cost"], confirmed["speed"], confirmed["power"] = "c", 5, "slow", 1
    estimated["id"], estimated["cost"], estimated["speed"], estimated["power"] = "e", 1, "fast", 5
    assert catalog.ranking([estimated, confirmed])["tests"] == ["c", "e"]  # a força confirmada passa na frente


def test_instructions_mention_benchmark_and_price():
    how = " ".join(prompts.HOW_TO_CHOOSE)
    assert "`benchmark_avg`" in how and "`price`" in how
    assert len(prompts.INSTRUCTIONS) <= 4000


async def test_draft_suggestions_keep_user_profile_overrides(tmp_path, fake_bin):
    mgr = await _manager(tmp_path)
    draft = [{"provider": "claude", "model": "opus", "label": "Chefe", "description": "d",
              "strengths": ["docs", "frontend", "inexistente"], "avoid_for": ["frontend"], "cost_tier": 1}]
    parsed = __import__("geppetto_app.server", fromlist=["_draft_profile"])._draft_profile(draft[0])
    assert (parsed.label, parsed.description, parsed.cost_tier) == ("Chefe", "d", 1)
    assert parsed.strengths == ["docs"] and parsed.avoid_for == ["frontend"]  # evitar vence
    async with _client(mgr) as http:
        base = (await http.post("/api/executors/suggestions", json={"executors": [
            {"provider": "claude", "model": "opus"}]})).json()["current"]["profiles"][0]
        out = (await http.post("/api/executors/suggestions", json={"executors": draft})).json()["current"]
    cheap = out["profiles"][0]
    assert cheap["strengths"] == ["docs"] and cheap["label"] == "Chefe"
    assert cheap["cost"] < base["cost"]  # cost_tier 1 do rascunho vale sobre o preço do catálogo
    await mgr.shutdown()


def test_history_ignores_non_positive_durations_and_costs(tmp_path):
    history = TaskHistory(tmp_path / "h.sqlite")
    for i, (dur, usd) in enumerate([(-256.3 * 60, -1.0), (0, 0), (120, 0.5), (None, None)]):
        history.record({"agent_id": f"a{i}", "provider": "claude", "model": "sonnet", "task_type": "docs",
                        "outcome": "done", "duration_s": dur, "cost_usd": usd})
    stats = history.stats()[("claude", "sonnet")]["docs"]
    assert stats["n"] == 4 and stats["min"] == 2.0 and stats["usd"] == 0.5
    only_bad = TaskHistory(tmp_path / "h2.sqlite")
    only_bad.record({"agent_id": "x", "provider": "p", "model": "m", "task_type": "docs", "outcome": "done",
                     "duration_s": -5.0, "cost_usd": -1.0})
    bad = only_bad.stats()[("p", "m")]["docs"]
    assert bad["min"] is None and bad["usd"] is None  # nunca produz minutos negativos


# ------------------------------------------------------------------- idioma das observações (en)
def test_every_catalog_model_has_english_texts():
    from geppetto_app import catalog_i18n

    for key, info in catalog.MODELS.items():
        texts = catalog_i18n.MODEL_TEXTS_EN.get(key, {})
        for field in ("summary", "note", "price_note", "orchestrator_note"):
            if getattr(info, field):
                assert texts.get(field), f"{key}.{field} sem variante en"


def test_executor_view_ignores_description_copied_from_catalog():
    from geppetto_app.settings import Profile

    provider = next(p for p in PRESETS if p.id == "claude")
    pt = catalog.describe("claude", "claude", "claude", "sonnet", "pt-BR")["summary"]
    en = catalog.describe("claude", "claude", "claude", "sonnet", "en")["summary"]
    assert pt != en
    for saved in (pt, en):
        view = catalog.executor_view(Profile(id="s", provider="claude", model="sonnet", description=saved), provider, None, "en")
        assert view["description"] == en and "description" not in view["from_user"]
    custom = catalog.executor_view(Profile(id="s", provider="claude", model="sonnet", description="meu texto"), provider, None, "en")
    assert custom["description"] == "meu texto" and "description" in custom["from_user"]


async def test_catalog_resolve_prefers_language_from_request(tmp_path, fake_bin):
    mgr = await _manager(tmp_path)  # configurações salvas em pt-BR
    body = {"provider": {"id": "claude", "command": "claude", "adapter": "claude"}, "model": "sonnet"}
    async with _client(mgr) as http:
        saved = (await http.post("/api/catalog/resolve", json=body)).json()
        en = (await http.post("/api/catalog/resolve", json={**body, "language": "en"})).json()
        sug = (await http.post("/api/executors/suggestions", json={"language": "en"})).json()
    assert saved["summary"] == catalog.describe("claude", "claude", "claude", "sonnet", "pt-BR")["summary"]
    assert en["summary"] == catalog.describe("claude", "claude", "claude", "sonnet", "en")["summary"] != saved["summary"]
    assert isinstance(sug, dict)
    await mgr.shutdown()
