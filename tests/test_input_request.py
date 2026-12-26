"""
Fim de turno por silêncio com menu/pergunta na tela: o CLI espera o usuário, não concluiu a demanda.
(geppetto_app/screen_input.py + Manager._end_turn_by_silence.)
"""

import asyncio
import os
from pathlib import Path

import pyte
import pytest

from geppetto_app import notify
from geppetto_app import manager as manager_mod
from geppetto_app.manager import Agent, Manager
from geppetto_app.screen_input import detect_input_request
from geppetto_app.settings import SettingsStore, claude_agy_fixture

FIXTURES = Path(__file__).resolve().parent / "fixtures"


@pytest.fixture(autouse=True)
def _isolated_home(tmp_path, monkeypatch):
    for key in [k for k in os.environ if k.startswith("GEPPETTO_")]:
        monkeypatch.delenv(key)
    monkeypatch.setenv("GEPPETTO_HOME", str(tmp_path / "home"))


def _fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8").replace("\n", "\r\n")


class FakeTerminal:
    def __init__(self, argv, cwd, env, rows, cols, on_output, on_exit):
        self.written: list[str] = []
        self.pid = 1

    def write(self, data):
        self.written.append(data)

    def resize(self, rows, cols):
        pass

    def kill(self):
        pass


async def _setup(tmp_path, monkeypatch, role="executor"):
    monkeypatch.setattr(manager_mod, "ATTENTION_SETTLE", 0.05)
    store = SettingsStore(tmp_path / "app.json")
    store.save(claude_agy_fixture().to_dict())
    mgr = Manager(store, base_url="http://127.0.0.1:1", token="t", terminal_factory=FakeTerminal,
                  state_path=tmp_path / "ws.json")
    await mgr.start(restore=False)
    ws = await mgr.create_workspace("w", str(tmp_path))
    mgr.agents[ws.orchestrator_id].status = "idle"
    agent = Agent(id="probe", workspace_id=ws.id, role=role, profile_id="p", provider_id="agy", adapter="generic",
                  model="m", title="probe", cwd=str(tmp_path), status="running")
    agent.screen = pyte.HistoryScreen(110, 30, history=100)
    agent.stream = pyte.Stream(agent.screen)
    agent.terminal = FakeTerminal([], str(tmp_path), {}, 30, 110, lambda _: None, lambda _: None)
    mgr.agents[agent.id] = agent
    mgr.set_ui_focus(False, ws.id)
    mgr._check_demand(ws.id)  # a sessão fica ocupada (agente rodando)
    return mgr, ws, agent


def _show(mgr, agent, screen_text: str, reset: bool = True) -> None:
    if reset:
        mgr._on_output(agent.id, "\x1b[2J\x1b[H")
    mgr._on_output(agent.id, screen_text)


# ------------------------------------------------------------------ detector
@pytest.mark.parametrize("name", ["gemini_menu_screen.txt", "agy_question_screen.txt"])
def test_detector_sees_menus_and_numbered_questions(name):
    assert detect_input_request(_fixture(name).split("\r\n"))


def test_detector_ignores_the_idle_prompt():
    # (a prosa que cita "Enter to select" é barrada pela tela ainda mudando, não pelo detector: ver abaixo)
    assert not detect_input_request(_fixture("gemini_idle_screen.txt").split("\r\n"))


@pytest.mark.parametrize("rows", [
    ["Pick one:", "Enter to select · ↑/↓ to navigate · Esc to cancel"],
    ["Use arrow keys to choose"],
    ["Continue? [y/n]"],
    ["Please type your answer below"],
    ["Press Enter to confirm"],
    ["❯ Yes", "  No"],
    ["● Dark", "○ Light"],
    ["Which file?", "1. a.py", "2. b.py"],
])
def test_detector_markers(rows):
    assert detect_input_request(rows)


