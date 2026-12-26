"""
Base aberta (`features.REMOTE_API_ENABLED = False`): o app abre e funciona sem licença e sem a API remota.

A rede é falsa e fica no transporte do httpx (vale para qualquer cliente que o app crie): só o GitHub responde;
qualquer outro host é registrado e derruba a requisição, e a fixture falha o teste no fim.
"""

import asyncio
import json
import os
import time
from contextlib import asynccontextmanager

import httpx
import pytest
from fastapi.testclient import TestClient

from geppetto_app import bugreport, features, licensing, self_update, update
from geppetto_app.bugreport import BugReportService, ReportQueue
from geppetto_app.licensing import LicenseManager as RealLicenseManager
from geppetto_app.manager import Manager
from geppetto_app.server import create_app
from geppetto_app.settings import SettingsStore
from tests.test_desktop_app import FakeTerminal, _settings_dict, fake_claude_on_path  # noqa: F401

UI = {"Authorization": "Bearer ui-t"}
OPEN_SUMMARY = {"status": "active", "plan": "open", "exp": None, "required": False}
API_HOST = "api.lenstech.com.br"
SHIPPED_DEFAULT = features.REMOTE_API_ENABLED  # lido na importação: a fixture `_open_mode` troca o valor depois


def test_default_is_the_open_base():
    """O que é distribuído. Ao religar a API de propósito, este é o único teste a trocar."""
    assert SHIPPED_DEFAULT is False


@pytest.fixture(autouse=True)
def _open_mode(tmp_path, monkeypatch):
    for key in [k for k in os.environ if k.startswith("GEPPETTO_")]:
        monkeypatch.delenv(key)
    monkeypatch.setenv("GEPPETTO_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(features, "REMOTE_API_ENABLED", False)
    monkeypatch.setattr(update, "platform_tag", lambda: "macos-arm64")  # o Linux da CI não tem build oficial


@pytest.fixture(autouse=True)
def network(monkeypatch):
    """Hosts consultados. `api.github.com` anuncia a v99.0.0; qualquer outro host falha o teste."""
    seen: list[str] = []

    async def handle(_self, request):
        seen.append(request.url.host)
        if request.url.host != "api.github.com":
            raise httpx.ConnectError("proibido na base aberta", request=request)
        release = {"tag_name": "v99.0.0", "html_url": "https://evil.example/", "min_supported": "99.0.0"}
        return httpx.Response(200, json=[release] if request.url.path.endswith("/releases") else release)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handle)
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request",
                        lambda _self, request: seen.append(request.url.host) or httpx.Response(500))
    yield seen
    assert set(seen) <= {"api.github.com"}


@pytest.fixture(autouse=True)
def _license_code_is_never_touched(monkeypatch):
    """Nem o LicenseManager, nem o caminho do license.json, nem o machine id podem ser usados."""
    def forbidden(*_args, **_kwargs):
        raise AssertionError("código de licença usado na base aberta")

    for name in ("LicenseManager", "license_path", "machine_id", "raw_machine_id", "_write_private"):
        monkeypatch.setattr(licensing, name, forbidden)


def _manager(tmp_path) -> Manager:
    FakeTerminal.instances.clear()
    store = SettingsStore(tmp_path / "app.json")
    store.save(_settings_dict())
    manager = Manager(store, base_url="http://127.0.0.1:1", token="agent-t", terminal_factory=FakeTerminal,
                      state_path=tmp_path / "ws.json")

    async def no_scan():
        return {}

    manager.scan = no_scan
    return manager


@asynccontextmanager
async def _running(manager, **kwargs):
    app = create_app(manager, ui_token="ui-t", **kwargs)
    async with app.router.lifespan_context(app), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1", headers=UI) as http:
        yield http


# ------------------------------------------------------------------ licença
async def test_app_opens_without_license_and_api_license_contract(tmp_path):
    keys = set(RealLicenseManager(tmp_path / "nenhum.json", machine_id_fn=lambda: "GEP-A").status())
    async with _running(_manager(tmp_path)) as http:
        res = await http.get("/api/license")
        assert res.status_code == 200
        body = res.json()
        assert set(body) == keys | {"required"}  # mesmo formato de sempre, mais o campo novo
        assert (body["valid"], body["status"], body["plan"], body["required"]) == (True, "active", "open", False)
        assert body["error"] is None and body["email"] is None and body["offline_days_left"] is None
        assert (await http.get("/api/state")).json()["license"] == OPEN_SUMMARY
        assert (await http.get("/api/license", headers={"Authorization": "Bearer agent-t"})).status_code == 401
    assert not (tmp_path / "home" / "license.json").exists()


