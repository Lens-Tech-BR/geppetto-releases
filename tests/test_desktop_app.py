"""
Testes do app desktop (geppetto_app).

Unitários: o Manager com um terminal falso — dependências, bloqueio em cascata, paralelismo,
hooks, usage, wait — e a montagem da linha de comando do Claude.

Ponta a ponta (Windows): ConPTY real + backend real (uvicorn) + hooks http reais + statusLine pelo
auxiliar real + servidor MCP real por stdio, com um CLI falso que cumpre o contrato do Claude Code.
"""

import asyncio
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from geppetto_app import helper, launch, prompts  # noqa: E402
from geppetto_app import manager as manager_mod  # noqa: E402
from geppetto_app.manager import Manager, _orchestrator_briefing, detect_rc_state  # noqa: E402
from geppetto_app.settings import (  # noqa: E402
    SCHEMA_VERSION,
    SettingsStore,
    claude_agy_fixture,
    default_settings,
    from_dict,
    parse_models,
    prune_orphan_profiles,
    detect,
)

FAKE_CLAUDE = ROOT / "tests" / "fixtures" / "fake_claude.py"


@pytest.fixture(autouse=True)
def _isolated_home(tmp_path, monkeypatch):
    # Rodando dentro de um Geppetto (ex.: um orquestrador rodando os testes), GEPPETTO_URL/AGENT_ID/…
    # do app de verdade vazariam para o auxiliar MCP dos testes.
    for key in [k for k in os.environ if k.startswith("GEPPETTO_")]:
        monkeypatch.delenv(key)
    monkeypatch.setenv("GEPPETTO_HOME", str(tmp_path / "home"))


def _settings_dict(command: str = "claude", args: list[str] | None = None, max_parallel: int = 4) -> dict:
    data = claude_agy_fixture().to_dict()
    data["providers"][0]["command"] = command
    data["providers"][0]["args"] = args or []
    data["general"]["max_parallel"] = max_parallel
    return data


class FakeTerminal:
    instances: list["FakeTerminal"] = []

    def __init__(self, argv, cwd, env, rows, cols, on_output, on_exit):
        self.argv, self.cwd, self.env = argv, cwd, env
        self.on_output, self.on_exit = on_output, on_exit
        self.written: list[str] = []
        self.pid = 1
        self.killed = False
        FakeTerminal.instances.append(self)

    def write(self, data):
        self.written.append(data)

    def resize(self, rows, cols):
        pass

    def kill(self):
        self.killed = True
        self.on_exit(1)


