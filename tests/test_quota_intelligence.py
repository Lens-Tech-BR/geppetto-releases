"""
Leitura inteligente de cota (`geppetto_app/quota.py`): janelas expiradas, ritmo (pace), casamento de modelo ×
grupo do agy, Claude/Codex/Cursor, ranking por cota, `Manager.executors_payload` e o intervalo de releitura.
Nenhum teste executa um CLI de verdade.
"""

import asyncio
import os
import sys
import time
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from geppetto_app import agy, catalog, prompts, quota  # noqa: E402
from geppetto_app import manager as manager_mod  # noqa: E402
from geppetto_app.manager import Manager  # noqa: E402
from geppetto_app.settings import PRESETS, SettingsStore, claude_agy_fixture  # noqa: E402

FIXTURES = ROOT / "tests" / "fixtures"
H, D = 3600, 86400
NOW = 1_800_000_000.0  # instante fixo: as funções puras recebem `now`

GEMINI_DESC = "Models within this group: Gemini 4 Hydrogen, Gemini 3.8 Flash"
CLAUDE_DESC = "Models within this group: Claude Opus 5.5, Claude Sonnet 5.5, GPT-OSS 120B"
ARGON_DESC = "For paid Pro plans, Argon quota is separate."


@pytest.fixture(autouse=True)
def _isolated_home(tmp_path, monkeypatch):
    for key in [k for k in os.environ if k.startswith("GEPPETTO_")]:
        monkeypatch.delenv(key)
    monkeypatch.setenv("GEPPETTO_HOME", str(tmp_path / "home"))


@pytest.fixture
def fake_bin(tmp_path, monkeypatch):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    # `claude`/`agy`/`codex` sem extensão (POSIX/Linux) e `.exe` (Windows), executáveis: `shutil.which` os acha em qualquer SO.
    for name in ("claude", "claude.exe", "agy", "agy.exe", "codex", "codex.exe"):
        stub = bin_dir / name
        stub.write_text("#!/bin/sh\nexit 0\n")
        stub.chmod(0o755)
    monkeypatch.setenv("PATH", str(bin_dir) + os.pathsep + os.environ.get("PATH", ""))


class FakeTerminal:
    def __init__(self, argv, cwd, env, rows, cols, on_output, on_exit):
        self.argv, self.on_exit, self.pid = argv, on_exit, 1

    def write(self, data):
        pass

    def resize(self, rows, cols):
        pass

    def kill(self):
        self.on_exit(1)


def assess(kind, used, resets_in=None, **kw):
    """assess_window com `resets_at` relativo a NOW (resets_in em segundos; negativo = já passou)."""
    resets_at = None if resets_in is None else NOW + resets_in
    return quota.assess_window(kind, used, resets_at, kw.pop("updated_at", None), NOW)


def agy_entry(now=NOW, *, gemini=(10, 10), claude=(10, 10), argon=10, weekly_in=4 * D, five_in=3 * H,
              updated_at=None, checked_at=None):
    """Entrada de `Manager.quota` do agy montada pelo próprio parser (descrição e modelos dos grupos inclusos)."""
    def iso(delta):
        return datetime.fromtimestamp(now + delta, timezone.utc).isoformat()

    def pair(group, desc, weekly, five):
        return [
            agy._window(group, "Weekly Limit Remaining", "weekly", 100.0 - weekly, iso(weekly_in), desc),
            agy._window(group, "Five Hour Limit Remaining", "5h", 100.0 - five, iso(five_in), desc),
        ]

    windows = (pair("Gemini Models", GEMINI_DESC, *gemini) + pair("Claude and GPT models", CLAUDE_DESC, *claude)
               + [agy._window("Gemini 4 Argon", "Gemini 4 Argon Weekly Limit", "weekly", 100.0 - argon,
                              iso(weekly_in), ARGON_DESC)])
    return {"windows": windows, **agy.summarize_quota(windows), "updated_at": updated_at or now - 30,
            "checked_at": checked_at or now - 30, "error": None, "refreshing": False, "source": "agy /usage"}


def agy_q(entry, model, model_name, now=NOW):
    return quota.executor_quota("agy", "agy", model, model_name, {"agy": entry}, {}, now)


