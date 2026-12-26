"""
Configuração do app: quais CLIs de IA estão instaladas (providers) e quais perfis cumprem cada
papel (orquestradores e executores). Persistida em ~/.geppetto/app.json.

Dois adaptadores:
- `claude`: o app sabe montar a linha de comando do Claude Code (modelo, permission mode,
  --settings com hooks http + statusLine, --mcp-config). Tem detecção exata de fim de tarefa e usage.
- `generic`: qualquer outra CLI interativa. A linha de comando vem de templates configuráveis; o fim
  da tarefa é detectado por silêncio do terminal e o usage fica indisponível.
"""

import asyncio
import json
import os
import re
import shutil
import subprocess
import threading
from copy import deepcopy
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from . import catalog
from .agy import is_agy
from .codex import is_codex
from .paths import home_dir
from .prompts import EXTRA_INSTRUCTIONS_MAX
from .proc import run_hidden, shim_argv
from .secure_fs import write_private_text

ADAPTERS = ("claude", "generic")
EFFORTS = catalog.CLI_INFO["claude"].effort.levels
CODEX_EFFORTS = catalog.CLI_INFO["codex"].effort.levels
PERMISSION_MODES = ("default", "acceptEdits", "plan", "bypassPermissions")


@dataclass
class Provider:
    id: str
    name: str
    command: str
    adapter: str = "generic"
    models: list[str] = field(default_factory=list)
    args: list[str] = field(default_factory=list)
    # Templates do adaptador generic. Placeholders: {model}, {prompt}, {mcp_config}.
    model_args: list[str] = field(default_factory=lambda: ["--model", "{model}"])
    prompt_args: list[str] = field(default_factory=list)  # vazio = cola o prompt no terminal
    mcp_args: list[str] = field(default_factory=list)  # vazio = não pode orquestrar
    # Como liberar uma pasta extra ao agente ({dir}); usado quando o prompt vai por arquivo.
    dir_args: list[str] = field(default_factory=list)
    # Subcomando que lista os modelos da versão instalada (ex.: ["models"]); vazio = usa `models`.
    models_cmd: list[str] = field(default_factory=list)
    # Argumentos do modo automático (sem pedir confirmação ao usuário), usados com General.auto_mode.
    auto_args: list[str] = field(default_factory=list)
    # Como retomar uma conversa anterior ({session_id}); o Claude usa --resume nativamente.
    resume_args: list[str] = field(default_factory=list)
    # Teclas que recusam uma pergunta de permissão num executor (CLIs sem hook de permissão):
    # o app as envia sozinho em vez de esperar o usuário. Vazio = Esc.
    deny_keys: str = ""
    env: dict[str, str] = field(default_factory=dict)
    enabled: bool = True

    @property
    def mcp_global(self) -> bool:
        """Recebe o MCP por uma entrada global registrada pelo app (agy), não por argumento."""
        return self.adapter == "generic" and not self.mcp_args and is_agy(self.command)

    @property
    def supports_mcp(self) -> bool:
        return self.adapter == "claude" or bool(self.mcp_args) or self.mcp_global \
            or catalog.command_key(self.command) in catalog.ORCHESTRATOR_KEYS

    @property
    def can_orchestrate(self) -> bool:
        """Fonte única de "pode orquestrar" (a UI usa este campo)."""
        return self.supports_mcp


@dataclass
class Profile:
    """
    Um par provider+modelo com um papel. O `id` é GERADO (`profile_id_for`/`assign_profile_ids`) e
    recalculado a cada carga e gravação: nunca é entrada do usuário. `label` é o "Nome do agente"
    (opcional): o nome do personagem no Escritório 2D e no painel. Nos executores, `strengths`,
    `avoid_for` (tipos de tarefa do catálogo) e `cost_tier` (1–5) sobrescrevem o catálogo; None =
    herda dele. `description` vazia herda o resumo do catálogo.
    """
    id: str
    provider: str
    model: str = "default"
    label: str = ""
    description: str = ""
    strengths: list[str] | None = None
    avoid_for: list[str] | None = None
    cost_tier: int | None = None
    effort: str = ""  # Claude: --effort; Codex: -c model_reasoning_effort; vazio = padrão do CLI/modelo


OFFICE_THEMES = ("office", "cyberpunk", "gym")  # ids em ui/src/components/office/themes/
DEFAULT_OFFICE_THEME = "office"


