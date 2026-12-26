"""Pontuação da demanda, 3 escolhas por tipo de tarefa e catálogo de dezembro/2026."""
import pytest

from geppetto_app import catalog, catalog_i18n, server
from geppetto_app.settings import PRESETS, Profile, Provider

SIX = catalog.COMPLEXITY_CRITERIA


def points(total: int = 0, **fixed: int) -> dict[str, int]:
    """Objeto de complexidade com a soma `total`, sem pontuar `risk`/`uncertainty` antes da hora."""
    out = {k: 0 for k in SIX} | fixed
    for key in ("files", "layers", "design", "context", "uncertainty", "risk"):
        add = min(2 - out[key], total - sum(out.values()))
        out[key] += max(0, add)
    assert sum(out.values()) == max(total, sum(fixed.values()))
    return out


@pytest.mark.parametrize("total,expected", [(0, "low"), (3, "low"), (4, "medium"), (7, "medium"), (8, "high"),
                                            (12, "high")])
def test_difficulty_bands(total, expected):
    assert catalog.difficulty_from_complexity(points(total), "tests") == expected


def test_difficulty_floors_only_raise():
    assert catalog.difficulty_from_complexity(points(risk=2), "tests") == "medium"
    assert catalog.difficulty_from_complexity(points(), "review") == "medium"
    assert catalog.difficulty_from_complexity(points(uncertainty=2), "debugging") == "medium"
    assert catalog.difficulty_from_complexity(points(uncertainty=1), "debugging") == "low"
    assert catalog.difficulty_from_complexity(points(uncertainty=2), "tests") == "low"
    assert catalog.difficulty_from_complexity(points(12), "review") == "high"


@pytest.mark.parametrize("bad", [
    None, 5, {}, {k: 1 for k in SIX[:5]}, {k: 1 for k in SIX} | {"extra": 1},
    {k: 1 for k in SIX} | {"risk": 3}, {k: 1 for k in SIX} | {"risk": -1},
    {k: 1 for k in SIX} | {"risk": "1"}, {k: 1 for k in SIX} | {"risk": True},
    {k: 1 for k in SIX} | {"risk": 1.0},
])
def test_invalid_complexity_is_rejected(bad):
    assert not catalog.valid_complexity(bad)
    with pytest.raises(ValueError):
        catalog.difficulty_from_complexity(bad, "tests")
    item = {"task_type": "tests", "reason": "r", "complexity": bad}
    errors = server._spawn_errors([item])
    assert (errors == []) if bad is None else any("complexity" in e for e in errors)


# ------------------------------------------------------------------------------------------- catálogo
@pytest.mark.parametrize("cli,model,entry", [
    ("claude", "opus", "claude-opus"), ("claude", "sonnet", "claude-sonnet"),
    ("claude", "claude-opus-5-6", "claude-opus"), ("claude", "claude-sonnet-5-6", "claude-sonnet"),
    ("claude", "claude-opus-5-5", "claude-opus-5-5"), ("agy", "claude-sonnet-5-5-low", "claude-sonnet-5-5"),
    ("agy", "gemini-helium-xhigh", "gemini-helium"), ("codex", "gpt-6.3-astra", "gpt-6.3-astra"),
    ("codex", "astra", "gpt-6.3-astra"), ("codex", "gpt-6.2-astra", "gpt-6.2-astra"),
    ("codex", "gpt-6-astra", "gpt-6-astra"), ("codex", "gpt-6.1-sol", "gpt-6.1-sol"),
    ("agy", "gemini-4-argon-medium", "gemini-4-argon"), ("agy", "gemini-3.8-flash-high", "gemini-3.8-flash"),
    ("agy", "gemini-3.1-pro-low", "gemini-3.1-pro"),
])
def test_new_and_old_models_are_recognized(cli, model, entry):
    info, match, _ = catalog.lookup(cli, model)
    assert (info.key, match) == (entry, "exact")
    assert info.key in catalog_i18n.MODEL_TEXTS_EN