# ---------------------------------------------------------------------------------- assess_window
def test_expired_window_never_punishes():
    a = assess("5h", 99.0, resets_in=-60)
    assert a["expired"] is True and a["status"] == "ok"
    assert a["remaining_pct"] == 100.0 and a["effective_used"] == 0.0
    assert a["used_percentage"] == 99.0  # leitura crua preservada
    on_the_dot = assess("weekly", 99.0, resets_in=0)  # resets_at == now também já renovou
    assert on_the_dot["expired"] and on_the_dot["status"] == "ok"


def test_active_window_fields_and_pace():
    a = assess("5h", 40.0, resets_in=3 * H)  # 2 h de 5 h decorridas
    assert a["expired"] is False and a["status"] == "ok"
    assert a["remaining_pct"] == 60.0 and a["resets_in_s"] == 3 * H
    assert a["elapsed_ratio"] == pytest.approx(0.4)
    assert a["pace"] == 1.0 and a["projected_pct"] == 100.0  # 40% em 40% do tempo: ritmo uniforme


def test_high_burn_early_is_critical_but_the_same_usage_near_reset_is_ok():
    early = assess("5h", 80.0, resets_in=4 * H)  # 20% do tempo decorrido
    assert early["status"] == "critical" and early["pace"] == 4.0
    late = assess("5h", 80.0, resets_in=20 * 60)  # renova em 20 min
    assert late["status"] == "ok" and late["elapsed_ratio"] > 0.9


def test_72_percent_with_85_percent_of_the_window_gone_is_ok():
    assert assess("5h", 72.0, resets_in=int(0.1 * 5 * H))["status"] == "ok"
    assert assess("weekly", 72.0, resets_in=D)["status"] == "ok"  # 86% da semana decorridos
    assert assess("weekly", 72.0, resets_in=4 * D)["status"] == "warning"  # mesma %, cedo na semana


def test_exhausted_thresholds():
    assert assess("weekly", 95.0, resets_in=600)["status"] == "exhausted"  # ≥ 95% sempre
    assert assess("weekly", 91.0, resets_in=3 * H)["status"] == "exhausted"  # ≥ 90% e falta > 30 min
    assert assess("weekly", 91.0)["status"] == "exhausted"  # sem hora de renovação conta como longe
    assert assess("5h", 91.0, resets_in=20 * 60)["status"] == "critical"  # renova em 20 min (< 30): só critical
    assert assess("5h", 91.0, resets_in=10 * 60)["status"] == "warning"  # renova em 10 min: nem critical


def test_critical_thresholds():
    assert assess("weekly", 86.0, resets_in=3 * D)["status"] == "critical"
    assert assess("5h", 86.0, resets_in=1200)["status"] == "critical"
    assert assess("5h", 86.0, resets_in=600)["status"] == "ok"  # renova em < 15 min, janela quase no fim
    assert assess("weekly", 76.0, resets_in=5 * D)["status"] == "critical"  # ≥ 75% antes de metade da janela
    assert assess("weekly", 76.0, resets_in=int(2.5 * D))["status"] == "warning"  # já passou da metade


def test_warning_by_projected_pace_early_in_the_window():
    a = assess("weekly", 60.0, resets_in=int(6 * D))  # 14% da semana: projeta 420%
    assert a["status"] == "warning" and a["projected_pct"] >= 115
    assert assess("weekly", 60.0, resets_in=int(2 * D))["status"] == "ok"  # 71% decorridos, ritmo normal
    assert assess("weekly", 50.0, resets_in=int(6.9 * D))["status"] == "ok"  # abaixo de 55%


