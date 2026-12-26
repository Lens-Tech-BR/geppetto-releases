"""
Estado vivo do app: workspaces (multissessões), agentes (um CLI real num ConPTY cada), dependências
entre subagentes, usage e broadcast para a interface.

Ciclo de vida de um subagente:

    waiting ──deps ok──▶ queued ──slot livre──▶ starting ──1º prompt──▶ running ──Stop──▶ idle
       │                                                                  ▲               │
       └─dep falhou──▶ blocked                                            └─usuário digita┘
    (qualquer estado com processo) ──processo saiu──▶ exited | failed      kill ──▶ killed

`idle` é "terminou o turno, resultado disponível" — o CLI continua aberto e você pode continuar a
conversa no painel. Para Claude o fim do turno vem do hook Stop; para CLIs genéricas, de N segundos
sem saída no terminal.

Sessões: cada workspace é uma sessão de orquestrador com um slug; os CLIs abertos nela se chamam
slug-1, slug-2… Encerrar uma sessão fecha os CLIs mas guarda o histórico (workspaces.json); retomá-la
reabre o mesmo orquestrador (--resume) e deixa reabrir, um a um, os CLIs que ela usou.
"""

import asyncio
import json
import logging
import os
import re
import hashlib
import secrets
import shutil
import time
import unicodedata
from collections.abc import Callable
from copy import deepcopy
from dataclasses import asdict, dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import pyte

from . import agy, catalog, notify, quota, telemetry
from .history import MIN_SAMPLES, TaskHistory, outcome_of
from .launch import LaunchContext, build_launch, ensure_global_mcp
from .paths import home_dir, sessions_dir
from .prompts import (
    agy_briefing, compose_executor_prompt, effective_language, orchestrator_briefing, preview as prompts_preview,
    prompt_texts,
)
from .scratch import cleanup_scratch_dir, ensure_git_exclude, ensure_scratch_dir, scratch_relpath
from .screen_input import detect_input_request, has_idle_composer
from .screen_text import extract_answer
from .secure_fs import write_private_text
from .settings import (
    PRESETS,
    AppSettings,
    Profile,
    Provider,
    SettingsStore,
    is_codex,
    profile_id_for,
    resolve_command,
)
from .terminal import PtyTerminal, Terminal, build_env

logger = logging.getLogger("geppetto.app")
ORCH_TITLE = "Orquestrador · "  # prefixo do título do painel do orquestrador

# Estados em que o agente já tem uma resposta (ou nunca terá) — wait_agents retorna.
SETTLED = {"idle", "exited", "failed", "blocked", "killed"}
# Estados em que o agente ocupa um slot de paralelismo.
ACTIVE = {"starting", "running"}
# Claude: após o SessionStart, basta a caixa de input ociosa visível por PASTE_QUIET_COMPOSER s;
# sem sinal de composer, vale a janela longa (spinner/statusLine redesenhando não deve segurar a tarefa).
PASTE_QUIET_LONG = 1.5
PASTE_QUIET_COMPOSER = 0.3
PASTE_POLL = 0.1
FAILED = {"failed", "blocked", "killed"}
QUOTA_EVERY = 600  # s entre leituras automáticas da cota (agy, cursor, codex)
QUOTA_MIN_INTERVAL = 60  # s mínimos entre leituras sem force


def _orchestrator_briefing(lang: str = "", cwd: str | None = None, extra: str = "") -> str:
    """
    1º prompt dos orquestradores sem instruções nativas (Cursor, Gemini CLI). Claude e Codex recebem
    o papel como instruções nativas (`launch.py`); o `agy` recebe o briefing enxuto (`prompts.agy_briefing`)
    apontando para o `instructions.md` do MCP global.
    """
    return orchestrator_briefing(lang, cwd, extra)

SCROLLBACK_LIMIT = 2 * 1024 * 1024
PASTE_START, PASTE_END = "\x1b[200~", "\x1b[201~"


TerminalFactory = Callable[..., Terminal]

# Perguntas em que o CLI para esperando o usuário (confiança da pasta, permissão de ferramenta…).
# Comparadas sem espaços: as TUIs posicionam cada palavra com sequências de cursor
# (ex.: 'Do\x1b[5Gyou\x1b[9Gwant'), então não há espaço literal entre elas.
ATTENTION_PHRASES = (
    "trustthisfolder", "doyoutrust", "doyouwantto", "wouldyouliketo", "runthiscommand?",
    "requestingpermission", "allowonce", "(y/n)", "desejacontinuar", "desejapermitir",
    "allowthegeppettomcpserver",
)
# Pergunta de confiança da pasta: negar mataria o agente (o CLI sai), então ela continua indo ao usuário.
TRUST_PHRASES = ("trustthisfolder", "doyoutrust", "trustthecontents", "trustthefiles")
# Executor sem hook de permissão (agy…): a pergunta só é recusada depois de a tela parar de mudar por
# ATTENTION_SETTLE s (prosa do modelo que cita "do you want to" continua saindo; um diálogo real não).
ATTENTION_SETTLE = 0.8
NOTIFICATION_WAIT_WORDS = ("permission", "waiting for your input", "needs your input", "question",
                           "permissão", "aguardando")
MENU_SETTLE = 1.5  # s de tela parada até um menu/pergunta aberta (CLIs genéricas) virar "precisa de você"
ATTENTION_MAX_WAIT = 6.0
QUESTION_LINES = 14  # últimas linhas não vazias da tela que formam `question`
MAX_DENIED = 50
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[@-_]")
ATTENTION_WINDOW = 1200
# Remote Control do Claude Code (orquestradores): `/remote-control` liga e, já conectado, abre o painel
# de status que oferece desconectar. Conectado, o rodapé do Claude mostra só "/rc" (ou "rc" em outro layout;
# "/rc active" só em modo verboso); "/rc failed" e a mensagem "Remote Control disconnected" indicam desligado.
REMOTE_CONTROL_CMD = "/remote-control"
RC_GRACE = 15.0  # s depois de um toggle pela interface em que a tela não corrige o estado
RC_POLL = 0.5  # s entre uma saída e a avaliação do rodapé (no máximo uma avaliação por vez)
RC_STABLE = 1.0  # s que o estado detectado precisa se manter para virar o novo estado
RC_FOOTER_LINES = 6  # linhas não vazias abaixo da caixa de input que formam o rodapé
RC_BOTTOM_LINES = 8  # últimas linhas não vazias onde se procura "Remote Control disconnected"
_RC_TOKEN = re.compile(r"(?<![\w/-])/?rc(?:\s+active)?(?![\w-])", re.IGNORECASE)
_RC_FAILED = re.compile(r"(?<![\w/-])/?rc\s+failed", re.IGNORECASE)
_RC_TRANSIENT = re.compile(r"(?<![\w/-])/?rc\s+(?:re)?connecting", re.IGNORECASE)
_RC_DISCONNECTED = re.compile(r"remote\s+control\s+disconnected", re.IGNORECASE)
_RULE_CHARS = set("─━═-")
_BOX_CHARS = "│┃║|╭╮╰╯─━═"


def _is_rule(line: str) -> bool:
    text = line.strip()
    if len(text) >= 8 and set(text) <= _RULE_CHARS:
        return True
    return len(text) >= 8 and text[0] in "╭╰" and text[-1] in "╮╯"  # caixa arredondada


def detect_rc_state(lines: list[str]) -> bool | None:
    """
    Estado do Remote Control lido da tela renderizada do Claude: True (conectado), False (desligado) ou
    None (indeterminado: não muda nada). Olha só o rodapé, abaixo da borda inferior da caixa de input:
    token isolado `/rc` ou `rc` (ou `/rc active`) = conectado; `/rc failed` = desligado; `/rc connecting`
    / `reconnecting` = em transição (None). Sem rodapé reconhecível (diálogo na tela) ou com o usuário
    digitando um comando (`/…` na caixa: o autocomplete lista "/rc" abaixo dela) devolve None. A mensagem
    "Remote Control disconnected" nas últimas linhas, sem `/rc` no rodapé, também significa desligado.
    """
    rules = [i for i, line in enumerate(lines) if _is_rule(line)]
    if not rules:
        return None
    bottom = rules[-1]
    typed = [line.strip(_BOX_CHARS + " ").strip() for line in lines[rules[-2] + 1:bottom]] if len(rules) > 1 else []
    if any(t.lstrip("> ❯›").startswith("/") for t in typed):
        return None
    footer = [line.strip() for line in lines[bottom + 1:] if line.strip()][:RC_FOOTER_LINES]
    text = "  ".join(footer)
    if _RC_FAILED.search(text):
        return False
    if _RC_TRANSIENT.search(text):
        return None
    if _RC_TOKEN.search(text):
        return True
    recent = [line for line in lines if line.strip()][-RC_BOTTOM_LINES:]
    if any(_RC_DISCONNECTED.search(line) for line in recent):
        return False
    return None


def _provider_to_snapshot(provider: Provider) -> dict[str, Any]:
    """Cópia serializável da IA, gravada na sessão/agente para retomar sem depender das configurações atuais."""
    return asdict(provider)


def _provider_from_snapshot(data: Any) -> Provider | None:
    """Reconstrói a IA de um snapshot; None se ele não existe ou está inutilizável (nunca levanta)."""
    if not isinstance(data, dict):
        return None
    kw = deepcopy({k: v for k, v in data.items() if k in Provider.__dataclass_fields__})
    if not str(kw.get("id") or "").strip() or not str(kw.get("command") or "").strip():
        return None
    kw.setdefault("name", kw["id"])
    try:
        return Provider(**kw)
    except TypeError:
        return None


def _profile_to_snapshot(profile: Profile) -> dict[str, Any]:
    return asdict(profile)


def _profile_from_snapshot(data: Any) -> Profile | None:
    if not isinstance(data, dict):
        return None
    kw = deepcopy({k: v for k, v in data.items() if k in Profile.__dataclass_fields__})
    if not str(kw.get("provider") or "").strip():
        return None
    kw.setdefault("id", "")
    try:
        return Profile(**kw)
    except TypeError:
        return None


def _supports_remote_control(agent: "Agent", provider: Provider | None) -> bool:
    """RC é recurso do Claude Code: só o adapter `claude` (argv, hooks e slash commands do Claude Code)."""
    return agent.adapter == "claude" and (provider is None or provider.adapter == "claude")


def compact(text: str) -> str:
    """Texto visível sem sequências ANSI nem espaços, em minúsculas."""
    return "".join(ANSI_RE.sub("", text).split()).lower()


_OSC_TITLE_RE = re.compile(r"\x1b\](?:0|2);([^\x07\x1b\r\n]*)(?:\x07|\x1b\\)")
_OSC_TAIL_RE = re.compile(r"\x1b(?:\](?:[02](?:;[^\x07\x1b\r\n]*\x1b?)?)?)?$")
_OSC_BUF_LIMIT = 512
_ACTIVITY_LIMIT = 80
_ACTIVITY_SPINNER_CHARS = set("✳✻✶✢·*●○◉◎◆◇▪▫■□▲△▼▽▶▷◀◁★☆✓✔✕✖✗✘◐◓◑◒⏳⌛🔄⚡🚀🔧-–—:|•◦‣")
_GENERIC_CLI_TITLES = frozenset({
    "claude", "claude code", "codex", "gemini", "gemini cli",
    "agy", "antigravity", "cursor", "cursor agent", "opencode",
    "bash", "zsh", "sh", "fish", "pwsh", "powershell", "cmd", "cmd.exe",
})
_PATH_TITLE_RE = re.compile(r"^(?:~(?:/|\\|$)|/|\\\\|[A-Za-z]:[\\/])")
_USER_HOST_RE = re.compile(r"^[^\s@]+@[^\s:@]+(?::.*|\s+[~/\\].*)?$")


def extract_osc_titles(buf: str, data: str) -> tuple[list[str], str]:
    """Extrai títulos OSC 0/2 (`ESC ] 0|2 ; <título> BEL|ST`) preservando prefixo incompleto."""
    text = (buf or "") + (data or "")
    titles: list[str] = []
    last_end = 0
    for m in _OSC_TITLE_RE.finditer(text):
        titles.append(m.group(1))
        last_end = m.end()
    tail = text[last_end:]
    rest_match = _OSC_TAIL_RE.search(tail)
    rest = rest_match.group(0) if rest_match else ""
    if len(rest) > _OSC_BUF_LIMIT:
        rest = ""
    return titles, rest


def _is_spinner_or_space(ch: str) -> bool:
    return ch.isspace() or ("\u2800" <= ch <= "\u28ff") or ch in _ACTIVITY_SPINNER_CHARS


def clean_activity(title: str, *, cli_names: Any = (), cwd: str = "") -> str:
    """Sanitiza um título OSC para resumo de atividade; retorna '' se for genérico ou vazio."""
    if not title:
        return ""
    cleaned_chars = [
        " " if unicodedata.category(ch).startswith("C") else ch
        for ch in title
    ]
    s = " ".join("".join(cleaned_chars).split())
    while s and _is_spinner_or_space(s[0]):
        s = s[1:].lstrip()
    if not s:
        return ""

    low = s.lower()
    generics = set(_GENERIC_CLI_TITLES)
    for name in cli_names or ():
        n = str(name or "").strip().lower()
        if n:
            generics.add(n)
    if cwd:
        norm_cwd = cwd.rstrip("/\\")
        if norm_cwd:
            generics.add(norm_cwd.lower())
            base = os.path.basename(norm_cwd).strip().lower()
            if base:
                generics.add(base)

    if low in generics:
        return ""
    if _PATH_TITLE_RE.match(s) or _USER_HOST_RE.match(s):
        return ""

    if len(s) > _ACTIVITY_LIMIT:
        s = s[: _ACTIVITY_LIMIT - 1].rstrip() + "…"
    return s


def _new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(3)}"


def _now() -> float:
    return time.time()


def slugify(text: str) -> str:
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", ascii_text.lower()).strip("-")[:40]


@dataclass
class Workspace:
    """Uma sessão de orquestrador."""
    id: str
    name: str
    cwd: str
    orchestrator_profile: str
    slug: str = ""
    summary: str = ""
    created_at: float = field(default_factory=_now)
    orchestrator_id: str | None = None
    orchestrator_session_id: str | None = None  # para --resume ao reabrir o app
    open: bool = True  # False = encerrada: sem CLIs rodando, só no histórico
    closed_at: float | None = None
    seq: int = 0  # último N usado em slug-N
    # Orquestrador MARCADO na sessão quando ela nasce (ou é trocado de propósito): retomar, reabrir e relançar
    # usam isto, não o que estiver em Configurações naquele momento. O snapshot guarda perfil e IA completos
    # (inclui `env` da IA), por isso não vai em `public()`.
    orchestrator_label: str = ""
    orchestrator_provider: str = ""
    orchestrator_model: str = ""
    orchestrator_snapshot: dict[str, Any] | None = None

    def public(self) -> dict[str, Any]:
        return {
            "id": self.id, "name": self.name, "cwd": self.cwd, "slug": self.slug,
            "summary": self.summary,
            "orchestrator_profile": self.orchestrator_profile,
            "orchestrator_label": self.orchestrator_label,
            "orchestrator_provider": self.orchestrator_provider,
            "orchestrator_model": self.orchestrator_model,
            "orchestrator_id": self.orchestrator_id, "created_at": self.created_at,
            "open": self.open, "closed_at": self.closed_at,
        }

    def record(self) -> dict[str, Any]:
        return {
            **self.public(), "orchestrator_session_id": self.orchestrator_session_id,
            "orchestrator_snapshot": self.orchestrator_snapshot, "seq": self.seq,
        }