@pytest.mark.parametrize("rows", [
    ["⠋ Thinking… (esc to cancel, 5s)"],  # spinner de modelo trabalhando
    ["› Ask Codex to do anything", "  ? for shortcuts      97% context left"],  # caixa ociosa do Codex
    [">"],
    ["Feito. 1. alterei o arquivo", "2. rodei os testes"],  # lista sem pergunta
    [],
])
def test_detector_ignores_non_questions(rows):
    assert not detect_input_request(rows)


# Telas ociosas reais (turno concluído): caixa de input com placeholder + linha de status/rodapé alinhada.
IDLE_SCREENS = ["codex_idle_screen.txt", "codex_idle_mcp_screen.txt", "cursor_idle_screen.txt"]


@pytest.mark.parametrize("name", IDLE_SCREENS)
def test_detector_ignores_idle_composer_screens(name):
    assert not detect_input_request(_fixture(name).split("\r\n"))


@pytest.mark.parametrize("indent", [0, 1, 2, 4])
def test_codex_idle_footer_never_looks_like_an_option(indent):
    pad = " " * indent  # o recuo do rodapé varia com a largura/versão do CLI
    rows = ["Worked for 20s • 18:17", "› Ask Codex to do anything", "",
            pad + "GPT-6-Astra low · ~/Herd/geppetto-cli · Resuma leitura do Codex",
            pad + "← for agents · ? for shortcuts"]
    assert not detect_input_request(rows)


@pytest.mark.parametrize("rows", [
    # (a) caixa ociosa na base: rodapé "? for shortcuts" / "for agents" ou placeholder, sem marcador de menu
    ["• Pronto.", "  continuação da resposta", "› Ask Codex to do anything", "  ? for shortcuts"],
    ["› Resuma a leitura", "• Vou ler.", "  Resumo curto.", "› Ask Codex to do anything", "  ← for agents"],  # eco do prompt
    # (b) placeholder de input não é opção com cursor, mesmo sem rodapé reconhecível
    ["→ Add a follow-up", "  qualquer texto alinhado"],
    ["› Type your message or @path/to/file", "  linha alinhada"],
    ['❯ Try "how does manager.py work?"', "  linha alinhada"],
    ["› Ask Claude anything", "  linha alinhada"],
    # (c) linha de status/rodapé não é opção vizinha
    ["› consertar o bug", "  GPT-6-Astra low · ~/Herd/geppetto-cli · título"],
    ["❯ consertar o bug", "  Grok 4.7 256K Medium Fast · 12%   Run Everything"],
    ["❯ consertar o bug", "  ~/Herd/geppetto-cli · main"],
    ["❯ consertar o bug", "  ~/Herd/geppetto-cli"],
    ["❯ consertar o bug", "  claude-opus · sonnet fallback"],
    # Claude Code ocioso
    ["● Pronto.", "────────", '❯ Try "fix typecheck errors"', "────────", "  ? for shortcuts"],
    ["● Pronto.", "────────", '❯ Try "fix typecheck errors"', "────────", "  ⏵⏵ accept edits on (shift+tab to cycle)"],
    ["● Pronto.", "────────", "❯ consertar o bug", "────────", "  ⏵⏵ accept edits on (shift+tab to cycle)"],
])
def test_detector_ignores_idle_composer_rules(rows):
    assert not detect_input_request(rows)


def test_detector_ignores_agy_progress_lines_that_look_like_radios():
    # tela real do agy: "○ Thought …" + "● Explored/Ran …" + "● [HH:MM:SS] … running" não são radio buttons
    rows = [
        "○ Thought for 6.6s (Reading the screen input detector)",
        "● Explored 2 files (screen_input.py, test_input_request.py)",
        "● Ran 3 commands (rtk grep, rtk read, rtk test)",
        "────────────────────────────────────────",
        "> Accept-edits mode: file edits auto-approved (shift+tab to cycle)",
        "────────────────────────────────────────",
        "● [01:11:13] rtk test .venv/bin/python -m pytest tests/ running",
        "? for shortcuts",
    ]
    assert not detect_input_request(rows)


