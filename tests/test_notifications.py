"""
Testes de notificações (geppetto_app/notify.py, sinal needs_user sem falso positivo,
transição de demanda ocupada → parada e configurações).
"""

import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from geppetto_app import notify
from geppetto_app.manager import Manager, _now
from geppetto_app.settings import SettingsStore, claude_agy_fixture, from_dict

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def _isolated_home(tmp_path, monkeypatch):
    for key in [k for k in os.environ if k.startswith("GEPPETTO_")]:
        monkeypatch.delenv(key)
    monkeypatch.setenv("GEPPETTO_HOME", str(tmp_path / "home"))
    # Runner limpo (CI) não tem os CLIs no PATH: stubs executáveis para o Manager achar `claude`/`agy`/...
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    for name in ("claude", "claude.exe", "agy", "agy.exe", "codex", "codex.exe", "cursor-agent", "cursor-agent.exe"):
        stub = bin_dir / name
        stub.write_text("#!/bin/sh\nexit 0\n")
        stub.chmod(0o755)
    monkeypatch.setenv("PATH", str(bin_dir) + os.pathsep + os.environ.get("PATH", ""))


def _settings_dict(max_parallel: int = 4) -> dict:
    data = claude_agy_fixture().to_dict()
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


async def _manager(tmp_path) -> Manager:
    FakeTerminal.instances.clear()
    store = SettingsStore(tmp_path / "app.json")
    store.save(_settings_dict())
    mgr = Manager(
        store,
        base_url="http://127.0.0.1:1",
        token="t",
        terminal_factory=FakeTerminal,
        state_path=tmp_path / "ws.json",
    )
    await mgr.start(restore=False)
    return mgr


# ------------------------------------------------------------------ Configuração
def test_settings_persists_notifications_field(tmp_path):
    store = SettingsStore(tmp_path / "app.json")
    settings = from_dict(_settings_dict())
    assert settings.general.notifications is True

    # Persiste desmarcado
    data = settings.to_dict()
    data["general"]["notifications"] = False
    store.save(data)
    reloaded = store.get()
    assert reloaded.general.notifications is False

    # Persiste marcado novamente
    data["general"]["notifications"] = True
    store.save(data)
    assert store.get().general.notifications is True


# ------------------------------------------------------------------ Parte 1: needs_user sem falso positivo
async def test_claude_prose_does_not_trigger_needs_user_after_session_start(tmp_path):
    mgr = await _manager(tmp_path)
    ws = await mgr.create_workspace("w", str(tmp_path))
    agent = await mgr.spawn(ws.id, "sonnet", "faça X")
    await mgr.on_hook(agent.id, "SessionStart", {})
    assert agent.session_started is True
    assert not agent.attention

    # Simula resumo de conclusão citando frases de atenção na tela
    mgr._on_output(agent.id, "Aqui está o resumo da tarefa:\r\nExecutamos 'Run this command?' e checamos 'Do you trust the contents of this project?'.\r\nTudo certo!\r\n")
    assert not agent.attention
    assert agent.brief()["needs_user"] is False
    assert agent.brief()["question"] == ""
    await mgr.shutdown()


async def test_claude_notification_hook_permission_prompt_triggers_attention_and_stop_clears_it(tmp_path):
    mgr = await _manager(tmp_path)
    ws = await mgr.create_workspace("w", str(tmp_path))
    agent = await mgr.spawn(ws.id, "sonnet", "faça X")
    await mgr.on_hook(agent.id, "SessionStart", {})
    await mgr.on_hook(agent.id, "UserPromptSubmit", {})

    # Executor Claude já nega permissões sozinho (PermissionRequest): permission_prompt não vira needs_user
    await mgr.on_hook(agent.id, "Notification", {"notification_type": "permission_prompt", "message": "rm -rf /x"})
    assert agent.attention is False

    # Hook Notification oficial de diálogo de elicitação
    notif_payload = {
        "notification_type": "elicitation_dialog",
        "message": "Claude precisa de permissão para rodar: rm -rf /tmp/foo",
    }
    await mgr.on_hook(agent.id, "Notification", notif_payload)
    assert agent.attention is True
    assert agent.question == "Claude precisa de permissão para rodar: rm -rf /tmp/foo"
    assert agent.brief()["needs_user"] is True
    assert agent.brief()["question"] == agent.question

    # Stop hook encerra o turno e limpa attention
    await mgr.on_hook(agent.id, "Stop", {"last_assistant_message": "Concluído"})
    assert agent.attention is False
    assert agent.question == ""
    assert agent.brief()["needs_user"] is False
    await mgr.shutdown()


