"""Sugestões de executores por custo-benefício (geppetto_app/efficiency.py)."""

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from geppetto_app import efficiency as eff  # noqa: E402
from geppetto_app.settings import PRESETS, Profile  # noqa: E402

PROVIDERS = {p.id: p for p in PRESETS}


def cand(provider, model, effort="", history=None):
    return eff.make_candidate(Profile(id=model, provider=provider, model=model, effort=effort), PROVIDERS[provider], history)


def detected(**models):
    return {"providers": {pid: {"installed": True, "models": m} for pid, m in models.items()}}


def full_pool():
    providers = [PROVIDERS[i] for i in ("claude", "agy", "cursor")]
    return eff.generate_candidates(providers, detected(
        claude=["sonnet", "opus", "haiku"],
        agy=["gemini-4-hydrogen-medium", "gemini-3.8-flash-high", "gemini-3.8-flash-low"],
        cursor=["gpt-5.6-sol-medium", "composer-2.5"],
    ))


def test_level_multipliers():
    assert eff.LEVEL_COST == {"none": 0.6, "minimal": 0.65, "low": 0.75, "medium": 1.0, "high": 1.35,
                              "xhigh": 1.75, "max": 2.15, "ultra": 2.4}
    assert eff.LEVEL_POWER == {"none": -0.4, "minimal": -0.35, "low": -0.25, "medium": 0, "high": 0.25,
                               "xhigh": 0.4, "max": 0.5, "ultra": 0.55}
    low, high = cand("claude", "sonnet", "low"), cand("claude", "sonnet", "xhigh")
    assert low.level == "low" and high.level == "xhigh"
    eff.score([low, high])
    assert low.cost == pytest.approx(eff.table_cost(low)) and high.cost == pytest.approx(eff.table_cost(high))
    assert high.cost > low.cost
    assert high.quality - low.quality == pytest.approx(0.4 + 0.25)


def test_level_suffix_counts_once():
    c = cand("agy", "gemini-3.8-flash-high")
    assert c.level == "high" and c.base_power == 3.2  # poder base, sem o deslocamento do sufixo
    eff.score([c])
    assert c.quality == pytest.approx(3.45)


def test_cursor_compound_suffix_counts_level_once():
    c = cand("cursor", "claude-opus-5-5-high-fast")
    assert c.level == "high" and c.base_power == 4.6  # bônus de nível contado uma única vez


def test_history_demotes_low_ok():
    good = {"complex_impl": {"n": 10, "ok": 0.9, "fix": 0.0, "weighs": True}}
    bad = {"complex_impl": {"n": 10, "ok": 0.4, "fix": 0.2, "weighs": True}}
    thin = {"complex_impl": {"n": 1, "ok": 0.0, "fix": 0.0, "weighs": False}}
    assert eff.history_factor(None) == 1.0 and eff.history_factor(thin) == 1.0
    assert eff.history_factor(bad) == pytest.approx(0.4 * 0.9)
    a, b = cand("claude", "sonnet", "high", good), cand("claude", "sonnet", "high", bad)
    eff.score([a, b])
    assert b.quality < a.quality and b.efficiency < a.efficiency


def test_usd_recalibrates_cost():
    cheap = cand("claude", "sonnet", "medium", {"docs": {"n": 9, "ok": 1, "fix": 0, "usd": 0.1, "weighs": True}})
    dear = cand("claude", "opus", "medium", {"docs": {"n": 9, "ok": 1, "fix": 0, "usd": 2.0, "weighs": True}})
    plain = cand("claude", "sonnet", "high")
    eff.score([cheap, dear, plain])
    assert dear.cost > cheap.cost
    lone = cand("claude", "sonnet", "medium", {"docs": {"n": 9, "ok": 1, "fix": 0, "usd": 9.0, "weighs": True}})
    eff.score([lone, plain])
    assert lone.cost == eff.table_cost(lone)  # um só medido: sem escala, usa a tabela


def test_efficiency_index_is_normalised():
    pool = eff.score(full_pool())
    assert max(c.efficiency_index for c in pool) == 100.0
    assert all(0 <= c.efficiency_index <= 100 for c in pool)