@pytest.mark.parametrize("rows", [
    ["● Option A", "○ Option B"],
    ["● Dark", "○ Light", "? for shortcuts"],
])
def test_detector_keeps_real_radio_options_next_to_progress_filter(rows):
    assert detect_input_request(rows)


@pytest.mark.parametrize("rows", [
    # um marcador de texto explícito acima da caixa ociosa continua valendo
    ["Pick one:", "Enter to select · ↑/↓ to navigate · Esc to cancel", "› Ask Codex to do anything", "  ? for shortcuts"],
    # pergunta numerada em prosa antes da caixa ociosa (mesmo caso do agy) continua valendo
    ["Qual abordagem?", "1. Refatorar", "2. Só o bug", "› Ask Codex to do anything", "  ? for shortcuts"],
    # menus com cursor reais, sem caixa ociosa: opção "Try again" e opções numeradas com "·"
    ["❯ Try again", "  Cancel"],
    ["› 1. Refatorar · src/pay.py", "  2. Corrigir · src/pay.py"],
])
def test_detector_still_sees_real_menus_next_to_idle_hints(rows):
    assert detect_input_request(rows)


# ------------------------------------------------------------------ fim de turno
@pytest.mark.parametrize("name", ["gemini_menu_screen.txt", "agy_question_screen.txt"])
@pytest.mark.parametrize("role", ["executor", "orchestrator"])
async def test_silence_on_menu_or_question_needs_user_not_completed(tmp_path, monkeypatch, name, role):
    mgr, ws, agent = await _setup(tmp_path, monkeypatch, role)
    notified: list[tuple[str, str, bool]] = []
    monkeypatch.setattr(notify, "show", lambda t, m, urgent=False: notified.append((t, m, urgent)))
    term = agent.terminal
    _show(mgr, agent, _fixture(name))
    await mgr._end_turn_by_silence(agent)
    assert agent.attention and agent.attention_kind == "question" and agent.status == "running"
    assert agent.brief()["needs_user"] is True
    assert agent.question and ("build tool" in agent.question or "abordagem" in agent.question)
    assert len(notified) == 1 and notified[0][2] is True
    assert not any("Demanda concluída" in n[1] for n in notified)
    assert agent.denied == [] and term.written == []  # nada de Esc/DENIED_NOTE
    await mgr.shutdown()


async def test_completion_notification_returns_after_the_user_answers(tmp_path, monkeypatch):
    mgr, ws, agent = await _setup(tmp_path, monkeypatch)
    notified: list[tuple[str, str, bool]] = []
    monkeypatch.setattr(notify, "show", lambda t, m, urgent=False: notified.append((t, m, urgent)))
    monkeypatch.setattr(manager_mod, "_now", lambda: 1000.0)
    mgr._demands[ws.id].busy_started_at = 0.0  # a demanda já dura > 3 s
    _show(mgr, agent, _fixture("gemini_menu_screen.txt"))
    await mgr._end_turn_by_silence(agent)
    assert [n[2] for n in notified] == [True]
    mgr.write_input(agent.id, "\r")  # o usuário responde: sem atenção, de novo ocupado
    assert not agent.attention and agent.status == "running"
    _show(mgr, agent, _fixture("gemini_idle_screen.txt"))
    await mgr._end_turn_by_silence(agent)
    assert agent.status == "idle" and not agent.attention
    assert [n[2] for n in notified] == [True, False] and "Demanda concluída" in notified[-1][1]
    await mgr.shutdown()


async def test_idle_prompt_still_completes_the_demand(tmp_path, monkeypatch):
    mgr, ws, agent = await _setup(tmp_path, monkeypatch)
    notified: list[tuple[str, str, bool]] = []
    monkeypatch.setattr(notify, "show", lambda t, m, urgent=False: notified.append((t, m, urgent)))
    monkeypatch.setattr(manager_mod, "_now", lambda: 1000.0)
    mgr._demands[ws.id].busy_started_at = 0.0
    _show(mgr, agent, _fixture("gemini_idle_screen.txt"))
    await mgr._end_turn_by_silence(agent)
    assert agent.status == "idle" and not agent.attention
    assert len(notified) == 1 and "Demanda concluída" in notified[0][1] and notified[0][2] is False
    await mgr.shutdown()