def test_unknown_window_and_odd_inputs():
    assert quota.assess_window("5h", None, NOW + H, None, NOW)["status"] == "unknown"
    assert quota.assess_window("5h", "abc", None, None, NOW)["status"] == "unknown"
    no_reset = quota.assess_window("weekly", 40.0, None, None, NOW)
    assert no_reset["status"] == "ok" and no_reset["pace"] is None and no_reset["resets_in_s"] is None
    ms = quota.assess_window("5h", 10.0, (NOW + H) * 1000, None, NOW)  # epoch em milissegundos
    assert ms["resets_in_s"] == pytest.approx(H) and not ms["expired"]
    iso = quota.assess_window("5h", 10.0, datetime.fromtimestamp(NOW + H, timezone.utc).isoformat(), None, NOW)
    assert iso["resets_in_s"] == pytest.approx(H)
    assert quota.assess_window("five_hour", 10.0, NOW + H, None, NOW)["kind"] == "5h"
    assert quota.assess_window("seven_day", 10.0, NOW + H, None, NOW)["duration_s"] == 7 * D
    assert quota.assess_window("monthly:on-demand", 10.0, NOW + H, None, NOW)["duration_s"] == 30 * D
    assert quota.assess_window("daily", 10.0, NOW + H, None, NOW)["duration_s"] == D


def test_format_duration():
    f = quota.format_duration
    assert f(3 * H + 40 * 60) == "3h40m" and f(45 * 60) == "45m" and f(2 * D + 4 * H) == "2d4h"
    assert f(3 * H) == "3h" and f(2 * D) == "2d" and f(30) == "<1m"
    assert f(0) == "renovando" and f(-5) == "renovando" and f(None) is None


# ---------------------------------------------------------------------------------- agy: grupos
def test_agy_parser_keeps_group_description_and_models():
    parsed = agy.parse_quota((FIXTURES / "agy_usage_argon.json").read_text(encoding="utf-8"))
    gemini, claude, argon = parsed["groups"]
    assert gemini["description"] == GEMINI_DESC
    assert gemini["models"] == ["Gemini 4 Hydrogen", "Gemini 3.8 Flash"]
    assert claude["models"] == ["Claude Opus 5.5", "Claude Sonnet 5.5", "GPT-OSS 120B"]
    assert argon["description"] == ARGON_DESC and argon["models"] == ["Gemini 4 Argon"]  # sem lista: o nome
    assert argon["weekly"]["used_percentage"] == pytest.approx(77.9, abs=0.05)  # campos antigos intactos
    text = agy.parse_quota((FIXTURES / "agy_usage.txt").read_text(encoding="utf-8"))
    assert text["groups"][0]["description"] == "" and text["groups"][0]["models"] == ["Gemini Models"]


def test_group_models_helpers_agree():
    for fn in (lambda g, d: agy.group_models(g, d), lambda g, d: quota.group_models({"name": g, "description": d})):
        assert fn("G", "Models within this group: A 1.0, B.") == ["A 1.0", "B"]
        assert fn("G", "For paid Pro plans.") == ["G"]
        assert fn("G", "") == ["G"]


def test_argon_nearly_out_only_penalises_argon_executors():
    entry = agy_entry(argon=88, gemini=(20, 10), weekly_in=4 * D)  # Argon 88% com 4 d para renovar
    argon = agy_q(entry, "gemini-4-argon-medium", "Gemini 4 Argon")
    assert argon["status"] == "critical" and argon["group"] == "Gemini 4 Argon" and argon["window"] == "weekly"
    assert argon["used_percentage"] == 88.0 and argon["remaining_pct"] == 12.0 and argon["resets_in"] == "4d"
    for model, name in (("gemini-4-hydrogen-medium", "Gemini 4 Hydrogen"), ("gemini-3.8-flash-high", "Gemini 3.8 Flash"),
                        ("claude-opus-5-5", "Claude Opus 5.5"), ("gpt-oss-120b", "GPT-OSS 120B")):
        other = agy_q(entry, model, name)
        assert other["status"] == "ok", (model, other)
        assert other["group"] != "Gemini 4 Argon"


def test_agy_models_match_their_group_ignoring_level_suffix():
    entry = agy_entry(gemini=(88, 10), claude=(10, 10), argon=10)
    assert agy_q(entry, "gemini-4-hydrogen-xhigh", "Gemini 4 Hydrogen")["group"] == "Gemini Models"
    assert agy_q(entry, "gemini-3.8-flash-low", "Gemini 3.8 Flash")["status"] == "critical"
    assert agy_q(entry, "claude-sonnet-5-5", "Claude Sonnet 5.5")["group"] == "Claude and GPT models"
    assert agy_q(entry, "claude-sonnet-5-5", "Claude Sonnet 5.5")["status"] == "ok"