def test_inherited_and_estimated_scores_are_flagged():
    for key, source in (("claude-opus", "claude-opus-5-5"), ("claude-sonnet", "claude-sonnet-5-5"),
                        ("gpt-6.3-astra", "gpt-6.2-astra")):
        info = catalog.MODELS[key]
        assert info.benchmarks_inherited == source and "benchmark_avg" in info.estimated
    helium = catalog.describe("agy", "generic", "agy", "gemini-helium-medium")
    assert helium["benchmark_avg"] is None and helium["benchmarks_series"] is None
    assert helium["strengths"] == [] and helium["context_k"] == 512
    assert catalog.describe("codex", "generic", "codex", "gpt-6-luna")["benchmarks_series"] == "v1"


def test_presets_list_only_current_ids():
    presets = {p.id: p.models for p in PRESETS}
    listed = [m for models in presets.values() for m in models]
    assert not [m for m in listed if "3.8" in m or "3.1-pro" in m or "argon" in m]
    assert presets["codex"] == ["gpt-6.2-sol", "gpt-6.3-astra", "gpt-6.1-terra", "gpt-6-luna"]
    assert "gemini-4-carbon-xhigh" not in presets["agy"] and "gemini-helium-xhigh" in presets["agy"]


# ------------------------------------------------------------------------------------------- choices
def agent(ident, provider="a", cost=3, price=3.6, power=4.0, strengths=("tests",), avoid=(), quota=None, **extra):
    return {"id": ident, "provider": provider, "cli": provider, "cost": cost, "blended_price": price,
            "power": power, "speed": "fast", "strengths": list(strengths), "avoid_for": list(avoid),
            "benchmark_avg": 70, "history": {}, "quota": {"status": quota} if quota else None, **extra}


def normal(executors, task="tests"):
    return catalog.choices(executors)[task]["normal"]


def test_choices_skip_unavailable_agents_one_and_two_at_a_time():
    pool = [agent("a", price=1.0), agent("b", provider="b", price=2.0), agent("c", price=3.0),
            agent("d", provider="b", price=4.0), agent("e", price=5.0)]
    assert normal(pool) == ["a", "b", "c"]
    for flag in ({"enabled": False}, {"installed": False}, {"avoid_for": ["tests"]},
                 {"quota": {"status": "exhausted"}}):
        one = [pool[0] | flag, *pool[1:]]
        assert normal(one) == ["b", "c", "d"], flag
        two = [pool[0] | flag, pool[1] | flag, *pool[2:]]
        assert normal(two) == ["c", "d", "e"], flag
    assert normal([pool[0] | {"installed": None}, *pool[1:]]) == ["a", "b", "c"]  # sem informação = disponível


def test_exhausted_quota_only_returns_when_nobody_is_left():
    pool = [agent("a", quota="exhausted"), agent("b", quota="exhausted", price=9.0)]
    assert normal(pool) == ["a", "b"]
    assert normal([*pool, agent("c", price=50.0)]) == ["c"]


def test_third_pick_comes_from_another_provider():
    pool = [agent("a", price=1.0), agent("b", price=2.0), agent("c", price=3.0), agent("x", "other", price=8.0)]
    assert normal(pool) == ["a", "b", "x"]
    assert normal(pool[:3]) == ["a", "b", "c"]
    assert normal([*pool[:3], agent("x", "other", avoid=["tests"])]) == ["a", "b", "c"]


def test_cost_five_goes_last_and_critical_goes_below():
    spot = agent("spot", "b", cost=5, price=0.1, power=5.0)
    pool = [spot, agent("crit", price=0.2, power=4.9, quota="critical"), agent("warn", price=1.0, quota="warning"),
            agent("ok", price=2.0, strengths=("tests",))]
    picks = catalog.choices(pool)["tests"]
    assert picks["normal"] == ["ok", "warn", "spot"]  # warn perde 1 ponto; o 3º vem da outra IA
    assert picks["high"] == ["warn", "ok", "spot"]  # o crítico, mais forte, fica atrás; o custo 5 também


def test_history_breaks_price_and_speed_ties():
    seen = agent("seen", history={"docs": {"n": 2}}, power=3.0)
    assert normal([agent("fresh", power=4.0), seen]) == ["seen", "fresh"]
    assert catalog.ranking([agent("fresh", power=4.0), seen])["tests"] == ["seen", "fresh"]