@pytest.mark.parametrize("name", IDLE_SCREENS)
@pytest.mark.parametrize("role", ["executor", "orchestrator"])
async def test_idle_composer_screen_completes_the_demand_not_needs_user(tmp_path, monkeypatch, name, role):
    mgr, ws, agent = await _setup(tmp_path, monkeypatch, role)
    notified: list[tuple[str, str, bool]] = []
    monkeypatch.setattr(notify, "show", lambda t, m, urgent=False: notified.append((t, m, urgent)))
    monkeypatch.setattr(manager_mod, "_now", lambda: 1000.0)
    mgr._demands[ws.id].busy_started_at = 0.0
    term = agent.terminal
    _show(mgr, agent, _fixture(name))
    await mgr._end_turn_by_silence(agent)
    assert agent.status == "idle" and not agent.attention and agent.attention_kind != "question"
    assert agent.brief()["needs_user"] is False
    assert not any(n[2] for n in notified)  # nenhum aviso urgente "precisa de você"
    if role == "executor":  # o agente de prova só fecha a demanda da sessão quando é um executor
        assert len(notified) == 1 and "Demanda concluída" in notified[0][1]
    assert agent.denied == [] and term.written == []
    await mgr.shutdown()


async def test_prose_quoting_a_menu_hint_while_output_flows_does_not_fire(tmp_path, monkeypatch):
    mgr, ws, agent = await _setup(tmp_path, monkeypatch)
    monkeypatch.setattr(manager_mod, "ATTENTION_MAX_WAIT", 0.3)
    notified: list = []
    monkeypatch.setattr(notify, "show", lambda t, m, urgent=False: notified.append((t, m, urgent)))
    mgr.settings.general.idle_seconds = 3
    mgr._on_output(agent.id, _fixture("agy_prose_screen.txt"))  # a prosa cita "Enter to select" e continua saindo
    await asyncio.sleep(0.1)
    # saída recente: o watcher de silêncio não considera o turno encerrado
    assert agent.status == "running" and not agent.attention and notified == []
    await mgr.shutdown()


async def test_executor_information_menu_is_not_denied_with_esc(tmp_path, monkeypatch):
    mgr, ws, agent = await _setup(tmp_path, monkeypatch)
    monkeypatch.setattr(manager_mod, "ATTENTION_MAX_WAIT", 0.4)
    term = agent.terminal
    _show(mgr, agent, _fixture("gemini_menu_screen.txt"))
    await asyncio.sleep(1.3)  # tempo suficiente para qualquer _deny_by_screen disparar
    assert term.written == [] and agent.denied == [] and not agent.denial_pending
    await mgr._end_turn_by_silence(agent)
    assert agent.attention and term.written == [] and agent.denied == []
    await mgr.shutdown()


@pytest.mark.parametrize("rows", [
    # Tool calls + marcador ○ no resumo final com caixa ociosa na base
    ["● Bash(pytest tests/)", "○ item pendente opcional", "› Ask Codex to do anything", "  ? for shortcuts"],
    # Pensamento com ▶ seguido de texto recuado no agy com prompt emoldurado (mesmo sem ? for shortcuts)
    ["▶ Thought for 4s", "  Finished checking files.", "──────────", ">", "──────────"],
    # Prosa final citando marcadores de menu acima da caixa ociosa
    ["• Atualizei o fluxo: o prompt agora aceita [y/n] e permite select one.", "› Ask Codex to do anything", "  ? for shortcuts"],
    # Prosa do agy_prose_screen.txt concluída sobre a caixa ociosa do agy
    [
        'Para escolher uma opção, o usuário vê a dica "Enter to select" ao lado.',
        "────────────────────────────────────────",
        "> Accept-edits mode: file edits auto-approved (shift+tab to cycle)",
        "────────────────────────────────────────",
    ],
    # Rodapé de status quebrado em várias linhas empurrando o placeholder até -8
    [
        "▶ Concluído sem erros.",
        "→ Add a follow-up",
        "└──────────────────────────────────────────────────────┘",
        "Grok 4.7 256K Medium Fast · 12%",
        "Run Everything",
        "~/caminho/muito/longo/",
        "do/projeto/quebrado",
        "main",
    ],
])
def test_detector_ignores_finished_summaries_with_idle_composer(rows):
    assert not detect_input_request(rows)


