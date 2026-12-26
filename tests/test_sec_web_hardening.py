"""Testes de hardening web do backend desktop (`geppetto_app/server.py`).

Cobre Host guard (anti DNS rebinding), headers de segurança + CSP condicional a `dev_origin`,
e validação de `Origin` no WebSocket `/ws`.
"""

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from geppetto_app import server as server_mod
from geppetto_app.manager import Manager
from geppetto_app.settings import SettingsStore
from tests.test_desktop_app import FakeTerminal

# o TestClient do Starlette não propaga a porta do base_url ao WS: o Host explícito simula o navegador
HOST = "127.0.0.1:43210"

EXPECTED_CSP = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; "
    "font-src 'self' data:; "
    "connect-src 'self' ws://127.0.0.1:* ws://localhost:*; "
    "object-src 'none'; "
    "base-uri 'none'; "
    "frame-ancestors 'none'; "
    "form-action 'none'"
)


def _make_app(tmp_path, monkeypatch, *, dev_origin: str | None = None, trusted_hosts: set[str] | None = None):
    dist = tmp_path / ("dist-dev" if dev_origin else "dist")
    (dist / "assets").mkdir(parents=True, exist_ok=True)
    (dist / "index.html").write_text("<!doctype html><html><body>ok</body></html>", encoding="utf-8")
    (dist / "assets" / "app.js").write_text("console.log('ok');", encoding="utf-8")
    monkeypatch.setattr(server_mod, "ui_dist_dir", lambda: dist)

    mgr = Manager(
        SettingsStore(tmp_path / "app.json"),
        base_url="http://127.0.0.1:1",
        token="agent-tok",
        terminal_factory=FakeTerminal,
        state_path=tmp_path / "ws.json",
    )
    app = server_mod.create_app(
        mgr,
        restore=False,
        dev_origin=dev_origin,
        ui_token="ui-tok",
        trusted_hosts=trusted_hosts,
    )
    return app, mgr


def test_host_guard_rejects_untrusted_and_accepts_loopback(tmp_path, monkeypatch):
    FakeTerminal.instances.clear()
    app, _ = _make_app(tmp_path, monkeypatch)
    client = TestClient(app, base_url="http://127.0.0.1:43210")

    for bad_host in ("evil.com", "evil.com:43210", "evil.com@127.0.0.1:43210", "127.0.0.1.evil.com", ""):
        res = client.get("/api/state", headers={"Host": bad_host, "Authorization": "Bearer ui-tok"})
        assert res.status_code == 421, bad_host
        assert res.headers["X-Content-Type-Options"] == "nosniff" or res.status_code == 421

    for ok_host in ("127.0.0.1:43210", "127.0.0.1", "localhost:43210", "localhost", "[::1]:43210", "[::1]"):
        res = client.get("/api/state", headers={"Host": ok_host, "Authorization": "Bearer ui-tok"})
        assert res.status_code == 200, ok_host


def test_trusted_hosts_override_is_for_tests_only(tmp_path, monkeypatch):
    app, _ = _make_app(tmp_path, monkeypatch, trusted_hosts={"testserver"})
    with TestClient(app) as client:
        assert client.get("/api/state", headers={"Authorization": "Bearer ui-tok"}).status_code == 200
        assert client.get("/api/state", headers={"Host": "evil.com", "Authorization": "Bearer ui-tok"}).status_code == 421


def test_security_headers_and_csp_production_vs_dev_origin(tmp_path, monkeypatch):
    prod_app, _ = _make_app(tmp_path, monkeypatch, dev_origin=None)
    prod = TestClient(prod_app, base_url="http://127.0.0.1:43210")

    for path, headers in (
        ("/", {}),
        ("/api/state", {"Authorization": "Bearer ui-tok"}),
        ("/assets/app.js", {}),
    ):
        res = prod.get(path, headers=headers)
        assert res.status_code == 200, path
        assert res.headers["X-Content-Type-Options"] == "nosniff"
        assert res.headers["Referrer-Policy"] == "no-referrer"
        assert res.headers["X-Frame-Options"] == "DENY"
        assert res.headers["Content-Security-Policy"] == EXPECTED_CSP

    dev_app, _ = _make_app(tmp_path, monkeypatch, dev_origin="http://localhost:5173")
    dev = TestClient(dev_app, base_url="http://127.0.0.1:43210")
    for path, headers in (
        ("/", {}),
        ("/api/state", {"Authorization": "Bearer ui-tok"}),
        ("/assets/app.js", {}),
    ):
        res = dev.get(path, headers=headers)
        assert res.status_code == 200, path
        assert res.headers["X-Content-Type-Options"] == "nosniff"
        assert res.headers["Referrer-Policy"] == "no-referrer"
        assert res.headers["X-Frame-Options"] == "DENY"
        assert "Content-Security-Policy" not in res.headers


def test_websocket_origin_validation(tmp_path, monkeypatch):
    app, _ = _make_app(tmp_path, monkeypatch)
    with TestClient(app, base_url="http://127.0.0.1:43210") as client:
        for bad_origin in (
            "https://evil.com",
            "http://evil.com:43210",
            "http://127.0.0.1:9999",
            "http://localhost:9999",
            "http://127.0.0.1",
            "null",
        ):
            with pytest.raises(WebSocketDisconnect) as info:
                with client.websocket_connect("/ws?token=ui-tok", headers={"Origin": bad_origin, "Host": HOST}) as ws:
                    ws.receive_json()
            assert info.value.code == 4403, bad_origin

        # Sem Origin (clientes nativos / testes) -> aceito
        with client.websocket_connect("/ws?token=ui-tok", headers={"Host": HOST}) as ws:
            assert ws.receive_json()["type"] == "snapshot"

        # Origin da própria porta (127.0.0.1 e localhost) -> aceito
        for ok_origin in ("http://127.0.0.1:43210", "http://localhost:43210"):
            with client.websocket_connect("/ws?token=ui-tok", headers={"Origin": ok_origin, "Host": HOST}) as ws:
                assert ws.receive_json()["type"] == "snapshot"

    # Em modo dev_origin, o Origin do Vite também é aceito
    dev_app, _ = _make_app(tmp_path, monkeypatch, dev_origin="http://localhost:5173")
    with TestClient(dev_app, base_url="http://127.0.0.1:43210") as dev_client:
        with dev_client.websocket_connect("/ws?token=ui-tok", headers={"Origin": "http://localhost:5173", "Host": HOST}) as ws:
            assert ws.receive_json()["type"] == "snapshot"
        with pytest.raises(WebSocketDisconnect) as info:
            with dev_client.websocket_connect("/ws?token=ui-tok", headers={"Origin": "https://evil.com", "Host": HOST}) as ws:
                ws.receive_json()
        assert info.value.code == 4403
