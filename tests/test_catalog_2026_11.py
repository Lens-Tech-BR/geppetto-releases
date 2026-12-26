"""Catálogo de 2026-11-22: Terminal-Bench 4.1 e modelos novos (Neon, GPT-6.2 Sol, Kimi K3.1 Pro, GLM 5.3)."""
import pytest

from geppetto_app import catalog, catalog_i18n


@pytest.mark.parametrize("cli,model,entry", [
    ("agy", "gemini-4-neon-high", "gemini-4-neon"),
    ("agy", "gemini-4-neon-xhigh", "gemini-4-neon"),
    ("agy", "gemini-pro-orchestrator-neon", "gemini-4-neon"),
    ("agy", "gemini-pro-orchestrator", "gemini-4-carbon"),
    ("agy", "gemini-pro-orchestrator-g1-pro", "gemini-4-argon"),
    ("codex", "gpt-6.2-sol", "gpt-6.2-sol"),
    ("codex", "gpt-6.1-sol", "gpt-6.1-sol"),
    ("codex", "gpt-5.6-sol", "gpt-6.1-sol"),
    ("cursor", "kimi-k3.1-pro-highspeed", "kimi-k3.1-pro"),
    ("cursor", "kimi-k3.1-pro-high", "kimi-k3.1-pro"),
    ("cursor", "kimi-k3-high", "kimi-k3"),
    ("cursor", "glm-5.3", "glm-5.3"),
    ("cursor", "glm-5.2-high", "glm-5"),
])
def test_new_ids_match_exactly(cli, model, entry):
    info, match, _ = catalog.lookup(cli, model)
    assert (info.key, match) == (entry, "exact")


def test_new_models_have_benchmark_avg_and_inheritance_is_flagged():
    for model, cli in (("gemini-4-neon-high", "agy"), ("gpt-6.2-sol", "codex"),
                       ("kimi-k3.1-pro", "cursor"), ("glm-5.3", "cursor")):
        assert catalog.describe(cli, "generic", cli, model)["benchmark_avg"] is not None
    sol62 = catalog.describe("codex", "generic", "codex", "gpt-6.2-sol")
    assert sol62["benchmarks_inherited"] == "gpt-6.1-sol"
    assert sol62["benchmarks"]["terminal"] == 61.5
    assert catalog.MODELS["gpt-6.2-sol"].power >= catalog.MODELS["gpt-6.1-sol"].power
    assert catalog.describe("agy", "generic", "agy", "gemini-4-neon")["benchmarks_inherited"] == "gemini-4-argon"
    for key, src in (("kimi-k3.1-pro", "kimi-k3"), ("glm-5.3", "glm-5")):
        assert catalog.MODELS[key].benchmarks_inherited == src
        assert dict(catalog.MODELS[key].benchmarks)["swe_pro"] == dict(catalog.MODELS[src].benchmarks)["swe_pro"]


def test_terminal_bench_41_values():
    expect = {"claude-fable": 65.8, "claude-opus": 65.8, "claude-sonnet": 63.9, "claude-haiku": 40,
              "gpt-6.2-astra": 62.1, "gpt-6-astra": 60, "gpt-6.1-sol": 61, "gpt-6.1-terra": 53.3, "gpt-6-sol": 50,
              "gpt-6-luna": 15, "gemini-4-carbon": 64.5, "gemini-4-argon": 55.5, "gemini-4-hydrogen": 56.4,
              "gemini-4-neon": 61.2, "gpt-6.2-sol": 61.5, "kimi-k3.1-pro": 60, "glm-5.3": 41,
              "cursor-grok": 39, "muse-wonder": 47}
    for key, value in expect.items():
        assert dict(catalog.MODELS[key].benchmarks)["terminal"] == value, key
    assert dict(catalog.MODELS["gpt-oss-120b"].benchmarks)["swe_pro"] == 16
    assert "Terminal-Bench 4.1" in catalog.legend("pt-BR")["benchmark_avg"]
    assert "Terminal-Bench 4.1" in catalog.legend("en")["benchmark_avg"]


def test_data_corrections_2026_11_22():
    m = catalog.MODELS
    assert m["claude-fable"].speed == "moderate"
    assert m["gpt-5.3-codex"].price == (1.75, 14)
    assert m["deepseek-flash"].context_k == 1000
    assert m["glm-5"].price == m["glm-5.3"].price == (1.40, 4.40)
    assert m["gemini-4-neon"].price == (3.0, 15.0) and m["gemini-4-neon"].context_k == 512
    assert m["gemini-4-carbon"].price == (4.0, 20.0)
    assert "1.6.4" in catalog.AGY_MEASURED


def test_every_new_model_has_english_text():
    for key in ("gemini-4-neon", "gpt-6.2-sol", "kimi-k3.1-pro", "glm-5.3"):
        texts = catalog_i18n.MODEL_TEXTS_EN[key]
        assert texts["summary"] and texts["orchestrator_note"]
