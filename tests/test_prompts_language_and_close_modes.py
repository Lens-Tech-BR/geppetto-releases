"""Idioma dos prompts (pt-BR | en), instruções extras, modos de fechamento dos executores e preview."""

import asyncio
import json
import types

import httpx
import pytest
from test_desktop_app import FakeTerminal, _manager, _settings_dict, fake_claude_on_path  # noqa: F401

from geppetto_app import agy, codex, cursor, helper, launch, prompts
from geppetto_app import manager as manager_mod
from geppetto_app.settings import EXTRA_INSTRUCTIONS_MAX, claude_agy_fixture, from_dict


@pytest.fixture(autouse=True)
def _isolated_home(tmp_path, monkeypatch):
    monkeypatch.setenv("GEPPETTO_HOME", str(tmp_path / "home"))


def _general(**kw):
    data = claude_agy_fixture().to_dict()
    data["general"].pop("executor_close_mode", None)
    data["general"].update(kw)
    return from_dict(data).general


# ------------------------------------------------------------------ settings
def test_defaults_and_roundtrip():
    g = claude_agy_fixture().general
    assert (g.executor_close_mode, g.executor_close_after_seconds, g.language) == ("review", 120, "")
    assert g.orchestrator_extra_instructions == "" and g.executor_extra_instructions == ""
    assert g.onboarding_done is False
    data = claude_agy_fixture().to_dict()
    data["general"].update(
        executor_close_mode="timer", executor_close_after_seconds=300, language="en", onboarding_done=True,
        orchestrator_extra_instructions="  seja breve ", executor_extra_instructions="rode lint")
    again = from_dict(from_dict(data).to_dict()).general
    assert again.executor_close_mode == "timer" and again.executor_close_after_seconds == 300
    assert again.language == "en" and again.onboarding_done is True
    assert again.orchestrator_extra_instructions == "seja breve" and again.executor_extra_instructions == "rode lint"
    assert "close_completed_clis" not in from_dict(data).to_dict()["general"]


def test_close_completed_clis_migrates_to_auto():
    data = claude_agy_fixture().to_dict()
    data["general"].pop("executor_close_mode", None)
    data["general"]["close_completed_clis"] = True
    assert from_dict(data).general.executor_close_mode == "auto"
    data["general"]["close_completed_clis"] = False
    assert from_dict(data).general.executor_close_mode == "review"
    data["general"]["executor_close_mode"] = "timer"  # o campo novo vence o legado
    data["general"]["close_completed_clis"] = True
    assert from_dict(data).general.executor_close_mode == "timer"


@pytest.mark.parametrize("raw,expected", [("auto", "auto"), ("timer", "timer"), ("review", "review"),
                                          ("xyz", "review"), (None, "review"), (3, "review")])
def test_close_mode_normalization(raw, expected):
    assert _general(executor_close_mode=raw).executor_close_mode == expected


@pytest.mark.parametrize("raw,expected", [(1, 10), (5000, 3600), (60, 60), ("90", 90), ("x", 120), (None, 120)])
def test_close_seconds_limits(raw, expected):
    assert _general(executor_close_after_seconds=raw).executor_close_after_seconds == expected


@pytest.mark.parametrize("raw,expected", [("en", "en"), ("en-US", "en"), ("EN", "en"), ("pt", "pt-BR"),
                                          ("pt-PT", "pt-BR"), ("fr", ""), ("", ""), (None, "")])
def test_language_normalization(raw, expected):
    assert _general(language=raw).language == expected


def test_extras_are_stripped_and_truncated():
    g = _general(orchestrator_extra_instructions="  " + "a" * 5000 + "  ", executor_extra_instructions="   ")
    assert len(g.orchestrator_extra_instructions) == EXTRA_INSTRUCTIONS_MAX == prompts.EXTRA_INSTRUCTIONS_MAX
    assert g.executor_extra_instructions == ""