def test_agy_family_fallback_and_summary_fallback():
    entry = agy_entry(gemini=(88, 10))
    # Gemini 4 Carbon não está na lista de nenhum grupo: cai no grupo-pool da família (Gemini Models)
    assert agy_q(entry, "gemini-4-carbon-medium", "Gemini 4 Carbon")["group"] == "Gemini Models"
    # Claude Fable também não está na lista; família Claude → "Claude and GPT models"
    assert agy_q(entry, "claude-fable-5-2", "Claude Fable 5.2")["group"] == "Claude and GPT models"
    # modelo sem família conhecida: resumo do provider (grupo completo mais consumido)
    fallback = agy_q(entry, "default", "Modelo não catalogado")
    assert fallback["group"] == "Gemini Models" and fallback["status"] == "critical"
    # sem grupos nem resumo: janelas cruas
    bare = {"windows": [{"key": "weekly", "used_percentage": 50.0, "resets_at": NOW + 5 * D}], "updated_at": NOW}
    assert agy_q(bare, "default", "x")["status"] == "ok" and agy_q({}, "default", "x") is None


def test_agy_picks_the_most_critical_window_of_the_group():
    entry = agy_entry(gemini=(30, 93), five_in=3 * H)  # semanal ok, 5 h exhausted
    q = agy_q(entry, "gemini-4-hydrogen-medium", "Gemini 4 Hydrogen")
    assert q["status"] == "exhausted" and q["window"] == "5h" and q["resets_in"] == "3h"
    assert "5 h" in q["note"] and "Gemini Models" in q["note"]


def test_agy_renewed_window_is_ok_and_marked_expired():
    entry = agy_entry(gemini=(97, 97), weekly_in=-60, five_in=-60)  # leitura de antes da renovação
    q = agy_q(entry, "gemini-4-hydrogen-medium", "Gemini 4 Hydrogen")
    assert q["status"] == "ok" and q["expired"] is True and q["remaining_pct"] == 100.0
    assert q["used_percentage"] == 0.0 and q["resets_in"] == "renovando"


# ---------------------------------------------------------------------------------- claude / codex / cursor
def test_claude_rate_limits_windows():
    limits = {"five_hour": {"used_percentage": 88.0, "resets_at": NOW + 3 * H},
              "seven_day": {"used_percentage": 10.0, "resets_at": NOW + 5 * D},
              "spend_limit": {"used_percentage": 20.0, "resets_at": NOW + 20 * D}, "updated_at": NOW - 5}
    q = quota.executor_quota("claude", "claude", "sonnet", "Claude Sonnet 5.5", {}, limits, NOW)
    assert q["status"] == "critical" and q["window"] == "5h" and q["resets_in"] == "3h"
    assert q["remaining_pct"] == 12.0 and q["pace"] == pytest.approx(0.88 / 0.4, abs=0.01) and q["expired"] is False
    assert "group" not in q and q["resets_at"] == NOW + 3 * H
    # spend_limit mensal entra na disputa
    limits["spend_limit"]["used_percentage"] = 96.0
    spend = quota.executor_quota("claude", "claude", "opus", "Claude Opus 5.5", {}, limits, NOW)
    assert spend["status"] == "exhausted" and spend["window"] == "monthly"


def test_claude_expired_window_and_missing_data():
    limits = {"five_hour": {"used_percentage": 99.0, "resets_at": NOW - 60}, "updated_at": NOW - 7200}
    q = quota.executor_quota("claude", "claude", "sonnet", "Claude Sonnet 5.5", {}, limits, NOW)
    assert q["status"] == "ok" and q["expired"] is True and q["used_percentage"] == 0.0
    mixed = {**limits, "seven_day": {"used_percentage": 30.0, "resets_at": NOW + 3 * D}}
    assert quota.executor_quota("claude", "claude", "s", "S", {}, mixed, NOW)["expired"] is False  # o semanal vale
    for empty in ({}, None, {"updated_at": 1}, {"five_hour": "x"}):
        assert quota.executor_quota("claude", "claude", "s", "S", {}, empty, NOW) is None