def normalize_office_theme(value: Any) -> str:
    """Id de tema conhecido (sem diferenciar maiúsculas/espaços) ou o padrão; nunca levanta."""
    text = value.strip().lower() if isinstance(value, str) else ""
    return text if text in OFFICE_THEMES else DEFAULT_OFFICE_THEME


CLOSE_MODES = ("auto", "review", "timer")


def normalize_close_mode(value: Any) -> str:
    text = value.strip().lower() if isinstance(value, str) else ""
    return text if text in CLOSE_MODES else "review"


def normalize_close_seconds(value: Any) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = 120
    return max(10, min(3600, n))


UPDATE_CHANNELS = ("stable", "beta")
DEFAULT_UPDATE_CHANNEL = "stable"


def normalize_update_channel(value: Any) -> str:
    """Canal de atualizações; qualquer valor desconhecido (ou ausente, em app.json antigo) vira "stable"."""
    text = value.strip().lower() if isinstance(value, str) else ""
    return text if text in UPDATE_CHANNELS else DEFAULT_UPDATE_CHANNEL


def normalize_language(value: Any) -> str:
    text = value.strip().lower() if isinstance(value, str) else ""
    if text.startswith("en"):
        return "en"
    if text.startswith("pt"):
        return "pt-BR"
    return ""


def normalize_extra(value: Any) -> str:
    return value.strip()[:EXTRA_INSTRUCTIONS_MAX].strip() if isinstance(value, str) else ""


@dataclass
class General:
    default_orchestrator: str = ""
    permission_mode: str = "acceptEdits"
    max_parallel: int = 4
    # generic: segundos sem saída no terminal para considerar a tarefa concluída.
    idle_seconds: int = 20
    # Todos os CLIs abertos pelo app rodam com os `auto_args` da IA (sem pedir confirmação).
    auto_mode: bool = False
    # Fechamento dos executores concluídos: "auto" (idle e resultado já entregue por wait_agents),
    # "review" (nunca fecha sozinho) ou "timer" (idle há `executor_close_after_seconds`).
    executor_close_mode: str = "review"
    executor_close_after_seconds: int = 120
    # Notifica o usuário nativamente quando fora de foco ao concluir demanda ou precisar dele.
    notifications: bool = True
    # "Palco": mostra os agentes ativos da sessão como personagens na lateral esquerda (opcional).
    agent_stage: bool = False
    # Tema visual do Palco ("office" | "cyberpunk" | "gym"); valor desconhecido cai em "office".
    office_theme: str = DEFAULT_OFFICE_THEME
    # Graça (s) em que wait_agents não devolve um agente parado na pergunta de confiança de pasta (0 = desliga).
    trust_wait_seconds: int = 180
    # Executor claude: `MCP_TIMEOUT` (ms) injetado no env para não esperar MCPs globais lentos (0 = não injeta).
    executor_mcp_timeout_ms: int = 8000
    # Idioma dos prompts de IA ("" = ainda não escolhido, "pt-BR" ou "en").
    language: str = ""
    # Instruções extras do usuário (anexadas aos prompts; o núcleo continua travado).
    orchestrator_extra_instructions: str = ""
    executor_extra_instructions: str = ""
    # O usuário já concluiu ou pulou o tutorial de primeiros passos.
    onboarding_done: bool = False
    # Canal de atualizações: "stable" (padrão) ou "beta" (versões de teste antes de todos).
    update_channel: str = DEFAULT_UPDATE_CHANNEL


ROLE_KEYS = ("orchestrators", "executors")
MAX_ALIASES = 500  # por papel; passando disso, os mais antigos saem


@dataclass
class AppSettings:
    providers: list[Provider] = field(default_factory=list)
    orchestrators: list[Profile] = field(default_factory=list)
    executors: list[Profile] = field(default_factory=list)
    general: General = field(default_factory=General)
    # Id antigo → id gerado, por papel ({"orchestrators": {...}, "executors": {...}}). Mantido pelo app
    # (nunca pela UI): referências persistidas ou lembradas por um orquestrador com o id antigo ainda resolvem.
    id_aliases: dict[str, dict[str, str]] = field(default_factory=lambda: {role: {} for role in ROLE_KEYS})

    def provider(self, provider_id: str) -> Provider | None:
        return next((p for p in self.providers if p.id == provider_id), None)

    def _profile(self, role: str, profile_id: str) -> Profile | None:
        profiles = getattr(self, role)
        found = next((p for p in profiles if p.id == profile_id), None)
        if found:
            return found
        alias = (self.id_aliases.get(role) or {}).get(profile_id)  # id antigo → novo, antes de dar erro
        return next((p for p in profiles if p.id == alias), None) if alias else None

    def orchestrator(self, profile_id: str) -> Profile | None:
        return self._profile("orchestrators", profile_id)

    def executor(self, profile_id: str) -> Profile | None:
        return self._profile("executors", profile_id)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        for raw, prov in zip(data["providers"], self.providers):
            raw["can_orchestrate"] = prov.can_orchestrate
        return data