def test_packages_respect_avoid_for_and_dedupe():
    out = eff.build_suggestions(full_pool())
    assert [p["id"] for p in out["packages"]] == ["economico", "equilibrado", "completo"]
    avoid = {c.key: set(c.avoid_for) for c in full_pool()}
    for pkg in out["packages"]:
        assert 1 <= len(pkg["profiles"]) <= 3
        keys = [(p["provider"], p["model"], p["effort"]) for p in pkg["profiles"]]
        assert len(keys) == len(set(keys))
        for p in pkg["profiles"]:
            for g in p["groups"]:
                assert not set(eff.GROUPS[g]) & avoid[(p["provider"], p["model"], p["effort"])]
        assert 1 <= pkg["cost"] <= 5
    haiku = {c.key for c in full_pool() if "haiku" in c.model}
    for p in out["packages"]:
        assert not any(("claude", "haiku", p2["effort"]) in haiku and "heavy" in p2["groups"]
                       for p2 in p["profiles"] if p2["model"] == "haiku")


def test_package_ordering_by_cost_and_quality():
    a, b, c = eff.build_suggestions(full_pool())["packages"]
    assert a["cost"] <= b["cost"] <= c["cost"]
    assert a["quality"] <= b["quality"] <= c["quality"]
    assert a["efficiency_index"] >= c["efficiency_index"]


def test_agy_levels_stay_in_model_id_and_claude_uses_effort():
    out = eff.build_suggestions(full_pool())
    for pkg in out["packages"]:
        for p in pkg["profiles"]:
            if p["provider"] == "claude":
                assert p["effort"] in eff.EFFORT_CHOICES
            else:
                assert p["effort"] == ""
    # o agy aparece sozinho num pool só dele: o nível fica no id do modelo
    agy_pool = eff.generate_candidates([PROVIDERS["agy"]], detected(
        agy=["gemini-4-hydrogen-medium", "gemini-3.8-flash-high", "gemini-3.8-flash-low"]))
    assert agy_pool and all(c.effort == "" and c.model.rsplit("-", 1)[1] in ("low", "medium", "high") for c in agy_pool)
    agy_out = eff.build_suggestions(agy_pool)
    assert any(p["model"].startswith("gemini") and p["effort"] == ""
               for pkg in agy_out["packages"] for p in pkg["profiles"])


def test_single_ai_single_model_packages_coincide_honestly():
    pool = eff.generate_candidates([PROVIDERS["agy"]], detected(agy=["gemini-3.8-flash-medium"]))
    out = eff.build_suggestions(pool)
    assert all(len(p["profiles"]) == 1 for p in out["packages"])
    assert out["packages"][0]["same_as"] is None
    assert out["packages"][1]["same_as"] == "Econômico" and out["packages"][2]["same_as"] == "Econômico"


def test_uninstalled_or_unknown_models_are_ignored():
    d = {"providers": {"claude": {"installed": False, "models": []}, "agy": {"installed": True, "models": ["mystery-1"]}}}
    assert eff.generate_candidates([PROVIDERS["claude"], PROVIDERS["agy"]], d) == []
    assert eff.build_suggestions([])["packages"][0]["profiles"] == []


def test_current_setup_classification():
    pool = full_pool()
    out = eff.build_suggestions(pool, [cand("claude", "opus", "xhigh"), cand("cursor", "gpt-5.6-sol-medium")])
    assert out["current"]["similar_to"] == "completo"
    cheap = eff.build_suggestions(pool, [cand("claude", "haiku", "medium")])
    assert cheap["current"]["similar_to"] == "economico"
    mid = eff.build_suggestions(pool, [cand("claude", "sonnet", "high"), cand("agy", "gemini-3.8-flash-high")])
    assert mid["current"]["similar_to"] == "equilibrado"
    assert 0 <= mid["current"]["efficiency_index"] <= 100
    assert eff.build_suggestions(pool)["current"] is None


def test_endpoint_returns_packages_and_current_setup(tmp_path, monkeypatch):
    import asyncio

    from test_executor_choice import _client, _manager

    monkeypatch.setenv("GEPPETTO_HOME", str(tmp_path / "home"))

    async def run():
        mgr = await _manager(tmp_path)
        async with _client(mgr) as client:
            r = await client.get("/api/executors/suggestions")
            assert (await _client(mgr).get("/api/executors/suggestions", headers={"Authorization": "x"})).status_code == 401
        await mgr.stop() if hasattr(mgr, "stop") else None
        return r

    r = asyncio.run(run())
    assert r.status_code == 200
    data = r.json()
    assert [p["id"] for p in data["packages"]] == ["economico", "equilibrado", "completo"]
    assert data["current"]["similar_to"] in {"economico", "equilibrado", "completo"}