async def test_claude_folder_trust_dialog_before_session_start_triggers_attention(tmp_path):
    mgr = await _manager(tmp_path)
    ws = await mgr.create_workspace("w", str(tmp_path))
    agent = await mgr.spawn(ws.id, "sonnet", "faça X")
    assert agent.session_started is False

    # Diálogo de confiança de pasta antes do SessionStart: liga attention
    mgr._on_output(agent.id, "Do you trust the contents of this project?\r\n> Yes, I trust this folder\r\n")
    assert agent.attention is True
    assert "trust" in agent.attention_tail
    await mgr.shutdown()


async def test_late_claude_notification_after_stop_does_not_trigger_needs_user(tmp_path, monkeypatch):
    mgr = await _manager(tmp_path)
    ws = await mgr.create_workspace("w", str(tmp_path))
    agent = await mgr.spawn(ws.id, "sonnet", "faça X")
    notified: list[tuple[str, str, bool]] = []
    monkeypatch.setattr(notify, "show", lambda t, m, urgent=False: notified.append((t, m, urgent)))
    mgr.set_ui_focus(False, ws.id)

    await mgr.on_hook(agent.id, "SessionStart", {})
    await mgr.on_hook(agent.id, "UserPromptSubmit", {"prompt": "faça X"})
    await mgr.on_hook(agent.id, "Stop", {"last_assistant_message": "Demanda finalizada."})
    assert agent.status == "idle" and agent.turns == 1 and not agent.attention

    # Notification atrasado após Stop não pode reativar "precisa de você"
    await mgr.on_hook(agent.id, "Notification", {"notification_type": "agent_needs_input", "message": "Atrasado"})
    assert agent.attention is False
    assert agent.brief()["needs_user"] is False
    assert not any(urgent for _, _, urgent in notified)
    await mgr.shutdown()


async def test_generic_orchestrator_closing_question_at_idle_composer_notifies_completed_not_needs_user(tmp_path, monkeypatch):
    import asyncio
    import pyte
    from geppetto_app import manager as manager_mod
    from geppetto_app.manager import Agent

    monkeypatch.setattr(manager_mod, "ATTENTION_SETTLE", 0.05)
    monkeypatch.setattr(manager_mod, "_now", lambda: 1000.0)
    mgr = await _manager(tmp_path)
    ws = await mgr.create_workspace("w", str(tmp_path))
    orch = mgr.agents[ws.orchestrator_id]
    orch.status = "idle"

    gen = Agent(
        id="orch_gen", workspace_id=ws.id, role="orchestrator", profile_id="p",
        provider_id="codex", adapter="generic", model="gpt-6", title="Orq", cwd=str(tmp_path), status="running",
    )
    gen.screen = pyte.HistoryScreen(110, 30, history=100)
    gen.stream = pyte.Stream(gen.screen)
    gen.terminal = FakeTerminal([], str(tmp_path), {}, 30, 110, lambda _: None, lambda _: None)
    mgr.agents[gen.id] = gen
    ws.orchestrator_id = gen.id

    notified: list[tuple[str, str, bool]] = []
    monkeypatch.setattr(notify, "show", lambda t, m, urgent=False: notified.append((t, m, urgent)))
    mgr.set_ui_focus(False, ws.id)
    mgr._check_demand(ws.id)
    mgr._demands[ws.id].busy_started_at = 990.0

    # Resposta final cita frase de ATTENTION_PHRASES ("Would you like to"), mas já voltou para a caixa ociosa
    mgr._on_output(
        gen.id,
        "• Finalizei a demanda.\r\n"
        "  Would you like to test anything else?\r\n"
        "Worked for 12s • 15:40\r\n"
        "› Ask Codex to do anything\r\n"
        "  ? for shortcuts\r\n",
    )
    await asyncio.sleep(0.15)
    assert gen.attention is False
    assert not any(urgent for _, _, urgent in notified)

    await mgr._end_turn_by_silence(gen)
    assert gen.status == "idle" and gen.attention is False
    assert len(notified) == 1 and "Demanda concluída" in notified[0][1] and notified[0][2] is False
    await mgr.shutdown()


