"""
Export dos agentes do Geppetto para o Orca (Configurações → Papéis → "Exportar agentes" e tela de licença).

Grava, numa pasta do usuário (`~/Documents/geppetto-export-orca`), o setup de agentes pronto para outro
orquestrador. Foi pensado para o Orca, que lança cada worker com `--agent/--model/--effort`:

- `AGENTES.md` (en: `AGENTS-EXPORT.md`): guia para pessoas e para o orquestrador, com a ordem de preferência
  por tipo de tarefa (o mesmo `catalog.ranking` do `list_executors`), o histórico real e as regras de escolha.
- `agentes.json` (en: `agents.json`): os mesmos dados, legíveis por máquina (`format` = EXPORT_FORMAT).
- `skill/<SKILL>/SKILL.md`: o guia como skill do Claude Code. A UI só SUGERE copiá-la para `~/.claude/skills`
  (o app nunca grava nas configurações globais dos CLIs).

Nunca exporta segredos: de `Provider.env` vão só os nomes das variáveis. Não inclui cota (é leitura do momento).
"""

from __future__ import annotations

import json
import logging
import sys
from datetime import date
from pathlib import Path
from typing import Any

from . import __version__, catalog
from .history import MIN_SAMPLES

log = logging.getLogger(__name__)

EXPORT_FORMAT = "geppetto-agents-export/1"
EXPORT_DIRNAME = "geppetto-export-orca"
ORCA_LAUNCH = "orca orchestration worker-start --agent <agent> [--model <model> [--effort <effort>]]"

# Comando do CLI no Geppetto → id do agente no Orca (`orca agent installed`). Desconhecido: o próprio comando.
_ORCA_AGENT = {
    "claude": "claude",
    "agy": "antigravity",
    "antigravity": "antigravity",
    "codex": "codex",
    "cursor-agent": "cursor",
    "cursor": "cursor",
}

_FILES = {
    "pt-BR": {"markdown": "AGENTES.md", "json": "agentes.json", "skill": "geppetto-agentes"},
    "en": {"markdown": "AGENTS-EXPORT.md", "json": "agents.json", "skill": "geppetto-agents"},
}


def _lang(value: Any) -> str:
    return "en" if value == "en" else "pt-BR"


def default_dir() -> Path:
    """Pasta padrão do export (fora de `~/.geppetto`: é para o usuário abrir, copiar e guardar)."""
    return Path.home() / "Documents" / EXPORT_DIRNAME


def orca_agent(command: str, provider_id: str) -> str:
    """Id do agente no Orca a partir do comando do CLI (sem caminho nem extensão do Windows)."""
    name = Path(command or "").name.lower()
    for suffix in (".cmd", ".exe", ".bat", ".ps1"):
        if name.endswith(suffix):
            name = name[: -len(suffix)]
    return _ORCA_AGENT.get(name) or _ORCA_AGENT.get(provider_id) or name or provider_id


def orca_launch(agent: str, model: str, effort: str) -> dict[str, str]:
    """Parâmetros do Orca. `default` = modelo padrão do CLI (sem `--model`); `--effort` exige `--model`."""
    model = "" if model in ("", "default") else model
    effort = effort if model else ""
    flags = f"--agent {agent}"
    if model:
        flags += f" --model {model}"
    if effort:
        flags += f" --effort {effort}"
    return {"agent": agent, "model": model, "effort": effort, "flags": flags}


def _fit(executor: dict[str, Any], task_type: str) -> str:
    if task_type in executor["avoid_for"]:
        return "avoid"
    if task_type in executor["strengths"]:
        return "strong"
    if f"{task_type}*" in executor["strengths"]:
        return "strong_estimated"
    return "neutral"