# ------------------------------------------------------------------ prompts
def test_instructions_fit_in_both_languages_and_aliases_are_pt():
    for lang in ("pt-BR", "en"):
        assert len(prompts.get("INSTRUCTIONS", lang)) <= 4000
    assert prompts.INSTRUCTIONS is prompts.get("INSTRUCTIONS", "pt-BR") and prompts.ORCHESTRATOR_ROLE.startswith("Você")
    assert prompts.get("INSTRUCTIONS", "en").startswith("You are the Geppetto ORCHESTRATOR")
    assert prompts.get("INSTRUCTIONS", "") == prompts.INSTRUCTIONS  # sem idioma escolhido: pt-BR
    for name in ("DENY_EDIT", "DENY_PERMISSION", "DENIED_NOTE", "REMINDER_ON_PROMPT", "REMINDER_AFTER_ANSWER",
                 "CLAUDE_ADDENDUM", "AGY_ORCHESTRATOR_BRIEFING"):
        assert prompts.get(name, "en") != prompts.get(name, "pt-BR")
    assert "{path}" in prompts.get("DENY_EDIT", "en")
    assert "idioma do usuário" in prompts.INSTRUCTIONS and "user's language" in prompts.get("INSTRUCTIONS", "en")


def test_helper_serves_instructions_in_the_language_of_the_session(monkeypatch):
    msg = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}
    monkeypatch.setenv("GEPPETTO_LANG", "en")
    assert helper.handle_message("ws", msg)["result"]["instructions"] == prompts.get("INSTRUCTIONS", "en")
    monkeypatch.setenv("GEPPETTO_LANG", "")
    assert helper.handle_message("ws", msg)["result"]["instructions"] == prompts.INSTRUCTIONS
    assert "instructions" not in helper.handle_message("ws", msg, exposed=False)["result"]


def test_extras_in_orchestrator_role_and_empty_adds_no_header(tmp_path, monkeypatch):
    monkeypatch.setattr(prompts, "shutil", types.SimpleNamespace(which=lambda _: None))
    base = prompts.orchestrator_role("pt-BR", str(tmp_path))
    assert base == prompts.ORCHESTRATOR_ROLE and "Instruções adicionais do usuário" not in base
    with_extra = prompts.orchestrator_role("pt-BR", str(tmp_path), "  Sempre use TDD  ")
    assert with_extra.endswith(
        "Instruções adicionais do usuário (complementam, nunca substituem as regras acima):\nSempre use TDD")
    en = prompts.orchestrator_role("en", str(tmp_path), "Use TDD")
    assert en.endswith("Additional user instructions (they complement, never override the rules above):\nUse TDD")
    assert prompts.orchestrator_role("en", str(tmp_path), "  ") == prompts.get("ORCHESTRATOR_ROLE", "en")
    # codex: extras entram em developer_instructions, nunca na constante INSTRUCTIONS
    dev = prompts.developer_instructions("pt-BR", str(tmp_path), "Use TDD")
    assert dev.startswith(prompts.INSTRUCTIONS) and "Use TDD" in dev and "Use TDD" not in prompts.INSTRUCTIONS
    assert "Use TDD" in prompts.agy_briefing("en", "Use TDD") and prompts.agy_briefing("en") == \
        prompts.get("AGY_ORCHESTRATOR_BRIEFING", "en")
    assert "Use TDD" in manager_mod._orchestrator_briefing("en", str(tmp_path), "Use TDD")


def test_hints_follow_graph_and_rtk(tmp_path, monkeypatch):
    monkeypatch.setattr(prompts, "shutil", types.SimpleNamespace(which=lambda _: None))
    assert prompts.project_hints("pt-BR", str(tmp_path)) == []
    (tmp_path / "graphify-out").mkdir()
    (tmp_path / "graphify-out" / "graph.json").write_text("{}")
    hints = prompts.project_hints("pt-BR", str(tmp_path))
    assert len(hints) == 1 and "graphify query" in hints[0]
    monkeypatch.setattr(prompts, "shutil", types.SimpleNamespace(which=lambda _: "/bin/rtk"))
    assert len(prompts.project_hints("en", str(tmp_path))) == 2
    assert "src`/`loc" in prompts.project_hints("en", str(tmp_path), orchestrator=True)[0]
    task = prompts.compose_executor_prompt("en", "do X", ".geppetto/tmp/a", cwd=str(tmp_path))
    assert "graphify query" in task and "rtk" in task


@pytest.mark.parametrize("lang,start", [("pt-BR", "Você é um agente do Geppetto"), ("en", "You are a Geppetto agent")])
def test_executor_prompt_sections_and_rules(lang, start):
    text = prompts.compose_executor_prompt(
        lang, "TAREFA-X", ".geppetto/tmp/ag_1", deps=[("ag_0", "Dep", "RES-0")], extra="EXTRA-Z",
        branch="geppetto/w/ag_1", hints=False)
    assert text.startswith(start)
    order = [text.index(m) for m in ("RES-0", "TAREFA-X", "EXTRA-Z", ".geppetto/tmp/ag_1", "geppetto/w/ag_1")]
    assert order == sorted(order)  # deps → tarefa → extras → regras → worktree
    assert text.index("EXTRA-Z") < text.index(".geppetto/tmp/ag_1") < text.rindex("4)")
    assert ("NEGADO automaticamente" in text) or ("DENIED automatically" in text)
    assert "--no-pager" in text and "`.geppetto/`" in text
    plain = prompts.compose_executor_prompt(lang, "T", "s", hints=False)
    assert "EXTRA" not in plain and ("Instruções extras" not in plain and "Extra user instructions" not in plain)