def test_blended_price_breaks_ties_and_user_cost_wins():
    cheap, dear = agent("cheap", price=1.8), agent("dear", price=7.2)
    assert normal([dear, cheap]) == ["cheap", "dear"]
    assert normal([cheap | {"cost": 4, "from_user": ["cost"]}, dear]) == ["dear", "cheap"]
    assert normal([agent("none", price=None, cost=2), dear]) == ["none", "dear"]


# Os 12 modelos da tabela do documento de escolha, sem histórico nem cota.
TWELVE = [("codex", "gpt-6.3-astra"), ("claude", "fable"), ("claude", "opus"), ("agy", "gemini-4-carbon-medium"),
          ("codex", "gpt-6.2-sol"), ("claude", "sonnet"), ("agy", "gemini-4-neon-medium"),
          ("agy", "gemini-helium-medium"), ("agy", "gemini-4-hydrogen-medium"), ("codex", "gpt-6.1-terra"),
          ("claude", "claude-haiku-5-5"), ("codex", "gpt-6-luna")]


def twelve() -> list[dict]:
    out = []
    for cli, model in TWELVE:
        short = catalog.split_level(model)[0].removeprefix("claude-").removesuffix("-5-5")
        profile = Profile(id=short, provider=cli, model=model)
        view = catalog.executor_view(profile, Provider(id=cli, name=cli, command=cli, adapter="generic"))
        out.append(view | {"provider": cli, "quota": None})
    return out


def test_choices_for_the_twelve_documented_models():
    """
    Diferenças para o documento, todas esperadas, sem forçar o código:
    - histórico (o teste não tem): o documento põe o Sonnet à frente em `complex_impl`, `debugging`, `review`
      e `docs`, e o Hydrogen em `small_change`, `frontend` e `research`; sem histórico vale força, preço e
      velocidade. No empate de preço e velocidade em `large_codebase`, o documento põe o Hydrogen antes do
      Helium por ter histórico; sem ele, vence o maior `power` (Helium);
    - decisão manual do dono: o Opus só é worker em `complex_impl`. O catálogo não conhece essa restrição,
      então ele lidera o `normal` de `refactor` (única força confirmada ali além do custo 5) e o `high` de
      `debugging`, `refactor`, `review` e `large_codebase`, onde o documento usa o Carbon;
    - custo 5 (Astra e Fable) nunca chega às 3 escolhas enquanto houver outros candidatos.
    """
    table = catalog.choices(twelve())
    got = {task: (" ".join(v["normal"]), " ".join(v["high"])) for task, v in table.items()}
    assert got == EXPECTED
    for picks in table.values():
        assert not {"gpt-6.3-astra", "fable"} & set(picks["normal"] + picks["high"])


# tipo: (normal, high). Em `complex_impl` high, Opus e Carbon empatam em capacidade e preço; o benchmark
# (82 x 81) já põe o Opus à frente, como o documento.
EXPECTED: dict[str, tuple[str, str]] = {
    "complex_impl": ("gemini-4-hydrogen sonnet gpt-6.2-sol", "opus gemini-4-carbon gpt-6.2-sol"),
    "small_change": ("haiku gpt-6-luna gpt-6.1-terra", "sonnet gemini-4-neon gemini-helium"),
    "frontend": ("gpt-6.1-terra gemini-4-hydrogen sonnet", "sonnet gemini-4-neon gemini-helium"),
    "tests": ("gemini-4-hydrogen gpt-6-luna gpt-6.1-terra", "gpt-6.2-sol sonnet gemini-4-neon"),
    "debugging": ("gpt-6.2-sol gemini-4-neon gemini-4-carbon", "opus gemini-4-carbon gpt-6.2-sol"),
    "refactor": ("opus gpt-6.2-sol gemini-4-neon", "opus gemini-4-carbon gpt-6.2-sol"),
    "review": ("sonnet gpt-6.2-sol gemini-4-neon", "opus gemini-4-carbon gpt-6.2-sol"),
    "research": ("gemini-4-carbon haiku gpt-6-luna", "gemini-4-carbon sonnet gemini-helium"),
    "docs": ("gpt-6-luna gpt-6.1-terra sonnet", "sonnet gemini-helium gemini-4-hydrogen"),
    "large_codebase": ("gemini-helium gemini-4-hydrogen gpt-6.2-sol", "opus gemini-4-carbon gpt-6.2-sol"),
}