def build_export(settings: Any, stats: dict[tuple[str, str], dict[str, dict]], lang: Any = "pt-BR",
                 today: date | None = None) -> dict[str, Any]:
    """Junta perfis, catálogo e histórico (mesmos dados do `list_executors`, sem cota) num dicionário exportável."""
    lang = _lang(lang)
    executors: list[dict[str, Any]] = []
    for profile in settings.executors:
        provider = settings.provider(profile.provider)
        if not provider:
            continue
        view = catalog.executor_view(profile, provider, stats.get((provider.id, profile.model)), lang)
        view.update({
            "provider": provider.id,
            "provider_name": provider.name,
            "enabled": bool(provider.enabled),
            "orca": orca_launch(orca_agent(provider.command, provider.id), profile.model, view["effort"]),
        })
        executors.append(view)

    orchestrators: list[dict[str, Any]] = []
    for profile in settings.orchestrators:
        provider = settings.provider(profile.provider)
        if not provider:
            continue
        card = catalog.describe(provider.command, provider.adapter, provider.id, profile.model, lang)
        effort = getattr(profile, "effort", "") or card["default_effort"] or ""
        orchestrators.append({
            "id": profile.id, "label": profile.label or profile.id, "provider": provider.id,
            "provider_name": provider.name, "enabled": bool(provider.enabled), "model": profile.model,
            "model_name": card["model_name"], "level": card["level"], "effort": effort,
            "power": card["power"], "speed": card["speed"], "context_k": card["context_k"], "price": card["price"],
            "benchmark_avg": card["benchmark_avg"],
            "description": (profile.description or "").strip() or card["summary"],
            "default": profile.id == settings.general.default_orchestrator,
            "orca": orca_launch(orca_agent(provider.command, provider.id), profile.model, effort),
        })

    labels = catalog.task_type_labels(lang)
    active = [e for e in executors if e["enabled"]]
    by_id = {e["id"]: e for e in active}
    ranking: dict[str, Any] = {}
    for task_type, ids in catalog.ranking(active).items():
        ranking[task_type] = {
            "label": labels.get(task_type, task_type),
            "order": [
                {"id": i, "score": catalog.fit_score(by_id[i], task_type), "fit": _fit(by_id[i], task_type),
                 "history": by_id[i]["history"].get(task_type)}
                for i in ids
            ],
            "avoid": [e["id"] for e in active if e["id"] not in ids],
        }

    choices = catalog.choices(active)
    g = settings.general
    return {
        "format": EXPORT_FORMAT,
        "generated_at": (today or date.today()).isoformat(),
        "geppetto_version": __version__,
        "language": lang,
        "orca_launch": ORCA_LAUNCH,
        "task_types": labels,
        "difficulties": catalog.difficulty_labels(lang),
        "legend": catalog.legend(lang),
        "history_min_samples": MIN_SAMPLES,
        "history_total_tasks": sum(h.get("n") or 0 for e in executors for h in e["history"].values()),
        "orchestrators": orchestrators,
        "executors": executors,
        "ranking": ranking,
        "choices": choices,
        "general": {
            "default_orchestrator": g.default_orchestrator,
            "permission_mode": g.permission_mode,
            "auto_mode": g.auto_mode,
            "max_parallel": g.max_parallel,
            "language": g.language,
            "orchestrator_extra_instructions": g.orchestrator_extra_instructions or "",
            "executor_extra_instructions": g.executor_extra_instructions or "",
        },
        "providers": [
            {"id": p.id, "name": p.name, "command": p.command, "enabled": bool(p.enabled),
             "models": list(p.models or []), "args": list(p.args or []),
             "env_keys": sorted((p.env or {}).keys())}  # só os nomes: os valores podem ser segredos
            for p in settings.providers
        ],
    }


# ---------------------------------------------------------------------------------------------- Markdown