def test_codex_windows():
    entry = {"updated_at": NOW - 10, "windows": [
        {"key": "5h", "used_percentage": 50.0, "resets_at": NOW + 2 * H},
        {"key": "weekly", "used_percentage": 88.0, "resets_at": NOW + 5 * D}]}
    q = quota.executor_quota("codex", "codex", "gpt-6.1-sol", "GPT-6.1 Sol", {"codex": entry}, {}, NOW)
    assert q["status"] == "critical" and q["window"] == "weekly" and q["resets_in"] == "5d"
    assert quota.executor_quota("codex", "codex", "x", "X", {}, {}, NOW) is None  # sem leitura
    assert quota.executor_quota("codex", "codex", "x", "X", {"codex": {"windows": []}}, {}, NOW) is None


def _cursor_entry(included, on_demand=None, resets_in=10 * D):
    windows = [{"key": "monthly:included", "used_percentage": included, "resets_at": NOW + resets_in},
               {"key": "monthly:api", "used_percentage": 10.0, "resets_at": NOW + resets_in}]
    if on_demand is not None:
        windows.append({"key": "monthly:on-demand", "used_percentage": on_demand, "resets_at": NOW + resets_in})
    return {"updated_at": NOW - 10, "windows": windows}


def test_cursor_included_exhausted_without_on_demand_stays_exhausted():
    q = quota.executor_quota("cursor", "cursor", "composer", "Composer 2.5", {"cursor": _cursor_entry(92.0)}, {}, NOW)
    assert q["status"] == "exhausted" and q["window"] == "monthly:included"


def test_cursor_on_demand_headroom_caps_at_warning():
    entry = {"cursor": _cursor_entry(92.0, on_demand=20.0)}
    q = quota.executor_quota("cursor", "cursor", "composer", "Composer 2.5", entry, {}, NOW)
    assert q["status"] == "warning" and q["window"] == "monthly:included"
    assert "on-demand" in q["note"]


def test_cursor_on_demand_also_running_out_is_not_capped():
    entry = {"cursor": _cursor_entry(92.0, on_demand=90.0)}
    q = quota.executor_quota("cursor", "cursor", "composer", "Composer 2.5", entry, {}, NOW)
    assert q["status"] == "exhausted"
    low = {"cursor": _cursor_entry(60.0, on_demand=20.0, resets_in=int(2 * D))}  # 93% do mês decorrido
    assert quota.executor_quota("cursor", "cursor", "composer", "C", low, {}, NOW)["status"] == "ok"


def test_unsupported_cli_has_no_quota():
    assert quota.executor_quota("gemini", "gemini", "x", "X", {"gemini": {"windows": [1]}}, {"five_hour": {}}, NOW) is None
    assert quota.executor_quota("generic", "x", "x", "X", None, None, NOW) is None


# ---------------------------------------------------------------------------------- ranking
def _ex(id_, status=None, *, cost=3, strong=True, avoid=False, speed="moderate", power=3.0):
    return {"id": id_, "cost": cost, "speed": speed, "power": power,
            "strengths": ["tests"] if strong else [], "avoid_for": ["tests"] if avoid else [], "history": {},
            "quota": None if status is None else {"status": status}}


def test_ranking_demotes_by_quota_tier():
    executors = [
        _ex("exhausted", "exhausted", cost=1), _ex("critical", "critical", cost=1),
        _ex("warning-cheap", "warning", cost=1), _ex("healthy", "ok", cost=3),
        _ex("neutral", None, cost=1, strong=False), _ex("avoided", "ok", avoid=True),
    ]
    order = catalog.ranking(executors)["tests"]
    # forte saudável (2) > forte em warning (2−1) > neutro sem cota (0) > critical > exhausted; evitar sai
    assert order == ["healthy", "warning-cheap", "neutral", "critical", "exhausted"]


def test_ranking_warning_loses_only_ties_and_unknown_status_is_ok():
    executors = [_ex("a-warning", "warning", cost=1), _ex("b-ok", "ok", cost=3), _ex("c-unknown", "unknown", cost=2)]
    # unknown conta como ok (desempate por custo: 2 < 3); o warning, mais barato, perde o empate de score
    assert catalog.ranking(executors)["tests"] == ["c-unknown", "b-ok", "a-warning"]
    strong_warning = [_ex("s", "warning", cost=5), _ex("n", "ok", cost=1, strong=False)]
    assert catalog.ranking(strong_warning)["tests"] == ["s", "n"]  # forte em warning ainda ganha de neutro
    exhausted_strong = [_ex("s", "exhausted", cost=1), _ex("n", "critical", cost=5, strong=False)]
    assert catalog.ranking(exhausted_strong)["tests"] == ["n", "s"]  # exhausted: último recurso


