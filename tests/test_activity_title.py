"""Testes para extração/sanitização de títulos OSC 0/2 e propagação de activity/summary."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from geppetto_app.manager import (
    Agent,
    Manager,
    Workspace,
    clean_activity,
    extract_osc_titles,
)
from geppetto_app.settings import SettingsStore


def test_extract_osc_titles_bel_and_st() -> None:
    data = (
        "texto normal\x1b]0;✳ Corrigir login\x07"
        "meio\x1b]2;⠂ Rodar testes\x1b\\"
        "fim\x1b]8;;https://example.com\x07"
    )
    titles, rest = extract_osc_titles("", data)
    assert titles == ["✳ Corrigir login", "⠂ Rodar testes"]
    assert rest == ""


def test_extract_osc_titles_split_across_chunks() -> None:
    buf = ""
    t1, buf = extract_osc_titles(buf, "log\x1b]0;Corrigir ")
    assert t1 == []
    assert buf == "\x1b]0;Corrigir "

    t2, buf = extract_osc_titles(buf, "bug do login\x07mais")
    assert t2 == ["Corrigir bug do login"]
    assert buf == ""

    # Split no meio do ST (ESC + \) e no prefixo ESC
    t3, buf = extract_osc_titles("", "abc\x1b")
    assert t3 == []
    assert buf == "\x1b"

    t4, buf = extract_osc_titles(buf, "]2;Parte ST\x1b")
    assert t4 == []
    assert buf == "\x1b]2;Parte ST\x1b"

    t5, buf = extract_osc_titles(buf, "\\fim")
    assert t5 == ["Parte ST"]
    assert buf == ""


def test_extract_osc_titles_ignores_csi_and_bounds_incomplete_buffer() -> None:
    titles, rest = extract_osc_titles("", "oi\x1b[32m")
    assert titles == []
    assert rest == ""

    huge = "\x1b]0;" + ("a" * 600)
    titles2, rest2 = extract_osc_titles("", huge)
    assert titles2 == []
    assert rest2 == ""


def test_clean_activity_strips_spinners_and_discards_generics() -> None:
    assert clean_activity("⠋ ✳ Corrigir bug do login") == "Corrigir bug do login"
    assert clean_activity("⠂\u28ff ● Refatorar   autenticação\t") == "Refatorar autenticação"

    # Genéricos descartados
    for generic in (
        "",
        "   ",
        "✳",
        "⠋",
        "Claude Code",
        "claude",
        "codex",
        "gemini",
        "agy",
        "cursor",
        "meu-projeto",
        "/Users/dev/meu-projeto",
        "~/meu-projeto",
        "C:\\Users\\dev\\meu-projeto",
        "user@host",
        "user@host:~/proj",
    ):
        assert clean_activity(generic, cli_names=("claude",), cwd="/Users/dev/meu-projeto") == ""

    long_title = "Implementar fluxo completo de autenticação com OAuth2 e refresh token automático na sessão"
    cleaned = clean_activity(long_title)
    assert len(cleaned) <= 80
    assert cleaned.endswith("…")


def _make_manager(tmp_path: Path) -> tuple[Manager, list[dict[str, Any]]]:
    store = SettingsStore(tmp_path / "app.json")
    events: list[dict[str, Any]] = []
    mgr = Manager(
        store,
        state_path=tmp_path / "workspaces.json",
    )
    mgr.broadcast = events.append  # type: ignore[method-assign]
    return mgr, events


def test_on_output_updates_agent_activity_emits_only_on_change_and_updates_ws_summary(tmp_path: Path) -> None:
    mgr, events = _make_manager(tmp_path)
    ws = Workspace(id="ws_1", name="meu-projeto", slug="meu-projeto", cwd=str(tmp_path), orchestrator_profile="p1", orchestrator_id="ag_orch")
    orch = Agent(
        id="ag_orch", workspace_id="ws_1", role="orchestrator", profile_id="p1",
        provider_id="claude", adapter="claude", model="sonnet", title="Orquestrador",
        cwd=str(tmp_path), name="meu-projeto", status="running",
    )
    exe = Agent(
        id="ag_exe", workspace_id="ws_1", role="executor", profile_id="p2",
        provider_id="codex", adapter="codex", model="gpt-5", title="Executar tarefa",
        cwd=str(tmp_path), name="meu-projeto-1", status="running",
    )
    mgr.workspaces[ws.id] = ws
    mgr.agents[orch.id] = orch
    mgr.agents[exe.id] = exe

    # Chunk 1: título genérico é ignorado
    mgr._on_output(orch.id, "\x1b]0;Claude Code\x07")
    assert orch.activity == ""
    assert ws.summary == ""
    assert not [e for e in events if e.get("type") in ("agent", "workspace")]

    # Chunk 2: atividade real partida em 2 chunks
    mgr._on_output(orch.id, "\x1b]0;⠋ Corrigir ")
    assert orch.activity == ""
    mgr._on_output(orch.id, "login\x07")
    assert orch.activity == "Corrigir login"
    assert ws.summary == "Corrigir login"

    agent_events = [e for e in events if e.get("type") == "agent"]
    ws_events = [e for e in events if e.get("type") == "workspace"]
    assert len(agent_events) == 1
    assert agent_events[0]["agent"]["activity"] == "Corrigir login"
    assert len(ws_events) == 1
    assert ws_events[0]["workspace"]["summary"] == "Corrigir login"

    # Chunk 3: mesmo título com outro frame de spinner NÃO re-emite nem altera summary
    events.clear()
    mgr._on_output(orch.id, "\x1b]0;⠙ Corrigir login\x07")
    assert orch.activity == "Corrigir login"
    assert not [e for e in events if e.get("type") in ("agent", "workspace")]

    # Chunk 4: executor atualiza próprio activity, mas NÃO muda ws.summary
    events.clear()
    mgr._on_output(exe.id, "\x1b]2;✳ Rodar pytest\x1b\\")
    assert exe.activity == "Rodar pytest"
    assert ws.summary == "Corrigir login"
    assert len([e for e in events if e.get("type") == "agent"]) == 1
    assert not [e for e in events if e.get("type") == "workspace"]

    # Contratos public() / brief() / record()
    assert orch.public()["activity"] == "Corrigir login"
    assert orch.brief()["activity"] == "Corrigir login"
    assert orch.record()["activity"] == "Corrigir login"
    assert ws.public()["summary"] == "Corrigir login"
    assert ws.record()["summary"] == "Corrigir login"

    # Notificação usa ws.summary
    assert mgr._workspace_notify_title(ws) == "Corrigir login"
    ws_no_summary = Workspace(id="ws_2", name="Custom", slug="slug-2", cwd=str(tmp_path), orchestrator_profile="p1")
    assert mgr._workspace_notify_title(ws_no_summary) == "slug-2 · Custom"

    # Persistência e recarga via _restore()
    saved = json.loads((tmp_path / "workspaces.json").read_text(encoding="utf-8"))
    assert saved["workspaces"][0]["summary"] == "Corrigir login"

    mgr2, _ = _make_manager(tmp_path)
    # Marca workspace como fechado antes de restaurar para não tentar abrir terminal real
    saved["workspaces"][0]["open"] = False
    (tmp_path / "workspaces.json").write_text(json.dumps(saved), encoding="utf-8")
    asyncio.run(mgr2._restore())
    assert mgr2.workspaces["ws_1"].summary == "Corrigir login"
    assert mgr2.agents["ag_orch"].activity == "Corrigir login"
    # activity de executor não força escrita própria (só vai junto na próxima persistência)


def test_on_output_persists_state_only_when_ws_summary_changes(tmp_path: Path) -> None:
    mgr, _events = _make_manager(tmp_path)
    ws = Workspace(id="ws_1", name="p", slug="p", cwd=str(tmp_path), orchestrator_profile="p1", orchestrator_id="ag_orch")
    orch = Agent(id="ag_orch", workspace_id="ws_1", role="orchestrator", profile_id="p1", provider_id="claude",
                 adapter="claude", model="sonnet", title="O", cwd=str(tmp_path), name="p", status="running")
    exe = Agent(id="ag_exe", workspace_id="ws_1", role="executor", profile_id="p2", provider_id="codex",
                adapter="codex", model="gpt-5", title="E", cwd=str(tmp_path), name="p-1", status="running")
    mgr.workspaces[ws.id] = ws
    mgr.agents[orch.id] = orch
    mgr.agents[exe.id] = exe
    saves: list[int] = []
    mgr._save_state = lambda: saves.append(1)  # type: ignore[method-assign]

    mgr._on_output(exe.id, "\x1b]0;Rodar pytest\x07")
    assert exe.activity == "Rodar pytest"
    assert saves == []  # executor não persiste

    mgr._on_output(orch.id, "\x1b]0;Corrigir login\x07")
    assert ws.summary == "Corrigir login"
    assert len(saves) == 1

    mgr._on_output(orch.id, "\x1b]0;Corrigir login\x07")  # sem mudança
    mgr._on_output(exe.id, "\x1b]0;Rodar ruff\x07")
    assert len(saves) == 1


class _Spec:
    def __init__(self) -> None:
        self.env: dict[str, str | None] = {}


class _Prov:
    def __init__(self, env: dict[str, str] | None = None) -> None:
        self.env = env or {}


def _inject(tmp_path: Path, monkeypatch: Any, *, role: str = "executor", adapter: str = "claude",
            ms: int | None = None, prov_env: dict[str, str] | None = None,
            spec_env: dict[str, str] | None = None, os_env: str | None = None) -> tuple[bool, _Spec]:
    if ms is not None:
        (tmp_path / "app.json").write_text(json.dumps({"general": {"executor_mcp_timeout_ms": ms}}))
    mgr, _ = _make_manager(tmp_path)
    monkeypatch.delenv("MCP_TIMEOUT", raising=False)
    if os_env is not None:
        monkeypatch.setenv("MCP_TIMEOUT", os_env)
    agent = Agent(id="ag_x", workspace_id="ws_1", role=role, profile_id="p", provider_id=adapter,
                  adapter=adapter, model="m", title="t", cwd=str(tmp_path), name="n", status="queued")
    spec = _Spec()
    spec.env.update(spec_env or {})
    return mgr._inject_mcp_timeout(agent, _Prov(prov_env), spec), spec


def test_mcp_timeout_injected_by_default_for_claude_executor(tmp_path: Path, monkeypatch: Any) -> None:
    ok, spec = _inject(tmp_path, monkeypatch)
    assert ok and spec.env["MCP_TIMEOUT"] == "8000"


def test_mcp_timeout_not_for_orchestrator_or_other_clis(tmp_path: Path, monkeypatch: Any) -> None:
    ok, spec = _inject(tmp_path, monkeypatch, role="orchestrator")
    assert not ok and "MCP_TIMEOUT" not in spec.env
    ok, spec = _inject(tmp_path, monkeypatch, adapter="codex")
    assert not ok and "MCP_TIMEOUT" not in spec.env


def test_mcp_timeout_user_env_wins(tmp_path: Path, monkeypatch: Any) -> None:
    assert not _inject(tmp_path, monkeypatch, prov_env={"MCP_TIMEOUT": "1"})[0]
    assert not _inject(tmp_path, monkeypatch, os_env="60000")[0]
    ok, spec = _inject(tmp_path, monkeypatch, spec_env={"MCP_TIMEOUT": "5"})
    assert not ok and spec.env["MCP_TIMEOUT"] == "5"


def test_mcp_timeout_zero_disables_and_custom_value(tmp_path: Path, monkeypatch: Any) -> None:
    ok, spec = _inject(tmp_path, monkeypatch, ms=0)
    assert not ok and "MCP_TIMEOUT" not in spec.env
    ok, spec = _inject(tmp_path, monkeypatch, ms=12000)
    assert ok and spec.env["MCP_TIMEOUT"] == "12000"


def test_mcp_timeout_setting_default_and_migration(tmp_path: Path) -> None:
    p = tmp_path / "app.json"
    assert SettingsStore(p).get().general.executor_mcp_timeout_ms == 8000
    p.write_text(json.dumps({"general": {"executor_mcp_timeout_ms": 0}}))
    assert SettingsStore(p).get().general.executor_mcp_timeout_ms == 0