_TEXT: dict[str, dict[str, str]] = {
    "pt-BR": {
        "title": "# Agentes do Geppetto → Orca",
        "intro": ("Export do setup de agentes do Geppetto, gerado em {date} a partir das configurações e do "
                  "histórico real de **{total} tarefas**. Serve para o orquestrador do Orca escolher o agente certo "
                  "para cada tipo de tarefa, do jeito que o Geppetto escolhia."),
        "how": "## Como usar",
        "how_skill": ("**Como skill (recomendado):** copie a pasta `skill/{skill}` deste export para "
                      "`~/.claude/skills/` (no Windows, `%USERPROFILE%\\.claude\\skills\\`). O Claude Code que "
                      "coordena o Orca passa a seguir estas regras sozinho."),
        "how_project": "**No projeto:** cole as seções abaixo no `CLAUDE.md` ou no `AGENTS.md` do projeto.",
        "how_orca": ("No Orca, cada agente é lançado com `{launch}`: é o que a coluna **Orca** traz. Os IDs de modelo "
                     "são os que o Geppetto passava aos CLIs (no Antigravity e no Cursor o nível pode vir no próprio "
                     "ID). Confira no primeiro uso se o Orca aceita o mesmo ID e veja os agentes instalados com "
                     "`orca agent installed`."),
        "orch": "## Orquestrador",
        "orch_head": "| Perfil | Modelo | Orca | Capacidade | Benchmark | Velocidade | Contexto | US$/1M (entrada/saída) |",
        "default": "padrão",
        "orch_note": ("No Orca, o orquestrador é a sessão que você abre para coordenar os workers (skill "
                      "`orchestration`). Para manter o padrão do Geppetto, abra-a com `{flags}`."),
        "exec": "## Agentes (workers)",
        "exec_head": ("| Agente | Orca | Forte em | Evitar | Capacidade | Benchmark | Custo (1–5) | Velocidade | "
                      "Contexto | US$/1M (entrada/saída) |"),
        "disabled": "desativado no Geppetto",
        "legend": ("`*` = força estimada (sem confirmação na documentação oficial do fornecedor). Capacidade de 1 a 5; "
                   "benchmark = média de 0 a 100 (Terminal-Bench 4.1 40%, SWE-bench Pro 35%, LiveBench 2.0 25%)."),
        "note": "Obs.",
        "cat": "## Quem usar em cada categoria",
        "cat_intro": ("Ordem que o Geppetto usava para dificuldade normal: força na categoria, ajustada pelo "
                      "histórico; no empate, o mais barato e depois o mais rápido. Só entram agentes de IAs ativas. "
                      "As **escolhas** são as 3 opções para dificuldade normal (baixa ou média) e alta: use a 1ª; se "
                      "falhar ou estiver sem cota, a 2ª, depois a 3ª, com `--retry-of`."),
        "pick.normal": "Escolhas (normal)",
        "pick.high": "Escolhas (dificuldade alta)",
        "fit.strong": "forte",
        "fit.strong_estimated": "forte (estimado)",
        "fit.neutral": "neutro",
        "fit.avoid": "evitar",
        "no_history": "sem histórico",
        "task_one": "tarefa",
        "task_many": "tarefas",
        "clean": "sem retrabalho",
        "fixed": "com ajuste",
        "small": "amostra pequena, não pesa",
        "avoid": "Evitar",
        "nobody": "Nenhum agente ativo serve para este tipo de tarefa.",
        "rules": "## Regras de escolha (adaptadas do Geppetto)",
        "rule1": ("Classifique a tarefa: categoria (uma das {count} acima), dificuldade e quanto contexto o agente vai "
                  "precisar ler. A dificuldade é a soma de seis critérios de 0 a 2 (arquivos, camadas, design, "
                  "incerteza, risco, contexto): 0–3 baixa, 4–7 média, 8–12 alta; risco 2, revisão e depuração de causa "
                  "desconhecida valem no mínimo média."),
        "rule2": "Descarte quem tem a categoria em **Evitar** e quem não comporta o contexto necessário.",
        "rule3": "Prefira quem é **forte** na categoria; força confirmada vale mais que estimada (`*`).",
        "rule4": ("O histórico só pesa com {min}+ tarefas na categoria: menos de 70% sem retrabalho ou mais de 50% "
                  "com ajuste rebaixam o agente; 80%+ sem retrabalho e até 25% com ajuste o promovem."),
        "rule5": "Empate: o mais barato (preço combinado: 80% entrada + 20% saída) e, depois, o mais rápido.",
        "rule6": ("Tarefa crítica, ambígua ou de dificuldade **alta**: use o de maior capacidade entre os que servem, "
                  "mesmo que seja mais caro. Agentes de custo 5 são de uso pontual e ficam no fim das escolhas."),
        "rule6_orch": (" No seu setup, o orquestrador **{name}** (`{flags}`) é mais forte que todos os agentes: "
                       "use-o também como worker nesses casos."),
        "rule7": "Tarefa que falhou num agente não volta para ele sem motivo novo: refaça em outro, com `--retry-of`.",
        "rule8": ("Código e testes da mesma mudança ficam no mesmo worker. Paralelize só frentes independentes e, se "
                  "puderem mexer nos mesmos arquivos, use worktrees separados (`--worktree new-child`) e valide a "
                  "integração no fim."),
        "rule9": ("Cada spec de worker é autocontida: contexto, escopo (e o que NÃO mexer), arquivos e símbolos, "
                  "contrato exato entre workers paralelos, critérios de aceite com testes novos e existentes, e "
                  "resumo final."),
        "hist": "## Leitura do histórico",
        "hist_line": "**{name}:** {n} {tasks} no histórico.",
        "hist_best": "Melhor em {items}.",
        "hist_weak": "Rebaixado em {items}.",
        "hist_caution": "Atenção em {items}: amostra pequena.",
        "hist_none": "Ainda não há histórico de tarefas.",
        "general": "## Configurações gerais que você usava",
        "perm": "Permissão dos agentes: `{mode}` · modo automático: {auto}",
        "on": "ligado",
        "off": "desligado",
        "parallel": "Agentes em paralelo (máx.): {n}",
        "provider": "{name} (`{command}`): {state}; {args}",
        "active": "ativo",
        "inactive": "desativado",
        "no_args": "sem argumentos extras",
        "env": "variáveis de ambiente: {keys} (valores não exportados)",
        "extra_none": "Instruções extras do orquestrador e dos agentes: nenhuma configurada.",
        "extra_orch": "Instruções extras do orquestrador:",
        "extra_exec": "Instruções extras dos agentes:",
        "skill_desc": ("Escolha qual agente do Orca (--agent/--model/--effort) usar em cada tipo de tarefa, com o "
                       "setup e o histórico exportados do Geppetto. Use ao planejar e despachar workers com orca "
                       "orchestration worker-start."),
    },
    "en": {
        "title": "# Geppetto agents → Orca",
        "intro": ("Export of your Geppetto agent setup, generated on {date} from your settings and the real history of "
                  "**{total} tasks**. It lets the Orca orchestrator pick the right agent for each task type, the way "
                  "Geppetto did."),
        "how": "## How to use",
        "how_skill": ("**As a skill (recommended):** copy the `skill/{skill}` folder of this export into "
                      "`~/.claude/skills/` (on Windows, `%USERPROFILE%\\.claude\\skills\\`). The Claude Code session "
                      "that coordinates Orca then follows these rules on its own."),
        "how_project": "**In the project:** paste the sections below into the project's `CLAUDE.md` or `AGENTS.md`.",
        "how_orca": ("In Orca, each agent is launched with `{launch}`: that is what the **Orca** column shows. Model IDs "
                     "are the ones Geppetto passed to the CLIs (in Antigravity and Cursor the level may be part of the "
                     "ID). Check on first use that Orca accepts the same ID, and list the installed agents with "
                     "`orca agent installed`."),
        "orch": "## Orchestrator",
        "orch_head": "| Profile | Model | Orca | Power | Benchmark | Speed | Context | US$/1M (input/output) |",
        "default": "default",
        "orch_note": ("In Orca, the orchestrator is the session you open to coordinate the workers (`orchestration` "
                      "skill). To keep your Geppetto default, open it with `{flags}`."),
        "exec": "## Agents (workers)",
        "exec_head": ("| Agent | Orca | Strong at | Avoid | Power | Benchmark | Cost (1–5) | Speed | Context | "
                      "US$/1M (input/output) |"),
        "disabled": "disabled in Geppetto",
        "legend": ("`*` = estimated strength (not confirmed by the vendor's official docs). Power from 1 to 5; "
                   "benchmark = 0–100 average (Terminal-Bench 4.1 40%, SWE-bench Pro 35%, LiveBench 2.0 25%)."),
        "note": "Note",
        "cat": "## Who to use for each category",
        "cat_intro": ("Order Geppetto used for normal difficulty: strength in the category, adjusted by history; on a "
                      "tie, the cheapest and then the fastest. Only agents from enabled AIs are included. The **picks** "
                      "are the 3 options for normal (low or medium) and high difficulty: use the 1st; if it fails or "
                      "runs out of quota, the 2nd, then the 3rd, with `--retry-of`."),
        "pick.normal": "Picks (normal)",
        "pick.high": "Picks (high difficulty)",
        "fit.strong": "strong",
        "fit.strong_estimated": "strong (estimated)",
        "fit.neutral": "neutral",
        "fit.avoid": "avoid",
        "no_history": "no history",
        "task_one": "task",
        "task_many": "tasks",
        "clean": "without rework",
        "fixed": "needed fixes",
        "small": "small sample, not weighted",
        "avoid": "Avoid",
        "nobody": "No enabled agent fits this task type.",
        "rules": "## Selection rules (adapted from Geppetto)",
        "rule1": ("Classify the task: category (one of the {count} above), difficulty and how much context the agent "
                  "will need to read. Difficulty is the sum of six criteria from 0 to 2 (files, layers, design, "
                  "uncertainty, risk, context): 0–3 low, 4–7 medium, 8–12 high; risk 2, review and debugging with an "
                  "unknown cause are at least medium."),
        "rule2": "Drop agents that list the category under **Avoid** and those that cannot hold the context needed.",
        "rule3": "Prefer agents that are **strong** in the category; confirmed strength beats estimated (`*`).",
        "rule4": ("History only counts with {min}+ tasks in the category: under 70% without rework or over 50% needing "
                  "fixes demotes the agent; 80%+ without rework and at most 25% needing fixes promotes it."),
        "rule5": "Tie: the cheapest (blended price: 80% input + 20% output), then the fastest.",
        "rule6": ("Critical, ambiguous or **high**-difficulty task: use the most powerful agent that fits, even if it "
                  "costs more. Cost 5 agents are for spot use and go last in the picks."),
        "rule6_orch": (" In your setup, the orchestrator **{name}** (`{flags}`) is stronger than every agent: use it as "
                       "a worker in those cases too."),
        "rule7": "A task that failed on an agent does not go back to it without a new reason: redo it on another one, with `--retry-of`.",
        "rule8": ("Code and tests for the same change stay in the same worker. Parallelize only independent fronts and, "
                  "if they may touch the same files, use separate worktrees (`--worktree new-child`) and validate the "
                  "integration at the end."),
        "rule9": ("Each worker spec is self-contained: context, scope (and what NOT to touch), files and symbols, the "
                  "exact contract between parallel workers, acceptance criteria with new and existing tests, and a "
                  "final summary."),
        "hist": "## Reading the history",
        "hist_line": "**{name}:** {n} {tasks} in the history.",
        "hist_best": "Best at {items}.",
        "hist_weak": "Demoted in {items}.",
        "hist_caution": "Watch {items}: small sample.",
        "hist_none": "There is no task history yet.",
        "general": "## General settings you used",
        "perm": "Agent permissions: `{mode}` · auto mode: {auto}",
        "on": "on",
        "off": "off",
        "parallel": "Agents in parallel (max): {n}",
        "provider": "{name} (`{command}`): {state}; {args}",
        "active": "enabled",
        "inactive": "disabled",
        "no_args": "no extra arguments",
        "env": "environment variables: {keys} (values not exported)",
        "extra_none": "Extra instructions for the orchestrator and agents: none configured.",
        "extra_orch": "Extra instructions for the orchestrator:",
        "extra_exec": "Extra instructions for the agents:",
        "skill_desc": ("Pick which Orca agent (--agent/--model/--effort) to use for each task type, using the setup and "
                       "history exported from Geppetto. Use when planning and dispatching workers with orca "
                       "orchestration worker-start."),
    },
}