async def test_generic_executor_trust_phrase_after_turn_does_not_trigger_needs_user(tmp_path, monkeypatch):
    import pyte
    from geppetto_app.manager import Agent

    mgr = await _manager(tmp_path)
    ws = await mgr.create_workspace("w", str(tmp_path))
    mgr.agents[ws.orchestrator_id].status = "idle"

    gen = Agent(
        id="ag_gen", workspace_id=ws.id, role="executor", profile_id="p",
        provider_id="agy", adapter="generic", model="m", title="Exec", cwd=str(tmp_path), status="running", turns=1,
    )
    gen.screen = pyte.HistoryScreen(110, 30, history=100)
    gen.stream = pyte.Stream(gen.screen)
    gen.terminal = FakeTerminal([], str(tmp_path), {}, 30, 110, lambda _: None, lambda _: None)
    mgr.agents[gen.id] = gen

    notified: list[tuple[str, str, bool]] = []
    monkeypatch.setattr(notify, "show", lambda t, m, urgent=False: notified.append((t, m, urgent)))
    mgr.set_ui_focus(False, ws.id)

    mgr._on_output(
        gen.id,
        "Documentei TRUST_PHRASES (do you trust / trust this folder) em docs/3-orquestracao-e-execucao.md.\r\n"
        "────────────────────────────────────────\r\n"
        "> Accept-edits mode: file edits auto-approved (shift+tab to cycle)\r\n"
        "────────────────────────────────────────\r\n",
    )
    assert gen.attention is False
    assert notified == []
    await mgr.shutdown()


# ------------------------------------------------------------------ Parte 2: Notificações
async def test_orchestrator_ask_user_question_pretooluse_notifies_and_posttooluse_clears(tmp_path, monkeypatch):
    mgr = await _manager(tmp_path)
    ws = await mgr.create_workspace("w", str(tmp_path))
    orch = mgr.agents[ws.orchestrator_id]

    notified: list[tuple[str, str, bool]] = []
    monkeypatch.setattr(notify, "show", lambda t, m, urgent=False: notified.append((t, m, urgent)))

    # Janela fora de foco / fora de vista
    mgr.set_ui_focus(False, ws.id)

    reply = await mgr.on_hook(orch.id, "PreToolUse", {
        "tool_name": "AskUserQuestion",
        "tool_input": {"question": "Qual biblioteca prefere usar?"},
    })
    # Não bloqueia nem nega a pergunta ao usuário
    assert "permissionDecision" not in reply.get("hookSpecificOutput", {})
    assert orch.attention is True
    assert orch.question == "Qual biblioteca prefere usar?"

    # Notificação disparada
    assert len(notified) == 1
    title, body, urgent = notified[0]
    assert ws.slug in title or ws.name in title
    assert "Qual biblioteca prefere usar?" in body
    assert urgent is True

    # Usuário responde: PostToolUse limpa attention
    await mgr.on_hook(orch.id, "PostToolUse", {"tool_name": "AskUserQuestion"})
    assert orch.attention is False
    assert orch.question == ""
    await mgr.shutdown()


async def test_orchestrator_pretooluse_still_denies_project_edits(tmp_path):
    mgr = await _manager(tmp_path)
    ws = await mgr.create_workspace("w", str(tmp_path))
    orch = mgr.agents[ws.orchestrator_id]

    # PreToolUse com Edit no projeto: negado
    target_file = str(tmp_path / "src" / "index.py")
    deny_reply = await mgr.on_hook(orch.id, "PreToolUse", {
        "tool_name": "Edit",
        "tool_input": {"file_path": target_file},
    })
    assert deny_reply["hookSpecificOutput"]["permissionDecision"] == "deny"

    # PreToolUse com AskUserQuestion: permitido
    allow_reply = await mgr.on_hook(orch.id, "PreToolUse", {
        "tool_name": "AskUserQuestion",
        "tool_input": {"question": "Ok?"},
    })
    assert "permissionDecision" not in allow_reply.get("hookSpecificOutput", {})
    await mgr.shutdown()