# CLIs conhecidas, oferecidas pela varredura "Detectar instaladas". `models` é o fallback de quem não
# tem subcomando para listar modelos (Claude aceita os aliases, que apontam sempre para o mais novo).
PRESETS: list[Provider] = [
    Provider(
        id="claude", name="Claude Code", command="claude", adapter="claude",
        models=["opus", "sonnet", "haiku", "fable",
                "claude-opus-5-6", "claude-sonnet-5-6", "claude-haiku-5-5", "claude-fable-5-2"],
        auto_args=["--permission-mode", "auto"],
    ),
    Provider(
        id="agy", name="Antigravity CLI (Gemini)", command="agy", adapter="generic",
        models=[
            "gemini-4-neon-xhigh", "gemini-4-neon-high", "gemini-4-neon-medium", "gemini-4-neon-low",
            "gemini-4-carbon-high", "gemini-4-carbon-medium", "gemini-4-carbon-low",
            "gemini-helium-xhigh", "gemini-helium-high", "gemini-helium-medium", "gemini-helium-low",
            "gemini-4-hydrogen-xhigh", "gemini-4-hydrogen-high", "gemini-4-hydrogen-medium", "gemini-4-hydrogen-low",
            "claude-opus-5-5-high", "claude-opus-5-5-medium", "claude-opus-5-5-low",
            "claude-sonnet-5-5-high", "claude-sonnet-5-5-medium", "claude-sonnet-5-5-low",
        ],
        args=["--mode", "accept-edits"],
        prompt_args=["-i", "{prompt}"], dir_args=["--add-dir", "{dir}"],
        models_cmd=["models"], auto_args=["--dangerously-skip-permissions"],
        resume_args=["--conversation", "{session_id}"],
        deny_keys="\x1b",  # "esc to cancel" na pergunta "Run this command?" (agy 1.5.6)
    ),
    Provider(
        id="gemini", name="Gemini CLI", command="gemini", adapter="generic",
        models=["gemini-4-neon", "gemini-4-carbon", "gemini-helium", "gemini-4-hydrogen"], prompt_args=["-i", "{prompt}"],
        dir_args=["--include-directories", "{dir}"], auto_args=["--yolo"],
    ),
    Provider(
        id="cursor", name="Cursor Agent", command="cursor-agent", adapter="generic",
        models=["auto", "composer-2.5", "composer-2.5-fast", "grok-4.7", "muse-wonder-1.0-high", "kimi-k3-high",
                "deepseek-v41-flash-1017-high"],
        prompt_args=["{prompt}"], models_cmd=["models"], auto_args=["--force"],
        resume_args=["--resume", "{session_id}"],
    ),
    Provider(
        id="codex", name="Codex CLI (ChatGPT)", command="codex", adapter="generic",
        models=["gpt-6.2-sol", "gpt-6.3-astra", "gpt-6.1-terra", "gpt-6-luna"],
        model_args=["-m", "{model}"], prompt_args=["{prompt}"],
        auto_args=["--dangerously-bypass-approvals-and-sandbox"],
    ),
]

# Nomes alternativos do executável de um preset (o Cursor instala `agent` nas versões novas).
ALT_COMMANDS: dict[str, list[str]] = {"cursor": ["agent"]}


def default_settings() -> AppSettings:
    """Configuração inicial vazia: cada máquina monta IAs e papéis via Detectar instaladas."""
    return AppSettings()


def claude_agy_fixture() -> AppSettings:
    """Preset Claude + agy usado em testes e exemplos; não é gravado automaticamente no app."""
    return AppSettings(
        providers=[deepcopy(PRESETS[0]), deepcopy(PRESETS[1])],
        orchestrators=[Profile(id="opus", provider="claude", model="opus", label="Opus")],
        executors=[
            Profile(
                id="sonnet", provider="claude", model="sonnet", label="Sonnet",
                description="Código: implementação, testes, refatoração e revisão técnica.",
            ),
            Profile(
                id="gemini", provider="agy", model="gemini-3.8-flash-medium", label="Gemini",
                description="Pesquisa, síntese, documentação e análise de texto.",
            ),
        ],
        general=General(default_orchestrator="opus"),
    )