def _name(item: dict[str, Any]) -> str:
    base = item.get("model_name") or item.get("model") or item.get("id", "")
    level = item.get("effort") or item.get("level") or ""
    base = f"{base} · {level}" if level else base
    label = item.get("label") or ""
    return f"{label} ({base})" if label and label != item.get("id") else base


def _pct(value: Any) -> str:
    return "—" if value is None else f"{round(value * 100)}%"


def _price(item: dict[str, Any]) -> str:
    price = item.get("price")
    return f"{price[0]} / {price[1]}" if isinstance(price, (list, tuple)) and len(price) == 2 else "—"


def _num(value: Any, suffix: str = "") -> str:
    return "—" if value is None else f"{value}{suffix}"


def _note(e: dict[str, Any]) -> str:
    """Observação do catálogo sem as frases sobre o MCP do Geppetto (não valem fora dele)."""
    parts = [p.strip() for p in (e.get("note") or "").split(". ") if p.strip() and "MCP" not in p]
    return ". ".join(p.rstrip(".") for p in parts) + "." if parts else ""


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def _history_text(t: dict[str, str], h: dict[str, Any] | None) -> str:
    if not h or not h.get("n"):
        return t["no_history"]
    n = h["n"]
    text = f"{n} {t['task_one'] if n == 1 else t['task_many']}, {_pct(h.get('ok'))} {t['clean']}"
    if h.get("fix"):
        text += f", {_pct(h['fix'])} {t['fixed']}"
    if not h.get("weighs"):
        text += f" · {t['small']}"
    return text