async def test_demand_completed_transition_notifies_once(tmp_path, monkeypatch):
    mgr = await _manager(tmp_path)
    ws = await mgr.create_workspace("w", str(tmp_path))
    orch = mgr.agents[ws.orchestrator_id]

    notified: list[tuple[str, str, bool]] = []
    monkeypatch.setattr(notify, "show", lambda t, m, urgent=False: notified.append((t, m, urgent)))

    mgr.set_ui_focus(False, ws.id)

    # Inicia turno do orquestrador
    await mgr.on_hook(orch.id, "UserPromptSubmit", {"prompt": "crie a demanda"})
    assert orch.status == "running"

    # Spawna 2 executores
    e1 = await mgr.spawn(ws.id, "sonnet", "tarefa 1")
    e2 = await mgr.spawn(ws.id, "sonnet", "tarefa 2")

    # Enquanto os executores estão rodando, não notifica
    assert len(notified) == 0

    # e1 nega uma ação e conclui
    await mgr.on_hook(e1.id, "PermissionRequest", {"tool_name": "Bash", "tool_input": {"command": "rm /x"}})
    await mgr.on_hook(e1.id, "Stop", {"last_assistant_message": "resultado 1"})
    assert len(notified) == 0

    # e2 conclui
    await mgr.on_hook(e2.id, "Stop", {"last_assistant_message": "resultado 2"})
    assert len(notified) == 0

    # Orquestrador conclui o turno
    await mgr.on_hook(orch.id, "Stop", {"last_assistant_message": "Demanda pronta."})

    # Notificação disparada exatamente uma vez
    assert len(notified) == 1
    title, body, urgent = notified[0]
    assert ws.slug in title or ws.name in title
    assert "Demanda concluída" in body
    assert "2 agentes" in body
    assert "1 ação negada" in body
    assert urgent is False

    # Outro evento qualquer não notifica novamente
    mgr._check_demand(ws.id)
    assert len(notified) == 1
    await mgr.shutdown()


async def test_no_demand_notification_on_initial_briefing_pronto(tmp_path, monkeypatch):
    mgr = await _manager(tmp_path)
    ws = await mgr.create_workspace("w", str(tmp_path))
    orch = mgr.agents[ws.orchestrator_id]

    notified: list[tuple[str, str, bool]] = []
    monkeypatch.setattr(notify, "show", lambda t, m, urgent=False: notified.append((t, m, urgent)))

    mgr.set_ui_focus(False, ws.id)

    # Simula resposta rápida "Pronto." inicial do briefing (sem executores e < 3 s)
    orch.turns = 1
    orch.status = "idle"
    tracker = mgr._demands.setdefault(ws.id, mgr._demands.get(ws.id) or Manager)
    tracker.busy = True
    tracker.busy_started_at = _now()
    tracker.executors_seen = set()

    mgr._check_demand(ws.id)
    assert len(notified) == 0
    await mgr.shutdown()


async def test_no_native_notification_when_in_focus_or_disabled(tmp_path, monkeypatch):
    mgr = await _manager(tmp_path)
    ws = await mgr.create_workspace("w", str(tmp_path))
    orch = mgr.agents[ws.orchestrator_id]

    notified: list[tuple[str, str, bool]] = []
    notices: list[str] = []
    monkeypatch.setattr(notify, "show", lambda t, m, urgent=False: notified.append((t, m, urgent)))
    monkeypatch.setattr(mgr, "notice", lambda msg, lvl="info": notices.append(msg))

    # Caso 1: Janela em foco e sessão visível → não dispara native notify, usa notice interno
    mgr.set_ui_focus(True, ws.id)
    await mgr.on_hook(orch.id, "PreToolUse", {
        "tool_name": "AskUserQuestion",
        "tool_input": {"question": "Pergunta em foco"},
    })
    assert len(notified) == 0
    assert any("Pergunta em foco" in n for n in notices)

    # Caso 2: Notificações desativadas nas configurações → nada é disparado
    mgr.set_ui_focus(False, ws.id)
    mgr.settings.general.notifications = False
    await mgr.on_hook(orch.id, "PreToolUse", {
        "tool_name": "AskUserQuestion",
        "tool_input": {"question": "Pergunta desativada"},
    })
    assert len(notified) == 0
    await mgr.shutdown()


