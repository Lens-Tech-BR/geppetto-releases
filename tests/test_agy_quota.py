"""
Cota do Antigravity CLI (agy): `parse_quota` sobre saídas reais do `/usage` (fixtures sanitizadas),
`Manager.refresh_quota` com `agy.read_quota` falso (trava, intervalo, erro preservando windows) e o
endpoint `POST /api/providers/{id}/quota`. Nenhum teste executa o agy de verdade.
"""

import asyncio
import os
import sys
from datetime import datetime
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from geppetto_app import agy, manager as manager_mod  # noqa: E402
from geppetto_app.manager import Manager  # noqa: E402
from geppetto_app.settings import SettingsStore, claude_agy_fixture  # noqa: E402

FIXTURES = ROOT / "tests" / "fixtures"


def _epoch(iso: str) -> float:
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp()


@pytest.fixture(autouse=True)
def _isolated_home(tmp_path, monkeypatch):
    for key in [k for k in os.environ if k.startswith("GEPPETTO_")]:
        monkeypatch.delenv(key)
    monkeypatch.setenv("GEPPETTO_HOME", str(tmp_path / "home"))


class _NoTerminal:
    def __init__(self, *a, **kw):
        raise AssertionError("os testes de cota não abrem terminal")


async def _manager(tmp_path) -> Manager:
    store = SettingsStore(tmp_path / "app.json")
    store.save(claude_agy_fixture().to_dict())
    mgr = Manager(store, base_url="http://127.0.0.1:1", token="t", terminal_factory=_NoTerminal,
                  state_path=tmp_path / "ws.json")
    await mgr.start(restore=False)
    return mgr


WINDOWS = [{"key": "weekly:gemini-models", "label": "Limite semanal · Gemini Models", "used_percentage": 7.0,
            "resets_at": 1.0, "detail": "Gemini Models · Weekly Limit Remaining: 93%"}]


class FakeReader:
    """Substitui agy.read_quota: conta chamadas, detecta leituras simultâneas e pode falhar."""

    def __init__(self, result=None, delay=0.05):
        self.calls: list[str] = []
        self.running = 0
        self.max_running = 0
        self.result = result or {"windows": WINDOWS, "error": None}
        self.delay = delay

    def __call__(self, command: str):
        import time

        self.calls.append(command)
        self.running += 1
        self.max_running = max(self.max_running, self.running)
        time.sleep(self.delay)
        self.running -= 1
        return self.result


# ---------------------------------------------------------------------------------- parse_quota
def test_parse_quota_json_fixture():
    parsed = agy.parse_quota((FIXTURES / "agy_usage.json").read_text(encoding="utf-8"))
    assert parsed is not None
    windows = parsed["windows"]
    assert [w["key"] for w in windows] == [
        "weekly:gemini-models", "5h:gemini-models",
        "weekly:claude-and-gpt-models", "5h:claude-and-gpt-models",
        "weekly:gemini-4-argon",
    ]
    first = windows[0]
    assert first["label"] == "Limite semanal · Gemini Models"
    assert first["used_percentage"] == pytest.approx(7.1, abs=0.05)  # 100 − 92,86% restante
    assert first["resets_at"] == _epoch("2026-11-14T00:51:43Z")
    assert first["detail"] == "Gemini Models · Weekly Limit Remaining: 92.9%"
    assert windows[1]["label"] == "Limite de 5 horas · Gemini Models"
    assert windows[2]["used_percentage"] == 0.0
    for w in windows:
        assert {"key", "label", "used_percentage", "resets_at", "detail"} <= set(w)


def test_parse_quota_text_fixture_matches_json_keys():
    text = agy.parse_quota((FIXTURES / "agy_usage.txt").read_text(encoding="utf-8"))
    data = agy.parse_quota((FIXTURES / "agy_usage.json").read_text(encoding="utf-8"))
    assert text and data
    assert [w["key"] for w in text["windows"]] == [w["key"] for w in data["windows"]]
    assert text["windows"][0]["used_percentage"] == 7.0  # texto: "93%" restante
    assert text["windows"][-1]["resets_at"] == _epoch("2026-11-14T11:20:32Z")