def _history_items(labels: dict[str, str], items: list[tuple[str, dict[str, Any]]]) -> str:
    return ", ".join(f"{labels.get(k, k)} ({h['n']}, {_pct(h.get('ok'))})" for k, h in items)


def _history_highlight(t: dict[str, str], labels: dict[str, str], e: dict[str, Any]) -> str | None:
    hist = {k: h for k, h in e["history"].items() if h.get("n")}
    if not hist:
        return None
    total = sum(h["n"] for h in hist.values())
    parts = [t["hist_line"].format(name=_name(e), n=total, tasks=t["task_one"] if total == 1 else t["task_many"])]
    best = sorted(((k, h) for k, h in hist.items() if h.get("weighs") and (h.get("ok") or 0) >= 0.9),
                  key=lambda kv: -kv[1]["n"])[:2]
    weak = [(k, h) for k, h in hist.items() if catalog.history_adjust(h) < 0]
    caution = [(k, h) for k, h in hist.items()
               if not h.get("weighs") and h["n"] >= 3 and h.get("ok") is not None and h["ok"] < 0.7]
    if best:
        parts.append(t["hist_best"].format(items=_history_items(labels, best)))
    if weak:
        parts.append(t["hist_weak"].format(items=_history_items(labels, weak)))
    if caution:
        parts.append(t["hist_caution"].format(items=_history_items(labels, caution)))
    return " ".join(parts)