# ----------------------------------------------------------------------------- qualidade por grupo
def example_pool():
    providers = [PROVIDERS[i] for i in ("claude", "agy", "cursor")]
    levels = ("low", "medium", "high")
    return eff.generate_candidates(providers, detected(
        claude=["sonnet", "opus", "haiku"],
        agy=[f"gemini-4-hydrogen-{lv}" for lv in levels] + [f"gemini-3.8-flash-{lv}" for lv in levels],
        cursor=["gpt-5.6-sol-medium"],
    ))


def test_group_quality_uses_strengths_and_history():
    c = cand("claude", "sonnet", "medium")
    eff.score([c])
    k = eff.group_strength(c, "ui_tests")
    assert k > 0
    assert eff.quality_g(c, "ui_tests") == pytest.approx(c.quality * (1 + 0.15 * k))
    good = {t: {"n": 10, "ok": 0.95, "fix": 0.0, "weighs": True} for t in eff.GROUPS["ui_tests"]}
    h = cand("claude", "sonnet", "medium", good)
    eff.score([h])
    assert eff.quality_g(h, "ui_tests") == pytest.approx(h.quality * (1 + 0.15 * k) * 1.1, rel=1e-6)
    assert eff.efficiency_g(h, "ui_tests") == pytest.approx(eff.quality_g(h, "ui_tests") / h.cost)


def test_estimated_strengths_count_half():
    c = eff.Candidate("p", "m", strengths=("frontend", "tests"), estimated=("tests",))
    assert eff.group_strength(c, "ui_tests") == 1.5


def test_frontend_specialist_wins_ui_group():
    generalist = eff.Candidate("a", "gen", base_power=4.0, cost_tier=3, strengths=("complex_impl",))
    special = eff.Candidate("b", "ui", base_power=3.6, cost_tier=3, strengths=("frontend", "tests"))
    eff.score([generalist, special])
    win = eff.choose("completo", [generalist, special])
    assert win["heavy"] is generalist and win["ui_tests"] is special
    assert eff.choose("equilibrado", [generalist, special])["ui_tests"] is special


def test_completo_light_group_uses_cheaper_model():
    pool = eff.score(example_pool())
    win = eff.choose("completo", pool)
    heavy, light = win["heavy"], win["light"]
    assert light.key != heavy.key
    assert light.cost <= 0.6 * heavy.cost
    cheap = [c for c in eff.eligible(pool, "light") if c.cost <= 0.6 * heavy.cost]
    assert eff.quality_g(light, "light") == max(eff.quality_g(c, "light") for c in cheap)


def test_completo_light_falls_back_to_heavy_winner():
    only = [eff.Candidate("a", "x", base_power=4, cost_tier=3, level="medium"),
            eff.Candidate("b", "y", base_power=3, cost_tier=3, level="medium")]
    eff.score(only)
    win = eff.choose("completo", only)
    assert win["light"] is win["heavy"]


def test_diversity_gives_two_or_more_profiles_in_example_setup():
    out = eff.build_suggestions(example_pool())
    pkgs = {p["id"]: p for p in out["packages"]}
    assert len(pkgs["equilibrado"]["profiles"]) >= 2
    assert len(pkgs["completo"]["profiles"]) >= 2
    for pkg in out["packages"]:
        for p in pkg["profiles"]:
            assert p["groups"] and p["reason"]


def test_diversify_swaps_one_group_for_cheaper_close_candidate():
    top = eff.Candidate("a", "top", base_power=4.0, cost_tier=4, strengths=("docs",))
    near = eff.Candidate("b", "near", base_power=3.8, cost_tier=2)
    eff.score([top, near])
    winners = {g: top for g in eff.GROUPS}
    new, swapped = eff.diversify("completo", winners, [top, near])
    assert len({c.key for c in new.values()}) == 2 and len(swapped) == 1
    assert list(new.values()).count(top) == 2
    solo, none = eff.diversify("completo", winners, [top])
    assert solo == winners and not none


def test_diversify_skips_when_second_is_much_weaker():
    top = eff.Candidate("a", "top", base_power=4.5, cost_tier=4)
    weak = eff.Candidate("b", "weak", base_power=2.0, cost_tier=1)
    eff.score([top, weak])
    winners = {g: top for g in eff.GROUPS}
    assert eff.diversify("completo", winners, [top, weak])[0] == winners


# ----------------------------------------------------------------------------- só IAs ativadas
def _codex_detected(mgr):
    mgr.detected = {
        "providers": {},
        "presets": [
            {"id": "codex", "detection": {"installed": True, "models": ["gpt-6-astra"]}},
            {"id": "claude", "detection": {"installed": True, "models": ["sonnet", "opus"]}},
        ],
    }