def _clean_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(v) for v in value if str(v).strip() != ""]


def _task_types(value: Any) -> list[str] | None:
    """Lista de tipos de tarefa do catálogo; desconhecidos são descartados. None = herda do catálogo."""
    if not isinstance(value, list):
        return None
    return [t for t in dict.fromkeys(str(v).strip() for v in value) if t in catalog.TASK_TYPES]


def _cost_tier(value: Any) -> int | None:
    try:
        tier = int(value)
    except (TypeError, ValueError):
        return None
    return tier if 1 <= tier <= 5 else None


_ID_UNSAFE = re.compile(r"[^a-z0-9.]+")


def _id_slug(text: str) -> str:
    return _ID_UNSAFE.sub("-", str(text).strip().lower()).strip("-")


def profile_id_for(provider_id: str, model: str, effort: str = "") -> str:
    """
    Id estável de um perfil, gerado da IA, do modelo e do reasoning/effort: `<provider>-<modelo>[-<effort>]`,
    em minúsculas e só com [a-z0-9.-] (qualquer outro caractere vira "-"). É o id que o orquestrador vê em
    `list_executors` e usa em `spawn_agents`. Effort vazio = padrão do CLI/modelo, sem sufixo; o nível que já
    vem no modelo (agy/Cursor: `gemini-4-hydrogen-medium`) não é repetido. Exemplos: `claude-sonnet-xhigh`,
    `codex-gpt-6-astra-low`, `agy-gemini-4-hydrogen-medium`, `cursor-grok-4.7-medium-fast`, `claude-opus`.
    Colisões dentro de um mesmo papel são resolvidas por `assign_profile_ids`.
    """
    model = (model or "").strip().lower() or "default"
    effort = (effort or "").strip().lower()
    parts = [provider_id, model]
    if effort and catalog.split_level(model)[1] != effort:
        parts.append(effort)
    return "-".join(slug for slug in map(_id_slug, parts) if slug) or "perfil"


def assign_profile_ids(profiles: list[Profile]) -> None:
    """
    Grava o id gerado em cada perfil de UM papel (orquestradores e executores são espaços separados).
    Em colisão, a ordem da lista decide: o 1º fica com o id puro e os seguintes ganham `-2`, `-3`…
    """
    used: set[str] = set()
    for prof in profiles:
        base = profile_id_for(prof.provider, prof.model, prof.effort)
        new, n = base, 2
        while new in used:
            new, n = f"{base}-{n}", n + 1
        prof.id = new
        used.add(new)


def _clean_aliases(value: Any) -> dict[str, str]:
    if not isinstance(value, dict):
        return {}
    return {str(k): str(v) for k, v in value.items() if str(k).strip() and str(v).strip()}


def _compose_aliases(
    previous: Any, renames: dict[str, dict[str, str]], current: dict[str, set[str]],
) -> dict[str, dict[str, str]]:
    """
    Aliases (antigo → novo) por papel: os já gravados seguem a nova troca (se o destino foi renomeado, aponta
    para o id de agora), as trocas desta passada entram por cima e o que não serve mais sai (destino que
    não existe, ou chave que hoje é um id de verdade — o id direto sempre vence na busca).
    """
    previous = previous if isinstance(previous, dict) else {}
    out: dict[str, dict[str, str]] = {}
    for role in ROLE_KEYS:
        moved = renames.get(role) or {}
        merged = {k: moved.get(v, v) for k, v in _clean_aliases(previous.get(role)).items()}
        merged.update(moved)
        kept = {k: v for k, v in merged.items() if k != v and k not in current[role] and v in current[role]}
        out[role] = dict(list(kept.items())[-MAX_ALIASES:])
    return out