def render_markdown(data: dict[str, Any]) -> str:
    lang = _lang(data.get("language"))
    t = _TEXT[lang]
    labels = data["task_types"]
    executors = {e["id"]: e for e in data["executors"]}
    generated = date.fromisoformat(data["generated_at"])
    out: list[str] = []
    w = out.append

    w(t["title"])
    w("")
    w(t["intro"].format(date=generated.strftime("%d/%m/%Y" if lang == "pt-BR" else "%Y-%m-%d"),
                        total=data["history_total_tasks"]))
    w("")
    w(t["how"])
    w("")
    w(f"- {t['how_skill'].format(skill=_FILES[lang]['skill'])}")
    w(f"- {t['how_project']}")
    w(f"- {t['how_orca'].format(launch=data['orca_launch'])}")
    w("")

    if data["orchestrators"]:
        w(t["orch"])
        w("")
        w(t["orch_head"])
        w("|---|---|---|---|---|---|---|---|")
        for o in data["orchestrators"]:
            tag = f" ⭐ {t['default']}" if o["default"] else ""
            off = "" if o["enabled"] else f" ({t['disabled']})"
            w(f"| {_cell(o['label'])}{tag}{off} | {_cell(_name({**o, 'label': ''}))} | `{o['orca']['flags']}` | "
              f"{_num(o['power'])} | {_num(o['benchmark_avg'])} | {_num(o['speed'])} | {_num(o['context_k'], 'K')} | "
              f"{_price(o)} |")
        w("")
        default = next((o for o in data["orchestrators"] if o["default"]), data["orchestrators"][0])
        w(t["orch_note"].format(flags=default["orca"]["flags"]))
        w("")

    ordered = sorted(executors.values(), key=lambda e: (not e["enabled"], -(e.get("power") or 0)))
    if ordered:
        w(t["exec"])
        w("")
        w(t["exec_head"])
        w("|---|---|---|---|---|---|---|---|---|---|")
        for e in ordered:
            strong = ", ".join(f"`{s}`" for s in e["strengths"]) or "—"
            avoid = ", ".join(f"`{s}`" for s in e["avoid_for"]) or "—"
            off = "" if e["enabled"] else f" ({t['disabled']})"
            w(f"| **{_cell(_name(e))}**{off} | `{e['orca']['flags']}` | {strong} | {avoid} | {_num(e.get('power'))} | "
              f"{_num(e.get('benchmark_avg'))} | {_num(e.get('cost'))} | {_num(e.get('speed'))} | "
              f"{_num(e.get('context_k'), 'K')} | {_price(e)} |")
        w("")
        w(t["legend"])
        w("")
        for e in ordered:
            line = f"- **{_name(e)}:** {e.get('description') or ''}".rstrip()
            if _note(e):
                line += f" _{t['note']}: {_note(e)}_"
            w(line)
        w("")

    w(t["cat"])
    w("")
    w(t["cat_intro"])
    w("")
    for task_type, entry in data["ranking"].items():
        w(f"### `{task_type}`: {entry['label']}")
        w("")
        if not entry["order"]:
            w(t["nobody"])
        for n, row in enumerate(entry["order"], 1):
            e = executors[row["id"]]
            w(f"{n}. **{_name(e)}** ({t['fit.' + row['fit']]} · {_history_text(t, row['history'])}): "
              f"`{e['orca']['flags']}`")
        for level in ("normal", "high"):
            picks = data["choices"][task_type][level]
            if picks:
                named = " → ".join(f"{n}. {_name(executors[i])} (`{executors[i]['orca']['flags']}`)"
                                   for n, i in enumerate(picks, 1))
                w(f"- **{t['pick.' + level]}:** {named}")
        if entry["avoid"]:
            w(f"- {t['avoid']}: {', '.join(_name(executors[i]) for i in entry['avoid'])}")
        w("")

    w(t["rules"])
    w("")
    rule6 = t["rule6"]
    strongest = max((e.get("power") or 0 for e in executors.values() if e["enabled"]), default=0)
    top_orch = max(data["orchestrators"], key=lambda o: o.get("power") or 0, default=None)
    if top_orch and (top_orch.get("power") or 0) > strongest and strongest:
        rule6 += t["rule6_orch"].format(name=_name({**top_orch, "label": ""}), flags=top_orch["orca"]["flags"])
    rules = [t["rule1"].format(count=len(data["ranking"])), t["rule2"], t["rule3"],
             t["rule4"].format(min=data["history_min_samples"]), t["rule5"], rule6, t["rule7"], t["rule8"], t["rule9"]]
    for n, rule in enumerate(rules, 1):
        w(f"{n}. {rule}")
    w("")

    w(t["hist"])
    w("")
    highlights = [h for h in (_history_highlight(t, labels, e) for e in ordered) if h]
    for h in highlights or [t["hist_none"]]:
        w(f"- {h}")
    w("")

    g = data["general"]
    w(t["general"])
    w("")
    w(f"- {t['perm'].format(mode=g['permission_mode'], auto=t['on'] if g['auto_mode'] else t['off'])}")
    w(f"- {t['parallel'].format(n=g['max_parallel'])}")
    for p in data["providers"]:
        args = " ".join(p["args"]) if p["args"] else t["no_args"]
        line = t["provider"].format(name=p["name"], command=p["command"],
                                    state=t["active"] if p["enabled"] else t["inactive"], args=args)
        if p["env_keys"]:
            line += "; " + t["env"].format(keys=", ".join(f"`{k}`" for k in p["env_keys"]))
        w(f"- {line}")
    extras = [(t["extra_orch"], g["orchestrator_extra_instructions"]), (t["extra_exec"], g["executor_extra_instructions"])]
    if not any(text.strip() for _, text in extras):
        w(f"- {t['extra_none']}")
    else:
        for title, text in extras:
            if text.strip():
                w("")
                w(f"**{title}**")
                w("")
                w("```text")
                w(text.strip())
                w("```")
    w("")
    return "\n".join(out)


