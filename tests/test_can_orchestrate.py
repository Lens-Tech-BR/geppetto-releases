"""can_orchestrate (fonte única), normalização do comando e MCP de Gemini/Cursor, sem tocar no home real."""

import json

import pytest

from geppetto_app import catalog, cursor, launch, settings


@pytest.mark.parametrize("command,stem", [
    ("claude", "claude"), ('"C:\\Users\\x\\AppData\\Roaming\\npm\\claude.cmd"', "claude"),
    ("C:\\npm\\Gemini.CMD", "gemini"), ("'/usr/bin/agent'", "agent"), ("codex.ps1", "codex"),
    ("C:/Program Files/npm/cursor-agent.exe", "cursor-agent"), ("  agy.bat ", "agy"),
])
def test_command_stem(command, stem):
    assert catalog.command_stem(command) == stem


@pytest.mark.parametrize("command", [
    "claude", '"C:\\Users\\x\\AppData\\Roaming\\npm\\claude.cmd"', "gemini", '"C:\\npm\\gemini.cmd"',
    "cursor-agent.cmd", "agent.cmd", "C:\\npm\\codex.ps1", "agy.exe", "/usr/local/bin/agent",
])
def test_can_orchestrate_known_clis_any_style(command):
    adapter = "claude" if catalog.command_stem(command) == "claude" else "generic"  # claude é pelo adaptador
    assert settings.Provider(id="x", name="x", command=command, adapter=adapter).can_orchestrate


def test_can_orchestrate_false_for_unknown_and_exposed_in_payload():
    assert not settings.Provider(id="gemini", name="g", command="other").can_orchestrate
    data = settings.AppSettings(providers=[
        settings.Provider(id="g", name="g", command="gemini"),
        settings.Provider(id="o", name="o", command="other"),
    ]).to_dict()
    assert [p["can_orchestrate"] for p in data["providers"]] == [True, False]
    assert all(p.can_orchestrate for p in settings.PRESETS)
    assert all("can_orchestrate" not in p for p in __import__("dataclasses").asdict(settings.AppSettings(providers=settings.PRESETS[:1]))["providers"])


def _ctx(tmp_path, role):
    return launch.LaunchContext(
        agent_id="ag", workspace_id="ws", role=role, model="default", cwd=str(tmp_path), session_dir=tmp_path / "s",
        base_url="http://127.0.0.1:1", token="t", permission_mode="default", prompt=None,
    )


def _preset(pid):
    return next(p for p in settings.PRESETS if p.id == pid)


def test_gemini_orchestrator_gets_session_settings_with_mcp(tmp_path, monkeypatch):
    monkeypatch.setattr(launch, "resolve_command", lambda c: "/bin/gemini")
    spec = launch.build_launch(_preset("gemini"), _ctx(tmp_path, "orchestrator"))
    path = spec.env["GEMINI_CLI_SYSTEM_SETTINGS_PATH"]
    assert path.startswith(str(tmp_path))
    server = json.loads(open(path, encoding="utf-8").read())["mcpServers"]["geppetto"]
    assert server["args"][-2:] == ["mcp", "ws"] and server["env"]["GEPPETTO_AGENT_ID"] == "ag" and server["trust"] is True
    ex = launch.build_launch(_preset("gemini"), _ctx(tmp_path, "executor"))
    assert "GEMINI_CLI_SYSTEM_SETTINGS_PATH" not in ex.env


def test_cursor_trust_and_approve_flags(tmp_path, monkeypatch):
    monkeypatch.setattr(launch, "resolve_command", lambda c: "/bin/cursor-agent")
    orch = launch.build_launch(_preset("cursor"), _ctx(tmp_path, "orchestrator")).argv
    ex = launch.build_launch(_preset("cursor"), _ctx(tmp_path, "executor")).argv
    assert "--trust" in orch and "--approve-mcps" in orch
    assert "--trust" in ex and "--approve-mcps" not in ex


def test_cursor_global_mcp_merges_atomically_and_is_idempotent(tmp_path, monkeypatch):
    monkeypatch.setattr(cursor.Path, "home", classmethod(lambda cls: tmp_path))
    target = tmp_path / ".cursor" / "mcp.json"
    target.parent.mkdir()
    target.write_text(json.dumps({"mcpServers": {"other": {"command": "x"}}, "keep": 1}), encoding="utf-8")
    assert cursor.register_mcp(["/h/helper", "-m", "x"], {"PYTHONPATH": "/r"}) is True
    data = json.loads(target.read_text(encoding="utf-8"))
    assert data["keep"] == 1 and data["mcpServers"]["other"] == {"command": "x"}
    entry = data["mcpServers"]["geppetto"]
    assert entry["command"] == "/h/helper" and entry["args"] == ["-m", "x", "mcp"]
    assert entry["env"]["PYTHONPATH"] == "/r" and entry["env"]["GEPPETTO_TOKEN"] == "${env:GEPPETTO_TOKEN}"
    assert cursor.register_mcp(["/h/helper", "-m", "x"], {"PYTHONPATH": "/r"}) is False
    assert [p.name for p in target.parent.iterdir()] == ["mcp.json"]


def test_cursor_global_mcp_creates_file_and_rejects_bad_json(tmp_path, monkeypatch):
    monkeypatch.setattr(cursor.Path, "home", classmethod(lambda cls: tmp_path))
    assert cursor.register_mcp(["/h"], {})
    assert "geppetto" in json.loads((tmp_path / ".cursor" / "mcp.json").read_text())["mcpServers"]
    (tmp_path / ".cursor" / "mcp.json").write_text("{bad", encoding="utf-8")
    with pytest.raises(RuntimeError):
        cursor.register_mcp(["/h"], {})


def test_ensure_global_mcp_dispatches_to_cursor(monkeypatch):
    calls = []
    monkeypatch.setattr(cursor, "register_mcp", lambda argv, env: calls.append(argv))
    launch.ensure_global_mcp(settings.Provider(id="a", name="a", command="agent.cmd"))
    assert len(calls) == 1
    launch.ensure_global_mcp(settings.Provider(id="g", name="g", command="gemini"))
    assert len(calls) == 1