# ------------------------------------------------------------------ Pausar a sessão silencia tudo
async def test_pause_session_silences_late_events_and_resume_has_no_ghost_completion(tmp_path, monkeypatch):
    mgr = await _manager(tmp_path)
    ws = await mgr.create_workspace("w", str(tmp_path))
    orch = mgr.agents[ws.orchestrator_id]
    notified: list[tuple[str, str, bool]] = []
    notices: list[str] = []
    monkeypatch.setattr(notify, "show", lambda t, m, urgent=False: notified.append((t, m, urgent)))
    monkeypatch.setattr(mgr, "notice", lambda msg, lvl="info": notices.append(msg))
    mgr.set_ui_focus(False, ws.id)

    await mgr.on_hook(orch.id, "UserPromptSubmit", {"prompt": "faça"})  # sessão ocupada
    assert orch.status == "running" and ws.id in mgr._demands
    term = orch.terminal
    await mgr.close_workspace(ws.id)
    assert ws.id not in mgr._demands and orch.terminal is None and term.killed
    notified.clear()
    notices.clear()

    # Hooks atrasados do processo que morreu e eventos em voo
    late = [
        ("Notification", {"notification_type": "permission_prompt", "message": "tarde"}),
        ("Notification", {"notification_type": "idle_prompt", "message": "tarde"}),
        ("Notification", {"message": "Claude is waiting for your input"}),
        ("PreToolUse", {"tool_name": "AskUserQuestion", "tool_input": {"question": "tarde?"}}),
        ("Stop", {"last_assistant_message": "pronto"}),
    ]
    for event, payload in late:
        assert await mgr.on_hook(orch.id, event, payload) == {}
    mgr._on_output(orch.id, "Do you trust the contents of this project?\r\n")
    mgr._notify_needs_user(ws.id, "pergunta tardia")
    mgr._check_demand(ws.id)
    assert not orch.attention and orch.question == ""
    assert notified == [] and notices == []

    # Retomar não dispara "Demanda concluída" fantasma da execução anterior
    await mgr.resume_workspace(ws.id)
    mgr._check_demand(ws.id)
    assert not any("Demanda concluída" in m for _, m, _ in notified)
    assert not any("Demanda concluída" in n for n in notices)
    await mgr.shutdown()


async def test_close_workspace_detaches_terminal_before_kill(tmp_path):
    mgr = await _manager(tmp_path)
    ws = await mgr.create_workspace("w", str(tmp_path))
    orch = mgr.agents[ws.orchestrator_id]
    seen: list[object] = []

    class Spy(FakeTerminal):
        def kill(self):
            seen.append(orch.terminal)
            super().kill()

    orch.terminal = Spy([], str(tmp_path), {}, 30, 110, lambda _: None, lambda _: None)
    orch.attention, orch.question, orch.prompt_pending = True, "q", True
    await mgr.close_workspace(ws.id)
    assert seen == [None]
    assert not orch.attention and orch.question == "" and not orch.prompt_pending
    await mgr.shutdown()


# ------------------------------------------------------------------ AskUserQuestion plural + Notification
@pytest.mark.parametrize("role", ["orchestrator", "session"])
async def test_ask_user_question_plural_format_is_extracted_and_notified(tmp_path, monkeypatch, role):
    mgr = await _manager(tmp_path)
    ws = await mgr.create_workspace("w", str(tmp_path))
    agent = mgr.agents[ws.orchestrator_id] if role == "orchestrator" else await mgr.open_session(ws.id, "claude")
    assert agent.role == role
    notified: list[tuple[str, str, bool]] = []
    monkeypatch.setattr(notify, "show", lambda t, m, urgent=False: notified.append((t, m, urgent)))
    mgr.set_ui_focus(False, ws.id)

    reply = await mgr.on_hook(agent.id, "PreToolUse", {
        "tool_name": "AskUserQuestion",
        "tool_input": {"questions": [{"question": "Qual banco usar?", "options": []},
                                     {"question": ""}, {"question": "E o cache?"}]},
    })
    assert "permissionDecision" not in reply.get("hookSpecificOutput", {})
    assert agent.attention and agent.question == "Qual banco usar? / E o cache?"
    assert len(notified) == 1 and "Qual banco usar? / E o cache?" in notified[0][1] and notified[0][2] is True

    reply = await mgr.on_hook(agent.id, "PostToolUse", {"tool_name": "AskUserQuestion"})
    assert not agent.attention and agent.question == ""
    # só o orquestrador recebe o lembrete de papel
    assert bool(reply) is (role == "orchestrator")
    await mgr.shutdown()