async def test_put_delete_refresh_are_no_ops_and_existing_license_file_is_intact(tmp_path):
    path = tmp_path / "home" / "license.json"
    path.parent.mkdir()
    path.write_bytes(b'{"token": "GEP1.x.y", "remote": {"status": "revoked"}, "max_seen_time": 99999999999}')
    os.utime(path, (1_700_000_000, 1_700_000_000))
    before = (path.read_bytes(), path.stat().st_mtime_ns, path.stat().st_mode, path.stat().st_ino)
    async with _running(_manager(tmp_path)) as http:
        expected = (await http.get("/api/license")).json()
        assert expected["valid"] is True
        for method, url, body in [("PUT", "/api/license", {"token": "GEP1.novo.token"}), ("PUT", "/api/license", {}),
                                  ("DELETE", "/api/license", None), ("POST", "/api/license/refresh", None)]:
            res = await http.request(method, url, json=body)
            assert (res.status_code, res.json()) == (200, expected), (method, url)
    assert (path.read_bytes(), path.stat().st_mtime_ns, path.stat().st_mode, path.stat().st_ino) == before


async def test_injected_license_manager_is_ignored(tmp_path):
    """`refresh`, `warm` e `revalidate_forever` não são chamados nem num gerenciador passado de fora."""
    class Untouchable:
        def __getattribute__(self, name):
            raise AssertionError(f"license_manager.{name} usado na base aberta")

    async with _running(_manager(tmp_path), license_manager=Untouchable()) as http:
        await asyncio.sleep(0.05)
        assert (await http.get("/api/license")).json()["plan"] == "open"


@pytest.mark.usefixtures("fake_claude_on_path")
async def test_licensed_routes_and_mcp_work_without_license(tmp_path):
    manager = _manager(tmp_path)
    async with _running(manager) as http:
        res = await http.post("/api/workspaces", json={"name": "Proj", "cwd": str(tmp_path)})
        assert res.status_code == 200, res.text
        ws = next(iter(manager.workspaces.values()))
        assert len(FakeTerminal.instances) == 1  # o orquestrador subiu
        extra = await http.post(f"/api/workspaces/{ws.id}/sessions", json={"provider": "claude"})
        assert extra.status_code == 200, extra.text
        agent = {"Authorization": f"Bearer {manager.issue_agent_token(ws.orchestrator_id)}"}
        for url in (f"/mcp/{ws.id}/spawn", f"/mcp/{ws.id}/send"):
            res = await http.post(url, json={}, headers=agent)
            assert res.status_code not in (401, 403), (url, res.text)  # chega à validação do corpo


@pytest.mark.usefixtures("fake_claude_on_path")
async def test_open_sessions_are_restored_at_boot(tmp_path):
    seed = _manager(tmp_path)
    await seed.start(restore=False)
    ws = await seed.create_workspace("Proj", str(tmp_path))
    seed._save_state()
    await seed.shutdown()
    manager = _manager(tmp_path)
    async with _running(manager):
        assert manager.workspaces[ws.id].open and len(FakeTerminal.instances) == 1


def test_websocket_snapshot_is_licensed_and_input_flows(tmp_path):
    manager, written = _manager(tmp_path), []
    manager.write_input = lambda agent_id, data: written.append(data)
    with TestClient(create_app(manager, restore=False, ui_token="ui-t"), base_url="http://127.0.0.1") as client, \
            client.websocket_connect("/ws?token=ui-t") as ws:
        assert ws.receive_json()["license"] == OPEN_SUMMARY
        ws.send_json({"type": "input", "id": "a1", "data": "x"})
        deadline = time.time() + 5
        while not written and time.time() < deadline:
            time.sleep(0.02)
    assert written == ["x"]


# ------------------------------------------------------------------ API remota
async def test_api_base_is_the_choke_point():
    with pytest.raises(licensing.LicenseError) as err:
        licensing.api_base()
    assert err.value.code == "remote_api_disabled"
    assert licensing.localize_error(err.value.to_dict(), "en")["message"].startswith("the remote API is turned off")
    async with licensing.new_client() as client:
        with pytest.raises(licensing.LicenseError):
            await licensing.fetch_signed(client, "/v1/updates/latest", "update")
    assert update._allowed_download_url(f"https://{API_HOST}/Geppetto.dmg") is False
    assert API_HOST not in self_update.redirect_hosts()