def test_ranking_without_quota_key_is_unchanged_and_fit_score_compatible():
    plain = [{"id": "x", "cost": 2, "speed": "fast", "power": 3.0, "strengths": ["tests"], "avoid_for": [],
              "history": {}}]
    assert catalog.ranking(plain)["tests"] == ["x"]
    assert catalog.fit_score(plain[0], "tests") == 3 and "quota" in catalog.LEGEND
    assert catalog.fit_score({**plain[0], "strengths": ["tests*"]}, "tests") == 2


def test_prompt_guides_the_orchestrator_on_quota():
    text = " ".join(prompts.HOW_TO_CHOOSE)
    for word in ("`quota`", "remaining_pct", "resets_in", "pace", "expired", "critical", "exhausted", "warning"):
        assert word in text
    assert "`reason`" in text and "`high`" in text
    assert len(prompts.INSTRUCTIONS) <= 4000


# ---------------------------------------------------------------------------------- next_refresh_delay
def delay(entries, active=False, now=NOW, **kw):
    return quota.next_refresh_delay(entries, {}, active, now=now, **kw)


def test_delay_default_without_data_or_pressure():
    assert delay({}) == 600 and delay(None) == 600
    assert delay({"agy": agy_entry()}) == 600  # tudo ok, renova longe
    assert delay({"agy": agy_entry(gemini=(95, 95))}, active=False) == 600  # pressão sem agentes: não acelera


def test_delay_wakes_just_after_a_window_resets():
    soon = {"codex": {"checked_at": NOW - 3600, "updated_at": NOW - 3600,
                      "windows": [{"key": "5h", "used_percentage": 10.0, "resets_at": NOW + 100}]}}
    assert delay(soon) == 105
    recent = {"codex": {**soon["codex"], "checked_at": NOW - 10}}
    assert delay(recent) == 105  # 105 > min_interval
    quick = {"codex": {"checked_at": NOW - 10, "updated_at": NOW - 10,
                       "windows": [{"key": "5h", "used_percentage": 10.0, "resets_at": NOW + 20}]}}
    assert delay(quick) == 60  # leitura recente: respeita o intervalo mínimo
    quick["codex"]["checked_at"] = NOW - 500
    assert delay(quick) == 25  # leitura antiga: acorda 5 s depois da renovação
    far = {"codex": {**soon["codex"], "windows": [{"key": "5h", "used_percentage": 1.0, "resets_at": NOW + 900}]}}
    assert delay(far) == 600  # fora da janela de interesse
    past = {"codex": {**soon["codex"], "windows": [{"key": "5h", "used_percentage": 1.0, "resets_at": NOW - 5}]}}
    assert delay(past) == 600  # já renovou: nada a esperar


def test_delay_takes_the_earliest_window_across_providers():
    entries = {
        "codex": {"checked_at": NOW - 900, "windows": [{"key": "5h", "used_percentage": 1.0, "resets_at": NOW + 400}]},
        "agy": {"checked_at": NOW - 900, "windows": [{"key": "weekly:g", "kind": "weekly", "used_percentage": 1.0,
                                                      "resets_at": NOW + 200}]},
    }
    assert delay(entries) == 205


def test_delay_shortens_under_pressure_with_active_agents():
    stressed = {"agy": agy_entry(gemini=(88, 10), weekly_in=4 * D)}
    assert delay(stressed, active=True) == 120
    assert delay(stressed, active=True, base_interval=90) == 90  # nunca passa do intervalo base
    assert delay(stressed, active=True, min_interval=200) == 200  # respeita o mínimo
    assert delay({"agy": agy_entry(gemini=(5, 5))}, active=True) == 600  # saudável: sem pressão