@dataclass
class Agent:
    id: str
    workspace_id: str
    role: str  # orchestrator | executor | session
    profile_id: str
    provider_id: str
    adapter: str
    model: str
    title: str
    cwd: str
    name: str = ""  # slug da sessão (orquestrador) ou slug-N (demais CLIs)
    activity: str = ""  # resumo atual extraído de títulos OSC 0/2 do terminal
    # "Nome do agente" do perfil NO MOMENTO da abertura (vazio = o perfil não tem): sobrevive a mudanças
    # de id e de rótulo do perfil; é o nome do personagem no Escritório 2D.
    profile_label: str = ""
    prompt: str | None = None
    depends_on: list[str] = field(default_factory=list)
    isolate: bool = False
    task_type: str = ""  # tipo da tarefa (taxonomia do catálogo), informado pelo orquestrador
    reason: str = ""  # por que o orquestrador escolheu este executor
    difficulty: str = ""
    retry_of: str | None = None  # agent_id da tentativa anterior desta mesma tarefa
    corrections: int = 0  # mensagens do orquestrador depois do spawn (send_to_agent)
    status: str = "waiting"
    result: str | None = None
    error: str | None = None
    branch: str | None = None
    exit_code: int | None = None
    turns: int = 0
    attention: bool = False  # o CLI está parado esperando uma resposta do usuário
    attention_kind: str = ""  # "trust" (confiança de pasta) | "question" (outra); vazio sem attention
    waiting_since: float = 0.0  # quando o attention atual começou
    attention_tail: str = ""  # janela deslizante do texto visível (compactado) p/ detectar perguntas
    question: str = ""  # texto visível da pergunta em que o CLI parou (vale enquanto `attention`)
    denied: list[dict[str, Any]] = field(default_factory=list)  # permissões negadas: {at, tool, detail, source}
    session_id: str | None = None
    created_at: float = field(default_factory=_now)
    started_at: float | None = None
    finished_at: float | None = None
    result_delivered: bool = False  # o resultado do turno já foi devolvido ao orquestrador por wait_agents
    usage: dict[str, Any] = field(default_factory=dict)
    resume_session_id: str | None = None
    prompt_hint: str | None = None  # como o prompt aparece ecoado no terminal (genéricos)
    hidden: bool = False  # painel fechado: o registro fica na lista de CLIs da sessão
    effort: str = ""  # Claude/Codex: esforço explícito da sessão ("" = padrão do CLI/modelo)
    tracker: str = ""  # "agy"/"cursor"/"codex": usage e id de conversa vêm dos arquivos locais do CLI (telemetry.py)
    session_started: bool = False  # Claude: hook SessionStart já foi recebido neste agente
    remote_control: bool = False  # orquestrador Claude com Remote Control ligado (reabre com --remote-control)
    # IA como estava ao abrir o agente: reabrir/relançar não depende de ela continuar ativa/configurada.
    # Fica só no registro (contém `env`); não vai em public() nem em brief().
    provider_snapshot: dict[str, Any] | None = None
    # runtime (não serializado)
    terminal: Terminal | None = None
    scrollback: list[str] = field(default_factory=list)
    scrollback_size: int = 0
    out_seq: int = 0  # nº do último bloco de saída; o cliente descarta 'out' já coberto pelo replay
    rows: int = 30
    cols: int = 110
    prompt_pending: bool = False
    denial_pending: bool = False  # recusa pela tela em andamento (executor sem hook de permissão)
    ready: asyncio.Event | None = None
    last_output_at: float = 0.0
    screen: Any = None
    stream: Any = None
    rc_screen: Any = None  # tela própria do orquestrador Claude, para ler o rodapé do RC
    rc_stream: Any = None
    rc_pending: bool = False  # avaliação do rodapé agendada
    phase_t0: float = 0.0  # instrumentação: início do ciclo de entrega da tarefa (spawn recebido)
    phase_last: float = 0.0
    phases_seen: set[str] = field(default_factory=set)
    rc_changed_at: float = 0.0  # último toggle do RC pela interface
    osc_buf: str = ""  # buffer curto para sequência OSC 0/2 partida entre chunks

    def public(self) -> dict[str, Any]:
        return {
            "id": self.id, "workspace_id": self.workspace_id, "role": self.role,
            "profile_id": self.profile_id, "profile_label": self.profile_label,
            "provider_id": self.provider_id, "adapter": self.adapter,
            "model": self.model, "effort": self.effort, "title": self.title, "name": self.name,
            "activity": self.activity, "cwd": self.cwd,
            "prompt": self.prompt, "hidden": self.hidden,
            "depends_on": self.depends_on, "isolate": self.isolate, "status": self.status,
            "task_type": self.task_type, "reason": self.reason, "difficulty": self.difficulty,
            "retry_of": self.retry_of, "corrections": self.corrections,
            "result": self.result, "error": self.error, "branch": self.branch,
            "exit_code": self.exit_code, "turns": self.turns, "session_id": self.session_id,
            "attention": self.attention, "question": self.question if self.attention else "",
            "attention_kind": self.attention_kind if self.attention else "",
            "waiting_since": self.waiting_since if self.attention else None,
            "denied": self.denied, "remote_control": self.remote_control,
            "created_at": self.created_at, "started_at": self.started_at,
            "finished_at": self.finished_at, "usage": self.usage,
        }

    def record(self) -> dict[str, Any]:
        """O que sobrevive ao fechamento do app (sem terminal nem scrollback)."""
        data = self.public()
        data.pop("attention", None)
        data.pop("question", None)
        data.pop("attention_kind", None)
        data.pop("waiting_since", None)
        return {**data, "tracker": self.tracker, "provider_snapshot": self.provider_snapshot}

    @classmethod
    def from_record(cls, data: dict[str, Any]) -> "Agent":
        known = set(cls.__dataclass_fields__)
        agent = cls(**{k: v for k, v in data.items() if k in known})
        if agent.status == "idle" or agent.status not in SETTLED:  # o processo não existe mais
            agent.status = "exited" if agent.started_at else "killed"
        return agent

    def brief(self) -> dict[str, Any]:
        """O que o orquestrador vê via MCP."""
        return {
            "agent_id": self.id, "name": self.name, "title": self.title, "activity": self.activity,
            "executor": self.profile_id,
            "task_type": self.task_type, "status": self.status, "result": self.result, "error": self.error,
            "branch": self.branch, "cwd": self.cwd,
            "needs_user": self.attention,  # parado numa pergunta (o orquestrador a descreve no chat)
            "question": self.question if self.attention else "",
            "attention_kind": self.attention_kind if self.attention else "",
            "waiting_since": self.waiting_since if self.attention else None,
            "denied": [{"tool": d.get("tool", ""), "detail": d.get("detail", "")} for d in self.denied],
        }


@dataclass
class DemandTracker:
    """Acompanha o ciclo de ocupação de uma sessão para notificar a conclusão da demanda."""
    busy: bool = False
    busy_started_at: float = 0.0
    executors_seen: set[str] = field(default_factory=set)


