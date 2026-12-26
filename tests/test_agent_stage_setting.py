"""Opção `general.agent_stage` (Palco): desligada por padrão e persistida em app.json."""

import json

import pytest

from geppetto_app.settings import SettingsStore, claude_agy_fixture, from_dict


@pytest.fixture(autouse=True)
def _isolated_home(tmp_path, monkeypatch):
    monkeypatch.setenv("GEPPETTO_HOME", str(tmp_path / "home"))


def test_agent_stage_defaults_to_false(tmp_path):
    data = claude_agy_fixture().to_dict()
    data["general"].pop("agent_stage", None)  # app.json antigo, sem o campo
    assert from_dict(data).general.agent_stage is False
    assert claude_agy_fixture().general.agent_stage is False


def test_agent_stage_round_trip(tmp_path):
    path = tmp_path / "app.json"
    store = SettingsStore(path)
    data = claude_agy_fixture().to_dict()

    data["general"]["agent_stage"] = True
    store.save(data)
    assert json.loads(path.read_text(encoding="utf-8"))["general"]["agent_stage"] is True
    assert SettingsStore(path).get().general.agent_stage is True
    assert store.get().to_dict()["general"]["agent_stage"] is True

    data["general"]["agent_stage"] = False
    store.save(data)
    assert SettingsStore(path).get().general.agent_stage is False