@pytest.mark.parametrize("output", ["", "Você quis dizer /usage?", '{"status":"SUCCESS","response":"oi"}', "{quebrado"])
def test_parse_quota_unrecognized_returns_none(output):
    assert agy.parse_quota(output) is None


def test_read_quota_reports_error_instead_of_raising(tmp_path):
    result = agy.read_quota(str(tmp_path / "nao-existe" / "agy.exe"))
    assert result["windows"] == [] and result["error"]


# ---------------------------------------------------------------------------------- manager
async def test_usage_summary_includes_quota(tmp_path, monkeypatch):
    monkeypatch.setattr(agy, "read_quota", FakeReader())
    mgr = await _manager(tmp_path)
    assert mgr.usage_summary()["quota"] == {}
    entry = await mgr.refresh_quota("agy", force=True)
    quota = mgr.usage_summary()["quota"]["agy"]
    assert quota == entry
    assert quota["windows"] == WINDOWS
    assert quota["source"] == "agy /usage"
    assert quota["refreshing"] is False and quota["error"] is None
    assert quota["updated_at"] and quota["checked_at"] >= quota["updated_at"]
    await mgr.shutdown()


async def test_refresh_quota_broadcasts_start_and_end(tmp_path, monkeypatch):
    monkeypatch.setattr(agy, "read_quota", FakeReader())
    mgr = await _manager(tmp_path)
    queue = mgr.subscribe()
    await mgr.refresh_quota("agy", force=True)
    msgs = [queue.get_nowait() for _ in range(queue.qsize())]
    states = [m["usage"]["quota"]["agy"]["refreshing"] for m in msgs if m["type"] == "usage"]
    assert states == [True, False]
    await mgr.shutdown()


async def test_refresh_quota_lock_and_min_interval(tmp_path, monkeypatch):
    reader = FakeReader(delay=0.2)
    monkeypatch.setattr(agy, "read_quota", reader)
    mgr = await _manager(tmp_path)
    a, b = await asyncio.gather(mgr.refresh_quota("agy", force=True), mgr.refresh_quota("agy", force=True))
    assert len(reader.calls) == 1 and reader.max_running == 1  # a segunda esperou a primeira
    assert a is b
    await mgr.refresh_quota("agy")  # dentro do intervalo mínimo: não relê
    assert len(reader.calls) == 1
    await mgr.refresh_quota("agy", force=True)  # force ignora o intervalo
    assert len(reader.calls) == 2
    mgr.quota["agy"]["checked_at"] -= manager_mod.QUOTA_MIN_INTERVAL + 1
    await mgr.refresh_quota("agy")  # intervalo vencido
    assert len(reader.calls) == 3
    await mgr.shutdown()


async def test_refresh_quota_error_keeps_previous_windows(tmp_path, monkeypatch):
    reader = FakeReader()
    monkeypatch.setattr(agy, "read_quota", reader)
    mgr = await _manager(tmp_path)
    ok = await mgr.refresh_quota("agy", force=True)
    reader.result = {"windows": [], "error": "O agy não respondeu ao /usage em 30 s."}
    failed = await mgr.refresh_quota("agy", force=True)
    assert failed["windows"] == WINDOWS
    assert failed["error"] == "O agy não respondeu ao /usage em 30 s."
    assert failed["updated_at"] == ok["updated_at"]
    assert failed["checked_at"] >= ok["checked_at"] and failed["refreshing"] is False
    reader.result = {"windows": WINDOWS, "error": None}
    again = await mgr.refresh_quota("agy", force=True)
    assert again["error"] is None and again["updated_at"] > ok["updated_at"] - 1
    await mgr.shutdown()


async def test_refresh_quota_survives_reader_exception(tmp_path, monkeypatch):
    def boom(_command):
        raise RuntimeError("falhou")

    monkeypatch.setattr(agy, "read_quota", boom)
    mgr = await _manager(tmp_path)
    entry = await mgr.refresh_quota("agy", force=True)
    assert entry["error"] == "falhou" and entry["windows"] == [] and entry["updated_at"] is None
    await mgr.shutdown()