def prune_orphan_profiles(data: dict[str, Any]) -> dict[str, Any]:
    """Remove papéis cujo provider não está na lista de IAs (ex.: IA removida na aba IAs instaladas)."""
    raw = deepcopy(data)
    known = {
        str(p.get("id", "")).strip()
        for p in raw.get("providers") or []
        if isinstance(p, dict) and str(p.get("id", "")).strip()
    }
    for key in ("orchestrators", "executors"):
        kept = [
            p for p in raw.get(key) or []
            if isinstance(p, dict) and str(p.get("provider", "")).strip() in known
        ]
        raw[key] = kept
    general = raw.get("general") if isinstance(raw.get("general"), dict) else {}
    orch_ids = [str(o.get("id", "")).strip() for o in raw.get("orchestrators") or [] if isinstance(o, dict)]
    default_orch = str(general.get("default_orchestrator") or "").strip()
    if default_orch not in orch_ids:
        general = {**general, "default_orchestrator": orch_ids[0] if orch_ids else ""}
        raw["general"] = general
    return raw


def from_dict(data: dict[str, Any], *, repair_orphans: bool = False) -> AppSettings:
    """Constrói e valida. Levanta ValueError com mensagem legível para a interface."""
    return parse_settings(data, repair_orphans=repair_orphans)[0]