def render_skill(markdown: str, lang: Any = "pt-BR") -> str:
    """O guia como skill do Claude Code (`name` = nome da pasta, exigido pelo carregador de skills)."""
    lang = _lang(lang)
    description = _TEXT[lang]["skill_desc"].replace('"', "'")
    return f'---\nname: {_FILES[lang]["skill"]}\ndescription: "{description}"\n---\n\n{markdown}'


def install_command(skill_dir: Path, platform: str | None = None) -> str:
    """Sugestão (a UI mostra e copia; o app não executa) para instalar a skill no Claude Code."""
    platform = platform or sys.platform
    if platform == "win32":
        return ('New-Item -ItemType Directory -Force "$env:USERPROFILE\\.claude\\skills" | Out-Null; '
                f'Copy-Item -Recurse -Force "{skill_dir}" "$env:USERPROFILE\\.claude\\skills\\"')
    return f'mkdir -p ~/.claude/skills && cp -R "{skill_dir}" ~/.claude/skills/'


def write_export(data: dict[str, Any], directory: Path | None = None) -> dict[str, Any]:
    """Grava os três arquivos (sobrescreve um export anterior na mesma pasta) e devolve o que a UI mostra."""
    lang = _lang(data.get("language"))
    names = _FILES[lang]
    directory = Path(directory or default_dir())
    skill_dir = directory / "skill" / names["skill"]
    skill_dir.mkdir(parents=True, exist_ok=True)
    markdown = render_markdown(data)
    md_path = directory / names["markdown"]
    json_path = directory / names["json"]
    skill_path = skill_dir / "SKILL.md"
    md_path.write_text(markdown, encoding="utf-8")
    json_path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    skill_path.write_text(render_skill(markdown, lang), encoding="utf-8")
    log.info("agents export: %d agentes, %d orquestradores em %s",
             len(data["executors"]), len(data["orchestrators"]), directory)
    return {
        "dir": str(directory),
        "markdown": str(md_path),
        "json": str(json_path),
        "skill": str(skill_path),
        "skill_dir": str(skill_dir),
        "install_command": install_command(skill_dir),
        "executors": len(data["executors"]),
        "orchestrators": len(data["orchestrators"]),
        "tasks": data["history_total_tasks"],
    }


def reveal(directory: Path) -> bool:
    """Abre a pasta do export no Finder/Explorer/gerenciador de arquivos (via proc.py, sem console no Windows)."""
    from .proc import popen_hidden

    directory = Path(directory)
    if not directory.is_dir():
        return False
    opener = "explorer" if sys.platform == "win32" else "open" if sys.platform == "darwin" else "xdg-open"
    try:
        popen_hidden([opener, str(directory)])
        return True
    except OSError:
        log.debug("não foi possível abrir %s", directory, exc_info=True)
        return False
