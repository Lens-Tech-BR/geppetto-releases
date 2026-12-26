"""Opção `general.office_theme` (tema do Palco): padrão "office", validada e persistida em app.json."""

import json

import pytest

from geppetto_app.settings import (
    DEFAULT_OFFICE_THEME,
    OFFICE_THEMES,
    SettingsStore,
    claude_agy_fixture,
    from_dict,
    normalize_office_theme,
)


@pytest.fixture(autouse=True)
def _isolated_home(tmp_path, monkeypatch):
    monkeypatch.setenv("GEPPETTO_HOME", str(tmp_path / "home"))


def test_office_theme_defaults_to_office():
    data = claude_agy_fixture().to_dict()
    data["general"].pop("office_theme", None)  # app.json antigo, sem o campo
    assert from_dict(data).general.office_theme == "office"
    assert claude_agy_fixture().general.office_theme == "office"
    assert DEFAULT_OFFICE_THEME == "office"
    assert OFFICE_THEMES == ("office", "cyberpunk", "gym")


@pytest.mark.parametrize("theme", ["office", "cyberpunk", "gym"])
def test_known_themes_are_kept(theme):
    data = claude_agy_fixture().to_dict()
    data["general"]["office_theme"] = theme
    assert from_dict(data).general.office_theme == theme


@pytest.mark.parametrize("raw", ["", "  ", "vaporwave", "Office!", None, 3, ["gym"], {"a": 1}, True])
def test_unknown_theme_falls_back_to_office(raw):
    data = claude_agy_fixture().to_dict()
    data["general"]["office_theme"] = raw
    assert from_dict(data).general.office_theme == "office"
    assert normalize_office_theme(raw) == "office"


def test_theme_id_is_trimmed_and_case_insensitive():
    assert normalize_office_theme("  Gym ") == "gym"
    assert normalize_office_theme("CYBERPUNK") == "cyberpunk"


def test_office_theme_round_trip_and_fallback_on_disk(tmp_path):
    path = tmp_path / "app.json"
    store = SettingsStore(path)
    data = claude_agy_fixture().to_dict()

    data["general"]["office_theme"] = "cyberpunk"
    store.save(data)
    assert json.loads(path.read_text(encoding="utf-8"))["general"]["office_theme"] == "cyberpunk"
    assert SettingsStore(path).get().general.office_theme == "cyberpunk"
    assert store.get().to_dict()["general"]["office_theme"] == "cyberpunk"

    # Valor desconhecido na gravação nunca quebra o save: vira "office".
    data["general"]["office_theme"] = "desconhecido"
    store.save(data)
    assert json.loads(path.read_text(encoding="utf-8"))["general"]["office_theme"] == "office"

    # app.json editado à mão com tema inválido também cai em "office" ao carregar.
    raw = json.loads(path.read_text(encoding="utf-8"))
    raw["general"]["office_theme"] = "gym2"
    path.write_text(json.dumps(raw), encoding="utf-8")
    assert SettingsStore(path).get().general.office_theme == "office"
