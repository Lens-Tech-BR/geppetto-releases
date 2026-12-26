"""
Eficiência (custo-benefício) dos executores e pacotes sugeridos: Econômico, Equilibrado, Completo.

Tudo aqui é função pura sobre dados do catálogo (`catalog.executor_view`) e do histórico
(`history.stats`); o endpoint `GET /api/executors/suggestions` só monta os candidatos e chama
`build_suggestions`. Fórmula documentada em PROJECT.md ("Sugestões de executores").
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from statistics import mean
from typing import Any

from . import catalog
from .settings import profile_id_for

# Multiplicador de custo e bônus de capacidade por nível de raciocínio.
LEVEL_COST = {"none": 0.6, "minimal": 0.65, "low": 0.75, "medium": 1.0, "high": 1.35, "xhigh": 1.75, "max": 2.15,
              "ultra": 2.4}
# US$/MTok de saída por faixa, para modelos sem `price` oficial ou com `cost_tier` sobrescrito pelo usuário.
TIER_USD = {1: 0.5, 2: 3.0, 3: 10.0, 4: 22.0, 5: 45.0}
LEVEL_POWER = {"none": -0.4, "minimal": -0.35, "low": -0.25, "medium": 0.0, "high": 0.25, "xhigh": 0.4,
               "max": 0.5, "ultra": 0.55}
# Custo combinado (80% entrada + 20% saída) como fração do preço de saída, para faixas `cost_tier` sem preço.
BLEND_OF_OUTPUT = 0.36
DEFAULT_LEVEL = "medium"

# Grupos de tarefa: cada pacote escolhe 1 executor por grupo.
GROUPS: dict[str, tuple[str, ...]] = {
    "heavy": ("complex_impl", "debugging", "refactor", "large_codebase", "review"),
    "light": ("small_change", "docs", "research"),
    "ui_tests": ("frontend", "tests"),
}
GROUP_LABELS = {"heavy": "tarefas pesadas", "light": "tarefas leves", "ui_tests": "frontend e testes"}

GROUP_LABELS_EN = {"heavy": "heavy tasks", "light": "light tasks", "ui_tests": "frontend and tests"}

PACKAGES_EN: dict[str, dict[str, str]] = {
    "economico": {"name": "Economy", "tagline": "lowest cost per delivery"},
    "equilibrado": {"name": "Balanced", "tagline": "best value for money"},
    "completo": {"name": "Complete", "tagline": "maximum quality"},
}

PACKAGES: dict[str, dict[str, str]] = {
    "economico": {"name": "Econômico", "tagline": "menor custo por entrega"},
    "equilibrado": {"name": "Equilibrado", "tagline": "melhor custo-benefício"},
    "completo": {"name": "Completo", "tagline": "máxima qualidade"},
}

# Níveis oferecidos para CLIs que recebem o nível como argumento (não no id do modelo).
EFFORT_CHOICES = ("low", "medium", "high", "xhigh")


@dataclass
class Candidate:
    provider: str
    model: str
    effort: str = ""  # só claude/codex; agy/cursor codificam o nível no id do modelo
    label: str = ""
    base_id: str = ""
    level: str = DEFAULT_LEVEL
    base_power: float = 3.0
    cost_tier: int = 3
    base_usd: float | None = None  # US$/MTok de saída no `base_level`
    base_level: str = DEFAULT_LEVEL
    avoid_for: tuple[str, ...] = ()
    strengths: tuple[str, ...] = ()
    estimated: tuple[str, ...] = ()  # subconjunto de `strengths` marcado com '*' (estimado)
    history: dict[str, Any] = field(default_factory=dict)
    price: tuple[float, float] | None = None  # (entrada, saída) em US$/MTok, só preço oficial
    blended_usd: float | None = None  # US$/MTok no perfil agêntico (80% entrada + 20% saída), no `base_level`
    price_note: str = ""
    benchmark_avg: float | None = None  # média multi-benchmark 0–100 já ajustada ao nível
    can_orchestrate: bool = False
    orchestrator_fit: str = "good"  # "ideal" | "good" | "avoid" | "unknown"
    # preenchidos por `score`
    quality: float = 0.0
    cost: float = 0.0
    efficiency: float = 0.0
    efficiency_index: float = 0.0

    @property
    def key(self) -> tuple[str, str, str]:
        return (self.provider, self.model, self.effort)

    @property
    def profile_id(self) -> str:
        """O id que o perfil terá depois de salvo (mesma função do backend; só desempata colisões ao gravar)."""
        return profile_id_for(self.provider, self.model, self.effort)


# ---------------------------------------------------------------------------------------- métricas
def history_factor(history: dict[str, Any] | None) -> float:
    """Média ponderada por n de ok×(1−0.5·fix) nos tipos com `weighs`; 1.0 sem histórico suficiente."""
    total = weight = 0.0
    for stats in (history or {}).values():
        if not stats.get("weighs"):
            continue
        n = float(stats.get("n") or 0)
        ok = stats.get("ok")
        if n <= 0 or ok is None:
            continue
        total += n * float(ok) * (1 - 0.5 * float(stats.get("fix") or 0.0))
        weight += n
    return total / weight if weight else 1.0


def history_usd(history: dict[str, Any] | None) -> float | None:
    """Custo médio por tarefa (US$) ponderado por n, só com amostra suficiente."""
    total = weight = 0.0
    for stats in (history or {}).values():
        usd = stats.get("usd")
        if stats.get("weighs") and usd:
            n = float(stats.get("n") or 0)
            total += n * float(usd)
            weight += n
    return total / weight if weight else None


def quality_of(c: Candidate) -> float:
    return (c.base_power + LEVEL_POWER.get(c.level, 0.0)) * history_factor(c.history)


def table_cost(c: Candidate, level: str | None = None) -> float:
    """Custo de tabela em US$: preço base × multiplicador do nível (`level` padrão = o do candidato)."""
    base = c.base_usd if c.base_usd is not None else TIER_USD.get(c.cost_tier, 10.0)
    return base * LEVEL_COST.get(level or c.level, 1.0)


def cost_bar(usd_cost: float) -> float:
    """Barra absoluta 1–5 (logarítmica): US$ 0,50 → 1,0 e US$ 70 (Fable 5.2 · xhigh) → 5,0."""
    bar = 1.0 + 4.0 * math.log(max(usd_cost, 0.5) / 0.5) / math.log(140.0)
    return round(min(5.0, max(1.0, bar)), 1)


def score(candidates: list[Candidate]) -> list[Candidate]:
    """Preenche quality, cost, efficiency e efficiency_index (0–100, normalizado entre os candidatos)."""
    usd = {id(c): history_usd(c.history) for c in candidates}
    measured = [c for c in candidates if usd[id(c)]]
    # Recalibração: só com ≥2 candidatos medidos. k leva o US$ medido (no `base_level`) à escala da tabela; o custo
    # medido é ajustado pelo nível do candidato e limitado a [0.75, 1.35]× a tabela (nunca inverte preços reais).
    k = mean(table_cost(c, c.base_level) / usd[id(c)] for c in measured) if len(measured) >= 2 else None
    for c in candidates:
        c.quality = quality_of(c)
        tab = table_cost(c)
        if k and usd[id(c)]:
            scaled = usd[id(c)] * k * LEVEL_COST.get(c.level, 1.0) / LEVEL_COST.get(c.base_level, 1.0)
            c.cost = min(1.35 * tab, max(0.75 * tab, scaled))
        else:
            c.cost = tab
        c.efficiency = c.quality / c.cost
    top_bar = max((c.quality / cost_bar(c.cost) for c in candidates), default=0.0)
    for c in candidates:
        c.efficiency_index = round(100 * (c.quality / cost_bar(c.cost)) / top_bar, 1) if top_bar else 0.0
    return candidates



# ---------------------------------------------------------------------------------------- seleção
def eligible(candidates: list[Candidate], group: str) -> list[Candidate]:
    """Respeita avoid_for: fora quem evita qualquer tipo do grupo (se ninguém sobrar, quem evita menos)."""
    types = set(GROUPS[group])
    ok = [c for c in candidates if not types & set(c.avoid_for)]
    if ok:
        return ok
    fewest = min((len(types & set(c.avoid_for)) for c in candidates), default=0)
    return [c for c in candidates if len(types & set(c.avoid_for)) == fewest]


# Pesos da qualidade por grupo (PROJECT.md): +15% por tipo forte do grupo; ±10% por ponto do histórico.
STRENGTH_BONUS = 0.15
HISTORY_POINT = 0.1
LIGHT_COST_CAP = 0.6  # Completo: o grupo leve não gasta mais que 60% do custo do vencedor pesado
DIVERSITY_QUALITY = 0.9


def group_strength(c: Candidate, group: str) -> float:
    """k: tipos do grupo nas strengths (confirmado = 1, estimado '*' = 0.5)."""
    return sum(0.5 if t in c.estimated else 1.0 for t in GROUPS[group] if t in c.strengths)


def group_history(c: Candidate, group: str) -> float:
    """Ajuste médio do histórico (catalog.history_adjust) nos tipos do grupo, em pontos."""
    types = GROUPS[group]
    return sum(catalog.history_adjust(c.history.get(t)) for t in types) / len(types)


def quality_g(c: Candidate, group: str) -> float:
    return c.quality * (1 + STRENGTH_BONUS * group_strength(c, group)) * (1 + HISTORY_POINT * group_history(c, group))


def efficiency_g(c: Candidate, group: str) -> float:
    return quality_g(c, group) / c.cost


def _pick(package: str, pool: list[Candidate], group: str) -> Candidate:
    q = lambda c: quality_g(c, group)  # noqa: E731
    e = lambda c: efficiency_g(c, group)  # noqa: E731
    if package == "economico":
        strong = [c for c in pool if c.base_power + LEVEL_POWER.get(c.level, 0) >= 2.5] or pool
        cheap = [c for c in strong if c.cost_tier <= 2 and c.level in ("low", "medium")] or strong
        return max(cheap, key=lambda c: (round(e(c), 6), -c.cost, q(c)))
    if package == "equilibrado":
        strong = [c for c in pool if c.base_power + LEVEL_POWER.get(c.level, 0) >= 3.0] or pool
        return max(strong, key=lambda c: (round(q(c) * e(c) ** 0.5, 6), -c.cost))
    return max(pool, key=lambda c: (round(q(c), 4), -c.cost))


def choose(package: str, candidates: list[Candidate]) -> dict[str, Candidate]:
    """grupo → vencedor do pacote (Completo: o grupo leve escolhe entre os baratos, ver `_light_completo`)."""
    if not candidates:
        return {}
    out = {g: _pick(package, eligible(candidates, g), g) for g in GROUPS}
    if package == "completo":
        heavy = out["heavy"]
        cheap = [c for c in eligible(candidates, "light") if c.cost <= LIGHT_COST_CAP * heavy.cost]
        out["light"] = max(cheap, key=lambda c: (round(quality_g(c, "light"), 4), -c.cost)) if cheap else heavy
    return out


def diversify(
    package: str, winners: dict[str, Candidate], candidates: list[Candidate],
) -> tuple[dict[str, Candidate], set[str]]:
    """
    Pacote com 1 perfil só: troca UM grupo por um 2º candidato com quality_g ≥ 90% do vencedor e custo menor
    (o de maior economia relativa). Sem 2º candidato nessas condições, nada muda. Devolve (vencedores, grupos trocados).
    """
    if not winners or len({c.key for c in winners.values()}) > 1:
        return winners, set()
    best: tuple[tuple[float, float], str, Candidate] | None = None
    for g, w in winners.items():
        for c in eligible(candidates, g):
            if c.key == w.key or c.cost >= w.cost or quality_g(c, g) < DIVERSITY_QUALITY * quality_g(w, g):
                continue
            gain = (round(1 - c.cost / w.cost, 6), round(quality_g(c, g), 4))
            if best is None or gain > best[0]:
                best = (gain, g, c)
    if best is None:
        return winners, set()
    _, g, c = best
    return {**winners, g: c}, {g}


def _unique(winners: dict[str, Candidate]) -> list[Candidate]:
    seen: dict[tuple, Candidate] = {}
    for c in winners.values():
        seen.setdefault(c.key, c)
    return list(seen.values())


def _summary(picks: list[Candidate], pool: list[Candidate]) -> dict[str, Any]:
    """Custo absoluto 1–5 (`cost_bar` do US$ médio), qualidade média, eficiência e índice 0–100 (qualidade/barra)."""
    if not picks:
        return {"cost": 0, "quality": 0, "efficiency": 0, "efficiency_index": 0,
                "avg_output_usd": 0, "avg_blended_usd": 0, "benchmark_avg": None}
    avg_usd = mean(c.cost for c in picks)
    cost = cost_bar(avg_usd)
    quality = mean(c.quality for c in picks)
    top_bar = max((c.quality / cost_bar(c.cost) for c in pool), default=0.0)
    eff_bar = quality / cost
    blended = [c.blended_usd * LEVEL_COST.get(c.level, 1.0) for c in picks if c.blended_usd is not None]
    bench = [c.benchmark_avg for c in picks if c.benchmark_avg is not None]
    return {
        "cost": cost, "quality": round(quality, 2), "efficiency": round(quality / avg_usd, 3),
        "efficiency_index": round(min(100.0, 100 * eff_bar / top_bar), 1) if top_bar else 0,
        "avg_output_usd": round(avg_usd, 2),
        "avg_blended_usd": round(mean(blended), 2) if blended else round(BLEND_OF_OUTPUT * avg_usd, 2),
        "benchmark_avg": round(mean(bench), 1) if bench else None,
    }


def _reason(package: str, c: Candidate, groups: list[str], swapped: set[str], light_capped: bool,
            lang: str = "pt-BR") -> str:
    """Motivo curto de o perfil estar no pacote (no idioma pedido)."""
    if lang == "en":
        return _reason_en(package, c, groups, swapped, light_capped)
    labels = [GROUP_LABELS[g] for g in groups]
    names = ", ".join(labels[:-1]) + " + " + labels[-1] if len(labels) > 1 else labels[0]
    if swapped & set(groups):
        why = f"alternativa mais barata com qualidade próxima em {names}"
    elif package == "completo" and groups == ["light"] and light_capped:
        why = "melhor custo por entrega em tarefas leves"
    elif package == "completo":
        why = f"maior qualidade em {names}"
    elif package == "economico":
        why = f"menor custo por entrega em {names}"
    else:
        why = f"melhor equilíbrio entre qualidade e custo em {names}"
    spec = sorted({t for g in groups for t in GROUPS[g] if t in c.strengths and t not in c.estimated})
    return why + (f" (forte em {', '.join(spec[:3])})" if spec else "")


def _reason_en(package: str, c: Candidate, groups: list[str], swapped: set[str], light_capped: bool) -> str:
    labels = [GROUP_LABELS_EN[g] for g in groups]
    names = ", ".join(labels[:-1]) + " + " + labels[-1] if len(labels) > 1 else labels[0]
    if swapped & set(groups):
        why = f"cheaper alternative with close quality in {names}"
    elif package == "completo" and groups == ["light"] and light_capped:
        why = "best cost per delivery on light tasks"
    elif package == "completo":
        why = f"highest quality in {names}"
    elif package == "economico":
        why = f"lowest cost per delivery in {names}"
    else:
        why = f"best balance between quality and cost in {names}"
    spec = sorted({t for g in groups for t in GROUPS[g] if t in c.strengths and t not in c.estimated})
    return why + (f" (strong at {', '.join(spec[:3])})" if spec else "")


def _profile(c: Candidate, groups: list[str], reason: str = "") -> dict[str, Any]:
    return {
        "id": c.profile_id, "provider": c.provider, "model": c.model, "effort": c.effort, "label": c.label,
        "strengths": list(c.strengths), "groups": groups, "reason": reason,
        "cost": round(c.cost, 2), "quality": round(c.quality, 2), "efficiency_index": c.efficiency_index,
        "price": list(c.price) if c.price else None,
        "blended_price": round(c.blended_usd * LEVEL_COST.get(c.level, 1.0), 2) if c.blended_usd is not None else None,
        "price_note": c.price_note,
        "benchmark_avg": round(c.benchmark_avg) if c.benchmark_avg is not None else None,
    }


def package_view(
    package: str, winners: dict[str, Candidate], pool: list[Candidate], swapped: set[str] | None = None,
    lang: str = "pt-BR",
) -> dict[str, Any]:
    picks = _unique(winners)
    swapped = swapped or set()
    heavy = winners.get("heavy")
    profiles = []
    for c in picks:
        groups = [g for g, w in winners.items() if w.key == c.key]
        capped = bool(heavy and c.key != heavy.key)
        profiles.append(_profile(c, groups, _reason(package, c, groups, swapped, capped, lang)))
    names = PACKAGES_EN if lang == "en" else PACKAGES
    return {"id": package, **names[package], "profiles": profiles, **_summary(list(winners.values()), pool)}


def classify_setup(setup: list[Candidate], packages: list[dict[str, Any]], summary: dict[str, Any]) -> str:
    """Pacote mais parecido: distância em (custo, qualidade) menos a sobreposição de perfis."""
    mine = {c.key for c in setup}

    def distance(pkg: dict[str, Any]) -> float:
        theirs = {(p["provider"], p["model"], p["effort"]) for p in pkg["profiles"]}
        jaccard = len(mine & theirs) / len(mine | theirs) if mine | theirs else 0.0
        return abs(summary["cost"] - pkg["cost"]) / 4 + abs(summary["quality"] - pkg["quality"]) / 5 - 0.5 * jaccard

    order = {"equilibrado": 0, "economico": 1, "completo": 2}  # empate favorece o equilibrado
    return min(packages, key=lambda p: (round(distance(p), 6), order[p["id"]]))["id"]


ORCH_LEVELS = ("medium", "high", "xhigh")
METHODOLOGY_EN = (
    "Scores combine an unbiased weighted average of Terminal-Bench 4.1 (40%), SWE-bench Pro (35%; V2 split on revised models) and LiveBench "
    "2.0 (25%) adjusted by your local history. Official prices per 1M tokens serve as a direct scale (on "
    "subscriptions, quota consumption follows the same proportion)."
)
METHODOLOGY = (
    "Notas combinam média ponderada sem viés de Terminal-Bench 4.1 (40%), SWE-bench Pro (35%; split V2 nas fichas revisadas) e LiveBench 2.0 "
    "(25%) ajustada pelo seu histórico local. Preços oficiais por 1M de tokens servem de escala direta (em "
    "assinaturas, o consumo de cota segue a mesma proporção)."
)


def _orchestrator_view(c: Candidate, tier: str, tier_label: str, reason: str) -> dict[str, Any]:
    return {
        "tier": tier, "tier_label": tier_label, "id": c.profile_id, "provider": c.provider, "model": c.model,
        "effort": c.effort, "label": c.label, "reason": reason,
        "price": list(c.price) if c.price else None,
        "blended_price": round(c.blended_usd * LEVEL_COST.get(c.level, 1.0), 2) if c.blended_usd is not None else None,
        "benchmark_avg": round(c.benchmark_avg) if c.benchmark_avg is not None else None,
        "quality": round(c.quality, 2), "cost": cost_bar(c.cost),
    }


def suggest_orchestrators(candidates: list[Candidate], lang: str = "pt-BR") -> list[dict[str, Any]]:
    """
    Até 2 orquestradores distintos entre quem pode orquestrar (MCP), tem aptidão `ideal`/`good` e roda em
    nível `medium`, `high` ou `xhigh`: o de melhor custo-benefício e o de máxima capacidade.
    """
    pool = [
        c for c in candidates
        if (c.can_orchestrate or c.provider in catalog.ORCHESTRATOR_KEYS)
        and c.orchestrator_fit in ("ideal", "good") and c.level in ORCH_LEVELS
    ]
    if not pool:
        return []
    ideal = lambda c: c.orchestrator_fit == "ideal"  # noqa: E731
    strong = [c for c in pool if c.quality >= 3.8] or pool
    balanced = max(strong, key=lambda c: (
        round(c.quality * (1.08 if ideal(c) else 1.0) * (c.quality / max(c.cost, 0.5)) ** 0.45, 6), -c.cost))
    top = max(pool, key=lambda c: (round(c.quality * (1.1 if ideal(c) else 1.0), 4), -c.cost))
    en = lang == "en"
    out = [_orchestrator_view(
        balanced, "equilibrado", "Best value" if en else "Custo-benefício",
        (f"best balance between capability and cost to plan and coordinate ({balanced.label or balanced.model})" if en
         else f"melhor equilíbrio entre capacidade e custo para planejar e coordenar ({balanced.label or balanced.model})"))]
    if top.key != balanced.key:
        out.append(_orchestrator_view(
            top, "arquitetura", "Maximum capability" if en else "Máxima capacidade",
            (f"highest planning capability for critical demands and complex architectures ({top.label or top.model})" if en
             else f"maior capacidade de planejamento para demandas críticas e arquiteturas complexas ({top.label or top.model})")))
    return out


def build_suggestions(candidates: list[Candidate], setup: list[Candidate] | None = None,
                      lang: str = "pt-BR") -> dict[str, Any]:
    """Os três pacotes e a avaliação do setup atual (None quando não há executores)."""
    setup = setup or []
    keys = {c.key for c in candidates}
    pool = score(candidates + [c for c in setup if c.key not in keys])
    by_key = {c.key: c for c in pool}
    setup = [by_key[c.key] for c in setup]
    packages = []
    for package in PACKAGES:
        pickable = [by_key[k] for k in keys]
        winners, swapped = diversify(package, choose(package, pickable), pickable)
        view = package_view(package, winners, pool, swapped, lang)
        view["same_as"] = next(
            (p["name"] for p in packages if [x["id"] for x in p["profiles"]] == [x["id"] for x in view["profiles"]]),
            None,
        )
        packages.append(view)
    current = None
    if setup and packages and packages[0]["profiles"]:
        summary = _summary(setup, pool)
        similar = classify_setup(setup, packages, summary)
        current = {
            **summary, "similar_to": similar, "similar_name": (PACKAGES_EN if lang == "en" else PACKAGES)[similar]["name"],
            "profiles": [_profile(c, []) for c in setup],
        }
    return {
        "packages": packages, "current": current, "candidates": len(pool), "methodology": METHODOLOGY_EN if lang == "en" else METHODOLOGY,
        "orchestrators": suggest_orchestrators([by_key[k] for k in keys], lang),
    }


# ---------------------------------------------------------------------------------------- candidatos
def make_candidate(profile: Any, provider: Any, history: dict[str, dict] | None = None,
                   lang: str = "pt-BR") -> Candidate:
    """Candidato a partir de um perfil (executor_view reaproveita catálogo, ajustes do usuário e histórico)."""
    view = catalog.executor_view(profile, provider, history, lang)
    cli = view["cli"]
    # entrada base sem o deslocamento do nível (o bônus entra uma única vez) + nível real (inclui `-high-fast`)
    info, _, suffix = catalog._lookup_base(cli, profile.model)
    effort = getattr(profile, "effort", "") or ""
    level = suffix or effort or view["effort"] or info.base_level or DEFAULT_LEVEL
    if level not in LEVEL_COST:
        level = DEFAULT_LEVEL
    if profile.cost_tier is not None:
        base_usd = TIER_USD[int(profile.cost_tier)]
    elif info.price:
        base_usd = float(info.price[1])
    else:
        base_usd = TIER_USD[int(view["cost"])]
    base_level = info.base_level if info.base_level in LEVEL_COST else DEFAULT_LEVEL
    tiered = profile.cost_tier is not None
    composite = catalog.benchmark_composite(dict(info.benchmarks))
    benchmark_avg = None
    if composite is not None:  # ajuste leve pelo nível do candidato (efforts do Claude/Codex não estão no id)
        delta = LEVEL_POWER.get(level, 0.0) - LEVEL_POWER.get(base_level, 0.0)
        benchmark_avg = float(max(0, min(100, composite + round(delta * 8))))
    can_orchestrate = bool(getattr(provider, "can_orchestrate", False))
    return Candidate(
        provider=provider.id, model=profile.model, effort=effort,
        label=profile.label or (f"{view['model_name']} · {level}"), base_id=info.short or provider.id,
        level=level, base_power=info.power, cost_tier=int(view["cost"]), base_usd=base_usd, base_level=base_level,
        avoid_for=tuple(view["avoid_for"]), strengths=tuple(s.rstrip("*") for s in view["strengths"]),
        estimated=tuple(s.rstrip("*") for s in view["strengths"] if s.endswith("*")),
        history=view["history"],
        price=None if tiered else info.price,
        blended_usd=round(BLEND_OF_OUTPUT * TIER_USD[int(profile.cost_tier)], 2) if tiered
        else catalog.blended_usd(info.price),
        price_note="" if tiered else catalog._model_text(info, "price_note", lang),
        benchmark_avg=benchmark_avg, can_orchestrate=can_orchestrate,
        orchestrator_fit=catalog.describe(provider.command, provider.adapter, provider.id, profile.model)[
            "orchestrator_fit"],
    )


def generate_candidates(
    providers: list[Any], detected: dict[str, Any], stats: dict[tuple[str, str], dict[str, dict]] | None = None,
    lang: str = "pt-BR",
) -> list[Candidate]:
    """
    Todo par (modelo, nível) das IAs instaladas e ativas. Claude/Codex recebem o nível como `effort`;
    agy/Cursor já trazem o nível no id do modelo detectado. Modelos fora do catálogo ficam de fora.
    """
    from .settings import Profile

    stats = stats or {}
    out: list[Candidate] = []
    for provider in providers:
        found = (detected.get("providers") or {}).get(provider.id)
        if not provider.enabled or (found is not None and not found.get("installed")):
            continue
        models = (found or {}).get("models") or provider.models
        cli = catalog.cli_key(provider.command, provider.adapter, provider.id)
        for model in dict.fromkeys(m for m in models if m and m != "default"):
            if catalog.lookup(cli, catalog.split_level(model.lower())[0])[1] == "generic":
                continue
            by_effort = cli in ("claude", "codex") and not catalog.split_level(model.lower())[1]
            for effort in EFFORT_CHOICES if by_effort else ("",):
                profile = Profile(id=model, provider=provider.id, model=model, effort=effort)
                out.append(make_candidate(profile, provider, stats.get((provider.id, model)), lang))
    return out