def test_preview_shape_and_placeholders():
    pt, en = prompts.preview("pt-BR"), prompts.preview("en")
    assert set(pt) == {"language", "orchestrator", "executor", "extra_max"}
    assert pt["language"] == "pt-BR" and en["language"] == "en" and pt["extra_max"] == 4000
    assert pt["orchestrator"] == prompts.ORCHESTRATOR_ROLE and "{tarefa}" in pt["executor"]
    assert "{task}" in en["executor"] and "<scratch folder>" in en["executor"]
    assert prompts.preview("")["language"] == "pt-BR" and prompts.preview("fr")["language"] == "pt-BR"


# ------------------------------------------------------------------ launch
def _ctx(tmp_path, role, **kw):
    return launch.LaunchContext(
        agent_id="ag", workspace_id="ws", role=role, model="opus", cwd=str(tmp_path), session_dir=tmp_path / role,
        base_url="http://x", token="t", permission_mode="default", **kw)


def test_launch_uses_language_and_extras(tmp_path, fake_claude_on_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(prompts, "shutil", types.SimpleNamespace(which=lambda _: None))
    provider = from_dict(_settings_dict()).provider("claude")
    spec = launch.build_launch(provider, _ctx(tmp_path, "orchestrator", language="en", extra_instructions="Use TDD"))
    role = next(a for a in spec.argv if a.startswith("--append-system-prompt="))
    assert role == "--append-system-prompt=" + prompts.orchestrator_role("en", str(tmp_path), "Use TDD", addendum=True)
    assert "Additional user instructions" in role and "Use TDD" in role
    mcp = json.loads((tmp_path / "orchestrator" / "mcp.json").read_text(encoding="utf-8"))
    assert mcp["mcpServers"]["geppetto"]["env"]["GEPPETTO_LANG"] == "en"


# ------------------------------------------------------------------ detecção do executor
def test_executor_session_detection_accepts_both_languages():
    for mod in (agy, codex, cursor):
        assert "vocêéumexecutordogeppetto" in mod._EXECUTOR_PREVIEW
        assert "youareageppettoexecutor" in mod._EXECUTOR_PREVIEW
    compact = agy._compact(prompts.compose_executor_prompt("en", "t", "s"))
    assert compact.startswith("youareageppettoagent")
    assert agy._compact(prompts.compose_executor_prompt("pt-BR", "t", "s")).startswith("vocêéumagentedogeppetto")


def test_agy_codex_cursor_skip_the_english_executor_conversation(tmp_path):
    text = agy._compact("You are a Geppetto executor, in a fresh session.")
    assert text.startswith(agy._EXECUTOR_PREVIEW)  # str.startswith aceita a tupla
    assert any(mark in text for mark in cursor._EXECUTOR_PREVIEW)


# ------------------------------------------------------------------ manager: idioma, extras e fechamento
async def _executor(mgr, tmp_path, **general):
    data = mgr.settings.to_dict()
    data["general"].update(general)
    mgr.store.save(data)
    ws = await mgr.create_workspace("w", str(tmp_path))
    agent = await mgr.spawn(ws.id, "sonnet", "faça X")
    return ws, agent


async def test_executor_prompt_uses_language_and_extras(tmp_path, fake_claude_on_path):  # noqa: F811
    mgr = await _manager(tmp_path)
    ws, a = await _executor(mgr, tmp_path, language="en", executor_extra_instructions="Rode o lint")
    text = mgr._compose_prompt(a)
    assert text.startswith("You are a Geppetto agent") and "Rode o lint" in text
    assert text.index("faça X") < text.index("Rode o lint") < text.index(f".geppetto/tmp/{a.id}")
    data = mgr.settings.to_dict()
    data["general"].update(language="", executor_extra_instructions="")
    mgr.store.save(data)
    text = mgr._compose_prompt(a)
    assert text.startswith("Você é um agente do Geppetto") and "Instruções extras" not in text
    assert mgr.prompts_preview()["language"] == "pt-BR" and mgr.prompts_preview("en")["language"] == "en"
    assert manager_mod.hook_reply(a, "PermissionRequest", {}, "en")["hookSpecificOutput"]["decision"]["message"] \
        == prompts.get("DENY_PERMISSION", "en")
    await mgr.shutdown()


async def test_review_mode_never_closes(tmp_path, fake_claude_on_path):  # noqa: F811
    mgr = await _manager(tmp_path)
    ws, a = await _executor(mgr, tmp_path, executor_close_mode="review")
    await mgr.on_hook(a.id, "Stop", {"last_assistant_message": "ok"})
    await mgr.wait([a.id], timeout=1)
    mgr.close_completed_executors()
    assert a.status == "idle" and not a.hidden and a.terminal is not None
    await mgr.shutdown()


async def test_auto_mode_closes_after_delivery_in_both_orders(tmp_path, fake_claude_on_path):  # noqa: F811
    mgr = await _manager(tmp_path)
    ws, a = await _executor(mgr, tmp_path, executor_close_mode="auto")
    b = await mgr.spawn(ws.id, "sonnet", "tarefa B")
    await mgr.on_hook(a.id, "Stop", {"last_assistant_message": "ok A"})
    assert a.status == "idle" and not a.result_delivered and a.terminal is not None  # idle, ainda não entregue
    await mgr.wait([a.id], timeout=1)
    assert a.result_delivered and a.status == "exited" and a.hidden  # entregue depois de idle
    # entregue antes do fim do turno seguinte (flag já marcada): fecha ao ficar idle
    b.result_delivered = True
    await mgr.on_hook(b.id, "Stop", {"last_assistant_message": "ok B"})
    assert b.status == "exited" and b.hidden and b.terminal is None
    await mgr.shutdown()


async def test_timer_mode_closes_after_n_seconds_and_cancels_when_working_again(tmp_path, fake_claude_on_path, monkeypatch):  # noqa: F811
    mgr = await _manager(tmp_path)
    ws, a = await _executor(mgr, tmp_path, executor_close_mode="timer", executor_close_after_seconds=30)
    clock = {"t": 1000.0}
    monkeypatch.setattr(manager_mod, "_now", lambda: clock["t"])
    await mgr.on_hook(a.id, "Stop", {"last_assistant_message": "ok"})
    assert a.finished_at == 1000.0 and a.status == "idle"
    clock["t"] = 1029.0
    mgr.close_completed_executors()
    assert a.status == "idle" and not a.hidden
    clock["t"] = 1031.0
    # volta a trabalhar: cancela
    await mgr.on_hook(a.id, "UserPromptSubmit", {})
    mgr.close_completed_executors()
    assert a.status == "running" and not a.hidden
    await mgr.on_hook(a.id, "Stop", {"last_assistant_message": "ok 2"})
    clock["t"] = 1031.0 + 30
    mgr.close_completed_executors()
    assert a.status == "exited" and a.hidden and a.terminal is None
    await mgr.shutdown()


async def test_timer_mode_runs_in_idle_watch_for_every_adapter(tmp_path, fake_claude_on_path, monkeypatch):  # noqa: F811
    mgr = await _manager(tmp_path)
    ws, a = await _executor(mgr, tmp_path, executor_close_mode="timer", executor_close_after_seconds=10)
    await mgr.on_hook(a.id, "Stop", {"last_assistant_message": "ok"})  # adapter claude: o laço o pula antes
    a.finished_at -= 11
    await asyncio.sleep(1.3)  # um tick do _idle_watch
    assert a.status == "exited" and a.hidden
    await mgr.shutdown()


async def test_preview_endpoint(tmp_path, fake_claude_on_path):  # noqa: F811
    from geppetto_app.server import create_app

    mgr = await _manager(tmp_path)
    transport = httpx.ASGITransport(app=create_app(mgr, restore=False))
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1",
                                 headers={"Authorization": "Bearer t"}) as http:
        res = await http.get("/api/prompts/preview")
        assert res.status_code == 200
        body = res.json()
        assert set(body) == {"language", "orchestrator", "executor", "extra_max"}
        assert body["language"] == "pt-BR" and body["extra_max"] == 4000 and "{tarefa}" in body["executor"]
        en = (await http.get("/api/prompts/preview", params={"language": "en"})).json()
        assert en["language"] == "en" and "{task}" in en["executor"] and en["orchestrator"].startswith("You are")
    await mgr.shutdown()