# ------------------------------------------------------------------ menus com rodapé fixo, checkboxes e perguntas abertas
@pytest.mark.parametrize("rows", [
    # Codex: "97% context left" fica na barra de status mesmo com o menu aberto
    ["Qual opção?", "❯ 1. A", "  2. B", "  97% context left"],
    # agy: "shift+tab to cycle" idem
    ["Qual opção?", "❯ 1. A", "  2. B", "  Accept-edits mode (shift+tab to cycle)"],
    # pergunta aberta sem caixa de input ociosa
    ["Digite o nome do serviço:", "Qual porta deseja usar?", ">"],
    ["Qual porta deseja usar?", "──────────────────", ">", "──────────────────────"][:3],
    # checkboxes de múltipla escolha
    ["Quais módulos?", "[ ] api", "[x] ui", "[ ] docs"],
    ["Quais módulos?", "☐ api", "☒ ui"],
    # marcadores novos
    ["Pick items", "space to select, enter to confirm"],
    ["Select all that apply", "1) x"],
    ["Run it?", "Yes, proceed", "No"],
    ["Allow always for this tool"],
    # widget de menu com "? for shortcuts" visível abaixo
    ["Qual opção?", "❯ 1. A", "  2. B", "  ? for shortcuts"],
    ["Escolha", "● Opção A", "○ Opção B", "  ? for shortcuts"],
])
def test_detector_sees_menus_with_sticky_footers_checkboxes_and_open_questions(rows):
    assert detect_input_request(rows)


@pytest.mark.parametrize("rows", [
    # pergunta de cortesia seguida da caixa ociosa continua sendo fim de turno
    ["Finalizei.", "Would you like to test anything else?", "› Ask Codex to do anything", "  ? for shortcuts"],
    ["Pronto.", "Quer testar mais algo?", "──────────────────", ">", "──────────────────"],
    # último texto não é pergunta
    ["Digite o nome do serviço:", "Qual porta?", "Tudo certo.", ">"],
    # checklist num resumo, sem pergunta, com a caixa ociosa
    ["Feito:", "[x] api", "[x] ui", "› Ask Codex to do anything", "  ? for shortcuts"],
])
def test_detector_keeps_closing_questions_and_summaries_as_completed(rows):
    assert not detect_input_request(rows)


@pytest.mark.parametrize("rows", [
    ["Qual opção?", "❯ 1. A", "  2. B", "  97% context left"],
    ["Digite o nome do serviço:", "Qual porta deseja usar?", ">"],
])
async def test_idle_watch_notifies_menu_after_menu_settle_not_idle_seconds(tmp_path, monkeypatch, rows):
    mgr, ws, agent = await _setup(tmp_path, monkeypatch, "orchestrator")
    monkeypatch.setattr(manager_mod, "MENU_SETTLE", 0.3)
    notified: list[tuple[str, str, bool]] = []
    monkeypatch.setattr(notify, "show", lambda t, m, urgent=False: notified.append((t, m, urgent)))
    assert mgr.settings.general.idle_seconds >= 10
    _show(mgr, agent, "\r\n".join(rows))
    await asyncio.sleep(2.4)  # _idle_watch roda a cada 1s
    assert agent.attention and agent.attention_kind == "question" and agent.status == "running"
    assert agent.turns == 0  # o turno não foi encerrado
    assert len(notified) == 1 and notified[0][2] is True
    assert not any("Demanda concluída" in n[1] for n in notified)
    await mgr.shutdown()