def _suggest(tmp_path, monkeypatch, enable_codex, *, body=None, codex_in_settings=True):
    import asyncio

    from test_executor_choice import _client, _manager

    tmp_path.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("GEPPETTO_HOME", str(tmp_path / "home"))

    async def run():
        from test_executor_choice import _four_executors

        data = _four_executors()
        data["executors"] = [x for x in data["executors"] if x["provider"] != "codex"]
        if codex_in_settings:
            for p in data["providers"]:
                if p["id"] == "codex":
                    p["enabled"] = enable_codex
        else:
            data["providers"] = [p for p in data["providers"] if p["id"] != "codex"]
        mgr = await _manager(tmp_path, data)
        _codex_detected(mgr)
        async with _client(mgr) as client:
            r = await (client.post("/api/executors/suggestions", json=body) if body is not None
                       else client.get("/api/executors/suggestions"))
        return r, mgr

    r, mgr = asyncio.run(run())
    assert r.status_code == 200
    return r.json(), mgr


def test_installed_but_unconfigured_codex_is_not_suggested(tmp_path, monkeypatch):
    data, _ = _suggest(tmp_path, monkeypatch, True, codex_in_settings=False)
    assert "gpt-6-astra" not in str(data)


def test_disabled_codex_is_not_suggested_and_enabled_is(tmp_path, monkeypatch):
    off, _ = _suggest(tmp_path / "a", monkeypatch, False)
    assert "gpt-6-astra" not in str(off)
    on, _ = _suggest(tmp_path / "b", monkeypatch, True)
    assert "gpt-6-astra" in str(on)


def test_post_draft_uses_enabled_providers_without_saving(tmp_path, monkeypatch):
    body = {"providers": [
        {"id": "codex", "name": "Codex", "command": "codex", "adapter": "generic", "enabled": True},
        {"id": "", "command": "", "enabled": True},  # IA em branco sendo digitada
        {"id": "claude", "command": "claude", "adapter": "claude", "enabled": False},
    ], "executors": [{"provider": "claude", "model": "sonnet"}, {"provider": "ghost", "model": "x"}, {}]}
    data, mgr = _suggest(tmp_path, monkeypatch, False, body=body)
    assert "gpt-6-astra" in str(data)
    assert "sonnet" not in str(data)  # claude desativado no rascunho
    codex = next(p for p in mgr.settings.providers if p.id == "codex")
    assert codex.enabled is False  # nada foi alterado
    off, _ = _suggest(tmp_path / "x", monkeypatch, True, body={"providers": []})
    assert off["packages"] and "gpt-6-astra" not in str(off)


def test_expensive_models_and_xhigh_never_look_cheap():
    providers = [PROVIDERS["claude"], PROVIDERS["agy"]]
    models = detected(
        claude=["haiku", "sonnet", "opus", "claude-fable-5-2"],
        agy=[
            "gemini-3.8-flash-low",
            "gemini-3.8-flash-medium",
            "gemini-3.8-flash-high",
            "gemini-4-hydrogen-medium",
        ],
    )
    stats = {
        ("claude", "sonnet"): {"complex_impl": {"n": 10, "ok": 0.9, "fix": 0.0, "usd": 1.2, "weighs": True}},
        ("claude", "opus"): {"complex_impl": {"n": 10, "ok": 0.95, "fix": 0.0, "usd": 2.4, "weighs": True}},
    }
    pool = eff.generate_candidates(providers, models, stats=stats)
    out = eff.build_suggestions(pool)
    by_key = {c.key: c for c in pool}

    fable_low = by_key[("claude", "claude-fable-5-2", "low")]
    fable_xhigh = by_key[("claude", "claude-fable-5-2", "xhigh")]
    opus_med = by_key[("claude", "opus", "medium")]
    sonnet_low = by_key[("claude", "sonnet", "low")]
    sonnet_med = by_key[("claude", "sonnet", "medium")]
    sonnet_xhigh = by_key[("claude", "sonnet", "xhigh")]

    assert fable_low.cost > opus_med.cost > sonnet_med.cost
    assert sonnet_xhigh.cost > sonnet_med.cost > sonnet_low.cost

    pkgs = {p["id"]: p for p in out["packages"]}
    fable_xhigh_key = ("claude", "claude-fable-5-2", "xhigh")
    for pkg_id in ("economico", "equilibrado"):
        assert all(
            (p["provider"], p["model"], p["effort"]) != fable_xhigh_key
            for p in pkgs[pkg_id]["profiles"]
        )
    assert any(
        (p["provider"], p["model"], p["effort"]) == fable_xhigh_key
        for p in pkgs["completo"]["profiles"]
    )
    assert pkgs["completo"]["cost"] >= 4.0
    assert eff.cost_bar(fable_xhigh.cost) == 5.0