async def test_claude_session_gets_ask_user_hooks_but_not_edit_denial(tmp_path):
    from geppetto_app.launch import LaunchContext, claude_settings

    def hooks(role):
        ctx = LaunchContext(agent_id="a", workspace_id="w", role=role, model="m", cwd=str(tmp_path),
                            session_dir=tmp_path, base_url="http://127.0.0.1:1", token="t", permission_mode="default")
        return claude_settings(ctx)["hooks"]

    for role in ("orchestrator", "session"):
        assert [h["matcher"] for h in hooks(role)["PostToolUse"]] == ["AskUserQuestion|ExitPlanMode"]
    pre_orch = [h["matcher"] for h in hooks("orchestrator")["PreToolUse"]]
    assert pre_orch == ["Edit|Write|MultiEdit|NotebookEdit", "AskUserQuestion|ExitPlanMode"]
    assert [h["matcher"] for h in hooks("session")["PreToolUse"]] == ["AskUserQuestion|ExitPlanMode"]
    assert "PreToolUse" not in hooks("executor")


@pytest.mark.parametrize("payload,expected", [
    ({"notification_type": "permission_prompt", "message": "Permitir Bash?"}, "Permitir Bash?"),
    ({"notification_type": "idle_prompt", "message": ""}, "Aguardando sua resposta"),
    ({"notification_type": "agent_needs_input", "message": "Escolha"}, "Escolha"),
    ({"message": "Claude needs your input"}, "Claude needs your input"),
    ({"message": "Aguardando confirmação"}, "Aguardando confirmação"),
])
async def test_claude_notification_hook_variants_notify_on_running_session(tmp_path, monkeypatch, payload, expected):
    mgr = await _manager(tmp_path)
    ws = await mgr.create_workspace("w", str(tmp_path))
    orch = mgr.agents[ws.orchestrator_id]
    notified: list[tuple[str, str, bool]] = []
    monkeypatch.setattr(notify, "show", lambda t, m, urgent=False: notified.append((t, m, urgent)))
    mgr.set_ui_focus(False, ws.id)
    await mgr.on_hook(orch.id, "UserPromptSubmit", {})
    await mgr.on_hook(orch.id, "Notification", payload)
    assert orch.attention and orch.question == expected
    assert len(notified) == 1 and notified[0][2] is True
    await mgr.shutdown()


async def test_claude_notification_ignored_when_not_running_or_unrelated(tmp_path, monkeypatch):
    mgr = await _manager(tmp_path)
    ws = await mgr.create_workspace("w", str(tmp_path))
    orch = mgr.agents[ws.orchestrator_id]
    notified: list = []
    monkeypatch.setattr(notify, "show", lambda t, m, urgent=False: notified.append((t, m, urgent)))
    mgr.set_ui_focus(False, ws.id)
    await mgr.on_hook(orch.id, "SessionStart", {})  # idle, turns == 0
    await mgr.on_hook(orch.id, "Notification", {"notification_type": "permission_prompt", "message": "x"})
    assert not orch.attention
    await mgr.on_hook(orch.id, "UserPromptSubmit", {})
    await mgr.on_hook(orch.id, "Notification", {"message": "Tarefa concluída com sucesso"})
    assert not orch.attention and notified == []
    await mgr.shutdown()