# ---------------------------------------------------------------------------------- Manager
# Ids dos executores: GERADOS por `settings.profile_id_for` (`<provider>-<modelo>[-<effort>]`); o `id` digitado é ignorado.
SONNET = "claude-sonnet"
HYDROGEN = "agy-gemini-4-hydrogen-medium"
ARGON = "agy-gemini-4-argon-medium"
AGY_OPUS = "agy-claude-opus-5-5"
CODEX = "codex-gpt-6.1-sol"


def _config() -> dict:
    data = claude_agy_fixture().to_dict()
    data["providers"].append(asdict(next(p for p in PRESETS if p.id == "codex")))
    data["executors"] = [
        {"id": SONNET, "provider": "claude", "model": "sonnet"},
        {"id": HYDROGEN, "provider": "agy", "model": "gemini-4-hydrogen-medium"},
        {"id": ARGON, "provider": "agy", "model": "gemini-4-argon-medium"},
        {"id": AGY_OPUS, "provider": "agy", "model": "claude-opus-5-5"},
        {"id": CODEX, "provider": "codex", "model": "gpt-6.1-sol"},
    ]
    return data


async def _manager(tmp_path) -> Manager:
    store = SettingsStore(tmp_path / "app.json")
    store.save(_config())
    mgr = Manager(store, base_url="http://127.0.0.1:1", token="t", terminal_factory=FakeTerminal,
                  state_path=tmp_path / "ws.json")
    await mgr.start(restore=False)
    return mgr


class Reader:
    """agy.read_quota falso: devolve janelas renovadas (daqui a 4 dias) e conta as leituras."""

    def __init__(self):
        self.calls: list[str] = []

    def __call__(self, command):
        self.calls.append(command)
        return {"error": None, **{k: v for k, v in agy_entry(time.time()).items()
                                  if k in ("windows", "groups", "summary")}}