async def test_refresh_quota_rejects_unknown_or_non_agy(tmp_path):
    mgr = await _manager(tmp_path)
    for provider_id in ("nao-existe", "claude"):
        with pytest.raises(KeyError):
            await mgr.refresh_quota(provider_id)
    await mgr.shutdown()


async def test_quota_watch_reads_installed_agy_after_scan(tmp_path, monkeypatch):
    reader = FakeReader()
    monkeypatch.setattr(agy, "read_quota", reader)
    mgr = await _manager(tmp_path)
    await asyncio.sleep(0.05)
    assert reader.calls == []  # sem varredura ainda
    mgr.detected = {"providers": {"agy": {"installed": True, "path": r"C:\bin\agy.exe"},
                                  "claude": {"installed": True, "path": "claude"}},
                    "presets": [], "scanning": False, "updated_at": 1.0}
    for _ in range(40):
        if reader.calls:
            break
        await asyncio.sleep(0.05)
    assert reader.calls == [r"C:\bin\agy.exe"]  # só o agy, pelo caminho detectado
    await mgr.shutdown()


# ---------------------------------------------------------------------------------- endpoint
async def test_quota_endpoint(tmp_path, monkeypatch):
    from geppetto_app.server import create_app

    monkeypatch.setattr(agy, "read_quota", FakeReader())
    mgr = await _manager(tmp_path)
    transport = httpx.ASGITransport(app=create_app(mgr, restore=False))
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1",
                                 headers={"Authorization": "Bearer t"}) as http:
        resp = await http.post("/api/providers/agy/quota")
        assert resp.status_code == 200
        body = resp.json()
        assert body["windows"] == WINDOWS and body["source"] == "agy /usage" and body["refreshing"] is False
        assert (await http.post("/api/providers/claude/quota")).status_code == 404
        assert (await http.post("/api/providers/nao-existe/quota")).status_code == 404
        assert (await http.post("/api/providers/agy/quota", headers={"Authorization": "Bearer x"})).status_code == 401
    await mgr.shutdown()


# ---------------------------------------------------------------------------------- resumo por grupo
def test_summary_prefers_full_groups_over_argon_only_group():
    parsed = agy.parse_quota((FIXTURES / "agy_usage_argon.json").read_text(encoding="utf-8"))
    summary = parsed["summary"]
    # Argon (78% usado, só semanal, cota separada) NÃO vira o "semanal"; vale o grupo completo mais consumido.
    assert summary["weekly"]["group"] == "Gemini Models"
    assert summary["weekly"]["used_percentage"] == pytest.approx(26.3, abs=0.05)
    assert summary["5h"]["group"] == "Gemini Models"
    assert summary["5h"]["used_percentage"] == pytest.approx(2.7, abs=0.05)
    names = [g["name"] for g in parsed["groups"]]
    assert names == ["Gemini Models", "Claude and GPT models", "Gemini 4 Argon"]
    argon = parsed["groups"][2]
    assert argon["weekly"]["used_percentage"] == pytest.approx(77.9, abs=0.05)
    assert argon["5h"] is None
    assert argon["resets_at"] == _epoch("2026-11-21T00:54:23Z")


def test_summary_only_groups_picks_most_used_with_group_name():
    windows = [
        agy._window("Só Semanal A", "Weekly", "weekly", 80.0, None),
        agy._window("Só Semanal B", "Weekly", "weekly", 30.0, None),
    ]
    summary = agy.summarize_quota(windows)["summary"]
    assert summary["weekly"]["group"] == "Só Semanal B"
    assert summary["weekly"]["used_percentage"] == 70.0
    assert "5h" not in summary


def test_summary_legacy_windows_without_kind_is_empty():
    legacy = [{"key": "weekly:gemini-models", "label": "Limite semanal · Gemini Models",
               "used_percentage": 7.0, "resets_at": 1.0, "detail": "x"}]
    assert agy.summarize_quota(legacy) == {"groups": [], "summary": {}}


def test_parse_quota_json_fixture_summary_current_format():
    parsed = agy.parse_quota((FIXTURES / "agy_usage.json").read_text(encoding="utf-8"))
    assert parsed["summary"]["weekly"]["group"] == "Gemini Models"
    assert parsed["summary"]["weekly"]["used_percentage"] == pytest.approx(7.1, abs=0.05)