@pytest.fixture
def fake_claude_on_path(tmp_path, monkeypatch):
    """Um executável 'claude' resolvível para build_launch (o conteúdo não roda com FakeTerminal)."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    exe = bin_dir / ("claude.exe" if sys.platform == "win32" else "claude")
    exe.write_bytes(b"")
    exe.chmod(0o755)
    monkeypatch.setenv("PATH", str(bin_dir) + os.pathsep + os.environ.get("PATH", ""))
    # Hermético: em produção o PATH do shell de login vem na frente (app aberto pelo Finder), o que
    # acharia o `claude` real da máquina. Aqui só o PATH do fixture vale.
    from geppetto_app import terminal
    monkeypatch.setattr(terminal, "fresh_path", lambda: os.environ["PATH"])
    return str(exe)


async def _manager(tmp_path, max_parallel=4) -> Manager:
    FakeTerminal.instances.clear()
    store = SettingsStore(tmp_path / "app.json")
    store.save(_settings_dict(max_parallel=max_parallel))
    mgr = Manager(store, base_url="http://127.0.0.1:1", token="t", terminal_factory=FakeTerminal,
                  state_path=tmp_path / "ws.json")
    await mgr.start(restore=False)
    return mgr


async def _settle():
    for _ in range(5):
        await asyncio.sleep(0)


# ---------------------------------------------------------------------------------- settings
def test_default_settings_are_empty():
    s = default_settings()
    assert s.providers == [] and s.orchestrators == [] and s.executors == []
    assert s.general.default_orchestrator == ""


def test_orchestrator_briefing_records_explicit_delegation_request():
    briefing = _orchestrator_briefing()
    assert "usuário solicita explicitamente" in briefing
    assert "toda tarefa de implementação" in briefing
    assert "spawn_agents" in briefing


def test_save_prunes_orphan_roles(tmp_path):
    data = claude_agy_fixture().to_dict()
    data["providers"] = [p for p in data["providers"] if p["id"] != "claude"]
    store = SettingsStore(tmp_path / "app.json")
    saved = store.save(data)
    assert saved.provider("claude") is None
    assert all(p.provider != "claude" for p in saved.orchestrators + saved.executors)
    on_disk = json.loads((tmp_path / "app.json").read_text(encoding="utf-8"))
    assert not any(o.get("provider") == "claude" for o in on_disk.get("orchestrators") or [])


def test_load_prunes_orphan_roles_and_rewrites(tmp_path):
    data = claude_agy_fixture().to_dict()
    data["providers"] = [p for p in data["providers"] if p["id"] != "claude"]
    path = tmp_path / "app.json"
    path.write_text(json.dumps({"version": SCHEMA_VERSION, **data}), encoding="utf-8")
    settings = SettingsStore(path).get()
    assert all(p.provider != "claude" for p in settings.orchestrators + settings.executors)
    on_disk = json.loads(path.read_text(encoding="utf-8"))
    assert not any(o.get("provider") == "claude" for o in on_disk.get("orchestrators") or [])


def test_corrupt_app_json_resets_to_empty_defaults(tmp_path):
    path = tmp_path / "app.json"
    path.write_text("{not json", encoding="utf-8")
    settings = SettingsStore(path).get()
    assert settings.providers == [] and settings.orchestrators == []
    assert (tmp_path / "app.invalid.json").exists()


def test_prune_orphan_profiles_fixes_default_orchestrator():
    data = claude_agy_fixture().to_dict()
    data["providers"] = [p for p in data["providers"] if p["id"] != "claude"]
    pruned = prune_orphan_profiles(data)
    assert pruned["general"]["default_orchestrator"] == ""


def test_settings_rejects_orchestrator_without_mcp():
    data = _settings_dict()
    data["providers"].append({"id": "cur", "name": "Cursor", "command": "other-cli", "adapter": "generic"})
    data["orchestrators"].append({"id": "c", "provider": "cur", "model": "x"})
    with pytest.raises(ValueError, match="MCP"):
        from_dict(data)


def test_agy_can_orchestrate_through_its_global_mcp_entry():
    data = _settings_dict()
    data["orchestrators"].append({"id": "g", "provider": "agy", "model": "gemini-3.1-pro-high"})
    settings = from_dict(data)
    agy_provider = settings.provider("agy")
    assert agy_provider.mcp_global and agy_provider.supports_mcp
    assert not settings.provider("claude").mcp_global


def test_codex_models_and_orchestrator(tmp_path, monkeypatch):
    codex_home = tmp_path / ".codex"
    codex_home.mkdir()
    (codex_home / "models_cache.json").write_text(json.dumps({"models": [
        {"slug": "gpt-6-sol", "visibility": "list"},
        {"slug": "hidden-model", "visibility": "hide"},
    ]}), encoding="utf-8")
    monkeypatch.setenv("CODEX_HOME", str(codex_home))
    monkeypatch.setattr("geppetto_app.settings.resolve_command", lambda _: "codex.exe")
    monkeypatch.setattr("geppetto_app.launch.resolve_command", lambda _: "codex.exe")
    monkeypatch.setattr("geppetto_app.settings._run", lambda *_: "codex-cli 0.156.1")
    assert asyncio.run(detect("codex"))["models"] == ["gpt-6-sol"]

    data = _settings_dict()
    data["providers"].append({"id": "codex", "command": "codex", "adapter": "generic"})
    data["orchestrators"].append({"id": "codex-orq", "provider": "codex", "model": "gpt-6-sol"})
    provider = from_dict(data).provider("codex")
    assert provider.supports_mcp
    ctx = launch.LaunchContext(
        agent_id="ag_codex", workspace_id="ws_codex", role="orchestrator", model="gpt-6-sol",
        cwd=str(tmp_path), session_dir=tmp_path / "session", base_url="http://127.0.0.1:9",
        token="tok", permission_mode="acceptEdits",
    )
    spec = launch.build_launch(provider, ctx)
    assert any("mcp_servers.geppetto.args=" in arg and "ws_codex" in arg for arg in spec.argv)
    assert "mcp_servers.geppetto.tool_timeout_sec=3600" in spec.argv
    for key, value in launch.mcp_config(ctx)["mcpServers"]["geppetto"]["env"].items():
        assert f"mcp_servers.geppetto.env.{key}=" + json.dumps(value) in spec.argv
    assert spec.env["GEPPETTO_ROLE"] == "orchestrator"


def test_settings_rejects_unknown_provider_and_duplicate_providers():
    data = _settings_dict()
    data["executors"].append({"id": "x", "provider": "nao-existe"})
    with pytest.raises(ValueError, match="inexistente"):
        from_dict(data)
    data = _settings_dict()
    data["providers"].append(dict(data["providers"][0]))
    with pytest.raises(ValueError, match="duplicado"):
        from_dict(data)
    # Perfis repetidos (mesma IA, modelo e effort) não são mais erro: o id gerado ganha -2, -3…
    data = _settings_dict()
    data["executors"].append(dict(data["executors"][0]))
    ids = [p.id for p in from_dict(data).executors]
    assert ids[-1] == f"{ids[0]}-2" and len(set(ids)) == len(ids)


# ---------------------------------------------------------------------------------- launch
@pytest.mark.skipif(sys.platform != "win32", reason="ConPTY é específico do Windows")
@pytest.mark.parametrize("failures", [1, 2])
def test_terminal_recovers_from_conpty_panic_or_reports_error(monkeypatch, failures):
    from types import SimpleNamespace
    from geppetto_app.terminal import PtyTerminal

    class PanicException(BaseException):
        pass

    calls = []

    def spawn(*args, **kwargs):
        calls.append(kwargs)
        if len(calls) <= failures:
            raise PanicException("semaphore unavailable")
        return SimpleNamespace(pid=123)

    monkeypatch.setattr("winpty.PtyProcess.spawn", spawn)
    monkeypatch.setattr("threading.Thread.start", lambda self: None)
    if failures == 2:
        with pytest.raises(RuntimeError, match="ConPTY"):
            PtyTerminal(["codex.exe"], ".", {}, 28, 110, lambda _: None, lambda _: None)
    else:
        terminal = PtyTerminal(["codex.exe"], ".", {}, 28, 110, lambda _: None, lambda _: None)
        assert terminal.pid == 123
    assert len(calls) == 2
    assert all(c["backend"] == "0" for c in calls)


def test_claude_orchestrator_launch_has_hooks_statusline_and_mcp(tmp_path, fake_claude_on_path):
    settings = from_dict(_settings_dict())
    ctx = launch.LaunchContext(
        agent_id="ag_1", workspace_id="ws_1", role="orchestrator", model="opus", cwd=str(tmp_path),
        session_dir=tmp_path / "s", base_url="http://127.0.0.1:9", token="tok", permission_mode="acceptEdits",
    )
    spec = launch.build_launch(settings.provider("claude"), ctx)
    assert spec.argv[0].lower() == fake_claude_on_path.lower()
    assert "--allowedTools=mcp__geppetto" in spec.argv
    assert "--disallowedTools=Agent,Task,Workflow" in spec.argv  # subagentes = executores do Geppetto
    # Executável nativo: o papel completo vai no prompt de sistema, na forma com "=".
    assert "--append-system-prompt=" + prompts.orchestrator_role("pt-BR", str(tmp_path), addendum=True) in spec.argv
    assert "--permission-mode" not in spec.argv  # orquestrador conversa no modo padrão
    cfg = json.loads((tmp_path / "s" / "settings.json").read_text(encoding="utf-8"))
    assert cfg["hooks"]["Stop"][0]["hooks"][0]["url"] == "http://127.0.0.1:9/hook/ag_1/Stop"
    assert cfg["hooks"]["Stop"][0]["hooks"][0]["headers"]["Authorization"] == "Bearer tok"
    pre, post = cfg["hooks"]["PreToolUse"][0], cfg["hooks"]["PostToolUse"][0]
    assert pre["matcher"] == "Edit|Write|MultiEdit|NotebookEdit"
    assert cfg["hooks"]["PreToolUse"][1]["matcher"] == "AskUserQuestion|ExitPlanMode"
    assert post["matcher"] == "AskUserQuestion|ExitPlanMode"
    assert pre["hooks"][0]["url"] == "http://127.0.0.1:9/hook/ag_1/PreToolUse"
    assert cfg["hooks"]["Notification"][0]["hooks"][0]["url"] == "http://127.0.0.1:9/hook/ag_1/Notification"
    assert post["hooks"][0]["headers"]["Authorization"] == "Bearer tok"
    assert "statusline ag_1" in cfg["statusLine"]["command"]
    mcp = json.loads((tmp_path / "s" / "mcp.json").read_text(encoding="utf-8"))
    assert mcp["mcpServers"]["geppetto"]["args"][-2:] == ["mcp", "ws_1"]
    assert spec.env["CLAUDECODE"] is None and spec.env["MCP_TOOL_TIMEOUT"]


def test_claude_role_goes_by_file_through_cmd_shim_and_executors_only_add_permission_hook(tmp_path, monkeypatch):
    monkeypatch.setattr(launch, "resolve_command", lambda _: r"C:\npm\claude.cmd")
    provider = from_dict(_settings_dict()).provider("claude")

    def build(role):
        ctx = launch.LaunchContext(
            agent_id="ag", workspace_id="ws", role=role, model="opus", cwd=str(tmp_path),
            session_dir=tmp_path / role, base_url="http://x", token="t", permission_mode="default",
        )
        argv = launch.build_launch(provider, ctx).argv
        return argv, json.loads((tmp_path / role / "settings.json").read_text(encoding="utf-8"))

    argv, cfg = build("orchestrator")
    assert argv[:6] == ["cmd.exe", "/d", "/s", "/c", "@", r"C:\npm\claude.cmd"]
    role_file = tmp_path / "orchestrator" / "role.md"
    assert f"--append-system-prompt-file={role_file}" in argv  # o cmd.exe quebra em quebras de linha
    assert not any(a.startswith("--append-system-prompt=") for a in argv) and not any("\n" in a for a in argv)
    assert role_file.read_text(encoding="utf-8") == prompts.orchestrator_role("pt-BR", str(tmp_path), addendum=True)
    assert "--disallowedTools=Agent,Task,Workflow" in argv
    assert {"PreToolUse", "PostToolUse"} <= set(cfg["hooks"])

    for role in ("executor", "session"):
        argv, cfg = build(role)
        base = {"SessionStart", "UserPromptSubmit", "Stop", "Notification"}
        if role == "executor":
            assert set(cfg["hooks"]) == base | {"PermissionRequest"}
        else:  # sessão avulsa também avisa AskUserQuestion/ExitPlanMode (hooks com matcher)
            assert set(cfg["hooks"]) == base | {"PreToolUse", "PostToolUse"}
            assert all(e["matcher"] == "AskUserQuestion|ExitPlanMode"
                       for ev in ("PreToolUse", "PostToolUse") for e in cfg["hooks"][ev])
        assert all("matcher" not in entry for ev, entries in cfg["hooks"].items()
                   if ev not in ("PreToolUse", "PostToolUse") for entry in entries)
        assert not any(a.startswith(("--append-system-prompt", "--disallowedTools")) for a in argv)


def test_posix_multiline_prompt_goes_in_argv_without_add_dir(tmp_path, fake_claude_on_path):
    settings = from_dict(_settings_dict())
    ctx = launch.LaunchContext(
        agent_id="ag_2", workspace_id="ws_1", role="executor", model="sonnet", cwd=str(tmp_path),
        session_dir=tmp_path / "s2", base_url="http://x", token="t", permission_mode="acceptEdits",
        prompt="linha 1\nlinha \"2\" & mais",
    )
    spec = launch.build_launch(settings.provider("claude"), ctx)
    assert spec.prompt_in_argv
    assert spec.argv[-1] == ctx.prompt
    assert not any(a.startswith("--add-dir") for a in spec.argv)
    assert not (tmp_path / "s2" / "task.md").exists()
    assert spec.argv[spec.argv.index("--permission-mode") + 1] == "acceptEdits"


def test_claude_with_cmd_shim_uses_append_system_prompt_file(tmp_path, monkeypatch):
    monkeypatch.setattr(launch, "resolve_command", lambda _: "/bin/claude.cmd")
    provider = from_dict(_settings_dict()).provider("claude")
    ctx = launch.LaunchContext(
        agent_id="ag_cmd", workspace_id="ws_1", role="executor", model="sonnet", cwd=str(tmp_path),
        session_dir=tmp_path / "scmd", base_url="http://x", token="t", permission_mode="default",
        prompt="linha 1\nlinha 2",
    )
    spec = launch.build_launch(provider, ctx)
    assert spec.prompt_in_argv
    task_file = ctx.session_dir / "task.md"
    assert f"--append-system-prompt-file={task_file}" in spec.argv
    assert spec.argv[-1] == launch.CLAUDE_SYSTEM_PROMPT_INSTRUCTION
    assert task_file.read_text(encoding="utf-8") == ctx.prompt
    assert not any(a.startswith("--add-dir") for a in spec.argv)


def test_generic_with_cmd_shim_pastes_prompt(tmp_path, monkeypatch):
    monkeypatch.setattr(launch, "resolve_command", lambda _: "/bin/agy.cmd")
    provider = from_dict(_settings_dict()).provider("agy")
    ctx = launch.LaunchContext(
        agent_id="ag_gen", workspace_id="ws_1", role="executor", model="gemini-3.8-flash-medium",
        cwd=str(tmp_path), session_dir=tmp_path / "sgen", base_url="http://x", token="t",
        permission_mode="default", prompt="linha 1\nlinha 2",
    )
    spec = launch.build_launch(provider, ctx)
    assert not spec.prompt_in_argv
    assert not any(a.startswith("--add-dir") for a in spec.argv)
    assert not (ctx.session_dir / "task.md").exists()
    assert spec.prompt_echo == ctx.prompt


def test_agy_multiline_prompt_goes_in_argv_on_posix(tmp_path, fake_claude_on_path):
    data = _settings_dict()
    data["providers"][1]["command"] = fake_claude_on_path
    settings = from_dict(data)
    ctx = launch.LaunchContext(
        agent_id="ag_3", workspace_id="ws_1", role="executor", model="gemini-3.8-flash-medium",
        cwd=str(tmp_path), session_dir=tmp_path / "s3", base_url="http://x", token="t",
        permission_mode="acceptEdits", prompt="pesquise\ncom várias linhas",
    )
    spec = launch.build_launch(settings.provider("agy"), ctx)
    assert spec.prompt_in_argv
    argv = spec.argv
    assert not any(a.startswith("--add-dir") for a in argv)
    assert argv[argv.index("--model") + 1] == "gemini-3.8-flash-medium"
    assert argv[argv.index("-i") + 1] == ctx.prompt
    assert not (tmp_path / "s3" / "task.md").exists()


def test_agy_orchestrator_gets_session_env_and_short_waits(tmp_path, fake_claude_on_path):
    data = _settings_dict()
    agy = Path(fake_claude_on_path).with_name("agy.exe" if sys.platform == "win32" else "agy")
    agy.write_bytes(b"")
    agy.chmod(0o755)
    data["providers"][1]["command"] = str(agy)
    settings = from_dict(data)
    ctx = launch.LaunchContext(
        agent_id="ag_o", workspace_id="ws_9", role="orchestrator", model="gemini-3.1-pro-high",
        cwd=str(tmp_path), session_dir=tmp_path / "so", base_url="http://127.0.0.1:9", token="tok",
        permission_mode="acceptEdits",
    )
    spec = launch.build_launch(settings.provider("agy"), ctx)
    # O agy repassa o ambiente ao servidor MCP: é daqui que o auxiliar tira a sessão.
    assert spec.env["GEPPETTO_WORKSPACE_ID"] == "ws_9" and spec.env["GEPPETTO_AGENT_ID"] == "ag_o"
    assert spec.env["GEPPETTO_ROLE"] == "orchestrator"
    assert spec.env["GEPPETTO_WAIT_MAX"] == str(launch.AGY_WAIT_MAX_SECONDS)
    assert not (tmp_path / "so" / "mcp.json").exists()


def test_agy_mcp_registration_is_idempotent(monkeypatch):
    from geppetto_app import agy

    calls = []

    def fake_run(argv, **_kw):
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, "Added", "")

    monkeypatch.setattr(agy.subprocess, "run", fake_run)
    monkeypatch.setattr(agy, "_registered", set())
    helper_argv = [sys.executable, "-m", "geppetto_app.helper"]
    agy.register_mcp("C:/bin/agy.exe", helper_argv, {"PYTHONPATH": "C:/repo"})
    agy.register_mcp("C:/bin/agy.exe", helper_argv, {"PYTHONPATH": "C:/repo"})
    assert calls == [["C:/bin/agy.exe", "mcp", "add", "--env", "PYTHONPATH=C:/repo", "geppetto", "--",
                      *helper_argv, "mcp"]]

    monkeypatch.setattr(agy.subprocess, "run",
                        lambda argv, **_kw: subprocess.CompletedProcess(argv, 1, "", "boom"))
    with pytest.raises(RuntimeError, match="boom"):
        agy.register_mcp("C:/bin/agy.exe", ["outro-helper.exe"], {})


def test_global_mcp_entry_only_exposes_tools_to_the_orchestrator(monkeypatch):
    seen = {}

    def fake_handle(workspace_id, msg, exposed=True):
        seen.update(workspace_id=workspace_id, exposed=exposed)

    monkeypatch.setattr(helper, "handle_message", fake_handle)
    monkeypatch.setattr(helper.sys, "stdin", type("S", (), {"buffer": [b'{"id":1,"method":"ping"}\n']})())
    base = {"GEPPETTO_URL": "http://x", "GEPPETTO_WORKSPACE_ID": "ws_7"}
    for role, expected in (("orchestrator", True), ("executor", False)):
        for key, value in {**base, "GEPPETTO_ROLE": role}.items():
            monkeypatch.setenv(key, value)
        helper.run_mcp()
        assert seen == {"workspace_id": "ws_7", "exposed": expected}
    monkeypatch.delenv("GEPPETTO_URL")  # agy aberto fora do app
    monkeypatch.setenv("GEPPETTO_ROLE", "orchestrator")
    helper.run_mcp()
    assert seen["exposed"] is False

    monkeypatch.undo()
    tools = helper.handle_message("ws", {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, exposed=False)
    assert tools["result"]["tools"] == []
    init = helper.handle_message("ws", {"jsonrpc": "2.0", "id": 1, "method": "initialize"}, exposed=False)
    assert "instructions" not in init["result"]
    call = helper.handle_message("ws", {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                                        "params": {"name": "spawn_agents"}}, exposed=False)
    assert call["result"]["isError"]


async def test_mcp_bridge_rejects_calls_from_executors(tmp_path, fake_claude_on_path):
    from geppetto_app.server import create_app

    mgr = await _manager(tmp_path)
    ws = await mgr.create_workspace("w", str(tmp_path), None)
    executor = await mgr.spawn(ws.id, "sonnet", "tarefa")
    transport = httpx.ASGITransport(app=create_app(mgr, restore=False))
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1",
                                 headers={"Authorization": "Bearer t"}) as http:
        url = f"/mcp/{ws.id}/executors"
        orch = {"Authorization": f"Bearer {mgr.issue_agent_token(ws.orchestrator_id)}"}
        exe = {"Authorization": f"Bearer {mgr.issue_agent_token(executor.id)}"}
        assert (await http.get(url, headers=orch)).status_code == 200
        assert (await http.get(url)).status_code == 401  # o token da UI não abre a ponte
        denied = await http.post(f"/mcp/{ws.id}/spawn", headers={**exe, "X-Geppetto-Agent": ws.orchestrator_id},
                                 json={"agents": [{"executor": "sonnet", "prompt": "x"}]})
        assert denied.status_code == 403
    await mgr.shutdown()


# ---------------------------------------------------------------------------------- manager
@pytest.mark.parametrize("session_id,resume_args,expected_prompt", [
    (None, [], True), ("previous", [], True), ("previous", ["--resume", "{session_id}"], False),
])
async def test_reopened_orchestrator_restores_briefing_without_real_resume(
    tmp_path, session_id, resume_args, expected_prompt, monkeypatch,
):
    from geppetto_app.manager import Agent, Workspace

    store = SettingsStore(tmp_path/"app.json")
    data = _settings_dict()
    data["providers"][0].update(adapter="generic", resume_args=resume_args,
                                 mcp_args=["--mcp-config", "{mcp_config}"])
    store.save(data)
    mgr = Manager(store, base_url="http://localhost", token="t", state_path=tmp_path/"ws.json")
    ws = Workspace(id="w", name="w", cwd=str(tmp_path), orchestrator_profile="opus")
    mgr.workspaces[ws.id] = ws
    agent = Agent(id="a", workspace_id=ws.id, role="orchestrator", profile_id="opus",
                  provider_id="claude", adapter="generic", model="default", title="a", cwd=str(tmp_path),
                  session_id=session_id)
    mgr.agents[agent.id] = agent
    seen = []
    async def launch_again(agent, send_prompt=True):
        seen.append(send_prompt)
    monkeypatch.setattr(mgr, "_launch", launch_again)
    await mgr.reopen(agent.id)
    assert seen == [expected_prompt]
    assert bool(agent.resume_session_id) is (not expected_prompt)


async def test_dependencies_inject_results_and_run_after(tmp_path, fake_claude_on_path):
    mgr = await _manager(tmp_path)
    ws = await mgr.create_workspace("w", str(tmp_path))
    a = await mgr.spawn(ws.id, "sonnet", "TAREFA:a")
    b = await mgr.spawn(ws.id, "sonnet", "TAREFA:b", depends_on=[a.id])
    assert a.status == "running" and b.status == "waiting"

    await mgr.on_hook(a.id, "Stop", {"last_assistant_message": "resultado de A"})
    assert a.status == "idle" and a.result == "resultado de A"
    assert b.status == "running"
    prompt_arg = FakeTerminal.instances[-1].argv[-1]
    assert "resultado de A" in prompt_arg
    assert "\n" in prompt_arg  # prompt de várias linhas intacto no argv
    assert not (tmp_path / "sessions" / b.id / "task.md").exists()
    await mgr.shutdown()


async def test_failure_blocks_dependents_in_cascade(tmp_path, fake_claude_on_path):
    mgr = await _manager(tmp_path)
    ws = await mgr.create_workspace("w", str(tmp_path))
    a = await mgr.spawn(ws.id, "sonnet", "a")
    b = await mgr.spawn(ws.id, "sonnet", "b", depends_on=[a.id])
    c = await mgr.spawn(ws.id, "sonnet", "c", depends_on=[b.id])
    await mgr._on_exit(a.id, 3)
    assert a.status == "failed"
    assert b.status == "blocked" and c.status == "blocked"
    await mgr.shutdown()


async def test_parallel_limit_queues_extra_agents(tmp_path, fake_claude_on_path):
    mgr = await _manager(tmp_path, max_parallel=2)
    ws = await mgr.create_workspace("w", str(tmp_path))
    agents = [await mgr.spawn(ws.id, "sonnet", f"t{i}") for i in range(3)]
    assert [x.status for x in agents] == ["running", "running", "queued"]
    await mgr.on_hook(agents[0].id, "Stop", {"last_assistant_message": "ok"})
    assert agents[2].status == "running"
    await mgr.shutdown()


async def test_wait_returns_on_stop_and_times_out(tmp_path, fake_claude_on_path):
    mgr = await _manager(tmp_path)
    ws = await mgr.create_workspace("w", str(tmp_path))
    a = await mgr.spawn(ws.id, "sonnet", "a")
    res = await mgr.wait([a.id], timeout=0.05)
    assert res["timed_out"]

    async def finish():
        await asyncio.sleep(0.05)
        await mgr.on_hook(a.id, "Stop", {"last_assistant_message": "pronto"})

    asyncio.create_task(finish())
    res = await mgr.wait([a.id], timeout=5)
    assert not res["timed_out"] and res["agents"][0]["result"] == "pronto"
    await mgr.shutdown()


async def test_wait_returns_early_when_an_agent_needs_the_user(tmp_path, fake_claude_on_path):
    mgr = await _manager(tmp_path)
    ws = await mgr.create_workspace("w", str(tmp_path))
    a = await mgr.spawn(ws.id, "sonnet", "a")
    b = await mgr.spawn(ws.id, "sonnet", "b")

    async def ask():
        await asyncio.sleep(0.05)
        await mgr.on_hook(b.id, "Notification", {"notification_type": "elicitation_dialog", "message": "Do you want to proceed?"})

    asyncio.create_task(ask())
    started = time.time()
    res = await mgr.wait([a.id, b.id], timeout=5)  # mode all: não espera o timeout
    assert not res["timed_out"] and time.time() - started < 4
    assert [x["needs_user"] for x in res["agents"]] == [False, True]
    assert a.status == b.status == "running"
    res = await mgr.wait([a.id, b.id], timeout=5, mode="any")
    assert not res["timed_out"] and res["agents"][1]["needs_user"]
    mgr.write_input(b.id, "1\r")  # o usuário respondeu no painel
    assert (await mgr.wait([a.id, b.id], timeout=0.05))["timed_out"]
    await mgr.shutdown()


async def test_hooks_answer_the_claude_orchestrator_and_nobody_else(tmp_path, fake_claude_on_path):
    from geppetto_app.server import create_app

    mgr = await _manager(tmp_path)
    ws = await mgr.create_workspace("w", str(tmp_path))
    orch = mgr.agents[ws.orchestrator_id]
    ex = await mgr.spawn(ws.id, "sonnet", "x")
    transport = httpx.ASGITransport(app=create_app(mgr, restore=False))
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1",
                                 headers={"Authorization": "Bearer t"}) as http:
        async def hook(agent_id, event, payload=None, **kw):
            token = mgr.issue_agent_token(agent_id) if agent_id in mgr.agents else mgr.issue_agent_token(ex.id)
            return (await http.post(f"/hook/{agent_id}/{event}", json=payload,
                                    headers={"Authorization": f"Bearer {token}"}, **kw)).json()

        def deny(path):
            return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                           "permissionDecisionReason": prompts.DENY_EDIT.format(path=path)}}

        assert await hook(orch.id, "UserPromptSubmit", {"prompt": "crie X"}) == {"hookSpecificOutput": {
            "hookEventName": "UserPromptSubmit", "additionalContext": prompts.REMINDER_ON_PROMPT}}
        assert orch.status == "running"  # o efeito de status continua

        orch.attention, orch.attention_tail = True, "doyouwantto"
        assert await hook(orch.id, "PostToolUse", {"tool_name": "AskUserQuestion"}) == {"hookSpecificOutput": {
            "hookEventName": "PostToolUse", "additionalContext": prompts.REMINDER_AFTER_ANSWER}}
        assert not orch.attention and orch.attention_tail == "" and orch.status == "running"

        inside = str(tmp_path / "src" / "app.py")
        assert await hook(orch.id, "PreToolUse", {"tool_name": "Edit", "tool_input": {"file_path": inside}}) == deny(inside)
        relative = {"tool_name": "Write", "cwd": str(tmp_path), "tool_input": {"file_path": "docs/x.md"}}
        assert await hook(orch.id, "PreToolUse", relative) == deny("docs/x.md")
        notebook = {"tool_name": "NotebookEdit", "tool_input": {"notebook_path": "n.ipynb"}}  # contra agent.cwd
        assert await hook(orch.id, "PreToolUse", notebook) == deny("n.ipynb")
        if sys.platform == "win32":  # sem diferenciar maiúsculas
            assert await hook(orch.id, "PreToolUse", {"tool_input": {"file_path": inside.upper()}}) == deny(inside.upper())
        for outside in (str(tmp_path.parent / "plans" / "plano.md"), str(tmp_path) + "-irmao/a.py"):
            assert await hook(orch.id, "PreToolUse", {"tool_name": "Write", "tool_input": {"file_path": outside}}) == {}
        assert orch.status == "running"  # Pre/PostToolUse não mudam o status

        assert await hook(ex.id, "UserPromptSubmit", {}) == {}  # executores: comportamento de sempre
        assert await hook(ex.id, "PreToolUse", {"tool_input": {"file_path": inside}}) == {}
        assert await hook(orch.id, "UserPromptSubmit", content=b"isto nao e json") == {}
        ghost = await http.post("/hook/ag_removido/UserPromptSubmit", json={},
                                headers={"Authorization": f"Bearer {mgr.issue_agent_token(ex.id)}"})
        assert ghost.status_code == 403  # um token só fala pelo próprio agente
    await mgr.shutdown()


def _win_path(api: str, path: Path) -> str:
    import ctypes

    buf = ctypes.create_unicode_buffer(32768)
    return buf.value if getattr(ctypes.windll.kernel32, api)(str(path), buf, len(buf)) else str(path)


@pytest.mark.skipif(sys.platform != "win32", reason="nomes 8.3 e symlinks do Windows")
@pytest.mark.parametrize("alias", ["8.3", "symlink"])
def test_edit_block_compares_real_paths_not_text(tmp_path, alias):
    """cwd curto (GUILHE~1.FFE) ou por symlink e file_path longo: o mesmo diretório, a edição é negada."""
    from geppetto_app.manager import Agent, hook_reply

    project = tmp_path / "Projeto Com Nome Longo"
    (project / "src").mkdir(parents=True)
    real = _win_path("GetLongPathNameW", project)
    if alias == "8.3":
        other = _win_path("GetShortPathNameW", project)
        if other.lower() == real.lower():
            pytest.skip("volume sem nomes 8.3")
    else:
        other = str(tmp_path / "atalho")
        try:
            os.symlink(project, other, target_is_directory=True)
        except OSError:
            pytest.skip("sem privilégio para criar symlink")
    agent = Agent(id="o", workspace_id="w", role="orchestrator", profile_id="p", provider_id="claude",
                  adapter="claude", model="opus", title="o", cwd=other)

    def decision(path):
        return hook_reply(agent, "PreToolUse", {"tool_input": {"file_path": path}}).get("hookSpecificOutput", {})

    new_file = os.path.join(real, "src", "novo.py")  # ainda não existe: o Write vai criá-lo
    assert decision(new_file).get("permissionDecision") == "deny"
    agent.cwd = real  # o inverso: cwd longo, file_path pelo apelido
    assert decision(os.path.join(other, "src", "novo.py")).get("permissionDecision") == "deny"
    other_drive = "Y:" if real.upper().startswith("Z") else "Z:"
    assert decision(other_drive + r"\fora\a.py") == {}  # drive diferente: commonpath falha = fora


async def test_statusline_updates_usage_and_rate_limits(tmp_path, fake_claude_on_path):
    mgr = await _manager(tmp_path)
    ws = await mgr.create_workspace("w", str(tmp_path))
    orch = mgr.agents[ws.orchestrator_id]
    line = mgr.on_statusline(orch.id, {
        "model": {"display_name": "Opus"}, "cost": {"total_cost_usd": 1.5},
        "context_window": {"used_percentage": 33},
        "rate_limits": {"five_hour": {"used_percentage": 71.2}, "seven_day": {"used_percentage": 20}},
    })
    assert "ctx 33%" in line and "5h 71%" in line
    mgr.on_statusline(orch.id, {"cost": {"total_cost_usd": 2.0}})
    summary = mgr.usage_summary()
    assert summary["session_cost_usd"] == 2.0
    assert summary["today_cost_usd"] == pytest.approx(2.0)
    assert summary["rate_limits"]["five_hour"]["used_percentage"] == 71.2
    await mgr.shutdown()


async def test_generic_cli_prompt_is_pasted_and_idle_by_silence(tmp_path, fake_claude_on_path):
    mgr = await _manager(tmp_path)
    data = _settings_dict()
    data["providers"][1]["command"] = fake_claude_on_path
    data["providers"][1]["prompt_args"] = []  # CLI sem flag de prompt inicial: o app cola
    data["general"]["idle_seconds"] = 3
    mgr.store.save(data)
    ws = await mgr.create_workspace("w", str(tmp_path))
    g = await mgr.spawn(ws.id, "gemini", "pesquise X")
    term = FakeTerminal.instances[-1]
    mgr._on_output(g.id, "Gemini> ")
    await asyncio.sleep(3.0)
    assert term.written[0].startswith("\x1b[200~") and "pesquise X" in term.written[0]
    assert term.written[-1] == "\r" and g.status == "running"
    mgr._on_output(g.id, "\r\nresposta final do gemini\r\n")
    g.last_output_at -= 10
    await asyncio.sleep(1.2)
    assert g.status == "idle" and "resposta final do gemini" in g.result
    await mgr.shutdown()


@pytest.mark.parametrize("provider_id,placeholder", [
    ("cursor", "Plan, search, build anything"),
    ("codex", "Ask Codex to do anything"),
])
async def test_prompt_waits_for_input_and_sends_enter(tmp_path, provider_id, placeholder):
    import pyte
    from geppetto_app.manager import Agent

    mgr = await _manager(tmp_path)
    agent = Agent(id="probe", workspace_id="unused", role="executor", profile_id="probe",
                  provider_id=provider_id, adapter="generic", model="default", title="probe",
                  cwd=str(tmp_path), status="starting", prompt_pending=True)
    agent.screen = pyte.HistoryScreen(110, 30, history=100)
    agent.stream = pyte.Stream(agent.screen)
    agent.terminal = FakeTerminal([], str(tmp_path), {}, 30, 110, lambda _: None, lambda _: None)
    mgr.agents[agent.id] = agent
    pending = asyncio.create_task(mgr._paste_when_ready(agent, "tarefa"))
    try:
        mgr._on_output(agent.id, "Starting CLI...")
        agent.last_output_at -= 3
        await asyncio.sleep(0.3)
        assert not agent.terminal.written
        mgr._on_output(agent.id, "\r\nDo you trust this workspace?\r\n" + placeholder)
        agent.last_output_at -= 3
        await asyncio.sleep(0.3)
        assert not agent.terminal.written
        mgr.write_input(agent.id, "a")
        await asyncio.wait_for(pending, 4)
        assert agent.terminal.written[1:] == ["\x1b[200~tarefa\x1b[201~", "\r"]
        assert not agent.prompt_pending and agent.status == "running"
        await mgr.send(agent.id, "próxima")
        assert agent.terminal.written[-1] == "\r"
    finally:
        pending.cancel()
        await mgr.shutdown()


async def test_generic_nonzero_exit_is_failure_even_with_banner(tmp_path):
    import pyte
    from geppetto_app.manager import Agent

    mgr = await _manager(tmp_path)
    agent = Agent(id="probe", workspace_id="unused", role="executor", profile_id="probe",
                  provider_id="codex", adapter="generic", model="default", title="probe", cwd=str(tmp_path))
    agent.screen = pyte.HistoryScreen(110, 30, history=100)
    pyte.Stream(agent.screen).feed("OpenAI Codex\r\nError: daemon executable not found")
    mgr.agents[agent.id] = agent
    await mgr._on_exit(agent.id, 1)
    assert agent.status == "failed" and "código 1" in agent.error
    await mgr.shutdown()


def test_codex_no_daemon_is_used_only_when_supported(tmp_path, monkeypatch):
    from geppetto_app.settings import Provider

    monkeypatch.setattr(launch, "resolve_command", lambda _: "codex.exe")
    provider = Provider(id="codex", name="Codex", command="codex", adapter="generic")
    ctx = launch.LaunchContext(agent_id="a", workspace_id="w", role="executor", model="default",
                               cwd=str(tmp_path), session_dir=tmp_path, base_url="http://localhost", token="t",
                               permission_mode="default")
    for supported in (True, False):
        monkeypatch.setattr(launch, "_codex_supports_no_daemon", lambda _: supported)
        assert ("--no-daemon" in launch.build_launch(provider, ctx).argv) is supported


@pytest.mark.parametrize("provider_id,command", [("codex", "codex")])
def test_generic_clis_handle_large_prompt_without_task_file(tmp_path, monkeypatch, provider_id, command):
    from geppetto_app.settings import Provider

    monkeypatch.setattr(launch, "resolve_command", lambda _: command + ".exe")
    monkeypatch.setattr(launch, "_codex_supports_no_daemon", lambda _: True)
    provider = Provider(id=provider_id, name=provider_id, command=command, adapter="generic",
                        prompt_args=["{prompt}"])
    ctx = launch.LaunchContext(agent_id="a", workspace_id="w", role="executor", model="default",
                               cwd=str(tmp_path), session_dir=tmp_path/"session", base_url="http://localhost",
                               token="t", permission_mode="default", prompt="linha\n" * 20000)
    spec = launch.build_launch(provider, ctx)
    assert not spec.prompt_in_argv and "--add-dir" not in spec.argv
    assert not (ctx.session_dir / "task.md").exists()
    assert spec.prompt_echo == ctx.prompt


# ---------------------------------------------------------------------------------- MCP
def test_mcp_initialize_and_tools_list():
    init = helper.handle_message("ws", {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                                        "params": {"protocolVersion": "2025-06-18"}})
    assert init["result"]["protocolVersion"] == "2025-06-18"
    assert "spawn_agents" in init["result"]["instructions"]
    tools = helper.handle_message("ws", {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    names = {t["name"] for t in tools["result"]["tools"]}
    assert {"list_executors", "spawn_agents", "wait_agents", "send_to_agent", "stop_agent"} <= names
    assert helper.handle_message("ws", {"jsonrpc": "2.0", "method": "notifications/initialized"}) is None


# ---------------------------------------------------------------------------------- ponta a ponta
async def test_end_to_end_real_pty_hooks_statusline_and_mcp(tmp_path):
    """
    Orquestrador (CLI falso num PTY real: ConPTY no Windows, PTY POSIX no macOS/Linux) → servidor
    MCP real (stdio) → spawn de 2 subagentes encadeados → cada um num PTY real dispara
    SessionStart/Stop via hook http e statusLine pelo auxiliar → wait_agents devolve os resultados com a dependência injetada.
    """
    import uvicorn

    from geppetto_app.desktop import _free_port
    from geppetto_app.server import create_app

    port = _free_port()
    base = f"http://127.0.0.1:{port}"
    store = SettingsStore(tmp_path / "app.json")
    store.save(_settings_dict(command=sys.executable, args=[str(FAKE_CLAUDE)]))
    mgr = Manager(store, base_url=base, token="e2e", state_path=tmp_path / "ws.json")
    issued: dict[str, str] = {}  # token que o app entregou a cada CLI (só o teste o captura)
    real_issue = mgr.issue_agent_token

    def capture(agent_id):
        issued[agent_id] = real_issue(agent_id)
        return issued[agent_id]

    mgr.issue_agent_token = capture
    # tokens separados como no app: a UI usa "e2e-ui"; hooks, statusLine e MCP dos CLIs usam "e2e"
    server = uvicorn.Server(uvicorn.Config(create_app(mgr, restore=False, ui_token="e2e-ui"), host="127.0.0.1",
                                           port=port, log_level="warning"))
    serve = asyncio.create_task(server.serve())
    while not server.started:
        await asyncio.sleep(0.05)
    headers = {"Authorization": "Bearer e2e-ui"}
    try:
        async with httpx.AsyncClient(base_url=base, headers=headers, timeout=60) as http:
            assert (await http.get("/api/state", headers={"Authorization": "Bearer errado"})).status_code == 401
            assert (await http.get("/api/state", headers={"Authorization": "Bearer e2e"})).status_code == 401
            ws = (await http.post("/api/workspaces", json={"name": "e2e", "cwd": str(tmp_path)})).json()
            orch = mgr.agents[ws["orchestrator_id"]]

            deadline = time.time() + 30
            while (orch.status != "idle" or not orch.usage) and time.time() < deadline:
                await asyncio.sleep(0.1)
            assert orch.status == "idle", orch.error
            assert orch.usage.get("cost_usd") == 0.25  # statusLine → auxiliar → backend
            assert "fake-claude" in mgr.replay(orch.id)[0]  # saída real do PTY

            # sem GEPPETTO_* herdadas de uma sessão real; identidade do orquestrador como em launch.py
            mcp_env = {**{k: v for k, v in os.environ.items() if not k.startswith("GEPPETTO_")},
                       "GEPPETTO_URL": base, "GEPPETTO_TOKEN": issued[orch.id], "PYTHONPATH": str(ROOT),
                       "GEPPETTO_AGENT_ID": orch.id, "GEPPETTO_WORKSPACE_ID": ws["id"],
                       "GEPPETTO_ROLE": "orchestrator"}
            proc = await asyncio.create_subprocess_exec(
                sys.executable, "-m", "geppetto_app.helper", "mcp", ws["id"],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=mcp_env,
            )

            async def rpc(i, method, params=None):
                msg = {"jsonrpc": "2.0", "id": i, "method": method, "params": params or {}}
                proc.stdin.write((json.dumps(msg) + "\n").encode())
                await proc.stdin.drain()
                return json.loads(await asyncio.wait_for(proc.stdout.readline(), 90))

            await rpc(1, "initialize", {"protocolVersion": "2025-06-18"})
            spawn = await rpc(2, "tools/call", {"name": "spawn_agents", "arguments": {"agents": [
                {"executor": "sonnet", "ref": "a", "title": "A", "prompt": "TAREFA:alfa",
                 "task_type": "small_change", "reason": "mudança mecânica: o mais barato que serve"},
                {"executor": "sonnet", "ref": "b", "title": "B", "depends_on": ["a"],
                 "prompt": "Várias linhas\ncom \"aspas\"\nTAREFA:beta",
                 "task_type": "tests", "difficulty": "medium", "reason": "testes: forte em tests"},
                {"executor": "sonnet", "ref": "c", "title": "C", "prompt": "TAREFA:gama PEDIR:numpy",
                 "task_type": "small_change", "reason": "pede uma permissão que o app deve negar"},
            ]}})
            assert not spawn["result"]["isError"], spawn
            spawned = json.loads(spawn["result"]["content"][0]["text"])["agents"]
            assert [a["task_type"] for a in spawned] == ["small_change", "tests", "small_change"]
            ids = [a["agent_id"] for a in spawned]
            waited = await rpc(3, "tools/call", {"name": "wait_agents",
                                                 "arguments": {"agent_ids": ids, "timeout_seconds": 60}})
            result = json.loads(waited["result"]["content"][0]["text"])
            proc.stdin.close()
            await proc.wait()

            assert not result["timed_out"]
            by_title = {a["title"]: a for a in result["agents"]}
            assert by_title["A"]["status"] == "idle" and by_title["A"]["result"] == "FEITO:alfa deps=[]"
            assert by_title["B"]["result"] == "FEITO:beta deps=[alfa]"  # resultado de A injetado em B
            # PermissionRequest real (hook http) de um executor: negado sem diálogo, registrado e relatado,
            # e sem virar needs_user
            assert by_title["C"]["result"] == "FEITO:gama deps=[] perm=deny"
            assert by_title["C"]["needs_user"] is False and by_title["A"]["denied"] == []
            assert by_title["C"]["denied"] == [{"tool": "Bash", "detail": "pip install numpy"}]
            assert mgr.usage_summary()["rate_limits"]["five_hour"]["used_percentage"] == 40
    finally:
        server.should_exit = True
        await serve


# ---------------------------------------------------------------------------------- CLIs genéricos
def test_generic_answer_is_extracted_from_real_agy_screen():
    """Tela real do agy 1.2.9 (eco do prompt, leituras, raciocínios, comandos, resposta, rodapé)."""
    from geppetto_app.screen_text import extract_answer

    lines = (ROOT / "tests" / "fixtures" / "agy_screen.txt").read_text(encoding="utf-8").split("\n")
    echo = "Sua tarefa esta descrita no arquivo X - leia-o por inteiro e execute. Trabalhe no diretorio C:/x/real-repo."
    answer = extract_answer(lines, echo)
    assert answer.startswith("O arquivo calc.py foi lido e o arquivo NOTAS.md foi criado")
    assert "Thought" not in answer and "Read(" not in answer and "Accept-edits" not in answer


def test_attention_detects_prompts_drawn_with_cursor_moves():
    """A TUI do Claude posiciona cada palavra com CSI nG — não há espaço literal entre elas."""
    from geppetto_app.manager import ATTENTION_PHRASES, compact

    raw = "\r\x1b[1C\x1b[2BDo\x1b[5Gyou\x1b[9Gwant\x1b[14Gto\x1b[17Gproceed?\r\x1b[1B❯\x1b[4G1.\x1b[7GYes"
    assert any(p in compact(raw) for p in ATTENTION_PHRASES)
    assert any(p in compact("Requesting permission for:\n   git status\nRun this command?") for p in ATTENTION_PHRASES)
    assert not any(p in compact("compilando o projeto...") for p in ATTENTION_PHRASES)


async def test_generic_cli_waiting_on_user_is_not_done_by_silence(tmp_path, fake_claude_on_path):
    mgr = await _manager(tmp_path)
    data = _settings_dict()
    data["providers"][1]["command"] = fake_claude_on_path
    data["general"]["idle_seconds"] = 3
    mgr.store.save(data)
    ws = await mgr.create_workspace("w", str(tmp_path))
    g = await mgr.spawn(ws.id, "gemini", "pesquise X")
    assert g.status == "running"
    # pergunta de confiança da pasta: não é negada (negar fecharia o CLI), fica esperando o usuário
    mgr._on_output(g.id, "Do you trust the contents of this project?\r\n> Yes, I trust this folder")
    assert g.attention
    g.last_output_at -= 30
    await asyncio.sleep(1.3)
    assert g.status == "running"  # esperando o usuário, não concluído
    mgr.write_input(g.id, "\r")
    assert not g.attention
    await mgr.shutdown()


# ---------------------------------------------------------------------------------- negar e relatar
def _agent(role="executor", **kw):
    from geppetto_app.manager import Agent

    return Agent(id="ag_x", workspace_id="ws", role=role, profile_id="p", provider_id="claude",
                 adapter="claude", model="m", title="t", cwd="/p", **kw)


def test_claude_settings_register_permission_request_only_for_executors():
    def settings(role):
        ctx = launch.LaunchContext(agent_id="ag_x", workspace_id="ws", role=role, model="m", cwd="/p",
                                   session_dir=Path("/s"), base_url="http://x", token="t", permission_mode="default")
        return launch.claude_settings(ctx)["hooks"]

    entry = settings("executor")["PermissionRequest"][0]
    assert "matcher" not in entry and entry["hooks"][0]["type"] == "http"
    assert entry["hooks"][0]["url"] == "http://x/hook/ag_x/PermissionRequest"
    assert set(settings("orchestrator")) == {"SessionStart", "UserPromptSubmit", "Stop", "Notification", "PreToolUse", "PostToolUse"}
    assert "Notification" in settings("executor") and "Notification" in settings("session")
    assert "PermissionRequest" not in settings("session")


def test_hook_reply_denies_permission_request_in_official_format_for_executors_only():
    from geppetto_app.manager import hook_reply

    reply = hook_reply(_agent(), "PermissionRequest", {"tool_name": "Bash", "tool_input": {"command": "pip install x"}})
    assert reply == {"hookSpecificOutput": {
        "hookEventName": "PermissionRequest",
        "decision": {"behavior": "deny", "message": prompts.DENY_PERMISSION},
    }}
    assert "outro caminho" in prompts.DENY_PERMISSION and "não peça" in prompts.DENY_PERMISSION.lower()
    assert "resumo final" in prompts.DENY_PERMISSION
    assert hook_reply(_agent("orchestrator"), "PermissionRequest", {}) == {}
    assert hook_reply(_agent("session"), "PermissionRequest", {}) == {}


async def test_permission_request_hook_denies_and_records_without_needing_the_user(tmp_path):
    mgr = await _manager(tmp_path)
    ws = await mgr.create_workspace("w", str(tmp_path))
    a = await mgr.spawn(ws.id, "sonnet", "faça X")
    long_cmd = "pip install " + "x" * 400
    reply = await mgr.on_hook(a.id, "PermissionRequest", {"tool_name": "Bash", "tool_input": {"command": long_cmd}})
    assert reply["hookSpecificOutput"]["decision"]["behavior"] == "deny"
    assert [(d["tool"], d["source"]) for d in a.denied] == [("Bash", "hook")]
    assert a.denied[0]["detail"] == long_cmd[:200]  # truncado
    await mgr.on_hook(a.id, "PermissionRequest", {"tool_name": "Write", "tool_input": {"file_path": "/etc/x"}})
    assert a.denied[1]["tool"] == "Write" and a.denied[1]["detail"] == "/etc/x"
    assert not a.attention and a.status == "running"
    # o orquestrador não é afetado (nem recebe resposta nem registra)
    orch = mgr.agents[ws.orchestrator_id]
    assert await mgr.on_hook(orch.id, "PermissionRequest", {"tool_name": "Bash", "tool_input": {}}) == {}
    assert orch.denied == []
    await mgr.shutdown()


async def _generic_executor(tmp_path, monkeypatch, fake_claude_on_path, deny_keys=None):
    from geppetto_app import manager

    monkeypatch.setattr(manager, "ATTENTION_SETTLE", 0.05)
    mgr = await _manager(tmp_path)
    data = _settings_dict()
    data["providers"][1]["command"] = fake_claude_on_path
    if deny_keys is not None:
        data["providers"][1]["deny_keys"] = deny_keys
    mgr.store.save(data)
    ws = await mgr.create_workspace("w", str(tmp_path))
    g = await mgr.spawn(ws.id, "gemini", "pesquise X")
    assert g.status == "running"
    return mgr, g


PERMISSION_SCREEN = "\r\nRequesting permission for:\r\n   uname -a\r\nRun this command?\r\n> 1. Yes, run command\r\n  4. No, cancel\r\nesc to cancel"


@pytest.mark.parametrize("deny_keys,sent", [(None, "\x1b"), ("\x1b[B\r", "\x1b[B\r")])
async def test_generic_executor_permission_screen_is_denied_with_the_cli_key(
        tmp_path, monkeypatch, fake_claude_on_path, deny_keys, sent):
    mgr, g = await _generic_executor(tmp_path, monkeypatch, fake_claude_on_path, deny_keys)
    term = FakeTerminal.instances[-1]
    before = len(term.written)
    mgr._on_output(g.id, PERMISSION_SCREEN)
    assert not g.attention  # negar não é needs_user, nem por um instante
    await asyncio.sleep(1.2)
    assert term.written[before:] == [sent, "\x1b[200~" + prompts.DENIED_NOTE + "\x1b[201~", "\r"]
    assert not g.attention and g.status == "running" and not g.denial_pending
    assert len(g.denied) == 1 and g.denied[0]["source"] == "screen"
    assert "Requesting permission for:" in g.denied[0]["detail"] and "uname -a" in g.denied[0]["detail"]
    await mgr.shutdown()


async def test_generic_executor_prose_that_looks_like_a_question_is_not_denied(tmp_path, monkeypatch, fake_claude_on_path):
    from geppetto_app import manager

    mgr, g = await _generic_executor(tmp_path, monkeypatch, fake_claude_on_path)
    monkeypatch.setattr(manager, "ATTENTION_MAX_WAIT", 0.4)
    term = FakeTerminal.instances[-1]
    before = len(term.written)
    mgr._on_output(g.id, "\r\nVocê quer que eu continue? Do you want to proceed? ")
    for _ in range(25):  # o modelo continua escrevendo (intervalo < ATTENTION_SETTLE): não é um diálogo parado
        await asyncio.sleep(0.02)
        mgr._on_output(g.id, "mais texto ")
    await asyncio.sleep(0.5)
    assert term.written[before:] == [] and g.denied == [] and not g.denial_pending
    await mgr.shutdown()


async def test_folder_trust_question_is_not_denied_and_exposes_the_question(tmp_path, monkeypatch, fake_claude_on_path):

    mgr, g = await _generic_executor(tmp_path, monkeypatch, fake_claude_on_path)
    term = FakeTerminal.instances[-1]
    before = len(term.written)
    mgr._on_output(g.id, "Accessing workspace:\r\n/p/wt\r\nDo you trust the contents of this project?\r\n"
                         "> Yes, I trust this folder\r\n  No, exit\r\n")
    assert g.attention
    await asyncio.sleep(0.4)
    assert term.written[before:] == [] and g.denied == []  # negar mataria o agente
    assert "Do you trust the contents of this project?" in g.question and "No, exit" in g.question
    brief = g.brief()
    assert brief["needs_user"] is True and brief["question"] == g.question
    assert g.public()["question"] == g.question
    # Claude não mantém tela: a pergunta vem do fim do scrollback
    ws = next(iter(mgr.workspaces.values()))
    c = await mgr.spawn(ws.id, "sonnet", "faça Y")
    mgr._on_output(c.id, "\x1b[2J\x1b[HQuick safety check: Is this a project you trust?\r\n"
                         "\x1b[3;1H\x1b[1m❯ No, exit\x1b[0m\r\n  Yes, I trust this folder\r\n")
    await asyncio.sleep(0.4)
    assert c.attention and "Yes, I trust this folder" in c.question and "Quick safety check" in c.question
    mgr.write_input(c.id, "\r")
    assert c.brief()["question"] == "" and not c.brief()["needs_user"]
    await mgr.shutdown()


async def test_wait_does_not_return_because_of_a_denial(tmp_path, monkeypatch, fake_claude_on_path):
    mgr, g = await _generic_executor(tmp_path, monkeypatch, fake_claude_on_path)
    ws = next(iter(mgr.workspaces.values()))
    c = await mgr.spawn(ws.id, "sonnet", "faça Y")
    waiting = asyncio.create_task(mgr.wait([g.id, c.id], timeout=1.5, mode="any"))
    await asyncio.sleep(0.1)
    mgr._on_output(g.id, PERMISSION_SCREEN)
    await mgr.on_hook(c.id, "PermissionRequest", {"tool_name": "Bash", "tool_input": {"command": "ls /"}})
    result = await waiting
    assert result["timed_out"] is True
    briefs = {b["agent_id"]: b for b in result["agents"]}
    assert not briefs[g.id]["needs_user"] and not briefs[c.id]["needs_user"]
    assert len(briefs[g.id]["denied"]) == 1 and briefs[c.id]["denied"] == [{"tool": "Bash", "detail": "ls /"}]
    await mgr.shutdown()


async def test_denied_is_public_and_persisted_but_question_is_not(tmp_path):
    from geppetto_app.manager import Agent

    mgr = await _manager(tmp_path)
    ws = await mgr.create_workspace("w", str(tmp_path))
    a = await mgr.spawn(ws.id, "sonnet", "faça X")
    await mgr.on_hook(a.id, "PermissionRequest", {"tool_name": "Bash", "tool_input": {"command": "rm -rf /x"}})
    a.question = "algo"
    assert a.public()["denied"][0]["detail"] == "rm -rf /x" and a.public()["question"] == ""  # sem attention
    a.attention = True
    assert a.public()["question"] == "algo"
    saved = json.loads((tmp_path / "ws.json").read_text(encoding="utf-8"))
    record = next(x for x in saved["agents"] if x["id"] == a.id)
    assert record["denied"][0]["tool"] == "Bash" and "question" not in record and "attention" not in record
    assert Agent.from_record(record).denied == a.denied
    await mgr.shutdown()


async def test_executor_prompt_names_the_scratch_folder_and_the_deny_rule(tmp_path):
    from geppetto_app.paths import sessions_dir

    mgr = await _manager(tmp_path)
    ws = await mgr.create_workspace("w", str(tmp_path))
    a = await mgr.spawn(ws.id, "sonnet", "faça X")
    prompt = mgr._compose_prompt(a)
    assert prompt.startswith("Você é um agente do Geppetto, numa sessão nova.")
    assert f".geppetto/tmp/{a.id}" in prompt
    assert str(sessions_dir()) not in prompt
    assert "NEGADO automaticamente" in prompt and "Não peça permissão nem instruções ao usuário" in prompt
    assert "pasta do projeto" in prompt and "pasta de rascunho" in prompt
    assert "liste no resumo final o que precisou" in prompt
    # Precedência sobre regras globais de orquestração/build em CLAUDE.md/GEMINI.md/AGENTS.md
    assert "um agente de uma subtarefa específica" in prompt
    assert "CLAUDE.md" in prompt and "GEMINI.md" in prompt and "AGENTS.md" in prompt
    # Bloqueio nominal de perguntas/plan mode, watchers e exigência de não-regressão
    for forbidden in ("AskUserQuestion", "ask_question", "ExitPlanMode", "--watch", "tail -f", "--no-pager"):
        assert forbidden in prompt
    assert "não-regressão" in prompt
    # Resumo final estruturado em 4 tópicos
    for topic in ("1) Alterado", "2) Contratos/decisões", "3) Verificações", "4) Negados/pendências"):
        assert topic in prompt
    assert "git status" not in prompt  # sem branch/worktree: sem instruções de commit isolado

    # Com branch (worktree isolate: true): exige git status, exclusão de .geppetto/ e hash do commit
    a.branch = "geppetto/w/ag_1"
    wt_prompt = mgr._compose_prompt(a)
    assert "git status" in wt_prompt and "nunca inclua `.geppetto/`" in wt_prompt and "hash do commit" in wt_prompt
    await mgr.shutdown()


def _launch_ctx(tmp_path, role, prompt=None):
    return launch.LaunchContext(
        agent_id="ag_s", workspace_id="ws", role=role, model="sonnet", cwd=str(tmp_path / "proj"),
        session_dir=tmp_path / "sess" / role, base_url="http://x", token="t", permission_mode="acceptEdits",
        prompt=prompt,
    )


@pytest.mark.parametrize("prompt", ["tarefa curta", "tarefa\ncom várias linhas"])
def test_session_dir_is_never_added_with_add_dir(tmp_path, monkeypatch, prompt):
    monkeypatch.setattr(launch, "resolve_command", lambda c: "/usr/bin/" + c)
    provider = from_dict(_settings_dict()).provider("claude")
    for role in ("executor", "orchestrator", "session"):
        ctx = _launch_ctx(tmp_path, role, prompt if role == "executor" else None)
        argv = launch.build_launch(provider, ctx).argv
        flag = f"--add-dir={ctx.session_dir}"
        assert flag not in argv, (role, argv)


@pytest.mark.parametrize("prompt", ["tarefa curta", "tarefa\ncom várias linhas"])
def test_agy_executor_gets_session_trust_and_no_session_add_dir(tmp_path, monkeypatch, prompt):
    monkeypatch.setattr(launch, "resolve_command", lambda c: "/usr/bin/" + c)
    provider = from_dict(_settings_dict()).provider("agy")
    ctx = _launch_ctx(tmp_path, "executor", prompt)
    argv = launch.build_launch(provider, ctx).argv
    assert not any(a.startswith("--add-dir") for a in argv)
    settings_file = argv[argv.index("--settings") + 1]
    assert json.loads(Path(settings_file).read_text(encoding="utf-8")) == {"trustedWorkspaces": [ctx.cwd]}
    # quem não é executor não recebe pasta extra nem confiança
    orch = launch.build_launch(provider, _launch_ctx(tmp_path, "session")).argv
    assert "--add-dir" not in orch and "--settings" not in orch


def test_generic_executor_without_dir_args_still_gets_its_prompt_in_argv(tmp_path, monkeypatch):
    monkeypatch.setattr(launch, "resolve_command", lambda c: "/usr/bin/" + c)
    data = _settings_dict()
    data["providers"][1].update(command="outro-cli", dir_args=[])
    provider = from_dict(data).provider("agy")
    spec = launch.build_launch(provider, _launch_ctx(tmp_path, "executor", "tarefa curta"))
    assert spec.prompt_in_argv and "tarefa curta" in spec.argv and "--add-dir" not in spec.argv


def test_deny_keys_is_persisted_and_loaded(tmp_path):
    from geppetto_app.settings import PRESETS

    agy_preset = next(p for p in PRESETS if p.id == "agy")
    assert agy_preset.deny_keys == "\x1b" and all(p.deny_keys == "" for p in PRESETS if p.id != "agy")
    data = _settings_dict()
    data["providers"][1]["deny_keys"] = "\x1b[B\r"
    store = SettingsStore(tmp_path / "keys.json")
    store.save(data)
    assert json.loads((tmp_path / "keys.json").read_text(encoding="utf-8"))["providers"][1]["deny_keys"] == "\x1b[B\r"
    assert SettingsStore(tmp_path / "keys.json").get().provider("agy").deny_keys == "\x1b[B\r"
    legacy = _settings_dict()
    for prov in legacy["providers"]:
        prov.pop("deny_keys", None)  # app.json antigo: vazio = Esc
    assert from_dict(legacy).provider("agy").deny_keys == ""


def test_orchestrator_texts_never_send_the_user_to_another_pane():
    for text in (prompts.ORCHESTRATOR_ROLE, prompts.INSTRUCTIONS):
        assert "`question`" in text and "`denied`" in text and "needs_user" in text
        assert "avise o usuário" not in text
    assert "nunca peça ao usuário para ir a outro painel" in prompts.ORCHESTRATOR_ROLE
    assert "nunca mande o usuário a outro painel" in prompts.INSTRUCTIONS
    assert "/tmp" in prompts.ORCHESTRATOR_ROLE and "/tmp" in prompts.INSTRUCTIONS
    assert len(prompts.INSTRUCTIONS) <= 4000


# ---------------------------------------------------------------------------------- ambiente real
def test_old_app_json_is_upgraded_with_current_presets(tmp_path):
    """app.json gravado pela 1ª versão (sem dir_args): o agy ganha -i/--add-dir e modelos reais."""
    old = claude_agy_fixture().to_dict()
    for prov in old["providers"]:  # como a 1ª versão gravava (sem "version"; dir_args vazio)
        prov["dir_args"], prov["prompt_args"], prov["args"] = [], [], []
    old["providers"][1]["models"] = ["gemini-3.8-pro", "gemini-3.8-flash-medium"]
    old["providers"][0]["models"] = ["opus", "meu-modelo"]  # edição do usuário: preservada
    path = tmp_path / "app.json"
    path.write_text(json.dumps(old), encoding="utf-8")

    settings = SettingsStore(path).get()
    agy = settings.provider("agy")
    assert agy.prompt_args == ["-i", "{prompt}"] and agy.dir_args == ["--add-dir", "{dir}"]
    assert "gemini-3.8-pro" not in agy.models
    assert settings.provider("claude").models == ["opus", "meu-modelo"]
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["version"] == SCHEMA_VERSION and saved["providers"][1]["dir_args"]  # regravado já migrado
    assert agy.auto_args == ["--dangerously-skip-permissions"] and agy.models_cmd == ["models"]
    agy.dir_args = []  # depois de migrado, um campo esvaziado pelo usuário continua vazio
    SettingsStore(path).save({**settings.to_dict(), "providers": [
        {**p, "dir_args": []} if p["id"] == "agy" else p for p in settings.to_dict()["providers"]]})
    assert SettingsStore(path).get().provider("agy").dir_args == []


@pytest.mark.skipif(sys.platform != "win32", reason="pywinpty")
def test_pty_terminal_forces_conpty_backend(monkeypatch):
    """`backend=0` viraria None no pywinpty (modo automático); a string força o ConPTY."""
    import winpty
    from winpty import Backend

    from geppetto_app.terminal import PtyTerminal

    captured = {}

    class FakeProc:
        pid = 1

        def read(self, _n):
            raise EOFError

        def isalive(self):
            return False

        def wait(self):
            return 0

        exitstatus = 0

    def fake_spawn(argv, **kwargs):
        captured.update(kwargs)
        return FakeProc()

    monkeypatch.setattr(winpty.PtyProcess, "spawn", staticmethod(fake_spawn))
    exited = []
    term = PtyTerminal(["x"], ".", {}, 24, 80, lambda _d: None, exited.append)
    term._thread.join(5)
    assert captured["backend"] and int(captured["backend"]) == Backend.ConPTY
    assert exited == [0]


@pytest.mark.skipif(sys.platform != "win32", reason="registro do Windows")
def test_cli_is_found_even_with_stale_inherited_path(tmp_path, monkeypatch):
    """App aberto antes da instalação de um CLI: o PATH herdado não o contém, o do registro sim."""
    import winreg

    from geppetto_app import terminal
    from geppetto_app.settings import resolve_command

    bin_dir = tmp_path / "instalado-depois"
    bin_dir.mkdir()
    (bin_dir / "cli-novo.exe").write_bytes(b"")
    real = terminal._registry_value

    def fake_registry(root, path, name):
        value = real(root, path, name)
        return value + ";" + str(bin_dir) if root == winreg.HKEY_CURRENT_USER else value

    monkeypatch.setattr(terminal, "_registry_value", fake_registry)
    monkeypatch.setenv("PATH", r"C:\Windows\system32")
    assert resolve_command("cli-novo").lower() == str(bin_dir / "cli-novo.exe").lower()
    assert str(bin_dir) in terminal.build_env({})["PATH"]  # e os agentes herdam o PATH novo


# ---------------------------------------------------------------------------------- detecção e modo automático
def test_models_are_parsed_from_cli_listing():
    agy_out = (
        "Fetching available models...\n"
        "gemini-3.8-flash-high\tGemini 3.8 Flash (High)\n"
        "claude-opus-4-6-thinking\tClaude Opus 4.6 (Thinking)\n"
    )
    assert parse_models(agy_out) == ["gemini-3.8-flash-high", "claude-opus-4-6-thinking"]
    cursor_out = "Available models\n\n- auto - Auto\n- gpt-5 - GPT-5 (current)\nsonnet-4.5 - Sonnet\n"
    assert parse_models(cursor_out) == ["gpt-5", "sonnet-4.5"]  # "auto" não tem cara de id versionado


def test_auto_mode_uses_each_cli_auto_args_and_names_the_session(tmp_path, fake_claude_on_path):
    data = _settings_dict()
    data["providers"][1]["command"] = fake_claude_on_path
    settings = from_dict(data)

    def ctx(role, auto):
        return launch.LaunchContext(
            agent_id="ag", workspace_id="ws", role=role, model="default", cwd=str(tmp_path),
            session_dir=tmp_path / f"s-{role}-{auto}", base_url="http://x", token="t",
            permission_mode="acceptEdits", auto_mode=auto, name="loja-2",
        )

    argv = launch.build_launch(settings.provider("claude"), ctx("executor", True)).argv
    assert argv[argv.index("--permission-mode") + 1] == "auto" and argv.count("--permission-mode") == 1
    assert argv[argv.index("--name") + 1] == "loja-2"
    orch = launch.build_launch(settings.provider("claude"), ctx("orchestrator", True)).argv
    assert orch[orch.index("--permission-mode") + 1] == "auto"  # o orquestrador também não pergunta
    agy_argv = launch.build_launch(settings.provider("agy"), ctx("executor", True)).argv
    assert "--dangerously-skip-permissions" in agy_argv
    assert "--dangerously-skip-permissions" not in launch.build_launch(
        settings.provider("agy"), ctx("executor", False)).argv


# ---------------------------------------------------------------------------------- sessões
async def test_session_slug_names_clis_and_survives_close_restart_and_resume(tmp_path, fake_claude_on_path):
    mgr = await _manager(tmp_path)
    ws = await mgr.create_workspace("Loja", str(tmp_path), slug="Loja Virtual")
    orch = mgr.agents[ws.orchestrator_id]
    assert ws.slug == "loja-virtual" and orch.name == "loja-virtual"
    with pytest.raises(ValueError, match="slug"):
        await mgr.create_workspace("outra", str(tmp_path), slug="loja-virtual")
    a = await mgr.spawn(ws.id, "sonnet", "tarefa A")
    b = await mgr.open_session(ws.id, "claude")
    assert (a.name, b.name) == ("loja-virtual-1", "loja-virtual-2")
    await mgr.on_hook(orch.id, "SessionStart", {"session_id": "orq-sessao"})
    await mgr.on_hook(a.id, "Stop", {"session_id": "sess-a", "last_assistant_message": "feito A"})

    await mgr.close_workspace(ws.id)
    await _settle()
    assert not ws.open and a.status == "exited" and a.hidden and all(t.killed for t in FakeTerminal.instances)
    with pytest.raises(ValueError, match="encerrada"):
        await mgr.spawn(ws.id, "sonnet", "não pode")
    await mgr.shutdown()

    # App reaberto: a sessão encerrada volta só como histórico, com os CLIs que usou.
    FakeTerminal.instances.clear()
    mgr2 = Manager(mgr.store, base_url="http://127.0.0.1:1", token="t", terminal_factory=FakeTerminal,
                   state_path=tmp_path / "ws.json")
    await mgr2.start(restore=True)
    ws2 = mgr2.workspaces[ws.id]
    assert not ws2.open and not FakeTerminal.instances
    assert mgr2.agents[a.id].result == "feito A" and mgr2.agents[a.id].name == "loja-virtual-1"

    await mgr2.resume_workspace(ws.id)
    assert ws2.orchestrator_id == orch.id  # o mesmo orquestrador, continuando a conversa
    argv = FakeTerminal.instances[-1].argv
    assert argv[argv.index("--resume") + 1] == "orq-sessao"
    reopened = await mgr2.reopen(a.id)
    argv = FakeTerminal.instances[-1].argv
    assert argv[argv.index("--resume") + 1] == "sess-a" and "tarefa A" not in " ".join(argv)
    assert not reopened.hidden and reopened.status == "starting"
    await mgr2.on_hook(a.id, "SessionStart", {"session_id": "sess-a"})
    assert reopened.status == "idle"  # reaberto sem tarefa nova: pronto para conversar
    c = await mgr2.spawn(ws.id, "sonnet", "tarefa C")
    assert c.name == "loja-virtual-3"  # a numeração continua

    await mgr2.forget_workspace(ws.id)
    assert ws.id not in mgr2.workspaces and a.id not in mgr2.agents
    await mgr2.shutdown()


async def test_closing_a_pane_keeps_the_cli_in_the_session_list(tmp_path, fake_claude_on_path):
    mgr = await _manager(tmp_path)
    ws = await mgr.create_workspace("w", str(tmp_path))
    a = await mgr.spawn(ws.id, "sonnet", "tarefa")
    await mgr.remove(a.id)
    assert a.id in mgr.agents and a.hidden and a.status == "killed"
    mgr.set_hidden(a.id, False)
    assert not mgr.agents[a.id].hidden
    await mgr.shutdown()


async def test_auto_close_mode_closes_finished_executors_only_after_wait_agents_delivers(tmp_path, fake_claude_on_path):
    from geppetto_app.server import create_app

    mgr = await _manager(tmp_path)
    data = _settings_dict()
    data["providers"][1]["command"] = fake_claude_on_path
    data["general"]["idle_seconds"] = 3
    mgr.store.save(data)
    ws = await mgr.create_workspace("w", str(tmp_path))
    orch = mgr.agents[ws.orchestrator_id]

    # Modo padrão (review): o executor termina e continua aberto em 'idle'.
    assert mgr.settings.general.executor_close_mode == "review"
    a = await mgr.spawn(ws.id, "sonnet", "tarefa A")
    await mgr.on_hook(a.id, "Stop", {"last_assistant_message": "resultado A"})
    assert a.status == "idle" and not a.hidden and a.terminal is not None

    # Ligar `auto` em PUT /api/settings não fecha quem ainda não foi entregue ao orquestrador.
    await mgr.on_hook(orch.id, "Stop", {"last_assistant_message": "orq pronto"})
    transport = httpx.ASGITransport(app=create_app(mgr, restore=False))
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1",
                                 headers={"Authorization": "Bearer t"}) as http:
        data["general"]["executor_close_mode"] = "auto"
        res = await http.put("/api/settings", json=data)
        assert res.status_code == 200 and res.json()["general"]["executor_close_mode"] == "auto"
        assert "close_completed_clis" not in res.json()["general"]
    await _settle()
    assert a.status == "idle" and not a.hidden and a.terminal is not None
    # wait_agents devolve o resultado: agora fecha (entregue depois de ficar idle), preservando o orquestrador.
    waited = await mgr.wait([a.id], timeout=1)
    assert [x["result"] for x in waited["agents"]] == ["resultado A"]
    assert a.status == "exited" and a.hidden and a.result == "resultado A" and a.terminal is None
    assert orch.status == "idle" and not orch.hidden and orch.terminal is not None

    # Entregue antes de ficar idle (wait em andamento): fecha assim que o turno acaba, liberando dependentes.
    b = await mgr.spawn(ws.id, "sonnet", "tarefa B")
    c = await mgr.spawn(ws.id, "gemini", "tarefa C", depends_on=[b.id])
    assert b.status == "running" and c.status == "waiting"
    await mgr.on_hook(b.id, "Stop", {"last_assistant_message": "resultado B"})
    await _settle()
    assert b.status == "idle" and not b.hidden and c.status == "running"
    b.result_delivered = True  # (já devolvido por um wait anterior)
    await mgr.on_hook(b.id, "UserPromptSubmit", {})
    assert b.result_delivered is False  # novo turno zera a flag
    b.result_delivered = True
    await mgr.on_hook(b.id, "Stop", {"last_assistant_message": "resultado B2"})
    assert b.status == "exited" and b.hidden and b.terminal is None

    mgr._on_output(c.id, "\r\nresposta final de C\r\n")
    c.last_output_at -= 10
    await asyncio.sleep(1.2)
    await _settle()
    assert c.status == "idle" and not c.hidden  # genérico: idle por silêncio, ainda não entregue
    waited = await mgr.wait([b.id, c.id], timeout=1)
    assert not waited["timed_out"]
    assert c.status == "exited" and c.hidden and "resposta final de C" in c.result and c.terminal is None
    await mgr.shutdown()


# ---------------------------------------------------------------------------------- usage do agy
def _pb_varint(n: int) -> bytes:
    out = bytearray()
    while True:
        byte, n = n & 0x7F, n >> 7
        out.append(byte | (0x80 if n else 0))
        if not n:
            return bytes(out)


def _pb(fields: list) -> bytes:
    out = b""
    for number, value in fields:
        if isinstance(value, int):
            out += _pb_varint(number << 3) + _pb_varint(value)
        else:
            out += _pb_varint(number << 3 | 2) + _pb_varint(len(value)) + value
    return out


def _fake_agy_dir(root: Path, cwd: Path, conv_id: str, preview: str, calls: list) -> None:
    """Os dois bancos do agy, com o layout medido no agy 1.2 (só os campos que o app lê)."""
    import sqlite3

    (root / "conversations").mkdir(parents=True)
    with sqlite3.connect(root / "conversation_summaries.db") as db:
        db.execute("CREATE TABLE conversation_summaries (conversation_id text, workspace_uris text,"
                   " preview text, last_user_input_time datetime)")
        uri = "file:///" + str(cwd).replace("\\", "/")
        db.execute("INSERT INTO conversation_summaries VALUES (?, ?, ?, ?)",
                   (conv_id, json.dumps([uri]), preview, "2099-01-01 10:00:00.1234567+00:00"))
    with sqlite3.connect(root / "conversations" / f"{conv_id}.db") as db:
        db.execute("CREATE TABLE gen_metadata (idx integer primary key, data blob)")
        for i, (tin, tout, ctx) in enumerate(calls):
            usage = _pb([(1, 1319), (2, tin), (3, tout)])
            context = _pb([(10, _pb([(1, ctx), (4, 256000)]))])
            db.execute("INSERT INTO gen_metadata VALUES (?, ?)",
                       (i, _pb([(1, _pb([(3, 1319), (4, usage), (9, context)])), (3, _pb([(1, 1)]))])))


async def test_agy_usage_and_conversation_come_from_its_local_databases(tmp_path, monkeypatch, fake_claude_on_path):
    Path(fake_claude_on_path).with_name("agy.exe").write_bytes(b"")
    agy_dir = tmp_path / "agy-data"
    _fake_agy_dir(agy_dir, tmp_path, "conv-1", "pesquise X", [(13334, 5161, 18983), (18671, 538, 25600)])
    monkeypatch.setenv("GEPPETTO_AGY_DIR", str(agy_dir))
    from geppetto_app import agy

    assert agy.find_conversation(str(tmp_path), 0, "pesquise X", set()) == "conv-1"
    assert agy.find_conversation(str(tmp_path), 0, None, {"conv-1"}) is None
    assert agy.read_usage("conv-1") == {"tokens_in": 32005, "tokens_out": 5699, "calls": 2,
                                        "context_size": 256000, "context_pct": 10.0}

    mgr = await _manager(tmp_path)
    ws = await mgr.create_workspace("w", str(tmp_path))
    g = await mgr.spawn(ws.id, "gemini", "pesquise X")
    await mgr._poll_agy()
    assert g.session_id == "conv-1" and g.usage["tokens_in"] == 32005 and g.usage["context_pct"] == 10.0
    by_provider = mgr.usage_summary()["by_provider"]
    assert by_provider["agy"]["tokens_out"] == 5699 and by_provider["agy"]["reporting"] == 1
    await mgr.shutdown()


def _add_agy_conv(root: Path, cwd_uri: str, conv_id: str, preview: str, when: str) -> None:
    import sqlite3

    root.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(root / "conversation_summaries.db") as db:
        db.execute("CREATE TABLE IF NOT EXISTS conversation_summaries (conversation_id text, workspace_uris text,"
                   " preview text, last_user_input_time datetime)")
        db.execute("INSERT INTO conversation_summaries VALUES (?, ?, ?, ?)",
                   (conv_id, json.dumps([cwd_uri]), preview, when))


def test_agy_find_conversation_matches_posix_absolute_path(tmp_path, monkeypatch):
    from geppetto_app import agy

    monkeypatch.setenv("GEPPETTO_AGY_DIR", str(tmp_path / "d"))
    _add_agy_conv(tmp_path / "d", "file:///Users/teste/meu-repo", "c1", "oi", "2099-01-01 10:00:00.1+00:00")
    assert agy.find_conversation("/Users/teste/meu-repo", 0, None, set()) == "c1"
    assert agy.find_conversation("/Users/teste/meu-repo/", 0, None, set()) == "c1"


def test_agy_find_conversation_without_hint_skips_executor_conversations(tmp_path, monkeypatch):
    from geppetto_app import agy

    monkeypatch.setenv("GEPPETTO_AGY_DIR", str(tmp_path / "d"))
    uri = "file:///Users/teste/meu-repo"
    _add_agy_conv(tmp_path / "d", uri, "exec", "Você é um executor do Geppetto, numa sessão nova. Leia",
                  "2099-01-01 11:00:00.1+00:00")
    assert agy.find_conversation("/Users/teste/meu-repo", 0, None, set()) is None
    _add_agy_conv(tmp_path / "d", uri, "orch", "ola", "2099-01-01 10:00:00.1+00:00")
    assert agy.find_conversation("/Users/teste/meu-repo", 0, None, set()) == "orch"


async def test_agy_orchestrator_session_is_synced_and_recovered_on_reopen(tmp_path, monkeypatch):
    from geppetto_app.manager import Agent, Workspace

    agy_dir = tmp_path / "agy-data"
    monkeypatch.setenv("GEPPETTO_AGY_DIR", str(agy_dir))
    _add_agy_conv(agy_dir, "file://" + str(tmp_path), "conv-9", "ola", "2099-01-01 10:00:00.1+00:00")
    store = SettingsStore(tmp_path / "app.json")
    data = _settings_dict()
    data["providers"][0].update(adapter="generic", resume_args=["--conversation", "{session_id}"],
                                mcp_args=["--mcp-config", "{mcp_config}"])
    store.save(data)
    mgr = Manager(store, base_url="http://localhost", token="t", state_path=tmp_path / "ws.json")
    ws = Workspace(id="w", name="w", cwd=str(tmp_path), orchestrator_profile="opus")
    mgr.workspaces[ws.id] = ws
    agent = Agent(id="a", workspace_id=ws.id, role="orchestrator", profile_id="opus", provider_id="claude",
                  adapter="generic", model="default", title="a", cwd=str(tmp_path),
                  started_at=1.0, created_at=1.0, tracker="agy", terminal=object())
    mgr.agents[agent.id] = agent
    ws.orchestrator_id = agent.id

    await mgr._poll_agy()  # preenche agente e workspace
    assert agent.session_id == "conv-9" and ws.orchestrator_session_id == "conv-9"

    # reopen recupera sem session_id e com started_at posterior à conversa (fallback a created_at).
    agent.session_id, ws.orchestrator_session_id, agent.terminal = None, None, None
    agent.started_at, agent.created_at = 4e12, 1.0
    seen = []

    async def launch_again(a, send_prompt=True):
        seen.append((a.resume_session_id, send_prompt))
    monkeypatch.setattr(mgr, "_launch", launch_again)
    await mgr.reopen(agent.id, resume=True)
    assert seen == [("conv-9", False)]
    assert agent.session_id == "conv-9" and ws.orchestrator_session_id == "conv-9"


async def test_agy_orchestrator_launch_sends_compact_briefing_and_reopen_skips_it(
    tmp_path, monkeypatch, fake_claude_on_path,
):
    from geppetto_app import agy

    agy_bin = Path(fake_claude_on_path).with_name("agy.exe")
    agy_bin.write_bytes(b"")
    monkeypatch.setattr(agy, "register_mcp", lambda *a, **kw: None)
    agy_dir = tmp_path / "agy-data"
    monkeypatch.setenv("GEPPETTO_AGY_DIR", str(agy_dir))

    data = _settings_dict()
    data["providers"][1]["command"] = str(agy_bin)
    data["orchestrators"] = [{"id": "agy-orch", "provider": "agy", "model": "gemini-3.8-flash-high"}]
    data["general"]["default_orchestrator"] = "agy-gemini-3.8-flash-high"
    FakeTerminal.instances.clear()
    store = SettingsStore(tmp_path / "app.json")
    store.save(data)
    mgr = Manager(store, base_url="http://127.0.0.1:1", token="t", terminal_factory=FakeTerminal,
                  state_path=tmp_path / "ws.json")
    await mgr.start(restore=False)

    ws = await mgr.create_workspace("w", str(tmp_path))
    orch = mgr.agents[ws.orchestrator_id]
    assert orch.prompt_hint == prompts.AGY_ORCHESTRATOR_BRIEFING
    argv = FakeTerminal.instances[-1].argv
    assert argv[argv.index("-i") + 1] == prompts.AGY_ORCHESTRATOR_BRIEFING
    # O briefing do orquestrador NÃO pode começar com o prefixo de executor, permitindo que find_conversation o ache
    assert not agy._compact(prompts.AGY_ORCHESTRATOR_BRIEFING).startswith(agy._EXECUTOR_PREVIEW)
    _add_agy_conv(agy_dir, "file:///" + str(tmp_path).replace("\\", "/"), "conv-orch",
                  prompts.AGY_ORCHESTRATOR_BRIEFING[:80], "2099-01-01 10:00:00.1+00:00")
    assert agy.find_conversation(str(tmp_path), 0, orch.prompt_hint, set()) == "conv-orch"
    assert agy.find_conversation(str(tmp_path), 0, None, set()) == "conv-orch"

    # Reabertura com resume=True usa --conversation e NÃO reenvia o briefing (-i)
    orch.session_id = ws.orchestrator_session_id = "conv-orch"
    await mgr._on_exit(orch.id, 0)
    await mgr.reopen(orch.id, resume=True)
    resumed_argv = FakeTerminal.instances[-1].argv
    assert resumed_argv[resumed_argv.index("--conversation") + 1] == "conv-orch"
    assert "-i" not in resumed_argv and orch.prompt_hint is None
    await mgr.shutdown()


# ---------------------------------------------------------------------------------- effort
def _effort_of(argv):
    return next((a for a in argv if a.startswith("--effort")), None)


async def test_effort_resolution_per_role(tmp_path, fake_claude_on_path):
    FakeTerminal.instances.clear()
    data = _settings_dict()
    data["executors"].append({"id": "opus-x", "provider": "claude", "model": "opus"})
    data["executors"].append({"id": "opus-max", "provider": "claude", "model": "opus", "effort": "max"})
    store = SettingsStore(tmp_path / "app.json")
    store.save(data)
    mgr = Manager(store, base_url="http://127.0.0.1:1", token="t", terminal_factory=FakeTerminal,
                  state_path=tmp_path / "ws.json")
    await mgr.start(restore=False)
    ws = await mgr.create_workspace("W", str(tmp_path), slug="w")
    assert _effort_of(FakeTerminal.instances[-1].argv) is None  # orquestrador sem effort: escolha do usuário
    assert mgr.agents[ws.orchestrator_id].effort == ""

    a = await mgr.spawn(ws.id, "opus-x", "t")
    assert _effort_of(FakeTerminal.instances[-1].argv) == "--effort=medium" and a.effort == "medium"
    b = await mgr.spawn(ws.id, "opus-max", "t")
    assert _effort_of(FakeTerminal.instances[-1].argv) == "--effort=max" and b.public()["effort"] == "max"
    s = await mgr.open_session(ws.id, "claude")
    assert _effort_of(FakeTerminal.instances[-1].argv) is None and s.effort == ""
    c = await mgr.spawn(ws.id, "sonnet", "t")
    assert c.effort == "high"  # padrão do Sonnet 5.5 no catálogo
    await mgr.shutdown()


async def test_orchestrator_profile_effort_is_passed(tmp_path, fake_claude_on_path):
    FakeTerminal.instances.clear()
    data = _settings_dict()
    data["orchestrators"][0]["effort"] = "xhigh"
    store = SettingsStore(tmp_path / "app.json")
    store.save(data)
    mgr = Manager(store, base_url="http://127.0.0.1:1", token="t", terminal_factory=FakeTerminal,
                  state_path=tmp_path / "ws.json")
    await mgr.start(restore=False)
    await mgr.create_workspace("W", str(tmp_path), slug="w")
    assert _effort_of(FakeTerminal.instances[-1].argv) == "--effort=xhigh"
    await mgr.shutdown()


def test_profile_effort_validation():
    data = _settings_dict()
    assert from_dict(data).executors[0].effort == ""  # ausente = padrão do modelo
    data["executors"][0]["effort"] = "XHigh"
    assert from_dict(data).executors[0].effort == "xhigh"
    for bad in ("ultra", "minimal"):  # claude não aceita níveis exclusivos do codex
        data["executors"][0]["effort"] = bad
        with pytest.raises(ValueError, match="effort inválido"):
            from_dict(data)

    # Por CLI: codex aceita minimal..ultra (rejeita nível desconhecido); gemini e agy não aceitam flag.
    from geppetto_app.settings import PRESETS
    codex_data = {
        "providers": [next(p for p in PRESETS if p.id == "codex").__dict__],
        "executors": [{"id": "c", "provider": "codex", "model": "gpt-6.1-sol", "effort": "MINIMAL"}],
    }
    assert from_dict(codex_data).executors[0].effort == "minimal"
    codex_data["executors"][0]["effort"] = "ULTRA"
    assert from_dict(codex_data).executors[0].effort == "ultra"
    codex_data["orchestrators"] = [{"id": "o", "provider": "codex", "effort": "ultra"}]  # perfil salvo com ultra carrega
    assert from_dict(codex_data).orchestrators[0].effort == "ultra"
    for bad in ("turbo", "extreme"):
        codex_data["executors"][0]["effort"] = bad
        with pytest.raises(ValueError, match="effort inválido"):
            from_dict(codex_data)

    for pid in ("gemini", "agy"):
        other_data = {
            "providers": [next(p for p in PRESETS if p.id == pid).__dict__],
            "executors": [{"id": "x", "provider": pid, "model": "default", "effort": "high"}],
        }
        with pytest.raises(ValueError, match="effort inválido"):
            from_dict(other_data)


@pytest.mark.parametrize("role", ["executor", "orchestrator", "session"])
@pytest.mark.parametrize("reasoning_flag", [True, False])
@pytest.mark.parametrize("level", ["minimal", "ultra"])
def test_codex_reasoning_and_instructions(tmp_path, monkeypatch, role, level, reasoning_flag):
    from geppetto_app.settings import Provider

    monkeypatch.setattr(launch, "resolve_command", lambda _: "/opt/homebrew/bin/codex")
    monkeypatch.setattr(launch, "_codex_help", lambda _: "--reasoning --no-daemon" if reasoning_flag else "--no-daemon")
    provider = Provider(id="custom", name="Codex", command="/opt/homebrew/bin/codex", prompt_args=["{prompt}"])
    ctx = launch.LaunchContext(
        agent_id="a", workspace_id="w", role=role, model="default", cwd=str(tmp_path),
        session_dir=tmp_path, base_url="http://localhost", token="t", permission_mode="default",
        effort=level, prompt="tarefa" if role == "executor" else None,
    )
    spec = launch.build_launch(provider, ctx)
    if reasoning_flag:
        assert spec.argv[spec.argv.index("--reasoning") + 1] == level
        assert not any("model_reasoning_effort=" in a for a in spec.argv)
    else:
        assert f'model_reasoning_effort="{level}"' in spec.argv
        assert "--reasoning" not in spec.argv
    assert _effort_of(spec.argv) is None
    instructions = "developer_instructions=" + json.dumps(
        prompts.developer_instructions("pt-BR", str(tmp_path)), ensure_ascii=False)
    assert (instructions in spec.argv) is (role == "orchestrator")
    if role == "orchestrator":
        assert spec.prompt_echo is None and not spec.prompt_in_argv
        assert any("mcp_servers.geppetto.command=" in a for a in spec.argv)
    elif role == "executor":
        assert spec.prompt_echo == "tarefa" and spec.prompt_in_argv


async def test_codex_effort_persistence_execution_and_clean_opening(tmp_path, monkeypatch):
    from geppetto_app.catalog import executor_view
    from geppetto_app.settings import PRESETS

    monkeypatch.setattr(launch, "resolve_command", lambda _: "/usr/local/bin/codex")
    monkeypatch.setattr(launch, "_codex_help", lambda _: "")
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / ".codex"))
    data = {
        "providers": [next(p for p in PRESETS if p.id == "codex").__dict__],
        "orchestrators": [{"id": "o", "provider": "codex", "effort": "XHIGH"}],
        "executors": [{"id": "e", "provider": "codex", "model": "gpt-6.1-sol", "effort": "high"}],
    }
    store = SettingsStore(tmp_path / "app.json")
    store.save(data)
    store = SettingsStore(tmp_path / "app.json")
    assert store.get().orchestrators[0].effort == "xhigh"
    assert executor_view(store.get().executors[0], store.get().provider("codex"))["effort"] == "high"
    mgr = Manager(store, base_url="http://localhost", token="t", terminal_factory=FakeTerminal,
                  state_path=tmp_path / "ws.json")
    await mgr.start(restore=False)
    try:
        ws = await mgr.create_workspace("W", str(tmp_path), slug="w")
        orch = mgr.agents[ws.orchestrator_id]
        assert orch.effort == "xhigh" and orch.prompt_hint is None and not orch.prompt_pending
        argv = FakeTerminal.instances[-1].argv
        assert 'model_reasoning_effort="xhigh"' in argv
        await mgr._on_exit(orch.id, 0)
        await mgr.reopen(orch.id, resume=False)
        assert orch.prompt_hint is None and not orch.prompt_pending
        assert "developer_instructions=" + json.dumps(
            prompts.developer_instructions("pt-BR", str(tmp_path)), ensure_ascii=False) in FakeTerminal.instances[-1].argv
        executor = await mgr.spawn(ws.id, "e", "tarefa")
        assert executor.public()["effort"] == "high"
        argv = FakeTerminal.instances[-1].argv
        assert 'model_reasoning_effort="high"' in argv
        session = await mgr.open_session(ws.id, "codex")
        assert session.effort == "" and not any("model_reasoning_effort=" in a for a in FakeTerminal.instances[-1].argv)
        data["executors"][0]["effort"] = ""
        store.save(data)
        executor = await mgr.spawn(ws.id, "e", "outra tarefa")
        assert executor.effort == "" and not any("model_reasoning_effort=" in a for a in FakeTerminal.instances[-1].argv)
    finally:
        await mgr.shutdown()


@pytest.mark.parametrize("command", ["cursor-agent", "agent", "agy", "gemini"])
def test_other_generic_clis_do_not_receive_codex_options(tmp_path, monkeypatch, command):
    from geppetto_app.settings import Provider

    monkeypatch.setattr(launch, "resolve_command", lambda _: command + ".exe")
    provider = Provider(id="codex", name="Other", command=command)
    ctx = launch.LaunchContext(
        agent_id="a", workspace_id="w", role="session", model="default", cwd=str(tmp_path),
        session_dir=tmp_path, base_url="http://localhost", token="t", permission_mode="default", effort="high",
    )
    assert launch.build_launch(provider, ctx).argv == [command + ".exe"]


# ---------------------------------------------------------------------------------- helper concorrente
def test_slow_tool_call_does_not_block_other_calls(monkeypatch):
    import io
    import threading

    release, started = threading.Event(), threading.Event()

    def fake_call(workspace_id, name, args):
        if name == "wait_agents":
            started.set()
            release.wait(5)
        return {"name": name}

    class Stdin:  # entrega a 2ª chamada só depois de a 1ª estar bloqueada
        def __iter__(self):
            yield b'{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"wait_agents"}}\n'
            assert started.wait(5)
            yield b'{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"list_agents"}}\n'
            deadline = time.time() + 5
            while b'"id": 2' not in out.getvalue() and time.time() < deadline:
                time.sleep(0.01)
            assert b'"id": 2' in out.getvalue() and b'"id": 1' not in out.getvalue()
            release.set()

    out = io.BytesIO()
    monkeypatch.setattr(helper, "call_tool", fake_call)
    monkeypatch.setattr(helper.sys, "stdin", type("S", (), {"buffer": Stdin()})())
    monkeypatch.setattr(helper.sys, "stdout", type("O", (), {"buffer": out})())
    monkeypatch.setenv("GEPPETTO_ROLE", "orchestrator")
    helper.run_mcp("ws")
    lines = [json.loads(line) for line in out.getvalue().decode().splitlines()]
    assert [m["id"] for m in lines] == [2, 1]


def test_hide_console_is_noop_when_process_already_has_console(monkeypatch):
    """Com console (python.exe, pytest) o winconsole não cria processo nem troca de console."""
    from geppetto_app import winconsole

    if sys.platform == "win32":
        import ctypes

        if not ctypes.windll.kernel32.GetConsoleProcessList((ctypes.c_uint32 * 1)(), 1):
            pytest.skip("pytest sem console anexado")

    def boom(*args, **kwargs):
        raise AssertionError("não deveria criar processo")

    monkeypatch.setattr(winconsole.subprocess, "Popen", boom)
    winconsole.hide_console()


def test_scratch_dir_and_git_exclude_idempotent_in_worktree(tmp_path):
    import subprocess
    from geppetto_app.scratch import cleanup_scratch_dir, ensure_scratch_dir

    # Cria repo git com commit inicial
    repo_dir = tmp_path / "repo"
    repo_dir.mkdir()
    subprocess.run(["git", "init", "-b", "main"], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@test.com"], cwd=repo_dir, check=True, capture_output=True)
    (repo_dir / "README.md").write_text("hello", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo_dir, check=True, capture_output=True)

    # Cria worktree
    wt_dir = tmp_path / "wt"
    subprocess.run(["git", "worktree", "add", str(wt_dir), "-b", "feature"], cwd=repo_dir, check=True, capture_output=True)

    # Cria rascunho no worktree
    scratch1 = ensure_scratch_dir(wt_dir, "ag_1")
    assert scratch1.is_dir()
    assert scratch1 == wt_dir / ".geppetto" / "tmp" / "ag_1"

    # Confere que o git exclude comum foi atualizado
    exclude_file = repo_dir / ".git" / "info" / "exclude"
    assert exclude_file.is_file()
    content = exclude_file.read_text(encoding="utf-8")
    assert "/.geppetto/" in content
    # Não toca no .gitignore
    assert not (repo_dir / ".gitignore").exists()
    assert not (wt_dir / ".gitignore").exists()

    # Idempotência: rodar novamente não duplica
    ensure_scratch_dir(wt_dir, "ag_1")
    content2 = exclude_file.read_text(encoding="utf-8")
    assert content2.count("/.geppetto/") == 1

    # Cria rascunho para outro agente
    scratch2 = ensure_scratch_dir(wt_dir, "ag_2")
    (scratch1 / "file1.txt").write_text("data1", encoding="utf-8")
    (scratch2 / "file2.txt").write_text("data2", encoding="utf-8")

    # Limpeza do ag_1 apaga só o ag_1 e preserva o ag_2 e a pasta tmp
    cleanup_scratch_dir(wt_dir, "ag_1")
    assert not scratch1.exists()
    assert scratch2.is_dir()
    assert (scratch2 / "file2.txt").is_file()
    assert (wt_dir / ".geppetto" / "tmp").is_dir()

    # Limpeza do ag_2 remove ag_2 e limpa .geppetto/tmp e .geppetto porque ficaram vazias
    cleanup_scratch_dir(wt_dir, "ag_2")
    assert not scratch2.exists()
    assert not (wt_dir / ".geppetto").exists()


async def test_manager_scratch_lifecycle_and_composed_prompt(tmp_path, fake_claude_on_path):
    from geppetto_app.paths import sessions_dir
    mgr = await _manager(tmp_path)
    ws = await mgr.create_workspace("w", str(tmp_path))
    agent = await mgr.spawn(ws.id, "sonnet", "tarefa de teste")

    # Prompt composto cita o caminho relativo .geppetto/tmp/<agent_id>
    assert f".geppetto/tmp/{agent.id}" in agent.prompt_hint
    assert str(sessions_dir()) not in agent.prompt_hint

    # Pasta de rascunho criada no cwd do agente
    agent_scratch = Path(agent.cwd) / ".geppetto" / "tmp" / agent.id
    assert agent_scratch.is_dir()
    (agent_scratch / "temp.txt").write_text("temp", encoding="utf-8")

    # Ao encerrar (exit), a pasta de rascunho é limpa
    await mgr._on_exit(agent.id, 0)
    assert not agent_scratch.exists()
    assert not (Path(agent.cwd) / ".geppetto").exists()

    # Testa que kill também limpa
    agent2 = await mgr.spawn(ws.id, "sonnet", "tarefa kill")
    agent2_scratch = Path(agent2.cwd) / ".geppetto" / "tmp" / agent2.id
    assert agent2_scratch.is_dir()
    await mgr.kill(agent2.id)
    assert not agent2_scratch.exists()

    await mgr.shutdown()


async def test_manager_isolate_cria_worktree_em_geppetto_worktrees_sem_sujar_o_projeto(tmp_path, fake_claude_on_path):
    import subprocess

    # Projeto git real (sem config.yaml): o worktree isolado tem de ficar em <projeto>/.geppetto/worktrees.
    repo = tmp_path / "projeto"
    repo.mkdir()
    for args in (["init", "-b", "main"], ["config", "user.name", "Test"], ["config", "user.email", "t@test.com"]):
        subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)
    (repo / "README.md").write_text("hello", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)

    mgr = await _manager(tmp_path)
    ws = await mgr.create_workspace("w", str(repo))
    agent = await mgr.spawn(ws.id, "sonnet", "altera arquivo", isolate=True)

    wt = (repo / ".geppetto" / "worktrees" / ws.id / agent.id).resolve()
    assert Path(agent.cwd).resolve() == wt
    assert (wt / "README.md").is_file()
    assert agent.branch == f"geppetto/{ws.id}/{agent.id}"
    # `.geppetto/` está em info/exclude: o git do projeto não vê o worktree nem os rascunhos.
    status = subprocess.run(["git", "status", "--porcelain"], cwd=repo, check=True, capture_output=True, text=True).stdout
    assert status == ""
    assert not (tmp_path / ".geppetto-worktrees").exists()

    await mgr.shutdown()


# ---------------------------------------------------------------------------------- remote control
async def test_remote_control_endpoint_toggles_claude_orchestrator(tmp_path, fake_claude_on_path):
    from geppetto_app.manager import Agent
    from geppetto_app.server import create_app

    mgr = await _manager(tmp_path)
    ws = await mgr.create_workspace("w", str(tmp_path))
    orch = mgr.agents[ws.orchestrator_id]
    orch.status = "idle"
    term = orch.terminal
    executor = await mgr.spawn(ws.id, "sonnet", "tarefa")
    agy_orch = Agent(id="ag_g", workspace_id=ws.id, role="orchestrator", profile_id="g", provider_id="agy",
                     adapter="generic", model="x", title="g", cwd=str(tmp_path), status="idle")
    agy_orch.terminal = term
    mgr.agents[agy_orch.id] = agy_orch
    events = []
    mgr.broadcast = lambda ev: events.append(ev)

    transport = httpx.ASGITransport(app=create_app(mgr, restore=False, ui_token="ui"))
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1",
                                 headers={"Authorization": "Bearer ui"}) as http:
        url = f"/api/agents/{orch.id}/remote-control"
        # token dos agentes não abre /api/*
        assert (await http.post(url, json={"enabled": True}, headers={"Authorization": "Bearer t"})).status_code == 401
        assert (await http.post(url, json={"enabled": "sim"})).status_code == 400

        before = len(term.written)
        res = await http.post(url, json={"enabled": True})
        assert res.status_code == 200 and res.json()["remote_control"] is True
        assert term.written[before:] == ["/remote-control", "\r"]
        assert orch.corrections == 0 and orch.status == "idle"  # não é mensagem nem turno novo
        assert any(e["type"] == "agent" and e["agent"]["remote_control"] for e in events)
        # mesmo estado: nada é digitado de novo
        assert (await http.post(url, json={"enabled": True})).status_code == 200
        assert len(term.written) == before + 2
        res = await http.post(url, json={"enabled": False})
        assert res.json()["remote_control"] is False and term.written[-2:] == ["/remote-control", "\r"]
        await http.post(url, json={"enabled": True})

        assert (await http.post(f"/api/agents/{executor.id}/remote-control", json={"enabled": True})).status_code == 400
        assert (await http.post(f"/api/agents/{agy_orch.id}/remote-control", json={"enabled": True})).status_code == 400
        assert (await http.post("/api/agents/nao_existe/remote-control", json={"enabled": True})).status_code == 404
    assert not executor.remote_control and not agy_orch.remote_control

    # persistido: o histórico guarda o campo e o orquestrador reaberto já sobe com --remote-control
    saved = json.loads((tmp_path / "ws.json").read_text(encoding="utf-8"))
    rec = next(a for a in saved["agents"] if a["id"] == orch.id)
    assert rec["remote_control"] is True
    assert Agent.from_record(rec).remote_control is True
    term.kill()
    with pytest.raises(ValueError):
        await mgr.set_remote_control(orch.id, False)  # CLI fechado
    await mgr.reopen(orch.id)
    argv = FakeTerminal.instances[-1].argv
    assert f"--remote-control={orch.name}" in argv
    await mgr.shutdown()


def test_remote_control_flag_only_when_requested(tmp_path, fake_claude_on_path):
    settings = from_dict(_settings_dict())
    base = dict(agent_id="ag_o", workspace_id="ws_9", role="orchestrator", model="opus", cwd=str(tmp_path),
                base_url="http://127.0.0.1:9", token="tok", permission_mode="default", name="minha-sessao")
    off = launch.build_launch(settings.provider("claude"), launch.LaunchContext(session_dir=tmp_path / "a", **base))
    assert not any(a.startswith("--remote-control") for a in off.argv)
    on = launch.build_launch(settings.provider("claude"),
                             launch.LaunchContext(session_dir=tmp_path / "b", remote_control=True, **base))
    assert "--remote-control=minha-sessao" in on.argv


RULE = "─" * 60


def _claude_screen(*, typed: str = "", footer: str = "", above: tuple[str, ...] = ()) -> str:
    """Tela do Claude: conversa, caixa de input entre duas bordas e rodapé/menu abaixo dela."""
    rows = [*above, "", RULE, f"> {typed}", RULE]
    if footer:
        rows.extend(footer.split("\n"))
    return "\x1b[2J\x1b[H" + "\r\n".join(rows)


@pytest.mark.parametrize("footer,expected", [
    ("  ? for shortcuts                          \x1b[32m/rc\x1b[0m", True),
    ("  ? for shortcuts                          /rc active", True),
    ("  ? for shortcuts      rc", True),
    ("  ? for shortcuts      rc reconnecting", None),
    ("  ? for shortcuts      /rc connecting…", None),
    ("  ? for shortcuts      /rc failed", False),
    ("  ? for shortcuts", None),
    ("  esc to interrupt · shortcuts", None),
])
def test_detect_rc_state_from_footer(footer, expected):
    import pyte

    screen = pyte.Screen(100, 12)
    pyte.Stream(screen).feed(_claude_screen(footer=footer, above=("● resposta do modelo",)))
    assert detect_rc_state([line.rstrip() for line in screen.display]) is expected


def test_detect_rc_state_ignores_typing_autocomplete_and_model_text():
    import pyte

    def state(text: str):
        screen = pyte.Screen(100, 14)
        pyte.Stream(screen).feed(text)
        return detect_rc_state([line.rstrip() for line in screen.display])

    # usuário digitando /rc na caixa, com o menu de autocomplete listando "/rc" abaixo
    assert state(_claude_screen(typed="/rc", footer="  /rc                Remote Control\n  /remote-control")) is None
    # texto do modelo na conversa (acima da caixa) falando de /rc e "rc"
    assert state(_claude_screen(footer="  ? for shortcuts", above=("● use /rc active ou rc para conectar",))) is None
    # diálogo sem a caixa de input
    assert state("\x1b[2J\x1b[H" + "Do you want to proceed? rc\r\n  1. Yes") is None
    # sem /rc no rodapé, a mensagem de desconexão nas últimas linhas desliga
    assert state(_claude_screen(footer="  ? for shortcuts", above=("Remote Control disconnected.",))) is False
    # mas o rodapé conectado vale mais que a mensagem antiga
    assert state(_claude_screen(footer="  ? for shortcuts   /rc", above=("Remote Control disconnected.",))) is True


async def test_remote_control_follows_footer_both_ways(tmp_path, fake_claude_on_path, monkeypatch):
    monkeypatch.setattr(manager_mod, "RC_POLL", 0.05)
    monkeypatch.setattr(manager_mod, "RC_STABLE", 0.1)
    mgr = await _manager(tmp_path)
    ws = await mgr.create_workspace("w", str(tmp_path))
    orch = mgr.agents[ws.orchestrator_id]
    events: list[dict] = []
    mgr.broadcast = lambda msg: events.append(msg)  # type: ignore[method-assign]

    async def feed(text: str, wait: float = 0.5):
        mgr._on_output(orch.id, text)
        await asyncio.sleep(wait)

    # digitando /rc (autocomplete aberto) ou rodapé sem RC: não liga
    await feed(_claude_screen(typed="/rc", footer="  /rc   Remote Control\n  /remote-control"))
    await feed(_claude_screen(footer="  ? for shortcuts"))
    assert orch.remote_control is False

    # rodapé com /rc: liga uma vez só
    await feed(_claude_screen(footer="  ? for shortcuts            /rc"))
    assert orch.remote_control is True
    assert sum(1 for e in events if e["type"] == "agent" and e["agent"]["remote_control"]) == 1
    await feed(_claude_screen(footer="  ? for shortcuts            /rc"))
    assert sum(1 for e in events if e["type"] == "agent") == 1  # sem mudança: sem novo evento

    # em transição não muda
    await feed(_claude_screen(footer="  ? for shortcuts            rc reconnecting"))
    assert orch.remote_control is True

    # desconexão: desliga
    await feed(_claude_screen(footer="  ? for shortcuts", above=("Remote Control disconnected.",)))
    assert orch.remote_control is False
    assert events[-1]["type"] == "agent" and events[-1]["agent"]["remote_control"] is False

    # "rc" sozinho no rodapé liga de novo
    await feed(_claude_screen(footer="  ? for shortcuts            rc"))
    assert orch.remote_control is True

    # dentro do RC_GRACE de um toggle pela interface, a tela não muda o estado
    orch.rc_changed_at = time.time()
    await feed(_claude_screen(footer="  ? for shortcuts", above=("Remote Control disconnected.",)))
    assert orch.remote_control is True
    await mgr.shutdown()


def _grace(mgr, seconds):
    data = _settings_dict()
    data["general"]["trust_wait_seconds"] = seconds
    mgr.store.save(data)


async def _trust_prompt(mgr, agent):
    agent.attention = True
    agent.attention_kind = "trust"
    agent.question = "Workspace Trust Required"
    mgr._emit_agent(agent)


async def test_wait_holds_during_trust_grace_and_returns_after(tmp_path, fake_claude_on_path):
    mgr = await _manager(tmp_path)
    _grace(mgr, 1)
    ws = await mgr.create_workspace("w", str(tmp_path))
    a = await mgr.spawn(ws.id, "sonnet", "a")
    await _trust_prompt(mgr, a)
    assert a.brief()["attention_kind"] == "trust" and a.brief()["waiting_since"]
    started = time.time()
    res = await mgr.wait([a.id], timeout=0.3)  # dentro da graça: não volta por needs_user
    assert res["timed_out"] and time.time() - started >= 0.3
    with pytest.raises(ValueError, match="restantes"):
        await mgr.send(a.id, "aceito", correction=True)
    res = await mgr.wait([a.id], timeout=5)  # esgotada a graça: volta com a pergunta
    assert not res["timed_out"] and res["agents"][0]["needs_user"]
    assert time.time() - started < 3
    await mgr.shutdown()


async def test_trust_answered_in_panel_keeps_waiting_and_zero_grace_is_old_behavior(tmp_path, fake_claude_on_path):
    mgr = await _manager(tmp_path)
    _grace(mgr, 30)
    ws = await mgr.create_workspace("w", str(tmp_path))
    a = await mgr.spawn(ws.id, "sonnet", "a")
    await _trust_prompt(mgr, a)
    mgr.write_input(a.id, "a")  # usuário aceitou no painel
    assert not a.attention and a.attention_kind == ""
    assert (await mgr.wait([a.id], timeout=0.05))["timed_out"]
    _grace(mgr, 0)
    await _trust_prompt(mgr, a)
    res = await mgr.wait([a.id], timeout=5)
    assert not res["timed_out"] and res["agents"][0]["needs_user"]
    await mgr.shutdown()


async def test_ordinary_question_returns_immediately_despite_trust_grace(tmp_path, fake_claude_on_path):
    mgr = await _manager(tmp_path)
    _grace(mgr, 30)
    ws = await mgr.create_workspace("w", str(tmp_path))
    a = await mgr.spawn(ws.id, "sonnet", "a")
    await mgr.on_hook(a.id, "Notification", {"notification_type": "elicitation_dialog", "message": "Proceed?"})
    assert a.brief()["attention_kind"] == "question"
    res = await mgr.wait([a.id], timeout=5)
    assert not res["timed_out"] and res["agents"][0]["needs_user"]
    await mgr.shutdown()


# --- WindowApi.open_url ---------------------------------------------------------------------


@pytest.mark.parametrize("url", ["http://example.com/a", "https://geppetto.lenstech.com.br/painel?x=1", "mailto:a@b.com"])
def test_open_url_aceita_esquemas_permitidos(monkeypatch, url):
    from geppetto_app import desktop, proc

    calls = []
    monkeypatch.setattr(proc, "popen_hidden", lambda argv, **k: calls.append(argv))
    monkeypatch.setattr("webbrowser.open", lambda u, *a, **k: calls.append(u) or True)
    assert desktop.WindowApi().open_url(url) is True
    assert len(calls) == 1 and url in (calls[0] if isinstance(calls[0], str) else calls[0][-1])


@pytest.mark.parametrize(
    "url", ["file:///etc/passwd", "javascript:alert(1)", "", "   ", "https://a.com/\nx", "ftp://a.com", "https://", None]
)
def test_open_url_rejeita_invalidas(monkeypatch, url):
    from geppetto_app import desktop, proc

    calls = []
    monkeypatch.setattr(proc, "popen_hidden", lambda argv, **k: calls.append(argv))
    monkeypatch.setattr("webbrowser.open", lambda u, *a, **k: calls.append(u) or True)
    assert desktop.WindowApi().open_url(url) is False
    assert calls == []


def test_open_url_erro_do_abridor_retorna_false(monkeypatch):
    from geppetto_app import desktop, proc

    def boom(*a, **k):
        raise OSError("sem navegador")

    monkeypatch.setattr(proc, "popen_hidden", boom)
    monkeypatch.setattr("webbrowser.open", boom)
    assert desktop.WindowApi().open_url("https://a.com") is False


# ---------------------------------------------------------------------------------- latência de entrega
def _claude_probe(tmp_path, mgr):
    from geppetto_app.manager import Agent

    agent = Agent(id="probe", workspace_id="unused", role="executor", profile_id="probe",
                  provider_id="claude", adapter="claude", model="default", title="probe",
                  cwd=str(tmp_path), status="starting", prompt_pending=True)
    agent.terminal = FakeTerminal([], str(tmp_path), {}, 30, 110, lambda _: None, lambda _: None)
    agent.ready = asyncio.Event()
    mgr.agents[agent.id] = agent
    return agent


async def test_claude_paste_after_session_start_with_idle_composer_despite_redraws(tmp_path, caplog):
    import logging
    import time

    mgr = await _manager(tmp_path)
    agent = _claude_probe(tmp_path, mgr)
    caplog.set_level(logging.INFO, logger="geppetto.app")
    composer = "\r\n" + "─" * 40 + "\r\n> \r\n" + "─" * 40 + "\r\n"
    pending = asyncio.create_task(mgr._paste_when_ready(agent, "tarefa"))
    stop = False

    async def redraw():  # statusLine/spinner redesenhando sem parar: o silêncio de 1,5 s nunca ocorre
        while not stop:
            mgr._on_output(agent.id, "\x1b[2K" + composer + "esc")
            await asyncio.sleep(0.1)

    redraw_task = asyncio.create_task(redraw())
    try:
        await asyncio.sleep(0.3)
        assert not agent.terminal.written  # sem SessionStart nunca cola
        agent.ready.set()
        started = time.monotonic()
        await asyncio.wait_for(pending, 3)
        assert time.monotonic() - started < 1.2
        assert agent.terminal.written == ["\x1b[200~tarefa\x1b[201~", "\r"]
    finally:
        stop = True
        await redraw_task
        await mgr.shutdown()
    phases = [r.getMessage() for r in caplog.records if "phase=" in r.getMessage()]
    for name in ("first_output", "cli_ready", "pasted", "enter_sent"):
        assert any(f"agent probe: phase={name} +" in m for m in phases), phases


async def test_claude_paste_without_composer_still_waits_for_long_silence(tmp_path):
    mgr = await _manager(tmp_path)
    agent = _claude_probe(tmp_path, mgr)
    agent.ready.set()
    pending = asyncio.create_task(mgr._paste_when_ready(agent, "tarefa"))
    try:
        mgr._on_output(agent.id, "carregando MCP...")
        await asyncio.sleep(0.8)  # sem composer: a janela curta não basta
        assert not agent.terminal.written
        agent.last_output_at -= 3
        await asyncio.wait_for(pending, 3)
        assert agent.terminal.written[0] == "\x1b[200~tarefa\x1b[201~"
    finally:
        pending.cancel()
        await mgr.shutdown()


async def test_claude_never_pastes_while_attention_even_with_composer(tmp_path):
    mgr = await _manager(tmp_path)
    agent = _claude_probe(tmp_path, mgr)
    agent.ready.set()
    agent.attention, agent.attention_kind = True, "trust"
    pending = asyncio.create_task(mgr._paste_when_ready(agent, "tarefa"))
    try:
        mgr._on_output(agent.id, "\r\n" + "─" * 40 + "\r\n> \r\n" + "─" * 40 + "\r\n")
        agent.last_output_at -= 3
        await asyncio.sleep(0.5)
        assert not agent.terminal.written
    finally:
        pending.cancel()
        await mgr.shutdown()


async def test_spawn_batch_launches_agents_concurrently(tmp_path, fake_claude_on_path, monkeypatch):
    import time
    from core import worktree
    from geppetto_app.server import create_app

    async def slow_track(repo, run_id, track, **kw):
        await asyncio.sleep(0.3)
        p = tmp_path / "wt" / track
        p.mkdir(parents=True, exist_ok=True)
        return p

    monkeypatch.setattr(worktree, "create_track", slow_track)
    mgr = await _manager(tmp_path, max_parallel=4)
    ws = await mgr.create_workspace("w", str(tmp_path), None)
    transport = httpx.ASGITransport(app=create_app(mgr, restore=False))
    items = [{"executor": "sonnet", "prompt": f"t{i}", "isolate": True, "task_type": "small_change", "reason": "y"}
             for i in range(4)]
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as http:
        started = time.monotonic()
        resp = await http.post(f"/mcp/{ws.id}/spawn",
                               headers={"Authorization": f"Bearer {mgr.issue_agent_token(ws.orchestrator_id)}"},
                               json={"agents": items})
        elapsed = time.monotonic() - started
    assert resp.status_code == 200, resp.text
    agents = resp.json()["agents"]
    assert [a["status"] for a in agents] == ["running"] * 4, [(a["status"], a["error"]) for a in agents]
    assert elapsed < 0.9  # em série seriam >= 1,2 s
    await mgr.shutdown()


# --- WindowApi.pick_folder ------------------------------------------------------------------


class _FakeWindow:
    def __init__(self, result=None, exc=None):
        self.result, self.exc = result, exc

    def create_file_dialog(self, *a, **k):
        if self.exc:
            raise self.exc
        return self.result


def _picker(monkeypatch, platform, window, osa=None):
    from geppetto_app import desktop, proc

    monkeypatch.setattr(desktop.sys, "platform", platform)
    monkeypatch.setattr(desktop, "_activate_app_mac", lambda: None)
    calls = []

    def fake_run(argv, **k):
        calls.append(argv)
        return osa

    monkeypatch.setattr(proc, "run_hidden", fake_run)
    api = desktop.WindowApi()
    api._window = window
    return api, calls


def test_pick_folder_caminho_normalizado(monkeypatch):
    api, calls = _picker(monkeypatch, "darwin", _FakeWindow(["/tmp/proj/"]))
    assert api.pick_folder() == {"path": "/tmp/proj", "error": None}
    assert calls == []


def _clock(monkeypatch, window, duration):
    """Relógio falso: `create_file_dialog` avança `duration` s."""
    from geppetto_app import desktop

    now = [0.0]
    monkeypatch.setattr(desktop.time, "monotonic", lambda: now[0])
    orig = window.create_file_dialog

    def slow(*a, **k):
        now[0] += duration
        return orig(*a, **k)

    window.create_file_dialog = slow


def test_pick_folder_vazio_rapido_no_mac_usa_fallback(monkeypatch):
    osa = subprocess.CompletedProcess([], 0, stdout="/Users/x/proj/\n", stderr="")
    win = _FakeWindow([])
    api, calls = _picker(monkeypatch, "darwin", win, osa)
    _clock(monkeypatch, win, 0.05)
    assert api.pick_folder() == {"path": "/Users/x/proj", "error": None}
    assert calls and calls[0][0] == "osascript"


def test_pick_folder_vazio_rapido_no_windows_sem_fallback(monkeypatch):
    win = _FakeWindow([])
    api, calls = _picker(monkeypatch, "win32", win)
    _clock(monkeypatch, win, 0.05)
    assert api.pick_folder() == {"path": None, "error": None}
    assert calls == []


def test_pick_folder_cancelado_no_pywebview(monkeypatch):
    win = _FakeWindow(None)
    api, calls = _picker(monkeypatch, "darwin", win)
    _clock(monkeypatch, win, 3.0)
    assert api.pick_folder() == {"path": None, "error": None}
    assert calls == []


def test_pick_folder_excecao_cai_no_osascript(monkeypatch):
    osa = subprocess.CompletedProcess([], 0, stdout="/Users/x/proj/\n", stderr="")
    api, calls = _picker(monkeypatch, "darwin", _FakeWindow(exc=RuntimeError("boom")), osa)
    assert api.pick_folder() == {"path": "/Users/x/proj", "error": None}
    assert calls and calls[0][0] == "osascript"


def test_pick_folder_osascript_cancelado_devolve_none(monkeypatch):
    osa = subprocess.CompletedProcess([], 1, stdout="", stderr="execution error: User canceled. (-128)")
    api, _ = _picker(monkeypatch, "darwin", _FakeWindow(exc=RuntimeError("boom")), osa)
    assert api.pick_folder() == {"path": None, "error": None}


def test_pick_folder_osascript_falha_vira_erro(monkeypatch):
    osa = subprocess.CompletedProcess([], 2, stdout="", stderr="algo deu errado")
    api, _ = _picker(monkeypatch, "darwin", _FakeWindow(exc=RuntimeError("boom")), osa)
    out = api.pick_folder()
    assert out["path"] is None and "osascript" in out["error"]


def test_pick_folder_windows_nao_usa_fallback_mac(monkeypatch):
    api, calls = _picker(monkeypatch, "win32", _FakeWindow(exc=RuntimeError("boom")))
    out = api.pick_folder()
    assert out["path"] is None and "boom" in out["error"]
    assert calls == []