# ----------------------------------------------------------------------------- preços, benchmarks, orquestradores
def test_candidates_carry_price_blended_and_benchmarks():
    opus = cand("claude", "opus", "high")
    assert opus.price == (4, 20) and opus.blended_usd == 7.2 and opus.can_orchestrate is True
    assert opus.orchestrator_fit == "ideal"
    # high (+0,25 sobre o padrão medium) soma +2 na média multi-benchmark (82 → 84)
    assert opus.benchmark_avg == 84 and cand("claude", "opus", "medium").benchmark_avg == 82
    suffix = cand("agy", "gemini-4-carbon-high")  # nível no id do modelo conta uma vez
    assert suffix.benchmark_avg == 83 and suffix.price == (4.0, 20.0) and suffix.price_note == ""
    tiered = eff.make_candidate(Profile(id="o", provider="claude", model="opus", effort="low", cost_tier=1),
                                PROVIDERS["claude"])
    assert tiered.price is None and tiered.blended_usd == round(0.36 * eff.TIER_USD[1], 2)
    assert cand("agy", "gemini-3.8-flash-medium").orchestrator_fit == "avoid"


def test_suggestions_expose_methodology_blended_price_and_summary_fields():
    pool = [cand("claude", "sonnet", "medium"), cand("claude", "opus", "high"), cand("agy", "gemini-3.8-flash-low")]
    out = eff.build_suggestions(pool)
    assert "Terminal-Bench 4.1 (40%)" in out["methodology"] and "SWE-bench Pro (35%; split V2" in out["methodology"]
    assert "LiveBench 2.0 (25%)" in out["methodology"]
    for pkg in out["packages"]:
        assert pkg["avg_output_usd"] > 0 and pkg["avg_blended_usd"] > 0
        assert pkg["benchmark_avg"] is None or 0 <= pkg["benchmark_avg"] <= 100
        for p in pkg["profiles"]:
            assert {"price", "blended_price", "price_note", "benchmark_avg"} <= set(p)
    opus = next(p for pkg in out["packages"] for p in pkg["profiles"] if p["model"] == "opus")
    assert opus["price"] == [4, 20] and opus["blended_price"] == round(7.2 * eff.LEVEL_COST["high"], 2)
    empty = eff.build_suggestions([])
    assert empty["orchestrators"] == [] and empty["packages"][0]["benchmark_avg"] is None


def test_suggest_orchestrators_picks_balanced_and_top_without_duplicates():
    pool = [
        cand("claude", "opus", "high"), cand("claude", "sonnet", "medium"), cand("claude", "haiku", "medium"),
        cand("agy", "gemini-3.8-flash-medium"), cand("agy", "gemini-4-carbon-medium"),
        cand("agy", "gemini-4-hydrogen-high"), cand("claude", "opus", "low"), cand("claude", "fable", "xhigh"),
    ]
    out = eff.build_suggestions(pool)
    orchs = out["orchestrators"]
    assert 1 <= len(orchs) <= 2 and len({o["id"] for o in orchs}) == len(orchs)
    assert orchs[0]["tier"] == "equilibrado" and orchs[0]["tier_label"] == "Custo-benefício"
    assert [o["tier"] for o in orchs][1:] in ([], ["arquitetura"])
    for o in orchs:
        assert o["model"] not in ("haiku", "gemini-3.8-flash-medium")  # aptidão `avoid` nunca lidera
        assert o["effort"] != "low" and o["reason"] and o["cost"] >= 1
        assert {"id", "provider", "model", "label", "price", "blended_price", "benchmark_avg", "quality"} <= set(o)
    top = next(o for o in orchs if o["tier"] == ("arquitetura" if len(orchs) == 2 else "equilibrado"))
    assert top["model"] == "fable" and top["effort"] == "xhigh"  # máxima capacidade
    # candidatos sem MCP/aptidão não orquestram
    only_flash = eff.build_suggestions([cand("agy", "gemini-3.8-flash-medium"), cand("claude", "haiku", "medium")])
    assert only_flash["orchestrators"] == []


def test_suggest_orchestrators_dedupes_when_both_tiers_pick_the_same_profile():
    solo = [cand("claude", "opus", "medium")]
    out = eff.suggest_orchestrators(eff.score(solo))
    assert len(out) == 1 and out[0]["tier"] == "equilibrado"