async def _until(predicate, timeout=3.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return True
        await asyncio.sleep(0.02)
    return predicate()


async def test_executors_payload_populates_quota_per_executor(tmp_path, fake_bin):
    mgr = await _manager(tmp_path)
    ws = await mgr.create_workspace("w", str(tmp_path))
    now = time.time()
    mgr.quota["agy"] = agy_entry(now, argon=90, gemini=(10, 10), weekly_in=4 * D)
    mgr.rate_limits = {"five_hour": {"used_percentage": 40.0, "resets_at": now + 3 * H},
                       "seven_day": {"used_percentage": 10.0, "resets_at": now + 5 * D}, "updated_at": now}
    payload = mgr.executors_payload(ws.id)
    by_id = {e["id"]: e for e in payload["executors"]}
    assert all("quota" in e for e in payload["executors"])
    assert by_id[SONNET]["quota"]["status"] == "ok" and by_id[SONNET]["quota"]["window"] == "5h"
    assert by_id[ARGON]["quota"]["status"] == "exhausted" and by_id[ARGON]["quota"]["group"] == "Gemini 4 Argon"
    assert by_id[HYDROGEN]["quota"]["status"] == "ok" and by_id[HYDROGEN]["quota"]["group"] == "Gemini Models"
    assert by_id[AGY_OPUS]["quota"]["group"] == "Claude and GPT models"
    assert by_id[CODEX]["quota"] is None  # codex ainda sem leitura
    assert "quota" in payload["legend"]
    # o ranking já considera a cota: Argon esgotado vai para o fim da lista em tudo em que aparece
    for ids in payload["ranking"].values():
        if ARGON in ids:
            assert ids[-1] == ARGON
    await mgr.shutdown()


async def test_executors_payload_refreshes_quota_of_renewed_windows(tmp_path, fake_bin, monkeypatch):
    reader = Reader()
    monkeypatch.setattr(agy, "read_quota", reader)
    mgr = await _manager(tmp_path)
    ws = await mgr.create_workspace("w", str(tmp_path))
    now = time.time()
    stale = agy_entry(now - 7200, gemini=(97, 97), weekly_in=3600, five_in=3600)  # renovou há ~1 h
    stale["checked_at"] = now - 7200
    mgr.quota["agy"] = stale
    payload = mgr.executors_payload(ws.id)
    hydrogen = next(e for e in payload["executors"] if e["id"] == HYDROGEN)
    assert hydrogen["quota"]["status"] == "ok" and hydrogen["quota"]["expired"] is True  # nunca pune a renovada
    assert await _until(lambda: reader.calls and not mgr.quota["agy"].get("refreshing")
                        and mgr.quota["agy"]["updated_at"] > now - 5)
    assert len(reader.calls) == 1
    fresh = next(e for e in mgr.executors_payload(ws.id)["executors"] if e["id"] == HYDROGEN)
    assert fresh["quota"]["expired"] is False and fresh["quota"]["status"] == "ok"
    await asyncio.sleep(0.1)
    assert len(reader.calls) == 1  # leitura nova: nada a reler
    await mgr.shutdown()


async def test_refresh_is_skipped_when_not_needed(tmp_path, fake_bin, monkeypatch):
    reader = Reader()
    monkeypatch.setattr(agy, "read_quota", reader)
    mgr = await _manager(tmp_path)
    ws = await mgr.create_workspace("w", str(tmp_path))
    now = time.time()

    def expired(**over):
        entry = agy_entry(now - 7200, weekly_in=3600, five_in=3600)
        return {**entry, "checked_at": now - 7200, **over}

    cases = {
        "lida depois da renovação": expired(updated_at=now - 60),
        "verificada há pouco": expired(checked_at=now - 10),
        "já relendo": expired(refreshing=True),
    }
    for label, entry in cases.items():
        mgr.quota["agy"] = entry
        mgr.executors_payload(ws.id)
        await asyncio.sleep(0.15)
        assert reader.calls == [], label
    await mgr.shutdown()


async def test_refresh_works_from_a_worker_thread(tmp_path, fake_bin, monkeypatch):
    reader = Reader()
    monkeypatch.setattr(agy, "read_quota", reader)
    mgr = await _manager(tmp_path)
    ws = await mgr.create_workspace("w", str(tmp_path))
    now = time.time()
    mgr.quota["agy"] = {**agy_entry(now - 7200, weekly_in=3600, five_in=3600), "checked_at": now - 7200}
    await asyncio.to_thread(mgr.executors_payload, ws.id)  # sem loop na thread: usa o loop do app
    assert await _until(lambda: len(reader.calls) == 1)
    await mgr.shutdown()


async def test_executors_payload_without_running_loop_does_not_crash(tmp_path, fake_bin):
    mgr = await _manager(tmp_path)
    ws = await mgr.create_workspace("w", str(tmp_path))
    now = time.time()
    mgr.quota["agy"] = {**agy_entry(now - 7200, weekly_in=3600, five_in=3600), "checked_at": now - 7200}
    mgr.loop = None  # nenhum loop disponível: só pula a releitura
    assert mgr.executors_payload(ws.id)["executors"]
    await mgr.shutdown()


async def test_usage_summary_keeps_raw_quota_and_rate_limits(tmp_path, fake_bin):
    mgr = await _manager(tmp_path)
    ws = await mgr.create_workspace("w", str(tmp_path))
    mgr.on_statusline("nope", {"rate_limits": {"five_hour": {"used_percentage": 40, "resets_at": 1}}})
    summary = mgr.usage_summary()
    assert summary["rate_limits"]["five_hour"] == {"used_percentage": 40, "resets_at": 1}  # cru, sem veredito
    assert "updated_at" in summary["rate_limits"] and summary["quota"] == {}
    sonnet = next(e for e in mgr.executors_payload(ws.id)["executors"] if e["id"] == SONNET)
    assert sonnet["quota"]["expired"] is True and sonnet["quota"]["status"] == "ok"  # resets_at: 1 já passou
    await mgr.shutdown()


async def test_quota_delay_follows_the_next_window_reset(tmp_path, monkeypatch):
    mgr = await _manager(tmp_path)
    assert mgr._quota_delay() == manager_mod.QUOTA_EVERY
    now = time.time()
    mgr.quota["codex"] = {"checked_at": now - 3600, "updated_at": now - 3600,
                          "windows": [{"key": "5h", "used_percentage": 10.0, "resets_at": now + 120}]}
    assert mgr._quota_delay() == pytest.approx(125, abs=1.0)
    await mgr.shutdown()