def parse_settings(
    data: dict[str, Any], *, repair_orphans: bool = False,
) -> tuple[AppSettings, dict[str, dict[str, str]]]:
    """
    `from_dict` + as trocas de id desta passada (`{"orchestrators": {antigo: novo}, "executors": {...}}`).
    Os ids dos perfis são sempre RECALCULADOS (`assign_profile_ids`): o `id` que vem em `data` só diz como
    as referências existentes (sessões, agentes, orquestrador padrão) chamavam o perfil até agora e, se
    mudou, vira uma troca. Perfis novos podem vir sem id.
    """
    if not isinstance(data, dict):
        raise ValueError("Configuração inválida.")
    if repair_orphans:
        data = prune_orphan_profiles(data)

    providers: list[Provider] = []
    for raw in data.get("providers") or []:
        pid = str(raw.get("id", "")).strip()
        command = str(raw.get("command", "")).strip()
        if not pid or not command:
            raise ValueError("Toda IA precisa de id e comando.")
        adapter = str(raw.get("adapter", "generic"))
        if adapter not in ADAPTERS:
            raise ValueError(f"Adaptador inválido em '{pid}': {adapter}")
        env = raw.get("env") or {}
        providers.append(Provider(
            id=pid,
            name=str(raw.get("name") or pid),
            command=command,
            adapter=adapter,
            models=_clean_list(raw.get("models")),
            args=_clean_list(raw.get("args")),
            model_args=_clean_list(raw.get("model_args", ["--model", "{model}"])),
            prompt_args=_clean_list(raw.get("prompt_args")),
            mcp_args=_clean_list(raw.get("mcp_args")),
            dir_args=_clean_list(raw.get("dir_args")),
            models_cmd=_clean_list(raw.get("models_cmd")),
            auto_args=_clean_list(raw.get("auto_args")),
            resume_args=_clean_list(raw.get("resume_args")),
            deny_keys=str(raw.get("deny_keys") or ""),
            env={str(k): str(v) for k, v in env.items()} if isinstance(env, dict) else {},
            enabled=bool(raw.get("enabled", True)),
        ))
    _ensure_unique([p.id for p in providers], "IA")
    known = {p.id: p for p in providers}

    def profiles(key: str, role: str) -> tuple[list[Profile], dict[str, str]]:
        out: list[Profile] = []
        old_ids: list[str] = []
        for raw in data.get(key) or []:
            avoid_for = _task_types(raw.get("avoid_for"))
            strengths = _task_types(raw.get("strengths"))
            if strengths is not None and avoid_for:  # o mesmo tipo nas duas listas: evitar vence
                strengths = [t for t in strengths if t not in avoid_for]
            prof = Profile(
                id="",
                provider=str(raw.get("provider", "")).strip(),
                model=str(raw.get("model") or "default").strip() or "default",
                label=str(raw.get("label") or "").strip(),
                description=str(raw.get("description") or ""),
                strengths=strengths,
                avoid_for=avoid_for,
                cost_tier=_cost_tier(raw.get("cost_tier")),
                effort=str(raw.get("effort") or "").strip().lower(),
            )
            name = profile_id_for(prof.provider, prof.model, prof.effort)  # só para as mensagens de erro
            if prof.provider not in known:
                raise ValueError(f"{role.capitalize()} '{name}' usa uma IA inexistente: '{prof.provider}'.")
            prov = known[prof.provider]
            cli_key = catalog.cli_key(prov.command, prov.adapter, prov.id)
            spec = catalog.CLI_INFO[cli_key].effort
            if prof.effort:
                if spec.mode != "flag" or prof.effort not in spec.levels:
                    if spec.mode != "flag" or not spec.levels:
                        raise ValueError(f"{role.capitalize()} '{name}': effort inválido para {cli_key}: {prof.effort} (ajuste não suportado por flag).")
                    raise ValueError(f"{role.capitalize()} '{name}': effort inválido: {prof.effort} (use {', '.join(spec.levels)}).")
            out.append(prof)
            old_ids.append(str(raw.get("id") or "").strip())
        assign_profile_ids(out)
        moved: dict[str, str] = {}
        seen: set[str] = set()
        for old, prof in zip(old_ids, out):
            if old and old not in seen:  # id repetido na entrada: vale o 1º
                seen.add(old)
                if old != prof.id:
                    moved[old] = prof.id
        return out, moved

    orchestrators, orch_moved = profiles("orchestrators", "orquestrador")
    executors, exec_moved = profiles("executors", "executor")
    renames = {"orchestrators": orch_moved, "executors": exec_moved}
    for prof in orchestrators:
        if not known[prof.provider].supports_mcp:
            raise ValueError(
                f"O orquestrador '{prof.id}' usa '{prof.provider}', que não tem suporte a MCP "
                "configurado (preencha 'Argumentos MCP' da IA) — sem MCP ele não consegue abrir subagentes."
            )
    aliases = _compose_aliases(
        data.get("id_aliases"), renames,
        {"orchestrators": {p.id for p in orchestrators}, "executors": {p.id for p in executors}},
    )

    raw_general = data.get("general") or {}
    general = General(
        default_orchestrator=str(raw_general.get("default_orchestrator") or ""),
        permission_mode=str(raw_general.get("permission_mode") or "acceptEdits"),
        max_parallel=max(1, int(raw_general.get("max_parallel") or 4)),
        idle_seconds=max(3, int(raw_general.get("idle_seconds") or 20)),
        auto_mode=bool(raw_general.get("auto_mode", False)),
        executor_close_mode=normalize_close_mode(
            raw_general["executor_close_mode"] if "executor_close_mode" in raw_general
            else ("auto" if raw_general.get("close_completed_clis") else "review")),
        executor_close_after_seconds=normalize_close_seconds(raw_general.get("executor_close_after_seconds", 120)),
        notifications=bool(raw_general.get("notifications", True)),
        agent_stage=bool(raw_general.get("agent_stage", False)),
        office_theme=normalize_office_theme(raw_general.get("office_theme")),
        trust_wait_seconds=max(0, int(raw_general.get("trust_wait_seconds", 180) or 0)),
        executor_mcp_timeout_ms=max(0, int(raw_general.get("executor_mcp_timeout_ms", 8000) or 0))
        if "executor_mcp_timeout_ms" in raw_general else 8000,
        language=normalize_language(raw_general.get("language")),
        orchestrator_extra_instructions=normalize_extra(raw_general.get("orchestrator_extra_instructions")),
        executor_extra_instructions=normalize_extra(raw_general.get("executor_extra_instructions")),
        onboarding_done=bool(raw_general.get("onboarding_done", False)),
        update_channel=normalize_update_channel(raw_general.get("update_channel")),
    )
    if general.permission_mode not in PERMISSION_MODES:
        raise ValueError(f"permission_mode inválido: {general.permission_mode}")
    orch_ids = {o.id for o in orchestrators}
    default = orch_moved.get(general.default_orchestrator, general.default_orchestrator)  # id antigo → gerado
    if default not in orch_ids:
        default = aliases["orchestrators"].get(default, default)
    general.default_orchestrator = default
    if orchestrators and default not in orch_ids:
        general.default_orchestrator = orchestrators[0].id

    settings = AppSettings(
        providers=providers, orchestrators=orchestrators, executors=executors, general=general, id_aliases=aliases,
    )
    return settings, renames


def _ensure_unique(ids: list[str], what: str) -> None:
    seen = set()
    for i in ids:
        if i in seen:
            raise ValueError(f"Id de {what} duplicado: '{i}'.")
        seen.add(i)


# v1: 1ª versão do app (presets sem -i/--add-dir, modelos inexistentes). v2: presets medidos nos CLIs reais.
# v3: modo automático, listagem de modelos pelo próprio CLI e retomada de conversa.
# v4: executores com strengths/avoid_for/cost_tier (ausentes = herdam do catálogo).
# v5: ids dos perfis gerados (`profile_id_for`) e `id_aliases` (id antigo → novo, por papel).
SCHEMA_VERSION = 5