# ------------------------------------------------------------------ Foco real da janela
async def test_window_active_callback_gates_in_view(tmp_path):
    mgr = await _manager(tmp_path)
    ws = await mgr.create_workspace("w", str(tmp_path))
    mgr.set_ui_focus(True, ws.id)
    assert mgr.is_in_view(ws.id)  # sem callback: só ui_focused
    mgr.window_active = lambda: False  # Cmd+Tab sem `window.blur` no JS
    assert not mgr.is_in_view(ws.id)
    mgr.window_active = lambda: True
    assert mgr.is_in_view(ws.id)
    await mgr.shutdown()


def test_desktop_app_foreground_is_failure_tolerant(monkeypatch):
    from geppetto_app import desktop

    monkeypatch.setattr(sys, "platform", "darwin")  # AppKit bloqueado pelo conftest: ImportError → True
    assert desktop._is_app_foreground() is True
    monkeypatch.setattr(sys, "platform", "linux")
    assert desktop._is_app_foreground() is True


# ------------------------------------------------------------------ Comandos por SO (subprocess mockado)
@pytest.mark.real_notify_backend
def test_os_specific_notification_commands(monkeypatch):
    calls: list[list[str]] = []

    def fake_run(cmd, *args, **kwargs):
        calls.append(cmd)
        mock = MagicMock()
        mock.returncode = 0
        return mock

    monkeypatch.setattr(subprocess, "run", fake_run)

    # 1. macOS: sempre osascript (UNUserNotificationCenter/NSUserNotificationCenter descartam em silêncio)
    monkeypatch.setattr(sys, "platform", "darwin")
    notify._macos_notify('Geppetto "App"', 'Você tem uma pergunta\\tarefa', urgent=False)
    assert len(calls) == 1
    assert calls[0][0] == "osascript"
    assert calls[0][1] == "-e"
    assert 'display notification "Você tem uma pergunta\\\\tarefa" with title "Geppetto \\"App\\""' in calls[0][2]

    # 2. Windows PowerShell toast
    calls.clear()
    monkeypatch.setattr(sys, "platform", "win32")
    notify._windows_notify("Geppetto", "Demanda concluída", urgent=False)
    assert len(calls) == 1
    assert calls[0][0] == "powershell"
    assert "-Command" in calls[0]
    assert "ToastNotification" in calls[0][-1]

    # 3. Linux notify-send
    calls.clear()
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr("shutil.which", lambda cmd: "/usr/bin/notify-send" if cmd == "notify-send" else None)
    notify._linux_notify("Geppetto", "Demanda concluída", urgent=False)
    assert len(calls) == 1
    assert calls[0] == ["notify-send", "Geppetto", "Demanda concluída"]

    calls.clear()
    notify._linux_notify("Geppetto", "Precisa de você", urgent=True)
    assert len(calls) == 1
    assert calls[0] == ["notify-send", "-u", "critical", "Geppetto", "Precisa de você"]


# ------------------------------------------------------------------ Isolamento da suíte (conftest autouse)
@pytest.mark.parametrize("platform", ["darwin", "win32", "linux"])
def test_public_show_never_reaches_the_os_under_autouse_stubs(monkeypatch, sent_notifications, platform):
    def forbidden(cmd, *args, **kwargs):
        pytest.fail(f"notificação real tentou rodar {cmd!r}")

    monkeypatch.setattr(subprocess, "run", forbidden)
    monkeypatch.setattr(notify, "run_hidden", forbidden)
    monkeypatch.setattr(subprocess, "Popen", forbidden)
    monkeypatch.setattr(sys, "platform", platform)
    monkeypatch.setattr("shutil.which", lambda cmd: "/usr/bin/notify-send")

    notify.show("Geppetto", "Demanda concluída", urgent=True)

    expected = {"darwin": "_macos_notify", "win32": "_windows_notify", "linux": "_linux_notify"}[platform]
    assert [name for name, _, _ in sent_notifications] == [expected]
    assert sent_notifications[0][1] == ("Geppetto", "Demanda concluída", True)


async def test_public_show_inside_event_loop_is_stubbed(monkeypatch, sent_notifications):
    import asyncio

    monkeypatch.setattr(notify, "run_hidden", lambda *a, **k: pytest.fail("run_hidden real"))
    notify.show("w", "Claude precisa de permissão", urgent=True)
    await asyncio.sleep(0.05)  # o executor roda _send_sync em thread
    assert len(sent_notifications) == 1