# ------------------------------------------------------------------ updates
@pytest.mark.parametrize("channel", ["stable", "beta"])
async def test_update_comes_only_from_github_unverified(network, channel):
    event = await update.find_update(current="0.0.1", channel=channel)
    # igualdade exata: sem `min_supported`/`current_supported`, então nunca há atualização obrigatória
    assert event == {"type": "update_available", "verified": False, "version": "99.0.0",
                     "url": update.GITHUB_RELEASES}
    assert network == ["api.github.com"]


async def test_update_notice_is_never_mandatory_nor_installable(tmp_path, sent_notifications):
    manager = _manager(tmp_path)
    async with _running(manager) as http:
        for _ in range(100):
            if manager.latest_update:
                break
            await asyncio.sleep(0.02)
        info = (await http.get("/api/update")).json()
        assert info["available"]["version"] == "99.0.0" and info["available"]["verified"] is False
        assert "current_supported" not in info["available"] and info["available"]["can_install_in_app"] is False
        assert (await http.post("/api/update/download")).status_code == 409


async def test_update_platform_without_build_or_offline_is_silent(network, monkeypatch):
    async def offline(_self, request):
        network.append(request.url.host)
        raise httpx.ConnectError("offline", request=request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", offline)
    assert await update.find_update(current="0.0.1") is None
    assert network == ["api.github.com"]
    monkeypatch.setattr(update, "platform_tag", lambda: None)
    assert await update.find_update(current="0.0.1") is None
    assert network == ["api.github.com"]  # sem build oficial nem o GitHub é consultado


# ------------------------------------------------------------------ relatório de problema
def _pending(attempts):
    """Um relatório já na fila (de quando a API estava ligada), a uma tentativa do descarte."""
    rid = "11111111-2222-4333-8444-555555555555"
    ReportQueue().save({"report_id": rid, "created_at": 1, "kind": "manual"}, None, "log", attempts)
    return rid


@pytest.mark.parametrize("language,text", [("pt-BR", "O envio de relatórios está desligado"),
                                           ("en", "Sending reports is turned off")])
async def test_send_report_answers_structured_error_and_keeps_the_queue(tmp_path, network, language, text):
    rid = _pending(bugreport.MAX_ATTEMPTS - 1)
    folder = ReportQueue().dir_of(rid)
    before = {p.name: p.read_bytes() for p in folder.iterdir()}
    manager = _manager(tmp_path)
    settings = manager.settings.to_dict()
    settings["general"]["language"] = language
    manager.store.save(settings)
    async with _running(manager) as http:
        draft = (await http.post("/api/bugreport/capture", json={"kind": "manual"})).json()["id"]
        res = await http.post(f"/api/bugreport/{draft}/send", json={"description": "x" * 20})
        assert res.status_code == 403
        assert res.json()["detail"]["code"] == "reports_disabled" and res.json()["detail"]["message"].startswith(text)
    assert ReportQueue().ids() == [rid]  # nada novo na fila e o pendente continua lá
    assert {p.name: p.read_bytes() for p in folder.iterdir()} == before


async def test_resend_never_starts_and_never_expires_the_queue(tmp_path, monkeypatch):
    rid = _pending(bugreport.MAX_ATTEMPTS)  # na próxima passada do reenvio este seria apagado
    started = []

    async def resend_forever(_self):
        started.append(True)

    monkeypatch.setattr(BugReportService, "resend_forever", resend_forever)
    async with _running(_manager(tmp_path)):
        await asyncio.sleep(0.05)
    assert started == []

    class Licensed:
        def status(self):
            return {"valid": True}

        def _load(self):
            return {"token": "GEP1.x.y"}

    assert await BugReportService(_manager(tmp_path), Licensed()).resend_pending() == 0
    assert ReportQueue().ids() == [rid]


# ------------------------------------------------------------------ religar
async def test_turning_the_constant_on_brings_the_license_back(tmp_path, monkeypatch, remote_api_enabled):
    monkeypatch.setattr(licensing, "LicenseManager", None)  # o injetado é o que vale
    lic = RealLicenseManager(tmp_path / "license.json", machine_id_fn=lambda: "GEP-A")
    app = create_app(_manager(tmp_path), restore=False, license_manager=lic, ui_token="ui-t")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1", headers=UI) as http:
        body = (await http.get("/api/license")).json()
        assert (body["valid"], body["status"], body["required"]) == (False, "none", True)
        res = await http.post("/api/workspaces", json={"name": "x", "cwd": str(tmp_path)})
        assert res.status_code == 403
    assert licensing.api_base() == f"https://{API_HOST}"
    assert json.dumps(lic.public_event(lic.status())["license"]) == '{"status": "none", "plan": null, "exp": null}'