class Manager:
    def __init__(
        self,
        store: SettingsStore,
        base_url: str = "",
        token: str = "",
        terminal_factory: TerminalFactory | None = None,
        state_path: Path | None = None,
    ):
        self.store = store
        self.base_url = base_url
        self.token = token  # só identifica a execução (o app desktop o usa de base); nenhuma rota de agente o aceita
        # Token POR AGENTE (só em memória): sha256(token) -> agent_id. Nunca em public()/brief()/record()/logs.
        self._agent_tokens: dict[str, str] = {}
        self.terminal_factory = terminal_factory or PtyTerminal
        self.state_path = state_path or (home_dir() / "workspaces.json")
        self.ledger_path = self.state_path.with_name("usage-ledger.json")
        self.history = TaskHistory(self.state_path.with_name("history.sqlite"))
        self._tracked: dict[str, dict[str, Any]] = {}  # última linha gravada no histórico, por agente
        self.workspaces: dict[str, Workspace] = {}
        self.agents: dict[str, Agent] = {}
        self._launching: set[str] = set()  # ids em _launch (evita lançar duas vezes em _pump reentrante)
        self.clients: set[asyncio.Queue] = set()
        self.rate_limits: dict[str, Any] = {}
        self.ledger: dict[str, float] = self._load_ledger()
        self.detected: dict[str, Any] = {"providers": {}, "presets": [], "scanning": False}
        self.loop: asyncio.AbstractEventLoop | None = None
        self._changed = asyncio.Condition()
        self._idle_task: asyncio.Task | None = None
        self._demands: dict[str, DemandTracker] = {}
        self.ui_focused: bool = True
        # Primeiro plano real do SO (desktop.py). None (testes) = só vale `ui_focused`.
        self.window_active: Callable[[], bool] | None = None
        self.active_workspace_id: str | None = None
        # Cota do agy por IA (ProviderQuota), lida pelo `/usage` do próprio agy (ver agy.read_quota).
        self.quota: dict[str, dict[str, Any]] = {}
        self._quota_locks: dict[str, asyncio.Lock] = {}
        self._quota_task: asyncio.Task | None = None
        self._quota_bg: set[str] = set()  # IAs com releitura de janela renovada em andamento
        self._quota_tasks: set[asyncio.Task] = set()
        # Licença: sem `license_manager` (testes unitários do Manager) tudo conta como licenciado.
        # Com ele (create_app), nada abre CLI/RC enquanto `license_valid` for False.
        self.license_manager: Any = None
        self.license_summary: dict[str, Any] | None = None
        self.license_valid: bool = False
        self.license_checked: bool = False
        self.latest_update: dict[str, Any] | None = None
        self.updater: Any = None  # SelfUpdater (create_app): update in-app
        self.request_exit: Callable[[], None] | None = None  # o desktop pede o encerramento normal do app
        # Captura silenciosa só da janela do Geppetto (desktop.py): (largura máx.) -> PNG ou None. None = sem webview.
        self.capture_window: Callable[[int], bytes | None] | None = None
        # Diálogos nativos (desktop.py) chamados pela API local: a CSP sem 'unsafe-eval' quebra a ponte JS do pywebview.
        self.pick_folder: Callable[[], dict[str, str | None]] | None = None
        self.open_url: Callable[[str], bool] | None = None
        self.agents_export_dir: Path | None = None  # None = ~/Documents/geppetto-export-orca (testes trocam)
        self.pending_notices: list[dict[str, Any]] = []  # avisos de boot, entregues ao primeiro cliente

    # ------------------------------------------------------------------ licença
    def is_licensed(self) -> bool:
        return self.license_manager is None or self.license_valid

    def set_license_state(self, status: dict[str, Any]) -> bool:
        """Guarda o resumo público da licença; devolve True se ela estava inválida e agora vale."""
        was = self.license_valid
        self.license_valid = bool(status.get("valid"))
        self.license_checked = True
        if self.license_manager is not None:
            self.license_summary = self.license_manager.public_event(status)["license"]
        return self.license_valid and not was

    async def ensure_open_orchestrators(self) -> None:
        """Sobe (--resume) o orquestrador das sessões abertas que ainda estão sem CLI vivo."""
        if not self.is_licensed():
            return
        for ws in list(self.workspaces.values()):
            if not ws.open:
                continue
            try:
                await self.start_orchestrator(ws.id, resume=True)
            except Exception as exc:  # noqa: BLE001
                self.notice(self._t(f"Sessão {ws.slug}: {exc}", f"Session {ws.slug}: {exc}"), "error")
        self._save_state()

    async def suspend_for_license(self) -> None:
        """Licença perdida: encerra todos os CLIs vivos (inclusive Remote Control); as sessões ficam salvas."""
        stopped = False
        for agent in list(self.agents.values()):
            if not agent.terminal:
                continue
            stopped = True
            if agent.status in ("waiting", "queued"):
                agent.status, agent.error = "killed", self._t("Licença inativa.", "License inactive.")
            elif agent.status in ACTIVE or agent.status == "idle":
                agent.status = "exited"  # já fixa o estado: o _on_exit assíncrono não o sobrescreve
            try:
                agent.terminal.kill()
            except Exception:  # noqa: BLE001
                logger.warning("falha ao encerrar %s na suspensão", agent.id)
            self._emit_agent(agent)
        self._save_state()
        if stopped:  # só avisa se algo foi de fato encerrado (evita repetir a cada checagem)
            self.notice(self._t("Licença inativa: sessões encerradas.", "License inactive: sessions ended."), "error")
            notify.show(self._t("Geppetto — Licença inativa", "Geppetto — License inactive"),
                        self._t("O acesso foi encerrado porque a licença expirou, foi revogada ou este dispositivo foi liberado.",
                                "Access was ended because the license expired, was revoked or this device was released."),
                        urgent=True)

    # ------------------------------------------------------------------ ciclo de vida
    async def start(self, restore: bool = True) -> None:
        self.loop = asyncio.get_running_loop()
        self._idle_task = asyncio.create_task(self._idle_watch())
        self._quota_task = asyncio.create_task(self._quota_watch())
        if restore:
            await self._restore()
            asyncio.create_task(self.scan())
        self._prune_stale_sessions()

    @staticmethod
    def _cleanup_session_dir(agent_id: str) -> None:
        """Remove a pasta de sessão de um agente dentro de `sessions_dir()`, validando com resolve+is_relative_to."""
        if not agent_id or agent_id in (".", "..") or "/" in agent_id or "\\" in agent_id:
            return
        base = sessions_dir().resolve()
        target = (base / agent_id).resolve()
        if target == base or not target.is_relative_to(base):
            return
        if target.is_dir():
            shutil.rmtree(target, ignore_errors=True)

    def _prune_stale_sessions(self, max_age_seconds: float = 7 * 24 * 3600) -> None:
        """Remove pastas em `sessions/` com mtime > 7 dias que não pertençam a nenhum agente vivo/persistido."""
        base = sessions_dir().resolve()
        cutoff = time.time() - max_age_seconds
        keep_ids = set(self.agents.keys())
        keep_ids.update(w.orchestrator_id for w in self.workspaces.values() if w.orchestrator_id)
        try:
            entries = list(base.iterdir())
        except OSError:
            return
        for entry in entries:
            if entry.is_symlink() or not entry.is_dir():
                continue
            resolved = entry.resolve()
            if resolved == base or not resolved.is_relative_to(base):
                continue
            if entry.name in keep_ids:
                continue
            try:
                if entry.stat().st_mtime < cutoff:
                    shutil.rmtree(resolved, ignore_errors=True)
            except OSError:
                continue

    async def shutdown(self) -> None:
        for task in (self._idle_task, self._quota_task, *self._quota_tasks):
            if task:
                task.cancel()
        await self._rescue_sessions()
        self._save_state()
        for agent in list(self.agents.values()):
            if agent.terminal:
                agent.terminal.kill()

    async def _rescue_sessions(self, workspace_id: str | None = None) -> None:
        """Última tentativa de achar o id da conversa dos CLIs rastreados sem `session_id` (sessões curtas)."""
        for agent in list(self.agents.values()):
            if (telemetry.get_tracker(agent.tracker) and not agent.session_id and agent.started_at
                    and (workspace_id is None or agent.workspace_id == workspace_id)):
                await self._resolve_session(agent, self.workspaces.get(agent.workspace_id))

    def _claimed_sessions(self, kind: str, skip_orchestrator: str | None = None) -> set[str]:
        claimed = {a.session_id for a in self.agents.values() if a.tracker == kind and a.session_id}
        claimed |= {w.orchestrator_session_id for w in self.workspaces.values()
                    if w.orchestrator_session_id and w.orchestrator_id != skip_orchestrator}
        return claimed

    async def _resolve_session(self, agent: Agent, ws: Workspace | None = None) -> str | None:
        """Recupera o id da conversa de um agente rastreado (agy, cursor, codex) que ainda não o tem."""
        tele = telemetry.get_tracker(agent.tracker)
        if not tele:
            return agent.session_id
        known = agent.session_id or (ws.orchestrator_session_id if ws and agent.role == "orchestrator" else None)
        if known:
            return agent.session_id
        claimed = self._claimed_sessions(agent.tracker)
        since = agent.started_at or agent.created_at
        sid = await asyncio.to_thread(tele.find_conversation, agent.cwd, since, agent.prompt_hint, claimed)
        if not sid and agent.started_at and agent.created_at and agent.started_at > agent.created_at:
            sid = await asyncio.to_thread(
                tele.find_conversation, agent.cwd, agent.created_at, agent.prompt_hint, claimed)
        if sid:
            agent.session_id = sid
            if agent.role == "orchestrator" and ws:
                ws.orchestrator_session_id = sid
        return agent.session_id

    # compatibilidade com chamadores antigos
    _rescue_agy_sessions = _rescue_sessions
    _resolve_agy_session = _resolve_session

    @property
    def settings(self) -> AppSettings:
        return self.store.get()

    # ------------------------------------------------------------------ broadcast
    def subscribe(self) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue(maxsize=20000)
        self.clients.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue) -> None:
        self.clients.discard(queue)

    def broadcast(self, message: dict[str, Any]) -> None:
        for queue in list(self.clients):
            try:
                queue.put_nowait(message)
            except asyncio.QueueFull:
                # Cliente lento é desconectado (ele reconecta e re-anexa pelo scrollback);
                # nunca bloqueia os terminais.
                self.clients.discard(queue)
                try:
                    queue.get_nowait()  # abre espaço para o aviso de encerramento
                except asyncio.QueueEmpty:
                    pass
                queue.put_nowait({"type": "__overflow__"})

    def snapshot(self) -> dict[str, Any]:
        return {
            "type": "snapshot",
            "workspaces": [w.public() for w in self.workspaces.values()],
            "agents": [a.public() for a in self.agents.values()],
            "usage": self.usage_summary(),
            "settings": self.settings.to_dict(),
            "settings_path": str(self.store.path),
            "detected": self.detected,
            "task_types": catalog.task_type_labels(self._lang()),
            "cli_efforts": catalog.cli_efforts(self._lang()),
            "license": self.license_summary,
            "update_available": self.latest_update,
            "native_dialogs": self.pick_folder is not None,
        }

    def localized_payload(self, language: str | None = None) -> dict[str, Any]:
        """Dados do backend sujeitos a idioma (rótulos de tipos de tarefa e notas de effort) no idioma pedido."""
        lang = effective_language(language) if language else self._lang()
        return {"task_types": catalog.task_type_labels(lang), "cli_efforts": catalog.cli_efforts(lang)}

    def reemit_if_language_changed(self, previous_lang: str) -> bool:
        """Após salvar as configurações: se o idioma mudou, reenvia o snapshot (sem re-anexar terminais) a todos os clientes."""
        if self._lang() == previous_lang:
            return False
        self.broadcast({**self.snapshot(), "relang": True})
        return True

    async def _notify(self) -> None:
        async with self._changed:
            self._changed.notify_all()

    def set_ui_focus(self, focused: bool, workspace_id: str | None) -> None:
        self.ui_focused = bool(focused)
        if workspace_id is not None:
            self.active_workspace_id = workspace_id

    def is_in_view(self, workspace_id: str) -> bool:
        """Indica se a janela está em foco e com a sessão informada aberta na tela."""
        focused = self.ui_focused and (self.window_active is None or self.window_active())
        return focused and self.active_workspace_id == workspace_id

    def _check_demand(self, workspace_id: str) -> None:
        ws = self.workspaces.get(workspace_id)
        if not ws or not ws.open:
            return
        tracker = self._demands.setdefault(workspace_id, DemandTracker())
        orch = self.agents.get(ws.orchestrator_id) if ws.orchestrator_id else None
        executors = [a for a in self.agents.values() if a.workspace_id == workspace_id and a.role == "executor"]

        orch_busy = orch is not None and orch.status in ACTIVE
        executors_busy = any(
            a.status in ("waiting", "queued", "starting", "running") or a.attention
            for a in executors
        )
        is_busy = orch_busy or executors_busy

        if is_busy:
            if not tracker.busy:
                tracker.busy = True
                tracker.busy_started_at = _now()
                tracker.executors_seen = set()
            for a in executors:
                if a.status in ("waiting", "queued", "starting", "running") or a.result is not None:
                    tracker.executors_seen.add(a.id)
            return

        # A sessão está agora parada (idle / settled)
        if tracker.busy:
            tracker.busy = False
            duration = _now() - tracker.busy_started_at
            had_executors = len(tracker.executors_seen) > 0
            is_initial = bool(orch and orch.turns <= 1 and not had_executors and duration < 3.0)
            if not is_initial and (had_executors or duration >= 3.0):
                self._notify_demand_completed(ws, tracker)

    @staticmethod
    def _workspace_notify_title(ws: Workspace) -> str:
        if ws.summary:
            return ws.summary
        return f"{ws.slug} · {ws.name}" if (ws.slug and ws.slug != ws.name) else (ws.slug or ws.name)

    def _notify_demand_completed(self, ws: Workspace, tracker: DemandTracker) -> None:
        title = self._workspace_notify_title(ws)
        num_agents = len(tracker.executors_seen)
        denied_count = sum(len(self.agents[aid].denied) for aid in tracker.executors_seen if aid in self.agents)
        parts = [self._t("Demanda concluída", "Demand completed")]
        if num_agents > 0:
            parts.append(f"{num_agents} " + self._t("agente", "agent") + ("s" if num_agents > 1 else ""))
        if denied_count > 0:
            parts.append(self._t(f"{denied_count} ação negada" if denied_count == 1 else f"{denied_count} ações negadas",
                                 f"{denied_count} action denied" if denied_count == 1 else f"{denied_count} actions denied"))
        body = " · ".join(parts)

        if self.settings.general.notifications:
            if self.is_in_view(ws.id):
                self.notice(f"{title}: {body}", "info")
            else:
                notify.show(title, body, urgent=False)

    def _notify_needs_user(self, workspace_id: str, question: str) -> None:
        ws = self.workspaces.get(workspace_id)
        if not ws or not ws.open:
            return
        title = self._workspace_notify_title(ws)
        clean_q = " ".join((question or "").split())
        body = clean_q[:140] if clean_q else self._t("Precisa de você", "Needs you")

        if self.settings.general.notifications:
            if self.is_in_view(ws.id):
                self.notice(f"{title}: {body}", "warning")
            else:
                notify.show(title, body, urgent=True)

    def trust_wait_remaining(self, agent: Agent) -> float:
        """Segundos que o usuário ainda tem para aceitar a confiança de pasta no painel (0 = sem graça)."""
        if not (agent.attention and agent.attention_kind == "trust"):
            return 0.0
        grace = max(0, int(getattr(self.settings.general, "trust_wait_seconds", 0) or 0))
        return max(0.0, agent.waiting_since + grace - _now()) if grace else 0.0

    def _emit_agent(self, agent: Agent) -> None:
        if agent.attention:
            if not agent.waiting_since:
                agent.waiting_since = _now()
            if not agent.attention_kind:
                agent.attention_kind = "question"
        else:
            agent.waiting_since = 0.0
            agent.attention_kind = ""
        self.broadcast({"type": "agent", "agent": agent.public()})
        self._track(agent)
        self._check_demand(agent.workspace_id)
        if self.loop:
            self.loop.create_task(self._notify())

    def _track(self, agent: Agent) -> None:
        """Grava a tarefa no histórico: executores abertos pelo orquestrador (com task_type)."""
        if agent.role != "executor" or not agent.task_type:
            return
        outcome = outcome_of(agent.status, agent.result is not None)
        final = outcome != "running"
        row = {
            "agent_id": agent.id, "workspace_id": agent.workspace_id, "executor": agent.profile_id,
            "provider": agent.provider_id, "model": agent.model, "task_type": agent.task_type,
            "difficulty": agent.difficulty, "title": agent.title, "reason": agent.reason,
            "retry_of": agent.retry_of, "outcome": outcome, "corrections": agent.corrections,
            "created_at": agent.created_at, "started_at": agent.started_at,
            "finished_at": agent.finished_at if final else None,
            "duration_s": agent.finished_at - agent.started_at
            if final and agent.started_at and agent.finished_at else None,
            "cost_usd": _num(agent.usage.get("cost_usd")),
            "tokens_in": agent.usage.get("tokens_in"), "tokens_out": agent.usage.get("tokens_out"),
        }
        if self._tracked.get(agent.id) != row:
            self._tracked[agent.id] = row
            self.history.record(row)

    def notice(self, text: str, level: str = "info") -> None:
        self.broadcast({"type": "notice", "level": level, "text": text})

    # ------------------------------------------------------------------ workspaces
    async def create_workspace(
        self, name: str, cwd: str, orchestrator_profile: str | None = None, slug: str = "",
    ) -> Workspace:
        settings = self.settings
        profile = settings.orchestrator(orchestrator_profile or settings.general.default_orchestrator)
        if not profile:
            raise ValueError(self._t("Configure pelo menos um orquestrador em Configurações → Papéis.", "Configure at least one orchestrator in Settings → Roles."))
        provider = self._provider(settings, profile.provider)  # sessão NOVA: exige IA configurada e ativa
        path = Path(cwd).expanduser()
        if not path.is_dir():
            raise ValueError(self._t(f"Diretório não existe: {cwd}", f"Directory does not exist: {cwd}"))
        name = name.strip() or path.name
        slug = slugify(slug or name) or "sessao"
        if any(w.slug == slug for w in self.workspaces.values()):
            raise ValueError(self._t(f"Já existe uma sessão com o slug '{slug}'. Escolha outro.", f"A session with slug '{slug}' already exists. Pick another."))
        ws = Workspace(id=_new_id("ws"), name=name, cwd=str(path.resolve()),
                       orchestrator_profile=profile.id, slug=slug)  # id antigo já vem resolvido pelos aliases
        self._stamp_orchestrator(ws, profile, provider)
        self.workspaces[ws.id] = ws
        self.broadcast({"type": "workspace", "workspace": ws.public()})
        await self.start_orchestrator(ws.id)
        self._save_state()
        return ws

    def _stamp_orchestrator(self, ws: Workspace, profile: Profile, provider: Provider) -> None:
        """Marca na sessão o orquestrador escolhido (perfil + IA completos): daqui em diante ela não depende
        mais de `settings.orchestrators`/`settings.providers` para retomar."""
        ws.orchestrator_profile = profile.id
        ws.orchestrator_label = (profile.label or "").strip()
        ws.orchestrator_provider = provider.id
        ws.orchestrator_model = profile.model
        ws.orchestrator_snapshot = {
            "profile": _profile_to_snapshot(profile), "provider": _provider_to_snapshot(provider),
        }

    def _preset_provider(self, provider_id: str) -> Provider | None:
        return next((deepcopy(p) for p in PRESETS if p.id == provider_id), None)

    def _rescue_moved_binary(self, provider: Provider) -> Provider:
        """Snapshot cujo executável sumiu do lugar: se a IA configurada (mesmo adaptador) acha o CLI, usa ela."""
        configured = self.settings.provider(provider.id)
        if (resolve_command(provider.command) is None and configured is not None
                and configured.adapter == provider.adapter and resolve_command(configured.command) is not None):
            return configured
        return provider

    def _resolve_workspace_orchestrator(self, ws: Workspace, resume: bool = False) -> tuple[Profile, Provider]:
        """Perfil + IA do orquestrador de uma sessão SEM agente orquestrador: snapshot marcado → configurações
        atuais → inferência do estado legado (id `<ia>-<modelo>[-<effort>]`)."""
        settings = self.settings
        snap = ws.orchestrator_snapshot if isinstance(ws.orchestrator_snapshot, dict) else {}
        profile, provider = _profile_from_snapshot(snap.get("profile")), _provider_from_snapshot(snap.get("provider"))
        if profile and provider:
            if not profile.id:
                profile.id = ws.orchestrator_profile
            return profile, self._rescue_moved_binary(provider)
        configured = settings.orchestrator(ws.orchestrator_profile)
        if configured:
            if resume:
                provider = settings.provider(configured.provider) or self._preset_provider(configured.provider)
                if not provider:
                    raise ValueError(f"IA '{configured.provider}' não está configurada.")
            else:
                provider = self._provider(settings, configured.provider)
            return configured, provider
        inferred = self._infer_legacy_orchestrator(ws)
        if inferred:
            return inferred
        raise ValueError(self._t(f"Orquestrador '{ws.orchestrator_profile}' não existe mais nas configurações.", f"Orchestrator '{ws.orchestrator_profile}' no longer exists in the settings."))

    def _infer_legacy_orchestrator(self, ws: Workspace) -> tuple[Profile, Provider] | None:
        pool = [*self.settings.providers, *PRESETS]
        profile_id = ws.orchestrator_profile or ""
        found: Provider | None = None
        if ws.orchestrator_provider:
            found = next((p for p in pool if p.id == ws.orchestrator_provider), None)
        if not found:
            candidates = [p for p in pool if profile_id == p.id or profile_id.startswith(p.id + "-")]
            found = max(candidates, key=lambda p: len(p.id), default=None)
        if not found:
            return None
        provider = deepcopy(found)
        cli = catalog.CLI_INFO.get(catalog.cli_key(provider.command, provider.adapter, provider.id))
        levels = cli.effort.levels if cli and cli.effort.mode == "flag" else ()
        rest = profile_id[len(provider.id) + 1:] if profile_id.startswith(provider.id + "-") else ""
        model, effort = ws.orchestrator_model or rest or "default", ""
        if ws.orchestrator_model:
            base = profile_id_for(provider.id, ws.orchestrator_model)
            suffix = profile_id[len(base) + 1:] if profile_id.startswith(base + "-") else ""
            if suffix in levels:
                effort = suffix
        else:
            head, _, tail = rest.rpartition("-")
            if head and tail in levels:
                model, effort = head, tail
        return Profile(id=profile_id, provider=provider.id, model=model, label=ws.orchestrator_label,
                       effort=effort), provider

    async def start_orchestrator(self, workspace_id: str, resume: bool = False) -> Agent:
        ws = self._workspace(workspace_id)
        if ws.orchestrator_id and ws.orchestrator_id in self.agents:
            old = self.agents[ws.orchestrator_id]
            if old.terminal and old.status not in ("exited", "failed", "killed"):
                return old
            # O orquestrador já está marcado na sessão: reabre o MESMO, sem consultar as configurações.
            return await self.reopen(old.id, resume=resume)
        profile, provider = self._resolve_workspace_orchestrator(ws, resume=resume)
        self._stamp_orchestrator(ws, profile, provider)
        agent = self._new_agent(ws, "orchestrator", profile, provider, title=ORCH_TITLE + (profile.label or profile.id))
        tele = telemetry.get_tracker(agent.tracker)
        if resume and not ws.orchestrator_session_id and tele:
            claimed = self._claimed_sessions(agent.tracker)
            sid = await asyncio.to_thread(tele.find_conversation, ws.cwd, ws.created_at, None, claimed)
            if sid:
                ws.orchestrator_session_id = agent.session_id = sid
        agent.resume_session_id = ws.orchestrator_session_id if resume else None
        if agent.resume_session_id:
            agent.session_id = agent.resume_session_id
        ws.orchestrator_id = agent.id
        self.broadcast({"type": "workspace", "workspace": ws.public()})
        await self._launch(agent)
        return agent

    async def close_workspace(self, workspace_id: str) -> None:
        """Encerra a sessão: fecha todos os CLIs, mas guarda o histórico para retomar depois."""
        ws = self._workspace(workspace_id)
        ws.open, ws.closed_at = False, _now()
        self._demands.pop(ws.id, None)  # `busy` preso dispararia um "Demanda concluída" fantasma
        for agent in [a for a in self.agents.values() if a.workspace_id == ws.id]:
            if agent.role == "executor":
                cleanup_scratch_dir(agent.cwd, agent.id)
            if agent.status in ("waiting", "queued"):
                agent.status, agent.error = "killed", self._t("Sessão encerrada antes de iniciar.", "Session closed before starting.")
            elif agent.status in ACTIVE or agent.status == "idle":
                agent.status = "exited"
            agent.hidden = agent.role != "orchestrator"
            self.revoke_agent_token(agent.id)
            if agent.terminal and telemetry.get_tracker(agent.tracker) and agent.started_at:
                try:  # última coleta de usage enquanto a tela ainda existe
                    await self._poll_agent_tracker(agent)
                except Exception:  # noqa: BLE001
                    logger.exception("falha na coleta final de usage de %s", agent.name)
            term = agent.terminal
            # Zera a atenção e desanexa o terminal ANTES de matar: corrotinas em voo (detecção por tela,
            # captura de pergunta, negação, fim de turno) veem `not agent.terminal` e abortam sem avisar.
            agent.attention, agent.attention_tail, agent.question = False, "", ""
            agent.denial_pending = agent.prompt_pending = False
            agent.terminal = None
            if term:
                term.kill()
            self._cleanup_session_dir(agent.id)
            self._emit_agent(agent)
        self.broadcast({"type": "workspace", "workspace": ws.public()})
        await self._rescue_sessions(ws.id)
        self._save_state()
        await self._pump()

    async def resume_workspace(self, workspace_id: str) -> Workspace:
        """Reabre uma sessão encerrada: o mesmo orquestrador, continuando a conversa."""
        ws = self._workspace(workspace_id)
        if not Path(ws.cwd).is_dir():
            raise ValueError(self._t(f"A pasta da sessão não existe mais: {ws.cwd}", f"The session folder no longer exists: {ws.cwd}"))
        was_open, was_closed_at = ws.open, ws.closed_at
        ws.open, ws.closed_at = True, None
        self.broadcast({"type": "workspace", "workspace": ws.public()})
        try:
            await self.start_orchestrator(ws.id, resume=True)
        except Exception:
            ws.open, ws.closed_at = was_open, was_closed_at  # não deixa a sessão aberta sem orquestrador vivo
            self.broadcast({"type": "workspace", "workspace": ws.public()})
            raise
        self._save_state()
        return ws

    async def forget_workspace(self, workspace_id: str) -> None:
        """Apaga a sessão do histórico (encerra os CLIs se ainda estiver aberta)."""
        ws = self._workspace(workspace_id)
        if ws.open:
            await self.close_workspace(ws.id)
        for agent in [a for a in self.agents.values() if a.workspace_id == ws.id]:
            if agent.role == "executor":
                cleanup_scratch_dir(agent.cwd, agent.id)
            self.agents.pop(agent.id, None)
            self.broadcast({"type": "agent_removed", "id": agent.id})
        self.workspaces.pop(ws.id, None)
        self.broadcast({"type": "workspace_removed", "id": ws.id})
        self._save_state()

    def _workspace(self, workspace_id: str) -> Workspace:
        ws = self.workspaces.get(workspace_id)
        if not ws:
            raise KeyError(self._t(f"Workspace '{workspace_id}' não existe.", f"Workspace '{workspace_id}' does not exist."))
        return ws

    # ------------------------------------------------------------------ agentes
    def _provider(self, settings: AppSettings, provider_id: str) -> Provider:
        provider = settings.provider(provider_id)
        if not provider:
            raise ValueError(self._t(f"IA '{provider_id}' não está configurada.", f"AI '{provider_id}' is not configured."))
        if not provider.enabled:
            raise ValueError(self._t(f"IA '{provider.name}' está desativada nas configurações.", f"AI '{provider.name}' is disabled in the settings."))
        return provider

    def _agent_provider(self, agent: Agent, ws: Workspace | None = None) -> Provider:
        """IA de um agente JÁ existente (reabrir/relançar). Usa o snapshot marcado no agente (ou, no
        orquestrador, na sessão); desativar/remover a IA nas configurações impede novas escolhas, não retomar."""
        snap = _provider_from_snapshot(agent.provider_snapshot)
        if snap is None and agent.role == "orchestrator" and ws is not None and isinstance(ws.orchestrator_snapshot, dict):
            snap = _provider_from_snapshot(ws.orchestrator_snapshot.get("provider"))
        if snap is not None:
            return self._rescue_moved_binary(snap)
        found = self.settings.provider(agent.provider_id)  # ignora `enabled`
        if found is None:
            found = self._preset_provider(agent.provider_id)
        if found is None and agent.adapter == "claude":
            found = self._preset_provider("claude")
        if found is None:
            raise ValueError(self._t(f"IA '{agent.provider_id}' não está configurada.", f"AI '{agent.provider_id}' is not configured."))
        agent.provider_snapshot = _provider_to_snapshot(found)  # estado legado: passa a ficar marcado
        return found

    def _new_agent(self, ws: Workspace, role: str, profile: Profile, provider: Provider, **kw: Any) -> Agent:
        if not ws.open:
            raise ValueError(self._t(f"A sessão '{ws.slug}' está encerrada. Retome-a primeiro.", f"Session '{ws.slug}' is closed. Resume it first."))
        if role == "orchestrator":
            name = ws.slug
        else:
            ws.seq += 1
            name = f"{ws.slug}-{ws.seq}"
        if "effort" not in kw:  # o esforço já nasce marcado no agente
            kw["effort"] = self._effort_for(role, profile.effort, provider, profile.model)
        agent = Agent(
            id=_new_id("ag"), workspace_id=ws.id, role=role, profile_id=profile.id,
            provider_snapshot=_provider_to_snapshot(provider),
            profile_label=(profile.label or "").strip(),
            provider_id=provider.id, adapter=provider.adapter, model=profile.model,
            cwd=kw.pop("cwd", ws.cwd), name=name,
            tracker=telemetry.tracker_for(provider), **kw,
        )
        self.agents[agent.id] = agent
        self._emit_agent(agent)
        self._save_state()
        return agent

    async def reopen(self, agent_id: str, resume: bool = True) -> Agent:
        """Abre de novo o CLI de um agente encerrado, retomando a conversa quando o CLI permite."""
        agent = self.agent(agent_id)
        ws = self._workspace(agent.workspace_id)
        if not ws.open:
            raise ValueError(self._t(f"A sessão '{ws.slug}' está encerrada. Retome-a primeiro.", f"Session '{ws.slug}' is closed. Resume it first."))
        agent.hidden = False
        if agent.terminal:
            self._emit_agent(agent)
            return agent
        if not Path(agent.cwd).is_dir():
            raise ValueError(self._t(f"A pasta deste CLI não existe mais: {agent.cwd}", f"This CLI's folder no longer exists: {agent.cwd}"))
        if resume and agent.tracker:
            await self._resolve_session(agent, ws)
        session = ws.orchestrator_session_id if agent.role == "orchestrator" else None
        agent.resume_session_id = (session or agent.session_id) if resume else None
        provider = self._agent_provider(agent, ws)
        if provider.adapter != "claude" and not provider.resume_args:
            agent.resume_session_id = None
        if agent.resume_session_id:
            agent.session_id = agent.resume_session_id
            if agent.role == "orchestrator":
                ws.orchestrator_session_id = agent.resume_session_id
        agent.error, agent.exit_code, agent.attention, agent.attention_tail = None, None, False, ""
        agent.scrollback, agent.scrollback_size = [], 0
        # Limpa o terminal na interface: um replay vazio faz o xterm resetar.
        self.broadcast({"type": "replay", "id": agent.id, "data": "", "seq": agent.out_seq})
        # Sem retomada real, o CLI novo precisa receber novamente o papel de orquestrador.
        await self._launch(agent, send_prompt=agent.role == "orchestrator" and not agent.resume_session_id)
        self._save_state()
        return agent

    def set_hidden(self, agent_id: str, hidden: bool) -> Agent:
        agent = self.agent(agent_id)
        agent.hidden = hidden
        self._emit_agent(agent)
        self._save_state()
        return agent

    def agent(self, agent_id: str) -> Agent:
        agent = self.agents.get(agent_id)
        if not agent:
            raise KeyError(self._t(f"Agente '{agent_id}' não existe.", f"Agent '{agent_id}' does not exist."))
        return agent

    async def open_session(self, workspace_id: str, provider_id: str, model: str = "default", title: str = "") -> Agent:
        """Sessão avulsa (multissessão manual): um CLI interativo sem tarefa atribuída."""
        ws = self._workspace(workspace_id)
        provider = self._provider(self.settings, provider_id)
        profile = Profile(id=provider.id, provider=provider.id, model=model or "default")
        agent = self._new_agent(ws, "session", profile, provider,
                                title=title or f"{provider.name}" + (f" · {model}" if model and model != "default" else ""))
        await self._launch(agent)
        return agent

    async def spawn(
        self,
        workspace_id: str,
        executor: str,
        prompt: str,
        title: str = "",
        depends_on: list[str] | None = None,
        isolate: bool = False,
        task_type: str = "",
        reason: str = "",
        difficulty: str = "",
        retry_of: str | None = None,
        pump: bool = True,
    ) -> Agent:
        """
        Chamado pelo orquestrador (MCP): cria um subagente, que abre num painel próprio. `task_type`,
        `reason` e `difficulty` registram a escolha do executor; `retry_of` marca a tentativa anterior
        da mesma tarefa como refeita no histórico.
        """
        ws = self._workspace(workspace_id)
        settings = self.settings
        profile = settings.executor(executor)
        if not profile:
            options = ", ".join(e.id for e in settings.executors) or self._t("(nenhum configurado)", "(none configured)")
            raise ValueError(self._t(f"Agente '{executor}' não existe. Disponíveis: {options}", f"Agent '{executor}' does not exist. Available: {options}"))
        provider = self._provider(settings, profile.provider)
        deps = [d for d in (depends_on or []) if d]
        for dep in deps:
            if dep not in self.agents or self.agents[dep].workspace_id != ws.id:
                raise ValueError(self._t(f"depends_on: agente '{dep}' não existe neste workspace.", f"depends_on: agent '{dep}' does not exist in this workspace."))
        if retry_of and (retry_of not in self.agents or self.agents[retry_of].workspace_id != ws.id):
            raise ValueError(self._t(f"retry_of: agente '{retry_of}' não existe neste workspace.", f"retry_of: agent '{retry_of}' does not exist in this workspace."))
        agent = self._new_agent(
            ws, "executor", profile, provider,
            title=title.strip() or prompt.strip().splitlines()[0][:60],
            prompt=prompt, depends_on=deps, isolate=isolate,
            task_type=task_type, reason=reason.strip(), difficulty=difficulty, retry_of=retry_of or None,
        )
        self._phase(agent, "spawn_received")
        if retry_of:
            self.history.mark_redone(retry_of)
        if pump:  # lote: o chamador cria todos e chama _pump() uma vez (lançamento concorrente)
            await self._pump()
        return agent

    def retry_warning(self, agent: Agent) -> str | None:
        """Aviso quando uma tarefa refeita volta para o mesmo provider+modelo da tentativa anterior."""
        previous = self.agents.get(agent.retry_of or "")
        if not previous or (previous.provider_id, previous.model) != (agent.provider_id, agent.model):
            return None
        outcome = outcome_of(previous.status, previous.result is not None)
        if outcome in ("blocked", "cancelled"):  # não foi culpa do executor
            return None
        if self._lang() == "en":
            return (
                f"The previous attempt ({previous.id}, {outcome}) used the same agent "
                f"({previous.profile_id} · {previous.model}). Only repeat it with a new reason explained in reason; "
                "otherwise, pick another agent."
            )
        return (
            f"A tentativa anterior ({previous.id}, {outcome}) usou o mesmo agente "
            f"({previous.profile_id} · {previous.model}). Só repita com um motivo novo explicado em reason; "
            "senão, escolha outro agente."
        )

    def executors_payload(self, workspace_id: str) -> dict[str, Any]:
        """
        O que `list_executors` devolve: cada executor ativo com o catálogo, a configuração do usuário
        por cima, o histórico do provider+modelo e as falhas desta sessão, mais o ranking por tipo.
        """
        ws = self._workspace(workspace_id)
        settings = self.settings
        stats = self.history.stats()
        now = _now()
        lang = self._lang()
        here = [a for a in self.agents.values() if a.workspace_id == ws.id and a.role == "executor"]
        redone = {a.retry_of for a in here if a.retry_of}
        executors = []
        for profile in settings.executors:
            provider = settings.provider(profile.provider)
            if not provider or not provider.enabled:
                continue
            view = catalog.executor_view(profile, provider, stats.get((provider.id, profile.model)), lang)
            view["provider"] = provider.id
            # None = ainda sem varredura (conta como disponível em `choices`).
            view["installed"] = ((self.detected.get("providers") or {}).get(provider.id) or {}).get("installed")
            view["quota"] = quota.executor_quota(
                view["cli"], provider.id, profile.model, view["model_name"], self.quota, self.rate_limits, now, lang)
            view["failed_here"] = [
                {"agent_id": a.id, "task_type": a.task_type, "title": a.title}
                for a in here
                if (a.provider_id, a.model) == (provider.id, profile.model)
                and (outcome_of(a.status, a.result is not None) == "failed" or a.id in redone)
            ][-5:]
            executors.append(view)
        self._refresh_expired_quota(now)  # janela que renovou desde a leitura: relê em segundo plano
        return {
            "max_parallel": settings.general.max_parallel,
            "task_types": catalog.task_type_labels(lang),
            "difficulties": catalog.difficulty_labels(lang),
            "history_min_samples": MIN_SAMPLES,
            "how_to_choose": prompt_texts(lang)["HOW_TO_CHOOSE"],
            "legend": catalog.legend(lang),
            "executors": executors,
            "ranking": catalog.ranking(executors),
            "choices": catalog.choices(executors),
        }

    def executor_suggestions(
        self, providers: list[Any] | None = None, executors: list[Any] | None = None,
        language: str | None = None,
    ) -> dict[str, Any]:
        """
        Pacotes Econômico/Equilibrado/Completo só com as IAs ATIVADAS (`enabled`) + avaliação do setup atual.
        `providers`/`executors` = rascunho da UI (ainda não salvo); None = o que está salvo. CLIs conhecidos
        mas não ativados nunca entram; o rascunho só aproveita os modelos já detectados.
        """
        from . import efficiency

        settings = self.settings
        stats = self.history.stats()
        active = [p for p in (providers if providers is not None else settings.providers) if p.enabled]
        detected = self.detected or {}
        found = dict(detected.get("providers") or {})
        for preset in detected.get("presets") or []:
            pid = preset.get("id")
            if pid and pid not in found and isinstance(preset.get("detection"), dict):
                found[pid] = preset["detection"]
        lang = effective_language(language) if language else self._lang()
        candidates = efficiency.generate_candidates(active, {"providers": found}, stats, lang)
        by_id = {p.id: p for p in active}
        setup = []
        for profile in (executors if executors is not None else settings.executors):
            provider = by_id.get(profile.provider)
            if provider:
                setup.append(efficiency.make_candidate(profile, provider, stats.get((provider.id, profile.model)), lang))
        return efficiency.build_suggestions(candidates, setup, lang)

    async def _pump(self) -> None:
        """Resolve dependências e ocupa slots livres. Idempotente; chamado a cada mudança."""
        changed = True
        while changed:
            changed = False
            for agent in list(self.agents.values()):
                if agent.status != "waiting":
                    continue
                deps = [self.agents.get(d) for d in agent.depends_on]
                failed = [d for d in deps if d is None or d.status in FAILED
                          or (d.status == "exited" and d.result is None)]
                if failed:
                    agent.status = "blocked"
                    agent.error = self._t("Dependência falhou: ", "Dependency failed: ") + ", ".join(
                        (d.id if d else "?") for d in failed)
                    agent.finished_at = _now()
                    self._emit_agent(agent)
                    changed = True
                elif all(d.status in ("idle", "exited") and d.result is not None for d in deps):
                    agent.status = "queued"
                    self._emit_agent(agent)
                    changed = True

        limit = self.settings.general.max_parallel
        active = sum(1 for a in self.agents.values() if a.role == "executor" and a.status in ACTIVE)
        active += sum(1 for a in self.agents.values() if a.id in self._launching and a.status not in ACTIVE
                      and a.role == "executor")
        batch: list[Agent] = []
        for agent in sorted(self.agents.values(), key=lambda a: a.created_at):
            if active >= limit:
                break
            if agent.status == "queued" and agent.id not in self._launching:
                active += 1
                self._launching.add(agent.id)
                batch.append(agent)
        if batch:  # worktree/PTY de cada agente do lote em paralelo, não em série
            async def _go(a: Agent) -> None:
                try:
                    await self._launch(a)
                finally:
                    self._launching.discard(a.id)
            await asyncio.gather(*(_go(a) for a in batch))

    def _lang(self) -> str:
        """Idioma efetivo dos prompts de IA ("pt-BR" | "en")."""
        return effective_language(self.settings.general.language)

    def _t(self, pt: str, en: str) -> str:
        """Texto voltado à IA/usuário no idioma efetivo."""
        return en if self._lang() == "en" else pt

    def prompts_preview(self, language: str | None = None) -> dict[str, Any]:
        """Núcleo travado dos prompts (sem extras nem dicas) para a UI; `language` vazio = idioma das configurações."""
        return prompts_preview(language if language else self.settings.general.language)

    def export_agents(self) -> dict[str, Any]:
        """
        Exporta agentes, orquestradores, ranking por tipo de tarefa e histórico para outro orquestrador (Orca)
        em `agents_export_dir` (padrão `~/Documents/geppetto-export-orca`). Só lê `app.json`/`history.sqlite`.
        """
        from . import agents_export

        data = agents_export.build_export(self.settings, self.history.stats(), self._lang())
        return agents_export.write_export(data, self.agents_export_dir or agents_export.default_dir())

    def reveal_agents_export(self) -> bool:
        """Abre a pasta do export no gerenciador de arquivos do SO (só a pasta do export, nunca um caminho da UI)."""
        from . import agents_export

        return agents_export.reveal(self.agents_export_dir or agents_export.default_dir())

    def _compose_prompt(self, agent: Agent) -> str:
        """Prompt da tarefa + apenas os resultados das dependências diretas (sessões sem estado)."""
        deps = [(d, self.agents[d].title, self.agents[d].result or "") for d in agent.depends_on]
        return compose_executor_prompt(
            self._lang(), agent.prompt or "", scratch_relpath(agent.id), deps=deps,
            extra=self.settings.general.executor_extra_instructions, branch=agent.branch or "", cwd=agent.cwd,
        )

    @staticmethod
    def _effort_for(role: str, profile_effort: str, provider: Any, model: str) -> str:
        """Effort inicial: Claude/Codex em executor/orquestrador usam o do perfil; sem ele, o executor herda o
        padrão do catálogo (o /effort global não vaza) e o orquestrador preserva o padrão do CLI."""
        cli_key = catalog.cli_key(provider.command, provider.adapter, provider.id)
        if cli_key not in ("claude", "codex") or role not in ("executor", "orchestrator"):
            return ""
        if profile_effort:
            return profile_effort
        if role == "orchestrator":
            return ""
        return catalog.describe(provider.command, provider.adapter, provider.id, model)["default_effort"] or ""

    def _effort(self, agent: Agent, provider: Any) -> str:
        """O esforço que o agente já carrega (marcado na abertura) vence as configurações atuais: mudar ou
        remover o perfil depois não altera nem apaga o effort de uma sessão iniciada."""
        cli_key = catalog.cli_key(provider.command, provider.adapter, provider.id)
        if cli_key not in ("claude", "codex") or agent.role not in ("executor", "orchestrator"):
            return ""
        if agent.effort:
            return agent.effort
        if agent.role == "orchestrator":
            ws = self.workspaces.get(agent.workspace_id)
            snap = _profile_from_snapshot((ws.orchestrator_snapshot or {}).get("profile")) if ws and ws.orchestrator_snapshot else None
            if snap is not None:
                return snap.effort
            profile = self.settings.orchestrator(agent.profile_id)
            return profile.effort if profile else ""
        profile = self.settings.executor(agent.profile_id)
        return self._effort_for(agent.role, profile.effort if profile else "", provider, agent.model)

    def _inject_mcp_timeout(self, agent: Agent, provider: Any, spec: Any) -> bool:
        """Executor claude: limita a espera pelos MCPs globais do usuário (`MCP_TIMEOUT`); o env do usuário vence."""
        ms = int(getattr(self.settings.general, "executor_mcp_timeout_ms", 0) or 0)
        if agent.role != "executor" or agent.adapter != "claude" or ms <= 0:
            return False
        if "MCP_TIMEOUT" in (provider.env or {}) or "MCP_TIMEOUT" in spec.env or os.environ.get("MCP_TIMEOUT"):
            return False
        spec.env["MCP_TIMEOUT"] = str(ms)
        return True

    @staticmethod
    def _phase(agent: Agent, name: str, once: bool = False) -> None:
        """Log de latência por fase (sem prompt, token nem env): `agent ag_x: phase=... +1.23s (total 2.50s)`."""
        if once and name in agent.phases_seen:
            return
        agent.phases_seen.add(name)
        now = _now()
        if not agent.phase_t0:
            agent.phase_t0 = agent.phase_last = now
        logger.info("agent %s: phase=%s +%.2fs (total %.2fs)", agent.id, name,
                    now - agent.phase_last, now - agent.phase_t0)
        agent.phase_last = now

    async def _launch(self, agent: Agent, send_prompt: bool = True) -> None:
        settings = self.settings
        ws = self._workspace(agent.workspace_id)
        try:
            provider = self._agent_provider(agent, ws)
            if agent.isolate and not agent.branch:
                from core import worktree  # núcleo existente: um worktree por trilha, dentro de .geppetto/

                # root explícito: não depende de config.yaml do projeto do usuário. `.geppetto/` entra no
                # info/exclude antes de criar o worktree para o `git status` do repo principal não listá-la.
                ensure_git_exclude(ws.cwd)
                path = await worktree.create_track(
                    Path(ws.cwd), run_id=ws.id, track=agent.id, root=Path(ws.cwd).resolve() / ".geppetto" / "worktrees"
                )
                agent.cwd = str(path)
                agent.branch = f"geppetto/{ws.id}/{agent.id}"
                self._phase(agent, "worktree_ready")
            if agent.role == "executor":
                ensure_scratch_dir(agent.cwd, agent.id)
            if not send_prompt:  # reabertura: continua a conversa, sem repetir a tarefa
                prompt = None
            elif agent.role == "executor":
                prompt = self._compose_prompt(agent)
            elif agent.role == "orchestrator" and not agent.resume_session_id and not agent.prompt:
                if agy.is_agy(provider.command):
                    prompt = agy_briefing(self._lang(), settings.general.orchestrator_extra_instructions)
                elif provider.adapter != "claude" and not is_codex(provider.command):
                    prompt = _orchestrator_briefing(
                        self._lang(), agent.cwd, settings.general.orchestrator_extra_instructions)
                else:
                    prompt = agent.prompt
            else:
                prompt = agent.prompt
            agent.effort = self._effort(agent, provider)
            session_dir = sessions_dir() / agent.id
            ctx = LaunchContext(
                agent_id=agent.id, workspace_id=ws.id, role=agent.role, model=agent.model,
                cwd=agent.cwd, session_dir=session_dir, base_url=self.base_url, token=self.issue_agent_token(agent.id),
                permission_mode=settings.general.permission_mode, prompt=prompt,
                language=self._lang(), extra_instructions=settings.general.orchestrator_extra_instructions,
                resume_session_id=agent.resume_session_id, auto_mode=settings.general.auto_mode,
                name=agent.name or None, effort=agent.effort or None,
                remote_control=agent.remote_control and _supports_remote_control(agent, provider),
            )
            if agent.role == "orchestrator":
                await asyncio.to_thread(ensure_global_mcp, provider)
            spec = build_launch(provider, ctx)
            mcp_injected = self._inject_mcp_timeout(agent, provider, spec)
            self._phase(agent, "launch_built")
        except Exception as exc:  # noqa: BLE001 - erro de configuração vira estado visível
            agent.status = "failed"
            agent.error = str(exc)
            agent.finished_at = _now()
            self._emit_agent(agent)
            self.notice(f"{agent.title}: {exc}", "error")
            await self._pump()
            return

        agent.status = "starting"
        agent.started_at = _now()
        agent.last_output_at = 0.0
        agent.ready = asyncio.Event()
        agent.session_started = False
        agent.prompt_pending = bool(prompt) and not spec.prompt_in_argv
        agent.prompt_hint = spec.prompt_echo or prompt
        if agent.adapter != "claude":
            agent.screen = pyte.HistoryScreen(agent.cols, agent.rows, history=3000)
            agent.stream = pyte.Stream(agent.screen)
        elif agent.role == "orchestrator":
            agent.rc_screen = pyte.Screen(agent.cols, agent.rows)
            agent.rc_stream = pyte.Stream(agent.rc_screen)
            agent.rc_pending = False
        loop = self.loop or asyncio.get_running_loop()

        def on_output(data: str, _id: str = agent.id) -> None:
            loop.call_soon_threadsafe(self._on_output, _id, data)

        def on_exit(code: int | None, _id: str = agent.id) -> None:
            loop.call_soon_threadsafe(lambda: asyncio.ensure_future(self._on_exit(_id, code)))

        try:
            agent.terminal = self.terminal_factory(
                spec.argv, agent.cwd, build_env(spec.env), agent.rows, agent.cols, on_output, on_exit,
            )
        except Exception as exc:  # noqa: BLE001
            agent.status = "failed"
            agent.error = f"Falha ao iniciar {spec.argv[0]}: {exc}"
            agent.finished_at = _now()
            self._emit_agent(agent)
            self.notice(agent.error, "error")
            await self._pump()
            return

        if prompt and spec.prompt_in_argv:
            agent.status = "running"
            agent.result_delivered = False
            agent.last_output_at = _now()
        elif not prompt and agent.adapter != "claude":
            agent.status = "idle"  # sem hook SessionStart: pronto assim que abre
        self._phase(agent, "pty_opened")
        logger.info("agent %s: mcp_timeout_injected=%s", agent.id, mcp_injected)
        self._emit_agent(agent)
        if agent.prompt_pending:
            asyncio.create_task(self._paste_when_ready(agent, prompt or ""))

    def _claude_composer_idle(self, agent: Agent) -> bool:
        """Claude não mantém tela: monta uma do fim do scrollback e procura a caixa de input ociosa."""
        screen = pyte.Screen(agent.cols, agent.rows)
        try:
            pyte.Stream(screen).feed("".join(agent.scrollback)[-20000:])
        except Exception:  # noqa: BLE001
            return False
        return has_idle_composer(screen.display)

    async def _paste_when_ready(self, agent: Agent, text: str) -> None:
        """Cola o prompt quando o CLI está pronto: hook SessionStart (Claude) ou saída estável.

        Claude: SessionStart + sem attention + (silêncio de 1,5 s OU caixa de input ociosa visível
        de forma contínua por 0,3 s — redesenho contínuo (statusLine/spinner) não segura mais a tarefa por 1,5 s."""
        deadline = _now() + (120 if agent.adapter == "claude" else 60)
        composer_since = 0.0
        while _now() < deadline and agent.terminal and agent.status == "starting":
            if agent.last_output_at:
                self._phase(agent, "first_output", once=True)
            ready = agent.ready.is_set() if agent.ready else False
            idle_for = _now() - agent.last_output_at if agent.last_output_at else 0.0
            quiet = bool(agent.last_output_at) and idle_for > PASTE_QUIET_LONG
            screen = compact("\n".join(agent.screen.display)) if agent.screen else ""
            input_ready = ("plan,search,buildanything" in screen if agent.provider_id == "cursor" else
                           "askcodextodoanything" in screen if agent.provider_id == "codex" else True)
            if agent.adapter == "claude" and ready and not quiet and not agent.attention:
                # Caixa de input ociosa vista de forma contínua (mesmo com statusLine/spinner redesenhando).
                if self._claude_composer_idle(agent):
                    composer_since = composer_since or _now()
                    quiet = _now() - composer_since >= PASTE_QUIET_COMPOSER
                else:
                    composer_since = 0.0
            if (ready or agent.adapter != "claude") and quiet and not agent.attention and input_ready:
                break
            await asyncio.sleep(PASTE_POLL)
        else:
            self.notice(self._t(f"{agent.title}: aguardando o CLI ficar pronto para receber a tarefa.", f"{agent.title}: waiting for the CLI to be ready to receive the task."), "warning")
            return
        if not agent.terminal or agent.status not in ("starting", "idle"):
            return
        self._phase(agent, "cli_ready")
        agent.terminal.write(PASTE_START + text + PASTE_END)
        self._phase(agent, "pasted")
        # O Codex ignora Enter enquanto ainda agrupa os eventos de uma colagem.
        await asyncio.sleep(1.5 if agent.provider_id == "codex" else 0.4)
        if not agent.terminal:
            return
        agent.terminal.write("\r")
        agent.prompt_pending = False
        agent.status = "running"
        agent.result_delivered = False
        agent.last_output_at = _now()
        self._phase(agent, "enter_sent")
        self._emit_agent(agent)

    # ------------------------------------------------------------------ eventos do terminal
    def _on_output(self, agent_id: str, data: str) -> None:
        agent = self.agents.get(agent_id)
        if not agent:
            return
        agent.last_output_at = _now()
        agent.out_seq += 1
        agent.scrollback.append(data)
        agent.scrollback_size += len(data)
        while agent.scrollback_size > SCROLLBACK_LIMIT and len(agent.scrollback) > 1:
            agent.scrollback_size -= len(agent.scrollback.pop(0))
        if agent.stream is not None:
            try:
                agent.stream.feed(data)
            except Exception:  # noqa: BLE001 - sequência que o pyte não entende não derruba nada
                pass
        self.broadcast({"type": "out", "id": agent_id, "seq": agent.out_seq, "data": data})
        if agent.rc_stream is not None:
            # RC ligado/desligado fora do switch (ex.: /rc digitado no painel): lê o rodapé da tela.
            try:
                agent.rc_stream.feed(data)
            except Exception:  # noqa: BLE001
                pass
            if not agent.rc_pending:
                agent.rc_pending = True
                self._spawn(self._check_remote_control(agent))
        ws_out = self.workspaces.get(agent.workspace_id)
        titles, agent.osc_buf = extract_osc_titles(agent.osc_buf, data)
        if titles:
            cli_names = (agent.adapter, agent.provider_id, agent.model)
            new_activity = agent.activity
            for raw_title in titles:
                cleaned = clean_activity(raw_title, cli_names=cli_names, cwd=agent.cwd)
                if cleaned:
                    new_activity = cleaned
            if new_activity and new_activity != agent.activity:
                agent.activity = new_activity
                self._emit_agent(agent)
                ws_changed = False
                if (
                    agent.role == "orchestrator"
                    and ws_out is not None
                    and (ws_out.orchestrator_id is None or ws_out.orchestrator_id == agent.id)
                    and ws_out.summary != new_activity
                ):
                    ws_out.summary = new_activity
                    ws_changed = True
                if ws_changed:  # activity do agente não é persistida; só o resumo da sessão
                    self._save_state()
                if ws_changed and ws_out is not None:
                    self.broadcast({"type": "workspace", "workspace": ws_out.public()})
        if (not agent.attention and not agent.denial_pending
                and (ws_out is None or ws_out.open) and agent.terminal is not None
                and agent.status not in ("exited", "killed", "failed", "blocked")):
            agent.attention_tail = (agent.attention_tail + compact(data))[-ATTENTION_WINDOW:]
            if agent.adapter == "claude":
                # Depois do SessionStart, não use a tela para decidir attention (vale o hook Notification).
                # Antes do SessionStart, só vale para TRUST_PHRASES (diálogo de confiança de pasta).
                if not agent.session_started and any(p in agent.attention_tail for p in TRUST_PHRASES):
                    was_att = agent.attention
                    agent.attention = True
                    agent.attention_kind = "trust"
                    self._emit_agent(agent)
                    self._spawn(self._capture_question(agent))
                    if not was_att:
                        self._notify_needs_user(agent.workspace_id, self._visible_text(agent))
            else:
                # Demais CLIs:
                if any(p in agent.attention_tail for p in ATTENTION_PHRASES):
                    trust = any(p in agent.attention_tail for p in TRUST_PHRASES)
                    if agent.role == "executor" and not trust:
                        agent.denial_pending = True  # negar não é needs_user: o agente segue trabalhando
                        self._spawn(self._deny_by_screen(agent))
                    elif trust:
                        if agent.turns == 0 and (
                            agent.status == "starting"
                            or not (agent.screen is not None and has_idle_composer(agent.screen.display))
                        ):
                            was_att = agent.attention
                            agent.attention = True
                            agent.attention_kind = "trust"
                            self._emit_agent(agent)
                            self._spawn(self._capture_question(agent))
                            if not was_att:
                                self._notify_needs_user(agent.workspace_id, self._visible_text(agent))
                    else:
                        # Exige a tela parada (0,8s) para prosa que ainda está saindo não virar pergunta
                        self._spawn(self._detect_attention_by_screen(agent))

    @staticmethod
    def _spawn(coro: Any) -> None:
        try:
            asyncio.get_running_loop().create_task(coro)
        except RuntimeError:  # sem loop (chamada síncrona): não há como esperar a tela assentar
            coro.close()

    def _visible_text(self, agent: Agent, lines: int = QUESTION_LINES) -> str:
        """Últimas linhas não vazias da tela renderizada. Claude não mantém tela: monta uma só aqui,
        a partir do fim do scrollback (os diálogos redesenham a própria região)."""
        screen = agent.screen
        if screen is None:
            screen = pyte.Screen(agent.cols, agent.rows)
            try:
                pyte.Stream(screen).feed("".join(agent.scrollback)[-80000:])
            except Exception:  # noqa: BLE001
                pass
        rows = [line.rstrip() for line in screen.display if line.strip()][-lines:]
        for i, row in enumerate(rows):  # começa um pouco antes da 1ª linha que parece pergunta
            if any(p in compact(row) for p in ATTENTION_PHRASES):
                rows = rows[max(0, i - 2):]
                break
        return "\n".join(row.strip() for row in rows)[-1500:]

    async def _check_remote_control(self, agent: Agent) -> None:
        """Avalia o rodapé do Claude no máximo a cada RC_POLL e só adota um estado que se mantém por RC_STABLE."""
        try:
            await asyncio.sleep(RC_POLL)
            state = self._rc_state(agent)
            if state is None or state == agent.remote_control:
                return
            await asyncio.sleep(RC_STABLE)
            if self._rc_state(agent) != state or state == agent.remote_control:
                return
            if _now() - agent.rc_changed_at <= RC_GRACE:
                return  # logo após o switch da interface o rodapé ainda não refletiu o novo estado
            agent.remote_control = state
            self._emit_agent(agent)
            self._save_state()
        except Exception:
            logger.exception("falha na leitura do estado do Remote Control")
        finally:
            agent.rc_pending = False

    @staticmethod
    def _rc_state(agent: Agent) -> bool | None:
        if agent.rc_screen is None or not agent.terminal:
            return None
        return detect_rc_state([line.rstrip() for line in agent.rc_screen.display])

    async def _capture_question(self, agent: Agent) -> None:
        await asyncio.sleep(ATTENTION_SETTLE)  # a TUI desenha o diálogo em partes
        if not self._agent_is_live(agent):
            return
        if agent.attention and not agent.question:
            agent.question = self._visible_text(agent)
            self._emit_agent(agent)

    def _agent_is_live(self, agent: Agent) -> bool:
        """Sessão aberta e CLI ainda anexado: só então vale mutar `attention`/avisar o usuário."""
        ws = self.workspaces.get(agent.workspace_id)
        return bool(ws and ws.open and agent.terminal and agent.status not in ("exited", "killed", "failed", "blocked"))

    @staticmethod
    def _screen_is_idle_without_input(agent: Agent) -> bool:
        """True quando a tela do CLI já voltou à caixa de input ociosa sem nenhum menu/pergunta aberta."""
        if agent.screen is None:
            return False
        rows = agent.screen.display
        return has_idle_composer(rows) and not detect_input_request(rows)

    async def _detect_attention_by_screen(self, agent: Agent) -> None:
        """CLIs genéricas: aguarda a tela parar de mudar por ATTENTION_SETTLE (0,8s) antes de
        decidir que o CLI está de fato esperando o usuário, para prosa ainda saindo não virar pergunta."""
        try:
            deadline = _now() + ATTENTION_MAX_WAIT
            while _now() - agent.last_output_at < ATTENTION_SETTLE:
                if _now() > deadline or not agent.terminal or agent.attention:
                    return
                await asyncio.sleep(ATTENTION_SETTLE / 2)
            if not self._agent_is_live(agent) or agent.attention or self._screen_is_idle_without_input(agent):
                return
            text = self._visible_text(agent)
            if not any(p in compact(text) for p in ATTENTION_PHRASES):
                return
            was_att = agent.attention
            agent.attention = True
            agent.question = text
            self._emit_agent(agent)
            if not was_att:
                self._notify_needs_user(agent.workspace_id, text)
        except Exception:
            logger.exception("falha na detecção de atenção pela tela")

    def _record_denial(self, agent: Agent, tool: str, detail: str, source: str) -> None:
        agent.denied.append({"at": _now(), "tool": tool, "detail": detail[:300], "source": source})
        del agent.denied[:-MAX_DENIED]
        self._emit_agent(agent)
        self._save_state()

    async def _deny_by_screen(self, agent: Agent) -> None:
        """Executor sem hook de permissão parou numa pergunta: recusa pela tecla do CLI (`deny_keys`,
        padrão Esc), registra o texto da pergunta em `denied` e manda ao agente a mensagem de negação."""
        try:
            deadline = _now() + ATTENTION_MAX_WAIT
            while _now() - agent.last_output_at < ATTENTION_SETTLE:
                if _now() > deadline or not agent.terminal:
                    return  # ainda saindo texto: era prosa do modelo, não um diálogo
                await asyncio.sleep(ATTENTION_SETTLE / 2)
            if not self._agent_is_live(agent) or self._screen_is_idle_without_input(agent):
                return
            text = self._visible_text(agent)
            if not any(p in compact(text) for p in ATTENTION_PHRASES):
                return
            if agent.status == "starting":  # ainda abrindo o CLI: não é uma ação do modelo, fica com o usuário
                agent.attention, agent.question = True, text
                self._emit_agent(agent)
                return
            if agent.status != "running":
                return
            try:
                provider = self._agent_provider(agent, self.workspaces.get(agent.workspace_id))
            except ValueError:
                provider = None
            self._record_denial(agent, "", text, "screen")
            agent.attention_tail = ""
            agent.terminal.write((provider.deny_keys if provider else "") or "\x1b")
            await asyncio.sleep(0.5)
            if agent.terminal:
                agent.terminal.write(PASTE_START + prompt_texts(self._lang())["DENIED_NOTE"] + PASTE_END)
                await asyncio.sleep(0.4)
            if agent.terminal:
                agent.terminal.write("\r")
                agent.last_output_at = _now()
        finally:
            agent.denial_pending = False
            agent.attention_tail = ""

    async def _on_exit(self, agent_id: str, code: int | None) -> None:
        agent = self.agents.get(agent_id)
        if not agent:
            return
        if agent.role == "executor":
            cleanup_scratch_dir(agent.cwd, agent.id)
        if agent.terminal is not None and telemetry.get_tracker(agent.tracker) and agent.started_at:
            try:  # coleta final: executores rápidos e saídas rápidas ainda gravam usage/contexto
                await self._poll_agent_tracker(agent)
            except Exception:  # noqa: BLE001
                logger.exception("falha na coleta final de usage de %s", agent.name)
        agent.terminal = None
        agent.attention, agent.attention_tail, agent.question = False, "", ""
        agent.exit_code = code
        agent.finished_at = agent.finished_at or _now()
        ws = self.workspaces.get(agent.workspace_id)
        if agent.status in ("killed", "exited") or (ws and not ws.open):  # status já definido
            pass
        elif code not in (0, None):
            agent.status = "failed"
            agent.error = agent.error or self._t(f"O CLI encerrou com erro (código {code}).", f"The CLI exited with an error (code {code}).")
        elif agent.role == "executor" and agent.result is None:
            if agent.adapter != "claude" and agent.screen is not None:
                agent.result = self._generic_result(agent) or None
            if agent.result is None:
                agent.status = "failed"
                agent.error = agent.error or self._t(f"O CLI encerrou (código {code}) sem entregar resultado.", f"The CLI exited (code {code}) without delivering a result.")
            else:
                agent.status = "exited"
        else:
            agent.status = "exited" if (code in (0, None) or agent.result) else "failed"
        self._emit_agent(agent)
        self._save_state()
        self._on_output(agent_id, f"\r\n\x1b[2m[{self._t("processo encerrado", "process ended")} · {self._t("código", "code")} {code}]\x1b[0m\r\n")
        await self._pump()

    async def on_hook(self, agent_id: str, event: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Aplica o efeito do hook e devolve o corpo da resposta ao Claude Code (ver `hook_reply`)."""
        agent = self.agent(agent_id)
        ws_hook = self.workspaces.get(agent.workspace_id)
        if (ws_hook and not ws_hook.open) or agent.status in ("exited", "killed", "failed"):
            return {}  # hooks atrasados de um CLI que morreu/foi pausado não reativam attention nem avisam o SO
        if agent.role == "executor" and event == "PermissionRequest":
            # Negado sem diálogo; o agente segue trabalhando (não é needs_user) e o orquestrador relata.
            self._record_denial(agent, str(payload.get("tool_name") or ""),
                                _describe_input(payload.get("tool_input")), "hook")
            return hook_reply(agent, event, payload, self._lang())
        if agent.role in ("orchestrator", "session") and event in ("PreToolUse", "PostToolUse"):
            if event == "PreToolUse":
                tool_name = str(payload.get("tool_name") or "")
                if tool_name in ("AskUserQuestion", "ExitPlanMode"):
                    tool_input = payload.get("tool_input")
                    question = ""
                    if isinstance(tool_input, dict):
                        question = str(tool_input.get("question") or tool_input.get("prompt") or "")
                        questions = tool_input.get("questions")
                        if not question and isinstance(questions, list):  # AskUserQuestion: formato plural
                            question = " / ".join(
                                str(q.get("question")).strip() for q in questions
                                if isinstance(q, dict) and str(q.get("question") or "").strip())
                    if not question:
                        question = _describe_input(tool_input)
                    was_att = agent.attention
                    agent.attention = True
                    agent.question = question
                    self._emit_agent(agent)
                    if not was_att:
                        self._notify_needs_user(agent.workspace_id, question)
                    return hook_reply(agent, event, payload, self._lang())
            elif event == "PostToolUse":  # AskUserQuestion/ExitPlanMode: o usuário acabou de responder
                agent.attention_tail = ""
                agent.question = ""
                if agent.attention:
                    agent.attention = False
                    self._emit_agent(agent)
            return hook_reply(agent, event, payload, self._lang())
        if event == "Notification":
            if agent.status not in ("starting", "running"):
                return {}
            ntype = str(payload.get("notification_type") or "")
            message = str(payload.get("message") or "")
            waiting = False
            if ntype == "permission_prompt":
                waiting = agent.role != "executor"  # executor Claude nega sozinho (PermissionRequest)
            elif ntype in ("elicitation_dialog", "elicitation_url_dialog", "agent_needs_input"):
                waiting = True
            elif ntype == "idle_prompt":
                waiting = agent.status == "running"
            elif not ntype:
                squashed = message.lower()
                waiting = any(w in squashed for w in NOTIFICATION_WAIT_WORDS)
            if waiting:
                was_att = agent.attention
                agent.attention = True
                agent.question = message or "Aguardando sua resposta"
                self._emit_agent(agent)
                if not was_att:
                    self._notify_needs_user(agent.workspace_id, agent.question)
            return {}
        if payload.get("session_id"):
            agent.session_id = payload["session_id"]
            if agent.role == "orchestrator":
                ws = self.workspaces.get(agent.workspace_id)
                if ws and ws.orchestrator_session_id != agent.session_id:
                    ws.orchestrator_session_id = agent.session_id
                    self._save_state()
        if event == "SessionStart":
            agent.session_started = True
            self._phase(agent, "session_start", once=True)
            agent.attention, agent.attention_tail, agent.question = False, "", ""
            if agent.ready:
                agent.ready.set()
            if agent.status == "starting" and not agent.prompt_pending:
                agent.status = "idle"
        elif event == "UserPromptSubmit":
            agent.attention, agent.attention_tail, agent.question = False, "", ""
            agent.status = "running"
            agent.result_delivered = False
        elif event == "Stop":
            agent.attention, agent.attention_tail, agent.question = False, "", ""
            agent.turns += 1
            message = payload.get("last_assistant_message")
            if isinstance(message, str) and message.strip():
                agent.result = message.strip()
            elif agent.result is None:
                agent.result = ""
            agent.status = "idle"
            agent.finished_at = _now()
            if self._should_close_on_idle(agent):
                self._close_completed(agent)
            self._save_state()
        self._emit_agent(agent)
        await self._pump()
        return hook_reply(agent, event, payload, self._lang())

    async def _idle_watch(self) -> None:
        """CLIs genéricas: sem hook de fim de turno, vale o silêncio do terminal."""
        tick = 0
        while True:
            await asyncio.sleep(1)
            tick += 1
            if tick % 3 == 0:
                try:
                    await self._poll_trackers()
                except Exception:  # noqa: BLE001 - usage é informativo, nunca derruba o watcher
                    logger.exception("falha lendo o usage dos CLIs rastreados")
            if self.settings.general.executor_close_mode == "timer":  # vale para todos os adapters
                self.close_completed_executors()
            idle_seconds = self.settings.general.idle_seconds
            for agent in list(self.agents.values()):
                if (agent.adapter == "claude" or not agent.terminal or agent.prompt_pending or agent.attention
                        or agent.denial_pending or agent.status not in ACTIVE or not self._agent_is_live(agent)):
                    continue
                silence = _now() - agent.last_output_at
                # Menu interativo/pergunta aberta: avisa em ~MENU_SETTLE, sem esperar `idle_seconds` nem encerrar o turno.
                if (agent.last_output_at > 0 and silence >= MENU_SETTLE and agent.screen is not None
                        and detect_input_request(agent.screen.display)):
                    agent.attention = True
                    agent.attention_kind = "question"
                    agent.question = self._visible_text(agent)
                    self._emit_agent(agent)
                    self._notify_needs_user(agent.workspace_id, agent.question)
                    continue
                if agent.status == "running" and silence > idle_seconds:
                    await self._end_turn_by_silence(agent)

    async def _end_turn_by_silence(self, agent: Agent) -> None:
        """Fim de turno por silêncio (qualquer papel). Antes de declarar o agente parado, lê a tela
        assentada: menu interativo ou pergunta aberta (`screen_input`) = o CLI espera o usuário. Nesse
        caso o agente continua `running` com `attention` (a sessão segue ocupada, então não há "Demanda
        concluída") e o aviso é "precisa de você". Quando o usuário responde (`write_input` limpa
        `attention`) e a tela silencia de novo, o turno termina normalmente."""
        if not self._agent_is_live(agent):
            return
        text = self._visible_text(agent)
        if agent.screen is not None and detect_input_request(agent.screen.display):
            agent.attention = True
            agent.attention_kind = "question"
            agent.question = text
            self._emit_agent(agent)
            self._notify_needs_user(agent.workspace_id, text)
            return
        agent.turns += 1
        agent.attention_tail = ""
        agent.result = self._generic_result(agent)
        agent.status = "idle"
        agent.finished_at = _now()
        if telemetry.get_tracker(agent.tracker) and agent.started_at:
            try:  # executores rápidos (< intervalo do poll) também gravam usage/contexto
                await self._poll_agent_tracker(agent)
            except Exception:  # noqa: BLE001
                logger.exception("falha lendo o usage de %s ao fim do turno", agent.name)
        if self._should_close_on_idle(agent):
            self._close_completed(agent)
            self._save_state()
        self._emit_agent(agent)
        await self._pump()

    async def _poll_trackers(self) -> None:
        """Id de conversa e usage dos agentes rastreados (agy, cursor, codex), lidos dos arquivos locais do CLI."""
        for agent in [a for a in self.agents.values()
                      if telemetry.get_tracker(a.tracker) and a.terminal and a.started_at]:
            try:
                await self._poll_agent_tracker(agent)
            except Exception:  # noqa: BLE001 - um CLI com formato inesperado não pode travar os demais
                logger.exception("falha lendo o usage de %s (%s)", agent.name, agent.tracker)

    async def _poll_agent_tracker(self, agent: Agent) -> None:
        """Um ciclo de telemetria de um agente: acha o id da conversa (se faltar) e lê o usage. Sem id, o usage
        ainda é lido: Cursor e Codex mostram o contexto no rodapé da própria tela."""
        tele = telemetry.get_tracker(agent.tracker)
        if not tele or not agent.started_at:
            return
        if not agent.session_id:
            claimed = self._claimed_sessions(agent.tracker, skip_orchestrator=agent.id)
            sid = await asyncio.to_thread(
                tele.find_conversation, agent.cwd, agent.started_at, agent.prompt_hint, claimed)
            if not sid and agent.created_at and agent.created_at < agent.started_at:
                sid = await asyncio.to_thread(
                    tele.find_conversation, agent.cwd, agent.created_at, agent.prompt_hint, claimed)
            if sid:
                agent.session_id = sid
                self._save_state()
                self.broadcast({"type": "agent", "agent": agent.public()})
        ws = self.workspaces.get(agent.workspace_id)
        if (agent.session_id and agent.role == "orchestrator" and ws
                and ws.orchestrator_session_id != agent.session_id):
            ws.orchestrator_session_id = agent.session_id
            self._save_state()
            self.broadcast({"type": "agent", "agent": agent.public()})
        usage = await asyncio.to_thread(
            tele.read_usage, agent.session_id or "", agent.cwd, self._screen_lines(agent))
        if not usage:
            return
        fresh = {"model": agent.model, **usage}
        if {k: agent.usage.get(k) for k in fresh} != fresh:
            agent.usage = {**fresh, "updated_at": _now()}
            self.broadcast({"type": "agent", "agent": agent.public()})
            self.broadcast({"type": "usage", "usage": self.usage_summary()})
            self._track(agent)

    _poll_agy = _poll_trackers  # nome antigo (testes e chamadores existentes)

    # ------------------------------------------------------------------ cota por IA (telemetry)
    def _quota_providers(self) -> list[Provider]:
        """IAs com leitor de cota (agy, cursor, codex) habilitadas e instaladas (segundo a última varredura)."""
        found = self.detected.get("providers") or {}
        return [p for p in self.settings.providers
                if p.enabled and telemetry.get_quota_provider(p) and (found.get(p.id) or {}).get("installed")]

    async def _quota_watch(self) -> None:
        """Primeira leitura logo após a varredura inicial; depois no intervalo de `_quota_delay`."""
        while not self.detected.get("updated_at"):
            await asyncio.sleep(1)
        while True:
            for provider in self._quota_providers():
                try:
                    await self.refresh_quota(provider.id)
                except Exception:  # noqa: BLE001 - cota é informativa, nunca derruba o watcher
                    logger.exception("falha lendo a cota de %s", provider.id)
            await asyncio.sleep(self._quota_delay())

    def _quota_delay(self) -> float:
        """
        Próximo intervalo do `_quota_watch`: QUOTA_EVERY, mas acorda logo depois de uma janela renovar e lê mais
        cedo quando uma IA está acabando com agentes trabalhando (`quota.next_refresh_delay`).
        """
        try:
            active = any(a.status in ACTIVE for a in self.agents.values())
            return quota.next_refresh_delay(self.quota, self.rate_limits, active,
                                            base_interval=QUOTA_EVERY, min_interval=QUOTA_MIN_INTERVAL)
        except Exception:  # noqa: BLE001 - cálculo informativo: na dúvida, o intervalo fixo
            logger.exception("falha calculando o próximo intervalo da cota")
            return float(QUOTA_EVERY)

    def _refresh_expired_quota(self, now: float) -> None:
        """
        Cota lida antes de a janela renovar (`resets_at <= now` e `updated_at < resets_at`) está velha: dispara a
        releitura em segundo plano (uma por IA, respeitando QUOTA_MIN_INTERVAL). Sem loop no ar, não faz nada.
        """
        for provider_id, entry in list(self.quota.items()):
            if entry.get("refreshing") or now - (entry.get("checked_at") or 0.0) < QUOTA_MIN_INTERVAL:
                continue
            if provider_id in self._quota_bg or not quota.window_expired_since_reading(entry, now):
                continue
            try:
                running = asyncio.get_running_loop()
            except RuntimeError:  # chamado de uma thread (sem loop): usa o loop do app, se estiver no ar
                running = None
            if running is None and not (self.loop and self.loop.is_running()):
                continue
            self._quota_bg.add(provider_id)
            if running is not None:
                task = asyncio.create_task(self._refresh_quota_bg(provider_id))
                self._quota_tasks.add(task)  # referência forte até terminar
                task.add_done_callback(self._quota_tasks.discard)
            else:
                asyncio.run_coroutine_threadsafe(self._refresh_quota_bg(provider_id), self.loop)

    async def _refresh_quota_bg(self, provider_id: str) -> None:
        try:
            await self.refresh_quota(provider_id)
        except Exception:  # noqa: BLE001 - releitura oportunista: falha só fica no log
            logger.exception("falha relendo a cota de %s após a janela renovar", provider_id)
        finally:
            self._quota_bg.discard(provider_id)

    async def refresh_quota(self, provider_id: str, force: bool = False) -> dict[str, Any]:
        """
        Lê a cota de uma IA com leitor registrado em telemetry.py (agy, cursor, codex), fora do loop.
        Uma leitura por vez por IA:
        quem chega com outra em andamento espera e recebe o mesmo resultado. Sem `force`, respeita
        QUOTA_MIN_INTERVAL desde a última tentativa. Falha guarda `error` e mantém as windows anteriores.
        """
        provider = next((p for p in self.settings.providers if p.id == provider_id), None)
        tele = telemetry.get_quota_provider(provider) if provider else None
        if not provider or not tele:
            raise KeyError(self._t(f"IA '{provider_id}' não encontrada ou sem leitura de cota (agy, cursor, codex).", f"AI '{provider_id}' not found or without quota reading (agy, cursor, codex)."))
        lock = self._quota_locks.setdefault(provider_id, asyncio.Lock())
        if lock.locked():
            async with lock:
                return self.quota[provider_id]
        async with lock:
            entry = self.quota.get(provider_id)
            if entry and not force and _now() - entry["checked_at"] < QUOTA_MIN_INTERVAL:
                return entry
            entry = {
                "windows": [], "updated_at": None, "error": None, "source": tele.quota_source,
                **(entry or {}), "checked_at": _now(), "refreshing": True,
            }
            self.quota[provider_id] = entry
            self.broadcast({"type": "usage", "usage": self.usage_summary()})
            command = ((self.detected.get("providers") or {}).get(provider_id) or {}).get("path") or provider.command
            try:
                result = await asyncio.to_thread(tele.read_quota, command, dict(provider.env or {}))
            except Exception as exc:  # noqa: BLE001 - read_quota não deveria lançar; por garantia
                result = {"windows": [], "error": str(exc) or type(exc).__name__}
            now = _now()
            if result.get("windows") and not result.get("error"):
                extra = {k: result[k] for k in ("groups", "summary") if k in result}
                entry = {**{k: v for k, v in entry.items() if k not in ("groups", "summary")},
                         "windows": result["windows"], **extra, "updated_at": now, "error": None}
            else:
                entry = {**entry, "error": result.get("error") or f"{tele.quota_source} não trouxe nenhuma cota."}
            entry = {**entry, "checked_at": now, "refreshing": False}
            self.quota[provider_id] = entry
            self.broadcast({"type": "usage", "usage": self.usage_summary()})
            return entry

    @staticmethod
    def _screen_lines(agent: Agent) -> list[str]:
        screen = agent.screen
        if screen is None:
            return []
        history = []
        for row in getattr(getattr(screen, "history", None), "top", []):
            history.append("".join(row[x].data for x in sorted(row)).rstrip())
        return history + [line.rstrip() for line in screen.display]

    def _generic_result(self, agent: Agent) -> str:
        """Resposta de um CLI genérico (sem hook de fim de turno), extraída da tela renderizada."""
        lines = self._screen_lines(agent)
        return extract_answer(lines, agent.prompt_hint) or "\n".join(lines).strip()

    # ------------------------------------------------------------------ entrada do usuário
    def write_input(self, agent_id: str, data: str) -> None:
        agent = self.agents.get(agent_id)
        if not agent or not agent.terminal:
            return
        agent.terminal.write(data)
        agent.attention_tail = ""
        agent.question = ""
        if agent.attention:
            agent.attention = False
            self._emit_agent(agent)
        # Genéricas não têm UserPromptSubmit: Enter do usuário num agente ocioso = novo turno.
        if agent.adapter != "claude" and agent.status == "idle" and "\r" in data:
            agent.status = "running"
            agent.result_delivered = False
            agent.last_output_at = _now()
            self._emit_agent(agent)

    def resize(self, agent_id: str, rows: int, cols: int) -> None:
        agent = self.agents.get(agent_id)
        if not agent or rows < 2 or cols < 10:
            return
        if (rows, cols) == (agent.rows, agent.cols):
            return
        agent.rows, agent.cols = rows, cols
        if agent.terminal:
            agent.terminal.resize(rows, cols)
        if agent.screen is not None:
            agent.screen.resize(rows, cols)
        if agent.rc_screen is not None:
            agent.rc_screen.resize(rows, cols)

    def replay(self, agent_id: str) -> tuple[str, int]:
        """Scrollback completo e o seq do último bloco incluído nele."""
        agent = self.agents.get(agent_id)
        return ("".join(agent.scrollback), agent.out_seq) if agent else ("", 0)

    async def send(self, agent_id: str, text: str, correction: bool = False) -> Agent:
        """
        Mensagem de acompanhamento num subagente já aberto (colada no CLI). `correction`: veio do
        orquestrador (send_to_agent) e conta como correção no histórico.
        """
        agent = self.agent(agent_id)
        if not agent.terminal:
            raise ValueError(self._t(f"O agente '{agent_id}' não está com o CLI aberto (status {agent.status}).", f"Agent '{agent_id}' does not have its CLI open (status {agent.status})."))
        if correction and (left := self.trust_wait_remaining(agent)) > 0:
            raise ValueError(self._t(
                f"O agente '{agent_id}' pergunta se o usuário confia na pasta; o usuário tem {int(left) + 1}s "
                "restantes para aceitar no painel. Não responda por ele: chame wait_agents de novo e avise no chat.",
                f"Agent '{agent_id}' is asking whether the user trusts the folder; the user has {int(left) + 1}s "
                "left to accept it in the panel. Do not answer for them: call wait_agents again and tell them in the chat.",
            ))
        agent.terminal.write(PASTE_START + text + PASTE_END)
        await asyncio.sleep(1.5 if agent.provider_id == "codex" else 0.4)
        if not agent.terminal:
            raise ValueError(self._t(f"O agente '{agent_id}' encerrou durante o envio da mensagem.", f"Agent '{agent_id}' exited while the message was being sent."))
        agent.terminal.write("\r")
        agent.status = "running"
        agent.result_delivered = False
        agent.last_output_at = _now()
        if correction:
            agent.corrections += 1
        self._emit_agent(agent)
        return agent

    async def set_remote_control(self, agent_id: str, enabled: bool) -> Agent:
        """
        Liga/desliga o Remote Control do Claude Code num orquestrador vivo, digitando `/remote-control`
        no PTY (fora do caminho de `send`: não conta correção nem muda o status do agente). Desligar
        abre o painel de status do RC, onde a desconexão é confirmada no próprio terminal.
        """
        agent = self.agent(agent_id)
        if agent.role != "orchestrator":
            raise ValueError(self._t("Remote Control só está disponível para orquestradores.", "Remote Control is only available for orchestrators."))
        provider = self.settings.provider(agent.provider_id)
        if not _supports_remote_control(agent, provider):
            raise ValueError(self._t("Remote Control só está disponível para orquestradores no Claude Code.", "Remote Control is only available for orchestrators on Claude Code."))
        if not agent.terminal or agent.status in ("exited", "failed", "killed", "blocked"):
            raise ValueError(self._t(f"O orquestrador '{agent.name or agent.id}' não está com o CLI aberto.", f"Orchestrator '{agent.name or agent.id}' does not have its CLI open."))
        enabled = bool(enabled)
        agent.rc_changed_at = _now()
        if enabled != agent.remote_control:
            # Digitado (sem colagem entre marcadores): o menu de comandos do Claude reconhece a barra.
            agent.terminal.write(REMOTE_CONTROL_CMD)
            await asyncio.sleep(0.3)
            if not agent.terminal:
                raise ValueError(self._t("O orquestrador encerrou durante o envio do comando.", "The orchestrator exited while the command was being sent."))
            agent.terminal.write("\r")
        agent.remote_control = enabled
        self._emit_agent(agent)
        self._save_state()
        return agent

    def _close_completed(self, agent: Agent) -> None:
        """Encerra o CLI e recolhe o painel de um executor que já concluiu a tarefa."""
        agent.status = "exited"
        agent.hidden = True
        if agent.role == "executor":
            cleanup_scratch_dir(agent.cwd, agent.id)
        term = agent.terminal
        agent.terminal = None
        if term:
            term.kill()

    def _should_close_on_idle(self, agent: Agent) -> bool:
        """Modo `auto`: executor idle cujo resultado já foi entregue ao orquestrador por wait_agents."""
        return (agent.role == "executor" and agent.status == "idle" and agent.result_delivered
                and self.settings.general.executor_close_mode == "auto")

    def _timer_expired(self, agent: Agent, now: float | None = None) -> bool:
        """Modo `timer`: executor idle há pelo menos `executor_close_after_seconds` (a partir de `finished_at`)."""
        general = self.settings.general
        if agent.role != "executor" or agent.status != "idle" or general.executor_close_mode != "timer":
            return False
        return bool(agent.finished_at) and (now if now is not None else _now()) - agent.finished_at >= \
            general.executor_close_after_seconds

    def close_completed_executors(self) -> None:
        """Aplica o modo de fechamento: `auto` fecha os idle já entregues, `timer` os vencidos, `review` nada."""
        mode = self.settings.general.executor_close_mode
        if mode not in ("auto", "timer"):
            return
        changed = False
        now = _now()
        for agent in list(self.agents.values()):
            if self._should_close_on_idle(agent) or self._timer_expired(agent, now):
                self._close_completed(agent)
                self._emit_agent(agent)
                changed = True
        if changed:
            self._save_state()

    @staticmethod
    def _token_digest(token: str) -> str:
        return hashlib.sha256(token.encode("utf-8")).hexdigest()

    def issue_agent_token(self, agent_id: str) -> str:
        """Token novo do agente (revoga o anterior): cada abertura/reabertura/relançamento gera um."""
        self.revoke_agent_token(agent_id)
        token = secrets.token_urlsafe(32)
        self._agent_tokens[self._token_digest(token)] = agent_id
        return token

    def revoke_agent_token(self, agent_id: str) -> None:
        for digest in [d for d, a in self._agent_tokens.items() if a == agent_id]:
            self._agent_tokens.pop(digest, None)

    def agent_for_token(self, token: str) -> "Agent | None":
        """Dono do token, ou None se desconhecido, revogado ou se o agente já terminou."""
        if not token:
            return None
        agent_id = self._agent_tokens.get(self._token_digest(token))
        agent = self.agents.get(agent_id) if agent_id else None
        if agent is None or agent.status in ("exited", "failed", "killed"):
            return None
        return agent

    async def kill(self, agent_id: str) -> None:
        agent = self.agent(agent_id)
        self.revoke_agent_token(agent_id)
        if agent.status in ("waiting", "queued"):
            agent.finished_at = _now()
        agent.status = "killed"
        agent.attention, agent.attention_tail, agent.question = False, "", ""
        if agent.role == "executor":
            cleanup_scratch_dir(agent.cwd, agent.id)
        if agent.terminal:
            agent.terminal.kill()
        self._emit_agent(agent)
        await self._pump()

    async def remove(self, agent_id: str) -> None:
        """Fecha o painel: encerra o CLI e tira da grade (continua na lista de CLIs da sessão)."""
        agent = self.agent(agent_id)
        if agent.role == "orchestrator":
            raise ValueError(self._t("O orquestrador só sai encerrando a sessão.", "The orchestrator only leaves by closing the session."))
        if agent.role == "executor":
            cleanup_scratch_dir(agent.cwd, agent.id)
        if agent.status not in SETTLED:
            await self.kill(agent_id)
        elif agent.terminal:
            agent.status = "exited"
            agent.terminal.kill()
        self.set_hidden(agent_id, True)
        await self._pump()

    async def wait(self, agent_ids: list[str], timeout: float, mode: str = "all") -> dict[str, Any]:
        """
        Bloqueia até os agentes assentarem (todos, ou o primeiro com mode='any') ou o timeout. Volta
        antes se algum estiver esperando o usuário (`needs_user`): o orquestrador avisa em vez de esperar.
        Pergunta de confiança de pasta tem graça (`general.trust_wait_seconds`): segue esperando o usuário aceitar.
        """
        for agent_id in agent_ids:
            self.agent(agent_id)
        deadline = _now() + timeout

        def done() -> bool:
            agents = [self.agents[i] for i in agent_ids if i in self.agents]
            if any(a.attention and self.trust_wait_remaining(a) <= 0 for a in agents):
                return True
            settled = [a.status in SETTLED for a in agents]
            return any(settled) if mode == "any" else all(settled)

        async with self._changed:
            while not done():
                remaining = deadline - _now()
                if remaining <= 0:
                    break
                graces = [self.trust_wait_remaining(self.agents[i]) for i in agent_ids if i in self.agents]
                nxt = min([g for g in graces if g > 0], default=0)  # acorda quando a graça vence
                try:
                    await asyncio.wait_for(self._changed.wait(), timeout=min(remaining, nxt + 0.05) if nxt else remaining)
                except asyncio.TimeoutError:
                    if _now() >= deadline:
                        break
        ready = [self.agents[i] for i in agent_ids if i in self.agents]
        result = {"timed_out": not done(), "agents": [a.brief() for a in ready]}
        delivered = False
        for agent in ready:  # resultado entregue ao orquestrador: modo `auto` já pode fechar o executor idle
            if agent.status == "idle" and agent.result is not None and not agent.result_delivered:
                agent.result_delivered = True
                delivered = True
        if delivered:
            self.close_completed_executors()
        return result

    # ------------------------------------------------------------------ usage
    def on_statusline(self, agent_id: str, payload: dict[str, Any]) -> str:
        agent = self.agents.get(agent_id)
        cost = _num((payload.get("cost") or {}).get("total_cost_usd"))
        ctx = payload.get("context_window") or {}
        model = (payload.get("model") or {}).get("display_name") or (payload.get("model") or {}).get("id")
        if agent and agent.status == "starting":
            if agent.ready:
                agent.ready.set()
            if not agent.prompt_pending:
                agent.status = "idle"
        if agent:
            previous = _num(agent.usage.get("cost_usd"))
            if cost is not None and previous is not None and cost > previous:
                self._add_to_ledger(cost - previous)
            elif cost is not None and previous is None:
                self._add_to_ledger(cost)
            agent.usage = {
                "cost_usd": cost,
                "context_pct": _num(ctx.get("used_percentage")),
                "tokens_in": ctx.get("total_input_tokens"),
                "tokens_out": ctx.get("total_output_tokens"),
                "context_size": ctx.get("context_window_size"),
                "model": model,
                "lines_added": (payload.get("cost") or {}).get("total_lines_added"),
                "lines_removed": (payload.get("cost") or {}).get("total_lines_removed"),
                "updated_at": _now(),
            }
            if payload.get("session_id"):
                agent.session_id = payload["session_id"]
            self.broadcast({"type": "agent", "agent": agent.public()})
            self._track(agent)  # custo e tokens da tarefa no histórico
        limits = payload.get("rate_limits")
        if isinstance(limits, dict) and limits:
            self.rate_limits = {**limits, "updated_at": _now()}
        self.broadcast({"type": "usage", "usage": self.usage_summary()})
        return _statusline_text(model, cost, _num(ctx.get("used_percentage")), limits)

    def usage_summary(self) -> dict[str, Any]:
        """Custo por sessão (todas) e usage por IA (só das sessões abertas)."""
        by_ws: dict[str, float] = {}
        by_provider: dict[str, dict[str, Any]] = {}
        total = 0.0
        open_ws = {w.id for w in self.workspaces.values() if w.open}
        for agent in self.agents.values():
            cost = _num(agent.usage.get("cost_usd")) or 0.0
            by_ws[agent.workspace_id] = by_ws.get(agent.workspace_id, 0.0) + cost
            if agent.workspace_id not in open_ws:
                continue
            total += cost
            entry = by_provider.setdefault(agent.provider_id, {
                "agents": 0, "active": 0, "reporting": 0, "cost_usd": 0.0, "tokens_in": 0, "tokens_out": 0,
            })
            entry["agents"] += 1
            entry["active"] += agent.status in ACTIVE
            entry["reporting"] += bool(agent.usage)
            entry["cost_usd"] += cost
            entry["tokens_in"] += int(agent.usage.get("tokens_in") or 0)
            entry["tokens_out"] += int(agent.usage.get("tokens_out") or 0)
        return {
            "rate_limits": self.rate_limits,
            "session_cost_usd": total,
            "today_cost_usd": self.ledger.get(date.today().isoformat(), 0.0),
            "by_workspace": by_ws,
            "by_provider": by_provider,
            "active": sum(1 for a in self.agents.values() if a.status in ACTIVE),
            "total_agents": len(self.agents),
            "quota": {pid: dict(entry) for pid, entry in self.quota.items()},  # cópia: a fila serializa depois
        }

    def _load_ledger(self) -> dict[str, float]:
        try:
            data = json.loads(self.ledger_path.read_text(encoding="utf-8"))
            return {str(k): float(v) for k, v in data.items()}
        except (OSError, ValueError, AttributeError):
            return {}

    def _add_to_ledger(self, delta: float) -> None:
        key = date.today().isoformat()
        self.ledger[key] = self.ledger.get(key, 0.0) + delta
        try:
            write_private_text(self.ledger_path, json.dumps(self.ledger, indent=2))
        except OSError:
            pass

    # ------------------------------------------------------------------ detecção de CLIs
    async def scan(self) -> dict[str, Any]:
        """Versão e modelos de cada IA configurada + quais CLIs conhecidas existem nesta máquina."""
        from . import settings as settings_mod

        self.detected = {**self.detected, "scanning": True}
        self.broadcast({"type": "detected", "detected": self.detected})
        providers = self.settings.providers
        found, presets = await asyncio.gather(
            asyncio.gather(*(settings_mod.detect_provider(p) for p in providers)),
            settings_mod.scan_presets(),
        )
        self.detected = {
            "providers": {p.id: d for p, d in zip(providers, found)},
            "presets": presets,
            "scanning": False,
            "updated_at": _now(),
        }
        self.broadcast({"type": "detected", "detected": self.detected})
        return self.detected

    # ------------------------------------------------------------------ ids de perfil
    def migrate_profile_ids(self, renames: dict[str, dict[str, str]] | None = None, backfill_labels: bool = False) -> bool:
        """
        Acerta as referências a ids de perfil (`orchestrator_profile` das sessões e `profile_id` dos agentes)
        depois que os ids dos perfis mudaram. `renames` são as trocas desta gravação das configurações
        (antigo → novo, por papel, aplicadas de uma vez só); o que não está nelas e não resolve tenta os
        aliases gravados em app.json (retomada depois de uma queda entre os dois arquivos). Referências que
        nenhum alias resolve ficam como estão (o erro aparece ao usar). `backfill_labels` preenche o
        `profile_label` de agentes antigos com o rótulo atual do perfil. Persiste e avisa a UI se algo mudou.
        """
        settings = self.settings
        renames = renames or {}

        def resolve(role: str, ref: str, marked: tuple[str, str] | None) -> Profile | None:
            """Perfil novo da referência, só se for a MESMA IA+modelo marcados: se o usuário trocou a IA ou o
            modelo de uma linha das configurações, a sessão já iniciada não é migrada para outro orquestrador."""
            moved = renames.get(role) or {}
            target_id = moved.get(ref, ref)
            find = settings.orchestrator if role == "orchestrators" else settings.executor
            target = find(target_id)
            if target is None or target.id == ref:
                return None
            if marked is not None and (target.provider, target.model) != marked:
                return None
            return target

        def sync_effort(agent: Agent, target: Profile) -> None:
            provider = _provider_from_snapshot(agent.provider_snapshot) or settings.provider(agent.provider_id)
            if provider and catalog.cli_key(provider.command, provider.adapter, provider.id) in ("claude", "codex"):
                agent.effort = target.effort  # o perfil renomeado (ex.: troca de effort) segue valendo

        changed = False
        for ws in self.workspaces.values():
            orch = self.agents.get(ws.orchestrator_id) if ws.orchestrator_id else None
            marked = ((ws.orchestrator_provider, ws.orchestrator_model) if ws.orchestrator_provider
                      else (orch.provider_id, orch.model) if orch else None)
            target = resolve("orchestrators", ws.orchestrator_profile, marked)
            if target is not None:
                ws.orchestrator_profile, changed = target.id, True
                if ws.orchestrator_snapshot is not None and isinstance(ws.orchestrator_snapshot, dict):
                    ws.orchestrator_snapshot = {**ws.orchestrator_snapshot, "profile": _profile_to_snapshot(target)}
                    ws.orchestrator_label = (target.label or "").strip()
                self.broadcast({"type": "workspace", "workspace": ws.public()})
        roles = {"orchestrator": "orchestrators", "executor": "executors"}
        for agent in self.agents.values():
            role = roles.get(agent.role)
            if not role:  # sessão avulsa: o "perfil" é a própria IA
                continue
            target = resolve(role, agent.profile_id, (agent.provider_id, agent.model))
            moved_id = target is not None
            touched = moved_id
            if target is not None:
                agent.profile_id = target.id
                sync_effort(agent, target)
            if backfill_labels and not agent.profile_label:
                profile = target or (settings.orchestrator if role == "orchestrators" else settings.executor)(agent.profile_id)
                if profile and (profile.provider, profile.model) != (agent.provider_id, agent.model):
                    profile = None  # a linha das configurações é de outra IA/modelo: não empresta o rótulo
                label = (profile.label if profile else "").strip()
                touched = touched or bool(label)
                agent.profile_label = label
            if (moved_id or backfill_labels) and agent.role == "orchestrator" and agent.title.startswith(ORCH_TITLE):
                title = ORCH_TITLE + (agent.profile_label or agent.profile_id)  # o título mostra o nome do agente ou, sem ele, o id
                touched = touched or title != agent.title
                agent.title = title
            if touched:
                changed = True
                self.broadcast({"type": "agent", "agent": agent.public()})
        if changed:
            self._save_state()
        return changed

    def _backfill_marks(self) -> None:
        """Sessões e agentes gravados antes das marcações (snapshots) ganham o que for possível deduzir agora."""
        settings = self.settings
        for agent in self.agents.values():
            if agent.provider_snapshot is None:
                found = settings.provider(agent.provider_id) or self._preset_provider(agent.provider_id)
                if found is not None:
                    agent.provider_snapshot = _provider_to_snapshot(found)
            if not agent.tracker:
                prov = (_provider_from_snapshot(agent.provider_snapshot) or settings.provider(agent.provider_id)
                        or self._preset_provider(agent.provider_id))
                if prov is not None:
                    agent.tracker = telemetry.tracker_for(prov)
        for ws in self.workspaces.values():
            snap = ws.orchestrator_snapshot
            if not (isinstance(snap, dict) and _profile_from_snapshot(snap.get("profile"))
                    and _provider_from_snapshot(snap.get("provider"))):
                ws.orchestrator_snapshot = None
                orch = self.agents.get(ws.orchestrator_id) if ws.orchestrator_id else None
                profile: Profile | None
                provider: Provider | None
                if orch is not None:
                    profile = Profile(id=orch.profile_id, provider=orch.provider_id, model=orch.model,
                                      label=orch.profile_label, effort=orch.effort)
                    provider = _provider_from_snapshot(orch.provider_snapshot)
                else:
                    profile = settings.orchestrator(ws.orchestrator_profile)
                    provider = (settings.provider(profile.provider) or self._preset_provider(profile.provider)) if profile else None
                if profile is not None and provider is not None:
                    self._stamp_orchestrator(ws, profile, provider)
                continue
            if not ws.orchestrator_label:
                ws.orchestrator_label = (_profile_from_snapshot(snap.get("profile")) or Profile(id="", provider="")).label.strip()
            ws.orchestrator_provider = ws.orchestrator_provider or str((snap.get("provider") or {}).get("id") or "")
            ws.orchestrator_model = ws.orchestrator_model or str((snap.get("profile") or {}).get("model") or "")

    # ------------------------------------------------------------------ persistência
    def _save_state(self) -> None:
        data = {
            "version": 2,
            "workspaces": [w.record() for w in self.workspaces.values()],
            "agents": [a.record() for a in self.agents.values()],
        }
        try:
            write_private_text(self.state_path, json.dumps(data, indent=2, ensure_ascii=False))
        except OSError:
            logger.warning("Não foi possível salvar %s", self.state_path)

    async def _restore(self) -> None:
        """
        Carrega o histórico de sessões. As que estavam abertas reabrem o orquestrador (--resume);
        os demais CLIs voltam fechados, prontos para reabrir pela lista de CLIs da sessão.
        """
        try:
            raw = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        legacy = isinstance(raw, list)  # v1: só a lista de workspaces
        for item in raw if legacy else raw.get("workspaces") or []:
            ws = Workspace(
                id=item["id"], name=item["name"], cwd=item["cwd"],
                orchestrator_profile=item.get("orchestrator_profile", ""),
                slug=item.get("slug") or slugify(item["name"]) or item["id"],
                summary=str(item.get("summary") or ""),
                orchestrator_id=None if legacy else item.get("orchestrator_id"),
                orchestrator_session_id=item.get("orchestrator_session_id"),
                created_at=item.get("created_at", _now()),
                open=bool(item.get("open", True)), closed_at=item.get("closed_at"),
                seq=int(item.get("seq") or 0),
                orchestrator_label=str(item.get("orchestrator_label") or ""),
                orchestrator_provider=str(item.get("orchestrator_provider") or ""),
                orchestrator_model=str(item.get("orchestrator_model") or ""),
                orchestrator_snapshot=item["orchestrator_snapshot"] if isinstance(item.get("orchestrator_snapshot"), dict) else None,
            )
            self.workspaces[ws.id] = ws
        for data in [] if legacy else raw.get("agents") or []:
            if data.get("workspace_id") in self.workspaces:
                agent = Agent.from_record(data)
                agent.hidden = agent.hidden or agent.role != "orchestrator"
                self.agents[agent.id] = agent
        self.migrate_profile_ids(backfill_labels=True)  # ids antigos → gerados (aliases de app.json)
        self._backfill_marks()  # sessões/agentes antigos ganham a marcação de IA e orquestrador
        for ws in self.workspaces.values():
            if ws.open and not Path(ws.cwd).is_dir():
                ws.open, ws.closed_at = False, _now()
            self.broadcast({"type": "workspace", "workspace": ws.public()})
        # Sem licença ativa nada sobe; `ensure_open_orchestrators` roda quando ela for ativada.
        await self.ensure_open_orchestrators()
        self._save_state()


def _inside(path: str, root: str) -> bool:
    """
    Compara pelo caminho real, não pelo texto: o cwd pode vir no formato curto 8.3 do Windows
    (C:\\Users\\GUILHE~1.FFE) e o Claude manda o longo; junctions e symlinks também apontam para dentro.
    """
    path, root = (os.path.normcase(os.path.realpath(p)) for p in (path, root))
    try:
        return os.path.commonpath([path, root]) == root
    except ValueError:  # drives diferentes (ou absoluto × relativo): fora
        return False


def _describe_input(tool_input: Any, limit: int = 200) -> str:
    """Resumo curto do input de uma ferramenta negada: o comando, o caminho ou o JSON cortado."""
    if isinstance(tool_input, dict):
        for key in ("command", "file_path", "notebook_path", "path", "url", "pattern", "query"):
            if isinstance(tool_input.get(key), str) and tool_input[key].strip():
                return tool_input[key].strip()[:limit]
        text = json.dumps(tool_input, ensure_ascii=False, default=str)
    else:
        text = "" if tool_input is None else str(tool_input)
    return text[:limit]


def hook_reply(agent: Agent, event: str, payload: dict[str, Any], lang: str = "") -> dict[str, Any]:
    """
    Corpo da resposta a um hook do Claude Code. Só o orquestrador recebe algo: o lembrete do papel a
    cada mensagem e após respostas do usuário (AskUserQuestion/ExitPlanMode), e a recusa de edições
    dentro da pasta do projeto (ele delega). Arquivos fora dela (plano, memória, scratchpad) passam.
    Executor só recebe resposta ao PermissionRequest (o Claude Code iria perguntar ao usuário): nega, com
    a mensagem que manda o modelo seguir por outro caminho. Não concede nada: só troca "perguntar" por "negar".
    """
    if agent.role == "executor" and event == "PermissionRequest":
        return {"hookSpecificOutput": {
            "hookEventName": event,
            "decision": {"behavior": "deny", "message": prompt_texts(lang)["DENY_PERMISSION"]},
        }}
    if agent.role != "orchestrator":
        return {}
    if event == "UserPromptSubmit":
        output: dict[str, Any] = {"additionalContext": prompt_texts(lang)["REMINDER_ON_PROMPT"]}
    elif event == "PostToolUse":
        output = {"additionalContext": prompt_texts(lang)["REMINDER_AFTER_ANSWER"]}
    elif event == "PreToolUse":
        tool_input = payload.get("tool_input")
        path = (tool_input.get("file_path") or tool_input.get("notebook_path")) if isinstance(tool_input, dict) else None
        if not isinstance(path, str) or not path:
            return {}
        if not _inside(os.path.join(str(payload.get("cwd") or agent.cwd), path), agent.cwd):
            return {}
        output = {"permissionDecision": "deny", "permissionDecisionReason": prompt_texts(lang)["DENY_EDIT"].format(path=path)}
    else:
        return {}
    return {"hookSpecificOutput": {"hookEventName": event, **output}}


def _num(value: Any) -> float | None:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _statusline_text(model: Any, cost: float | None, ctx_pct: float | None, limits: Any) -> str:
    parts = ["geppetto"]
    if model:
        parts.append(str(model))
    if ctx_pct is not None:
        parts.append(f"ctx {ctx_pct:.0f}%")
    if cost is not None:
        parts.append(f"${cost:.2f}")
    if isinstance(limits, dict):
        five = (limits.get("five_hour") or {}).get("used_percentage")
        week = (limits.get("seven_day") or {}).get("used_percentage")
        if five is not None:
            parts.append(f"5h {float(five):.0f}%")
        if week is not None:
            parts.append(f"7d {float(week):.0f}%")
    return " · ".join(parts)