# Listas de modelos que presets antigos gravaram e que não existem mais nos CLIs reais.
_STALE_MODEL_LISTS = [
    ["gemini-3.8-pro", "gemini-3.8-flash-medium"],
    [
        "gemini-3.8-flash-high", "gemini-3.8-flash-medium", "gemini-3.8-flash-low",
        "gemini-3.1-pro-high", "gemini-3.1-pro-low",
    ],
]


def upgrade_raw(raw: dict[str, Any]) -> bool:
    """
    Migra um app.json de esquema anterior. Até a v3, IAs conhecidas (mesmo id de um preset) recebem
    os argumentos atuais do preset nos campos que estiverem vazios, e a lista de modelos é trocada só
    se ainda for a lista padrão antiga. Esse preenchimento roda só para arquivos < v3: um campo que o
    usuário esvaziou depois disso continua vazio. A v4 só acrescenta campos opcionais aos perfis
    (ausentes = herdam do catálogo). A v5 troca os ids manuais pelos gerados: isso acontece em `parse_settings`
    (que registra os aliases), não aqui. Retorna True se o arquivo mudou.
    """
    version = int(raw.get("version") or 1)
    if version >= SCHEMA_VERSION:
        return False
    raw["version"] = SCHEMA_VERSION
    if version >= 3:
        return True
    presets = {p.id: p for p in PRESETS}
    for prov in raw.get("providers") or []:
        if not isinstance(prov, dict):
            continue
        preset = presets.get(str(prov.get("id")))
        if not preset:
            continue
        for key in ("prompt_args", "dir_args", "args", "models_cmd", "auto_args", "resume_args"):
            if not prov.get(key) and getattr(preset, key):
                prov[key] = list(getattr(preset, key))
        if prov.get("models") in _STALE_MODEL_LISTS:
            prov["models"] = list(preset.models)
    return True


class SettingsStore:
    """Leitura/escrita thread-safe de ~/.geppetto/app.json."""

    def __init__(self, path: Path | None = None):
        self.path = path or (home_dir() / "app.json")
        self._lock = threading.Lock()
        self._settings = self._load()

    def _load(self) -> AppSettings:
        if self.path.exists():
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                if not isinstance(raw, dict):
                    raise TypeError("app.json deve ser um objeto JSON.")
                upgraded = upgrade_raw(raw)
                pruned = prune_orphan_profiles(raw)
                settings, renames = parse_settings(pruned)
                # Ids antigos → gerados (e aliases) são gravados na hora; o Manager acerta as referências
                # persistidas em workspaces.json ao restaurar (e, se o app cair antes, os aliases resolvem).
                if upgraded or pruned != raw or any(renames.values()) or pruned.get("id_aliases") != settings.id_aliases:
                    self._write(settings)
                return settings
            except (ValueError, json.JSONDecodeError, TypeError):
                backup = self.path.with_suffix(".invalid.json")
                self.path.replace(backup)
        settings = default_settings()
        self._write(settings)
        return settings

    def _write(self, settings: AppSettings) -> None:
        data = {"version": SCHEMA_VERSION, **asdict(settings)}  # can_orchestrate é derivado: não persiste
        write_private_text(self.path, json.dumps(data, indent=2, ensure_ascii=False))

    def get(self) -> AppSettings:
        with self._lock:
            return deepcopy(self._settings)

    def save(self, data: dict[str, Any]) -> AppSettings:
        return self.save_with_renames(data)[0]

    def save_with_renames(self, data: dict[str, Any]) -> tuple[AppSettings, dict[str, dict[str, str]]]:
        """
        Valida, recalcula os ids dos perfis (o `id` enviado pela UI é ignorado como valor: só indica o id
        antigo para a migração) e grava. Devolve também as trocas (antigo → novo, por papel) para o chamador
        acertar as referências vivas e persistidas. Os aliases são do app: o que a UI mandar neles não vale.
        """
        with self._lock:
            if isinstance(data, dict):
                data = {**data, "id_aliases": deepcopy(self._settings.id_aliases)}
            settings, renames = parse_settings(data, repair_orphans=True)
            self._write(settings)
            self._settings = settings
        return deepcopy(settings), renames