async def test_pause_with_in_flight_attention_detection_stays_silent(tmp_path, monkeypatch):
    mgr, ws, agent = await _setup(tmp_path, monkeypatch, "orchestrator")
    monkeypatch.setattr(manager_mod, "ATTENTION_SETTLE", 0.3)
    notified: list = []
    notices: list = []
    monkeypatch.setattr(notify, "show", lambda t, m, urgent=False: notified.append((t, m, urgent)))
    monkeypatch.setattr(mgr, "notice", lambda msg, lvl="info": notices.append(msg))
    _show(mgr, agent, "Do you want to proceed? (y/n)\r\n")  # _detect_attention_by_screen entra em voo
    await mgr.close_workspace(ws.id)
    notified.clear()
    notices.clear()
    await asyncio.sleep(0.8)
    assert not agent.attention and notified == [] and notices == []
    await mgr._end_turn_by_silence(agent)  # corrotina em voo de fim de turno também aborta
    assert notified == [] and notices == [] and agent.turns == 0
    await mgr.shutdown()


# ------------------------------------------------------------------ telemetria (_poll_trackers)
class _FakeTracker:
    supports_session_tracking = True

    def __init__(self, found=None):
        self.found = found
        self.find_calls: list[float] = []
        self.usage_calls: list[tuple] = []

    def find_conversation(self, cwd, since, hint, exclude):
        self.find_calls.append(since)
        return self.found

    def read_usage(self, session_id, cwd=None, screen_lines=None):
        self.usage_calls.append((session_id, cwd, list(screen_lines or [])))
        return {"context_pct": 42.0, "context_size": 100000}


def _track_with(mgr, agent, monkeypatch, tracker):
    monkeypatch.setattr(manager_mod.telemetry, "get_tracker", lambda kind: tracker if kind == "fake" else None)
    agent.tracker = "fake"
    agent.created_at = 100.0
    agent.started_at = 200.0


async def test_poll_trackers_reads_usage_from_the_screen_without_a_conversation_id(tmp_path, monkeypatch):
    mgr, ws, agent = await _setup(tmp_path, monkeypatch)
    tracker = _FakeTracker(found=None)
    _track_with(mgr, agent, monkeypatch, tracker)
    _show(mgr, agent, "Composer 2\r\n42% context used\r\n")
    await mgr._poll_trackers()
    assert tracker.find_calls == [200.0, 100.0]  # tenta de novo desde a criação do agente
    assert tracker.usage_calls and tracker.usage_calls[0][0] == ""  # lê mesmo sem session_id
    assert any("42% context used" in line for line in tracker.usage_calls[0][2])
    assert agent.session_id is None and agent.usage["context_pct"] == 42.0
    await mgr.shutdown()


async def test_end_turn_by_silence_collects_usage_before_closing_the_executor(tmp_path, monkeypatch):
    mgr, ws, agent = await _setup(tmp_path, monkeypatch)
    tracker = _FakeTracker(found="conv-1")
    _track_with(mgr, agent, monkeypatch, tracker)
    data = mgr.settings.to_dict()
    data["general"]["executor_close_mode"] = "auto"
    mgr.store.save(data)
    order: list[str] = []
    monkeypatch.setattr(mgr, "_close_completed", lambda a: order.append(f"close:{bool(a.usage)}"))
    agent.result_delivered = True  # `auto` só fecha o que o orquestrador já recebeu
    _show(mgr, agent, "Terminei a tarefa.\r\n› Ask Codex to do anything\r\n  ? for shortcuts\r\n")
    await mgr._end_turn_by_silence(agent)
    assert agent.status == "idle" and agent.session_id == "conv-1"
    assert agent.usage["context_pct"] == 42.0 and order == ["close:True"]
    await mgr.shutdown()