def resolve_command(command: str) -> str | None:
    """Caminho absoluto do executável (PATH, caminho direto ou shims .cmd do npm)."""
    candidate = Path(command).expanduser()
    from .terminal import fresh_path

    found = str(candidate) if candidate.is_absolute() and candidate.is_file() else shutil.which(command, path=fresh_path())
    # npm instala também um shim POSIX sem extensão; no Windows precisamos do executável/shim nativo.
    if os.name == "nt" and found and not Path(found).suffix:
        for suffix in (".exe", ".cmd", ".bat"):
            native = Path(found + suffix)
            if native.is_file():
                return str(native)
    return found


def _run(path: str, args: list[str], timeout: float = 15) -> str:
    from .terminal import fresh_path

    try:
        proc = run_hidden(
            shim_argv(path, args), capture_output=True, text=True, timeout=timeout, check=False,
            encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL,
            env={**os.environ, "PATH": fresh_path()},
        )
        return (proc.stdout or proc.stderr or "").strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


# Um id de modelo: minúsculas, dígitos e . _ : / - (descarta cabeçalhos como "Fetching…" / "Available models").
_MODEL_ID = re.compile(r"^[a-z0-9][a-z0-9._:/-]*$")


def parse_models(output: str) -> list[str]:
    """Primeira coluna de cada linha da saída de `<cli> models` que pareça um id de modelo."""
    models: list[str] = []
    for line in output.splitlines():
        token = (line.strip().lstrip("-*•> ").split() or [""])[0]
        if _MODEL_ID.match(token) and any(c.isdigit() or c == "-" for c in token) and token not in models:
            models.append(token)
    return models


async def detect(command: str, models_cmd: list[str] | None = None) -> dict[str, Any]:
    """Caminho, versão e (se o CLI souber listar) os modelos da versão instalada."""
    path = resolve_command(command)
    if not path:
        return {"command": command, "installed": False, "path": None, "version": "", "models": []}
    version_task = asyncio.to_thread(_run, path, ["--version"])
    models_task = (asyncio.to_thread(_codex_models) if is_codex(command) else
                   asyncio.to_thread(_run, path, list(models_cmd), 40) if models_cmd else asyncio.sleep(0, ""))
    version, models_out = await asyncio.gather(version_task, models_task)
    first = (version.splitlines() or [""])[0]
    number = re.search(r"\d+(?:\.\d+)+[\w.+-]*", first)  # "2.1.281 (Claude Code)" → "2.1.281"
    return {
        "command": command, "installed": True, "path": path,
        "version": number.group(0) if number else first[:120],
        "models": models_out if isinstance(models_out, list) else parse_models(models_out),
    }


def _codex_models() -> list[str]:
    """Catálogo que a própria CLI Codex mantém na máquina (ela não tem `models`)."""
    cache = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "models_cache.json"
    try:
        data = json.loads(cache.read_text(encoding="utf-8"))
        return [m["slug"] for m in data.get("models", [])
                if isinstance(m, dict) and m.get("visibility") == "list" and isinstance(m.get("slug"), str)]
    except (OSError, ValueError, TypeError):
        return []


async def detect_provider(provider: Provider) -> dict[str, Any]:
    return await detect(provider.command, provider.models_cmd)


async def scan_presets() -> list[dict[str, Any]]:
    """
    Detecta quais CLIs conhecidas existem nesta máquina (tentando os nomes alternativos), com o
    modelo que o catálogo recomenda para o executor criado junto (`recommended_model`, `suggested_id`).
    """

    async def one(preset: Provider) -> dict[str, Any]:
        found = await detect_provider(preset)
        for alt in ALT_COMMANDS.get(preset.id, []):
            if found["installed"]:
                break
            found = await detect(alt, preset.models_cmd)
        data = asdict(preset)
        data["can_orchestrate"] = preset.can_orchestrate
        if found["installed"]:
            data["command"] = found["command"]
        key = catalog.cli_key(data["command"], preset.adapter, preset.id)
        model = catalog.recommended_model(key, found["models"] or preset.models)
        card = catalog.describe(data["command"], preset.adapter, preset.id, model)
        return {
            **data,
            "detection": found,
            "recommended_model": model,
            "suggested_id": card["short_id"],
            "cli": key,
            "effort_spec": asdict(catalog.CLI_INFO[key].effort),
        }

    return list(await asyncio.gather(*(one(p) for p in PRESETS)))
